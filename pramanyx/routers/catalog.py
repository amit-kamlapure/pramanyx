"""Catalog tree endpoint."""
from __future__ import annotations

import asyncio
import contextvars
import logging
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor, wait

from fastapi import APIRouter, Depends

from pramanyx.db.connection import open_connection_for
from pramanyx.db.registry import get_meta
from pramanyx.security.authz import connection_owner_guard
from pramanyx.metastore.sync import workspace_connection_guard

logger = logging.getLogger(__name__)
# DATA-06: the doors that name a connection (a column's use, a table's history) answer only the organisation that owns
# it — the router-level guard every such router carries, so a door added here later is covered too.
router = APIRouter(tags=["catalog"], dependencies=[Depends(connection_owner_guard), Depends(workspace_connection_guard)])


def _as_count(value) -> int | None:
    """A row estimate as a number, or ``None`` when it is genuinely unknown.

    The connector layer stringifies every cell and renders SQL NULL as the literal
    string ``"NULL"``, so an unmeasured count reaches us as text, not as ``None``.
    Unknown has to stay unknown: a table nobody counted reads "—" in the UI, never
    "0 rows". Zero is a measurement and must be reserved for tables that really are
    empty.
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.upper() == "NULL":
        return None
    try:
        return int(float(text))
    except (TypeError, ValueError):
        return None


def quick_schemas(conn_id: str, conn_type: str) -> list[dict] | None:
    """This catalog's schemas, or None when they could not be read at all. Public: the Explorer's
    datasets read (`routers/exploration.py`) lists each schema's tables the way the Catalog does."""
    try:
        meta = get_meta(conn_id)
        schema_filter = meta.get("schema_name")
        # An uploads connection answers from its FILES — WITHOUT being opened.
        #
        # Its schema and table names live in the upload directory and the per-file
        # sidecars, while OPENING the connection materializes every file into
        # DuckDB: measured at 9.56s of a 9.87s tree locally, 97% of it, spent to
        # learn names that were on disk the whole time. Serverless cold-starts far
        # too often to ever reach the warm cache, so it paid that on every request.
        #
        # The branch is BEFORE `open_connection_for` deliberately — going through
        # the connector at all is what costs, so a listing must never construct one.
        if conn_type == "local_upload":
            from pramanyx.connectors.file.local_upload import uploaded_tables
            by_schema = uploaded_tables(conn_id, meta)
            if by_schema is not None:      # None → seeded/unreadable, query instead
                # row_count is None, NOT 0. This path deliberately never opens the
                # connection (that is the 9.56s it exists to avoid), so the count is
                # not unavailable-and-therefore-zero — it is simply not measured. The
                # UI renders None as "—"; a 0 here claimed every uploaded table was
                # empty.
                return [
                    {"name": s, "tables": [{"name": t, "row_count": None} for t in sorted(ts)]}
                    for s, ts in sorted(by_schema.items())
                    if not schema_filter or s == schema_filter
                ]
        db = open_connection_for(conn_id)
        # (schema, table) → measured row estimate. Populated only by the DuckDB
        # branch; empty everywhere else, which leaves those branches' own numbers
        # exactly as they were.
        sizes: dict[tuple[str, str], int | None] = {}
        # local_upload (the Workspace) is DuckDB-backed in memory, so it uses
        # the DuckDB introspection path, not the Postgres one.
        if conn_type in ("duckdb", "local_upload") or getattr(db, "dialect", "") == "duckdb":
            # Primary: INFORMATION_SCHEMA.TABLES is the only reliable cross-database
            # view in MotherDuck — duckdb_tables() leaks tables from ALL attached DBs.
            # We filter by the current database so the catalog matches the connection scope.
            rows: list = []
            current_db = ""
            try:
                # Use db.execute (not db._conn) so this works for LocalUploadConnection too.
                res = db.execute("__catalog__", "SELECT current_database()", internal=True)
                if res.rows:
                    current_db = str(res.rows[0][0])
            except Exception:
                pass
            if current_db:
                safe_db = current_db.replace("'", "''")
                rows = db.execute(
                    "__catalog__",
                    f"""
                    SELECT table_schema, table_name, NULL
                    FROM INFORMATION_SCHEMA.TABLES
                    WHERE table_type = 'BASE TABLE'
                      AND table_schema NOT IN ('information_schema','temp','pg_catalog')
                      AND table_catalog = '{safe_db}'
                    ORDER BY table_schema, table_name
                    """,
                 internal=True).rows
                # information_schema knows the NAMES but carries no row estimate, so
                # the count comes from duckdb_tables() as a SECOND, best-effort query
                # rather than a join. Two reasons it is not merged into the query
                # above: this must never be able to cost us the listing (an engine
                # without duckdb_tables() still gets its table names), and scoping by
                # `database_name` is what keeps MotherDuck's cross-database leak out —
                # the same scope the table_catalog filter applies.
                #
                # estimated_size is an estimate by name, but on a checkpointed DuckDB
                # file it matched COUNT(*) exactly where we measured it
                # (superstore.orders 9,994). An estimate is the honest number here;
                # counting 79 tables per catalog request is not affordable.
                try:
                    for _schema, _table, _size in db.execute(
                        "__catalog__",
                        f"""
                        SELECT schema_name, table_name, estimated_size
                        FROM duckdb_tables()
                        WHERE internal = false
                          AND database_name = '{safe_db}'
                        """,
                     internal=True).rows:
                        sizes[(str(_schema), str(_table))] = _as_count(_size)
                except Exception as exc:
                    logger.debug(
                        "catalog tree: row estimates unavailable for %s: %s", conn_id, exc
                    )
            # Fallback to duckdb_tables() for local DuckDB files when information_schema
            # is somehow unavailable.
            if not rows:
                rows = db.execute(
                    "__catalog__",
                    """
                    SELECT schema_name, table_name, estimated_size
                    FROM duckdb_tables()
                    WHERE internal = false
                      AND schema_name NOT IN ('information_schema','temp','pg_catalog')
                    ORDER BY schema_name, table_name
                    """,
                 internal=True).rows
        elif getattr(db, "dialect", "") == "sqlite":
            try:
                rows = list(db.catalog_tables())
            except Exception:
                db.close()
                raise
        elif getattr(db, "dialect", "") == "bigquery":
            # BigQuery has no pg_stat_user_tables and its INFORMATION_SCHEMA is
            # dataset-scoped, so the Postgres introspection below can never run
            # there — every BigQuery catalog rendered empty. __TABLES__ is a
            # single free metadata scan and carries a real row count.
            dataset = schema_filter or getattr(db, "_dataset", "")
            # A project-wide connection names no dataset: its datasets are listed and each one's tables read, one
            # dataset at a time (`__TABLES__` is dataset-scoped, and two datasets may sit in different regions). A
            # project that cannot be listed is "could not look", never "nothing there" — never the deleting [].
            from pramanyx.kernel.errors import tolerate
            try:
                datasets = [dataset] if dataset else db.datasets()
            except Exception as exc:
                tolerate(exc, "catalog: a BigQuery project's datasets could not be listed", counter="catalog.bq_datasets")
                db.close()
                return None
            rows = []
            read_any = not datasets
            for ds in datasets:
                got = db.execute(
                    "__catalog__",
                    f"SELECT dataset_id, table_id, row_count FROM `{ds}.__TABLES__` ORDER BY table_id",
                 internal=True)
                if got.error and not dataset:
                    continue                    # one dataset unread leaves the others listed
                read_any = True
                rows += got.rows
            if not read_any:
                db.close()
                return None
        elif callable(getattr(type(db), "catalog_table_names", None)):
            try:
                rows = [(s, t, None) for s, t in db.catalog_table_names()]
            except Exception:
                db.close()
                raise
        elif getattr(db, "dialect", "") != "postgres":
            # Every other engine: no pg_stat_user_tables, so the Postgres read below can only fail, and with it the
            # catalog rendered empty. The schema the connection connected to is what it reads: a server's own schemas
            # (mysql, sys, system) are not the person's data. A read that fails is "could not look", as above.
            own = str(getattr(db, "_schema_name", "") or "").replace("'", "''")
            got = db.execute(
                "__catalog__",
                "SELECT table_schema, table_name, NULL FROM INFORMATION_SCHEMA.TABLES WHERE table_type = 'BASE TABLE'"
                + (f" AND table_schema = '{own}'" if own else "") + " ORDER BY table_schema, table_name",
             internal=True)
            if got.error:
                db.close()
                return None
            rows = got.rows
        else:
            rows = db.execute(
                "__catalog__",
                """
                SELECT
                    t.table_schema,
                    t.table_name,
                    s.n_live_tup
                FROM INFORMATION_SCHEMA.TABLES t
                LEFT JOIN pg_stat_user_tables s
                    ON s.schemaname = t.table_schema
                    AND s.relname   = t.table_name
                WHERE t.table_type = 'BASE TABLE'
                  AND t.table_schema NOT IN
                      ('information_schema','pg_catalog','pg_toast')
                ORDER BY t.table_schema, t.table_name
                """,
             internal=True).rows
        # If schema_name is configured for this connection, filter to that schema only — except on Postgres, where it
        # is the connection's DEFAULT schema (its search_path), not its scope: the Explorer explores every schema the
        # connection reads (`schemas_of_connection`), so each is listed here too. A schema explored but never listed
        # could be neither seen nor turned off (2026-10-11: gold_finance and gold_governance, explored and unseen).
        if schema_filter and rows and getattr(db, "dialect", "") != "postgres":
            rows = [r for r in rows if r[0] == schema_filter]
        if (server_schema := getattr(db, "is_server_schema", None)):
            rows = [r for r in rows if not server_schema(str(r[0]))]
        db.close()
    except Exception as exc:
        # None, NOT [] — the caller reconciles the metastore to whatever comes
        # back, and an empty list means "this catalog has no schemas", which
        # DELETES every schema row it has. "I could not look" and "there is
        # nothing there" are different answers and must not share a value.
        logger.debug("catalog tree: schema query failed for %s: %s", conn_id, exc)
        return None

    schema_map: dict[str, list] = {}
    for schema, table_name, row_est in rows:
        # The measured estimate wins where we have one; otherwise whatever the
        # branch's own query returned, normalized. Both arrive as strings from the
        # connector, and both may be honestly unknown.
        count = sizes.get((str(schema), str(table_name)), _as_count(row_est))
        schema_map.setdefault(schema, []).append({"name": table_name, "row_count": count})
    return [{"name": s, "tables": t} for s, t in schema_map.items()]


#: How many catalogs the tree reads side by side.
_TREE_READERS = 8

#: How long the tree waits for the catalogs it reads before it answers without the slow ones (2026-11-16). Found live:
#: after the machine slept, one catalog's read hung on a connection that had died with the sleep — none of the
#: connectors' metadata calls carries a timeout of its own — and because the tree waits for its slowest catalog,
#: "Loading the catalog…" stood for 153 seconds while every catalog but one had answered in under three. Each reload
#: started another read of the same catalog behind it. Healthy, the whole tree answers in two to four seconds.
TREE_WAIT_SECONDS = 8.0

#: One read per catalog at a time, outliving the request that started it: a catalog still reading when the tree
#: answers goes on reading, and the next tree is answered from it. Long-lived on purpose — a `with` pool waits for
#: every read on the way out, which is the wait this exists to bound.
_reads = ThreadPoolExecutor(max_workers=_TREE_READERS * 4, thread_name_prefix="catalog-tree")
#: The reads of each catalog not yet finished, newest last: ``conn_id → [(future, started, monotonic)]``.
_reading: dict[str, list[tuple[Future, float]]] = {}
#: A read running longer than this is set aside and a fresh one started (found live, 2026-11-16: a BigQuery read stuck
#: for fourteen minutes while the same project answered a test in three seconds — a call with no timeout of its own,
#: waiting on a reply that would not come — and the one-read rule kept every later tree on it). A thread cannot be
#: stopped from outside; the stuck one is left to end, and at most `MAX_READS_PER_CATALOG` of a catalog's reads are
#: ever outstanding, so stuck ones cannot fill the pool.
READ_SET_ASIDE_SECONDS = 60.0
MAX_READS_PER_CATALOG = 3
#: What each catalog held the last time it was read: ``conn_id → (epoch seconds, schemas)``. Shown, and said to be
#: from then, for a catalog still reading — an empty catalog would teach the reader it holds nothing.
_last_read: dict[str, tuple[float, list]] = {}
_reads_lock = threading.Lock()
#: When each catalog's read last FAILED (monotonic): for `FAILED_KEPT_SECONDS` the tree says "could not look" again
#: rather than asking again. 2026-12-15: a Google Sheets connection whose grant had expired never answered, and every
#: visit to the Catalog started a fresh read and waited the whole `TREE_WAIT_SECONDS` for it — 8.0 s a visit.
FAILED_KEPT_SECONDS = 60.0
_failed_at: dict[str, float] = {}


def _read_and_keep(conn_id: str, conn_type: str) -> list[dict] | None:
    from pramanyx.routers.datasets import kept_schemas
    try:
        got = kept_schemas(conn_id, conn_type)
    except Exception as exc:  # noqa: BLE001 — one catalog that cannot be read is "could not look", never the tree's end
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "catalog tree: a catalog's schemas could not be read", counter="catalog.tree_read")
        got = None
    with _reads_lock:
        if got is None:
            _failed_at[conn_id] = time.monotonic()
        else:
            _failed_at.pop(conn_id, None)
            _last_read[conn_id] = (time.time(), got)
    return got


def forget_failed(conn_id: str | None = None) -> None:
    """Ask a catalog again at once — a person's refresh, new credentials (`_shared.forget_schemas`)."""
    with _reads_lock:
        for k in [k for k in _failed_at if conn_id is None or k == conn_id]:
            _failed_at.pop(k, None)


def read_catalog(conn_id: str, conn_type: str, context: contextvars.Context) -> tuple[Future, float]:
    """This catalog's read and when it started (monotonic): the one already under way, a new one beside a read under
    way too long — or, within `FAILED_KEPT_SECONDS` of a failed read, that failure again without asking."""
    now = time.monotonic()
    with _reads_lock:
        failed = _failed_at.get(conn_id)
        if failed is not None and now - failed < FAILED_KEPT_SECONDS:
            said: Future = Future()
            said.set_result(None)
            return said, now
        running = [(f, t) for f, t in _reading.get(conn_id, []) if not f.done()]
        newest = running[-1] if running else None
        if newest is not None and (now - newest[1] < READ_SET_ASIDE_SECONDS or len(running) >= MAX_READS_PER_CATALOG):
            _reading[conn_id] = running
            return newest
        started = _reads.submit(context.run, _read_and_keep, conn_id, conn_type)
        _reading[conn_id] = [*running, (started, now)]
        return started, now


def _stamp(at: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at))


@router.get("/catalog/{conn_id}/columns/use")
def get_column_use(conn_id: str, table: str):
    """How often each of a table's columns is used in the warehouse's own query history — what people ran there, the
    platform's own statements left out and counted apart (`sql.popularity.column_use`). Read from what is kept, and
    read again in the background when older than six hours. Said, never implied: the read off for the organisation,
    the engine refusing it (with the admin's step), or the first read still under way. No model call."""
    from pramanyx.sql.popularity import column_use
    return column_use(conn_id, table)


@router.get("/catalog/{conn_id}/tables/history")
def get_table_history(conn_id: str, table: str):
    """What changed about a table and when, newest first (`db.table_history`): columns added, taken away or given
    another type, its row count moving (at most once a day), and a person's edit of its words with who. ``since`` is
    when its shape was first kept — before then nothing was watched, and that is said, not implied."""
    from pramanyx.db.table_history import history
    from pramanyx.ontology.security_sql import tables_held
    result = history(conn_id, table)
    held_for = tables_held(conn_id)
    if held_for:
        for change in result["changes"]:
            held = held_for(change.get("table") or table)
            if held and held.rows and "rows" in change:
                change.pop("rows")
                change["rows_withheld"] = True
    return result


def reader_schemas(conn_id: str, schemas: list[dict]) -> list[dict]:
    """Withhold whole-table estimates after each shared read, including the last-good fallback."""
    if not schemas:
        return schemas

    try:
        from pramanyx.db.connection import rbac_filtered_tables
        from pramanyx.ontology.security_sql import tables_held
        from pramanyx.sql.rls import bare_name

        held_for = tables_held(conn_id)
        scoped = rbac_filtered_tables()
        if not held_for and not scoped:
            return schemas

        def visible(schema: str, table: dict) -> dict:
            name = bare_name(table["name"])
            held = held_for(f"{schema}.{table['name']}") if held_for else None
            if (held and held.rows) or (name,) in scoped or (bare_name(schema), name) in scoped:
                return dict(table, row_count=None)
            return table

        return [dict(s, tables=[visible(s["name"], t) for t in s["tables"]]) for s in schemas]
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "catalog: withholding row counts after policy lookup failed", counter="catalog.count_policy")
        return [dict(s, tables=[dict(t, row_count=None) for t in s["tables"]]) for s in schemas]


@router.get("/catalog/tree")
async def get_catalog_tree(workspace_id: str | None = None):
    """Return the full 4-level catalog hierarchy: Section → Catalog → Schema → Table.
    Scoped to `workspace_id`'s connections when given (data-path tenancy).

    Each catalog says how it was read (``read``): ``now``; ``failed`` (it could not be looked at); ``earlier`` (still
    reading after `TREE_WAIT_SECONDS`, so what it held when last read, at ``read_at``); or ``reading`` (still reading,
    and never read before — no schemas, and not because it has none)."""
    def _build_tree() -> dict:
        from pramanyx.db.registry import list_connections
        from pramanyx.metastore import accessible_catalog_ids

        # Data-path tenancy gate, now resolved through the metastore (grants).
        from pramanyx.workspace.context import current_workspace_id
        from fastapi import HTTPException
        if workspace_id and current_workspace_id() not in (None, workspace_id):
            raise HTTPException(409, "Workspace changed. Reopen the catalog.")
        allowed = accessible_catalog_ids(workspace_id)
        # Single catalog list. The Workspace (which now folds in the sample
        # ecommerce tables) is returned first by list_connections.
        listed = [c for c in list_connections() if allowed is None or c["id"] in allowed]
        # Each catalog's schemas are a round trip to its own warehouse. Read one after another, the first tree of a
        # session waited for the SUM of them: 17.1 s measured live on 2026-10-09 (two BigQuery projects, a Sheets
        # connection and five more), behind "Loading the catalog…" — the usability walk-through's finding. Read side by
        # side it waits for the slowest — and, since 2026-11-16, for no longer than `TREE_WAIT_SECONDS`. Each read runs
        # in a copy of this request's context; the metastore reconcile below stays one at a time.
        parent = contextvars.copy_context()
        started = [read_catalog(c["id"], c.get("conn_type", "duckdb"), parent.copy()) for c in listed]
        reads = [f for f, _ in started]
        # A read that has already run past the wait is not waited for again: it is shown as it was last read (or as
        # still reading) until it ends — one catalog that never answers cost every visit the whole wait.
        at = time.monotonic()
        wait([f for f, t in started if at - t < TREE_WAIT_SECONDS], timeout=TREE_WAIT_SECONDS)
        entries = []
        for conn_info, read in zip(listed, reads):
            cid = conn_info["id"]
            introspected = read.result() if read.done() else None
            if read.done():
                state, read_at = ("now" if introspected is not None else "failed"), time.time()
                schemas = introspected or []
            else:
                earlier = _last_read.get(cid)
                state = "earlier" if earlier else "reading"
                read_at = earlier[0] if earlier else 0.0
                schemas = list(earlier[1]) if earlier else []
            # Keep the metastore's first-class Schema rows tracking live introspection
            # (catalog.schema namespace). Best-effort — never break the tree build.
            #
            # SKIPPED when introspection FAILED, because this reconcile deletes: a
            # connection that could not be opened used to report zero schemas, and
            # this call then removed every schema row the catalog had. A GET that
            # destroys metadata whenever a database blinks is not a read. The next
            # successful request re-inserted them, so the damage showed up as write
            # churn rather than as an error — store_metastore had 1701 writes in
            # production against single digits for every other store. Skipped too for
            # a catalog still reading: what it holds now is not known yet.
            if introspected is not None:
                try:
                    from pramanyx.metastore import set_catalog_schemas
                    set_catalog_schemas(cid, [s["name"] for s in schemas])
                except Exception as exc:
                    from pramanyx.kernel.errors import tolerate
                    tolerate(exc, "metastore schema sync", counter="metastore.schema_sync")
            entries.append({
                "conn_id": cid,
                "name": conn_info["name"],
                "conn_type": conn_info.get("conn_type", ""),
                "builtin": conn_info.get("builtin", False),
                "schemas": reader_schemas(cid, schemas),
                "read": state,
                "read_at": _stamp(read_at) if read_at else "",
            })

        # A grant can be withdrawn while the warehouses respond.
        current = accessible_catalog_ids(workspace_id)
        if current is not None:
            entries = [entry for entry in entries if entry["conn_id"] in current]
        return {"sections": [{"id": "connections", "label": "Catalogs", "entries": entries}]}

    # Carry the caller's identity into the worker that scopes the returned counts.
    return await asyncio.to_thread(_build_tree)
