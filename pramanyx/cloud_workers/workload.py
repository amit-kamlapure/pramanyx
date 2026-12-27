"""The only dispatchable workload is an approved, single-table scalar metric.

Neither query text nor a warehouse credential crosses the queue boundary.
Bind the calculation and its policy before enqueue, again under the original
authority at execution, then again before publishing or replaying its value.
"""
from __future__ import annotations

import logging
import os
import re
import sqlite3
from contextlib import closing, contextmanager
from decimal import Decimal, InvalidOperation
from pathlib import Path

import sqlglot
from fastapi import HTTPException
from sqlglot import exp

from pramanyx.cloud.releases import production, refusal
from pramanyx.cloud_workers.queue import LEASE, content_hash, reserve_read
from pramanyx.db.admission import governed_read
from pramanyx.db.connection import (
    connection_traits, open_connection_for_with_schema, result_cache_tenancy, result_replay_allowed,
)
from pramanyx.db.errors import CONNECTION, TIMEOUT
from pramanyx.db.registry import get_dsn, list_connections
from pramanyx.kernel.job_auth import job_auth_context
from pramanyx.kernel.registries import object_policies
from pramanyx.kernel.registries.exclusions import refusal_for
from pramanyx.metastore import scoped_to_workspace
from pramanyx.org.context import (
    current_actor, current_org_id, current_user_id, reset_actor, reset_user_id, set_actor,
    set_user_id, using_org,
)
from pramanyx.rbac.permissions import Permission
from pramanyx.rbac.resolver import has_permission
from pramanyx.routers._shared import schemas_key
from pramanyx.security.authz import Principal, check_owner, local_operator, require_identity_enabled
from pramanyx.semantic.execution_plan import bind, statement_plan
from pramanyx.semantic.metrics import home_schema, list_metrics
from pramanyx.sql.executor import execute_guarded
from pramanyx.workspace.context import current_workspace_id, workspace_scope

PERMISSIONS = (Permission.RESOURCE_READ, Permission.ANALYSIS_RUN, Permission.RESOURCE_WRITE)
# Deliberately narrower than general SQL. No UDFs, table functions, locking
# reads, sequence calls, nested statements, file paths or arbitrary commands.
_NODES = frozenset("""
    select from table identifier tablealias alias column star paren literal null boolean
    count sum avg min max distinct round coalesce nullif abs case if cast datatype datatypeparam
    add sub mul div mod neg where eq neq lt lte gt gte and or not is in between like filter
""".split())


class TemporaryRead(Exception):
    pass


def authority(connection, principal):
    auth = job_auth_context("cloud_metric")
    pinned = os.getenv("PRAMANYX_DEPLOYMENT_ORG")
    if pinned and auth["org"] != pinned:
        raise HTTPException(403, "Job belongs to another deployment.")
    person = auth["person"]
    if (not person or person == "anonymous" or person != current_actor()
            or auth["verified_by"] in ("none", "service principal")
            or require_identity_enabled() != (principal is not None)):
        raise HTTPException(403, "Worker jobs require a personal session.")
    if principal is None:
        if person != local_operator():
            raise HTTPException(403, "Use the local operator account.")
    elif (principal.user_id != person or current_user_id() != person or principal.org_id != auth["org"]):
        raise HTTPException(403, "Worker identity changed.")
    if not all(has_permission(principal, p) for p in PERMISSIONS):
        raise HTTPException(403, "You need read, run and write permissions.")
    check_owner("connection", connection, principal)
    available = scoped_to_workspace(list_connections(org_id=current_org_id()), key="id")
    source = next((c for c in available if c["id"] == connection), None)
    if not source or source["conn_type"] not in ("duckdb", "postgres", "sqlite"):
        raise HTTPException(404, "Choose an available DuckDB, PostgreSQL or SQLite source.")
    if source["conn_type"] == "sqlite":
        _sqlite_path(connection)
    tenancy = result_cache_tenancy()
    if not tenancy or tenancy.startswith("rp-blocked:") or not object_policies.applies():
        raise HTTPException(403, "Cannot verify the current read policy.")
    auth.pop("at")
    return dict(auth, connection=connection, workspace=current_workspace_id(), tenancy=tenancy,
                dialect=connection_traits(source["conn_type"])["dialect"],
                source=content_hash(schemas_key(connection)))


def owner(auth):
    return content_hash(auth["org"], auth["workspace"], auth["person"], auth["connection"])


@contextmanager
def _acting(auth):
    principal = (Principal(user_id=auth["person"], org_id=auth["org"])
                 if require_identity_enabled() else None)
    with using_org(auth["org"]), workspace_scope(auth["workspace"]):
        actor = set_actor(auth["person"])
        user = set_user_id(auth["person"] if principal else "")
        try:
            if authority(auth["connection"], principal) != auth:
                raise PermissionError
            yield principal
        finally:
            reset_user_id(user)
            reset_actor(actor)


def _safe(sql, dialect):
    statements = sqlglot.parse(sql, read=dialect)
    if len(statements) != 1 or not isinstance(statements[0], exp.Select):
        return False
    query = statements[0]
    tables = list(query.find_all(exp.Table))
    if dialect == "sqlite" and any(t.db.lower() not in ("", "main") or
                                   t.name.lower().startswith(("sqlite_", "pragma_")) for t in tables):
        return False
    return (len(query.expressions) == 1 and len(tables) == 1
            and isinstance(tables[0].this, exp.Identifier) and not tables[0].catalog
            and all(re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", part.name) for part in tables[0].parts)
            and len(list(query.find_all(exp.Select))) == 1
            and all(node.key in _NODES for node in query.walk())
            and query.find(exp.AggFunc) is not None)


def plans(auth, wanted=None):
    connection, dialect = auth["connection"], auth["dialect"]
    policy = production()
    choices = {}
    for metric in list_metrics(connection_id=connection):
        if metric.status != "approved" or metric.connection != connection:
            continue
        schema = home_schema(metric)
        try:
            plan = statement_plan(metric, connection, schema, dialect)
            if dialect == "sqlite":
                # The driver renders even simple approved statements before
                # execution. Bind that spelling only for the same parsed query.
                from pramanyx.sql.engine_fit import from_duckdb
                if not _safe(plan.sql, dialect):
                    continue
                rendered = from_duckdb(plan.sql, dialect)
                if rendered != plan.sql:
                    if sqlglot.parse_one(rendered, read=dialect) != sqlglot.parse_one(plan.sql, read=dialect):
                        continue
                    plan = bind(metric, connection, schema, sql=rendered, dialect=dialect)
            binding = plan.explain()
            if wanted and binding["id"] != wanted:
                continue
            if binding["policy"] != auth["tenancy"] or not _safe(plan.sql, dialect):
                continue
            if refusal(plan.sql, dialect, policy):
                continue
            if refusal_for(connection, "cloud_metric", plan.sql, dialect, None if schema == "*" else schema):
                continue
            if not result_replay_allowed(connection, plan.sql, auth["tenancy"]):
                continue
        except (ValueError, sqlglot.errors.SqlglotError):
            logging.getLogger(__name__).debug("Skipping metric that failed plan validation")
            continue
        choices[binding["id"]] = plan
    return choices


def require_plan(auth, identifier):
    plan = plans(auth, identifier).get(identifier)
    if not plan:
        raise HTTPException(409, "This approved plan is unavailable or changed. Refresh and select it again.")
    return plan


def _sqlite_path(connection):
    from pramanyx.connectors.file.sqlite import dsn_to_path

    kind, dsn = get_dsn(connection)
    path = dsn_to_path(dsn)
    # The connector builds a file: URI. Reject URI delimiters and escapes
    # before opening so they cannot change either the filename or mode=ro.
    if kind != "sqlite" or path == ":memory:" or any(c in path for c in "?#%\x00"):
        raise HTTPException(422, "Choose a registered SQLite file without URI parameters.")
    resolved = Path(path).resolve()
    if not resolved.is_file() or any(c in str(resolved) for c in "?#%"):
        raise HTTPException(404, "SQLite file unavailable. Restore the registered file and retry.")
    return resolved


@contextmanager
def _source(connection, plan, lease):
    binding = plan.explain()
    schema = binding["schema"]
    if binding["dialect"] != "sqlite":
        with closing(open_connection_for_with_schema(connection, None if schema == "*" else schema)) as db:
            yield db
        return

    from pramanyx.connectors.file.sqlite import SQLiteConnection

    table = sqlglot.parse_one(plan.sql, read="sqlite").find(exp.Table).name.casefold()

    def authorize(action, name, detail, database, origin):
        if origin is None:
            if action == sqlite3.SQLITE_SELECT:
                # Check at statement preparation too. The guarded executor
                # may have waited on policy or schema work since dispatch.
                try:
                    lease.check()
                except Exception:
                    return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK
            if (action == sqlite3.SQLITE_READ and database in (None, "main")
                    and (name or "").casefold() == table):
                return sqlite3.SQLITE_OK
            if action == sqlite3.SQLITE_FUNCTION and (detail or "").lower() in {
                "sum", "count", "avg", "min", "max", "round", "coalesce", "nullif", "abs", "like",
            }:
                return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    # A fresh connector keeps the authorizer local to this sample. All
    # metric SQL still passes through execute_guarded and the connector door.
    with closing(SQLiteConnection(str(_sqlite_path(connection)), connection_id=connection)) as db:
        handle = db._driver_handle()
        if not isinstance(handle, sqlite3.Connection) or not db.engine_read_only:
            raise PermissionError
        handle.execute("PRAGMA trusted_schema=OFF")
        handle.execute("PRAGMA query_only=ON")
        if handle.execute("PRAGMA query_only").fetchone() != (1,):
            raise PermissionError
        handle.set_authorizer(authorize)
        handle.set_progress_handler(lease.stopped, 10000)
        yield db


@governed_read(active_lease=LEASE)
def _read(connection, job, lease, principal):
    lease.check()
    auth = job["auth"]
    current = authority(connection, principal)
    if current != auth:
        raise PermissionError
    plan = require_plan(auth, job["spec"]["plan"])
    grant = job["grant"]
    if (grant["action"], grant["recipient"], grant["evidence"]) != (
            current["purpose"], current["person"], plan.explain()["id"]):
        raise PermissionError
    lease.check()
    with _source(connection, plan, lease) as db:
        with lease.watching(db) as reader:
            result = execute_guarded(reader, plan.sql, query_id="cloud_metric")
    if result.error:
        if result.error_kind in (CONNECTION, TIMEOUT):
            raise TemporaryRead
        raise ValueError
    if (not plan.matches(result) or result.caveats or result.row_count != 1
            or len(result.rows) != 1 or len(result.rows[0]) != 1):
        raise ValueError
    value = str(result.rows[0][0])
    try:
        if len(value) > 128 or not Decimal(value).is_finite():
            raise ValueError
    except InvalidOperation:
        raise ValueError from None
    return {"value": value, "plan": plan.explain()["id"]}


def run(job, lease, index):
    auth = job["auth"]
    with _acting(auth) as principal:
        evidence = _read(auth["connection"], job, lease, principal,
                         reserve_read=lambda rate: reserve_read(job, index, rate))
        if authority(auth["connection"], principal) != auth:
            raise PermissionError
        require_plan(auth, evidence["plan"])
        return evidence["value"]
