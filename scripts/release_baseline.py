"""Freeze a private review candidate, including local source additions. No runtime state.

Run from the source checkout. Retain the printed SHA-256 checksum separately for verification.
Restore into a fresh directory beside the serving checkout, never over it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
from zipfile import ZipFile, ZipInfo


MANIFEST = "release-manifest.json"
CONTROLS = {
    "policy": ["pramanyx/cloud/releases.py", "pramanyx/orgsettings/allows.py"],
    "migrations": ["pramanyx/db/migrations.py", "pramanyx/db/migrate.py"],
    "connectors": ["pramanyx/connectors/declarations.py", "web/lib/connectors.gen.ts"],
    "flags": ["pramanyx/kernel/flags.py"],
    "dependencies": [
        "uv.lock",
        "web/package-lock.json",
        "bots/slack/package-lock.json",
    ],
}


def git(*args):
    return subprocess.check_output(["git", *args]).decode().strip("\n\0")


def checksum(data):
    return hashlib.sha256(data).hexdigest()


def safe(name):
    path = PurePosixPath(name)
    if (
        not name
        or path.is_absolute()
        or str(path) != name
        or "\\" in name
        or any(
            p in ("..", ".", ".git", ".venv", "node_modules", ".next")
            for p in path.parts
        )
        or name == MANIFEST
        or (path.name.startswith(".env") and not name.endswith(".example"))
        or path.suffix
        in {".db", ".duckdb", ".sqlite", ".sqlite3", ".pem", ".key", ".p12"}
    ):
        raise ValueError(f"Unsafe source path {name!r}")


def source_files():
    if git("rev-parse", "--show-prefix"):
        raise ValueError("Run in repository root")
    tracked = set(git("ls-files", "-z").split("\0"))
    untracked = set(
        filter(
            None, git("ls-files", "--others", "--exclude-standard", "-z").split("\0")
        )
    )
    for name in sorted(tracked | untracked):
        safe(name)
        path = Path(name)
        if path.is_symlink() or path.resolve() != Path.cwd() / path:
            raise ValueError(f"Unexpected link {name}")
        reviewed = None
        if name in untracked and name == "tests/fixtures/owner_review.synthetic.json":
            # Only this reviewed aggregate fixture. Never package other local
            # reports or a replacement file at the same path.
            reviewed = path.read_bytes()
            if checksum(reviewed) != "db560084e9eac4862b118b17238e8831bbb2c072afd962da9ef596dc3dfa7563":
                raise ValueError(f"Review changed fixture {name} before packaging")
        elif name in untracked and (
            path.parts[0] == "data"
            or path.suffix not in {".md", ".ts", ".tsx", ".css", ".py", ".html", ".mjs"}
        ):
            raise ValueError(f"Review untracked asset {name} before packaging")
        if not path.exists() and name in tracked:
            continue
        if path.parts[0] == "data" and (path.parts[1] not in {"shipped", "demo_packs"}):
            if git("diff", "--name-only", "HEAD", "--", name):
                raise ValueError(f"Review changed data file {name}")
        yield (
            name,
            reviewed if reviewed is not None else path.read_bytes(),
            0o755 if path.stat().st_mode & 0o111 else 0o644,
            name in untracked,
        )


def pack(target):
    if target.resolve().is_relative_to(Path.cwd()):
        raise ValueError("Choose a private directory outside the checkout")
    records = {}
    revision = git("rev-parse", "HEAD")
    with target.open("xb") as dest, ZipFile(dest, "w") as out:
        os.chmod(target, 0o600)
        for name, data, mode, local in source_files():
            info = ZipInfo(name)
            info.external_attr = mode << 16
            out.writestr(info, data)
            records[name] = dict(sha256=checksum(data), mode=mode, added=local)
        controls = {
            k: {p: records[p]["sha256"] for p in paths} for k, paths in CONTROLS.items()
        }
        manifest = dict(
            schema=1,
            base=revision,
            files=records,
            controls=controls,
            scope="source only; provision secrets and restore matched tenant state separately",
        )
        out.writestr(
            ZipInfo(MANIFEST),
            json.dumps(manifest, sort_keys=True, separators=(",", ":")),
        )
    with target.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def verify(target, expected, restore=None):
    with target.open("rb") as src:
        if hashlib.file_digest(src, "sha256").hexdigest() != expected:
            raise ValueError("Release checksum mismatch")
        src.seek(0)
        with ZipFile(src) as z:
            manifest = json.loads(z.read(MANIFEST))
            records = manifest["files"]
            if (
                sorted(z.namelist()) != sorted([*records, MANIFEST])
                or manifest["schema"] != 1
            ):
                raise ValueError("Release inventory mismatch")
            for name, record in records.items():
                safe(name)
                if checksum(z.read(name)) != record["sha256"] or record["mode"] not in (
                    0o644,
                    0o755,
                ):
                    raise ValueError(f"File mismatch {name}")
            for group, paths in CONTROLS.items():
                if manifest["controls"][group] != {
                    p: records[p]["sha256"] for p in paths
                }:
                    raise ValueError(f"Control mismatch {group}")
            if restore:
                restore.mkdir(mode=0o700)
                for name, record in records.items():
                    dest = restore / name
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with dest.open("xb") as stream:
                        stream.write(z.read(name))
                    dest.chmod(record["mode"])
            return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["pack", "verify", "restore"])
    parser.add_argument("archive", type=Path)
    parser.add_argument("--sha256")
    parser.add_argument("--into", type=Path)
    args = parser.parse_args()
    if args.action == "pack":
        print(pack(args.archive))
    else:
        if not args.sha256 or (args.action == "restore") != bool(args.into):
            parser.error("Supply --sha256 and use --into only for restore")
        release = verify(args.archive, args.sha256, args.into)
        print(release["base"], len(release["files"]), "files verified")
