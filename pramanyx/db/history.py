"""SQLite-backed investigation history store.

Investigation lifecycle:
  running   — created, agent loop in progress
  complete  — synthesize_report finished normally; indexed in Qdrant
  timed_out — wall-clock deadline exceeded; NOT indexed
  failed    — unexpected exception; NOT indexed

Only complete investigations are eligible for Qdrant indexing and cache hits.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional

from pramanyx.db.migrations import Migration, add_column_if_missing, run_migrations
from pramanyx.db.sqlite_util import resolve_db_path
from pramanyx.db.backend import connect_store
from pramanyx.db.store_pool import ensure_once
from pramanyx.org.context import DEFAULT_ORG_ID, current_org_id

logger = logging.getLogger(__name__)

_DB_PATH = resolve_db_path("PRAMANYX_HISTORY_DB", Path(__file__).parent.parent.parent / "data" / "history.db")

#: ``interrupted`` joined for the turn a user stopped or walked away from. It is
#: deliberately neither ``complete`` (no verified answer was produced) nor ``failed``
#: (nothing went wrong) — the same distinction ``JobState`` draws with its own
#: ``INTERRUPTED``, and the one the frontend's ``UNCERTAIN_RESULT`` sentence exists for.
#: ``handed_back`` (2026-11-24) for an agent's repeat of an analysis already under way, which stopped at its intake and
#: was handed that run (`agent/one_run.py`) — or, on the phase script's path, an agent's ask its cache answered with a
#: run already done: no answer of its own, nothing went wrong, and no person stopped it — the run it names in
#: ``handed_to`` answers its question.
InvStatus = Literal["running", "complete", "timed_out", "failed", "paused", "interrupted", "handed_back"]


# ── Kernel event spine (K2) — investigation lifecycle ─────────────────────────
# T3 kernel-leverage: investigations used to be invisible on the event spine (only
# the explorer emitted). Journaling each lifecycle transition HERE — at the single
# point every transition flows through — means every surface (ActivityLog, system
# panels, a second tab) sees an investigation start/finish/fail without polling,
# and reconciliation/supervision can build on a real event trail. Best-effort:
# the history row is the source of truth, so a failed emit never breaks the request.

def _inv_scope(c: sqlite3.Connection, inv_id: str) -> tuple[Optional[str], Optional[str]]:
    """(connection_id, canvas_id) for an investigation, so its events scope to the
    same connection/canvas the explorer's do."""
    try:
        row = c.execute(
            "SELECT connection_id, canvas_id FROM investigations WHERE id = ?", (inv_id,)
        ).fetchone()
        if row:
            return row["connection_id"], row["canvas_id"]
    except Exception:
        logger.debug("investigation scope lookup failed for %s", inv_id, exc_info=True)
    return None, None


def _emit_lifecycle(inv_id: str, kind: str, *, conn_id: Optional[str] = None,
                    canvas_id: Optional[str] = None, **payload: Any) -> None:
    """Append an `investigation.*` event to the kernel journal (best-effort)."""
    try:
        from pramanyx.kernel.ledger import Ledger
        from pramanyx.kernel.jobs import current_job_id
        Ledger.default().emit(
            kind, {"investigation_id": inv_id, **payload},
            conn_id=conn_id, canvas_id=canvas_id, job_id=current_job_id(),
        )
    except Exception:
        logger.debug("investigation lifecycle emit failed (%s)", kind, exc_info=True)


def _conn() -> sqlite3.Connection:
    c = connect_store(_DB_PATH)
    c.row_factory = sqlite3.Row
    return c


def _migrate_v2(c: sqlite3.Connection) -> None:
    """Additive columns + one-time backfills accumulated through 2026-07 (formerly a
    swallowed ALTER loop run on every init). Idempotent — safe on any DB state."""
    add_column_if_missing(c, "investigations", "status", "TEXT DEFAULT 'running'")
    add_column_if_missing(c, "investigations", "kind", "TEXT DEFAULT 'investigation'")
    add_column_if_missing(c, "investigations", "session_id", "TEXT")
    add_column_if_missing(c, "investigations", "canvas_id", "TEXT")             # launched-via-Canvas
    add_column_if_missing(c, "investigations", "origin_insight_id", "TEXT")     # drilled-finding provenance
    add_column_if_missing(c, "investigations", "org_id", f"TEXT NOT NULL DEFAULT '{DEFAULT_ORG_ID}'")  # DATA-06
    # Backfills for rows written before those columns existed (no-ops on fresh DBs).
    c.execute("UPDATE investigations SET status = 'complete' "
              "WHERE status = 'running' AND completed_at IS NOT NULL")
    c.execute("UPDATE investigations SET session_id = id "
              "WHERE kind = 'chat' AND (session_id IS NULL OR session_id = '')")


def _migrate_v3(c: sqlite3.Connection) -> None:
    """Persist the active user-agent on the run row so per-agent run history is
    joinable — ``agent_id`` lived
    only in the LangGraph checkpoint before, invisible to the history store).
    Additive + idempotent; existing rows default to '' (no agent)."""
    add_column_if_missing(c, "investigations", "agent_id", "TEXT NOT NULL DEFAULT ''")


def _migrate_v4(c: sqlite3.Connection) -> None:
    """R10 — persist the request's purpose tag (a named starter's provenance)
    on the run row, so runs are queryable
    per purpose the same way they are per agent. '' = a free-typed question."""
    add_column_if_missing(c, "investigations", "purpose", "TEXT NOT NULL DEFAULT ''")


def _migrate_v6(c: sqlite3.Connection) -> None:
    """Why a run failed, on the row that records THAT it failed.

    `fail_investigation` took a status and nothing else, so the reason was discarded at
    the one moment it was known and every failed investigation was unexplainable by
    construction. Measured 2026-09-06: run a0c735ef sat at status=failed, headline=None,
    hypotheses=0, queries=0, report={} — 878 seconds and not one word about why.

    Additive and defaulted, like every migration here; rows written before it read ''
    (unknown), which is honest rather than a fabricated cause."""
    add_column_if_missing(c, "investigations", "error", "TEXT NOT NULL DEFAULT ''")


def _migrate_v5(c: sqlite3.Connection) -> None:
    """CA-5 — per-thread metadata (the rail's rename).

    A thread's title was always DERIVED — the first question asked in it — which is a
    good default and a bad permanent name: the opening question is often the vaguest
    thing the user will say in that conversation. The override lives in its own table
    rather than as a column on ``investigations`` because a title belongs to the
    SESSION, and a session spans many rows; writing it onto every turn would have no
    single owner and would drift the moment one row was deleted.
    """
    c.execute("""
        CREATE TABLE IF NOT EXISTS chat_session_meta (
            session_id TEXT PRIMARY KEY,
            title      TEXT NOT NULL,
            org_id     TEXT NOT NULL DEFAULT '%s',
            renamed_at TEXT NOT NULL
        )
    """ % DEFAULT_ORG_ID)


def _migrate_v7(c: sqlite3.Connection) -> None:
    """PENDING item 23 — the trace a row was answered under, on the row.

    A guard fire lands in the durable guard log with its trace id (`GuardVerdicts.record`), and the only bridge
    from a trace to the question it answered was the session log, swept after 14 days — so after two weeks no fire
    could be tied to the question that caused it, which is what a training row needs. Additive; rows written before
    it read '' (unknown), and so does a row written outside any trace."""
    add_column_if_missing(c, "investigations", "trace_id", "TEXT NOT NULL DEFAULT ''")


def _migrate_v8(c: sqlite3.Connection) -> None:
    """Group conversations (2026-11-17; the user: "there cannot be shared conversations unless users add other users in
    it"). A thread has an owner — the person who began it — and the people they added; each turn records who asked it.
    Additive: a thread begun before this has no owner, and a turn no asker ('' — unknown)."""
    add_column_if_missing(c, "investigations", "asked_by", "TEXT NOT NULL DEFAULT ''")
    add_column_if_missing(c, "chat_session_meta", "owner", "TEXT NOT NULL DEFAULT ''")
    add_column_if_missing(c, "chat_session_meta", "members", "TEXT NOT NULL DEFAULT '[]'")


def _migrate_v9(c: sqlite3.Connection) -> None:
    """The run a repeat was handed (2026-11-24, `agent/one_run.py`): an agent asking again for an analysis already under
    way is handed that run, and its own row — 'handed_back' — names it, so a person's history opens the run that answers
    the question rather than drawing the repeat as stopped. Additive; every other row reads '' (handed nothing)."""
    add_column_if_missing(c, "investigations", "handed_to", "TEXT NOT NULL DEFAULT ''")


_MIGRATIONS = [
    Migration(2, "additive columns + backfills (through 2026-07)", _migrate_v2),
    Migration(3, "add agent_id (per-agent run history)", _migrate_v3),
    Migration(4, "add purpose (starter provenance)", _migrate_v4),
    Migration(5, "chat_session_meta (thread rename, CA-5)", _migrate_v5),
    Migration(6, "investigation failure reason (the row said failed and never why)",
              _migrate_v6),
    Migration(7, "trace id on the row (a guard fire outlives the 14-day session log)", _migrate_v7),
    Migration(8, "group conversations: a thread's owner and members, a turn's asker", _migrate_v8),
    Migration(9, "the run a repeat was handed (one run per question)", _migrate_v9),
]


def _ensure_schema(c: sqlite3.Connection) -> None:
    c.execute("""
        CREATE TABLE IF NOT EXISTS investigations (
            id TEXT PRIMARY KEY,
            question TEXT NOT NULL,
            connection_id TEXT NOT NULL,
            started_at TEXT NOT NULL,
            completed_at TEXT,
            status TEXT DEFAULT 'running',
            hypothesis_count INTEGER DEFAULT 0,
            query_count INTEGER DEFAULT 0,
            headline TEXT,
            report_json TEXT,
            error TEXT NOT NULL DEFAULT '',
            hypotheses_json TEXT,
            query_history_json TEXT,
            kind TEXT DEFAULT 'investigation',
            session_id TEXT
        )
    """)
    run_migrations(c, _MIGRATIONS, store="history")


def _trace_id() -> str:
    """The trace this row is written under ('' outside one) — see `_migrate_v7`."""
    try:
        from pramanyx.telemetry import current_trace_id
        return current_trace_id() or ""
    except Exception:  # noqa: BLE001 — a row is never lost for want of its trace
        return ""


def create_investigation(
    question: str,
    connection_id: str,
    canvas_id: Optional[str] = None,
    agent_id: str = "",
    purpose: str = "",
    session_id: str = "",
) -> str:
    """Insert a new in-progress row and return its ID.

    ``agent_id`` records the active user-agent (persona) the run executed under
    ('' when none), so the Agent Workspace can join run history per agent.
    ``purpose`` (R10) is the named starter's purpose tag ('' for a free-typed
    question) — the run's provenance, queryable like the agent.
    ``session_id`` (CA-0) files the run under the conversation it was asked in. Deep runs
    carried no session at all — both Direkteingabe specimens have session_id NULL — so a
    follow-up could not find the run it was following up on. Stamped when the caller has
    one; '' otherwise (the column stays NULL for a run asked outside any conversation).
    """
    inv_id = uuid.uuid4().hex[:8]
    c = _conn()
    ensure_once(c, _ensure_schema)
    c.execute(
        "INSERT INTO investigations (id, question, connection_id, canvas_id, started_at, status, org_id, agent_id, purpose, session_id, trace_id, asked_by) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (inv_id, question, connection_id, canvas_id, _now(), "running", current_org_id(), agent_id, purpose or "",
         (session_id or None), _trace_id(), person_now()),
    )
    c.commit()
    c.close()
    _emit_lifecycle(inv_id, "investigation.created", conn_id=connection_id,
                    canvas_id=canvas_id, question=question[:200])
    return inv_id


def complete_investigation(
    inv_id: str,
    report: Any,
    hypotheses: list,
    query_history: list,
    question: str = "",
    connection_id: str = "",
    skip_index: bool = False,
    origin_insight_id: Optional[str] = None,
    cache: bool = True,
) -> None:
    """Persist the final state and optionally index in Qdrant. Only called on clean completion.

    ``origin_insight_id`` records the briefing finding this investigation drilled, so the
    chain finding → investigation → report is queryable lineage (None for a cold start).
    ``cache`` False indexes the run's SQL as few-shot examples but not the run itself as a
    past investigation a later question could be answered from (a direct-mode run)."""
    report_dict = report.model_dump() if hasattr(report, "model_dump") else report
    hypotheses_list = [h.model_dump() if hasattr(h, "model_dump") else h for h in hypotheses]
    queries_list = [q.model_dump() if hasattr(q, "model_dump") else q for q in query_history]
    headline = report_dict.get("headline", "") if report_dict else ""

    c = _conn()
    ensure_once(c, _ensure_schema)
    c.execute(
        """UPDATE investigations SET
            completed_at = ?,
            status = 'complete',
            headline = ?,
            hypothesis_count = ?,
            query_count = ?,
            report_json = ?,
            hypotheses_json = ?,
            query_history_json = ?,
            origin_insight_id = COALESCE(?, origin_insight_id)
        WHERE id = ?""",
        (
            _now(), headline,
            len(hypotheses_list), len(queries_list),
            json.dumps(report_dict),
            json.dumps(hypotheses_list),
            json.dumps(queries_list),
            origin_insight_id,
            inv_id,
        ),
    )
    c.commit()
    _conn_scope, _canvas_scope = _inv_scope(c, inv_id)
    c.close()
    _emit_lifecycle(inv_id, "investigation.completed",
                    conn_id=connection_id or _conn_scope, canvas_id=_canvas_scope,
                    headline=(headline or "")[:200],
                    query_count=len(queries_list))
    # Phase 2 of the 2027 study — the run lands on its INQUIRY: hypotheses as claims with their
    # state, the open items with what would settle each, the typed verdict (answered ·
    # contradicted), the inquiry's own state. This is the one place every clean completion
    # passes, so booking here covers every caller. Best-effort: the row is the record of the run.
    try:
        from pramanyx.record.inquiry import attach_run_result
        attach_run_result(run_id=inv_id, connection_id=connection_id or _conn_scope or "", question=question,
                          report=report_dict if isinstance(report_dict, dict) else {}, hypotheses=hypotheses_list)
    except Exception as exc:  # noqa: BLE001
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the run completed; its inquiry could not be updated", counter="inquiry.attach",
                 conn_id=connection_id or _conn_scope or None)

    # Index in the agent's RAG — the run as a past investigation (not a direct query's:
    # `cache` False) and its clean SQL as few-shot examples (every run's, PENDING item 24).
    # Emitted via the platform ingestion seam so this module (platform db) never imports
    # the agent; the agent registers the "investigation_index" sink.
    if report_dict and not skip_index:
        key_findings = [f.get("claim", "") for f in (report_dict.get("key_findings") or [])]
        from pramanyx.kernel.registries.ingestion import ingest
        ingest("investigation_index", inv_id=inv_id, question=question, headline=headline,
               key_findings=key_findings, connection_id=connection_id, query_history=query_history,
               hypotheses=hypotheses_list, cache=cache)


def pause_investigation(inv_id: str) -> None:
    """Mark an investigation as paused, awaiting human feedback."""
    c = _conn()
    ensure_once(c, _ensure_schema)
    c.execute(
        "UPDATE investigations SET status = 'paused' WHERE id = ?",
        (inv_id,),
    )
    c.commit()
    _conn_scope, _canvas_scope = _inv_scope(c, inv_id)
    c.close()
    _emit_lifecycle(inv_id, "investigation.paused", conn_id=_conn_scope, canvas_id=_canvas_scope)


def fail_investigation(inv_id: str, status: InvStatus = "timed_out",
                       reason: str = "", *, when_running: bool = False, partial: Optional[dict] = None) -> bool:
    """Mark an investigation timed_out or failed, and say WHY.

    Deliberately does NOT index — partial results must not pollute the cache.

    ``reason`` is the whole point of this function's second life. It used to take a status
    and nothing else, so the cause was thrown away at the one moment anything knew it:
    measured 2026-09-06, a run sat at failed/878s with zero hypotheses, zero queries and
    no report, and nothing anywhere could say what happened. A caller that has an
    exception, a stall summary or a deadline passes it here; a caller that genuinely does
    not know passes nothing and the row honestly reads ''.
    """
    c = _conn()
    ensure_once(c, _ensure_schema)
    cur = c.execute(
        "UPDATE investigations SET completed_at = ?, status = ?, error = ? WHERE id = ?"
        + (" AND status = 'running'" if when_running else ""),
        (_now(), status, str(reason or "")[:2000], inv_id),
    )
    c.commit()
    if when_running and not cur.rowcount:
        c.close()
        return False          # it ended some other way first; what it recorded stands
    if partial:
        # What it finished before it stopped (2026-12-08): a run stopped at its time budget after 16 queries left a
        # row whose Activity read "Its record holds no stages". The stages it completed are kept on the row, marked
        # `partial` — never a report, never indexed, never replayed as an answer (`get_session_turns`).
        try:
            row = c.execute("SELECT report_json FROM investigations WHERE id = ?", (inv_id,)).fetchone()
            held = json.loads((row["report_json"] if row else "") or "{}") or {}
            if not held.get("phases"):
                held.update({**partial, "partial": True})
                c.execute("UPDATE investigations SET report_json = ? WHERE id = ?",
                          (json.dumps(held, default=str), inv_id))
                c.commit()
        except Exception as exc:  # noqa: BLE001 — the failure and its reason are already written
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "a stopped run's completed stages could not be kept on its row", counter="history.partial")
    _conn_scope, _canvas_scope = _inv_scope(c, inv_id)
    c.close()
    _emit_lifecycle(inv_id, "investigation.failed", conn_id=_conn_scope,
                    canvas_id=_canvas_scope, status=status)
    # Phase 2 of the 2027 study — every run books a TYPED verdict, never an empty result: the
    # reason is classified by code (out of budget · withheld · no definition · no data · tool
    # failed) and the inquiry, when the run has one, records it and stays open. Best-effort.
    try:
        from pramanyx.record.inquiry import attach_run_failure
        attach_run_failure(run_id=inv_id, connection_id=_conn_scope or "", status=status, reason=str(reason or ""))
    except Exception as exc:  # noqa: BLE001
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the run failed and was recorded; its typed verdict could not be booked",
                 counter="inquiry.verdict", conn_id=_conn_scope or None)
    return True


def save_chat_turn(
    question: str,
    connection_id: str,
    headline: str,
    sql: str,
    session_id: str = "",
    columns: list | None = None,
    rows: list | None = None,
    chart_type: str = "auto",
    tables_used: list | None = None,
    intent: str = "",
    approach: list | None = None,
    canvas_id: str | None = None,
    insight: dict | None = None,
    overview_report: dict | None = None,
    purpose: str = "",
    status: InvStatus = "complete",
    inv_id: str | None = None,
    team_run: str = "",
    metric_prompt: dict | None = None,
) -> str:
    """Persist a chat turn as a history row, linked to a session and
    (when run inside a Canvas) tagged with its canvas_id so Canvas history can
    scope to the specific Canvas rather than the whole connection.
    ``purpose`` (R10) — the named starter's tag when this turn was one.

    ``agent_id`` (Wave H3) is read from the ambient persona contextvar rather than
    threaded through, for the reason ``_write_answer_receipt`` reads it there too:
    this is the one place a quick answer becomes history, so reading it here
    attributes all four call sites by construction, and a fifth by default. The
    deep path stamps the same value explicitly via ``create_investigation``.
    Before this the column was simply never written on a chat row, so an agent's
    run history showed its deep runs and silently omitted every quick answer it
    gave — a per-agent page that reads confidently and counts a fraction.
    (``asyncio.to_thread``, which every caller uses, copies the context, so the
    persona survives the hop to the worker thread.)

    ``status`` defaults to ``complete`` because for most of this function's life that
    was the only turn worth saving — the persist runs after the answer is ready. An
    interrupted turn now saves too, as ``interrupted``, and the distinction has to reach
    the row: a partial answer filed as ``complete`` claims a verified result nobody
    produced, and every reader that counts completed turns would quietly count it.
    """
    try:
        from pramanyx.custom_agents.context import current_agent
        _a = current_agent()
        agent_id = _a.id if _a is not None else ""
    except Exception:
        _a = None
        agent_id = ""
    # Arc TC-1 — the turn names the agent that answered it as its receipt does, revision included, so "which
    # revision said this" is answerable from the turn.
    _agent_stamp = None
    if _a is not None:
        try:
            from pramanyx.custom_agents.context import answer_stamp
            _agent_stamp = answer_stamp(_a)
        except Exception:                   # noqa: BLE001 — a turn is never lost for want of its stamp
            _agent_stamp = None
    # ``inv_id`` (CP-4) — the caller's id when the turn already has one elsewhere (the
    # receipt a converse tool minted), so the row and the receipt share the key.
    inv_id = inv_id or uuid.uuid4().hex[:8]
    if not session_id:
        # One record for the coworker's two places (2026-11-20): a question the coworker asked as a step of its turn runs
        # with that turn's conversation in scope (`coworker:<session>`, set where the coworker claimed it), and is filed
        # in that conversation, not as a conversation of its own.
        from pramanyx.org.context import current_session_id
        ambient = current_session_id() or ""
        if ambient.startswith("coworker:"):
            session_id = ambient
    sid = session_id or uuid.uuid4().hex[:12]
    now = _now()
    c = _conn()
    ensure_once(c, _ensure_schema)
    report = {
        "headline": headline,
        "sql": sql,
        "columns": columns or [],
        "rows": (rows or [])[:1000],   # cap stored rows at 1 000
        "chart_type": chart_type,
        "tables_used": tables_used or [],
        "intent":      intent or "",
        "approach":    approach or [],
        **({"team_run": team_run} if team_run else {}),
        **({"metric_prompt": metric_prompt} if metric_prompt else {}),
        "insight":     insight or None,
        "overview_report": overview_report or None,   # the interesting-facts tour, when this was one
    }
    if _agent_stamp:
        report["agent"] = _agent_stamp
    c.execute(
        """INSERT INTO investigations
           (id, question, connection_id, canvas_id, started_at, completed_at,
            status, hypothesis_count, query_count, headline,
            report_json, kind, session_id, org_id, purpose, agent_id, trace_id, asked_by)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (inv_id, question, connection_id, canvas_id, now, now,
         status, 0, 0 if metric_prompt else 1, headline,
         json.dumps(report),
         "chat", sid, current_org_id(), purpose or "", agent_id, _trace_id(), person_now()),
    )
    c.commit()
    c.close()
    return inv_id


def pending_metric(session_id: str) -> dict | None:
    """Only the newest turn can invite a reply. Never fall back to a run ID or another asker."""
    if not session_id:
        return None
    c = _conn()
    try:
        ensure_once(c, _ensure_schema)
        row = c.execute(
            """SELECT question, CASE WHEN query_count = 0 THEN report_json END AS report_json, asked_by, kind
               FROM investigations
               WHERE session_id = ? AND org_id = ? ORDER BY started_at DESC, id DESC LIMIT 1""",
            (session_id, current_org_id()),
        ).fetchone()
        if not row or row["kind"] != "chat" or row["asked_by"] != person_now():
            return None
        prompt = (json.loads(row["report_json"] or "{}") or {}).get("metric_prompt")
        if prompt:
            return {"subject": row["question"], "binding": prompt["binding"]}
        return None
    finally:
        c.close()


def restate_chat_turn(inv_id: str, headline: str) -> bool:
    """A chat turn's answer as the person was given it (2026-11-20): the coworker asked the person's own question as a
    step and then answered them in its own words, so the step's row — its query, its rows and its receipt kept — reads
    that reply rather than holding the same question twice in one conversation. True when a turn was restated."""
    c = _conn()
    ensure_once(c, _ensure_schema)
    n = c.execute("UPDATE investigations SET headline = ? WHERE id = ? AND kind = 'chat'", (str(headline)[:4000], inv_id)).rowcount
    c.commit()
    c.close()
    return bool(n)


def attach_envelope(inv_id: str, envelope: dict | None, *, said: str = "", asked: str = "", took_ms: int = 0,
                    steps: list | None = None, tool_rows: tuple[str, ...] = (),
                    settled_narrative: dict | None = None) -> bool:
    """CP-4 — merge the folded answer envelope into a turn's ``report_json``, any kind.

    Written once, when the ask stream ends — the only moment every field exists (the
    quick path's narrative and follow-ups stream in after ``done``). A door that was not
    on the stream (an export, a scheduled send, a later reader) reads it back from here.

    A turn with NO row yet gets one. Measured on the first live receipt (2026-09-23): a
    converse turn that ran `run_sql` carried the id its receipt minted and no history row
    at all — the tool files a receipt, not a turn, and the converse body files a row only
    for a turn that called no tool. So the answer people were reading in Slack could not be
    exported or reloaded. The row is written here from the envelope's own fields, under the
    same id the receipt already carries, so the two share a key.
    """
    if not envelope or not inv_id:
        return False
    c = _conn()
    ensure_once(c, _ensure_schema)
    row = c.execute(
        "SELECT report_json FROM investigations WHERE id = ?", (inv_id,),
    ).fetchone()
    if not row:
        c.close()
        prov = envelope.get("provenance") or {}
        grid = envelope.get("grid") if isinstance(envelope.get("grid"), dict) else {}
        chart = envelope.get("chart") if isinstance(envelope.get("chart"), dict) else {}
        sql = [s for s in (prov.get("sql") or []) if s]
        if not (prov.get("connection_id") and (envelope.get("headline") or envelope.get("body"))):
            return False
        save_chat_turn(
            question=str(envelope.get("question") or ""),
            connection_id=str(prov["connection_id"]),
            headline=str(envelope.get("headline") or ""),
            sql=str(sql[-1]) if sql else "",
            session_id=str(prov.get("session_id") or ""),
            columns=list(grid.get("columns") or []),
            rows=list(grid.get("rows") or []),
            chart_type=str(chart.get("chart_type") or "auto"),
            tables_used=list(prov.get("tables_used") or []),
            inv_id=inv_id,
        )
        c = _conn()
        row = c.execute(
            "SELECT report_json FROM investigations WHERE id = ?", (inv_id,),
        ).fetchone()
        if not row:
            c.close()
            return False
    report = json.loads(row["report_json"] or "{}")
    report["envelope"] = envelope
    if settled_narrative is not None:
        report["insight"] = settled_narrative
    # What the reader saw, kept for a reload (2026-11-19): a conversation's answer arrives whole as its headline, many
    # lines long, while the row a tool filed holds that tool's headline, or the envelope's first sentence. And the
    # question in the person's own words, where the row was filed under a tool's (a deep analysis the conversation ran
    # asks its own). Each is kept only where it differs from what the row already says.
    whole = (said or "").strip()
    if "\n" in whole and whole != str(envelope.get("headline") or "").strip():
        report["said"] = whole
    if (asked or "").strip():
        report["asked"] = asked.strip()
    # how long the turn took and the tools it called, so a reload reads "Completed in … · N steps" as the live turn did
    if took_ms and took_ms > 0:
        report["took_ms"] = int(took_ms)
    if steps:
        report["steps"] = list(steps)[:60]
    c.execute(
        "UPDATE investigations SET report_json = ? WHERE id = ?",
        (json.dumps(report), inv_id),
    )
    # File the final answer and classify intermediate tool rows together.
    # Their SQL and receipts stay available by id and in query history.
    if tool_rows:
        c.executemany(
            """UPDATE investigations SET purpose = 'converse_step'
               WHERE id = ? AND kind = 'chat' AND COALESCE(purpose, '') = ''
                 AND status = 'complete' AND session_id != ''
                 AND (session_id, connection_id, org_id, asked_by) IN
                     (SELECT session_id, connection_id, org_id, asked_by
                      FROM investigations WHERE id = ? AND kind = 'chat' AND status = 'complete')""",
            [(key, inv_id) for key in set(tool_rows) if key and key != inv_id],
        )
    c.commit()
    c.close()
    return True


def update_chat_turn_insight(inv_id: str, insight: dict | None) -> bool:
    """Merge an insight dict into an existing chat turn's report_json."""
    if not insight:
        return False
    c = _conn()
    ensure_once(c, _ensure_schema)
    row = c.execute(
        "SELECT report_json FROM investigations WHERE id = ? AND kind = 'chat'",
        (inv_id,),
    ).fetchone()
    if not row:
        c.close()
        return False
    report = json.loads(row["report_json"] or "{}")
    report["insight"] = insight
    c.execute(
        "UPDATE investigations SET report_json = ? WHERE id = ?",
        (json.dumps(report), inv_id),
    )
    c.commit()
    c.close()
    return True

def update_chat_turn_headline(inv_id: str, headline: str) -> bool:
    """Set a chat turn's headline to the title its narrator wrote once the rows were read (`_narrated_title`), in the
    row and in its report, so a reload and History show what the reader was shown."""
    if not headline:
        return False
    c = _conn()
    ensure_once(c, _ensure_schema)
    row = c.execute(
        "SELECT report_json FROM investigations WHERE id = ? AND kind = 'chat'",
        (inv_id,),
    ).fetchone()
    if not row:
        c.close()
        return False
    report = json.loads(row["report_json"] or "{}")
    report["headline"] = headline
    c.execute(
        "UPDATE investigations SET headline = ?, report_json = ? WHERE id = ?",
        (headline, json.dumps(report), inv_id),
    )
    c.commit()
    c.close()
    return True


#: Idea 5 — how many re-checks one answer keeps. Each is a dated record of what the answer's
#: own query returned that day; older ones are superseded by the cap, never edited.
RECHECKS_KEPT = 30


def recent_chat_answers(since_iso: str, *, limit: int = 200) -> list[dict]:
    """Completed chat answers given since ``since_iso`` that carry a query result — the
    answers a re-check can re-run. Newest first; ``report`` is parsed."""
    c = _conn()
    ensure_once(c, _ensure_schema)
    rows = c.execute(
        """SELECT id, question, connection_id, completed_at, session_id, agent_id, org_id,
                  trace_id, report_json
           FROM investigations
           WHERE kind = 'chat' AND status = 'complete' AND completed_at >= ?
           ORDER BY completed_at DESC LIMIT ?""", (since_iso, int(limit)),
    ).fetchall()
    c.close()
    out = []
    for r in rows:
        report = json.loads(r["report_json"] or "{}")
        if report.get("sql") and report.get("columns") and report.get("rows"):
            out.append({**{k: r[k] for k in ("id", "question", "connection_id", "completed_at",
                                              "session_id", "agent_id", "org_id", "trace_id")},
                        "report": report})
    return out


def recheck_tallies(*, connection_id: Optional[str] = None, limit: int = 5000) -> tuple[int, int]:
    """Phase 1 of the 2027 study — the reference class "answers re-checked": ``(n, hits)`` over the
    chat answers that carry at least one MEASURED re-check (status changed or unchanged; an
    unchecked entry measured nothing). A hit is an answer none of whose re-checks found a change
    past the noise band. Newest ``limit`` such answers; a connection narrows it."""
    c = _conn()
    ensure_once(c, _ensure_schema)
    clause, params = "", []
    if connection_id:
        clause, params = " AND connection_id = ?", [connection_id]
    rows = c.execute(
        f"""SELECT report_json FROM investigations
            WHERE kind = 'chat' AND report_json LIKE '%"rechecks"%'{clause}
            ORDER BY completed_at DESC LIMIT ?""", (*params, int(limit)),
    ).fetchall()
    c.close()
    n = hits = 0
    for r in rows:
        try:
            statuses = [str(e.get("status")) for e in (json.loads(r["report_json"] or "{}").get("rechecks") or [])
                        if isinstance(e, dict) and e.get("status") in ("changed", "unchanged")]
        except (TypeError, ValueError) as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "a stored answer's report did not parse; it is left out of the re-check count",
                     counter="record.confidence_report_unreadable")
            continue
        if not statuses:
            continue
        n += 1
        hits += "changed" not in statuses
    return n, hits


def challenge_tallies(*, connection_id: Optional[str] = None, limit: int = 5000) -> tuple[int, int]:
    """Phase 1 of the 2027 study — the reference class "stated causes challenged": ``(n, hits)``
    over the deep analyses whose ``causal_checks.refutation`` records a check that RAN (survived or
    refuted; not run is not a case). A hit is a cause that survived."""
    c = _conn()
    ensure_once(c, _ensure_schema)
    clause, params = "", []
    if connection_id:
        clause, params = " AND connection_id = ?", [connection_id]
    rows = c.execute(
        f"""SELECT report_json FROM investigations
            WHERE kind != 'chat' AND report_json LIKE '%"causal_checks"%'{clause}
            ORDER BY completed_at DESC LIMIT ?""", (*params, int(limit)),
    ).fetchall()
    c.close()
    n = hits = 0
    for r in rows:
        try:
            checks = json.loads(r["report_json"] or "{}").get("causal_checks") or {}
        except (TypeError, ValueError) as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "a stored report did not parse; it is left out of the challenged-cause count",
                     counter="record.confidence_report_unreadable")
            continue
        status = str((checks.get("refutation") or {}).get("status") or "") if isinstance(checks, dict) else ""
        if status not in ("survived", "refuted"):
            continue
        n += 1
        hits += status == "survived"
    return n, hits


def recent_runs(since_iso: str, *, limit: int = 200) -> list[dict]:
    """TJ-3 — every completed run since ``since_iso`` that recorded a trace, chat turns and
    deep runs alike, newest first: ``{id, kind, question, connection_id, completed_at,
    trace_id, sql}`` — what the run label's distribution is read over."""
    c = _conn()
    ensure_once(c, _ensure_schema)
    rows = c.execute(
        """SELECT id, kind, question, connection_id, completed_at, trace_id, report_json
           FROM investigations
           WHERE status = 'complete' AND completed_at >= ? AND trace_id IS NOT NULL AND trace_id != ''
           ORDER BY completed_at DESC LIMIT ?""", (since_iso, int(limit)),
    ).fetchall()
    c.close()
    out = []
    for r in rows:
        try:
            report = json.loads(r["report_json"] or "{}")
        except (TypeError, ValueError):
            report = {}
        out.append({"id": r["id"], "kind": r["kind"] or "investigation", "question": r["question"],
                    "connection_id": r["connection_id"], "completed_at": r["completed_at"],
                    "trace_id": r["trace_id"], "sql": str((report or {}).get("sql") or "")[:2000]})
    return out


def by_trace(trace_id: str, *, limit: int = 20) -> list[dict]:
    """TJ-2 — every history row a run wrote, oldest first: the chat turn(s) answered under
    this trace, or the deep run whose id IS the trace (the deep path mints its trace from
    the investigation id). Each row carries its parsed report so a reader can take the
    answer, the envelope and the re-checks from one read."""
    if not trace_id:
        return []
    c = _conn()
    ensure_once(c, _ensure_schema)
    try:
        rows = c.execute(
            "SELECT * FROM investigations WHERE trace_id = ? OR id = ? "
            "ORDER BY started_at ASC LIMIT ?", (trace_id, trace_id, max(1, int(limit)))).fetchall()
    finally:
        c.close()
    out = []
    for r in rows:
        d = dict(r)
        for field in ("report_json", "hypotheses_json", "query_history_json"):
            raw = d.pop(field, None)
            try:
                d[field[:-5]] = json.loads(raw) if raw else None
            except (TypeError, ValueError):
                d[field[:-5]] = None
        out.append(d)
    return out


def get_chat_answer(inv_id: str) -> Optional[dict]:
    """One chat answer as ``recent_chat_answers`` shapes it, or None."""
    c = _conn()
    ensure_once(c, _ensure_schema)
    r = c.execute(
        """SELECT id, question, connection_id, completed_at, session_id, agent_id, org_id,
                  report_json
           FROM investigations WHERE id = ? AND kind = 'chat'""", (inv_id,),
    ).fetchone()
    c.close()
    if not r:
        return None
    return {**{k: r[k] for k in ("id", "question", "connection_id", "completed_at",
                                  "session_id", "agent_id", "org_id")},
            "report": json.loads(r["report_json"] or "{}")}


def append_recheck(inv_id: str, entry: dict) -> bool:
    """Idea 5 — add one re-check to a chat answer's ``report_json["rechecks"]``. Appended,
    never rewritten: what the answer said stays as it was said, and each re-check is its own
    dated record beside it."""
    c = _conn()
    ensure_once(c, _ensure_schema)
    try:
        # read-modify-write under a write lock: a manual and a daily re-check of the same answer
        # must both land, never one overwriting the other
        c.execute("BEGIN IMMEDIATE")
        row = c.execute(
            "SELECT report_json FROM investigations WHERE id = ? AND kind = 'chat'", (inv_id,),
        ).fetchone()
        if not row:
            c.rollback()
            return False
        report = json.loads(row["report_json"] or "{}")
        report["rechecks"] = (list(report.get("rechecks") or []) + [entry])[-RECHECKS_KEPT:]
        c.execute("UPDATE investigations SET report_json = ? WHERE id = ?",
                  (json.dumps(report, default=str), inv_id))
        c.commit()
        return True
    finally:
        c.close()


def last_activity_by_canvas() -> dict[str, str]:
    """Return {canvas_id: most-recent investigation started_at} for ranking
    Canvases by their latest activity."""
    c = _conn()
    ensure_once(c, _ensure_schema)
    rows = c.execute(
        """SELECT canvas_id, MAX(started_at) AS last
           FROM investigations
           WHERE canvas_id IS NOT NULL AND canvas_id != ''
           GROUP BY canvas_id""",
    ).fetchall()
    c.close()
    return {r["canvas_id"]: r["last"] for r in rows if r["last"]}


def queued_run_ids() -> set:
    """The runs whose deep-analysis job still waits for a free slot, by the id each job's payload names."""
    try:
        from pramanyx.kernel.ledger import Ledger
        return {str((j.get("payload") or {}).get("investigation_id")) for j in
                Ledger.default().jobs_where(kinds=["investigation"], states=["PENDING"], limit=500)
                if isinstance(j.get("payload"), dict) and (j.get("payload") or {}).get("investigation_id")}
    except Exception as exc:  # noqa: BLE001 — unread, nothing is spared: the sweep runs as it always did
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the queued runs could not be read; the stale sweep spares none", counter="history.queued")
        return set()


def sweep_stale_running(max_age_minutes: int = 60) -> int:
    """Mark investigations stuck in 'running' past max_age_minutes as 'failed'.
    These are orphaned by interrupted streams / restarts and otherwise clutter
    history with un-openable items. Returns the count updated.

    Each swept row journals an `investigation.failed` event: this is a terminal
    transition like any other, so the event spine must reflect it (otherwise a
    panel keeps showing the row as 'running' until its next poll, and the DB and
    journal disagree — the exact inconsistency T3 closes)."""
    from datetime import timedelta
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=max_age_minutes)).isoformat()
    c = _conn()
    ensure_once(c, _ensure_schema)
    rows = c.execute(
        "SELECT id, connection_id, canvas_id FROM investigations "
        "WHERE status = 'running' AND started_at < ?",
        (cutoff,),
    ).fetchall()
    # A run still waiting for a free slot is not orphaned: its door made its row as it claimed the question
    # (`agent/one_run.take`), and its queued job names it.
    waiting = queued_run_ids()
    rows = [r for r in rows if r["id"] not in waiting]
    if not rows:
        c.close()
        return 0
    ids = [r["id"] for r in rows]
    c.execute(
        f"UPDATE investigations SET status = 'failed', completed_at = ? "
        f"WHERE status = 'running' AND id IN ({','.join('?' * len(ids))})",
        (_now(), *ids),
    )
    c.commit()
    c.close()
    for r in rows:
        _emit_lifecycle(r["id"], "investigation.failed", conn_id=r["connection_id"],
                        canvas_id=r["canvas_id"], status="failed", reason="stale sweep (orphaned)")
    return len(rows)


def list_orphaned_running_investigations() -> list[dict]:
    """Investigations still 'running' at boot — orphaned by the prior process (a
    fresh process has nothing genuinely running). Each carries what crash-recovery
    needs; `id` is also the LangGraph checkpoint thread_id."""
    c = _conn()
    ensure_once(c, _ensure_schema)
    rows = c.execute(
        "SELECT id, connection_id, canvas_id, question FROM investigations WHERE status = 'running'"
    ).fetchall()
    c.close()
    return [dict(r) for r in rows]


#: The reason written on rows a process restart orphaned. The control-room error-rate
#: split matches this EXACTLY (pramanyx/routers/control_room.py imports it) — a guard
#: whose matching key drifts from its producer goes blind, so there is one definition.
#: It is a MATCHING KEY, not prose: the user-facing uncertainty wording
#: (kernel/jobs.py UNCERTAIN_RESULT) must never be appended here.
ORPHAN_REASON = "server restart (orphaned)"


def reconcile_orphaned_investigations() -> int:
    """Boot-time reconciliation: a freshly-started process has nothing genuinely
    running, so EVERY 'running' row is an orphan from the prior process. Fail all
    of them (regardless of age — unlike the periodic 60-min sweep) and journal an
    `investigation.failed` event for each, so the event spine narrates the
    recovery the same way the kernel narrates orphaned jobs. Returns the count."""
    c = _conn()
    ensure_once(c, _ensure_schema)
    rows = c.execute(
        "SELECT id, connection_id, canvas_id FROM investigations WHERE status = 'running'"
    ).fetchall()
    if not rows:
        c.close()
        return 0
    c.execute(
        "UPDATE investigations SET status = 'failed', completed_at = ? WHERE status = 'running'",
        (_now(),),
    )
    c.commit()
    c.close()
    for r in rows:
        _emit_lifecycle(r["id"], "investigation.failed", conn_id=r["connection_id"],
                        canvas_id=r["canvas_id"], status="failed", reason=ORPHAN_REASON)
    return len(rows)


# FL-6 — what counts as a thread's turn. Quick turns (kind='chat') always did;
# deep runs are FILED under the conversation (CA-0 stamped session_id) but were
# invisible to every thread read, so an agent-mode conversation reloaded as an
# empty page. Terminal deep rows now belong to the thread; a LIVE one stays out
# deliberately — the resume hub (FL-1) owns it, and restoring a running shell
# would duplicate against the resume stream's synthesized turn.
_THREAD_TURN_KINDS = ("(kind = 'chat' OR (kind = 'investigation'"
                      " AND status NOT IN ('running', 'paused')))")
_VISIBLE_THREAD_TURNS = _THREAD_TURN_KINDS + " AND COALESCE(purpose, '') != 'converse_step'"


def recent_executed_sql(connection_id: str = "", limit: int = 500) -> list[str]:
    """SQL this deployment actually RAN, newest first — the reliance signal.

    Read for :mod:`pramanyx.ontology.harvest`, which counts how many executed statements
    contain a candidate formula. Reliance is evidence about people (how many things lean
    on a definition), never about whether the definition is right — `authority` caps it
    and never lets it cross the verification tier.

    Chat turns store their statement inside `report_json`, so the extraction happens in
    Python rather than as a `json_extract` in SQL: this column has held several report
    shapes over time, and a shape that lost the key should yield NOTHING for that row
    rather than fail the whole read.
    """
    c = _conn()
    ensure_once(c, _ensure_schema)
    try:
        where, params = "WHERE report_json IS NOT NULL", []
        if connection_id:
            where += " AND connection_id = ?"
            params.append(connection_id)
        rows = c.execute(
            f"SELECT report_json FROM investigations {where} "
            "ORDER BY started_at DESC LIMIT ?", [*params, int(limit)]).fetchall()
    finally:
        c.close()
    out: list[str] = []
    for (blob,) in rows:
        try:
            sql = (json.loads(blob) or {}).get("sql")
        except (ValueError, TypeError):
            continue
        if isinstance(sql, str) and sql.strip():
            out.append(sql)
    return out


def get_session_turns(session_id: str) -> list[dict]:
    """Return all turns for a session, oldest first — quick chat turns AND the
    thread's terminal deep runs (FL-6, see ``_THREAD_TURN_KINDS``).
    Falls back to looking up by row id for single-turn legacy sessions.

    ``status`` rides along because not every saved turn is a finished one any more: a
    turn the user interrupted is filed as ``interrupted`` with whatever it had produced.
    A restore that dropped the column would render a partial answer as a complete one —
    the turn would look finished and simply be missing its tail, which is worse than not
    restoring it at all.

    ``kind`` rides along too: a deep row's ``report_json`` is the DEEP REPORT, not
    the quick-turn bundle, so it projects as ``deep_report`` (quick fields empty —
    every existing consumer, ``resolve_history`` included, stays type-stable and a
    deep turn contributes its question + headline to reconstructed memory)."""
    c = _conn()
    ensure_once(c, _ensure_schema)
    # DATA-06, same predicate `list_investigations` uses: a session's turns belong to the
    # org that ran them. Session ids are random, but "unguessable" is not an authorization
    # model — and CI-1's server-side memory reconstruction reads through here, so an
    # unscoped read would let a leaked id inject another tenant's questions and results
    # into this tenant's prompt. No-op in localhost mode.
    from pramanyx.security.authz import require_identity_enabled
    _org, _op = ((" AND org_id = ?", [current_org_id()])
                 if require_identity_enabled() else ("", []))
    rows = c.execute(
        f"""SELECT id, question, headline, report_json, started_at, status, kind, trace_id, asked_by,
                  canvas_id, COALESCE(handed_to, '') AS handed_to, COALESCE(error, '') AS error
           FROM investigations
           WHERE session_id = ? AND {_VISIBLE_THREAD_TURNS}{_org}
           ORDER BY started_at ASC""",
        (session_id, *_op),
    ).fetchall()
    # Fallback: maybe the caller passed a row id directly (old single-turn items)
    if not rows:
        rows = c.execute(
            f"""SELECT id, question, headline, report_json, started_at, status, kind, trace_id, canvas_id
               FROM investigations
               WHERE id = ? AND kind = 'chat'{_org}""",
            (session_id, *_op),
        ).fetchall()
    c.close()
    return _shaped_turns(rows)


def _shaped_turns(rows) -> list[dict]:
    """Stored turn rows as a thread restores them (`get_session_turns`, `get_run_turns`)."""
    result = []
    for index, r in enumerate(rows):
        d = dict(r)
        d["kind"] = d.get("kind") or "investigation"
        report = json.loads(d.pop("report_json") or "{}")
        # the question as the person asked it, where a tool filed the row under its own (`attach_envelope`)
        if isinstance(report, dict) and str(report.get("asked") or "").strip():
            d["question"] = str(report["asked"])
        # the answer's public receipt, from the envelope it was filed with: what draws its sources and "Why this number"
        # (a reload drew neither until 2026-11-19); absent on a turn filed before envelopes carried one
        env = report.get("envelope") if isinstance(report, dict) else None
        receipt = ((env.get("provenance") or {}).get("receipt_id") if isinstance(env, dict) else "") or ""
        if str(receipt).strip():
            d["receipt_id"] = str(receipt)
        # the answer object itself, as it was folded and filed: a reopened thread draws it, as the live turn did
        if isinstance(env, dict) and env:
            d["envelope"] = env
        if isinstance(report, dict) and report.get("took_ms"):
            d["took_ms"] = int(report["took_ms"])
        if isinstance(report, dict) and isinstance(report.get("steps"), list) and report["steps"]:
            d["steps"] = report["steps"]
        # a turn filed before its question was kept in the person's words: the question its answer was folded under
        if isinstance(report, dict) and not str(report.get("asked") or "").strip() and isinstance(env, dict) \
                and str(env.get("question") or "").strip():
            d["question"] = str(env["question"])
        if d["kind"] == "chat":
            if report.get("metric_prompt"):
                d["metric_prompt"] = True
                if index == len(rows) - 1 and d.get("asked_by") == person_now():
                    d["clarify"] = report["metric_prompt"]["event"]
            d["sql"]         = report.get("sql", "")
            d["columns"]     = report.get("columns", [])
            d["rows"]        = report.get("rows", [])
            d["chart_type"]  = report.get("chart_type", "auto")
            d["tables_used"] = report.get("tables_used", [])
            d["intent"]      = report.get("intent", "")
            d["approach"]    = report.get("approach", [])
            if report.get("team_run"):
                d["team_run"] = report["team_run"]
            d["insight"]     = report.get("insight", None)
            d["overview_report"] = report.get("overview_report", None)
            d["deep_report"] = None
            # the conversation's answer whole, as it was read live — the row keeps only its first sentence or a tool's
            if str(report.get("said") or "").strip():
                d["headline"] = str(report["said"])
            elif isinstance(env, dict) and str(env.get("body") or "").strip() and not report.get("insight"):
                # filed before the answer was kept whole: with no narrative of its own, the folded body is the rest of what
                # the conversation said after its first sentence (its tables were lifted into the grid, which shows them)
                d["headline"] = f"{str(env.get('headline') or d.get('headline') or '').strip()}\n\n{str(env['body']).strip()}".strip()
            # Idea 5 — the latest re-check that found the answer changed. Absent (not null)
            # when there is none, so a turn nobody re-checked projects exactly as before.
            # the LATEST re-check, and only while it says the answer has changed — a later re-check
            # that found the numbers back to what was said takes the banner down
            rechecks = [r for r in report.get("rechecks") or [] if r.get("status") in ("changed", "unchanged")]
            if rechecks and rechecks[-1].get("status") == "changed":
                d["latest_recheck"] = rechecks[-1]
            # Arc TC-1 — the agent that answered, with the revision it ran under, when the turn was stamped with
            # one. Absent otherwise, so an unstamped turn projects exactly as before.
            if report.get("agent"):
                d["agent"] = report["agent"]
        else:
            # FL-6 — report_json IS the deep report here. Quick fields stay
            # present-and-empty so every existing consumer is type-stable.
            # the stages a stopped run kept (`fail_investigation`'s ``partial``) are its record, not a report
            d["deep_report"] = report if isinstance(report, dict) and report and not report.get("partial") else None
            # …and they are what the run can still show: a run that stopped before its stopped report was written
            # (`analyst.stopped_report`, 2026-12-10) reopens on them (`routers/investigations._turn_to_ui_messages`)
            if isinstance(report, dict) and report.get("partial") and report.get("phases"):
                d["stopped_stages"] = report["phases"]
            d["sql"] = ""
            d["columns"], d["rows"] = [], []
            d["chart_type"] = "auto"
            d["tables_used"], d["approach"] = [], []
            d["intent"] = ""
            d["insight"] = None
            d["overview_report"] = None
            if not d.get("headline") and d["deep_report"]:
                d["headline"] = str(d["deep_report"].get("headline") or "")
        # Legacy rows predate the column being written by this path; they were all
        # complete by construction, so absence reads as complete rather than unknown.
        d["status"] = d.get("status") or "complete"
        result.append(_display_turn(d))
    return result


def get_run_turns(run_id: str) -> tuple[str, list[dict]]:
    """One run as a conversation restores it (2026-11-30: a past deep run opened in a panel of its own — its own header,
    tabs and an old composer with a depth picker — instead of in the conversation): the whole conversation it was part
    of, ``(session_id, turns)``, or the run alone, ``("", [turn])``, when it was asked outside one (an automation, an
    eval, an agent's door). ``("", [])`` for no such run, or one still running. Org-scoped as the session read is."""
    c = _conn()
    ensure_once(c, _ensure_schema)
    from pramanyx.security.authz import require_identity_enabled
    _org, _op = ((" AND org_id = ?", [current_org_id()])
                 if require_identity_enabled() else ("", []))
    row = c.execute(f"SELECT session_id FROM investigations WHERE id = ?{_org}", (run_id, *_op)).fetchone()
    if row is None:
        c.close()
        return "", []
    session = str(row[0] or "")
    if session:
        c.close()
        turns = get_session_turns(session)
        if any(str(t.get("id")) == run_id for t in turns):
            return session, turns
        c = _conn()
    rows = c.execute(
        f"""SELECT id, question, headline, report_json, started_at, status, kind, trace_id, asked_by,
                  COALESCE(handed_to, '') AS handed_to, COALESCE(error, '') AS error
           FROM investigations
           WHERE id = ? AND {_THREAD_TURN_KINDS}{_org}""",
        (run_id, *_op),
    ).fetchall()
    c.close()
    return "", _shaped_turns(rows)


def list_chat_sessions(connection_id: Optional[str] = None, *, limit: int = 30, person: str = "",
                       single_person: bool = True) -> list[dict]:
    """Recent chat sessions, newest activity first — the threads rail's read (CI-6a).

    One row per session: its id, the FIRST question as the title (what the user opened
    the thread with), the turn count, and the latest activity. Org-scoped with the same
    predicate ``get_session_turns`` uses — a rail that listed another tenant's thread
    titles would leak questions, which are content. No-op in localhost mode.
    """
    c = _conn()
    ensure_once(c, _ensure_schema)
    from pramanyx.security.authz import require_identity_enabled
    _org, _op = ((" AND org_id = ?", [current_org_id()])
                 if require_identity_enabled() else ("", []))
    _conn_sql, _conn_p = ((" AND connection_id = ?", [connection_id])
                         if connection_id else ("", []))
    rows = c.execute(
        f"""SELECT session_id,
                   MIN(started_at) AS first_at,
                   MAX(started_at) AS last_at,
                   COUNT(*) AS turns
           FROM investigations
           WHERE {_VISIBLE_THREAD_TURNS} AND session_id IS NOT NULL AND session_id != ''
                 {_conn_sql}{_org}
           GROUP BY session_id
           ORDER BY last_at DESC
           LIMIT ?""",
        # With sign-in, a person lists only their own threads and the ones they were added to (2026-11-17): read
        # further back, then keep theirs.
        (*_conn_p, *_op, max(1, min(int(limit), 100)) * (1 if single_person else 10)),
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        # The title is DERIVED from the opening question unless the user renamed the
        # thread (CA-5). `renamed` rides along so the rail can show which titles are
        # the user's own words rather than the first thing they happened to type.
        custom = c.execute(
            "SELECT title FROM chat_session_meta WHERE session_id = ?",
            (d["session_id"],),
        ).fetchone()
        first = c.execute(
            f"""SELECT question FROM investigations
               WHERE session_id = ? AND {_VISIBLE_THREAD_TURNS}{_org}
               ORDER BY started_at ASC LIMIT 1""",
            (d["session_id"], *_op),
        ).fetchone()
        title = (custom["title"] if custom else "") or (first["question"] if first else "")
        out.append({
            "session_id": d["session_id"],
            "title": title or "(untitled)",
            "renamed": bool(custom and custom["title"]),
            "turns": d["turns"],
            "last_at": d["last_at"],
        })
    c.close()
    kept = []
    for t in out:
        if not single_person and not may_see_thread(t["session_id"], person, single_person=False):
            continue
        people = thread_people(t["session_id"])
        t.update(owner=people["owner"], members=people["members"], shared=bool(people["members"]))
        kept.append(t)
        if len(kept) >= max(1, min(int(limit), 100)):
            break
    return kept


# ── group conversations (2026-11-17) ────────────────────────────────────────────────────────────────────────────
# The user: "there cannot be shared conversations unless users add other users in it". A thread is its owner's — the
# person who began it — and the people they add; nobody else lists it, reads it or asks in it. Each turn records who
# asked it, and is asked as them (the request is theirs). A thread begun before this has no owner: on an install
# without sign-in it is the one person's, as everything there is; with sign-in, nobody's but its askers'.


def person_now() -> str:
    """Who the running request is, as a thread names people: the signed-in person (their email), else the install's
    operator; lower-cased, without the ``user:`` a write's record puts in front."""
    from pramanyx.org.context import current_actor, current_user_id
    who = (current_user_id() or current_actor() or "").strip()
    return (who[5:] if who.startswith("user:") else who).lower()


def _clean_person(who: str) -> str:
    who = (who or "").strip().lower()
    return who[5:] if who.startswith("user:") else who


def thread_people(session_id: str) -> dict:
    """``{"owner", "members", "askers"}`` of a thread: who began it, who they added, who has asked in it."""
    c = _conn()
    ensure_once(c, _ensure_schema)
    row = c.execute("SELECT owner, members FROM chat_session_meta WHERE session_id = ?", (session_id,)).fetchone()
    askers = [r["asked_by"] for r in c.execute(
        "SELECT DISTINCT asked_by FROM investigations WHERE session_id = ? AND asked_by != ''", (session_id,)).fetchall()]
    c.close()
    try:
        members = [m for m in json.loads(row["members"] or "[]") if isinstance(m, str)] if row else []
    except ValueError:
        members = []
    return {"owner": (row["owner"] if row else "") or "", "members": members, "askers": askers}


def may_see_thread(session_id: str, person: str, *, single_person: bool) -> bool:
    """Whether ``person`` may list, read and ask in a thread: its owner or a member; a thread with no owner yet, its
    askers — or, on an install without sign-in, the one person."""
    if single_person:
        return True
    person = _clean_person(person)
    if not person:
        return False
    people = thread_people(session_id)
    if people["owner"]:
        return person == people["owner"] or person in people["members"]
    return bool(people["askers"]) and all(a == person for a in people["askers"])


def claim_thread(session_id: str, person: str) -> None:
    """A thread with no owner is its first asker's: they began it."""
    person = _clean_person(person)
    if not session_id or not person:
        return
    c = _conn()
    ensure_once(c, _ensure_schema)
    c.execute(
        "INSERT INTO chat_session_meta (session_id, title, org_id, renamed_at, owner, members) VALUES (?, '', ?, ?, ?, '[]') "
        "ON CONFLICT(session_id) DO UPDATE SET owner = excluded.owner WHERE chat_session_meta.owner = ''",
        (session_id, current_org_id() or DEFAULT_ORG_ID, datetime.now(timezone.utc).isoformat(), person))
    c.commit()
    c.close()


def set_thread_members(session_id: str, members: list[str]) -> list[str]:
    """The people a thread's owner added (each a person's sign-in email); its owner is never one of them."""
    owner = thread_people(session_id)["owner"]
    clean = sorted({_clean_person(m) for m in members if _clean_person(m) and _clean_person(m) != owner})[:50]
    c = _conn()
    ensure_once(c, _ensure_schema)
    c.execute("UPDATE chat_session_meta SET members = ? WHERE session_id = ?", (json.dumps(clean), session_id))
    c.commit()
    c.close()
    return clean


def rename_chat_session(session_id: str, title: str) -> bool:
    """Give a thread a name of the user's choosing. Returns False if no such thread.

    Org-scoped through the SAME existence check the reads use: a rename is a write
    keyed only by a session id, and session ids are random but not an authorization
    model (see :func:`get_session_turns`). An empty title CLEARS the override, so the
    thread falls back to its opening question rather than being stuck blank.
    """
    c = _conn()
    ensure_once(c, _ensure_schema)
    from pramanyx.security.authz import require_identity_enabled
    _org, _op = ((" AND org_id = ?", [current_org_id()])
                 if require_identity_enabled() else ("", []))
    owned = c.execute(
        f"SELECT 1 FROM investigations WHERE session_id = ? AND {_THREAD_TURN_KINDS}{_org} LIMIT 1",
        (session_id, *_op),
    ).fetchone()
    if not owned:
        c.close()
        return False
    clean = (title or "").strip()[:200]
    if clean:
        c.execute(
            "INSERT INTO chat_session_meta (session_id, title, org_id, renamed_at) "
            "VALUES (?, ?, ?, ?) ON CONFLICT(session_id) DO UPDATE SET "
            "title = excluded.title, renamed_at = excluded.renamed_at",
            (session_id, clean, current_org_id() or DEFAULT_ORG_ID,
             datetime.now(timezone.utc).isoformat()),
        )
    else:
        # Cleared: the title only — the thread's owner and members stay (group conversations, 2026-11-17).
        c.execute("UPDATE chat_session_meta SET title = '' WHERE session_id = ?", (session_id,))
    c.commit()
    c.close()
    return True


def unfile_session_deep_runs(session_id: str) -> int:
    """FL-6 — detach a thread's deep runs from it (``session_id`` → NULL).

    Deep runs are FILED under a conversation, not owned by it: they also serve
    Fleet, agent run history, and the answer receipt surface. Deleting a thread
    therefore unfiles them instead of deleting them — and must do so BEFORE
    ``delete_investigation``, whose id-OR-session_id predicate would otherwise
    take the runs down with the thread. Returns how many rows were unfiled."""
    c = _conn()
    ensure_once(c, _ensure_schema)
    from pramanyx.security.authz import require_identity_enabled
    _org, _op = ((" AND org_id = ?", [current_org_id()])
                 if require_identity_enabled() else ("", []))
    cur = c.execute(
        f"UPDATE investigations SET session_id = NULL "
        f"WHERE session_id = ? AND kind = 'investigation'{_org}",
        (session_id, *_op),
    )
    c.commit()
    n = cur.rowcount or 0
    c.close()
    return n


def chat_session_turn_ids(session_id: str) -> list[str]:
    """Every QUICK turn id filed under a thread, org-scoped — what a thread delete
    must purge one by one (each turn owns evidence claims and a vector entry keyed
    by ITS id, not the session's). Deep rows are deliberately absent: a thread
    delete UNFILES those (``unfile_session_deep_runs``), never purges them."""
    c = _conn()
    ensure_once(c, _ensure_schema)
    from pramanyx.security.authz import require_identity_enabled
    _org, _op = ((" AND org_id = ?", [current_org_id()])
                 if require_identity_enabled() else ("", []))
    rows = c.execute(
        f"SELECT id FROM investigations WHERE session_id = ? AND kind = 'chat'{_org}",
        (session_id, *_op),
    ).fetchall()
    c.close()
    return [r["id"] for r in rows]


def forget_chat_session_meta(session_id: str) -> None:
    """Drop a thread's title override — called when the thread itself is deleted, so a
    new session that reuses the id (they are random, but nothing forbids it) cannot
    inherit a stranger's name."""
    c = _conn()
    ensure_once(c, _ensure_schema)
    c.execute("DELETE FROM chat_session_meta WHERE session_id = ?", (session_id,))
    c.commit()
    c.close()


class _ReconstructedTurn:
    """A stored chat turn re-shaped to the attributes ``build_history_section`` reads
    (question · sql · columns · headline · key_rows). A tiny value object rather than a
    ``ChatHistoryTurn`` import, so the platform's history store never depends on a
    router request model. ``key_rows`` is derived from the stored rows the same way the
    client derives it — the first few rows — so a reference like "the top one" resolves
    against real values whether the history came from the client or the store."""
    __slots__ = ("question", "sql", "columns", "headline", "key_rows")

    def __init__(self, question, sql, columns, headline, key_rows):
        self.question = question
        self.sql = sql
        self.columns = columns
        self.headline = headline
        self.key_rows = key_rows


def reconstruct_session_history(session_id: str, *, limit: int = 12) -> list:
    """Rebuild a session's recent chat turns from the store, oldest→newest (CI-1).

    The conversation's memory is a property of the SESSION, not of whichever client
    happens to be holding it: a reload, a second device, an MCP client, a scheduled
    task or any non-web caller all address the same `session_id` and should see the
    same history. The web client sends its own in-memory `history`, which is fresher
    than the store (the save is best-effort and races the next turn); this is the
    fallback for every caller that sends none.

    Interrupted turns are excluded — a half-finished answer is not context to compose
    on. Empty on any error or unknown session (the caller then simply injects nothing,
    exactly as before CI-1)."""
    if not session_id:
        return []
    try:
        turns = get_session_turns(session_id)
    except Exception:
        return []
    from pramanyx.answer.collab import declined
    out: list = []
    for t in turns:
        if (t.get("metric_prompt") or (t.get("status") or "complete") != "complete"
                or (not t.get("sql") and declined(t.get("headline") or ""))):
            continue
        if not (t.get("question") or "").strip():
            continue
        rows = t.get("rows") or []
        out.append(_ReconstructedTurn(
            question=t.get("question", ""),
            sql=t.get("sql", "") or "",
            columns=t.get("columns", []) or [],
            headline=t.get("headline", "") or "",
            key_rows=[r for r in rows[:3]],
        ))
    return out[-limit:]


def _normalize_question(q: str) -> str:
    """A question reduced to its comparable core: lowercase, whitespace collapsed,
    trailing punctuation dropped. Deliberately NOT stemming or synonym-matching — the
    near-miss case belongs to the semantic seam (``tools/prior_analyses``), and a
    normaliser that guesses would surface a DIFFERENT question's answer as this one's
    history, which is worse than surfacing nothing."""
    import re as _re
    return _re.sub(r"\s+", " ", (q or "").strip().lower()).rstrip("?.! ")


def _compact_result(report: dict) -> str:
    """The prior turn's answer VALUE in one short line, or "".

    A single cell renders bare ("5009"); a small grid renders as up to three
    ``label=value`` pairs. Bounded hard — this rides in a prompt, and a recall block
    that pastes an old result set would both cost budget and invite the model to
    quote stale rows instead of comparing against them."""
    try:
        cols = report.get("columns") or []
        rows = report.get("rows") or []
        # A STRING is iterable, and a stored report whose `rows` is one would render as
        # a per-character list ("n; o; t") — the same shape as the route-mix payload bug
        # where a stringified list was tallied by character. Require real sequences.
        if not isinstance(rows, (list, tuple)) or not isinstance(cols, (list, tuple)):
            return ""
        if not rows or not cols:
            return ""
        if len(rows) == 1 and len(cols) == 1:
            return str(rows[0][0])[:60]
        parts = []
        for r in rows[:3]:
            if not r or not isinstance(r, (list, tuple)):
                continue
            label = str(r[0])[:28]
            value = str(r[-1])[:20] if len(r) > 1 else ""
            parts.append(f"{label}={value}" if value else label)
        return "; ".join(parts)[:160]
    except Exception:
        return ""


def find_prior_answers(question: str, connection_id: str, *,
                       exclude_session: str = "", limit: int = 2) -> list[dict]:
    """Answers this same question got in EARLIER sessions on this connection (CI-1b).

    CI-0 measured 46 questions asked three or more times — "where are we losing money?"
    52 times — each starting cold because conversation memory is per session. This is
    the cross-session half: the same question, asked before, on the same data.

    Matching is deterministic (normalised equality), for three reasons that all point
    the same way: the measured repeats ARE verbatim repeats, so exact matching catches
    the real case; it is one indexed SELECT with no embedding round-trip, which the
    latency-sensitive quick path cannot afford (the semantic seam already serves the
    deep path, where a round-trip is affordable); and a false match here would hand the
    model another question's answer as this one's history — a fabrication channel, not
    a recall feature.

    Scoped to the connection (the same words against different data are a different
    question) and excluding the current session (those turns are already the
    conversation history). Newest first. Empty on any error."""
    if not (question or "").strip() or not connection_id:
        return []
    try:
        target = _normalize_question(question)
        if not target:
            return []
        c = _conn()
        ensure_once(c, _ensure_schema)
        # DATA-06 — recall crosses SESSIONS, so it must not cross tenants: the row's own
        # org is the predicate, the same one list_investigations uses. The route layer
        # already blocks a cross-org conn_id (SE-0), which makes this defence in depth
        # rather than the only guard — and the memory it feeds goes straight into a
        # prompt, where a foreign row would arrive as this tenant's own history.
        from pramanyx.security.authz import require_identity_enabled
        _org, _op = ((" AND org_id = ?", [current_org_id()])
                     if require_identity_enabled() else ("", []))
        rows = c.execute(
            f"""SELECT id, question, headline, report_json, started_at, session_id, asked_by
               FROM investigations
               WHERE connection_id = ? AND kind = 'chat'{_org}
                 AND (status IS NULL OR status = 'complete')
               ORDER BY started_at DESC
               LIMIT 400""",
            (connection_id, *_op),
        ).fetchall()
        c.close()
        # An answer a person said was wrong is not an "earlier answer" to compare against (2026-12-09, the audit: a
        # rejected 0.1285 was handed back as the baseline beside its own correction). The verdict store is the
        # authority — an answer whose latest standing verdict is reject or correct — and when it cannot be read no
        # earlier answer is recalled at all: an unchecked recall may be the rejected one.
        # Read through the platform's seam (`kernel.registries.verdicts`): the verdict store is the agent's. A reader
        # that fails raises, and the `except` below recalls nothing.
        from pramanyx.answer.collab import declined
        from pramanyx.kernel.registries.verdicts import overruled_answers as _overruled_answers
        overruled_answers = _overruled_answers(connection_id)
        out: list[dict] = []
        seen_sessions: set[str] = set()
        for r in rows:
            d = dict(r)
            if _normalize_question(d.get("question", "")) != target:
                continue
            if d.get("id") in overruled_answers:
                continue
            sid = d.get("session_id") or ""
            if exclude_session and sid == exclude_session:
                continue
            if sid and sid in seen_sessions:
                continue          # one answer per prior session, not every turn in it
            seen_sessions.add(sid)
            report = json.loads(d.pop("report_json") or "{}")
            if report.get("metric_prompt") or declined(d.get("headline") or report.get("headline") or ""):
                continue
            out.append({
                "question": d.get("question", ""),
                "headline": d.get("headline", "") or report.get("headline", ""),
                "asked_at": d.get("started_at", ""),
                "session_id": sid,
                # who asked it: an answer is recalled for another person only where it cannot show them what their
                # access policy hides (`routers/investigations.resolve_prior_answers`)
                "asked_by": _clean_person(d.get("asked_by") or ""),
                # The VALUE the prior turn produced, not just its title. Without it the
                # recall block cannot support the comparison it asks for: most stored
                # headlines are captions ("Returns table row count"), so "unchanged or
                # what moved" would have nothing to be measured against. Live-checked
                # against the most-repeated real question, whose two prior answers were
                # both captions.
                "prior_result": _compact_result(report),
            })
            if len(out) >= limit:
                break
        return out
    except Exception:
        return []


def asked_before(question: str, connection_id: str, *, scan: int = 2000) -> dict:
    """What is already on record for this exact question on this connection, for a PERSON to see
    before anything runs (Home's "Ask, with memory").

    `find_prior_answers` serves the model and reads quick answers only; the measured repeats are
    mostly deep runs — "Which 10 product categories brought in the most revenue in the last 6
    months…" ran 13 times in two days as `investigation` rows (2026-10-05) and nothing told the
    person it was answered. Same matching (normalised equality), same tenancy predicate, both
    kinds. ``{"count": 0}`` when nothing matches or the history cannot be read."""
    empty = {"count": 0, "first_at": "", "last_at": "", "latest": None}
    if not (question or "").strip() or not connection_id:
        return empty
    try:
        target = _normalize_question(question)
        if not target:
            return empty
        c = _conn()
        ensure_once(c, _ensure_schema)
        from pramanyx.security.authz import require_identity_enabled
        _org, _op = ((" AND org_id = ?", [current_org_id()])
                     if require_identity_enabled() else ("", []))
        rows = c.execute(
            f"""SELECT id, question, headline, started_at, kind
               FROM investigations
               WHERE connection_id = ? AND kind IN ('chat', 'investigation'){_org}
                 AND (status IS NULL OR status = 'complete')
               ORDER BY started_at DESC
               LIMIT ?""",
            (connection_id, *_op, int(scan)),
        ).fetchall()
        c.close()
        hits = [dict(r) for r in rows if _normalize_question(dict(r).get("question", "")) == target]
        if not hits:
            return empty
        latest = _display_turn(hits[0])
        return {"count": len(hits), "first_at": hits[-1].get("started_at", ""),
                "last_at": latest.get("started_at", ""),
                "latest": {"id": latest.get("id", ""), "kind": latest.get("kind", ""),
                           "headline": latest.get("headline", "") or "",
                           "asked_at": latest.get("started_at", "")}}
    except Exception:
        return empty


def fail_if_running(inv_id: str, reason: str, partial: Optional[dict] = None) -> bool:
    """Mark a run failed with ``reason`` when — and only when — it is still 'running': a run that completed, failed, or
    paused for a person keeps what it recorded, even one that completed a moment before (the test and the write are
    one statement). True when this call ended it. The one test every caller that reconciles a run's end makes (the K1
    bridge, `agent/analyst.run_analyst`)."""
    return bool(inv_id) and fail_investigation(inv_id, status="failed", reason=reason, when_running=True,
                                               partial=partial)


def stop_with_report(inv_id: str, reason: str, report: dict) -> bool:
    """A run that stopped on the way and published what it had finished (`agent/analyst.stopped_report`): 'failed',
    with why, and the partial report as its report — said as one by its own first line, so a reopened conversation
    draws it (a stopped run's bare stages, `partial`, are never drawn as an answer). Written only while the run is
    still 'running'; True when this call ended it. Not indexed: a stopped run is not an answer to replay."""
    if not inv_id:
        return False
    c = _conn()
    ensure_once(c, _ensure_schema)
    cur = c.execute(
        "UPDATE investigations SET completed_at = ?, status = 'failed', error = ?, report_json = ?, headline = ? "
        "WHERE id = ? AND status = 'running'",
        (_now(), str(reason or "")[:2000], json.dumps({k: v for k, v in report.items() if k != "partial"}, default=str),
         str(report.get("headline") or "")[:500], inv_id),
    )
    c.commit()
    wrote = bool(cur.rowcount)
    _conn_scope, _canvas_scope = _inv_scope(c, inv_id) if wrote else (None, None)
    c.close()
    if wrote:
        _emit_lifecycle(inv_id, "investigation.failed", conn_id=_conn_scope, canvas_id=_canvas_scope, status="failed")
        try:                                  # the typed verdict every stopped run books (`fail_investigation`)
            from pramanyx.record.inquiry import attach_run_failure
            attach_run_failure(run_id=inv_id, connection_id=_conn_scope or "", status="failed", reason=str(reason or ""))
        except Exception as exc:  # noqa: BLE001
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "the run stopped and was recorded; its typed verdict could not be booked",
                     counter="inquiry.verdict", conn_id=_conn_scope or None)
    return wrote


def hand_back_investigation(inv_id: str, reason: str, handed_to: str = "") -> bool:
    """A run that stopped because the same analysis was already under way (`agent/one_run.py`), or already done (the
    phase script's cache): 'handed_back', naming the run it was handed (``handed_to``) and what it was told, written
    only while it is still 'running' — one
    statement, so a cancel or an end recorded first stands. Not a failure: no failure event and no failed verdict is
    booked for it. True when this call wrote."""
    if not inv_id:
        return False
    c = _conn()
    ensure_once(c, _ensure_schema)
    cur = c.execute(
        "UPDATE investigations SET completed_at = ?, status = 'handed_back', error = ?, handed_to = ? "
        "WHERE id = ? AND status = 'running'",
        (_now(), str(reason or "")[:2000], str(handed_to or ""), inv_id),
    )
    c.commit()
    wrote = bool(cur.rowcount)
    _conn_scope, _canvas_scope = _inv_scope(c, inv_id) if wrote else (None, None)
    c.close()
    if wrote:
        _emit_lifecycle(inv_id, "investigation.handed_back", conn_id=_conn_scope, canvas_id=_canvas_scope)
    return wrote


def adopt_investigation(inv_id: str, connection_id: str) -> bool:
    """A run takes on the row its door made as it claimed the question (`agent/one_run.take`): started now — the time it
    waited for a free slot is not its run time, which the stale sweep reads — and on the connection its scope resolved
    to. Only while the row is still 'running'. True when it was taken on."""
    if not inv_id:
        return False
    c = _conn()
    ensure_once(c, _ensure_schema)
    cur = c.execute("UPDATE investigations SET started_at = ?, connection_id = COALESCE(NULLIF(?, ''), connection_id) "
                    "WHERE id = ? AND status = 'running'", (_now(), connection_id or "", inv_id))
    c.commit()
    c.close()
    return bool(cur.rowcount)


def normalized_question(q: str) -> str:
    """A question as two asks of it compare (:func:`_normalize_question`) — public, for the doors that match one."""
    return _normalize_question(q)


def investigation_counts_since(days: int = 7) -> dict:
    """Org-scoped started/completed counts over a trailing day window (SP-1 read).

    Comparisons run on the DAY substring of ``started_at`` rather than the full
    timestamp: this store has carried both ISO-``T`` and space-separated forms, and a
    lexical compare across the two silently drops boundary-day rows. Day granularity
    is the question's own granularity ("runs in the last seven days"), so nothing is
    lost by refusing the finer, format-fragile compare.
    """
    from datetime import datetime, timedelta, timezone
    days = max(1, min(int(days or 7), 366))
    floor_day = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    org = current_org_id()
    c = _conn()
    ensure_once(c, _ensure_schema)
    try:
        row = c.execute(
            "SELECT COUNT(*) AS started, "
            "       SUM(CASE WHEN status NOT IN ('running','paused') THEN 1 ELSE 0 END) AS finished, "
            "       SUM(CASE WHEN status IN ('failed','timed_out','error') THEN 1 ELSE 0 END) AS failed "
            "FROM investigations WHERE substr(started_at,1,10) >= ? AND (org_id = ? OR ? = '')",
            (floor_day, org, org),
        ).fetchone()
        started = int(row["started"] or 0)
        finished = int(row["finished"] or 0)
        failed = int(row["failed"] or 0)
        # `finished` means "no longer running" and INCLUDES the failures — the live
        # drive proved a reader (human or model) hears "34 finished and 5 failed" as
        # disjoint buckets. `succeeded` is the word people actually mean, so it is a
        # field, not an inference left to the narrator.
        return {"window_days": days, "since_day": floor_day,
                "started": started,
                "finished": finished,
                "succeeded": max(finished - failed, 0),
                "failed": failed}
    finally:
        c.close()


def investigations_by_month(months: int = 6) -> dict:
    """Per-month started counts for the trailing ``months`` calendar months, plus the
    mean — the cadence read (SP-1). Month key is ``substr(started_at, 1, 7)``, which is
    format-proof across the ISO-``T`` and space forms for the same reason as above.
    Months with zero runs are present in the result: an absent month reads as "no
    data", and only an explicit zero is the true claim.
    """
    from datetime import datetime, timezone
    months = max(1, min(int(months or 6), 36))
    now = datetime.now(timezone.utc)
    keys = []
    y, m = now.year, now.month
    for _ in range(months):
        keys.append(f"{y:04d}-{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    keys.reverse()
    org = current_org_id()
    c = _conn()
    ensure_once(c, _ensure_schema)
    try:
        rows = c.execute(
            "SELECT substr(started_at,1,7) AS month, COUNT(*) AS n FROM investigations "
            "WHERE substr(started_at,1,7) >= ? AND (org_id = ? OR ? = '') GROUP BY month",
            (keys[0], org, org),
        ).fetchall()
        by = {r["month"]: int(r["n"]) for r in rows}
        series = [{"month": k, "started": by.get(k, 0)} for k in keys]
        avg = round(sum(p["started"] for p in series) / len(series), 1) if series else 0.0
        return {"months": months, "series": series, "monthly_average": avg}
    finally:
        c.close()


def delete_investigation(inv_id: str) -> bool:
    """Delete a history line item. Matches either a single investigation row by
    its ``id`` OR a whole chat session by ``session_id`` (history collapses chat
    turns into one item keyed by session_id). Returns True if anything deleted."""
    c = _conn()
    ensure_once(c, _ensure_schema)
    cursor = c.execute(
        "DELETE FROM investigations WHERE id = ? OR session_id = ?",
        (inv_id, inv_id),
    )
    deleted = cursor.rowcount > 0
    c.commit()
    c.close()
    return deleted


def purge_connection(connection_id: str) -> int:
    """Delete every investigation/chat row for a connection (catalog delete
    cascade). Returns the number of rows removed."""
    c = _conn()
    ensure_once(c, _ensure_schema)
    n = c.execute("DELETE FROM investigations WHERE connection_id = ?",
                  (connection_id,)).rowcount
    c.commit()
    c.close()
    return n


def purge_schema(connection_id: str, schema: str,
                 canvas_ids: Optional[list[str]] = None) -> list[str]:
    """Delete investigations/chat tied to a removed schema and return their ids (so the
    caller can purge the evidence claims). A row matches if it ran in one of ``canvas_ids``
    OR its stored SQL/report references the schema-qualified ``schema.`` (the form pramanyx
    emits, since it pins search_path and qualifies tables)."""
    c = _conn()
    ensure_once(c, _ensure_schema)
    like = f"%{schema}.%"
    ids = {
        r["id"] for r in c.execute(
            "SELECT id FROM investigations WHERE connection_id=? AND "
            "(query_history_json LIKE ? OR report_json LIKE ?)",
            (connection_id, like, like),
        ).fetchall()
    }
    if canvas_ids:
        ph = ",".join("?" for _ in canvas_ids)
        ids.update(r["id"] for r in c.execute(
            f"SELECT id FROM investigations WHERE canvas_id IN ({ph})", canvas_ids
        ).fetchall())
    if ids:
        ph = ",".join("?" for _ in ids)
        c.execute(f"DELETE FROM investigations WHERE id IN ({ph})", list(ids))
        c.commit()
    c.close()
    return list(ids)


def list_investigation_ids(connection_id: str, canvas_id: Optional[str] = None,
                           limit: int = 500) -> list[str]:
    """Return investigation IDs in a scope, newest-first. Used to scope the evidence
    ledger (which keys only by investigation_id) to a connection / canvas."""
    c = _conn()
    ensure_once(c, _ensure_schema)
    if canvas_id:
        rows = c.execute(
            "SELECT id FROM investigations WHERE connection_id = ? AND canvas_id = ? "
            "ORDER BY started_at DESC LIMIT ?",
            (connection_id, canvas_id, limit),
        ).fetchall()
    else:
        rows = c.execute(
            "SELECT id FROM investigations WHERE connection_id = ? "
            "ORDER BY started_at DESC LIMIT ?",
            (connection_id, limit),
        ).fetchall()
    return [r["id"] for r in rows]


def all_investigation_ids(connection_ids: Optional[list[str]] = None) -> list[str]:
    """Every investigation row id, optionally restricted to a set of connections.
    ``connection_ids=None`` means platform-wide; an empty list means none. Used by
    the bulk-clear cascade to resolve evidence/vector cleanup before deleting rows."""
    c = _conn()
    ensure_once(c, _ensure_schema)
    if connection_ids is None:
        rows = c.execute("SELECT id FROM investigations").fetchall()
    elif not connection_ids:
        rows = []
    else:
        ph = ",".join("?" for _ in connection_ids)
        rows = c.execute(
            f"SELECT id FROM investigations WHERE connection_id IN ({ph})",
            connection_ids,
        ).fetchall()
    c.close()
    return [r["id"] for r in rows]


def investigation_connection_ids(connection_ids: Optional[list[str]] = None) -> list[str]:
    """Distinct, non-empty connection ids that have investigations (optionally within
    a given set) — lets the bulk-clear cascade purge vector points by connection."""
    c = _conn()
    ensure_once(c, _ensure_schema)
    if connection_ids is None:
        rows = c.execute(
            "SELECT DISTINCT connection_id FROM investigations "
            "WHERE connection_id IS NOT NULL AND connection_id != ''"
        ).fetchall()
    elif not connection_ids:
        rows = []
    else:
        ph = ",".join("?" for _ in connection_ids)
        rows = c.execute(
            f"SELECT DISTINCT connection_id FROM investigations "
            f"WHERE connection_id IN ({ph}) AND connection_id IS NOT NULL AND connection_id != ''",
            connection_ids,
        ).fetchall()
    c.close()
    return [r["connection_id"] for r in rows]


def purge_ids(inv_ids: list[str]) -> int:
    """Delete the given investigation rows by id. Returns rows removed."""
    if not inv_ids:
        return 0
    c = _conn()
    ensure_once(c, _ensure_schema)
    ph = ",".join("?" for _ in inv_ids)
    n = c.execute(f"DELETE FROM investigations WHERE id IN ({ph})", inv_ids).rowcount
    c.commit()
    c.close()
    return n


#: The statuses of a run that ended without an answer — the run list's "Didn't finish".
UNFINISHED_STATUSES: tuple[str, ...] = ("failed", "timed_out", "interrupted", "cancelled")
#: What ``list_investigations(kind=...)`` takes: every run, the deep analyses only, or the conversations only.
RUN_KINDS: tuple[str, ...] = ("", "investigation", "chat")


def _like(text: str) -> str:
    """A LIKE pattern matching ``text`` anywhere, its own ``%`` and ``_`` taken literally (escaped with ``\\``)."""
    t = (text or "").strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{t}%"


def _latest_chats(c, scope, args, limit, *, match="", params=()):
    # Filter author and tenancy BEFORE ranking. A hit on any turn still finds its thread.
    return c.execute(
        f"""WITH turns AS (
              SELECT session_id, connection_id, started_at, completed_at, question, headline,
                     canvas_id, agent_id, COUNT(*) OVER (PARTITION BY session_id, connection_id) AS n,
                     ROW_NUMBER() OVER (PARTITION BY session_id, connection_id ORDER BY started_at DESC, id DESC) AS pos,
                     MAX(CASE WHEN 1=1{match} THEN 1 ELSE 0 END)
                         OVER (PARTITION BY session_id, connection_id) AS matched
                FROM investigations
               WHERE kind = 'chat' AND session_id IS NOT NULL AND session_id != ''{scope}
            )
            SELECT session_id AS id, question, connection_id, started_at, completed_at,
                   'complete' AS status, 0 AS hypothesis_count, n AS query_count, headline,
                   'chat' AS kind, session_id, canvas_id, COALESCE(agent_id, '') AS agent_id
              FROM turns WHERE pos=1 AND matched=1
             ORDER BY started_at DESC LIMIT ?""",
        (*params, *args, limit),
    ).fetchall()


def _display_turn(row):
    """Retire legacy labels on read without changing historical evidence."""
    import re
    if row.get("kind") != "chat":
        return row
    from pramanyx.answer.disclosure import project_chat
    project_chat(row)
    if isinstance(row.get("report"), dict):
        row["report"].pop("metric_prompt", None)
        project_chat(row["report"])
    for item in (row, row.get("envelope")):
        if isinstance(item, dict) and item.get("headline"):
            item["headline"] = re.sub(r"^OpenAI team · [2-4] specialists · ", "", item["headline"])
    if row.get("intent") == "OpenAI agent":
        row["intent"] = "Analyst"
    if row.get("approach") and row["approach"][0] == "OpenAI agent · one approved metric":
        row["approach"][0] = "One approved metric"
    return row


def list_investigations(limit: int = 50, *, asked_by: str = "", offset: int = 0, kind: str = "", q: str = "",
                        status: str = "", connection_ids: Optional[set] = None, run_id: str = "") -> list[dict]:
    """Return summary rows newest-first, collapsing chat turns unless an exact turn is requested. ``asked_by`` keeps the rows
    one person asked (group conversations, 2026-11-17: a person's own coworker lists their own questions).

    Every run, not a window of them (R7b, 2026-12-09: the run list read the newest 50 of 1,930 and searched only those,
    so a real run of 1 December answered "No run matches."): ``offset`` pages, and the filters narrow in SQL, before the
    page is cut — ``kind`` (``investigation`` / ``chat``), ``q`` (words in the question, the answer's headline or the
    run's id; a conversation matches when any of its turns does), ``status`` (``unfinished``: ended without an answer —
    a conversation turn is never one; ``paused``: waiting at a gate) and ``connection_ids`` (a workspace's connections; an empty set holds nothing).
    Each part is read to ``offset + limit`` rows and the merge is cut, so a page is the same page however the parts
    interleave."""
    if kind not in RUN_KINDS:
        raise ValueError(f"kind must be one of {RUN_KINDS}")
    if connection_ids is not None and not connection_ids:
        return []
    upto = max(0, int(offset)) + max(0, int(limit))
    c = _conn()
    ensure_once(c, _ensure_schema)

    # DATA-06: when identity is enforced, a caller sees only their own org's history.
    # current_org_id() is reliable here — _OrgContextMiddleware binds it for the
    # request. No-op (empty clause) in localhost mode.
    from pramanyx.security.authz import require_identity_enabled
    _org, _op = (" AND org_id = ?", [current_org_id()]) if require_identity_enabled() else ("", [])
    if asked_by:
        _org, _op = _org + " AND asked_by = ?", [*_op, _clean_person(asked_by)]
    if connection_ids is not None:
        ids = sorted(connection_ids)
        _org, _op = _org + f" AND connection_id IN ({','.join('?' * len(ids))})", [*_op, *ids]
    if run_id:
        # Scope an answer link before grouping. Its own headline must survive newer turns.
        _org, _op = _org + " AND id = ?", [*_op, run_id]
    _q, _qp = "", []
    if (q or "").strip():
        pat = _like(q)
        _q = (" AND (LOWER(COALESCE(question, '')) LIKE ? ESCAPE '\\' OR LOWER(COALESCE(headline, '')) LIKE ? ESCAPE '\\'"
              " OR LOWER(id) LIKE ? ESCAPE '\\' OR LOWER(COALESCE(session_id, '')) LIKE ? ESCAPE '\\')")
        _qp = [pat, pat, pat, pat]
    _st, _sp = "", []
    if status == "unfinished":
        _st, _sp = f" AND status IN ({','.join('?' * len(UNFINISHED_STATUSES))})", list(UNFINISHED_STATUSES)
    elif status == "paused":
        # every paused deep run, however old (audit R11: "Paused deep runs 0" read the newest 200 runs, and a run
        # paused since July was never among them)
        _st, _sp = " AND status = ?", ["paused"]
    elif status:
        raise ValueError("status must be '', 'unfinished' or 'paused'")
    chats = kind != "investigation" and not status   # a conversation's turn always completes

    # Non-chat rows (investigations)
    inv_rows = [] if kind == "chat" else c.execute(
        f"""SELECT id, question, connection_id, canvas_id, started_at, completed_at,
                  status, hypothesis_count, query_count, headline,
                  COALESCE(kind, 'investigation') as kind,
                  NULL as session_id, COALESCE(agent_id, '') as agent_id,
                  COALESCE(handed_to, '') as handed_to
           FROM investigations
           WHERE (kind IS NULL OR kind = 'investigation'){_org}{_q}{_st}
           ORDER BY started_at DESC
           LIMIT ?""",
        (*_op, *_qp, *_sp, upto),
    ).fetchall()

    # Choose the entire latest turn together. Lexical MIN(question) / MAX(headline)
    # could pair two different turns and credit a different agent or canvas.
    session_rows = [] if not chats or run_id else _latest_chats(
        c, _org, _op, upto, match=_q, params=_qp,
    )

    # An exact lookup keeps the stored session as the way back to the full conversation.
    standalone = "" if run_id else " AND (session_id IS NULL OR session_id = '')"
    legacy_rows = [] if not chats else c.execute(
        f"""SELECT id, question, connection_id, started_at, completed_at,
                  'complete' as status, 0 as hypothesis_count, 1 as query_count,
                  headline, 'chat' as kind, COALESCE(NULLIF(session_id, ''), id) as session_id, canvas_id,
                  COALESCE(agent_id, '') as agent_id
           FROM investigations
           WHERE kind = 'chat'{standalone}{_org}{_q}
           ORDER BY started_at DESC
           LIMIT ?""",
        (*_op, *_qp, upto),
    ).fetchall()

    c.close()

    combined = [_display_turn(dict(r)) for r in list(inv_rows) + list(session_rows) + list(legacy_rows)]
    combined.sort(key=lambda r: r.get("started_at") or "", reverse=True)
    return combined[max(0, int(offset)):upto]


def count_investigations(*, asked_by: str = "", q: str = "", connection_ids: Optional[set] = None) -> dict:
    """The true totals of what :func:`list_investigations` lists under the same filters — every run, never a page of
    them (R7b: "Didn't finish 0" sat over 84 runs that had not, because it was counted on the newest 50).

    ``runs`` (a conversation is one run), ``deep`` and ``chat``; ``unfinished``, ``running`` and ``paused``; ``questions``
    — the runs folded the way the run list folds them, by kind, connection and the question as ASKED (a scheduled run's
    code-written grounding stripped, `automations.temporal.ask_of`); and ``since``, the oldest run's start."""
    from pramanyx.automations.temporal import ask_of
    rows = list_investigations(limit=10**9, asked_by=asked_by, q=q, connection_ids=connection_ids)
    folded = {(("chat" if r.get("kind") == "chat" else "investigation"), r.get("connection_id") or "",
               _normalize_question(ask_of(str(r.get("question") or "")))) for r in rows}
    statuses = [str(r.get("status") or "") for r in rows]
    deep = sum(1 for r in rows if r.get("kind") != "chat")
    return {
        "runs": len(rows), "deep": deep, "chat": len(rows) - deep, "questions": len(folded),
        "unfinished": sum(1 for s in statuses if s in UNFINISHED_STATUSES),
        "running": statuses.count("running"), "paused": statuses.count("paused"),
        "since": min((str(r.get("started_at") or "") for r in rows if r.get("started_at")), default=""),
    }


def deep_runs_with_recommendations(*, connection_ids: Optional[set] = None) -> tuple[list[dict], int]:
    """``(runs, read)`` — every finished deep analysis whose report recommends something, newest first, each row the run
    list's summary plus ``recommendations`` and ``recommended_actions`` as the report keeps them (the shape the Inbox
    reads, `RecommendationInbox.readRecs`); ``read`` is how many finished deep analyses were looked at. Org-scoped like
    :func:`list_investigations`; ``connection_ids`` keeps a workspace's (an empty set holds nothing). Reports that do
    not name a recommendation are not parsed (the LIKE prefilter); a report that names the key with an empty list is
    parsed and left out."""
    if connection_ids is not None and not connection_ids:
        return [], 0
    c = _conn()
    ensure_once(c, _ensure_schema)
    from pramanyx.security.authz import require_identity_enabled
    _w, _p = (" AND org_id = ?", [current_org_id()]) if require_identity_enabled() else ("", [])
    if connection_ids is not None:
        ids = sorted(connection_ids)
        _w, _p = _w + f" AND connection_id IN ({','.join('?' * len(ids))})", [*_p, *ids]
    base = f"FROM investigations WHERE (kind IS NULL OR kind = 'investigation') AND status = 'complete'{_w}"
    read = int(c.execute(f"SELECT COUNT(*) {base}", _p).fetchone()[0] or 0)
    rows = c.execute(
        f"""SELECT id, question, connection_id, canvas_id, started_at, completed_at, status, headline,
                   COALESCE(kind, 'investigation') as kind, report_json
            {base} AND (report_json LIKE '%"recommendations"%' OR report_json LIKE '%"recommended_actions"%')
            ORDER BY started_at DESC""", _p).fetchall()
    c.close()
    out: list[dict] = []
    for r in rows:
        row = dict(r)
        try:
            report = json.loads(row.pop("report_json") or "{}") or {}
        except (TypeError, ValueError):
            continue
        if not isinstance(report, dict):
            continue
        recs = report.get("recommendations") if isinstance(report.get("recommendations"), list) else []
        acts = report.get("recommended_actions") if isinstance(report.get("recommended_actions"), list) else []
        if recs or acts:
            out.append({**row, "recommendations": recs, "recommended_actions": acts})
    return out, read


def list_investigations_for_session(session_id: str, limit: int = 50) -> list[dict]:
    """The deep runs filed under one session, newest first, org-scoped like :func:`list_investigations`. A dashboard's
    question files every answer it asks for under its own session (``question:<id>``), so its history is read here, by
    the tag the ask door already stores — not from an inquiry, which closes once answered and is re-opened by subject.
    '' yields no rows."""
    if not session_id:
        return []
    c = _conn()
    ensure_once(c, _ensure_schema)
    from pramanyx.security.authz import require_identity_enabled
    _org, _op = (" AND org_id = ?", [current_org_id()]) if require_identity_enabled() else ("", [])
    rows = c.execute(
        f"""SELECT id, question, connection_id, started_at, completed_at, status, headline, COALESCE(handed_to, '')
            FROM investigations WHERE session_id = ? AND COALESCE(kind, 'investigation') = 'investigation'{_org}
            ORDER BY started_at DESC LIMIT ?""", [session_id, *_op, int(limit)]).fetchall()
    keys = ("id", "question", "connection_id", "started_at", "completed_at", "status", "headline", "handed_to")
    return [dict(zip(keys, tuple(r))) for r in rows]


def list_investigations_for_agent(agent_id: str, limit: int = 50) -> list[dict]:
    """Every run a single user-agent produced — deep runs AND quick chat sessions —
    newest-first and org-scoped exactly like :func:`list_investigations`, whose
    three-part shape (investigations · chat grouped by session · legacy chat rows)
    this mirrors so "a run" means the same thing on both pages.

    Wave H3 widened it. It previously filtered ``kind = 'investigation'``, so an
    agent asked twenty quick questions and answered them all reported one run, or
    none — a page stating a small number confidently is worse than one stating it
    cannot tell. Quick turns only became attributable at all once
    :func:`save_chat_turn` started stamping the persona; both halves of that were
    missing, and either alone would still undercount.

    '' agent_id yields no rows: unbound runs are not a persona's history, and
    folding them in would credit every anonymous answer to whoever was listed first.
    """
    if not agent_id:
        return []
    c = _conn()
    ensure_once(c, _ensure_schema)
    from pramanyx.security.authz import require_identity_enabled
    _org, _op = (" AND org_id = ?", [current_org_id()]) if require_identity_enabled() else ("", [])
    inv_rows = c.execute(
        f"""SELECT id, question, connection_id, canvas_id, started_at, completed_at,
                  status, hypothesis_count, query_count, headline,
                  COALESCE(kind, 'investigation') as kind, NULL as session_id, agent_id,
                  COALESCE(handed_to, '') as handed_to
           FROM investigations
           WHERE agent_id = ? AND (kind IS NULL OR kind = 'investigation'){_org}
           ORDER BY started_at DESC
           LIMIT ?""",
        (agent_id, *_op, limit),
    ).fetchall()
    # Chat turns roll up to their session, as they do on the main history page: a
    # twenty-turn conversation is one run the user had, not twenty.
    session_rows = _latest_chats(c, " AND agent_id = ?" + _org, [agent_id, *_op], limit)
    legacy_rows = c.execute(
        f"""SELECT id, question, connection_id, canvas_id, started_at, completed_at,
                  'complete' as status, 0 as hypothesis_count, 1 as query_count,
                  headline, 'chat' as kind, id as session_id, agent_id
           FROM investigations
           WHERE agent_id = ? AND kind = 'chat'
                 AND (session_id IS NULL OR session_id = ''){_org}
           ORDER BY started_at DESC
           LIMIT ?""",
        (agent_id, *_op, limit),
    ).fetchall()
    c.close()
    combined = [_display_turn(dict(r)) for r in list(inv_rows) + list(session_rows) + list(legacy_rows)]
    combined.sort(key=lambda r: r.get("started_at") or "", reverse=True)
    return combined[:limit]



def sql_ran_by(record: Optional[dict]) -> set[str]:
    """Every SQL statement an answer's record says it RAN — a chat turn's query, a deep run's query history, a report's
    cited queries — as written. ONE definition, read by the training exporter's integrity check and the few-shot
    memory's tombstone (PENDING items 23, 24). It walks every ``sql`` key because this record has held several report
    shapes over time (see `recent_executed_sql`), and it skips the envelope: its provenance lists every query the turn
    SHOWED, including one a repair then replaced."""
    ran: set[str] = set()

    def walk(node, under_sql: bool = False) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                if k != "envelope":
                    walk(v, under_sql=(k == "sql"))
        elif isinstance(node, list):
            for v in node:
                walk(v, under_sql)
        elif under_sql and isinstance(node, str) and node.strip():
            ran.add(node)
    walk({"report": (record or {}).get("report"), "queries": (record or {}).get("query_history")})
    return ran


def sql_ran_by_ids(inv_ids) -> dict[str, set[str]]:
    """:func:`sql_ran_by` for many answers in one read. An id with no row, or a row that will not parse, is absent."""
    ids = [i for i in dict.fromkeys(inv_ids or []) if i]
    if not ids:
        return {}
    c = _conn()
    ensure_once(c, _ensure_schema)
    try:
        rows = c.execute(f"SELECT id, report_json, query_history_json FROM investigations "
                         f"WHERE id IN ({','.join('?' * len(ids))})", ids).fetchall()
    finally:
        c.close()
    out: dict[str, set[str]] = {}
    for r in rows:
        try:
            record = {"report": json.loads(r["report_json"] or "null"),
                      "query_history": json.loads(r["query_history_json"] or "null")}
        except ValueError:
            continue
        out[r["id"]] = sql_ran_by(record)
    return out

def get_investigation(inv_id: str) -> Optional[dict]:
    """Return the full investigation record including parsed JSON fields."""
    c = _conn()
    ensure_once(c, _ensure_schema)
    row = c.execute(
        "SELECT * FROM investigations WHERE id = ?", (inv_id,)
    ).fetchone()
    c.close()
    if not row:
        return None
    d = dict(row)
    for field in ("report_json", "hypotheses_json", "query_history_json"):
        raw = d.pop(field, None)
        key = field.replace("_json", "")
        d[key] = json.loads(raw) if raw else None
    return d


def investigation_for_reader(inv_id: str) -> Optional[dict]:
    """Project a freshly decoded copy. Internal evidence readers retain the original receipt."""
    row = get_investigation(inv_id)
    return _display_turn(row) if row else None


from pramanyx.util.time import now_iso as _now
