"""Local file upload connector — CSV, Parquet, Excel materialized into DuckDB.

Excel can use openpyxl offline. DuckDB materializes each source.

DSN:   local://  (sentinel; storage is vended by the control plane, tenant-scoped)

Storage layout (tenant-pathed, schema-aware)::

    data/uploads/{org_id}/{connection_id}/
        main/                       # default schema
            sales.csv
            sales.csv.import.json   # {"table_name","schema","column_types"}
        finance/
            ledger.parquet

The {org_id} segment is resolved via pramanyx.control_plane.vending.vend_storage (§5.1);
this connector never joins the upload root directly.
            ledger.parquet.import.json

Each *schema* is a sub-directory; each data file becomes one table inside that
schema. A sidecar ``*.import.json`` records the chosen table name and any
per-column type overrides so the in-memory DuckDB can be rebuilt identically on
every request (the connector is constructed fresh per request and reloads from
disk).

Typical use::

    conn = LocalUploadConnection(dsn="local://", connection_id="workspace")
    info = conn.analyze_file(Path("/tmp/sales.csv"))      # preview + type hints
    conn.ingest_file(Path("/tmp/sales.csv"),
                     table_name="sales", schema="finance",
                     column_types={"id": "BIGINT", "ts": "TIMESTAMP"})
    conn.execute("inv1", "SELECT * FROM finance.sales LIMIT 10")
"""
from __future__ import annotations

import json
import logging
import re
import threading
import shutil
import tempfile
from contextlib import closing, contextmanager, nullcontext
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
from uuid import uuid4

import duckdb
from pramanyx.db.duckdb_ext import prepare_extensions

from pramanyx.db.single_flight import single_flight_build
from pramanyx.connectors.base import Connector
from pramanyx.connectors.file.excel import workbook_source
from pramanyx.db.doors import through_door
from pramanyx.db.errors import classify_error
from pramanyx.control_plane.contracts.execution import QueryResult
from pramanyx.control_plane.vending import STORAGE_ROOT, vend_storage
# Numbers stored as text ('₹1,099', '64%', '24,269') are re-typed at ingest. The
# detection primitives are shared with the runtime trust gate — see
# pramanyx.sql.numeric_text for why this matters and how the shape gate stays safe.
from pramanyx.sql.numeric_text import (
    COSTUME_CAST_TYPES as _COSTUME_CAST_TYPES,
    costume_clean_sql as _costume_clean_sql,
    costume_kind as _costume_kind,
    detect_costume as _detect_costume,
)

logger = logging.getLogger(__name__)

MAX_ROWS = 2000
# The managed-storage root; single source of truth lives in the vending seam.
# Paths are resolved per-connection via vend_storage() (tenant-scoped), not by
# joining this directly — kept as an alias for back-compat callers.
_UPLOAD_ROOT = STORAGE_ROOT
DEFAULT_SCHEMA = "main"

# A removed-seed tombstone: seed schemas/tables are re-materialized on every connector
# construction, so deleting one only sticks if we persist that it was removed and skip it on
# the next re-seed. Lives in the connection's upload dir alongside the user files.
_TOMBSTONE_FILE = "_removed_seeds.json"

# Serializes ATTACH/DETACH of the shared seed file. The connector is constructed
# fresh per request, so without this two concurrent requests race on the same
# samples.duckdb and one silently materializes nothing (missing-sample-data bug).
_SEED_LOCK = threading.Lock()

_SUPPORTED_EXTENSIONS = {
    ".csv":     "read_csv_auto",
    ".tsv":     "read_csv_auto",
    ".parquet": "read_parquet",
    ".parq":    "read_parquet",
    # `read_excel` does not exist — the function DuckDB ships in its `excel`
    # extension is `read_xlsx`. Every spreadsheet upload failed on
    # "Table Function with name read_excel does not exist", which the API then
    # reported as a bare "Analyze failed".
    ".xlsx":    "read_xlsx",
    ".xls":     "read_xlsx",
    ".json":    "read_json_auto",
}

# DuckDB reads UTF-8 and refuses anything else with "Invalid unicode (byte sequence
# mismatch) detected. This file is not utf-8 encoded", and a CSV exported from Excel
# on Windows is cp1252 — one accented character was enough to fail an upload.
#
# `latin-1` is DuckDB's name for the single-byte Western European family and decodes
# cp1252/ISO-8859-1 bytes; DuckDB rejects both of THOSE as encoding names, so do not
# "fix" this by adding them.
#
# The fallback CANNOT be an ordered try-list, which is what this was first written as.
# latin-1 maps every one of the 256 byte values to a character, so it never raises —
# it "succeeds" on a UTF-16 file and yields column names like `ÿþi\x00d\x00`. Trying
# encodings in turn therefore cannot distinguish them; the BOM can, and it is exactly
# what UTF-16 writers emit for this purpose.
_UTF16_BOMS = (b"\xff\xfe", b"\xfe\xff")

_NOT_UTF8 = "not utf-8 encoded"


def _fallback_encoding(path: Path) -> str:
    """The encoding to retry a non-UTF-8 CSV with."""
    try:
        with path.open("rb") as fh:
            head = fh.read(2)
    except OSError:
        return "latin-1"
    return "utf-16" if head in _UTF16_BOMS else "latin-1"


#: Public: the sheets read a file the way this door does (`pramanyx/sheets/imports.py`).
fallback_encoding = _fallback_encoding


def _quote(path: Path) -> str:
    return path.as_posix().replace("'", "''")


def _reader_expr(path: Path, *, encoding: str | None = None) -> str:
    """The DuckDB table-function call that reads `path`."""
    reader = _SUPPORTED_EXTENSIONS.get(path.suffix.lower(), "read_csv_auto")
    if encoding and reader == "read_csv_auto":
        return f"read_csv('{_quote(path)}', encoding='{encoding}')"
    return f"{reader}('{_quote(path)}')"


def _ensure_excel_extension(con) -> None:
    """Load DuckDB's `excel` extension, which is where `read_xlsx` lives.

    Best-effort: a machine with no extension repository access still reads every
    other format, and the spreadsheet path fails with DuckDB's own message rather
    than an import error from here.
    """
    prepare_extensions(con)
    try:
        con.execute("INSTALL excel")
    except Exception:
        logger.debug("duckdb excel extension install skipped", exc_info=True)
    try:
        con.execute("LOAD excel")
    except Exception:
        logger.debug("duckdb excel extension load failed", exc_info=True)


#: Public: the sheets read a workbook the way this door does (`pramanyx/sheets/imports.py`).
ensure_excel_extension = _ensure_excel_extension


#: Source path and file revision → the UTF-8 copy already produced for it.
#
# The cache is the whole point, not an optimisation. This connector is constructed
# fresh on every connection open and re-reads every uploaded file, so an uncached
# transcode re-encodes each non-UTF-8 file EVERY time — for a 96 MB CSV that is a
# ~96 MB write per open, into a new temp directory nobody deletes. Thirty-four of
# them (2.7 GB) accumulated before this was caught, and the API died with them.
_TRANSCODE_CACHE: dict[tuple[str, int, int, int, int], Path] = {}
_TRANSCODE_LOCK = threading.Lock()
_TRANSCODE_DIR: tempfile.TemporaryDirectory | None = None

#: connection id → (signature it was built from, the materialized DuckDB).
#
# One entry per connection, replaced when the signature changes. Not an LRU: there is
# exactly one workspace per connection, so this holds as many databases as there are
# upload-backed connections, and a stale one is dropped the moment its files change.
_BASE_DBS: dict[str, tuple[tuple, "duckdb.DuckDBPyConnection"]] = {}
_BASE_LOCK = threading.Lock()
# Bound lock count independently of the number of tenants. Serialize publication
# with opens of the same workspace, without blocking unrelated readers globally.
_UPLOAD_LOCKS = tuple(threading.RLock() for _ in range(64))


def _upload_mutation(method):
    """Independent handles must merge deletions against the current on-disk intent."""
    @wraps(method)
    def mutate(self, *args, **kwargs):
        with _UPLOAD_LOCKS[hash(self._upload_dir) % len(_UPLOAD_LOCKS)]:
            self._removed_seed_schemas, self._removed_seed_tables = self._load_tombstone()
            return method(self, *args, **kwargs)
    return mutate


def _shared_base(conn_id: str, upload_dir: Path, signature: tuple, *, build):
    """The materialized database for this connection, building it only when the
    files it was built from have changed.

    The lock is held ACROSS the build, deliberately. Two connections opening at once
    on a cold cache would otherwise both materialize the whole workspace — the exact
    duplicated work this exists to remove — and the second would then evict the
    first's database while cursors were still reading from it. Serializing means the
    second waits for a build it can use.

    A SUPERSEDED DATABASE IS RELEASED, NEVER CLOSED
    ------------------------------------------------
    This used to call `stale.close()`, on the reasoning that "DuckDB keeps the
    database alive while a cursor references it, so a request already mid-flight is
    not pulled out from under". The first half is true. The conclusion is not:
    closing the parent invalidates its cursors immediately, whoever is using them.

    Measured directly — one reader thread, one `close()` from another:

        close the parent while a cursor reads  →  SIGSEGV (or a raised Error;
                                                  it is a race, so it varies)
        drop the last reference instead        →  the reader never notices

    Both crash modes were seen in CI on the same day: a SIGSEGV and a SIGABRT, each
    with one thread inside `close()` and another inside `execute`. Intermittent
    precisely because it needs the close to land mid-query. A dead interpreter takes
    the whole process with it, which on serverless is every route at once.

    Dropping the reference is enough, and is what the original comment believed
    closing would do: the cursor holds the database open, so it stays valid until the
    last one goes, and is then collected. Verified in isolation — a cursor whose
    parent is unreferenced and garbage-collected keeps reading correctly.
    """
    with _BASE_LOCK:
        cached = _BASE_DBS.get(conn_id)
        if cached is not None and cached[0] == signature:
            return cached[1]
        con = build()
        # Replacing the entry drops this dict's reference to the superseded database.
        # That is the whole eviction: no `close()`, because live cursors are still
        # reading from it and closing would invalidate them under load.
        _BASE_DBS[conn_id] = (signature, con)
    return con


def evict_base(conn_id: str) -> bool:
    """Drop a connection's materialized database. Returns whether one was held.

    Released rather than closed, for the same reason as `_shared_base`: an evict can
    land while another thread is mid-query on a cursor, and closing the parent
    invalidates that cursor immediately. Popping the entry is the eviction — the next
    open builds a fresh database, and this one lives exactly as long as the cursors
    still reading it.
    """
    with _BASE_LOCK:
        return _BASE_DBS.pop(conn_id, None) is not None


def _transcode_to_utf8(path: Path) -> Path | None:
    """A UTF-8 copy of `path`, or None if it could not be produced.

    The last resort, and the only one that cannot be defeated by the file. DuckDB's
    `encoding=` accepts a short list of names and still parses the bytes itself, so a
    file it dislikes for any reason stays unreadable. Decoding in Python does not
    have that problem: cp1252 with `errors="replace"` maps every byte sequence to
    SOMETHING, so the read always succeeds and at worst a few undecodable characters
    become U+FFFD — visible in the preview, and far better than refusing the upload.

    cp1252 rather than latin-1 because it is the encoding Excel on Windows actually
    writes, and it decodes the 0x80-0x9F range (curly quotes, en dashes, €) that
    latin-1 maps to control characters — the range the file that prompted this
    actually contains.

    Keyed on file identity and revision so an edited or replaced file transcodes again
    rather than serving a stale copy, and written under ONE directory per process so
    the copies are findable and bounded instead of scattered across /tmp.
    """
    import codecs
    import tempfile

    try:
        stat = path.stat()
    except OSError:
        return None
    key = (str(path.resolve()), stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)

    with _TRANSCODE_LOCK:
        cached = _TRANSCODE_CACHE.get(key)
        if cached is not None and cached.exists():
            return cached

    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if raw.startswith(codecs.BOM_UTF16_LE) or raw.startswith(codecs.BOM_UTF16_BE):
        text = raw.decode("utf-16", errors="replace")
    else:
        text = raw.decode("cp1252", errors="replace")

    # Transcodes contain the entire upload. Keep them in a private process
    # directory with automatic cleanup and publish only the completed copy.
    global _TRANSCODE_DIR
    with _TRANSCODE_LOCK:
        cached = _TRANSCODE_CACHE.get(key)
        if cached is not None and cached.exists():
            return cached
        try:
            if _TRANSCODE_DIR is None:
                _TRANSCODE_DIR = tempfile.TemporaryDirectory(prefix="pramanyx-utf8-")
            out = Path(tempfile.mkdtemp(dir=_TRANSCODE_DIR.name)) / path.name
            out.write_text(text, encoding="utf-8")
        except OSError:
            logger.debug("utf-8 transcode could not be written", exc_info=True)
            return None
        _TRANSCODE_CACHE[key] = out
    logger.info("%s: transcoded to UTF-8 once (%.1f MB) — cached for reuse",
                path.name, stat.st_size / 1_048_576)
    return out


def readable_source(con, path: Path) -> str:
    """A reader expression that actually opens this file on `con`.

    Spreadsheets need an extension loaded first. For CSVs the encoding is only
    knowable by trying, because DuckDB decides while parsing, so this escalates:

      1. read it as-is (UTF-8, the overwhelmingly common case),
      2. re-read with DuckDB's own `encoding=`, chosen by BOM,
      3. transcode to UTF-8 ourselves and read that.

    Step 3 exists because step 2 is not guaranteed. A real 53-column export failed at
    BOTH 1 and 2 while a synthetic file of the same shape passed, and the failure was
    invisible: the old code discarded the fallback's error and re-reported the
    original UTF-8 one, so the logs said the retry had never been tried. Whatever that
    file did, decoding it in Python cannot fail — and if it somehow does, the message
    now names every attempt instead of only the first.

    Anything failing for a reason OTHER than encoding is re-raised untouched, so a
    genuinely broken file still reports what is wrong with it.
    """
    if path.suffix.lower() in (".xlsx", ".xls"):
        _ensure_excel_extension(con)
        return _reader_expr(path)

    src = _reader_expr(path)
    if path.suffix.lower() not in (".csv", ".tsv"):
        return src
    try:
        con.execute(f"SELECT * FROM {src} LIMIT 1").fetchall()
        return src
    except Exception as exc:
        if _NOT_UTF8 not in str(exc).lower():
            raise           # a genuinely broken file keeps its own error
        first_error = exc

    enc = _fallback_encoding(path)
    candidate = _reader_expr(path, encoding=enc)
    try:
        con.execute(f"SELECT * FROM {candidate} LIMIT 1").fetchall()
        logger.info("%s is not UTF-8; reading it as %s", path.name, enc)
        return candidate
    except Exception as retry_error:
        logger.info("%s: encoding=%s did not work either (%s) — transcoding",
                    path.name, enc, str(retry_error)[:200])

    utf8_copy = _transcode_to_utf8(path)
    if utf8_copy is not None:
        transcoded = _reader_expr(utf8_copy)
        try:
            con.execute(f"SELECT * FROM {transcoded} LIMIT 1").fetchall()
            logger.info("%s: read via a UTF-8 transcode", path.name)
            return transcoded
        except Exception as transcode_error:
            raise RuntimeError(
                f"{path.name} could not be read as UTF-8, as {enc}, or after "
                f"transcoding to UTF-8. Original error: {first_error}. "
                f"After transcoding: {transcode_error}"
            ) from transcode_error
    return src              # transcode unavailable — surface DuckDB's own message

# ── Text that must stay text (DE-5's hygiene, ROADMAP §3.51) ──
#
# Measured on DuckDB 1.5.2: the CSV sniffer types a column of integers too large for BIGINT
# as DOUBLE, and a DOUBLE holds 15–17 significant digits — a 23-digit id arrives as
# 1.2345678901234568e+22, two distinct ids become one value, and no cast after the read can
# bring the digits back, because the text is gone at the reader. The sniffer also keeps
# `02134` as text but reads `-00042` as the BIGINT -42. So a column is read as TEXT, by the
# reader's own `types=` option, when its raw text says a number would mangle it: every value
# an integer literal in a column the sniffer typed DOUBLE (overflow is the only reason it
# did), or any value with a leading zero. The same option carries a column pinned or
# overridden to VARCHAR, so "keep this as text" means the file's text, not the parsed value
# cast back to a string. Parquet and JSON carry their own types and are left alone.
_INT_LITERAL_RE = r"^[-+]?[0-9]+$"
_LEADING_ZERO_RE = r"^[-+]?0[0-9]"
_CSV_READER_RE = re.compile(r"^read_csv(_auto)?\(.*\)$", re.S)
_FLOAT_TYPES = {"DOUBLE", "FLOAT", "REAL"}
_INT_TYPES = {"BIGINT", "INTEGER", "SMALLINT", "TINYINT", "HUGEINT",
              "UBIGINT", "UINTEGER", "USMALLINT", "UTINYINT"}


def _is_csv_reader(src: str) -> bool:
    return bool(_CSV_READER_RE.match(src.strip()))


def _reader_with(src: str, option: str) -> str:
    """A `read_csv(...)` expression with one more named option."""
    return src.strip()[:-1] + f", {option})"


def with_text_columns(src: str, columns) -> str:
    """The CSV reader expression with these columns read as VARCHAR — the text in the file.
    A non-CSV reader, or no columns, comes back unchanged."""
    cols = sorted({str(c) for c in columns})
    if not cols or not _is_csv_reader(src):
        return src
    spec = ", ".join(f"'{c.replace(chr(39), chr(39) * 2)}':'VARCHAR'" for c in cols)
    return _reader_with(src, f"types={{{spec}}}")


def text_only_columns(con, src: str) -> dict[str, str]:
    """``{column: reason}`` for the numeric-sniffed columns of a CSV whose raw text a number
    would mangle — ``"leading zeros"`` or ``"integers beyond BIGINT"``. Empty for a non-CSV
    reader, and on any failure, when the sniffer's types stand as before."""
    if not _is_csv_reader(src):
        return {}
    try:
        desc = con.execute(f"DESCRIBE SELECT * FROM {src}").fetchall()
    except Exception:
        return {}
    numeric = [(str(r[0]), str(r[1]).upper().split("(")[0]) for r in desc
               if str(r[1]).upper().split("(")[0] in _FLOAT_TYPES | _INT_TYPES]
    if not numeric:
        return {}
    raw = _reader_with(src, "all_varchar=true")
    probes = []
    for i, (name, _t) in enumerate(numeric):
        c = name.replace('"', '""')
        probes.append(
            f'count(*) FILTER (WHERE "{c}" IS NOT NULL AND trim("{c}") <> \'\') AS n{i}, '
            f'count(*) FILTER (WHERE regexp_matches(trim("{c}"), \'{_INT_LITERAL_RE}\')) AS i{i}, '
            f'count(*) FILTER (WHERE regexp_matches(trim("{c}"), \'{_LEADING_ZERO_RE}\')) AS z{i}'
        )
    try:
        res = con.execute(f"SELECT {', '.join(probes)} FROM {raw}").fetchone()
    except Exception:
        return {}
    out: dict[str, str] = {}
    for i, (name, t) in enumerate(numeric):
        nn, ints, zeros = (res[3 * i] or 0), (res[3 * i + 1] or 0), (res[3 * i + 2] or 0)
        if not nn:
            continue
        if zeros:
            out[name] = "leading zeros"
        elif t in _FLOAT_TYPES and ints == nn:
            out[name] = "integers beyond BIGINT"
    return out


def text_safe_source(con, path: Path, pinned_text=()) -> tuple[str, dict[str, str]]:
    """`readable_source`, then every column that must stay text read as text. Returns the
    reader expression and ``{column: reason}`` for the columns it protected on its own; the
    pinned ones are the caller's decision and are not repeated."""
    src = readable_source(con, path)
    kept = text_only_columns(con, src)
    return with_text_columns(src, set(kept) | set(pinned_text)), kept


# Allow-list of cast targets we let the UI request (prevents SQL injection via
# the column_types map — values are interpolated into CREATE TABLE ... AS).
_ALLOWED_CAST_TYPES = {
    "BIGINT", "INTEGER", "DOUBLE", "DECIMAL", "VARCHAR",
    "BOOLEAN", "DATE", "TIMESTAMP", "TIME",
}

# Tighter types we probe for, in preference order, when a column is VARCHAR.
_PROBE_TYPES = ["BIGINT", "DOUBLE", "BOOLEAN", "DATE", "TIMESTAMP"]


# DuckDB scalar types we'll TRY_CAST to when reproducing a pinned schema contract
# on reload. Complex types (STRUCT/LIST/MAP/UNION) are deliberately excluded so a
# parquet/JSON column with a nested type passes through untouched — those formats
# carry their own schema and are already deterministic, and their type strings
# contain nested identifiers we must never interpolate into SQL.
_PINNABLE_BASE_TYPES = {
    "BIGINT", "INTEGER", "SMALLINT", "TINYINT", "HUGEINT",
    "UBIGINT", "UINTEGER", "USMALLINT", "UTINYINT", "UHUGEINT",
    "DOUBLE", "FLOAT", "REAL", "DECIMAL", "NUMERIC",
    "VARCHAR", "TEXT", "STRING", "CHAR", "BLOB",
    "BOOLEAN", "BOOL", "DATE", "TIME", "TIMESTAMP",
    "TIMESTAMP WITH TIME ZONE", "TIMESTAMP_S", "TIMESTAMP_MS",
    "TIMESTAMP_NS", "TIME WITH TIME ZONE", "UUID", "INTERVAL", "JSON",
}

# A bare scalar type name plus an optional numeric precision — e.g. BIGINT,
# VARCHAR, DECIMAL(18,3), TIMESTAMP WITH TIME ZONE. Anything with quotes, letters
# inside parens, or nested parens (STRUCT(a INT), col[]) fails to match and is
# passed through rather than cast. Defence in depth: contract types come from
# DuckDB's own DESCRIBE, not user input, but interpolation stays allow-listed.
_PINNABLE_TYPE_RE = re.compile(r"^[A-Z][A-Z0-9 ]*(\(\s*\d+\s*(,\s*\d+\s*)?\))?$")

_SIDECAR_SUFFIX = ".import.json"


def _is_pinnable_type(t: str) -> bool:
    """True when ``t`` is a DuckDB scalar type safe to reproduce via TRY_CAST on reload."""
    s = str(t).strip().upper()
    if not _PINNABLE_TYPE_RE.match(s):
        return False
    return s.split("(", 1)[0].strip() in _PINNABLE_BASE_TYPES


def _is_data_file(f: Path) -> bool:
    """A real uploaded data file — not a sidecar config, and a supported type."""
    return (
        f.is_file()
        and not f.name.casefold().endswith(_SIDECAR_SUFFIX)
        and f.suffix.lower() in _SUPPORTED_EXTENSIONS
    )


def _removed_uploads(root: Path) -> tuple[set, set]:
    """Read the same deletion markers for reload, catalog and the Sheets picker."""
    try:
        marker = root / _TOMBSTONE_FILE
        if marker.exists():
            data = json.loads(marker.read_text())
            return set(data.get("schemas") or []), set(data.get("tables") or [])
    except Exception:
        logger.debug("Upload tombstone unreadable; treating as empty", exc_info=True)
    return set(), set()


def is_data_file(f: Path) -> bool:
    """An upload offered to Sheets, including the table name chosen at import.

    A restored file may survive a deletion. Internal storage maintenance still
    uses _is_data_file to find those bytes without exposing them in the picker.
    """
    root = f.parent.parent
    with _UPLOAD_LOCKS[hash(root) % len(_UPLOAD_LOCKS)]:
        if not _is_data_file(f):
            return False
        schemas, tables = _removed_uploads(root)
        schema = f.parent.name
        if schema in schemas:
            return False
        if not tables:
            return True
        table = LocalUploadConnection._read_sidecar(f).get("table_name") or _safe_ident(f.stem)
        return f"{schema}.{table}" not in tables


def _safe_ident(name: str, fallback: str = "table") -> str:
    """Sanitize an arbitrary string into a safe lowercase SQL identifier."""
    s = re.sub(r"[^0-9a-zA-Z_]", "_", (name or "").strip()).lower()
    s = re.sub(r"_+", "_", s).strip("_")
    if not s or not re.match(r"[a-z_]", s[0]):
        s = f"{fallback}_{s}" if s else fallback
    return s[:63]


def _storage_prefix(cap) -> str:
    return f"uploads/{cap.org_id}/{cap.conn_id}"


def _active_uploads(directory: Path) -> dict[str, tuple[Path, dict]]:
    """Last published import per table, independent of the source filename.

    Keep original files. Legacy imports with equal or absent timestamps retain
    their old sorted-filename tie break.
    """
    active = {}
    for path in sorted(directory.iterdir()):
        if not _is_data_file(path):
            continue
        cfg = LocalUploadConnection._read_sidecar(path)
        name = cfg.get("table_name") or _safe_ident(path.stem)
        if name not in active or str(cfg.get("created_at") or "") >= str(active[name][1].get("created_at") or ""):
            active[name] = (path, cfg)
    return active


def uploaded_tables(connection_id: str, meta: dict | None = None) -> dict[str, list[str]] | None:
    """``{schema: [table, …]}`` for an uploads connection, read from its FILES.

    Opening the connection materializes every uploaded file into DuckDB — measured
    at 9.56s of a 9.87s `/catalog/tree` locally, 97% of it — and a catalog listing
    wants only the NAMES, which the upload directory and its sidecars already carry.
    This answers from those, touching no database.

    A module-level function rather than a method **on purpose**: a method would
    require constructing the connector, and construction is precisely the expensive
    thing. (Making construction lazy instead was tried and reverted: the shared
    database is closed on rebuild in the belief that live cursors pin it, and a
    connection that has not yet built its cursor pins nothing — parallel ingest
    segfaulted.)

    A **seeded** connection also materializes tables from a read-only seed database
    that no uploaded file describes, so those are merged in — read from the seed's
    own catalogue, which is a file open and one query. Only the `CREATE TABLE AS`
    copy is expensive, and naming a table does not require copying it.

    Returns ``None`` only when the question genuinely cannot be answered from
    metadata — storage would not resolve, or the seed catalogue would not open — so
    the caller falls back to querying rather than silently under-reporting.

    Tombstoned schemas and tables are excluded, because the materialized database
    excludes them too — the tombstone, not the file's presence, is the authority on
    what the user removed, and a listing that disagreed would resurrect deletions.
    """
    try:
        cap = vend_storage(connection_id)
        root = cap.root
    except Exception:
        logger.debug("uploaded_tables: storage vending failed for %s", connection_id,
                     exc_info=True)
        return None
    with _UPLOAD_LOCKS[hash(root) % len(_UPLOAD_LOCKS)]:
        return _list_uploaded_tables(cap, meta)


def _list_uploaded_tables(cap, meta):
    root = cap.root
    # The files under this root ARE the truth; on a serverless instance they arrive
    # from the object store first. Best-effort, exactly as the connector's own open is.
    try:
        from pramanyx.control_plane.object_store import mirror_down
        mirror_down(root, _storage_prefix(cap))
    except Exception:
        logger.debug("uploaded_tables: mirror_down is best-effort", exc_info=True)

    removed_schemas, removed_tables = _removed_uploads(root)

    out: dict[str, list[str]] = {}
    try:
        dirs = sorted(root.iterdir())
    except FileNotFoundError:
        # Nothing uploaded yet. That is a real, EMPTY answer — not a failure to
        # answer. Returning None here would send the caller off to materialize the
        # database precisely for the connection that has nothing in it.
        return {}
    except OSError:
        logger.debug("uploaded_tables: upload root unreadable for %s", cap.conn_id,
                     exc_info=True)
        return None
    for sdir in dirs:
        if not sdir.is_dir() or sdir.name in removed_schemas:
            continue
        for table in _active_uploads(sdir):
            if f"{sdir.name}.{table}" in removed_tables:
                continue
            out.setdefault(sdir.name, []).append(table)

    seed = (meta or {}).get("seed_duckdb")
    if seed:
        seeded = _seed_table_names(seed, removed_schemas, removed_tables)
        if seeded is None:
            return None            # cannot name the seed's tables — go and query
        for schema, tables in seeded.items():
            have = set(out.get(schema, ()))
            # Uploads override seeds on a name clash (as `_reload_existing_files`
            # does), so a name already contributed by a file is not added twice.
            out.setdefault(schema, []).extend(t for t in tables if t not in have)
    return out


def _seed_table_names(seed_path: str, removed_schemas: set, removed_tables: set):
    """What a seed database contributes, by NAME, without copying any of it.

    `_seed_from_duckdb` reads exactly this list and then does `CREATE TABLE … AS`
    per row. The copy is the cost; the catalogue query is a file open. Tombstoned
    entries are skipped here for the same reason they are skipped there.

    None means the catalogue could not be read at all — distinct from an empty seed,
    because the caller treats None as "fall back and query".
    """
    p = Path(seed_path)
    if not p.exists():
        return {}
    try:
        con = duckdb.connect(p.as_posix(), read_only=True)
        try:
            rows = con.execute(
                "SELECT schema_name, table_name FROM duckdb_tables() WHERE internal = false"
            ).fetchall()
        finally:
            con.close()
    except Exception:
        logger.debug("uploaded_tables: seed catalogue unreadable at %s", seed_path,
                     exc_info=True)
        return None
    named: dict[str, list[str]] = {}
    for schema, table in rows:
        if schema in removed_schemas or f"{schema}.{table}" in removed_tables:
            continue
        named.setdefault(schema, []).append(table)
    return named


class RequiredValuesError(ValueError):
    """Safe import feedback containing column names and row positions, never values."""


class LocalUploadConnection(Connector):
    connector_category = "file"
    dialect = "duckdb"
    # DE-1 — the Workspace is an in-memory DuckDB this connector fills from the uploaded files, writable by
    # construction; the door's checks are the read-only boundary for a person's or a model's statement, and every
    # result's doors say so (`engine-read-write`).
    engine_read_only = False

    def is_healthy(self) -> bool:
        """For the pool (DE-3d): the Workspace's in-memory DuckDB answers."""
        return self._handle_answers(getattr(self, "_duckdb", None))

    def __init__(
        self,
        dsn: str = "local://",
        schema_name: str | None = None,
        connection_id: str = "",
        meta: dict | None = None,
    ) -> None:
        self._connection_id = connection_id
        self._schema_name = schema_name
        # Storage is vended by the control plane, never addressed directly (Invariant
        # #2): the capability resolves the tenant-scoped path {root}/{org}/{conn}/...
        self._cap = vend_storage(connection_id)
        self._upload_dir = self._cap.root
        self._upload_dir.mkdir(parents=True, exist_ok=True)
        (self._upload_dir / DEFAULT_SCHEMA).mkdir(exist_ok=True)
        # Tables materialized from a read-only seed DB (e.g. the sample catalog).
        self._seed_path = (meta or {}).get("seed_duckdb")
        self._seeded: set[tuple[str, str]] = set()
        self._seed_failed: str | None = None  # reason string when seeding broke

        # Materialize ONCE per (connection, file set) and hand out cursors after that.
        #
        # This connector is constructed fresh on every connection open, and it used to
        # rebuild the entire workspace each time: a new :memory: DuckDB, re-seeded, and
        # every uploaded file re-read into it. Measured at 4.7s for 58 tables, 99.8% of
        # it in `_reload_existing_files`, and 9.7s once a 96 MB CSV joined them. Every
        # catalog browse, every schema fetch, every explorer spawn paid that.
        #
        # A DuckDB cursor is the right sharing primitive here, verified rather than
        # assumed: cursors share the database but keep their OWN session, so
        # `search_path` — which this class sets differently per schema scope and which
        # exists to stop one schema's query resolving to a sibling's same-named table —
        # stays per-connection. Closing a cursor leaves the base and its siblings alive.
        with _UPLOAD_LOCKS[hash(self._upload_dir) % len(_UPLOAD_LOCKS)]:
            # Fetch before loading deletion markers or building from the files.
            # An outage degrades to local-only for this handle.
            self._mirror_complete = False
            try:
                from pramanyx.control_plane.object_store import mirror_down
                mirror_down(self._upload_dir, self._blob_prefix())
                self._mirror_complete = True
            except Exception as exc:
                from pramanyx.kernel.errors import tolerate
                tolerate(exc, "upload-store materialization is best-effort; local files serve",
                         counter="uploads.mirror_down", conn_id=connection_id or None)
            self._removed_seed_schemas, self._removed_seed_tables = self._load_tombstone()
            base = _shared_base(self._connection_id, self._upload_dir, self._seed_signature(),
                                build=self._materialize)
        self._duckdb = base.cursor()
        # Alias the handle under the name the DuckDB intelligence-build path expects
        # (build_intelligence / profilers read ._conn). LocalUpload is DuckDB-backed,
        # so this lets it reuse DuckDBConnection.build_intelligence (see below).
        self._conn = self._duckdb
        self._set_search_path()         # per-cursor: resolve bare names for THIS scope

    def _seed_signature(self) -> tuple:
        """What the materialized database was built FROM.

        Any change here means the cached database no longer represents the files, so
        it is rebuilt. Size and mtime are included because a re-upload under the same
        name is the common edit, and a name-only key would serve the old table
        forever. The tombstone is included because removing a seed table changes what
        gets materialized without touching any data file.
        """
        parts: list[tuple] = []
        try:
            for f in sorted(self._upload_dir.rglob("*")):
                if not _is_data_file(f):
                    continue
                try:
                    st = f.stat()
                except OSError:
                    continue
                sidecar = f.with_name(f.name + _SIDECAR_SUFFIX)
                try:
                    meta_stamp = sidecar.stat().st_mtime_ns
                except FileNotFoundError:
                    meta_stamp = 0
                parts.append((str(f.relative_to(self._upload_dir)), st.st_size,
                              st.st_mtime_ns, st.st_ino, meta_stamp))
        except OSError:
            logger.debug("upload dir scan failed; treating as empty", exc_info=True)
        tomb = self._upload_dir / _TOMBSTONE_FILE
        tomb_stamp = tomb.stat().st_mtime_ns if tomb.exists() else 0
        return (str(self._upload_dir.resolve()), str(self._seed_path or ""), tomb_stamp, tuple(parts))

    def _materialize(self) -> "duckdb.DuckDBPyConnection":
        """Build the database this connection reads from — the expensive path."""
        con = duckdb.connect(":memory:")
        prev = getattr(self, "_duckdb", None)
        self._duckdb = con
        self._conn = con
        try:
            self._seed_from_duckdb()        # sample/demo tables (read-only)
            self._reload_existing_files()   # user uploads (override seeds on clash)
        finally:
            if prev is not None:
                self._duckdb = prev
                self._conn = prev
        return con

    def _set_search_path(self) -> None:
        """Point search_path so bare table names resolve to the RIGHT schema.

        Two regimes:
        • SCOPED (``schema_name`` set — a per-schema explorer pass or a schema-/
          canvas-scoped chat/ADA run): pin search_path to ONLY that schema so an
          unqualified ``FROM orders`` resolves to ``<schema>.orders`` and can NEVER
          silently leak to a sibling schema's same-named table (e.g. a missimi-scoped
          query reading ``netflix.orders``/``main.orders`` — the source of confidently
          wrong answers). Cross-schema reads must then be explicitly qualified.
        • UNSCOPED (no ``schema_name`` — the whole-Workspace surface): include every
          user schema so ``FROM order_items`` resolves to ``ecommerce.order_items``
          without fully-qualified names (the original runaway-error fix).

        Qualified names (``schema.table``) and system catalogs resolve regardless of
        search_path in both regimes."""
        try:
            if self._schema_name:
                # Scoped: bare names must stay inside the scope.
                self._duckdb.execute(f"SET search_path = '{self._schema_name}'")
                return
            schemas = [
                r[0] for r in self._duckdb.execute(
                    "SELECT DISTINCT schema_name FROM duckdb_tables() WHERE internal = false"
                ).fetchall()
            ]
            if "main" not in schemas:
                schemas.append("main")
            if schemas:
                self._duckdb.execute(f"SET search_path = '{','.join(schemas)}'")
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "search_path routing is best-effort; qualified names still resolve",
                     counter="workspace.search_path", conn_id=self._connection_id)

    @single_flight_build
    def build_intelligence(self) -> str:
        """Build the heavy intelligence (profiles + ontology + enrichment) for this
        uploaded/seeded Workspace.

        `build_intelligence` lives only on DuckDBConnection, not the Connector base,
        so without this override the explorer's Phase-8 ontology gate raises
        AttributeError and domain intelligence is silently skipped for every
        file/connector-framework connection. LocalUpload is DuckDB-backed (._conn is
        our in-memory handle), so we reuse the DuckDB implementation directly."""
        from pramanyx.db.connection import DuckDBConnection
        return DuckDBConnection.build_intelligence(self)

    def _seed_from_duckdb(self) -> None:
        """Materialize tables from a read-only seed DuckDB file into this
        in-memory database, preserving their original schema names. Used to fold
        the sample catalog into the Workspace so demo data and uploads coexist."""
        if not self._seed_path:
            return
        p = Path(self._seed_path)
        if not p.exists():
            self._seed_failed = f"seed file not found: {p}"
            logger.error("Seed DB missing for %s: %s", self._connection_id, p)
            return
        failed: list[str] = []
        try:
            with _SEED_LOCK:
                self._duckdb.execute(f"ATTACH '{p.as_posix()}' AS _seed (READ_ONLY)")
                try:
                    tbls = self._duckdb.execute(
                        "SELECT schema_name, table_name FROM duckdb_tables() "
                        "WHERE database_name = '_seed' AND internal = false"
                    ).fetchall()
                    if not tbls:
                        self._seed_failed = "seed DB attached but contains no tables"
                        logger.error("Seed DB %s has no tables (conn=%s)", p, self._connection_id)
                    for schema, table in tbls:
                        # Honor the removed-seed tombstone — a schema (or single table) the
                        # user deleted must not come back on this re-seed.
                        if schema in self._removed_seed_schemas or f"{schema}.{table}" in self._removed_seed_tables:
                            continue
                        try:
                            self._duckdb.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
                            self._duckdb.execute(
                                f'CREATE TABLE "{schema}"."{table}" AS '
                                f'SELECT * FROM _seed."{schema}"."{table}"'
                            )
                            self._seeded.add((schema, table))
                        except Exception as exc:
                            failed.append(f"{schema}.{table}")
                            logger.error(
                                "Seed materialization failed for %s.%s (conn=%s): %s",
                                schema, table, self._connection_id, exc,
                            )
                finally:
                    self._duckdb.execute("DETACH _seed")
            if failed:
                self._seed_failed = f"failed to materialize: {', '.join(failed)}"
            logger.debug(
                "Seed materialized %d tables (%d failed) for conn=%s",
                len(self._seeded), len(failed), self._connection_id,
            )
        except Exception as exc:
            # Demo data is best-effort; never block the Workspace on a seed error —
            # but the failure must be visible (it presents as "sample data missing").
            self._seed_failed = f"seed attach failed: {exc}"
            logger.error(
                "Seed DB attach failed for conn=%s (%s): %s",
                self._connection_id, p, exc, exc_info=True,
            )
            try:
                self._duckdb.execute("DETACH _seed")
            except Exception:
                pass

    # ── Schema directories ──────────────────────────────────────────────────────

    def _schema_dir(self, schema: str) -> Path:
        return self._upload_dir / _safe_ident(schema, DEFAULT_SCHEMA)

    def list_schemas(self) -> list[str]:
        removed, _ = self._load_tombstone()
        names = {DEFAULT_SCHEMA}
        for d in self._upload_dir.iterdir():
            if d.is_dir() and d.name not in removed:
                names.add(d.name)
        return sorted(names)

    # ── Removed-seed tombstone ──────────────────────────────────────────────────

    def _load_tombstone(self) -> tuple[set, set]:
        """``(removed_schemas, removed_tables)`` the user deleted from the seed catalog.
        Fail-open to empty (a corrupt/absent tombstone never blocks the connection)."""
        return _removed_uploads(self._upload_dir)

    def _blob_prefix(self) -> str:
        """This connection's namespace in the durable object store — the same
        {org}/{conn} shape the vended local path uses."""
        return _storage_prefix(self._cap)

    def _persist_uploads(self) -> None:
        """Mirror the upload root to the durable store after a mutation. Deletions
        propagate as remote strays; the tombstone rides along as a regular file.
        Best-effort: a failed mirror must not fail the ingest/delete that worked
        locally — the next mutation (or instance) retries by construction."""
        if not self._mirror_complete:
            # A partial local directory cannot identify remote strays.
            return
        try:
            from pramanyx.control_plane.object_store import mirror_up
            mirror_up(self._upload_dir, self._blob_prefix())
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "upload-store mirror is best-effort; local state is intact",
                     counter="uploads.mirror_up", conn_id=self._connection_id or None)

    def _save_tombstone(self) -> None:
        # Persist intent before removing any files. Mirror once the local change
        # is complete, so the object store sees the corresponding deletion too.
        with tempfile.TemporaryDirectory(dir=self._upload_dir.parent, prefix=".intent-") as tmp:
            staged = Path(tmp) / _TOMBSTONE_FILE
            staged.write_text(json.dumps({"schemas": sorted(self._removed_seed_schemas),
                                         "tables": sorted(self._removed_seed_tables)}))
            staged.replace(self._upload_dir / _TOMBSTONE_FILE)

    @_upload_mutation
    def restore_seeds(self, schema: str | None = None) -> None:
        """Clear the tombstone (all, or one schema) so the sample catalog re-materializes on
        the next connector construction. The UI's 'restore sample data' affordance."""
        if schema is None:
            self._removed_seed_schemas.clear()
            self._removed_seed_tables.clear()
        else:
            s = _safe_ident(schema, "schema")
            self._removed_seed_schemas.discard(s)
            self._removed_seed_tables = {t for t in self._removed_seed_tables if not t.startswith(f"{s}.")}
        self._save_tombstone()
        self._persist_uploads()

    @_upload_mutation
    def create_schema(self, name: str) -> str:
        schema = _safe_ident(name, "schema")
        self._schema_dir(schema).mkdir(parents=True, exist_ok=True)
        try:
            self._duckdb.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
        except Exception:
            pass
        # Re-creating a schema the user previously removed is an explicit "bring it back" —
        # lift its tombstone so the seed (if any) returns on the next construction.
        if schema in self._removed_seed_schemas:
            self.restore_seeds(schema)
        return schema

    @_upload_mutation
    def drop_schema(self, name: str) -> None:
        schema = _safe_ident(name, "schema")
        if schema == DEFAULT_SCHEMA:
            raise ValueError("The default 'main' schema cannot be deleted.")
        # Tombstone EVERY dropped schema — seed-backed OR uploaded — not just seeds. The
        # tombstone, not the `rmtree` above, is what keeps a schema gone: `ignore_errors=True`
        # can leave files behind and a restore-from-backup can re-create them, and
        # `_reload_existing_files` now honors the tombstone where a raw filesystem scan would
        # resurrect them (this closes the upload-resurrection gap, not just the seed one).
        self._removed_seed_schemas.add(schema)
        # A schema tombstone subsumes any table tombstones under it — drop the now-redundant ones.
        self._removed_seed_tables = {t for t in self._removed_seed_tables
                                     if not t.startswith(f"{schema}.")}
        self._save_tombstone()
        d = self._schema_dir(schema)
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)
        try:
            self._duckdb.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        except Exception:
            pass
        self._persist_uploads()

    # ── Analyze (no persistence) ────────────────────────────────────────────────

    def analyze_file(self, file_path: Path, sample_rows: int = 20) -> dict:
        """Inspect a file and return inferred columns, a sample preview, a row
        count, and type-mismatch suggestions — without ingesting anything."""
        file_path = Path(file_path)
        ext = file_path.suffix.lower()
        if ext not in _SUPPORTED_EXTENSIONS:
            raise ValueError(
                f"Unsupported file type: {ext}. Supported: {sorted(_SUPPORTED_EXTENSIONS)}"
            )
        with closing(duckdb.connect(":memory:")) as con, workbook_source(file_path) as excel:
            src, kept = (excel, {}) if excel else text_safe_source(con, file_path)
            desc = con.execute(f"DESCRIBE SELECT * FROM {src}").fetchall()
            columns: list[dict] = []
            for row in desc:
                name, dtype = row[0], str(row[1])
                suggested = None
                costume = None
                if dtype.upper().startswith("VARCHAR"):
                    suggested = self._suggest_type(con, src, name)
                    # Only probe for decoration where a plain cast already failed, so the
                    # two detectors never contend for the same column.
                    if suggested is None:
                        costume = _detect_costume(con, src, name)
                        if costume:
                            suggested = costume["cast_to"]
                columns.append({
                    "name": name,
                    "detected_type": dtype,
                    "suggested_type": suggested,
                    # DE-5's hygiene: WHY a column the reader would have typed as a number is
                    # text — "leading zeros" or "integers beyond BIGINT" — so the review row
                    # says it rather than showing VARCHAR where a number was expected.
                    "kept_as_text": kept.get(name),
                    # Surfaced so the import-review UI can say WHY a text column is about
                    # to become a number ("currency-formatted — e.g. ₹1,099").
                    "detected_format": (
                        {"kind": _costume_kind(costume["unit"]),
                         "unit": costume["unit"], "example": costume["sample"]}
                        if costume else None
                    ),
                })

            prev = con.execute(f"SELECT * FROM {src} LIMIT {int(sample_rows)}").fetchall()
            pcols = [d[0] for d in con.description] if con.description else []
            rows = [
                [None if v is None else str(v) for v in r]
                for r in prev
            ]
            try:
                total = con.execute(f"SELECT count(*) FROM {src}").fetchone()[0]
            except Exception:
                if excel:
                    raise
                total = len(rows)

        return {
            "columns": columns,
            "preview": {"columns": pcols, "rows": rows},
            "row_count": total,
            "suggested_table_name": _safe_ident(file_path.stem),
        }

    @staticmethod
    def _suggest_type(con, src: str, col: str) -> str | None:
        """Return a tighter type if ≥95% of non-empty values cast cleanly."""
        c = col.replace('"', '""')
        probes = ", ".join(
            f'count(*) FILTER (WHERE try_cast("{c}" AS {t}) IS NOT NULL) AS p{i}'
            for i, t in enumerate(_PROBE_TYPES)
        )
        q = (
            f'SELECT count(*) FILTER (WHERE "{c}" IS NOT NULL '
            f"AND trim(CAST(\"{c}\" AS VARCHAR)) <> '') AS nn, {probes}, "
            # DuckDB's TRY_CAST('4.2' AS BIGINT) SUCCEEDS — and it ROUNDS rather than
            # truncating, which is worse than this comment used to claim: 4.5 and 4.9 both
            # become 5, -4.9 becomes -5 (verified against the engine). So a rating or price
            # column probed in _PROBE_TYPES order was suggested as BIGINT, and accepting
            # that suggestion silently moved every value to the nearest integer rather than
            # merely dropping a fraction. Count the fractional values so BIGINT is ruled out.
            f'count(*) FILTER (WHERE try_cast("{c}" AS DOUBLE) IS NOT NULL '
            f'AND try_cast("{c}" AS DOUBLE) <> floor(try_cast("{c}" AS DOUBLE))) AS frac, '
            # DE-5's hygiene (finding 10): a digit string with a leading zero is a code, not a
            # count — TRY_CAST('02134' AS BIGINT) is 2134 — and integer literals BIGINT refused
            # are beyond int64, which a DOUBLE would round. Neither is offered a numeric type.
            f'count(*) FILTER (WHERE regexp_matches(trim(CAST("{c}" AS VARCHAR)), \'{_LEADING_ZERO_RE}\')) AS zeros, '
            f'count(*) FILTER (WHERE regexp_matches(trim(CAST("{c}" AS VARCHAR)), \'{_INT_LITERAL_RE}\')) AS ints '
            f"FROM {src}"
        )
        try:
            res = con.execute(q).fetchone()
        except Exception:
            return None
        nn = res[0] or 0
        if nn == 0:
            return None
        fractional = res[len(_PROBE_TYPES) + 1] or 0
        zeros = res[len(_PROBE_TYPES) + 2] or 0
        ints = res[len(_PROBE_TYPES) + 3] or 0
        threshold = 0.95 * nn
        for i, t in enumerate(_PROBE_TYPES):
            if (res[i + 1] or 0) >= threshold:
                if t == "BIGINT" and fractional:
                    continue          # would truncate — let DOUBLE win the probe order
                if t in ("BIGINT", "DOUBLE") and zeros:
                    continue          # a leading zero is data; a number would drop it
                if t == "DOUBLE" and ints == nn:
                    continue          # whole numbers BIGINT refused are beyond int64; a float would round them
                return t
        return None

    # ── File ingestion ─────────────────────────────────────────────────────────

    def ingest_file(
        self,
        file_path: Path,
        table_name: str | None = None,
        schema: str = DEFAULT_SCHEMA,
        column_types: dict | None = None,
        required_columns: tuple[str, ...] = (),
    ) -> str:
        """Copy a file into the given schema dir and register it as a DuckDB
        table, applying any per-column type overrides. Returns the table name."""
        return self.ingest_file_with_name(file_path, table_name, schema, column_types, required_columns)[0]

    @_upload_mutation
    def ingest_file_with_name(
        self,
        file_path: Path,
        table_name: str | None = None,
        schema: str = DEFAULT_SCHEMA,
        column_types: dict | None = None,
        required_columns: tuple[str, ...] = (),
    ) -> tuple[str, str]:
        """Return both the SQL name and the filename accepted by the file APIs."""
        file_path = Path(file_path)
        ext = file_path.suffix.lower()
        if file_path.name.casefold().endswith(_SIDECAR_SUFFIX):
            raise ValueError("This filename is reserved for an import contract. Rename the file.")
        if ext not in _SUPPORTED_EXTENSIONS:
            raise ValueError(
                f"Unsupported file type: {ext}. Supported: {sorted(_SUPPORTED_EXTENSIONS)}"
            )

        schema = _safe_ident(schema, DEFAULT_SCHEMA)
        sdir = self._schema_dir(schema)
        sdir.mkdir(parents=True, exist_ok=True)

        table_name = _safe_ident(table_name or file_path.stem)
        target = self._upload_target(sdir, file_path, table_name)
        self._publish_upload(file_path, target, schema, table_name, column_types, required_columns)
        self._persist_uploads()
        return table_name, target.name

    def _upload_target(self, directory: Path, source: Path, table_name: str) -> Path:
        """Keep each (original filename, table) pair at its own stable path.

        Look for a previous collision even if the original filename is free
        again. A refresh must keep the same file address after a sibling delete.
        """
        for path in sorted(directory.iterdir()):
            if not _is_data_file(path):
                continue
            cfg = self._read_sidecar(path)
            if ((cfg.get("table_name") or _safe_ident(path.stem)) == table_name
                    and (cfg.get("source_file") or path.name) == source.name):
                return path
        target = directory / source.name
        number = 2
        while target.exists() or target.with_name(target.name + _SIDECAR_SUFFIX).exists():
            target = directory / f"{table_name}-{number}{source.suffix}"
            number += 1
        return target

    @contextmanager
    def _upload_transaction(self):
        """Validate off the reload path. Undo published files if either rename or COMMIT fails.

        This handles ordinary failures in a local writer. The filesystem and DuckDB
        do not share a crash transaction, nor does this coordinate independent hosts.
        """
        with tempfile.TemporaryDirectory(dir=self._upload_dir.parent, prefix=".ingest-") as tmp:
            stage = Path(tmp)
            files, published = [], []
            self._duckdb.execute("BEGIN TRANSACTION")
            try:
                yield stage, files
                backup = stage / "previous"
                backup.mkdir()
                for incoming, target in files:
                    old = backup / incoming.name
                    if target.exists():
                        try:
                            old.hardlink_to(target)
                        except OSError:
                            shutil.copy2(target, old)
                    incoming.replace(target)
                    published.append((target, old))
                self._duckdb.execute("COMMIT")
            except BaseException:
                try:
                    for target, old in reversed(published):
                        if old.exists():
                            old.replace(target)
                        else:
                            target.unlink(missing_ok=True)
                finally:
                    self._duckdb.rollback()
                raise

    def _publish_upload(self, source, target, schema, table_name, column_types, required_columns=()):
        key = f"{schema}.{table_name}"
        with self._upload_transaction() as (stage, files):
            candidate = stage / source.name
            shutil.copy2(source, candidate)
            self._stage_table(candidate, schema, table_name, column_types)
            if required_columns:
                self._check_required(schema, table_name, required_columns)
            # Stage under the original name so provenance and type detection
            # are independent of the storage address chosen for a collision.
            files.extend([(candidate, target),
                          (stage / (source.name + _SIDECAR_SUFFIX), target.with_name(target.name + _SIDECAR_SUFFIX))])
            if schema in self._removed_seed_schemas or key in self._removed_seed_tables:
                # A failed reinstatement must roll back the files and deletion marker together.
                intent = stage / "intent"
                intent.write_text(json.dumps({"schemas": sorted(self._removed_seed_schemas - {schema}),
                                              "tables": sorted(self._removed_seed_tables - {key})}))
                files.append((intent, self._upload_dir / _TOMBSTONE_FILE))
        self._removed_seed_schemas.discard(schema)
        self._removed_seed_tables.discard(key)

    @_upload_mutation
    def alter_column_type(self, schema: str, table_name: str, column: str, new_type: str) -> str:
        """Rebuild only the active upload. Keep its source, provenance and other pins intact."""
        if (schema != _safe_ident(schema, DEFAULT_SCHEMA) or table_name != _safe_ident(table_name)
                or schema in self._removed_seed_schemas or f"{schema}.{table_name}" in self._removed_seed_tables):
            raise LookupError("Uploaded table not found.")
        directory = self._schema_dir(schema)
        active = _active_uploads(directory).get(table_name) if directory.is_dir() else None
        if not active or not active[1]:
            raise LookupError("No active import for this table.")
        source, cfg = active
        before = self._describe_contract(schema, table_name)
        if column not in before:
            raise LookupError("Uploaded column not found.")
        if cfg.get("schema_contract") and cfg["schema_contract"] != before:
            raise ValueError("The import changed. Refresh the table and try again.")
        requested = new_type.strip().upper()
        if not _is_pinnable_type(requested) and requested != "TIMESTAMPTZ":
            raise ValueError("Unsupported upload column type.")
        try:
            target = str(duckdb.sqltype(requested))
        except duckdb.Error as exc:
            raise ValueError("Invalid upload column type.") from exc
        if not _is_pinnable_type(target):
            raise ValueError("Unsupported upload column type.")
        if before[column] == target and cfg.get("schema_contract"):
            return target

        contract = {**before, column: target}
        types = {**(cfg.get("column_types") or {}), column: requested}
        transforms = dict(cfg.get("column_transforms") or {})
        with self._upload_transaction() as (stage, files), workbook_source(source) as excel:
            # Changing a decorated number to text drops its transform. Switching
            # back to numeric must rediscover it from the original file.
            if requested in _COSTUME_CAST_TYPES and column not in transforms:
                detected = self._detect_costumes(source, skip=set(before) - {column}, excel=excel)
                if column in detected:
                    transforms[column] = detected[column]
            transforms = self._reconcile_transforms(transforms, {column: requested})
            self._register_file(source, table_name, schema, types, contract, transforms,
                                excel=excel, strict_column=column)
            if list(self._describe_contract(schema, table_name).items()) != list(contract.items()):
                raise ValueError("The file no longer matches the requested schema.")
            if before != contract:
                cfg["schema_revision"] = uuid4().hex
            cfg.update(column_types=types, schema_contract=contract, column_transforms=transforms)
            sidecar = source.with_name(source.name + _SIDECAR_SUFFIX)
            staged = stage / sidecar.name
            staged.write_text(json.dumps(cfg, indent=2))
            files.append((staged, sidecar))
        self._persist_uploads()
        return target

    def _check_required(self, schema, table_name, required):
        # Run after type conversion, inside the same transaction and before
        # replacing either file. A failed TRY_CAST is also a missing value.
        contract = self._describe_contract(schema, table_name)
        if not set(required).issubset(contract):
            raise RequiredValuesError("Import cancelled. A required column is missing.")
        checks = []
        for name in required:
            ident = '"' + name.replace('"', '""') + '"'
            check = f"{ident} IS NULL"
            if contract[name] == "VARCHAR":
                check += f" OR trim({ident}) = ''"
            checks.append(f"({check})")
        # Number staged data rows (excluding the header), count each bad row
        # once and bound the diagnostic even when the entire batch is invalid.
        rows = self._duckdb.execute(
            f'SELECT pos, count(*) OVER () FROM (SELECT row_number() OVER () AS pos, '
            f'{" OR ".join(checks)} AS invalid FROM "{schema}"."{table_name}") '
            'WHERE invalid ORDER BY pos LIMIT 5'
        ).fetchall()
        if rows:
            sample = ", ".join(str(row[0]) for row in rows)
            total = rows[0][1]
            label = "row" if total == 1 else "rows"
            raise RequiredValuesError(
                f"Import cancelled. {total} {label} missing required values. "
                f"Data {label} {sample}{'…' if total > len(rows) else ''}. No changes saved."
            )

    def _active_import(self, schema: str, table_name: str) -> dict:
        directory = self._schema_dir(schema)
        if not directory.is_dir():
            return {}
        active = _active_uploads(directory).get(table_name)
        return active[1] if active else {}

    def schema_revision(self, schema: str, table_name: str) -> str:
        """The last change of contract, independent of refreshes of the rows."""
        return self._active_import(schema, table_name).get("schema_revision", "")

    def _stage_table(self, file_path, schema, table_name, column_types):
        ext = file_path.suffix.lower()
        clean_types = self._clean_types(column_types)

        # Decorated numbers ('₹1,099', '64%') are re-typed automatically. Nothing else
        # in the platform does this: `column_types` is entirely caller-supplied, so a
        # file uploaded through the API — no import-review round-trip — kept every
        # price as text and every downstream metric read NULL.
        #
        # Detection runs over EVERY column, including ones the caller typed explicitly,
        # and the two are reconciled below. Skipping overridden columns looked like
        # "the user's decision wins", but it meant asking for the numeric type — which
        # is exactly what `analyze_file` now SUGGESTS and the import UI offers as a
        # one-click chip — fell through to a plain TRY_CAST over '₹1,099' and emptied
        # the column at ingest. The one action the UI recommends must not be the one
        # that destroys the data.
        # Reuse the same parsed worksheet for decoration checks and materialization.
        with workbook_source(file_path) as excel:
            transforms = self._reconcile_transforms(self._detect_costumes(file_path, excel=excel), clean_types)
            self._register_file(file_path, table_name, schema, clean_types,
                                column_transforms=transforms, excel=excel)

        # Pin the effective types after applying overrides.
        contract = self._describe_contract(schema, table_name)
        if not contract:
            raise RuntimeError("Could not record the uploaded table's schema")

        # Publish the revision in the same rollback unit as the data and contract.
        # A -> B -> A is a new review even if nobody opened a preview during B.
        previous = self._active_import(schema, table_name)
        before = previous.get("schema_contract")
        unchanged = isinstance(before, dict) and list(before.items()) == list(contract.items())
        revision = previous.get("schema_revision", "") if unchanged else uuid4().hex

        # Persist the import config + the pinned contract + provenance, so reload
        # is deterministic and the table's origin is inspectable (surfaced by
        # list_files → the ontology / Hub).
        file_path.with_name(file_path.name + _SIDECAR_SUFFIX).write_text(
            json.dumps({
                "table_name": table_name,
                "schema": schema,
                "column_types": clean_types,
                "column_transforms": transforms,
                "schema_contract": contract,
                "schema_revision": revision,
                "source_file": file_path.name,
                "format": ext.lstrip("."),
                "created_by": "upload",
                "created_at": datetime.now(timezone.utc).isoformat(timespec="microseconds"),
            }, indent=2)
        )

    def _describe_contract(self, schema: str, table_name: str) -> dict:
        """The effective ``{column: duckdb_type}`` of a just-created table — the
        pinned schema contract. Best-effort: returns ``{}`` on any failure, in
        which case reload falls back to re-sniffing (today's behavior)."""
        try:
            desc = self._duckdb.execute(
                f'DESCRIBE "{schema}"."{table_name}"').fetchall()
            return {str(r[0]): str(r[1]) for r in desc}
        except Exception:
            return {}

    def _detect_costumes(self, path: Path, skip: set | None = None, *, excel: str | None = None) -> dict:
        """``{column: {"cast_to", "unit", "sample"}}`` for every decorated-number column.

        Probed on a throwaway connection against the file itself, so detection sees the
        reader's raw output rather than an already-materialized table.
        """
        skip = skip or set()
        found: dict = {}
        con = duckdb.connect(":memory:")
        try:
            src, _kept = (excel, {}) if excel else text_safe_source(con, path)
            for row in con.execute(f"DESCRIBE SELECT * FROM {src}").fetchall():
                name, dtype = row[0], str(row[1])
                if name in skip or not dtype.upper().startswith("VARCHAR"):
                    continue
                if self._suggest_type(con, src, name) is not None:
                    continue          # a plain cast already reaches it — not our column
                hit = _detect_costume(con, src, name)
                if hit:
                    found[name] = hit
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "costume detection is best-effort; columns stay as the reader "
                          "typed them on failure", counter="upload.costume_detect",
                     conn_id=self._connection_id or None)
        finally:
            con.close()
        if found:
            logger.info("Re-typed %d decorated-number column(s) in %s: %s",
                        len(found), path.name,
                        ", ".join(f"{c}→{v['cast_to']}" for c, v in found.items()))
        return found

    @staticmethod
    def _reconcile_transforms(transforms: dict, column_types: dict) -> dict:
        """Settle detected decoration against an explicit caller override.

        Three outcomes per column:
        • no override                → transform as detected.
        • override to a NUMERIC type → transform, casting to the type the caller asked
          for. They want a number, and stripping the decoration is the only way to get
          one; a plain cast over '₹1,099' yields NULL. This covers INTEGER and DECIMAL,
          not just the two types detection picks for itself — a person choosing INTEGER
          for a whole-rupee price means the same thing, and a real workspace was found
          in exactly that state: `actual_price` pinned INTEGER over currency text,
          1,465 rows, zero non-null.
        • override to anything else  → drop the transform. Asking for VARCHAR (or DATE)
          is a decision to keep the raw text, and it stands.
        """
        out = dict(transforms)
        for col, requested in (column_types or {}).items():
            if col not in out:
                continue
            t = str(requested).upper()
            if t in _COSTUME_CAST_TYPES:
                out[col] = {**out[col], "cast_to": t}
            else:
                out.pop(col)
        return out

    @staticmethod
    def _clean_types(column_types: dict | None) -> dict:
        if not column_types:
            return {}
        out = {}
        for col, t in column_types.items():
            tu = str(t).upper().strip()
            if tu in _ALLOWED_CAST_TYPES:
                out[col] = tu
        return out

    def _register_file(
        self,
        path: Path,
        table_name: str,
        schema: str = DEFAULT_SCHEMA,
        column_types: dict | None = None,
        schema_contract: dict | None = None,
        column_transforms: dict | None = None,
        *, excel: str | None = None, strict_column: str | None = None,
    ) -> None:
        # Cold opens have only the original file and its pinned sidecar.
        with (nullcontext(excel) if excel else workbook_source(path)) as source:
            if source:
                src = source
            else:
                # DE-5's hygiene: a column pinned or overridden to VARCHAR is read as the file's text —
                # a TRY_CAST to VARCHAR over the sniffed read would keep the parsed value's spelling,
                # 1.2345678901234568e+22 for a 23-digit id — and a numeric-sniffed column a number
                # would mangle is read as text on its own. Same regimes as `_build_select`.
                pin = schema_contract if schema_contract else (column_types or {})
                pinned_text = {c for c, t in pin.items() if str(t).upper().startswith("VARCHAR")}
                # A failed UTF-8 probe aborts a DuckDB transaction, even when the
                # fallback decoder succeeds. Isolate sniffing from the table swap.
                probe = self._duckdb.cursor()
                try:
                    src, kept = text_safe_source(probe, path, pinned_text)
                finally:
                    probe.close()
                if kept:
                    logger.info("%s: read as text — %s", path.name,
                                ", ".join(f"{c} ({why})" for c, why in sorted(kept.items())))
            select_sql = self._build_select(src, column_types, schema_contract,
                                            column_transforms, strict_column=strict_column)
            fq = f'"{schema}"."{table_name}"'
            try:
                self._duckdb.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
                self._duckdb.execute(f"DROP TABLE IF EXISTS {fq}")
                self._duckdb.execute(f"CREATE TABLE {fq} AS {select_sql}")
            except Exception as e:
                if strict_column is not None and isinstance(e, duckdb.InvalidInputException):
                    raise ValueError("The column contains values that cannot be converted to this type.") from e
                raise RuntimeError(
                    f"Failed to load {path.name} as table '{schema}.{table_name}': {e}"
                ) from e

    def _build_select(
        self,
        src: str,
        column_types: dict | None = None,
        schema_contract: dict | None = None,
        column_transforms: dict | None = None,
        *, strict_column: str | None = None,
    ) -> str:
        """Build the SELECT that materializes a file into a table.

        Two regimes, chosen by which map is supplied:
        • ``schema_contract`` (reload): TRY_CAST every column whose pinned type is a
          safe scalar back to that exact type — reproduces the ingest-time schema
          deterministically, immune to ``read_*_auto`` re-sniffing drift. Columns
          with a complex/non-scalar pinned type pass through unchanged.
        • ``column_types`` (ingest): TRY_CAST only the user-overridden columns; the
          rest keep the reader's freshly-inferred type. (Original behavior.)

        ``column_transforms`` OUTRANKS both, and must: a decorated-number column is
        DOUBLE in the pinned contract, but the file on disk still holds '₹1,099'. A
        plain ``TRY_CAST(price AS DOUBLE)`` over that text yields NULL for every row,
        so honouring the contract alone would silently empty the column on the first
        reload — the ingest would look right and the restart would lose the data.
        The transform re-derives the value the way ingest did.
        """
        strict = bool(schema_contract)
        pin = schema_contract if strict else (column_types or {})
        tf = column_transforms or {}
        if not pin and not tf:
            return f"SELECT * FROM {src}"
        con = self._duckdb
        try:
            desc = con.execute(f"DESCRIBE SELECT * FROM {src}").fetchall()
            cols = [r[0] for r in desc]
        except Exception:
            if strict_column is not None:
                raise
            return f"SELECT * FROM {src}"
        parts = []
        for name in cols:
            esc = name.replace('"', '""')
            spec = tf.get(name)
            t = pin.get(name)
            cast_to = None
            if t:
                if strict:
                    cast_to = str(t) if _is_pinnable_type(t) else None
                elif str(t).upper() in _ALLOWED_CAST_TYPES:
                    cast_to = str(t).upper()
            if isinstance(spec, dict) and spec.get("cast_to") in _COSTUME_CAST_TYPES:
                expr = _costume_clean_sql(name, spec["cast_to"])
            elif cast_to:
                expr = f'TRY_CAST("{esc}" AS {cast_to})'
            else:
                parts.append(f'"{esc}"')
                continue
            if name == strict_column:
                # Only an explicit type edit is strict. Keep genuine NULLs, but
                # reject any value the reload expression would silently erase.
                expr = (f'CASE WHEN "{esc}" IS NOT NULL THEN '
                        f"coalesce({expr}, error('Invalid column conversion')) END")
            parts.append(f'{expr} AS "{esc}"')
        return f"SELECT {', '.join(parts)} FROM {src}"

    def _reload_existing_files(self) -> None:
        """Re-register every file under every schema dir on startup — EXCEPT anything the
        user tombstoned. Without this skip a deleted schema/table whose backing file survived
        the delete silently re-materializes here: `drop_schema` uses `rmtree(ignore_errors=
        True)` (a lock / permission / disk-full leaves files behind), and a restore-from-backup
        re-creates them outright. The tombstone — not the file's mere presence — is the
        authority on what the user removed."""
        for sdir in sorted(self._upload_dir.iterdir()):
            if not sdir.is_dir():
                continue
            schema = sdir.name
            if schema in self._removed_seed_schemas:
                continue  # user deleted this schema — do not resurrect surviving files
            try:
                self._duckdb.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
            except Exception:
                pass
            for table_name, (f, cfg) in _active_uploads(sdir).items():
                if f"{schema}.{table_name}" in self._removed_seed_tables:
                    continue  # user deleted this table — do not resurrect a surviving file
                column_types = cfg.get("column_types") or {}
                # Prefer the pinned full contract (deterministic reload); old
                # sidecars without one fall back to overrides-only re-sniffing.
                schema_contract = cfg.get("schema_contract") or None
                # Decorated-number columns must be re-derived, not re-cast: the file on
                # disk still holds '₹1,099' while the contract says DOUBLE. Dropping this
                # on reload empties the column silently — ingest looks right, the first
                # restart loses the data.
                column_transforms = cfg.get("column_transforms") or None
                try:
                    self._register_file(f, table_name, schema, column_types,
                                        schema_contract=schema_contract,
                                        column_transforms=column_transforms)
                except Exception:
                    pass  # never break startup on one bad file

    @staticmethod
    def _read_sidecar(data_file: Path) -> dict:
        sc = data_file.with_name(f"{data_file.name}{_SIDECAR_SUFFIX}")
        if sc.exists():
            try:
                return json.loads(sc.read_text())
            except Exception:
                return {}
        return {}

    def list_files(self) -> list[dict]:
        """Metadata for all ingested files across schemas."""
        removed, tables = self._load_tombstone()
        result = []
        for sdir in sorted(self._upload_dir.iterdir()):
            if not sdir.is_dir() or sdir.name in removed:
                continue
            schema = sdir.name
            for f in sorted(sdir.iterdir()):
                if not _is_data_file(f):
                    continue
                cfg = self._read_sidecar(f)
                table_name = cfg.get("table_name") or _safe_ident(f.stem)
                if f"{schema}.{table_name}" in tables:
                    continue
                result.append({
                    "filename": f.name,
                    "table_name": table_name,
                    "schema": schema,
                    "size_bytes": f.stat().st_size,
                    "extension": f.suffix.lower(),
                    "column_types": cfg.get("column_types") or {},
                    "column_transforms": cfg.get("column_transforms") or {},
                    "schema_contract": cfg.get("schema_contract") or {},
                    "created_by": cfg.get("created_by"),
                    "created_at": cfg.get("created_at"),
                    "source_file": cfg.get("source_file"),
                })
        return result

    @_upload_mutation
    def delete_table(self, table: str, schema: str = DEFAULT_SCHEMA) -> None:
        """Remove a single table: drop it from DuckDB and delete its backing file(s).
        Matches by the table's resolved name (sidecar table_name, else the file stem)."""
        schema = _safe_ident(schema, DEFAULT_SCHEMA)
        tbl = _safe_ident(table, "table")
        self._removed_seed_tables.add(f"{schema}.{tbl}")
        self._save_tombstone()
        sdir = self._schema_dir(schema)
        if sdir.exists():
            for f in list(sdir.iterdir()):
                if not _is_data_file(f):
                    continue
                cfg = self._read_sidecar(f)
                tname = cfg.get("table_name") or _safe_ident(f.stem)
                if tname == tbl:
                    if f.exists():
                        f.unlink()
                    sc = f.with_name(f"{f.name}{_SIDECAR_SUFFIX}")
                    if sc.exists():
                        sc.unlink()
        try:
            self._duckdb.execute(f'DROP TABLE IF EXISTS "{schema}"."{tbl}"')
        except Exception:
            pass
        self._persist_uploads()

    @_upload_mutation
    def delete_file(self, filename: str, schema: str = DEFAULT_SCHEMA) -> None:
        schema = _safe_ident(schema, DEFAULT_SCHEMA)
        sdir = self._schema_dir(schema)
        path = sdir / Path(filename).name
        if not _is_data_file(path):
            return
        cfg = self._read_sidecar(path)
        table_name = cfg.get("table_name") or _safe_ident(path.stem)
        active = _active_uploads(sdir)[table_name][0].samefile(path)
        if active:
            self._removed_seed_tables.add(f"{schema}.{table_name}")
            self._save_tombstone()
        path.unlink()
        sc = path.with_name(f"{path.name}{_SIDECAR_SUFFIX}")
        if sc.exists():
            sc.unlink()
        if active:
            try:
                self._duckdb.execute(f'DROP TABLE IF EXISTS "{schema}"."{table_name}"')
            except Exception:
                pass
        self._persist_uploads()

    # ── DatabaseConnection ABC ─────────────────────────────────────────────────

    def execute_with_params(self, hypothesis_id: str, sql: str, params: dict, *,
                            max_rows: int | None = None) -> QueryResult:
        """SE-4 H — bind values on the Workspace connection.

        This class is DuckDB-backed but is NOT a `DuckDBConnection`, so it inherits
        none of that class's overrides. That asymmetry already cost one defect this
        wave — `interrupt()` landed on `DuckDBConnection` alone and Cancel was silently
        a no-op on the connection the demo opens by default. Adding the capability here
        rather than assuming inheritance covers it.

        SE-8C — list expansion happens HERE for the same reason it sits in
        `DuckDBConnection.execute_with_params`: before any dialect rewrite can
        re-spell `:name`, so the scan still matches (and duplicated here because of
        exactly the asymmetry above).
        """
        from pramanyx.sql.params import expand_list_params
        sql, params = expand_list_params(sql, params or {})
        return self.execute(hypothesis_id, sql, params=params, max_rows=max_rows)

    def execute(self, hypothesis_id: str, sql: str,
                params: dict | None = None, *,
                sql_dialect: str | None = None, internal: bool = False,
                max_rows: int | None = None) -> QueryResult:
        # DE-5d (closing): `max_rows` is the rows the caller asked for; None means the per-call cap.
        return through_door(self, sql, sql_dialect,
                            lambda statement: self._execute(hypothesis_id, statement, params, max(1, max_rows or MAX_ROWS)),
                            internal=internal)

    def execute_bounded(self, hypothesis_id: str, sql: str, max_rows: int, *,
                        sql_dialect: str | None = None, internal: bool = False) -> QueryResult:
        """Up to ``max_rows`` rows. Without it the Workspace connection read every cross-source key set and keyed
        read through its 2,000-row cap, so a measurement or a join past it was refused."""
        return through_door(self, sql, sql_dialect, lambda statement: self._execute(hypothesis_id, statement, None, max(1, max_rows)), internal=internal)

    def _execute(self, hypothesis_id: str, sql: str, params: dict | None, max_rows: int) -> QueryResult:
        from pramanyx.db.connection import enforce_row_policy, security_pre, security_post

        sql = sql.strip().rstrip(";")
        if (blocked := security_pre(self._connection_id, hypothesis_id, sql)):
            return blocked
        sql, _rp = enforce_row_policy(self, hypothesis_id, sql)   # RBAC row-policy (Rec 7); no-op off
        if _rp is not None:
            return _rp

        def _attempt(statement: str) -> QueryResult:
            try:
                if params:
                    from pramanyx.sql.params import render_for_engine
                    self._duckdb.execute(render_for_engine(statement, "duckdb"), params)
                else:
                    self._duckdb.execute(statement)
                rows_raw = self._duckdb.fetchall()
                columns = [d[0] for d in self._duckdb.description] if self._duckdb.description else []
                from pramanyx.db.connection import offer_typed_rows
                offer_typed_rows(
                    rows_raw[:max_rows],
                    truncated=len(rows_raw) > max_rows,
                    types=[str(d[1]) for d in self._duckdb.description] if self._duckdb.description else [],
                )
                rows = [
                    [str(v) if v is not None else "NULL" for v in row]
                    for row in rows_raw[:max_rows]
                ]
                return QueryResult(
                    hypothesis_id=hypothesis_id, sql=statement,
                    columns=columns, rows=rows, row_count=len(rows_raw),
                )
            except Exception as e:
                return QueryResult(
                    hypothesis_id=hypothesis_id, sql=statement,
                    columns=[], rows=[], row_count=0, error=str(e), error_kind=classify_error(e),
                )

        # The refusal `DuckDBConnection` heals is healed here too: this class is DuckDB-backed but inherits
        # none of that class's overrides (see `execute_with_params`).
        from pramanyx.db.query_profile import run
        result, elapsed_ms, profile = run(self._duckdb, _attempt, sql, bound=bool(params))
        return security_post(self._connection_id, hypothesis_id, result.sql, result, elapsed_ms, profile=profile)

    def make_reader(self) -> "LocalUploadConnection":
        """Return a clone safe for use in a parallel thread.

        A cursor off the same database, not a rebuild. This used to re-seed and
        re-read every uploaded file per reader — so the parallelism that exists to
        make reads FASTER paid a full workspace materialization for each one, ~5s
        before a 96 MB CSV was added and ~10s after.

        The cursor gives the isolation that mattered: its own session, so this
        reader's `search_path` cannot be changed by the connection it came from,
        while the data underneath is shared rather than copied.
        """
        clone = LocalUploadConnection.__new__(LocalUploadConnection)
        clone._connection_id = self._connection_id
        clone._schema_name = self._schema_name
        clone._upload_dir = self._upload_dir
        clone._cap = getattr(self, "_cap", None)
        clone._mirror_complete = self._mirror_complete
        clone._seed_path = self._seed_path
        clone._seeded = set(self._seeded)
        clone._seed_failed = self._seed_failed
        # Copy as new sets so the clone honours the same removals without sharing the
        # parent's mutable state.
        clone._removed_seed_schemas = set(self._removed_seed_schemas)
        clone._removed_seed_tables = set(self._removed_seed_tables)
        clone._duckdb = self._duckdb.cursor()
        clone._conn = clone._duckdb
        clone._set_search_path()
        return clone

    def dry_run(self, sql: str) -> tuple[bool, str]:
        try:
            self._duckdb.execute(f"EXPLAIN {sql.rstrip(chr(59))}")
            return True, ""
        except Exception as e:
            return False, str(e)

    def raw_execute(self, sql: str) -> tuple[list[str], list, list[str]]:
        """Execute a raw SQL query bypassing validation and security checks.
        Returns (column_names, rows, types)."""
        self._duckdb.execute(sql)
        rows = self._duckdb.fetchall()
        desc = self._duckdb.description or []
        columns = [d[0] for d in desc]
        types = [str(d[1]) for d in desc]
        return columns, rows, types

    def get_schema(self) -> str:
        parts: list[str] = []
        try:
            # Respect schema_name filter if set; otherwise list all non-system schemas.
            if self._schema_name:
                self._duckdb.execute(
                    "SELECT table_schema, table_name FROM INFORMATION_SCHEMA.TABLES "
                    "WHERE table_schema = ? AND table_type = 'BASE TABLE' "
                    "ORDER BY table_name",
                    [self._schema_name],
                )
            else:
                self._duckdb.execute(
                    "SELECT table_schema, table_name FROM INFORMATION_SCHEMA.TABLES "
                    "WHERE table_schema NOT IN ('information_schema', 'pg_catalog', 'temp') "
                    "AND table_type = 'BASE TABLE' ORDER BY table_schema, table_name"
                )
            schema_table_rows = self._duckdb.fetchall()
            schemas_present = {s for s, _ in schema_table_rows}
            multi_schema = len(schemas_present) > 1
            for tschema, tname in schema_table_rows:
                try:
                    count = self._duckdb.execute(
                        f'SELECT COUNT(*) FROM "{tschema}"."{tname}"'
                    ).fetchone()[0]
                except Exception:
                    count = "?"
                # Emit schema-qualified names when there are multiple schemas or
                # the table lives outside the default schema so the LLM always
                # references the correct table.
                display_name = f"{tschema}.{tname}" if (multi_schema or tschema != DEFAULT_SCHEMA) else tname
                parts.append(f"TABLE: {display_name}  ({count:,} rows)")
                try:
                    cols = self._duckdb.execute(
                        f'DESCRIBE "{tschema}"."{tname}"'
                    ).fetchall()
                    samples = self._column_samples(tschema, tname, [c[0] for c in cols])
                    for col in cols:
                        col_name, col_type = col[0], col[1]
                        parts.append(f"  {col_name}  {col_type}"
                                     + samples.get(col_name, ""))
                except Exception:
                    parts.append("  # column info unavailable")
        except Exception as e:
            parts.append(f"# Schema introspection failed: {e}")
        return "\n".join(parts) or "(no files uploaded yet)"

    def _column_samples(self, schema: str, table: str, columns: list) -> dict:
        """``{column: " ~ e.g. 'a', 'b'"}`` — a few real values per column.

        One scan of the table's head serves every column, so this costs a single extra
        query per table. Best-effort: a table that won't sample renders exactly as it
        did before.
        """
        from pramanyx.db.schema_render import format_value_samples
        if not columns:
            return {}
        try:
            # Double every embedded quote. Column names come from a user-supplied CSV
            # header and are NEVER passed through `_safe_ident` (which guards only table
            # and schema names), so a header cell containing a `"` closes the identifier
            # and the rest of the cell executes as SQL on the workspace handle.
            quoted = ", ".join('"' + c.replace('"', '""') + '"' for c in columns)
            rows = self._duckdb.execute(
                f'SELECT {quoted} FROM "{schema}"."{table}" LIMIT 5'
            ).fetchall()
        except Exception:
            return {}
        out: dict = {}
        for i, col in enumerate(columns):
            suffix = format_value_samples([r[i] for r in rows])
            if suffix:
                out[col] = suffix
        return out

    def test(self) -> tuple[bool, str]:
        files = self.list_files()
        if not files:
            return True, "Local upload connector ready (no files uploaded yet)"
        names = [
            f["table_name"] if f["schema"] == DEFAULT_SCHEMA
            else f"{f['schema']}.{f['table_name']}"
            for f in files
        ]
        return True, f"Local upload: {len(files)} file(s) loaded as tables: {', '.join(names)}"

    def close(self) -> None:
        try:
            self._duckdb.close()
        except Exception:
            pass
