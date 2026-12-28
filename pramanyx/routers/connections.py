"""Connection management — CRUD, schema, settings, files, freshness."""
from __future__ import annotations

import asyncio
import json
import logging
import re
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field, SecretStr, field_validator
from pramanyx.rbac.deps import gate_permission
from pramanyx.rbac.permissions import Permission

from pramanyx.db.connection import open_connection, open_connection_for, open_connection_for_with_schema
from pramanyx.db.registry import (
    get_dsn,
    add_connection,
    delete_connection,
    get_connection_settings,
    list_connections,
    update_connection_settings,
)
from pramanyx.routers._shared import (
    explorers as _explorers,
    explorer_tasks as _explorer_tasks,
    get_schema_cached as _get_schema_cached,
    invalidate_schema_cache as _invalidate_schema_cache,
    kickoff_exploration as _kickoff_exploration,
)
from pramanyx.tools.schema import norm_type
from pramanyx.security.authz import connection_owner_guard
from pramanyx.metastore.sync import workspace_connection_guard
from pramanyx.licensing import Capability, gate

logger = logging.getLogger(__name__)


#: DATA-06 — every connection a door of this router names belongs to the caller's org (identity on).
router = APIRouter(tags=["connections"], dependencies=[Depends(connection_owner_guard), Depends(workspace_connection_guard)])

class AddConnectionRequest(BaseModel):
    name: str
    conn_type: str
    dsn: str = ""
    schema_name: Optional[str] = None
    meta: dict = {}
    #: The workspace the caller is looking at. A connection is only visible to gates
    #: that resolve through `accessible_catalog_ids()` once some workspace tracks it,
    #: so creating one from a non-default workspace used to file it under Default and
    #: leave the active catalogue empty. Omitted → the default workspace.
    workspace_id: Optional[str] = None


class InstructionsRequest(BaseModel):
    text: str


class _ConnectionSettings(BaseModel):
    ontology_refresh_hours: Optional[int] = None
    briefings_enabled: Optional[bool] = None
    #: The exploration principles §7 — this connection's monthly budget for what the Explorer spends on its own
    #: initiative, in model tokens; 0 clears it. The organisation's may also hold; the tighter does.
    exploration_monthly_tokens: Optional[int] = Field(default=None, ge=0)
    #: PENDING item 14 — the stable name shipped declarations are filed under
    #: (`data/shipped/ontology_overrides/key=<scope_key>/…`); "" clears it.
    scope_key: Optional[str] = None

    @field_validator("scope_key")
    @classmethod
    def _scope_key(cls, v: Optional[str]) -> Optional[str]:
        from pramanyx.db.registry import SCOPE_KEY_PATTERN
        if v is None or v == "":
            return v
        v = v.strip().lower()
        if not SCOPE_KEY_PATTERN.match(v):
            raise ValueError("a scope key is lowercase letters, digits, '_' and '-' (at most 64), "
                             "starting with a letter or digit")
        return v


# ── CRUD ──────────────────────────────────────────────────────────────────────

@router.get("/connections")
def get_connections(request: Request, include_checks: bool = False):
    # Surface each connection's briefings opt-in so the Briefing workspace can list
    # only enabled connections without an N+1 settings fetch. Briefings are opt-OUT:
    # enabled unless explicitly turned off in Catalog.
    # DATA-06: scope to the caller's org (from the authenticated principal — reliable
    # here, unlike the contextvar). No-op in localhost mode (principal is None).
    from pramanyx.security.authz import get_principal
    _p = get_principal(request)
    conns = list_connections(org_id=_p.org_id if _p else None)
    # Sub-tenant gate. This list was the widest hole in the workspace boundary: every
    # other surface that shows connections (catalog tree, canvases, monitors) filtered
    # by workspace, while the registry list itself returned the whole org — so a
    # workspace bound to one connection could still enumerate all nine. The workspace
    # is ambient (X-Pramanyx-Workspace), so no caller has to remember to ask; `None`
    # keeps the unscoped behaviour for background work and unaware clients.
    from pramanyx.metastore import accessible_catalog_ids
    _allowed = accessible_catalog_ids(None)
    if _allowed is not None:
        conns = [c for c in conns if c.get("id") in _allowed]
    from pramanyx.db.connection import connection_traits
    for c in conns:
        s = get_connection_settings(c.get("id", ""))
        c["briefings_enabled"] = s.get("briefings_enabled", True) is not False
        # SE-0: dialect-aware clients need the connection's SQL surface. From class
        # attributes only — no connection is opened on this list route.
        c.update(connection_traits(c.get("conn_type", "")))
    if include_checks:
        from pramanyx.kernel.ledger import Ledger
        from pramanyx.org.context import current_org_id
        checks = Ledger.default().last_connection_checks(
            _p.org_id if _p else current_org_id(),
            {c["id"] for c in conns if c["conn_type"] in ("postgres", "bigquery", "gsheets")},
        )
        for c in conns:
            c["last_check"] = checks.get(c["id"])
    return conns


@router.post("/connections/demo", status_code=201)
async def seed_demo_connection():
    """Provision the bundled demo dataset and return its connection.

    Nothing is seeded at boot — a data platform should not fabricate 72,000 rows of
    synthetic revenue on a fresh install nobody asked. That left `pramanyx seed` as the
    only way in, which a user who never opens a terminal cannot find, so this is the
    same opt-in over HTTP: the first-run funnel's "Explore the demo" calls it.

    Idempotent by construction — `ensure_fixture_db` only writes when the file is
    absent, so a second call returns the existing connection and never touches data
    the user may have changed. `seeded` says which happened.
    """
    from pramanyx.demo.setup import ensure_fixture_db, fixture_db_path
    from pramanyx.db.registry import BUILTIN_ID

    existed = fixture_db_path().exists()
    if not existed:
        # Off the event loop: seeding is ~2s of CPU, and blocking here would stall
        # every other request for its duration.
        loop = asyncio.get_running_loop()
        try:
            await loop.run_in_executor(None, ensure_fixture_db)
        except Exception as e:
            logger.exception("demo seed failed")
            raise HTTPException(status_code=500, detail=f"Could not seed the demo dataset: {e}")
        if not fixture_db_path().exists():
            raise HTTPException(status_code=500, detail="Demo seed reported success but wrote no file")

    # The registry only advertises this connection once the file exists, so a caller
    # that just seeded needs the schema cache cleared to see it as anything but empty.
    _invalidate_schema_cache(BUILTIN_ID)
    # A workspace-scoped GET /connections may arrive before GET /workspaces
    # reconciles membership. Publish the demo before returning its id.
    from pramanyx.workspace.store import join_connection
    if not join_connection(BUILTIN_ID):
        raise HTTPException(status_code=503, detail="The demo could not join a workspace. Retry loading it.")
    # Catalogs are derived from the registry at startup only, so a connection that
    # appears afterwards is missing from the Catalog screen until the next restart —
    # the demo would seed, be listed by /connections, and still not be browsable.
    # The sync is idempotent and reads the registry, so this just adds the new one.
    try:
        from pramanyx.metastore import ensure_catalogs_for_connections
        ensure_catalogs_for_connections()
    except Exception as exc:
        logger.warning("demo seeded but its catalog entry could not be created: %s", exc)
    if not existed:
        try:
            _kickoff_exploration(BUILTIN_ID, auto=True)
        except Exception:
            logger.warning("demo discovery could not start", exc_info=True)
    return {"id": BUILTIN_ID, "seeded": not existed,
            "message": "Demo dataset ready" if existed else "Demo dataset created"}


@router.post("/connections", status_code=201)
async def create_connection(req: AddConnectionRequest,
                            idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key")):
    # Idempotent retry (API-03): a repeated POST with the same key returns the
    # already-created connection instead of adding a duplicate (and skips the
    # expensive connect test + a second explorer kickoff).
    from pramanyx.util.idempotency import lookup, remember
    prior = lookup("connection", idempotency_key)
    if prior:
        return {"id": prior, "message": "Connection added (idempotent replay)",
                "test_result": "", "exploring": False}

    combined_meta = {**req.meta}
    if req.schema_name:
        combined_meta["schema_name"] = req.schema_name

    # Test the connection off the event loop — large files (e.g. 8GB DuckDB) can
    # take 60+ seconds to open; blocking here would freeze all HTTP handling.
    loop = asyncio.get_running_loop()
    try:
        def _test():
            db = open_connection(req.conn_type, req.dsn, schema_name=req.schema_name, meta=combined_meta)
            ok, msg = db.test()
            db.close()
            return ok, msg
        ok, msg = await loop.run_in_executor(None, _test)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Connection failed: {e}")
    if not ok:
        raise HTTPException(status_code=400, detail=f"Connection test failed: {msg}")

    conn_id = add_connection(name=req.name, conn_type=req.conn_type, dsn=req.dsn,
                             meta=combined_meta, workspace_id=req.workspace_id)
    from pramanyx.metastore import upsert_catalog
    upsert_catalog(conn_id, name=req.name, conn_id=conn_id)
    remember("connection", idempotency_key, conn_id)

    # Auto-onboarding: kick off schema exploration in the background so a brand-new
    # connection becomes intelligent without a manual step. It's non-blocking (the
    # heavy work runs as a background task), visible via GET /exploration/{id}/status,
    # and cancellable via POST /exploration/{id}/stop.
    explorer_started = False
    try:
        # A local-upload connection is born EMPTY (a workspace's own uploads space, made on its first
        # upload); exploring it now would only record "nothing to read". The upload routes start the
        # explorer when the first file lands.
        if req.conn_type != "local_upload":
            explorer_started = _kickoff_exploration(conn_id, auto=True)
    except Exception:
        logger.warning("create_connection: explorer kickoff failed for %s", conn_id, exc_info=True)

    return {
        "id": conn_id,
        "message": "Connection added",
        "test_result": msg,
        "exploring": explorer_started,
    }


class PasswordRotation(BaseModel):
    password: SecretStr
    contact: str = Field(min_length=1, max_length=120)


@router.post("/connections/{conn_id}/rotate-password",
             dependencies=[gate_permission(Permission.ADMIN_MANAGE_ORG)])
def rotate_password(conn_id: str, body: PasswordRotation, request: Request):
    """Keep host, account, database and schema fixed. Never return driver diagnostics."""
    from urllib.parse import quote, unquote, urlsplit
    from contextlib import closing
    from pramanyx.db.pool import evict_conn
    from pramanyx.db.registry import POSTGRES_BUILTIN_ID, rotate_postgres_password

    source = next((c for c in get_connections(request) if c["id"] == conn_id), None)
    if not source or source["conn_type"] != "postgres" or conn_id == POSTGRES_BUILTIN_ID:
        raise HTTPException(404, "Choose a saved PostgreSQL connection.")
    contact = body.contact.strip()
    password = body.password.get_secret_value()
    if not contact or not password or len(password) > 1024 or chr(0) in password:
        raise HTTPException(400, "Enter a password and source owner.")
    _, prior = get_dsn(conn_id)
    uri = urlsplit(prior)
    if uri.scheme not in ("postgres", "postgresql") or not uri.username or not uri.hostname or uri.password is None:
        raise HTTPException(400, "Rotation requires a PostgreSQL URL with a password.")
    if unquote(uri.password) == password:
        raise HTTPException(400, "Enter a different password.")
    host = uri.netloc.rsplit("@", 1)[1]
    replacement = uri._replace(netloc=f"{uri.username}:{quote(password, safe='')}@{host}").geturl()
    try:
        with closing(open_connection("postgres", replacement, schema_name=source["schema_name"])) as db:
            ok, _ = db.test()
    except Exception:
        ok = False
    if not ok:
        raise HTTPException(400, "Connection check failed. Password and owner unchanged.")
    if not rotate_postgres_password(conn_id, prior, replacement, contact):
        raise HTTPException(409, "Connection changed. Reload before retrying.")
    evict_conn(conn_id)
    _invalidate_schema_cache(conn_id)
    return {"source_owner": contact}


@router.post("/connections/{conn_id}/test")
async def test_connection(conn_id: str):
    """The connection answers — and, where the organisation reads warehouse history (Arc NV-5), whether this
    engine's history is readable now, with the admin's step when it is not: the Test button is where a person looks."""
    try:
        def _test():
            db = open_connection_for(conn_id)
            try:
                check = getattr(db, "readiness_check", None)
                ok, msg = db.test()
                if check:
                    if not ok:
                        msg = "Connection failed. Check the selected source, credentials and network."
                    else:
                        ok, msg = check()
                    if ok:
                        result = db.execute("connection_check", "SELECT 1 AS check_value")
                        ok = not result.error and result.rows in ([["1"]], [[1]])
                        msg += (". SQL read verified." if ok else ". SQL read failed. Check query permissions.")
                readiness = None
                if ok:
                    from pramanyx.orgsettings.allows import allows
                    if allows("read_query_history"):
                        from pramanyx.db.query_history import check_query_history
                        readiness = check_query_history(db).as_dict()
                return ok, msg, readiness, bool(check)
            finally:
                db.close()
        ok, msg, readiness, checked = await asyncio.to_thread(_test)
        out = {"ok": ok, "message": msg}
        if checked:
            from pramanyx.kernel.ledger import Ledger
            from pramanyx.org.context import current_user_id
            from pramanyx.util.time import now_iso_z
            out["checked_at"] = now_iso_z()
            Ledger.default().emit("connection.checked", {"actor": current_user_id(), "ok": ok}, conn_id=conn_id)
        if readiness is not None:
            out["message"] = f"{msg.rstrip('.')}. {readiness['sentence']}"
            out["query_history"] = readiness
        return out
    except KeyError:
        raise HTTPException(status_code=404, detail="Connection not found")
    except Exception:
        return {"ok": False, "message": "Connection check unavailable. Check access and retry."}


class NativeSqlRequest(BaseModel):
    #: A statement written in DuckDB's dialect — the platform's own (`db/dialects.py`), which the Query Builder's
    #: Visual mode writes.
    sql: str


@router.post("/connections/{conn_id}/native-sql")
def native_sql_for_connection(conn_id: str, body: NativeSqlRequest):
    """``sql``, written in DuckDB's dialect, as this connection runs it — the one translation every platform read uses
    (`db.dialects.native_sql`), here for a statement a person builds by hand in the Query Builder's Visual mode. A
    connection that runs SQL as written (BigQuery, Snowflake, MySQL, Exasol) is handed it translated: on BigQuery a
    double-quoted table is a string literal, and Postgres's ``DATE_TRUNC('month', x)`` is not its spelling (audit
    2026-12-08, R7a). One that translates from DuckDB itself is handed it as written. Nothing is run and no connection
    is opened: the dialect is the connector class's own. ``translated`` says whether it changed; a statement sqlglot
    cannot read comes back as written, with ``note`` saying so, and the engine's refusal names what it could not run."""
    from pramanyx.db.connection import connection_traits
    from pramanyx.db.dialects import PLATFORM_DIALECT, sql_for_engine
    row = next((c for c in list_connections() if str(c.get("id")) == conn_id), None)
    if row is None:
        raise HTTPException(status_code=404, detail="Connection not found")
    traits = connection_traits(str(row.get("conn_type") or row.get("type") or ""))

    class _Traits:                       # the dialect step reads these two from a connection; none is opened here
        dialect = traits.get("dialect") or ""
        writes_native_sql = bool(traits.get("writes_native_sql"))

    # The door's own dialect step (GM-1), declared as the platform's dialect — the same translation `execute` applies,
    # never a second one of the route's own.
    out = sql_for_engine(_Traits(), body.sql, PLATFORM_DIALECT)
    if out != body.sql:
        try:                             # laid out as the builder lays it out, one clause a line, for the person reading it
            import sqlglot
            out = sqlglot.parse_one(out, read=_Traits.dialect).sql(dialect=_Traits.dialect, pretty=True)
        except Exception:                # noqa: BLE001 — the one-line rendering is the same statement
            pass
    note = ""
    if _Traits.writes_native_sql and _Traits.dialect not in ("", "duckdb") and out == body.sql:
        note = f"Not translated to {_Traits.dialect}: the statement is handed to the engine as written."
    return {"sql": out, "dialect": _Traits.dialect or None, "translated": out != body.sql, "note": note}


@router.get("/connections/{conn_id}/prerequisites")
async def connection_prerequisites(conn_id: str):
    """Arc NV-5 — what a feature needs from this engine and whether it is there now: today the query history's
    prerequisite (`pramanyx.db.query_history.check_query_history`), said with the admin's step and whether the platform
    can take it itself. Read-only; no model call."""
    loop = asyncio.get_running_loop()
    try:
        db = await asyncio.to_thread(open_connection_for, conn_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Connection not found")

    def _work():
        from pramanyx.db.query_history import check_query_history
        try:
            return {"connection_id": conn_id, "query_history": check_query_history(db).as_dict()}
        finally:
            try:
                db.close()
            except Exception as close_exc:
                from pramanyx.kernel.errors import tolerate
                tolerate(close_exc, "connections/prerequisites: best-effort connection close",
                         counter="connections.prerequisites.close_failed", conn_id=conn_id)
    return await loop.run_in_executor(None, _work)


@router.post("/connections/{conn_id}/prerequisites/enable", dependencies=[gate(Capability.ONTOLOGY_EDIT)])
async def enable_connection_prerequisite(conn_id: str):
    """Arc NV-5 — provision the query history's prerequisite where the platform can: on Postgres, CREATE EXTENSION
    pg_stat_statements once the library is preloaded. The one statement the platform writes to a warehouse — DDL, no
    row touched — so it runs only while the organisation reads warehouse history (409 otherwise, saying where to turn
    it on), is refused in words where the server setting is the admin's, and is journaled."""
    from pramanyx.orgsettings.allows import WHERE, allows
    if not allows("read_query_history"):
        raise HTTPException(status_code=409, detail=f"Reading the warehouse's query history is off for this organisation; "
                            f"nothing is provisioned for it. An admin turns it on under {WHERE}.")
    loop = asyncio.get_running_loop()
    try:
        db = await asyncio.to_thread(open_connection_for, conn_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Connection not found")

    def _work():
        from pramanyx.db.query_history import check_query_history
        try:
            enabler = getattr(db, "enable_query_history", None)
            if enabler is None:
                before = check_query_history(db)
                return {"ok": False, "enabled": False, "message": (
                    "nothing the platform can provision on this engine" + (f" — needs {before.fix}" if before.fix else "")),
                    "query_history": before.as_dict()}
            ok, message = enabler()
            after = check_query_history(db)
            try:
                from pramanyx.kernel.ledger import Ledger
                Ledger.default().emit("connection.prerequisite_enabled",
                                      {"prerequisite": "query_history", "engine": after.engine, "ok": ok,
                                       "message": message[:300]}, conn_id=conn_id)
            except Exception as emit_exc:
                from pramanyx.kernel.errors import tolerate
                tolerate(emit_exc, "the prerequisite journal is best-effort",
                         counter="connections.prerequisites.journal", conn_id=conn_id)
            return {"ok": ok, "enabled": ok and after.ok, "message": message, "query_history": after.as_dict()}
        finally:
            try:
                db.close()
            except Exception as close_exc:
                from pramanyx.kernel.errors import tolerate
                tolerate(close_exc, "connections/prerequisites/enable: best-effort connection close",
                         counter="connections.prerequisites.close_failed", conn_id=conn_id)
    return await loop.run_in_executor(None, _work)


def _warm_profiles(conn_id: str, schema: Optional[str] = None) -> dict:
    """The profiling stage of the heavy intelligence build, alone — parse tables,
    infer FK hints the same way `_intelligence` does (so the cached profiles are
    byte-identical to what the heavy build would produce and it cache-hits later),
    then build-or-hit the profile cache, which persists the R5 entity-value
    samples. Deterministic, no LLM. ``schema`` — one dataset of a connection that holds
    several, profiled as its own entry (the profiles are keyed by the tables' fingerprint)."""
    from pramanyx.tools.profile_cache import get_or_build_profiles
    from pramanyx.tools.schema import parse_schema_tables
    from pramanyx.tools.table_names import bare
    db = open_connection_for_with_schema(conn_id, schema) if schema else open_connection_for(conn_id)
    try:
        base = db.get_schema()
        table_cols = parse_schema_tables(base)
        tables = [bare(t) for t in table_cols]
        from pramanyx.tools.schema import join_map_for
        jmap = join_map_for(db, table_cols, cache_key=conn_id)   # DE-3c: declared keys lead
        fk_hints: dict[str, set] = {t: set() for t in tables}
        for j in jmap.get("joins", []):
            fk_hints.setdefault(j["t1"], set()).add(j["c1"])
        tp, cp = get_or_build_profiles(db, conn_id, tables, fk_hints)
        return {"tables": len(tp), "columns": len(cp)}
    finally:
        try:
            db.close()
        except Exception:
            logger.debug("prewarm: connection close failed", exc_info=True)


@router.post("/connections/{conn_id}/prewarm", status_code=202)
async def prewarm_connection(conn_id: str, schema: Optional[str] = None):
    """R5 deferred (closed) — the composer-open warm: preload the value index
    and cache, i.e. build the profiles (and the persisted
    entity-value samples entity resolution + the filter guard bind from) BEFORE
    the first question. Runs as one supervised kernel job (kind `profile`, the
    Curator charter) with an idempotency key, so composer-open spam can't stack
    builds and a fresh cache makes the job a fast no-op. Skips (200-shaped 202)
    when the Curator agent is disabled for the workspace — governance, not a flag.
    """
    try:
        get_dsn(conn_id)   # raises KeyError for unknown ids; handles the builtins
    except KeyError:
        raise HTTPException(status_code=404, detail="Connection not found")

    from pramanyx.kernel.agents import is_enabled
    from pramanyx.workspace.store import workspace_for_connection
    if not is_enabled("curator", workspace_for_connection(conn_id)):
        return {"submitted": False, "reason": "curator_disabled"}

    import asyncio as _asyncio
    from pramanyx.kernel.jobs import kernel

    async def _job():
        return await _asyncio.get_running_loop().run_in_executor(
            None, lambda: _warm_profiles(conn_id, schema))

    job_id = await kernel().submit(
        "profile", _job, conn_id=conn_id,
        idempotency_key=f"prewarm:{conn_id}" + (f":{schema}" if schema else ""),
        payload={"prewarm": True, **({"schema": schema} if schema else {})},
    )
    return {"submitted": True, "job_id": job_id}


@router.delete("/connections/{conn_id}", status_code=204)
def remove_connection(conn_id: str):
    # P4: connection delete triggers a cascade purge (profiles, investigations,
    # briefings, monitors, packs, vectors, uploads) — the most destructive action in
    # the platform. Gate it behind approval + audit before anything is torn down.
    from pramanyx import govern
    govern.guard("connection.delete", conn_id)
    explorer = _explorers.pop(conn_id, None)
    task = _explorer_tasks.pop(conn_id, None)
    if explorer:
        explorer.stop()
    if task and not task.done():
        task.cancel()
    # Cancel every kernel job in this scope — including canvas explorations
    # running on this connection, which the registry pops above don't cover.
    try:
        from pramanyx.kernel.jobs import kernel
        kernel().cancel_scope(conn_id=conn_id)
    except Exception:
        logger.warning("Could not cancel kernel jobs for deleted connection %s",
                       conn_id, exc_info=True)
    _invalidate_schema_cache(conn_id)
    try:
        deleted = delete_connection(conn_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except KeyError:
        raise HTTPException(status_code=404, detail="Connection not found")
    # Cascade: a genuinely-deleted catalog takes its whole intelligence footprint
    # (profiles, investigations, briefings, monitors, packs, vectors, uploads) with
    # it. A *hidden* builtin (delete_connection → False) keeps its artifacts.
    if deleted:
        from pramanyx.db.purge import purge_connection_artifacts
        purge_connection_artifacts(conn_id)


@router.get("/connections/{conn_id}/residue")
def removed_connection_residue(conn_id: str):
    """What a REMOVED connection still left on disk — ``{place: count}``, read by the same census a delete ends with.
    Empty once it is gone. Refused for a connection that exists: it is not residue while it is held."""
    from pramanyx.db.purge import residue_of
    from pramanyx.db.registry import is_registered
    if is_registered(conn_id):
        raise HTTPException(status_code=409, detail="the connection exists — nothing it holds is residue")
    return {"connection_id": conn_id, "residue": residue_of(conn_id)}


@router.post("/connections/{conn_id}/purge")
def purge_removed_connection(conn_id: str):
    """Clear what a REMOVED connection left behind — the platform's default on delete, for a connection removed
    before it was (2026-10-11): everything it learned goes, keeping only the SQL audit log and the model-call log.
    Behind the same approval as a delete, by the same scope; refused for a connection that exists (delete it, and
    this follows). Returns what the census found before (``cleared``) and what, if anything, it finds after
    (``residue``) — read from the disk, not from the stores' own counters, several of which say 1 whether or not
    anything was there."""
    from pramanyx import govern
    from pramanyx.db.purge import purge_connection_artifacts, residue_of
    from pramanyx.db.registry import is_registered
    if is_registered(conn_id):
        raise HTTPException(status_code=409, detail="the connection exists — delete it, and its purge follows")
    govern.guard("connection.delete", conn_id)
    before = residue_of(conn_id)
    purge_connection_artifacts(conn_id)
    return {"connection_id": conn_id, "cleared": before, "residue": residue_of(conn_id)}


@router.post("/connections/{conn_id}/schemas/{schema}/purge")
def purge_removed_schema(conn_id: str, schema: str):
    """Clear what a REMOVED dataset of a connection left — its ontology trees, indexed documentation, metrics,
    profile, exploration and the canvases and investigations it implies — as a schema delete now does by default
    (2026-10-11), for a dataset removed before it did. Behind the same approval as a schema delete, by the same
    scope. Refused while the dataset is still listed, and when the connection's datasets cannot be read just now
    (it cannot be told removed)."""
    from pramanyx import govern
    from pramanyx.db.purge import INVALIDATED_NOT_COUNTED, purge_schema_artifacts
    from pramanyx.db.registry import get_conn_type, is_registered
    from pramanyx.routers.catalog import quick_schemas
    if not is_registered(conn_id):
        raise HTTPException(status_code=404, detail="no such connection — a removed connection is purged whole")
    listed = quick_schemas(conn_id, get_conn_type(conn_id))
    if listed is None:
        raise HTTPException(status_code=503, detail="the connection's datasets could not be read just now")
    if any(str(s.get("name")) == schema for s in listed):
        raise HTTPException(status_code=409, detail="the dataset exists — remove it, and its purge follows")
    govern.guard("connection.schema.delete", f"{conn_id}:{schema}")
    counts = purge_schema_artifacts(conn_id, schema)
    return {"connection_id": conn_id, "schema": schema,
            "removed": {k: v for k, v in counts.items() if v and k not in INVALIDATED_NOT_COUNTED},
            "invalidated": sorted(k for k in counts if k in INVALIDATED_NOT_COUNTED)}


# ── Schema ────────────────────────────────────────────────────────────────────

def _read_schema(conn_id: str, *, refresh: bool = False):
    """Keep the entire checkout on one worker, including a cold connector and cleanup."""
    from pramanyx.kernel.stage_timer import collect
    if refresh:
        _invalidate_schema_cache(conn_id)
    try:
        db = open_connection_for(conn_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Connection not found")
    try:
        from pramanyx.ontology.security_sql import schema_as_read
        if not refresh:
            return schema_as_read(conn_id, _get_schema_cached(conn_id, db))[0], {}
        with collect() as stages:
            schema, _ = schema_as_read(conn_id, _get_schema_cached(conn_id, db))
        return schema, dict(stages)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e
    finally:
        db.close()


@router.post("/connections/{conn_id}/sheets/refresh")
def refresh_sheet_snapshot(conn_id: str):
    """Replace only this configured Google Sheets export. Do not rerun SQL."""
    from contextlib import closing
    from pramanyx.connectors.api.gsheets import GoogleSheetsConnector
    from pramanyx.db.registry import get_conn_type, get_meta
    from pramanyx.workspace.catalog_access import refresh_guard

    guard = refresh_guard(conn_id, "/connections/{conn_id}/sheets/refresh")
    try:
        if get_conn_type(conn_id) != "gsheets":
            raise HTTPException(status_code=400, detail="Select a Google Sheets connection.")
        _, dsn = get_dsn(conn_id)
        meta = get_meta(conn_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Connection not found")
    # Use a separate handle. Keep serving the prior complete snapshot until
    # every configured tab has loaded and the new export is on disk.
    with closing(GoogleSheetsConnector(dsn, connection_id=conn_id, meta=meta, refresh=True, guard=guard)) as db:
        if db.sheet_snapshot_at is None:
            raise HTTPException(status_code=502, detail="Could not download every worksheet.")
        if not db.is_healthy():
            raise HTTPException(status_code=503, detail="Could not confirm the new snapshot. Retry.")
        stamp = db.sheet_snapshot_at
    _invalidate_schema_cache(conn_id)
    return {"sheet_snapshot_at": stamp}


@router.get("/connections/{conn_id}/schema")
async def connection_schema(conn_id: str):
    schema, _ = await asyncio.to_thread(_read_schema, conn_id)
    return {"schema": schema}


@router.post("/connections/{conn_id}/schema/refresh")
async def refresh_schema_cache(conn_id: str, timings: bool = False):
    """Bust the server-side schema cache for a connection and return the fresh schema.

    `?timings=1` also returns a per-stage breakdown of the rebuild. It is reported in
    THIS response rather than through `/dev/stats` because that registry is
    per-process and a serverless deployment answers from many instances — a counter
    read around an 89-second refresh showed no change at all, having been served by
    an instance that did none of the work. Timings from the same response come from
    the instance that did it.
    """
    schema, stages = await asyncio.to_thread(_read_schema, conn_id, refresh=True)
    out = {"ok": True, "schema": schema}
    if timings:
        out["timings"] = dict(sorted(stages.items(), key=lambda kv: -kv[1]))
    return out


@router.get("/connections/{conn_id}/metadata")
async def connection_declared_metadata(conn_id: str):
    """DE-3c — the engine's declared metadata, typed: for each of columns, primary keys, foreign
    keys and comments, whether this engine's read is supported, unsupported or unknown (and
    why), plus the keys and comments it declares. An empty list from an engine that supports
    keys means the schema declares none; from one that does not, that there is nothing to read."""
    loop = asyncio.get_running_loop()
    try:
        db = await asyncio.to_thread(open_connection_for, conn_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Connection not found")

    def _work():
        from pramanyx.db.metadata import read_declared_metadata
        from pramanyx.db.query_history import check_query_history
        try:
            out = read_declared_metadata(db, cache_key=conn_id).as_dict()
            # Arc NV-5 — a fifth fact of the engine, probed rather than declared: whether its query history is readable.
            out["query_history"] = check_query_history(db).as_dict()
            return out
        finally:
            try:
                db.close()
            except Exception as close_exc:
                from pramanyx.kernel.errors import tolerate
                tolerate(close_exc, "connections/declared-metadata: best-effort connection close",
                         counter="connections.declared_metadata.close_failed", conn_id=conn_id)
    return await loop.run_in_executor(None, _work)


@router.get("/connections/{conn_id}/schema/rich")
async def connection_schema_rich(conn_id: str, schema_name: str | None = None):
    def _work():
        from pramanyx.ontology.security_sql import tables_held
        from pramanyx.tools.schema import build_rich_schema
        from pramanyx.db.type_overrides import get_table_overrides
        from pramanyx.connectors.file.local_upload import LocalUploadConnection
        if schema_name:
            from pramanyx.routers.catalog import quick_schemas
            kind, _ = get_dsn(conn_id)
            if kind not in ("duckdb", "postgres", "bigquery", "local_upload") or not re.fullmatch(r"[\w]+", schema_name):
                raise HTTPException(400, "Unsupported schema selection")
            available = quick_schemas(conn_id, kind)
            if available is None:
                raise HTTPException(503, "Could not read the catalog. Refresh and retry.")
            if not any(item["name"] == schema_name for item in available):
                raise HTTPException(404, "Schema unavailable on this connection")
        db = open_connection_for_with_schema(conn_id, schema_name) if schema_name else open_connection_for(conn_id)
        try:
            # Never substitute a default-schema cache entry for the selected schema.
            s = db.get_schema() if schema_name else _get_schema_cached(conn_id, db)
            declared = None
            try:
                from pramanyx.db.metadata import declared_join_candidates, read_declared_metadata
                from pramanyx.tools.schema import parse_schema_tables
                declared = declared_join_candidates(
                    read_declared_metadata(db, cache_key=f"{conn_id}|{schema_name}" if schema_name else conn_id),
                    parse_schema_tables(s),
                )
            except Exception:
                declared = None
            result = build_rich_schema(s, declared=declared)
            # A partial read must never be journalled as the loss of other schemas.
            if not schema_name:
                from pramanyx.db.table_history import note_shapes
                note_shapes(conn_id, result.get("tables") or [])
            from pramanyx.sql.rls import bare_name
            # Journal physical shapes once. Restrict the new response only, after lookup.
            held_for = tables_held(conn_id)
            # Apply user type overrides so the rich schema stays in sync
            for table in result.get("tables", []):
                tname = table.get("name", "")
                held = held_for(tname) if held_for else None
                if held:
                    table["withheld"] = held.said
                    if held.rows:
                        table["row_count"] = None
                    for col in table.get("columns", []):
                        if held.rows or bare_name(col["name"]) in held.masked:
                            col.pop("description", None)
                # Legacy display overrides lack a schema key and can mask a real upload edit.
                overrides = {} if isinstance(db, LocalUploadConnection) else get_table_overrides(conn_id, tname)
                if overrides:
                    for col in table.get("columns", []):
                        if col.get("name") in overrides:
                            col["type"] = overrides[col["name"]]
            return result
        finally:
            db.close()

    try:
        return await asyncio.to_thread(_work)
    except KeyError:
        raise HTTPException(404, "Connection not found")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/connections/{conn_id}/schema/mermaid")
async def connection_schema_mermaid(conn_id: str):
    try:
        db = await asyncio.to_thread(open_connection_for, conn_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Connection not found")
    try:
        from pramanyx.tools.schema import build_mermaid_er
        def _work():
            from pramanyx.ontology.security_sql import schema_as_read
            try:
                s, _ = schema_as_read(conn_id, _get_schema_cached(conn_id, db))
                return {"diagram": build_mermaid_er(s)}
            finally:
                db.close()
        return await asyncio.to_thread(_work)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ── Schema profile ────────────────────────────────────────────────────────────

@router.get("/connections/{conn_id}/schema/profile")
async def connection_schema_profile(conn_id: str):
    """Return cached column/table profiles for the Schema Shape tab."""
    from pramanyx.ontology.security_sql import tables_held
    try:
        db = await asyncio.to_thread(open_connection_for, conn_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Connection not found")
    try:
        from pramanyx.tools.schema import parse_schema_tables
        from pramanyx.tools.profile_cache import compute_schema_fingerprint, load_profiles

        def _work():
            try:
                schema_str = _get_schema_cached(conn_id, db)
                table_cols = parse_schema_tables(schema_str)
                col_counts = {t: len(cols) for t, cols in table_cols.items()}
                fingerprint = compute_schema_fingerprint(col_counts, schema=getattr(db, "_schema_name", ""))
                return load_profiles(conn_id, fingerprint)
            finally:
                db.close()

        cached = await asyncio.to_thread(_work)
        if cached is None:
            return {"available": False, "tables": [], "columns": []}
        table_profiles, column_profiles = cached
        held_for = await asyncio.to_thread(tables_held, conn_id)
        # Profiles include cross-column derivations and examples computed over all rows.
        # Never present them as statistics about an individual reader's subset.
        withheld = {}
        if held_for:
            for profile in (*table_profiles.values(), *column_profiles.values()):
                if profile.table not in withheld and (held := held_for(profile.table)):
                    withheld[profile.table] = held.said
        tables = [tp.to_dict() for tp in table_profiles.values() if tp.table not in withheld]
        columns = [cp.to_dict() for cp in column_profiles.values() if cp.table not in withheld]
        return {
            "available": bool(tables or columns) or not withheld,
            "tables": tables, "columns": columns,
            **({"withheld": list(withheld)} if withheld else {}),
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ── Freshness ─────────────────────────────────────────────────────────────────

@router.get("/connections/{conn_id}/freshness")
async def connection_freshness(conn_id: str):
    try:
        db = await asyncio.to_thread(open_connection_for, conn_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Connection not found")

    def _work():
        from pramanyx.tools.schema import parse_schema_tables
        _DATE_PAT = re.compile(
            r"(_at|_date|_time|_ts|timestamp|created|updated|modified|inserted)$",
            re.IGNORECASE,
        )
        try:
            schema_str = db.get_schema()
            table_cols = parse_schema_tables(schema_str)
        except Exception:
            db.close()
            return {"freshness": None, "source": None}

        max_ts: str | None = None
        max_source: str | None = None
        # Backtick engines read a double-quoted name as a string literal — every probe
        # then errored into the except below and freshness reported null.
        from pramanyx.db.quoting import ident_quote
        q = ident_quote(db)
        for table, cols in list(table_cols.items())[:12]:
            date_cols = [c for c in cols if _DATE_PAT.search(c)][:1]
            for col in date_cols:
                try:
                    result = db.execute("freshness", f'SELECT MAX({q}{col}{q}) AS max_ts FROM {q}{table}{q}')
                    if not result.error and result.rows and result.rows[0][0] not in (None, "NULL"):
                        val = str(result.rows[0][0])
                        if max_ts is None or val > max_ts:
                            max_ts = val
                            max_source = f"{table}.{col}"
                except Exception:
                    continue
        db.close()
        return {"freshness": max_ts, "source": max_source}

    return await asyncio.to_thread(_work)


# ── Table sample ──────────────────────────────────────────────────────────────

@router.get("/connections/{conn_id}/tables/{table}/sample")
async def table_sample(conn_id: str, table: str, limit: int = 100, schema: str = ""):
    safe_table  = table.replace('"', '').replace('`', '').replace(';', '')
    safe_schema = schema.replace('"', '').replace('`', '').replace(';', '') if schema else ""
    _limit = int(limit)
    from pramanyx.ontology.security_sql import tables_held
    from pramanyx.sql.rls import bare_name
    fqn = f"{safe_schema}.{safe_table}" if safe_schema else safe_table
    held_for = await asyncio.to_thread(tables_held, conn_id)
    held = held_for(fqn) if held_for else None
    permitted = None
    if held and held.masked:
        metadata = await table_columns(conn_id, safe_table, safe_schema)
        permitted = [c["name"] for c in metadata["columns"] if bare_name(c["name"]) not in held.masked]
        if not permitted:
            return {"columns": [], "rows": [], "row_count": 0,
                    "error": "Preview withheld. No readable columns could be verified."}

    def _work():
        db = None
        try:
            db = open_connection_for(conn_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="Connection not found")
        try:
            from pramanyx.db.quoting import ident_quote, qualified_table
            ref = qualified_table(db, safe_table, safe_schema or None)
            projection = "*"
            if permitted:
                q = ident_quote(db)
                if any(q in name or "\\" in name or "\x00" in name for name in permitted):
                    return {"columns": [], "rows": [], "row_count": 0,
                            "error": "Preview withheld. A column name could not be quoted safely."}
                projection = ", ".join(f"{q}{name}{q}" for name in permitted)
            # Project only permitted columns at source and still enforce policies on the final SQL.
            result = db.execute("sample", f"SELECT {projection} FROM {ref} LIMIT {_limit}")
            error = result.error
            if error and getattr(db, "_seed_failed", None):
                # A failed seed materialization presents as "table does not exist" —
                # surface the real cause instead of a bare binder error.
                error = f"{error} (sample seed problem: {db._seed_failed})"
            rows = [] if error else result.rows or []
            out = {"columns": result.columns, "rows": rows, "row_count": len(rows), "error": error}
            caveats = list(result.caveats or [])
            if held and held.rows and not rows and not error:
                caveats.append("No rows are visible with your access.")
            if permitted:
                caveats.append("Restricted columns were withheld from this preview.")
            if caveats:
                out["caveats"] = caveats
            return out
        finally:
            if db:
                try:
                    db.close()
                except Exception:
                    pass

    return await asyncio.to_thread(_work)


@router.get("/connections/{conn_id}/tables/{table}/columns")
async def table_columns(conn_id: str, table: str, schema: str = ""):
    """Reliable per-table column list (name + type) via a direct query — the
    same lightweight path as the sample reader, so Overview and Sample Data stay
    in sync even when the heavy whole-connection rich schema is unavailable."""
    safe_table = table.replace('"', "").replace('`', "").replace(";", "")
    safe_schema = schema.replace('"', "").replace('`', "").replace(";", "") if schema else ""
    literal_table = safe_table.replace("'", "''")
    literal_schema = safe_schema.replace("'", "''")
    ref = f'"{safe_schema}"."{safe_table}"' if safe_schema else f'"{safe_table}"'

    def _work():
        db = None
        try:
            db = open_connection_for(conn_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="Connection not found")
        try:
            # For DuckDB we can use raw_execute to bypass _validate (which rejects
            # DESCRIBE / PRAGMA) and avoid thread-safety issues by creating db in-thread.
            from pramanyx.db.type_overrides import apply_overrides
            from pramanyx.connectors.file.local_upload import LocalUploadConnection

            def display_columns(cols):
                if isinstance(db, LocalUploadConnection):
                    return {"columns": cols}
                return {"columns": apply_overrides(conn_id, safe_table, cols)}

            # DuckDB-like connectors (including LocalUploadConnection) have dialect=duckdb
            # and raw_execute to bypass validation for DESCRIBE / PRAGMA.
            if getattr(db, 'dialect', '') == 'duckdb' and hasattr(db, 'raw_execute'):
                # 1. DESCRIBE is the most reliable path for DuckDB/MotherDuck — it always
                # returns concrete types (INTEGER, VARCHAR, TIMESTAMP, etc.) and works
                # across attached databases, in-memory, and remote MotherDuck.
                try:
                    columns, rows, _ = db.raw_execute(f"DESCRIBE {ref}")
                    if rows:
                        cols = [{"name": r[0], "type": norm_type(str(r[1]))} for r in rows]
                        return display_columns(cols)
                except Exception:
                    pass
                # 2. PRAGMA table_info — SQLite-native, works everywhere DuckDB works.
                try:
                    columns, rows, _ = db.raw_execute(f"PRAGMA table_info({ref})")
                    if rows:
                        cols = [{"name": r[1], "type": norm_type(str(r[2]))} for r in rows]
                        return display_columns(cols)
                except Exception:
                    pass
                # 3. INFORMATION_SCHEMA.COLUMNS with current_database filter — standard SQL,
                # but MotherDuck sometimes returns empty data_type here, so we only use it
                # if it actually yields types.
                try:
                    where = f"table_name = '{literal_table}'"
                    if safe_schema:
                        where += f" AND table_schema = '{literal_schema}'"
                    _, db_rows, _ = db.raw_execute("SELECT current_database()")
                    if db_rows:
                        current_db = str(db_rows[0][0]).replace("'", "''")
                        where += f" AND table_catalog = '{current_db}'"
                    columns, rows, _ = db.raw_execute(
                        "SELECT column_name, data_type FROM INFORMATION_SCHEMA.COLUMNS "
                        f"WHERE {where} ORDER BY ordinal_position"
                    )
                    if rows:
                        cols = [{"name": r[0], "type": norm_type(str(r[1]) if r[1] is not None else "")} for r in rows]
                        if any(c["type"] for c in cols):
                            return display_columns(cols)
                except Exception:
                    pass
                # 3b. INFORMATION_SCHEMA.COLUMNS WITHOUT table_catalog filter.
                try:
                    where = f"table_name = '{literal_table}'"
                    if safe_schema:
                        where += f" AND table_schema = '{literal_schema}'"
                    columns, rows, _ = db.raw_execute(
                        "SELECT column_name, data_type FROM INFORMATION_SCHEMA.COLUMNS "
                        f"WHERE {where} ORDER BY ordinal_position"
                    )
                    if rows:
                        cols = [{"name": r[0], "type": norm_type(str(r[1]) if r[1] is not None else "")} for r in rows]
                        if any(c["type"] for c in cols):
                            return display_columns(cols)
                except Exception:
                    pass
                # 4. Final fallback: empty SELECT — use cursor description to recover types.
                try:
                    columns, rows, types = db.raw_execute(f"SELECT * FROM {ref} LIMIT 0")
                    cols = [{"name": c, "type": norm_type(t) or ""} for c, t in zip(columns, types)]
                    return display_columns(cols)
                except Exception:
                    pass
            else:
                # Non-DuckDB path: use standard execute (which validates SQL)
                try:
                    where = f"table_name = '{literal_table}'"
                    if safe_schema:
                        where += f" AND table_schema = '{literal_schema}'"
                    res = db.execute(
                        "columns",
                        # Uppercase: required by BigQuery, folded by Postgres — the
                        # lowercase form 404'd there and column types came back empty.
                        "SELECT column_name, data_type FROM INFORMATION_SCHEMA.COLUMNS "
                        f"WHERE {where} ORDER BY ordinal_position",
                     internal=True)
                    if res.rows:
                        cols = [{"name": r[0], "type": norm_type(str(r[1]))} for r in res.rows]
                        return display_columns(cols)
                except Exception:
                    pass
                try:
                    from pramanyx.db.quoting import qualified_table
                    fq = qualified_table(db, safe_table, safe_schema or None)
                    res = db.execute("columns", f"SELECT * FROM {fq} LIMIT 0", internal=True)
                    cols = [{"name": c, "type": ""} for c in res.columns]
                    return display_columns(cols)
                except Exception:
                    pass
            return {"columns": []}
        finally:
            if db:
                try:
                    db.close()
                except Exception:
                    pass

    return await asyncio.to_thread(_work)




class _AlterColumnRequest(BaseModel):
    column: str
    new_type: str


@router.post("/connections/{conn_id}/tables/{table}/alter-column")
async def alter_table_column(conn_id: str, table: str, body: _AlterColumnRequest, schema: str = ""):
    """Persist a local import contract or report the external engine's answer."""
    from pramanyx.connectors.file.local_upload import LocalUploadConnection
    from pramanyx.db.type_overrides import set_override

    def _work():
        try:
            conn_type, _ = get_dsn(conn_id)
            db = open_connection_for(conn_id)
        except KeyError:
            raise HTTPException(404, "Connection not found")
        try:
            if conn_type == "local_upload":
                if not isinstance(db, LocalUploadConnection):
                    raise HTTPException(409, "The upload is unavailable. Refresh the connection.")
                try:
                    actual = db.alter_column_type(schema or "main", table, body.column, body.new_type)
                except LookupError as exc:
                    raise HTTPException(404, "Active import or column not found.") from exc
                except ValueError as exc:
                    raise HTTPException(422, str(exc)) from exc
                except Exception as exc:
                    logger.exception("Could not change an uploaded column type")
                    raise HTTPException(500, "Could not apply the column type. Refresh the table and retry.") from exc
                return {
                    "ok": True, "applied": True, "override_only": False, "sql": None,
                    "message": f"Column {body.column} is {actual}.",
                }

            safe_table = table.replace('"', "").replace(";", "")
            safe_schema = schema.replace('"', "").replace(";", "") if schema else ""
            safe_col = body.column.replace('"', "").replace(";", "")
            safe_type = body.new_type.replace(";", "")
            ref = f'"{safe_schema}"."{safe_table}"' if safe_schema else f'"{safe_table}"'
            set_override(conn_id, safe_table, safe_col, safe_type)
            try:
                # DuckDB syntax (best-effort; many connectors don't support ALTER COLUMN TYPE)
                sql = f'ALTER TABLE {ref} ALTER COLUMN "{safe_col}" TYPE {safe_type}'
                result = db.execute("alter_column", sql)
                if not result.error:
                    return {
                        "ok": True, "applied": True, "override_only": False, "sql": sql,
                        "message": f"Column {safe_col} changed to {safe_type}.",
                    }
                # DE-1 (ROADMAP §3.51) — the door's answer is the answer. A refused statement comes back as a result
                # with an error, not a raise, and this route read only the raise: every door refuses an ALTER (Pramanyx
                # writes nothing to a warehouse), so it answered `applied: true` whatever the engine said — the
                # gate-map census row for this site, §3.49's leftover. A refusal takes the path a driver error took.
                refused = result.error
            except Exception as e:
                refused = str(e)
            # Other connectors: the door refused the ALTER, or the engine cannot run it, and we cannot
            # rewrite the source. We saved a DISPLAY-ONLY override (catalog shows the new type) but the
            # underlying column type is unchanged and queries still use the real type.
            # Be honest about this — do NOT claim the column was changed.
            return {
                "ok": True, "applied": False, "override_only": True, "sql": None,
                "error": refused,
                "message": (
                    f"Saved a display override: the catalog will show {safe_col} as {safe_type}, "
                    f"but Pramanyx does not change a column's type in the database (the statement was "
                    f"refused: {refused}), so the database column is unchanged and queries still use "
                    f"its real type."
                ),
            }
        finally:
            try:
                db.close()
            except Exception:
                pass

    result = await asyncio.to_thread(_work)
    _invalidate_schema_cache(conn_id)

    # Invalidate Qdrant investigation cache for this connection so old cached
    # SQL (generated before the type change) is not replayed.
    try:
        from pramanyx.tools.prior_analyses import INVESTIGATIONS_COLLECTION
        from pramanyx.semantic.vector_store import delete_by_filter
        from qdrant_client.models import Filter, FieldCondition, MatchValue
        filt = Filter(
            must=[FieldCondition(key="connection_id", match=MatchValue(value=conn_id))]
        )
        deleted = delete_by_filter(INVESTIGATIONS_COLLECTION, filt)
        if deleted:
            print(f"[alter_column] cleared {deleted} cached investigations for {conn_id}")
    except Exception:
        pass
    return result

# ── Instructions ──────────────────────────────────────────────────────────────

@router.get("/connections/{conn_id}/instructions")
def get_instructions(conn_id: str):
    from pramanyx.semantic.instructions import connection_instructions
    return {"text": connection_instructions(conn_id)}


@router.put("/connections/{conn_id}/instructions")
def put_instructions(conn_id: str, req: InstructionsRequest):
    from pramanyx.semantic.instructions import set_connection_instructions
    set_connection_instructions(conn_id, req.text)
    return {"ok": True}


# ── Settings ──────────────────────────────────────────────────────────────────

@router.get("/connections/{conn_id}/settings")
def get_conn_settings(conn_id: str):
    return get_connection_settings(conn_id)


@router.put("/connections/{conn_id}/settings")
def put_conn_settings(conn_id: str, body: _ConnectionSettings):
    # Merge only the fields the caller actually sent (partial update) so toggling one
    # setting — e.g. briefings_enabled — never clobbers another (ontology_refresh_hours).
    return update_connection_settings(conn_id, body.model_dump(exclude_unset=True))


# ── Files (local_upload connector) ────────────────────────────────────────────

def _open_file_connector(conn_id: str, need: str):
    try:
        db = open_connection_for(conn_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Connection not found")
    if not hasattr(db, need):
        raise HTTPException(status_code=400, detail="Connection is not a file connector")
    return db


def _max_upload_bytes() -> int:
    """Per-file upload ceiling (MB) from PRAMANYX_MAX_UPLOAD_MB; default 512 MB."""
    import os
    try:
        mb = int(os.getenv("PRAMANYX_MAX_UPLOAD_MB", "512"))
    except ValueError:
        mb = 512
    return max(1, mb) * 1024 * 1024


def _stage_upload(file: UploadFile):
    """Write an UploadFile to a temp dir under its original name; return (tmp_dir, tmp_path).

    Streams in chunks and enforces PRAMANYX_MAX_UPLOAD_MB so an oversized upload is
    aborted (and its partial temp removed) before it can fill the disk — rather
    than copying the whole stream first.
    """
    import shutil
    import tempfile
    original = Path(file.filename or "upload.csv").name
    tmp_dir = Path(tempfile.mkdtemp())
    tmp_path = tmp_dir / original
    cap = _max_upload_bytes()
    written = 0
    try:
        with tmp_path.open("wb") as out:
            while chunk := file.file.read(1024 * 1024):
                written += len(chunk)
                if written > cap:
                    raise HTTPException(
                        status_code=413,
                        detail=f"file exceeds the {cap // (1024 * 1024)} MB upload limit",
                    )
                out.write(chunk)
    except BaseException:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise
    return tmp_dir, tmp_path


#: Public: a file brought to Spreadsheets is received with the same cap (`pramanyx/routers/sheets.py`).
stage_upload = _stage_upload


def _rearm_exploration_after_upload(conn_id: str, schema: str | None) -> bool:
    """Re-arm background schema-exploration after new tables land via upload.

    On-connect exploration (create_connection) fires *before* any file is
    uploaded, so a file connection's first real data never triggered intelligence
    — profiling, join inference, ontology and BusinessProfile materialized only
    lazily on the first question. This closes that gap: every upload re-arms
    Scout, scoped to the schema that received the tables. ``auto=True`` keeps it
    under Scout governance and self-skips when a run for that schema is already
    active, so a burst of uploads can't stack runs. Best-effort — a re-arm
    failure never fails the ingest that already succeeded.
    """
    try:
        return _kickoff_exploration(conn_id, schema_name=schema or None, auto=True)
    except Exception:
        logger.warning("upload: explorer re-arm failed for %s", conn_id, exc_info=True)
        return False


@router.post("/connections/{conn_id}/files/analyze")
async def analyze_connection_file(conn_id: str, file: UploadFile = File(...)):
    """Inspect a file (columns, inferred types, type-mismatch suggestions, preview)
    without ingesting it — drives the import review UI."""
    import shutil
    db = _open_file_connector(conn_id, "analyze_file")
    tmp_dir, tmp_path = _stage_upload(file)
    try:
        loop = asyncio.get_running_loop()
        info = await loop.run_in_executor(None, lambda: db.analyze_file(tmp_path))
        info["filename"] = tmp_path.name
        return info
    except Exception as exc:
        logger.exception("file analyze failed")
        # The reason goes to the CALLER, not only the server log. "Analyze failed"
        # was all the UI could ever say, so a user could not tell a non-UTF-8 CSV
        # from a missing DuckDB extension from a genuinely corrupt file — and
        # neither could anyone helping them without shell access to the logs.
        # DuckDB's own messages are good ("This file is not utf-8 encoded", and it
        # even suggests the fix); passing them through is strictly better than
        # replacing them with nothing.
        raise HTTPException(status_code=400, detail=f"Analyze failed: {exc}")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _ingest_with_filename(db, path, **options):
    """Use the same file address for upload results, listing and deletion."""
    from pramanyx.connectors.file.local_upload import LocalUploadConnection

    if isinstance(db, LocalUploadConnection):
        return db.ingest_file_with_name(path, **options)
    return db.ingest_file(path, **options), path.name


@router.post("/connections/{conn_id}/files", status_code=201)
async def upload_file_to_connection(
    conn_id: str,
    file: UploadFile = File(...),
    table_name: Optional[str] = Form(None),
    schema_name: Optional[str] = Form(None, alias="schema"),
    column_types: Optional[str] = Form(None),
    required_columns: Optional[str] = Form(None),
):
    """Ingest a file as a table. Optional table_name, schema, and column_types
    (a JSON object mapping column → cast type) configure the import."""
    import shutil
    from pramanyx.connectors.file.local_upload import RequiredValuesError

    db = _open_file_connector(conn_id, "ingest_file")
    required = ()
    if required_columns is not None:
        try:
            names = json.loads(required_columns)
            if not isinstance(names, list) or len(names) > 1024 or not all(
                isinstance(name, str) and name for name in names
            ):
                raise ValueError
            required = tuple(dict.fromkeys(names))
        except (ValueError, TypeError):
            raise HTTPException(400, "Expected up to 1024 required column names.")
    types: dict = {}
    if column_types:
        try:
            parsed = json.loads(column_types)
            if isinstance(parsed, dict):
                types = parsed
        except Exception:
            raise HTTPException(status_code=400, detail="column_types must be valid JSON")
    tmp_dir, tmp_path = _stage_upload(file)
    try:
        loop = asyncio.get_running_loop()
        tname, filename = await loop.run_in_executor(
            None,
            lambda: _ingest_with_filename(
                db, tmp_path,
                table_name=(table_name or None),
                schema=(schema_name or "main"),
                column_types=types,
                **({"required_columns": required} if required else {}),
            ),
        )
        # New table on this connection → the conn-keyed schema cache is stale NOW,
        # not at TTL expiry. Without this, the quick /ask path answered from a
        # snapshot that predated the upload and silently dropped the new tables.
        _invalidate_schema_cache(conn_id)
        rearmed = _rearm_exploration_after_upload(conn_id, schema_name or "main")
        return {
            "table_name": tname,
            "schema": schema_name or "main",
            "filename": filename,
            "message": "File ingested",
            "exploring": rearmed,
        }
    except RequiredValuesError as exc:
        raise HTTPException(422, str(exc)) from exc
    except TypeError:
        if required:
            raise HTTPException(400, "This import could not validate required values.")
        if hasattr(db, "ingest_file_with_name"):
            # A failed local import must never be retried against the default schema.
            raise HTTPException(400, "Ingestion failed")
        # Connector without the extended signature — fall back to plain ingest.
        tname = await asyncio.get_running_loop().run_in_executor(
            None, lambda: db.ingest_file(tmp_path, table_name=(table_name or None))
        )
        _invalidate_schema_cache(conn_id)
        rearmed = _rearm_exploration_after_upload(conn_id, schema_name or "main")
        return {"table_name": tname, "filename": tmp_path.name,
                "message": "File ingested", "exploring": rearmed}
    except Exception:
        logger.exception("file ingestion failed")
        raise HTTPException(status_code=400, detail="Ingestion failed")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


@router.post("/connections/{conn_id}/files/bulk", status_code=201)
async def bulk_upload_files_to_connection(
    conn_id: str,
    files: list[UploadFile] = File(...),
    schema_name: Optional[str] = Form(None, alias="schema"),
):
    """Ingest many files into a single schema in one request, with DuckDB's
    inferred column types (no per-file review). One bad file doesn't sink the
    batch — every file gets an independent ok/error result."""
    import shutil
    db = _open_file_connector(conn_id, "ingest_file")
    target = schema_name or "main"

    results: list[dict] = []
    for file in files:
        tmp_dir, tmp_path = _stage_upload(file)
        try:
            tname, filename = await asyncio.to_thread(_ingest_with_filename, db, tmp_path,
                                                     table_name=None, schema=target)
            results.append({
                "filename": filename,
                "table_name": tname,
                "status": "ok",
            })
        except Exception as e:
            results.append({
                "filename": tmp_path.name,
                "status": "error",
                "error": str(e),
            })
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    added = sum(1 for r in results if r["status"] == "ok")
    rearmed = False
    if added:
        # New tables landed → drop the conn-keyed schema snapshot immediately
        # (same staleness class as the single-file upload above).
        _invalidate_schema_cache(conn_id)
        # One re-arm for the whole batch (not per file) — the self-skip in
        # kickoff_exploration would collapse duplicates anyway, but debouncing
        # here keeps a 50-file bulk import from spawning 50 kickoff tasks.
        rearmed = _rearm_exploration_after_upload(conn_id, target)
    return {
        "schema": target,
        "results": results,
        "added": added,
        "failed": len(results) - added,
        "exploring": rearmed,
    }


@router.get("/connections/{conn_id}/files")
async def list_connection_files(conn_id: str):
    loop = asyncio.get_running_loop()
    try:
        db = await asyncio.to_thread(open_connection_for, conn_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Connection not found")
    if not hasattr(db, "list_files"):
        return {"files": []}
    return {"files": await loop.run_in_executor(None, db.list_files)}


@router.delete("/connections/{conn_id}/files/{filename}", status_code=200)
async def delete_connection_file(conn_id: str, filename: str, schema: str = "main"):
    loop = asyncio.get_running_loop()
    def _delete():
        try:
            db = open_connection_for(conn_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="Connection not found")
        if not hasattr(db, "delete_file"):
            raise HTTPException(status_code=400, detail="Not a file connector")
        try:
            db.delete_file(filename, schema)
        except TypeError:
            db.delete_file(filename)
        db.close()
    await loop.run_in_executor(None, _delete)
    return {"message": f"File '{filename}' removed"}


@router.get("/connections/{conn_id}/schemas")
async def list_connection_schemas(conn_id: str):
    loop = asyncio.get_running_loop()
    def _work():
        db = _open_file_connector(conn_id, "list_schemas")
        result = db.list_schemas()
        db.close()
        return result
    return {"schemas": await loop.run_in_executor(None, _work)}


class _SchemaCreate(BaseModel):
    name: str


@router.post("/connections/{conn_id}/schemas", status_code=201)
async def create_connection_schema(conn_id: str, body: _SchemaCreate):
    loop = asyncio.get_running_loop()
    db = _open_file_connector(conn_id, "create_schema")
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Schema name is required")
    schema = await loop.run_in_executor(None, lambda: db.create_schema(name))
    return {"schema": schema, "message": "Schema created"}


def _purge_schema_artifacts(conn_id: str, schema: str) -> None:
    """Delete every derived artifact tied to a removed (connection, schema) — profile,
    ontology, explorer findings, briefings/patterns, canvases, investigations + evidence,
    monitors. Delegates to the schema-scoped cascade. Best-effort. (A whole-connection
    delete goes through purge_connection_artifacts.)"""
    from pramanyx.db.purge import purge_schema_artifacts
    purge_schema_artifacts(conn_id, schema)


@router.delete("/connections/{conn_id}/schemas/{schema}", status_code=200)
async def delete_connection_schema(conn_id: str, schema: str):
    """Remove a whole schema from a workspace connection — drops its DuckDB schema +
    every backing upload file, then purges the schema's derived profile/exploration."""
    # G1: declared HIGH in govern.actions since P4, and never enforced — dropping a schema
    # takes its tables, its uploads and its derived artifacts with it, so it is gated on the
    # same approval the connection delete below it has always required.
    from pramanyx import govern
    govern.guard("connection.schema.delete", f"{conn_id}:{schema}")
    loop = asyncio.get_running_loop()
    def _work():
        db = _open_file_connector(conn_id, "drop_schema")
        if not hasattr(db, "drop_schema"):
            raise HTTPException(status_code=400, detail="Not a file connector")
        try:
            db.drop_schema(schema)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        finally:
            db.close()
    await loop.run_in_executor(None, _work)
    _purge_schema_artifacts(conn_id, schema)
    return {"message": f"Schema '{schema}' removed"}


@router.delete("/connections/{conn_id}/tables/{table}", status_code=200)
async def delete_connection_table(conn_id: str, table: str, schema: str = "main"):
    """Remove a single table from a workspace connection — drops it from DuckDB and
    deletes its backing upload file(s)."""
    # G1: see delete_connection_schema — same declared-but-unenforced gap, one grain down.
    from pramanyx import govern
    govern.guard("connection.table.delete", f"{conn_id}:{schema}.{table}")
    loop = asyncio.get_running_loop()
    def _work():
        db = _open_file_connector(conn_id, "delete_table")
        if not hasattr(db, "delete_table"):
            raise HTTPException(status_code=400, detail="Not a file connector")
        try:
            db.delete_table(table, schema)
        finally:
            db.close()
    await loop.run_in_executor(None, _work)
    return {"message": f"Table '{table}' removed"}


@router.post("/connections/{conn_id}/restore-samples", status_code=200)
async def restore_connection_samples(conn_id: str, schema: str | None = None):
    """Undo a sample-schema removal — clear the removed-seed tombstone so the bundled sample
    catalog re-materializes on the next request. Optional ``schema`` restores just one."""
    loop = asyncio.get_running_loop()
    def _work():
        db = _open_file_connector(conn_id, "restore_seeds")
        try:
            db.restore_seeds(schema)
        finally:
            db.close()
    await loop.run_in_executor(None, _work)
    return {"message": "Sample data restored" + (f" ('{schema}')" if schema else "")}


# ── Causal graph ────────────────────────────────────────────────────────────

@router.get("/connections/{conn_id}/causal-graph")
def get_causal_graph(conn_id: str):
    """Gone (Arc ED, ED-5; the user, 2026-10-24: "Impacts are the one store"). An empty list would read as "nothing bears
    on anything"; the answer moved, and is said."""
    raise HTTPException(status_code=410, detail=(
        "What one promise does to another is a declared impact now, measured through the object door: read them "
        "with GET /ontology/processes?connection_id=" + conn_id + " (its `impacts`)."))
