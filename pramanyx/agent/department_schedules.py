"""Recurring, read-only department plans. A missed or uncertain slot never retries."""

from __future__ import annotations

import json
import logging
import time
import uuid
from contextvars import Context
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from pramanyx.agent import team_inference
from pramanyx.db.connection import result_cache_tenancy
from pramanyx.evals import schedule_access
from pramanyx.llm import org_config, provider
from pramanyx.org.context import current_org_id
from pramanyx.orgsettings.allows import allows
from pramanyx.rbac import directory
from pramanyx.rbac.agent_gate import is_agent_request
from pramanyx.secretvault import decrypt_secret, is_encrypted
from pramanyx.security import authz, delegation, service_principals
from pramanyx.workspace.context import current_workspace_id
from pramanyx.workspace.store import get_workspace

logger = logging.getLogger(__name__)
JOB_ID = "department_team_watch"
GRACE = 900
TIMEOUT = 600


class Schedule(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    hours: Literal[1, 24, 168]
    reviewed: Literal[True]


class Pause(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schedule_id: str = Field(pattern=r"^[0-9a-f]{32}$")


def schema(db):
    # One authorization per reviewed run. Keep stopped authorizations for history.
    db.execute("""CREATE TABLE IF NOT EXISTS coworker_team_schedules(
        id TEXT PRIMARY KEY, team_id TEXT NOT NULL, owner TEXT NOT NULL,
        created DOUBLE PRECISION NOT NULL, hours INTEGER NOT NULL, proof TEXT NOT NULL,
        enabled INTEGER NOT NULL, due DOUBLE PRECISION NOT NULL,
        lease TEXT NOT NULL DEFAULT '', claimed DOUBLE PRECISION NOT NULL DEFAULT 0,
        outcome TEXT NOT NULL DEFAULT '', last_at DOUBLE PRECISION NOT NULL DEFAULT 0,
        last_run TEXT NOT NULL DEFAULT '')""")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS cw_team_active
                  ON coworker_team_schedules(team_id) WHERE enabled=1""")
    db.execute("""CREATE INDEX IF NOT EXISTS cw_team_due ON coworker_team_schedules(enabled,due)""")
    db.execute("""CREATE INDEX IF NOT EXISTS cw_team_history ON coworker_team_schedules(team_id,created)""")


def clock_running():
    from apscheduler.schedulers.base import STATE_RUNNING
    from pramanyx.automations import scheduler

    clock = scheduler._scheduler
    job = clock.get_job(JOB_ID) if clock.state == STATE_RUNNING else None
    return job is not None and job.next_run_time is not None


def status(db, team_id, mine):
    row = db.execute(
        """SELECT id,hours,enabled,due,lease,claimed,outcome,last_at,last_run
           FROM coworker_team_schedules WHERE team_id=? ORDER BY enabled DESC,created DESC LIMIT 1""",
        (team_id,),
    ).fetchone()
    if not row:
        return None
    sid, hours, enabled, due, lease, claimed, outcome, last_at, rid = row
    # Even when the clock itself is down, show overdue work on the next page load.
    now = time.time()
    if enabled and lease and now >= claimed + TIMEOUT:
        outcome = "interrupted"
    elif enabled and not lease and now >= due + GRACE:
        outcome = "missed"
    # Between a deadline and the next heartbeat, this slot is already lost.
    # Never offer the previous successful result as evidence for the missed slot.
    if enabled and outcome in ("missed", "interrupted"):
        rid, last_at = "", 0
    result = dict(hours=hours, enabled=bool(enabled), due=due, running=bool(lease) and outcome != "interrupted",
                  outcome=outcome, last_at=last_at)
    # Department peers see only operational status, never run ids, errors or readings.
    if mine:
        result.update(id=sid, run_id=rid)
    return result


def withdraw(db, team_id, owner, sid=None):
    changed = db.execute(
        """UPDATE coworker_team_schedules SET enabled=0,lease='',outcome='paused',last_at=?
           WHERE team_id=? AND owner=? AND enabled=1 AND (?='' OR id=?)""",
        (time.time(), team_id, owner, sid or "", sid or ""),
    ).rowcount
    if sid and not changed:
        raise HTTPException(409, "Schedule unavailable or changed. Refresh saved teams.")


def _authority(scope, conn):
    """Use the same live OIDC, assigned-role and provisioning checks as scheduled evaluations."""
    org, workspace, person, policy = scope
    if (not person.startswith("user:") or not org or org != current_org_id()
            or not workspace or workspace != current_workspace_id()):
        raise schedule_access.Refused("Schedule from your own signed-in workspace.")
    principal, auth = schedule_access._person(org, person)
    member = directory.person(org, person)
    ws = get_workspace(workspace)
    if (not principal or not member or not member.active or not member.team
            or not ws or ws.org_id != org or not authz.authorize_resource("connection", conn, principal)
            or not policy.startswith("rp:") or result_cache_tenancy() != policy):
        raise schedule_access.Refused("Check your department, workspace and connection permissions.")
    if not allows("scheduled_model_work") or not allows("coworker_models"):
        raise schedule_access.Refused("Enable scheduled model work and Coworker models in Organization settings.")
    token = team_inference.scheduled_team.set(True)
    try:
        model = team_inference.model()
    finally:
        team_inference.scheduled_team.reset(token)
    if not model or team_inference.personal(model):
        raise schedule_access.Refused("Choose an organization model. Personal sign-in cannot run unattended.")
    backend, name, endpoint = provider.resolve_binding("fast", model=model.partition("/")[2])
    if backend == provider.FAUX_BACKEND or model != f"{backend}/{name}":
        raise schedule_access.Refused("Confirm the organization model in inference settings.")
    auth.update(purpose="department_team", team=member.team, model=model,
                config=org_config.config_stamp(org), endpoint=endpoint)
    return principal, auth


def _proof(ctx, auth, team_id, sid, hours, plan):
    from pramanyx.routers import goal_teams as teams

    return teams.pack(dict(scope=ctx["scope"], connection=ctx["connection"],
                           stamp=teams.schedule_stamp(ctx, auth, team_id, sid, hours, plan)))


def _owned_plan(db, ctx, team_id):
    from pramanyx.routers import goal_teams as teams

    if not team_id or not ctx["audience"] or not db.execute(
        """SELECT 1 FROM coworker_rosters WHERE id=? AND owner=? AND audience=? AND audience<>owner""",
        (team_id, ctx["owner"], ctx["audience"]),
    ).fetchone():
        raise HTTPException(403, "Only the creator can schedule a department plan.")
    plan = teams.roster_list(db, ctx, team_id)
    if plan["creator"] != ctx["person"] or "definitions" not in plan:
        raise HTTPException(409, "Save a fresh department plan first.")
    return plan


def enable(ctx, rid, body, request):
    from pramanyx.routers import goal_teams as teams

    if (is_agent_request(request) or delegation.presented(request)
            or service_principals.headers_present(request) or not ctx["can_save"]):
        raise HTTPException(403, "Schedule directly from your own account.")
    if not clock_running():
        raise HTTPException(409, "Department scheduling requires a running server clock.")
    try:
        _, auth = _authority(ctx["scope"], ctx["connection"])
    except schedule_access.Refused as exc:
        raise HTTPException(403, str(exc)) from None
    except Exception:
        raise HTTPException(503, "Cannot verify schedule permissions.") from None
    with teams.storage() as db:
        _, run = teams.get(db, ctx, rid)
        team_id = run.get("shared_roster")
        plan = _owned_plan(db, ctx, team_id)
        if (run["state"] != "planned" or "scheduled_for" in run or run["model"] != auth["model"]
                or run["tasks"] != [dict(t, state="pending") for t in plan["tasks"]]
                or any(run[k] != plan[k] for k in ("goal", "mode", "request_limit"))
                or not 2 <= len(plan["tasks"]) <= plan["request_limit"] - 3 <= 4):
            raise HTTPException(409, "Reopen and review the saved department plan.")
        proof = _proof(ctx, auth, team_id, rid, body.hours, plan)
        if not is_encrypted(proof):
            raise HTTPException(503, "Cannot secure schedule authorization.")
        now = time.time()
        changed = db.execute(
            """INSERT INTO coworker_team_schedules(id,team_id,owner,created,hours,proof,enabled,due)
               SELECT ?,?,?,?,?,?,1,? FROM coworker_rosters WHERE id=? AND owner=?
               ON CONFLICT DO NOTHING""",
            (rid, team_id, ctx["owner"], now, body.hours, proof, now + body.hours * 3600,
             team_id, ctx["owner"]),
        ).rowcount
        if not changed:
            raise HTTPException(409, "Schedule changed. Reopen the saved plan for a new review.")


def _execute(sid, team_id, owner, due, hours, proof, lease):
    from pramanyx.routers import goal_teams as teams

    if not is_encrypted(proof):
        raise schedule_access.Refused()
    saved = json.loads(decrypt_secret(proof))
    scope, conn = saved["scope"], saved["connection"]
    with schedule_access.acting(scope):
        team_inference.scheduled_team.set(True)  # Only in this tick's isolated Context.
        principal, auth = _authority(scope, conn)
        ctx = teams.team_context(scope, conn, principal, auth["model"])

        def guard():
            _, live = _authority(scope, conn)
            audience = teams.department_audience(scope[0], scope[1], principal, conn, live["team"])
            with teams.storage() as db:
                plan = _owned_plan(db, ctx, team_id)
                if (owner != ctx["owner"] or audience != ctx["audience"]
                        or teams.schedule_stamp(ctx, live, team_id, sid, hours, plan) != saved["stamp"]
                        or not db.execute(
                            """SELECT 1 FROM coworker_team_schedules WHERE id=? AND enabled=1
                               AND lease=? AND proof=? AND claimed>?""",
                            (sid, lease, proof, time.time() - TIMEOUT),
                        ).fetchone()):
                    raise schedule_access.Refused()

        guard()
        ctx["schedule_guard"] = guard
        rid = teams.fresh_run(team_id, ctx, scheduled_for=due)["id"]
        try:
            teams.claim(rid, ctx)
            teams.coordinate(ctx, rid)
            guard()
            return ("complete" if teams.detail(rid, ctx)["state"] == "complete" else "failed"), rid
        except Exception:
            teams.stop(rid, ctx)
            raise


def tick():
    """Dedicated heartbeat. Fence concurrent workers and never replay an uncertain model call."""
    from pramanyx.routers import goal_teams as teams

    now = time.time()
    with teams.storage() as db:
        expired = db.execute(
            """UPDATE coworker_team_schedules SET enabled=0,lease='',last_at=?,last_run='',
                 outcome=CASE WHEN lease='' THEN 'missed' ELSE 'interrupted' END
               WHERE enabled=1 AND ((lease='' AND due<=?) OR (lease<>'' AND claimed<=?))""",
            (now, now - GRACE, now - TIMEOUT),
        ).rowcount
        rows = db.execute(
            """SELECT id,team_id,owner,due,hours,proof FROM coworker_team_schedules
               WHERE enabled=1 AND lease='' AND due<=? ORDER BY due LIMIT 10""", (now,),
        ).fetchall()
    handled = expired
    for sid, team_id, owner, due, hours, proof in rows:
        lease = uuid.uuid4().hex
        with teams.storage() as db:
            started = time.time()
            if not db.execute(
                """UPDATE coworker_team_schedules SET lease=?,claimed=?
                   WHERE id=? AND enabled=1 AND due=? AND due>? AND lease=''""",
                (lease, started, sid, due, started - GRACE),
            ).rowcount:
                continue
        try:
            outcome, rid = Context().run(_execute, sid, team_id, owner, due, hours, proof, lease)
        except Exception as exc:
            logger.warning("Department team paused (%s)", type(exc).__name__)
            outcome, rid = "blocked" if isinstance(exc, (schedule_access.Refused, HTTPException)) else "failed", ""
        finished = time.time()
        if finished >= started + TIMEOUT:
            outcome = "interrupted"
        ok = outcome == "complete"
        with teams.storage() as db:
            db.execute(
                """UPDATE coworker_team_schedules SET enabled=?,due=?,outcome=?,last_at=?,last_run=?,lease=''
                   WHERE id=? AND enabled=1 AND lease=?""",
                (int(ok), due + hours * 3600 if ok else due, outcome, finished, rid, sid, lease),
            )
        handled += 1
    return handled
