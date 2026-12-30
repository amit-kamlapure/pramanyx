"""The agent-session log — one append-only event per thing that happened in a run.

Always on (graduated on receipt ``45dcc137f55b``; the flag was deleted 2026-08-01).

**Why this exists alongside ``task_history``.** That table is span-shaped: one row
per *completed* unit of work, written on exit, ordered by a start-time string.
This is event-shaped — separate records with a monotonic ``seq``, written as
things happen. Three things follow from the difference, and each is a gap we
could not close otherwise:

1. **The quick answer path was invisible.** ``telemetry.new_trace`` is called in
   exactly one place — inside the deep path — so a quick ``/ask`` or ``/chat``
   turn minted no trace id at all, and its SQL runs through ``db.execute``
   rather than the span-emitting guarded executor. The most-used door in the
   product could not be reconstructed after the fact. Binding the trace at the
   ask door (:func:`pramanyx.telemetry.bind_trace`) fixes that for every path at
   once.
2. **A call that never returns left no evidence.** ``tool_call`` is written on
   ENTRY, so a hang, a cancellation, or a killed process is still visible as a
   call with no result. A span row only ever appears after the body returns.
3. **LLM calls were aggregated and discarded.** ``metering.record_llm`` sums
   tokens into a per-run counter; model, role, latency, retries and the silent
   fallback that can swap the model mid-run all vanished. Each is now a row.

The vocabulary is a conventional agent session log, so the events mean what a
reader expects. ``tool_call``/``tool_call_result`` cover
both graph nodes and genuine tools — ``payload.span_kind`` (``node`` | ``tool``)
keeps the distinction rather than pretending a router node is a tool call.

Every writer here is best-effort: observability must never break the answer path
it observes.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Optional

logger = logging.getLogger(__name__)

# The event vocabulary. Kept small and closed on purpose — a reader should be
# able to hold it in their head, and a monitor written against a kind should not
# silently miss a synonym.
USER_REQUEST = "user_request"
TOOL_CALL = "tool_call"
TOOL_CALL_RESULT = "tool_call_result"
LLM_CALL = "llm_call"
#: JD-4 — the arguments that rebuild a decider's prompt, captured only while a window is
#: open (`capture_replay`). A PAYLOAD under §6 item 4, so it is categorised `data_access`.
DECISION_REPLAY = "decision_replay"
FINAL_RESPONSE = "final_response"
EXECUTION_ERROR = "execution_error"
GUARDRAIL = "guardrail"
#: VA-9a — a call that LEAVES the platform (Slack, a webhook, later an MCP server).
#: Deliberately its own kind rather than reusing TOOL_CALL: that one is emitted by every
#: `mlflow_tool_span` (guarded SQL and friends) and stands at 2554 live events against
#: llm_call's 3109, so folding external calls into it would nearly double the `calls`
#: metric for reasons unrelated to anything leaving the platform — and every future cap
#: would trip at half its intended volume.
EXTERNAL_CALL = "external_call"
#: TJ-2 — one loop step of an agent turn, written from the one seam every tool loop passes
#: (`agent/tool_loop.run_tool_loop`). The work-artifact fields (index, tool, ok, SQL, row
#: count, error, guard fires, elapsed) are always present; the payload fields (the model's
#: arguments, an excerpt of the tool's result) ride only while a prompt-capture window is
#: open, and are withheld on an ungated read (`obs/trajectory.py`). §3.47's lawful lane.
STEP = "step"

EVENT_KINDS = (
    USER_REQUEST, TOOL_CALL, TOOL_CALL_RESULT, LLM_CALL,
    FINAL_RESPONSE, EXECUTION_ERROR, GUARDRAIL, STEP,
)

#: The kinds that record no span of their own and belong inside the step they happen in (`emit`).
_NESTED_IN_THEIR_STEP = frozenset({LLM_CALL, GUARDRAIL, EXTERNAL_CALL})

# Cap free-text payload values (a question, a SQL string, an error). Matches the
# span sink's cap so the two tables truncate identically.
_MAX_TEXT = 2000

#: Payload keys the producer has already capped, with truncation marked. `_clip`
#: leaves them alone so a deliberately larger prompt cap is not silently cut back
#: to `_MAX_TEXT` — which would make the `*_truncated` markers lie.
_LONGFORM_KEYS = frozenset({"system_prompt", "user_prompt", "response"})


def enabled() -> bool:
    """Recording is permanent (the ``obs.session_log`` flag was hardwired 2026-08-01).

    Kept as a function because the writers call it on every event and a future kill
    switch — a store outage, a retention emergency — would land here rather than at
    the ~6 call sites.
    """
    return True


#: How much of a list/dict payload value survives, and how deep the walk goes. Bounds
#: exist so preserving structure cannot turn one event into an unbounded row.
_MAX_ITEMS = 50
_MAX_DEPTH = 3


def _clip(value: Any, _depth: int = 0) -> Any:
    """Cap strings, leave scalars alone, and keep lists/dicts as lists/dicts.

    The old rule stringified everything that was not a scalar, on the reasoning that
    "payloads are JSON". That is the argument for the opposite: JSON carries arrays and
    objects natively, and `str()` is precisely what destroys them. A writer that passed
    `{"tools": ["list_tables", "run_sql"]}` had it stored as the *repr*
    `"['list_tables', 'run_sql']"`, so `route_mix`'s tool tally — iterating what it
    reasonably assumed was a list — counted CHARACTERS, and reported
    `{"'": 4, "l": 3, "s": 3, ...}` as the tools a conversation used.

    Nothing was reading the repr back (no `literal_eval` anywhere), so this is a
    fidelity fix with no parsing counterpart to update. Anything still exotic — a model,
    an exception, a set — stringifies exactly as before.
    """
    if isinstance(value, str):
        return value[:_MAX_TEXT]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if _depth < _MAX_DEPTH:
        if isinstance(value, (list, tuple)):
            return [_clip(v, _depth + 1) for v in list(value)[:_MAX_ITEMS]]
        if isinstance(value, dict):
            return {str(k): _clip(v, _depth + 1)
                    for k, v in list(value.items())[:_MAX_ITEMS]}
    return str(value)[:_MAX_TEXT]


def prompt_capture_enabled() -> bool:
    """True when a capture WINDOW is currently open — the deliberate, self-expiring
    opt-in to storing the actual content of model calls.

    The rest of the log is metadata; this is the material itself (schema, sampled
    values, glossary, the user's question), so it is never a standing setting: an
    operator opens a window bounded by a call budget AND a clock, and it closes itself.
    See :mod:`pramanyx.obs.prompt_window`. A store failure means off, like :func:`enabled`.
    """
    try:
        from pramanyx.obs import prompt_window
        return prompt_window.active()
    except Exception:
        return False


def _prompt_cap() -> int:
    try:
        return max(0, int(os.environ.get("PRAMANYX_OBS_PROMPT_MAX_CHARS", str(_MAX_TEXT))))
    except ValueError:
        return _MAX_TEXT


def _cap_text(value: Any, cap: int) -> tuple[str, bool]:
    """(text, was_truncated). Truncation is reported, never silent: a shortened
    prompt reproduces a *different* call than the one that ran, so a consumer
    that replays it must be able to tell."""
    text = value if isinstance(value, str) else str(value)
    if cap and len(text) > cap:
        return text[:cap], True
    return text, False


def capture_prompt(system: Any = None, user: Any = None, output: Any = None,
                   *, exchange: Optional[tuple] = None) -> dict:
    """The prompt/response fields for an ``llm_call`` payload, or ``{}`` when no
    capture window is open.

    Claiming budget (:func:`prompt_window.consume`) is what makes the operator's
    number mean what it says: the window shortens only when content is actually
    stored. That is why recording has to be ON here too — this function is evaluated
    as an ARGUMENT to :func:`emit`, which is a no-op when the log is off, so
    consuming first would spend an operator's window on calls that wrote nothing.

    The capping and truncation-marking policy lives here rather than at each call
    site, so every producer stores content the same way and there is one place to
    change if redaction is ever added.
    """
    if system is None and user is None and output is None:
        return {}
    if not enabled():
        return {}
    try:
        from pramanyx.obs import prompt_window
        local = prompt_window.for_question(spend=True)
        if not local and not prompt_window.consume():
            return {}
    except Exception:
        return {}
    cap = _prompt_cap()
    out: dict[str, Any] = {}
    if local:
        out["local_capture"] = True
        if "PRAMANYX_OBS_PROMPT_MAX_CHARS" not in os.environ:
            cap = 256_000
        if exchange:
            system, user, output, usage = exchange
            out["capture_format"] = "responses"
            if usage:
                out["cached_tokens"] = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
                out["reasoning_tokens"] = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens")
    for key, value in (("system_prompt", system), ("user_prompt", user),
                       ("response", output)):
        if value is None:
            continue
        text, truncated = _cap_text(value, cap)
        out[key] = text
        if truncated:
            out[f"{key}_truncated"] = True
    return out


def capture_replay(args: Optional[dict] = None) -> dict:
    """The arguments that REBUILD a decider's prompt, or ``{}`` when no window is open.

    JD-4's shuffled-context control pairs each question with the WRONG state and asks again.
    That is only a single-variable change if the prompt can be rebuilt with one argument
    swapped — so what is captured is the prompt BUILDER'S ARGUMENTS, not its output. Recording
    the assembled system string instead looked sufficient and is not: the state a shuffle must
    swap lives INSIDE that string (for the analyst, mid-prompt in `_spec_section(intake)`), so
    swapping whole prompts would change the spec, the connection name, the budget, the roster
    block and the disclosure block at once, and attribute all five to one. That fails in the
    direction that produces a publishable-looking number.

    These arguments are PAYLOAD under §6 item 4 ("visible metadata, gated payloads") — they
    carry the user's question and prior answers verbatim — so they ride exactly the posture
    `capture_prompt` does: written only while an operator's capture window is open, budget
    claimed only when content is actually stored, capped with truncation marked. There is one
    posture for stored prompt content in this product, and this is it.
    """
    if not args:
        return {}
    if not enabled():
        return {}
    try:
        from pramanyx.obs import prompt_window
        if not prompt_window.consume():
            return {}
    except Exception:
        return {}
    cap = _prompt_cap()
    out: dict[str, Any] = {}
    for key, value in args.items():
        if isinstance(value, str):
            text, truncated = _cap_text(value, cap)
            out[key] = text
            if truncated:
                # A truncated argument cannot rebuild the prompt, and a replay that ran on one
                # anyway would measure a different question. Marked so the battery refuses it.
                out[f"{key}_truncated"] = True
        else:
            out[key] = _clip(value)
    return out


#: The trace a model call no run claims is written under: ``untraced:<origin>:<UTC day>``. Until 2026-11-09 such a
#: call was dropped, so a model call made outside a run — 55 entry points measured that day, among them 42 HTTP
#: routes, the hourly ontology refresh, the automation heartbeat and every eval script — spent money the usage page
#: never saw. The id says what the work was, so the row is correlated to its origin rather than to nothing.
UNTRACED_PREFIX = "untraced:"
#: What made an untraced model call: an HTTP request outside the doors that bind a run, an eval, a script, or a
#: thread or loop outside the job kernel.
UNTRACED_ORIGINS = ("request", "eval", "script", "background")


def is_untraced(trace_id: Optional[str]) -> bool:
    """True for the synthetic trace an untraced event is written under (:data:`UNTRACED_PREFIX`)."""
    return str(trace_id or "").startswith(UNTRACED_PREFIX)


def untraced_origin() -> str:
    """Which of :data:`UNTRACED_ORIGINS` is running this code, read off the call stack — only ever asked when no trace
    is bound, so the walk is paid by the work that has no run, never by the work that has one."""
    import sys
    import threading
    frames: list[tuple[str, str]] = []
    f = sys._getframe(1)
    while f is not None and len(frames) < 400:
        frames.append((f.f_globals.get("__name__", "") or "", f.f_code.co_filename or ""))
        f = f.f_back
    mods = [m for m, _ in frames]
    mains = [path.replace(os.sep, "/") for m, path in frames if m == "__main__"]
    if any(m == "evals" or m.startswith(("evals.", "pramanyx.evals")) for m in mods) or \
            any("/evals/" in p for p in mains):
        return "eval"
    if any(m.startswith("pramanyx.routers.") for m in mods):
        return "request"
    if any(m == "scripts" or m.startswith("scripts.") for m in mods) or any("/scripts/" in p for p in mains):
        return "script"
    if threading.current_thread() is not threading.main_thread():
        return "background"
    return "script"


def untraced_trace_id(origin: Optional[str] = None) -> str:
    """The synthetic trace id for an event made now with no trace bound."""
    from datetime import datetime, timezone
    return f"{UNTRACED_PREFIX}{origin or untraced_origin()}:{datetime.now(timezone.utc).date().isoformat()}"


def refused(event: dict) -> bool:
    """True for a model-call row whose request no model ran — the provider refused it or never received it
    (`pramanyx.llm.provider.REFUSED_CLASSES`). It is billed nothing: every reader of spend counts it apart from the
    billed calls and says how many there were, never folds it into ``calls`` or ``failures``. Rows written before
    2026-11-09 carry no such mark and read as before."""
    payload = event.get("payload")
    if isinstance(payload, str) and '"refused"' in payload:
        import json
        try:
            payload = json.loads(payload)
        except ValueError:
            return False
    return isinstance(payload, dict) and payload.get("refused") is True


def emit(
    kind: str,
    *,
    name: str = "",
    trace_id: str = "",
    span_id: Optional[str] = None,
    parent_span_id: Optional[str] = None,
    ok: Optional[bool] = None,
    duration_ms: Optional[float] = None,
    error_class: Optional[str] = None,
    investigation_id: Optional[str] = None,
    conn_id: Optional[str] = None,
    provider: Optional[str] = None,
    model: Optional[str] = None,
    prompt_tokens: Optional[int] = None,
    completion_tokens: Optional[int] = None,
    row_count: Optional[int] = None,
    retries: Optional[int] = None,
    payload: Optional[dict] = None,
) -> None:
    """Append one session event. Strict no-op when the flag is off.

    ``trace_id`` defaults to the ambient trace (whatever
    :func:`pramanyx.telemetry.bind_trace` pinned for this run). A MODEL CALL with no
    trace at all is written under a synthetic one that says what made it
    (:func:`untraced_trace_id` — ``untraced:request:2026-11-09``): it used to be
    dropped, and a dropped model call is spend the usage page never saw (2026-11-09).
    Any other event with no trace is still not written — a step or a span is a piece
    of a run, and pieces of unrelated work under one day's trace would read as one
    jumbled run to the trajectory read — but it is counted per kind
    (``obs.session_log.untraced_not_written.<kind>``), never dropped silently.

    Identity (``session_id``/``user_id``/``agent_id``) is read from the ambient
    contextvars, so nothing has to be threaded through the graph to attribute an
    event.
    """
    if not enabled():
        return
    try:
        from pramanyx import telemetry as _tel
        tid = trace_id or _tel.current_trace_id()
        if not tid:
            if kind != LLM_CALL:
                # Not written — a step or a span outside every run would read, under one day's synthetic trace, as
                # one jumbled run to the trajectory read and its exporters — but counted, never silently.
                from pramanyx.stats import bump
                bump(f"obs.session_log.untraced_not_written.{kind}")
                return
            tid = untraced_trace_id()
        if parent_span_id is None and kind in _NESTED_IN_THEIR_STEP:
            # A model call, a guard and an outbound call happen INSIDE a step, and say which: without it a trace's
            # waterfall drew the SQL writer's 12K-token call beside the tool call it ran for, not inside it.
            parent_span_id = _tel.current_span_id() or None
        session_id, user_id, agent_id = _tel.trace_identity()
        # Which RUN and which CHARTER — the join Migration 10 exists for. Outside a job
        # (an /ask turn answered inline) both are empty, which is the honest answer:
        # the call belongs to a request, not to a background run.
        try:
            from pramanyx.kernel.jobs import run_attribution
            job_id, charter_id = run_attribution()
        except Exception:
            job_id, charter_id = "", ""
        _payload = payload or {}
        if kind in (USER_REQUEST, FINAL_RESPONSE):
            from pramanyx.obs import prompt_window
            prompt_window.track_question(tid, question=_payload.get("question") or "",
                                         conn_id=conn_id or "", finished=kind == FINAL_RESPONSE)
        from pramanyx.kernel.ledger import Ledger
        from pramanyx.org.context import current_org_id
        Ledger.default().session_event_insert({
            "trace_id": tid,
            "kind": kind,
            "name": name or None,
            "span_id": span_id,
            "parent_span_id": parent_span_id,
            "ok": ok,
            "duration_ms": duration_ms,
            "error_class": error_class,
            "investigation_id": investigation_id,
            "session_id": session_id or None,
            "user_id": user_id or None,
            "agent_id": agent_id or None,
            "conn_id": conn_id,
            "org_id": current_org_id() or "default",
            "provider": provider,
            "model": model,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            # Only a real total when at least one half was actually reported —
            # summing two unknowns into 0 is how a cost aggregate starts lying.
            "total_tokens": (None if prompt_tokens is None and completion_tokens is None
                             else (prompt_tokens or 0) + (completion_tokens or 0)),
            "row_count": row_count,
            "retries": retries,
            "job_id": job_id or None,
            "charter_id": charter_id or None,
            # `role` and `fallback` are NOT passed: the ledger derives both from the
            # payload, which every llm_call already carries. Migration 10 promoted them to
            # columns without a single emitter changing.
            "payload": {k: (v if k in _LONGFORM_KEYS else _clip(v))
                        for k, v in _payload.items()} or None,
        })
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "session_log sink best-effort; the run it observes proceeds",
                 counter="obs.session_log.sink")


# ── Read side ─────────────────────────────────────────────────────────────────

def recover_session(trace_id: str, *, org_id: Optional[str] = None,
                    limit: int = 2000) -> list[dict]:
    """Every event for one run, in the order it happened — the replay."""
    from pramanyx.kernel.ledger import Ledger
    return Ledger.default().session_events(
        trace_id=trace_id, org_id=org_id, limit=limit, ascending=True)


def recent_sessions(*, org_id: Optional[str] = None, limit: int = 50,
                    scan: int = 2000, since: Optional[str] = None,
                    until: Optional[str] = None, agent_id: Optional[str] = None,
                    conn_id: Optional[str] = None) -> list[dict]:
    """One summary row per recent run, newest first.

    Derived by folding the raw events rather than kept as a separate table:
    a summary that can disagree with its own event log is worse than no summary.
    """
    from pramanyx.kernel.ledger import Ledger
    # Model events can carry just the trace ID. A row-level connection
    # predicate discarded their usage even for the requested connection.
    # Keep the organisation and time bounds in the ledger query.
    rows = Ledger.default().session_events(org_id=org_id, limit=scan, since=since,
                                           until=until, agent_id=agent_id)
    if conn_id:
        selected = {(e.get("org_id"), e["trace_id"]) for e in rows if e.get("conn_id") == conn_id}
        other = {(e.get("org_id"), e["trace_id"]) for e in rows
                 if e.get("conn_id") and e["conn_id"] != conn_id}
        unambiguous = selected - other
        rows = [e for e in rows if e.get("conn_id") == conn_id or
                (e["kind"] == LLM_CALL and not e.get("conn_id")
                 and (e.get("org_id"), e["trace_id"]) in unambiguous)]
    runs: dict[str, dict] = {}
    for e in reversed(rows):  # oldest-first so `started`/question land correctly
        r = runs.setdefault(e["trace_id"], {
            "trace_id": e["trace_id"], "started": e["at"], "question": "",
            "events": 0, "tool_calls": 0, "llm_calls": 0, "errors": 0,
            "investigation_id": None, "session_id": e.get("session_id"),
            "agent_id": e.get("agent_id"), "conn_id": e.get("conn_id"),
            "ok": None, "duration_ms": None,
            # Attempts no model ran (`refused`) — said, and kept out of `llm_calls` and the cost.
            "refused_calls": 0,
            # The run is the work no run claimed (`untraced:<origin>:<day>`), not a run.
            "untraced": is_untraced(e["trace_id"]),
            # ── the index's columns ────────────────────────────────────────────────
            # Folded from the same rows as everything above, for the same reason: a
            # summary kept beside its event log is a summary that can disagree with it.
            "user_id": None, "ended_at": e["at"], "answer": "",
            "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0,
            # Cost is a FLOOR. `unpriced_calls` is what keeps a $0.00 from reading as
            # free when it means nobody published a rate for that model.
            "cost_usd": 0.0, "unpriced_calls": 0, "calls_without_usage": 0,
        })
        r["events"] += 1
        r["ended_at"] = e["at"]
        if not r["user_id"] and e.get("user_id"):
            r["user_id"] = e["user_id"]
        kind = e["kind"]
        if kind == USER_REQUEST:
            r["question"] = (e.get("payload") or {}).get("question", "")
        elif kind == TOOL_CALL:
            # Time to the opening intake span, on the same clock as the
            # waterfall. Prior-run comparisons need no prompt payload access.
            if e.get("name") == "ada_intake" and r["question"] and "before_intake_ms" not in r:
                from pramanyx.obs.trace_tree import elapsed_ms
                r["before_intake_ms"] = elapsed_ms(r["started"], e["at"])
            payload = e.get("payload") or {}
            if (not e.get("span_id") and e.get("name") in ("ask.converse", "ask.analyst")
                    and isinstance(payload.get("tools"), list)):
                r["tool_calls"] += e.get("row_count") or len(payload["tools"])
            else:
                r["tool_calls"] += 1
        elif kind == LLM_CALL and refused(e):
            r["refused_calls"] += 1
        elif kind == LLM_CALL:
            r["llm_calls"] += 1
            duration = e.get("duration_ms")
            total = r.get("model_ms", 0)
            r["model_ms"] = None if duration is None or total is None else total + duration
            if e.get("total_tokens") is None:
                # Unknown, not zero — several backends omit usage entirely.
                r["calls_without_usage"] += 1
            else:
                r["prompt_tokens"] += int(e.get("prompt_tokens") or 0)
                r["completion_tokens"] += int(e.get("completion_tokens") or 0)
                r["total_tokens"] += int(e.get("total_tokens") or 0)
                from pramanyx.obs.usage import cost_of_call
                usd, priced = cost_of_call(e)
                if priced:
                    r["cost_usd"] += usd
                else:
                    r["unpriced_calls"] += 1
        elif kind == EXECUTION_ERROR:
            r["errors"] += 1
        elif kind == FINAL_RESPONSE:
            r["ok"] = e.get("ok")
            r["duration_ms"] = e.get("duration_ms")
            # What the run ANSWERED, as far as the log knows: the headline is the only
            # answer text a final-response row carries. Named `answer` rather than
            # `output` so nobody reads it as the full response body.
            r["answer"] = (e.get("payload") or {}).get("headline", "") or ""
        if e.get("investigation_id"):
            r["investigation_id"] = e["investigation_id"]
        if e.get("conn_id"):
            r["conn_id"] = e["conn_id"]
    out = sorted(runs.values(), key=lambda r: r["started"], reverse=True)
    return out[:limit]


def session_index(
    *,
    org_id: Optional[str] = None,
    limit: int = 25,
    offset: int = 0,
    scan: int = 4000,
    since: Optional[str] = None,
    until: Optional[str] = None,
    status: Optional[str] = None,
    user_id: Optional[str] = None,
    agent_id: Optional[str] = None,
    conn_id: Optional[str] = None,
    q: Optional[str] = None,
    min_duration_ms: Optional[float] = None,
    max_duration_ms: Optional[float] = None,
    min_tokens: Optional[int] = None,
) -> dict:
    """The trace index: filtered, counted, then paginated — in that order.

    Order is the whole contract. Filtering a PAGE and calling the result a filter is the
    defect this signature exists to prevent: it looks identical to the reader and answers
    a different question, and a total taken after the slice would confirm the wrong one.
    So the fold runs over the scan window, every filter applies to all of it, `total` is
    counted there, and only then does the page get cut.

    ⚠️ `scan` bounds how far back the fold reaches, so `total` is a total WITHIN that
    window and `scanned_events` is returned to say how wide it was. A count with no stated
    window is a claim about all of history that nobody checked.

    `status`: ``ok`` · ``error`` · ``unfinished``.

    ⚠️ ``unfinished`` means NO FINAL RESPONSE WAS RECORDED — not that a run is in flight.
    Only the `/ask` and `/chat` door wrapper emits one, so a run that reached the log by
    any other path never gets it. Measured on a real install: 53 of 73 runs, the oldest
    four days old. Calling that "running" would have been wrong about most of them, which
    is why the word is not used anywhere in this path.
    """
    rows = recent_sessions(org_id=org_id, limit=10_000, scan=scan,
                           since=since, until=until, agent_id=agent_id, conn_id=conn_id)

    def keep(r: dict) -> bool:
        if status == "ok" and r.get("ok") is not True:
            return False
        if status == "error" and not (r.get("ok") is False or r.get("errors")):
            return False
        if status == "unfinished" and r.get("ok") is not None:
            return False
        if user_id and str(r.get("user_id") or "") != user_id:
            return False
        if min_duration_ms is not None and (r.get("duration_ms") or 0) < min_duration_ms:
            return False
        if max_duration_ms is not None and (r.get("duration_ms") or 0) > max_duration_ms:
            return False
        if min_tokens is not None and int(r.get("total_tokens") or 0) < min_tokens:
            return False
        if q:
            needle = q.lower()
            hay = " ".join(str(r.get(k) or "") for k in
                           ("question", "answer", "trace_id", "agent_id", "conn_id"))
            if needle not in hay.lower():
                return False
        return True

    kept = [r for r in rows if keep(r)]
    start = max(0, int(offset))
    return {
        "rows": kept[start: start + max(1, int(limit))],
        "total": len(kept),
        "limit": int(limit),
        "offset": start,
        "scanned_events": scan,
    }


def tool_reliability(*, org_id: Optional[str] = None, scan: int = 5000) -> list[dict]:
    """Per-tool call/failure counts and latency, folded from ``tool_call_result``.

    The question this answers — "which tool fails, and how slowly" — is the
    reason to log tool results structurally rather than as text.
    """
    from pramanyx.kernel.ledger import Ledger
    rows = Ledger.default().session_events(
        kind=TOOL_CALL_RESULT, org_id=org_id, limit=scan)
    agg: dict[str, dict] = {}
    for e in rows:
        name = e.get("name") or "(unnamed)"
        a = agg.setdefault(name, {"tool": name, "calls": 0, "failures": 0,
                                  "total_ms": 0.0, "max_ms": 0.0})
        a["calls"] += 1
        if e.get("ok") is False:
            a["failures"] += 1
        ms = e.get("duration_ms") or 0.0
        a["total_ms"] += ms
        a["max_ms"] = max(a["max_ms"], ms)
    out = []
    for a in agg.values():
        a["mean_ms"] = round(a["total_ms"] / a["calls"], 1) if a["calls"] else 0.0
        a["total_ms"] = round(a["total_ms"], 1)
        a["failure_rate"] = round(a["failures"] / a["calls"], 3) if a["calls"] else 0.0
        out.append(a)
    return sorted(out, key=lambda a: a["calls"], reverse=True)


def route_mix(*, org_id: Optional[str] = None, scan: int = 5000,
              since_seq: Optional[int] = None) -> dict:
    """Which BODY served each `/ask` turn — the route receipt (Wave 6).

    This is `ask.converse`'s graduation input: the flag's stated exit is the headline
    receipt, the parity invariant, AND data on the converse/fast-path ratio, because the
    question "should conversation become the default door" is a measurement, not a taste.

    Folded from two kinds rather than one, which is the whole reason this function exists.
    The converse body logs itself (`tool_call` named `ask.converse`); every `/ask` turn
    logs a `final_response`. Counting only the first gives a numerator with nothing to
    divide it by — a ratio whose denominator was never recorded is the shape of mistake
    this codebase keeps paying for.

    THE WINDOW IS THE OTHER HALF OF THAT SAME MISTAKE, and this function shipped with it.
    The flag was off by default until SP-14, so most of the log was traffic from before
    converse could run at all. Dividing by every turn ever recorded put 302 turns in a denominator that
    could never have contained them, and the first live reading came back 0.016 when the
    true figure was 4 of 4. A ratio's denominator must contain only things that could have
    had the property — the rule this repo has now paid for seven times, here inside the
    receipt built to answer the question.

    So the window defaults to the FIRST converse turn in the log. Before that marker
    converse was demonstrably serving nothing, which makes it the earliest point the
    question is even askable. `since_seq` overrides it (the flag's flip, a deploy, the
    start of a trial), and the window is reported back so the number is never read without
    its scope. With no converse turn at all the window is the whole log and the share is
    null — undefined, not zero.

    Deep turns stay IN the denominator on purpose, and that is a different question from
    the one above. They were never converse-eligible (`_converse_eligible` excludes
    `depth == "deep"`, escalations, dossier drills and seeded SQL), but the flag asks how
    much of the DOOR conversation would own, and a turn the router sent deep is still the
    door's traffic. What that makes this is a share of all `/ask` turns, not a hit rate
    over eligible ones — the label matters, and the honest one is on the field name.
    Recording the router's verdict per turn would let both be reported; `user_request`
    carries the REQUESTED depth ("auto"), which is not the same fact.

    `converse_turns` counts DISTINCT trace ids, not markers: one turn emits one marker
    today, but counting rows would silently become a lie the moment it emits two.

    Returns totals plus the per-turn tool/cost detail converse recorded, so "converse is
    chosen more" and "converse costs more" are answerable from one read.
    """
    from pramanyx.kernel.ledger import Ledger
    ledger = Ledger.default()

    finals = ledger.session_events(kind=FINAL_RESPONSE, org_id=org_id, limit=scan)
    ask_finals_all = [e for e in finals if (e.get("name") or "") == "ask"]

    marks_all = ledger.session_events(kind=TOOL_CALL, org_id=org_id, limit=scan)
    converse_all = [e for e in marks_all if (e.get("name") or "") == "ask.converse"]

    # Resolve the window before counting anything, so numerator and denominator can never
    # be taken from different populations.
    #
    # The window is per TURN, not per row, and that distinction is load-bearing. A turn
    # writes several rows — its converse marker and its final response at least — and
    # their order is not fixed. Filtering rows individually splits a turn across the
    # boundary: its marker counted in the numerator while its final sits outside the
    # denominator, which is the very "two different populations" error this window exists
    # to remove. Caught by the first test written against it, which read 1 of 2.
    seq_by_trace: dict = {}
    for e in (*ask_finals_all, *converse_all):
        trace, seq = e.get("trace_id"), e.get("seq")
        if trace is None or not isinstance(seq, int):
            continue
        prev = seq_by_trace.get(trace)
        seq_by_trace[trace] = seq if prev is None else min(prev, seq)

    converse_starts = [seq_by_trace[t] for t in
                       {e.get("trace_id") for e in converse_all if e.get("trace_id")}
                       if t in seq_by_trace]
    if since_seq is not None:
        window_from, window_reason = since_seq, "caller"
    elif converse_starts:
        window_from, window_reason = min(converse_starts), "first_converse_turn"
    else:
        window_from, window_reason = None, "no_converse_turn_yet"

    def _in_window(e) -> bool:
        if window_from is None:
            return True
        # An untimed row (no seq, or a trace with none) predates nothing and is kept —
        # dropping it would let a storage gap quietly shrink the denominator.
        start = seq_by_trace.get(e.get("trace_id"))
        return start is None or start >= window_from

    ask_finals = [e for e in ask_finals_all if _in_window(e)]
    converse_marks = [e for e in converse_all if _in_window(e)]
    converse_traces = {e.get("trace_id") for e in converse_marks if e.get("trace_id")}

    total = len(ask_finals)
    # Intersect with FINISHED turns: a converse marker whose turn never completed (crash,
    # disconnect) must not inflate the share of a denominator it is not in.
    converse = len({e.get("trace_id") for e in ask_finals
                    if e.get("trace_id") in converse_traces})
    steps = [int(e.get("row_count") or 0) for e in converse_marks]
    payloads = [e.get("payload") or {} for e in converse_marks]

    def _avg(vals):
        vals = [v for v in vals if isinstance(v, (int, float))]
        return round(sum(vals) / len(vals), 2) if vals else 0.0

    return {
        "ask_turns": total,
        "converse_turns": converse,
        "fast_path_turns": total - converse,
        # None, not 0.0, when nothing has run: a share of zero turns is undefined, and
        # reporting 0% would read as "converse is never chosen".
        "converse_share": round(converse / total, 3) if total else None,
        # The scope every number above was computed in. Reported rather than assumed,
        # because the failure this replaced was not a wrong calculation — it was a right
        # calculation over the wrong population, and nothing in the response said so.
        "window": {
            "from_seq": window_from,
            "reason": window_reason,
            "excluded_before_window": len(ask_finals_all) - total,
            "lifetime_ask_turns": len(ask_finals_all),
        },
        "converse_mean_steps": _avg(steps),
        "converse_mean_injected_chars": _avg([p.get("injected_chars") for p in payloads]),
        "converse_stop_reasons": _tally(p.get("stop_reason") for p in payloads),
        "converse_tools": _tally(t for p in payloads for t in (p.get("tools") or [])),
        # Markers without a finished turn — visible rather than silently dropped, because
        # a rising count here means turns are dying mid-conversation.
        "converse_unfinished": len(converse_traces) - converse,
    }


def _tally(values) -> dict:
    out: dict[str, int] = {}
    for v in values:
        if v:
            out[str(v)] = out.get(str(v), 0) + 1
    return dict(sorted(out.items(), key=lambda kv: kv[1], reverse=True))


def model_usage(*, org_id: Optional[str] = None, scan: int = 5000) -> list[dict]:
    """Per-model call counts, token totals, latency and failure rate.

    The question the per-call record exists to answer — "what did each model
    cost us, and which one is failing" — folded from real columns rather than
    JSON. ``tokens`` counts only calls whose backend actually reported usage;
    ``calls_without_usage`` says how many did not, so a low token total is never
    silently mistaken for a cheap model.
    """
    from pramanyx.kernel.ledger import Ledger
    rows = Ledger.default().session_events(kind=LLM_CALL, org_id=org_id, limit=scan)
    agg: dict[tuple, dict] = {}
    for e in rows:
        key = (e.get("provider") or "", e.get("model") or "(unknown)")
        a = agg.setdefault(key, {
            "provider": key[0], "model": key[1], "calls": 0, "failures": 0,
            "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0,
            "calls_without_usage": 0, "retried_calls": 0, "total_ms": 0.0,
            # attempts no model ran — "which model is failing" includes "which one is refused", said apart
            "refused": 0,
        })
        if refused(e):
            a["refused"] += 1
            continue
        a["calls"] += 1
        if e.get("ok") is False:
            a["failures"] += 1
        if e.get("total_tokens") is None:
            a["calls_without_usage"] += 1
        else:
            a["prompt_tokens"] += e.get("prompt_tokens") or 0
            a["completion_tokens"] += e.get("completion_tokens") or 0
            a["total_tokens"] += e.get("total_tokens") or 0
        if e.get("retries"):
            a["retried_calls"] += 1
        a["total_ms"] += e.get("duration_ms") or 0.0
    out = []
    for a in agg.values():
        a["mean_ms"] = round(a["total_ms"] / a["calls"], 1) if a["calls"] else 0.0
        a["total_ms"] = round(a["total_ms"], 1)
        a["failure_rate"] = round(a["failures"] / a["calls"], 3) if a["calls"] else 0.0
        out.append(a)
    return sorted(out, key=lambda a: (a["calls"], a["refused"]), reverse=True)


def prompt_weight(*, org_id: Optional[str] = None, scan: int = 5000) -> dict:
    """Prompt-token spend per CALL SITE — which templates the token budget actually
    goes to (PE-1). The prompt-economy work starts from a measured top-N, not an
    RTF export of one specimen; this is that measurement, folded from the same
    per-call records ``model_usage`` reads, keyed by the ``caller`` attribution
    the provider stamps on every call.

    Shares are computed over calls that REPORTED usage; calls without usage are
    counted per site (``calls_without_usage``) rather than folded into zero — a
    site served by a backend that omits usage must not read as free. Events from
    before the attribution existed fold into a visible ``(unattributed)`` row,
    never silently dropped: the coverage of the measurement is part of the
    measurement."""
    from pramanyx.kernel.ledger import Ledger
    rows = Ledger.default().session_events(kind=LLM_CALL, org_id=org_id, limit=scan)
    agg: dict[str, dict] = {}
    reported_prompt_total = 0
    refused_calls = 0
    for e in rows:
        if refused(e):
            # No prompt was read: a refused attempt spent no tokens, so it weighs nothing here.
            refused_calls += 1
            continue
        p = e.get("payload") or {}
        caller = p.get("caller") or "(unattributed)"
        a = agg.setdefault(caller, {
            "caller": caller, "calls": 0, "prompt_tokens": 0, "completion_tokens": 0,
            "calls_without_usage": 0, "roles": {}, "models": {},
        })
        a["calls"] += 1
        if e.get("prompt_tokens") is None and e.get("completion_tokens") is None:
            a["calls_without_usage"] += 1
        else:
            pt = int(e.get("prompt_tokens") or 0)
            a["prompt_tokens"] += pt
            a["completion_tokens"] += int(e.get("completion_tokens") or 0)
            reported_prompt_total += pt
        role = p.get("role")
        if role:
            a["roles"][role] = a["roles"].get(role, 0) + 1
        if e.get("model"):
            a["models"][e["model"]] = a["models"].get(e["model"], 0) + 1
    sites = []
    for a in agg.values():
        reported = a["calls"] - a["calls_without_usage"]
        a["mean_prompt_tokens"] = round(a["prompt_tokens"] / reported, 1) if reported else None
        a["prompt_share"] = (round(a["prompt_tokens"] / reported_prompt_total, 3)
                             if reported_prompt_total else None)
        a["roles"] = dict(sorted(a["roles"].items(), key=lambda kv: kv[1], reverse=True))
        a["models"] = dict(sorted(a["models"].items(), key=lambda kv: kv[1], reverse=True))
        sites.append(a)
    sites.sort(key=lambda a: (a["prompt_tokens"], a["calls"]), reverse=True)
    return {
        "sites": sites,
        "scanned_calls": len(rows) - refused_calls,
        "refused_calls": refused_calls,
        "reported_prompt_tokens": reported_prompt_total,
    }


def pin_run(*, trace_id: str = "", investigation_id: str = "") -> int:
    """MI-2 — make a graded run's events permanent. Best-effort; never raises.

    Called from the verdict doors, because retention follows grading: `session_events`
    expires on the 14-day sweep while `finding_verdicts`, `staged_proposals` and
    `evidence_claims` are unbounded, so a verdict recorded late lands on evidence that has
    already been deleted.

    Pinning must never be able to cost someone their verdict — a thumbs that 500s because
    a retention bookkeeping write failed is a worse outcome than an unpinned row — so every
    failure is tolerated and counted, the same posture the feedback doors themselves take.

    NOT wired to `staged_proposals` resolution, though MI-2 names it: that table's `run_id`
    is a fresh uuid4 minted per tool call (`agent/action_tools.py`), not a `trace_id` or an
    `investigation_id`, so it does not join to `session_events` at all. Pinning on the
    RESOLVER's ambient trace would pin the wrong run — the human's request, not the agent's.
    This is the same missing-reciprocal-key shape MI-1 fixed for `automation_runs`, and it
    wants the same fix (a real join key on the proposal) rather than a plausible-looking
    pin that points at the wrong rows.
    """
    if not trace_id and not investigation_id:
        return 0
    try:
        from pramanyx.kernel.ledger import Ledger
        return Ledger.default().pin_session_events(
            trace_id=trace_id or "", investigation_id=investigation_id or "")
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "pinning a graded run is bookkeeping; the verdict itself stands",
                 counter="session_log.pin_run")
        return 0


def keep_days() -> int:
    """Retention window in days (0 = keep forever). Enforced on write."""
    return int(os.environ.get("PRAMANYX_SESSION_LOG_KEEP_DAYS", "14") or 0)
