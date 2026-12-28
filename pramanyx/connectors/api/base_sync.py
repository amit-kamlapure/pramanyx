"""RestApiSync — base class for all REST API connectors.

Pattern: sync REST API data → materialize into local DuckDB mirror → serve queries.
The rest of the Pramanyx pipeline (SQL generation, ontology, profiling, domain intel)
works completely unchanged — it just sees a DuckDB connection.

Subclasses implement:
  _objects()                    → list of object names to sync
  _fetch_page(obj, after, since) → (records: list[dict], next_cursor: str | None)

The mirror and its checkpoint commit together. Older installations start from
sync_state_{conn_id}.json until the first write to the mirror.

An incremental sync must leave the mirror as a full sync of the same data would
(Arc SV-3, the reload oracle — tests/unit/test_api_sync_rebuild.py). One
thing it cannot see is a deletion at the source, of a record or of a field from
every record: it fetches only what changed, and a deleted record does not come
back to say so. Deletions are seen only by a full sync, which replaces the table.
"""
from __future__ import annotations

import json
import logging
from abc import abstractmethod
from collections.abc import Callable
from datetime import datetime, timezone

import duckdb

from pramanyx.connectors.base import Connector
from pramanyx.db.doors import through_door
from pramanyx.control_plane.contracts.execution import QueryResult
from pramanyx.db.paths import state_dir
from pramanyx.db.quoting import quote_ident

logger = logging.getLogger(__name__)

# Through `state_dir()`, like every other per-connection generated store — so
# `PRAMANYX_STATE_DIR` isolates it (both hermeticity lists already carry that env, so this
# needed no new one) and the IN-4 data home reaches it once `migrate-state` has run.
# These were `Path("data/api_sync")` / `Path("data")`: invisible to both isolation lists,
# and a migration would have moved every store EXCEPT the API sync state. Module constants
# on purpose — the house convention `db/paths.state_dir` documents, which conftest meets by
# setting the env before any app import.
_STATE_ROOT = state_dir()
_SYNC_ROOT  = _STATE_ROOT / "api_sync"
MAX_ROWS    = 2_000
FULL_SYNC_LOOKBACK_DAYS = 730   # 2 years of history on first sync
# The column an incremental sync replaces changed rows by. Matched without case, as DuckDB
# matches names — Salesforce spells it `Id`. An object without it is always synced in full.
KEY_COLUMN  = "id"


class MirrorSchemaError(ValueError):
    """The candidate cannot safely replace the current projection."""


def _source_window(entry: dict) -> dict | None:
    # Catalog displays "Full collection" unless a delta has a lower bound.
    # Omit ambiguous legacy evidence instead of implying a full read.
    window = entry.get("source_window")
    if isinstance(window, dict):
        if window.get("mode") == "full" and window.get("since") is None:
            return window
        if window.get("mode") == "incremental" and window.get("since"):
            return window
    return None


def _full_window(entry: dict, now: datetime) -> dict | None:
    """Older checkpoints dated every successful delta as last_complete.
    Only carry that date forward with evidence of a matching full read.
    """
    latest = _source_window(entry)
    if not latest:
        return None
    incremental = latest["mode"] == "incremental"
    window = entry.get("last_full_window") if incremental else latest
    if (not isinstance(window, dict) or window.get("mode") != "full" or window.get("since") is not None
            or type(window.get("pages")) is not int or window["pages"] < 1
            or latest.get("started_at") != entry.get("last_sync")):
        return None
    try:
        start = datetime.fromisoformat(window["started_at"])
        finish = datetime.fromisoformat(window["finished_at"])
        completed = datetime.fromisoformat(entry["last_complete"])
        watermark = datetime.fromisoformat(entry["last_sync"])
        if start <= finish <= completed <= now and (not incremental or completed <= watermark <= now):
            return window
    except (KeyError, TypeError, ValueError):
        pass
    return None


class RestApiSync(Connector):
    """Base for REST API connectors. Subclasses add _objects() + _fetch_page()."""

    connector_category = "api"
    key_column = KEY_COLUMN
    supports_incremental = True
    validated_pages = False
    # A fixed projection can publish a keyed table even on an empty first sync.
    snapshot_fields: dict[str, dict[str, str]] = {}
    # DE-1 — the mirror is a DuckDB file this connector writes on every sync; the door's checks are the read-only
    # boundary for a person's or a model's statement, said on every result's doors.
    engine_read_only = False

    def is_healthy(self) -> bool:
        """For the pool (DE-3d): the mirror's DuckDB answers; the API behind it is the next sync's affair."""
        return self._handle_answers(getattr(self, "_duckdb", None))
    dialect            = "duckdb"

    def __init__(
        self,
        dsn: str = "",
        schema_name: str | None = None,
        connection_id: str = "",
        meta: dict | None = None,
    ) -> None:
        self._connection_id = connection_id
        self._meta = meta or {}
        self._db_path = _SYNC_ROOT / f"{connection_id}.duckdb"
        self._state_path = _STATE_ROOT / f"sync_state_{connection_id}.json"
        _SYNC_ROOT.mkdir(parents=True, exist_ok=True)
        self._duckdb = duckdb.connect(str(self._db_path))
        self._catalog = self._duckdb.execute("SELECT current_database()").fetchone()[0]

    def _main_table(self, name: str) -> str:
        # A temporary relation can shadow even main.<name> in DuckDB.
        return '"{}"."main"."{}"'.format(self._catalog.replace('"', '""'), name.replace('"', '""'))

    def _snapshot_tables(self) -> set[str]:
        return {row[0] for row in self._duckdb.execute(
            "SELECT table_name FROM INFORMATION_SCHEMA.TABLES WHERE table_catalog = ? "
            "AND table_schema = 'main' AND table_type = 'BASE TABLE'", [self._catalog]).fetchall()}

    # ── Sync state ─────────────────────────────────────────────────────────────

    def _load_state(self) -> dict:
        if self._duckdb.execute(
            "SELECT 1 FROM INFORMATION_SCHEMA.TABLES WHERE table_catalog = current_database() "
            "AND table_schema = '_pramanyx_mirror' AND table_name = 'checkpoint'"
        ).fetchone():
            return json.loads(self._duckdb.execute("SELECT body FROM _pramanyx_mirror.checkpoint").fetchone()[0])
        # A legacy sidecar can outlive a purged or rebuilt DuckDB. Never use
        # that watermark to skip the initial download into an empty mirror.
        try:
            if self._state_path.exists():
                legacy = json.loads(self._state_path.read_text())
                tables = self._snapshot_tables()
                return {obj: entry for obj, entry in legacy.items()
                        if self._table_name(obj) in tables and isinstance(entry, dict)}
        except (OSError, ValueError, AttributeError):
            logger.warning("Unreadable legacy checkpoint. The next sync will fetch a full snapshot.")
        return {}

    def _save_state(self, state: dict) -> None:
        # Keep bookkeeping out of main (the catalog of provider collections).
        self._duckdb.execute("CREATE SCHEMA IF NOT EXISTS _pramanyx_mirror")
        self._duckdb.execute("CREATE OR REPLACE TABLE _pramanyx_mirror.checkpoint AS SELECT ? AS body",
                             [json.dumps(state)])

    @staticmethod
    def _table_name(obj: str) -> str:
        return obj.lower().replace("-", "_").replace(" ", "_")

    # ── Subclass contract ──────────────────────────────────────────────────────

    @abstractmethod
    def _objects(self) -> list[str]:
        """Return the list of API object names to sync (e.g. ["charges", "customers"])."""
        ...

    @abstractmethod
    def _fetch_page(
        self,
        obj: str,
        after: str | None,
        since: datetime | None,
    ) -> tuple[list[dict], str | None]:
        """
        Fetch one page of records for `obj`.
        `after`  — pagination cursor (None for first page)
        `since`  — only return records modified after this datetime (None = all)
        Returns (records, next_cursor).  next_cursor is None when done.
        """
        ...

    _json_fields: tuple[str, ...] = ()
    _column_translation = str.maketrans(".-", "__")

    def _flatten(self, record: dict, prefix: str = "", *, origins=None, path=()) -> dict:
        """Refuse two different provider paths mapping to one column, even across pages."""
        if origins is None:
            origins = {}
        flat: dict = {}
        for k, v in record.items():
            key = f"{prefix}{k}".translate(self._column_translation)
            source = (*path, k)
            if isinstance(v, dict) and k not in self._json_fields:
                flat.update(self._flatten(v, prefix=f"{key}_", origins=origins, path=source))
                continue
            if origins.setdefault(key, source) != source:
                raise MirrorSchemaError("Ambiguous mirror columns")
            if isinstance(v, (list, dict)):
                flat[key] = json.dumps(v)
            else:
                flat[key] = str(v) if v is not None else None
        return flat

    # ── Full / incremental sync ────────────────────────────────────────────────

    def sync_object(self, obj: str, since: datetime | None = None, *,
                    guard: Callable[[], None] | None = None,
                    before_commit: Callable[[dict[str, str]], None] | None = None) -> int:
        """Sync one API object. Returns count of records written.

        `since` set → incremental: the records changed since then replace their rows by
        key_column. `since` None → full: every record is fetched and the table is replaced,
        which is the only way a deletion at the source reaches the mirror. An object with no
        key_column, or no table yet, has nothing to replace rows by — appended, every changed
        row would sit in the mirror twice — so its sync is a full one whatever `since` says.
        A background grant can veto the staged projection up to the commit.
        """
        if obj not in self._objects():
            raise ValueError("Collection outside this connection")
        state = self._load_state()
        name = self._table_name(obj)
        previous = self._table_shape(name)
        started = datetime.now(timezone.utc)
        if (not self.supports_incremental or self.key_column.lower() not in {c.lower() for c in previous}
                or (since and (not since.tzinfo or since > started))):
            since = None

        # An abrupt process exit leaves a visible unfinished attempt. The previous
        # successful window stays intact. Never advance the cursor on a partial read.
        prior = state.get(obj, {})
        state[obj] = {**prior, "pending_since": started.isoformat()}
        self._save_state(state)
        try:
            records, pages = self._download(obj, since, guard)
            finished = datetime.now(timezone.utc)
            self._duckdb.execute("BEGIN TRANSACTION")
            try:
                self._publish(obj, name, previous, records, since)
                current = self._table_shape(name)
                table = self._main_table(name)
                rows = self._duckdb.execute(f"SELECT count(*) FROM {table}").fetchone()[0] if current else 0
                # A watermark at the end would skip edits made during pagination.
                entry = dict(last_sync=started.isoformat(), rows=rows, fetched=len(records))
                if self.validated_pages:
                    # Advance the incremental watermark without redating the
                    # last full membership check, even for an empty delta.
                    if since is None:
                        complete = datetime.now(timezone.utc).isoformat()
                    else:
                        full = _full_window(prior, started)
                        complete = prior["last_complete"] if full else None
                        if full:
                            entry["last_full_window"] = full
                    entry.update(
                        last_complete=complete,
                        source_window=dict(mode="incremental" if since else "full",
                                           since=since.isoformat() if since else None,
                                           started_at=started.isoformat(), finished_at=finished.isoformat(),
                                           pages=pages),
                        schema_change=dict(
                            added=len(current.keys() - previous.keys()) if previous else 0,
                            removed=len(previous.keys() - current.keys()),
                            changed=sum(current[k] != previous[k] for k in current.keys() & previous.keys()),
                        ),
                    )
                state[obj] = entry
                self._save_state(state)
                if before_commit:
                    before_commit(current)
                if guard:
                    guard()
                self._duckdb.execute("COMMIT")
            except BaseException:
                self._duckdb.execute("ROLLBACK")
                raise
        except Exception as exc:
            # Both manual and Fabric callers arrive here. No provider text,
            # cursors, field names or record values belong in the checkpoint.
            state[obj] = {**prior, "failed_at": datetime.now(timezone.utc).isoformat(),
                          "failure": "schema" if isinstance(exc, MirrorSchemaError) else "refresh"}
            state[obj].pop("pending_since", None)
            self._save_state(state)
            raise
        logger.info("API sync: %s.%s → %d records", self._connection_id, obj, len(records))
        return len(records)

    def _download(self, obj, since, guard=None):
        cursor = None
        records: list[dict] = []
        cursors: set[str] = set()
        while True:
            if guard:
                guard()
            page, next_cursor = self._fetch_page(obj, after=cursor, since=since)
            if guard:
                guard()
            records.extend(page)
            if not next_cursor:
                return records, len(cursors) + 1
            if next_cursor in cursors:
                raise ValueError("Repeated pagination cursor")
            cursors.add(next_cursor)
            cursor = next_cursor

    def _publish(self, obj, name, previous, records, since):
        """Only called inside the transaction that also publishes the checkpoint."""
        fields = self.snapshot_fields.get(obj)
        table = self._main_table(name)
        if not records and not fields:
            if since is None and self.validated_pages and not previous:
                # An empty first response still has the provider's identity column.
                self._duckdb.execute(f"CREATE TABLE {table} ({quote_ident(self, self.key_column)} VARCHAR)")
            elif since is None and previous and self.validated_pages:
                # An explicitly empty full read retains the known table shape.
                self._duckdb.execute(f"DELETE FROM {table}")
            return
        if self.validated_pages and len({r[self.key_column] for r in records}) != len(records):
            raise ValueError("Duplicate record ID in API response")
        origins = {}
        flat_records = [self._flatten(r, origins=origins) for r in records]
        keys = list(fields) if fields else sorted({k for r in flat_records for k in r})
        if (len({k.lower() for k in keys}) != len(keys)
                or any(not k or '"' in k or "\x00" in k for k in keys)):
            raise MirrorSchemaError("Invalid or ambiguous mirror columns")
        tmp = quote_ident(self, f"_tmp_{name}")
        self._load_records(tmp, keys, flat_records)
        if fields and since is None:
            self._replace_keyed_snapshot(table, tmp, fields)
        elif since is None:
            self._duckdb.execute(f"CREATE OR REPLACE TABLE {table} AS SELECT * FROM {tmp}")
        else:
            self._merge_page_set(table, tmp, list(previous), keys)
        self._duckdb.execute(f"DROP TABLE {tmp}")

    def _replace_keyed_snapshot(self, table: str, tmp: str, fields: dict[str, str]) -> None:
        # CREATE TABLE AS discards constraints. Keep the key on fixed projections.
        columns = ", ".join(f"{quote_ident(self, k)} {dtype}" for k, dtype in fields.items())
        self._duckdb.execute(
            f"CREATE OR REPLACE TABLE {table} ({columns}, PRIMARY KEY ({quote_ident(self, self.key_column)}))")
        self._duckdb.execute(f"INSERT INTO {table} BY NAME SELECT * FROM {tmp}")

    def _merge_page_set(self, table: str, tmp: str, columns: list[str], all_keys: list[str]) -> None:
        known = {c.lower() for c in columns}
        id_col = quote_ident(self, self.key_column)
        for key in all_keys:
            if key.lower() not in known:
                self._duckdb.execute(f"ALTER TABLE {table} ADD COLUMN {quote_ident(self, key)} VARCHAR")
        self._duckdb.execute(f"DELETE FROM {table} WHERE {id_col} IN (SELECT {id_col} FROM {tmp})")
        self._duckdb.execute(f"INSERT INTO {table} BY NAME SELECT * FROM {tmp}")

    def _table_shape(self, table_name: str) -> dict[str, str]:
        return dict(self._duckdb.execute(
            "SELECT column_name, data_type FROM INFORMATION_SCHEMA.COLUMNS "
            "WHERE table_catalog = current_database() AND table_schema = 'main' AND table_name = ? "
            "ORDER BY ordinal_position", [table_name]).fetchall())

    def _table_columns(self, table_name: str) -> list[str]:
        return list(self._table_shape(table_name))

    def _load_records(self, tmp: str, keys: list[str], flat_records: list[dict]) -> None:
        """The records as a temp table of named VARCHAR columns, a missing key read as NULL
        (`_flatten` makes every value a string or None). This was `register(tmp, records)`:
        DuckDB scans a DataFrame or an Arrow table, never a list of dicts, so every sync
        raised before it wrote a row."""
        self._duckdb.execute(
            f"CREATE OR REPLACE TEMP TABLE {tmp} ("
            + ", ".join(f"{quote_ident(self, k)} VARCHAR" for k in keys) + ")")
        if not flat_records:
            return
        self._duckdb.executemany(
            f"INSERT INTO {tmp} VALUES ({', '.join('?' for _ in keys)})",
            [[r.get(k) for k in keys] for r in flat_records])

    def sync_all(self, incremental: bool = True, *, guard: Callable[[], None] | None = None) -> dict[str, int]:
        """Sync selected objects. Pass incremental=False for explicit full
        replacement, including removal of absent IDs. Returns {object: row_count}.
        """
        state   = self._load_state()
        results = {}
        for obj in self._objects():
            if guard:
                guard()
            since = None
            if incremental and obj in state:
                try:
                    since = datetime.fromisoformat(state[obj]["last_sync"])
                except Exception:
                    pass
            try:
                count = self.sync_object(obj, since=since, guard=guard)
                results[obj] = count
            except Exception as exc:
                logger.warning("API sync failed for %s.%s: %s", self._connection_id, obj, type(exc).__name__)
                results[obj] = -1
        return results

    def sync_status(self) -> dict:
        """Read local evidence only. last_sync is the change-feed watermark.
        last_complete and snapshot age refer to the last validated full read.
        """
        stored = self._load_state()
        tables = self._snapshot_tables()
        selected = self._objects()
        tables.intersection_update(self._table_name(obj) for obj in selected)
        state = {}
        stamps = []
        now = datetime.now(timezone.utc)
        for obj in selected:
            entry = stored.get(obj, {}).copy()
            if self._table_name(obj) not in tables:
                # A valid empty snapshot still has a table. Keep failure/attempt
                # information even when there is no longer a usable snapshot.
                entry = {k: v for k, v in entry.items() if k in ("pending_since", "failed_at", "failure")}
            # Preserve the watermark for delta retries and Fabric even when
            # no historical full-read date can be established.
            try:
                stamp = entry["last_sync"]
                stamps.append(stamp if datetime.fromisoformat(stamp) <= now else None)
            except (KeyError, ValueError, TypeError):
                stamps.append(None)
            if not _source_window(entry):
                entry.pop("source_window", None)
            full = _full_window(entry, now) if self.validated_pages else None
            if not full:
                entry.pop("last_full_window", None)
                entry.pop("last_complete", None)
            entry["age_seconds"] = (
                int((now - datetime.fromisoformat(full["started_at"])).total_seconds()) if full else None)
            entry["deletions_reconciled"] = bool(
                full and entry["source_window"]["mode"] == "full"
                and not entry.get("pending_since") and not entry.get("failed_at"))
            state[obj] = entry
        # A partial run must not present the newest object as the freshness of all.
        complete = [item.get("last_complete") for item in state.values()]
        return {
            "connection_id": self._connection_id,
            "synced_objects": sorted(tables),
            "last_sync": min(stamps) if stamps and all(stamps) else None,
            "last_complete": min(complete) if complete and all(complete) else None,
            "deletions_reconciled": bool(state) and all(item["deletions_reconciled"] for item in state.values()),
            "failed_objects": [obj for obj in selected if state.get(obj, {}).get("failed_at")],
            "last_sync_per_object": state,
            "total_tables": len(tables),
        }

    # ── DatabaseConnection ABC ─────────────────────────────────────────────────

    param_style = "duckdb"

    def _bind_execute(self, sql: str, params: dict):
        self._duckdb.execute(sql, params)
        cols = [d[0] for d in self._duckdb.description] if self._duckdb.description else []
        return cols, self._duckdb.fetchall()

    def execute(self, hypothesis_id: str, sql: str, *, sql_dialect: str | None = None, internal: bool = False) -> QueryResult:
        result = through_door(self, sql, sql_dialect, lambda statement: self._duckdb_read(
            self._duckdb, hypothesis_id, statement, MAX_ROWS), internal=internal)
        if internal and not result.error and hypothesis_id in {"__catalog__", "__explorer_catalog__", "__schemas__"}:
            self._filter_metadata(result)
        return result

    def execute_bounded(self, hypothesis_id: str, sql: str, max_rows: int, *,
                        sql_dialect: str | None = None, internal: bool = False) -> QueryResult:
        """Up to ``max_rows`` rows — the cross-source reads and key measurements read past MAX_ROWS."""
        return through_door(self, sql, sql_dialect, lambda statement: self._duckdb_read(self._duckdb, hypothesis_id, statement, max(1, max_rows)), internal=internal)

    def dry_run(self, sql: str) -> tuple[bool, str]:
        try:
            self._duckdb.execute(f"EXPLAIN {sql.rstrip(';')}")
            return True, ""
        except Exception as e:
            return False, str(e)

    @staticmethod
    def is_server_schema(schema: str) -> bool:
        """Only the REST mirror reserves this DuckDB namespace for sync state."""
        return schema.casefold() == "_pramanyx_mirror"

    def _retired_tables(self, state: dict) -> set[str]:
        # Only checkpointed provider tables in main belong to this selection.
        # Neither a matching user table elsewhere nor a custom table is retired.
        retired = (state.keys() & set(getattr(self, "allowed_objects", ()))) - set(self._objects())
        return {self._table_name(obj) for obj in retired if state[obj].get("last_sync")}

    def _filter_metadata(self, result: QueryResult) -> None:
        """Apply the same projection to DuckDB's catalog, estimates and schema picker.

        Catalog reads INFORMATION_SCHEMA and duckdb_tables() directly. Keep the
        measured counts on surviving rows. Never rewrite user SQL or drop a table.
        """
        columns = result.columns
        if not result.rows or not columns or columns[0] not in ("table_schema", "schema_name"):
            return  # e.g. the current_database() probe
        retired = self._retired_tables(self._load_state())
        rows = [row for row in result.rows if not self.is_server_schema(row[0])]
        if retired and columns[1:2] == ["table_name"]:
            rows = [row for row in rows if row[0] != "main" or row[1] not in retired]
        elif retired and len(columns) == 1 and not (self._snapshot_tables() - retired):
            rows = [row for row in rows if row[0] != "main"]
        result.row_count -= len(result.rows) - len(rows)
        result.rows = rows

    def catalog_table_names(self) -> list[tuple[str, str]]:
        """Explorer enumerates base tables separately from Catalog's schema picker."""
        result = self.execute(
            "__explorer_catalog__",
            "SELECT table_schema, table_name FROM INFORMATION_SCHEMA.TABLES "
            "WHERE table_catalog = current_database() AND table_type = 'BASE TABLE' "
            "AND table_schema NOT IN ('information_schema', 'pg_catalog', 'temp') "
            "ORDER BY table_schema, table_name",
            internal=True,
        )
        if result.error:
            raise RuntimeError("Could not list mirror tables")
        return [(schema, table) for schema, table in result.rows]

    def get_schema(self) -> str:
        lines: list[str] = []
        try:
            self._duckdb.execute(
                "SELECT table_name, column_name, data_type "
                "FROM INFORMATION_SCHEMA.COLUMNS "
                "WHERE table_catalog = ? AND table_schema = 'main' "
                "ORDER BY table_name, ordinal_position", [self._catalog]
            )
            rows = self._duckdb.fetchall()
            from collections import OrderedDict
            table_cols: "OrderedDict[str, list[tuple[str, str]]]" = OrderedDict()
            for tname, col, dtype in rows:
                table_cols.setdefault(tname, []).append((col, dtype))
            state = self._load_state()
            retired = self._retired_tables(state)
            # Canonical house format + A2 head samples (the bracketed one-liner hid
            # every column from the schema-linker and the data catalog).
            from pramanyx.db.schema_render import column_head_samples
            def _run(sql):
                self._duckdb.execute(sql)
                return self._duckdb.fetchall()
            for tname, cols in table_cols.items():
                if tname in retired:
                    continue
                row_count = state.get(tname, {}).get("rows", "?")
                lines.append(f"TABLE: {tname}  ({row_count} rows)")
                samples = column_head_samples(
                    _run, self._main_table(tname), [c for c, _ in cols])
                for col, dtype in cols:
                    lines.append(f"  {col}  {dtype}" + samples.get(col, ""))
                lines.append("")
        except Exception as e:
            lines.append(f"# Schema introspection failed: {e}")
        return "\n".join(lines) or f"(no data synced yet — run POST /connections/{self._connection_id}/sync)"

    def close(self) -> None:
        session = getattr(self, "_session", None)
        if session is not None:
            session.close()
        try:
            self._duckdb.close()
        except Exception:
            pass


class ScopedApiSync(RestApiSync):
    """Only the selected collections may be probed or synced. No account-wide probe."""

    validated_pages = True
    provider: str
    allowed_objects: tuple[str, ...]

    def __init__(self, dsn="", schema_name=None, connection_id="", meta=None):
        selection = (meta or {}).get("objects", "")
        if not isinstance(selection, str):
            raise ValueError("Use a comma-separated list of objects")
        selected = [o.strip() for o in selection.split(",") if o.strip()]
        if (selection.strip() and not selected) or not set(selected) <= set(self.allowed_objects):
            raise ValueError(f"Choose {self.provider} objects from {', '.join(self.allowed_objects)}")
        self._obj_list = list(dict.fromkeys(selected or self.allowed_objects))
        super().__init__(dsn, schema_name, connection_id, meta)

    def _objects(self) -> list[str]:
        return self._obj_list.copy()

    def _check_object(self, obj):
        if obj not in self._obj_list:
            raise ValueError(f"Object outside this {self.provider} connection")

    def test(self) -> tuple[bool, str]:
        for obj in self._objects():
            try:
                self._fetch_page(obj, after=None, since=None, limit=1)
            except Exception as exc:
                status = getattr(getattr(exc, "response", None), "status_code", None)
                reason = f"HTTP {status}" if status else "unexpected or unavailable response"
                return False, f"{self.provider} could not read {obj} ({reason}). Check read permissions and retry."
        return True, f"{self.provider} read access verified for {', '.join(self._objects())}"
