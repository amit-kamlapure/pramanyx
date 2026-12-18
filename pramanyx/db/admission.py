"""FIFO admission for interactive reads, shared by API replicas.

Store only short-lived opaque tickets. SQL, credentials and results stay in the
request executing the read. A lost worker releases its capacity by expiry, never
by blindly retrying a query. Local workers use a separate rollback journal so
they never share a live application's SQLite WAL index.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import sqlite3
import threading
import time
import uuid
from contextlib import closing, contextmanager, asynccontextmanager, ExitStack
from contextvars import copy_context
from dataclasses import dataclass
from pathlib import Path

import anyio
from fastapi import HTTPException, Request

from pramanyx.db.backend import connect_store, is_postgres
from pramanyx.db.lanes import LaneConfig
from pramanyx.db.sqlite_util import resolve_db_path
from pramanyx.db.store_pool import ensure_once
from pramanyx.org.context import current_org_id

_DEFAULT = Path(__file__).resolve().parents[2] / "data" / "admission.db"
_PATH = resolve_db_path("PRAMANYX_ADMISSION_DB", _DEFAULT)
_LEASE = 45
_WAIT = 30
_BOOT = uuid.uuid4().hex
log = logging.getLogger(__name__)
pool = None  # installed only inside a supervised API worker
_counter = threading.Lock()


def _activity(delta):
    # The asyncio loop and synchronous specialist pool both report demand.
    if pool:
        with _counter:
            pool[0][1] += delta


# Local completions wake waiters immediately. Other processes can only signal
# through the database, so always recheck after a bounded interval as well.
_waiters = {}


def _ensure(db):
    with db:
        if is_postgres():
            db.execute("SELECT pg_advisory_xact_lock(807912430)")
        db.execute(
            "CREATE TABLE IF NOT EXISTS read_lanes (lane TEXT PRIMARY KEY, issued BIGINT NOT NULL)"
        )
        db.execute("CREATE TABLE IF NOT EXISTS cloud_policy (org TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        db.execute("""CREATE TABLE IF NOT EXISTS cloud_daily (
            org TEXT NOT NULL, day_key TEXT NOT NULL, reads BIGINT NOT NULL, assignments BIGINT NOT NULL,
            micros BIGINT NOT NULL, PRIMARY KEY(org, day_key))""")
        db.execute("""CREATE TABLE IF NOT EXISTS read_slots (
            ticket TEXT PRIMARY KEY, lane TEXT NOT NULL, ordinal BIGINT NOT NULL,
            started INTEGER NOT NULL, expires BIGINT NOT NULL)""")
        db.execute(
            "CREATE INDEX IF NOT EXISTS read_slots_lane ON read_slots(lane, ordinal)"
        )


@contextmanager
def policy_store():
    pg = is_postgres()
    if pg:
        db = connect_store(_PATH, _DEFAULT)
    else:
        _PATH.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(str(_PATH), timeout=3)
    with closing(db):
        ensure_once(db, _ensure)
        yield db


@contextmanager
def _locked(lane):
    pg = is_postgres()
    with policy_store() as db:
        with db:
            if pg:
                # Transaction lock per workspace. Avoid a new row version on every poll.
                guard = int.from_bytes(bytes.fromhex(lane[:16]), "big", signed=True)
                now = int(
                    db.execute(
                        "SELECT pg_advisory_xact_lock(?), EXTRACT(EPOCH FROM clock_timestamp())",
                        (guard,),
                    ).fetchone()[1]
                )
            else:
                db.execute("BEGIN IMMEDIATE")
                now = int(time.time())
            db.execute(
                "DELETE FROM read_slots WHERE lane = ? AND expires <= ?", (lane, now)
            )
            yield db, now


def _scope(connection):
    from pramanyx.workspace.context import current_workspace_id
    from pramanyx.workspace.store import list_workspaces

    workspaces = list_workspaces()
    active = current_workspace_id()
    owner = next((w for w in workspaces if w.id == active), None)
    if active and not owner:
        raise HTTPException(404, "Workspace unavailable.")
    if not owner:
        owner = next(
            (
                w
                for w in workspaces
                if not w.is_default and connection in w.connection_ids
            ),
            None,
        )
    owner = owner or next((w for w in workspaces if w.is_default), None)
    config = LaneConfig.default()
    if owner:
        config = config.merged_with((owner.settings_override or {}).get("compute"))
    scope = current_org_id() + "\0" + (owner.id if owner else "__global__")
    return hashlib.sha256(scope.encode()).hexdigest(), config.max_concurrency


@dataclass
class Ticket:
    lane: str
    limit: int
    key: str
    queued: bool = False
    simultaneous: int = 0
    wait_ms: int = 0

    def acquire(self, first):
        with _locked(self.lane) as (db, now):
            if first:
                db.execute(
                    "INSERT INTO read_lanes(lane, issued) VALUES (?, 1) "
                    "ON CONFLICT(lane) DO UPDATE SET issued = read_lanes.issued + 1",
                    (self.lane,),
                )
                db.execute(
                    """INSERT INTO read_slots(ticket, lane, ordinal, started, expires)
                    SELECT ?, lane, issued, 0, ? FROM read_lanes WHERE lane = ?""",
                    (self.key, now + _LEASE, self.lane),
                )
            rows = db.execute(
                "SELECT ticket, started FROM read_slots WHERE lane = ? ORDER BY ordinal",
                (self.lane,),
            ).fetchall()
            waiting = [row[0] for row in rows if not row[1]]
            if self.key not in waiting:
                raise HTTPException(
                    503, "This query lost its queue position. Retry the read."
                )
            running = len(rows) - len(waiting)
            if running + waiting.index(self.key) >= self.limit:
                if first and len(waiting) > max(32, self.limit * 8):
                    raise HTTPException(
                        429,
                        "Workspace query queue is full.",
                        headers={"Retry-After": "5"},
                    )
                self.queued = True
                return False
            self.simultaneous = running + 1
            db.execute(
                "UPDATE read_slots SET started = 1, expires = ? WHERE ticket = ?",
                (now + _LEASE, self.key),
            )
            return True

    def renew(self):
        with _locked(self.lane) as (db, now):
            changed = db.execute(
                "UPDATE read_slots SET expires = ? WHERE ticket = ? AND started = 1",
                (now + _LEASE, self.key),
            )
            return changed.rowcount == 1

    def release(self):
        with _locked(self.lane) as (db, _):
            db.execute("DELETE FROM read_slots WHERE ticket = ?", (self.key,))

    def stats(self):
        scale = {"online": max(1, pool[1].value), "ceiling": pool[2]} if pool else {}
        return {
            **scale,
            "worker": worker_id(),
            "queued": self.queued,
            "wait_ms": self.wait_ms,
            "active": self.simultaneous,
            "limit": self.limit,
        }


async def _keep(ticket, stop):
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), _LEASE / 3)
        except asyncio.TimeoutError:
            if not await asyncio.to_thread(ticket.renew):
                raise HTTPException(
                    503, "The query reservation expired. Retry the read."
                )


async def reserve(request: Request):
    """FastAPI dependency. Queue before taking a thread, connection or query budget."""
    try:
        body = (
            await request.json() if request.method == "POST" else request.query_params
        )
    except ValueError as exc:
        raise HTTPException(422, "Expected a connection.") from exc
    if not hasattr(body, "get"):
        raise HTTPException(422, "Expected a connection.")
    connection = (
        body.get("connection_id")
        if request.url.path.endswith(("/metrics/query", "/metrics/capacity"))
        else body.get("conn_id")
    )
    if not isinstance(connection, str) or not connection:
        raise HTTPException(422, "Select a connection.")
    start = time.monotonic()
    lane, limit = await asyncio.to_thread(_scope, connection)
    async with _user_quota(request, lane, limit, start):
        async with _admit(request, lane, limit, start) as ticket:
            from pramanyx.cloud.releases import charge
            await asyncio.to_thread(charge)
            request.state.admission = ticket
            _activity(1)
            try:
                yield
            finally:
                _activity(-1)


def _personal(lane, limit):
    from pramanyx.org.context import current_user_id
    from pramanyx.security.authz import require_identity_enabled

    if not require_identity_enabled():
        return None
    user = current_user_id()
    if not user:
        raise HTTPException(403, "A verified user is required.")
    return hashlib.sha256(f"{lane}:{user}".encode()).hexdigest(), max(
        1, (limit + 1) // 2
    )


@asynccontextmanager
async def _user_quota(request, lane, limit, start):
    quota = _personal(lane, limit)
    if not quota:
        yield
        return
    async with _admit(request, *quota, start):
        yield


@asynccontextmanager
async def _admit(request, lane, limit, start):
    ticket = Ticket(lane, limit, uuid.uuid4().hex)
    try:
        first = True
        local_key = (asyncio.get_running_loop(), lane)
        while not await asyncio.to_thread(ticket.acquire, first):
            first = False
            if await request.is_disconnected():
                raise HTTPException(499, "Query cancelled while queued.")
            if time.monotonic() - start > _WAIT:
                raise HTTPException(
                    429, "Workspace busy. No query ran.", headers={"Retry-After": "3"}
                )
            wake = asyncio.Event()
            waiting = _waiters.setdefault(local_key, set())
            waiting.add(wake)
            try:
                await asyncio.wait_for(wake.wait(), 0.06)
            except asyncio.TimeoutError:
                pass
            finally:
                waiting.discard(wake)
                if not waiting:
                    _waiters.pop(local_key, None)
        if await request.is_disconnected():
            raise HTTPException(499, "Query cancelled before execution.")
        ticket.wait_ms = round(1000 * (time.monotonic() - start))
        stop = asyncio.Event()
        keep = asyncio.create_task(_keep(ticket, stop))
        try:
            yield ticket
        finally:
            with anyio.CancelScope(shield=True):
                stop.set()
                await keep
    finally:
        if ticket:
            with anyio.CancelScope(shield=True):
                try:
                    await asyncio.to_thread(ticket.release)
                    for waiter in _waiters.get(local_key, ()):
                        waiter.set()
                except Exception:
                    log.exception("Unable to release query slot. It will expire.")


def worker_id():
    return hashlib.sha256(f"{_BOOT}/{os.getpid()}".encode()).hexdigest()[:10]


def _team_lanes(connection):
    from pramanyx.org.context import current_user_id
    from pramanyx.security.authz import require_identity_enabled

    lane, limit = _scope(connection)
    # Background inference and interactive reads use separate queues. A slow
    # planner must not hold the last SQL slot while waiting for a measurement.
    workspace = hashlib.sha256(f"team:{lane}".encode()).hexdigest()
    user = current_user_id() if require_identity_enabled() else "local"
    if not user:
        raise HTTPException(403, "A verified user is required.")
    actor = hashlib.sha256(f"{workspace}:{user}".encode()).hexdigest()
    return (actor, max(1, (limit + 1) // 2) if require_identity_enabled() else limit), (
        workspace,
        limit,
    )


def team_capacity(connection):
    (actor, quota), (lane, limit) = _team_lanes(connection)
    with _locked(lane) as (db, _):
        rows = db.execute(
            "SELECT started FROM read_slots WHERE lane=?", (lane,)
        ).fetchall()
    with _locked(actor) as (db, _):
        mine = db.execute(
            "SELECT started FROM read_slots WHERE lane=?", (actor,)
        ).fetchall()
    return dict(
        limit=limit,
        user_limit=quota,
        active=sum(r[0] for r in rows),
        waiting=sum(not r[0] for r in rows) + sum(not r[0] for r in mine),
        shared=is_postgres(),
        workers=pool[1].value if pool else None,
        ceiling=pool[2] if pool else None,
    )


@contextmanager
def _blocking_slot(lane, limit):
    """FIFO admission for synchronous workers with a renewable, crash-expiring lease."""
    from threading import Event, Thread

    start = time.monotonic()
    ticket = Ticket(lane, limit, uuid.uuid4().hex)
    done, lost = Event(), Event()

    def heartbeat():
        while not done.wait(_LEASE / 3):
            try:
                if ticket.renew():
                    continue
            except Exception:
                log.exception("Could not renew the worker lease")
            lost.set()
            return

    thread = None
    try:
        first = True
        while not ticket.acquire(first):
            first = False
            if time.monotonic() - start > _WAIT:
                raise HTTPException(429, "Workspace queue full. Try again shortly.")
            time.sleep(0.1)
        ticket.wait_ms = round(1000 * (time.monotonic() - start))
        thread = Thread(target=copy_context().run, args=(heartbeat,), daemon=True)
        thread.start()
        yield ticket
        if lost.is_set() or not ticket.renew():
            raise HTTPException(503, "Worker lease expired. Result withheld.")
    finally:
        done.set()
        if thread and thread.ident:
            thread.join()
        ticket.release()


@contextmanager
def assignment(connection, *, check_before_publish=False):
    """Apply the identity quota before queuing on the shared workspace."""
    user, workspace = _team_lanes(connection)
    with _blocking_slot(*user) as personal, _blocking_slot(*workspace) as ticket:
        from pramanyx.cloud.releases import charge
        charge(assignment=True)
        _activity(1)
        try:

            def check():
                if not personal.renew() or not ticket.renew():
                    raise HTTPException(503, "Worker lease expired. Result withheld.")

            stats = {
                **ticket.stats(),
                "wait_ms": personal.wait_ms + ticket.wait_ms,
                "user_limit": user[1],
            }
            yield (stats, check) if check_before_publish else stats
        finally:
            _activity(-1)


def governed_read(fn):
    """Join the same admission lane used by interactive SQL and metric queries."""
    from functools import wraps

    @wraps(fn)
    def measure(connection, *args, **kwargs):
        lane, limit = _scope(connection)
        with ExitStack() as stack:
            quota = _personal(lane, limit)
            if quota:
                stack.enter_context(_blocking_slot(*quota))
            ticket = stack.enter_context(_blocking_slot(lane, limit))
            from pramanyx.cloud.releases import charge
            charge()
            _activity(1)
            try:
                evidence = fn(connection, *args, **kwargs)
                return {**evidence, "compute": ticket.stats()}
            finally:
                _activity(-1)

    return measure
