"""Coworker goal runs and explicitly authorized department schedules."""

from __future__ import annotations

import hashlib
import json
import logging
import time
import uuid
from contextlib import closing, contextmanager
from contextvars import copy_context
from concurrent.futures import ThreadPoolExecutor
from threading import BoundedSemaphore

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Request,
    Response,
)
from pydantic import BaseModel, Field, ConfigDict

from pramanyx.telemetry import bind_trace
from pramanyx.kernel.metering import BudgetExceeded
from pramanyx.agent import department_schedules, goal_team, team_metrics, team_inference
from pramanyx.db import admission
from pramanyx.evals import store, benchmark_history
from pramanyx.rbac import Permission, directory
from pramanyx.rbac.deps import gate_permission
from pramanyx.secretvault import encrypt_secret, decrypt_secret, is_encrypted
from pramanyx.rbac.resolver import has_permission
from pramanyx.security.authz import connection_owner_guard, get_principal
from pramanyx.security.exposure import on_this_machine

logger = logging.getLogger(__name__)
# Bound parallel warehouse reads and CLI processes across all active teams in a worker.
_workers = ThreadPoolExecutor(max_workers=8, thread_name_prefix="team")
_slots = BoundedSemaphore(2)
router = APIRouter(
    prefix="/coworker/teams/{connection_id}",
    dependencies=[
        Depends(connection_owner_guard),
        gate_permission(Permission.ANALYSIS_RUN),
        gate_permission(Permission.RESOURCE_READ),
    ],
)


@contextmanager
def storage():
    with closing(store._connect()) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS coworker_goals(
        owner TEXT NOT NULL,id TEXT PRIMARY KEY,started DOUBLE PRECISION NOT NULL,
        version INTEGER NOT NULL,record TEXT NOT NULL)""")
        db.execute(
            "CREATE INDEX IF NOT EXISTS cw_goal_owner ON coworker_goals(owner,started)"
        )
        db.execute("""CREATE TABLE IF NOT EXISTS coworker_rosters(
        audience TEXT NOT NULL, owner TEXT NOT NULL, id TEXT PRIMARY KEY,
        created DOUBLE PRECISION NOT NULL, record TEXT NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS cw_roster_scope ON coworker_rosters(audience,created)")
        department_schedules.schema(db)
        db.commit()
        yield db
        db.commit()


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, default=str).encode()
    ).hexdigest()


def revision(catalog):
    return digest(sorted((x["id"], x["revision"]) for x in catalog))


def schedule_stamp(ctx, auth, team_id, sid, hours, plan):
    return digest([ctx["owner"], ctx["audience"], ctx["revision"], auth, team_id, sid, hours, plan])


def roster_revision(ctx):
    # The audience already pins organization, workspace, policy, source and department.
    # Legacy plans and catalogs without shareable definitions stay owner-bound.
    catalog = ctx.get("catalog")
    if not catalog or any(not m.get("roster_revision") for m in catalog):
        return ctx["revision"]
    return digest(sorted((m["id"], m["roster_revision"]) for m in catalog))


def department_audience(org, workspace, principal, connection, team):
    """Share instructions only. Result-cache tenancy includes the individual reader."""
    from pramanyx.ontology.security import reader
    from pramanyx.rbac.resolver import resolve_roles
    from pramanyx.rbac.row_policy import resolve_row_filters

    if not team or not principal:
        return ""
    who = reader()
    party = "user:" + principal.user_id
    if who.principals != [party]:
        return ""  # No delegation or group previews.
    roles = resolve_roles(principal)
    filters = resolve_row_filters(roles, org, principal.user_id)
    return digest([org, workspace, connection, team, sorted(roles), filters, sorted(who.groups[party])])


def access(connection_id: str, request: Request, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    identity = benchmark_history.access(request).scope
    model = team_inference.model()
    if team_inference.personal(model) and (
        not request.client or not on_this_machine(request.client.host)
    ):
        raise HTTPException(
            403, "Personal inference is available only on this computer."
        )
    return team_context(identity, connection_id, get_principal(request), model)


def team_context(identity, connection_id, principal, model):
    name = team_metrics.connection_name(connection_id)
    catalog = team_metrics.catalog(connection_id)
    owner = digest([identity, connection_id])
    org, workspace, person, policy = identity
    member = directory.person(org, person) if person.startswith("user:") else None
    team = member.team if member and member.active else ""
    audience = department_audience(org, workspace, principal, connection_id, team)
    return dict(
        scope=identity,
        can_save=principal is None or has_permission(principal, Permission.RESOURCE_WRITE),
        org=org,
        person=person,
        team=team if audience else "",
        audience=audience,
        legacy_audience=digest([org, workspace, policy, connection_id, team]) if audience else "",
        owner=owner,
        connection=connection_id,
        name=name,
        model=model,
        catalog=catalog,
        revision=revision(catalog),
    )


def halt(run, state, message):
    run.update(state=state, finished=time.time(), message=message)
    for item in [*run["tasks"], run["review"], run["lead"]]:
        if item["state"] in ("pending", "running"):
            item["state"] = "stopped"


def unpack(record):
    if not is_encrypted(record) or not (data := decrypt_secret(record)):
        raise HTTPException(409, "This run cannot be decrypted.")
    run = json.loads(data)
    # An API restart cannot leave an orphaned run polling indefinitely or trigger a paid retry.
    if (
        run["state"] == "running"
        and time.time() - run.get("launched", run["started"]) > 600
    ):
        run.update(
            state="interrupted",
            message="The worker timed out. Completed stages are saved. Unfinished requests may have incurred usage.",
        )
    return run


def pack(run):
    return encrypt_secret(json.dumps(run, allow_nan=False, default=str))


def get(db, ctx, rid):
    row = db.execute(
        "SELECT version,record FROM coworker_goals WHERE owner=? AND id=?",
        (ctx["owner"], rid),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Team run not found.")
    run = unpack(row[1])
    if run.get("shared_roster"):
        roster_list(db, ctx, run["shared_roster"])
    if run["revision"] != ctx["revision"]:
        raise HTTPException(409, "Approved metrics changed. Plan a new run.")
    return row[0], run


def mutate(ctx, rid, change):
    # Each transition is short. No store lock is held during model calls or metric execution.
    for _ in range(10):
        with storage() as db:
            version, run = get(db, ctx, rid)
            change(run)
            if (
                db.execute(
                    "UPDATE coworker_goals SET record=?,version=version+1 WHERE id=? AND owner=? AND version=?",
                    (pack(run), rid, ctx["owner"], version),
                ).rowcount
                == 1
            ):
                return run
    raise HTTPException(409, "Another step updated this run. Reopen it to continue.")


@router.get("")
def home(ctx=Depends(access)):
    with storage() as db:
        teams = roster_list(db, ctx)
        available = {t["id"] for t in teams if not t["stale"]}
        recent = []
        for row in db.execute(
            "SELECT record FROM coworker_goals WHERE owner=? ORDER BY started DESC LIMIT 25",
            (ctx["owner"],),
        ):
            try:
                r = unpack(row[0])
            except HTTPException as exc:
                logger.warning("Could not open a recent team run (status %s)", exc.status_code)
                continue
            if r.get("shared_roster") and r["shared_roster"] not in available:
                continue
            if r["revision"] == ctx["revision"]:
                recent.append({k: r[k] for k in ("id", "goal", "state", "started")})
    return {
        **{k: ctx[k] for k in ("name", "model", "connection", "revision")},
        "catalog": goal_team.public_catalog(ctx["catalog"]),
        "recent": recent,
        "teams": teams,
        "department": ctx["team"],
        "schedule_clock": department_schedules.clock_running() if ctx["team"] else False,
        "can_save": ctx["can_save"],
        "capacity": admission.team_capacity(ctx["connection"]),
    }


class SaveTeam(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    department: str = ""


def roster_list(db, ctx, team_id=None):
    """An empty department never falls back to a shared local operator."""
    rows = db.execute(
        """SELECT id,owner,audience,record FROM coworker_rosters
           WHERE (audience=? OR (audience IN (?,?) AND audience<>'')) AND (?='' OR id=?)
           ORDER BY created DESC LIMIT 100""",
        (ctx["owner"], ctx["audience"], ctx.get("legacy_audience", ""), team_id or "", team_id or ""),
    )
    result = []
    for identifier, owner, audience, record in rows:
        if not is_encrypted(record) or not (content := decrypt_secret(record)):
            continue
        plan = json.loads(content)
        shared = audience != owner
        if shared:
            author = directory.person(ctx["org"], plan["creator"])
            recipient = directory.person(ctx["org"], ctx["person"])
            if not all(member and member.active and member.team == ctx["team"] for member in (author, recipient)):
                continue
        stale = (plan["definitions"] != roster_revision(ctx) if shared and "definitions" in plan
                 else plan["revision"] != ctx["revision"])
        if team_id:
            if stale:
                raise HTTPException(409, "Metrics changed. Review a new plan before saving this team again.")
            if shared and "definitions" in plan:
                # Rebind every reading to this caller's approved catalog. Never
                # execute with the author's personal receipt or approval.
                current = {m["id"]: m["revision"] for m in ctx["catalog"]}
                for task in plan["tasks"]:
                    metric = task["reading"].get("metric_id")
                    if metric not in current:
                        raise HTTPException(409, "Metrics changed. Review this team again.")
                    task["revision"] = current[metric]
            return plan
        mine = owner == ctx["owner"]
        item = dict(id=identifier, name=plan["name"], mine=mine, shared=shared, stale=stale)
        if shared:
            item["schedule"] = department_schedules.status(db, identifier, mine)
        result.append(item)
    if team_id:
        raise HTTPException(404, "Team unavailable.")
    return result


@router.post("/{rid}/save-team", dependencies=[gate_permission(Permission.RESOURCE_WRITE)])
def save_team(rid: str, body: SaveTeam, ctx=Depends(access)):
    if body.department and body.department != ctx["team"]:
        raise HTTPException(409, "Department changed. Refresh before sharing.")
    with storage() as db:
        _, run = get(db, ctx, rid)
        if run["state"] not in ("planned", "complete") or not 2 <= len(run["tasks"]) <= 4:
            raise HTTPException(409, "Choose a reviewed plan or completed team.")
        # Persist only the approved assignments. Never copy results, SQL, usage or approvals.
        plan = {k: run[k] for k in ("goal", "mode", "revision", "request_limit")}
        plan.update(name=body.name, creator=ctx["person"], tasks=[
            {k: t[k] for k in ("role", "brief", "reading", "label", "revision")}
            for t in run["tasks"]
        ])
        if body.department and ctx.get("catalog"):
            plan["definitions"] = roster_revision(ctx)
        audience = ctx["audience"] if body.department else ctx["owner"]
        db.execute("INSERT INTO coworker_rosters VALUES(?,?,?,?,?)",
                   (audience, ctx["owner"], uuid.uuid4().hex, time.time(), pack(plan)))
        return roster_list(db, ctx)


@router.post("/teams/{team_id}/remove", dependencies=[gate_permission(Permission.RESOURCE_WRITE)])
def remove_team(team_id: str, ctx=Depends(access)):
    with storage() as db:
        department_schedules.withdraw(db, team_id, ctx["owner"])
        removed = db.execute("DELETE FROM coworker_rosters WHERE id=? AND owner=?", (team_id, ctx["owner"]))
        if removed.rowcount != 1:
            raise HTTPException(404, "Team unavailable.")
        return roster_list(db, ctx)


@router.post("/teams/{team_id}/reuse")
def reuse_team(team_id: str, ctx=Depends(access)):
    return fresh_run(team_id, ctx)


def fresh_run(team_id, ctx, *, scheduled_for=None):
    require_binding(ctx, ctx["model"])
    with storage() as db:
        team = roster_list(db, ctx, team_id)
        run = dict(
            id=uuid.uuid4().hex, team=team["name"], goal=team["goal"], mode=team["mode"],
            model=ctx["model"], revision=ctx["revision"], connection=ctx["connection"],
            request_limit=team["request_limit"], started=time.time(), parent="", state="planned",
            tasks=[dict(t, state="pending") for t in team["tasks"]], planning=None,
            review={"state": "pending"}, lead={"state": "pending"},
        )
        if "definitions" in team:
            run["shared_roster"] = team_id
        if scheduled_for is not None:
            run["scheduled_for"] = scheduled_for
        db.execute("INSERT INTO coworker_goals VALUES(?,?,?,0,?)",
                   (ctx["owner"], run["id"], run["started"], pack(run)))
        return run


@router.post("/{rid}/schedule", dependencies=[gate_permission(Permission.RESOURCE_WRITE)])
def schedule_team(rid: str, body: department_schedules.Schedule, request: Request, ctx=Depends(access)):
    department_schedules.enable(ctx, rid, body, request)
    return home(ctx)


@router.post("/teams/{team_id}/pause", dependencies=[gate_permission(Permission.RESOURCE_WRITE)])
def pause_team(team_id: str, body: department_schedules.Pause, ctx=Depends(access)):
    with storage() as db:
        department_schedules.withdraw(db, team_id, ctx["owner"], body.schedule_id)
    return home(ctx)


class Launch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    goal: str = Field(min_length=4, max_length=1100)
    model: str
    revision: str
    request_limit: int = Field(ge=5, le=7)
    parent: str = ""


def require_binding(ctx, model):
    if not model or model != ctx["model"]:
        raise HTTPException(
            409, "Check model access and refresh before starting another run."
        )


@router.post("/plan")
def plan(body: Launch, ctx=Depends(access)):
    require_binding(ctx, body.model)
    if body.revision != ctx["revision"] or not ctx["catalog"] or not body.goal.strip():
        raise HTTPException(409, "Check the goal and approved metrics before planning.")
    goal = body.goal.strip()
    if body.parent:
        with storage() as db:
            _, previous = get(db, ctx, body.parent)
        if previous["state"] not in ("complete", "clarify", "held"):
            raise HTTPException(409, "Choose a completed investigation.")
        # Carry the last user request, never the old measured values, into a new plan.
        goal = json.dumps({"previous_goal": previous["goal"], "follow_up": goal})
    rid = uuid.uuid4().hex
    run = dict(
        id=rid,
        goal=body.goal.strip(),
        started=time.time(),
        model=body.model,
        request_limit=body.request_limit,
        connection=ctx["connection"],
        parent=body.parent,
        revision=body.revision,
        tasks=[],
        review={"state": "pending"},
        lead={"state": "pending"},
        state="planning",
    )
    try:
        with bind_trace("cw-" + rid), admission.assignment(ctx["connection"]):
            proposal, usage = goal_team.propose(
                goal, ctx["catalog"], body.model, body.request_limit - 3
            )
    except BudgetExceeded:
        raise HTTPException(429, "Model usage limit reached.") from None
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(422, str(exc)[:250]) from None
    run.update(proposal, planning=usage)
    if len(run["tasks"]) + 3 > body.request_limit:
        run.update(
            state="held",
            message="The plan exceeds your request limit. Narrow the goal or raise the limit.",
        )
    if body.parent:
        run["previous"] = previous["goal"]
    with storage() as db:
        db.execute(
            "INSERT INTO coworker_goals VALUES(?,?,?,0,?)",
            (ctx["owner"], rid, run["started"], pack(run)),
        )
    trace(run, "plan", usage, True)
    return run


def trace(run, stage, usage, ok):
    from pramanyx.obs import session_log

    session_log.emit(
        session_log.STEP,
        name="team." + stage,
        trace_id="cw-" + run["id"],
        span_id=run["id"][:12] + "-" + stage,
        parent_span_id=run["id"][:12] + "-plan" if stage != "plan" else None,
        conn_id=run["connection"],
        ok=ok,
        duration_ms=usage.get("duration_ms"),
        payload={
            "model": run["model"],
            "input_tokens": usage.get("input_tokens"),
            "output_tokens": usage.get("output_tokens"),
            "stage": stage,
        },
    )


@router.get("/{rid}")
def detail(rid: str, ctx=Depends(access)):
    with storage() as db:
        return get(db, ctx, rid)[1]


@router.post("/{rid}/stop")
def stop(rid: str, ctx=Depends(access)):
    def cancel(run):
        if run["state"] in ("planned", "running", "paused", "interrupted"):
            halt(run, "stopped", "")

    return mutate(ctx, rid, cancel)


def part(run, key):
    if key in ("review", "lead"):
        return run[key]
    if key not in {str(i) for i in range(len(run["tasks"]))}:
        raise HTTPException(404, "Unknown assignment.")
    return run["tasks"][int(key)]


def current_catalog(ctx):
    catalog = team_metrics.catalog(ctx["connection"])
    if ctx.get("canvas_id"):
        from pramanyx.canvas.store import get_canvas
        from pramanyx.routers.canvas_reads import canvas_metric_choices
        from pramanyx.semantic.execution_plan import definition_digest

        canvas = get_canvas(ctx["canvas_id"])
        allowed = {
            (definition_digest(metric), item["schema"])
            for item, scope, metric in (canvas_metric_choices(canvas) if canvas else [])
            if item["kind"] == "metric"
            and scope.connection_id == ctx["connection"]
            and scope.held() == ctx["held"]
        }
        catalog = [m for m in catalog if (m["definition"], m["dataset"]) in allowed]
    if ctx.get("schema"):
        catalog = [m for m in catalog if m["dataset"] == ctx["schema"]]
    return catalog


def step(rid, key, ctx, epoch=1):
    with admission.assignment(ctx["connection"], check_before_publish=True) as (
        stats,
        check,
    ):
        return _execute_step(rid, key, ctx, epoch, stats, check)


def _execute_step(rid, key, ctx, epoch, stats, check):
    def running():
        if guard := ctx.get("schedule_guard"):
            guard()
        live = detail(rid, ctx)
        return live["state"] == "running" and live.get("epoch") == epoch

    def reserve(run):
        require_binding(ctx, run["model"])
        task = part(run, key)
        if (
            run["state"] != "running"
            or run.get("epoch") != epoch
            or task["state"] != "pending"
        ):
            raise HTTPException(409, "This assignment cannot start again.")
        if key in ("lead", "review") and not all(
            x["state"] == "done" for x in run["tasks"]
        ):
            raise HTTPException(409, "Wait for all specialist readings.")
        if key == "lead" and run["review"]["state"] != "done":
            raise HTTPException(409, "Review the evidence first.")
        task.update(state="running", started=time.time(), compute=stats, attempt=epoch)
        run["state"] = "running"

    run = mutate(ctx, rid, reserve)
    usage = {}
    try:
        if revision(current_catalog(ctx)) != ctx["revision"]:
            raise ValueError("Approved metrics changed. Plan a new run.")
        if guard := ctx.get("schedule_guard"):
            guard()
        if key == "review":
            result, usage = goal_team.review(run)
        elif key == "lead":
            result, usage = goal_team.lead(run)
        else:
            result, usage = goal_team.measure(
                run, part(run, key), ctx["catalog"], running
            )
    except BudgetExceeded:
        result = dict(state="held", message="Model usage limit reached.")
    except Exception as exc:
        logger.warning("Team step %s stopped (%s)", key, type(exc).__name__)
        result = dict(
            state="held",
            message=str(exc)[:220]
            if type(exc) is ValueError
            else "This step could not finish. Check inference settings, metric access and availability.",
        )

    def finish(current):
        entry = part(current, key)
        if (
            current.get("epoch") != epoch
            or entry.get("attempt") != epoch
            or current["state"] == "interrupted"
        ):
            raise HTTPException(409, "An expired worker cannot publish a result.")
        entry.update(usage=usage, finished=time.time())
        if current["state"] != "running":
            entry.update(state="stopped")
            return
        entry.update(result)
        if result["state"] != "done":
            halt(current, "held", result["message"])
        elif key == "lead":
            current.update(state="complete", finished=time.time())

    if revision(current_catalog(ctx)) != ctx["revision"]:
        raise HTTPException(409, "The metric definition or access changed.")
    check()
    if guard := ctx.get("schedule_guard"):
        guard()
    saved = mutate(ctx, rid, finish)
    trace(saved, key, usage, part(saved, key)["state"] == "done")
    return saved


def coordinate(ctx, rid, epoch=1, distributed=False):
    """Each stage uses an atomic claim. A client can distribute work across
    replicas, while this coordinator takes over if the client disappears."""

    def active(run):
        return run["state"] == "running" and run.get("epoch") == epoch

    def interrupt(run):
        if active(run):
            run.update(
                state="interrupted",
                message="Execution stopped. Recheck access and resume unfinished work.",
            )

    def local(key):
        try:
            step(rid, key, ctx, epoch)
        except HTTPException as exc:
            # A replica may have won this assignment between lookup and claim.
            if (
                ctx.get("schedule_guard")
                or exc.status_code != 409
                or part(detail(rid, ctx), key)["state"] == "pending"
            ):
                raise

    try:
        from pramanyx.db.doors import held_to

        with bind_trace("cw-" + rid), held_to(ctx.get("held")):
            if distributed:
                time.sleep(1.5)
            run = detail(rid, ctx)
            if not active(run):
                return
            jobs = [
                _workers.submit(copy_context().run, local, str(i))
                for i, task in enumerate(run["tasks"])
                if task["state"] == "pending"
            ]
            for job in jobs:
                job.result()
            while True:
                run = detail(rid, ctx)
                if not active(run):
                    return
                if all(t["state"] == "done" for t in run["tasks"]):
                    break
                time.sleep(0.4)
            if run.get("pause_after_reads"):

                def checkpoint(current):
                    if active(current):
                        current.update(
                            state="paused",
                            checkpoint=time.time(),
                            pause_after_reads=False,
                        )

                mutate(ctx, rid, checkpoint)
                return
            for stage in ("review", "lead"):
                run = detail(rid, ctx)
                if not active(run):
                    return
                if run[stage]["state"] != "done":
                    step(rid, stage, ctx, epoch)
    except Exception as exc:
        logger.warning("Team coordination stopped (%s)", type(exc).__name__)
        mutate(ctx, rid, interrupt)
    finally:
        _slots.release()


@router.post("/{rid}/start")
def start(
    rid: str,
    background: BackgroundTasks,
    ctx=Depends(access),
    checkpoint: bool = False,
    distribute: bool = False,
):
    run = claim(rid, ctx, checkpoint=checkpoint, distribute=distribute)
    background.add_task(coordinate, ctx, rid, run["epoch"], distribute)
    return run


@router.post("/{rid}/dispatch/{index}")
def dispatch(rid: str, index: int, epoch: int, ctx=Depends(access)):
    """Replica entry point. Only an authenticated owner may drive a planned assignment.
    Clients supply no model, data, task, SQL or privileges."""
    run = detail(rid, ctx)
    key = str(index)
    if (
        not run.get("distributed")
        or run["state"] != "running"
        or run.get("epoch") != epoch
        or part(run, key)["state"] != "pending"
    ):
        return {"claimed": False}
    with bind_trace("cw-" + rid):
        try:
            step(rid, key, ctx, epoch)
        except HTTPException as exc:
            if exc.status_code == 409:
                return {"claimed": False}
            raise
    return {"claimed": True}


@router.post("/{rid}/resume")
def resume(
    rid: str,
    background: BackgroundTasks,
    epoch: int,
    extra: int = 0,
    ctx=Depends(access),
):
    run = claim(rid, ctx, prior=epoch, extra=extra, distribute=True)
    background.add_task(coordinate, ctx, rid, run["epoch"], True)
    return run


def claim(rid, ctx, *, checkpoint=False, distribute=False, prior=None, extra=0):
    """Reserve a coordinator. Retain verified stages and fence all old attempts."""

    def begin(run):
        require_binding(ctx, run["model"])
        if prior is None:
            if "scheduled_for" in run and not ctx.get("schedule_guard"):
                raise HTTPException(409, "Review the saved plan to start a separate run.")
            if run["state"] != "planned":
                raise HTTPException(
                    409, "This plan has already been used. Open it from recent goals."
                )
            if not 2 <= len(run["tasks"]) <= run["request_limit"] - 3:
                raise HTTPException(409, "Plan exceeds the request limit.")
        else:
            if (
                run["state"] not in ("paused", "interrupted")
                or prior != run.get("epoch")
                or prior >= 5
            ):
                raise HTTPException(
                    409,
                    "This checkpoint is no longer resumable. Reopen the run or make a new plan.",
                )
            steps = [*run["tasks"], run["review"], run["lead"]]
            uncertain = [t for t in steps if t["state"] == "running"]
            if extra != len(uncertain):
                raise HTTPException(
                    409, "Confirm the additional requests for interrupted stages."
                )
            for task in uncertain:
                run.setdefault("abandoned", []).append(
                    {
                        k: task.pop(k)
                        for k in ("started", "compute", "attempt")
                        if k in task
                    }
                )
                task["state"] = "pending"
            run["request_limit"] += extra
            run.pop("message", None)
        run.update(
            state="running",
            launched=time.time(),
            epoch=(prior or 0) + 1,
            pause_after_reads=checkpoint,
            distributed=distribute,
        )

    if not _slots.acquire(blocking=False):
        raise HTTPException(429, "All teams are busy. Try again shortly.")
    try:
        return mutate(ctx, rid, begin)
    except BaseException:
        _slots.release()
