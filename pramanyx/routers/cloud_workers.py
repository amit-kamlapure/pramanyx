"""Personal worker queue. Agents cannot leave behind delegated executions."""
from __future__ import annotations

from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from pramanyx.cloud.releases import production
from pramanyx.cloud_workers import queue, runner, workload
from pramanyx.cloud_workers.studio import Change as StudioChange, canvas_receipt, studio
from pramanyx.rbac.agent_gate import is_agent_request
from pramanyx.rbac.deps import gate_permission
from pramanyx.routers.admin import require_deployment_admin
from pramanyx.security.authz import connection_owner_guard, get_principal, local_operator
from pramanyx.security.exposure import on_this_machine
from pramanyx.security.service_principals import headers_present

router = APIRouter(
    prefix="/cloud-workers/{conn_id}",
    tags=["Metric workers"],
    lifespan=runner.lifespan,
    dependencies=[Depends(connection_owner_guard), *(gate_permission(p) for p in workload.PERMISSIONS)],
    responses={403: {"description": "Personal read, run and write access required."},
               404: {"description": "Connection or job unavailable in this workspace."},
               409: {"description": "Job, plan or submission changed. Refresh before retrying."}},
)


class WorkerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    plan: str = Field(pattern=r"^[a-f0-9]{64}$")
    samples: int = Field(ge=1, le=5, strict=True)
    seconds: int = Field(ge=10, le=90, strict=True)
    retries: int = Field(ge=0, le=3, strict=True)
    read_limit: int | None = Field(default=None, ge=0, le=20, strict=True)
    limit_micros: int | None = Field(default=None, ge=0, le=2_000_000_000, strict=True)


class WorkerCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    command: Literal["pause", "takeover", "step", "resume", "handoff", "stop", "revoke"]
    revision: int = Field(ge=1, strict=True)


class WorkerGrant(BaseModel):
    action: str
    recipient: str
    evidence: str
    reads: int
    read_limit: int
    spent_micros: int
    limit_micros: int | None
    revoked: bool


class WorkerPlan(BaseModel):
    id: str
    label: str
    dataset: str
    version: int
    unit: str


class WorkerEvent(BaseModel):
    at: int
    attempt: int
    worker: str | None
    status: str
    message: str
    actor: str | None = None


class WorkerSample(BaseModel):
    at: int
    attempt: int
    value: str


class WorkerJob(BaseModel):
    id: str
    created: int
    status: str
    attempt: int
    charged: int
    worker: str | None
    due: int | None
    deadline: int | None
    heartbeat: int | None
    spec: WorkerRequest
    events: list[WorkerEvent]
    samples: list[WorkerSample]
    withheld: bool
    revision: int
    retried: int = 0
    single: bool = False
    grant: WorkerGrant | None = None


class WorkerPresence(BaseModel):
    id: str
    seen: int
    until: int | None
    running: bool


class WorkerDrain(BaseModel):
    worker: str
    until: int


class LocalWorkerStatus(BaseModel):
    running: int


class WorkerBoard(BaseModel):
    now: int
    online: int
    workers: list[WorkerPresence]
    can_drain: bool
    maintenance_seconds: int
    local_workers: int | None
    shared: bool
    used: int
    hourly: int
    lease: int
    heartbeat: int
    interval: int
    unit_micros: int
    daily_cents: int
    daily_reads: int
    plans: list[WorkerPlan]
    jobs: list[WorkerJob]


class WorkerReceipt(BaseModel):
    id: str


def _identity(request: Request, conn_id: str):
    if is_agent_request(request) or headers_present(request):
        raise HTTPException(403, "Use a personal session to access worker jobs.")
    return workload.authority(conn_id, get_principal(request))


def waiting_checks(request, scope):
    """Join private failures after the shared Inbox cache. Reauthorize only affected sources."""
    from datetime import datetime, timezone

    from pramanyx.org.context import current_actor, current_org_id
    from pramanyx.record.needs_you_pages import row
    from pramanyx.routers.profiles import allowed_tools
    from pramanyx.workspace.context import current_workspace_id

    workspace = current_workspace_id()
    if not scope.connections or (workspace and scope.workspace_id and workspace != scope.workspace_id):
        return []
    owners = {workload.owner(dict(org=current_org_id(), person=current_actor(), workspace=workspace,
                                  connection=cid)): cid for cid in scope.connections}
    pending = queue.attention(owners)
    if not pending or "schedules" not in allowed_tools(request, scope.workspace_id or ""):
        return []
    visible = set()
    for cid in {item[0] for item in pending}:
        try:
            if owners.get(workload.owner(_identity(request, cid))) == cid:
                visible.add(cid)
        except HTTPException as exc:
            if exc.status_code not in (401, 403, 404):
                raise
    rows = []
    for cid, identifier, status, at in sorted(pending, key=lambda item: -item[3]):
        if cid not in visible:
            continue
        item = row("metric_check", identifier, f"Metric check {status.lower()} · {scope.connections[cid]} · {identifier[:6]}",
                   tab="schedules", layer="checks", conn=cid, id=identifier, connection_id=cid,
                   since=datetime.fromtimestamp(at, timezone.utc).isoformat(),
                   detail="Review the attempt and retry options." if status == "Failed" else
                   "Review the limits and access before starting another check.")
        rows.append(dict(item, key=f"metric_check:{identifier}", lane="alerts", connection_name=scope.connections[cid]))
    return rows


def _local_owner(request, auth):
    if (get_principal(request) is not None or auth["verified_by"] != "sign-in off"
            or auth["person"] != local_operator() or not request.client
            or not on_this_machine(request.client.host) or not on_this_machine(request.url.hostname)):
        return False
    origin = request.headers.get("origin")
    if origin is not None:
        try:
            parsed = urlsplit(origin)
            if parsed.scheme not in ("http", "https") or not on_this_machine(parsed.hostname):
                return False
        except ValueError:
            return False
    return True


def _local_pool(request, auth):
    if _local_owner(request, auth) and runner.local_development():
        return getattr(request.state, "metric_workers", None)
    return None


@router.get("", operation_id="get_cloud_worker_board", response_model=WorkerBoard)
def board(request: Request, response: Response, auth: dict = Depends(_identity)):
    response.headers["Cache-Control"] = "private, no-store"
    plans = workload.plans(auth)
    try:
        require_deployment_admin(request, response)
        admin = get_principal(request) is not None or _local_owner(request, auth)
    except HTTPException as exc:
        if exc.status_code != 403:
            raise
        admin = False
    data = queue.dashboard(workload.owner(auth), auth, admin=admin)
    pool = _local_pool(request, auth) if admin else None
    data["local_workers"] = pool.running() if pool else None
    data["interval"] = queue.SAMPLE_INTERVAL
    limits = production()
    for field in ("unit_micros", "daily_cents", "daily_reads"):
        data[field] = limits.get(field, 0)
    data["plans"] = []
    for identifier, plan in plans.items():
        binding = plan.explain()
        data["plans"].append(dict(id=identifier, label=binding["label"] or binding["metric"],
                                  dataset=binding["schema"], version=binding["version"] or 0,
                                  unit=binding["unit"] or ""))
    for job in data["jobs"]:
        job["revision"] = len(job["events"])
        job.pop("owner")
        job.pop("tenant")
        job["withheld"] = job.pop("auth") != auth or job["spec"]["plan"] not in plans
        if job["withheld"]:
            job["samples"] = []
    return data


@router.post("/local/start", operation_id="start_local_metric_workers",
             response_model=LocalWorkerStatus, dependencies=[Depends(require_deployment_admin)])
def start_local(request: Request, auth: dict = Depends(_identity)):
    """Start exactly two queue consumers in this local development API."""
    pool = _local_pool(request, auth)
    if pool is None:
        raise HTTPException(403, "Only the local owner can start development workers with schedulers disabled.")
    return {"running": pool.start(local_owner=(auth["org"], auth["person"]))}


@router.post("/workers/{worker}/drain", operation_id="drain_cloud_metric_worker",
             response_model=WorkerDrain, dependencies=[Depends(require_deployment_admin)])
def drain(request: Request, worker: str = Path(pattern=r"^[a-f0-9]{32}$"), auth: dict = Depends(_identity)):
    """Stop claims and heartbeats for one worker for 90 seconds across the installation."""
    if get_principal(request) is None and not _local_owner(request, auth):
        raise HTTPException(403, "Worker maintenance requires the local owner.")
    return {"worker": worker, "until": queue.drain(worker, auth)}


@router.post("/jobs", operation_id="submit_cloud_metric_job", response_model=WorkerReceipt,
             responses={429: {"description": "Queue or hourly attempt budget exhausted."}})
def submit(body: WorkerRequest, auth: dict = Depends(_identity)):
    if body.seconds < 10 + queue.SAMPLE_INTERVAL * (body.samples - 1):
        raise HTTPException(422, "Allow time for the sampling intervals plus at least ten seconds.")
    workload.require_plan(auth, body.plan)
    maximum = body.samples * (body.retries + 1)
    if body.read_limit is not None and body.read_limit > maximum:
        raise HTTPException(422, "The read limit exceeds the maximum for this series.")
    return {"id": queue.submit(workload.owner(auth), auth, body.model_dump(exclude_none=True),
                               unit_micros=production().get("unit_micros", 0))}


@router.post("/jobs/{identifier}/control", operation_id="control_metric_session", response_model=WorkerReceipt)
def control(identifier: str, body: WorkerCommand, auth: dict = Depends(_identity)):
    queue.control(workload.owner(auth), auth, identifier, body.command, body.revision)
    return {"id": identifier}


@router.post("/jobs/{identifier}/cancel", operation_id="cancel_cloud_metric_job", response_model=WorkerReceipt)
def cancel(identifier: str, auth: dict = Depends(_identity)):
    queue.cancel(workload.owner(auth), identifier)
    return {"id": identifier}


def _studio_scope(request: Request, response: Response, auth: dict = Depends(_identity)):
    from pramanyx.dashboards.home import person_of
    from pramanyx.routers.profiles import allowed_tools

    response.headers["Cache-Control"] = "private, no-store"
    return dict(auth=auth, person=person_of(request), tools=allowed_tools(request, auth["workspace"]),
                local=_local_owner(request, auth))


@router.get("/jobs/{identifier}/studio", operation_id="get_worker_studio")
def get_worker_studio(identifier: str, scope=Depends(_studio_scope)) -> dict:
    return studio(identifier=identifier, **scope)


@router.post("/jobs/{identifier}/studio", operation_id="change_worker_studio")
def change_worker_studio(identifier: str, body: StudioChange, scope=Depends(_studio_scope)) -> dict:
    return studio(identifier=identifier, body=body, **scope)


@router.post("/canvas-receipt", operation_id="read_worker_canvas_receipt")
def read_worker_canvas_receipt(args: dict, scope=Depends(_studio_scope)) -> dict:
    return canvas_receipt(scope["auth"], scope["tools"], args)


def _scale_scope(request: Request, scope=Depends(_studio_scope), _admin=Depends(require_deployment_admin)):
    if not scope["local"] or not runner.local_development():
        raise HTTPException(403, "Scale trials require the local owner with schedulers disabled.")
    return dict(auth=scope["auth"], tools=scope["tools"])


@router.get("/jobs/{identifier}/scale", operation_id="get_worker_scale_trial")
def get_worker_scale_trial(identifier: str, scope=Depends(_scale_scope)) -> dict:
    from pramanyx.cloud_workers.scale import trial

    return trial(identifier=identifier, **scope)


@router.post("/jobs/{identifier}/scale", operation_id="run_worker_scale_trial")
def run_worker_scale_trial(identifier: str, scope=Depends(_scale_scope)) -> dict:
    from pramanyx.cloud_workers.scale import trial

    return trial(identifier=identifier, run=True, **scope)
