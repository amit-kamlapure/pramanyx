"""Per-run compute metering — what an answer actually *cost* to produce.

A single accumulator lives in a contextvar; the LLM funnel
(:func:`pramanyx.llm.provider.LLMProvider._complete_on`) and the warehouse execute
chokepoint (:func:`pramanyx.db.connection.security_post`) add to it; it is flushed
onto the job row (:mod:`pramanyx.kernel.jobs`) and stamped into the answer artifact
so it surfaces in the Trust Receipt and the Fleet view.

Design contract:
- **No-op when no run is active.** ``record_*`` return immediately if nothing
  called :func:`start` / :func:`metered` in the current context, so ordinary
  (un-metered) code paths are completely unaffected.
- **Fail-open, always.** Metering must never break an answer; failures route
  through :func:`pramanyx.kernel.errors.tolerate` (the sanctioned swallow — no new
  silent-swallow ratchet debt).
- **Honest compute, not money.** We meter tokens · calls · queries · rows · time —
  signals that are always available and true. A dollar figure would require a
  per-model price table (local models are ~free, prices drift) and is deliberately
  left to a later step.

Crossing threads: ``record_*`` run in worker threads (LLM/SQL go through
``run_in_executor`` / ad-hoc pools). :class:`pramanyx.kernel.concurrency.ContextThreadPoolExecutor`
propagates this contextvar into those threads.
"""

from __future__ import annotations

import contextvars
import threading
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from typing import Iterator, Optional


@dataclass
class LearningSignals:
    """Closed-loop learning events attributed to one run — the per-run Learning Receipt (Wave 1 · E4).

    These are RUNTIME events that occur within the answering run (a resolution settled on a clarify
    resume); the receipt combines them with receipt-time read-backs (readings
    reused / corrections) — see ``pramanyx/agent/learning_receipt.py``. (Clarifications-asked is deliberately
    NOT here: the asking turn pauses without a receipt and resumes as a fresh run, so it needs cross-turn
    state to surface honestly — a follow-up.)"""

    resolutions_crystallized: int = 0     # a resolution settled by the user/a reviewer this run


@dataclass
class RunMetrics:
    """Accumulated compute for one run (one investigation / exploration / answer)."""

    org_id: str = ""  # tenant this run is billed to; stamped at register_job
    llm_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    query_count: int = 0
    #: Distinct queries this run ISSUED, by normalised SQL. The gap between this and
    #: `query_count` is the 4.3 pre-check's real measure: how much of a run is spent
    #: re-asking something it already knows. Counting artifacts instead would measure
    #: what SURVIVED into the final state, which is a different and much smaller number.
    distinct_queries: int = 0
    rows_returned: int = 0
    llm_ms: float = 0.0
    query_ms: float = 0.0
    learning: LearningSignals = field(default_factory=LearningSignals)
    activations: list = field(default_factory=list)   # self-gating guards that fired this run (E3)
    #: Normalised-SQL fingerprints seen, backing `distinct_queries`. Excluded from
    #: `to_dict` (below) so the Trust Receipt's cost blob stays byte-identical — this is
    #: an instrument, not a billed quantity.
    _sql_seen: set = field(default_factory=set, repr=False, compare=False)
    #: The models that ANSWERED this run's calls, ``(backend, model) → {"calls", "role", "fallback_of"}`` — what the
    #: answer's receipt names (`answered_by`). Not a billed quantity, so it leaves `to_dict` as `_sql_seen` does.
    _models: dict = field(default_factory=dict, repr=False, compare=False)

    def to_dict(self) -> dict:
        # The COST view — learning signals and capability activations ride the same run accumulator but
        # are separate surfaces (the Learning / Activation Receipts), so the cost blob stamped on the
        # Trust Receipt stays byte-identical.
        d = asdict(self)
        d.pop("learning", None)
        d.pop("activations", None)
        # The 4.3 instrument is NOT a billed quantity, and `_sql_seen` is a set that no
        # JSON encoder accepts. Both leave here so the receipt's cost blob is unchanged
        # by their existence — read `distinct_queries` off the live RunMetrics instead.
        d.pop("_sql_seen", None)
        d.pop("_models", None)
        d.pop("distinct_queries", None)
        return d


_current: contextvars.ContextVar[Optional[RunMetrics]] = contextvars.ContextVar(
    "pramanyx_run_metrics", default=None
)
# record_* run from parallel worker threads sharing one RunMetrics object; guard
# the read-modify-write so a rare interleave can't drop an increment.
_lock = threading.Lock()


def start() -> "contextvars.Token[Optional[RunMetrics]]":
    """Begin a metered run in the current context; returns a token for :func:`reset`."""
    return _current.set(RunMetrics())


def reset(token: "contextvars.Token[Optional[RunMetrics]]") -> None:
    try:
        _current.reset(token)
    except Exception as exc:  # reset across contexts is best-effort
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "metering reset", counter="metering")


def current() -> Optional[RunMetrics]:
    return _current.get()


def snapshot() -> Optional[dict]:
    """The current run's metrics as a plain dict, or ``None`` if no run is active."""
    m = _current.get()
    return m.to_dict() if m is not None else None


def record_llm(prompt_tokens: int = 0, completion_tokens: int = 0, ms: float = 0.0) -> None:
    """Attribute one LLM completion (tokens + wall-time) to the active run. No-op if none."""
    m = _current.get()
    if m is None:
        return
    try:
        with _lock:
            m.llm_calls += 1
            m.prompt_tokens += int(prompt_tokens or 0)
            m.completion_tokens += int(completion_tokens or 0)
            m.total_tokens = m.prompt_tokens + m.completion_tokens
            m.llm_ms += float(ms or 0.0)
    except Exception as exc:  # never let metering break a completion
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "llm metering", counter="metering")


def record_model(backend: str, model: str, role: str = "", fallback_of: Optional[dict] = None,
                 *, release: Optional[dict] = None) -> None:
    """Note the model that answered one call of the active run — and, when it stood in for another binding, which one
    and why (the provider's own hop: ``{"backend", "model", "why"}``). No-op when no run is active."""
    m = _current.get()
    if m is None or not model:
        return
    try:
        with _lock:
            row = m._models.setdefault((str(backend or ""), str(model)), {"calls": 0, "role": str(role or ""),
                                                                           "fallback_of": None})
            if not row["calls"]:
                row["release"] = release
            elif row.get("release") != release:
                row["release"] = None  # No single version can account for these calls.
            row["calls"] += 1
            if fallback_of and not row["fallback_of"]:
                row["fallback_of"] = {k: str(fallback_of.get(k) or "") for k in ("backend", "model", "why")}
    except Exception as exc:  # never let metering break a completion
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "model metering", counter="metering")


def answered_by() -> Optional[dict]:
    """The model that actually answered the active run — the one that answered most of its calls — as the receipt
    carries it: ``{"role", "id", "backend", "fallback", "primary"?, "why"?, "said"}``. ``fallback`` is true when ANY call
    of the run was answered by a binding standing in for the configured one, and ``primary`` names the one that did not
    respond. None when no run is active or no call was answered (an answer served from the cache, a governed
    statement no model wrote) — the caller says what it knows instead, never a guess. (The 2026-12-08 audit: a receipt
    read the configured model on an answer the fallback had written.)"""
    m = _current.get()
    if m is None:
        return None
    with _lock:
        rows = [(k, dict(v)) for k, v in m._models.items()]
    if not rows:
        return None
    stood_in = [(k, v) for k, v in rows if v.get("fallback_of")]
    (backend, model), row = max(stood_in or rows, key=lambda kv: kv[1]["calls"])
    out: dict = {"role": row.get("role") or "coder", "id": model, "backend": backend, "fallback": bool(stood_in)}
    if row.get("release"):
        out["release"] = row["release"]
    if stood_in:
        of = row["fallback_of"]
        out["primary"] = {"backend": of.get("backend", ""), "id": of.get("model", "")}
        out["why"] = of.get("why", "")
        if len(rows) > len(stood_in):
            out["in_part"] = True                       # some calls were answered by the configured model
    out["said"] = answered_by_said(out)
    return out


def answered_by_said(model: Optional[dict]) -> str:
    """The one sentence that names the model behind an answer, the same on every door: "Answered by <model>", and for a
    stand-in "… — the fallback; <primary> did not respond". "" when the model is not known."""
    mid = str((model or {}).get("id") or "").strip()
    if not mid:
        return ""
    if not (model or {}).get("fallback"):
        return f"Answered by {mid}."
    primary = str(((model or {}).get("primary") or {}).get("id") or "").strip() or "the main model"
    why = {"quota_cooldown": "is out of its allowance", "quota_exhausted": "is out of its allowance",
           "rate_limited": "was over its rate limit"}.get(str((model or {}).get("why") or ""), "did not respond")
    part = " for part of it" if (model or {}).get("in_part") else ""
    return f"Answered by {mid} — the fallback{part}; {primary} {why}."


def record_query(rows: int = 0, ms: float = 0.0, sql: str = "") -> None:
    """Attribute one warehouse query (rows returned + wall-time) to the active run. No-op if none.

    ``sql`` is optional and used only for `distinct_queries` — normalised on whitespace
    and case, never stored, so this cannot become a second copy of the query log.
    """
    m = _current.get()
    if m is None:
        return
    try:
        with _lock:
            m.query_count += 1
            if sql and sql.strip():
                m._sql_seen.add(" ".join(sql.split()).lower())
                m.distinct_queries = len(m._sql_seen)
            m.rows_returned += int(rows or 0)
            m.query_ms += float(ms or 0.0)
    except Exception as exc:  # never let metering break a query
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "query metering", counter="metering")


def record_learning(**deltas: int) -> None:
    """Attribute closed-loop learning events to the active run (fields of ``LearningSignals``:
    ``resolutions_crystallized``). No-op when no run is active
    (background/seed calls) or a delta names an unknown field — cheap and fail-safe, so touchpoints call
    it unconditionally."""
    m = _current.get()
    if m is None:
        return
    try:
        with _lock:
            for k, v in deltas.items():
                if hasattr(m.learning, k):
                    setattr(m.learning, k, getattr(m.learning, k) + int(v or 0))
    except Exception as exc:  # never let a learning-signal count break the answer path
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "learning-signal metering", counter="metering.learning")


def learning_snapshot() -> Optional[dict]:
    """The active run's learning signals as a plain dict, or ``None`` if no run is active."""
    m = _current.get()
    return asdict(m.learning) if m is not None else None


def record_activation(capability: str) -> None:
    """Note that a self-gating capability FIRED on the active run (its deterministic trigger held) — the
    per-run Activation Receipt (Wave 1 · E3). No-op when no run is active. The human 'why' is looked up
    from ``kernel/flags.CAPABILITY_TRIGGER`` at receipt-build time, so touchpoints pass only the name."""
    m = _current.get()
    if m is None or not capability:
        return
    try:
        with _lock:
            m.activations.append(capability)
    except Exception as exc:  # never let a receipt count break a guard
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "activation metering", counter="metering.activation")


def activations_snapshot() -> Optional[list]:
    """The active run's capability activations (a list of names, one per firing), or ``None`` if no run."""
    m = _current.get()
    return list(m.activations) if m is not None else None


# A run's live metrics, also reachable by job_id — so the kernel heartbeat (a
# separate task, which can't see the job task's contextvar) can enforce budgets.
#
# ⚠️ Process-local BY CONTRACT, and the budget path must never assume otherwise.
# This registry is the handoff between a job and its supervisor, and it only works
# while the two share a process — exactly the assumption the durable-execution plan
# removes (docs/VERCEL_PLATFORM_DESIGN_2026-08-05.md §2). When they split, a
# supervisor-side lookup misses, and a miss reads as "no spend": budgets silently
# stop being enforced behind healthy heartbeats. The cross-process story is
# therefore flush + rehydrate — the heartbeat persists `snapshot_for_job` onto the
# job row it already updates, and readers rebuild via `from_snapshot` when this
# registry misses (kernel/jobs.py owns that fallback, because it owns the ledger).
_by_job: dict[str, RunMetrics] = {}


def register_job(job_id: str) -> None:
    """Expose the current run's metrics under `job_id` for cross-task budget reads.
    Stamps the run's tenant from the current Org context so per-run compute is
    tenant-keyed alongside the job/receipt rows."""
    m = _current.get()
    if m is not None:
        from pramanyx.org.context import current_org_id
        if not m.org_id:
            m.org_id = current_org_id()
        with _lock:
            _by_job[job_id] = m


def unregister_job(job_id: str) -> None:
    with _lock:
        _by_job.pop(job_id, None)


def metrics_for_job(job_id: str) -> Optional[RunMetrics]:
    """The LIVE accumulator for a job registered in THIS process, or None.

    None does not mean "no spend" — the job may be running in another process (see
    the registry note above). Budget readers must fall back to the flushed job-row
    snapshot rather than treating a miss as zero."""
    return _by_job.get(job_id)


def snapshot_for_job(job_id: str) -> Optional[dict]:
    """A consistent point-in-time dict of a registered job's live metrics, or None.

    The write side of the cross-process story: the heartbeat flushes this onto the
    job row alongside `heartbeat_at`. Registry-only on purpose — flushing a value
    that was itself read back from the ledger would launder staleness into freshness.
    Taken under the lock so a concurrent `record_*` can't tear the totals."""
    with _lock:
        m = _by_job.get(job_id)
        return m.to_dict() if m is not None else None


def from_snapshot(snap: dict) -> Optional[RunMetrics]:
    """Rebuild a read-only RunMetrics view from a flushed job-row snapshot.

    The read side of the cross-process story. Unknown keys are ignored so an old
    snapshot survives a field addition; a malformed one yields None (fail-open,
    like everything here — but the CALLER decides what None means, and for budget
    enforcement it must mean "check what you can", not "under budget")."""
    if not isinstance(snap, dict):
        return None
    try:
        # Coerce each scalar to its field's type rather than trusting the snapshot: a
        # dataclass constructor accepts anything, and a non-numeric total_tokens would
        # defer the failure into the SUPERVISOR's comparison (`m.total_tokens > budget`)
        # — an uncaught raise there kills the heartbeat task, which is a worse outcome
        # than the missing metric it started from. A snapshot that won't coerce is a
        # snapshot that can't be trusted; None, and the time budget still enforces.
        kinds = {"org_id": str, "llm_calls": int, "prompt_tokens": int, "completion_tokens": int,
                 "total_tokens": int, "query_count": int, "rows_returned": int,
                 "llm_ms": float, "query_ms": float}
        return RunMetrics(**{k: kinds[k](snap[k]) for k in kinds if k in snap})
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "metrics snapshot rehydrate is fail-open; caller falls back", counter="metering")
        return None


# ── In-context budget enforcement (the synchronous path) ─────────────────────
# Kernel jobs enforce budgets from the heartbeat (kernel/jobs.py). The synchronous
# chat/insight path has no heartbeat, so it arms a budget in-context and checks it
# at the LLM funnel. BudgetExceeded is a BaseException so it unwinds past the
# answer path's fail-open `except Exception` (the same reliability trick that makes
# the kernel's cancel work) — the stream wrapper catches it and ends cleanly.

class BudgetExceeded(BaseException):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


@dataclass
class _BudgetCtx:
    token_budget: Optional[int]
    time_budget_s: Optional[int]
    t0: float


_budget: contextvars.ContextVar[Optional[_BudgetCtx]] = contextvars.ContextVar(
    "pramanyx_run_budget", default=None
)


def set_budget(token_budget: Optional[int], time_budget_s: Optional[int]) -> "contextvars.Token":
    """Arm an in-context budget for the current run; returns a token for clear_budget."""
    import time as _time
    return _budget.set(_BudgetCtx(token_budget, time_budget_s, _time.monotonic()))


def clear_budget(token: "contextvars.Token") -> None:
    try:
        _budget.reset(token)
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "metering budget clear", counter="metering")


def current_budget() -> Optional[tuple]:
    """The armed in-context budget as ``(token_budget, time_budget_s)``, or None.

    Public because a second budget-setter has to be able to see the first one: an agent
    guardrail arming its own cap must take the most-restrictive of the two, not silently
    replace whatever the run already had (`govern.guardrails.arm_run_cap`).
    """
    b = _budget.get()
    return None if b is None else (b.token_budget, b.time_budget_s)


def time_left() -> Optional[tuple[float, float]]:
    """``(seconds left, the time budget)`` of the armed in-context budget, or None when no time budget is armed. Read by
    a run that would rather write up what it has than be stopped mid-step (`agent/analyst`, 2026-12-08: a deep run on
    a slow model was stopped at 1800 s with 16 queries run and nothing written)."""
    b = _budget.get()
    if b is None or not b.time_budget_s:
        return None
    import time as _time
    return float(b.time_budget_s) - (_time.monotonic() - b.t0), float(b.time_budget_s)


def check_budget() -> None:
    """Raise BudgetExceeded if the active run is over its in-context budget. No-op
    when no budget is armed. Armed by the ask stream (the Responder's budget) and by
    `JobKernel._run` (the job's own governance — the same numbers its heartbeat
    enforces from outside), so it fires in any thread that carries the run's context,
    including the executor threads a cancel cannot reach."""
    b = _budget.get()
    if b is None:
        return
    m = _current.get()
    if b.token_budget and m is not None and m.total_tokens > b.token_budget:
        raise BudgetExceeded(f"token budget ({b.token_budget:,} tokens)")
    if b.time_budget_s:
        import time as _time
        if (_time.monotonic() - b.t0) > b.time_budget_s:
            raise BudgetExceeded(f"time budget ({b.time_budget_s}s)")


@contextmanager
def metered() -> Iterator[Optional[RunMetrics]]:
    """Set a fresh accumulator for the duration of the block.

    Used by the synchronous chat/insight answer path, which is *not* a kernel job
    (kernel jobs already set the accumulator in ``JobKernel._run``)."""
    token = start()
    try:
        yield _current.get()
    finally:
        reset(token)
