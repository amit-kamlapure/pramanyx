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
import os
import time
from contextlib import asynccontextmanager, closing, contextmanager

from fastapi import HTTPException
from pydantic import BaseModel

from pramanyx.db.backend import connect_state_store, connect_store, is_postgres
from pramanyx.db.paths import state_dir
from pramanyx.db.sqlite_util import default_for_path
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


def _connect(*, row_factory=False, dedicated=False):
    if dedicated and is_postgres():
        # Match connect_state_store's schema selection. Nested source and
        # permission lookups can evict a pooled transaction before commit.
        root = state_dir()
        default = default_for_path(root)
        path = default / _STORE if default is not None else None
        return connect_store(root / _STORE, path, row_factory=row_factory, dedicated=True)
    return connect_state_store(_STORE, row_factory=row_factory)


@contextmanager
def store():
    with closing(_connect(dedicated=True)) as db, db:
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
def _local_lock(key):
    # The pipeline clock follows state_dir(), even when workers have different
    # working directories or separate PRAMANYX_AUTOMATIONS_DB overrides.
    directory = state_dir() / ".pipeline-locks"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Keep the inode. Exit (including SIGKILL) releases the descriptor lock.
    with (directory / key).open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, PermissionError):
            yield False
        else:
            yield True


@contextmanager
def exclusive(owner, identifier):
    from pramanyx.automations.metric_lock import reserve

    key = hashlib.sha256(f"pipeline:{owner}:{identifier}".encode()).hexdigest()
    if is_postgres():
        # A pooled socket can be rolled back on reuse or evicted during a
        # source read. The advisory transaction must outlive both events.
        with closing(_connect(dedicated=True)) as db, db:
            lock = int(key[:15], 16)
            yield bool(db.execute("SELECT pg_try_advisory_xact_lock(?)", (lock,)).fetchone()[0])
    else:
        # Keep the old automation lock during rolling upgrades. It alone does
        # not protect a shared clock when the automation paths differ.
        org = current_org_id()
        with using_org(DEFAULT_ORG_ID), reserve(key) as acquired, using_org(org):
            if not acquired:
                yield False
                return
            with _local_lock(key) as locked:
                yield locked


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


class LastOutput(BaseModel):
    """The receipt for actual saved rows, independent of the active schedule."""

    revision: int
    cursor: str | None
    updated: str
    attempt: int = 1
    automatic: bool = False
    generation: int | None = None


def _last_output(db, owner, identifier):
    # Failed attempts have an empty output. An idle poll can advance checked
    # without a receipt. Neither changes the time of the last published rows.
    row = db.execute("""SELECT revision, receipt FROM incremental_attempts
                        WHERE owner=? AND id=? AND output <> '[]'
                        ORDER BY revision DESC LIMIT 1""", (owner, identifier)).fetchone()
    if not row:
        return None
    receipt = json.loads(row[1])
    if receipt.get("error") or not receipt.get("count"):
        return None
    # Never attribute an older receipt to a newer schedule after a restart.
    return LastOutput.model_validate({**receipt, "revision": row[0]}).model_dump()


def status(db, owner, identifier):
    row = db.execute("""SELECT generation, due, tries, config, checked, error
                        FROM incremental_clock WHERE owner=? AND id=?""", (owner, identifier)).fetchone()
    last_output = _last_output(db, owner, identifier)
    if not row:
        return dict(available=available(), enabled=False, generation=0, minutes=5, last_output=last_output)
    generation, due, tries, config, checked, error = row
    options = json.loads(config)
    return dict(available=available(), generation=generation, enabled=due is not None, due=due,
                tries=tries, minutes=options["minutes"], size=options["size"], ceiling=options["ceiling"],
                poll_seconds=options.get("poll_seconds"), retries=options.get("retries", DEFAULT_RETRIES),
                checked=checked, error=error, last_output=last_output)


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


def _dispatch(owner, identifier, generation, selected_due=None) -> bool:
    from pramanyx.pipeline.incremental import PipelineBatch, execute_batch, load_pipeline, pipeline_scope

    with exclusive(owner, identifier) as acquired:
        if not acquired:
            return False
        with store() as db:
            # Recheck eligibility under ownership. A stale tick cannot claim a
            # second page from a job another worker has already rescheduled.
            row = db.execute("""SELECT tries, config, due FROM incremental_clock
                                WHERE owner=? AND id=? AND generation=? AND due<=?""",
                             (owner, identifier, generation, time.time())).fetchone()
            if not row or (selected_due is not None and selected_due != row[2]):
                return False
            tries, config, due = row
            settings = json.loads(config)
            retries = settings.get("retries", DEFAULT_RETRIES)
            if tries > retries:
                db.execute("""UPDATE incremental_clock SET due=NULL, error=?
                              WHERE owner=? AND id=? AND generation=? AND tries=? AND due=?""",
                           ("Recovery limit reached after an interruption. Review the source and resume automation.",
                            owner, identifier, generation, tries, due))
                return True
            deadline = time.time() + retry_delay(tries + 1)
            claim = db.execute("""UPDATE incremental_clock SET tries=tries+1, due=?, error=''
                                  WHERE owner=? AND id=? AND generation=? AND tries=? AND due=?""",
                               (deadline, owner, identifier, generation, tries, due))
            if claim.rowcount != 1:
                return False

        try:
            auth = settings["auth"]
            conn_id = auth["conn_id"]
            with _acting(auth) as principal:
                if pipeline_scope(conn_id, principal) != owner:
                    raise PermissionError("Source or policy changed")
                with store() as db:
                    state = load_pipeline(db, owner, conn_id, identifier)
                    # Pause does not wait on exclusive(). Skip the read if the
                    # grant changed while restoring authority. execute_batch
                    # still fences the commit if it changes during the read.
                    if not db.execute("""SELECT 1 FROM incremental_clock WHERE owner=? AND id=?
                                         AND generation=? AND tries=? AND due=?""",
                                      (owner, identifier, generation, tries + 1, deadline)).fetchone():
                        return True
                batch = PipelineBatch(revision=state["revision"], size=settings["size"], ceiling=settings["ceiling"])
                execute_batch(conn_id, owner, state, batch, principal, generation=generation,
                         interval=settings.get("poll_seconds") or settings["minutes"] * 60,
                         authority=auth, claim=deadline, attempt=tries + 1, retries=retries)
        except (HTTPException, PermissionError, ValueError):
            with store() as db:
                db.execute("""UPDATE incremental_clock SET due=NULL, tries=0, error=?
                              WHERE owner=? AND id=? AND generation=? AND due=?""",
                           ("Source or access changed. Review permissions and the source before restarting.",
                            owner, identifier, generation, deadline))
        return True


def dispatch_due(available, dispatch, *, field=False):
    """Count work, not rows another worker already owns, against the tick budget.

    Seek by the full ordering key. OFFSET would skip jobs as previous claims
    disappear. Fix the cutoff once and release the reader before dispatching.
    """
    if not is_postgres() and not (state_dir() / _STORE).exists():
        return
    if field:
        table, keys = "fabric_refresh", "owner,object_id,token"
    else:
        table, keys = "incremental_clock", "owner,id"
    cutoff, remaining, after = time.time(), PER_TICK, ()
    while remaining:
        with closing(_connect()) as db, db:
            if not after:
                # A clock must not run migrations on an idle installation.
                exists = ("SELECT to_regclass(?)" if is_postgres() else
                          "SELECT name FROM sqlite_master WHERE type='table' AND name=?")
                found = db.execute(exists, (table,)).fetchone()
                if not found or not found[0]:
                    return
            seek = f" AND (due,{keys}) > ({','.join('?' for _ in after)})" if after else ""
            page = db.execute(f"""SELECT {keys},generation,due FROM {table}
                                WHERE due<=?{seek} ORDER BY due,{keys} LIMIT ?""",
                              (cutoff, *after, PER_TICK)).fetchall()
        for item in page:
            if not available():
                return
            try:
                if not dispatch(*item):
                    continue
            except Exception as exc:
                # Bound failed attempts as well, without blocking other jobs.
                logger.error("Could not complete scheduled dispatch for %s (%s)", table, type(exc).__name__)
            remaining -= 1
            if not remaining:
                return
        if len(page) < PER_TICK:
            return
        last = page[-1]
        after = (last[-1], *last[:-2])


def tick():
    dispatch_due(available, _dispatch)
