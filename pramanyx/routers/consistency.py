"""Wave N1 — the answer-consistency review surface.

Three routes over :mod:`pramanyx.semantic.answer_divergence`: what has been answered more than
one way, what that costs when the variants are actually executed, and a human's decision about
which one is right.

Detection is a pure read over receipts the platform already stores. The one write is a person's: which answer is
right (`POST /consistency/pin`), opened from Semantic Layer ▸ Review's "Settle it" (2026-11-17) — never an agent's,
and recorded under the person who decided.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from pramanyx.security.authz import connection_owner_guard


#: DATA-06 — every connection a door of this router names belongs to the caller's org (identity on).
router = APIRouter(tags=["consistency"], dependencies=[Depends(connection_owner_guard)])




class PinIn(BaseModel):
    connection_id: str
    question: str
    sql: str
    tables: list[str] = Field(default_factory=list)
    note: str = ""


@router.get("/consistency/summary")
def consistency_summary(connection_id: str, limit: int = 2000):
    """Headline counts — whether inconsistent answers are a problem on this connection."""
    from pramanyx.semantic.answer_divergence import summary
    return summary(connection_id, limit=limit)


@router.get("/consistency/divergences")
def list_divergences(connection_id: str, limit: int = 2000,
                     include_exploratory: bool = False,
                     include_settled: bool = False):
    """Recurring questions answered more than one way, most-contested first.

    ``include_exploratory`` adds questions where every run produced a unique query. They are
    excluded by default: those are being explored rather than decided, and asking a reviewer
    to pin one of fifteen one-off queries is asking the wrong question.
    """
    from pramanyx.semantic.answer_divergence import detect
    divs = detect(connection_id, limit=limit,
                  include_exploratory=include_exploratory,
                  include_settled=include_settled)
    return {"connection_id": connection_id, "count": len(divs),
            "divergences": [d.to_dict() for d in divs]}


@router.get("/consistency/impact")
def divergence_impact(connection_id: str, question_key: str, max_variants: int = 4):
    """Execute one divergence's variants read-only and report whether they actually disagree.

    Separate from the listing on purpose: the listing is free, this costs one bounded query
    per variant. Text over-reports disagreement — on the reference connection 34 textually
    contested questions became 12 genuinely divergent ones — so this is the step that turns
    "the SQL differs" into a number somebody can act on.
    """
    from pramanyx.semantic.answer_divergence import detect, measure_impact
    divs = detect(connection_id, include_exploratory=True, include_settled=True)
    match = next((d for d in divs if d.question_key == question_key), None)
    if match is None:
        raise HTTPException(status_code=404, detail="No such divergence on this connection")
    return {"divergence": match.to_dict(),
            "impact": measure_impact(match, connection_id,
                                     max_variants=max_variants).to_dict()}


@router.post("/consistency/pin")
def pin_answer(body: PinIn, request: Request):
    """Record which variant is correct. The warrant becomes "a person decided" — the person signed in, never an agent."""
    from pramanyx.rbac.agent_gate import is_agent_request
    from pramanyx.security.authz import acting_person, get_principal
    from pramanyx.semantic.answer_divergence import pin
    if is_agent_request(request):
        raise HTTPException(status_code=403, detail="Which answer is right is a person's decision; an agent does not pin.")
    tq = pin(body.connection_id, body.question, body.sql,
             tables=body.tables, note=body.note, by=acting_person(get_principal(request)))
    return {"pinned": tq.model_dump()}


#: The last confirmed run per connection, kept in the ledger's key-value store: what `GET` reads.
CONFIRMED_STORE = "consistency_confirmed"


class ConfirmIn(BaseModel):
    connection_id: str
    max_questions: int = Field(default=25, ge=1, le=100)
    limit: int = Field(default=2000, ge=1, le=20000)


def _confirmed_key(connection_id: str) -> str:
    from pramanyx.org.context import current_org_id
    return f"{current_org_id() or ''}:{connection_id}"


def _run_confirmed(connection_id: str, max_questions: int, limit: int, key: str) -> None:
    """Run every variant of the contested questions on the warehouse and keep the result. A failure is kept too,
    as a failure: the read then says the last run did not finish, and why."""
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.semantic.answer_divergence import confirmed
    from pramanyx.util.time import now_iso_z
    try:
        pairs = confirmed(connection_id, limit=limit, max_questions=max_questions)
        kept = {"connection_id": connection_id, "ran_at": now_iso_z(), "ok": True, "count": len(pairs),
                "max_questions": max_questions,
                "confirmed": [{"divergence": d.to_dict(), "impact": i.to_dict()} for d, i in pairs]}
    except Exception as exc:  # noqa: BLE001 — said on the read, and the job is marked failed by the re-raise
        Ledger.default().kv_put(CONFIRMED_STORE, key, {
            "connection_id": connection_id, "ran_at": now_iso_z(), "ok": False, "count": 0,
            "max_questions": max_questions, "confirmed": [], "error": f"{type(exc).__name__}: {exc}"[:500]})
        raise
    Ledger.default().kv_put(CONFIRMED_STORE, key, kept, max_entries=500)


@router.post("/consistency/confirmed", status_code=202)
async def run_confirmed_divergences(body: ConfirmIn):
    """Start the expensive-but-honest check as a job: detection plus execution, every variant of up to
    ``max_questions`` contested questions run on the warehouse. It answers at once with the job; the result is
    read with ``GET /consistency/confirmed`` when the job has finished. One run per connection at a time.

    A POST because it runs warehouse queries — it was a GET that ran up to 25 questions' variants (142 s on
    BigQuery, audit 2026-12-08), which a prefetch, a crawler or a retry could start by reading a link."""
    import asyncio

    from pramanyx.kernel.jobs import kernel
    key = _confirmed_key(body.connection_id)

    async def _job():
        return await asyncio.get_running_loop().run_in_executor(
            None, lambda: _run_confirmed(body.connection_id, body.max_questions, body.limit, key))

    job_id = await kernel().submit(
        "consistency_confirm", _job, conn_id=body.connection_id,
        idempotency_key=f"consistency_confirm:{key}",
        payload={"max_questions": body.max_questions})
    return {"submitted": True, "job_id": job_id, "connection_id": body.connection_id}


@router.get("/consistency/confirmed")
def confirmed_divergences(connection_id: str):
    """The last confirmed run on this connection — only divergences whose variants genuinely returned different
    data, ranked by the gap between the answers. A read: it runs nothing. Before any run, ``ran_at`` is null and
    it says so rather than answering an empty list that would read as "nothing disagrees"."""
    from pramanyx.kernel.ledger import Ledger
    kept = Ledger.default().kv_get(CONFIRMED_STORE, _confirmed_key(connection_id), None)
    if not kept:
        return {"connection_id": connection_id, "ran_at": None, "ok": None, "count": 0, "confirmed": [],
                "note": "Not checked yet on this connection. Start a check with POST /consistency/confirmed."}
    return kept


__all__ = ["router"]
