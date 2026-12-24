"""Manual, scheduled and streaming materializations. Each step attempts one page.

Append and change logs use immutable rows and a strictly increasing integer key.
Snapshot CDC compares a complete bounded read against the last committed values.
The source read can be repeated after a crash. Only the writer that still owns
the expected revision can commit the output, audit record and cursor together.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from contextlib import closing, contextmanager
from decimal import Decimal, localcontext
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from pramanyx.connectors.extensions import API_MIRROR_ENGINES
from pramanyx.db.admission import reserve
from pramanyx.db.connection import gate_user_sql, open_connection_for, result_cache_tenancy, rbac_filtered_tables
from pramanyx.db.errors import CONNECTION, TIMEOUT, classify_error
from pramanyx.db.registry import get_conn_type, get_dsn, get_meta, list_connections
from pramanyx.govern.retrieval_trim import caller_clearances
from pramanyx.govern.tags import check
from pramanyx.metastore.models import catalog_securable, schema_securable, table_securable
from pramanyx.kernel.registries.exclusions import is_table_off
from pramanyx.metastore import scoped_to_workspace
from pramanyx.org.context import current_actor, current_org_id, current_user_id
from pramanyx.pipeline import cdc, lakehouse, native_cdc, runner
from pramanyx.pipeline.cdc import Held
from pramanyx.pipeline.runner import store as _store
from pramanyx.rbac.deps import gate_permission
from pramanyx.rbac.permissions import Permission
from pramanyx.security.authz import get_principal, local_operator, require_identity_enabled
from pramanyx.util.time import now_iso_z
from pramanyx.workspace.context import current_workspace_id

logger = logging.getLogger(__name__)
router = APIRouter(
    prefix="/pipelines/{conn_id}",
    tags=["Incremental pipelines"],
    lifespan=runner.lifespan,
    dependencies=[gate_permission(Permission.RESOURCE_READ), gate_permission(Permission.ANALYSIS_RUN)],
    responses={
        403: {"description": "The caller lacks permission or the current policy cannot be verified."},
        404: {"description": "The connection, pipeline or output is unavailable in this scope."},
    },
)
_WRITE = [gate_permission(Permission.RESOURCE_WRITE)]
_CONFLICT = {409: {"description": "Refresh to resolve a conflicting name, revision or automation change."}}
FABRIC_ENGINES = ("duckdb", "postgres", "local_upload", "sqlite", *API_MIRROR_ENGINES)
SOURCE_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
_INTEGER = re.compile(r"U?(?:(?:TINY|SMALL|BIG|HUGE)?INT(?:EGER)?|INT[248])")
_NUMERIC = re.compile(r"DECIMAL|NUMERIC|FLOAT[48]?|REAL|DOUBLE")
_STALE = "Another request changed this pipeline. Refresh to see the saved checkpoint."


class PipelineDefinition(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    table: str = Field(min_length=1, max_length=260)
    key: str = Field(min_length=1, max_length=128)
    measure: str = Field(min_length=1, max_length=128)
    mode: Literal["append", "snapshot", "log", "sqlserver"] = "append"
    capture: str | None = Field(default=None, max_length=100)
    format: lakehouse.Format | None = None
    entity: str | None = Field(default=None, min_length=1, max_length=128)
    operation: str | None = Field(default=None, min_length=1, max_length=128)


class PipelineBatch(BaseModel):
    revision: int = Field(ge=0, strict=True)
    size: int = Field(ge=1, le=500, strict=True)
    ceiling: Decimal | None = Field(default=None, ge=0, max_digits=30, decimal_places=10)


class PipelineStart(PipelineBatch):
    generation: int = Field(ge=0, strict=True)
    minutes: int = Field(ge=1, le=1440, strict=True)
    poll_seconds: int | None = Field(default=None, ge=2, le=59, strict=True)
    retries: int = Field(default=runner.DEFAULT_RETRIES, ge=0, le=5, strict=True)


class PipelinePause(BaseModel):
    generation: int = Field(ge=1, strict=True)


class PipelineSource(BaseModel):
    table: str
    catalog: str | None = None
    keys: list[str]
    measures: list[str]
    operations: list[str]
    capture: str | None = None


class PipelineState(PipelineDefinition):
    id: str
    status: str
    revision: int
    cursor: str | None
    upper: str | None
    target: int | None
    processed: int
    live: int = 0
    inserted: int = 0
    updated_rows: int = 0
    deleted: int = 0
    total: str
    batches: int
    error: str
    size: int
    ceiling: str | None
    updated: str


class PipelineClock(BaseModel):
    available: bool
    enabled: bool
    generation: int
    minutes: int
    poll_seconds: int | None = None
    retries: int = runner.DEFAULT_RETRIES
    due: float | None = None
    checked: str | None = None
    tries: int = 0
    error: str = ""
    size: int | None = None
    ceiling: str | None = None


class PipelineAttempt(BaseModel):
    revision: int
    updated: str
    automatic: bool = False
    attempt: int = 1
    retry_in: int | None = None
    size: int
    count: int
    first: str | None
    cursor: str | None
    upper: str | None
    ceiling: str | None
    error: str


class PipelineCreated(PipelineState):
    automation: PipelineClock


class PipelineDetail(PipelineCreated):
    history: list[PipelineAttempt]


class PipelineStepResult(PipelineCreated):
    receipt: PipelineAttempt


def source_digest(parts):
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def _owner(request: Request, conn_id: str) -> str:
    from pramanyx.rbac.agent_gate import is_agent_request
    from pramanyx.security.service_principals import headers_present

    # A personal pipeline cannot inherit an agent's narrower grant or let a
    # delegated request schedule work later under the operator's authority.
    if is_agent_request(request) or headers_present(request):
        raise HTTPException(403, "Pipelines require a personal session.")
    return pipeline_scope(conn_id, get_principal(request))


def pipeline_scope(conn_id, principal, *, fabric=False):
    from pramanyx.kernel.registries import object_policies

    if (require_identity_enabled() != (principal is not None) or not current_actor()
            or (principal and (current_user_id(), current_org_id()) != (principal.user_id, principal.org_id))):
        raise HTTPException(403, "The operator could not be verified.")
    if principal and (not principal.user_id.strip() or principal.user_id == "anonymous"
                      or current_actor() != principal.user_id):
        raise HTTPException(403, "A named operator is required.")
    tenancy = result_cache_tenancy()
    if not tenancy or tenancy.startswith("rp-blocked:") or not object_policies.applies():
        raise HTTPException(403, "The current access policy could not be verified.")
    org = principal.org_id if principal else current_org_id()
    user = principal.user_id if principal else local_operator()
    available = scoped_to_workspace(list_connections(org_id=org), key="id")
    engines = FABRIC_ENGINES if fabric else (
        "duckdb", "postgres", "mssql", "trino", "local_upload")
    if not any(c["id"] == conn_id and c["conn_type"] in engines for c in available):
        raise HTTPException(404, "Choose an available pipeline connection.")
    if not check(catalog_securable(conn_id), caller_clearances()).allowed:
        raise HTTPException(403, "This catalog is unavailable.")
    if get_conn_type(conn_id) in ("mssql", "trino"):
        # These connectors bind the remote endpoint and namespace in metadata.
        return source_digest([org, user, current_workspace_id(), tenancy, conn_id,
                        get_dsn(conn_id), sorted(get_meta(conn_id).items())])
    return source_digest([org, user, current_workspace_id(), tenancy, conn_id,
                    get_dsn(conn_id), get_meta(conn_id).get("schema_name")])


@contextmanager
def open_source(conn_id):
    # Interrupt in the driver, then join before returning the handle to its pool.
    # Timing out a task alone would release ownership with the query still live.
    try:
        handle = open_connection_for(conn_id)
    except HTTPException:
        raise
    except Exception as exc:
        if classify_error(exc) in (CONNECTION, TIMEOUT):
            raise TemporaryRead() from None
        raise HTTPException(503, "Cannot open this source. Check the connection and installed driver.") from None
    with closing(handle) as db:
        deadline = time.monotonic() + 30
        timer = threading.Timer(30, db.interrupt)
        timer.start()
        try:
            try:
                yield db
            finally:
                # A driver interrupted by our own deadline may report cancellation.
                if time.monotonic() >= deadline:
                    raise TimeoutError("Source read exceeded 30 seconds")
        finally:
            timer.cancel()
            timer.join()


def _sources(conn_id):
    with open_source(conn_id) as db:
        return source_catalog(db, conn_id)


def source_catalog(db, conn_id, *, all_tables=False):
    # Discover physical column types without profiling rows or using display overrides.
    # Only this fixed catalog query is internal. The pipeline reads below are governed.
    pinned = get_meta(conn_id).get("schema_name")
    sql = """SELECT c.table_schema, c.table_name, c.column_name, c.data_type
             FROM INFORMATION_SCHEMA.COLUMNS c
             JOIN INFORMATION_SCHEMA.TABLES t
               ON t.table_catalog = c.table_catalog AND t.table_schema = c.table_schema
              AND t.table_name = c.table_name
             WHERE c.table_catalog = current_database() AND t.table_type = 'BASE TABLE'
               AND c.table_schema NOT IN ('information_schema', 'pg_catalog', 'temp')
             ORDER BY c.table_schema, c.table_name, c.ordinal_position LIMIT 20001"""
    engine = get_conn_type(conn_id)
    if engine == "trino":
        sql = lakehouse.catalog_sql(conn_id)
    elif engine == "mssql":
        sql = native_cdc.CATALOG
    result = db.execute_bounded("__metadata__", sql, 20001, internal=True)
    if result.error:
        if result.error_kind in (CONNECTION, TIMEOUT):
            raise TemporaryRead()
        if engine == "mssql":
            raise HTTPException(503, "Check SQL Server CDC, capture access and VIEW DEFINITION.")
        raise HTTPException(503, "Cannot read the source catalog. Check access and refresh.")
    if len(result.rows) > 20000 or result.row_count != len(result.rows):
        raise HTTPException(422, "This catalog exceeds the 20,000 column discovery limit.")
    if engine == "mssql":
        return [s for s in native_cdc.sources(result.rows, pinned or "dbo") if source_visible(conn_id, s)]
    tables = {}
    for schema, name, column, kind in result.rows:
        if pinned and schema != pinned:
            continue
        if SOURCE_IDENTIFIER.fullmatch(schema) and SOURCE_IDENTIFIER.fullmatch(name):
            tables.setdefault(f"{schema}.{name}", []).append((column, kind))
    choices = []
    for table, columns in tables.items():
        if not source_visible(conn_id, {"table": table}):
            continue
        keys, measures, operations = [], [], []
        for col, kind in columns:
            if not SOURCE_IDENTIFIER.fullmatch(col):
                continue
            base = kind.upper().split("(")[0].replace("DOUBLE PRECISION", "DOUBLE")
            if _INTEGER.fullmatch(base):
                keys.append(col)
            if _INTEGER.fullmatch(base) or _NUMERIC.fullmatch(base):
                measures.append(col)
            if base in ("VARCHAR", "CHARACTER VARYING", "TEXT", "CHAR", "CHARACTER", "BOOLEAN"):
                operations.append(col)
        if all_tables or (keys and len(measures) > 1):
            choices.append(dict(table=table, keys=keys, measures=measures,
                                operations=operations, types=dict(columns), lake=engine == "trino"))
    return choices


@router.get("/sources", operation_id="list_pipeline_sources", response_model=list[PipelineSource])
def sources(conn_id: str, owner: str = Depends(_owner)):
    items = _sources(conn_id)
    if get_conn_type(conn_id) == "trino":
        catalog, _ = lakehouse.binding(conn_id)
        return [dict(item, catalog=catalog) for item in items]
    return items


@router.get("/lakehouse/tables", operation_id="pipeline_lakehouse_tables",
            response_model=list[lakehouse.LakeTable])
def lake_tables(conn_id: str, request: Request, owner: str = Depends(_owner)):
    if get_conn_type(conn_id) != "trino":
        raise HTTPException(422, "Choose a registered Trino connection.")
    catalog, _ = lakehouse.binding(conn_id)
    with open_source(conn_id) as db:
        tables = source_catalog(db, conn_id, all_tables=True)
    if pipeline_scope(conn_id, get_principal(request)) != owner:
        raise HTTPException(403, "Source access changed.")
    return [dict(table=t["table"], columns=list(t["types"]), catalog=catalog) for t in tables]


@router.post("/lakehouse/query", operation_id="run_pipeline_lakehouse_query",
             dependencies=[Depends(reserve)], response_model=lakehouse.LakeResult)
def lake_query(conn_id: str, request: Request, body: lakehouse.LakeQuery, owner: str = Depends(_owner)):
    if conn_id != body.conn_id or get_conn_type(conn_id) != "trino":
        raise HTTPException(422, "Choose the same Trino connection for discovery and execution.")
    catalog, _ = lakehouse.binding(conn_id)
    started = time.monotonic()
    try:
        with open_source(conn_id) as db:
            tables = source_catalog(db, conn_id, all_tables=True)
            item = next((t for t in tables if t["table"] == body.table), None)
            if not item:
                raise HTTPException(404, "This table is unavailable.")
            sql = lakehouse.statement(body, item["types"])
            lakehouse.verify(db, conn_id, body.table, body.format)
            result = db.execute_bounded("lakehouse_sql", sql, body.limit + 1)
            if result.error:
                raise HTTPException(422, "Trino refused this read. Check SQL, table access and active policies.")
            if result.caveats or result.row_count != len(result.rows):
                raise HTTPException(409, "The read was masked or shortened by policy. No rows shown.")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, "Trino read unavailable. Check the driver, connection and timeout.") from None
    if pipeline_scope(conn_id, get_principal(request)) != owner or not source_visible(conn_id, item):
        raise HTTPException(403, "Source access changed. No rows shown.")
    return dict(catalog=catalog, table=body.table, format=body.format, sql=sql,
                columns=result.columns, rows=result.rows[:body.limit], limited=len(result.rows) > body.limit,
                elapsed_ms=round((time.monotonic() - started) * 1000))


def _fields(state):
    return ("key", "measure", "entity", "operation") if state.get("mode") == "log" else ("key", "measure")


def source_visible(conn_id, state):
    schema, _, table = state["table"].rpartition(".")
    clearances = caller_clearances()
    if not all(check(ref, clearances).allowed for ref in (
        schema_securable(conn_id, schema), table_securable(conn_id, schema, table)
    )):
        return False
    if state.get("capture"):
        # Native images are not reads of the original table. A base row filter
        # cannot safely be injected into this SQL Server change function.
        if rbac_filtered_tables():
            return False
    if is_table_off(conn_id, schema or get_meta(conn_id).get("schema_name"), table):
        return False
    if "measure" not in state:
        return True
    from pramanyx.db.connection import result_replay_allowed
    columns = [state[k] for k in _fields(state)]
    if not all(v and SOURCE_IDENTIFIER.fullmatch(v) for v in [*state["table"].split("."), *columns]):
        return False
    try:
        # Check every projection before exposing previously saved rows or totals.
        # A newly masked column or a new row predicate invalidates that result.
        name = ".".join(f'"{part}"' for part in state["table"].split("."))
        projection = ", ".join(f'"{column}"' for column in columns)
        sql = f"SELECT {projection} FROM {name}"
        return result_replay_allowed(conn_id, sql, result_cache_tenancy())
    except Exception:
        return False


def _contract(sources, state):
    fields = _fields(state)
    if len({state[k] for k in fields}) != len(fields):
        return None
    if state.get("mode") != "log" and (state.get("entity") or state.get("operation")):
        return None
    for source in sources:
        if (source["table"] == state["table"] and state["key"] in source["keys"]
                and state["measure"] in source["measures"]):
            if bool(source.get("lake")) != bool(state.get("format")):
                return None
            if source.get("capture"):
                if state["mode"] != "sqlserver" or state.get("capture") != source["capture"]:
                    return None
                return [source["capture_id"], *[source["types"][state[k]] for k in fields]]
            if state.get("capture") or state.get("mode") == "sqlserver":
                return None
            if state.get("mode") == "log" and (
                    state["entity"] not in source["keys"] or state["operation"] not in source["operations"]):
                return None
            return [source["types"][state[k]] for k in fields]
    return None


@router.get("", operation_id="list_pipelines", response_model=list[PipelineState])
def pipelines(conn_id: str, owner: str = Depends(_owner)):
    with _store() as db:
        states = [json.loads(r[0]) for r in db.execute(
            "SELECT state FROM incremental_state WHERE owner=?", (owner,)).fetchall()]
    return sorted([s for s in states if source_visible(conn_id, s)], key=lambda s: s["updated"], reverse=True)


@router.post("", operation_id="create_pipeline", response_model=PipelineCreated,
             dependencies=_WRITE, responses=_CONFLICT)
def create(conn_id: str, body: PipelineDefinition, owner: str = Depends(_owner)):
    # A workspace upload replaces the whole table. Even an unchanged key
    # range may contain corrections, so an append cursor is unsafe here.
    if get_conn_type(conn_id) == "local_upload" and body.mode != "snapshot":
        raise HTTPException(422, "Workspace files require Snapshot CDC.")
    name = body.name.strip()
    types = _contract(_sources(conn_id), body.model_dump())
    if not name or not types or not source_visible(conn_id, body.model_dump()):
        raise HTTPException(422, "Choose a name and distinct, accessible columns for this pipeline mode.")
    if body.format:
        with open_source(conn_id) as db:
            lakehouse.verify(db, conn_id, body.table, body.format)
    identifier = source_digest(name.casefold())
    state = dict(body.model_dump(), types=types, id=identifier, name=name, revision=0, cursor=None,
                 upper=None, target=None, processed=0, total="0", batches=0, error="",
                 size=100, ceiling=None, updated=now_iso_z(), status="Ready")
    with _store() as db:
        inserted = db.execute(
            "INSERT INTO incremental_state VALUES (?,?,0,?) ON CONFLICT(owner,id) DO NOTHING",
            (owner, identifier, json.dumps(state)))
        if inserted.rowcount != 1:
            raise HTTPException(409, "That name is already in use. Open the saved pipeline or choose a new name.")
        return dict(state, automation=runner.status(db, owner, identifier))


def load_pipeline(db, owner, conn_id, identifier):
    row = db.execute("SELECT state FROM incremental_state WHERE owner=? AND id=?", (owner, identifier)).fetchone()
    state = json.loads(row[0]) if row else None
    if not state or not source_visible(conn_id, state):
        raise HTTPException(404, "This pipeline or its source is unavailable.")
    return state


@router.get("/{identifier}", operation_id="get_pipeline", response_model=PipelineDetail)
def inspect(conn_id: str, identifier: str, through: int | None = None, owner: str = Depends(_owner)):
    with _store() as db:
        state = load_pipeline(db, owner, conn_id, identifier)
        end = state["revision"] if through is None else min(state["revision"], through)
        rows = db.execute("""SELECT receipt FROM incremental_attempts WHERE owner=? AND id=? AND revision<=?
                             ORDER BY revision DESC LIMIT 10""", (owner, identifier, end)).fetchall()
        return dict(state, automation=runner.status(db, owner, identifier), history=[json.loads(r[0]) for r in rows])


@router.get("/{identifier}/output/{revision}", operation_id="get_pipeline_output",
            response_model=list[tuple[str, str, str] | tuple[str, str, str, str, str]])
def output(conn_id: str, identifier: str, revision: int, owner: str = Depends(_owner)):
    """Exact key, value and running total. CDC adds the entity key and applied action."""
    with _store() as db:
        load_pipeline(db, owner, conn_id, identifier)
        row = db.execute("SELECT output FROM incremental_attempts WHERE owner=? AND id=? AND revision=?",
                         (owner, identifier, revision)).fetchone()
        if not row:
            raise HTTPException(404, "No such attempt.")
        return json.loads(row[0])


@router.get("/{identifier}/values", operation_id="pipeline_materialized_values",
            response_model=list[tuple[str, str]])
def values(conn_id: str, identifier: str, revision: int, after: str | None = None, owner: str = Depends(_owner)):
    """Page the committed current state under the same policy and revision as the total."""
    with _store() as db:
        state = load_pipeline(db, owner, conn_id, identifier)
        if state["revision"] != revision:
            raise HTTPException(409, _STALE)
        if state.get("mode") not in ("sqlserver", "snapshot", "log"):
            raise HTTPException(422, "Current values require change capture.")
        rows = db.execute("""SELECT entity,amount FROM incremental_values
                             WHERE owner=? AND id=? AND entity>? ORDER BY entity LIMIT 101""",
                          (owner, identifier, after or "")).fetchall()
        if load_pipeline(db, owner, conn_id, identifier)["revision"] != revision:
            raise HTTPException(409, _STALE)
        return [(r[0], r[1]) for r in rows]


class TemporaryRead(HTTPException):
    def __init__(self):
        super().__init__(503, "Source connection lost or timed out. The checkpoint is unchanged.")


def read_source(db, conn_id, sql, limit, *, params=None):
    label = "incremental_pipeline"
    if gate_user_sql(conn_id, label, sql) is not None:
        raise Held("The SQL safety check refused this read. Review source permissions.")
    result = (db.execute_with_params(label, sql, params, max_rows=limit)
              if params is not None else db.execute_bounded(label, sql, limit))
    if result.error:
        if result.error_kind in (CONNECTION, TIMEOUT):
            raise TemporaryRead()
        raise Held("Source read failed. Check the connection, column names and read permissions, then retry.")
    if result.caveats or len(result.rows) != result.row_count:
        raise Held("Rows were withheld, masked or truncated. Review access or reduce the batch size.")
    return result.rows


def _page(db, conn_id, state, batch, owner):
    if state.get("mode") == "sqlserver":
        return native_cdc.page(db, conn_id, state, batch, read_source)
    if state.get("format"):
        try:
            lakehouse.verify(db, conn_id, state["table"], state["format"])
        except HTTPException as exc:
            raise Held("Cannot verify the remote table format. Check access and the table history.") from exc
    table = ".".join(f'"{part}"' for part in state["table"].split("."))
    key, value = (f'"{state[field]}"' for field in ("key", "measure"))
    if state.get("mode") == "snapshot":
        limit = cdc.SNAPSHOT_LIMIT + 1
        sql = f"SELECT {key}, {value}, COUNT(*) OVER () FROM {table} LIMIT {limit}"
        rows = read_source(db, conn_id, sql, limit)
        with _store() as store:
            return cdc.snapshot(store, owner, state, batch, rows)
    cursor = int(state["cursor"]) if state["cursor"] is not None else None
    after = f"{key} > {cursor}" if cursor is not None else "TRUE"
    if state["target"] is None or state["processed"] == state["target"]:
        # Validate the committed prefix count too. Never absorb a backfill as a new tail.
        sql = (f"SELECT COUNT(*), COUNT({key}), MAX({key}), "
               f"COUNT(CASE WHEN {after} THEN 1 END), COUNT(DISTINCT {key}) FROM {table}")
        count, present, high, pending, unique = read_source(db, conn_id, sql, 1)[0]
        if int(count) != int(unique) and int(count) == int(present):
            raise Held("The key contains duplicates. Choose a unique integer key.")
        if int(count) != int(present):
            raise Held("The key contains nulls. Choose a non-null integer key.")
        if (int(count) - int(pending) != state["processed"]
                or (cursor is not None and not int(pending) and str(high) != str(cursor))):
            raise Held("The committed key range changed. Review the source and start a new pipeline.")
        state.update(target=int(count), upper=str(int(high)) if int(count) else None)
        if not int(pending):
            return []

    # One lookahead catches duplicate keys straddling the boundary, before either is committed.
    upper = int(state["upper"])
    limit = batch.size + 1
    projection = ", ".join(f'"{state[field]}"' for field in _fields(state))
    sql = (f"SELECT {projection} FROM {table} WHERE {after} AND {key} <= {upper} "
           f"ORDER BY {key} ASC LIMIT {limit}")
    rows = read_source(db, conn_id, sql, limit)
    remaining = state["target"] - state["processed"]
    if len(rows) != min(remaining, limit):
        raise Held("The source changed inside this pass. Check for deletions or late rows before retrying.")
    previous = cursor
    output = []
    with localcontext() as ctx:
        ctx.prec = 100
        total = Decimal(state["total"])
        for raw_key, raw_value, *change in rows:
            if not re.fullmatch(r"-?[0-9]+", str(raw_key)):
                raise Held("The key must be an unmasked integer.")
            token = int(raw_key)
            if (previous is not None and token <= previous) or token > upper:
                raise Held("The key must be unique and increasing. Check for duplicate values.")
            previous = token
            if len(output) == batch.size:
                break
            if state.get("mode") == "log":
                output.append(cdc.event(str(token), raw_value, *change, state, batch))
                continue
            amount = cdc.amount(raw_value, token, state["measure"], batch.ceiling)
            total += amount
            output.append([str(token), str(amount), str(total)])
    if (len(output) == remaining) != (int(output[-1][0]) == upper):
        raise Held("The final key no longer matches this pass. Review the source before retrying.")
    if state.get("mode") == "log":
        return output  # Apply after-images to the durable index inside the commit transaction.
    state.update(cursor=output[-1][0], processed=state["processed"] + len(output),
                 total=str(total), batches=state["batches"] + 1)
    return output


@router.post("/{identifier}/start", operation_id="start_pipeline", response_model=PipelineDetail,
             dependencies=_WRITE, responses=_CONFLICT)
def start(conn_id: str, identifier: str, body: PipelineStart, owner: str = Depends(_owner)):
    if not runner.available():
        raise HTTPException(503, "The automation scheduler is offline.")
    with runner.exclusive(owner, identifier) as acquired:
        if not acquired:
            raise HTTPException(409, "A batch is already in progress. Refresh before starting.")
        with _store() as db:
            state = load_pipeline(db, owner, conn_id, identifier)
            control = runner.status(db, owner, identifier)
        if state["revision"] != body.revision or control["generation"] != body.generation or control["enabled"]:
            raise HTTPException(409, _STALE)
        if not _matches(_sources(conn_id), state):
            raise HTTPException(409, "The source columns have changed. Create a pipeline with the current schema.")
        config = json.dumps(dict(auth=runner.authority(conn_id), size=body.size, minutes=body.minutes,
                                 poll_seconds=body.poll_seconds, retries=body.retries,
                                 ceiling=str(body.ceiling) if body.ceiling is not None else None))
        with _store() as db:
            changed = db.execute("""INSERT INTO incremental_clock
                (owner,id,generation,due,tries,config,error) VALUES (?,?,?,?,0,?,'')
                ON CONFLICT(owner,id) DO UPDATE SET generation=excluded.generation, due=excluded.due,
                  tries=0, config=excluded.config, error=''
                WHERE incremental_clock.generation=? AND incremental_clock.due IS NULL""",
                (owner, identifier, body.generation + 1, time.time(), config, body.generation))
            if changed.rowcount != 1:
                raise HTTPException(409, _STALE)
    return inspect(conn_id, identifier, owner=owner)


@router.post("/{identifier}/delivery-check", dependencies=_WRITE)
def delivery_check(conn_id: str, identifier: str, owner: str = Depends(_owner)):
    """Exercise notification retries without contacting a configured destination."""
    import socket
    import requests
    from pramanyx.notifications.executor import post_attempts

    with _store() as db:
        state = load_pipeline(db, owner, conn_id, identifier)
        clock = runner.status(db, owner, identifier)
    if clock["enabled"] or not clock.get("checked"):
        raise HTTPException(409, "Pause a previously scheduled pipeline before checking delivery.")
    # Reserve an unused loopback port without listening. Every connection
    # must really fail. Never inherit a system proxy or a user's credentials.
    refused = []
    with socket.socket() as offline, requests.Session() as session:
        offline.bind(("127.0.0.1", 0))
        session.trust_env = False
        status, error, uncertain, _ = post_attempts(
            f"http://127.0.0.1:{offline.getsockname()[1]}/", {},
            {"revision": state["revision"], "checked": clock["checked"]},
            timeout=1, session=session, connect_failures=refused,
        )
    if status or uncertain or not refused:
        raise HTTPException(503, f"Could not verify the offline loopback destination. {error[:120]}")
    return {"refused": refused, "revision": state["revision"]}


@router.post("/{identifier}/pause", operation_id="pause_pipeline", response_model=PipelineDetail,
             dependencies=_WRITE, responses=_CONFLICT)
def pause(conn_id: str, identifier: str, body: PipelinePause, owner: str = Depends(_owner)):
    # Cancel durable intent immediately. The generation fences a concurrent read,
    # so nothing can publish after pause has returned successfully.
    with _store() as db:
        load_pipeline(db, owner, conn_id, identifier)
        changed = db.execute("""UPDATE incremental_clock SET due=NULL, generation=generation+1, tries=0
                                WHERE owner=? AND id=? AND generation=? AND due IS NOT NULL""",
                             (owner, identifier, body.generation))
        if changed.rowcount != 1:
            raise HTTPException(409, _STALE)
    return inspect(conn_id, identifier, owner=owner)


def _matches(sources, state):
    types = _contract(sources, state)
    return types and types == state.get("types", types)


@router.post("/{identifier}/step", operation_id="run_pipeline_batch", response_model=PipelineStepResult,
             dependencies=_WRITE, responses=_CONFLICT)
def step(request: Request, conn_id: str, identifier: str, body: PipelineBatch, owner: str = Depends(_owner)):
    with runner.exclusive(owner, identifier) as acquired:
        if not acquired:
            raise HTTPException(409, "A batch is already in progress. Refresh before retrying.")
        with _store() as db:
            state = load_pipeline(db, owner, conn_id, identifier)
            if runner.status(db, owner, identifier)["enabled"]:
                raise HTTPException(409, "Pause automation before running a manual batch.")
        if state["revision"] != body.revision:
            raise HTTPException(409, _STALE)
        return execute_batch(conn_id, owner, state, body, get_principal(request))


def execute_batch(conn_id, owner, state, body, principal, *, generation=None, interval=None,
             authority=None, claim=None, attempt=1, retries=0):
    identifier = state["id"]
    rows, error, retry_in = [], "", None
    before = state.copy()
    try:
        with open_source(conn_id) as source:
            catalog = source_catalog(source, conn_id)
            if not _matches(catalog, state):
                raise Held("The source table, key or value type changed. Review the schema before restarting.")
            state["types"] = _contract(catalog, state)
            rows = _page(source, conn_id, state, body, owner)
    except Held as exc:
        state, rows = before.copy(), []
        error = str(exc)
    except Exception as exc:
        state, rows = before.copy(), []
        if isinstance(exc, TemporaryRead) or classify_error(exc) in (CONNECTION, TIMEOUT):
            error = "Source connection lost or timed out. The checkpoint is unchanged."
            if generation is not None and attempt <= retries:
                retry_in = runner.retry_delay(attempt)
            elif generation is not None:
                error += " No automatic retries remain."
        else:
            logger.exception("Incremental read failed for %s", identifier)
            error = "Could not read the source. Check the connection and retry from the saved checkpoint."

    if pipeline_scope(conn_id, principal) != owner or not source_visible(conn_id, state):
        raise HTTPException(403, "Source access changed. No rows were committed.")
    if generation is not None and runner.authority(conn_id) != authority:
        raise HTTPException(403, "The operator's permissions changed during the read.")

    with _store() as db:
        if rows and state.get("mode") in ("snapshot", "log", "sqlserver"):
            checkpoint = state["cursor"]
            rows = cdc.apply(db, owner, state, rows)
            if state["mode"] == "sqlserver":
                state["cursor"] = checkpoint
        caught_up = state["processed"] == state["target"]
        status = "Blocked" if error else "Caught up" if caught_up else "In progress"
        state.update(error=error, status=status, size=body.size, revision=body.revision + 1,
                     ceiling=str(body.ceiling) if body.ceiling is not None else None, updated=now_iso_z())
        receipt = {k: state[k] for k in ("revision", "updated", "error", "size", "ceiling", "cursor", "upper")}
        receipt.update(automatic=generation is not None, count=len(rows), first=rows[0][0] if rows else None,
                       attempt=attempt, retry_in=retry_in)
        if generation is not None:
            delay = retry_in if error else interval if caught_up else runner.PAGE_DELAY
            due = time.time() + delay if delay is not None else None
            fenced = db.execute("""UPDATE incremental_clock SET tries=?, due=?, checked=?, error=?
                                   WHERE owner=? AND id=? AND generation=? AND due=?""",
                                (attempt if retry_in else 0, due, state["updated"], error,
                                 owner, identifier, generation, claim))
            if fenced.rowcount != 1:
                raise HTTPException(409, _STALE)
            if not rows and not error and before["status"] == "Caught up" and before["cursor"] == state["cursor"]:
                return  # An idle check only updates the clock. Keep history bounded while idle.
        elif not error:
            # A successful manual retry resolves the hold without re-enabling the clock.
            db.execute("""UPDATE incremental_clock SET error='', tries=0
                          WHERE owner=? AND id=? AND due IS NULL""", (owner, identifier))
        changed = db.execute("""UPDATE incremental_state SET revision=?, state=?
                                WHERE owner=? AND id=? AND revision=?""",
                             (state["revision"], json.dumps(state), owner, identifier, body.revision))
        if changed.rowcount != 1:
            raise HTTPException(409, _STALE)
        db.execute("INSERT INTO incremental_attempts VALUES (?,?,?,?,?)",
                   (owner, identifier, state["revision"], json.dumps(receipt), json.dumps(rows)))
        return dict(state, receipt=receipt, automation=runner.status(db, owner, identifier))
