"""Google Sheets connector for Pramanyx.

Reads one or more worksheets from a Google Spreadsheet into a local DuckDB
session so they can be queried like any other table.

DSN format:  gsheet://<spreadsheet_id>
Meta fields: {
    "spreadsheet_id": "1AbC...",     # or full /spreadsheets/d/<id>/ URL
    "sheets": "Sheet1,Sheet2",        # optional; comma-separated tab names
}

The sheet must be shared "Anyone with the link can view" — each worksheet is
fetched once through its public CSV (gviz) export endpoint and parsed locally
by DuckDB. No credentials are used; private sheets require OAuth, which
this connector intentionally does not claim to support.

Optional dep:
  uv pip install 'duckdb>=0.10.0'   (already a core Pramanyx dependency)
"""
from __future__ import annotations

import gzip
import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
import urllib.request
import weakref
from collections.abc import Callable
from contextlib import contextmanager
from http.client import HTTPResponse
from pathlib import Path
from urllib.parse import quote, urlencode

import duckdb

from pramanyx.connectors.base import Connector
from pramanyx.db.doors import through_door
from pramanyx.control_plane.contracts.execution import QueryResult
from pramanyx.kernel import cancellation

MAX_ROWS = 2000

logger = logging.getLogger(__name__)
_SHEET_TTL_SECONDS = 300
SHEET_HTTP_TIMEOUT_S = 10
_CACHE_DIR = Path(tempfile.gettempdir()) / "pramanyx_gsheets_v2"
_locks = weakref.WeakValueDictionary()
_registry = threading.Lock()


def _lock_for(path: Path):
    # Suggestions and prewarm start together. Only one of them downloads the
    # sheet. Independent spreadsheets need not wait on each other's network.
    with _registry:
        return _locks.setdefault(path, threading.Lock())


@contextmanager
def _snapshot_lock(path: Path):
    lock = _lock_for(path)
    if cancellation.current() is None:
        with lock:
            yield
        return
    cancellation.checkpoint()
    while not lock.acquire(timeout=0.05):
        cancellation.checkpoint()
    try:
        cancellation.checkpoint()
        yield
    finally:
        lock.release()


@contextmanager
def _publication_lock(path: Path):
    """Serialize just compare-and-replace across POSIX workers sharing a cache."""
    if os.name != "posix":
        # _snapshot_lock still serializes threads within this service.
        yield
        return
    import fcntl

    # The directory is stable across atomic renames. No stale lock files
    # survive a cancelled task or crash. Never hold this during network I/O.
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        cancellation.checkpoint()
        yield
    finally:
        os.close(fd)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _private_cache() -> bool:
    try:
        _CACHE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = _CACHE_DIR.lstat()
        if _CACHE_DIR.is_symlink() or not _CACHE_DIR.is_dir():
            return False
        return not hasattr(os, "getuid") or (info.st_uid == os.getuid() and info.st_mode & 0o077 == 0)
    except OSError:
        return False


def invalidate_sheet_cache(spreadsheet_id: str | None = None) -> None:
    """Drop snapshots, including those from a previous API process."""
    if not _private_cache():
        return
    prefix = "" if spreadsheet_id is None else _digest(spreadsheet_id) + "-"
    # Include a cold fetch that has started but has not published a file yet.
    with _registry:
        paths = {p for p in _locks if p.parent == _CACHE_DIR and p.name.startswith(prefix)}
    paths.update(_CACHE_DIR.glob(prefix + "*.duckdb"))
    for path in paths:
        with _lock_for(path):
            path.unlink(missing_ok=True)


class _CheckedReader:
    """Check both the wire and the decoded stream, even for highly compressed data."""
    def __init__(self, stream):
        self.stream = stream

    def read(self, size):
        cancellation.checkpoint()
        # A normal HTTP read may wait to fill the entire buffer while data
        # trickles in. Keep exact short reads for the gzip magic bytes.
        if size > 2 and isinstance(self.stream, (HTTPResponse, gzip.GzipFile)):
            chunk = self.stream.read1(size)
        else:
            chunk = self.stream.read(size)
        cancellation.checkpoint()
        return chunk


def _download_csv(url: str, dest: Path) -> None:
    # gviz dynamically generates an export. A remote CSV scan may ask Google
    # for it repeatedly (size probe, range reads, retries). Stream one GET.
    request = urllib.request.Request(url, headers={"Accept-Encoding": "gzip"})
    cancellation.checkpoint()
    with urllib.request.urlopen(request, timeout=SHEET_HTTP_TIMEOUT_S) as response:
        cancellation.checkpoint()
        if response.status != 200 or response.headers.get_content_type() != "text/csv":
            raise ValueError("Google did not return a CSV export. Check worksheet sharing.")
        with dest.open("wb") as out:
            wire = _CheckedReader(response)
            if response.headers.get("Content-Encoding", "").lower() == "gzip":
                with gzip.GzipFile(fileobj=wire, mode="rb") as decoded:
                    shutil.copyfileobj(_CheckedReader(decoded), out, length=128 * 1024)
            else:
                shutil.copyfileobj(wire, out, length=128 * 1024)
        if response.length:
            raise ValueError("Incomplete worksheet download.")


_ID_RE = re.compile(r"/spreadsheets/d/([a-zA-Z0-9-_]+)")


def extract_spreadsheet_id(raw: str) -> str:
    """The spreadsheet id out of an id-or-URL. Public: the intake lane's Sheets
    definitions mode (KI-3) extracts ids through the same reading this connector
    uses, so the two doors can never disagree about what counts as a sheet."""
    m = _ID_RE.search(raw)
    if m:
        return m.group(1)
    return raw.strip()


#: Internal alias, kept so the connector's own call sites read as before.
_extract_id = extract_spreadsheet_id


def _safe_table_name(sheet: str) -> str:
    name = re.sub(r"[^0-9a-zA-Z_]+", "_", sheet.strip().lower()).strip("_")
    return name or "sheet"


class GoogleSheetsConnector(Connector):
    connector_category = "api"
    dialect = "duckdb"
    # DE-1 — an in-memory DuckDB this connector fills itself is writable by construction; the door's checks are the
    # read-only boundary, said on every result's doors.
    engine_read_only = False

    def is_healthy(self) -> bool:
        # Pool idle time resets on each use. Snapshot age must not.
        return (self._snapshot is not None and self._snapshot == self._fresh_stamp()
                and self._handle_answers(self._duckdb))

    def __init__(
        self,
        dsn: str,
        schema_name: str | None = None,
        connection_id: str = "",
        meta: dict | None = None,
        *,
        refresh: bool = False,
        guard: Callable[[], None] | None = None,
    ) -> None:
        meta = meta or {}
        self._connection_id = connection_id
        self._schema_name = schema_name

        raw_id = meta.get("spreadsheet_id") or dsn.removeprefix("gsheet://")
        self._spreadsheet_id = _extract_id(raw_id)
        self._sheets = [s.strip() for s in str(meta.get("sheets", "")).split(",") if s.strip()]
        self._api_key = meta.get("api_key", "")

        self._load_errors: dict[str, str] = {}
        tabs = _digest(json.dumps(self._sheets))
        self._cache_path = _CACHE_DIR / f"{_digest(self._spreadsheet_id)}-{tabs}.duckdb"
        self._snapshot: int | None = None
        self._export_started: int | None = None
        with _snapshot_lock(self._cache_path):
            self._duckdb = duckdb.connect(":memory:")
            try:
                self._load_sheets(refresh=refresh, guard=guard)
                cancellation.checkpoint()
            except BaseException:
                # A failed constructor never reaches the pool's close path.
                self.close()
                raise

    def _export_url(self, sheet: str | None) -> str:
        base = f"https://docs.google.com/spreadsheets/d/{quote(self._spreadsheet_id, safe='')}/gviz/tq"
        params = {"tqx": "out:csv"}
        if sheet:
            params["sheet"] = sheet
        return f"{base}?{urlencode(params, safe=':')}"

    def _fresh_stamp(self) -> int | None:
        try:
            stamp = self._cache_path.stat().st_mtime_ns
        except OSError:
            return None
        age = time.time_ns() - stamp
        return stamp if 0 <= age < _SHEET_TTL_SECONDS * 1_000_000_000 else None

    def _load_from_cache(self, tables: list[str]) -> bool:
        try:
            path = str(self._cache_path).replace("'", "''")
            # A different worker may replace the file between stat and ATTACH.
            # Once attached, DuckDB holds that file through the entire copy.
            for _ in range(2):
                stamp = self._fresh_stamp()
                if stamp is None or self._cache_path.is_symlink():
                    return False
                self._duckdb.execute(f"ATTACH '{path}' AS _cache (READ_ONLY)")
                if self._fresh_stamp() == stamp:
                    break
                self._duckdb.execute("DETACH _cache")
                cancellation.checkpoint()
            else:
                return False
            for table in tables:
                cancellation.checkpoint()
                self._duckdb.execute(f'CREATE TABLE "{table}" AS SELECT * FROM _cache."{table}"')
            self._duckdb.execute("DETACH _cache")
            self._snapshot = stamp
            return True
        except duckdb.Error:
            cancellation.checkpoint()
            # Never mix tables from a damaged snapshot with live responses.
            self._duckdb.close()
            self._duckdb = duckdb.connect(":memory:")
            return False

    def _save_to_cache(self, tables: list[str], started: int, *, guard=None) -> None:
        try:
            with tempfile.TemporaryDirectory(dir=_CACHE_DIR) as tmp:
                path = Path(tmp) / "snapshot.duckdb"
                quoted = str(path).replace("'", "''")
                self._duckdb.execute(f"ATTACH '{quoted}' AS _cache")
                try:
                    for table in tables:
                        cancellation.checkpoint()
                        self._duckdb.execute(f'CREATE TABLE _cache."{table}" AS SELECT * FROM "{table}"')
                finally:
                    self._duckdb.execute("DETACH _cache")
                os.utime(path, ns=(started, started))
                cancellation.checkpoint()
                # A slower export in another worker must not roll back a
                # newer snapshot or label its old in-memory rows with that time.
                with _publication_lock(self._cache_path):
                    current = self._fresh_stamp()
                    if current is not None and current >= started:
                        return
                    if guard:
                        guard()
                    os.replace(path, self._cache_path)
                    self._snapshot = self._fresh_stamp()
        except (OSError, duckdb.Error):
            logger.warning("Could not cache the Google Sheets snapshot", exc_info=True)

    def _load_sheets(self, *, refresh: bool, guard=None) -> None:
        cancellation.checkpoint()
        begin = time.monotonic()
        targets = self._sheets or [""]  # empty string = first/default sheet
        tables = [_safe_table_name(sheet) if sheet else "sheet1" for sheet in targets]
        cacheable = _private_cache()
        if cacheable and not refresh and self._load_from_cache(tables):
            logger.info("Sheets snapshot restored (%d tabs) in %.3fs", len(tables), time.monotonic() - begin)
            return

        started = time.time_ns()
        self._export_started = started
        for sheet, table in zip(targets, tables):
            cancellation.checkpoint()
            if guard:
                guard()
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    path = Path(tmp) / "sheet.csv"
                    _download_csv(self._export_url(sheet or None), path)
                    cancellation.checkpoint()
                    self._duckdb.execute(
                        f'CREATE TABLE "{table}" AS '
                        "SELECT * FROM read_csv_auto(?, header=true, all_varchar=false)", [str(path)]
                    )
            except Exception as exc:
                cancellation.checkpoint()
                self._load_errors[table] = str(exc)[:300]
            if guard:
                guard()
        # Preserve partial-load diagnostics. A later attempt should retry the
        # missing sheet instead of silently treating the others as complete.
        cancellation.checkpoint()
        if cacheable and not self._load_errors:
            self._save_to_cache(tables, started, guard=guard)
        logger.info("Sheets export finished (%d tabs, %d failed) in %.3fs",
                    len(tables), len(self._load_errors), time.monotonic() - begin)

    param_style = "duckdb"

    def _read_exception(self, exc: Exception) -> Exception:
        # DuckDB suggests unrelated system tables when no worksheet was loaded.
        # Preserve real SQL errors and never return a provider URL or diagnostic.
        if (isinstance(exc, duckdb.CatalogException) and "Table with name" in str(exc)
                and self._load_errors and len(self._load_errors) == (len(self._sheets) or 1)):
            return ConnectionError("Google Sheets could not load any worksheets. Check access and retry.")
        return exc

    def _bind_execute(self, sql: str, params: dict):
        self._duckdb.execute(sql, params)
        cols = [d[0] for d in self._duckdb.description] if self._duckdb.description else []
        return cols, self._duckdb.fetchall()

    def execute(self, hypothesis_id: str, sql: str, *, sql_dialect: str | None = None, internal: bool = False) -> QueryResult:
        return through_door(self, sql, sql_dialect, lambda statement: self._duckdb_read(self._duckdb, hypothesis_id, statement, MAX_ROWS), internal=internal)

    def execute_bounded(self, hypothesis_id: str, sql: str, max_rows: int, *,
                        sql_dialect: str | None = None, internal: bool = False) -> QueryResult:
        """Up to ``max_rows`` rows — the cross-source reads and key measurements read past MAX_ROWS."""
        return through_door(self, sql, sql_dialect, lambda statement: self._duckdb_read(self._duckdb, hypothesis_id, statement, max(1, max_rows)), internal=internal)

    def dry_run(self, sql: str) -> tuple[bool, str]:
        try:
            self._duckdb.execute(f"EXPLAIN {sql.rstrip(';')}")
            return True, ""
        except Exception as e:
            return False, str(self._read_exception(e))

    def get_schema(self) -> str:
        # The scheduler ignores job return values. Never publish a partial schema or let a
        # failed download look like a successfully profiled empty spreadsheet. Keep raw
        # transport exceptions (which can contain credentials) out of job diagnostics.
        if self._load_errors:
            failed = len(self._load_errors)
            total = len(self._sheets) or 1
            if failed == total:
                raise RuntimeError("Google Sheets could not load any worksheets. Check access and retry.")
            raise RuntimeError(f"Google Sheets loaded only {total - failed} of {total} worksheets. "
                               "Check worksheet names and access, then retry.")
        # Canonical Pramanyx schema format: `TABLE: name  (N rows)` followed by
        # 2-space-indented `  col  TYPE` lines. This is what build_rich_schema,
        # the schema-linker and the data catalog all parse — emitting the older
        # bracketed one-liner would hide every column from those layers.
        lines: list[str] = []
        try:
            self._duckdb.execute(
                "SELECT table_name, column_name, data_type "
                "FROM INFORMATION_SCHEMA.COLUMNS "
                "ORDER BY table_name, ordinal_position"
            )
            rows = self._duckdb.fetchall()
            from collections import OrderedDict
            table_cols: "OrderedDict[str, list[tuple[str, str]]]" = OrderedDict()
            for tname, col, dtype in rows:
                table_cols.setdefault(tname, []).append((col, dtype))
            for tname, cols in table_cols.items():
                try:
                    self._duckdb.execute(f'SELECT COUNT(*) FROM "{tname}"')
                    n = int(self._duckdb.fetchone()[0])
                except Exception:
                    n = 0
                lines.append(f"TABLE: {tname}  ({n:,} rows)")
                # A2: show what each column holds, not just its type.
                from pramanyx.db.schema_render import column_head_samples
                def _run(sql):
                    self._duckdb.execute(sql)
                    return self._duckdb.fetchall()
                samples = column_head_samples(
                    _run, '"' + tname.replace('"', '""') + '"', [c for c, _ in cols])
                for col, dtype in cols:
                    lines.append(f"  {col}  {dtype}" + samples.get(col, ""))
                lines.append("")
        except Exception as e:
            raise RuntimeError("Google Sheets could not read the worksheet schema.") from e
        return "\n".join(lines).strip() or "(no worksheets loaded)"

    def raw_execute(self, sql: str) -> tuple[list[str], list, list[str]]:
        """Run a raw query bypassing the SELECT-only validator — for metadata
        (DESCRIBE/PRAGMA) used by the catalog + columns endpoints."""
        self._duckdb.execute(sql)
        rows = self._duckdb.fetchall()
        desc = self._duckdb.description or []
        columns = [d[0] for d in desc]
        types = [str(d[1]) if len(d) > 1 and d[1] is not None else "" for d in desc]
        return columns, rows, types

    @property
    def sheet_cache_identity(self) -> tuple[Path, int | None]:
        """The exact on-disk export backing this handle, shared across connection IDs."""
        return self._cache_path, self._snapshot

    @property
    def sheet_snapshot_at(self) -> str | None:
        """Start of the complete export used here, including after a cache reopen."""
        from datetime import datetime, timezone
        stamp = self._snapshot or self._export_started
        if self._load_errors or stamp is None:
            return None
        return datetime.fromtimestamp(stamp / 1_000_000_000, timezone.utc).isoformat()

    def readiness_check(self) -> tuple[bool, str]:
        from datetime import datetime, timezone

        if self._load_errors:
            return False, "Incomplete spreadsheet. Check access and worksheet names, then retry."
        if not self.get_schema().strip():
            return False, "No worksheet schema available."
        if self._snapshot is None:
            return True, "Worksheet columns visible in memory. Snapshot time unavailable"
        at = datetime.fromtimestamp(self._snapshot / 1_000_000_000, timezone.utc)
        return True, f"Worksheet columns visible in snapshot from {at:%Y-%m-%d %H:%M UTC}"

    def test(self) -> tuple[bool, str]:
        try:
            self._duckdb.execute("SELECT table_name FROM INFORMATION_SCHEMA.TABLES")
            tables = [r[0] for r in self._duckdb.fetchall()]
            if not tables:
                if self._load_errors:
                    detail = "; ".join(f"{k}: {v}" for k, v in
                                       list(self._load_errors.items())[:3])
                    return False, f"No worksheets could be loaded — {detail}"
                return False, (
                    "No worksheets could be loaded. Check the spreadsheet is shared "
                    "as 'anyone with the link can view' and the sheet names are correct."
                )
            msg = f"Loaded {len(tables)} worksheet(s): {', '.join(tables)}"
            failed = list(self._load_errors)
            if failed:
                msg += f" ({len(failed)} sheet(s) failed: {', '.join(failed)})"
            return True, msg
        except Exception as e:
            return False, str(e)

    def close(self) -> None:
        try:
            self._duckdb.close()
        except Exception:
            pass
