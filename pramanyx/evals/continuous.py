"""Checks always replay the specific reviewed turns in an immutable production report."""
from __future__ import annotations

import json
import time
import uuid
from contextlib import closing
from contextvars import Context
from datetime import datetime, timezone
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from pramanyx.evals import benchmark_history as history
from pramanyx.evals import deployment, production, schedule_access, store
from pramanyx.secretvault import decrypt_secret, encrypt_secret, is_encrypted

_WHERE = history._WHERE + " AND connection_id=? AND agent_id=?"


class Check(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agent_id: str = ""
    baseline: str = Field(pattern=r"^prod-[0-9a-f]{32}$")
    floor: int = Field(default=100, ge=1, le=100)
    allowance: int = Field(default=0, ge=0, le=production.LIMIT)
    reviewed: Literal[True]


class Schedule(Check):
    hours: Literal[1, 24, 168]
    pause_on_failure: bool = True
    next_tick: bool = False


class _Recorded(Schedule):
    # Private, authenticated binding in the existing settings column. Never
    # accepted by the request model or returned by the controls endpoint.
    authority: str = Field(default="", exclude=True)


class Trial(Check):
    version: str = Field(pattern=r"^[0-9a-f]{64}$")
    allow_paid: bool = Field(default=False, strict=True)
    personal_trial: bool = Field(default=False, strict=True)


def workload(reader, conn, aid, baseline, *, monitoring=False):
    report = production.evidence(reader, conn, aid, baseline)
    run = report["run"]
    live = deployment.route(conn)
    released = (monitoring and run.get("kind") == "Candidate" and production.has_evidence(report)
                and (report["summary"].get("gate") or {}).get("verdict") == "Passed"
                and deployment.active_report(reader, conn) == baseline)
    measured_live = run.get("kind") in ("Replay", "Check", "Scheduled") and run.get("live") == live.version
    if (not (released or measured_live) or run.get("version") != live.version or not live.model
            or any(not a.get("fingerprint") or a["status"] == "unscored" for a in report["answers"])):
        raise HTTPException(409, "Replay the live version first. A baseline needs a complete reference for each case.")
    body = production.ReplayIn(agent_id=aid, revision=run["revision"], reviewed=True,
                               cases=[a["case"] for a in report["answers"]])
    return report, body


def check(reader, conn, settings, *, active=None):
    report, body = workload(reader, conn, settings.agent_id, settings.baseline,
                            monitoring=not isinstance(settings, Trial))
    kind = "Scheduled" if active else "Check"
    target = None
    if isinstance(settings, Trial):
        if active is not None:
            raise HTTPException(403, "Candidate trials require an interactive request.")
        if not production.has_evidence(report):
            raise HTTPException(409, "Replay a workload with verified query generation for every question first.")
        kind = "Manual trial" if settings.personal_trial else "Candidate"
        target = deployment.candidate(conn, settings.version, settings.allow_paid, personal=settings.personal_trial)
    return production.plan(reader, conn, body, kind=kind, target=target, baseline=report, active=active,
                           floor=settings.floor, allowance=settings.allowance)


def promote(reader, conn, aid, run_id, stamp, paid, review_id=""):
    from pramanyx.llm.provider import SIGN_IN_BACKENDS

    candidate = production.evidence(reader, conn, aid, run_id)
    run = candidate["run"]
    if run.get("backend") in SIGN_IN_BACKENDS or deployment.route(conn).backend in SIGN_IN_BACKENDS:
        raise HTTPException(403, "Personal evaluations cannot be promoted.")
    gate = candidate["summary"].get("gate") or {}
    if run.get("kind") != "Candidate" or gate.get("verdict") != "Passed":
        raise HTTPException(409, "Only a passing candidate evaluation can be promoted.")
    if run.get("routing_stamp") != stamp:
        raise HTTPException(409, "Workspace routing changed since the trial. Evaluate this version again.")
    recent = production.preview(reader, conn, aid)["reports"]
    latest = next((r["run"]["id"] for r in recent if r["run"].get("kind") == "Candidate"), None)
    if latest != run_id:
        raise HTTPException(409, "Only the latest visible candidate can be promoted.")
    baseline, body = workload(reader, conn, aid, run["baseline"])
    # Recheck all source permissions, revision and immutable evidence. This
    # validates the plan only. No extra model work on a routing change.
    production.plan(reader, conn, body)
    target = deployment.candidate(conn, run["version"], paid)
    now = time.time()
    if (run["revision"] != body.revision or run["live"] != baseline["run"]["version"]
            or any(not 0 <= now - datetime.fromisoformat(r["at"]).timestamp() <= 86400
                   for r in (run, baseline["run"]))
            or production.regression(baseline, candidate, gate["floor"], gate["allowance"]) != gate):
        raise HTTPException(409, "Run a fresh baseline and candidate within 24 hours before promotion.")
    return deployment.change(reader, conn, stamp, target=target, report_id=run_id, gate=gate, review_id=review_id)


def availability(reader, conn, request):
    from pramanyx.rbac.agent_gate import is_agent_request
    from pramanyx.security import delegation, service_principals
    from pramanyx.security.authz import get_principal, require_identity_enabled

    principal = get_principal(request)
    if (is_agent_request(request) or delegation.presented(request) or service_principals.headers_present(request)
            or require_identity_enabled() != (principal is not None)
            or (principal and (principal.org_id != reader.scope[0]
                               or "user:" + principal.user_id != reader.scope[2]))):
        return "", "Schedule directly from your own account."
    try:
        return schedule_access.authority(reader.scope, conn), ""
    except schedule_access.Refused as exc:
        return "", str(exc)
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "Schedule authorization unavailable", counter="evals.production.authorization")
        return "", "Cannot verify schedule permissions, membership or routing. Scheduling is unavailable."


def state(reader, conn, aid):
    with closing(store._connect()) as db:
        row = db.execute(f"SELECT * FROM eval_production_schedule WHERE {_WHERE}",
                         (*reader.scope, conn, aid)).fetchone()
    if not row:
        return None
    settings = _Recorded.model_validate_json(row["settings"])
    return dict(id=row["id"], enabled=bool(row["enabled"]), running=bool(row["lease"]),
                due=datetime.fromtimestamp(row["due"], timezone.utc).isoformat(), last_at=row["last_at"],
                outcome=row["last_state"], report=row["last_report"],
                **settings.model_dump(exclude={"reviewed", "agent_id"}))


def schedule(reader, conn, settings, request):
    authority, reason = availability(reader, conn, request)
    if reason:
        raise HTTPException(409, reason)
    # The generator is lazy. Validate the same plan now and again when due.
    check(reader, conn, settings)
    schedule_id = uuid.uuid4().hex
    payload = settings.model_dump()
    proof = encrypt_secret(deployment._digest(authority, schedule_id, payload))
    if not is_encrypted(proof):
        raise HTTPException(503, "Cannot secure schedule authorization.")
    payload["authority"] = proof
    with closing(store._connect()) as db:
        changed = db.execute(
            """INSERT INTO eval_production_schedule
               (org_id, workspace_id, owner_id, policy, connection_id, agent_id, id, settings, enabled, due)
               VALUES (?,?,?,?,?,?,?,?,1,?)
               ON CONFLICT(org_id, workspace_id, owner_id, policy, connection_id, agent_id)
               DO UPDATE SET id=excluded.id, settings=excluded.settings, enabled=1, due=excluded.due,
                 lease='', claimed=0, last_state='', last_at='', last_report=''
               WHERE eval_production_schedule.enabled=0""",
            (*reader.scope, conn, settings.agent_id, schedule_id, json.dumps(payload),
             time.time() + (0 if settings.next_tick else settings.hours * 3600))).rowcount
        db.commit()
    if not changed:
        raise HTTPException(409, "Stop the current schedule before replacing it.")


def stop(reader, conn, aid, schedule_id):
    with closing(store._connect()) as db:
        changed = db.execute(f"UPDATE eval_production_schedule SET enabled=0, lease='', claimed=0 WHERE {_WHERE} "
                             "AND id=? AND enabled=1", (*reader.scope, conn, aid, schedule_id)).rowcount
        db.commit()
    if not changed:
        raise HTTPException(409, "This schedule has changed. Refresh history.")


def _execute(row, lease, scope, settings):
    conn = row["connection_id"]
    if settings.agent_id != row["agent_id"] or not is_encrypted(settings.authority):
        return "Review and authorize this schedule again", "", False
    proof = decrypt_secret(settings.authority)
    authorized = True

    def active():
        # Query generation may handle a failed check as a rejected statement.
        # Once denied, never retry authorization during this claim or save its results.
        nonlocal authorized
        if not authorized:
            return False
        authorized = False
        authority = schedule_access.authority(scope, conn)
        if not proof or proof != deployment._digest(authority, row["id"], settings.model_dump()):
            raise schedule_access.Refused("Schedule authority changed. Review and authorize again.")
        with closing(store._connect()) as db:
            authorized = bool(db.execute(f"SELECT 1 FROM eval_production_schedule WHERE {_WHERE} "
                                         "AND id=? AND lease=? AND enabled=1 AND settings=?",
                                         (*scope, conn, settings.agent_id, row["id"], lease, row["settings"])).fetchone())
        return authorized

    if not active():
        return "Access or schedule settings changed", "", False
    for line in check(history.Access(scope, False), conn, settings, active=active):
        message = json.loads(line)
        if message["event"] == "complete":
            if message.get("routing_failure"):
                return "Routing check failed", message["id"], False
            verdict = message["gate"]["verdict"]
            return verdict, message["id"], verdict == "Passed" or not settings.pause_on_failure
    return "Evidence withheld or unsaved", "", False


def _run_claim(row, lease):
    scope = tuple(row[k] for k in ("org_id", "workspace_id", "owner_id", "policy"))
    settings = _Recorded.model_validate_json(row["settings"])
    with schedule_access.acting(scope):
        return (*_execute(row, lease, scope, settings), settings.hours * 3600)


def tick():
    """Claim due work across processes. Each claim starts in an empty context."""
    from pramanyx.kernel.errors import tolerate

    now = time.time()
    with closing(store._connect()) as db:
        # A crashed worker leaves an uncertain spend. Stop instead of issuing the same requests again.
        db.execute("UPDATE eval_production_schedule SET enabled=0, lease='', last_state='Interrupted' "
                   "WHERE enabled=1 AND lease<>'' AND claimed<?", (now - 3600,))
        db.commit()
        rows = db.execute("SELECT * FROM eval_production_schedule WHERE enabled=1 AND due<=? AND lease='' "
                          "ORDER BY due LIMIT 5", (now,)).fetchall()
    for row in rows:
        lease = uuid.uuid4().hex
        with closing(store._connect()) as db:
            claimed = db.execute("UPDATE eval_production_schedule SET lease=?, claimed=? "
                                 "WHERE id=? AND enabled=1 AND lease='' AND due<=?",
                                 (lease, time.time(), row["id"], now)).rowcount
            db.commit()
        if not claimed:
            continue
        outcome, report, keep, interval = "Review workload and access", "", False, 0
        try:
            outcome, report, keep, interval = Context().run(_run_claim, row, lease)
        except schedule_access.Refused as exc:
            outcome = str(exc)
        except Exception as exc:
            tolerate(exc, "Production schedule paused", counter="evals.production.schedule")
        with closing(store._connect()) as db:
            db.execute("UPDATE eval_production_schedule SET lease='', claimed=0, last_at=?, last_state=?, "
                       "last_report=?, enabled=?, due=? WHERE id=? AND lease=?",
                       (datetime.now(timezone.utc).isoformat(), outcome, report, int(keep),
                        time.time() + interval, row["id"], lease))
            db.commit()
