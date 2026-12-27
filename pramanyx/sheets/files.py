"""Where a sheet's files live: the file a person brought, its typed rows, and the projection everyone reads.

    <state dir>/sheets/<org>/
        <sheet id>/original.csv     the file as brought, never changed
        <sheet id>/source.parquet   its rows, typed by the kinds chosen at import, each with its file row as ``_row``
        _staged/<token>/<file>      a file brought and read, waiting to become a sheet (gone after a day)
        projection.duckdb           what the Sheets connection reads — rebuilt from the rest, so never backed up

Under the generated-state directory (``db.paths.state_dir``), so a test's redirected state dir moves it with every other
store, and Arc SV's backups copy it (all of it but the projection).
"""
from __future__ import annotations

import hashlib
import re
import shutil
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

#: A staged file older than this is removed the next time a file is staged.
STAGED_TTL_S = 24 * 3600

_TOKEN = re.compile(r"^[0-9a-f]{16}$")
_NAME_LIMIT = 80


def _org() -> str:
    from pramanyx.org.context import current_org_id
    return current_org_id() or "default"


def _safe(part: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", part or "")[:_NAME_LIMIT] or "_"


def root(org_id: str = "") -> Path:
    from pramanyx.db.paths import state_dir
    return state_dir() / "sheets" / _safe(org_id or _org())


def sheet_dir(sheet_id: str, org_id: str = "") -> Path:
    return root(org_id) / _safe(sheet_id)


def source_parquet(sheet_id: str, org_id: str = "") -> Path:
    return sheet_dir(sheet_id, org_id) / "source.parquet"


def projection_path(org_id: str = "") -> Path:
    return root(org_id) / "projection.duckdb"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def stage(data: bytes | Path, filename: str) -> str:
    """Keep a file a person brought until they make a sheet of it; its token. Copied, never moved: a file already
    uploaded to the Workspace stays where it was."""
    _sweep()
    token = uuid.uuid4().hex[:16]
    folder = root() / "_staged" / token
    folder.mkdir(parents=True, exist_ok=True)
    # The reader chooses its format from the staged suffix. Shorten only the
    # stem so a long upload name still opens with the original reader.
    name = Path(filename)
    suffix = name.suffix
    basename = name.name
    if len(basename) > _NAME_LIMIT and 0 < len(suffix) < _NAME_LIMIT:
        basename = name.stem[:_NAME_LIMIT - len(suffix)] + suffix
    target = folder / _safe(basename)
    if isinstance(data, Path):
        shutil.copyfile(data, target)
    else:
        target.write_bytes(data)
    return token


def staged(token: str) -> Path | None:
    """The staged file for a token, or None when there is none (never staged, or swept)."""
    if not _TOKEN.match(token or ""):
        return None
    folder = root() / "_staged" / token
    files = [f for f in folder.iterdir() if f.is_file()] if folder.is_dir() else []
    return files[0] if files else None


def unstage(token: str) -> None:
    if _TOKEN.match(token or ""):
        shutil.rmtree(root() / "_staged" / token, ignore_errors=True)


def _sweep() -> None:
    base = root() / "_staged"
    if not base.is_dir():
        return
    cutoff = time.time() - STAGED_TTL_S
    for folder in base.iterdir():
        try:
            if folder.is_dir() and folder.stat().st_mtime < cutoff:
                shutil.rmtree(folder, ignore_errors=True)
        except OSError as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "a staged file that cannot be read is swept next time", counter="sheets.staged_sweep")


def keep_original(sheet_id: str, path: Path) -> Path:
    """The file a sheet was made from, kept beside it as it was brought."""
    folder = sheet_dir(sheet_id)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"original{path.suffix.lower()}"
    shutil.copyfile(path, target)
    return target


def remove(sheet_id: str) -> None:
    """A removed sheet's files go — after its tombstone is written, never before."""
    shutil.rmtree(sheet_dir(sheet_id), ignore_errors=True)


def _workspace_uploads(wanted: tuple[str, str] | None = None) -> Iterator[tuple[Path, int]]:
    """Resolve picker entries by their exact on-disk names, including on case-insensitive volumes.

    Recheck upload deletion markers on each lookup. A surviving file or a stale
    picker selection alone does not establish that the upload is still present.
    """
    from pramanyx.connectors.file.local_upload import is_data_file
    from pramanyx.control_plane.vending import vend_storage
    from pramanyx.db.registry import WORKSPACE_ID
    from pramanyx.sheets.imports import READERS

    base = vend_storage(WORKSPACE_ID).root.resolve()
    if not base.is_dir():
        return
    for schema in sorted(base.iterdir()):
        if wanted is not None and schema.name != wanted[0]:
            continue
        if schema.name.startswith((".", "_")) or schema.is_symlink() or not schema.is_dir():
            continue
        for f in sorted(schema.iterdir()):
            if wanted is not None and f.name != wanted[1]:
                continue
            if f.suffix.lower() not in READERS or f.is_symlink() or not is_data_file(f):
                continue
            try:
                size = f.stat().st_size
            except OSError as exc:
                from pramanyx.kernel.errors import tolerate
                tolerate(exc, "an uploaded file that cannot be read is not offered", counter="sheets.uploads_list")
                continue
            yield f, size


def uploaded_files() -> list[dict]:
    """Files offered for starting a sheet, without building the Workspace database."""
    return [{"schema": path.parent.name, "file": path.name, "size": size} for path, size in _workspace_uploads()]


def upload_path(schema: str, filename: str) -> Path | None:
    """An existing picker entry. Never interpret either request field as a path."""
    return next((path for path, _ in _workspace_uploads((schema, filename))), None)
