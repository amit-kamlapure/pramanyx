"""The AI Factory — its doors (`pramanyx/training/`): where the organisation's own models are made.

Reads are open to anyone in the organisation: what the model learned from, how it measured, its held-out answers.
Building the training set, fetching the base, training, putting a model in service and withdrawing one are an admin's
(`rbac/policy.py`), and each is refused with why while the organisation does not allow it (`train_own_model`). Asking a
model in service is a run, like asking a question anywhere — and refused to a person who may not see every connection
it learned from.
"""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from pramanyx.evals import benchmark_history, cohort, reliability, studies
from pramanyx.security.authz import caller

router = APIRouter(tags=["ai-factory"])


def _refused(exc: Exception, status: int = 409) -> HTTPException:
    return HTTPException(status_code=status, detail=str(exc))


def require_training_allowed() -> None:
    from pramanyx.orgsettings.allows import WHERE, allows
    if not allows("train_own_model"):
        raise HTTPException(status_code=409, detail=f"the organisation does not allow training its own model — an "
                                                    f"admin allows it in {WHERE}")


def _latest_run() -> Optional[dict]:
    """The newest training run of this organisation: its job, and what the worker has said so far."""
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.org.context import current_org_id
    from pramanyx.training import runs
    org = current_org_id() or "default"
    jobs = [j for j in Ledger.default().jobs_where(kinds=[runs.JOB_KIND], limit=50)
            if (j.get("org_id") or "default") == org]
    if not jobs:
        return None
    job = max(jobs, key=lambda j: j.get("created_at") or "")
    payload = job.get("payload") or {}
    run_id = str(payload.get("run_id") or "")
    events = runs.progress(run_id) if run_id else []
    return {"job_id": job["id"], "state": job.get("state"), "error": job.get("error") or "",
            "created_at": job.get("created_at"), "run_id": run_id, "settings": payload.get("settings") or {},
            "by": payload.get("by") or "", "events": events}


@router.get("/ai-factory")
def get_ai_factory():
    """The AI Factory's overview: whether the organisation allows it, what the install has (training libraries, the
    base, Ollama), the latest training set, the latest run, and every model."""
    from pramanyx.learning import knowledge, store
    from pramanyx.orgsettings.allows import WHERE, allows
    from pramanyx.training import base, runs, serve
    up, version = serve.reachable()
    return {
        "allowed": allows("train_own_model"), "where": WHERE,
        "setup": runs.setup(), "base": base.current(),
        "serving": {"reachable": up, "detail": version, "root": serve.ollama_root()},
        "training_set": {"train": store.get(knowledge.NAME), "held_out": store.get(f"{knowledge.NAME}-held-out")},
        "run": _latest_run(), "models": runs.models(), "defaults": runs.DEFAULTS,
    }


@router.get("/ai-factory/recipes")
def get_recipes():
    """What the AI Factory can make, each saying whether it can be made now and why not when it cannot."""
    from pramanyx.training import recipes
    return {"recipes": recipes.recipes()}


@router.get("/ai-factory/environments")
def get_environments():
    """Each environment: its tasks, how an answer is scored, the pass rate base → best model, and whether teaching by
    reward has anything to learn there."""
    from pramanyx.training import recipes
    return {"environments": recipes.environments(), "reward_band": recipes.REWARD_BAND}


@router.get("/ai-factory/engines")
def get_engines():
    """The engines a run may be given — each by name and whether it is ready here, the run form's dropdown. How a
    model is trained is not said (`training/engines.offered`)."""
    from pramanyx.training import engines
    return {"engines": engines.offered()}


@router.get("/ai-factory/runs")
def get_runs():
    """The organisation's training runs, newest first, each with its loss and its measure."""
    from pramanyx.training import runs
    return {"runs": runs.runs()}


class BaseChoice(BaseModel):
    source: str = Field(description="A Hugging Face repository (owner/name) or a folder on this machine")


@router.post("/ai-factory/base")
def post_base(body: BaseChoice):
    """Fetch the base the organisation's model starts from and record it."""
    from pramanyx.training import base
    require_training_allowed()
    try:
        return base.fetch(body.source, by=caller())
    except base.BaseRefused as exc:
        raise _refused(exc, 422)


@router.post("/ai-factory/training-set")
def post_training_set():
    """Build the training set from what the organisation settled — a new version only when something changed — and
    say what it holds and what it withheld."""
    from pramanyx.learning import knowledge
    require_training_allowed()
    return knowledge.export_knowledge()


@router.get("/ai-factory/training-set/plan")
def get_training_plan():
    """What a build would hold now, and what it would withhold — read from the sources, nothing registered. The page
    reads it so what is left out is said before anyone builds, not only after."""
    from pramanyx.learning import knowledge
    items, withheld = knowledge.collect()
    train, held = knowledge.rows_for(items)
    by_source: dict[str, int] = {}
    for it in items:
        by_source[it.source_kind] = by_source.get(it.source_kind, 0) + 1
    return {"sources": by_source, "rows": {"train": len(train), "held_out": len(held)},
            "connections": sorted({it.connection_id for it in items} - {""}), "withheld": withheld.as_list()}


@router.get("/ai-factory/training-set/rows")
def get_training_rows(half: Literal["train", "held_out"] = "train", kind: str = "", limit: int = 50,
                      offset: int = 0):
    """Rows of the latest training set, each with the source it cites — the corpus, readable before it is used."""
    from pramanyx.learning import knowledge, store
    node = store.get(knowledge.NAME if half == "train" else f"{knowledge.NAME}-held-out")
    if node is None:
        return {"half": half, "total": 0, "rows": [], "state": "none"}
    rows = store.rows_of(node)
    if kind:
        rows = [r for r in rows if (r.get("source") or {}).get("kind") == kind]
    kinds: dict[str, int] = {}
    for r in store.rows_of(node):
        k = str((r.get("source") or {}).get("kind") or "")
        kinds[k] = kinds.get(k, 0) + 1
    limit = max(1, min(int(limit), 500))
    return {"half": half, "version": node.get("version"), "total": len(rows), "kinds": kinds,
            "rows": rows[max(0, int(offset)): max(0, int(offset)) + limit], "state": store.bytes_state(node)}


class TrainChoice(BaseModel):
    engine: Optional[Literal["builtin", "llamafactory"]] = None
    teach_by: Optional[Literal["example", "preference", "reward"]] = None
    method: Optional[Literal["full", "lora"]] = None
    epochs: Optional[int] = None
    learning_rate: Optional[float] = None
    max_seq_len: Optional[int] = None


@router.post("/ai-factory/train")
async def post_train(body: TrainChoice):
    """Train a model on the latest training set: a kernel job, its progress on `GET /ai-factory/runs`."""
    from pramanyx.training import runs
    try:
        return await runs.start(body.model_dump(), by=caller())
    except runs.TrainingRefused as exc:
        raise _refused(exc)


@router.post("/ai-factory/runs/{job_id}/cancel")
def post_cancel(job_id: str):
    """Stop a training run; the worker stops at its next step and nothing is recorded."""
    from pramanyx.kernel.jobs import kernel
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.training import runs
    job = Ledger.default().job_get(job_id)
    if not job or job.get("kind") != runs.JOB_KIND:
        raise HTTPException(status_code=404, detail="no such training run")
    return {"cancelled": kernel().cancel(job_id, reason=f"stopped by {caller() or 'a person'}")}


@router.get("/ai-factory/models/{number}/answers")
def get_answers(number: int):
    """A model's answers to the held-out questions, before training and after, each with the company's answer."""
    from pramanyx.training import runs
    if runs.get_model(number) is None:
        raise HTTPException(status_code=404, detail=f"there is no model {number}")
    return runs.answers(number)


@router.post("/ai-factory/models/{number}/publish")
def post_publish(number: int):
    """Put a model in service — served through Ollama, asked here, pickable as a model."""
    from pramanyx.training import runs, serve
    require_training_allowed()
    try:
        return runs.publish(number, by=caller())
    except runs.TrainingRefused as exc:
        raise _refused(exc)
    except serve.ServingUnavailable as exc:
        raise _refused(exc, 503)


class WithdrawBody(BaseModel):
    why: str = ""


@router.post("/ai-factory/models/{number}/withdraw")
def post_withdraw(number: int, body: WithdrawBody):
    """Withdraw a model: out of service, its record and its measure kept."""
    from pramanyx.training import runs
    try:
        return runs.withdraw(number, by=caller(), why=body.why)
    except runs.TrainingRefused as exc:
        raise _refused(exc)


class AskBody(BaseModel):
    question: str


@router.post("/ai-factory/models/{number}/ask")
def post_ask(number: int, body: AskBody):
    """Ask a model in service one question."""
    from pramanyx.training import runs, serve
    try:
        return runs.ask(number, body.question)
    except PermissionError as exc:
        raise _refused(exc, 403)
    except runs.TrainingRefused as exc:
        raise _refused(exc)
    except serve.ServingUnavailable as exc:
        raise _refused(exc, 503)


def reliability_access(request: Request):
    from pramanyx.routers.profiles import allowed_tools

    reader = benchmark_history.access(request)
    if not reader.traces or "ai-factory" not in allowed_tools(request):
        raise HTTPException(403, "AI Factory administration is required in this workspace and profile.")
    return reader


@router.post("/ai-factory/reliability/check")
def check_cohort(request: Request, body: cohort.Cohort):
    reliability_access(request)
    return cohort.inspect(body)[0]


@router.post("/ai-factory/reliability/run")
def run_cohort(request: Request, body: cohort.Trial):
    reader = reliability_access(request)
    require_training_allowed()
    return reliability.run(reader, body)


@router.post("/ai-factory/reliability/verify")
def verify_cohort(request: Request, body: reliability.Claim):
    return reliability.verify(reliability_access(request), body)


@router.post("/ai-factory/studies")
def start_study(request: Request, body: studies.Forecast | studies.Prompts):
    return studies.run(reliability_access(request), body, require_training_allowed)


@router.get("/ai-factory/studies")
def recent_studies(request: Request):
    return studies.recent(reliability_access(request))


@router.get("/ai-factory/studies/{study_id}")
def get_study(request: Request, study_id: str):
    return studies.read(reliability_access(request), study_id)
