"""Durable dispatch on the application's automation scheduler.

The due index is the restart queue. A live worker retains an OS or database
lock across the source read, not just while claiming work. A process death
releases that lock. The persisted attempt count bounds crash recovery and a
generation check fences a paused or replaced run at the commit boundary.
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
from contextlib import asynccontextmanager, closing, contextmanager
from pathlib import Path

from fastapi import HTTPException

from pramanyx.db.backend import connect_store, is_postgres
from pramanyx.db.paths import state_dir
from pramanyx.kernel.job_auth import job_auth_context
from pramanyx.org.context import (
    DEFAULT_ORG_ID, current_org_id, reset_actor, reset_user_id, set_actor, set_user_id, using_org,
)
from pramanyx.security.authz import Principal, check_owner, local_operator, require_identity_enabled
from pramanyx.workspace.context import current_workspace_id, workspace_scope

logger = logging.getLogger(__name__)
_JOB = "incremental_materializations"
_STORE = "incremental_pipelines.db"
PAGE_DELAY = 2
DEFAULT_RETRIES = 2
PER_TICK = 4


def retry_delay(attempt):
    return 5 * 2 ** (attempt - 1)


def _connect():
    return connect_store(state_dir() / _STORE, default=Path("data") / _STORE)


@contextmanager
def store():
    with closing(_connect()) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS incremental_state (
            owner TEXT NOT NULL, id TEXT NOT NULL, revision INTEGER NOT NULL,
            state TEXT NOT NULL, PRIMARY KEY(owner, id))""")
        db.execute("""CREATE TABLE IF NOT EXISTS incremental_attempts (
            owner TEXT NOT NULL, id TEXT NOT NULL, revision INTEGER NOT NULL,
            receipt TEXT NOT NULL, output TEXT NOT NULL, PRIMARY KEY(owner, id, revision))""")
        db.execute("""CREATE TABLE IF NOT EXISTS incremental_values (
            owner TEXT NOT NULL, id TEXT NOT NULL, entity TEXT NOT NULL,
            amount TEXT NOT NULL, PRIMARY KEY(owner, id, entity))""")
        db.execute("""CREATE TABLE IF NOT EXISTS incremental_clock (
            owner TEXT NOT NULL, id TEXT NOT NULL, generation INTEGER NOT NULL,
            due DOUBLE PRECISION, tries INTEGER NOT NULL, config TEXT NOT NULL,
            checked TEXT, error TEXT NOT NULL, PRIMARY KEY(owner,id))""")
        db.execute("CREATE INDEX IF NOT EXISTS incremental_due ON incremental_clock(due)")
        db.commit()
        yield db


@contextmanager
def exclusive(owner, identifier):
    from pramanyx.automations.metric_lock import reserve

    key = hashlib.sha256(f"pipeline:{owner}:{identifier}".encode()).hexdigest()
    if is_postgres():
        # The pool keys by (schema, row_factory). Reserve the other connection
        # for this lock or the first nested store() rolls its transaction back.
        with closing(connect_store(state_dir() / _STORE, default=Path("data") / _STORE,
                                   row_factory=True)) as db, db:
            lock = int(key[:15], 16)
            yield bool(db.execute("SELECT pg_try_advisory_xact_lock(?)", (lock,)).fetchone()[0])
    else:
        # reserve() namespaces by ambient org. The owner digest already includes
        # the org, and a scheduler enters here before restoring that context.
        org = current_org_id()
        with using_org(DEFAULT_ORG_ID), reserve(key) as acquired, using_org(org):
            yield acquired


def _scheduler():
    from pramanyx.automations.scheduler import automation_scheduler
    return automation_scheduler


@asynccontextmanager
async def lifespan(app):
    scheduler = _scheduler()
    if not scheduler.running:
        yield
        return
    scheduler.add_job(tick, "interval", seconds=1, id=_JOB, coalesce=True,
                      max_instances=1, replace_existing=True, misfire_grace_time=2)
    try:
        yield
    finally:
        if scheduler.running and scheduler.get_job(_JOB):
            scheduler.remove_job(_JOB)


def available():
    scheduler = _scheduler()
    return bool(scheduler.running and scheduler.get_job(_JOB))


def status(db, owner, identifier):
    row = db.execute("""SELECT generation, due, tries, config, checked, error
                        FROM incremental_clock WHERE owner=? AND id=?""", (owner, identifier)).fetchone()
    if not row:
        return dict(available=available(), enabled=False, generation=0, minutes=5)
    generation, due, tries, config, checked, error = row
    options = json.loads(config)
    return dict(available=available(), generation=generation, enabled=due is not None, due=due,
                tries=tries, minutes=options["minutes"], size=options["size"], ceiling=options["ceiling"],
                poll_seconds=options.get("poll_seconds"), retries=options.get("retries", DEFAULT_RETRIES),
                checked=checked, error=error)


def authority(conn_id):
    auth = job_auth_context("incremental_pipeline")
    if auth["verified_by"] in ("none", "service principal") or not auth["person"]:
        raise HTTPException(403, "A person must start this pipeline.")
    if auth["verified_by"] == "sign-in off" and auth["person"] != local_operator():
        raise HTTPException(403, "Only the local operator can start a pipeline without sign-in.")
    auth.pop("at")
    return dict(auth, conn_id=conn_id, workspace=current_workspace_id())


@contextmanager
def _acting(auth):
    from pramanyx.rbac.permissions import Permission
    from pramanyx.rbac.resolver import has_permission

    person, org, conn_id = auth["person"], auth["org"], auth["conn_id"]
    identified = require_identity_enabled()
    principal = Principal(user_id=person, org_id=org) if identified else None
    with using_org(org), workspace_scope(auth["workspace"]):
        actor = set_actor(person)
        user = set_user_id(person if identified else "")
        try:
            if auth != authority(conn_id) or not all(
                has_permission(principal, p) for p in (Permission.RESOURCE_READ, Permission.RESOURCE_WRITE, Permission.ANALYSIS_RUN)
            ):
                raise PermissionError("Operator authority changed")
            check_owner("connection", conn_id, principal)
            yield principal
        finally:
            reset_user_id(user)
            reset_actor(actor)


def _dispatch(owner, identifier, generation):
    from pramanyx.pipeline.incremental import PipelineBatch, _execute, _load, _scope

    with exclusive(owner, identifier) as acquired:
        if not acquired:
            return
        with store() as db:
            # Recheck eligibility under ownership. A stale tick cannot claim a
            # second page from a job another worker has already rescheduled.
            row = db.execute("""SELECT tries, config FROM incremental_clock
                                WHERE owner=? AND id=? AND generation=? AND due<=?""",
                             (owner, identifier, generation, time.time())).fetchone()
            if not row:
                return
            tries, config = row
            settings = json.loads(config)
            retries = settings.get("retries", DEFAULT_RETRIES)
            if tries > retries:
                db.execute("""UPDATE incremental_clock SET due=NULL, error=?
                              WHERE owner=? AND id=? AND generation=?""",
                           ("Recovery limit reached after an interruption. Review the source and resume automation.",
                            owner, identifier, generation))
                return
            deadline = time.time() + retry_delay(tries + 1)
            claim = db.execute("""UPDATE incremental_clock SET tries=tries+1, due=?, error=''
                                  WHERE owner=? AND id=? AND generation=? AND tries=? AND due<=?""",
                               (deadline, owner, identifier, generation, tries, time.time()))
            if claim.rowcount != 1:
                return

        try:
            auth = settings["auth"]
            conn_id = auth["conn_id"]
            with _acting(auth) as principal:
                if _scope(conn_id, principal) != owner:
                    raise PermissionError("Source or policy changed")
                with store() as db:
                    state = _load(db, owner, conn_id, identifier)
                batch = PipelineBatch(revision=state["revision"], size=settings["size"], ceiling=settings["ceiling"])
                _execute(conn_id, owner, state, batch, principal, generation=generation,
                         interval=settings.get("poll_seconds") or settings["minutes"] * 60,
                         authority=auth, claim=deadline, attempt=tries + 1, retries=retries)
        except (HTTPException, PermissionError, ValueError):
            with store() as db:
                db.execute("""UPDATE incremental_clock SET due=NULL, tries=0, error=?
                              WHERE owner=? AND id=? AND generation=? AND due=?""",
                           ("Source or access changed. Review permissions and the source before restarting.",
                            owner, identifier, generation, deadline))


def tick():
    if not is_postgres() and not (state_dir() / _STORE).exists():
        return
    # A clock must not create tables or run migrations on idle installations.
    with closing(_connect()) as db:
        exists = ("SELECT to_regclass('incremental_clock')" if is_postgres() else
                  "SELECT name FROM sqlite_master WHERE type='table' AND name='incremental_clock'")
        table = db.execute(exists).fetchone()
        if not table or not table[0]:
            return
        due = db.execute("""SELECT owner, id, generation FROM incremental_clock
                            WHERE due<=? ORDER BY due, owner, id LIMIT ?""", (time.time(), PER_TICK)).fetchall()
    for item in due:
        if not available():
            break
        try:
            _dispatch(*item)
        except Exception:
            # The reservation already persisted its retry delay. No hot retry
            # loop on a broken store, and no one bad job can starve the rest.
            logger.exception("Could not complete incremental dispatch")
