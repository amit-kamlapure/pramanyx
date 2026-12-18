"""Encrypted, immutable rolling-backup exports and isolated recovery."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path

from pramanyx.db import backups, recovery
from pramanyx.db.paths import state_dir
from pramanyx.org.context import current_org_id
from pramanyx.secretvault import vault_cipher

CHUNK = 4 * 1024 * 1024
MAX = 4 * 1024**3
KEY = re.compile(r"[0-9a-f]{64}\.pax")


def remote():
    return bool(os.getenv("PRAMANYX_BACKUP_BUCKET"))


def local_endpoint() -> bool:
    return remote() and os.getenv("PRAMANYX_BACKUP_LOCAL_ENDPOINT") is not None


def _prefix():
    return "recovery/" + hashlib.sha256(current_org_id().encode()).hexdigest() + "/"


def _s3():
    import boto3

    bucket = os.environ["PRAMANYX_BACKUP_BUCKET"]
    endpoint = os.getenv("PRAMANYX_BACKUP_LOCAL_ENDPOINT")
    if endpoint is None:
        return boto3.client("s3"), bucket

    # Never forward the installation's AWS credentials to a rehearsal server.
    from botocore.config import Config

    match = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})", endpoint)
    access = os.getenv("PRAMANYX_BACKUP_LOCAL_ACCESS_KEY")
    secret = os.getenv("PRAMANYX_BACKUP_LOCAL_SECRET_KEY")
    if not match or int(match[1]) > 65535 or not access or not secret:
        raise recovery.Refused(
            "Configure a loopback endpoint and dedicated local archive keys."
        )
    if os.getenv("PRAMANYX_BACKUP_KMS_KEY"):
        raise recovery.Refused("AWS KMS is unavailable for local rehearsal.")
    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        region_name="us-east-1",
        aws_access_key_id=access,
        aws_secret_access_key=secret,
        config=Config(
            signature_version="s3v4", proxies={}, s3={"addressing_style": "path"}
        ),
    ), bucket


def inventory():
    rows = []
    if remote():
        client, bucket = _s3()
        for page in client.get_paginator("list_objects_v2").paginate(
            Bucket=bucket, Prefix=_prefix()
        ):
            for item in page.get("Contents", []):
                key = item["Key"].removeprefix(_prefix())
                if KEY.fullmatch(key):
                    rows.append(
                        dict(
                            key=key,
                            size=item["Size"],
                            at=item["LastModified"].isoformat(),
                        )
                    )
    else:
        for path in (state_dir() / _prefix()).glob("*.pax"):
            if KEY.fullmatch(path.name) and not path.is_symlink():
                from datetime import datetime, timezone

                info = path.stat()
                rows.append(
                    dict(
                        key=path.name,
                        size=info.st_size,
                        at=datetime.fromtimestamp(
                            info.st_mtime, timezone.utc
                        ).isoformat(),
                    )
                )
    return sorted(rows, key=lambda row: row["at"], reverse=True)[:50]


def _transfer(key, file, upload):
    if not KEY.fullmatch(key):
        raise recovery.Refused("Select an archive.")
    if remote():
        client, bucket = _s3()
        obj = dict(Bucket=bucket, Key=_prefix() + key)
        if upload:
            kms = os.environ.get("PRAMANYX_BACKUP_KMS_KEY")
            response = client.put_object(
                **obj,
                Body=file,
                IfNoneMatch="*",
                ChecksumAlgorithm="SHA256",
                **(
                    {"ServerSideEncryption": "aws:kms", "SSEKMSKeyId": kms}
                    if kms
                    else {} if os.getenv("PRAMANYX_BACKUP_LOCAL_ENDPOINT")
                    else {"ServerSideEncryption": "AES256"}
                ),
            )
            return response.get("VersionId")
        result = client.get_object(**obj)
        with closing(result["Body"]) as data:
            if result["ContentLength"] > MAX:
                raise recovery.Refused("Archive exceeds the single-object limit.")
            shutil.copyfileobj(data, file, CHUNK)
    else:
        dst = state_dir() / _prefix() / key
        dst.parent.mkdir(exist_ok=True, parents=True, mode=0o700)
        if upload:
            with tempfile.NamedTemporaryFile(dir=dst.parent) as tmp:
                shutil.copyfileobj(file, tmp, CHUNK)
                tmp.flush()
                os.fsync(tmp.fileno())
                os.link(tmp.name, dst)
        else:
            if dst.is_symlink() or dst.stat().st_size > MAX:
                raise recovery.Refused("Invalid rehearsal archive.")
            with dst.open("rb") as src:
                shutil.copyfileobj(src, file, CHUNK)
    return None


def _crypt(src, dst, key, encode):
    # Authenticate position, scope and end-of-stream for each independently bounded block.
    cipher = vault_cipher()
    for i in range(MAX // CHUNK + 2):
        prefix = f"Pramanyx/v1/{_prefix()}{key}/{i}/".encode()
        if encode:
            chunk = src.read(CHUNK)
            token = cipher.encrypt(prefix + chunk)
            dst.write(len(token).to_bytes(4, "big") + token)
            if dst.tell() > MAX:
                raise recovery.Refused("Archive exceeds the single-object limit.")
        else:
            size = int.from_bytes(src.read(4), "big")
            if not 0 < size <= CHUNK * 2:
                raise recovery.Refused("Invalid archive frame.")
            data = cipher.decrypt(src.read(size))
            if not data.startswith(prefix):
                raise recovery.Refused("Archive authentication failed.")
            chunk = data[len(prefix) :]
            dst.write(chunk)
        if not chunk:
            if not encode and src.read(1):
                raise recovery.Refused("Unexpected archive data.")
            dst.seek(0)
            return
    raise recovery.Refused("Archive exceeds the recovery limit.")


def export(digest):
    key = digest + ".pax"
    with backups._LOCK, tempfile.TemporaryDirectory() as tmp:
        point = next(
            (
                p
                for p in backups.list_backups()
                if recovery._describe(p).get("digest") == digest
            ),
            None,
        )
        if not point:
            raise recovery.Refused("The backup changed. Refresh the list.")
        manifest, actual = recovery._manifest(point)
        if actual != digest:
            raise recovery.Refused("The selected manifest changed.")
        with (
            tempfile.TemporaryFile(dir=tmp) as plain,
            tempfile.TemporaryFile(dir=tmp) as encrypted,
        ):
            with zipfile.ZipFile(plain, "w") as z:
                z.write(
                    point.folder / backups.MANIFEST, point.name + "/" + backups.MANIFEST
                )
                for entry in manifest["sources"].values():
                    z.write(
                        recovery._stored(point, entry),
                        point.name + "/" + entry["stored"],
                    )
                    if plain.tell() > MAX:
                        raise recovery.Refused(
                            "Snapshot too large for a single archive."
                        )
            plain.seek(0)
            _crypt(plain, encrypted, key, True)
            version = _transfer(key, encrypted, True)
            return dict(key=key, version=version, entries=len(manifest["sources"]))


def restore(key, root: Path):
    """Stage a verified backup beneath a fresh, offline state root. Never overwrite live files."""
    if root.exists() or root.is_symlink():
        raise recovery.Refused("Use a new, empty recovery location.")
    root.mkdir(mode=0o700)
    try:
        with tempfile.TemporaryFile() as encrypted, tempfile.TemporaryFile() as plain:
            _transfer(key, encrypted, False)
            encrypted.seek(0)
            _crypt(encrypted, plain, key, False)
            with zipfile.ZipFile(plain) as z:
                total = 0
                for info in z.infolist():
                    total += info.file_size
                    parts = info.filename.split("/")
                    if (
                        total > MAX
                        or info.compress_type != zipfile.ZIP_STORED
                        or len(parts) < 2
                        or not backups._FOLDER_RX.fullmatch(parts[0])
                        or any(
                            p in ("", ".", "..") or "\\" in p or ":" in p for p in parts
                        )
                    ):
                        raise recovery.Refused("Invalid recovery file.")
                    dest = backups.backups_dir(root).joinpath(*parts)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with z.open(info) as source, dest.open("xb") as output:
                        shutil.copyfileobj(source, output, CHUNK)
        points = backups.list_backups(root)
        if len(points) != 1:
            raise recovery.Refused("Expected one backup.")
        point = points[0]
        manifest, digest = recovery._manifest(point)
        if digest + ".pax" != key:
            raise recovery.Refused("Archive digest mismatch.")
        for entry in manifest["sources"].values():
            recovery._stored(point, entry)
        return point, manifest
    except Exception:
        shutil.rmtree(root)
        raise


def rehearse(key):
    with tempfile.TemporaryDirectory() as tmp:
        point, manifest = restore(key, Path(tmp) / "copy")
        for rel, entry in manifest["sources"].items():
            path = Path(tmp) / "check" / rel
            recovery._unpack(recovery._stored(point, entry), path, entry)
            recovery._check_copy(path, entry)
        return dict(key=key, name=point.name, checked=len(manifest["sources"]))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Stage a recovery point in a new directory, offline."
    )
    parser.add_argument("archive")
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    restored, _ = restore(args.archive, args.directory)
    print("Verified and staged", restored.name)
