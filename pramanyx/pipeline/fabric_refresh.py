"""One revocable grant per connected field, on the shared automation clock."""

from __future__ import annotations

import json
import logging
import time
from contextlib import asynccontextmanager, closing
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from pramanyx.db.backend import is_postgres
from pramanyx.db.errors import CONNECTION, TIMEOUT, classify_error
from pramanyx.db.paths import state_dir
from pramanyx.pipeline import fabric, fabric_mirrors, runner
from pramanyx.pipeline.incremental import TemporaryRead, source_digest
from pramanyx.secretvault import decrypt_secret, encrypt_secret, is_encrypted
from pramanyx.util.time import now_iso_z

_JOB = "fabric_background_refresh"
INTERVAL = 30
_STALE = "Refresh settings changed. Reload before continuing."
_KEY = "owner=? AND object_id=? AND token=?"
_CLAIM = _KEY + " AND generation=? AND tries=? AND due=?"
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app):
    scheduler = runner._scheduler()
    if not scheduler.running:
        yield
        return
    scheduler.add_job(tick, "interval", seconds=2, id=_JOB, coalesce=True,
                      max_instances=1, replace_existing=True, misfire_grace_time=2)
    try:
        yield
    finally:
        if scheduler.running and scheduler.get_job(_JOB):
            scheduler.remove_job(_JOB)


def available():
    scheduler = runner._scheduler()
    return bool(scheduler.running and scheduler.get_job(_JOB))


def status(owner, object_id):
    with fabric.journal() as db:
        rows = db.execute("""SELECT token,due,tries,checked,succeeded,repeats,error
                             FROM fabric_refresh WHERE owner=? AND object_id=?""",
                          (owner, object_id)).fetchall()
    return {
        token: dict(enabled=due is not None, due=due, attempts=tries, checked=checked,
                    succeeded=succeeded, repeats=repeats, error=error)
        for token, due, tries, checked, succeeded, repeats, error in rows
    }


def configure(owner, object_id, events, token, actor, *, enable, principal, mirror_minutes):
    state = fabric.project(events)
    fact = next((f for f in state["facts"] if f["token"] == token), None)
    if not fact or not fact["source"]["conn_id"]:
        raise HTTPException(422, "Choose an accepted connected field.")
    key = (owner, object_id, token)
    if enable:
        if any(e["token"] == token for e in state["held"]):
            raise HTTPException(409, "Confirm the mapping before starting background refresh.")
        if not available():
            raise HTTPException(503, "The background scheduler is offline.")
        if fact["source"].get("provider"):
            if mirror_minutes not in (5, 15, 60):
                raise HTTPException(422, "Choose how often to sync this shared provider collection.")
            fabric_mirrors.authorize(principal, fact["source"]["conn_id"])
        elif mirror_minutes is not None:
            raise HTTPException(422, "This field is not a provider mirror.")
        try:
            auth = runner.authority(fact["source"]["conn_id"])
        except PermissionError:
            raise HTTPException(403, "Unable to verify background access.") from None
        if actor != auth["person"]:
            raise HTTPException(403, "Unable to verify the review owner.")
        generation = len(events) + 1
        config = encrypt_secret(json.dumps(dict(auth=auth, grant=[*key, generation], mirror_minutes=mirror_minutes,
                                                 mapping=source_digest(fact["source"]))))
    with fabric.journal() as db:
        if enable:
            changed = db.execute("""INSERT INTO fabric_refresh
                (owner,object_id,token,generation,config,due) VALUES (?,?,?,?,?,?)
                ON CONFLICT(owner,object_id,token) DO UPDATE SET
                generation=excluded.generation, config=excluded.config, due=excluded.due,
                tries=0, checked=NULL, succeeded=NULL, repeats=0, error=''
                WHERE fabric_refresh.due IS NULL""", (*key, generation, config, time.time()))
        else:
            changed = db.execute(f"""UPDATE fabric_refresh SET due=NULL, config='', tries=0, error=''
                                    WHERE {_KEY} AND due IS NOT NULL""", key)
        if changed.rowcount != 1:
            raise HTTPException(409, _STALE)
        receipt = dict(kind="Refresh started" if enable else "Refresh stopped",
                       field=fact["field"], watch=token, record=fact["source"]["record"],
                       mirror_minutes=mirror_minutes if enable else None)
        return fabric.insert(db, owner, object_id, events, receipt, actor)


def _claim(key):
    # Reserve a retry before touching the source. A dead process releases exclusive()
    # and leaves this due time and attempt count for the next worker.
    with fabric.journal() as db:
        row = db.execute(f"SELECT tries,config FROM fabric_refresh WHERE {_KEY} AND generation=? AND due<=?",
                         (*key, time.time())).fetchone()
        if not row:
            return None
        tries, config = row
        if tries > runner.DEFAULT_RETRIES:
            db.execute(f"""UPDATE fabric_refresh SET due=NULL, config='', error=?
                           WHERE {_KEY} AND generation=? AND due<=?""",
                       ("Interrupted too often. Check the source and restart.", *key, time.time()))
            return None
        attempt = tries + 1
        deadline = time.time() + runner.retry_delay(attempt)
        updated = db.execute(f"""UPDATE fabric_refresh SET tries=?, due=?
                                 WHERE {_KEY} AND generation=? AND tries=? AND due<=?""",
                             (attempt, deadline, *key, tries, time.time()))
        return ((*key, attempt, deadline), config) if updated.rowcount == 1 else None


def active(claim):
    with fabric.journal() as db:
        return bool(db.execute(f"SELECT 1 FROM fabric_refresh WHERE {_CLAIM}", claim).fetchone())


def _publish(claim, actor, events, event, interval):
    owner, object_id, token = claim[:3]
    repeated = event["kind"] == "Repeated"
    now = now_iso_z()
    success = None if event["kind"] == "Held" else event.get("verified", now)
    # Count unchanged polls without adding 2,880 receipts per day per field.
    # Keep periodic verification receipts for historical freshness and expiry.
    if repeated:
        prior = next(e for e in reversed(events) if e.get("token") == token)
        verified = datetime.fromisoformat(prior.get("verified", prior["received"]).replace("Z", "+00:00"))
        if verified + timedelta(hours=12) > datetime.now(timezone.utc):
            event = None
    with fabric.journal() as db:
        updated = db.execute(f"""UPDATE fabric_refresh SET due=?, tries=0, checked=?,
                                 succeeded=COALESCE(?,succeeded), repeats=repeats+?, error=''
                                 WHERE {_CLAIM}""",
                             (time.time() + interval, now, success, int(repeated), *claim))
        if updated.rowcount != 1:
            return
        if event:
            fabric.insert(db, owner, object_id, events, dict(event, automatic=True), actor)
        else:
            # A duplicate has no new receipt to enforce optimistic concurrency.
            latest = db.execute("SELECT MAX(revision) FROM fabric_events WHERE owner=? AND object_id=?",
                                (owner, object_id)).fetchone()[0]
            if latest != len(events):
                raise fabric.RevisionConflict()


def _failed(claim, exc):
    attempt = claim[-2]
    temporary = (isinstance(exc, (TemporaryRead, TimeoutError, ConnectionError))
                 or isinstance(exc, HTTPException) and exc.status_code in (408, 429, 500, 502, 503, 504)
                 or not isinstance(exc, (HTTPException, PermissionError))
                 and classify_error(exc) in (CONNECTION, TIMEOUT))
    retry = temporary and attempt <= runner.DEFAULT_RETRIES
    due = time.time() + runner.retry_delay(attempt) if retry else None
    error = ("Temporary read failure. Retrying." if retry else
             "Retry limit reached. Check the source and restart." if temporary else
             "Refresh stopped. Check access and the source before restarting.")
    with fabric.journal() as db:
        db.execute(f"""UPDATE fabric_refresh SET due=?, checked=?, error=?,
                       config=CASE WHEN ?=1 THEN config ELSE '' END WHERE {_CLAIM}""",
                   (due, now_iso_z(), error, int(retry), *claim))


def _dispatch(owner, object_id, token, generation):
    from pramanyx.routers.fabric import background_read

    key = (owner, object_id, token, generation)
    with runner.exclusive(owner, "fabric:" + object_id) as acquired:
        if not acquired or not (reserved := _claim(key)):
            return
        claim, sealed = reserved
        try:
            config = json.loads(decrypt_secret(sealed) or "{}") if is_encrypted(sealed) else {}
            if config.get("grant") != list(key):
                raise PermissionError
            minutes = config.get("mirror_minutes")
            interval = minutes * 60 if minutes else INTERVAL
            result = background_read(claim, config["auth"], config["mapping"], minutes)
            if result:
                _publish(claim, config["auth"]["person"], *result, interval)
        except fabric.RevisionConflict:
            # A human won the revision. Re-read from the new head.
            with fabric.journal() as db:
                db.execute(f"UPDATE fabric_refresh SET tries=0, due=? WHERE {_CLAIM}",
                           (time.time() + interval, *claim))
        except Exception as exc:
            _failed(claim, exc)


def tick():
    # An idle installation must not acquire a new store from a timer.
    if not is_postgres() and not (state_dir() / runner._STORE).exists():
        return
    with closing(runner._connect()) as db:
        exists = ("SELECT to_regclass('fabric_refresh')" if is_postgres() else
                  "SELECT name FROM sqlite_master WHERE type='table' AND name='fabric_refresh'")
        table = db.execute(exists).fetchone()
        if not table or not table[0]:
            return
        due = db.execute("""SELECT owner,object_id,token,generation FROM fabric_refresh
                            WHERE due<=? ORDER BY due,owner,object_id,token LIMIT ?""",
                         (time.time(), runner.PER_TICK)).fetchall()
    for key in due:
        if not available():
            break
        try:
            _dispatch(*key)
        except Exception:
            logger.error("Could not complete a Fabric refresh. Check the pipeline store.")
