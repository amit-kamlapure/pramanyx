"""Best-effort per-dimension progress sink for Deep-Analysis scans (P2, `ada.progress_events`).

A long-running scan node (`ada_cross_section` / `ada_decompose`) runs its per-dimension queries
inside a `ContextThreadPoolExecutor`; between `phase_complete` events the user otherwise sees a
multi-minute silent spinner (there is no mid-node → SSE channel by default). When the SSE stream
provisions a sink, each completed dimension query pushes a lightweight progress marker to it, which
the stream interleaves into the response as a `phase_progress` event.

Design:
  • The sink is `(event_loop, asyncio.Queue)`, held in a ContextVar. The stream sets it inside the
    `Context` that each graph node's `next()` runs in; `ContextThreadPoolExecutor` copies that
    context per submit, so the sink propagates into the scan's worker threads with no extra plumbing.
  • Emitting is FAIL-SAFE: no sink, a full queue, or a torn-down loop all silently no-op. A progress
    emit must NEVER perturb the investigation — it is pure telemetry.
  • Gated by the caller: the sink is only set under `ada.progress_events`, so with the flag off
    `emit_phase_progress` is a single ContextVar read returning None (the default path is unchanged).
"""
from __future__ import annotations

import contextvars
from typing import Optional

# (event_loop, asyncio.Queue) or None. Read on the scan's node/worker threads; set by the SSE stream.
_PROGRESS_SINK: contextvars.ContextVar[Optional[tuple]] = contextvars.ContextVar(
    "ada_progress_sink", default=None)


def set_progress_sink(loop, queue) -> "contextvars.Token":
    """Bind the active progress sink in the current context. The SSE stream calls this inside the
    `Context` it runs the graph in, so the sink reaches the scan's threads via context copy."""
    return _PROGRESS_SINK.set((loop, queue))


def clear_progress_sink(token) -> None:
    try:
        _PROGRESS_SINK.reset(token)
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "clearing the progress sink is best-effort teardown; a stale token is harmless",
                 counter="ada.progress_clear")


def emit_phase_progress(phase_id: str, done: int, total: int, current: str = "") -> None:
    """Push one progress marker to the active sink, if any. Best-effort; never raises. ``done``/``total``
    are the completed/total per-dimension queries of the phase; ``current`` is the dimension just
    finished (a human label the UI shows as 'scanning {current} ({done}/{total})…')."""
    sink = _PROGRESS_SINK.get()
    if sink is None:
        return
    loop, queue = sink
    payload = {"phase_id": phase_id, "done": int(done), "total": int(total), "current": current or ""}
    try:
        loop.call_soon_threadsafe(queue.put_nowait, payload)
    except Exception as exc:
        # Loop closed, queue full, or any teardown race — progress is disposable telemetry.
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "progress emit is disposable telemetry; a closed loop / full queue is fine",
                 counter="ada.progress_emit")


def emit_guard_receipt(guard: str, action: str, detail: str = "",
                       before: str | None = None, after: str | None = None) -> None:
    """A4 — push one guard receipt to the active sink, if any. Best-effort; never raises.

    A guard that silently rewrites SQL or overrides a chart is doing the right thing
    for the wrong witness: the user sees only the corrected output and cannot tell
    direction from restriction. The receipt makes the intervention visible — the SSE
    stream turns it into a ``guard_receipt`` event ({guard, action, detail, before?,
    after?}), which is also the data source for the Chain-of-Thought UI (Track B).
    Emitting is exactly as disposable as phase progress: no sink ⇒ a single
    ContextVar read and out, so guards shared with non-SSE paths (explorer, evals)
    cost nothing there."""
    sink = _PROGRESS_SINK.get()
    if sink is None:
        return
    loop, queue = sink
    payload: dict = {"guard": guard, "action": action, "detail": (detail or "")[:500]}
    if before is not None:
        payload["before"] = before[:2000]
    if after is not None:
        payload["after"] = after[:2000]
    try:
        loop.call_soon_threadsafe(queue.put_nowait, {"__guard_receipt__": payload})
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "guard-receipt emit is disposable telemetry; a closed loop / full queue is fine",
                 counter="ada.guard_receipt_emit")


# Coalesce token-stream partials to ~word-group granularity so ada_synthesize's prose
# stream doesn't flood the sink queue (the terminal answer_report is authoritative anyway).
_REPORT_DELTA_MIN_CHARS = 24


def report_delta_emitter():
    """Capture the active progress sink as a ``callable(full_text_so_far)`` for
    streaming ada_synthesize's report prose to the client as the narrator writes it.

    Call this in the NODE body (where the ContextVar sink is visible); the returned
    closure captures ``(loop, queue)`` so it keeps working from the synthesis worker
    thread — ada_synthesize runs ``.complete_streaming`` inside a PLAIN ThreadPoolExecutor
    that does not copy the context, so an emitter that re-read the ContextVar there would
    see nothing. Returns ``None`` when no sink is bound (``ada.progress_events`` off), so
    the caller falls back to blocking ``.complete()`` and the default path is unchanged.
    Light-throttled + fail-safe: a closed loop / full queue silently drops the delta."""
    sink = _PROGRESS_SINK.get()
    if sink is None:
        return None
    loop, queue = sink
    last = {"n": 0}

    def _emit(text: str) -> None:
        if not text or (len(text) - last["n"]) < _REPORT_DELTA_MIN_CHARS:
            return
        last["n"] = len(text)
        try:
            loop.call_soon_threadsafe(queue.put_nowait, {"__report_delta__": text})
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "report delta is disposable telemetry; a closed loop / full queue is fine",
                     counter="ada.report_delta_emit")

    return _emit


#: A deep run's steps as a person reads them, by the analyst's tool (`agent/analyst.py`) — the coworker draws a running
#: run's stages from these (2026-12-10: it showed only "Asking: <question>" for ten minutes). Past tense: each is done
#: once it is listed; the run's current step is the one after the last.
STEP_WORDS: dict[str, str] = {
    "baseline": "Set the baseline and looked for anomalies",
    "decompose": "Broke the metric into its drivers",
    "cross_section": "Compared the segments for where it is weakest",
    "premise_check": "Checked the question's premise",
    "z_score": "Tested how unusual the change is",
    "value_lookup": "Looked up a value",
    "profile_column": "Profiled a column",
    "run_sql": "Ran a query",
    "list_tables": "Listed the tables",
    "describe_table": "Read a table's columns",
    "conclude": "Wrote the conclusion",
    # the loop's own step: a draft answer a check handed back to be measured again (`tool_loop`), not a failure
    "(answer held)": "Held its draft answer back, to measure again",
}


def step_said(tool: str, ok: bool = True, rows: Optional[int] = None) -> str:
    """One step of a deep run in words: what it did, how many rows it returned, or that it did not work."""
    words = STEP_WORDS.get(tool) or (tool.replace("_", " ").strip().capitalize() or "A step")
    if not ok and tool != "(answer held)":
        return f"{words} — it did not work"
    return f"{words} · {rows:,} row{'' if rows == 1 else 's'}" if isinstance(rows, int) and tool == "run_sql" else words
