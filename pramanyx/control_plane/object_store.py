"""Durable mirroring for vended storage — the Blob half of Invariant #2.

The upload architecture already has the right shape: the FILES under a vended
capability's root (data files, ``.meta.json`` sidecars, the tombstone) are the
durable truth, and the in-memory DuckDB rebuilds from them on every connect
(``LocalUploadConnection._reload_existing_files``). On a serverless deployment that
root sits under ``/tmp`` and vanishes with the instance — so this module mirrors it
against a durable object store:

- :func:`mirror_down` — before a connection rebuilds, fetch every remote object
  missing (or differing) locally. A cold instance re-materializes the workspace
  from Blob exactly as a warm one does from disk.
- :func:`mirror_up` — after a mutation, upload changed local files and delete
  remote strays. Deletions propagate because drops rewrite the TOMBSTONE (a local
  file that mirrors up) and remove data files (which become strays remotely).

Backend selection is by configuration, not code: ``BLOB_READ_WRITE_TOKEN`` present
(what Vercel injects when a Blob store is connected to the project) → the Vercel
Blob REST API over httpx; absent → both calls are no-ops and the local filesystem
is simply durable, which is what local/container deployments already have. The
same availability contract as every other seam: absence degrades, a configured
backend that fails RAISES from the operation (an outage is worth surfacing) — but
callers on the upload path wrap with tolerate(), because a failed mirror must not
take file ingestion down with it.
"""
from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path
from urllib.parse import quote

logger = logging.getLogger(__name__)

_BLOB_API = "https://blob.vercel-storage.com"
TOKEN_ENV = "BLOB_READ_WRITE_TOKEN"


def available() -> bool:
    """Whether a durable object store is configured for this process."""
    return bool(os.environ.get(TOKEN_ENV))


def _headers() -> dict:
    return {"Authorization": f"Bearer {os.environ[TOKEN_ENV]}"}


def _client():
    import httpx
    return httpx.Client(timeout=30.0)


def list_remote(prefix: str) -> dict[str, dict]:
    """Remote objects under ``prefix`` as {relative_path: {url, size}}."""
    if not available():
        return {}
    # Blob prefixes match strings. Always include the directory boundary, also
    # when deciding which objects are strays to delete after an upload.
    directory = prefix.rstrip("/") + "/"
    out: dict[str, dict] = {}
    cursor = None
    seen = set()
    with _client() as c:
        while True:
            params = {"prefix": directory, "limit": "1000"}
            if cursor:
                params["cursor"] = cursor
            r = c.get(_BLOB_API, params=params, headers=_headers())
            r.raise_for_status()
            body = r.json()
            if not isinstance(body.get("blobs"), list):
                raise ValueError("Incomplete upload listing")
            for b in body["blobs"]:
                key = b["pathname"]
                if not key.startswith(directory):
                    continue
                rel = key[len(directory):]
                if not rel or rel.endswith("/"):
                    continue
                if any(part in ("", ".", "..") for part in rel.split("/")) or rel in out:
                    raise ValueError("Invalid upload path")
                out[rel] = {"url": b["url"], "size": int(b.get("size", -1))}
            cursor = body.get("cursor")
            if not body.get("hasMore"):
                break
            if not cursor or cursor in seen:
                raise ValueError("Incomplete upload listing")
            seen.add(cursor)
    return out


def _download(client, meta):
    result = client.get(meta["url"], headers=_headers())
    result.raise_for_status()
    if result.status_code != 200 or (meta["size"] >= 0 and len(result.content) != meta["size"]):
        raise ValueError("Incomplete upload download")
    return result.content


def mirror_down(local_root: Path, prefix: str) -> int:
    """Stage a full read before changing local files or their schema sidecars."""
    if not available():
        return 0
    remote = list_remote(prefix)
    if not remote:
        return 0
    local_root.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=local_root.parent, prefix=".pull-") as tmp, _client() as c:
        updates = []
        for rel, meta in remote.items():
            dest = local_root / rel
            if not dest.resolve().is_relative_to(local_root.resolve()) or dest.is_symlink():
                raise ValueError("Invalid upload destination")
            content = _download(c, meta)
            if dest.is_file() and dest.stat().st_size == len(content) and dest.read_bytes() == content:
                continue
            staged = Path(tmp) / str(len(updates))
            staged.write_bytes(content)
            updates.append((staged, dest))
        published = []
        try:
            for staged, dest in updates:
                dest.parent.mkdir(parents=True, exist_ok=True)
                backup = staged.with_suffix(".old")
                if dest.exists():
                    backup.hardlink_to(dest)
                staged.replace(dest)
                published.append((dest, backup))
        except BaseException:
            for dest, backup in reversed(published):
                if backup.exists():
                    backup.replace(dest)
                else:
                    dest.unlink(missing_ok=True)
            raise
    n = len(updates)
    if n:
        logger.info("object_store: materialized %d object(s) under %s", n, local_root)
    return n


def mirror_up(local_root: Path, prefix: str) -> int:
    """Upload changed local files under ``local_root``; delete remote strays.
    Returns files uploaded + strays deleted. No-op without a configured store."""
    if not available():
        return 0
    remote = list_remote(prefix)
    local: dict[str, Path] = {}
    for p in local_root.rglob("*"):
        if p.is_symlink():
            raise ValueError("Upload storage cannot mirror symbolic links")
        if p.is_file():
            local[p.relative_to(local_root).as_posix()] = p
    n = 0
    with _client() as c:
        for rel, path in local.items():
            meta = remote.get(rel)
            data = path.read_bytes()
            if meta is not None and meta["size"] == len(data) and _download(c, meta) == data:
                continue
            r = c.put(
                f"{_BLOB_API}/{quote(prefix.rstrip('/'))}/{quote(rel)}",
                content=data,
                headers={**_headers(),
                         "x-add-random-suffix": "0",
                         "x-allow-overwrite": "1",
                         # The store is PRIVATE (uploads are tenant data; a public
                         # store is readable by anyone holding the unguessable URL).
                         # Header name is the SDK's own: x-vercel-blob-access.
                         "x-vercel-blob-access": "private"},
            )
            r.raise_for_status()
            n += 1
        strays = [meta["url"] for rel, meta in remote.items() if rel not in local]
        if strays:
            r = c.post(f"{_BLOB_API}/delete", json={"urls": strays}, headers=_headers())
            r.raise_for_status()
            n += len(strays)
    if n:
        logger.info("object_store: mirrored %d change(s) from %s", n, local_root)
    return n
