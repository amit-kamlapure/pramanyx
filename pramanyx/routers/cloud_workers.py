"""Personal worker queue. Agents cannot leave behind delegated executions."""
from __future__ import annotations

from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from pramanyx.cloud.releases import production
from pramanyx.cloud_workers import queue, runner, workload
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
    return {"id": queue.submit(workload.owner(auth), auth, body.model_dump())}


@router.post("/jobs/{identifier}/cancel", operation_id="cancel_cloud_metric_job", response_model=WorkerReceipt)
def cancel(identifier: str, auth: dict = Depends(_identity)):
    queue.cancel(workload.owner(auth), identifier)
    return {"id": identifier}
