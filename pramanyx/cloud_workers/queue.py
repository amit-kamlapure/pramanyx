"""Short, serialized queue transactions. Never hold one while reading a source.

SQLite serializes writers on one host. PostgreSQL replicas share a transaction
lock and database clock. A worker can publish exactly one result under its
unexpired (job, attempt, worker) fence. Every attempt consumes budget on claim,
including attempts that crash before a driver reports a result.
"""
from __future__ import annotations

import hashlib
import json
import time
from contextlib import closing, contextmanager

from fastapi import HTTPException

from pramanyx.db.backend import connect_state_store, is_postgres
from pramanyx.db.store_pool import ensure_once

LEASE = 15
BEAT = 4
MAINTENANCE = 90
HOURLY = 120
MAX_PENDING = 12
QUEUE_TTL = 900
SAMPLE_INTERVAL = 5
_FILE = "cloud_workers.db"
_LOCK = 1747820961


def content_hash(*values):
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def _ensure(db):
    with db:
        if is_postgres():
            db.execute("SELECT pg_advisory_xact_lock(?)", (_LOCK,))
        db.execute("""CREATE TABLE IF NOT EXISTS worker_jobs (
            id TEXT PRIMARY KEY, owner TEXT NOT NULL, tenant TEXT NOT NULL,
            created BIGINT NOT NULL, due BIGINT, payload TEXT NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS worker_due ON worker_jobs(due)")
        db.execute("CREATE INDEX IF NOT EXISTS worker_history ON worker_jobs(owner,created)")
        db.execute("CREATE INDEX IF NOT EXISTS worker_pending ON worker_jobs(tenant,due)")
        db.execute("""CREATE TABLE IF NOT EXISTS worker_reservations (
            tenant TEXT NOT NULL, charged BIGINT NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS worker_cost ON worker_reservations(tenant,charged)")
        db.execute("""CREATE TABLE IF NOT EXISTS worker_presence (
            worker TEXT PRIMARY KEY, seen BIGINT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS worker_drains (
            worker TEXT NOT NULL, started BIGINT NOT NULL, until_at BIGINT NOT NULL,
            actor TEXT NOT NULL, org TEXT NOT NULL, PRIMARY KEY(worker,started))""")
        db.execute("CREATE INDEX IF NOT EXISTS worker_drains_until ON worker_drains(until_at)")


@contextmanager
def _transaction():
    with closing(connect_state_store(_FILE)) as db:
        ensure_once(db, _ensure)
        with db:
            if is_postgres():
                db.execute("SELECT pg_advisory_xact_lock(?)", (_LOCK,))
                now = int(db.execute("SELECT EXTRACT(EPOCH FROM clock_timestamp())").fetchone()[0])
            else:
                db.execute("BEGIN IMMEDIATE")
                now = int(time.time())
            yield db, now


def _find(db, identifier):
    row = db.execute("SELECT payload FROM worker_jobs WHERE id=?", (identifier,)).fetchone()
    return json.loads(row[0]) if row else None


def _save(db, job):
    db.execute("UPDATE worker_jobs SET due=?,payload=? WHERE id=?",
               (job["due"], json.dumps(job), job["id"]))


def _event(job, now, status, message, *, actor=None):
    job["status"] = status
    job["events"].append(dict(at=now, status=status, message=message, attempt=job["attempt"],
                              worker=job["worker"], actor=actor))


def _used(db, tenant, now):
    return db.execute("SELECT COUNT(*) FROM worker_reservations WHERE tenant=? AND charged>?",
                      (tenant, now - 3600)).fetchone()[0]


def _binding(auth, spec):
    # A grant can only deliver an approved calculation to its submitter's own board.
    return dict(action="cloud_metric", recipient=auth["person"], evidence=spec["plan"])


def submit(owner, auth, spec, *, unit_micros=0):
    identifier = content_hash(owner, spec["request_id"])
    tenant = content_hash(auth["org"])
    with _transaction() as (db, now):
        prior = _find(db, identifier)
        if prior:
            if prior["spec"] != spec:
                raise HTTPException(409, "This request ID already belongs to a different job.")
            return identifier
        pending = db.execute("SELECT COUNT(*) FROM worker_jobs WHERE tenant=? AND due IS NOT NULL",
                             (tenant,)).fetchone()[0]
        if pending >= MAX_PENDING or _used(db, tenant, now) + spec["samples"] > HOURLY:
            raise HTTPException(429, "The organisation's queue or hourly read budget is full. Try again later.")
        reads = spec.get("read_limit", spec["samples"] * (1 + spec["retries"]))
        grant = dict(**_binding(auth, spec), read_limit=reads, reads=0, spent_micros=0,
                     limit_micros=spec.get("limit_micros", reads * unit_micros if unit_micros else None),
                     revoked=False)
        job = dict(grant=grant, id=identifier, owner=owner, tenant=tenant, created=now, auth=auth, spec=spec,
                   due=now, attempt=0, worker=None, heartbeat=None, deadline=None, events=[], samples=[], charged=0)
        _event(job, now, "Queued", "Approved metric read requested.", actor=auth["person"])
        db.execute("INSERT INTO worker_jobs (id,owner,tenant,created,due,payload) VALUES (?,?,?,?,?,?)",
                   (identifier, owner, tenant, now, now, json.dumps(job)))
    return identifier


def cancel(owner, identifier):
    with _transaction() as (db, now):
        job = _find(db, identifier)
        if not job or job["owner"] != owner:
            raise HTTPException(404, "Job unavailable.")
        if job["status"] == "Cancelled":
            return
        if job["due"] is None:
            raise HTTPException(409, "This job has already finished.")
        _event(job, now, "Cancelled", "Cancelled by the submitter. No further samples can be saved.",
               actor=job["auth"]["person"])
        job["due"] = None
        _save(db, job)


def control(owner, auth, identifier, command, revision):
    """Only an explicit owner command can return a held session to the queue."""
    with _transaction() as (db, now):
        job = _find(db, identifier)
        if not job or job["owner"] != owner:
            raise HTTPException(404, "Job unavailable.")
        if job["due"] is None or revision != len(job["events"]):
            raise HTTPException(409, "Session changed or finished. Refresh before retrying.")
        if not job.get("grant") and command != "stop":
            raise HTTPException(409, "This earlier job has no grant. Stop it and submit a new request.")
        status = job["status"]
        held = status in ("Paused", "Manual")
        expires = job["created"] + QUEUE_TTL
        if command in ("stop", "revoke"):
            job["due"] = None
            if command == "revoke":
                job["grant"]["revoked"] = True
                status, message = "Revoked", "Grant revoked. No more reads or results allowed."
            else:
                status, message = "Stopped", "Session stopped permanently."
        elif command in ("pause", "takeover"):
            # Held jobs stay in the pending budget and are only due for expiry.
            if held and (command == "pause" or status == "Manual"):
                raise HTTPException(409, "Session already held.")
            job["due"] = expires
            if command == "pause":
                status, message = "Paused", "Paused at the last saved sample. Earlier workers cannot publish."
            else:
                status, message = "Manual", "Taken over. Each further step needs your request."
        elif ((command == "resume" and held) or (command == "step" and status == "Manual")
              or (command == "handoff" and job["worker"] and (held or status == "Running"))):
            if job["auth"] != auth or now >= expires or job["grant"]["revoked"]:
                raise HTTPException(409, "Session expired or access changed. Submit a new request.")
            job.update(due=now, single=command == "step",
                       exclude=job["worker"] if command == "handoff" else None)
            status = "Queued"
            message = {"step": "Requested one sample.", "resume": "Resumed from checkpoint.",
                       "handoff": "Previous worker fenced. Waiting for a different worker."}[command]
        else:
            raise HTTPException(409, "Command unavailable in this state.")
        _event(job, now, status, message, actor=auth["person"])
        _save(db, job)


def _presence(db, worker, now):
    db.execute("""INSERT INTO worker_presence (worker,seen) VALUES (?,?)
                  ON CONFLICT(worker) DO UPDATE SET seen=excluded.seen""", (worker, now))


def depart(worker):
    with _transaction() as (db, _):
        db.execute("DELETE FROM worker_presence WHERE worker=?", (worker,))


def _drained_until(db, worker, now):
    row = db.execute("SELECT until_at FROM worker_drains WHERE worker=? AND until_at>?",
                     (worker, now)).fetchone()
    return row[0] if row else None


def _active(db, now):
    # Only outstanding leases can be fenced. No completed or expired jobs
    # are scanned, and no other operator's job details leave this transaction.
    rows = db.execute("SELECT payload FROM worker_jobs WHERE due>? AND due<=?",
                      (now, now + LEASE)).fetchall()
    for row in rows:
        job = json.loads(row[0])
        if job["status"] == "Running":
            yield job


def drain(worker, auth):
    """Fence the current attempt and prevent new claims in the same transaction.

    Keep due unchanged. A surviving consumer owns recovery after expiry.
    Repeating the request during maintenance never extends the interval.
    """
    with _transaction() as (db, now):
        until = _drained_until(db, worker, now)
        if until:
            return until
        if not db.execute("SELECT 1 FROM worker_presence WHERE worker=? AND seen>?",
                          (worker, now - LEASE)).fetchone():
            raise HTTPException(409, "Worker is no longer online. Refresh the worker list.")
        until = now + MAINTENANCE
        db.execute("INSERT INTO worker_drains (worker,started,until_at,actor,org) VALUES (?,?,?,?,?)",
                   (worker, now, until, auth["person"], auth["org"]))
        for job in _active(db, now):
            if job["worker"] == worker:
                _event(job, now, "Draining", "Worker placed in maintenance. Waiting for lease expiry.")
                _save(db, job)
        return until


def _fail(job, now, message, retry):
    retries = job.get("retried", 0)
    delay = 2 ** (retries + 1)
    if retry and not job.get("single") and retries < job["spec"]["retries"] and now + delay < job["created"] + QUEUE_TTL:
        job["retried"] = retries + 1
        job["due"] = now + delay
        _event(job, now, "Retrying", f"{message} Retry in {delay} seconds.")
    else:
        job["due"] = None
        _event(job, now, "Failed", message + (" Recovery limit reached." if retry else ""))


def claim(worker, announce=True, *, local_owner=None):
    with _transaction() as (db, now):
        if _drained_until(db, worker, now):
            return None
        if announce:
            _presence(db, worker, now)
            db.execute("DELETE FROM worker_presence WHERE seen<?", (now - 3600,))
            db.execute("DELETE FROM worker_reservations WHERE charged<=?", (now - 3600,))
        if local_owner is None:
            rows = db.execute("""SELECT payload FROM worker_jobs WHERE due<=?
                                 ORDER BY due, created, id LIMIT 16""", (now,)).fetchall()
        else:
            # The development pair must leave jobs from prior signed-in
            # installations and other organisations untouched.
            org, person = local_owner
            rows = db.execute("""SELECT payload FROM worker_jobs WHERE tenant=? AND due<=?
                                 ORDER BY due, created, id""", (content_hash(org), now)).fetchall()
        for row in rows:
            job = json.loads(row[0])
            if local_owner is not None:
                auth = job["auth"]
                if (auth["org"], auth["person"], auth["verified_by"]) != (org, person, "sign-in off"):
                    continue
            remaining = 1 if job.get("single") else job["spec"]["samples"] - len(job["samples"])
            if not job.get("grant") or job["grant"]["revoked"]:
                _fail(job, now, "No valid delegation. Submit a new request.", False)
            elif job["status"] == "Draining":
                _fail(job, now, "Drained worker's lease expired.", True)
            elif job["status"] == "Running":
                reason = "Attempt timed out." if now >= job["deadline"] else "Worker lease expired."
                _fail(job, now, reason, True)
            elif now >= job["created"] + QUEUE_TTL:
                _fail(job, now, "Queue deadline passed.", False)
            elif job.get("exclude") == worker:
                continue
            elif _used(db, job["tenant"], now) + remaining > HOURLY:
                _fail(job, now, "Hourly read budget exhausted.", False)
            else:
                # Reserve the entire remaining series before dispatch. Never
                # refund an uncertain read after a crash or cancellation.
                db.executemany("INSERT INTO worker_reservations (tenant,charged) VALUES (?,?)",
                               [(job["tenant"], now)] * remaining)
                job["charged"] += remaining
                deadline = now + job["spec"]["seconds"]
                job.update(worker=worker, exclude=None, dispatch=None, attempt=job["attempt"] + 1, heartbeat=now,
                           deadline=deadline, due=min(deadline, now + LEASE))
                if not announce:
                    _presence(db, worker, now)
                _event(job, now, "Running", "Worker claimed the read.")
                _save(db, job)
                return job
            _save(db, job)
    return None


def _owned(db, now, claim):
    job = _find(db, claim["id"])
    if (job and job["status"] == "Running" and job["attempt"] == claim["attempt"]
            and job["worker"] == claim["worker"] and job["due"] > now and job["deadline"] > now
            and job["auth"] == claim["auth"] and job["spec"] == claim["spec"]
            and job.get("grant") and claim.get("grant") and not job["grant"]["revoked"]
            and all(job["grant"].get(key) == claim["grant"].get(key) == value
                    for key, value in _binding(claim["auth"], claim["spec"]).items())
            and not _drained_until(db, job["worker"], now)):
        return job
    return None


def reserve_read(claim, index, unit_micros):
    """Called under the production rate lock after admission. Never refund an uncertain dispatch."""
    with _transaction() as (db, now):
        job = _owned(db, now, claim)
        if not job or len(job["samples"]) != index or job.get("dispatch") is not None:
            return False
        grant = job["grant"]
        cap = grant["limit_micros"]
        if grant["reads"] >= grant["read_limit"]:
            reason = "Delegated read limit reached."
        elif cap is not None and not unit_micros:
            reason = "No price available to enforce the spending limit."
        elif cap is not None and grant["spent_micros"] + unit_micros > cap:
            reason = "Delegated spending limit reached."
        elif cap is None and unit_micros:
            reason = "Read pricing changed. Approve a spending limit."
        else:
            grant["reads"] += 1
            grant["spent_micros"] += unit_micros
            job["dispatch"] = index
            _event(job, now, "Running", f"Grant checked for sample {index + 1}.")
            _save(db, job)
            return True
        job["due"] = None
        _event(job, now, "Blocked", reason)
        _save(db, job)
        return False


def may_read(claim):
    """Check the fence without extending it, including after waiting for admission."""
    with _transaction() as (db, now):
        return _owned(db, now, claim) is not None


def renew(claim):
    with _transaction() as (db, now):
        job = _owned(db, now, claim)
        if not job:
            return False
        _presence(db, job["worker"], now)
        job.update(heartbeat=now, due=min(now + LEASE, job["deadline"]))
        _save(db, job)
        return True


def checkpoint(claim, index, value):
    """The last checkpoint and terminal state publish in one transaction."""
    with _transaction() as (db, now):
        job = _owned(db, now, claim)
        if not job or len(job["samples"]) != index or job.get("dispatch") != index:
            return False
        job["dispatch"] = None
        job["samples"].append(dict(at=now, value=value, attempt=job["attempt"]))
        if len(job["samples"]) == job["spec"]["samples"]:
            job["due"] = None
            _event(job, now, "Succeeded", "All samples verified against the approved plan.")
        elif job.get("single"):
            job["due"] = job["created"] + QUEUE_TTL
            _event(job, now, "Manual", f"Sample {index + 1} saved. Waiting for your next step.")
        else:
            _event(job, now, "Running", f"Sample {index + 1} saved.")
        _save(db, job)
        return True


def fail(claim, error, retry=False):
    with _transaction() as (db, now):
        job = _owned(db, now, claim)
        if job:
            _fail(job, now, error, retry)
            _save(db, job)


def _recent(db, owner):
    rows = db.execute("""SELECT payload FROM worker_jobs WHERE owner=?
                         ORDER BY (due IS NULL), created DESC, id LIMIT 30""", (owner,)).fetchall()
    return [json.loads(row[0]) for row in rows]


def attention(owners):
    """Only unresolved failures still reachable on the owner's board. Never expose samples."""
    if not owners:
        return []
    waiting = []
    with closing(connect_state_store(_FILE)) as db:
        ensure_once(db, _ensure)
        # The Inbox badge is read on every page. Skip empty boards in batches
        # rather than making one round trip per catalog connection.
        keys = list(owners)
        populated = []
        for start in range(0, len(keys), 400):
            batch = keys[start:start + 400]
            slots = ",".join("?" for _ in batch)
            populated.extend(r[0] for r in db.execute(
                f"SELECT DISTINCT owner FROM worker_jobs WHERE owner IN ({slots}) AND due IS NULL", batch
            ).fetchall())
        for owner in populated:
            connection = owners[owner]
            jobs = _recent(db, owner)
            # The retry button uses the parent's prefix as the idempotency key.
            requests = {job["spec"]["request_id"] for job in jobs}
            for job in jobs:
                if job["status"] in ("Failed", "Blocked") and job["id"][:32] not in requests:
                    waiting.append((connection, job["id"], job["status"], job["events"][-1]["at"]))
    return waiting


def dashboard(owner, auth, *, admin=False):
    with _transaction() as (db, now):
        jobs = _recent(db, owner)
        drains = dict(db.execute("SELECT worker,until_at FROM worker_drains WHERE until_at>?", (now,)).fetchall())
        presence = db.execute("""SELECT worker,seen FROM worker_presence WHERE seen>? ORDER BY worker""",
                              (now - MAINTENANCE - LEASE,)).fetchall()
        online = sum(seen > now - LEASE and worker not in drains for worker, seen in presence)
        workers = []
        if admin:
            active = {job["worker"] for job in _active(db, now)}
            workers = [dict(id=worker, seen=seen, until=drains.get(worker), running=worker in active)
                       for worker, seen in presence if worker in drains or seen > now - LEASE]
        return dict(now=now, online=online, shared=is_postgres(), lease=LEASE, heartbeat=BEAT,
                    workers=workers, can_drain=admin, maintenance_seconds=MAINTENANCE,
                    used=_used(db, content_hash(auth["org"]), now), hourly=HOURLY,
                    jobs=jobs)
