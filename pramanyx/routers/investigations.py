"""Investigations — chat, investigate, HITL feedback, history, outcomes, reindex."""
from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import os
import re
import threading
from dataclasses import dataclass, field
from typing import Any, AsyncGenerator, Callable, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from pramanyx.agent.answer_integrity import (
    fixed_text_answer, partial_period, period_headline, period_safe_text, period_safe_turn,
)
from pramanyx.agent.answer_preferences import AnswerPreferences
from pramanyx.agent.followups import FOLLOWUP_CLAUSE as _FOLLOWUP_CLAUSE
from pramanyx.agent.question_plan import QuestionPlan, compiler_dialect, needs_group_filter
from pramanyx.agent.analysis_update import ScopeChange
from pramanyx.agent.answer_review import ReviewRequest
from pramanyx.semantic.metric_engine import AmbiguousRole
from pramanyx.answer import collab, disclosure
from pramanyx.agent.chart_vocab import answer_chart_payload
from pramanyx.canvas.scope import held_to_its_canvas
from pramanyx.kernel.concurrency import ContextThreadPoolExecutor
from pramanyx.db.history import (
    create_investigation,
    get_investigation,
    get_session_turns,
    investigation_for_reader,
    list_investigations,
    save_chat_turn,
)
from pramanyx.db.registry import BUILTIN_ID
from pramanyx.security.authz import get_principal
from pramanyx.routers._shared import (
    get_schema_cached as _get_schema_cached,
)
from pramanyx.security.authz import connection_owner_guard, investigation_owner_guard

logger = logging.getLogger(__name__)
from pramanyx.licensing import Capability, gate

#: DATA-06 — every connection a door of this router names belongs to the caller's org (identity on).
#: SEC-05 — and every investigation one addresses by `inv_id` is the caller's org's (2026-11-08).
router = APIRouter(tags=["investigations"],
                   dependencies=[Depends(connection_owner_guard), Depends(investigation_owner_guard)])


def _record_memory(inv_id: str, connection_id: str, question: str, state: dict) -> None:
    """Persist this run's reflection signals (confidence/surprise/plausibility/
    pitfalls) into the unified agent memory.  Best-effort: never breaks the stream."""
    try:
        from pramanyx.memory import record_run
        record_run(inv_id, connection_id, question, state)
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "run-reflection memory record is best-effort; the investigation result is already delivered",
                 counter="investigation.memory_record")
    # Graduated skill promotion: once a connection has EARNED L2 trust, a
    # high-confidence, grounded, read-only run auto-crystallizes into a reusable
    # learned skill — stored under the exact graph.schema_name the planner reads
    # from, gated by a read-only EXPLAIN dry-run.  Below L2 it's left as a
    # candidate for the UI to confirm.  Best-effort: never breaks the stream.
    # (auto_crystallize opens a connection only for L2+ skill-worthy runs.)
    try:
        from pramanyx.memory.skills import auto_crystallize
        auto_crystallize(inv_id, connection_id)
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "skill auto-crystallization is best-effort post-run promotion; the answer is unaffected",
                 counter="investigation.skill_crystallize")


# ── SSE + stream helpers ──────────────────────────────────────────────────────

def _sse(event_type: str, data: dict) -> str:
    return f"data: {json.dumps({'type': event_type, **data})}\n\n"


# Shared by the team stream, which writes the same conversation protocol.
encode_sse = _sse


def _error_event(exc: "BaseException | None" = None, *, message: str = "",
                 reason: str = "", agent_id: str = "") -> dict:
    """The payload for an ``error`` SSE frame — the ONE place its shape is decided (Wave R4).

    This was assembled independently at fifteen sites, each emitting a bare
    ``{"message": str(e)}``, so a rate limit, a wrong API key, a retired model id and a
    timed-out run all reached the user as the same red line of prose — and the whole
    classification Waves R1 and R2 built stopped at the provider boundary instead of
    reaching the person waiting.

    ``message`` is unchanged from what each site already produced; the typed fields
    (``reason``/``retryable``/``recovery``/``hint``) ride alongside, so every existing
    consumer is byte-identical until it opts in.
    """
    from pramanyx.agent.answer_errors import error_event

    return error_event(exc, message=message, reason=reason, agent_id=agent_id)


#: The follow-up ask, shared by both branches of the quick path's merged
#: narrative+follow-ups call (Wave 2 / 2.1). The deep paths build the whole prompt from
#: `pramanyx/agent/followups.py`; here the ask has to ride inside the narrative prompt,
#: because merging the two into ONE narrator call is what stopped this path spending
#: two round-trips per answer. Same voice instruction either way: a chip is typed into
#: the composer verbatim when clicked, so it must read as the user's own words.
#: What the narrator's headline is (`_NarrativeResult.headline`), said the same in both of its prompts.
_TITLE_CLAUSE = (
    "write the headline: the answer itself in ONE sentence with the figure it rests on, read from the results — what "
    "a reader sees first. Not a label of the query ('Revenue by month'), no caution or caveat (those are shown beside "
    "it), no markdown. Quote each figure exactly as a cell of the results gives it — never a difference, a sum or a "
    "share you work out yourself: the headline is checked against the results, and one stating a figure they do not "
    "hold is not used."
)

#: The longest title kept: one sentence, read at a glance.
_TITLE_WORDS = 30

#: " — caution: …" / " — note: …", as the guards write them onto a headline.
_CAUTION_TAIL_RE = re.compile(r"\s+[—–-]{1,2}\s+(?:caution|note):\s+", re.IGNORECASE)


def _caution_tail(headline: str) -> str:
    """The cautions the guards wrote onto a headline (" — caution: …"), as written, or "" — carried onto the title
    that replaces it, so a reader still sees them (`web/lib/answerTitle.ts` shows them in the amber line)."""
    m = _CAUTION_TAIL_RE.search(headline or "")
    return (headline or "")[m.start():] if m else ""


#: A typed query's caption leads with its aggregate ("count orders", "avg sale price"): how each is said in a sentence.
_AGG_SAID = {"sum": "Total", "total": "Total", "avg": "Average", "average": "Average", "mean": "Average",
             "min": "Lowest", "max": "Highest", "median": "Median"}
_PERIOD_RE = re.compile(r"\s*\(?\s*from (\S+) up to (\S*?)\s*\)?\s*$")


def _plural(words: str) -> str:
    words = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", words).replace("_", " ").strip().lower()
    if not words or words.endswith("s") and not words.endswith("ss"):
        return words
    if words.endswith("y") and not words.endswith(("ay", "ey", "oy", "uy")):   # "of 26 categories", never "categorys"
        return words[:-1] + "ies"
    return words + ("es" if words.endswith(("ss", "x", "ch", "sh")) else "s")


#: "How many order items were returned in November 2026?" — what is counted, the verb, and the rest, as the person put it.
_HOW_MANY_RE = re.compile(r"^\s*how\s+many\s+(?P<things>[^?]{1,80}?)\s+(?P<verb>were|was|are|is|have\s+been|has\s+been)\s+"
                          r"(?P<rest>(?!there\b)[^?]{1,120}?)\s*\??\s*$", re.I)


def _question_sentence(question: str, n: str) -> str:
    """A count stated in the question's own words: "How many order items were returned in November 2026?" with 916 is
    "916 order items were returned in November 2026." "" when the question is not asked that way, or the figure is one
    (the question's plural would not agree with it)."""
    m = _HOW_MANY_RE.match(" ".join(str(question or "").split()))
    if not m or n in ("0", "1"):
        return ""
    return f"{n} {m.group('things')} {m.group('verb').lower()} {m.group('rest').rstrip('. ')}."


def _figure_sentence(caption: str, columns: list, rows: list, question: str = "") -> str:
    """One sentence stating an answer's figure, read off its rows, for when no model's sentence is used (the narrator
    failed, or its sentence did not hold): "916 order items were returned in November 2026." in the question's own words
    when it asked "how many … were …", else "There were 10,089 orders from 2026-11-01 up to 2026-12-01.", "Average sale
    price was 59.12.", a breakdown as "<label> has the highest <measure>: <n>, of <k> <things>." "" when the rows carry
    no figure to state. Never "Count: 10,089" — a caption with its figure is not an answer (the user, 2026-12-02).

    ``caption`` names what is counted ("count orders"); a whole sentence is not a name, and "was <n>." is never put on
    one (2026-12-10: the coder's "November's returned order item count includes provisional figures." became the
    headline "… includes provisional figures. was 916.")."""
    def num(v):
        try:
            return float(str(v).replace(",", ""))
        except (TypeError, ValueError):
            return None

    from pramanyx.answer.written import percent as _percent, rate_columns as _rate_columns
    _rates = set(_rate_columns(columns or [], rows or []))

    def said(f: float, col: int = -1) -> str:
        if (col if col >= 0 else len(columns or []) + col) in _rates:
            return _percent(f)                       # a rate reads 12.85%, never 0.13 (2026-12-08)
        return f"{f:,.0f}" if float(f).is_integer() else f"{f:,.2f}"

    what = (caption or "").strip()
    if re.search(r"[.!?]$", what):
        what = ""                            # a sentence, not the name of what is counted
    period = ""
    m = _PERIOD_RE.search(what)
    if m:
        what = what[:m.start()].strip()
        period = f" from {m.group(1)} up to {m.group(2)}" if m.group(2) else f" from {m.group(1)}"
    what = re.sub(r"\s*\((by [^)]*)\)\s*$", "", what).strip()
    if len(rows) == 1 and rows[0]:
        figures = [f for v in rows[0] if (f := num(v)) is not None]
        if not figures:
            return ""
        _last = max(i for i, v in enumerate(rows[0]) if num(v) is not None)
        n = said(figures[-1], _last)
        if len(figures) == 1 and _last not in _rates and (asked := _question_sentence(question, n)):
            return asked
        agg, _, thing = what.partition(" ")
        if agg.lower() in ("count", "count_distinct", "distinct") and thing:
            distinct = "distinct " if agg.lower() != "count" else ""
            return f"There were {n} {distinct}{_plural(thing)}{period}."
        if agg.lower() in _AGG_SAID and thing:
            return f"{_AGG_SAID[agg.lower()]} {thing}{period} was {n}."
        what = what or (str(columns[_last]).replace("_", " ") if _last < len(columns) else "the figure")
        # A saved label may read as a plural or a singular name. Avoid guessing
        # agreement or implying that a measurement counts individual records.
        verb = "came to" if what.casefold().endswith("s") else "was"
        return f"{what[:1].upper()}{what[1:]}{period} {verb} {n}."
    if len(rows) > 1 and len(columns) >= 2:
        best = max(((num(r[-1]), r) for r in rows if r and num(r[-1]) is not None), default=(None, None), key=lambda x: x[0])
        if best[0] is not None:
            measure = str(columns[-1]).replace("_", " ")
            leader = best[1][0]
            if str(leader) == "[REDACTED]":       # a masked value never heads an answer as if it were a name (R14b)
                return f"{len(rows):,} {_plural(str(columns[0]).replace('_', ' '))}, masked as a person's identifiers."
            if num(leader) is not None:          # a bare number says nothing without its column: "x 3", not "3"
                leader = f"{str(columns[0]).replace('_', ' ')} {leader}"
            return (f"{leader} has the highest {measure}{period}: {said(best[0])}, "
                    f"of {len(rows)} {_plural(str(columns[0]))}.")
    return ""


#: A label with its figure and nothing else ("Count: 10,089", what `_ground_headline` writes in place of a headline the
#: rows refute): a caption, not a sentence.
_LABEL_FIGURE_RE = re.compile(r"[^:.!?]{1,80}:\s*[-$€£¥]?\s?[\d.,]+\s*[%A-Za-z]{0,4}\.?")


def _not_a_sentence(headline: str) -> bool:
    """Whether a headline, less the cautions the guards wrote on it, states no figure or is a label with its figure."""
    body = _CAUTION_TAIL_RE.split(headline or "")[0].strip()
    return not re.search(r"\d", body) or bool(_LABEL_FIGURE_RE.fullmatch(body))


def _with_declared_filters(sql: str, connection_id: str, question: str, db, schema_name=None,
                           *, require_match: bool = False) -> Optional[str]:
    """``sql`` with the declared filters of the metrics the question names put on (`enforce_metric_filters`), when the
    result still dry-runs. A replacement may only displace the original if the filter binds."""
    try:
        from pramanyx.semantic.enforcement import rules_for_statement
        from pramanyx.sql.metric_filter_guard import enforce_metric_filters
        rules = rules_for_statement(connection_id, question, dialect=db.dialect, schema_name=schema_name)
        if not rules:
            return sql
        rewritten, applied = enforce_metric_filters(sql, rules, dialect=db.dialect)
        if not applied:
            return sql
        if db.dry_run(rewritten)[0]:
            return rewritten
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "a repair's declared filters", counter="chat.declared_filter_guard", conn_id=connection_id)
    return None if require_match else sql


def _approved_named(question: str, connection_id: str, eff_schema: Optional[str], *, names=None) -> str:
    """The approved metrics ``question`` names, each as the organisation defined it: its statement, its filters, the
    date it is counted by. "" when it names none."""
    try:
        from pramanyx.semantic.metrics import metrics_named_in
        matched = names.named if names is not None else metrics_named_in(question, connection_id, eff_schema)
        named = [m for m in matched if getattr(m, "status", "") == "approved"]
    except Exception as exc:  # noqa: BLE001 — the rest of what was declared still stands
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the approved metrics a question names, for the semantic check", counter="chat.inspect_declared")
        return ""
    lines = []
    for m in named[:3]:
        filters = [str(f) for f in (m.filters or [])]
        lines.append(f"APPROVED METRIC {m.label or m.name} — the organisation's definition, whole: "
                     + (str(m.sql or "").strip() or f"{m.measure} FROM {m.source}")
                     + (f"; its filters: {' AND '.join(filters)}" if filters else "; it has no filter of its own")
                     + (f"; counted by {m.time_column}" if getattr(m, "time_column", "") else "")
                     + ". A statement that keeps these filters keeps the definition.")
    return "\n".join(lines)


def _declared_for_check(question: str, connection_id: str, governed, eff_schema: Optional[str]) -> str:
    """What this organisation declared that bears on the question — the approved metric it names, its definitions, the
    glossary, the corrections people made — for the semantic check, which judges the statement against it rather than
    against its own idea of what "revenue" should count. "" when nothing was declared."""
    parts: list[str] = []
    if governed is not None:
        try:
            parts.append(governed.prompt())
        except Exception:  # noqa: BLE001 — the rest of what was declared still stands
            pass
    # Every approved metric the question names, whole — its statement and its filters — first, so the cap below never
    # cuts it. Without it the check read the question frame's "parsed formula" (SUM(sale_price) / COUNT(DISTINCT
    # order_id)), judged a right AOV that kept the approved filter (status <> 'Cancelled') wrong, and its repair dropped
    # the filter: ten of theLook's twenty context cases, 2026-11-30.
    parts.append(_approved_named(question, connection_id, eff_schema))
    try:
        from pramanyx.agent.grounding import build_grounding_context
        ctx = build_grounding_context(question, connection_id, eff_schema=eff_schema,
                                      keys=("question_frame", "glossary", "corrections", "instructions"))
        said = ctx.prompt()
        if said.strip():
            parts.append(said)
    except Exception as exc:  # noqa: BLE001
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the declared context for the semantic check is best-effort", counter="chat.inspect_declared")
    return "\n\n".join(p.strip() for p in parts if p and p.strip())[:3000]


def _inspect_settles(question: str, sql: str, result, schema: str, governed, connection_id: str,
                     eff_schema: Optional[str], dialect: str = "") -> bool:
    """Whether the semantic check passes the repaired statement: a repair made for its finding is adopted only when
    the check no longer finds it — the rule every check's repair is held to (PENDING item 18)."""
    from pramanyx.sql.inspect import inspect as _inspect_sql
    again = _inspect_sql(question, sql, result.columns, result.rows, schema=schema, dialect=dialect,
                         declared=_declared_for_check(question, connection_id, governed, eff_schema))
    return bool(again.valid or not again.issues)


def _narrated_title(title: str, columns, rows, sql: str = "") -> str:
    """The narrator's title for a quick answer when it holds, else "": one sentence stating a figure, every figure of
    it in the rows or their totals (`verify_finding`), none beside a label whose row says otherwise
    (`ungrounded_label_values`), and none the headline's own check would rewrite (`_ground_headline`). A caution it
    copied from the headline it was shown is dropped — the guards' own cautions are carried on by the caller."""
    said = " ".join(str(title or "").replace("**", "").split()).lstrip("#").strip()
    said = _CAUTION_TAIL_RE.split(said)[0].strip()
    if not said or not rows:
        return ""
    from pramanyx.explorer.grounding import ungrounded_label_values, verify_finding
    why = ("it states no figure" if not re.search(r"\d", said)
           else f"it runs {len(said.split())} words" if len(said.split()) > _TITLE_WORDS
           else "")
    if not why:
        missing = list(verify_finding(said, rows).ungrounded) + ungrounded_label_values(said, rows)
        why = f"figures not in the rows: {', '.join(missing[:4])}" if missing else ""
    if not why and _ground_headline(said, columns, rows, sql) != said:
        why = "the headline's own check would rewrite it"
    if why:
        # said where an operator reads it: a title written and not used is not silently gone
        logger.info("[chat] the narrator's title was not used (%s): %r", why, said[:240])
        return ""
    return said


#: What each guard flag means, in the voice the narrator should explain it in. Only
#: the flags that CHANGED or QUALIFIED the answer appear — a guard that ran and found
#: nothing is not news, and narrating it would train the reader to skip the prose.
_GUARD_PROSE = {
    "grounded": "the first draft's number did not match the result cells, so it was corrected",
    "defan": "the SQL was rewritten to stop a join counting rows more than once",
    "narration_inversion": "this value varies by group and is not uniform across every row",
    "measure_grain": "the measure may be summed at the wrong grain (per-unit vs per-line)",
    "id_arithmetic": "the total multiplies a measure by an id/key column, so its magnitude is unreliable",
    "unit_premise": "a division of the amount by 100 or 1000 (a 'stored in cents' reading) was tested against the "
                    "column's own values — say plainly what the caveats say came of it, and never repeat the "
                    "premise as a fact",
    # Not a guard rewrite — an assumption the user asked us to make. It belongs in the
    # same breath as the rest: everything here is something the reader must account for
    # when reading the number (Wave 3 / 2.3).
    "assumed": "the question had more than one reasonable reading and you asked for a "
               "best guess, so ONE reading was chosen — say which one you answered",
}


def _guard_note(rcpt: dict) -> str:
    """The guard interventions of this turn, as an instruction to the narrator.

    Wave 2 / 2.2. The receipts already reach the UI as frames; this puts them in front
    of the ANSWERING model so a correction is explained in the answer's own voice —
    "restriction becomes visible direction" — instead of arriving only as a clause
    appended to the headline.

    Explicitly asks for one plain sentence and forbids re-deriving the number: the
    model must explain what happened, not relitigate the corrected value.
    """
    notes = [prose for key, prose in _GUARD_PROSE.items() if rcpt.get(key)]
    e1 = rcpt.get("e1_messages") or []
    if e1:
        notes.append("a trust check flagged the result: " + "; ".join(str(m) for m in e1[:2]))
    if not notes:
        return ""
    return ("\n\nWHAT THE GUARDS DID — explain this to the user in ONE plain sentence, "
            "in your own words, as part of the narrative. Do not restate the number and "
            "do not apologise; say what it means for reading the answer:\n- "
            + "\n- ".join(notes))


def _explore_subq_event(a) -> dict:
    """The `subq_answer` progress-event payload for one completed sub-question (T3-3: per-subq
    evidence + progress, so the wave path isn't a multi-minute silent gap). Carries the sub-question's
    own columns+rows, which the frontend's per-step ``ResultChartCard`` renders as a chart — so once
    every sub-question's evidence is forwarded (not just the last), each step charts itself."""
    d = a.model_dump()
    d["rows"] = (getattr(a, "rows", None) or [])[:30]
    return d


async def _reduced_subq_answers(agent, inv_id, fallback):
    """The authoritative, reducer-accumulated `subq_answers` from graph state — the streaming router's
    manual dict-merge clobbers the `operator.add` channel (each node delta overwrites it), so the final
    `explore_report` used to forward only the LAST sub-question's SQL+rows. Re-read the checkpoint so
    ALL sub-questions' evidence is forwarded; fall back to the clobbered list on any read error."""
    try:
        import asyncio as _a
        st = await _a.to_thread(lambda: agent.get_state({"configurable": {"thread_id": inv_id}}))
        vals = getattr(st, "values", None) or {}
        return vals.get("subq_answers") or fallback
    except Exception:
        return fallback


def _ada_sqls(ada) -> list[str]:
    """Every executed SQL in a deep-analysis report — walks the report dict collecting
    string values under 'sql' keys. More reliable than query_history, which can
    be empty on some terminal paths (the false-drift cause)."""
    out: list[str] = []

    def _walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if k == "sql" and isinstance(v, str) and v.strip():
                    out.append(v)
                else:
                    _walk(v)
        elif isinstance(o, list):
            for v in o:
                _walk(v)

    _walk(ada if isinstance(ada, dict) else {})
    seen, uniq = set(), []
    for x in out:
        if x not in seen:
            seen.add(x); uniq.append(x)
    return uniq


def _frame_about_of(report) -> dict:
    """Arc OC-3 — ``{"about": …}`` for a deep report whose question was framed (`answer_report["frame"]`), else {}."""
    frame = report.get("frame") if isinstance(report, dict) else getattr(report, "frame", None)
    if not frame:
        return {}
    from pramanyx.ontology.framing import frame_about
    about = frame_about(frame)
    return {"about": about} if about else {}


def _note_finding_on_graph(*, connection_id: str, receipt_id: str | None,
                           headline: str, sql: str, tables: list[str]) -> None:
    """Land this answer on the connection knowledge graph as a `finding` node.

    Keyed by the receipt id, so the incremental node and the one a later full rebuild
    projects from the same receipt are the SAME node — a rebuild supersedes, it never
    duplicates. Never raises: an answer must not fail because a graph write did.

    No schema is passed on purpose. The receipt path's ``schema`` is the schema *text*
    handed to metric enforcement, not a schema *name*, and feeding it to the store
    would address a graph file named after a DDL blob. ``note_finding`` resolves the
    target itself and declines when a connection has several graphs rather than
    guessing which schema the answer belongs to.
    """
    if not receipt_id or not headline:
        return
    try:
        from pramanyx.ontology.context_graph_build import note_finding
        note_finding(
            connection_id,
            {"id": receipt_id, "text": headline, "sql": sql, "tables": tables,
             "source": "evidence_ledger", "generated_at": ""},
        )
    except Exception:
        logger.debug("graph finding write failed", exc_info=True)


def _answer_path() -> Optional[dict]:
    from pramanyx.trust.answer_inputs import path
    return path()


def _given_summary(given: dict) -> dict:
    from pramanyx.trust.answer_inputs import summary
    return summary(given)


def receipt_frame(written: dict) -> dict:
    """The ``receipt_id`` frame an answer's stream carries: the receipt's id, the model that answered and the dates
    the question's period was read as — one shape from every engine, folded onto the envelope for every door."""
    return {"receipt_id": written.get("receipt_id"),
            **({"answered_by": written["answered_by"]} if written.get("answered_by") else {}),
            **({"period": written["period"]} if written.get("period") else {})}


#: What became of a correction in one answer, as its receipt says it. ``applied`` is said only when the statement the
#: platform compiled was CHANGED by it — never because a correction merely matched the question.
CORRECTION_STATE_SAID = {
    "applied": "a correction — APPLIED: it changed the statement this answer ran",
    "not_applied": "a correction that matches — NOT applied: the statement is unchanged",
    "given": "a correction — given to the writer of this statement, which differs from the one judged wrong",
    "shown": "a correction — shown to this answer; whether it changed a statement was not checked",
}


def _include_streamed_guards(edges: list, receipts: list[dict]) -> None:
    """Keep the existing detailed checks and add omitted interventions without raw SQL or provider errors."""
    from pramanyx.answer.receipts import ACTION_VERB

    known = {ref for _, ref, _ in edges}
    for receipt in receipts:
        if not isinstance(receipt, dict):
            continue
        name = receipt.get("guard")
        if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,79}", name):
            continue
        ref = f"guard:{name}"
        if ref in known:
            continue
        action = str(receipt.get("action") or "")
        relation = "flagged" if action in {
            "caveated", "flagged", "caveated_headline", "refused", "said_not_as_asked",
            "not_answered", "answered_at_the_limit", "said_empty", "said_not_converted",
        } else "intervened"
        edges.append((relation, ref, ACTION_VERB.get(action, "Recorded during the answer")))
        known.add(ref)


def _write_answer_receipt(*, kind: str, natural_key: str, question: str,
                          sqls: list[str], headline: str, schema: str,
                          connection_id: str, canvas_id: str = "", schema_name: Optional[str] = None,
                          surface: str = "", result_rows: list | None = None,
                          source_snapshot: dict | None = None,
                          guard_edges: list | None = None,
                          payload_extra: dict | None = None,
                          deep_findings: list | None = None) -> dict:
    """K3-wide Trust Receipt for any user-facing answer (chat / deep-analysis / monitor):

    ``deep_findings`` — a deep report's findings as synthesis extracted them (`evidence/linker`), booked into the
    Record with this receipt as their run warrant. Not written into the receipt's own payload.

    Returns ``{"learning": …|None, "activations": …|None}`` — the per-run Learning Receipt (Wave 1·E4) and
    Activation Receipt (Wave 1·E3), each present only when its flag is on and the run had something to
    report — so a streaming caller can emit them as SSE events.
    a versioned ledger artifact with HONEST lineage + B-7 metric enforcement.
    Records only verifiable provenance — executed SQL(s), input tables, the
    registered metrics available, whether the governed formula was USED or the
    answer DRIFTED, plus any guard edges the caller proved fired. Best-effort;
    never raises into the answer path."""
    try:
        from pramanyx.kernel.ledger import Ledger
        sqls = [s for s in (sqls or []) if s]
        lineage: list = [("source_sql", "sql", s) for s in sqls[:6]]
        # A1b — what the answer tried before the statements it kept (`trust.answer_tried`)
        from pramanyx.trust.answer_tried import lineage_rows as _tried_rows
        lineage.extend(_tried_rows(list((payload_extra or {}).get("tried") or [])))
        # …and the clarifying question the person went ahead without ("Answer anyway"), from the turn
        from pramanyx.trust.answer_tried import clarification_row, left_now
        _left = (payload_extra or {}).get("clarification_left") or left_now()
        if _left:
            payload_extra = {**(payload_extra or {}), "clarification_left": _left}
            lineage.append(clarification_row(_left))
        seen: set[str] = set()
        for s in sqls:
            for t in _extract_tables(s):
                if t not in seen:
                    seen.add(t)
                    lineage.append(("input", f"table:{t}", None))
        # DE-4: the columns each statement read, beside its tables, each edge saying how it was
        # resolved; and one row saying whether columns were traced at all.
        _columns: list[str] = []
        try:
            from pramanyx.trust.lineage_edges import column_edges, dialect_for_connection, payload_columns
            _col_rows = column_edges(sqls, dialect=dialect_for_connection(connection_id), schema_text=schema)
            lineage.extend(_col_rows)
            _columns = payload_columns(_col_rows)
        except Exception:
            logger.debug("column lineage skipped", exc_info=True)
        enf = None
        _metrics_used: list[str] = []
        try:
            from pramanyx.semantic.metrics import list_metrics, filter_metrics_to_schema
            from pramanyx.semantic.enforcement import (
                check_metric_enforcement, enforcement_summary, propose_undefined_metrics,
            )
            # Keep every surviving grain for enforcement: a query matches one grain,
            # so collapsing first would mislabel a correct answer as drift.
            # check_metric_enforcement collapses its own verdicts to one-per-name.
            visible = list_metrics(connection_id=connection_id, schema_name=schema_name)
            cms = filter_metrics_to_schema(visible, schema, dedupe=False)
            _av_seen: set[str] = set()
            for m in cms:
                if m.name in _av_seen:  # one "available" badge per metric name
                    continue
                _av_seen.add(m.name)
                lineage.append(("metric_available", f"metric:{m.name}", m.sql))
            # Do not borrow a predicate or measure from another query. The
            # primary statement is also the SQL persisted on this receipt.
            verdicts = check_metric_enforcement(question, sqls[0] if sqls else "", cms)
            for v in verdicts:
                rel = "metric_used" if v["status"] == "used" else "metric_drift"
                lineage.append((rel, f"metric:{v['metric']}", v["detail"]))
                if v["status"] == "used":
                    _metrics_used.append(str(v["metric"]))
            enf = enforcement_summary(verdicts)
            # B-7 propose-to-define: KPI concepts the question names that nothing
            # governs yet — surfaced so the user can define them (then they're enforced).
            for p in propose_undefined_metrics(question, cms):
                lineage.append(("metric_proposed", f"metric:{p['slug']}",
                                f"no governed definition for “{p['phrase']}” — define it to enforce"))
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "metric-enforcement lineage on the Trust Receipt is best-effort; the receipt still writes without it",
                     counter="chat.receipt_metrics")
        for e in (guard_edges or []):
            lineage.append(e)
        # A1 (2026-11-25) — what this answer was GIVEN (the Definitions, trusted queries and documents picked for its
        # question, the confirmed findings every answer reads), recorded as it was made (`trust.answer_inputs`), beside
        # what its SQL USED above. Consumed here, so the next answer in this context starts from nothing.
        _given: dict = {}
        _fresh: dict = {}
        try:
            from pramanyx.trust.answer_inputs import consume, given_this_turn, lineage_rows
            _fresh = consume()
            # in a conversation, everything its turn was given so far — a run_sql written after a held answer was
            # written by a model that still had the first answer's Definitions in front of it
            _given, _fresh = given_this_turn(_fresh)
            lineage.extend(lineage_rows(_given))
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "what the answer was given is best-effort on the receipt; it still writes without it",
                     counter="chat.receipt_given")
        # Wave P1 — the graph nodes the planner was actually SHOWN before writing this
        # SQL. `last_cited_nodes()` has been populated on every read-back since Wave C2
        # and read by nothing but its own tests: the receipt's own flag description
        # claimed "the block the context receipt shows names exactly what grounded the
        # plan", which was true of the prompt and not of the receipt. One consumer closes
        # it. Empty when the read-back experiment is off — the trace is then built from
        # the tables and metrics this answer demonstrably used, which every answer records.
        try:
            from pramanyx.ontology.context_graph_readback import last_cited_nodes
            for _nid in last_cited_nodes()[:12]:
                lineage.append(("grounded_in_graph", _nid, None))
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "graph citations on the Trust Receipt are best-effort; the receipt still writes without them",
                     counter="chat.receipt_graph_citations")
        # I6 — surface ambiguity handling on the Trust Receipt: any resolution THIS question
        # matched in the Ambiguity Ledger (settled earlier by a probe / the user / a reviewer) is
        # recorded, so "this answer followed a previously-resolved reading" is inspectable — the
        # machinery made honest to the user. Best-effort.
        _resolved_ambig: list = []
        try:
            from pramanyx.semantic.ambiguity_ledger import retrieve_resolutions
            # A reading a CORRECTION left says what became of it in this answer (2026-12-09, the audit: the receipt
            # read "Applied… resolved by verdict" over a statement the correction had not changed). The quick answer
            # states each matching correction's state (`payload_extra["corrections"]`); an engine that does not
            # compare statements says only that the correction was given to it.
            _corr_states = {(c.get("note") or "").strip(): c.get("state") or ""
                            for c in (payload_extra or {}).get("corrections") or []}
            for _r, _sc in retrieve_resolutions(question, connection_id, top_k=3):
                _state = ""
                if _r.resolution_source == "verdict":
                    _state = _corr_states.get((_r.resolved_reading or "").strip()) or "shown"
                _resolved_ambig.append({"subject": _r.subject, "reading": _r.resolved_reading,
                                        "source": _r.resolution_source, **({"state": _state} if _state else {})})
                lineage.append(("resolved_ambiguity", f"reading:{_r.subject[:60]}",
                                f"{_r.resolved_reading} (" + (CORRECTION_STATE_SAID.get(_state, CORRECTION_STATE_SAID["shown"])
                                                               if _state else f"resolved by {_r.resolution_source}") + ")"))
            for _c in (payload_extra or {}).get("corrections") or []:
                lineage.append(("corrected_by", f"verdict:{_c.get('id')}",
                                f"{_c.get('note') or ''} — {CORRECTION_STATE_SAID.get(_c.get('state') or '', '')}"))
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "ambiguity-ledger lineage on the Trust Receipt is best-effort; the receipt still writes without it",
                     counter="chat.receipt_ambiguity")
        # Per-run Learning Receipt (Wave 1·E4): what the closed loop DID this run — readings reused /
        # corrections (from the resolutions above) plus runtime events (crystallized, trusted replay).
        # Flag-gated (learning.receipt) → None when off; best-effort, never breaks the receipt.
        _learning = None
        try:
            from pramanyx.agent.learning_receipt import build_learning_receipt
            _learning = build_learning_receipt(_resolved_ambig,
                                               corrections=(payload_extra or {}).get("corrections"))
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "learning receipt is best-effort; the Trust Receipt still writes without it",
                     counter="chat.receipt_learning")
        # Activation Receipt (Wave 1·E3): which self-gating guards fired this run + the trigger that fired
        # each. Flag-gated (capabilities.receipt) → None when off; best-effort, never breaks the receipt.
        _activations = None
        try:
            from pramanyx.agent.learning_receipt import build_activation_receipt
            _activations = build_activation_receipt()
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "activation receipt is best-effort; the Trust Receipt still writes without it",
                     counter="chat.receipt_activations")
        # Stamp per-run compute onto the artifact so the Trust Receipt shows what the
        # answer cost. For job-backed answers (deep-analysis) the job row carries the full total
        # too; for the synchronous quick-answer path this is the only sink.
        from pramanyx.kernel import metering
        _cost = metering.snapshot()
        # The model that ANSWERED this run's calls (`metering.answered_by`) — a fallback named as one, with the model it
        # stood in for. Until 2026-12-09 this stamped the CONFIGURED coder, so an answer the fallback wrote carried a
        # receipt naming the model that had not responded (the 2026-12-08 audit). The configured coder is said only
        # when no call was answered in this run (a cached or model-free answer), and marked so.
        _model = None
        try:
            _model = metering.answered_by()
            if not _model:
                from pramanyx.llm.provider import get_provider
                _mid = getattr(get_provider("coder"), "model", None)
                _model = {"role": "coder", "id": _mid, "configured": True} if _mid else None
        except Exception:
            _model = None
        # The dates the question's relative period was read as, on the person's clock — the one reading every door's
        # prompt was given (`kernel/clock.period_read`), stated with the answer.
        _period: dict = {}
        try:
            from pramanyx.kernel.clock import period_read
            _period = period_read(question)
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "the dates an answer used could not be stated; the receipt stands without them",
                     counter="chat.receipt_period")
        # Wave H2: the persona this answer was produced AS, read from the ambient contextvar
        # rather than threaded through — so a scheduled agent run (H1) and an interactive one
        # stamp identically. This function is the ONE place every user-facing answer is
        # receipted (chat / deep-analysis / monitor), so stamping here attributes all three by
        # construction. Absent when nobody asked as an agent — an unbound answer says so by
        # omission rather than carrying an empty agent that reads like a real one.
        # Arc TC-1 — the stamp also names the revision of the agent's configuration this answer ran
        # under (`rev`).
        _agent = None
        try:
            from pramanyx.custom_agents.context import answer_stamp, current_agent
            _agent = answer_stamp(current_agent())
        except Exception:
            _agent = None
        from pramanyx.semantic.answer_comparison import attribution, capture
        _receipt_id = Ledger.default().artifact_write(
            kind, natural_key,
            {"question": question, "headline": headline or question,
             "sql": sqls[0] if sqls else "", "tables": sorted(seen),
             **({"columns": _columns} if _columns else {}),
             **({"cost": _cost} if _cost is not None else {}),
             **({"model": _model} if _model else {}),
             **({"period": _period} if _period else {}),
             **({"agent": _agent} if _agent else {}),
             **({"resolved_ambiguities": _resolved_ambig} if _resolved_ambig else {}),
             **({"learning": _learning} if _learning else {}),
             **({"activations": _activations} if _activations else {}),
             **({"given": _given_summary(_given)} if _given else {}),
             **({"path": _path} if (_path := _answer_path()) else {}),
             **(payload_extra or {}), **attribution(_agent, canvas_id, surface)},
            conn_id=connection_id, canvas_id=canvas_id or None, lineage=lineage,
        )
        capture(_receipt_id, (payload_extra or {}).get("semantic_plan"), result_rows, source_snapshot)
        # A1 — each thing picked for this question, and each governed metric its SQL used, is used in one more answer
        # (Discover's "used in N answers"): counted once the answer stands on a receipt, never for one that failed.
        try:
            from pramanyx.trust.answer_inputs import count_uses
            count_uses(_fresh, _metrics_used, connection_id)     # each thing counted once a turn
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "an answer's uses are best-effort; the receipt is written", counter="chat.receipt_uses")
        if enf is not None:
            Ledger.default().emit("metric.enforcement", enf,
                                  conn_id=connection_id, canvas_id=canvas_id or None)
        # Wave L1: the answer becomes a `finding` node on the connection knowledge graph
        # NOW, so the next question can read back what this one learned. This is the one
        # place every user-facing answer (chat / deep-analysis / monitor) is receipted, so wiring
        # here covers all three callers by construction rather than by three edits.
        # Gated by `graph.build`, best-effort, and the finding shape is exactly what
        # `load_investigation_findings` would rebuild from the same receipt.
        #
        # The HEADLINE is the finding; the question alone is not a discovery — the
        # rebuild collector's own law, enforced here too. Callers pass
        # ``headline or question`` for the RECEIPT (a receipt page must show
        # something), so an answer that concluded nothing arrives with headline ==
        # question — and projecting that stored the whole scheduled-run context block
        # as a "finding" the graph search then served, ~2KB of prompt echoed per node
        # into every later model turn (measured on the user's own OpenRouter log,
        # 2026-09-15: ten near-identical nodes, none a discovery).
        _concluded = (headline or "").strip() and (headline or "").strip() != (question or "").strip()
        _note_finding_on_graph(
            connection_id=connection_id, receipt_id=_receipt_id,
            headline=headline if _concluded else "", sql=sqls[0] if sqls else "",
            tables=sorted(seen),
        )
        # Phase 1 of the 2027 study (ROADMAP §3.53): the answer becomes a CLAIM in the Record,
        # warranted by this receipt — an observation when it concluded something with a query
        # behind it, and for a deep analysis its findings beside it. One writer, every caller,
        # for the same reason the graph note lives here. Best-effort; the receipt stands without it.
        _claims: dict = {"observation": None, "findings": []}
        try:
            from pramanyx.record.writers import book_from_receipt
            _claims = book_from_receipt(
                kind=kind, natural_key=natural_key, receipt_id=_receipt_id, connection_id=connection_id,
                question=question, headline=headline if _concluded else "", sql=sqls[0] if sqls else "",
                metrics_used=_metrics_used, agent=_agent, canvas_id=canvas_id or "",
                payload_extra=payload_extra or {}, findings=deep_findings or [])
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "the Record's claim is best-effort; the Trust Receipt stands without it",
                     counter="chat.receipt_claim", conn_id=connection_id)
        # `receipt_id` is the stable artifact id → the unified GET /receipt/{id} (WP-10); a
        # streaming caller emits it so the UI's "Why this number" opens the public receipt.
        return {"learning": _learning, "activations": _activations, "receipt_id": _receipt_id,
                "answered_by": _model, "period": _period or None,
                "claim_id": _claims.get("observation"), "finding_claims": _claims.get("findings") or []}
    except Exception:
        logger.debug("%s receipt write failed", kind, exc_info=True)
    return {"learning": None, "activations": None, "receipt_id": None, "claim_id": None, "finding_claims": []}


#: Public name for the Trust-Receipt writer. The converse tool loop's `run_sql`
#: (agent/converse_tools.py) writes a receipt for a primitive answer the same way the
#: core writes one for its own — one writer, two callers, one receipt shape.
write_answer_receipt = _write_answer_receipt
#: The executed SQL of a deep report and the subject its frame gave it — read by the Analyst's own receipt
#: (`agent/analyst._write_report_receipt`), the same two the graph path's receipt reads.
deep_report_sqls = _ada_sqls
frame_about_of = _frame_about_of


_TABLE_RE = re.compile(r'\b(?:FROM|JOIN)\s+[`"]?(?:[\w-]+[`"]?\.[`"]?)*(\w+)[`"]?', re.IGNORECASE)
# Matches CTE definitions: anything of the form `name AS (`  (only valid for CTEs in SQL)
_CTE_DEF_RE = re.compile(r'\b(\w+)\s+AS\s*\(', re.IGNORECASE)


_DIM_NOUN_RE = re.compile(
    r"\b(categor(?:y|ies)|segments?|tiers?|brands?|channels?|regions?|countr(?:y|ies)|"
    r"types?|classes|groups?|statuses|brackets?|cohorts?)\b", re.I)
_GROUP_ID_COL_RE = re.compile(r"(^|_)(id|key|code|sk|pk)$|_id$|_key$|_code$", re.I)


#: The result gate's verdict (`sql/grain_intent.result_finer_than_asked`), as the `inspect_warning` frame names it
#: and as the answer's headline says it.
NOT_AS_ASKED = "not_what_was_asked"
NOT_AS_ASKED_HEADLINE = "This does not answer the question as asked"

#: The checks that are pure functions of the SQL, asked of every repair — see `_checks_still_firing`.
_REPAIR_CHECKS = frozenset({"fanout", "idmath", "ratio", "grain", "chasm"})


def _checks_still_firing(sql: str, triggered: set[str], *, question: str, dialect: str,
                         full_cols: dict, schema_cols: dict) -> list[str]:
    """Which of the SQL-only checks in ``triggered`` still fire on ``sql`` — the repaired query.

    PENDING item 18: the quick path handed a check's hint to the SQL fixer and adopted the fix
    if it merely RAN, never asking the check again, so a repair could keep the very fan-out, id
    arithmetic or averaged ratio it was asked to remove. Re-runs only the checks that are pure
    functions of the SQL; the ones that probe the warehouse or the question's entity alignment
    are not asked twice. A check that cannot run is not counted as firing."""
    from pramanyx.agent.verifier import Verifier
    from pramanyx.sql.fanout import avg_of_row_ratios, measure_times_key_arithmetic
    checks = {
        "fanout": lambda: _fanout_hit(sql, full_cols, dialect),
        "idmath": lambda: measure_times_key_arithmetic(sql, dialect=dialect),
        "ratio": lambda: avg_of_row_ratios(sql, dialect=dialect),
        "grain": lambda: _breakdown_grain_hint(question, sql, dialect),
        "chasm": lambda: Verifier.scan([sql], schema_cols, dialect),
    }
    firing: list[str] = []
    for name in sorted(triggered & set(checks)):
        try:
            if checks[name]():
                firing.append(name)
        except Exception as exc:  # noqa: BLE001 — an unrunnable check does not block a repair
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "a repair re-check could not run; the repair is judged on the rest",
                     counter="chat.repair_recheck")
    return firing


def _fanout_hit(sql: str, full_cols: dict, dialect: str):
    from pramanyx.sql.fanout import detect_fanout, dimension_ratio_chasm
    return detect_fanout(sql, full_cols, dialect=dialect) or \
        dimension_ratio_chasm(sql, full_cols, dialect=dialect)


def _breakdown_grain_hint(question: str, sql: str, dialect: str = "duckdb") -> str:
    """Catch a breakdown grouped at TOO FINE a grain, in its two shapes.

    The question names a categorical dimension ('top product CATEGORIES', 'by brand') but the SQL
    GROUPs BY an id/key column (product_id) instead, so it ranks individual rows, not the category:
    fires only when EVERY group-by column is id-like AND the question names a real dimension noun.

    Or the SQL groups by the dimension AND a row's own key ("total GMV by order status" grouped by
    order_id, status — 500 rows, nothing totalled; `sql/grain_intent.grouped_by_a_row_key`). It is
    asked HERE, and not as a lint before the query runs, because this is the check a repair is
    re-checked against (`_checks_still_firing`): asked only before the run, a later repair wrote
    the same grouping back and it was adopted (receipt 2026-11-14, the first live run of the fix)."""
    hint = _all_keys_grain_hint(question, sql, dialect)
    if hint:
        return hint
    try:
        from pramanyx.sql.grain_intent import grouped_by_a_row_key
        return grouped_by_a_row_key(question, sql) or ""
    except Exception:
        return ""


def _all_keys_grain_hint(question: str, sql: str, dialect: str = "duckdb") -> str:
    """The first shape above: every group-by column is a key, and the question names a dimension."""
    try:
        import sqlglot
        from sqlglot import exp
        tree = sqlglot.parse_one(sql, read=dialect)
        # An inner GROUP BY can deduplicate orders or establish membership
        # before the final total. Only the output grouping defines its grain.
        grp = tree.args.get("group") if isinstance(tree, exp.Select) else None
        if not grp:
            return ""
        select_exprs = tree.expressions
        gcols: list[str] = []
        for e in grp.expressions:
            if isinstance(e, exp.Column):
                gcols.append(e.name)
            elif isinstance(e, exp.Literal) and getattr(e, "is_int", False):
                idx = int(e.this) - 1
                if 0 <= idx < len(select_exprs):
                    gcols.append(select_exprs[idx].alias_or_name or "")
        gcols = [c for c in gcols if c]
        if not gcols or not all(_GROUP_ID_COL_RE.search(c) for c in gcols):
            return ""
        m = _DIM_NOUN_RE.search(question or "")
        if not m:
            return ""
        noun = m.group(0)
        return (
            f"BREAKDOWN GRAIN MISMATCH: the question asks for a breakdown by '{noun}', but the query "
            f"GROUPs BY an id/key column ({', '.join(gcols)}) — that ranks individual rows, not {noun}. "
            f"GROUP BY the '{noun}' categorical column instead (JOIN to its lookup table and group by the "
            f"name/label if the dimension lives there), and aggregate the metric within each {noun}."
        )
    except Exception:
        return ""


def _extract_tables(sql: str) -> list[str]:
    """Base tables referenced by `sql`, CTEs excluded. Uses the shared analyze()
    AST facade (correct on aliases/subqueries/schema-qualified names); falls back
    to a regex scan for inputs that don't parse as a single statement — some call
    sites pass several queries space-joined into one blob, which the parser rejects."""
    from pramanyx.sql.analyze import analyze
    # read in each warehouse's own dialect: a BigQuery statement (`DATE(ts, 'Asia/Calcutta')`, backticked names) does not
    # parse as DuckDB, and the fallback below read no backticked table — a cohort answer's Sources listed nothing of what
    # it read (the deep-analysis audit, 2026-12-10)
    for dialect in ("duckdb", "bigquery", "postgres", "snowflake"):
        facts = analyze(sql, dialect)
        if facts.ok and facts.tables:
            return sorted(facts.tables)
    # Regex fallback: multi-statement blobs (and anything else the parser can't read).
    cte_names = {m.group(1).lower() for m in _CTE_DEF_RE.finditer(sql)}
    seen: dict[str, None] = {}
    for m in _TABLE_RE.finditer(sql):
        t = m.group(1)
        if t.lower() not in seen and t.lower() not in cte_names:
            seen[t.lower()] = None
    return list(seen.keys())


_DIRECT_SIGNALS = re.compile(
    r'\b(show|list|what is|what are|what was|what were|how many|how much|'
    r'top \d|top\d|give me|fetch|get me|display|count|sum|total|average|avg|'
    r'breakdown|share of|distribution of|calculate|find|return)\b',
    re.IGNORECASE,
)
_INVESTIGATE_SIGNALS = re.compile(
    r'\b(why|cause|caused|causing|driver|drivers|reason|explain|diagnose|'
    r'investigate|what changed|what.s behind|contributing|anomaly|spike|drop|decline|surge)\b',
    re.IGNORECASE,
)


def _looks_direct(question: str) -> bool:
    if bool(_INVESTIGATE_SIGNALS.search(question)):
        return False
    return bool(_DIRECT_SIGNALS.search(question))


def _pb_serialize(entries) -> list[dict]:
    """Shape matched playbook entries for the `playbook_refs` SSE event so the UI
    can show them and offer keep / modify / remove."""
    out = []
    for e in entries or []:
        out.append({
            "id": e.id,
            "recommendation": e.recommendation,
            "trigger_condition": e.trigger_condition,
            "status": e.status,
            "tags": e.tags[:6],
            "historical_success_rate": e.historical_success_rate,
            "source_kb_id": e.source_kb_id,
        })
    return out


# Sentinel for _aiter_sync — see why a sentinel (not except StopIteration) below.
_AITER_DONE = object()


async def _aiter_sync(sync_iter):
    """Bridge a SYNC iterator (LangGraph's .stream()) into an async generator.

    Uses a sentinel rather than `except StopIteration`: `await run_in_executor(..., next, it)`
    marshals the iterator's terminal StopIteration through a Future, and asyncio REFUSES to
    set StopIteration on a Future ("StopIteration ... cannot be raised into a Future"),
    converting it to a TypeError that `except StopIteration` never catches. That TypeError
    leaked out at stream-end, so a cleanly-completed investigation was routed through the
    except/salvage path instead of clean post-loop finalization. `next(it, _AITER_DONE)`
    returns the sentinel on exhaustion, so the loop ends cleanly.
    """
    import contextvars
    loop = asyncio.get_running_loop()
    it = iter(sync_iter)
    # Carry the run's context (the metering RunMetrics + org) into every graph step. `run_in_executor`
    # does not propagate contextvars on its own, so without this a node's record_llm/record_query/
    # record_activation would miss the run's accumulator and the deep-analysis Trust Receipt would show empty
    # cost/learning/activations. The progress variant already does this (via ctx.run for its sink).
    ctx = contextvars.copy_context()
    while True:
        item = await loop.run_in_executor(None, ctx.run, next, it, _AITER_DONE)
        if item is _AITER_DONE:
            break
        yield item


async def _aiter_sync_with_progress(sync_iter, progress_q, ctx):
    """`_aiter_sync` + a concurrent drain of the per-dimension progress queue (P2,
    `ada.progress_events`).

    Each graph node's ``next()`` runs inside ``ctx`` — the copied context that carries the progress
    sink — so a scan's worker threads (a ``ContextThreadPoolExecutor``, which copies ``ctx`` again)
    can push progress DURING the node instead of only when it returns as ``phase_complete``. Note that
    ``run_in_executor`` does NOT propagate contextvars on its own, which is exactly why the node is run
    via ``ctx.run`` rather than bare ``next``.

    Progress items are yielded wrapped as ``{"__ada_progress__": payload}`` (the router turns them into
    a ``phase_progress`` SSE event); graph node events pass through unchanged. Fail-safe: graph events
    are never dropped, and any progress still queued after the graph finishes is discarded (stale)."""
    loop = asyncio.get_running_loop()
    it = iter(sync_iter)
    next_graph = asyncio.ensure_future(loop.run_in_executor(None, ctx.run, next, it, _AITER_DONE))
    next_prog = asyncio.ensure_future(progress_q.get())
    try:
        while True:
            done, _pending = await asyncio.wait(
                {next_graph, next_prog}, return_when=asyncio.FIRST_COMPLETED)
            if next_prog in done:
                _p = next_prog.result()
                # Four payload types share the sink queue: a report-delta (R6), a
                # guard receipt (A4) and a chain-state transition (FL-2) are
                # self-tagged and pass through verbatim; a phase-progress marker
                # is wrapped.
                if isinstance(_p, dict) and ("__report_delta__" in _p or "__guard_receipt__" in _p
                                             or "__chain_state__" in _p):
                    yield _p
                else:
                    yield {"__ada_progress__": _p}
                next_prog = asyncio.ensure_future(progress_q.get())
            if next_graph in done:
                item = next_graph.result()
                if item is _AITER_DONE:
                    break
                yield item
                next_graph = asyncio.ensure_future(
                    loop.run_in_executor(None, ctx.run, next, it, _AITER_DONE))
    finally:
        next_prog.cancel()
        next_graph.cancel()


def _investigation_stream(graph_stream, declared: Optional[list] = None, held=None):
    """The deep-run event iterator: interleaves per-dimension ``phase_progress`` markers
    into the stream, so a scan node reports progress DURING execution and not only at
    ``phase_complete``. ``declared`` — the rules a resumed run's intake declared before.
    ``held`` — the Data Canvas the run reads only the tables of (`db.doors.Held`), or None."""
    import contextvars

    from pramanyx.agent.progress import set_progress_sink
    from pramanyx.db.doors import hold
    from pramanyx.semantic.enforcement import holding
    from pramanyx.util.stream_events import set_chain_sink
    loop = asyncio.get_running_loop()
    q: asyncio.Queue = asyncio.Queue(maxsize=2000)
    ctx = contextvars.copy_context()
    ctx.run(set_progress_sink, loop, q)   # bind the sink INSIDE ctx so nodes run with it visible
    ctx.run(set_chain_sink, loop, q)      # FL-2 — the provider chain narrates into the same queue
    # Arc OC-3 — the rules the run's intake declares (a keyed metric taken from the frame) are held here, so every
    # node after the intake executes its statements over them (`semantic.enforcement.declare`).
    ctx.run(holding, declared)
    # The user, 2026-11-23 — a deep run on a Data Canvas reads only its tables: every node's statement is held at the
    # door (`db.connection._security_pre`).
    ctx.run(hold, held)
    return _aiter_sync_with_progress(graph_stream, q, ctx)


def _stall_summary(merged: dict) -> str:
    """Build a human-readable terminal message when an investigation ends without
    a report.  Prefers the agent's own last verdict/finding, then falls back to a
    digest of the SQL errors that blocked it."""
    scores = merged.get("evidence_scores") or []
    if scores:
        last = scores[-1]
        finding = getattr(last, "key_finding", None) or (last.get("key_finding") if isinstance(last, dict) else None)
        if finding:
            return f"Investigation ended without a conclusive report. Last assessment: {str(finding)[:400]}"

    qh = merged.get("query_history") or []
    errs: list[str] = []
    for r in qh:
        e = getattr(r, "error", None) if not isinstance(r, dict) else r.get("error")
        if e and e not in errs:
            errs.append(str(e))
    total = len(qh)
    failed = len(errs)
    if errs:
        shown = "; ".join(errs[:3])
        return (
            f"Investigation could not complete: {failed} of {total} "
            f"{'query' if total == 1 else 'queries'} failed and no conclusive "
            f"answer could be formed. Errors: {shown[:500]}"
        )
    return (
        "Investigation ended without producing a report. No conclusive evidence "
        "was gathered — try rephrasing the question or narrowing the time range."
    )






# ── Request models ────────────────────────────────────────────────────────────

class InvestigateRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    question: str
    connection_id: str = BUILTIN_ID
    canvas_id: Optional[str] = None
    hitl: bool = False
    skip_cache: bool = False
    # Scope a non-canvas investigation to a specific schema (multi-schema
    # connections) — mirrors how a canvas scopes. None = whole connection.
    schema_name: Optional[str] = Field(default=None, alias="schema")
    # Seed context for "pull the thread" from a briefing: the originating finding
    # text (seed_context) and the exact query that produced it (seed_sql). ada_intake
    # already reads scan_context, so seeding is additive — no graph change.
    seed_sql: Optional[str] = None
    seed_context: str = ""
    # Drilling into a known briefing finding: its stored finding id. When set (and not
    # `deep`), the explorer's pre-computed Finding Dossier is served as the trace —
    # a deterministic ledger read, NOT a second deep-analysis run. `deep` is the explicit
    # "Investigate deeper" escalation: run deep-analysis, seeded with that dossier.
    insight_id: Optional[str] = None
    # `escalate` is the explicit "go deeper than the saved finding" flag. It is NOT the
    # `depth` knob — the two were both spelled `deep` on the same request, which is how
    # one word came to mean two things. Accepts the old name `deep` on the wire.
    escalate: bool = Field(default=False, alias="deep")
    # Recent conversation turns (question + SQL + result digest), so a follow-up in a
    # canvas composes on the previous query instead of starting cold — parity with the
    # quick /chat path. Same shape /chat + /ask accept.
    history: list[ChatHistoryTurn] = []
    # CA-0: the conversation this deep turn belongs to. The quick and auto bodies already
    # carry it; the explicit-deep body did not, so no deep run was ever filed under a session.
    session_id: str = ""
    # P4 pause posture — see AskRequest.allow_clarify.
    allow_clarify: bool = True




class ChatHistoryTurn(BaseModel):
    question: str
    sql: str
    columns: list[str] = []
    headline: str = ""
    # A small sample of the prior result (top rows) so a follow-up can resolve
    # references — "that", "the top one", "those regions" — against real values (Phase 4).
    key_rows: list = []


class ChatRequest(BaseModel):
    question: str
    connection_id: str
    canvas_id: Optional[str] = None
    history: list[ChatHistoryTurn] = []
    session_id: str = ""
    # SP-2 (§3.11) — the product screen the question was summoned from (the ⌘K
    # overlay sends its host tab; '' from every other caller keeps prompts
    # byte-identical). One line of orientation in the prompt, never an
    # instruction channel and never an authorization input.
    surface: str = ""


class AskFocus(BaseModel):
    """SP-15 — what is on screen when Spotlight is summoned: one object by kind and id.

    Arc FA-2 — or what a reader chose on a dashboard, as the question's subject: ``objects``,
    up to fifty ``<type>:<key>`` references, of one entity or several (``label`` names the set they were ticked from); or
    ``set``, a dashboard's set by name, with the values and the chosen objects the page read it with and the reader's
    own filters on it — or a segment the ontology names, with the conditions the piece reads it under. Both are read again server-side through the object door under the asker's row policy
    (`agent.ask_subject`).

    Arc SH, SH-4 — or the sheet a person asks beside, by ``<sheet id>`` or ``<sheet id>:<view id>``.

    ROADMAP §6 item 46 — or one part of a Briefing (``briefing``): ``id`` is its block's, ``period`` the edition's
    period key with its reader (``range:<preset>:<start>..<last day>@<reader>``), and ``source`` the source it draws
    now when a reader drilled it. What the part reads — each source's SQL, the metric a check measures, the period — is
    read from the kept edition (`knowledge.brief_context.edition_part`), never from the page.

    The dashboards study's R20 — or a dashboard a reader asks about (``dashboard``), or one card of it (``id``), with the
    period it is read for as ``<first day>..<last day>``; its cards are read here, as the asker may read the dashboard."""
    kind: Literal["departure", "automation", "metric", "objects", "set", "sheet", "briefing", "dashboard", "table", "query"]
    id: str = Field(default="", max_length=200)
    #: The Ask panel (Stage 1, 2026-11-19): the statement open in the SQL Editor, as the person wrote it.
    sql: str = Field(default="", max_length=20000)
    objects: list[str] = Field(default_factory=list, max_length=50)
    label: str = Field(default="", max_length=80)
    dashboard: str = Field(default="", max_length=64)
    owner: str = Field(default="", max_length=200)
    set: str = Field(default="", max_length=40)
    #: Or a set the ontology names — a segment (or a rule read as one) on an entity — for a piece that reads one
    #: directly rather than through a set of its dashboard.
    entity: str = Field(default="", max_length=120)
    segment: str = Field(default="", max_length=120)
    #: For a segment: the page says the reader's own filters are among the conditions it sends. Words only — the
    #: conditions themselves are read through the door either way.
    narrowed: bool = False
    values: dict[str, Any] = Field(default_factory=dict)
    chosen: dict[str, str] = Field(default_factory=dict)
    filters: list[dict] = Field(default_factory=list, max_length=20)
    #: A part of a Briefing: the edition it is on, by period key and reader, and the source it draws now.
    period: str = Field(default="", max_length=120)
    source: str = Field(default="", max_length=120)

    @model_validator(mode="after")
    def names_what_it_is_about(self) -> "AskFocus":
        # one object is named by its id, as SP-15 always required; a subject by its references or its set
        if self.kind in ("departure", "automation", "metric", "sheet", "table") and not self.id:
            raise ValueError(f"a {self.kind} on screen is named by its id")
        if self.kind == "briefing" and not (self.id and self.period):
            raise ValueError("a part of a Briefing is named by its block's id and the period of the edition it is on")
        if self.kind == "query" and not self.sql.strip():
            raise ValueError("a statement open in the SQL Editor is sent as its words")
        if self.kind == "dashboard" and not self.dashboard:
            raise ValueError("a dashboard asked about is named by its id")
        if self.kind == "objects" and not self.objects:
            raise ValueError("a subject of objects names at least one, as <type>:<key>")
        if self.kind == "set" and not ((self.dashboard and self.set) or (self.entity and self.segment)):
            raise ValueError("a subject set is named by its dashboard and its name, or by its entity and segment")
        return self


class AskRequest(BaseModel):
    """The unified entry (Phase 0 of the Insight+Deep merge, docs/UNIFIED_ANSWER_PATH.md).

    A superset of ChatRequest + the investigate pass-throughs. `depth` defaults to
    `auto` (the router decides); `quick`/`deep` are the auto+transparency re-run
    overrides. The legacy `deep`/`insight_id` flags keep the dossier-drill and
    "Investigate deeper" escalations working through the one door.
    """
    model_config = ConfigDict(populate_by_name=True)
    # Server-only state. Neither a parent nor a resolved choice is taken from request JSON.
    _question_plan: QuestionPlan | None = None
    _metric_parent: dict | None = None
    _metric_resumed: bool = False
    _metric_binding: str = ""
    question: str
    connection_id: str = BUILTIN_ID
    canvas_id: Optional[str] = None
    history: list[ChatHistoryTurn] = []
    session_id: str = ""
    schema_name: Optional[str] = Field(default=None, alias="schema")
    depth: Literal["auto", "quick", "deep"] = "auto"
    work_mode: Literal["", "candidate", "teams", "agent"] = ""
    work_context: str = Field(default="", max_length=4600)
    answer_preferences: Optional[AnswerPreferences] = None
    # Answer AS this user-defined agent (flag `agents.user_defined`): its pinned
    # instructions lead the prompt, retrieval is scoped to its documents, and its
    # connection binding wins (a conflicting explicit connection is a 409).
    agent_id: Optional[str] = None
    # RC-4 — who is asking, as a `provider:external_id` ref (e.g. `slack:U08N9EQ80UT`).
    # For HEADLESS doors only: a bot authenticates as itself and reports the human on
    # whose behalf it asks, so the turn is attributed to a person instead of to nobody.
    # NEVER trusted over a real authenticated identity — see `_stream_with_session`.
    principal_ref: Optional[str] = None
    # Set when the user answered (or dismissed) a clarifying question — bypass the
    # clarify gate so we don't ask again about the now-clarified request.
    skip_clarify: bool = False
    # P4 pause posture (replaces the deleted `deep_analysis.clarify_gate` flag,
    # 2026-08-06): may this run PAUSE to ask which metric reading was meant? A
    # headless consumer that cannot answer an interrupt passes False and gets a
    # complete (silently-chosen) report instead of a truncated run. The data
    # trigger (a material reading divergence) is unchanged — this only decides
    # whether the run may stop to ask a human.
    allow_clarify: bool = True
    # I4 — the reading the user chose when answering a clarify (the chip text / typed detail).
    # When present, it crystallizes into the Ambiguity Ledger (source=user) so the class never
    # re-ambiguates on this connection. `clarify_subject` is the original ambiguous question
    # (defaults to `question`); `clarify_source` is the clarify kind ("ambiguous_term" → a value
    # choice, else an interpretation choice).
    clarify_reading: str = ""
    clarify_subject: str = ""
    clarify_source: str = ""
    # A clarification the person went ahead without ("Answer anyway", `skip_clarify` and no reading): what it asked and
    # the readings it offered — kept on the answer's receipt (`trust.answer_tried.clarification_left`, 2026-11-26)
    clarify_asked: str = ""
    clarify_options: list[str] = Field(default_factory=list)
    # R13 — a named research starter's declared path: "investigate" pins the deep
    # investigation, "explore" pins the landscape wave (both bypass the router's
    # classifier — deterministic, explicit per request). None = auto routing.
    mode: Optional[Literal["investigate", "explore"]] = None
    # R13/R10 seam — the starter's purpose tag; pure provenance (carried on the
    # route receipt so a starter run is legible as one).
    purpose: str = ""
    # SP-2 (§3.11) — the product screen the question was summoned from (see
    # ChatRequest.surface; same contract, same non-authority).
    surface: str = ""
    # "Ask this briefing" — the range Briefing the user has open, by its period KEY only
    # (`range:<preset>:<start>..<last day>`). The server reads that Briefing from its own
    # cache; nothing about the brief is posted, and a key that is not a range key is ignored.
    brief_period: str = Field(default="", max_length=80)
    # SP-15 — the OBJECT the question was summoned from, structurally: a held row's
    # "Ask Spotlight" hands its departure id here, never inside the prose, so the
    # conversation opens on that object's live state (`explain`) instead of parsing an
    # id out of a sentence and spending tool calls to find it. Non-authoritative like
    # `surface`: an unknown kind or id simply contributes nothing.
    focus: Optional["AskFocus"] = None
    # Pass-throughs preserved from the investigate path. `escalate` accepts the old wire
    # name `deep`; it is the dossier-escalation flag, not the `depth` knob above.
    escalate: bool = Field(default=False, alias="deep")
    insight_id: Optional[str] = None
    seed_sql: Optional[str] = None
    seed_context: str = ""
    #: Keep going (2026-11-20): the earlier turn on this question stopped at its step limit; what it did, in lines, for
    #: the conversation to continue from rather than start again. Empty for every other turn.
    keep_going: str = Field(default="", max_length=4000)
    hitl: bool = False
    skip_cache: bool = False


class ExpectationRequest(BaseModel):
    """The expectation line an acceptance may carry (the 2027 study §K): a metric, a direction, a
    band at a stated coverage. Booked as a prediction claim with the decision; nothing is guessed
    from the recommendation's wording when it is absent."""
    metric: str = ""                     # defaults to the answer's own metric (report.spec) when ""
    direction: str = ""                  # up | down | hold
    low: Optional[float] = None
    mid: Optional[float] = None
    high: Optional[float] = None
    unit: str = ""                       # "%" for a relative change, else the metric's own
    coverage: float = 0.8
    text: str = ""


class OutcomeRequest(BaseModel):
    rec_text: str
    status: str
    metric_name: Optional[str] = None
    metric_before: Optional[float] = None
    metric_after: Optional[float] = None
    review_days: Optional[int] = None    # CB-2: when to measure again and ask (default 30 + the settling lag)
    expectation: Optional[ExpectationRequest] = None   # phase 1 of the 2027 study: the decision's expectation line


_ID_COL_RE = re.compile(r"(^|_)(id|key|sk|pk|code)$", re.IGNORECASE)


def _coerce_list_str(v: object) -> list[str]:
    """Coerce a value that should be list[str] but may arrive as a JSON-encoded
    string from local models (Ollama/qwen).  Handles:
      - already a list                  → items cast to str
      - '["a","b","c"]'                 → single JSON array string
      - '["a"]\\n["b"]'                 → one array per line (qwen quirk)
      - plain multi-line text           → each non-empty line becomes an item
    """
    if isinstance(v, list):
        return [str(item) for item in v]
    if not isinstance(v, str) or not v.strip():
        return []
    try:
        parsed = json.loads(v)
        if isinstance(parsed, list):
            return [str(item) for item in parsed]
    except (json.JSONDecodeError, ValueError):
        pass
    steps: list[str] = []
    for line in v.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            parsed_line = json.loads(line)
            if isinstance(parsed_line, list):
                steps.extend(str(item) for item in parsed_line)
            else:
                steps.append(str(parsed_line))
        except (json.JSONDecodeError, ValueError):
            steps.append(line)
    return steps


class _ChatAnswer(BaseModel):
    sql: str
    headline: str
    chart_type: str = "auto"
    intent: str = ""         # "You want to see…" — plain-English restatement of the question
    approach: list[str] = [] # 3-5 concise steps describing how the answer is calculated
    # Chart config generated alongside SQL so the chart always matches the data
    chart_config: dict = Field(default_factory=dict, description=
        "Vega-Lite chart configuration: {type, x_field, y_field, color_field, title}. "
        "Empty dict if the result is not chartable.")

    @field_validator("approach", mode="before")
    @classmethod
    def coerce_approach(cls, v: object) -> list[str]:
        return _coerce_list_str(v)


class _FollowUpBase(BaseModel):
    """Shared model for all follow-up question responses.
    Guards against local models (Ollama/qwen) returning questions as a
    JSON-encoded string instead of a proper list."""
    questions: list[str] = []

    @field_validator("questions", mode="before")
    @classmethod
    def coerce_questions(cls, v: object) -> list[str]:
        return _coerce_list_str(v)


class _NarrativeResult(BaseModel):
    """The prose enrichment attached to a quick answer — its title, anomaly detection, trend, comparison."""
    # First, so the narrator writes the answer's sentence before the words that follow it (`_narrated_title`).
    headline: str = Field(default="", description=(
        "The answer itself in ONE sentence (at most 25 words) with the figure it rests on, read from the results — "
        "what a reader sees first. Not a label of the query ('Revenue by month'), no caution, no markdown."))
    narrative: str = Field(default="", description="2-3 tight sentences that follow the headline without restating it and wrap decisive numbers in **bold**.")
    anomalies: list[str] = Field(default_factory=list, description=(
        "Only what genuinely stands out in these rows: an outlier, a break in the pattern, one value far from the "
        "rest. An EMPTY list when nothing does — never a sentence saying nothing stands out. Not the ranking or the "
        "answer restated, and not a doubt about the query."))
    trend: str = Field(default="stable", description="One of: up, down, stable, mixed.")
    confidence: str = Field(default="medium", description="One of: high, medium, low.")


class _PostAnswer(_NarrativeResult):
    """Combined post-answer enrichment: the narrative + follow-up questions
    in ONE narrator call (was two separate narrator round-trips per answer).
    Inherits the narrative fields; adds the follow-up list with the same coercion guard."""
    questions: list[str] = Field(default_factory=list, description="Up to 3 distinct follow-up data questions, max 12 words each.")

    @field_validator("questions", mode="before")
    @classmethod
    def coerce_questions(cls, v: object) -> list[str]:
        return _coerce_list_str(v)

class _ClarifyingQuestions(BaseModel):
    """Clarifying questions generated before a deep analysis to narrow scope."""
    questions: list[str] = Field(default_factory=list, description="1-2 concise clarifying questions (max 15 words each).")
    context_note: str = Field(default="", description="One sentence explaining why these questions matter.")
# ── Chat streaming ────────────────────────────────────────────────────────────

# ── Headline grounding ────────────────────────────────────────────────────────
# The coder emits a headline alongside the SQL BEFORE execution (a prediction), so it
# can name a leader/number the actual rows contradict ("AMERICA leading at $1.62B" when
# the data shows EUROPE at $45.8B). We validate the emitted headline against the real
# rows and replace it with a grounded one ONLY on a genuine contradiction.
_ISO_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?)?\b")
_HL_NUM_RE = re.compile(r"-?\$?\s?([\d][\d,]*(?:\.\d+)?)\s*([bmk])?\b", re.I)
_LEADER_RE = re.compile(r"\b(lead|leads|leading|tops?|topping|highest|most|largest|biggest|#1)\b", re.I)
_MONEY_COL_RE = re.compile(r"revenue|sales|price|value|spend|cost|profit|margin|gmv|income|amount|aov", re.I)


def _hl_to_float(v):
    try:
        return float(str(v).replace(",", "").replace("$", "").strip())
    except Exception:
        return None


def _headline_numbers(text):
    return [n for n, _ in _headline_numbers_with_precision(text)]


def _headline_numbers_with_precision(text):
    """(value, decimals) per number in the prose — ``decimals`` is how many the headline
    itself shows (None when a magnitude suffix like 1.2M scales it, where the shown
    decimals no longer describe the value's precision)."""
    out = []
    for m in _HL_NUM_RE.finditer(text or ""):
        try:
            raw = m.group(1).replace(",", "")
            suffix = (m.group(2) or "").lower()
            val = float(raw) * {"b": 1e9, "m": 1e6, "k": 1e3}.get(suffix, 1.0)
            decimals = None if suffix else (len(raw.split(".")[1]) if "." in raw else 0)
            out.append((val, decimals))
        except Exception:
            pass
    return out


def _col_is_numeric(rows, idx):
    return any(idx < len(r) and _hl_to_float(r[idx]) is not None for r in rows[:8])


def _approx_in(x, pool, tol=0.02):
    return any((abs(x) < 1 if p == 0 else abs(x - p) / abs(p) <= tol) for p in pool)


def _humanize_col(col):
    return re.sub(r"_+", " ", str(col or "")).strip().title()


def _fmt_value(col, v):
    f = _hl_to_float(v)
    if f is None:
        return str(v)
    money = bool(_MONEY_COL_RE.search(str(col or "")))
    a = abs(f)
    if a >= 1e9:
        s = f"{f / 1e9:.2f}B"
    elif a >= 1e6:
        s = f"{f / 1e6:.2f}M"
    elif f == int(f):
        s = f"{int(f):,}"
    else:
        s = f"{f:,.2f}"
    return ("$" + s) if money else s


def _primary_num_idx(columns, rows):
    fallback = None
    for i, c in enumerate(columns):
        if not _col_is_numeric(rows, i):
            continue
        cl = str(c).lower()
        if re.search(r"(^|_)(id|key|sk|code|count|n)($|_)", cl) or re.search(r"pct|percent|share|_of_total", cl):
            fallback = i if fallback is None else fallback
            continue
        return i
    return fallback


_FIRST_DIGIT = re.compile(r"\d")


def _numberless_prefix(text: str) -> str:
    """A streamed headline up to the word that holds its first digit — PENDING item 22. The coder writes the headline
    alongside its SQL, before the query runs, and it used to type onto the screen number and all ("orders fell 97.5%"
    before a row existed), replaced afterwards only on a flat contradiction. The words before the first number are
    no claim; the number waits for the grounded headline."""
    m = _FIRST_DIGIT.search(text or "")
    if m is None:
        return text or ""
    cut = text.rfind(" ", 0, m.start())
    return text[:cut].rstrip() if cut > 0 else ""


_COUNT_WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
                "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
                "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20}
_COUNT_NAMES = {n: w for w, n in _COUNT_WORDS.items()}
#: "across five Indian metros", "all 3 regions", "these twelve stores": a headline counting the things its rows are.
_COUNT_CLAIM_RE = re.compile(
    r"\b(?:across|all|these)\s+(?:the\s+)?(\d+|" + "|".join(_COUNT_WORDS) + r")\s+"
    r"((?:[A-Za-z][\w-]*\s+){0,2}?)([A-Za-z]+s)\b", re.I)
#: A count of time ("across 12 months") is the period the rows add up, not the rows; and a count with a ranking
#: word ("across the 3 largest cities", "these five other stores") is of some of the rows, not all of them.
_COUNT_OF_TIME = re.compile(r"^(?:second|minute|hour|day|week|month|quarter|year|period)s$", re.I)
_COUNT_OF_SOME = re.compile(r"(?:est|^top|^bottom|^leading|^first|^last|^other|^remaining|^major|^main|^key)$", re.I)


def _singular(word: str) -> str:
    w = word.lower()
    if w.endswith("ies"):
        return w[:-3] + "y"
    if re.search(r"(?:s|x|ch|sh)es$", w):
        return w[:-2]
    return w[:-1]


def _correct_count_claim(headline: str, columns, rows, sql: str = "") -> str:
    """The headline with a count of its rows' things corrected to what the rows show (2026-11-17: an attached sheet's
    answer said "across five Indian metros" over ten cities, and the map beneath it drew ten). The digit check below
    leaves small numbers in a breakdown alone — they are counts, not figures — so a count was never checked at all.

    Fires only where the rows refute it: they hold MORE distinct things than the headline counts. A count larger
    than the rows show is left alone (a breakdown can add up things it does not list), as is a count of time, a
    count of some of the rows ("the 3 largest"), and a count of something the statement filters on but does not
    return ("across 3 regions" over cities WHERE region IN …). Only the number changes; the rest is the model's."""
    m = _COUNT_CLAIM_RE.search(headline or "")
    if not m or not rows or not columns:
        return headline
    said_text, between, noun = m.group(1), m.group(2), m.group(3)
    said = int(said_text) if said_text.isdigit() else _COUNT_WORDS[said_text.lower()]
    if said < 2 or _COUNT_OF_TIME.match(noun) or any(_COUNT_OF_SOME.search(w) for w in between.split()):
        return headline
    thing = _singular(noun)
    texts = [i for i in range(len(columns)) if not _col_is_numeric(rows, i)]
    named = [i for i in range(len(columns)) if thing in str(columns[i]).lower()]   # a store_id counts stores too
    distinct = {i: len({str(r[i]) for r in rows if i < len(r)}) for i in {*texts, *named}}
    if not named and thing in (sql or "").lower():
        return headline              # the statement filters on it but does not return it: the rows cannot count it
    if said in distinct.values() or said == len(rows):
        return headline
    counted = distinct[named[0]] if named else (distinct[texts[0]] if texts else len(rows))
    if said >= counted:
        return headline
    right = _COUNT_NAMES[counted] if not said_text.isdigit() and counted in _COUNT_NAMES else str(counted)
    if said_text[:1].isupper():
        right = right.capitalize()
    return headline[:m.start(1)] + right + headline[m.end(1):]


def _ground_headline(headline, columns, rows, sql: str = ""):
    """Return the headline unchanged when it is consistent with the data; otherwise a
    grounded replacement built from the actual top row. Conservative: only fires on a
    clear contradiction (a sizable number matching nothing — not even a column sum/mean
    — or a superlative naming a non-leader entity). A count of the rows' things the rows
    refute ("across five metros" over ten) is corrected in place first."""
    if not headline or not rows or not columns:
        return headline
    headline = _correct_count_claim(headline, columns, rows, sql)
    # pool of acceptable numbers: individual cell values (top rows) + each column's sum & mean
    pool = [f for r in rows[:8] for f in (_hl_to_float(v) for v in r) if f is not None]
    for ci in range(len(columns)):
        vals = [_hl_to_float(r[ci]) for r in rows if ci < len(r)]
        vals = [v for v in vals if v is not None]
        if vals:
            pool.append(sum(vals))
            pool.append(sum(vals) / len(vals))
    # A SINGLE-ROW result is one metric VALUE — the headline restates exactly that number,
    # so ground EVERY number, not just big ones. This catches a fabricated rate ("repeat
    # rate is 42.3%" when the only cell is 28.62) that the >=100 floor lets through. For a
    # multi-row breakdown keep the floor (small numbers there are structural: "top 10",
    # "across 5 types"). Match scale-tolerantly so a rate stored as a fraction (0.2862)
    # still grounds a "28.62%" claim; skip bare years (a 2025 isn't a data claim).
    scalar_like = len(rows) == 1
    floor = 0.0 if scalar_like else 100.0

    def _grounded(n, decimals=None):
        # A single-row result is one number the narrator RESTATES; the 2% band that
        # forgives "$1.2M" for 1,187,432 also forgave "3.99 days" for 3.96 (Superstore
        # 2026-08-14 — a wrong digit, not a rounding). For a scalar, hold the claim to
        # what the cell rounds to at the precision the headline itself shows: 3.96 →
        # "3.96" / "4.0" / "4" all ground; "3.99" does not. Scale variants (a fraction
        # stated as a percent) keep the same rule.
        if scalar_like and decimals is not None:
            cands = pool + [p * 100 for p in pool] + [p / 100 for p in pool if p]
            return any(round(p, decimals) == round(n, decimals) for p in cands)
        if _approx_in(n, pool):
            return True
        return scalar_like and (_approx_in(n, [p * 100 for p in pool])
                                or _approx_in(n, [p / 100 for p in pool if p]))

    # a date the headline names ("from 2026-11-01 up to 2026-12-01") is not a figure the rows must hold: read as numbers
    # it was "refuted", and a caption that named its period was rewritten to "Count: 10,089" (2026-12-02)
    # Q1–Q4 name periods, not quantities. Keep standalone numbers in the check.
    claims = re.sub(r"\bQ[1-4]\b", " ", _ISO_DATE_RE.sub(" ", headline), flags=re.I)
    unmatched = [n for n, d in _headline_numbers_with_precision(claims)
                 if abs(n) >= floor and not (2000 <= n <= 2099 and n == int(n))
                 and not _grounded(n, d)]
    cat_idx = next((i for i in range(len(columns)) if not _col_is_numeric(rows, i)), None)
    leader_bad = False
    if cat_idx is not None and _LEADER_RE.search(headline) and cat_idx < len(rows[0]):
        leader = str(rows[0][cat_idx])
        named = [str(r[cat_idx]) for r in rows[:8]
                 if cat_idx < len(r) and str(r[cat_idx]) and str(r[cat_idx]).lower() in headline.lower()]
        if named and leader.lower() not in headline.lower():
            leader_bad = True
    if not unmatched and not leader_bad:
        return headline
    num_idx = _primary_num_idx(columns, rows)
    if num_idx is None or num_idx >= len(rows[0]):
        return headline
    # Render a rate/percent metric with a trailing % (a fraction 0.x is shown as x%).
    _raw = _hl_to_float(rows[0][num_idx])
    if _raw is not None and re.search(r"rate|percent|pct|share|ratio|_of_total", str(columns[num_idx]).lower()):
        fval = f"{_raw * 100:.2f}%" if abs(_raw) <= 1 else f"{_raw:.2f}%"
    else:
        fval = _fmt_value(columns[num_idx], rows[0][num_idx])
    metric = _humanize_col(columns[num_idx])
    if cat_idx is not None and len(rows) > 1 and cat_idx < len(rows[0]):
        return f"{rows[0][cat_idx]} leads {metric.lower()} at {fval}"
    return f"{metric}: {fval}"


def _quick_column_units(connection_id: str, schema_name: Optional[str], sql: str, columns) -> dict[str, str]:
    """`{column: "currency:EUR"}` for a quick answer's money columns, by the rules a deep finding's are tagged by:
    the SOURCE currency the statement itself names (`gmv_eur` → EUR, `agent/investigate._tag_currency_columns`),
    else the currency a PERSON confirmed for the dataset — never a default and never a model's guess. A column that
    is not money, and a dataset with neither, are left unlabelled."""
    try:
        from pramanyx.agent.investigate import money_column_units
        from pramanyx.orgsettings import figure_currency
        return money_column_units(columns, sql, figure_currency(connection_id, schema_name))
    except Exception as exc:  # noqa: BLE001 — unlabelled is the honest fallback
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "a quick answer's column units could not be read; its figures print unlabelled",
                 counter="chat.column_units")
        return {}


def _figure_of(v) -> Optional[float]:
    """A cell as a number, or None when it is not one."""
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _declared_share_unit(connection_id: str, schema_name: Optional[str], metric_name: str, values) -> str:
    """What a governed metric's column is when its declared unit says it is a share: `ratio` for one declared a ratio
    whose figures here are fractions (theLook's return rate, 0.094, drew an axis of 0 … 0.12 and labels of 0.09 —
    2026-12-10), `percent` for one declared in percent. "ratio" alone is also how a multiple is declared (a 3.2x
    return on ad spend), so a ratio is a share only when every figure here lies between 0 and 1. Else ""."""
    try:
        from pramanyx.semantic.metrics import list_metrics
        unit = next((str(m.unit or "") for m in list_metrics(connection_id=connection_id, schema_name=schema_name)
                     if m.name == metric_name), "").strip().lower()
    except Exception as exc:  # noqa: BLE001 — unlabelled is the honest fallback
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "a metric's declared unit could not be read; its column is unlabelled", counter="chat.metric_unit")
        return ""
    if unit.startswith(("percent", "%")):
        return "percent"
    if not unit.startswith("ratio") or "multiple" in unit or unit.startswith("ratio (x"):
        return ""
    nums = [n for n in (_figure_of(v) for v in values or []) if n is not None]
    return "ratio" if nums and all(0 <= n <= 1 for n in nums) else ""


_NOTHING_STANDS_OUT = re.compile(
    r"^\s*(?:there\s+(?:are|is|were|was)\s+)?(?:no|none|nothing|not\s+any)\b"
    r"|\bno\s+(?:\w+\s+){0,2}(?:anomal\w*|outliers?|spikes?|surprises?|irregularit\w*|unusual\w*|unexpected\w*)\b"
    r"|\bnothing\s+(?:\w+\s+){0,2}stands?\s+out\b"
    r"|\b(?:the\s+)?(?:query|sql|result)\s+(?:groups|returns|uses|filters|does|is)\b", re.I)


def stands_out(items) -> list[str]:
    """What the narrator named as standing out, less what is not a finding: a sentence saying nothing stands out
    ("No unexpected spikes or outliers…"), and a doubt about the query, which is the result gate's and the inspect's
    to say, where a reader sees it as one. Measured 2026-11-14: of the live answers whose narrative named anything,
    the commonest item said there was nothing to name, and it was shown under "What stands out"."""
    return [str(x).strip() for x in (items or []) if isinstance(x, str) and x.strip() and not _NOTHING_STANDS_OUT.search(x)]


def _not_converted_said(question: str, person_memory: str, figure_codes: set) -> str:
    """The sentence an answer carries when its money is in one currency and another was asked for — by the question,
    by the person's remembered preference, or by the organisation's reporting currency, in that order — and nothing
    converts. '' when the answer's money is in no one known currency, or nothing else was asked for."""
    if len(figure_codes) != 1:
        return ""
    data_code = next(iter(figure_codes))
    try:
        from pramanyx.orgsettings.store import currency_asked, effective_settings, not_converted
        from pramanyx.workspace.context import current_workspace_id
        if asked := currency_asked(question):
            return not_converted(data_code, asked, why="you asked for")
        if remembered := currency_asked(person_memory or ""):
            return not_converted(data_code, remembered, why="you asked to be shown")
        return not_converted(data_code, effective_settings(current_workspace_id()).currency_code,
                             why="the organisation reports in")
    except Exception as exc:  # noqa: BLE001 — an unread preference leaves the figure as it is, in its own currency
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the currency sentence could not be made", counter="chat.currency_said")
        return ""


def resolve_currency_symbol(connection_id: str, schema_name: Optional[str]) -> str:
    """The symbol a figure from this dataset carries: the currency a PERSON confirmed for it, else
    "" — a plain amount, never a default "$" and never the model's inferred code (2026-10-23)."""
    try:
        from pramanyx.orgsettings import figure_currency
        from pramanyx.knowledge.triage import currency_symbol
        return currency_symbol(figure_currency(connection_id, schema_name))
    except Exception:  # noqa: BLE001 — unknown is unlabelled, never "$"
        return ""


#: A currency symbol a model writes before a figure — the longer ones first, so `R$` is not read as `$`.
_MONEY_SIGN = re.compile(r"(R\$|US\$|A\$|C\$|[$€£¥₹₩])(?=\s?[\d.])")
_SIGN_CODE = {"R$": "BRL", "US$": "USD", "A$": "AUD", "C$": "CAD", "$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY",
              "₹": "INR", "₩": "KRW"}


def _apply_currency(text: str, sym: str, codes: Optional[set] = None) -> str:
    """Every currency sign before a figure in prose (headline/narrative) made one the figures may carry: ``codes`` —
    the currencies the answer's own money columns name (`gmv_eur` → EUR) and the one a person confirmed for the
    dataset (``sym``'s). A sign of another currency is the model's: rewritten to the one currency there is, or taken
    off when there is none — a plain amount (2026-11-26: theLook's dollars were headlined "€676,320.85", the
    organisation's EUR reporting preference read into a dataset nobody confirmed; only "$" was ever rewritten)."""
    if not text:
        return text
    from pramanyx.knowledge.triage import currency_symbol
    allowed = {c.upper() for c in (codes or set()) if c}
    if sym:
        allowed.add(next((c for s, c in _SIGN_CODE.items() if s == sym.strip()), "") or sym.strip().upper())
    allowed.discard("")

    def fix(m: "re.Match") -> str:
        code = _SIGN_CODE.get(m.group(1), "")
        if code in allowed:
            return m.group(1)
        return currency_symbol(next(iter(allowed))) if len(allowed) == 1 else ""
    return _MONEY_SIGN.sub(fix, text)


_TIME_COL_RE = re.compile(r"(month|date|day|week|quarter|year|period|timestamp|_ts$)", re.I)
_DATE_VAL_RE = re.compile(r"^\s*(?:19|20)\d{2}(?:[-/Q]\d{1,2}(?:[-/]\d{1,2})?)?\s*$")


def _is_time_series(columns, rows) -> bool:
    """True when the result's FIRST column is a time bucket (by name or value shape) and
    there are ≥3 rows — i.e. a trend the narrator should read recent-first."""
    if not columns or not rows or len(rows) < 3:
        return False
    if _TIME_COL_RE.search(str(columns[0])):
        return True
    vals = [str(r[0]) for r in rows[:5] if r]
    return bool(vals) and all(_DATE_VAL_RE.match(v) for v in vals)


#: A result this long is read by the narrator whole: a breakdown of 26 categories cut to its first 20 was narrated as
#: "Socks closed the list at $4,751.78" — the list closed on Clothing Sets at $1,037.92, six rows the narrator never saw
#: (theLook, 2026-11-30, in the canvas and the Ask panel alike).
_NARRATOR_WHOLE_ROWS = 60
#: Of a longer one it reads the first rows and the LAST: a ranked result's bottom is part of what it says.
_NARRATOR_TAIL = 5


def _narrator_sample(columns, rows, n: int = 20):
    """Rows to feed the post-answer narrator. For a long ASCENDING time series, weight the
    sample toward the MOST RECENT periods (the series start row kept for net-change framing)
    so the narrative leads with the current state — not year-one of a multi-year dataset
    (the Q15 'anchored on 2022' bug). Any other result up to `_NARRATOR_WHOLE_ROWS` rows is
    read whole; a longer one as its first rows and its last `_NARRATOR_TAIL`, in the result's
    order. Returns (sample_rows, is_time_series)."""
    if _is_time_series(columns, rows) and len(rows) > n:
        return [rows[0]] + rows[-(n - 1):], True
    if len(rows) <= _NARRATOR_WHOLE_ROWS:
        return list(rows), False
    return list(rows[:n - _NARRATOR_TAIL]) + list(rows[-_NARRATOR_TAIL:]), False


def _narrator_rows_label(sample_rows, total: int, is_time_series: bool) -> str:
    """What the narrator is told the rows it reads are. Every result used to be "a sample of N rows", the whole of it
    too, and the narrator said so: a sheet of ten cities, all ten shown, was summed up as "the sample covers only 10 of
    the plotted cities" (2026-11-17). A whole result is said to be whole; a longer one says how much is shown."""
    shown = len(sample_rows)
    if is_time_series:
        return (f"Results (TIME SERIES — series start then the {shown - 1} most recent of {total} periods, "
                "oldest→newest):")
    if shown >= total:
        return f"Results (all {total} rows: the whole result, not a sample):"
    return (f"Results (the first {shown - _NARRATOR_TAIL} and the last {_NARRATOR_TAIL} of {total} rows, in the result's "
            "order; the rows between are not shown — say nothing of them):")


def _keep_word_pick(question: str, reading: str, conn_id: str) -> None:
    """The person chose which thing an industry word of ``question`` means (the chip's name): kept as theirs
    (`ambiguity_ledger.keep_word`) for the word the question left unsettled whose candidates hold that name."""
    from pramanyx.agent.clarify import word_choice
    from pramanyx.db.history import person_now
    from pramanyx.ontology.industry_words import read as industry_read
    from pramanyx.org.context import current_org_id
    from pramanyx.routers.ontology import served_ontology_graph
    from pramanyx.semantic.ambiguity_ledger import keep_word
    who, graph = person_now(), served_ontology_graph(conn_id, None)
    if not who or graph is None:
        return
    said = (reading or "").strip().lower()
    for u in industry_read(question, graph, kept={}).unsettled:
        chosen = next((c for c in u.candidates if word_choice(graph, c).lower() == said or c.lower() == said), None)
        if chosen:
            keep_word(conn_id, u.text, chosen, person=who, org_id=current_org_id() or "")
            return


def _keep_clarify_answer(req, conn_id: str) -> None:
    """I4 — this turn is the person ANSWERING a clarify (a reading chosen from the chips): kept BEFORE the answer, so it
    is an authoritative prior on this turn and every later one. Which area's meaning of a word they meant is THEIR pick,
    kept for them alone (punch list 83) — crystallized for the connection, it answered everyone's question with one
    person's choice; any other reading is the connection's, as before. Best-effort."""
    if not req.clarify_reading:
        return
    try:
        if req.clarify_source == "rival_meanings":
            from pramanyx.semantic.areas import keep_pick
            keep_pick(req.clarify_subject or req.question, req.clarify_reading, conn_id)
        elif req.clarify_source == "industry_word":
            _keep_word_pick(req.clarify_subject or req.question, req.clarify_reading, conn_id)
        else:
            from pramanyx.org.context import current_org_id
            from pramanyx.semantic.ambiguity_ledger import crystallize_user_choice
            crystallize_user_choice(
                conn_id, req.clarify_subject or req.question, req.clarify_reading,
                org_id=current_org_id() or "", clarify_source=req.clarify_source)
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "clarify-choice crystallization is best-effort", counter="ask.clarify_crystallize")


def _prior_turn_context(history) -> str:
    """The previous turn's question — the ground-first resolver mines it for entities a
    follow-up inherits (so "break that down by platform" keeps the earlier filter). Handles
    both the pydantic ChatHistoryTurn and a plain dict; empty when there is no prior turn."""
    for turn in reversed(history or []):
        q = getattr(turn, "question", None)
        if q is None and isinstance(turn, dict):
            q = turn.get("question")
        if isinstance(q, str) and q.strip():
            return q.strip()
    return ""


def _history_window() -> int:
    """Verbatim conversation-history window (turns rendered with SQL + sample rows).
    Env-tunable (``PRAMANYX_CHAT_HISTORY_WINDOW``); 4 by default — up from the original
    hardcoded 3, still small because only recent turns carry resolvable references and
    each verbatim turn costs prompt budget."""
    import os as _os
    try:
        return int(_os.getenv("PRAMANYX_CHAT_HISTORY_WINDOW", "4"))
    except ValueError:
        return 4


def resolve_history(history, session_id: str):
    """The effective conversation history for this turn (CI-1).

    Prefer what the CLIENT sent — it is the freshest view of the turns the user is
    looking at, and the store save races the next request. When the client sent none
    but a ``session_id`` is set, reconstruct from the store so memory belongs to the
    SESSION rather than to whichever client is holding it: a reload, another device, the
    MCP server, a scheduled task, any non-web caller then all see the same thread.
    Fail-open: reconstruction returns [] on any error, i.e. the exact pre-CI-1 behaviour
    (inject nothing)."""
    if history:
        return history
    if not session_id:
        return history
    try:
        from pramanyx.db.history import reconstruct_session_history
        return reconstruct_session_history(session_id)
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "server-side history reconstruction is best-effort; the turn "
                      "proceeds with no injected memory (pre-CI-1 behaviour)",
                 counter="chat.history_reconstruct_failed")
        return history


#: A headline that says the answer could not be given — not a baseline anything can be compared with.
_NON_ANSWER = re.compile(r"\b(?:can(?:no|')t|could(?:n't| not)|unable|not able|withheld|no reliable)\b", re.I)


def build_prior_answers_section(priors) -> str:
    """Render the "you have asked this before" block (CI-1b).

    Distinct from CONVERSATION HISTORY on purpose: those turns are THIS conversation and
    are context to compose on; these are the same question answered in an EARLIER
    session, and the only honest use of them is comparison. The instruction says exactly
    that — answer from today's data, then say whether it moved — because a prior headline
    restated as current is the staleness class this repo keeps paying for (a briefing
    citing a deleted table, a cached finding outliving its rows).

    Deliberately carries the headline and the date only, never the prior SQL: re-running
    an old query is the model's decision to make from today's schema, not something to
    copy."""
    from pramanyx.agent.investigate import NO_DATA_HEADLINE_PREFIX

    # A run that reported it could not analyse anything is not a baseline. Offered as
    # one, the model dutifully compared against it — live, an answer opened "Compared to
    # the previous report from August 20, 2026, the picture has expanded significantly"
    # when the earlier turn had simply failed and this one had not.
    # Nor is one that gave no value: there is nothing to compare, and offered anyway the model wrote about the earlier
    # answer instead of the data — "The earlier response also could not validate its claims" opened theLook's open
    # question at every door (2026-11-27), each door finding the one before it.
    priors = [p for p in (priors or [])
              if not (p.get("headline") or "").startswith(NO_DATA_HEADLINE_PREFIX)
              and (p.get("prior_result") or "").strip() and not _NON_ANSWER.search(p.get("headline") or "")]
    if not priors:
        return ""
    lines = [
        "PREVIOUSLY ASKED — this same question was answered in an earlier session. "
        "Answer from TODAY's data. Compare LIKE WITH LIKE: mention an earlier answer ONLY where the same measure's "
        "VALUE now differs from the value below, and then as a fact about the data — "
        "\"down from <the value below> on <its date below>\" — never as a remark about an earlier response or "
        "analysis; where nothing comparable moved, do not mention it at all. Never restate "
        "a previous answer as if it were current, and never cite its numbers as this "
        "turn's evidence. How many rows an answer listed, or which examples it happened to "
        "name, is a difference in what was SHOWN, never a change in the data:",
    ]
    seen: set = set()
    for p in priors:
        when = str(p.get("asked_at", ""))[:10] or "an earlier session"
        # the same value answered twice on one day is one baseline, not two (2026-11-30: two lines, one figure)
        if (when, (p.get("prior_result") or "").strip()) in seen:
            continue
        seen.add((when, (p.get("prior_result") or "").strip()))
        head = (p.get("headline") or "").strip() or "(no headline recorded)"
        value = (p.get("prior_result") or "").strip()
        # The VALUE is what makes this comparable. Most stored headlines are captions
        # ("Returns table row count"), so a block carrying only titles would ask for a
        # comparison it gave the model nothing to compare.
        lines.append(f"  • {when}: {head}" + (f" — answered: {value}" if value else ""))
    return "\n".join(lines) + "\n"


def resolve_prior_answers(question: str, connection_id: str, session_id: str):
    """Prior-session answers to this question, or []. Fail-open (CI-1b) — except on who may read them: one row policy
    holds at every door, and this is one. An earlier answer is another person's figures, counted as THEY may read; it
    is recalled for the person asking when they asked it themselves, or when nothing on this connection narrows what
    they read (no row policy restricts them, no property is masked for them). Otherwise it is not recalled, and a
    policy that cannot be read keeps only their own (2026-12-01: a reader whose policy hides pending orders was handed
    an earlier answer's 'pending=250' through this section)."""
    try:
        from pramanyx.db.history import find_prior_answers, person_now
        found = find_prior_answers(question, connection_id, exclude_session=session_id)
        me = person_now()
        own = [a for a in found if me and a.get("asked_by") == me]
        if len(own) == len(found) or _reads_everything(connection_id):
            return found
        return own
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "cross-session recall is best-effort; the turn answers without it",
                 counter="chat.prior_answers_failed")
        return []


def _reads_everything(connection_id: str) -> bool:
    """Whether nothing on ``connection_id`` narrows what the person asking reads: every entity's rows and every
    property. False when the policies cannot be read — a recall that might show what a policy hides is not made."""
    try:
        from pramanyx.ontology import security
        from pramanyx.routers.ontology import served_ontology_graph
        if not security.enabled():
            return True
        graph = served_ontology_graph(connection_id, None)
        if graph is None:
            return True                           # no ontology, so no policy declared on it
        who = security.reader()
        return all(security.sees_every(e, who) and not any(security.masked(e, prop, who) for prop in (e.sensitive or {}))
                   for e in graph.entities.values())
    except Exception as exc:  # noqa: BLE001 — unread, the asker is given only their own earlier answers
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "earlier answers: the reader's access could not be read; only their own are recalled",
                 counter="chat.prior_answers_policy", conn_id=connection_id)
        return False


#: The context blocks the quick answer's requests carry: what people wrote or declared for answers (an agent's brief, a
#: pack, the organisation's instructions, the person's remembered notes, business synonyms, the definitions the question
#: names (the connection's glossary, matched to it — theLook's "Repeat buyer" went unread without it, 2026-12-01), the
#: question framed against
#: the declared ontology, the conversation notes, the Briefing beside the question), the verified queries and
#: corrections that match, the earlier answers to the same question and the playbook items surfaced beside it.
_ANSWER_CONTEXT = ("agent_brief", "pack", "instructions", "person_memory", "synonyms", "glossary", "question_frame",
                   "hub_notes", "briefing", "trusted", "corrections", "prior_answers", "playbook",
                   # the queries of answers a person said were right — read when a model writes the statement, and
                   # cited on the receipt (2026-12-09; the memory was written by every answer and read by none)
                   "sql_examples")


def _answer_context_for(question: str, connection_id: str) -> tuple[str, ...]:
    """The quick answer's context keys for this question: :data:`_ANSWER_CONTEXT`, and the uploaded documents
    (``docs``) when they define a word the question names — "how many premium orders last month?" with a glossary that
    says what a premium order is (R7b, 2026-12-09: the quick answer was never given the documents, so it wrote its own
    reading of the word). A question that names no word the documents define carries no passages."""
    try:
        from pramanyx.agent.clarify import qualifiers_in
        from pramanyx.knowledge.asked_of_documents import asked_terms, passages_holding
        terms = asked_terms(question, extra=tuple(qualifiers_in(question)))
        if terms and passages_holding(question, connection_id or None, terms=terms, top_k=1):
            return (*_ANSWER_CONTEXT, "docs")
    except Exception as exc:  # noqa: BLE001 — unread, the answer carries what it always did
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "whether the documents define a word of the question could not be read",
                 counter="chat.documents_context")
    return _ANSWER_CONTEXT


class _SqlOnly:
    """A statement as `_reading_tables` reads one: its SQL, and no words left over."""
    def __init__(self, sql: str):
        self.sql, self.leftover = sql or "", []


def _reading_tables(reading, full_schema: str, dialect: str | None = None) -> list[str]:
    """The tables a partial reading's request shows: the ones its statement reads, and the ones the question's other
    words name ("brands" → a brand table) — never the rest of the warehouse."""
    from pramanyx.agent.structured_reading import words as _words
    from pramanyx.tools.schema import parse_schema_tables
    tables = parse_schema_tables(full_schema or "")
    known = list(tables.keys())
    from pramanyx.sql.tables import extract_tables
    refs = extract_tables(reading.sql or "", dialect)
    read = {ref.table.casefold() for ref in refs}
    qualified = {ref.qualified().casefold() for ref in refs}
    left = set(reading.leftover or [])
    out = []
    for name in known:
        bare = name.rsplit(".", 1)[-1].lower()
        if bare in read:
            if name.casefold() in qualified or bare in qualified or "." not in name:
                out.append(name)
        elif left and set(_words(bare)) <= left | set(_words(" ".join(read))) and set(_words(bare)) & left:
            out.append(name)
    # and the ones holding a column those words name — "which five brands": brand is a column of products, which the
    # statement does not read (theLook, 2026-11-30: the request had no table to group by brand from)
    for name in known:
        if name in out or not left or name.rsplit(".", 1)[-1].casefold() in read:
            continue
        cols = {w for c in (tables.get(name) or []) for w in _words(str(c)) if len(w) > 2 and w not in ("id",)}
        if cols & left and len(out) < 4:
            out.append(name)
    return out


def build_history_section(history, *, followup: bool = False) -> str:
    """Render the conversation context injected into the chat SQL prompt.

    Carries each recent turn's question + SQL + columns + headline AND a small **result
    digest** (sample rows) so a follow-up can resolve references ("that", "the top one",
    "those regions") against real values — not just column names (Phase 4). When the new
    question is a detected follow-up, the header instructs the generator to **compose on
    the most recent query as the base** (keep its metric/filters/grain/window unless the
    ask changes them), which is what makes "now break that down by region" reliable.

    Duck-typed over ``ChatHistoryTurn`` so it is unit-testable with plain stand-ins.

    CI-1: the most recent ``window`` turns render verbatim (SQL + sample rows); anything
    older collapses to a single deterministic summary line naming those questions — no LLM
    call, so a long conversation keeps its thread without paying to summarize every turn.
    The verbatim window stays small because only the recent turns carry references worth
    resolving; the summary line is enough for the model to know a topic was already
    covered (the CI-0 "asked 52 times" case)."""
    if not history:
        return ""
    turns = list(history)
    window = max(1, _history_window())
    recent = turns[-window:]
    older = turns[:-window]
    if followup:
        header = (
            "CONVERSATION HISTORY — THIS LOOKS LIKE A FOLLOW-UP. Treat the MOST RECENT query "
            "below as the base: keep its metric, filters, grain, and time window unless the new "
            "question changes them, and resolve 'that' / 'those' / 'the top one' against its "
            "sample result. Do NOT start from scratch. A period the new question names is a WHERE filter on that "
            "query — take the date out of its GROUP BY and SELECT, keep every other dimension, and never use LIMIT as "
            "a time filter; a metric it changes replaces the old column."
        )
    else:
        header = ("CONVERSATION HISTORY (use to resolve 'also', 'add', 'filter by', 'that', "
                  "'those', 'the top one', 'break down', 'compare to'):")
    lines = [header]
    if older:
        earlier = "; ".join(
            (getattr(t, "question", "") or "").strip()[:80] for t in older[-8:]
            if (getattr(t, "question", "") or "").strip())
        if earlier:
            lines.append(f"Earlier in this conversation ({len(older)} prior turn(s)): {earlier}")
    for i, t in enumerate(recent, 1):
        q = getattr(t, "question", "") or ""
        sql = getattr(t, "sql", "") or ""
        cols = getattr(t, "columns", None) or []
        head = getattr(t, "headline", "") or ""
        key_rows = getattr(t, "key_rows", None) or []
        lines.append(f"[Turn {i}] Q: {q!r}")
        if sql:
            lines.append(f"         SQL: {sql}")
        if cols:
            lines.append(f"         Columns: {', '.join(cols[:6])}")
        if head:
            lines.append(f"         Headline: {head}")
        if key_rows:
            preview = " ; ".join(
                " | ".join(str(c) for c in (row or [])[:6]) for row in key_rows[:3]
            )
            lines.append(f"         Result (sample): {preview}")
    return "\n".join(lines) + "\n"


def _execute_chat_sql(db, sql: str, *, label: str = "chat"):
    """Run the prepared statement in its engine's dialect and current request context.

    Quick owns de-fan, preflight, declared filters and the bounded model repair.
    Supplying those inputs again would repeat rewrites. The executor owns the
    catalogue refusal, read-only check, execution span and result guards.
    """
    from pramanyx.control_plane.contracts.execution import QueryResult
    from pramanyx.sql.executor import execute_guarded
    from pramanyx.sql.user_errors import without_stamp
    from pramanyx.sql.authored_text import placeholder_columns
    placeholders = placeholder_columns(sql, getattr(db, "dialect", None))
    if placeholders:
        return QueryResult(
            hypothesis_id=label, sql=sql, columns=[], rows=[], row_count=0,
            error=("The SQL supplied a constant NULL for " + ", ".join(placeholders)
                   + ". No value was measured. Calculate it from source columns at the correct grain "
                     "or explain which input is missing."))

    result = execute_guarded(db, sql, query_id=label)
    actual = without_stamp(getattr(result, "sql", None) or "").strip()
    if not result.error and "repaired:deterministic" in result.doors:
        # The executor assigns its proposed text to retry.sql after the
        # driver returns. The quick repair can certify a fresh read of its
        # own proposal, never those rows against that overwritten field.
        return QueryResult(hypothesis_id=label, sql=sql, columns=[], rows=[], row_count=0,
                           error="The filter literal required a repair. Confirm its stored spelling.",
                           doors=result.doors)
    if not result.error and not actual.rstrip(";").strip():
        return QueryResult(hypothesis_id=label, sql="", columns=[], rows=[], row_count=0,
                           error="The executed statement could not be confirmed. The result was withheld.",
                           doors=[*result.doors, "blocked:missing-statement"])
    result.sql = actual
    return result


@dataclass(frozen=True)
class _QuickReader:
    org: str
    workspace: Optional[str]
    user: str
    actor: str
    policy: Optional[str]


def _quick_reader() -> _QuickReader:
    from pramanyx.db.connection import result_cache_tenancy
    from pramanyx.org.context import current_actor, current_org_id, current_user_id
    from pramanyx.workspace.context import current_workspace_id
    return _QuickReader(current_org_id(), current_workspace_id(), current_user_id(), current_actor(),
                        result_cache_tenancy())


def _quick_narrowed(result):
    return restricted_doors(result.doors)


def restricted_doors(doors):
    return any(d == "row-policy" or d.startswith("object-policy:") for d in doors)


@dataclass
class _AnswerCoreResult:
    """What a quick answer IS, once the frames are someone else's problem.

    The SSE frames are the ordered LOG of the turn; this is its terminal state.
    Both matter, and they carry different things: `emit` says what happened and
    when, this says what the answer came out as. A caller with a no-op emit —
    the converse `answer_question` tool — sees only this, which is why
    ``guard_receipts`` lives here as well as on the wire. Its sibling tool
    ``run_sql`` already returns ``guard_receipts`` and ``caveats`` in its dict and
    the converse system prompt tells the model to narrate exactly those; a core
    that only emitted them would make the richer tool the weaker one.

    Everything copied off ``_ChatAnswer`` is COPIED, never aliased: the caveat
    guards rewrite ``chart_type`` and merge into ``chart_config`` in place, so
    handing back the model object would hand back something still being mutated.
    """

    #: How the turn ended — one per `return` in the core, so a caller can tell a
    #: refusal ("abstained") from a failure ("query_failed") without parsing prose.
    #: DELIBERATE terminal states only: an unexpected infrastructure failure produces
    #: no result at all — the core RAISES, through the `finally` that closes the
    #: connection, and the caller owns the envelope (the SSE wrapper renders the
    #: terminal `error` frame; the converse tool loop records a failed step). Pinned
    #: by a bridge test; do not add a catch-all outcome without moving both callers.
    outcome: str
    error: str = ""

    # ── the answer ───────────────────────────────────────────────────────────
    #: The GROUNDED headline, after the currency pass — never `answer.headline`,
    #: which is the model's pre-execution prediction (what `headline_delta` types).
    #: The narrator's title in its place when one held against the rows (`_narrated_title`), its cautions kept.
    headline: str = ""
    sql: str = ""
    columns: list = field(default_factory=list)
    rows: list = field(default_factory=list)          # untruncated; the wire caps at 10k
    row_count: Optional[int] = None

    # ── why it is trustworthy ────────────────────────────────────────────────
    guard_receipts: list[dict] = field(default_factory=list)
    receipt: dict = field(default_factory=dict)
    caveats: list[str] = field(default_factory=list)
    #: GM-3 — the doors the answer's statement passed (`pramanyx.db.doors`), in order.
    doors: list[str] = field(default_factory=list)

    # ── copied out of _ChatAnswer ────────────────────────────────────────────
    chart_type: str = "auto"
    chart_config: dict = field(default_factory=dict)
    intent: str = ""
    approach: list[str] = field(default_factory=list)
    tables_used: list = field(default_factory=list)

    # ── path-specific ────────────────────────────────────────────────────────
    mode: str = ""                       # "final_text" on the two no-SQL paths only
    clarify: Optional[dict] = None
    escalate: Optional[dict] = None
    inv_id: str = ""
    receipt_id: str = ""
    trusted: list = field(default_factory=list)
    playbook_refs: list = field(default_factory=list)
    narrative: Optional[dict] = None
    followups: list[str] = field(default_factory=list)


#: Stream terminator, not an outcome. `_run_core`'s `finally` pushes it on BOTH the
#: return and the raise path; the consumer breaks on it and then awaits the future,
#: which is where success-vs-raise is actually decided.
_CORE_DONE = object()
#: Said by a bridge that has had nothing to send for `KEEP_ALIVE_EVERY` seconds: written as an SSE comment, which every
#: reader skips (`web/lib/sseFrames.ts` reads `data:` lines only) and every wrapper here passes through (each parses only
#: a chunk starting `data: `). Seen live 2026-11-20: a deep analysis handed off from the Ask panel spent 320 s in one
#: phase without a frame, and the web's fetch dropped a body silent for 300 s, cancelling the run at six minutes.
_KEEP_ALIVE = object()
KEEP_ALIVE_EVERY = 20.0
KEEP_ALIVE_SAID = ": keep-alive\n\n"


def _answer_core_workers() -> int:
    """Pool size for `_ANSWER_CORE_POOL` — a deployment knob, read once at import."""
    try:
        return max(1, int(os.getenv("PRAMANYX_ANSWER_CORE_WORKERS", "8")))
    except ValueError:
        return 8


#: The answer core's OWN bounded pool — never the loop's default executor.
#:
#: A core occupies its worker for the WHOLE turn, provider round-trips included — tens
#: of seconds — while the default executor (`api.py` sizes it min(32, cpu+4)) is shared
#: by every router's short `run_in_executor` hop (metrics, catalog, system, query,
#: actions). Parking turns there let a handful of concurrent questions head-of-line
#: block an unrelated millisecond hop for the length of a turn (measured with a
#: 1-worker probe: 3.4 s wait vs 0.66 s max before the split). A dedicated pool bounds
#: concurrent turns instead of starving neighbours: the (N+1)th question queues HERE,
#: visibly, rather than freezing unrelated endpoints invisibly.
#:
#: `ContextThreadPoolExecutor` rather than the stdlib one because it copies contextvars
#: per submitted task — the property `asyncio.to_thread` gave and an explicit-executor
#: `run_in_executor` does not — so the metering accumulator and job id reach the core
#: regardless of whether `api.py`'s lifespan ever installed the context DEFAULT
#: executor (tests, MCP, and any non-lifespan caller never run that install).
_ANSWER_CORE_POOL = ContextThreadPoolExecutor(
    max_workers=_answer_core_workers(), thread_name_prefix="answer-core")


def answer_core_pool() -> ContextThreadPoolExecutor:
    """The answer core's own pool, for a caller outside this module that runs the core — the SQL editor's `/ask`
    (`routers/query.py`). Public so that caller does not reach for this module's internals."""
    return _ANSWER_CORE_POOL


class _CoreCancelled(BaseException):
    """The client went away; stop paying for the rest of the turn.

    A ``BaseException`` for the same reason ``BudgetExceeded`` is one (see
    ``_metered_stream``): the core is riddled with fail-open ``except Exception:
    tolerate(...)`` blocks, and an ``Exception``-derived cancellation would be
    swallowed by the nearest one and the core would sail on.
    """
    #: A cancel of the turn from outside it — its reader leaving, or the job carrying it cancelled — read by a run
    #: that records how it stopped (`agent/analyst._say_how_it_stopped`), which says it as a cancel rather than
    #: naming this class.
    cancels = True


def _note_unanswered(connection_id: str, schema: Optional[str], sql: str, signal: str, error: str) -> None:
    """A quick answer that could not answer — its query failed, or an analytical question came back empty —
    is counted against the dataset it was asked of; two in a week reopen that dataset's questions (the
    exploration principles §3). A refusal is not a gap: a table turned off, a statement the guard blocked, a
    table outside the Data Canvas the turn was on, the warehouse's own catalogue asked for."""
    if signal not in ("error", "no_rows") or str(error or "").lstrip().startswith(("[EXCLUDED]", "[BLOCKED]", "[OUTSIDE]", "[CATALOG]")):
        return
    try:
        from pramanyx.explorer import program
        if not schema:
            from pramanyx.sql.tables import extract_tables
            schema = next((r.schema for r in sorted(extract_tables(sql or ""), key=lambda r: r.qualified())
                           if r.schema), None)
        program.note_unanswered(program.dataset_key(connection_id, schema),
                                "the query failed" if signal == "error" else "an analytical question came back empty")
    except Exception as exc:  # noqa: BLE001 — counting a miss never breaks the answer
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "an unanswered question could not be counted", counter="explorer.unanswered",
                 conn_id=connection_id or None)


def _timed(core):
    """The answer's time (`agent/deadline`) around one call of the answer core: started as it begins, and always reset
    as it ends — a caller that runs the core in its own thread (the conversation's tool, a test) must not carry a spent
    clock into whatever it does next."""
    import functools

    @functools.wraps(core)
    def run(*args, **kwargs):
        from pramanyx.agent import deadline
        conn = args[1] if len(args) > 1 else kwargs.get("connection_id", "")
        token = deadline.start(deadline.seconds_for(conn))
        try:
            return core(*args, **kwargs)
        finally:
            deadline.reset(token)
    return run


@held_to_its_canvas
@_timed
def _answer_core(
    question: str,
    connection_id: str,
    history: list[ChatHistoryTurn],
    *,
    emit: Callable[[str, dict], None],
    cancelled: Callable[[], bool] = lambda: False,
    session_id: str = "",
    canvas_id: Optional[str] = None,
    skip_clarify: bool = False,
    purpose: str = "",
    schema_scope: Optional[str] = None,
    assumed_default: bool = False,
    persist_question: str = "",
    surface: str = "",
    frame_only: bool = False,
    brief_period: str = "",
    reader_note: str = "",
    question_plan: QuestionPlan | None = None,
) -> "_AnswerCoreResult":
    """Answer one question, synchronously, reporting progress through ``emit``.

    ``frame_only`` (AO-1c) — stop once the statement is framed and guarded, before the
    user-facing execute: the agent evaluation's door onto the PRODUCTION prompt. The
    result's ``outcome`` is ``"framed"`` and ``sql`` is what would have run; nothing is
    executed, narrated or persisted.

    This is the whole quick-answer pipeline, and it is SYNC because it always was:
    every ``await`` it used to carry was an ``asyncio.to_thread`` around blocking
    work, offloaded so the event loop could keep streaming. The ``async def`` bought
    the streaming INTERFACE, not the computation — so the interface moved out to
    ``_stream_chat`` and the computation stayed here, where a plain function call
    can reach it. That is what lets the converse ``answer_question`` tool run the
    real answer path instead of a reimplementation of it.

    ``emit`` takes the same frame name and flat payload ``_sse`` does, so the
    wrapper's job is to re-encode that pair verbatim. Callers that want the answer
    without the narration pass a no-op and read the returned ``_AnswerCoreResult``.
    (Written without a call-shaped example on purpose: the frame-parity guard parses
    this file as text, and prose that looks like an emission site is read as one.)

    ``cancelled()`` is checked three ways: ``emit`` raises ``_CoreCancelled`` once the
    wrapper has set the flag, the two 250 ms poll ticks that straddle the coder and
    narrator round-trips check it, and ``_checkpoint()`` runs before each silent paid
    phase (the context gather, the resolver, the compiler, the ambiguity probe, the
    execute) — because the happy path emits NOTHING between opening the connection and
    the first headline delta, and a disconnect there used to buy the whole prelude.
    Nothing interrupts a blocking call mid-flight — there is no cancel primitive on any
    of these connections — so cancellation is cooperative and honest about its
    granularity: the turn stops at the next checkpoint, closes ``db`` on the way out,
    and emits no partial terminal frames.

    ``persist_question`` labels the saved history row when the question the PIPELINE
    ran is not the question the USER asked — which is exactly the converse case: the
    model rephrases, and a row filed under the rephrasing is a turn its owner cannot
    find again. For these tool calls the conversation saves the final text. A
    successful SQL answer still files its own evidence and returns the row ID.
    """
    # A1 (2026-11-25): what this answer is given is recorded from here — every retriever below notes what it put in
    # front of the model, and the receipt carries it (`trust.answer_inputs`).
    from pramanyx.trust.answer_inputs import start_recording
    start_recording()
    from pramanyx.agent import deadline as _deadline   # this answer's time, started by `_timed` around this call
    #: Guard receipts go BOTH ways, through one helper, so the frame and the return
    #: value cannot drift apart: nine sites, one place that decides what a receipt is.
    receipts: list[dict] = []

    #: What the saved turn is FILED under. Defaults to the question that was answered.
    _persist_q = persist_question or question
    # Text-only steps return no saved ID. A conversation may retry them and
    # will file its final answer once, even when that answer is a refusal.
    save_text_here = not frame_only and not persist_question

    #: What the user has actually SEEN so far, recorded off the frames rather than
    #: gathered from locals at cancel time. The partial the user is looking at IS the
    #: frames — reading it anywhere else would be reconstructing a second version of it
    #: that can disagree. Only the answer-shaped frames are kept; progress chatter is
    #: not part of an answer. Consumed by the cancel handler at the bottom.
    _seen: dict = {}

    #: Whether this turn already wrote its own history row. The answer path keeps working
    #: after it emits `done` — narrative and follow-ups are all post-answer — so a
    #: client that leaves during that tail cancels a turn that is, as far as the user is
    #: concerned, finished and saved. Without this the cancel handler wrote a SECOND row
    #: for it, and the conversation came back with the answer followed by a phantom
    #: interrupted copy of the same question. Caught by reloading mid-enrichment; no unit
    #: test would have posed it, because it only exists in the gap between `done` and the
    #: end of the function.
    _turn_persisted = False

    def _record(name: str, payload: dict) -> None:
        if name == "headline":
            _seen["headline"] = payload.get("headline") or _seen.get("headline") or ""
        elif name == "headline_delta":
            # Replace-semantics, same as the client: the last delta is the whole text.
            _seen["headline"] = payload.get("headline") or _seen.get("headline") or ""
        elif name == "sql":
            _seen["sql"] = payload.get("sql") or ""
        elif name == "columns":
            _seen["columns"] = list(payload.get("columns") or [])
        elif name == "rows":
            _seen["rows"] = list(payload.get("rows") or [])
        elif name == "chart_type":
            _seen["chart_type"] = payload.get("chart_type") or "auto"

    _emit_inner = emit

    def emit(name: str, payload: dict) -> None:   # noqa: F811 — deliberate rebind
        # Record BEFORE forwarding: `emit` is also a cancellation checkpoint (it raises
        # once the wrapper sets the flag), so recording after would drop the very frame
        # the user was looking at when they walked away.
        _record(name, payload)
        _emit_inner(name, payload)

    def _receipt(payload: dict) -> None:
        payload = disclosure.guard_for_reader(payload)
        receipts.append(payload)
        emit("guard_receipt", payload)

    reader = _quick_reader()

    def held_answer(read=None):
        """A refusal or change of reader must not become a model repair or a saved answer."""
        policy = None
        if reader != _quick_reader():
            message = "Access changed while answering. Run the question again."
            doors = ["blocked:reader-changed"]
        elif read is not None and (
            any(d.startswith("blocked:") or d == "pii-blocked" for d in read.doors)
            or (read.error and _quick_narrowed(read))
            or (read.error or "").startswith(("[ROW POLICY]", "[OBJECT POLICY]", "[RESULT POLICY]", "[BLOCKED]"))
        ):
            from pramanyx.agent.converse_tools import policy_receipt
            policy = policy_receipt(read)
            message = read.error or "This query was refused. The result was withheld."
            doors = read.doors
        else:
            return None
        _receipt(policy or {"guard": "answer_caveats", "action": "refused", "detail": message})
        emit("error", _error_event(message=message, reason="query_failed"))
        return _AnswerCoreResult(outcome="query_failed", error=message, guard_receipts=receipts, doors=doors)

    def _checkpoint() -> None:
        # Cooperative cancellation for the stretches that EMIT nothing. `emit` raises
        # once the wrapper sets the flag and both 250 ms poll loops check it too — but
        # the happy path's prelude (context gather, prompt assembly, resolution,
        # compilation, the ambiguity probe) is silent, so a client that disconnected
        # there used to keep paying: the whole context fan-out plus up to three provider
        # round-trips before the first drain tick noticed. Checked before each paid
        # phase; the raise unwinds through the `finally` below, so the connection is
        # closed at the checkpoint and no partial terminal frames are emitted.
        if cancelled():
            raise _CoreCancelled()

    # Resolve canvas scope so table names resolve correctly AND the model only
    # sees in-scope tables. Multi-dataset connections (local_upload) expose every
    # dataset and carry schema_name=None with a table-list scope, so the
    # schema_name override below constrains nothing — without an explicit table
    # filter a Bakehouse canvas can answer from the ecommerce schema.
    # One scope resolver (ExecutionScope): the declared schema drives the explicit
    # "DEFAULT SCHEMA"/"ALLOWED TABLES" prompt block, while eff_schema PINS search_path —
    # the declared schema, else the single owning schema derived from a schema-qualified
    # table list (missimi.orders → 'missimi'). Without the pin an unqualified `FROM orders`
    # leaks to a sibling schema's same-named table (missimi silently answering from netflix).
    from pramanyx.canvas.scope import resolve_execution_scope
    from pramanyx.tools.schema import build_canvas_schema_context
    # Parity with the Deep path: build the canvas schema FRESH (live information_schema),
    # never by filtering the conn-keyed cached string — a snapshot predating a new upload
    # silently DROPPED the missing tables (live incident: Insight declared "no sales
    # transaction table available" while reading its sibling from the same schema).
    # `schema_scope` pins a NON-canvas run to one schema, exactly as a canvas's declared schema
    # pins a canvas run. Omitting it was why a quick answer ignored the shared schema selector
    # (the deep path already forwarded it) — and why a user agent's schema_scope binding didn't
    # constrain a quick answer either.
    _es = resolve_execution_scope(connection_id, canvas_id, schema_scope=schema_scope,
                                  schema_context_builder=build_canvas_schema_context)
    connection_id = _es.connection_id                # canvas's primary connection wins
    canvas_scope_schema = _es.declared_schema        # raw declared → the prompt note
    canvas_scope_tables = list(_es.tables)
    canvas_scope_full = _es.is_full_schema
    canvas_scope_eff_schema = _es.eff_schema
    try:
        db = _es.open()
    except KeyError as e:
        # A KeyError from the scope resolver means the connection id does not exist —
        # a terminal state, not a hiccup. Classified explicitly because the generic
        # fallback says "retrying is usually safe", and re-asking a question against a
        # connection that is not there fails identically every time.
        emit("error", _error_event(e, reason="not_found"))
        return _AnswerCoreResult(outcome="not_found", error=str(e))
    except Exception as e:
        # The connection exists but would not open (server down, bad credentials in the
        # DSN, network). That one IS worth retrying, so it keeps the classifier's verdict.
        emit("error", _error_event(e, message=f"Could not connect: {e}"))
        return _AnswerCoreResult(outcome="connect_failed",
                                 error=f"Could not connect: {e}")

    # Terminal state the frames below also carry. Declared here, not at the emit
    # sites, so every one of the six early returns can hand back a fully-formed
    # result instead of a partially-bound one.
    _esc_event: Optional[dict] = None
    _tables_used: list = []
    _playbook_refs: list = []
    _receipt_id = ""
    _followups: list[str] = []
    _narrative_dict: Optional[dict] = None

    try:
        _checkpoint()   # the client can be gone before the turn starts paying
        # Effective currency symbol for prose: tables/charts already honour the org
        # currency, but the LLM authored ledes in '$'. Resolve once; applied to headline
        # + narrative below. INSIDE the try on purpose: this used to run between
        # `_es.open()` and the block whose `finally` closes `db`, so a raise here leaked
        # the connection (instrumented: opened=1 closed=0, on the pre-split tree too).
        # Everything that runs after the open belongs under the `finally` that owns it.
        _cur_codes: set = set()           # the currencies the result's own money columns name, once it has run
        from pramanyx.llm.provider import get_provider

        from pramanyx.agent.followup import is_followup
        # the person's own words decide too: the conversation hands this core its rewording, which reads as a fresh
        # question ("share of FY2025 GMV from the largest region") where the person asked about "those regions"
        history_section = build_history_section(history, followup=is_followup(question) or (
            bool(history) and is_followup(_persist_q)))
        # CI-1b — cross-session recall. Appended to the same block so it reaches the
        # prompt without a new parameter through the core's already-long signature; the
        # section states its own register, so the two never read as one conversation.
        # A follow-up is skipped: "now break that down" is not a repeat of anything, and
        # matching it against a stored question would be noise at best.


        # ── Context — the ONE builder every engine calls (`agent/grounding.build_grounding_context`, the plan of record
        # 2026-11-27): definitions, rules, instructions, memory, trusted queries, corrections, earlier work, the Briefing,
        # playbook items, documents, earlier answers. It runs its reads concurrently; here it runs beside the schema
        # read, in a dedicated pool (the core already occupies a default-executor worker — eight producers submitted
        # back into that bounded pool by enough concurrent turns is a classic thread-pool deadlock).
        # Only `_get_schema_cached` can raise; its future is read FIRST, as the gather this replaced did.
        from pramanyx.agent.grounding import build_grounding_context as _build_context
        from pramanyx.kernel.parallel_safety import fanout_region as _fanout_region
        with _fanout_region("ask.prelude_context"), ContextThreadPoolExecutor(
                max_workers=2, thread_name_prefix="ask-prelude") as _prelude:
            # WCH-12: the connection-scoped schema cache (300s TTL).
            _f_schema = _prelude.submit(_get_schema_cached, connection_id, db)
            # only what the answer's requests carry now (no request carries the warehouse, 2026-11-30)
            _f_ctx = _prelude.submit(_build_context, question, connection_id, db=db,
                                     eff_schema=canvas_scope_eff_schema, canvas_id=canvas_id or "",
                                     canvas_schema=canvas_scope_schema or "", session_id=session_id,
                                     surface=surface or "", brief_period=brief_period or "",
                                     keys=_answer_context_for(question, connection_id))
            # Match declared metrics and the display currency on the caller while
            # metadata is in flight. Neither check shares the schema worker's DB handle.
            _cur_sym = resolve_currency_symbol(connection_id, canvas_scope_eff_schema)
            try:
                question_plan = QuestionPlan.for_turn(question_plan, question, connection_id, canvas_scope_eff_schema,
                                                      db.dialect, _quick_reader())
            except Exception as exc:
                from pramanyx.kernel.errors import tolerate
                tolerate(exc, "Metric names could not be resolved for the request", counter="chat.plan_names")
                question_plan = None
            schema = _f_schema.result()
            _qctx = _f_ctx.result()

        history_section += _qctx.text("prior_answers")
        pb_entries = _qctx.extras.get("playbook_entries") or []
        _checkpoint()   # the gather is the prelude's longest silent stretch

        # Restrict the schema to the canvas's scoped tables. Table-list scopes on
        # multi-dataset connections have schema_name=None, so the schema_name
        # override doesn't constrain anything — filter explicitly, mirroring the
        # Deep Analysis path's build_canvas_schema_context.
        if canvas_scope_tables and not canvas_scope_full:
            from pramanyx.tools.schema import canvas_table_context, parse_schema_tables
            schema = _es.schema_context or canvas_table_context(schema, canvas_scope_tables)
            if not parse_schema_tables(schema):
                message = "The selected tables are unavailable. Refresh the canvas or check its sources."
                emit("error", {"message": message, "error": message, "retryable": False})
                return _AnswerCoreResult(outcome="not_found", error=message)

        # Arc ED, ED-1 — read as the reader may read it while the ontology's declarations apply to the request: a
        # policied table's row count, sample values and value lists and a masked column's values are withheld, and
        # said, in the text every block below is cut from (`security_sql.schema_as_read`). Unchanged otherwise.
        from pramanyx.ontology.security_sql import schema_as_read as _schema_as_read
        schema, _ = _schema_as_read(connection_id, schema)

        # Guards use the policy-filtered schema. Each writer selects its own table blocks
        # below. Rebuilding a sample catalog here used to read the warehouse again even
        # on a complete, already compiled answer, and none of the writers used it.
        _full_schema = schema

        # ── final_text path: definitional questions answered from KB ──
        # Two conditions, both paid for on 2026-11-13. The question must ask what a TERM means: the
        # opener alone ("what is …") is how most questions for figures begin, and "What is total GMV
        # by order status?" was answered with the glossary and no query. And the term must not be one
        # this connection defines: the glossary is general — marketplaces, restaurants — and on a
        # connection whose approved GMV is SUM(gmv_eur) it answered "quantity × unit_price, excluding
        # cancelled orders" as if that were this business's. A connection's own definition is the
        # answer path's to give, with its figure, so such a question falls through to it.
        from pramanyx.agent.question_shape import asks_what_a_term_means
        definitional = asks_what_a_term_means(question)
        if definitional:
            try:
                from pramanyx.semantic.metrics import metrics_named_in
                definitional = not metrics_named_in(question, connection_id, canvas_scope_eff_schema or None)
            except Exception as exc:
                from pramanyx.kernel.errors import tolerate
                tolerate(exc, "could not read this connection's metrics; the general glossary must not answer "
                              "for a term it may define, so the question goes to the answer path",
                         counter="chat.kb_definitional")
                definitional = False
        if definitional:
            try:
                # READER register, never the planning one: retrieve_for_planning is a
                # prompt-injection block ("RELEVANT SQL AND DOMAIN PATTERNS (apply when
                # writing queries): …") and this path's output IS the user's answer —
                # eleven stored turns carry that block verbatim as their headline
                # (CI-0 finding 4).
                from pramanyx.semantic.kb_retriever import has_strong_kb_match, retrieve_for_reader
                if has_strong_kb_match(question, threshold=0.75, top_k=3):
                    kb_answer = retrieve_for_reader(question, top_k=3) or ""
                    # Also pull connection KB — same register rule.
                    try:
                        from pramanyx.semantic.connection_kb import retrieve_for_reader as _ckb_fn
                        ckb = _ckb_fn(question, connection_id)
                        if ckb:
                            kb_answer = kb_answer + "\n\n" + ckb
                    except Exception as exc:
                        from pramanyx.kernel.errors import tolerate
                        tolerate(exc, "connection-KB enrichment of the definitional answer is best-effort; the global-KB answer still serves",
                                 counter="chat.kb_definitional")
                    if kb_answer.strip():
                        _answer_text = kb_answer.strip()
                        if disclosure.mixed_refusal(_answer_text):
                            _answer_text = disclosure.refusal_text()
                            _receipt({"guard": "unverified_answer", "action": "not_answered",
                                      "detail": _answer_text})
                        # Emit as `headline` — the only text channel the chat turn
                        # renders for a no-SQL answer (final_text/definitional path).
                        # The previous `answer` event had no frontend handler, so the
                        # turn rendered blank. `mode` tags it so it shows as a Quick turn.
                        emit("mode", {"query_mode": "final_text"})
                        emit("headline", {"headline": _answer_text})
                        emit("done", {})
                        try:
                            # `frame_only` callers (an agent's evaluation, the SQL editor's /ask) never become a
                            # chat turn — the contract the framed return below states, kept on this path too.
                            if save_text_here:
                                save_chat_turn(
                                    question=_persist_q, connection_id=connection_id,
                                    headline=_answer_text[:2000], sql="", session_id=session_id,
                                    columns=[], rows=[], chart_type="none", tables_used=[],
                                    intent="", approach=[],
                                    canvas_id=canvas_id,
                                )
                        except Exception as exc:
                            from pramanyx.kernel.errors import tolerate
                            tolerate(exc, "definitional-answer turn save is best-effort; the answer was already streamed",
                                     counter="chat.turn_save")
                        return _AnswerCoreResult(
                            outcome="kb_definitional", mode="final_text",
                            headline=_answer_text, guard_receipts=receipts)
            except Exception as exc:
                from pramanyx.kernel.errors import tolerate
                tolerate(exc, "KB-grounded definitional fast-path is best-effort; falling through to the SQL answer path",
                         counter="chat.kb_definitional")

        # Inject schema-prefix note when canvas-scoped
        if canvas_scope_schema:
            schema = (
                f"DEFAULT SCHEMA: {canvas_scope_schema}\n"
                "CRITICAL: Every table reference in SQL MUST include this schema prefix "
                f"(e.g. {canvas_scope_schema}.table_name). Do NOT use bare table names.\n\n"
                + schema
            )
        elif canvas_scope_tables and not canvas_scope_full:
            # Table-list scope (multi-dataset connection, schema_name=None): name
            # the allowed universe so the model can't wander into another dataset.
            schema = (
                "ALLOWED TABLES — this canvas is scoped to ONLY these tables:\n"
                f"{chr(10).join('  - ' + t for t in canvas_scope_tables)}\n"
                "CRITICAL: Query ONLY these tables, using the exact schema prefixes shown. "
                "Do NOT reference any other schema or dataset.\n\n"
                + schema
            )

        # No request carries the warehouse any more (2026-11-30, the user: "now get rid of the big prompt"). What a model
        # is shown is the platform's statement and the words it does not cover (`agent/structured_reading`), a small
        # catalog of what the question names (`agent/typed_query`), or — the last resort — those entities' tables alone.
        # What stays from the old request is what people wrote for the answer: the organisation's instructions, an
        # agent's brief, an active pack, the person's own remembered notes and the Briefing a question is asked beside
        # (`_steering`); the verified queries and corrections that match (`_tblk`, `_cblk`); the clock and the dialect.
        from pramanyx.db.dialects import writer_rules as _writer_rules
        _dialect_block = _writer_rules(db)
        # 2026-11-17 — the date, on the person's clock (`kernel/clock.py`, one definition for the platform).
        from pramanyx.agent.sql_context import clock_block as _clock_block
        from pramanyx.agent.sql_context import learned_settle_days as _learned_settle
        # Summon surface (SP-2, §3.11): which screen the question was asked from — one line, whitespace-collapsed and
        # capped, because it is client-supplied text and never an instruction channel.
        _surf = " ".join(str(surface or "").split())[:48]
        _steering = "\n\n".join(x.strip() for x in (
            _qctx.text("agent_brief"), _qctx.text("pack"), _qctx.text("instructions"), _qctx.text("person_memory"),
            _qctx.text("synonyms"), _qctx.text("glossary"), _qctx.text("question_frame"), _qctx.text("hub_notes"),
            _qctx.text("briefing"), _qctx.text("docs"),
            collab.VOICE if surface == collab.SURFACE else "",
            (f"ASKED FROM — the user summoned this question from the '{_surf}' screen of the product." if _surf else ""))
            if (x or "").strip())
        # the question framed against the DECLARED ontology, as data, for the business-rule check before the statement
        # runs (`ontology/rule_check`)
        from pramanyx.agent.grounding import writer_dialect as _writer_dialect
        _rule_frame = _qctx.extras.get("rule_frame") or {}
        # Trusted query templates (authoritative, data-team-reviewed) that match the question, and the corrections
        # reviewers made — handed to the last resort; each trusted query used is counted once its receipt is written
        # (A1: `trust.answer_inputs`).
        _trusted_used = []
        _tblk = _qctx.text("trusted")
        if _tblk:
            _trusted_used = list(_qctx.extras.get("trusted_used") or [])
        _cblk = _qctx.text("corrections")
        # The accepted examples (`tools/prior_analyses.accepted_examples`): shown to a model that writes or completes
        # the statement, and cited on the receipt only then — a statement the platform compiled followed no example.
        _xblk = _qctx.text("sql_examples")
        _examples_used: list = list(_qctx.extras.get("examples_used") or []) if _xblk else []
        # ── A person's correction is APPLIED, on every path (2026-12-09) ─────────────────────────────────────────
        # The audit: 👎 "exclude Cancelled items from the denominator", the same question again — and the same SQL and
        # figure, under a receipt that read "Applied… resolved by verdict". A correction reached a model only on the
        # last-resort branch; a statement the platform compiled (an approved metric, an object query, a typed query)
        # never saw it. Now the standing corrections that are ABOUT this question (`feedback.priors`) are applied to
        # whatever statement answers it: a compiled statement is handed to the writer with the correction, and the
        # answer says — beside its figure and on its receipt — that it follows a person's correction and not the
        # approved definition as it stands. "Applied" is said only when the statement changed.
        _corr: list[dict] = []
        try:
            from pramanyx.custom_agents.context import current_agent as _corr_agent
            from pramanyx.feedback.priors import matched_corrections as _matched_corrections
            _ca = _corr_agent()
            for _cq in dict.fromkeys([_persist_q, question]):
                _corr = _matched_corrections(_cq, connection_id, agent_id=_ca.id if _ca is not None else "")
                if _corr:
                    break
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "the corrections about this question could not be read; the answer is written without them",
                     counter="chat.corrections_matched", conn_id=connection_id)
            _corr = []

        # ── Ground-first resolution (flag `ask.resolve_first`) ────────────────
        # Decide ONCE, deterministically, whether this is answerable as asked —
        # BEFORE anything model-shaped runs. This sits ABOVE the semantic compiler
        # and the ambiguity probe deliberately: both spend an LLM call parsing/probing
        # the question, which is wasted work (cost + latency) when the verdict is
        # an honest abstention. Best-effort: a resolver failure leaves `_resolution`
        # None and the answer proceeds ungrounded rather than not at all.
        _checkpoint()   # before the resolver — the first of the prelude's paid calls
        _resolution = None
        try:
            from pramanyx.semantic.answer_resolution import resolve as _resolve_answer
            # Conversation-aware: a follow-up inherits the prior turn's entity/filter so a
            # mode switch or a "break that down" doesn't lose the earlier grounding. Empty
            # for a fresh question, which is what makes this single-turn-safe — the
            # follow-up test is the gate, not a flag.
            _prior_ctx = _prior_turn_context(history) if is_followup(question) else ""
            _resolution = _resolve_answer(question, schema=_full_schema, db=db,
                                          connection_id=connection_id,
                                          eff_schema=canvas_scope_eff_schema,
                                          prior_context=_prior_ctx,
                                          metric_names=question_plan.names if question_plan else None)
            # "X is not present in this data" names only what the PERSON said. The conversation hands this core its
            # own rewording, padded with the period's dates and the metric's definition, and LuxExperience's context
            # evals (2026-11-26) were refused on those words: “UTC.”, “gmv_eur divided”, “order_items joined”.
            if _resolution is not None and _persist_q != question and _resolution.not_found:
                from pramanyx.semantic.answer_resolution import said_by_person
                _resolution.not_found = said_by_person(_resolution.not_found, _persist_q)
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "ground-first resolution is best-effort; answering without it",
                     counter="chat.resolve")

        def outside_canvas(sql: str):
            # Reject before model handoff, cached answers or evaluation framing.
            # The database door independently holds the final executed statement.
            hold = _es.held()
            if not hold or not sql or not hold.outside(sql, db.dialect, canvas_scope_eff_schema):
                return None
            allowed = ", ".join(hold.tables[:8]) if hold.tables else hold.schema
            if len(hold.tables) > 8:
                allowed += f" and {len(hold.tables) - 8} more"
            message = f"That question needs data outside this canvas. Available here — {allowed}."
            emit("mode", {"query_mode": "final_text"})
            _receipt({"guard": "canvas_scope", "action": "refused", "detail": message})
            emit("headline", {"headline": message})
            emit("done", {})
            if save_text_here:
                try:
                    save_chat_turn(question=_persist_q, connection_id=connection_id, headline=message,
                                   sql="", session_id=session_id, columns=[], rows=[], chart_type="none",
                                   tables_used=[], intent="", approach=[], canvas_id=canvas_id)
                except Exception:
                    logger.warning("Could not save canvas scope refusal", exc_info=True)
            return _AnswerCoreResult(outcome="abstained", mode="final_text", headline=message,
                                     guard_receipts=receipts)

        # Honest abstention: a clear filter entity isn't in the data → say so with
        # what IS present, instead of running an empty filter and narrating around
        # the emptiness (the "Mytheresa isn't a franchise here" case). But NEVER dead-end a
        # FOLLOW-UP when conversation-context is on — the entity/reference may be implicit from
        # the conversation, so let the history-aware generator answer instead of a terminal stop.
        _abstain_ok = not is_followup(question)
        if _resolution is not None and _resolution.feasibility == "not_answerable" and _abstain_ok:
            _abstain = _resolution.caveat
            emit("mode", {"query_mode": "final_text"})
            emit("headline", {"headline": _abstain})
            emit("done", {})
            try:
                if save_text_here:
                    save_chat_turn(
                        question=_persist_q, connection_id=connection_id, headline=_abstain[:2000],
                        sql="", session_id=session_id, columns=[], rows=[], chart_type="none",
                        tables_used=[], intent="", approach=[], canvas_id=canvas_id)
            except Exception as exc:
                from pramanyx.kernel.errors import tolerate
                tolerate(exc, "abstention turn save is best-effort; the message was already streamed",
                         counter="chat.resolve_abstain_save")
            _followups = [
                "What values are available to filter by?",
                "Show the same measure without that filter",
            ]
            emit("followups", {"questions": _followups})
            return _AnswerCoreResult(
                outcome="abstained", mode="final_text", headline=_abstain,
                followups=_followups, guard_receipts=receipts)

        # The metric engine where answers are made (2026-11-26, `agent/governed_metric`): a question naming a governed
        # metric written as parts starts from that metric compiled for it — by what it names, over the period it names —
        # where the bar is met. Topmost of the reference queries: it says it takes precedence.
        # Structure first (2026-11-30, the user: "one big dinosaur of a prompt which technically says forget everything
        # that you have built"): the question read into a governed metric or an object query (`agent/structured_reading`)
        # before any model writes SQL. Complete — every word of the question accounted for — the platform runs it and no
        # SQL is written; partial, a model is handed that statement and the words it does not cover, not the warehouse.
        # Not on a follow-up: its words lean on the turn before, which this reading does not see.
        _governed = None
        _reading = None
        _repair_schema = ""
        _plan = question_plan
        try:
            from pramanyx.agent.followup import is_followup as _is_followup
            if not (_is_followup(question) or (bool(history) and _is_followup(_persist_q))):
                from pramanyx.agent.structured_reading import read as _read_structure
                # named in the PERSON's words first: the conversation's rewording may call it something else ("average
                # dispatch lag" for theLook's "placed to shipped", a share), and no governed metric was found (2026-11-26)
                for _q in dict.fromkeys([_persist_q, question]):
                    _plan = QuestionPlan.for_turn(question_plan, _q, connection_id, canvas_scope_eff_schema,
                                                  db.dialect, _quick_reader())
                    if not _plan.read_done:
                        _plan.reading = _read_structure(_q, connection_id, schema_scope=canvas_scope_eff_schema,
                                                        dialect=db.dialect, names=_plan.names)
                        _plan.read_done = True
                    _reading = _plan.reading
                    if _reading is not None:
                        break
            if _reading is not None:
                if refused := outside_canvas(_reading.sql):
                    return refused
                _governed = _reading.reference
                emit("structured", _reading.event())
                # its repairs and its check read the tables it reads and the ones its words name, not the warehouse
                from pramanyx.tools.schema import table_blocks as _table_blocks
                _repair_schema = _table_blocks(_full_schema, _reading_tables(_reading, _full_schema, db.dialect))
        except AmbiguousRole as exc:
            message = str(exc)
            emit("mode", {"query_mode": "final_text"})
            _receipt({"guard": "metric_relationship", "action": "refused", "detail": message})
            emit("headline", {"headline": message})
            emit("done", {})
            return _AnswerCoreResult(outcome="abstained", mode="final_text", headline=message,
                                     guard_receipts=receipts)
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "the question could not be read into the platform's structure; the answer writes its own",
                     counter="answer.structured_reading", conn_id=connection_id)
            _governed, _reading, _repair_schema, _plan = None, None, "", None
        # Semantic Compiler (backlog #11): for an ad-hoc aggregate no governed metric covers — scalar, timeseries,
        # breakdown, ranking over one table — a reference query assembled from the verified ontology. A governed metric is
        # computed one way, by the metric engine (the plan of record, 2026-11-27): so it runs only when the governed
        # reference above did not apply, and a compiled intent that names a metric is not offered. Always on: the
        # `PRAMANYX_COMPILER` switch it sat behind was a feature flag (removed).
        _checkpoint()   # before the compiler round-trip
        # The question the structure did not read is asked of a model as ONE typed query over a small catalog of what it
        # names (`agent/typed_query`); the platform's compiler writes the SQL. It replaced, 2026-11-30, both the
        # ~40,000-character SQL request (the user: "now get rid of the big prompt") and the semantic compiler's own model
        # call that offered a reference query inside it.
        _compiled_sql = None
        _compiled_intent = None
        _typed = None
        _group_filter = needs_group_filter(question)
        if _reading is None and not _group_filter:
            try:
                from pramanyx.agent.typed_query import ask as _ask_typed, prepare_catalog
                if _plan is not None and _plan.prepared is None:
                    _plan.prepared = prepare_catalog(
                        question, connection_id, schema_scope=canvas_scope_eff_schema, names=_plan.names)
                from pramanyx.kernel.clock import clock_line as _clock_line
                # Resolve before planning. The object writer needs the same verified
                # literal bindings as the completion and fallback writers.
                _binding = _resolution.prompt_constraints if _resolution is not None else ""
                _history = "\n\n".join(x for x in (_steering, history_section) if (x or "").strip())
                _typed = _ask_typed(question, connection_id, dialect=db.dialect, schema_scope=canvas_scope_eff_schema,
                                    prepared=_plan.prepared if _plan is not None else None,
                                    today=_clock_line(), history="\n\n".join(filter(None, (_history, _binding))))
                if _typed is not None:
                    emit("structured", {"path": "typed" if _typed.compiled else "last_resort", "source": "model",
                                        "entities": _typed.entities, "attempts": _typed.attempts, "chars": _typed.chars,
                                        **({"query": _typed.query} if _typed.query else {}),
                                        **({"unanswerable": _typed.unanswerable} if _typed.unanswerable else {}),
                                        **({"refused": _typed.refused} if _typed.refused and not _typed.compiled else {})})
                    from pramanyx.tools.schema import table_blocks as _table_blocks
                    # its check and its repairs read the tables its statement reads; before it compiles (the last
                    # resort), the tables of the entities it names
                    _typed_tables = (_reading_tables(_SqlOnly(_typed.sql), _full_schema, db.dialect) if _typed.compiled
                                     else _typed.tables)
                    _repair_schema = _table_blocks(_full_schema, _typed_tables) or _repair_schema
            except Exception as exc:
                from pramanyx.kernel.errors import tolerate
                tolerate(exc, "the typed query could not be asked; the last resort writes the SQL from the question's "
                              "tables", counter="answer.typed_query", conn_id=connection_id)
                _typed = None


        # Deterministic complexity assessment (cost-tiered routing, Part 2). We assess
        # every question and surface the tier on the Trust Receipt, but the user-facing
        # SQL answer deliberately stays on the frontier "coder" model: a deceptively
        # "simple" question can be grain-tricky (e.g. "items per order"), and Pramanyx's
        # proven combination is the frontier model + deterministic guards — routing the
        # answer to a cheaper model would just shift work onto the guards. The cost lever
        # is applied to the robust routing *decision* instead (classify_question). See
        # docs/NL2SQL_WINNING_FORMULA_2026.md.
        # Constrain generation with what the resolution settled (entity binding,
        # grain ceiling). The resolution itself ran ABOVE the compiler; the prepend
        # happens here — after every other prompt section — so the settled facts
        # stay the topmost block the generator sees.

        from pramanyx.agent.complexity import assess_complexity
        _cx = assess_complexity(question)
        # Run the (blocking) LLM call in a worker thread so the event loop stays
        # free to serve other pages (catalog/inbox/home) while the query runs.
        # CK-0.2: token-stream the coder's `headline` field as it is written, filling the
        # otherwise-dead SQL-generation wait with the answer's headline typing in. The deltas
        # are the RAW (pre-grounding) headline; the terminal grounded `headline` event below is
        # authoritative and overwrites the stream (self-healing, mirroring the `narrative` stream).
        # Flag off = the exact pre-streaming blocking call, byte-identical.
        # Chart-grammar: the system prompt no longer offers the combo chart (one measure
        # per exhibit; the renderer's deterministic dual-axis gate is the only door).
        # The legacy vocabulary still exists for the benchmark and custom-agent quality
        # paths, which were never gated by this and keep `CHAT_SQL_SYSTEM`.
        # No request carries the warehouse (2026-11-30): a partial reading hands the model the platform's statement and
        # the words it does not cover; a typed query that compiled is the platform's to run; anything else is the last
        # resort — SQL from the tables of the entities the question names (or, naming none, the few its words are most
        # about), with the definitions it names, the verified queries and corrections that match, and nothing more.
        _sql_system, _sql_request = None, ""
        from pramanyx.agent.sql_context import date_filter_note, timestamp_window_hint
        from pramanyx.kernel.clock import period_read
        try:
            _requested_period = period_read(question)
            _window_hint = timestamp_window_hint(_requested_period)
        except (OverflowError, ValueError):
            # An out-of-range date in the question must not prevent an answer.
            _requested_period, _window_hint = {}, ""
        from pramanyx.tools.schema import measurement_context
        if _reading is None and not (_typed is not None and _typed.compiled):
            from pramanyx.agent.prompts import last_resort_sql_system as _last_resort_system
            _lr_tables = list(_typed.tables) if _typed is not None and _typed.tables else []
            if not _lr_tables and _plan is not None and _plan.prepared:
                _lr_tables = list(dict.fromkeys(t for e in _plan.prepared[1] for t in e.source_tables or []))
            if not _lr_tables:
                from pramanyx.tools.schema import parse_schema_tables as _pst
                from pramanyx.tools.schema_linker import tables_most_about as _most_about
                _lr_tables = _most_about(question, _full_schema, list(_pst(_full_schema).keys()), 3,
                                         connection_id=connection_id)
            _lr_schema = measurement_context(_full_schema, _lr_tables, question=question)
            _repair_schema = _lr_schema or _repair_schema
            from pramanyx.answer.scale import scale_rule
            _sql_system = _last_resort_system()
            if not frame_only and (rule := scale_rule(_persist_q)):
                _sql_system += " " + rule
            _sql_request = "\n\n".join(x for x in (
                _clock_block(settle_days=_learned_settle(connection_id)), _window_hint, _dialect_block,
                _steering,
                (_resolution.prompt_constraints if _resolution is not None else "") or "",
                _approved_named(question, connection_id, canvas_scope_eff_schema,
                                names=_plan.names if _plan is not None else None),
                (_tblk or "").strip(), (_cblk or "").strip(), (_xblk or "").strip(),
                ("TABLES (the ones the question is about — nothing else may be read):\n" + _lr_schema) if _lr_schema else "",
                history_section.strip(),
                (f"WHY NOT ONE OBJECT QUERY: {_typed.unanswerable or _typed.refused}" if _typed is not None and
                 (_typed.unanswerable or _typed.refused) else ""),
                f"QUESTION: {question}") if x)
        if _reading is not None and not _reading.complete:
            # partial: the platform's statement, the words it does not cover, the tables it reads and the ones those
            # words name — with the clock and the dialect. Not the warehouse.
            from pramanyx.agent.prompts import completing_sql_system as _completing_system
            _read_tables = _reading_tables(_reading, _full_schema, db.dialect)
            _read_context = measurement_context(_full_schema, _read_tables, question=question)
            _repair_schema = _read_context or _repair_schema
            _sql_system = _completing_system()
            _sql_request = "\n\n".join(x for x in (
                _clock_block(settle_days=_learned_settle(connection_id)), _window_hint, _dialect_block,
                _steering,
                (_resolution.prompt_constraints if _resolution is not None else "") or "",
                _reading.request(question, schema_tables=_read_context),
                (_xblk or "").strip(),
                history_section.strip()) if x)
        # A correction about this question and a statement the platform compiled: the writer is handed both, and
        # applies the one to the other (`prompts.correcting_sql_system`). `_statement` is what "applied" is judged
        # against afterwards — the statement as it stood before the correction.
        _statement = (_reading.sql if _reading is not None
                      else _typed.sql if (_typed is not None and _typed.compiled) else "")
        _correcting = bool(_corr and (_statement or "").strip())
        if _correcting:
            from pramanyx.agent.prompts import correcting_sql_system as _correcting_system
            from pramanyx.feedback.priors import correction_request as _correction_request
            _c_tables = _reading_tables(_reading if _reading is not None else _SqlOnly(_statement), _full_schema, db.dialect)
            _correction_context = measurement_context(_full_schema, _c_tables, question=question)
            _repair_schema = _correction_context or _repair_schema
            _c_caption = (_reading.caption if _reading is not None else _typed.caption) or "the question"
            _c_left = list(getattr(_reading, "leftover", None) or []) if _reading is not None else []
            _sql_system = _correcting_system()
            _sql_request = "\n\n".join(x for x in (
                _clock_block(settle_days=_learned_settle(connection_id)), _window_hint, _dialect_block,
                ("THE PLATFORM'S STATEMENT — compiled from this organisation's own definitions. It answers: "
                 + _c_caption + ".\n" + _statement.strip()),
                ("THE QUESTION ALSO ASKS (words the statement does not cover yet): " + ", ".join(_c_left)) if _c_left else "",
                _correction_request(_corr),
                ("AVAILABLE TABLES:\n" + _correction_context) if _correction_context else "",
                f"QUESTION: {question}") if x)
        if _sql_system and _group_filter:
            _sql_system += (" Check the grain of the threshold. If it counts related records per group, "
                            "aggregate those records first, then count the qualifying groups.")
        if _sql_system and canvas_scope_tables and not canvas_scope_full:
            _sql_system += (
                "\nUse only the selected Data Canvas tables. Group by the exact column requested when present. "
                "Never substitute another category or join an external dimension, even if suggested by an "
                "example. Decline if the required data is absent."
            )
            _sql_request = "Selected Data Canvas tables: " + ", ".join(canvas_scope_tables) + "\n\n" + _sql_request
        import queue as _hq_mod
        import threading as _hthreading
        import time as _htime
        _hl_q = _hq_mod.Queue()
        _hl_result: dict = {}

        def _hl_worker() -> None:
            # complete_streaming falls back to blocking complete() on any streaming failure,
            # so "exc" only means BOTH paths failed — re-raised below, exactly as today.
            try:
                if _correcting and _deadline.skip("a recorded correction was not applied: the platform's statement "
                                                  "was given as it stands"):
                    _cr, _ct = _reading, _typed
                    _hl_result["ans"] = _ChatAnswer(
                        sql=_statement, headline=(_cr.caption if _cr is not None else _ct.caption),
                        chart_type=(_cr.chart_type if _cr is not None else _ct.chart_type),
                        intent=f"You want to see {(_cr.caption if _cr is not None else _ct.caption)}.",
                        approach=list((_cr.steps if _cr is not None else _ct.steps)))
                    _hl_result["as_is"] = True
                elif _correcting:
                    _hl_result["ans"] = get_provider("coder").complete_streaming(
                        system=_sql_system, user=_sql_request, response_model=_ChatAnswer,
                        text_field="headline", on_text=_hl_q.put,
                    )
                elif _reading is not None and _reading.complete:
                    # complete: the platform's statement IS the query; no SQL is written. The narrator writes the
                    # sentence once the rows are in.
                    _hl_result["ans"] = _ChatAnswer(sql=_reading.sql, headline=_reading.caption,
                                                    chart_type=_reading.chart_type,
                                                    intent=f"You want to see {_reading.caption}.",
                                                    approach=list(_reading.steps))
                elif _reading is not None and _deadline.skip(
                        "the platform's statement was given as it stands, without "
                        + ", ".join(f"“{w}”" for w in (_reading.leftover or ["the words it left"]))):
                    # out of time: the platform's own statement is the answer; the words it did not apply are said
                    _hl_result["ans"] = _ChatAnswer(sql=_reading.sql, headline=_reading.caption,
                                                    chart_type=_reading.chart_type,
                                                    intent=f"You want to see {_reading.caption}.",
                                                    approach=list(_reading.steps))
                    _hl_result["as_is"] = True
                elif _typed is not None and _typed.compiled:
                    # the model chose the query's parts; the compiler wrote it — no SQL from the model
                    _hl_result["ans"] = _ChatAnswer(sql=_typed.sql, headline=_typed.caption, chart_type=_typed.chart_type,
                                                    intent=f"You want to see {_typed.caption}.",
                                                    approach=list(_typed.steps))
                else:
                    _hl_result["ans"] = get_provider("coder").complete_streaming(
                        system=_sql_system, user=_sql_request, response_model=_ChatAnswer,
                        text_field="headline", on_text=_hl_q.put,
                    )
            except Exception as worker_exc:
                _hl_result["exc"] = worker_exc
            finally:
                _hl_q.put(None)   # sentinel: the stream is over

        # The turn's context goes with the call (its trace, its org, its metering): a bare Thread starts with an empty
        # one, so the headline's model call was written under no trace — dropped, until 2026-11-09 — on every turn.
        import contextvars as _hctx
        _hl_thread = _hthreading.Thread(target=_hctx.copy_context().run, args=(_hl_worker,), daemon=True,
                                        name="headline-stream")
        _hl_thread.start()
        # Drain partials → SSE deltas, throttled (grew ≥6 chars or >120ms) — a headline is
        # short, so a tighter throttle than the narrative keeps it typing smoothly.
        _hl_last_len, _hl_last_ts = 0, _htime.monotonic()
        _HL_EMPTY = object()

        def _hl_poll():
            try:
                return _hl_q.get(True, 0.25)
            except _hq_mod.Empty:
                return _HL_EMPTY

        while True:
            _hitem = _hl_poll()
            if _hitem is _HL_EMPTY:
                # Cancellation checkpoint. This branch ticks every 250 ms for the
                # whole coder round-trip — one of the two longest un-emitting
                # stretches of the turn — so a client that left stops paying here
                # rather than at the next frame.
                if cancelled():
                    raise _CoreCancelled()
                continue
            if _hitem is None:
                break
            if not isinstance(_hitem, str):
                continue
            _hnow = _htime.monotonic()
            # PENDING item 22 — this headline is written BEFORE its query runs, so a number in it is a prediction:
            # its words may type in, and it stops at the word holding its first digit until the rows are in (the
            # grounded headline replaces it then).
            _hshown = _numberless_prefix(_hitem)
            _held = len(_hshown) < len(_hitem.rstrip())       # at a number: flush the words before it now
            if len(_hshown) > _hl_last_len and (_held or len(_hshown) - _hl_last_len >= 6
                                                or _hnow - _hl_last_ts > 0.120):
                _hl_last_len, _hl_last_ts = len(_hshown), _hnow
                emit("headline_delta", {"headline": _hshown})
        _hl_thread.join()
        if "exc" in _hl_result:
            raise _hl_result["exc"]
        answer: _ChatAnswer = _hl_result["ans"]

        final_sql = answer.sql
        # Trust-receipt provenance signals — recorded ONLY when a guard
        # demonstrably fires this turn (honest lineage, not aspirational).
        _rcpt = {"compiled": False, "defan": False, "grounded": False, "lint": False,
                 # Wave 3 / 2.3 — the user pressed "Answer anyway": the question was
                 # open to more than one reading and they asked for a best guess. That
                 # is an ASSUMPTION the answer rests on, and until now it was recorded
                 # nowhere — `guard:ambiguous_question` fires off re-derived complexity,
                 # not off the user's own decision to skip.
                 "assumed": bool(assumed_default)}
        # The semantic compiler offers a grounded reference query as a HINT in the prompt above;
        # it no longer OVERRIDES the LLM. Overriding served confidently-wrong answers whenever the
        # compiler could not faithfully express the question — a computed late-delivery condition, a
        # ratio like ROAS, a year filter, or a cross-entity join (brands⋈products): it compiled a
        # plausible-but-wrong shape and ran THAT instead of the LLM's correct SQL. We record the
        # receipt + emit the badge only when the LLM adopted the grounded query verbatim.
        _started_compiled = bool(_compiled_sql and final_sql.strip() == _compiled_sql.strip())
        # …and whether it started from the governed metric it was handed: said on the stream, so the metric bar counts
        # the answers that used the engine, and kept on the receipt
        # A question asking for a governed metric and nothing else is answered by the PLATFORM running its definition,
        # whatever the model wrote; the model only says what it found (2026-11-26, the user: a governed definition was
        # "only a hint" — "the basis of grounding that we claim"). A question that cuts or conditions it stays the model's,
        # started from the definition, and the receipt says whether it kept it.
        _platform_ran = bool(_reading is not None and ((_reading.complete and not _correcting)
                                                       or _hl_result.get("as_is")))
        # What became of the corrections about this question — judged on the statement, never on the match:
        #   applied      the platform's statement was CHANGED by the writer that was handed the correction;
        #   not_applied  it came back unchanged (or there was no time to hand it over);
        #   given        no platform statement existed — the writer wrote from scratch with the correction in view,
        #                and what it wrote is not the statement that was judged wrong.
        # Read again just before the receipt is written, on the statement that finally ran (`_correction_state`).
        from pramanyx.tools.prior_analyses import same_query as _same_q

        def _correction_state(statement: str) -> str:
            if not _corr:
                return ""
            if _correcting:
                return ("applied" if not _hl_result.get("as_is") and _same_q(statement) != _same_q(_statement)
                        else "not_applied")
            _judged = {_same_q(c.get("sql_source") or "") for c in _corr if (c.get("sql_source") or "").strip()}
            return "not_applied" if _same_q(statement) in _judged else "given"
        _corrected = _correction_state(final_sql) == "applied"
        if _corrected:
            emit("sql", {"sql": final_sql})
        if _reading is not None:
            _receipt({"guard": "structured_reading",
                      "action": "corrected_by_a_person" if _corrected
                      else "compiled" if (_reading.complete and not _correcting) or (_correcting and not _hl_result.get("as_is"))
                      else "as_it_stands" if _hl_result.get("as_is")
                      else "completed_by_model",
                      "detail": (f"{_reading.caption}: compiled by the platform from its "
                                 f"{'metric engine' if _reading.source == 'metric' else 'objects'}"
                                 + ("" if _reading.complete else
                                    "; the model added: " + ", ".join(_reading.leftover)))})
        # ── Unit premise (2026-12-08) — a unit the question asserts is tested before it is obeyed ──────────────
        # "sale_price is stored in cents, so divide it by 100" answered $13,568.30 for $1,356,830.33 under a signed
        # receipt. A statement that divides a stored amount by 100 or 1000 makes a claim the column's own values decide
        # (`sql/unit_scale`): disproved, the division is removed and said; not disproved, it is kept and said. On every
        # statement — the platform's own, a model's completion of it, a model's from scratch.
        _unit_said: list[str] = []
        if refused := outside_canvas(final_sql) or held_answer():
            return refused
        try:
            from pramanyx.sql.unit_scale import guard as _unit_guard
            from pramanyx.tools.profile_cache import column_profile as _column_profile
            # Neither whole-column profiles nor internal scale probes are
            # evidence for a restricted reader. Keep the unverified-unit note.
            _unit = _unit_guard(final_sql, _persist_q or question, None if reader.policy else db,
                                connection_id, dialect=db.dialect, profile_of=None if reader.policy else _column_profile)
            if _unit is not None and _unit.action:
                if _unit.action == "removed":
                    final_sql = _unit.sql
                    emit("sql", {"sql": final_sql})
                _receipt(_unit.receipt())
                _rcpt["unit_premise"] = _unit.action
                _unit_said.append(_unit.said)
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "the unit-premise guard is fail-open; the statement runs as written",
                     counter="chat.unit_premise", conn_id=connection_id)
        if _governed is not None:
            # …unless a person's correction changed it: that is the reading this answer states, and the metric's own
            # statement put back over it would be the correction cited and not obeyed (2026-12-09)
            if _governed.plain and not _governed.adopted_by(final_sql) and not _corrected:
                final_sql, _platform_ran = _governed.sql, True
                emit("sql", {"sql": final_sql})
            if _governed.quality:
                _receipt({"guard": "metric_quality", "action": "flagged",
                          "detail": f"{_governed.label}: " + "; ".join(_governed.quality)})

        # A writer can decline without producing a statement. After the
        # governed fallback there is no query to parse, repair or execute.
        def withhold_statement():
            message = disclosure.refusal_text()
            emit("mode", {"query_mode": "final_text"})
            _receipt({"guard": "unverified_answer", "action": "not_answered", "detail": message})
            emit("headline", {"headline": message})
            saved = ""
            # A conversation tool can still recover. Its outer turn owns the
            # final answer, and evaluation frames must never create history.
            if save_text_here and session_id:
                try:
                    saved = save_chat_turn(question=_persist_q, connection_id=connection_id,
                                           headline=message, sql="", session_id=session_id,
                                           chart_type="none", canvas_id=canvas_id)
                except Exception as exc:
                    from pramanyx.kernel.errors import tolerate
                    tolerate(exc, "Could not save the withheld answer", counter="chat.abstain_save")
            emit("done", {"has_receipt": False, **({"inv_id": saved, "stored_report_id": saved} if saved else {})})
            return _AnswerCoreResult(outcome="abstained", mode="final_text", headline=message,
                                     inv_id=saved, guard_receipts=receipts)

        if not final_sql.strip() or fixed_text_answer(question, final_sql, db.dialect):
            return withhold_statement()
        _checked_statement = final_sql

        # ── Semantic column alignment — deterministic pre-execution check ─────
        # Catches wrong entity column (e.g. product_id used for seller analysis)
        # and injects a fix hint into SqlWriter if a rewrite is needed.
        # GM-3 — the quick path's own guards, each named here once it has RUN on the statement (a check
        # that raised is not credited); added to the result's doors after execution.
        _checked: list[str] = []
        _semantic_fix_hint = ""
        try:
            from pramanyx.tools.semantic_validator import check_entity_column_alignment
            _sem_warnings = check_entity_column_alignment(question, final_sql, schema)
            _checked.append("entity-columns")
            if _sem_warnings:
                _semantic_fix_hint = " | ".join(w.to_prompt_text() for w in _sem_warnings)
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "entity-column alignment pre-check is best-effort; executing the SQL without the hint",
                     counter="chat.semantic_alignment")

        # ── Fan-out detection (M24d) — multi-fact join amplification ───────────
        # Conservative, zero-false-positive detector (validated on 121 official
        # TPC-H/TPC-DS queries). When ≥2 satellites of a shared hub are aggregated
        # across a direct join, the totals over-count; the hint drives a directed
        # pre-aggregate rewrite below (adopted only if it re-executes cleanly).
        _fanout_fix_hint = ""
        try:
            from pramanyx.sql.fanout import detect_fanout, defan, dimension_ratio_chasm
            from pramanyx.tools.schema import parse_schema_tables as _pst
            _pst_cols = _pst(_full_schema)
            _ff = detect_fanout(final_sql, _pst_cols, dialect=db.dialect) or \
                dimension_ratio_chasm(final_sql, _pst_cols, dialect=db.dialect)
            _checked.append("fan-out")
            if _ff and not _platform_ran:
                # Deterministic de-fan FIRST (the LLM-rewrite path is only ~20%
                # reliable on a known fan-out — it returns plausible CTEs that still
                # double-count). The DISTINCT-dedup (parent_fanout) and per-satellite
                # pre-aggregate (chasm) rewrites are exact + filter-preserving (TPC-H
                # verified). Adopt only if it dry-runs clean; else fall back to the hint.
                _rw = defan(final_sql, _ff, dialect=db.dialect)
                _adopted = False
                if _rw and _rw.strip() != final_sql.strip():
                    _dry_ok, _ = db.dry_run(_rw)
                    if _dry_ok:
                        _before_sql = final_sql
                        final_sql = _rw
                        _adopted = True
                        _rcpt["defan"] = True
                        emit("sql", {"sql": final_sql})
                        emit("fanout", {"hub": _ff.hub_root, "satellites": _ff.satellites, "corrected": True})
                        _receipt({
                            "guard": "fanout_defan", "action": "rewrote_sql",
                            "detail": (f"join fans out {_ff.hub_root} across "
                                       f"{', '.join(_ff.satellites or [])} - replaced with the "
                                       "exact pre-aggregated rewrite"),
                            "before": _before_sql[:2000], "after": final_sql[:2000]})
                if not _adopted:
                    _fanout_fix_hint = _ff.to_prompt_text()
                    emit("fanout", {"hub": _ff.hub_root, "satellites": _ff.satellites})
                    _receipt({
                        "guard": "fanout_defan", "action": "hinted",
                        "detail": ("fan-out detected but no provable rewrite exists; the "
                                   "repair hint goes back to the model instead")})
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "fan-out detection/de-fan guard is best-effort; executing the original SQL",
                     counter="chat.fanout_guard")

        # ── Lint before execution — catch known anti-patterns in code, not prompts ──
        from pramanyx.sql.lint import lint as _lint_sql, error_hint as _lint_hint, has_errors as _lint_has_errors
        from pramanyx.sql.writer import SqlWriter
        _lint_issues = _lint_sql(final_sql, dialect=db.dialect)
        # Entity-count grain (2026-08-14): "how many orders" answered by COUNT(*) on a
        # line-item table counts the wrong thing (Superstore: 806 vs 406). Deterministic,
        # precision-first (pramanyx/sql/grain_intent.py); rides the SAME repair round as
        # lint so it costs no extra call and its before/after lands on the receipt.
        try:
            from pramanyx.sql.grain_intent import count_star_over_finer_grain as _csfg
            from pramanyx.sql.lint import LintIssue as _LintIssue
            from pramanyx.tools.schema import parse_schema_tables as _pst_grain
            _cols_in_scope = [c for cols in _pst_grain(_full_schema).values() for c in cols]
            _grain_dx = _csfg(question, final_sql, _cols_in_scope)
            if _grain_dx:
                _lint_issues = list(_lint_issues) + [_LintIssue(
                    severity="error", rule="count_star_entity_grain",
                    message=_grain_dx, hint=_grain_dx)]
                _receipt({"guard": "count_star_entity_grain", "action": "hinted",
                          "detail": _grain_dx[:400]})
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "entity-count grain check is best-effort; the SQL runs as written",
                     counter="chat.entity_grain")
        if _lint_has_errors(_lint_issues) and not _platform_ran and not _deadline.skip(
                "a repair of the statement before it ran"):
            try:
                _writer = SqlWriter(db, schema_str=_repair_schema)
                # A4 - the repair round sees what the guards already did, so a fix
                # cannot undo an adopted de-fan without knowing it existed.
                _lint_hint_txt = _lint_hint(_lint_issues)
                if _rcpt.get("defan"):
                    _lint_hint_txt += (
                        "\nGUARD ALREADY APPLIED: the SQL was de-fanned (pre-aggregated "
                        "to avoid join over-counting) - preserve that structure in your fix.")
                _before_lint = final_sql
                _lint_fix = _writer.fix(
                    final_sql,
                    "SQL quality issues detected before execution",
                    hint=_lint_hint_txt,
                    max_retries=1,
                )
                if _lint_fix.ok:
                    final_sql = _lint_fix.sql
                    _rcpt["lint"] = True
                    _receipt({
                        "guard": "sql_lint", "action": "rewrote_sql",
                        "detail": "; ".join(i.message for i in _lint_issues[:3])[:400],
                        "before": _before_lint[:2000], "after": final_sql[:2000]})
            except Exception as exc:
                from pramanyx.kernel.errors import tolerate
                tolerate(exc, "lint auto-fix is non-fatal; proceeding with the original SQL",
                         counter="chat.lint_fix")

        # ── Scope guard — block cross-schema leakage on a scoped canvas ──────────
        # search_path pins BARE names to the canvas schema, but an EXPLICITLY
        # qualified reference to a sibling schema (e.g. `netflix.orders` for a missimi
        # canvas) bypasses search_path and would silently answer from the wrong
        # dataset. Detect any out-of-scope schema reference and force a repair.
        _scope_fix_hint = ""
        if canvas_scope_eff_schema and final_sql:
            try:
                from pramanyx.sql.tables import extract_tables
                _allowed = canvas_scope_eff_schema.strip().lower()
                # CTE-safe extraction: a sibling-schema ref hidden inside a CTE body
                # (WITH x AS (SELECT * FROM netflix.orders) ...) is still surfaced,
                # while CTE aliases (no schema) never false-trigger.
                _oos = sorted({
                    f"{_r.schema}.{_r.table}"
                    for _r in extract_tables(final_sql, db.dialect)
                    if _r.schema and _r.schema.strip().lower()
                    not in (_allowed, "information_schema", "pg_catalog", "system")
                })
                _checked.append("scope")
                if _oos:
                    _scope_fix_hint = (
                        f"OUT-OF-SCOPE TABLES {_oos}: this question is scoped to the "
                        f"'{canvas_scope_eff_schema}' schema ONLY. Rewrite using exclusively "
                        f"{canvas_scope_eff_schema}.* tables — never reference another schema."
                    )
            except Exception as _e:
                logger.debug("chat scope guard is best-effort; skipped: %s", _e)

        # The filter value-domain guard runs AFTER the pre-flight below, on the statement that will run (see there).
        _filter_fix_hint = ""
        _unchecked_caveats: list[str] = []   # GM-4 — what a guard here could not check, said on the result
        _unchecked_caveats.extend(_unit_said)    # the unit-premise guard's sentence, beside the figure
        _frun = None                         # the filter guard's run over the statement that runs

        # ── Breakdown-grain guard — "top product CATEGORIES" grouped by product_id ──
        # The model sometimes groups a categorical breakdown at too fine a grain (an id),
        # ranking individual rows instead of the named dimension. Repair toward the dimension.
        _grain_fix_hint = ""
        if final_sql:
            try:
                _grain_fix_hint = _breakdown_grain_hint(question, final_sql, db.dialect)
                _checked.append("breakdown-grain")
            except Exception as _e:
                logger.debug("chat breakdown-grain guard is best-effort; skipped: %s", _e)

        # ── id-arithmetic guard — a measure multiplied by a key fabricates a magnitude ──
        # `SUM(unit_price * order_item_id)` for "revenue" multiplies price by the row's
        # PRIMARY KEY (the €150M scar when order_items has no quantity column); it runs clean
        # and over-counts silently. Force a repair toward aggregating the measure alone.
        _idmath_fix_hint = ""
        if final_sql:
            try:
                from pramanyx.sql.fanout import measure_times_key_arithmetic
                _idmath_fix_hint = measure_times_key_arithmetic(final_sql, dialect=db.dialect) or ""
                _checked.append("id-arithmetic")
            except Exception as _e:
                logger.debug("chat id-arithmetic guard is best-effort; skipped: %s", _e)

        # ── ratio-of-sums guard — AVG(a/b) is the wrong recipe for a group-level rate ──
        # Averaging per-row ratios over-weights small-denominator rows (the freight-%
        # 1.48%-vs-2.17% scar). Force a repair toward SUM(a)/NULLIF(SUM(b),0).
        _ratio_fix_hint = ""
        if final_sql:
            try:
                from pramanyx.sql.fanout import avg_of_row_ratios
                _ratio_fix_hint = avg_of_row_ratios(final_sql, dialect=db.dialect) or ""
                _checked.append("ratio-of-sums")
            except Exception as _e:
                logger.debug("chat ratio-of-sums guard is best-effort; skipped: %s", _e)

        # R6 (mode cross-pollination) — Insight had parent-fanout + dimension-ratio-chasm, but deep-analysis's
        # Verifier also runs the three aggregate-over-chasm detectors (the "SUM(inventory) after
        # joining 2.4M line-items, inflating ~1000x" class) that Insight could miss. Run the full
        # Verifier battery for parity and feed any hit into the same repair path. Best-effort.
        _chasm_fix_hint = ""
        if final_sql:
            try:
                from pramanyx.agent.verifier import Verifier as _Verifier
                from pramanyx.tools.schema import parse_schema_tables as _pst_chasm
                _vhits = _Verifier.scan([final_sql], _pst_chasm(schema), db.dialect)
                _checked.append("chasm")
                if _vhits:
                    _chasm_fix_hint = " | ".join(_vhits)
            except Exception as _e:
                logger.debug("chat chasm battery is best-effort; skipped: %s", _e)

        # R1/R2 (mode cross-pollination) — VALIDATE-THEN-EXECUTE via the SHARED safety pipeline.
        # Insight used to execute-then-repair, so a hallucinated column reached the result path as a
        # raw binder error before any repair ran. preflight_repair runs the one chain all modes share
        # (identifier repair -> dry-run -> deterministic candidate substitution -> typed LLM fix)
        # BEFORE the user-facing execute, so there is no failed first attempt visible to the user.
        # Preflight's literal binder samples whole columns. A scoped read must
        # reach the policy door before any such probe can supply a repair hint.
        if refused := outside_canvas(final_sql) or held_answer():
            return refused
        if final_sql and not reader.policy:
            try:
                from pramanyx.sql.safety import preflight_repair
                _pf_before = final_sql
                final_sql, _pf_receipt = preflight_repair(db, final_sql, schema)
                _checked.append("preflight")
                if final_sql.strip() != _pf_before.strip():
                    # Said, as the shared executor already says it (sql/executor.py): the rewrite was silent on the
                    # quick path, so its before-and-after — a query that would not bind and the one that did — was
                    # the one guard pair the training corpus never saw (PENDING item 23).
                    _what = [k for k in ("identifiers_repaired", "filter_bound", "aliases_uniquified", "fixed")
                             if (_pf_receipt or {}).get(k)]
                    _receipt({
                        "guard": "preflight_repair", "action": "repaired_sql",
                        "detail": (", ".join(_what) or "repaired before execution")
                                  + (f" ({_pf_receipt['error_class']})" if (_pf_receipt or {}).get("error_class") else ""),
                        "before": _pf_before[:2000], "after": final_sql[:2000]})
            except Exception as _e:
                logger.debug("chat pre-flight validation is best-effort; skipped: %s", _e)

        # R7 — the grounded-literal contract: a value entity resolution BOUND (verified
        # present in the data) must reach the SQL verbatim; a re-spelled drift of the
        # SAME entity is repaired deterministically, dry-run-vetted. Self-gating —
        # `_resolution` exists only when ask.resolve_first ran. Fail-open.
        if final_sql and _resolution is not None and _resolution.entity_bindings:
            try:
                from pramanyx.sql.grounded_literals import enforce_grounded_literals
                final_sql, _gl_repairs = enforce_grounded_literals(
                    final_sql, _resolution.entity_bindings,
                    getattr(db, "dialect", "duckdb"), db.dry_run,
                )
                if _gl_repairs:
                    from pramanyx.stats import stats as _gl_stats
                    _gl_stats.inc("grounded_literal_repairs")
                    logger.info("grounded-literal contract repaired %d literal(s): %s",
                                len(_gl_repairs), _gl_repairs)
            except Exception as _gl_exc:
                logger.debug("grounded-literal enforcement skipped: %s", _gl_exc)

        # The evaluator stops before execution. Only it needs a separate
        # filter check here. Live answers use the executor's post-policy check.
        if refused := outside_canvas(final_sql) or held_answer():
            return refused
        if reader.policy:
            _checked.append("unchecked:preflight")
            if frame_only:
                _checked.append("unchecked:filter-domain")
        if frame_only and final_sql and not reader.policy:
            try:
                from pramanyx.sql.join_guard import filter_domain_check
                _frun = filter_domain_check(db, final_sql)
                _checked.append(_frun.door)
            except Exception as _e:
                logger.debug("chat filter value-domain guard is best-effort; skipped: %s", _e)

        _checkpoint()   # before the user-facing execute — the query is not free either
        if frame_only:
            # AO-1c — the agent evaluation stops HERE: the statement is what the production
            # path would run (its prompt carried the agent's brief, documents, packs, schema
            # scope, metrics and corrections; the lint, preflight and grounded-literal guards
            # have already rewritten it), and the caller executes it against the golden's
            # reference on its own door. Nothing below this line runs: no execute, no
            # narrative, no `save_chat_turn` — an evaluation must not become a chat turn.
            return _AnswerCoreResult(
                outcome="framed", sql=final_sql, headline="",
                guard_receipts=list(receipts), doors=list(_checked),
                chart_type=getattr(answer, "chart_type", "auto") or "auto",
                intent=getattr(answer, "intent", "") or "",
                approach=list(getattr(answer, "approach", []) or []),
            )
        # A declared business rule the question names ("completed orders" — orders.status in ('Complete')) is kept
        # to: a statement that reads it off another table is repaired once, and when the repair still misreads it the
        # answer says so — the deep analyst refused such a statement; this path had the rule as prompt text alone
        # (the grounding audit, 2026-11-26).
        if _rule_frame and not _platform_ran:
            try:
                from pramanyx.ontology.rule_check import rule_misread
                _why_rule = rule_misread(_rule_frame, final_sql, db.dialect)
                if _why_rule and _deadline.skip("a repair to apply a declared rule"):
                    _unchecked_caveats.append(f"declared-rule guard: {_why_rule}")
                elif _why_rule:
                    _checked.append("declared-rule")
                    _rule_fix = SqlWriter(db, schema_str=_repair_schema).fix(final_sql, _why_rule, hint=_why_rule, max_retries=1)
                    if _rule_fix.ok and not rule_misread(_rule_frame, _rule_fix.sql, db.dialect):
                        _receipt({"guard": "declared_rule", "action": "rewrote_sql", "before": final_sql,
                                  "after": _rule_fix.sql, "detail": _why_rule[:400]})
                        final_sql = _rule_fix.sql
                        _checked.append("repaired:declared-rule")
                    else:
                        _receipt({"guard": "declared_rule", "action": "flagged", "before": final_sql,
                                  "detail": _why_rule[:400]})
                        _unchecked_caveats.append(f"declared-rule guard: {_why_rule}")
            except Exception as exc:
                from pramanyx.kernel.errors import tolerate
                tolerate(exc, "the declared-rule check is fail-open; the statement executes as written",
                         counter="chat.declared_rule", conn_id=connection_id)
        # A metric's "never this" examples (`wrong_usage_examples`) are a check, not only prompt text: a statement that
        # computes a named metric through a form its owners warned against is repaired once, and said when it still
        # does (the grounding audit, 2026-11-26: it was labelled "drift" on the receipt and published).
        # Said as WHICH warning, in the owners' own words — never "a form its owners warned against" alone (audit
        # 2026-12-08: that sentence stood on the approved form itself). Judged among every metric the question names,
        # so the one its words name most specifically is the one judged (`enforcement.targeted_names`), and a statement
        # a person's correction rewrote is never repaired away from that correction: it is the reading they asked for,
        # said by its own chip, and only a warning it really reads is said beside it.
        if not _platform_ran:
            try:
                from pramanyx.semantic.enforcement import warned_form_said, warned_forms
                from pramanyx.semantic.metrics import metrics_named_in
                _named_m = metrics_named_in(_persist_q or question, connection_id, canvas_scope_eff_schema)
                _warned = [m for m in _named_m if getattr(m, "wrong_usage_examples", None)]

                def _warned_forms(statement: str) -> list:
                    return warned_forms(_persist_q or question, statement, _named_m)

                def _form_said(verdicts: list) -> str:
                    return warned_form_said(verdicts, _named_m)
                _bad = _warned_forms(final_sql) if _warned else []
                if _bad and (_corrected or _deadline.skip("a repair of a metric written in a form its owners warned against")):
                    _receipt({"guard": "warned_form", "action": "flagged", "before": final_sql,
                              "detail": (_form_said(_bad) + (" (the statement follows a person's correction, so it is "
                                                             "not repaired away from it)" if _corrected else ""))[:1200]})
                    _unchecked_caveats.append(_form_said(_bad))
                elif _bad:
                    _checked.append("warned-form")
                    _why_form = "; ".join(
                        f"{v['metric']} {v['detail']} — its owners wrote never: {v['warning']}"
                        f". Its formula: {v['formula'][:300]}" for v in _bad)
                    _form_fix = SqlWriter(db, schema_str=_repair_schema).fix(final_sql, _why_form, hint=_why_form, max_retries=1)
                    if _form_fix.ok and not _warned_forms(_form_fix.sql):
                        _receipt({"guard": "warned_form", "action": "rewrote_sql", "before": final_sql,
                                  "after": _form_fix.sql, "detail": _why_form[:1200]})
                        final_sql = _form_fix.sql
                        _checked.append("repaired:warned-form")
                    else:
                        _receipt({"guard": "warned_form", "action": "flagged", "before": final_sql, "detail": _why_form[:1200]})
                        _unchecked_caveats.append(_form_said(_warned_forms(final_sql) or _bad))
            except Exception as exc:
                from pramanyx.kernel.errors import tolerate
                tolerate(exc, "the warned-form check is fail-open; the statement executes as written",
                         counter="chat.warned_form", conn_id=connection_id)
        # an ontology action called by name (`ACTION:<id>()`) runs as its verified template
        from pramanyx.ontology.actions import expand_for as _expand_actions
        final_sql, _action_notes = _expand_actions(final_sql, connection_id)
        # Apply the person's declared filters once to the final candidate.
        # Neither a later rule repair nor action expansion can drop them.
        try:
            from pramanyx.semantic.enforcement import rules_for_statement
            from pramanyx.sql.metric_filter_guard import enforce_metric_filters
            _rules = rules_for_statement(connection_id, _persist_q or question, dialect=db.dialect,
                                         schema_name=canvas_scope_eff_schema)
            if _rules:
                _checked.append("declared-filter")
                _rw, _applied = enforce_metric_filters(final_sql, _rules, dialect=db.dialect)
                if _applied:
                    _what = "; ".join(dict.fromkeys(
                        f"{a['metric']} is read over {a['said']}" if a.get("said")
                        else f"{a['metric']} is declared over {a['filter']} on {a['table']}" for a in _applied))
                    if db.dry_run(_rw)[0]:
                        _receipt({"guard": "declared_filter", "action": "rewrote_sql", "before": final_sql, "after": _rw,
                                  "detail": f"{_what} — every figure this statement computes there is over those rows"})
                        final_sql = _rw
                        _checked.append("repaired:declared-filter")
                    else:
                        _receipt({"guard": "declared_filter", "action": "flagged", "before": final_sql,
                                  "detail": f"{_what} — the filter could not be added, so it executes as written"})
                        _unchecked_caveats.append(f"declared-filter guard: {_what}, and this statement does not apply "
                                                  "it — its figure is not the declared one")
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "the declared-filter guard is fail-open; the statement executes as written",
                     counter="chat.declared_filter_guard", conn_id=connection_id)
        from pramanyx.semantic.metric_snapshot import pin
        from pramanyx.kernel.registries.execution_hooks import collect_guard_receipts
        if refused := outside_canvas(final_sql) or held_answer():
            return refused
        if _checked_statement != final_sql and fixed_text_answer(question, final_sql, db.dialect):
            return withhold_statement()
        emit("sql", {"sql": final_sql})
        with pin(getattr(_governed, "semantic_plan", None) if _platform_ran else None) as _snapshot:
            with collect_guard_receipts() as _executed_guards:
                result = _execute_chat_sql(db, final_sql)
        _pinned_read = result
        if refused := held_answer(result):
            return refused
        if "repaired:deterministic" in result.doors and (_platform_ran or _corrected or (_typed and _typed.compiled)):
            emit("error", _error_event(message=result.error, reason="query_failed"))
            return _AnswerCoreResult(outcome="query_failed", error=result.error, guard_receipts=receipts,
                                     doors=result.doors)
        if refused := outside_canvas(result.sql):
            return refused
        if result.sql and result.sql != final_sql:
            final_sql = result.sql
            emit("sql", {"sql": final_sql})
        # Only fetch detailed suggestions when the shared check actually
        # objected. Never turn an internal sample into a scoped reader's hint.
        if not _quick_narrowed(result) and any(c.startswith("filter guard:") for c in result.caveats):
            from pramanyx.sql.join_guard import filter_domain_check
            _frun = filter_domain_check(db, final_sql)
            _filter_fix_hint = " | ".join(w.to_prompt_text() for w in _frun.findings if not w.novel)

        from pramanyx.agent.investigate import _zero_row_suspicious
        _chat_zero_diag = None
        if not result.error and result.row_count == 0:
            _chat_zero_diag = _zero_row_suspicious(final_sql)
            _checked.append("zero-row")
        # THE RESULT, AGAINST WHAT WAS ASKED — the gate between the rows and the headline. Every check above reads
        # the SQL; this one reads what came back. A total asked "by status" that returns many rows per status is
        # not that total, whatever query made it. It asks for a repair like any other check, is asked again of the
        # repair's result, and when no query answers as asked the answer SAYS SO at its head (`_not_as_asked`,
        # below) — it is not left to the reader to notice 500 rows under a headline about three statuses.
        from pramanyx.sql.grain_intent import result_finer_than_asked as _finer_than_asked
        _shape = None if result.error else _finer_than_asked(question, result.columns or [], result.rows or [])
        _shape_fix_hint = _shape.diagnosis if _shape else ""
        if not _shape_fix_hint and not result.error:
            # a share of the whole taken over only the row a rank kept reads 100% (theLook, 2026-11-30)
            from pramanyx.sql.grain_intent import share_after_filter as _share_after_filter
            _shape_fix_hint = _share_after_filter(final_sql or "", result.columns or [], result.rows or []) or ""
        if not result.error:
            _checked.append("result-shape")

        # The semantic check — does this statement, with these rows, answer the question as this organisation defines
        # it? — runs on the result BEFORE the answer is written, and what it finds is repaired like every other check's
        # finding (the user, 2026-11-30: "if the 'intelligent' itself is not sure, then what is the whole point?"). It
        # ran beside the narrator and its doubt was shown to the reader as "This may not be right: …". Grounded on what
        # the organisation declared (the approved metric, its definitions): a choice those make is no problem.
        _inspect_fix_hint = ""
        _inspect_issues: list[str] = []
        _other_fired = bool(result.error or _chat_zero_diag or _shape_fix_hint or _semantic_fix_hint or _fanout_fix_hint
                            or _scope_fix_hint or _filter_fix_hint or _grain_fix_hint or _idmath_fix_hint
                            or _ratio_fix_hint or _chasm_fix_hint)
        # Not on a statement the platform compiled for every word of the question: it is the organisation's own
        # definitions, and a model second-guessing them is the doubt the user refused ("This may not be right").
        # …nor on one a person's correction changed: the check reads the approved definition, would find the
        # correction's change "wrong", and its repair would undo what the person asked for.
        if (final_sql and not _other_fired and result.rows and not _platform_ran and not _corrected
                and not _quick_narrowed(result)
                and not _deadline.skip("the semantic check of the statement against the question")):
            try:
                from pramanyx.sql.inspect import inspect as _inspect_sql
                # the schema the writer was given (the question's slice), not the whole warehouse (2026-11-30, lean prompts)
                # a unit premise the data disproved is settled, and the check is told so: asked without it, it read the
                # question's "divide by 100", found no division, and its repair put the division back (2026-12-08)
                _unit_settled = _rcpt.get("unit_premise") == "removed"
                _ir = _inspect_sql(question, final_sql, result.columns, result.rows, schema=_repair_schema,
                                   dialect=db.dialect, declared=(_declared_for_check(question, connection_id, _governed,
                                                                 canvas_scope_eff_schema)
                                             + ("\n\nUNIT CHECK — SETTLED BY THE DATA, not open to doubt: "
                                                + " ".join(_unit_said) + " A statement that does not divide is right."
                                                if _unit_settled else "")))
                _checked.append("inspect")
                _found = [i for i in (_ir.issues or [])
                          if not (_unit_settled and re.search(r"\bcents?\b|\bdivi[ds]\w*|/\s*100\b|\bby 100\b|minor unit",
                                                              str(i), re.I))]
                if not _ir.valid and _found:
                    _inspect_issues = list(_found)
                    _inspect_fix_hint = "; ".join(_ir.issues) + (f" — to fix: {_ir.suggested_fix}" if _ir.suggested_fix
                                                                 else "")
            except Exception as exc:
                from pramanyx.kernel.errors import tolerate
                tolerate(exc, "the semantic check is best-effort; the answer stands on the guards", counter="chat.inspect")

        # Also trigger a rewrite when semantic column warnings exist, even if
        # the SQL executed successfully (wrong columns produce wrong results silently).
        _inspect_settled = False
        # The platform's own statement — the organisation's definitions, compiled — is never handed to a model to rewrite
        # on a heuristic's word: the word checks are for statements a model wrote. LuxExperience, 2026-11-30: the
        # column check fired on the approved "Gross Profit per Order" statement, and its repair returned one row per order
        # in its place. An execution error still repairs.
        if (_platform_ran or (_typed is not None and _typed.compiled) or _corrected or _quick_narrowed(result)) and not result.error:
            _held = [n for n, h in (("columns", _semantic_fix_hint), ("fan-out", _fanout_fix_hint), ("scope", _scope_fix_hint),
                                    ("filters", _filter_fix_hint), ("grain", _grain_fix_hint), ("id arithmetic", _idmath_fix_hint),
                                    ("ratio", _ratio_fix_hint), ("chasm", _chasm_fix_hint), ("result shape", _shape_fix_hint),
                                    ("no rows", _chat_zero_diag)) if h]
            if _held:
                reason = ("Access policy narrowed this read" if _quick_narrowed(result) else
                          "The statement follows a correction" if _corrected else
                          "The platform compiled this statement")
                _receipt({"guard": "object_policy" if _quick_narrowed(result) else "structured_reading",
                          "action": "kept", "detail": reason + ", so it was not rewritten for " + ", ".join(_held)})
            _semantic_fix_hint = _fanout_fix_hint = _scope_fix_hint = _filter_fix_hint = _grain_fix_hint = ""
            _idmath_fix_hint = _ratio_fix_hint = _chasm_fix_hint = _shape_fix_hint = ""
            _chat_zero_diag = None
        _repair_cut = False
        if result.error or _chat_zero_diag or _shape_fix_hint or _semantic_fix_hint or _fanout_fix_hint or _scope_fix_hint or _filter_fix_hint or _grain_fix_hint or _idmath_fix_hint or _ratio_fix_hint or _chasm_fix_hint or _inspect_fix_hint:
            _writer2 = SqlWriter(db, schema_str=_repair_schema)
            _fix_error = (
                result.error or
                (_scope_fix_hint if _scope_fix_hint else None) or
                (_filter_fix_hint if _filter_fix_hint else None) or
                (_grain_fix_hint if _grain_fix_hint else None) or
                (_shape_fix_hint if _shape_fix_hint else None) or
                (_idmath_fix_hint if _idmath_fix_hint else None) or
                (_ratio_fix_hint if _ratio_fix_hint else None) or
                (_semantic_fix_hint if _semantic_fix_hint else None) or
                (_fanout_fix_hint if _fanout_fix_hint else None) or
                (_chasm_fix_hint if _chasm_fix_hint else None) or
                (f"The query does not answer the question as asked: {_inspect_fix_hint}" if _inspect_fix_hint else None) or
                # the default is said only when it is true: a repair the chasm check alone asked for was told "0 rows" of a
                # query that returned 26 (2026-12-01, four of thirteen check-triggered repairs measured)
                ("Query returned 0 rows — the SQL logic is likely wrong." if _chat_zero_diag or not (result.rows or [])
                 else "A check objected to the query; see the hints.")
            )
            _combined_hint = " | ".join(filter(None, [_chat_zero_diag or "", _scope_fix_hint, _filter_fix_hint, _grain_fix_hint, _shape_fix_hint, _idmath_fix_hint, _ratio_fix_hint, _semantic_fix_hint, _fanout_fix_hint, _chasm_fix_hint, _inspect_fix_hint]))
            # THE ONE PLACE USAGE IS REFERRED TO. The first attempt was inconclusive — it failed, returned nothing, or
            # was not what was asked — so the repair is told how people query this data themselves, mined from the
            # warehouse's own history: a pointer, said as unconfirmed, never ground. An answer that came out
            # conclusive never reads it.
            if result.error or _chat_zero_diag or _shape_fix_hint:
                try:
                    from pramanyx.record.writers import usage_for
                    _usage = usage_for(connection_id, question=question, sql=final_sql)
                    if _usage:
                        _combined_hint += (" | FROM THIS WAREHOUSE'S OWN QUERY HISTORY (what people ran; mined, "
                                           "confirmed by no one — use only if it fits): "
                                           + "; ".join(c.statement.text for c in _usage))
                        _receipt({"guard": "usage_history", "action": "referred",
                                  "detail": (f"the first attempt was inconclusive, so {len(_usage)} thing"
                                             f"{'s' if len(_usage) != 1 else ''} people do in this warehouse's own "
                                             "query history were given to the repair: "
                                             + "; ".join(c.statement.text for c in _usage))[:1500]})
                except Exception as exc:
                    from pramanyx.kernel.errors import tolerate
                    tolerate(exc, "usage claims for an inconclusive answer are best-effort; the repair runs without them",
                             counter="chat.usage_history")
            _objected = [_n for _n, _h in (("the query failed", result.error), ("no rows", _chat_zero_diag),
                                           ("scope", _scope_fix_hint), ("filter", _filter_fix_hint),
                                           ("grain", _grain_fix_hint), ("result shape", _shape_fix_hint),
                                           ("id arithmetic", _idmath_fix_hint), ("ratio", _ratio_fix_hint),
                                           ("columns", _semantic_fix_hint), ("fan-out", _fanout_fix_hint),
                                           ("chasm", _chasm_fix_hint), ("semantic check", _inspect_fix_hint)) if _h]
            _repair_cut = _deadline.skip("a repair of the statement after it ran (" + ", ".join(_objected) + " objected)")
            if _repair_cut:
                # out of time: the statement that ran stands, and what objected to it is said on the answer
                _receipt({"guard": "time_limit", "action": "kept_original",
                          "detail": "the time for this answer was spent, so the statement that ran was not repaired; "
                                    + "what objected to it: " + ", ".join(_objected)})
                # each in words that stand alone: the chip shows a caveat's first clause, and "not repaired in time"
                # alone did not say what was not (2026-12-10)
                _unchecked_caveats.extend(
                    [f"The {_n if _n.endswith('check') else _n + ' check'}'s objection was not repaired in time"
                     for _n in _objected if _n not in ("the query failed", "no rows")])
        if (result.error or _chat_zero_diag or _shape_fix_hint or _semantic_fix_hint or _fanout_fix_hint or _scope_fix_hint
                or _filter_fix_hint or _grain_fix_hint or _idmath_fix_hint or _ratio_fix_hint or _chasm_fix_hint
                or _inspect_fix_hint) and not _repair_cut:
            try:
                fix = _writer2.fix(final_sql, _fix_error, hint=_combined_hint, max_retries=2)
                retry_sql = None
                if fix.ok:
                    # a repair keeps the declared filters too: the statement it rewrote had them put on before it ran,
                    # and a repair took the approved AOV's filter off it (theLook, 2026-11-30)
                    if refused := outside_canvas(fix.sql) or held_answer():
                        return refused
                    proposal = fix.sql
                    retry_sql = _with_declared_filters(proposal, connection_id, _persist_q or question, db,
                                                       canvas_scope_eff_schema, require_match=True)
                    if retry_sql is None:
                        _receipt({"guard": "repair_recheck", "action": "kept_original",
                                  "detail": "The repair could not apply the approved metric filter.",
                                  "before": final_sql[:2000], "after": proposal[:2000]})
                if retry_sql is not None and fixed_text_answer(question, retry_sql, db.dialect):
                    _receipt({"guard": "repair_recheck", "action": "kept_original",
                              "detail": "The proposed repair returns a message without measuring any data."})
                    retry_sql = None
                if retry_sql is not None:
                    fix.sql = retry_sql
                    if refused := outside_canvas(fix.sql) or held_answer():
                        return refused
                    with collect_guard_receipts() as _retry_guards:
                        retry = _execute_chat_sql(db, fix.sql)
                    if refused := held_answer(retry):
                        return refused
                    if retry.sql:
                        fix.sql = retry.sql
                    if refused := outside_canvas(fix.sql):
                        return refused
                    # PENDING item 18 — a repair asked for by a check is adopted only once that
                    # check no longer fires on it; running cleanly was all this used to ask.
                    _triggered = {_n for _n, _h in (("fanout", _fanout_fix_hint),
                                                    ("idmath", _idmath_fix_hint),
                                                    ("ratio", _ratio_fix_hint),
                                                    ("grain", _grain_fix_hint),
                                                    ("chasm", _chasm_fix_hint)) if _h}
                    from pramanyx.db.schema_render import parse_schema_tables as _pst_recheck
                    # And every SQL-only check is asked of the repair, not only the ones that asked for it: a
                    # repair made for one reason can break something else. On Lux (2026-11-14) "total GMV by order
                    # status" was first written right (3 rows); a repair asked for by another check regrouped it
                    # by order_id and status (146,621 rows) and was adopted, because grain had not fired on the
                    # original and so was not asked of the repair. A check the original passed and the repair
                    # trips is the repair's doing; the original stands.
                    _firing = _checks_still_firing(
                        fix.sql, set(_REPAIR_CHECKS), question=question, dialect=db.dialect,
                        full_cols=_pst_recheck(_full_schema),
                        schema_cols=_pst_recheck(schema))
                    _still = [_n for _n in _firing if _n in _triggered]
                    _broke = [_n for _n in _firing if _n not in _triggered]
                    # The repair's RESULT is asked what the original's was: broken down further than the question
                    # asked, it is not adopted — whether the original was too (still) or was not (the repair's doing).
                    if not retry.error and _finer_than_asked(question, retry.columns or [], retry.rows or []):
                        (_still if _shape else _broke).append("result shape")
                    # The filter guard is asked again of EVERY model repair, although it probes the warehouse
                    # (one DISTINCT per filtered column, on this path only): the model writes a new statement,
                    # and the one it wrote on theLook put back the literal the pre-flight had fixed.
                    if "repaired:deterministic" in retry.doors:
                        # The submitted repair introduced a bad literal. The
                        # executor's own replacement cannot certify that proposal.
                        _still.append("filter")
                    elif not retry.error and not _quick_narrowed(retry) and (
                        _frun is not None or "unchecked:filter-domain" in retry.doors
                        or any(c.startswith("filter guard:") for c in retry.caveats)
                    ):
                        from pramanyx.sql.guard_run import GuardRun
                        from pramanyx.sql.join_guard import filter_domain_check as _fdc_re, filter_repair_holds
                        _frun_fix = _fdc_re(db, fix.sql)
                        if not filter_repair_holds(_frun or GuardRun("filter-domain"), _frun_fix):
                            _still = [*_still, "filter"]
                    if _still or _broke:
                        _receipt({
                            "guard": "repair_recheck", "action": "kept_original",
                            "detail": ("; ".join(filter(None, [
                                f"the repair still trips {', '.join(_still)}" if _still else "",
                                f"the repair trips {', '.join(_broke)}, which the original did not" if _broke else "",
                            ])) + ", so it was not adopted and the original query stands"),
                            "before": final_sql[:2000], "after": fix.sql[:2000]})
                    elif _inspect_fix_hint and not _other_fired and (retry.error or not (retry.rows or [])
                                                                     or not _inspect_settles(question, fix.sql, retry,
                                                                                             _repair_schema, _governed,
                                                                                             connection_id,
                                                                                             canvas_scope_eff_schema,
                                                                                             db.dialect)):
                        # the check's finding was not settled by the repair: the original stands, said below as a fact
                        _receipt({"guard": "repair_recheck", "action": "kept_original",
                                  "detail": "the semantic check still found the repair wrong, so the original stands",
                                  "before": final_sql[:2000], "after": fix.sql[:2000]})
                    elif not retry.error and (retry.row_count > 0 or not _chat_zero_diag or _shape_fix_hint or _semantic_fix_hint or _fanout_fix_hint or _scope_fix_hint or _filter_fix_hint or _grain_fix_hint or _idmath_fix_hint or _ratio_fix_hint or _inspect_fix_hint):
                        # The adopted repair is said too (PENDING item 23): the query shown changed with no
                        # word of why, and the pair — a query that failed or tripped a check, and the one that
                        # ran clean — was kept nowhere.
                        _fired = [_n for _n, _h in (("scope", _scope_fix_hint), ("filter", _filter_fix_hint),
                                                    ("grain", _grain_fix_hint), ("result shape", _shape_fix_hint),
                                                    ("id arithmetic", _idmath_fix_hint),
                                                    ("ratio", _ratio_fix_hint), ("columns", _semantic_fix_hint),
                                                    ("fan-out", _fanout_fix_hint), ("chasm", _chasm_fix_hint),
                                                    ("semantic check", _inspect_fix_hint)) if _h]
                        _receipt({
                            "guard": "sql_repair", "action": "repaired_sql",
                            "detail": (f"the query failed: {str(result.error)[:300]}" if result.error
                                       else f"checks fired on it: {', '.join(_fired)}" if _fired
                                       else "the query returned no rows"),
                            "before": final_sql[:2000], "after": fix.sql[:2000]})
                        final_sql = fix.sql
                        result = retry
                        # A replaced draft's interventions remain in the attempt
                        # history. They cannot validate the replacement.
                        _checked = [step for step in _checked if not step.startswith("repaired:")]
                        _rcpt["defan"] = _rcpt["lint"] = False
                        if proposal != retry_sql:
                            _checked.append("repaired:declared-filter")
                            _receipt({"guard": "declared_filter", "action": "rewrote_sql",
                                      "detail": "The approved metric filter was restored on the repair.",
                                      "before": proposal[:2000], "after": retry_sql[:2000]})
                        _checked.append("repaired")
                        _inspect_settled = bool(_inspect_fix_hint)
                        _executed_guards = _retry_guards
                        emit("sql", {"sql": final_sql})
            except Exception as exc:
                from pramanyx.kernel.errors import tolerate
                tolerate(exc, "post-execution SQL repair is best-effort; serving the original result/error",
                         counter="chat.sql_repair")

        # GM-3 — the path is a receipt: the connection's door stamped its own steps on the result; the
        # quick path's guards, and an adopted repair, follow them.
        from pramanyx.db.doors import add as _add_doors
        if _governed is not None and _governed.quality:
            _unchecked_caveats.extend(f"{_governed.label}: {q}" for q in _governed.quality)
        # The unit premise again, on the statement that ANSWERS: a repair after the first run writes fresh SQL and can
        # bring the division back (the proof run, 2026-12-08: the guard removed it, the figure read 1.3M, and a repair
        # then re-ran it divided — 13.4K). Tested once more here; a division the data disproves is removed and the
        # statement run again, so the rows shown are never the divided ones.
        if not result.error and not _quick_narrowed(result):
            try:
                from pramanyx.sql.unit_scale import guard as _unit_guard
                from pramanyx.tools.profile_cache import column_profile as _column_profile
                _unit_again = _unit_guard(final_sql, _persist_q or question, None if reader.policy else db,
                                          connection_id, dialect=db.dialect,
                                          profile_of=None if reader.policy else _column_profile)
                if _unit_again is not None and _unit_again.action == "removed":
                    if refused := outside_canvas(_unit_again.sql) or held_answer():
                        return refused
                    with collect_guard_receipts() as _unit_guards:
                        _undivided = _execute_chat_sql(db, _unit_again.sql, label="chat-unit")
                    if refused := held_answer(_undivided):
                        return refused
                    if not _undivided.error:
                        if refused := outside_canvas(_undivided.sql):
                            return refused
                        final_sql, result = _undivided.sql, _undivided
                        _executed_guards = _unit_guards
                        emit("sql", {"sql": final_sql})
                        _receipt(_unit_again.receipt())
                        _rcpt["unit_premise"] = "removed"
                        _unit_said.append(_unit_again.said)
                        _unchecked_caveats.append(_unit_again.said)
                elif _unit_again is not None and _unit_again.action and not _unit_said:
                    _receipt(_unit_again.receipt())
                    _rcpt["unit_premise"] = _unit_again.action
                    _unit_said.append(_unit_again.said)
                    _unchecked_caveats.append(_unit_again.said)
            except Exception as exc:
                from pramanyx.kernel.errors import tolerate
                tolerate(exc, "the unit-premise re-check is fail-open; the result stands as it came back",
                         counter="chat.unit_premise", conn_id=connection_id)
        if refused := held_answer(result):
            return refused
        _add_doors(result, [_c if ":" in _c else "repaired:model" if _c == "repaired" else f"guarded:{_c}"
                            for _c in _checked])
        for intervention in _executed_guards:
            _receipt(intervention)
        # Text the model wrote into its own statement ('… are provisional.' AS note) is not data (`sql/authored_text`,
        # 2026-12-08): out of the rows before the headline, the narrator or a reader meets them, and said.
        if not result.error and not _platform_ran:
            try:
                from pramanyx.sql import authored_text as _authored
                _wrote = _authored.authored_columns(final_sql, db.dialect)
                _kept_cols, _kept_rows = _authored.without(list(result.columns or []), list(result.rows or []), _wrote)
                if _wrote and len(_kept_cols) < len(result.columns or []):
                    result.columns, result.rows = _kept_cols, _kept_rows
                    _receipt({"guard": "authored_text", "action": "removed_column", "detail": _authored.said(_wrote)})
                    _unchecked_caveats.append(_authored.said(_wrote))
            except Exception as exc:
                from pramanyx.kernel.errors import tolerate
                tolerate(exc, "the authored-text check is fail-open; the rows stand as they came back",
                         counter="chat.authored_text", conn_id=connection_id)
        # An answer with nothing in it says why (`answer/empty_period`, 2026-12-08): "revenue yesterday" read NULL at
        # every door when the source's latest day was the day before; an approved metric whose filter matches nothing
        # read NULL under "measured". The sentence is the answer; the empty cell is not shown as one.
        _empty_said = None
        if not result.error:
            try:
                from pramanyx.answer import empty_period as _empty
                if _quick_narrowed(result):
                    if _empty.nothing_came_back(result.columns, result.rows):
                        _empty_said = _empty.Said(sentence="No matching figure is visible under your current access.",
                                                  kind="no_figure")
                else:
                    _empty_said = _empty.explain(
                        db, final_sql, list(result.columns or []), list(result.rows or []), dialect=db.dialect,
                        label=(_governed.label if _governed is not None else ""),
                        filters=(list(_governed.filters) if _governed is not None else None),
                        figure=lambda col, v: f"{_humanize_col(col)} {_fmt_value(col, v)}")
                if _empty_said is not None:
                    result.rows, result.row_count = [], 0
                    _receipt(_empty_said.receipt())
            except Exception as exc:
                from pramanyx.kernel.errors import tolerate
                tolerate(exc, "the empty-result sentence is best-effort; the result is shown as it came back",
                         counter="chat.empty_period", conn_id=connection_id)
        # A finding the repair could not settle is said as what the answer counts — a fact beside the figures, never a
        # doubt ("This may not be right") over them.
        if _inspect_issues and not _inspect_settled:
            _unchecked_caveats.extend(_inspect_issues)
        _time_said = _deadline.current().said() if _deadline.current() is not None else ""
        if _time_said:
            _unchecked_caveats.append(_time_said)
            # the reader sees it with the answer (the envelope's caveats are the receipts' own), not only the receipt
            _receipt({"guard": "time_limit", "action": "answered_at_the_limit", "detail": _time_said,
                      "caveat": _time_said})
        # Object and masking explanations already have dedicated frames.
        from pramanyx.agent.converse_tools import masking_receipt as _masking_receipt, policy_receipt as _policy_receipt
        _policies = [p for p in (_policy_receipt(result), _masking_receipt(result)) if p]
        _policy_notes = {c for p in _policies for c in p.get("caveats", [])}
        _unchecked_caveats.extend(c for c in result.caveats or [] if c not in _policy_notes)
        if _unchecked_caveats:
            result.caveats = list(dict.fromkeys([*(result.caveats or []), *_unchecked_caveats]))
            # said WITH the answer: the envelope a reader is shown collects caveats from receipts, so a caveat kept only on
            # the result reached the stored receipt and never the screen (2026-12-01: an objection the repair left
            # standing, a declared filter the statement does not apply, a warned form — none was shown)
            _receipt({"guard": "answer_caveats", "action": "caveated",
                      "detail": "; ".join(dict.fromkeys(_unchecked_caveats))[:1500],
                      "caveats": list(dict.fromkeys(_unchecked_caveats))})
        # The correction, said beside the figure — on the statement that finally ran (a repair may have rewritten it).
        _corr_out: list[dict] = []
        _corr_said: list[str] = []
        if _corr:
            _cstate = _correction_state(final_sql)
            _clabel = _governed.label if _governed is not None else ""
            for _c in _corr:
                _cwho = str(_c.get("judged_by") or "").removeprefix("user:") or "a person"
                _cwhen = str(_c.get("created_at") or "")[:10]
                _cnote = " ".join(str(_c.get("note") or "").split())[:300] or "a corrected query"
                _corr_out.append({"id": _c.get("id"), "note": (_c.get("note") or "").strip(), "by": _cwho,
                                  "at": _cwhen, "state": _cstate})
                _csaid = (
                    (f"A correction was applied: “{_cnote}” (recorded by {_cwho} on {_cwhen}). This figure follows it"
                     + (f", so it is not {_clabel}'s approved definition as it stands — to make it the definition, "
                        f"change the metric" if _clabel else "")
                     + ". Whoever recorded it can withdraw it under Memory › Yours.")
                    if _cstate == "applied" else
                    (f"A correction matches this question — “{_cnote}” (recorded by {_cwho} on {_cwhen}) — and was "
                     "NOT applied: the statement is unchanged.")
                    if _cstate == "not_applied" else
                    (f"Written with a correction in view: “{_cnote}” (recorded by {_cwho} on {_cwhen}); withdraw it "
                     "under Memory › Yours."))
                result.caveats = list(dict.fromkeys([*(getattr(result, "caveats", None) or []), _csaid]))
                _corr_said.append(_csaid)
            # the reader sees it with the answer (the envelope's caveats are the receipts' own), not only the receipt
            _receipt({"guard": "correction", "action": _cstate, "caveats": list(_corr_said),
                      "detail": "; ".join(f"verdict {c['id']}: {c['note'][:200]}" for c in _corr_out)[:600],
                      **({"before": _statement[:2000], "after": final_sql[:2000]} if _cstate == "applied" else {})})
            _rcpt["correction"] = _cstate
        # Arc ED, ED-1 — what the reader's access policy did to the read that answers (narrowed it, or refused it) is
        # said on the reader's answer, not only to the model in `caveats`: the conversation's `run_sql` receipt.
        for _policy in _policies:
            _receipt(_policy)

        if result.error:
            from pramanyx.agent.escalate import assess_escalation
            _esc = assess_escalation(question, columns=result.columns, rows=result.rows, error=result.error)
            _esc_event = _esc.to_event() if _esc.should_offer else None
            _note_unanswered(connection_id, canvas_scope_eff_schema, final_sql, _esc.signal, result.error)
            if _esc_event is not None:
                emit("escalate", _esc_event)
            emit("error", _error_event(message=result.error, reason="query_failed"))
            return _AnswerCoreResult(
                outcome="query_failed", error=result.error, sql=final_sql,
                columns=list(result.columns or []), rows=list(result.rows or []),
                row_count=result.row_count, guard_receipts=receipts,
                receipt=dict(_rcpt), caveats=list(result.caveats or []), doors=list(result.doors or []),
                escalate=_esc_event, intent=answer.intent,
                approach=list(answer.approach or []),
                trusted=list(_trusted_used or []))

        # The verdict on the result that answers, after any repair: asked once more, of the rows about to be shown.
        _not_as_asked = _finer_than_asked(question, result.columns or [], result.rows or [])
        if _not_as_asked is not None:
            _receipt({
                "guard": "result_shape", "action": "said_not_as_asked",
                "detail": (_not_as_asked.said + (" A repair was tried and did not answer as asked either."
                                                 if _shape else "")),
                "before": final_sql[:2000]})

        # Ground the headline in the ACTUAL rows — the coder's headline is a pre-execution
        # prediction and can contradict the data it ran on.
        _partial = partial_period(result.caveats)
        _grounded_headline = _ground_headline(answer.headline, result.columns, result.rows, final_sql)
        if _partial:
            _grounded_headline = period_headline(_grounded_headline, _partial, result.columns, result.rows)
        if _not_as_asked is not None:
            # A headline is a finding, and there is none: the rows are not what was asked for. The answer says that
            # where the finding would be, and why beside it (the `inspect_warning` below).
            _grounded_headline = NOT_AS_ASKED_HEADLINE
        if _empty_said is not None:
            _grounded_headline = _empty_said.sentence      # the sentence is the answer; no figure is claimed
        _rcpt["grounded"] = (_grounded_headline or "") != (answer.headline or "") and _empty_said is None
        if _rcpt["grounded"]:
            _receipt({
                "guard": "headline_grounding", "action": "rewrote_headline",
                "detail": ("the model's headline was a pre-execution prediction; it was "
                           "re-grounded in the rows the query actually returned"),
                "before": (answer.headline or "")[:2000],
                "after": (_grounded_headline or "")[:2000]})
        # Narration-inversion caveat: a per-group value stated as UNIVERSAL ("all
        # orders have 3 items") over a varying result. We can't drop a user's answer,
        # so qualify it inline instead of asserting a falsehood. High-precision, so
        # this fires rarely; non-destructive (the claim stays, only gets a caveat).
        from pramanyx.agent.verify import inverted_universal_claim
        if inverted_universal_claim(_grounded_headline, result.rows):
            _grounded_headline = (
                f"{(_grounded_headline or '').rstrip('. ')} — note: this value varies "
                "across the data and is not uniform across every row."
            )
            _rcpt["narration_inversion"] = True
            logger.info("[chat] narration-inversion caveat applied to headline")
            _receipt({
                "guard": "narration_inversion", "action": "caveated_headline",
                "detail": ("a per-group value was stated as universal over a varying "
                           "result; the claim now carries its qualification")})
        # Measure-grain caveat (backstop to the prevention block): if the executed SQL
        # summed a measure at the WRONG grain (per-unit without ×quantity, or per-line
        # ×quantity), flag the number instead of asserting it. Data-detected + cached.
        from pramanyx.semantic.measure_grain import connection_measure_grains, measure_grain_misuse
        from pramanyx.tools.schema import parse_schema_tables as _parse_tc
        _mg, _qc = connection_measure_grains(connection_id, db, _parse_tc(_full_schema))
        if _mg and final_sql and measure_grain_misuse(final_sql, _mg, _qc, dialect=db.dialect):
            _grounded_headline = (
                f"{(_grounded_headline or '').rstrip('. ')} — caution: a measure may be "
                "summed at the wrong grain (per-unit vs per-line); verify the total."
            )
            _rcpt["measure_grain"] = True
            logger.info("[chat] measure-grain caveat applied to headline")
            _receipt({
                "guard": "measure_grain", "action": "caveated_headline",
                "detail": ("a measure may be summed at the wrong grain "
                           "(per-unit vs per-line); the total carries a caution")})
        # id-arithmetic backstop: if the repair couldn't eliminate a measure×key product
        # (or a SUM/AVG over an id), the number is fabricated — caveat it instead of asserting.
        try:
            from pramanyx.sql.fanout import measure_times_key_arithmetic as _idmath
            if final_sql and _idmath(final_sql, dialect=db.dialect):
                _grounded_headline = (
                    f"{(_grounded_headline or '').rstrip('. ')} — caution: this total multiplies a "
                    "measure by an id/key column, so the magnitude is not trustworthy."
                )
                _rcpt["id_arithmetic"] = True
                logger.info("[chat] id-arithmetic caveat applied to headline")
                _receipt({
                    "guard": "id_arithmetic", "action": "caveated_headline",
                    "detail": ("the total multiplies a measure by an id/key column; "
                               "the magnitude is flagged untrustworthy")})
        except Exception as _e:
            logger.debug("chat id-arithmetic backstop is best-effort; skipped: %s", _e)
        # WP-1e — E1 function-semantics checks on the LIVE answer (flag `trust.e1_live`):
        # pure-AST footguns (timestamp bounded by a date-only literal, lexicographic
        # ORDER BY on numeric text, text↔numeric compare) previously ran only on
        # /query/validate — never on an answer a user actually saw. WARN-only: the
        # headline gets the caveat, the SQL is never rewritten (the E1 contract).
        if final_sql:
            try:
                from pramanyx.sql.trust_checks import connection_column_types, run_trust_checks
                # Real column types (cached) so the date-boundary check distinguishes a genuine
                # TIMESTAMP footgun from a DATE column merely named `*_at`/`*_ts` (WP-1f: the DATE
                # false positive the name heuristic would raise otherwise).
                _e1_ct = connection_column_types(connection_id, db)
                # TJ-2 — this is the QUICK body; its fires were labelled `deep` (the
                # census's defect 5) and no phase filter could tell the two apart.
                _e1_hits = run_trust_checks(final_sql, col_types=_e1_ct or None,
                                            dialect=db.dialect, phase="quick", connection_id=connection_id)
                if _e1_hits:
                    _e1_msgs = "; ".join(t.message for t in _e1_hits[:2])
                    _grounded_headline = (
                        f"{(_grounded_headline or '').rstrip('. ')} — caution: {_e1_msgs}"
                    )
                    _rcpt["e1_checks"] = [t.pattern for t in _e1_hits]
                    # Patterns are identifiers for the receipt; the MESSAGES are the
                    # prose the narrator needs (2.2) — "ratio_denominator" told to a
                    # reader explains nothing.
                    _rcpt["e1_messages"] = [t.message for t in _e1_hits[:2]]
                    logger.info("[chat] E1 trust-check caveat applied to headline: %s",
                                [t.pattern for t in _e1_hits])
                    _receipt({
                        "guard": "e1_trust_checks", "action": "caveated_headline",
                        "detail": _e1_msgs[:400]})
            except Exception as _e:
                logger.debug("chat E1 checks are best-effort; skipped: %s", _e)
        # CA-4 form-by-job: the model names the data's JOB ("magnitude", "trend",
        # …); resolve it to the engine hint here so chart_config, persistence and
        # the wire all speak forms. (The concentration→pareto auto-upgrade died
        # with the dual-axis ban — §6: no dual-axis charts, nothing upgrades into
        # one; a concentration question reads on the sorted ranking itself.)
        from pramanyx.agent.chart_vocab import resolve_chart_type
        answer.chart_type = resolve_chart_type(answer.chart_type)
        # Chart-grammar exhibit for the quick answer — computed from the result grid alone
        # (severity ramp for a single-rate ranking; point labels for a scatter). Rides inside
        # chart_config so no new event/persistence surface is needed; absent when the
        # grid has no exhibit to compute.
        from pramanyx.agent.exhibit import quick_exhibit
        _exh = quick_exhibit(result.columns, result.rows, answer.chart_type)
        if _exh:
            answer.chart_config = {**(answer.chart_config or {}), "exhibit": _exh}
        # What each column is a figure OF — its currency — rides the same way, so a caller that draws the answer
        # (the coworker) prints €17.9m where it printed 17857124.67, by the same rule the headline is labelled by.
        _units = _quick_column_units(connection_id, canvas_scope_eff_schema, final_sql, result.columns)
        # the governed metric's declared format shapes its column (the grounding audit, 2026-11-26: a FormatSpec was
        # read only by `/metrics/query`, never by an answer)
        if _governed is not None and _governed.metric in (result.columns or []):
            try:
                from pramanyx.ontology.vocabulary import format_for
                _fmt = format_for(connection_id, f"metric:{_governed.metric}")
                _fmt_unit = (f"currency:{_fmt.currency}" if _fmt and _fmt.format == "currency" and _fmt.currency
                             else "percent" if _fmt and _fmt.format == "percent" else "")
                if not _fmt_unit:
                    _col = (result.columns or []).index(_governed.metric)
                    _fmt_unit = _declared_share_unit(connection_id, canvas_scope_eff_schema, _governed.metric,
                                                     [r[_col] for r in (result.rows or []) if _col < len(r)])
                if _fmt_unit:
                    _units = {**(_units or {}), _governed.metric: _fmt_unit}
            except Exception as _fmt_exc:
                from pramanyx.kernel.errors import tolerate
                tolerate(_fmt_exc, "the metric's format could not be read; its column is unlabelled",
                         counter="chat.metric_format", conn_id=connection_id)
        _cur_codes = {str(u).split(":", 1)[1] for u in (_units or {}).values() if str(u).startswith("currency:")}
        _currency_said = _not_converted_said(question, _qctx.text("person_memory"), _cur_codes)
        if _currency_said:
            # Audit R11 (2026-12-10): a figure is never relabelled into a currency it is not in. When the question, the
            # person's own remembered preference ("show revenue in EUR") or the organisation's reporting currency asks
            # for another, the answer says which currency it is in and that no rate is set — instead of silence.
            result.caveats = list(dict.fromkeys([*(result.caveats or []), _currency_said]))
            _receipt({"guard": "currency", "action": "said_not_converted", "detail": _currency_said,
                      "caveats": [_currency_said]})
        if _units:
            answer.chart_config = {**(answer.chart_config or {}), "column_units": _units}
        # `doors` rides the frame that says the statement ran (GM-3); the web reads `columns` alone from it.
        if refused := held_answer():
            return refused
        # Award badges on the accepted read, never on a superseded draft.
        if _started_compiled and final_sql == _compiled_sql.strip().rstrip(";"):
            _rcpt["compiled"] = True
            emit("compiled", {
                "intent_type": _compiled_intent.intent_type,
                "entity": _compiled_intent.entity or _compiled_intent.table,
                "measure": _compiled_intent.measure or _compiled_intent.metric,
                "dimension": _compiled_intent.dimension,
            })
        if _governed is not None:
            _governed_frame = _governed.frame(final_sql)
            _rcpt["governed"] = bool(_governed_frame["adopted"] and
                                    (not _platform_ran or final_sql == _governed.sql.strip().rstrip(";")))
        _plan = getattr(_governed, "semantic_plan", None)
        if _plan and (result is not _pinned_read or _plan.sql != final_sql or result.error or not _platform_ran
                      or not _plan.matches(result) or _plan.explain().get("policy") != reader.policy):
            _plan = None
            _rcpt["governed"] = False
        if _governed is not None:
            emit("governed_metric", {**_governed_frame, "adopted": _rcpt["governed"],
                                     "ran_by": "platform" if _platform_ran else "model"})
        if _plan:
            _receipt(_plan.receipt())
        emit("columns", {"columns": result.columns, "doors": list(result.doors or [])})
        emit("rows", {"rows": result.rows[:10000]})
        _grounded_headline = sign_money(_apply_currency(written_figures(_as_read(
            _grounded_headline, result.columns or [], result.rows or [])), _cur_sym, _cur_codes),
                                        result.columns or [], result.rows or [], _units)
        emit("headline", {"headline": _grounded_headline})
        if _not_as_asked is not None:
            # The frame an answer already carries its doubts on, shown under the headline; `kind` says this one is
            # a verdict the platform checked, not a model's suspicion.
            emit("inspect_warning", {"issues": [_not_as_asked.said], "suggested_fix": "", "kind": NOT_AS_ASKED})
        emit("chart_type", {"chart_type": answer.chart_type})
        if answer.chart_config:
            emit("chart_config", {"chart_config": answer.chart_config})
        _tables_used = _extract_tables(final_sql)
        emit("tables_used", {"tables": _tables_used})
        if answer.intent or answer.approach:
            emit("analysis", {"intent": answer.intent, "steps": answer.approach})
        if pb_entries:
            _playbook_refs = _pb_serialize(pb_entries)
            emit("playbook_refs", {"items": _playbook_refs})
        if _trusted_used:
            emit("trusted", {"items": _trusted_used})

        # Phase 5 — progressive escalation: if the cheap answer is inconclusive (empty on an
        # analytical question, or a causal "why" answered by a single figure), OFFER a deep
        # investigation (a suggestion the user clicks — not a forced re-run).
        from pramanyx.agent.escalate import assess_escalation
        _esc = assess_escalation(question, columns=result.columns, rows=result.rows)
        _esc_event = _esc.to_event() if _esc.should_offer else None
        if _esc_event is not None:
            emit("escalate", _esc_event)
        _note_unanswered(connection_id, canvas_scope_eff_schema, final_sql, _esc.signal, "")

        # Persist, then mark DONE the moment the answer is ready — so the
        # "Completed in …" time reflects when the user got their answer, not when
        # the post-answer enrichment (inspect + follow-ups) finishes.
        if refused := held_answer():
            return refused
        _chat_inv_id = ""
        try:
            _chat_inv_id = save_chat_turn(
                question=_persist_q, connection_id=connection_id,
                headline=_grounded_headline or question,
                sql=final_sql or "", session_id=session_id, columns=result.columns,
                rows=result.rows, chart_type=answer.chart_type,
                tables_used=_extract_tables(final_sql or ""),
                intent=answer.intent, approach=answer.approach,
                canvas_id=canvas_id, purpose=purpose,
            )
            _turn_persisted = True
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "chat turn save is best-effort; the answer was already streamed (turn just won't appear in history)",
                     counter="chat.turn_save")

        # K3-wide: the chat answer becomes a versioned ledger artifact with
        # provenance — so EVERY user-facing number carries a Trust Receipt, not
        # just explorer findings. Lineage records ONLY what verifiably happened
        # this turn (executed SQL, input tables, guards that fired, registered
        # metrics available for this connection, trusted queries used).
        if _chat_inv_id and final_sql:
            _guards = []
            if _plan:
                _guards.append(("validated_by", "guard:semantic_plan", _plan.explain()["why"]))
            if _rcpt["compiled"]:
                _guards.append(("validated_by", "guard:semantic_compiler", "SQL synthesized deterministically from a typed intent"))
            if _rcpt.get("governed"):
                _guards.append(("validated_by", "guard:governed_metric",
                                (f"the platform ran the approved metric {_governed.metric}'s definition as written"
                                 if _platform_ran else
                                 f"started from the approved metric {_governed.metric}, compiled by the metric engine")))
            if _rcpt["defan"]:
                _guards.append(("validated_by", "guard:fan_out_defan", "rewrote SQL to prevent join over-counting"))
            if _rcpt["grounded"]:
                _guards.append(("validated_by", "guard:numeric_grounding", "headline corrected to match the result cells"))
            if _rcpt["lint"]:
                _guards.append(("validated_by", "guard:sql_lint", "auto-fixed a SQL quality issue before execution"))
            if _rcpt.get("narration_inversion"):
                _guards.append(("flagged", "guard:narration_inversion", "a per-group value was stated as universal; caveated inline"))
            if _rcpt.get("measure_grain"):
                _guards.append(("flagged", "guard:measure_grain", "a measure may be summed at the wrong grain (per-unit vs per-line); caveated inline"))
            if _rcpt.get("id_arithmetic"):
                _guards.append(("flagged", "guard:id_arithmetic", "a measure was multiplied by an id/key column; magnitude caveated inline"))
            if _rcpt.get("unit_premise"):
                _guards.append(("validated_by" if _rcpt["unit_premise"] == "removed" else "flagged",
                                "guard:unit_premise", "; ".join(_unit_said)[:600]))
            if _rcpt.get("assumed"):
                # The user's own "answer anyway" — a DISCLOSED assumption, recorded on
                # the receipt so the reader can see what the answer rests on.
                _guards.append(("flagged", "guard:assumed_reading",
                                "the question was open to more than one reading and a best guess was requested; "
                                "one reading was chosen and is disclosed in the answer"))
            if _cx.ambiguous:
                # The #1 NL2SQL challenge (ambiguity): the question was under-specified.
                # Surface it honestly on the receipt rather than silently guessing.
                _guards.append(("flagged", "guard:ambiguous_question",
                                "the question was under-specified (no explicit metric/time window); answered with a default reading — refine for a different cut"))
            for _tq in (_trusted_used or []):
                _guards.append(("trusted", f"query:{(_tq.get('question') or '')[:60]}", _tq.get('note')))
            # the accepted examples the writer was shown — only when a model wrote or completed the statement
            _model_wrote = not _platform_ran and not (_typed is not None and _typed.compiled and not _correcting)
            if _model_wrote and _requested_period:
                _zone_note = date_filter_note(final_sql, _writer_dialect(db), _requested_period)
                if _zone_note:
                    _guards.append(("flagged", "guard:date_boundaries", _zone_note))
            for _ex in (_examples_used if _model_wrote and not _correcting else []):
                _exq = " ".join(str(_ex.get("question") or "").split())
                _guards.append(("example", "answer:" + (_exq if len(_exq) <= 160 else _exq[:157].rsplit(" ", 1)[0] + "…"),
                                f"{_ex.get('why') or ''} (answer {_ex.get('inv_id')}, verdict {_ex.get('verdict_id')})"))
            if _rcpt.get("correction"):
                _guards.append(("validated_by" if _rcpt["correction"] == "applied" else "flagged", "guard:correction",
                                CORRECTION_STATE_SAID.get(_rcpt["correction"], "")
                                + ": " + "; ".join(c["note"][:200] for c in _corr_out)[:500]))
            # A1b — what the answer tried: each statement it replaced (or would not), kept on its receipt
            from pramanyx.trust.answer_tried import tried as _tried_of
            _include_streamed_guards(_guards, receipts)
            _tried = _tried_of(receipts)
            if refused := held_answer():
                return refused
            _receipts = _write_answer_receipt(
                kind="chat_answer", natural_key=f"chat:{connection_id}:{_chat_inv_id}",
                question=question, sqls=[final_sql], headline=_grounded_headline or question,
                schema=schema, connection_id=connection_id, canvas_id=canvas_id,
                schema_name=canvas_scope_eff_schema, guard_edges=_guards,
                surface=surface, result_rows=result.rows, source_snapshot=_snapshot if _plan else None,
                payload_extra={**answer_chart_payload(
                    answer.chart_type, answer.chart_config, len(result.rows), _cx.tier),
                    **({"semantic_plan": _plan.explain()} if _plan else {}),
                    **({"tried": _tried} if _tried else {}),
                    **({"corrections": _corr_out} if _corr_out else {}),
                    # what the result says about itself (a guard that could not check, provisional days, a warned form)
                    # — on the receipt, not only on the screen (the audit, 2026-11-27: caveats empty on 230 of 230)
                    **({"caveats": list(result.caveats)} if getattr(result, "caveats", None) else {})},
            )
            # Surface the per-run receipts live (Wave 1·E4 learning · E3 activations); each is flag-gated.
            for _evt in ("learning", "activations"):
                if _receipts.get(_evt):
                    emit(_evt, _receipts[_evt])
            # WP-10: hand the UI the stable receipt id so "Why this number" opens the unified
            # public receipt (GET /receipt/{id}) — one contract across every answer mode.
            if _receipts.get("receipt_id"):
                _receipt_id = _receipts["receipt_id"]
                emit("receipt_id", receipt_frame(_receipts))

            # Self-improving loop: notice ontology gaps from this real query (e.g. a
            # currency measure aggregated with no canonical metric covering it) and
            # accrue a reviewable recommendation. Best-effort, post-answer — never
            # touches the response stream.
            try:
                from pramanyx.ontology.recommendations import observe as _observe_gaps
                from pramanyx.ontology.store import load_latest_ontology as _llo
                _observe_gaps(connection_id, getattr(db, "_schema_name", None) or "default",
                              question, final_sql, _llo(connection_id), dialect=db.dialect)
            except Exception as exc:
                from pramanyx.kernel.errors import tolerate
                tolerate(exc, "ontology-gap observation is a best-effort post-answer loop; never touches the response",
                         counter="chat.ontology_gaps")

        # Carry the turn id so the client can fetch this answer's Trust Receipt.
        emit("done", {"inv_id": _chat_inv_id, "has_receipt": bool(_receipt_id)})

        # ── Post-answer enrichment (streams in after DONE, never delays it) ──
        # ONE narrator call produces BOTH the narrative and the follow-up
        # questions (was two separate round-trips). For trivial result
        # shapes (a single scalar / empty set) there's no trend to interpret, so
        # we ask only for follow-ups and skip the narrative — same single call.
        _narrative_dict = None
        _narrative_worth_it = len(result.rows) >= 2 or (len(result.rows) == 1 and len(result.columns) >= 3)
        _count_next = getattr(_reading, "count_followups", ())
        _direct_count = (_count_next and _platform_ran and not _correcting and not _partial
                         and not _not_as_asked and not _empty_said and not result.caveats
                         and not _quick_narrowed(result) and not reader_note
                         and final_sql.strip().rstrip(";") == _reading.sql.strip().rstrip(";")
                         and len(result.columns) == len(result.rows) == 1
                         and str(result.rows[0][0]).isdigit())
        try:
            # Bounded sample: up to 20 rows × 8 columns. For a time series, weight toward the
            # most recent periods so the narrative leads with current state, not year-one.
            _sample_rows, _is_ts = _narrator_sample(result.columns, result.rows)
            _sample_cols = result.columns[:8]
            _rows_text = "\n".join(
                ", ".join(str(r[i]) for i in range(len(_sample_cols))) for r in _sample_rows
            )
            if _narrative_worth_it:
                _ts_clause = (
                    " This result is a TIME SERIES shown as the series start then the most recent periods: "
                    "LEAD WITH THE MOST RECENT period and its current trend, and state the net change since "
                    "the start — do NOT anchor the narrative on the earliest period."
                    if _is_ts and not _partial else ""
                )
                _system = (
                    ("" if surface == collab.SURFACE else
                     "You are an analytical data interpreter writing for a clean published brief. ")
                    + "Given a user question, the SQL that answered it, and its results (all of them, or the first "
                    "rows of a longer result, as the results line says): "
                    "(1) " + _TITLE_CLAUSE + " "
                    "(2) add one useful comparison in at most two short sentences after the headline without "
                    "restating it, wraps each decisive number in **double asterisks** for bold (e.g. **$2,112**, **+18%**), "
                    "and mention a trend only for changes over time. Do not list every row, claim confidence, "
                    "or infer anomalies from sorted categories. Start with the finding — no preamble, no "
                    "hedging, no 'the data shows' scaffolding. Use ONLY numbers present in the results; never "
                    "invent values, and bold never licenses invented precision." + _ts_clause + " "
                    "Then (3) " + _FOLLOWUP_CLAUSE
                )
            elif result.rows:
                _system = (
                    "Given a user question, the SQL that answered it and its result: (1) " + _TITLE_CLAUSE
                    + " Then (2) " + _FOLLOWUP_CLAUSE + " Leave the narrative empty."
                )
            else:
                _system = (
                    "Given a user question and its answer, " + _FOLLOWUP_CLAUSE
                    + " Leave the headline and the narrative empty."
                )
            if surface == collab.SURFACE:
                _system = collab.VOICE + "\n" + _system
            _rows_label = _narrator_rows_label(_sample_rows, max(len(result.rows), result.row_count or 0), _is_ts)
            # The resolution's single caveat leads the narrator too, so the
            # narrative + follow-ups agree with the answer instead of re-deciding.
            _res_note = ""
            if _resolution is not None and _resolution.caveat:
                _res_note = (f"\n\nGROUNDED FACT — state this once, honestly, and do NOT speculate "
                             f"about other tables or grains: {_resolution.caveat}.")
            # The reader's declared organization — industry, reporting currency, fiscal
            # year. This block existed but had only three callers (profile inference,
            # the explorer, the brief), so the most-used surface in the product could
            # not see facts the operator had explicitly stated. Empty string when
            # nothing is declared, so an unconfigured org's prompt is unchanged.
            _org_note = ""
            try:
                from pramanyx.orgsettings import org_context
                _org_note = org_context(reading="this answer")
                if _org_note:
                    _org_note = "\n\n" + _org_note.rstrip("\n")
            except Exception as _org_exc:
                from pramanyx.kernel.errors import tolerate
                tolerate(_org_exc, "org context is additive; the answer stands without it",
                         counter="ask.org_context")
            # Wave 2 / 2.2 — the narration half of the guard receipts.
            #
            # `_grounded_headline`, not `answer.headline`: the headline the USER sees
            # (line ~2174) is the one the grounding rewrite corrected and the guards
            # appended their cautions to. The narrator was being handed the RAW model
            # claim, so the prose could confidently restate a number the headline had
            # already retracted — the answer disagreeing with itself, by construction.
            #
            # `_guard_note` then lets the model SPEAK those interventions instead of
            # the user meeting them only as a clause bolted onto the headline. The
            # guards are already visible as receipt frames (A4/B2); this is the other
            # half of P1 — the answering model sees them too.
            from pramanyx.answer.scale import asks_unit_comparison
            if _narrative_worth_it and not _partial and asks_unit_comparison(_persist_q):
                _system += (" For a measured subgroup versus the entire eligible population, lead with the subgroup "
                            "count and amount. In the narrative compare both per-entity values, stating who qualifies "
                            "for the overall base and any material counting rule. Never imply causation from a gap.")
            if _partial:
                _system += (" The final period is incomplete. State its value to date separately. "
                            "Limit comparisons to explicitly named completed periods. " + _partial)
            _user = (
                f"Question: {question}\n"
                f"SQL: {final_sql}\n"
                f"Answer: {_grounded_headline}\n"
                f"{_rows_label}\n"
                f"Columns: {', '.join(_sample_cols)}\n"
                f"{_rows_text}"
                f"{_org_note}"
                f"{reader_note}"
                f"{_res_note}"
                f"{_guard_note(_rcpt)}"
            )
            # CK-0.2 token-streaming (flag `ask.stream_text`, default ON): stream the
            # narrative as `narrative_delta` frames while the narrator writes it, then let
            # the terminal `narrative` event carry the authoritative final value —
            # self-healing (a dropped delta costs nothing; old clients ignore the unknown
            # event).
            import queue as _queue
            import threading as _threading
            import time as _time

            _pa_q: _queue.Queue = _queue.Queue()
            _pa_result: dict = {}

            def _pa_worker() -> None:
                # complete_streaming falls back to the blocking complete() internally
                # on ANY streaming failure, so "exc" only means BOTH paths failed —
                # re-raised below into the enclosing tolerate, exactly like today.
                try:
                    if _direct_count:
                        _pa_result["pa"] = _PostAnswer(questions=list(_count_next))
                        return
                    if _deadline.skip("the sentence was stated from the rows, not written"):
                        raise TimeoutError("the answer's time was spent; the platform states the figure itself")
                    _pa_result["pa"] = get_provider("narrator").complete_streaming(
                        system=_system, user=_user, response_model=_PostAnswer,
                        temperature=0.2, text_field="narrative", on_text=_pa_q.put,
                    )
                except Exception as worker_exc:
                    _pa_result["exc"] = worker_exc
                finally:
                    _pa_q.put(None)   # sentinel: the stream is over

            # The turn's context goes with the call, as the headline's does: a bare Thread would write it under no trace.
            import contextvars as _pctx
            _pa_thread = _threading.Thread(target=_pctx.copy_context().run, args=(_pa_worker,), daemon=True,
                                           name="narrative-stream")
            _pa_thread.start()
            # Drain partials → SSE deltas, throttled (grew ≥12 chars since the last
            # emit, or >150ms elapsed) so a chatty stream can't spam frames. Deltas
            # go out strictly BEFORE the terminal `narrative` event, and only when the
            # answer is worth narrating (same gate the terminal event uses).
            _last_len, _last_ts = 0, _time.monotonic()
            _POLL_EMPTY = object()  # poll-timeout marker, distinct from the None sentinel

            def _pa_poll():
                # A poll timeout is the loop's heartbeat, not a failure — return a
                # marker instead of swallowing queue.Empty at the call site.
                try:
                    return _pa_q.get(True, 0.25)
                except _queue.Empty:
                    return _POLL_EMPTY

            while True:
                _item = _pa_poll()
                if _item is _POLL_EMPTY:
                    # The other 250 ms heartbeat, straddling the narrator call —
                    # same cancellation checkpoint as the coder drain above.
                    if cancelled():
                        raise _CoreCancelled()
                    continue
                if _item is None:
                    break
                if _partial or not (_narrative_worth_it and isinstance(_item, str)):
                    continue
                _now = _time.monotonic()
                if len(_item) - _last_len >= 12 or _now - _last_ts > 0.150:
                    _last_len, _last_ts = len(_item), _now
                    _delta_payload = {"narrative": _apply_currency(written_figures(_item), _cur_sym, _cur_codes)}
                    emit("narrative_delta", _delta_payload)
                    # DUAL-EMIT, one release only: the retired `insight_delta` name
                    # carries the IDENTICAL payload so a client deployed before the
                    # rename keeps typing the partial. Delete once no such client
                    # remains; the frontend already prefers `narrative_delta`.
                    emit("insight_delta", _delta_payload)
            _pa_thread.join()
            _pa: Optional[_PostAnswer] = _pa_result.get("pa")
            if "exc" in _pa_result:
                # no model wrote the sentence (out of time, out of quota, both paths failed): the platform states it
                # from the rows below, and the rest of what the narrator adds is gone — said where an operator reads it
                from pramanyx.kernel.errors import tolerate
                tolerate(_pa_result["exc"], "no model wrote the answer's sentence; it is stated from the rows",
                         counter="chat.narrator_failed")
                _pa = None
            if _partial and _pa is not None:
                _pa.headline = period_safe_text(_pa.headline, _partial)
                _pa.narrative = period_safe_text(_pa.narrative, _partial)
                _pa.anomalies = [safe for a in _pa.anomalies if (safe := period_safe_text(a, _partial))]
                _pa.trend = ""
            # The answer's title, written now that the rows are read (the user, 2026-11-23: "Title: the answer in one
            # sentence, with its figure; never a caution or a query label"). The headline above was the coder's, written
            # with the SQL before it ran, so it names the subject — "Order counts by fulfillment status" — and cannot
            # state a figure it has not seen. Kept only when every figure in it is in the rows (`_narrated_title`); the
            # cautions the guards wrote onto the headline ride on after it, so nothing they said is lost. Not over a
            # verdict the platform checked (not as asked) or a claim a guard qualified in place.
            _held_back = (_not_as_asked is not None or bool(_rcpt.get("narration_inversion"))
                          or _empty_said is not None)
            _titled = "" if (_held_back or _pa is None) else \
                _narrated_title(_pa.headline, result.columns, result.rows, final_sql or "")
            _captions = {c for c in (getattr(_reading, "caption", ""), getattr(_typed, "caption", "")) if c}
            _was_caption = (answer.headline or "") in _captions or _platform_ran
            if not _titled and not _held_back and (_was_caption or _not_a_sentence(_grounded_headline)):
                # no model's sentence holds: the answer's figure stated from its rows, never a caption or "Count: 10,089"
                # in its place (LuxExperience, 2026-11-30: "Gross Profit per Order … (from … up to …)"; theLook,
                # 2026-12-02, the model plan's quota spent: "Count: 10,089")
                _what = (answer.headline or "") if (_was_caption or not re.search(r"\d", answer.headline or "")) else ""
                _titled = period_safe_text(
                    _figure_sentence(_what, result.columns or [], result.rows or [], question=question), _partial)
                if _titled:
                    # the sentence is the platform's, so what the narrator would have said of a provisional period is
                    # said here — beside it, as its own caveat, never inside it
                    try:
                        from pramanyx.agent.sql_context import learned_settle_days as _settle_days
                        from pramanyx.answer.empty_period import period_of as _period_of
                        from datetime import timedelta as _td
                        from pramanyx.kernel.clock import person_clock as _pclock, provisional_caveat as _prov_caveat
                        _counted = _period_of(final_sql or "", db.dialect)
                        _prov = _prov_caveat(_counted.end - _td(days=1) if _counted else None,
                                             _settle_days(connection_id), _pclock())
                        if _prov:
                            _receipt({"guard": "answer_caveats", "action": "caveated", "detail": _prov,
                                      "caveats": [_prov]})
                    except Exception as exc:
                        from pramanyx.kernel.errors import tolerate
                        tolerate(exc, "the provisional-period caveat is best-effort; the sentence stands",
                                 counter="chat.provisional_caveat", conn_id=connection_id)
            if _titled:
                # as each guard appends its caution: the sentence without its full stop, then the tail
                _tail = _caution_tail(_grounded_headline)
                # a rate as its percent, a bucket's timestamp as its period (`answer.written.as_read`, 2026-12-08)
                _titled = _as_read(_titled, result.columns or [], result.rows or [])
                _titled = written_figures(_titled)    # "2850890.61 EUR" → "2,850,890.61 EUR" (LuxExperience, 2026-11-30)
                _titled = sign_money(_titled, result.columns or [], result.rows or [], _units)
                _grounded_headline = _apply_currency(_titled.rstrip(". ") if _tail else _titled, _cur_sym, _cur_codes) + _tail
                emit("headline", {"headline": _grounded_headline})
                logger.info("[chat] the narrator's title replaced the coder's headline")
                if _chat_inv_id:
                    try:
                        from pramanyx.db.history import update_chat_turn_headline
                        update_chat_turn_headline(_chat_inv_id, _grounded_headline)
                    except Exception as exc:
                        from pramanyx.kernel.errors import tolerate
                        tolerate(exc, "the title's persistence is best-effort; it was already streamed this session",
                                 counter="chat.title_persist")
            if _pa is not None and _narrative_worth_it and _pa.narrative:
                _pa.narrative = narrative_below(_pa.narrative, _grounded_headline)
            from pramanyx.answer.scale import scale_sentence
            _scale = ""
            if (not frame_only and not _partial and not _not_as_asked and not result.error
                    and not _quick_narrowed(result) and reader == _quick_reader()):
                _scale = scale_sentence(_persist_q, result.columns, result.rows,
                                        _grounded_headline + " " + (_pa.narrative or "" if _pa else ""))
            if _scale and _pa is None:
                _pa = _PostAnswer(trend="", confidence="")
            if _pa is not None and (_scale or (_narrative_worth_it and _pa.narrative)):
                def _as_written(text: str) -> str:
                    return figures_as_written(text, result.columns or [], result.rows or [], _units, _cur_sym, _cur_codes)
                _narrative_dict = {
                    "narrative": " ".join(filter(None, [_as_written(_pa.narrative or ""), _scale])),
                    "anomalies": [_as_written(a) for a in stands_out(_pa.anomalies)[:3]],
                    "trend": _pa.trend,
                    "confidence": _pa.confidence,
                }
                emit("narrative", _narrative_dict)
                # DUAL-EMIT, one release only: the retired `insight` name carries the
                # IDENTICAL payload (same dict object) so a client deployed before the
                # rename still receives the terminal value. Delete once no such client
                # remains; the frontend already prefers `narrative`.
                emit("insight", _narrative_dict)
                # Persist so the narrative survives page reload / history navigation.
                # The stored key stays `report_json["insight"]` (db/history.py) — a
                # persisted identity; renaming it would orphan every stored turn.
                if _chat_inv_id:
                    try:
                        from pramanyx.db.history import update_chat_turn_insight
                        update_chat_turn_insight(_chat_inv_id, _narrative_dict)
                    except Exception as exc:
                        from pramanyx.kernel.errors import tolerate
                        tolerate(exc, "narrative persistence is best-effort; it was already streamed this session",
                                 counter="chat.insight_persist")
            # A one-figure answer that is a part of a whole says its share (LuxExperience, 2026-11-30: "801 cancelled
            # orders" beside the plain model's "about 4% of the year's orders"): the whole is the same statement
            # without the condition the question named, derived by code and run through the same door.
            if (not _narrative_worth_it and len(result.rows) == 1 and len(result.columns or []) == 1
                    and not result.error and final_sql and not _quick_narrowed(result) and reader == _quick_reader()):
                try:
                    from pramanyx.answer.part_of_whole import share_said, whole_of
                    _whole = whole_of(final_sql, question, getattr(db, "dialect", "duckdb") or "duckdb")
                    if _whole is not None:
                        _wres = _execute_chat_sql(db, _whole.sql, label="chat-whole")
                        if (not _wres.error and _wres.rows and _wres.rows[0] and not _quick_narrowed(_wres)
                                and reader == _quick_reader()):
                            _share = share_said(result.rows[0][0], _wres.rows[0][0], _whole)
                            if _share:
                                _share = _apply_currency(sign_money(_share, result.columns or [], [[_wres.rows[0][0]]],
                                                                   _units), _cur_sym, _cur_codes)
                                _narrative_dict = {"narrative": _share, "anomalies": [], "trend": "",
                                                   "confidence": "", "whole_sql": _wres.sql}
                                emit("narrative", _narrative_dict)
                                emit("insight", _narrative_dict)
                                if _chat_inv_id:
                                    from pramanyx.db.history import update_chat_turn_insight
                                    update_chat_turn_insight(_chat_inv_id, _narrative_dict)
                except Exception as exc:
                    from pramanyx.kernel.errors import tolerate
                    tolerate(exc, "the share of the whole is extra context; the figure stands without it",
                             counter="chat.part_of_whole", conn_id=connection_id)
            if _pa is not None and _pa.questions:
                _followups = list(_pa.questions[:3])
                emit("followups", {"questions": _followups})
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "post-answer narrative/follow-up enrichment is best-effort; the answer is already done",
                     counter="chat.post_answer")


        return _AnswerCoreResult(
            outcome="answered",
            headline=_grounded_headline or "",
            sql=final_sql or "",
            columns=list(result.columns or []),
            rows=list(result.rows or []),
            row_count=result.row_count,
            guard_receipts=receipts,
            receipt=dict(_rcpt),
            caveats=list(result.caveats or []),
            doors=list(result.doors or []),
            chart_type=answer.chart_type,
            chart_config=dict(answer.chart_config or {}),
            intent=answer.intent,
            approach=list(answer.approach or []),
            tables_used=_tables_used,
            escalate=_esc_event,
            inv_id=_chat_inv_id,
            receipt_id=_receipt_id,
            trusted=list(_trusted_used or []),
            playbook_refs=_playbook_refs,
            narrative=_narrative_dict,
            followups=_followups,
        )
    except _CoreCancelled:
        # The user stopped, or walked away and the client went with them. Everything the
        # turn produced up to here was streamed and then, until now, dropped: the persist
        # at the end of the happy path is the ONLY writer, and cancellation raises long
        # before it. So an interrupted turn left no trace — not in History, not anywhere —
        # and reloading the page lost an answer the user had already partly read.
        #
        # It is filed as `interrupted`, never `complete`: a turn stopped mid-flight has no
        # verified answer, and "complete" would claim one. That is the same distinction
        # `UNCERTAIN_RESULT` draws for a dropped stream — interrupted is not failed either,
        # because nothing went wrong.
        #
        # Best-effort by construction. A turn the user abandoned must not be able to raise
        # on its way out, so a failed flush is swallowed and the cancellation continues.
        try:
            if not _turn_persisted and (_seen.get("headline") or _seen.get("sql")):
                save_chat_turn(
                    question=_persist_q, connection_id=connection_id,
                    headline=_seen.get("headline") or question,
                    sql=_seen.get("sql") or "", session_id=session_id,
                    columns=_seen.get("columns") or [], rows=_seen.get("rows") or [],
                    chart_type=_seen.get("chart_type") or "none",
                    tables_used=_extract_tables(_seen.get("sql") or ""),
                    canvas_id=canvas_id, purpose=purpose,
                    status="interrupted",
                )
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "interrupted-turn flush is best-effort; the turn was already "
                          "abandoned and the cancellation must not be blocked by it",
                     counter="chat.interrupted_flush")
        raise
    finally:
        try:
            db.close()
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "chat stream connection close is best-effort cleanup",
                     counter="chat.db_close")


#: The public seam for the converse `answer_question` tool (pramanyx/agent/converse_tools.py)
#: — a second caller of the SAME body the SSE wrapper streams from, which is what makes
#: tool/direct parity hold by construction rather than by assertion. Public on purpose:
#: the private-import ratchet (test_kernel_contracts) is right that another module should
#: not reach for an `_internal`, and an alias beats a rename that would orphan the
#: transcript, bridge and scope nets all pointing at `_answer_core`.
answer_core = _answer_core


async def _core_frames(
    run: Callable[[Callable[[str, dict], None], Callable[[], bool]], object],
) -> AsyncGenerator[tuple, None]:
    """Run a sync body on the answer pool and yield the ``(type, payload)`` pairs it emits.

    The sync->async frame bridge, once, for both bodies that need it. It yields TUPLES,
    never encoded SSE, and that is deliberate on two counts: the caller decides the
    envelope, and this function names no frame — so the frame-parity guard, which reads
    this file as text, still finds every frame declared at a literal emission site
    rather than hidden behind a shared relay.

    ``run(emit, cancelled)`` is the body. ``emit`` takes a frame name and a flat payload
    and raises ``_CoreCancelled`` once the consumer has gone away; ``cancelled()`` is the
    same signal for the stretches that emit nothing.

    The mechanism is the repo's existing sync->async bridge (``agent/progress.py``,
    feeding the deep path): one producer thread, ``call_soon_threadsafe`` scheduling each
    ``put_nowait`` on the loop in FIFO order, so emission order survives the hop, and an
    unbounded queue so the producer never stalls. What changes semantically is that a
    slow client no longer back-pressures the computation: the answer is computed and
    persisted at full speed and the queue buffers. Depth is bounded in practice because
    both delta loops are throttled at the source.

    How a caller knows finished-from-raised: it does not ask the sentinel, this awaits
    the future. ``_CORE_DONE`` only terminates the STREAM; ``await fut`` then either
    returns the body's result or re-raises its exception INSIDE the consumer's frame,
    where an ``except Exception -> error`` and ``_metered_stream``'s ``BudgetExceeded``
    handler both work exactly as they did when this was one function.
    """
    from pramanyx.kernel import cancellation

    loop = asyncio.get_running_loop()
    frames: asyncio.Queue = asyncio.Queue()
    cancel = threading.Event()
    # `emit` and `cancelled()` only reach code that emits or checks; a phase can make
    # several model calls between the two. The stop scope reaches the model funnel itself.
    stop = cancellation.StopScope(cancellation.current())

    def _emit(t: str, p: dict) -> None:        # runs on the WORKER thread
        if cancel.is_set():
            raise _CoreCancelled()
        loop.call_soon_threadsafe(frames.put_nowait, (t, p))

    def _work():
        try:
            with cancellation.scope(stop):
                return run(_emit, cancel.is_set)
        finally:
            loop.call_soon_threadsafe(frames.put_nowait, _CORE_DONE)

    # On the dedicated pool, not `asyncio.to_thread`: to_thread borrows a DEFAULT-executor
    # worker for the whole turn, and that pool is shared with every router's short
    # offload hop — see `_ANSWER_CORE_POOL` for the measured head-of-line blocking this
    # caused. The pool copies contextvars per task, so metering still crosses the hop.
    fut = loop.run_in_executor(_ANSWER_CORE_POOL, _work)
    try:
        while True:
            try:
                item = await asyncio.wait_for(frames.get(), timeout=KEEP_ALIVE_EVERY)
            except asyncio.TimeoutError:
                yield (_KEEP_ALIVE, None)              # nothing to send yet: the stream is kept open
                continue
            if item is _CORE_DONE:
                break
            yield item
        await fut                              # success vs raise is decided HERE
    finally:
        cancel.set()
        if not fut.done():
            # Only an ABANDONED body is stopped: one that finished may have handed work
            # to a background thread that must outlive the turn.
            stop.stop("its reader went away before the answer finished")
            # The body cannot be interrupted mid-call, and awaiting it here would
            # hold teardown for the rest of the turn. Retrieve the exception in a
            # callback instead, so an orphan that raises does not log
            # "Task exception was never retrieved".
            fut.add_done_callback(lambda f: f.cancelled() or f.exception())


async def _stream_chat(
    question: str,
    connection_id: str,
    history: list[ChatHistoryTurn],
    session_id: str = "",
    canvas_id: Optional[str] = None,
    skip_clarify: bool = False,
    purpose: str = "",
    schema_scope: Optional[str] = None,
    assumed_default: bool = False,
    surface: str = "",
    brief_period: str = "",
    reader_note: str = "",
    question_plan: QuestionPlan | None = None,
    verified_model: str | None = None,
) -> AsyncGenerator[str, None]:
    """The streaming half: run ``_answer_core`` on a worker thread and yield what it says.

    A nested function cannot yield on behalf of its caller, so the moment the core's
    48 ``yield _sse(...)`` became ``emit(...)`` the function stopped streaming — the
    bridge in :func:`_core_frames` is what gives it back, and why the two changes had to
    land together.

    All this adds to the bridge is the ENVELOPE: re-encode each relayed pair, and render
    a raised failure as the terminal ``error`` frame. `aclose()` is explicit because the
    bridge is now a nested generator: without it, a client that leaves mid-turn would
    leave the inner generator's cancellation to whenever the garbage collector got
    around to it, and the core would keep paying in the meantime.
    """
    def _run(emit, cancelled):
        return _answer_core(
            question, connection_id, history, emit=emit, cancelled=cancelled,
            session_id=session_id, canvas_id=canvas_id, skip_clarify=skip_clarify,
            purpose=purpose, schema_scope=schema_scope,
            assumed_default=assumed_default, surface=surface, brief_period=brief_period, reader_note=reader_note,
            question_plan=question_plan,
        )

    # Direct streams have no job to hold a verified pin. Keep it on the worker
    # for the whole answer, even if the reader disconnects between frames.
    def _pinned_run(emit, cancelled):
        from pramanyx.llm import provider
        token = provider.set_run_model(verified_model)
        try:
            return _run(emit, cancelled)
        finally:
            provider.reset_run_model(token)

    _bridge = _core_frames(_pinned_run if verified_model is not None else _run)
    try:
        async for _frame_type, _frame_payload in _bridge:
            yield KEEP_ALIVE_SAID if _frame_type is _KEEP_ALIVE else _sse(_frame_type, _frame_payload)
    except _CoreCancelled:
        return
    except Exception as e:
        yield _sse("error", _error_event(e))
    finally:
        await _bridge.aclose()


#: Inner frames a converse turn does NOT forward. The rule: forward what describes the
#: WORK, suppress what describes the TURN'S LIFECYCLE — because only the wrapper knows
#: when a converse turn is over, and a tool does not.
#:
#: * ``done`` is the one that matters. Relayed raw, the client's DONE action fires while
#:   the model is still deciding whether to call another tool: the turn renders finished
#:   mid-conversation. Its ``inv_id``/``has_receipt`` are real, though, so they are kept
#:   and re-issued on the converse turn's own ``done`` rather than thrown away.
#: * ``error`` marks a DELIBERATE terminal state the core then returns from. Here that
#:   comes back to the model as a value it can recover from, so a red terminal frame
#:   followed by more work would be a lie about the turn.
#: * ``clarify`` — the inner core may hit the ambiguity probe and offer chips on a
#:   sub-question the user never asked.
#: * ``followups`` are about the model's sub-question, not the user's.
#: * ``mode`` — the wrapper decides ``final_text`` for the whole turn; a forwarded inner
#:   one would mislabel a turn that did produce SQL.
_CONVERSE_SUPPRESSED = frozenset({"done", "error", "clarify", "followups", "mode"})


#: How long a conversation turn waits for its next questions before it ends without them.
FOLLOWUPS_WAIT_S = 8.0


def _conversation_followups(question: str, answer: str, turn: dict, reader_note: str = "") -> list[str]:
    """Up to three next questions for a conversation turn's answer, or [] — best-effort: the answer is already sent."""
    if turn.get("followups"):
        return list(turn["followups"])[:3]
    results = turn.get("results") or []
    if not results or not (answer or "").strip():
        return []
    last = results[-1]
    sql = str((last.get("sql") or {}).get("sql") or "")
    columns = [str(c) for c in (last.get("columns") or {}).get("columns") or []]
    rows = (last.get("rows") or {}).get("rows") or []
    try:
        from pramanyx.agent.followups import followup_system, followup_user
        from pramanyx.llm.provider import get_provider
        from pramanyx.sql.tables import extract_tables
        tables = sorted(r.qualified() for r in extract_tables(sql))
        got = get_provider("narrator").complete(
            system=followup_system(),
            user=followup_user(question, headline=answer[:600], sql=sql, tables=tables, columns=columns,
                               row_count=len(rows)) + reader_note,
            response_model=_FollowUpBase)
        return [q for q in (got.questions or []) if str(q).strip()][:3]
    except Exception as exc:  # noqa: BLE001
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "a conversation's next questions are best-effort; its answer is already sent",
                 counter="converse.followups")
        return []


async def _stream_converse(
    question: str,
    connection_id: str,
    history: list[ChatHistoryTurn],
    session_id: str = "",
    keep_going: str = "",
    canvas_id: Optional[str] = None,
    origin_prose: str = "",
    agent_id: str = "",
    surface: str = "",
    schema_scope: Optional[str] = None,
    brief_period: str = "",
    shape: Optional[str] = None,
    sheet: str = "",
    dashboard: Optional[tuple[str, ...]] = None,
    person: str = "",
    asked_again: bool = False,
    agent_call: bool = False,
    reader_note: str = "",
) -> AsyncGenerator[str, None]:
    """Serve one `/ask` turn as a CONVERSATION (SP-14; unconditional since 2026-10-28).

    Same shape as :func:`_stream_chat` — the shared bridge, a different body — and
    deliberately so: one copy of the concurrency design, two bodies riding it.

    What the user sees is mostly frames they already know. A converse turn that calls
    ``answer_question`` runs the SAME ``answer_core`` the fast path streams from, so its
    ``sql`` / ``columns`` / ``rows`` / ``guard_receipt`` frames mean exactly what they
    always meant and are forwarded verbatim. Synthesizing them instead from the tool's
    returned dict would be a second emission site for the same values, guaranteed to
    drift from the first; suppressing them would make the SMARTER path the one with no
    visible receipts, which is the wrong asymmetry to build.

    Only ``converse_step`` is new, because only "the model chose a tool" is new. The
    turn's terminal ``headline`` is the model's own prose and lands last, where the
    client's replace-semantics make it win over the tool's inner headline — which is
    what lets a converse turn render with no frontend work at all.

    Budget exhaustion ends on a ``headline``, not an ``error``: the loop's own comment
    is the argument ("an answer we did not reach" beats a half-derived guess), and an
    ``error`` frame renders red and discards the step trail the user can already see.
    The machine-readable marker rides on ``done`` instead.
    """
    def _run(emit, cancelled):
        from pramanyx.agent.converse_tools import converse, ground_answer_numbers
        from pramanyx.obs import session_log
        # every receipt this turn writes says what the turn was given so far (`trust.answer_inputs.start_turn`): a
        # run_sql after a held answer is written by a model that still has the first answer's Definitions
        from pramanyx.trust.answer_inputs import start_turn
        start_turn()

        # `rows` accumulates what the turn's queries actually returned — the evidence
        # the closing prose is held to. A turn may run several queries; all of their
        # cells are citable, so they pool.
        # `results` keeps each query's own result, in order, so the one the answer stands on can be the one shown
        # (`converse_tools.answering_result`) — not merely the last one run.
        turn: dict = {"steps": 0, "sql": False, "inv_id": "", "has_receipt": False,
                      "rows": [], "results": [], "followups": []}
        if sheet:
            # Arc SH — the sheet's own counts, which the conversation is handed in its grounding (the rows the sheet
            # holds, the rows the view on screen shows), are citable like any result: without them the check rewrote
            # a correct "1,783 of the 99,441 orders" down to the breakdown alone (live, trace 58a155c0).
            from pramanyx.sheets.answer import citable_counts
            turn["rows"].extend(citable_counts(sheet))

        def _forward(_frame_type: str, _frame_payload: dict) -> None:
            """The tools' frames, minus the lifecycle. Named ``_frame_type`` on purpose:
            it is the same relay claim `_stream_chat` makes — every name it carries was
            declared literally at an ``emit`` call the frame-parity parser already read."""
            if _frame_type == "done":
                # Keep the inner turn's identity; it is the row "Why this number" hangs
                # off. Taken as a PAIR so a later tool without a receipt cannot leave
                # `has_receipt` true against a different turn's id.
                if _frame_payload.get("inv_id"):
                    turn["inv_id"] = _frame_payload["inv_id"]
                    turn["has_receipt"] = bool(_frame_payload.get("has_receipt"))
                    if turn["results"]:
                        turn["results"][-1]["identity"] = (turn["inv_id"], turn["has_receipt"])
                return
            if _frame_type == "answer_parts":
                # Mirrors EnvelopeFolder and the chat reducer: a later card replaces the first.
                turn["parts"] = _frame_payload.get("parts") or []
            if _frame_type == "followups":
                # A tool's next questions are about ITS question, so they are not streamed as they come; the last
                # one's are kept, and offered under the turn's answer when the turn stood on that tool (below).
                turn["followups"] = [str(q) for q in (_frame_payload.get("questions") or []) if str(q).strip()]
                return
            if (_frame_type == "guard_receipt" and _frame_payload.get("guard") == "unit_premise"
                    and _frame_payload.get("action") == "rewrote_sql"):
                turn["unit_premise"] = str(_frame_payload.get("caveat") or _frame_payload.get("detail") or "")
            if _frame_type == "guard_receipt" and turn["results"]:
                if warning := partial_period(_frame_payload.get("caveats")):
                    turn["results"][-1]["open_period"] = warning
            if _frame_type in _CONVERSE_SUPPRESSED:
                return
            if _frame_type == "sql":
                turn["sql"] = True
                turn["results"].append({"sql": _frame_payload})
            if (_frame_type == "guard_receipt" and _frame_payload.get("semantic_plan") and turn["results"]):
                turn["results"][-1]["plan_receipt"] = _frame_payload
            if _frame_type in ("columns", "rows", "chart_type", "receipt_id", "narrative") and turn["results"]:
                turn["results"][-1][_frame_type] = _frame_payload
            if _frame_type == "rows":
                turn["rows"].extend(_frame_payload.get("rows") or [])
            if _frame_type == "sheet_rows":
                # Arc SH — the rows a sheet question put on the grid, counted by the grid: citable like
                # any result, so "1,783 of 99,441" is held to the count the card shows.
                turn["rows"].append([_frame_payload.get("rows"), _frame_payload.get("of"),
                                     _frame_payload.get("share")])
            emit(_frame_type, _frame_payload)

        def _on_step(step) -> None:
            # The loop's ONLY cancellation checkpoint. `answer_core` checkpoints inside
            # itself, so the gap this closes is BETWEEN steps: without it a client that
            # left still buys every remaining provider round-trip.
            if cancelled():
                raise _CoreCancelled()
            turn["steps"] += 1
            emit("converse_step", disclosure.step_for_reader({
                "index": turn["steps"],
                "tool": step.tool,
                "arguments": {k: str(v)[:400] for k, v in (step.arguments or {}).items()},
                "ok": step.ok,
                "detail": str(step.detail or "")[:500],
                "result_chars": step.result_chars,
                # the tool said no, its reason in `detail` (2026-11-20): drawn as a refusal, not a done step
                "refused": bool(getattr(step, "refused", False)),
            }))
            # The trail, in the log the flag's exit receipt reads. `name=step.tool` folds
            # into the existing per-tool reliability aggregate, which is the honest place
            # for it — these ARE tool calls.
            session_log.emit(session_log.TOOL_CALL_RESULT, name=step.tool,
                             conn_id=connection_id, ok=step.ok,
                             payload={"body": "converse", "detail": str(step.detail or "")})

        # CI-1b — the conversation body gets the same two memories the quick body does:
        # this session's turns, and what this question was answered before elsewhere.
        # CI-4 adds the third: the origin finding a seeded/dossier turn is ABOUT,
        # rendered by the same code the deep path anchors on.
        # Arc SH — a question asked beside a sheet keeps its own conversation and is NOT handed what the same question
        # was answered before elsewhere: the sheet on screen is its grounding, an earlier answer may predate the edits
        # people made since, and earlier answers' shape pulled the model back to it — a breakdown after the rows card,
        # and "The earlier answers in this session…" in a conversation that had none (live, trace bf4d145e).
        _memory = build_history_section(history) + ("" if sheet or asked_again else build_prior_answers_section(
            resolve_prior_answers(question, connection_id, session_id)))
        # Ask again (2026-11-23): the person wants the question answered afresh — seen live, a repeat ran nothing and
        # wrote the earlier answer's figures from what it held. It is told so, and is not handed earlier answers.
        if asked_again:
            _again = ("ASKED AGAIN — the person asked this question again for a fresh answer. Run it again with a "
                      "query and answer from that query's rows; do not repeat an earlier answer's figures.")
            _memory = _again + "\n\n" + _memory if _memory else _again
        if origin_prose:
            _memory = origin_prose + "\n\n" + _memory if _memory else origin_prose
        # Stage 4 (2026-11-20): a request of several parts is said to be one, with the ability for each part
        from pramanyx.agent.orchestrate import parts_note
        _parts = parts_note(question)
        if _parts:
            _memory = _parts + "\n\n" + _memory if _memory else _parts
        # Keep going (2026-11-20): the last turn on this question stopped at its step limit; it goes on from there
        if keep_going.strip():
            _kg = ("## Keep going\nThe person asked to keep going: the last turn on this question stopped at its step limit "
                   "after these steps:\n" + keep_going.strip()[:4000] + "\nContinue from there. Do not repeat a step that "
                   "already worked, and do not call again a tool that said no.")
            _memory = _kg + "\n\n" + _memory if _memory else _kg
        # Summon surface (SP-2, §3.11) — same one-line orientation the quick path
        # prepends, same sanitation, '' from every door but the ⌘K overlay.
        if surface:
            _surf = " ".join(str(surface).split())[:48]
            if _surf:
                _line = (f"ASKED FROM — the user summoned this question from the "
                         f"'{_surf}' screen of the product.")
                if surface == collab.SURFACE:
                    _line += "\n" + collab.VOICE
                _memory = _line + "\n\n" + _memory if _memory else _line
        # The turn's scope, said, because the tools now keep to it: the quick body already
        # answered inside the request's schema, and this body handed its tools the bare
        # connection — `workspace` / `uber_ncr` answered from two other datasets (trace
        # f6c0d51e). Empty with no scope, so every other prompt is byte-identical.
        if schema_scope and not canvas_id:
            _scope_line = (f"SCOPE — this conversation is pinned to schema '{schema_scope}'. Its "
                           f"tools list and query only that schema's tables; a question its "
                           f"tables cannot answer is said to be outside this schema, never "
                           f"answered from another dataset on the connection.")
            _memory = _scope_line + "\n\n" + _memory if _memory else _scope_line
        elif canvas_id:
            # The user, 2026-11-23 — a Data Canvas is strict, and the door now refuses a statement reading
            # another table; the conversation is told so before it writes one, and in the words its answer uses.
            from pramanyx.canvas.scope import resolve_execution_scope as _canvas_scope
            _hold = _canvas_scope(connection_id, canvas_id).held()
            if _hold is not None:
                _reads = ", ".join(_hold.tables) if _hold.tables else f"the tables of schema '{_hold.schema}'"
                _scope_line = (f"SCOPE — this conversation is on the Data Canvas '{_hold.name}'. It reads only "
                               f"{_reads}; a statement reading any other table is refused. A question those "
                               f"tables cannot answer is said to be outside this canvas, never answered from "
                               f"another table.")
                _memory = _scope_line + "\n\n" + _memory if _memory else _scope_line
        # "Ask this briefing" — the Briefing the user has open, read server-side from the
        # same entry it rendered (the RANGE entry when a period is open), with its period
        # and its Key Metrics tiles. This body never read it: the brief block lived only in
        # the quick body's prompt, behind a tool call that carried no schema.
        from pramanyx.knowledge.brief_context import BRIEFING_SURFACE, brief_block_for_scope
        if surface == BRIEFING_SURFACE:
            try:
                _brief_sec = brief_block_for_scope(connection_id, schema_scope, canvas_id,
                                                   period_key=brief_period, from_briefing=True,
                                                   scope_key=_briefing_scope_key(connection_id, schema_scope,
                                                                                 canvas_id))
            except Exception as _brief_exc:
                from pramanyx.kernel.errors import tolerate
                tolerate(_brief_exc, "brief grounding is best-effort; answering without the brief",
                         counter="converse.brief_section")
                _brief_sec = ""
            if _brief_sec:
                _memory = _brief_sec + "\n" + _memory if _memory else _brief_sec
        # The platform's earlier work reaches this prompt once, through the context every answer path is given
        # (`grounding.KNOWLEDGE_KEYS` "known"); added here as well, it was sent twice on every call of the loop
        # (2026-12-01: 694 characters, twice, in each of seven calls of one "why" question).
        # VA-9c — the agent record, so its GRANTS decide whether a write tool exists at
        # all on this turn. Resolved here rather than passed as an id: the tool roster is
        # bound by closure precisely so the model cannot name an agent it was not given.
        _agent_rec = None
        if agent_id:
            try:
                from pramanyx.custom_agents.store import get_agent
                _agent_rec = get_agent(agent_id)
            except Exception as _exc:
                from pramanyx.kernel.errors import tolerate
                tolerate(_exc, "agent lookup for tool grants is best-effort — an "
                               "unreadable agent means READ-ONLY, never open",
                         counter="converse.agent_lookup")
        # One trace for this turn's decision records. Chosen HERE, before the loop, because
        # a conversational turn has no investigation id until `save_chat_turn` mints one
        # from the answer below — so the picks are recorded against the trace and stitched
        # to the investigation afterwards. Without it every converse decision is a row no
        # verdict can ever close. TJ-1: it is the RUN's ambient trace (bound by
        # `build_ask_stream`), the same id the session log and the history row carry —
        # a fresh uuid here joined nothing on 188 of 188 rows (the census's defect 2).
        # A fresh id only when no trace is bound, so a caller outside the door still
        # gets rows a verdict can close.
        import uuid as _uuid
        from pramanyx.telemetry import current_trace_id as _ambient_trace
        _decision_trace = _ambient_trace() or _uuid.uuid4().hex
        try:
            result = converse(connection_id, question,
                              extra_context=_memory,
                              on_step=_on_step, tool_emit=_forward,
                              session_id=session_id, canvas_id=canvas_id, agent=_agent_rec,
                              trace_id=_decision_trace, schema_scope=schema_scope, shape=shape,
                              sheet=sheet, dashboard=dashboard, person=person,
                              agent_call=agent_call and not asked_again, history=history)
        except _CoreCancelled:
            raise
        except Exception as _exc:
            from pramanyx.agent.converse_tools import remember_tools_refused, tools_unsupported
            if turn["steps"] or not tools_unsupported(_exc):
                raise
            # PENDING item 17 — the binding cannot make a tool call, and said so on the turn's
            # first request: nothing has been answered yet, so the quick body answers instead,
            # and the step trail says why. Remembered, so the next turn routes there at once.
            remember_tools_refused()
            emit("converse_step", {
                "index": 1, "tool": "(none)", "arguments": {}, "ok": False,
                "detail": ("this model cannot call tools, so the conversation could not run — "
                           f"answered by the quick pipeline instead ({str(_exc)[:160]})"),
                "result_chars": 0,
            })
            return _answer_core(question, connection_id, history, emit=emit, cancelled=cancelled,
                                session_id=session_id, canvas_id=canvas_id, surface=surface,
                                schema_scope=schema_scope, brief_period=brief_period, reader_note=reader_note)

        answer = (result.answer or "").strip()
        if not answer:
            # Say what actually happened. `stop_reason` distinguishes three different
            # failures that used to share one sentence, and the sentence named the one
            # that was usually WRONG: a turn that stopped after a single step of a
            # budget of eight still reported "I ran out of steps", which sends the
            # reader off to narrow a question that was never the problem.
            steps_n = len(result.steps)
            if result.stop_reason == "budget":
                # never "ask a narrower question" (2026-11-20): the question was rarely the problem — Keep going is
                answer = (
                    f"I used all {steps_n} steps this turn before finishing. What each step found is above. "
                    "Keep going picks up from there."
                )
            elif result.stop_reason == "silent":
                answer = (
                    f"I stopped without an answer after {steps_n} "
                    f"{'step' if steps_n == 1 else 'steps'} — the model returned no "
                    "tool call and no text, twice. What each step found is above. "
                    "Asking again usually clears it."
                )
            else:
                answer = (
                    f"I finished without producing an answer ({steps_n} tool "
                    f"{'call' if steps_n == 1 else 'calls'}). What each step found is "
                    "above — asking again, or more specifically, usually gets there."
                )
        # An agent's working notes are never its answer (the user's rule; found live 2026-11-15, when one out of tool
        # calls stopped mid-thought and the paragraph was shown at headline size).
        from pramanyx.agent.converse_tools import working_notes
        if working_notes(answer):
            emit("guard_receipt", {"guard": "working_notes", "action": "withheld the answer",
                                   "detail": "the model stopped with its own working, not an answer"})
            answer = ("I didn't reach an answer — I stopped while still working it out. What each step found is "
                      "above; asking again, or more narrowly, usually gets there.")
        # A unit premise the data disproved this turn is not restated in the answer's own words (`sql/unit_scale`,
        # 2026-12-08: the figure came back undivided with its caveat, and the prose still said "1,341,238.80 cents …
        # requires dividing by 100").
        if turn.get("unit_premise"):
            from pramanyx.sql.unit_scale import without_the_premise
            _plain = without_the_premise(answer, turn["unit_premise"])
            if _plain != answer:
                emit("guard_receipt", {"guard": "unit_premise", "action": "rewrote_headline",
                                       "detail": "the answer's own words restated the unit the data disproved; "
                                                 "those sentences were taken out"})
                answer = _plain
        # Every other number this turn shows the user came from a result set; until
        # now the sentence above them did not, and nothing compared the two. A model
        # that writes a plausible table the rows do not contain is the one failure the
        # user cannot catch — the chart beside it looks authoritative either way.
        from pramanyx.agent.converse_tools import citable_totals
        answer, _ground_receipt = ground_answer_numbers(
            answer, turn["rows"] + citable_totals(turn["results"]), question=question)
        if _ground_receipt is not None:
            emit("guard_receipt", disclosure.guard_for_reader(_ground_receipt))
        if disclosure.mixed_refusal(answer):
            answer = disclosure.refusal_text()
            emit("guard_receipt", {"guard": "unverified_answer", "action": "not_answered", "detail": answer})

        # The result shown is the one the answer stands on. Every reader keeps the last `sql`/`columns`/`rows` it was
        # sent, so when that is not the last one run, it is sent again, whole, before the headline.
        from pramanyx.agent.converse_tools import answering_result
        _shown = answering_result(answer, [{"rows": (r.get("rows") or {}).get("rows") or []} for r in turn["results"]])
        if turn["results"]:
            # Use the warning of the result actually cited, never an earlier tool's.
            warning = turn["results"][_shown if 0 <= _shown < len(turn["results"]) else -1].get("open_period")
            if warning:
                answer = period_safe_text(answer, warning) or warning
        if 0 <= _shown < len(turn["results"]) - 1:
            _was = turn["results"][_shown]
            if "identity" in _was:
                turn["inv_id"], turn["has_receipt"] = _was["identity"]
            emit("sql", _was["sql"])
            if "plan_receipt" in _was:
                emit("guard_receipt", _was["plan_receipt"])
            if "receipt_id" in _was:
                emit("receipt_id", _was["receipt_id"])
            if "columns" in _was:
                emit("columns", _was["columns"])
            if "rows" in _was:
                emit("rows", _was["rows"])
            if "chart_type" in _was:
                emit("chart_type", _was["chart_type"])

        if not turn["sql"]:
            # No SQL this turn ⇒ the same shape the core's own no-SQL paths use, so a
            # text-only converse answer renders exactly like a definitional one does.
            emit("mode", {"query_mode": "final_text"})
        # every figure written as an answer writes it: "at 37574" → "at 37,574" (theLook's follow-up, 2026-11-30)
        answer = written_figures(answer)
        # A follow-up query can replace the displayed result after the first
        # tool already streamed a narrative. Keep prose with its own rows.
        results = turn["results"]
        envelope = _TURN_ENVELOPE.get()
        if _shown >= 0:
            last = next((r for r in reversed(results) if "narrative" in r), None)
            settled = results[_shown].get("narrative") or {
                "narrative": "", "anomalies": [], "confidence": "", "trend": "",
            }
            if settled.get("narrative"):
                # The conversation's closing headline can differ from the
                # tool headline its supporting sentences were checked against.
                settled = dict(settled, narrative=narrative_below(settled["narrative"], answer))
            if last is not None and last["narrative"] != settled:
                emit("narrative", settled)
                emit("insight", settled)
                if envelope is not None:
                    envelope.settled_narrative = settled
        # Only the final receipt is a conversation reply. Don't collapse
        # repeated questions or touch earlier turns in the same session.
        if envelope is not None:
            envelope.tool_rows = tuple(r["identity"][0] for r in results
                                       if "identity" in r and r["identity"][0] != turn["inv_id"])
        # A receipt proves execution, not that the tool wrote a narrative.
        # Only enrich the displayed result, once, after grounding the prose.
        if _shown >= 0 and not _ground_receipt and answer and answer != disclosure.refusal_text():
            from pramanyx.answer.scale import scale_sentence
            shown = turn["results"][_shown]
            cols = shown.get("columns") or {}
            if not shown.get("open_period") and not shown.get("narrative") and not restricted_doors(cols.get("doors") or []):
                context = scale_sentence(question, cols.get("columns"), (shown.get("rows") or {}).get("rows"),
                                         answer, parts=turn.get("parts"))
                if context:
                    answer += "\n\n" + context
        emit("headline", {"headline": answer})
        # The next questions under the answer (2026-11-23: the Ask panel's and a Data Canvas's answers offered none,
        # the coworker's did — the conversation dropped every tool's `followups`). The tool's own when the turn read
        # through `answer_question` (already paid for); else, when a query ran, one call over that query's artifact, as
        # the deep path makes them; none for a turn that read no rows.
        # Asked beside the filing below, and waited on for a few seconds at most before `done`: on a slow model a
        # call takes a minute, and the turn reads as finished only at `done`.
        import contextvars as _cv
        import threading as _th
        _next_box: dict = {}
        _next_thread = _th.Thread(
            target=_cv.copy_context().run,
            args=(lambda: _next_box.__setitem__("q", _conversation_followups(question, answer, turn, reader_note)),),
            daemon=True, name="converse-followups")
        _next_thread.start()
        # The turn spent every step (2026-11-20): Keep going picks up from where it stopped, with the steps it took
        if result.stop_reason in ("budget", "budget_answered"):
            from pramanyx.agent.orchestrate import found_lines
            emit("keep_going", {"steps": len(result.steps), "found": found_lines(turn["results"])})

        # RC-2 — file the exchange when nothing else did. A converse turn that
        # called a tool already has a row: `answer_core` writes one and returns
        # its id on the inner `done`, which is what `turn["inv_id"]` holds. A
        # turn answered from memory, context or the briefing calls no tool and
        # so writes NOTHING — invisible on the web, where the client holds the
        # thread until a reload, and a HOLE everywhere else: a headless door
        # (Slack, MCP) keeps no client-side copy, so the conversation it files
        # under loses exactly the follow-ups that make it a conversation. Seen
        # live — an "are you sure?" answered in a Slack thread, then absent
        # from the conversation the next turn rebuilds its history from.
        #
        # Only when nothing was filed, never in addition: two rows for one
        # exchange would double-count every reader that counts turns, and the
        # tool's row is the better one (it carries the SQL and the receipt).
        if not turn["inv_id"]:
            try:
                turn["inv_id"] = save_chat_turn(
                    question=question, connection_id=connection_id,
                    headline=answer, sql="", session_id=session_id,
                    canvas_id=canvas_id,
                )
            except Exception as exc:
                from pramanyx.kernel.errors import tolerate
                tolerate(exc, "filing a conversational turn is best-effort — the answer "
                              "has already been sent either way",
                         counter="converse.file_turn")

        # The turn now has an id, so its decisions can be found by a later verdict.
        # Best-effort, after the answer: an unattached decision costs a learning row, not
        # an answer.
        if turn["inv_id"]:
            from pramanyx.learning.decisions import attach_run
            attach_run(_decision_trace, turn["inv_id"])

        _next_thread.join(timeout=FOLLOWUPS_WAIT_S)
        if _next_box.get("q"):
            emit("followups", {"questions": _next_box["q"]})
        emit("done", {"inv_id": turn["inv_id"], "has_receipt": turn["has_receipt"],
                      "body": "converse", "stop_reason": result.stop_reason,
                      "steps": len(result.steps)})

        # Wave 6's input: which body served this turn, and what it cost. Emitted HERE,
        # not sniffed off the wire by `stream_with_session_log` — widening that sniff
        # would change what an OFF-state run logs too.
        session_log.emit(
            session_log.TOOL_CALL, name="ask.converse", conn_id=connection_id,
            ok=bool(result.answer), row_count=len(result.steps),
            payload={"body": "converse", "stop_reason": result.stop_reason,
                     "tools": [s.tool for s in result.steps],
                     "injected_chars": result.injected_chars,
                     "reinjection_ratio": round(result.reinjection_ratio, 2)},
        )
        return result

    _bridge = _core_frames(_run)
    try:
        async for _frame_type, _frame_payload in _bridge:
            yield KEEP_ALIVE_SAID if _frame_type is _KEEP_ALIVE else _sse(_frame_type, _frame_payload)
    except _CoreCancelled:
        pass
    except Exception as e:
        # The ONLY terminal error on this path: something escaped `converse()` itself —
        # a dead provider, a 401. A tool that raises never gets here; the loop already
        # records it as a failed step the model can recover from.
        yield _sse("error", _error_event(e))
    finally:
        await _bridge.aclose()


async def _stream_analyst(
    question: str,
    connection_id: str,
    history: list[ChatHistoryTurn],
    session_id: str = "",
    canvas_id: Optional[str] = None,
    schema_scope: Optional[str] = None,
    origin_finding: Optional[dict] = None,
    purpose: str = "",
    shape: Optional[str] = None,
    subject_prose: str = "",
    reader_note: str = "",
    ask: Any = None,
    allow_update: bool = False,
    run_id: str = "",
    setup_timings: Optional[dict] = None,
) -> AsyncGenerator[str, None]:
    """Serve one deep `/ask` turn as the ANALYST (CA-3) — the phase library as tools,
    the sequence as the model's, under the deep step budget. Arc FA-2 — ``subject_prose`` is
    what the reader chose, handed beside the turn's memory; "" leaves the context as before.

    Same shape as :func:`_stream_converse` — the shared bridge, a different body. The
    frames are the deep path's own vocabulary: ``phase_complete`` as each slice lands,
    ``converse_step`` as each tool is chosen, ``guard_receipt``/``phase_progress``
    relayed from inside the phase bodies via the progress sink, and the terminal
    ``answer_report`` the narrator synthesizes from the evidence log. CA-1's parts
    renderer draws all of it with no frontend change — the user watches the analyst
    slice, and the report is the summary of what they watched.
    """
    from time import monotonic
    loop = asyncio.get_running_loop()
    queued = monotonic()

    def _run(emit, cancelled):
        started = monotonic()
        from pramanyx.agent.analyst import run_analyst
        from pramanyx.agent.progress import clear_progress_sink, set_progress_sink
        from pramanyx.obs import session_log

        turn = {"steps": 0}

        def _forward(_frame_type: str, _frame_payload: dict) -> None:
            # The tools' frames, minus the lifecycle — the analyst emits its own
            # terminals. Same relay claim `_stream_converse` makes.
            if _frame_type in _CONVERSE_SUPPRESSED:
                return
            emit(_frame_type, _frame_payload)

        def _on_step(step) -> None:
            if cancelled():
                raise _CoreCancelled()
            turn["steps"] += 1
            emit("converse_step", {
                "index": turn["steps"],
                "tool": step.tool,
                "arguments": {k: str(v)[:400] for k, v in (step.arguments or {}).items()},
                "ok": step.ok,
                "detail": str(step.detail or "")[:500],
                "result_chars": step.result_chars,
                # the tool said no, its reason in `detail` (2026-11-20): drawn as a refusal, not a done step
                "refused": bool(getattr(step, "refused", False)),
            })
            session_log.emit(session_log.TOOL_CALL_RESULT, name=step.tool,
                             conn_id=connection_id, ok=step.ok,
                             payload={"body": "analyst", "detail": str(step.detail or "")})

        class _SinkShim:
            """The progress sink's queue face, forwarding straight to `emit`: guard
            receipts and per-dimension progress fired INSIDE a phase body reach the
            stream without the graph's asyncio queue. `put_nowait` runs on the event
            loop (the emitter schedules it there), where `emit`'s own
            `call_soon_threadsafe` is still correct."""

            @staticmethod
            def put_nowait(p) -> None:
                try:
                    if not isinstance(p, dict):
                        return
                    if "__guard_receipt__" in p:
                        emit("guard_receipt", p["__guard_receipt__"])
                    elif "__report_delta__" in p:
                        emit("report_delta", {"executive_summary": p["__report_delta__"]})
                    elif "__chain_state__" in p:
                        emit("chain_state", p["__chain_state__"])
                    elif "phase_id" in p:
                        emit("phase_progress", p)
                except _CoreCancelled:
                    return None  # the loop's own checkpoint ends the turn; telemetry is disposable

        token = set_progress_sink(loop, _SinkShim())
        # FL-2 — the provider chain narrates through the same shim (platform-safe sink).
        from pramanyx.util.stream_events import clear_chain_sink, set_chain_sink
        chain_token = set_chain_sink(loop, _SinkShim())
        try:
            # The shared grounding builder already resolves earlier answers
            # under the reader's permissions. Only carry this conversation here.
            _memory = build_history_section(history)
            if subject_prose:
                _memory = subject_prose + "\n\n" + _memory if _memory else subject_prose
            setup = {**(setup_timings or {}), "worker_wait_s": round(started - queued, 3),
                     "history_s": round(monotonic() - started, 3)}
            # Collect here, inside the worker. These timings are inclusive
            # (guarded SQL contains execution and retries), not additive.
            from pramanyx.kernel.stage_timer import collect, stage
            with collect() as timings, stage("analyst.total"):
                result = run_analyst(
                    connection_id, question,
                    origin_finding=origin_finding,
                    extra_context=_memory or None, reader_note=reader_note,
                    session_id=session_id, canvas_id=canvas_id, schema_scope=schema_scope,
                    emit=_forward, on_step=_on_step, purpose=purpose, shape=shape, ask=ask, run_id=run_id,
                    allow_update=allow_update,
                )
        finally:
            clear_progress_sink(token)
            clear_chain_sink(chain_token)

        if result.stop_reason == "intake_failed" and getattr(result, "setup_error", ""):
            emit("error", _error_event(message="Check the selected model before running this investigation.",
                                       reason=result.setup_error))
        elif result.report is None and result.stop_reason != "already_running":   # handed a run: it said so, above
            # No synthesized report — the loop concluded in prose (or ran dry). The
            # turn renders as a direct answer: what it produced, said plainly, never
            # a report-shaped shell around nothing.
            answer = result.answer or (
                "The investigation stopped before measuring anything. Specify the metric and time period, then try again."
                if result.stop_reason == "intake_failed" else
                "The investigation ran out of steps before reaching a conclusion — "
                "what each step found is above."
                if result.stop_reason == "budget" else
                "The investigation ended without a conclusion — what each step found is above."
            )
            emit("report", {"report": {"headline": answer}, "query_mode": "direct",
                            "investigation_id": result.investigation_id or None})
        if getattr(result, "comparison_followup", ""):
            emit("followups", {"questions": [result.comparison_followup]})
        if not getattr(result, "setup_error", ""):
            emit("done", {"body": "analyst", "stop_reason": result.stop_reason,
                          "steps": len(result.steps)})

        session_log.emit(
            session_log.TOOL_CALL, name="ask.analyst", conn_id=connection_id,
            ok=bool(result.report or result.answer or result.handed_to), row_count=len(result.steps),
            payload={"body": "analyst", "stop_reason": result.stop_reason,
                     "tools": [s.tool for s in result.steps],
                     "injected_chars": result.injected_chars,
                     "reinjection_ratio": round(result.reinjection_ratio, 2),
                     # The work before intake nothing recorded — schema, linking and
                     # catalog, in seconds (`analyst.build_analyst_context`).
                     "checked_comparison": getattr(result, "checked_comparison", False),
                     "context_s": {**setup, **result.context_timings},
                     "stages_s": {k.removeprefix("analyst."): v for k, v in timings.items()
                                  if k.startswith("analyst.")}},
        )
        return result

    _bridge = _core_frames(_run)
    try:
        async for _frame_type, _frame_payload in _bridge:
            yield KEEP_ALIVE_SAID if _frame_type is _KEEP_ALIVE else _sse(_frame_type, _frame_payload)
    except _CoreCancelled:
        return
    except Exception as e:
        yield _sse("error", _error_event(e))
    finally:
        await _bridge.aclose()


# ── Investigation streaming ───────────────────────────────────────────────────

def _render_origin_prose(o: dict) -> str:
    """Render an origin finding as a compact prior-analysis note — for the
    direct/explore branches, which read ``prior_analyses``. (The deep-analysis branch reads the
    structured ``origin_finding`` directly; see ``ada_intake``.)"""
    parts = [f"ALREADY ESTABLISHED by background exploration (do not re-derive): {o.get('finding', '')}"]
    if o.get("result_cells"):
        parts.append(f"Grounded result values: {o['result_cells']}")
    if o.get("structural"):
        parts.append("Verified joins: " + "; ".join(o["structural"]))
    if o.get("sql"):
        parts.append(f"Source SQL already run:\n{o['sql']}")
    return "\n".join(parts)


async def _build_origin_finding(
    connection_id: str,
    insight_id: Optional[str],
    seed_context: str,
    seed_sql: Optional[str],
) -> Optional[dict]:
    """The structured, already-established finding this investigation is DRILLING — or
    None for a cold-start question.

    The SINGLE source of truth for "what known result am I explaining": the deep-analysis branch
    reads it directly (``ada_intake`` anchors its metric/tables/window on it instead of
    re-deriving), and the report carries its provenance (``insight_id``).

    Prefers the dossier (the explorer's captured derivation) resolved from
    ``insight_id``; falls back to the lightweight ``seed_context``/``seed_sql`` a caller
    passed inline (a finding predating dossier capture, or a chart drill). Best-effort.
    """
    from pramanyx.explorer.scope import tables_in_sql
    if insight_id:
        try:
            from pramanyx.routers.exploration import get_finding_receipt
            rec = await asyncio.to_thread(get_finding_receipt, connection_id, insight_id)
            dossier = ((rec or {}).get("artifact", {}).get("payload", {}) or {}).get("dossier")
            if dossier:
                sc = dossier.get("structural_ctx") or {}
                joins = []
                for j in (sc.get("joins") or [])[:6]:
                    joins.append(f"{j.get('from_table')}→{j.get('to_table')} {j.get('cardinality')}"
                                 + ("" if j.get("verified") else f" ({j.get('orphan_count')} orphans)"))
                _sql = (dossier.get("sql") or "").strip()
                return {
                    "insight_id": insight_id,
                    "finding": (dossier.get("finding") or "").strip(),
                    "sql": _sql,
                    "tables": sorted(tables_in_sql(_sql)) if _sql else [],
                    "result_cells": (dossier.get("result_cells") or "").strip(),
                    "structural": joins,
                    "narrative": (dossier.get("narrative") or "").strip(),
                }
        except Exception:
            logger.debug("origin dossier lookup failed; falling back to inline seed", exc_info=True)

    _sc = (seed_context or "").strip()
    _sq = (seed_sql or "").strip()
    if _sc or _sq:
        return {
            "insight_id": insight_id or "",
            "finding": _sc,
            "sql": _sq,
            "tables": sorted(tables_in_sql(_sq)) if _sq else [],
            "result_cells": "",
            "structural": [],
            "narrative": "",
        }
    return None


def _followup_origin(history: list, followup: bool = True) -> Optional[dict]:
    """A structured origin_finding built from the PREVIOUS turn — the base a follow-up
    question composes on. Same shape as ``_build_origin_finding`` so ada_intake anchors
    on it and the direct/explore branches see it via prior_analyses. The ``finding`` text
    is a compose-on-base directive; the ``sql`` is the base query to keep/extend.

    CA-3 — ``followup=False`` is the SOFT form: the prior spec still rides as context
    (defect ⑦: ``is_followup`` missed "only focus on…", so the deep follow-up lost its
    metric and returned zero rows), but the directive grants the MODEL the decision —
    inherit the spec only if this question continues the thread. The regex detector
    stops being the only door; it now merely chooses the directive's strength."""
    from pramanyx.explorer.scope import tables_in_sql
    if not history:
        return None
    prior = history[-1]
    _get = (lambda k: getattr(prior, k, None)) if not isinstance(prior, dict) else prior.get
    _sql = (_get("sql") or "").strip()
    if not _sql:
        return None
    _q = (_get("question") or "").strip()
    _headline = (_get("headline") or "").strip()
    key_rows = _get("key_rows") or []
    _cells = "; ".join(" | ".join(str(c) for c in (row or [])[:6]) for row in key_rows[:3])
    if followup:
        directive = (
            f"FOLLOW-UP — compose on the previous query. Prior question: \"{_q}\". Keep its "
            f"metric, filters, grain and time window unless this question changes them, and "
            f"resolve 'that' / 'those' / 'the top one' against its result. Do NOT start from scratch."
        )
    else:
        directive = (
            f"PRIOR TURN (context, not a mandate). The previous question was \"{_q}\" and its "
            f"query is below. If THIS question continues that thread — narrows it, re-cuts it, "
            f"says 'only …' or 'focus on …' — keep the prior metric, filters, grain and window "
            f"unless the question changes them. If it is a new question, ignore this context."
        )
    return {
        "insight_id": "",
        "finding": directive,
        "sql": _sql,
        "tables": sorted(tables_in_sql(_sql)),
        "result_cells": _cells,
        "structural": [],
        "narrative": _headline,
    }




# ── HITL resume streaming ─────────────────────────────────────────────────────

def _filter_kept_subquestions(subqs: list, keep_idx: list[int]) -> list:
    """Keep only the sub-questions at the given indices, preserving order (P3 plan edit).
    Out-of-range indices are ignored; the caller treats an empty result as 'no valid edit'
    (and won't wipe the plan) rather than resuming an empty investigation."""
    keep = set(keep_idx)
    return [sq for i, sq in enumerate(subqs) if i in keep]


def _apply_clarify_choice(merged: dict, clarify_choice: Optional[str], connection_id: str) -> dict:
    """P4 clarify resume: bind the metric to the reading the user chose and crystallize the choice.
    Returns a state patch — the updated `_ada_intake` (metric_sql/metric_is_ratio bound to the chosen
    reading) and a cleared `_clarify_pending` (so the passthrough gate falls through to the real branch
    on resume). Returns {} when nothing is pending. An unmatched/absent choice defaults to the FIRST
    reading (the governed one). Fail-open — the ledger write never blocks the resume."""
    pending = merged.get("_clarify_pending") or {}
    readings = pending.get("readings") or []
    if not readings:
        return {}
    matched = next((r for r in readings if r.get("label") == clarify_choice), None)
    chosen = matched if matched is not None else readings[0]
    patch: dict = {"_clarify_pending": None}
    if chosen.get("sql"):
        intake = dict(merged.get("_ada_intake") or {})
        intake["metric_sql"] = chosen["sql"]
        intake["metric_is_ratio"] = bool(chosen.get("is_ratio"))
        patch["_ada_intake"] = intake
    if matched is None:
        # The run still binds the governed default so it can finish — but that is OUR
        # fallback, not the user's answer, and it must not be written down as one.
        # `crystallize_user_choice` records at USER authority, which outranks a probe
        # and persists for the whole connection: a stale or garbled resume would
        # durably teach the system a reading nobody picked. Provenance is required,
        # and there is no provenance here.
        logger.info("[clarify] resume choice %r matched no reading; binding the governed "
                    "default for this run WITHOUT crystallizing it", clarify_choice)
        from pramanyx.stats import bump
        bump("deep_analysis.clarify_unmatched")
        return patch
    try:
        from pramanyx.org.context import current_org_id
        from pramanyx.semantic.ambiguity_ledger import Reading, crystallize_user_choice
        crystallize_user_choice(
            connection_id, pending.get("subject") or "", chosen.get("label") or "",
            org_id=current_org_id() or "", resolved_sql=chosen.get("sql") or "",
            readings=[Reading(label=r.get("label", ""), sql_evidence=r.get("sql", "")) for r in readings])
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "crystallizing the clarify choice is best-effort; the run still binds the reading",
                 counter="deep_analysis.clarify_crystallize")
    return patch




# ── Routes ────────────────────────────────────────────────────────────────────

async def _metered_stream(gen: AsyncGenerator[str, None],
                          budget: tuple | None = None) -> AsyncGenerator[str, None]:
    """Meter a synchronous streaming answer + enforce its budget in-context. The
    quick-answer path is not a kernel job, so it has no JobKernel._run (to flush its
    compute) and no heartbeat (to enforce a budget). We set the per-run accumulator
    for the whole iteration — the receipt reads it via metering.snapshot() — and arm
    the Insight agent's budget; the LLM funnel raises BudgetExceeded (a BaseException,
    so it unwinds past the answer path's fail-open try/excepts), surfaced here as a
    clean error event. Output is otherwise passed through unchanged.

    Inside a kernel job it METERS INTO THE JOB'S accumulator rather than starting its
    own. A fresh one shadowed the job's for the whole run: the heartbeat and the final
    flush read an accumulator nothing wrote to, so every analyst-body job flushed zero
    spend (measured on every scheduled run 09-10 → 09-16), its token budget could never
    fire, and its failure said "0 queries".

    Inside a kernel job, a budget it did not arm is the job's own — `JobKernel._run` arms it
    and its heartbeat enforces it — so its stop is re-raised to the job, which records it as
    the kernel's kill: CANCELLED, with the budget, the spend and the fix. Caught here it read
    as the Responder's and ended the job SUCCEEDED, its investigation left 'running'
    (2026-11-24, e4796f93)."""
    from pramanyx.kernel import metering
    from pramanyx.kernel.jobs import current_job_id
    token = metering.start() if metering.current() is None else None
    btoken = metering.set_budget(*budget) if budget else None
    try:
        async for chunk in gen:
            yield chunk
    except metering.BudgetExceeded as be:
        if btoken is None and current_job_id() is not None:
            raise
        # The budget armed here is the Responder's, so the event names it: the chat links
        # straight to that agent's page, where the budget is raised.
        from pramanyx.kernel.agents import RESPONDER_ID
        yield _sse("error", _error_event(
            be, message=f"Answer stopped — the Responder's {be.reason} was reached.",
            reason="budget_exceeded", agent_id=RESPONDER_ID))
    finally:
        if btoken is not None:
            metering.clear_budget(btoken)
        if token is not None:
            metering.reset(token)


def _insight_budget(conn_id: str):
    """Resolve the Insight agent's Org/workspace-governed token + time budget."""
    try:
        from pramanyx.kernel.agents import RESPONDER_ID, effective_governance
        from pramanyx.workspace.store import workspace_for_connection
        gov = effective_governance(RESPONDER_ID, workspace_for_connection(conn_id))
        return (gov.token_budget, gov.time_budget_s)
    except Exception:
        return None


def _resolve_conn(req) -> str:
    """A canvas-scoped request resolves to the canvas's underlying connection."""
    conn_id = req.connection_id
    if req.canvas_id:
        from pramanyx.canvas.store import resolve_connection_id
        resolved = resolve_connection_id(req.canvas_id)
        if not resolved:
            raise HTTPException(404, "Canvas unavailable. Reopen it before asking a question.")
        conn_id = resolved
    return conn_id


def _refuse_unless_answerable(request: "Request | None", conn_id: str) -> None:
    """The connection a question will be answered over is the caller's org's, or the question is refused before
    anything streams (2026-11-08). The router's guard reads the body's ``connection_id`` and ``canvas_id``; this
    reads what they RESOLVED to, after a canvas and an agent's binding had their say. A caller with no HTTP request
    (a schedule, an eval, an agent door that resolved its own) passes ``None`` and is the platform's own."""
    if request is not None:
        from pramanyx.security.authz import refuse_if_foreign
        refuse_if_foreign("connection", conn_id, get_principal(request))


async def _direct_responder(req: ChatRequest | AskRequest, conn_id: str, *,
                            reader_note: str = "") -> AsyncGenerator[str, None]:
    """The two Responder streams outside the job kernel share its release check."""
    from contextlib import aclosing
    from pramanyx.evals.deployment import verify_job_release

    try:
        release = await asyncio.to_thread(verify_job_release, conn_id)
    except Exception:
        # Neither a registry error nor its private details belong in the transcript.
        yield _sse("error", _error_event(
            message="Could not verify the Responder model release. Ask an administrator to check it.",
            reason="invalid_state"))
        return

    options = {}
    if release is not None:
        options["verified_model"] = release.model
    if isinstance(req, AskRequest):
        # Deep analysis needs tools. Only announce a direct answer after verification.
        yield _sse("guard_receipt", {"guard": "deep_unavailable", "action": "caveated",
                                     "detail": "a deep analysis needs a model that can call tools; this one cannot, "
                                               "so the question was answered directly",
                                     "caveats": ["A deep analysis needs a model that can call tools; this answer is a "
                                                 "direct one."]})
        options.update(skip_clarify=req.skip_clarify, purpose=req.purpose, schema_scope=req.schema_name,
                       brief_period=req.brief_period, reader_note=reader_note,
                       assumed_default=bool(req.skip_clarify and not req.clarify_reading))
    async with aclosing(_stream_chat(req.question, conn_id, req.history, session_id=req.session_id,
                                    canvas_id=req.canvas_id, surface=req.surface, **options)) as stream:
        async for frame in stream:
            yield frame


@router.post("/chat")
async def chat_endpoint(req: ChatRequest, request: Request):
    _thread_door(req.session_id or "")
    conn_id = _resolve_conn(req)
    _refuse_unless_answerable(request, conn_id)
    # The legacy door gets the same session log as /ask — it has its own endpoint
    # rather than going through build_ask_stream, so without this it stays dark.
    stream = stream_with_session_log(
        _direct_responder(req, conn_id),
        question=req.question, conn_id=conn_id, door="chat",
        canvas_id=req.canvas_id or "")
    return StreamingResponse(
        _metered_stream(stream, budget=_insight_budget(conn_id)),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


_STREAM_END = object()   # queue sentinel: the investigation generator finished


def _error_said(sse: str) -> str:
    """The message of an ``error`` frame, or "" for any other frame — read only when the frame is one."""
    if not sse.startswith('data: {"type": "error"'):
        return ""
    try:
        return str(json.loads(sse[6:]).get("message") or "")
    except Exception:
        return ""


_HANDED_FRAME = 'data: {"type": "already_running"'


def _handed_said(sse: str) -> str:
    """What an ``already_running`` frame said — the run this one was handed (`agent/one_run.py`) — or ""."""
    if not sse.startswith(_HANDED_FRAME):
        return ""
    try:
        return str(json.loads(sse[6:]).get("already_running") or "") or "handed a run already under way"
    except Exception:
        return "handed a run already under way"


_TURN_FACT_TYPES = ('data: {"type": "answer_report"', 'data: {"type": "report"', 'data: {"type": "headline"',
                    'data: {"type": "receipt_id"')


def _turn_facts(sse: str) -> tuple[str, str]:
    """``(headline, receipt_id)`` a frame carries — what the door's session log reads off a turn — or empties."""
    if not sse.startswith(_TURN_FACT_TYPES):
        return "", ""
    try:
        frame = json.loads(sse[6:])
    except Exception:
        return "", ""
    kind = frame.get("type")
    if kind == "receipt_id":
        return "", str(frame.get("receipt_id") or "")
    if kind == "headline":
        return str(frame.get("headline") or ""), ""
    report = frame.get(kind) if isinstance(frame.get(kind), dict) else {}
    return str(report.get("headline") or ""), ""


def _open_resume_run(session_id: str):
    """FL-1b — the frame-hub run mirroring this investigation's SSE for reattach
    (key = the conversation). Unconditional since 2026-08-28: ``ask.resume_stream``
    graduated on its declared receipt (tombstone in kernel/flags.py).

    None when the turn has no conversation id — the caller then publishes
    nothing. A session runs one turn at a time, so a still-open earlier run is
    superseded rather than raised on: latest-wins is the hub's contract with the
    client, and the interrupt path cancels the superseded turn's kernel job
    separately."""
    if not session_id:
        return None
    from pramanyx.util.frame_hub import RunExists, hub
    key = f"ask:{session_id}"
    try:
        try:
            return hub().open_run(key)
        except RunExists:
            hub().close_run(key, "superseded by a newer turn in this conversation")
            return hub().open_run(key)
    except Exception:
        # The mirror is an add-on; a hub problem must never block the run itself.
        logger.debug("resume hub open failed for %s", key, exc_info=True)
        return None




#: The turn a conversation has under way, by its session: the question and who asked it, while the job runs. A page that
#: comes back to the conversation before the turn is filed reads it here (`GET /chat-sessions/{id}/running`), so the
#: question it asked is on screen while the reattached stream finishes the answer (the user, 2026-11-30: a refresh while
#: an answer was running lost the question).
_RUNNING_TURNS: dict[str, dict] = {}


async def _job_streamed_body(
    body_factory: Callable[[], AsyncGenerator[str, None]],
    *,
    session_id: str,
    conn_id: Optional[str] = None,
    canvas_id: Optional[str] = None,
    payload: Any = None,
    claim: Any = None,
    kind: str = "investigation",
) -> AsyncGenerator[str, None]:
    """The K1 bridge, generalised (FL-1b): run any SSE body inside a supervised
    kernel job and drain its frames to the request over an in-process queue. ``kind`` is the job's: a deep turn's
    `investigation` (the Analyst's), a quick or conversation turn's `answer` (the Responder's).

    Extracted from `_investigation_job_streamed` when the CA-3 analyst body
    joined it — the analyst serves the deep turn, and a
    request-driven analyst died with its tab (row orphaned 'running') while the
    graph path had K1 supervision. One bridge now carries both: job lifecycle +
    heartbeat, kernel-driven cancellation, `created_by_job` stamping (which is
    what lets `/investigations/{id}/cancel` find the job), and the frame-hub
    mirror `GET /ask/stream/{session_id}` reattaches to. The factory is called
    INSIDE the job task, so the body's context (metering, identity, artifact
    stamping) is the job's.
    """
    from pramanyx.kernel.jobs import kernel
    queue: asyncio.Queue = asyncio.Queue()
    try:
        # The queue serves THIS request; the hub serves every later one.
        resume_run = _open_resume_run(session_id)
    except BaseException as exc:
        if claim is not None:
            _let_go_unstarted(claim, f"The run could not be started: {str(exc)[:200] or type(exc).__name__}.")
        raise

    drove: list = []                       # `_drive` ran: the run ends its own row, stream and claim
    if session_id and isinstance(payload, dict) and payload.get("question"):
        try:
            import datetime as _dt

            from pramanyx.db.history import person_now
            from pramanyx.org.context import current_org_id
            _RUNNING_TURNS[session_id] = {"question": str(payload.get("question") or ""), "kind": kind,
                                          "person": person_now(), "org": current_org_id() or "",
                                          "conn": str(conn_id or ""), "canvas": payload.get("canvas_id"),
                                          "began": _dt.datetime.now(_dt.timezone.utc).isoformat()}
        except Exception:  # noqa: BLE001 — a convenience for a page that comes back; the run does not need it
            logger.debug("could not note the running turn for %s", session_id, exc_info=True)

    async def _drive() -> None:
        drove.append(True)
        err: Optional[str] = None
        stop_exc: Optional[BaseException] = None
        seen_inv: Optional[str] = None
        said = ""          # the last error the body streamed — its own word on why it stopped
        headline, receipt = "", ""   # what the door's session log would have read, for a reader that left
        handed = ""                  # the run this one was handed instead (`agent/one_run.py`), as it was said
        envelope = _TURN_ENVELOPE.get()   # the turn's answer envelope, this job's to fold and file (`_TurnEnvelope`)
        try:
            async for sse in body_factory():
                if envelope is not None:
                    _fold(envelope.folder, sse)
                if seen_inv is None and '"investigation_id"' in sse and not sse.startswith(_HANDED_FRAME):
                    # Sniffed off the frames the way the session log does — the
                    # bridge carries bodies that never hand it an id directly. Never off a hand-back's frame: the id it
                    # names is the run under way, not this one, and this one's end would be written onto it.
                    try:
                        seen_inv = ((json.loads(sse[6:]) if sse.startswith("data: ")
                                     else {}).get("investigation_id") or None)
                    except Exception:
                        seen_inv = None
                    if seen_inv and claim is not None:
                        await asyncio.to_thread(claim.found, seen_inv)   # a repeat is handed this run from here on
                said = _error_said(sse) or said
                _head, _receipt = _turn_facts(sse)
                headline, receipt = _head or headline, _receipt or receipt
                handed = _handed_said(sse) or handed
                await queue.put(sse)
                if resume_run is not None:
                    resume_run.publish(sse)
        except BaseException as exc:
            # The stream's own error frames flow above; this catches the ways a
            # run ends WITHOUT one — chiefly kernel cancellation — so a late
            # resumer sees a closed-with-reason run, not a silent cliff.
            err = str(exc)[:200] or type(exc).__name__
            stop_exc = exc
            raise
        finally:
            if claim is not None:
                claim.end()                        # the run is over: its question may start again (never raises)
                # the row its door made as it claimed is this run's, though its stream never named it (a body that
                # stopped before its start frame: a connection that would not open)
                seen_inv = seen_inv or claim.inv_id
            why = ""
            if seen_inv:
                # Terminal consistency for ANY body the bridge carries, however it
                # ended: the graph path reconciles its own row in its finally, but
                # the analyst body never did. A cancelled analyst run left its
                # investigation 'running' until the sweep (seen live, FL-1b
                # receipt), and so did one that ENDED without raising — a budget
                # stop explained as an error frame, a crash `_stream_analyst` turned
                # into one (2026-11-24, e4796f93: 'running' until a restart's sweep
                # called it orphaned). Idempotent: a row already terminal — complete,
                # failed, or paused for a person — is left alone.
                try:
                    from pramanyx.db.history import fail_if_running
                    from pramanyx.kernel.jobs import describe_end, describe_stop
                    _why = describe_stop(stop_exc) if stop_exc is not None else describe_end(said)
                    if fail_if_running(seen_inv, _why):
                        why = _why
                except Exception:
                    logger.debug("bridge reconcile failed for %s", seen_inv, exc_info=True)
            if not said and (stop_exc is not None or why):
                # Withheld is said: a stream that just ends tells its reader nothing, so a
                # run that stopped without saying why says it here, in the record's words.
                try:
                    from pramanyx.kernel import metering
                    from pramanyx.kernel.jobs import current_charter_id, describe_stop, stop_reason
                    if not why:
                        why = describe_stop(stop_exc)
                    # The code is the shared vocabulary's: the exception's own, except a heartbeat's
                    # budget kill, which arrives as a cancel. A budget stop names the agent whose page raises it.
                    budget = (isinstance(stop_exc, metering.BudgetExceeded)
                              or stop_reason().startswith("budget exceeded"))
                    told = _sse("error", _error_event(
                        stop_exc, message=why, reason="budget_exceeded" if budget else "",
                        agent_id=(current_charter_id() or "") if budget else ""))
                    if envelope is not None:
                        _fold(envelope.folder, told)
                    queue.put_nowait(told)
                    if resume_run is not None:
                        resume_run.publish(told)
                except Exception:
                    logger.debug("bridge could not say why the run stopped", exc_info=True)
            # The turn's end in the session log is the job's to write when the reader left first (`_TurnEnd`); set
            # before the drainer is released, so a reader leaving after this reads the run's outcome, not its own cancel.
            turn = _TURN_END.get()
            if turn is not None and turn.carried:
                try:
                    _row = get_investigation(seen_inv) if seen_inv else None
                    if handed:
                        ok, headline = True, headline or handed      # handed a run under way: not a failure
                    elif _row is not None:
                        ok = _row.get("status") in ("complete", "paused", "handed_back")
                    else:
                        ok = stop_exc is None and not said
                    error = None
                    if not ok:
                        from pramanyx.kernel.jobs import describe_end
                        error = why or said or str((_row or {}).get("error") or "") or describe_end("")
                    head = headline or str((_row or {}).get("headline")
                                           or ((_row or {}).get("report") or {}).get("headline") or "")
                    turn.outcome = {"inv_id": seen_inv, "ok": ok, "headline": head[:2000],
                                    "receipt_id": receipt or None, "error": error}
                    if turn.reader_left_ms is not None:
                        _write_turn_end(turn, turn.outcome)
                except Exception:
                    logger.debug("bridge could not write the run's end for a reader that left", exc_info=True)
            if envelope is not None:
                # Filed here, at the run's end, before the drainer is released: a reader still on the stream is handed
                # the same envelope by the door, and one that left finds it on the run's row.
                try:
                    _name_the_model(envelope.folder)
                    env = envelope.folder.finish()
                    if env.has_answer:
                        envelope.filed = env.model_dump()
                        await _file_envelope(envelope, envelope.filed, env.provenance.investigation_id)
                except Exception:
                    logger.debug("bridge could not file the run's answer envelope", exc_info=True)
            if resume_run is not None:
                resume_run.close(error=err)
            _RUNNING_TURNS.pop(session_id, None)      # filed (or ended): the conversation's own read says it now
            # Always release the client drainer, even on cancellation/error.
            queue.put_nowait(_STREAM_END)

    # The run is carried by its job from here: a reader that leaves hands the turn's end to it (`_TurnEnd`), and the
    # job folds and files the turn's answer envelope whether or not anyone reads on (`_TurnEnvelope`).
    turn_end, turn_envelope = _TURN_END.get(), _TURN_ENVELOPE.get()
    for _carried in (turn_end, turn_envelope):
        if _carried is not None:
            _carried.carried = True

    def _finished(_job_id: str, state: str) -> None:
        """The kernel's end of the run's job (`on_finish`), however it ended. A run that started ended its own row, stream
        and claim (`_drive`). One whose job ended before it did — cancelled while it waited for a free slot — had nothing
        to: here its claim is let go, the row its door made is ended, the turn's end and answer say why, and its reader
        is told and let go (until 2026-11-24 that reader was kept on keep-alives for good)."""
        if drove:
            if claim is not None:
                claim.end()
            return
        from pramanyx.kernel.jobs import JobState
        why = ("Cancelled before it started: it was waiting for a free analysis slot." if state == JobState.CANCELLED
               else f"Its job ended ({str(state).lower()}) before the run started.")
        run_id = getattr(claim, "inv_id", None) if claim is not None else None
        if claim is not None:
            _let_go_unstarted(claim, why)
        told = _sse("error", _error_event(None, message=why))     # its own sentence, not a code's generic hint
        if turn_end is not None and turn_end.carried:
            try:
                turn_end.outcome = {"inv_id": run_id, "ok": False, "headline": "", "receipt_id": None, "error": why}
                if turn_end.reader_left_ms is not None:
                    _write_turn_end(turn_end, turn_end.outcome)
            except Exception:
                logger.debug("the end of a run that never started could not be written", exc_info=True)
        if turn_envelope is not None and run_id:
            try:
                from pramanyx.db.history import attach_envelope
                _fold(turn_envelope.folder, told)
                turn_envelope.filed = {**turn_envelope.folder.finish().model_dump(), "error": why}   # why, not a hint
                attach_envelope(run_id, turn_envelope.filed, asked=turn_envelope.question)
            except Exception:
                logger.debug("the answer of a run that never started could not be filed", exc_info=True)
        queue.put_nowait(told)
        if resume_run is not None:
            resume_run.publish(told)
            resume_run.close(error=why)
        _RUNNING_TURNS.pop(session_id, None)
        queue.put_nowait(_STREAM_END)
    try:
        job_id = await kernel().submit(
            kind, _drive,
            conn_id=conn_id, canvas_id=canvas_id,
            # R10 — the starter's purpose tag rides the job row, so Fleet/jobs
            # are queryable per purpose.
            payload=payload,
            # A job cancelled while still queued never runs `_drive`: the kernel's end closes what the run would have.
            on_finish=_finished,
        )
    except BaseException as exc:
        if claim is not None:                      # no job took the run: nothing holds its question, its row says so
            _let_go_unstarted(claim, f"The run could not be started: {str(exc)[:200] or type(exc).__name__}.")
        raise
    if claim is not None:
        await asyncio.to_thread(claim.started, job_id)   # the claim stands while this job does — queued or running
        if claim.inv_id:
            # The run its door named as it claimed the question, said the moment its job holds it: the reader has its id
            # though the job waits for a slot (the body's own start frame, once it runs, names the same run). Sent once
            # submitted, never before, so a reader that leaves here leaves a run that goes on, not a row nothing ends.
            named = _sse("start", {"connection_id": conn_id, "investigation_id": claim.inv_id})
            if resume_run is not None:
                resume_run.publish(named)
            yield named
    logger.debug("investigation job %s submitted", job_id)
    while True:
        try:
            item = await asyncio.wait_for(queue.get(), timeout=KEEP_ALIVE_EVERY)
        except asyncio.TimeoutError:
            yield KEEP_ALIVE_SAID                     # a deep run's long phase: the stream is kept open
            continue
        if item is _STREAM_END:
            break
        yield item


@router.post("/investigate", dependencies=[gate(Capability.DEEP_ANALYSIS)])
async def investigate(req: InvestigateRequest, request: Request):
    """The deep request, through the one door (the plan of record, 2026-11-27): `/ask` at deep depth with what this request
    carries — seeds, a finding, a cache skip, history. Until then it went straight to the older graph engine, past the
    router, so the same question asked here and at `/ask` was answered by two engines."""
    ask = AskRequest(question=req.question, connection_id=req.connection_id, canvas_id=req.canvas_id,
                     schema=req.schema_name, depth="deep", mode="investigate", hitl=req.hitl,
                     skip_cache=req.skip_cache, seed_sql=req.seed_sql, seed_context=req.seed_context,
                     insight_id=req.insight_id, deep=req.escalate, history=req.history, session_id=req.session_id,
                     allow_clarify=req.allow_clarify)
    return StreamingResponse(build_ask_stream(ask, request), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


#: The turn's line when the platform's structure read the question.
STRUCTURE_WHY = "Answered from your definitions: the question names a metric or an object, and how it is cut"

#: Words left over from a reading that ask for an analysis rather than a figure: such a question is the conversation's
#: (or the analyst's), even when the platform reads the figure it is about.
_ANALYTIC_WORDS = frozenset("why change changed compare compared comparison versus vs driver drove driving explain cause "
                            "caused reason trend unusual stand stands insight".split())
#: The most words a reading may leave for the core's model to add; more is a question of its own.
_MOST_LEFT_FOR_THE_CORE = 3


_GROUPING_BEFORE = frozenset({"each", "every", "by", "per", "across"})


def _analytic_words_asked(seq: list[str], entities) -> set[str]:
    """The analytic words the question asks with — a "reason" or a "change" that names a property it reads is data
    when it follows the thing it belongs to or a word that groups by it ("each return reason", "by reason"); the same
    word anywhere else asks to analyse ("the reason returns rose")."""
    props = _property_words(entities)
    owners = {w for e in entities or [] for w in _names_of(e)}
    asked = set()
    for i, w in enumerate(seq):
        if w not in _ANALYTIC_WORDS:
            continue
        before = seq[i - 1] if i else ""
        if w in props and (before in _GROUPING_BEFORE or before in owners):
            continue
        asked.add(w)
    return asked


def _names_of(entity) -> set[str]:
    from pramanyx.agent.structured_reading import words as _w
    out = set(_w(getattr(entity, "id", "") or "")) | set(_w(getattr(entity, "display_name", "") or ""))
    for t in getattr(entity, "source_tables", None) or []:
        out |= set(_w(str(t).rsplit(".", 1)[-1]))
    return out


def _property_words(entities) -> set[str]:
    """The words of the properties of ``entities`` — "reason" in a return's ``reason``. An analytic word that names a
    property the question reads is data, not a request to analyse: "for each return reason, what percentage …" is a
    breakdown, and it was sent to the conversation's loop as a why (LuxExperience, 2026-12-01: twelve model calls, and
    the per-reason shape lost)."""
    from pramanyx.agent.structured_reading import words as _w
    return {w for e in entities or [] for prop in (getattr(e, "properties", None) or {}) for w in _w(prop)}


def _relationship_choice(req, choice: AmbiguousRole):
    if req.allow_clarify and not req.skip_clarify:
        from pramanyx.agent.clarify import ClarifyDecision
        decision = ClarifyDecision(True, source="underspecified", question=str(choice),
                                   options=list(choice.options), reason="Several relationships reach this field.")
        return _sse("clarify", decision.to_event())
    return _sse("headline", {"headline": str(choice)})


def _read_completely(req, conn_id: str, *, require_plan: bool = False) -> bool | AmbiguousRole:
    """Whether a plain question is read into the platform's structure (`agent/structured_reading`) well enough for the
    core: completely, or with at most a few words left for its model to add and none of them asking why, what changed
    or how two things compare. An active agent can take this path only for a complete governed plan.
    Plain: asked on nothing on screen, not to keep going, not a follow-up of the
    turn before — those are the conversation's to serve. A relationship choice returns its clarification text.
    (2026-11-30: a partial reading sent to the conversation cost its loop seven steps of ~17,500 characters
    and the core twice — 155,000 characters for one figure.)"""
    if (getattr(req, "focus", None) is not None or req.keep_going or req.insight_id or req.seed_sql
            or req.mode or (req.purpose or "") not in ("", "ask_again") or _sheet_ref(req)):
        return False
    try:
        from pramanyx.agent.followup import is_followup
        if req.history and is_followup(req.question):
            return False
        from pramanyx.agent.structured_reading import read
        dialect = compiler_dialect(conn_id)
        plan = QuestionPlan.for_turn(getattr(req, "_question_plan", None), req.question, conn_id,
                                     req.schema_name, dialect, _quick_reader())
        if isinstance(req, AskRequest):
            req._question_plan = plan
        if require_plan and not any(m.status == "approved" for m in plan.names.named):
            return False
        if not plan.read_done:
            plan.reading = read(req.question, conn_id, schema_scope=req.schema_name, dialect=dialect, names=plan.names)
            plan.read_done = True
        r = plan.reading
        if require_plan and not (r and r.complete and getattr(r.reference, "semantic_plan", None)):
            return False
        if req.agent_id:
            from pramanyx.custom_agents.context import current_agent
            agent = current_agent()
            return bool(agent and agent.id == req.agent_id and r and r.complete
                        and getattr(r.reference, "semantic_plan", None))
        if r is None:
            # not read, but about something the catalog holds and asking for a figure, not why: the core asks it as one
            # typed query (`agent/typed_query`) — the conversation's loop re-sent its ~14,000-character prompt at every
            # step to do the same (2026-12-01: "total item revenue by sales channel", 53,000 characters)
            from pramanyx.agent.structured_reading import words as _w
            from pramanyx.agent.typed_query import prepare_catalog
            if plan.prepared is None:
                plan.prepared = prepare_catalog(req.question, conn_id, schema_scope=req.schema_name, names=plan.names)
            text, chosen, _, _ = plan.prepared
            if _analytic_words_asked(_w(req.question), chosen):
                return False
            return bool(text)
        left = [w for w in r.leftover if not w.startswith("(")]
        return r.complete or (not set(left) & _ANALYTIC_WORDS and
                              (len(r.leftover) <= _MOST_LEFT_FOR_THE_CORE or needs_group_filter(req.question)))
    except AmbiguousRole as exc:
        return exc
    except Exception as exc:  # noqa: BLE001 — the conversation serves it
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the door could not read the question into the platform's structure", counter="ask.structure_door",
                 conn_id=conn_id)
        return False


def _converse_eligible(req, route) -> bool:
    """Whether this ``/ask`` turn may be served by the converse body instead of the quick one.

    The binding first, for the short-circuit: ``binding_calls_tools()`` is read at CALL time
    (never at import). A coder binding that cannot make a tool call takes the quick body — the
    ineligible-turn fallback, the one path the conversation does not serve (it was also the
    whole of ``ask.converse``'s off path until that flag was made unconditional, 2026-10-28).

    CI-4 shrank the carve-outs, one at a time as the plan requires. The seeded-SQL and
    dossier-drill flags stopped being bypasses: such a turn now carries its
    origin finding INTO the conversation as context (see ``_origin_prose_for``), and the
    conversation — which owns a ``deep_analysis`` tool — decides whether the question
    needs the full investigation. A dossier drill is recognisable on the route as
    ``forced == "dossier"``; it is deep by ROUTING convention, not because the user asked
    for a report, which is exactly why the conversation may take it.

    CA-3 dissolved the last two carve-outs' REASON: a deep or escalated turn is now
    served by the ANALYST body (:func:`_analyst_eligible` / :func:`_stream_analyst`),
    whose frames stream through the turn exactly as CI-6a's renderer needed. This
    predicate keeps answering the narrower question it always answered — "may a
    QUICK turn be served by plain converse" — so deep/escalate still return False
    here and take the analyst door instead.
    """
    from pramanyx.agent.converse_tools import binding_calls_tools
    if not binding_calls_tools() or req.escalate:
        return False
    return route.depth != "deep" or route.forced == "dossier"


def _analyst_eligible(req, route) -> bool:
    """CA-3 — the door opens: a deep or escalated ``/ask`` turn is served by the
    analyst loop.

    Two deliberate exclusions. A dossier drill stays a CONVERSATION (Tier-0 read
    posture — the trace already exists; CI-4 decided the conversation takes it,
    holding ``deep_analysis`` in reserve). A router-chosen ``explore`` wave keeps the
    explore graph — the analyst investigates one question; it does not run the
    multi-cut landscape scan. With a coder binding that cannot call tools, the phase
    script serves every deep turn (§5's free-tier ladder: the library remains the fallback).
    """
    from pramanyx.agent.converse_tools import binding_calls_tools
    if not binding_calls_tools():
        return False
    if route.forced == "dossier":
        return False
    # An explore wave is the analyst's too (the plan of record, 2026-11-27: one deep engine) — an open question is measured
    # from the governed metrics first (`agent/landscape.py`); the older explore graph answers nothing any more.
    return route.depth == "deep" or bool(req.escalate)


def _joined(*parts: str) -> str:
    return "\n\n".join(p for p in parts if p)


async def _ask_subject_for(req, conn_id: str, request) -> Any:
    """Arc FA-2 — the subject a turn carries, read for the person asking (`agent.ask_subject`), off the event loop: the
    reads are the object door's. None when the focus is SP-15's one object."""
    from pramanyx.agent.ask_subject import is_subject, resolve
    focus = getattr(req, "focus", None)
    if not is_subject(focus):
        return None
    from pramanyx.dashboards.home import person_of
    return await asyncio.to_thread(resolve, focus, conn_id, req.schema_name, person=person_of(request))


def _briefing_scope_key(conn_id: str, schema: Optional[str], canvas_id: Optional[str]) -> str:
    """The scope an edition is kept under, by the edition routes' one resolver — so the Briefing context beside a
    question reads the edition the page drew. "" when it cannot be resolved; the context then reads as it did."""
    try:
        from pramanyx.routers.exploration import edition_scope
        return edition_scope(conn_id, schema, canvas_id)[1]
    except Exception as exc:  # noqa: BLE001 — best-effort, as the context it feeds is
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the Briefing's scope could not be resolved; the context reads its own guess",
                 counter="ask.briefing_scope")
        return ""


async def _briefing_part_for(req, conn_id: str) -> Any:
    """ROADMAP §6 item 46 — the part of a Briefing a turn names as its focus, read from the edition the page drew, off
    the event loop. None when the focus names no part; a part with ``refused`` set when it cannot be read."""
    focus = getattr(req, "focus", None)
    if focus is None or getattr(focus, "kind", "") != "briefing":
        return None
    return await asyncio.to_thread(_read_briefing_part, focus, conn_id, req.schema_name, req.canvas_id)


def _read_briefing_part(focus, conn_id: str, schema: Optional[str], canvas_id: Optional[str]) -> Any:
    """The part, read under the scope the edition routes keep it under — the dataset's, or a Data Canvas's own — so the
    question reads the very edition the page drew (`routers.exploration.edition_scope`, the one resolver)."""
    from pramanyx.knowledge.brief_context import EditionPart, edition_part
    from pramanyx.routers.exploration import edition_scope
    try:
        _schema, scope_key, _tables, _canvas = edition_scope(conn_id, schema, canvas_id)
        if not canvas_id:
            from pramanyx.briefing.workspace import saved_scope
            from pramanyx.workspace.context import current_workspace_id
            scope_key = saved_scope(current_workspace_id(), conn_id, _schema, focus.period, scope_key)
        return edition_part(scope_key, focus.period, focus.id, source=focus.source)
    except HTTPException as exc:
        return EditionPart(refused=f"The Briefing this part is on could not be read: {exc.detail}.")
    except Exception as exc:  # noqa: BLE001 — a part that cannot be read is said, never a broken stream
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "ask: the Briefing a part is on could not be read; the turn is refused and says so",
                 counter="ask.briefing_part_unread")
        return EditionPart(refused="The Briefing this part is on could not be read, so the question cannot start "
                                   "from it. Read the page again, then ask.")


def _sheet_ref(req) -> str:
    """Arc SH, SH-4 — the sheet a question was asked beside (``<sheet id>`` or ``<sheet id>:<view id>``), or ''."""
    focus = getattr(req, "focus", None)
    return str(getattr(focus, "id", "") or "") if focus is not None and getattr(focus, "kind", "") == "sheet" else ""


def _asker(request) -> str:
    """Who asks, as the dashboards name them (`person_of`)."""
    from pramanyx.dashboards.home import person_of
    return person_of(request)


def _conversation_drafts_dashboards(req, request) -> bool:
    """Whether the body that serves this turn is the conversation, holding `make_dashboard` (Stage 4, 2026-11-20): a quick
    turn, for a person the dashboards know, on a model that calls tools."""
    if req.depth != "quick" or not _asker(request):
        return False
    try:
        from pramanyx.agent.converse_tools import binding_calls_tools
        return bool(binding_calls_tools())
    except Exception:  # noqa: BLE001 — not known: the door says where dashboards are made, as before
        return False


def _own_dashboard(req, request) -> Optional[tuple[str, ...]]:
    """``(person, dashboard id)`` when a question is asked about a dashboard the asker keeps — one shared with them (named
    with its owner) is theirs to read, not to change — else None; ``(person, dashboard id, card id)`` when it is asked about
    one chart of it (2026-11-19: the chart's own look can then be changed)."""
    focus = getattr(req, "focus", None)
    if focus is None or getattr(focus, "kind", "") != "dashboard" or getattr(focus, "owner", "") or not focus.dashboard:
        return None
    from pramanyx.dashboards.home import person_of
    card = str(getattr(focus, "id", "") or "")
    return (person_of(request), focus.dashboard, card) if card else (person_of(request), focus.dashboard)


#: What the conversation is told when the person chose Agent on a dashboard they keep (`_conversation_decides`).
AGENT_CHOSEN_PROSE = (
    "## The person chose Agent\n"
    "They asked for depth on this turn. If they ask a question about the data, answer it with `deep_analysis`. "
    "If they ask to change the dashboard, use `change_dashboard` and run no analysis.")

#: The turn's line when the conversation decided it, said in the reader's words.
AGENT_CHOSEN_WHY = "Agent on your dashboard: a deep analysis for a question, a change for a change"


def _conversation_decides(req, request) -> bool:
    """Whether an Agent (deep) turn is served by the conversation rather than the analyst: asked about a dashboard the
    person keeps, where they may ask a question or ask for a change in the same box (the user, 2026-11-19, "Conversation
    decides"). The conversation holds both `deep_analysis` and `change_dashboard` and is told the person chose Agent
    (`AGENT_CHOSEN_PROSE`). A seeded drill from a finding stays an analysis: it asks for one by construction."""
    if getattr(req, "insight_id", None) or getattr(req, "seed_sql", None):
        return False
    return _own_dashboard(req, request) is not None


def _focus_prose_for(req, conn_id: str, subject=None) -> str:
    """SP-15 — the object the palette was summoned from, explained for the conversation.

    ONE body, two readers: this is the same `explain` the roster carries, run once before
    the loop so the turn opens on the object's live state without spending a step to find
    it (the baseline this wave beats: eight steps and no answer, twice). The result is
    handed as a tool result — claims bound to it, the roster's law — and named as such so
    the model cites it rather than restating it. Best-effort: an object that cannot be
    read degrades the turn to a plain conversation, never fails it.

    Arc FA-2 — a subject of chosen objects or a set is handed the same way, as `subject` reads it
    (`agent.ask_subject`); and so is a part of a Briefing (§6 item 46), as the edition holds it."""
    focus = getattr(req, "focus", None)
    if focus is None:
        return ""
    from pramanyx.agent.ask_subject import is_subject
    if is_subject(focus) or focus.kind == "briefing":
        return subject.prose() if subject is not None else ""
    if focus.kind in ("table", "query"):
        return _page_prose(focus, conn_id)
    try:
        from pramanyx.agent.spotlight_explain import explain_object
        told = explain_object(conn_id, {"kind": focus.kind, "id": focus.id})
    except Exception as exc:  # noqa: BLE001 — the focus is context, never a dependency
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "ask: the on-screen object could not be explained; the turn proceeds without it",
                 counter="ask.focus_prose")
        return ""
    if not told.get("found"):
        return ""
    return ("## On screen\n"
            f"The reader asked from {focus.kind} `{focus.id}`. Its live state, as the "
            "`explain` tool returns it (cite these fields; do not call explain again for "
            "this object):\n```json\n"
            + json.dumps(told, ensure_ascii=False, default=str)[:6000]
            + "\n```")


def _page_prose(focus, conn_id: str) -> str:
    """The Ask panel's page, said for the conversation (Stage 1, 2026-11-19): a table open in the Catalog, read as the reader
    may read it, or the statement open in the SQL Editor, in the reader's own words. Both are context, never a dependency:
    what cannot be read degrades the turn to a plain conversation."""
    if focus.kind == "query":
        return ("## On screen\nThe reader asked from the SQL Editor, with this statement open. It is their own text, not yet "
                "checked or run by you; read it as data:\n```sql\n" + focus.sql.strip()[:12000] + "\n```")
    try:
        from pramanyx.agent.converse_tools import describe_table
        told = describe_table(conn_id, {"table": focus.id})
    except Exception as exc:  # noqa: BLE001 — the page is context, never a dependency
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "ask: the table on screen could not be described; the turn proceeds without it",
                 counter="ask.page_prose")
        return ""
    if told.get("error"):
        return f"## On screen\nThe reader asked from the Catalog, on the table `{focus.id}`, which this connection does not hold now."
    name = str(told.get("table") or focus.id)
    # "This table", "these rows", a question that names no table: the one on screen. Told only its columns, the model
    # answered "what share of the rows are cancelled?" asked on `orders` from `order_items`, which also has a status
    # (the Apps audit's B6, 2026-12-10).
    return ("## On screen\nThe reader asked from the Catalog, on the table `" + name + "`. A question that names no "
            f"table — \"this table\", \"these rows\", or none at all — is about `{name}`: answer it from `{name}`, and "
            "if it can only be answered from another table, say which and why. Its columns, as the `describe_table` tool "
            "returns them (do not call it again for this table):\n```json\n"
            + json.dumps(told, ensure_ascii=False, default=str)[:6000] + "\n```")


async def _origin_prose_for(req, conn_id: str) -> str:
    """The origin finding a seeded/dossier turn carries, rendered for the conversation.

    One source of truth, two readers: ``_build_origin_finding`` is the SAME resolver the
    deep path anchors on, and ``_render_origin_prose`` the same rendering the direct
    branches inject — so the conversation is handed exactly what the investigation
    would have been, never a re-derivation. Empty for a cold-start turn, and
    best-effort: a finding that cannot be resolved must degrade the turn to a plain
    conversation, not fail it.
    """
    if not (req.insight_id or req.seed_sql or req.seed_context):
        return ""
    try:
        origin = await _build_origin_finding(conn_id, req.insight_id,
                                             req.seed_context or "", req.seed_sql)
        return _render_origin_prose(origin) if origin else ""
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "an unresolvable origin finding degrades the turn to a plain "
                 "conversation", counter="ask.converse_origin")
        return ""


def _conn_names(conn_ids: list[str]) -> list[str]:
    from pramanyx.db.registry import list_connections
    by_id = {c.get("id"): (c.get("name") or c.get("id")) for c in list_connections()}
    return [by_id.get(cid, cid) for cid in conn_ids]


# ── Overview / "interesting facts about this schema" (the default first-look) ──
# The widest-possible question, answered as a deterministic profile of the
# whole dataset, not an investigation of one metric. Detection is a phrasing regex AND
# the ABSENCE of a named metric/entity/time window — so a specific question still routes
# normally. Fully deterministic (no LLM) → graduated to Auto (flag `ask.overview`).
_OVERVIEW_RE = re.compile(
    r"\b(interesting facts?|tell me about|what'?s (notable|interesting|here|in "
    r"(this|the))|describe (this|the) (data|schema|dataset|tables?)|summar(y|ize|ise)"
    r"|overview of|show me around|what can i ask|explore (this|the) (data|schema|dataset)"
    r"|get to know|first look|what'?s in (this|the) (data|schema|dataset))\b", re.I)


_OVERVIEW_GENERIC = re.compile(
    r"\b(this|that|the|these|those|my|our|data|dataset|datasets|schema|table|tables|"
    r"here|about|me|show|give|tell|please|some|any)\b", re.I)


def _is_overview_question(question: str) -> bool:
    q = (question or "").strip()
    if not _OVERVIEW_RE.search(q):
        return False
    # signal-absence guard: strip the overview phrasing + generic dataset nouns, then
    # require NO leftover metric/entity/time — so "tell me about REVENUE" (a real ask)
    # still routes normally while "what's notable in this dataset" stays an overview.
    residual = _OVERVIEW_GENERIC.sub(" ", _OVERVIEW_RE.sub(" ", q))
    from pramanyx.semantic.answer_resolution import (
        entity_candidates, question_measures, requested_time_grain)
    return (not question_measures(residual) and not entity_candidates(residual)
            and requested_time_grain(residual) is None)


def _overview_eligible(req) -> bool:
    """Whether a ``/ask`` turn is a widest-scope overview ask. A fresh auto turn (may be
    in a canvas — that's the schema scope) whose phrasing asks for an overview and names
    no metric/entity/time window. Self-gating: the four request predicates below plus
    the question shape ARE the trigger, which is why it needed no flag of its own."""
    return bool(
        req.depth == "auto"
        and not req.escalate and not req.insight_id and not req.history and not req.skip_clarify
        and _is_overview_question(req.question)
        and not _measured_open(req)
    )


def _measured_open(req) -> bool:
    """An open question on a dataset with approved, dated metrics is the analyst's, measured from those metrics first
    (`agent/landscape.py`) — one path for an open question (2026-11-27: "interesting facts" took this profiling tour at
    one door and the analyst at another). The tour stays for a dataset with nothing governed to measure."""
    from pramanyx.agent.question_shape import is_open
    if not is_open(req.question):
        return False
    try:
        from pramanyx.briefing.ranges import governed_metrics
        return any(getattr(m, "time_column", None) for m in governed_metrics(req.connection_id, req.schema_name))
    except Exception as exc:  # noqa: BLE001 — unread, the tour answers as before
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "whether a dataset has governed metrics to measure is unread; the overview tour answers",
                 counter="ask.overview_measured")
        return False


async def _stream_overview(question: str, conn_id: str, req) -> AsyncGenerator[str, None]:
    """Stream the deterministic interesting-facts tour as ``/ask`` events. Resolves the
    canvas/connection scope exactly like ``_stream_chat`` (so tables + eff_schema are
    right), builds the fact tour off the event loop, and emits one ``overview_report``.
    No LLM, no metering — bounded and deterministic. Any failure degrades to an honest
    headline, never a dead-ended turn."""
    from pramanyx.canvas.scope import resolve_execution_scope
    from pramanyx.tools.schema import build_canvas_schema_context, parse_schema_tables
    yield _sse("route", {
        "depth": "overview", "mode": "overview", "tier": "overview",
        "score": 1.0, "confidence": 1.0, "ambiguous": False,
        "why": "a broad overview — profiling the whole dataset for its most notable facts",
        "alternatives": ["quick", "deep"], "forced": None, "downgraded_from": None,
    })
    try:
        _es = resolve_execution_scope(conn_id, req.canvas_id,
                                      schema_context_builder=build_canvas_schema_context)
        cid = _es.connection_id
        eff_schema = _es.eff_schema or ""
        db = _es.open()
    except Exception as e:
        yield _sse("headline", {"headline": f"Couldn't open the connection for an overview: {e}"})
        yield _sse("done", {})
        return

    # scoped table set: the canvas's tables, else every table across the connection's schema(s).
    # Keep names schema-QUALIFIED — on a multi-schema connection (a workspace with `main` +
    # `luxexperience`) stripping the qualifier and profiling bare names either collides same-named
    # tables across schemas or fails to resolve non-default-schema tables, fixating the tour on one
    # schema. build_overview._qual passes qualified names through untouched, so every schema is
    # profiled and each fact card carries its true `schema.table`.
    tables = list(_es.tables) if (_es.tables and not _es.is_full_schema) else []
    if not tables:
        try:
            sch = await asyncio.to_thread(_get_schema_cached, cid, db)
            tables = list(parse_schema_tables(sch).keys())
        except Exception:
            tables = []

    rep = None
    try:
        from pramanyx.overview import build_overview
        from pramanyx.overview.drills import load_priors
        # Learned per-connection prior: fold this connection's "explore this fact" drill
        # history into the ranking so the tour surfaces the lenses/tables this user explores.
        _priors = await asyncio.to_thread(load_priors, cid)
        # R14 — fold mined query popularity into the same table prior (the boost is
        # saturating + capped, so a hot table nudges, never buries a notable fact).
        try:
            from pramanyx.sql.popularity import merge_popularity_into_priors
            _priors = await asyncio.to_thread(merge_popularity_into_priors, _priors, cid)
        except Exception as _pop_exc:
            from pramanyx.kernel.errors import tolerate as _tolerate
            _tolerate(_pop_exc, "popularity prior fold is best-effort",
                      counter="obs.popularity", conn_id=cid or None)
        rep = await asyncio.to_thread(build_overview, db, cid, tables,
                                      schema=eff_schema, entity_hint="rows", limit=8, priors=_priors)
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "overview fact tour is best-effort; degrading to an honest headline",
                 counter="ask.overview_failed")

    if rep is not None and rep.facts:
        _report = rep.to_dict()
        yield _sse("overview_report", {"overview_report": _report})
        yield _sse("headline", {"headline": rep.summary})
        # Persist the tour so it survives reload + appears in canvas History (the turn is
        # otherwise ephemeral — the reason the cards vanished on refresh). Best-effort.
        try:
            await asyncio.to_thread(lambda: save_chat_turn(
                question=question, connection_id=cid, headline=rep.summary[:2000],
                sql="", session_id=getattr(req, "session_id", "") or "",
                columns=[], rows=[], chart_type="none", tables_used=[], intent="",
                approach=[], canvas_id=req.canvas_id, overview_report=_report))
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "overview turn save is best-effort; the tour was already streamed",
                     counter="ask.overview_save")
    elif rep is not None and rep.unread and not rep.tables_total:
        # Nothing to tour because nothing here has a profile yet — said, so an empty tour
        # does not read as an empty dataset.
        yield _sse("headline", {"headline": (
            f"None of the {len(rep.unread)} tables here has a profile yet, so there are no "
            "facts to tour — ask about a specific measure instead.")})
    else:
        yield _sse("headline", {"headline": (
            "I couldn't surface overview facts for this dataset — try asking about a "
            "specific measure, or open a table in the catalog.")})
    yield _sse("done", {})


class OverviewDrillRequest(BaseModel):
    """Capture signal for the learned overview prior: the user clicked "explore this fact"
    on an overview card. ``lens``/``table`` are the card's coordinates; the connection (a
    canvas pins its own) scopes the prior read back by the next tour."""
    connection_id: str = ""
    canvas_id: Optional[str] = None
    lens: str = ""
    table: str = ""


@router.post("/overview/drill", status_code=204)
async def record_overview_drill(req: OverviewDrillRequest) -> None:
    """Record an overview "explore this fact" drill so this connection's next tour learns
    which lenses/tables the user explores (``overview.drills`` → ``build_overview`` priors).
    Fire-and-forget from the client; best-effort and never raises. Resolves the connection
    the same way ``_stream_overview`` does, so capture and read-back share one key."""
    from pramanyx.canvas.scope import resolve_execution_scope
    from pramanyx.overview.drills import record_drill
    try:
        cid = resolve_execution_scope(req.connection_id, req.canvas_id).connection_id
    except Exception:
        cid = req.connection_id
    await asyncio.to_thread(record_drill, cid, req.lens, req.table)


async def _claim_question(req: "AskRequest", conn_id: str, name_run: Optional[Callable[[], str]] = None):
    """``(claim, under_way)`` for an agent's plain deep ask (`agent/one_run.take`): a claim for the run about to start —
    its row made with it by ``name_run``, so the claim names its run from the first moment — or the run of this question
    already under way, by its id (waited on here, on the loop, for the moment between another claim and its name). A
    claim that never names its run is handed to no one: ``(None, None)``, and this run starts unclaimed."""
    from pramanyx.agent import one_run
    deadline = asyncio.get_running_loop().time() + one_run.WAIT_FOR_ID_S
    while True:
        task = asyncio.ensure_future(asyncio.to_thread(one_run.take, req.question, conn_id,
                                                       canvas_id=req.canvas_id or "", schema=req.schema_name or "",
                                                       name_run=name_run))
        try:
            mine, held = await asyncio.shield(task)
        except asyncio.CancelledError:
            # The reader left while the claim was taken: nothing will run under it, so its row says so.
            task.add_done_callback(lambda t: None if t.cancelled() or t.exception() or not t.result()[0]
                                   else _let_go_unstarted(t.result()[0], "The ask was left before its run started.",
                                                          status="interrupted"))
            raise
        if held is None:
            return mine, None                       # this run's claim — or none could be written, and it runs unclaimed
        if held.get("inv_id"):
            return None, {"id": held["inv_id"], "started_at": held.get("began_at", "")}
        if asyncio.get_running_loop().time() >= deadline:
            return None, None                       # a claim that never named its run: handed to no one
        await asyncio.sleep(one_run.READ_EVERY_S)


def _let_go_unstarted(claim: Any, why: str, *, status: str = "failed") -> None:
    """A claimed run that never started — its ask left, its job cancelled in the queue, its job never submitted: the
    claim let go, and the row its door made as it claimed (`agent/one_run.take`) ended with why, if no run took it on.
    Never raises: it runs where the run's own end would have."""
    claim.end()
    if not getattr(claim, "inv_id", None):
        return
    try:
        from pramanyx.db.history import fail_investigation
        fail_investigation(claim.inv_id, status=status, reason=why, when_running=True)
    except Exception:
        logger.debug("the row of a run that never started could not be ended (%s)", claim.inv_id, exc_info=True)


def _named_at_the_door(req: "AskRequest", conn_id: str, *, agent_id: str = "") -> Callable[[], str]:
    """The row of an agent's claimed deep run, made as its door claims the question, as its body would have made it."""
    def name() -> str:
        from pramanyx.canvas.scope import resolve_execution_scope
        scoped = resolve_execution_scope(conn_id, req.canvas_id, schema_scope=req.schema_name).connection_id or conn_id
        return create_investigation(req.question, scoped, canvas_id=req.canvas_id, agent_id=agent_id,
                                    purpose=req.purpose or "", session_id=req.session_id or "")
    return name


def _already_running(under_way: dict) -> str:
    """The frame an agent's repeat is handed instead of a second run: the run under way, by its id, said."""
    from pramanyx.agent import one_run
    return _sse("already_running", {"investigation_id": under_way.get("id") or None,
                                    "already_running": one_run.said(under_way)})


class _FromDocuments(BaseModel):
    """What the documents answer of a question, as the model reads the passages it is given."""
    held: bool = Field(description="true when the passages answer at least part of the question")
    answer: str = Field(default="", description="the answer, from the passages only, naming the document each part "
                                                 "comes from; a part they do not answer is said to be unanswered")
    used: list[int] = Field(default_factory=list, description="the numbers of the passages the answer rests on")


#: How the model is asked to answer from the documents. It reads nothing else, and says what they do not answer.
DOCUMENTS_ANSWER_SYSTEM = (
    "You answer a person's question from their organisation's own documents, quoted below as numbered passages. Use "
    "only what the passages say — no outside knowledge and no guess. Answer each thing asked in a plain sentence or two, "
    "and name the document it comes from by its title — never by the passage's number. Where the passages do not "
    "answer a part of the question, say that the "
    "documents do not say. Set held to false only when they answer none of it. List the passages you used.")


def _documents_answer(question: str, conn_id: str) -> Optional[dict]:
    """``{"answer", "cited": [passage…]}`` when the uploaded documents answer the question in so many words, else None
    — no passage holds a word it asks about, or the model read the passages as not answering it (the question then goes
    on as before). One model call, made only when a passage holds a word the question asks about."""
    from pramanyx.knowledge.asked_of_documents import passages_holding
    from pramanyx.llm.provider import get_provider

    passages = passages_holding(question, conn_id or None)
    if not passages:
        return None
    numbered = "\n\n".join(
        f"[{i}] {p.get('title') or p.get('filename') or 'a document'} ({p.get('filename') or ''})\n{p.get('text') or ''}"
        for i, p in enumerate(passages, 1))
    try:
        got = get_provider("narrator").complete(
            system=DOCUMENTS_ANSWER_SYSTEM, user=f"QUESTION: {question}\n\nPASSAGES:\n\n{numbered}",
            response_model=_FromDocuments)
    except Exception as exc:  # noqa: BLE001 — unread, the question is answered as before, from the data
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the documents' answer could not be written; the question goes on to the data",
                 counter="ask.documents_answer")
        return None
    answer = (got.answer or "").strip()
    if not got.held or not answer:
        return None
    cited = [passages[i - 1] for i in dict.fromkeys(got.used or []) if 1 <= i <= len(passages)] or passages[:1]
    return {"answer": answer, "cited": cited, "given": passages}


async def _stream_documents_answer(req: "AskRequest", conn_id: str, found: dict) -> AsyncGenerator[str, None]:
    """The answer the documents gave, as a turn of the conversation: said, saved, and its receipt names each document it
    rests on (``document_cited``), which the answer's Sources open (`trust.lineage_edges.sources_from_lineage`)."""
    from pramanyx.trust.answer_inputs import note_given, set_path, start_recording
    start_recording()
    for p in found["given"]:
        note_given("document", str(p.get("doc_id") or ""), str(p.get("title") or p.get("filename") or ""))
    set_path({"kind": "meaning", "depth": "quick", "engine": "documents",
              "why": "the question asks what words mean, and the uploaded documents say", "door": req.surface or ""})
    answer = found["answer"]
    cited = {str(p.get("doc_id") or ""): str(p.get("title") or p.get("filename") or "") for p in found["cited"]}
    yield _sse("mode", {"query_mode": "final_text"})
    yield _sse("route", {"depth": "quick", "mode": "final_text", "tier": "simple", "body": "documents",
                         "question_shape": "describe", "confidence": 1.0, "score": 0.0,
                         "why": f"answered from {'the document' if len(cited) == 1 else 'the documents'}: "
                                + ", ".join(n for n in cited.values() if n),
                         "alternatives": [], "ambiguous": False, "forced": None, "downgraded_from": None})
    yield _sse("headline", {"headline": answer})
    inv = ""
    try:
        inv = await asyncio.to_thread(
            lambda: save_chat_turn(question=req.question, connection_id=conn_id, headline=answer[:2000], sql="",
                                   session_id=req.session_id or "", columns=[], rows=[], chart_type="none",
                                   tables_used=[], intent="documents", approach=[], canvas_id=req.canvas_id,
                                   purpose=req.purpose or ""))
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "ask: a documents answer's save is best-effort; the answer was already streamed",
                 counter="ask.documents_save", conn_id=conn_id)
    if inv:
        written = await asyncio.to_thread(
            lambda: _write_answer_receipt(
                kind="chat_answer", natural_key=f"chat:{conn_id}:{inv}", question=req.question, sqls=[],
                headline=answer, schema="", connection_id=conn_id, canvas_id=req.canvas_id or "",
                schema_name=req.schema_name,
                surface=req.surface,
                guard_edges=[("document_cited", f"document:{d}", n or None) for d, n in cited.items() if d],
                payload_extra={"answered_from": "documents"}))
        if written.get("receipt_id"):
            yield _sse("receipt_id", receipt_frame(written))
    yield _sse("done", {"inv_id": inv, "has_receipt": False})


_AGENT_METRIC = object()  # Known local name, still needs the agent's normal reasoning path.


def _exact_governed_answer(req, conn_id):
    """Resolve an exact approved name or a fully governed cut of a clarified metric."""
    import re
    from pramanyx.agent import metric_choice
    from pramanyx.canvas.scope import holding_its_canvas
    from pramanyx.metastore import scoped_to_workspace
    from pramanyx.semantic.execution_plan import definition_digest, read_scalar
    from pramanyx.semantic.metrics import home_schema, resolve_metric_names

    scope = req.schema_name if req.schema_name != "*" else None
    names = resolve_metric_names(req.question, conn_id, scope)
    if names.ambiguous:
        prompt = metric_choice.PROMPT
        if (req.allow_clarify or req.surface == collab.SURFACE) and not req.skip_clarify:
            from pramanyx.agent.clarify import ClarifyDecision
            choice = ClarifyDecision(True, source="metric_name", question=prompt, options=[],
                                    reason="Multiple approved definitions match this wording.").to_event()
            req._metric_binding = metric_choice.binding(req, conn_id, names)
            if req.session_id and req.surface != collab.SURFACE and not req.principal_ref:
                save_chat_turn(question=req.question, connection_id=conn_id, headline=prompt, sql="",
                               session_id=req.session_id, canvas_id=req.canvas_id, chart_type="none",
                               metric_prompt={"event": choice, "binding": req._metric_binding})
            return [_sse("clarify", choice)]
        return [_sse("headline", {"headline": prompt}), _sse("done", {"has_receipt": False})]

    # Semantic Layer supplies just the selected metric's id. It can corroborate an
    # exact question, never select between matches or override any other context.
    focus = req.focus
    if focus is not None and (focus.kind != "metric" or
                              set(focus.model_dump(exclude_defaults=True)) != {"kind", "id"}):
        return None
    if (req.depth == "deep" or req.mode or req.escalate or req.brief_period
            or req.insight_id or req.seed_sql or req.seed_context or req.keep_going
            or req.clarify_reading or req.clarify_subject or (req.purpose or "") not in ("", "ask_again")):
        return None
    title = re.sub(r"^(?:show(?: me)?|what is|give me)\s+(?:the\s+)?", "",
                   req.question.strip().removesuffix("?"), flags=re.I).strip().casefold()
    if not title or len(title) > 180 or re.search(r"\b(?:vs|versus|compare|against)\b", title):
        return None
    if not scoped_to_workspace([{"connection_id": conn_id}]):
        return None
    matches = [m for m in names.named
               if m.status == "approved" and title in (m.name.casefold(), (m.label or "").casefold())]
    qualified = req._metric_resumed and not matches
    if qualified:
        from pramanyx.agent.source_scope import said
        if said(req.question, conn_id):
            return None
        matches = [m for m in names.named if m.status == "approved"]
    if len(matches) != 1:
        return None
    metric = matches[0]
    if focus is not None and focus.id != metric.name:
        return None
    if req.canvas_id:
        from pramanyx.canvas.store import get_canvas
        from pramanyx.routers.canvas_reads import canvas_metric_choices
        canvas = get_canvas(req.canvas_id)
        eligible = [item for item, binding, m in canvas_metric_choices(canvas)
                    if item["kind"] == "metric" and binding.connection_id == conn_id
                    and definition_digest(m) == definition_digest(metric)] if canvas else []
        if len(eligible) != 1:
            raise ValueError("This metric is unavailable in the current canvas.")
        scope = eligible[0]["schema"]
    if req.agent_id:
        # A direct read cannot interpret a custom agent's exclusions or required grounding.
        from pramanyx.custom_agents.context import current_agent, excluded_measure
        agent = current_agent()
        if agent and agent.id == req.agent_id and excluded_measure(agent.instructions, metric):
            message = f"{agent.name} excludes this measure. Leave the agent to ask about {metric.label or metric.name}."
            inv = save_chat_turn(question=req.question, connection_id=conn_id, headline=message,
                                 sql="", session_id=req.session_id or "", canvas_id=req.canvas_id)
            return [
                _sse("mode", {"query_mode": "final_text"}),
                _sse("guard_receipt", {"guard": "agent_scope", "action": "not_answered", "detail": message}),
                _sse("headline", {"headline": message}),
                _sse("done", {"inv_id": inv, "has_receipt": False}),
            ]
        if (not agent or agent.id != req.agent_id or agent.instructions or agent.doc_ids
                or agent.pack_ids or agent.purpose):
            return _AGENT_METRIC
    chart_type = "none"
    caveats = []
    with holding_its_canvas(conn_id, req.canvas_id):
        if qualified:
            cut = metric_choice.read_cut(req.question, metric, conn_id, scope or home_schema(metric))
            if not cut:
                message = ("I couldn't verify the full breakdown or period for this metric. "
                           "Check its approved dimensions and date field, then ask again.")
                inv = save_chat_turn(question=req.question, connection_id=conn_id, headline=message,
                                     sql="", session_id=req.session_id, canvas_id=req.canvas_id, chart_type="none")
                return [_sse("guard_receipt", {"guard": "metric_scope", "action": "not_answered", "detail": message}),
                        _sse("headline", {"headline": message}), _sse("done", {"inv_id": inv, "has_receipt": False})]
            bound, columns, rows, reading = cut
            chart_type = reading.chart_type
            caveats = [*reading.reference.caveats, *reading.reference.quality]
            headline = reading.caption + (f" · {metric.unit}" if metric.unit else "")
        else:
            bound, rows = read_scalar(metric, conn_id, scope or home_schema(metric))
            if len(rows) != 1 or len(rows[0]) != 1:
                raise ValueError("This measure needs a breakdown.")
            columns = [metric.name]
            value = rows[0][0]
            display = "No value" if value is None else str(value)
            if re.fullmatch(r"-?\d{1,100}(?:\.\d{1,100})?", display):
                from decimal import Decimal
                display = format(Decimal(display), ",f")
            headline = f"{metric.label or metric.name} · {display} {metric.unit or ''}".strip()
    bound = bound.resolved(names)
    plan = bound.explain()
    tables = plan.get("tables") or []
    inv = save_chat_turn(question=req.question, connection_id=conn_id, headline=headline,
                         sql=bound.sql, session_id=req.session_id or "", columns=columns,
                         rows=rows, chart_type=chart_type, tables_used=tables,
                         intent="Approved metric", approach=[plan["why"]], canvas_id=req.canvas_id)
    written = write_answer_receipt(
        kind="chat_answer", natural_key=f"chat:{conn_id}:{inv}", question=req.question,
        sqls=[bound.sql], headline=headline, schema="", connection_id=conn_id, canvas_id=req.canvas_id,
        schema_name=plan["schema"], surface=req.surface, result_rows=rows, source_snapshot=bound.snapshot,
        guard_edges=[("validated_by", "guard:semantic_plan", plan["why"])],
        payload_extra={"semantic_plan": plan, "row_count": len(rows)})
    if not written.get("receipt_id"):
        raise ValueError("Could not verify the answer receipt.")
    guard = bound.receipt()
    if caveats:
        guard["caveats"] = caveats
    return [
        _sse("route", {"depth": "quick", "mode": "quick", "tier": "simple", "body": "approved_metric",
                   "reason": "Clarified approved metric" if qualified else "Exact approved metric name"}),
        _sse("guard_receipt", guard), _sse("sql", {"sql": bound.sql}),
        _sse("columns", {"columns": columns, "doors": []}), _sse("rows", {"rows": rows}),
        _sse("headline", {"headline": headline}), _sse("chart_type", {"chart_type": chart_type}),
        _sse("tables_used", {"tables": tables}), _sse("receipt_id", receipt_frame(written)),
        _sse("done", {"inv_id": inv, "has_receipt": True}),
    ]


async def _stream_ask(req: "AskRequest", request: Request, conn_id: str) -> AsyncGenerator[str, None]:
    """The unified door: decide depth, emit the `route` receipt, then delegate to a body.

    THREE bodies now, not two: quick, deep (deep-analysis/explore), and the conversational
    one, which serves every turn a tool-calling binding can take (the other two answer the
    turns it cannot). Converse swaps which body answers a quick turn, never which door it
    entered by, so the overview branch, the clarify gate and federation all still run
    first exactly as they did.

    The depth call is license-safe — a deep route degrades to quick when the connection
    lacks DEEP_ANALYSIS — and the legacy escalation and dossier-drill flags still reach
    the deep body through this one door.
    """
    from time import monotonic
    _began_setup = monotonic()
    from pramanyx.agent.ask_router import decide_ask_route
    from pramanyx.licensing import has_capability

    # ROADMAP §6 item 46 — a question about one part of a Briefing names it as the turn's focus. The part is read from
    # the edition the page drew before anything else runs, so one the edition does not hold is refused here, in a
    # sentence, before a ledger is written or a model is asked — never answered as a question about something else.
    _part = await _briefing_part_for(req, conn_id)
    if _part is not None and _part.refused:
        yield _sse("error", _error_event(message=_part.refused, reason="not_held"))
        return

    from pramanyx.semantic.execution_plan import MetricOntologyUnavailable

    # Matching the whole registered name disambiguates a dataset alias inside its title.
    # Any additional condition, time period or source still goes through normal routing.
    try:
        exact = None if req.work_mode == "teams" or req.work_context else await asyncio.to_thread(_exact_governed_answer, req, conn_id)
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "approved metric read failed", counter="ask.approved_metric", conn_id=conn_id)
        message = (
            "This metric needs an ontology. Check the selected connection and schema in Ontology."
            if isinstance(exc, MetricOntologyUnavailable)
            else "Could not verify this metric in the current scope. Check its definition and access."
        )
        if "catalog error" in str(exc).lower() and "does not exist" in str(exc).lower():
            message = "The metric refers to a missing table or schema. Check this connection in Catalog."
        yield _sse("error", _error_event(message=message))
        return
    _checked_metric = monotonic()
    if exact is not None and exact is not _AGENT_METRIC:
        for frame in exact:
            yield frame
        return

    # Scoped interactive plans resolve every named source before any model call.
    # Unhandled turns still pass through the original single-source guard.
    if req.work_mode:
        from pramanyx.routers.ask_teams import stream as team_stream
        routed = False
        async for frame in team_stream(req, request, conn_id):
            routed = True
            yield frame
        if routed:
            return

    # A source the question names that an answer here cannot read is said (`agent/source_scope`, 2026-12-08): "theLook
    # vs LuxExperience", asked on theLook, was a chart of theLook alone under a two-source title. Before any model is
    # asked, at every depth: the sentence says which source, why, and that nothing was compared.
    try:
        from pramanyx.agent.source_scope import said as _unreachable_said
        _out_of_reach = ("" if exact is _AGENT_METRIC else
                         await asyncio.to_thread(_unreachable_said, req.question, conn_id))
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "ask: the source-scope check is fail-open; the question is answered on its connection",
                 counter="ask.source_scope", conn_id=conn_id)
        _out_of_reach = "I couldn’t verify the requested sources. Try again." if req.work_mode else ""
    if _out_of_reach:
        yield _sse("mode", {"query_mode": "final_text"})
        yield _sse("guard_receipt", {"guard": "source_scope", "action": "not_answered", "detail": _out_of_reach})
        yield _sse("headline", {"headline": _out_of_reach})
        try:
            _scope_inv = await asyncio.to_thread(
                lambda: save_chat_turn(question=req.question, connection_id=conn_id, headline=_out_of_reach[:2000],
                                       sql="", session_id=req.session_id or "", columns=[], rows=[], chart_type="none",
                                       tables_used=[], intent="", approach=[], canvas_id=req.canvas_id))
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "ask: an out-of-reach turn's save is best-effort; the sentence was already streamed",
                     counter="ask.source_scope_save", conn_id=conn_id)
            _scope_inv = ""
        yield _sse("done", {"inv_id": _scope_inv, "has_receipt": False})
        return

    # I4 — if this turn is the user ANSWERING a clarify (a reading chosen from the chips),
    # crystallize that choice into the Ambiguity Ledger (source=user) BEFORE we answer, so the
    # resolution is an authoritative prior on this turn and every future one — the class never
    # re-ambiguates on this connection. Best-effort.
    _keep_clarify_answer(req, conn_id)

    # Ask-vs-guess (Phase 3): when the question is materially ambiguous and this is a
    # fresh auto turn (not an explicit depth override, deep-drill, dossier, or a turn
    # already answering a clarification), ask ONE targeted question instead of guessing.
    # Budget is one ask/turn — the user's answer comes back with skip_clarify set, which
    # is the per-turn bypass a caller actually uses.
    # Overview / "interesting facts about this schema" — the widest-scope ask. Checked
    # BEFORE the clarify gate on purpose: an under-specified "tell me about this data" is
    # exactly the case where an overview IS the answer, not a clarifying question.
    if _overview_eligible(req):
        async for _ev in _stream_overview(req.question, conn_id, req):
            yield _ev
        return

    # A request for a COCKPIT is not a question about data, and this chat drafts none — the
    # Briefing's Dashboards tab does (CT-9). Said here, before the clarify gate read it as an
    # under-specified question (2 of the CT receipt's 10 asks) or a model answered it as one.
    # On a dashboard the person keeps, the conversation can change it (the Ask panel), so the request goes through; and
    # since Stage 4 (2026-11-20) the conversation drafts a new one (`make_dashboard`), so a quick turn it serves for a
    # person it knows goes through too. Anywhere else — a deep run, nobody known, a model that calls no tools — it is said.
    if not req.insight_id and _own_dashboard(req, request) is None and not _conversation_drafts_dashboards(req, request):
        from pramanyx.dashboards.intent import is_dashboard_ask, where_dashboards_are_made
        if is_dashboard_ask(req.question):
            yield _sse("headline", {"headline": where_dashboards_are_made()})
            yield _sse("done", {})
            return

    # A question about what a word means or what a rule says, that the uploaded documents answer in so many words, is
    # answered from them — before the clarify gate asks what the word means and before any statement is written, at
    # every depth and every door (R7b, 2026-12-09: a glossary in Documents defined "premium order"; Home and the Ask
    # panel asked "What counts as premium?" and then said "the source documents are needed"). Its sources are the
    # documents. A question for a figure goes on below, the documents handed to the answer.
    if not req.insight_id and not req.seed_sql and not (req.seed_context or "").strip():
        from pramanyx.knowledge.asked_of_documents import asks_a_meaning
        if asks_a_meaning(req.question):
            _from_docs = await asyncio.to_thread(_documents_answer, req.question, conn_id)
            if _from_docs is not None:
                async for _ev in _stream_documents_answer(req, conn_id, _from_docs):
                    yield _ev
                return

    # A door that cannot answer a question back (the coworker's tools, an agent's doors: `allow_clarify` false) is never
    # asked one — it answers, and says what it took a word to mean.
    if (req.depth == "auto" and not req.escalate and not req.insight_id
            and not req.skip_clarify and req.allow_clarify):
        from pramanyx.agent.clarify import assess_clarification
        decision = assess_clarification(req.question, conn_id)
        if decision.should_ask:
            yield _sse("clarify", decision.to_event())
            yield _sse("done", {})
            return

    has_deep = has_capability(Capability.DEEP_ANALYSIS, conn_id=conn_id)
    # A fully compiled governed figure already has an execution plan. A
    # classifier must not turn it into an open-ended investigation. Retain
    # explicit depth, clarification, page focus and agent bindings.
    _checked_scope = monotonic()
    planned = (req.depth == "auto" and not req.escalate and not req.seed_context
               and not req.clarify_reading and not req.brief_period
               and await asyncio.to_thread(_read_completely, req, conn_id, require_plan=True))
    _checked_plan = monotonic()
    if isinstance(planned, AmbiguousRole):
        yield _relationship_choice(req, planned)
        yield _sse("done", {"has_receipt": False})
        return
    # Both quick and deep wording can describe the same two-period task.
    # Send a candidate to one analyst, who verifies its meaning before SQL.
    from pramanyx.agent.period_analysis import periods
    from pramanyx.agent.ask_router import AskRoute
    from pramanyx.semantic.metrics import list_metrics
    _client_history = bool(req.history)
    req.history = resolve_history(req.history, req.session_id)
    period_read = False
    if (not planned and has_deep and req.depth == "auto" and not req.escalate and not req.mode
            and not req.history and not req.insight_id and not getattr(req, "focus", None) and not req.canvas_id
            and not req.agent_id and not req.keep_going and not req.seed_context and not req.seed_sql
            and not req.clarify_reading and not req.brief_period and not req.work_context
            and not _sheet_ref(req) and periods(req.question)):
        try:
            named = await asyncio.to_thread(list_metrics, connection_id=conn_id, schema_name=req.schema_name)
            period_read = any(m.status == "approved" for m in named)
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "could not retrieve metric candidates", counter="ask.comparison")
    if period_read:
        from pramanyx.agent.question_shape import question_shape
        route = AskRoute(depth="deep", mode="investigate", tier="simple", score=0, confidence=1,
                         ambiguous=False, shape=question_shape(req.question, default="describe"),
                         why="Checking the periods against the approved measures.")
    elif planned:
        route = AskRoute(depth="quick", mode="direct", tier="simple", score=0, confidence=1,
                         ambiguous=False, why="An approved metric answers this question in full.")
    else:
        route = await asyncio.to_thread(
            decide_ask_route, req.question, depth_override=req.depth, deep_flag=req.escalate,
            insight_id=req.insight_id, has_deep=has_deep, mode_override=req.mode,
        )
    # Decided BEFORE the receipt is emitted, so the receipt can say which body served the
    # turn — that key is Wave 6's population-level converse/fast-path ratio. It is a KEY on
    # an existing frame, not a new frame: the dispatcher reads named keys, so an extra one
    # is inert, and minting a second routing frame for the same decision would be exactly
    # the parallel vocabulary this wave is trying not to create.
    _use_converse = not planned and _converse_eligible(req, route)
    _use_analyst = not planned and _analyst_eligible(req, route)   # CA-3 — deep/escalate take the analyst door
    # Agent on a dashboard the person keeps: the conversation decides between a deep analysis and a change, and the
    # receipt says the conversation served the turn (its depth is the conversation's, so the answer renders as one).
    _decides = _use_analyst and _conversation_decides(req, request)
    if _decides:
        from dataclasses import replace as _replace
        route = _replace(route, depth="quick", why=AGENT_CHOSEN_WHY)
        _use_converse, _use_analyst = True, False
    # Structure first, at the door too: a plain question the platform reads completely — every word of it a governed
    # metric or an object query's part — is answered by the core, which runs that statement; the conversation's tool loop
    # is for what needs tools (2026-11-30: "orders by status" took the loop six model steps of ~13,500 characters each —
    # table health, the answer, the table list, the same query again — to say what the platform had already counted).
    structured = _use_converse and not _decides and await asyncio.to_thread(_read_completely, req, conn_id)
    if isinstance(structured, AmbiguousRole):
        yield _relationship_choice(req, structured)
        yield _sse("done", {"has_receipt": False})
        return
    if structured:
        from dataclasses import replace as _replace
        route = _replace(route, why=STRUCTURE_WHY)
        _use_converse = False
    # CI-1 — resolve the effective conversation history ONCE, here, before any body runs:
    # the client's turns when it sent them, else a server-side reconstruction from the
    # session store so a reload / another device / the MCP server / a scheduled task all
    # get the memory the session already holds. Every downstream body reads req.history,
    # so replacing it at this seam covers quick, converse, and deep at once.
    _route_ev = route.to_event()
    _routed_at = monotonic()
    if req.purpose:
        _route_ev["purpose"] = req.purpose   # R13/R10 — starter provenance on the receipt
    if _use_converse:
        _route_ev["body"] = "converse"
    if _use_analyst:
        _route_ev["body"] = "analyst"
    if _decides:
        _route_ev["decided_by"] = "conversation"
    # The route receipt measures the memory it injected — turns and chars — the same
    # discipline PE-1 applied to prompt spend: a feature you cannot see the size of is
    # one you cannot tell is working. `reconstructed` distinguishes server-rebuilt memory
    # from client-supplied, which is exactly the gap CI-1 closed.
    _hist = req.history or []
    _route_ev["history_turns"] = len(_hist)
    _route_ev["history_chars"] = len(build_history_section(_hist)) if _hist else 0
    _route_ev["history_reconstructed"] = bool(_hist) and not bool(_client_history)
    # TJ-2 — the run's trace id, on the receipt the client already reads: it is the key
    # `GET /traces/{id}/trajectory` walks, and the eval harness records it per case so a
    # rollout is a trajectory too. "" when no trace is bound (the wrapper binds one).
    try:
        from pramanyx.telemetry import current_trace_id as _ambient
        _route_ev["trace_id"] = _ambient() or ""
    except Exception:  # noqa: BLE001 — a receipt field, never a dependency
        _route_ev["trace_id"] = ""
    # Arc FA-2 — what the reader chose, read once for them under their row policy: the conversation and the
    # analyst are handed it, and the receipt says it — and whether the body answering read it. None when the focus is
    # no subject: the receipt and both bodies are as before. A part of a Briefing (§6 item 46) is the turn's subject the
    # same way: said on the receipt, handed to the conversation and the analyst.
    _subject = _part if _part is not None else await _ask_subject_for(req, conn_id, request)
    if _subject is not None:
        _route_ev["subject"] = _subject.receipt(carried=_use_converse or _use_analyst)
    # The path, on every receipt this turn writes (the plan of record, 2026-11-27): the question's kind, the depth, the engine
    # that answers and why — what touched the answer, readable after it.
    from pramanyx.trust.answer_inputs import set_path as _set_path
    _depth = getattr(route, "depth", "")
    _set_path({"kind": getattr(route, "shape", ""), "depth": _depth,
               "engine": _route_ev.get("body") or ("deep graph" if _depth == "deep" else "quick core"),
               "why": getattr(route, "why", ""), "door": getattr(req, "surface", "") or ""})
    yield _sse("route", _route_ev)

    # An agent's call (the coworker) asking again for a deep analysis it already has under way is handed that run, not a
    # second one beside it (`agent/one_run.py`; 2026-11-24: the coworker read a run that outlived its call a few times,
    # took it for stuck and asked again). Only a plain ask: a fresh run, an "ask again", a follow-up and a drill from a
    # finding start their own, as a person's ask in the app always does.
    from pramanyx.rbac.agent_gate import is_agent_request
    _agent_call = request is not None and is_agent_request(request)
    _plain_ask = (not req.skip_cache and (req.purpose or "") != "ask_again" and not req.insight_id
                  and not req.seed_sql and not (req.seed_context or "").strip() and not req.history)
    _one_run = _agent_call and _plain_ask and getattr(route, "mode", "") != "explore"

    priorities, reader_note = req.answer_preferences.notes(req.question) if req.answer_preferences else ("", "")

    if _use_analyst:
        if req.surface == collab.SURFACE:
            reader_note += "\n\n" + collab.VOICE
        # CA-3 — the analyst loop serves the deep turn: intake anchors the spec (the
        # origin resolution below is the same one the phase script seeds, so a drill
        # or a follow-up carries its base), the model chooses the slices, the
        # narrator writes the report from the evidence. Metered like converse — a
        # deep turn spends MORE requests, and the meter is the honesty about it.
        _origin = await _build_origin_finding(conn_id, req.insight_id,
                                              req.seed_context or "", req.seed_sql)
        if _origin is None and req.history:
            from pramanyx.agent.followup import is_followup
            _origin = _followup_origin(req.history, followup=is_followup(req.question))
        _claim, _under_way = (await _claim_question(req, conn_id, _named_at_the_door(req, conn_id))
                              if _one_run else (None, None))
        if _under_way is not None:
            yield _already_running(_under_way)
            return
        _run_id = (_claim.inv_id or "") if _claim is not None else ""
        from pramanyx.agent import one_run as _one_run_mod
        _analyst_body = _stream_analyst(
            req.question, conn_id, req.history,
            setup_timings={"metric_read_s": round(_checked_metric - _began_setup, 3),
                           "scope_checks_s": round(_checked_scope - _checked_metric, 3),
                           "plan_lookup_s": round(_checked_plan - _checked_scope, 3),
                           "routing_s": round(_routed_at - _checked_plan, 3),
                           "subject_and_claim_s": round(monotonic() - _routed_at, 3)},
            session_id=req.session_id, canvas_id=req.canvas_id,
            schema_scope=req.schema_name, origin_finding=_origin,
            purpose=req.purpose,
            shape=route.shape,   # decided once at the door; the analyst serves this shape
            subject_prose=_joined(_subject.prose() if _subject is not None else "", priorities),
            reader_note=reader_note,
            # an agent's plain ask: its spec is claimed once the intake resolves it, and a rewording is handed the run
            ask=_one_run_mod.Ask(connection_id=conn_id, canvas_id=req.canvas_id or "", schema=req.schema_name or "",
                                 claim=_claim) if _claim is not None else None,
            allow_update=bool(request is not None and req.session_id and not _agent_call
                              and not req.principal_ref and not req.agent_id and req.surface != collab.SURFACE),
            run_id=_run_id,      # the row its door made as it claimed: the run's own from the first moment
        )
        # FL-1b — the analyst runs through the same K1 bridge as the graph path:
        # a supervised job (so a closed tab no longer kills it mid-run and
        # orphans the row 'running'), cancellable via /investigations/{id}/cancel,
        # and mirrored for reattach. The meter rides INSIDE the job, so the
        # budget holds with nobody watching — and the budget is the job's: an
        # `investigation` job is the Analyst's, whose governance `JobKernel._run`
        # arms and its heartbeat enforces, as on the graph path. Arming the
        # Responder's here, a quick answer's, stopped deep runs at its time
        # budget (1200s on the live install, 2026-11-24 e4796f93) while the
        # Agents page said the Analyst had 1800s.
        async for sse in _job_streamed_body(
            lambda: _metered_stream(_analyst_body),
            session_id=req.session_id, conn_id=conn_id, canvas_id=req.canvas_id,
            payload={"question": req.question[:200], "body": "analyst",
                     **({"purpose": req.purpose} if req.purpose else {}),
                     **({"investigation_id": _run_id} if _run_id else {})},   # the job names its run while queued
            claim=_claim,
        ):
            yield sse
    elif route.depth == "deep" and not _use_converse:
        async for sse in _metered_stream(_direct_responder(req, conn_id, reader_note=reader_note),
                                         budget=_insight_budget(conn_id)):
            yield sse
    else:
        # The two quick bodies are PEERS under one meter, not two parallel branches with
        # two budget lookups: whichever answers, a turn costs what the same governed
        # budget allows. Converse needs it more, not less — it makes SEVERAL provider
        # calls where the fast path makes a handful.
        _body = (
            _stream_converse(req.question, conn_id, req.history, agent_id=req.agent_id or "",
                             session_id=req.session_id, canvas_id=req.canvas_id,
                             surface=req.surface, schema_scope=req.schema_name,
                             brief_period=req.brief_period,
                             shape=route.shape,   # a check answers as a verdict and its counts
                             # Arc SH — a question asked beside a sheet gets the tool that puts
                             # the rows it asks about on that sheet's grid.
                             sheet=_sheet_ref(req),
                             # Keep going — the steps the turn before took, to continue from
                             keep_going=req.keep_going,
                             # the Ask panel — a question about a dashboard the person keeps can also change it
                             dashboard=_own_dashboard(req, request),
                             # Stage 2 — who asks, so the reads of what depends on a table name only their dashboards
                             person=_asker(request),
                             # Ask again — answered afresh, not from what the conversation already holds
                             asked_again=(req.purpose or "") == "ask_again",
                             # an agent's plain ask: its deep tool hands back a run of the same question under way
                             agent_call=_agent_call and _plain_ask,
                             # CI-4 — a seeded/dossier turn hands its finding to the
                             # conversation instead of bypassing it; SP-15 — a turn
                             # summoned from an object hands that object's live state.
                             reader_note=reader_note,
                             origin_prose=_joined(_focus_prose_for(req, conn_id, _subject), priorities,
                                                  await _origin_prose_for(req, conn_id),
                                                  AGENT_CHOSEN_PROSE if _decides else ""))
            if _use_converse else
            _stream_chat(req.question, conn_id, req.history,
                         question_plan=req._question_plan, session_id=req.session_id, canvas_id=req.canvas_id,
                         skip_clarify=req.skip_clarify, purpose=req.purpose,
                         schema_scope=req.schema_name, surface=req.surface,
                         brief_period=req.brief_period, reader_note=reader_note,
                         # "Answer anyway" = skipped WITHOUT supplying a reading. When a
                         # reading did come back the choice is recorded and crystallized,
                         # so there is nothing to disclose.
                         assumed_default=bool(req.skip_clarify and not req.clarify_reading))
        )
        # Run as a job, as a deep turn is (2026-11-30, the user: a refresh while an answer was running lost the question):
        # the turn outlives the page that asked it, is filed when it ends, and a page that comes back reattaches to it
        # (`GET /ask/stream/{session_id}`). Its own job kind, the Responder's, never waits for an analysis slot.
        _quick_budget = _insight_budget(conn_id)
        async for sse in _job_streamed_body(
            lambda: _metered_stream(_body, budget=_quick_budget),
            session_id=req.session_id, conn_id=conn_id, canvas_id=req.canvas_id,
            payload={"question": req.question[:2000], "body": "converse" if _use_converse else "quick",
                     **({"purpose": req.purpose} if req.purpose else {})},
            kind="answer",
        ):
            yield sse


async def stream_with_envelope(
    stream: AsyncGenerator[str, None], *, question: str, conn_id: str, session_id: str = "",
) -> AsyncGenerator[str, None]:
    """CP-4 — fold the ask stream into ONE ``envelope`` frame, emitted last, and file it.

    The core emits structure and a door renders it: the headline, the body (with every
    prose table lifted into the grid field, so a duplicate table is impossible rather
    than suppressed), the grid, the chart decision, the caveats, the follow-ups and the
    provenance — guard receipts included, as a FIELD a door may drop. Folded from the
    frames the run already emitted, deterministically, with no model call; the fold is
    `pramanyx.answer.envelope.EnvelopeFolder`, the single implementation.

    Emitted AFTER the last frame of the body, because that is the only moment every field
    exists — on the quick path the narrative and the follow-ups stream in after ``done``.
    Persisted onto the turn's row (`attach_envelope`) so a door that was not on the stream
    — a scheduled send, the export, a later reader — selects from the same structure.
    A stream that ends with nothing to say (no headline, body or error) emits nothing.
    """
    from pramanyx.answer.envelope import EnvelopeFolder

    import time as _time

    folder = EnvelopeFolder(question=question, connection_id=conn_id, session_id=session_id)
    turn = _TurnEnvelope(folder=folder, question=question, began=_time.monotonic())
    token = _TURN_ENVELOPE.set(turn)
    try:
        async for event in stream:
            if not turn.carried:          # once a job carries the run, it folds the frames — each once, read or not
                _fold(folder, event)
            yield event
    finally:
        _TURN_ENVELOPE.reset(token)
    # The run's own duration rides with its envelope: the reader's "Completed in" is the run's, not how long a page
    # happened to watch it (2026-12-10: "Completed in 177ms" over "Answered at the time limit (170 s of 120 s)").
    if turn.carried and turn.filed is not None:
        # what its job filed on the row, as filed
        yield _sse("envelope", {"envelope": turn.filed, "took_ms": turn.took()})
        return
    _name_the_model(folder)
    env = folder.finish()
    if not env.has_answer:
        return
    payload = env.model_dump()
    yield _sse("envelope", {"envelope": payload, "took_ms": turn.took()})
    if not turn.carried:                  # a carried run's envelope is filed by its job, when the run ends
        await _file_envelope(turn, payload, env.provenance.investigation_id)


def _name_the_model(folder: Any) -> None:
    """Give the turn's envelope the model that answered, read at the turn's END. The receipt names it too, but a
    receipt is written when the statement has run — before the words under it are written — so an answer whose
    statement no model wrote (a governed reading) carried no model though one had written its sentence. No-op outside
    a metered run, or when no call was answered."""
    try:
        from pramanyx.kernel import metering
        who = metering.answered_by()
        if who:
            folder.feed("receipt_id", {"answered_by": who})
    except Exception as exc:  # noqa: BLE001 — the envelope stands without it
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the model that answered could not be read for the envelope", counter="ask.envelope_model")


@dataclass
class _TurnEnvelope:
    """One ``/ask`` turn's answer envelope (CP-4): folded once, frame by frame, and filed once on the run's row.

    The door (`stream_with_envelope`) folds and files it for a turn it reads to the end. A deep run is a job that goes
    on without a reader (the K1 bridge, `_job_streamed_body`, sets ``carried``), so from then the job folds each frame
    the run streams and files the envelope when the run ends — whether or not anyone is still reading. Until 2026-11-24
    the door did both, so a run whose reader left (a closed panel, a coworker past its deadline) finished with no
    envelope on its row, and the coworker had to keep reading every deep stream to its end for the envelope's sake.
    """
    folder: Any
    question: str
    began: float
    carried: bool = False
    #: The envelope the job filed on the run's row — handed, as filed, to a reader still on the stream (a second fold
    #: would differ from it, by its time at least).
    filed: Optional[dict] = None
    tool_rows: tuple[str, ...] = ()
    settled_narrative: Optional[dict] = None
    #: How long the run took, read once at its end: what the row keeps and what the stream says are one number.
    took_ms: int = 0

    def took(self) -> int:
        """The run's duration in milliseconds, measured the first time it is asked — at the run's end."""
        if not self.took_ms:
            import time as _time
            self.took_ms = max(1, int((_time.monotonic() - self.began) * 1000))
        return self.took_ms


_TURN_ENVELOPE: contextvars.ContextVar[Optional[_TurnEnvelope]] = contextvars.ContextVar(
    "pramanyx_turn_envelope", default=None)


def _fold(folder: Any, event: str) -> None:
    """Feed one SSE frame to the envelope folder; a keep-alive or a line that does not parse is not a frame."""
    if not event.startswith("data: "):
        return
    try:
        frame = json.loads(event[6:])
    except Exception:
        return
    if isinstance(frame, dict) and frame.get("type"):
        folder.feed(str(frame["type"]), frame)


async def _file_envelope(turn: _TurnEnvelope, payload: dict, inv_id: str) -> None:
    """File the folded envelope on the run's row (`attach_envelope`) and let the answer teach the few-shot memory."""
    if not inv_id:
        return
    try:
        from pramanyx.db.history import attach_envelope
        took_ms = turn.took()
        if await asyncio.to_thread(attach_envelope, inv_id, payload, said=turn.folder.said, asked=turn.question,
                                   took_ms=took_ms, steps=turn.folder.steps, tool_rows=turn.tool_rows,
                                   settled_narrative=turn.settled_narrative):
            _remember_answer(inv_id)
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "envelope persistence is best-effort; it was already streamed",
                 counter="ask.envelope_persist")


def _remember_answer(inv_id: str) -> None:
    """PENDING item 24 — a filed quick answer teaches the few-shot memory (`prior_analyses.index_answer` decides
    whether it is clean enough to). Off the stream: the embedding call can be slow or hang, and the reader already
    has the answer, so nothing waits on it. The thread carries the request's context — the organisation the
    tombstone check reads."""
    import contextvars
    import threading

    from pramanyx.tools.prior_analyses import index_answer
    ctx = contextvars.copy_context()
    threading.Thread(target=ctx.run, args=(index_answer, inv_id), daemon=True, name="remember-answer").start()


def build_ask_stream(req: "AskRequest", request: "Request | None") -> AsyncGenerator[str, None]:
    """The composed `/ask` event generator — the ONE source of the ask stream, shared by
    `ask_endpoint` and the agent door (`routers/doors.py`) so both stay byte-identical.

    Resolves the connection + optional user-agent and applies the agent's conn/schema bindings
    (which mutates ``req.schema_name`` and may raise ``HTTPException`` 409) BEFORE building the
    generator — exactly as the endpoint always did — so those surface as HTTP errors, not as
    mid-stream SSE. ``request`` is threaded only for ``_stream_ask``'s signature parity; nothing
    on the path dereferences it (a caller with no HTTP request may pass ``None``)."""
    _thread_door(getattr(req, "session_id", "") or "")
    conn_id = _resolve_conn(req)
    agent = _resolve_ask_agent(req)
    if agent is not None:
        conn_id = _apply_agent_bindings(req, agent, conn_id)
    if req.canvas_id:
        from pramanyx.canvas.scope import resolve_execution_scope
        from pramanyx.canvas import sharing
        from pramanyx.canvas.store import get_canvas
        from pramanyx.security.authz import acting_person
        canvas = get_canvas(req.canvas_id)
        if not canvas or len(canvas.scopes) != 1 or not canvas.primary_connection_id:
            raise HTTPException(404, "Canvas unavailable. Reopen it before asking a question.")
        if request is not None:
            principal = get_principal(request)
            try:
                sharing.require(canvas, acting_person(principal), sharing.VIEW, curator=sharing.is_curator(principal))
            except sharing.NotShared as exc:
                raise HTTPException(403, str(exc)) from None
        scope = resolve_execution_scope(conn_id, req.canvas_id)
        saved = canvas.scopes[0]
        if (scope.connection_id != saved.connection_id or scope.declared_schema != saved.schema_name
                or scope.tables != tuple(saved.tables) or scope.canvas_name != canvas.name):
            raise HTTPException(409, "Canvas scope changed. Reopen it before asking a question.")
        if agent is not None and (
            (agent.connection_id and scope.connection_id != agent.connection_id)
            or (agent.schema_scope and scope.eff_schema != agent.schema_scope)
        ):
            raise HTTPException(status_code=409, detail="Canvas scope conflicts with the agent binding")
        conn_id = scope.connection_id
        req = req.model_copy(update={"connection_id": conn_id, "schema_name": scope.eff_schema})
    _refuse_unless_answerable(request, conn_id)
    from pramanyx.agent.metric_choice import resume
    asked = req.question
    req = resume(req, conn_id)
    if not req.schema_name or req.schema_name == "*":
        from pramanyx.semantic.metrics import ambiguous_dataset, metrics_named_in
        conflict = ambiguous_dataset(m for m in metrics_named_in(req.question, conn_id) if m.status == "approved")
        if conflict:
            raise HTTPException(status_code=409, detail=f"Select a dataset for '{conflict}' before asking again.")
    stream = _stream_ask(req, request, conn_id)
    if req.skip_clarify and not req.clarify_reading and req.clarify_asked:
        from pramanyx.trust.answer_tried import clarification_left
        stream = _stream_leaving(clarification_left(req.clarify_asked, options=req.clarify_options,
                                                    source=req.clarify_source, subject=req.clarify_subject or req.question),
                                 stream)
    # CP-4 — innermost of all: fold every frame the body emits into the one answer
    # envelope and END the stream with it, so the session log and every door above see
    # the finished structure as a frame like any other.
    stream = stream_with_envelope(stream, question=asked, conn_id=conn_id,
                                  session_id=req.session_id or "")
    # Binds the run's trace id (so the quick path is correlated at all)
    # and records request/response, seeing the identity the outer wrappers pin.
    stream = stream_with_session_log(
        stream, question=asked, conn_id=conn_id, door="ask", depth=req.depth,
        canvas_id=req.canvas_id or "", schema=req.schema_name or "",
        purpose=req.purpose or "", agent_id=req.agent_id or "",
        # what the focus says, and only that: SP-15's `{kind, id}` as it always was; FA-2's subject without its empty fields
        focus=req.focus.model_dump(exclude_defaults=True) if getattr(req, "focus", None) else None)
    # ambient session + asker → trace attribution (RC-4: the asker is why LF-2's
    # user field was empty on every headless door — nobody was setting it)
    stream = _stream_with_session(req.session_id, stream, req.principal_ref or "")
    if agent is not None:
        stream = _stream_as_agent(agent, stream)
    return stream


def ask_agent_refusal(req: "AskRequest") -> str:
    """Why this ask cannot run as its ``agent_id``, or "" when it can (or none is set).

    The public form of the persona resolution :func:`build_ask_stream` performs inline, for
    callers that must decide BEFORE a run starts. ``build_ask_stream`` raises its refusals as
    ``HTTPException`` — correct for an HTTP caller, lost for a scheduled one, whose tick has
    already reported the effect as dispatched by the time a submitted job unwraps. Wave H1's
    automation effect asks here first and puts the sentence in its run history instead.

    Same authority, same sentences: this delegates to the very functions the stream uses, so a
    rule can never hold on one path and not the other. Note it mutates ``req.schema_name`` the
    way the stream does — callers pass the request they are about to run, or a probe copy.
    """
    try:
        agent = _resolve_ask_agent(req)
        if agent is not None:
            _apply_agent_bindings(req, agent, _resolve_conn(req))
    except HTTPException as exc:
        return str(exc.detail)
    return ""


@router.post("/ask")
async def ask_endpoint(req: AskRequest, request: Request):
    """One conversational entry — the router picks quick vs deep (auto+transparency).

    Not gated on DEEP_ANALYSIS as a dependency: a quick answer only needs chat access,
    and a deep route is capability-checked inside `_stream_ask` (degrade, never bypass).
    The one door (the plan of record, 2026-11-27): every surface asks here; `/investigate` is this door at deep depth.
    Always on — the `PRAMANYX_UNIFIED_ASK` switch that could turn it off was a feature flag (removed).
    """
    return StreamingResponse(
        build_ask_stream(req, request),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/ask/stream/{session_id}")
async def ask_resume_stream(session_id: str):
    """FL-1b — reattach to the conversation's in-flight deep run.

    The K1 bridge mirrors a job-streamed run's SSE into the frame hub; this
    endpoint replays the snapshot and tails the live remainder, byte-identical
    frames, so the client-side adapter needs no second dialect. ``204`` when
    there is nothing to resume — no run for this conversation, or the run
    already CLOSED (a finished turn reaches a reloading client through the
    session's persisted history; replaying it here would render it twice)."""
    from pramanyx.util.frame_hub import ConsumerLagged, hub
    try:
        consumer = hub().attach(f"ask:{session_id}")
    except KeyError:
        return Response(status_code=204)
    if consumer.closed:
        hub().detach(f"ask:{session_id}", consumer)
        return Response(status_code=204)

    async def _replay() -> AsyncGenerator[str, None]:
        for frame in consumer.snapshot:
            yield frame
        try:
            async for frame in consumer.tail():
                yield frame
        except ConsumerLagged:
            # This consumer fell behind the producer and its view is no longer
            # contiguous. End the stream; the client's next resume GET gets a
            # fresh, complete snapshot.
            return
        finally:
            hub().detach(f"ask:{session_id}", consumer)

    return StreamingResponse(
        _replay(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/ask/prior")
def ask_prior_endpoint(
    connection_id: str = Query(..., description="connection id"),
    question: str = Query(..., max_length=2000, description="the question as typed"),
    principal=Depends(get_principal),
):
    """What is already on record for this exact question here — how many times it was answered,
    when first and last, and the newest answer's headline — so a person sees it BEFORE a run is
    paid for (Home, "Ask, with memory"). A read: nothing runs and no model is called."""
    from pramanyx.db.history import asked_before
    from pramanyx.security.authz import check_owner
    check_owner("connection", connection_id, principal)
    return asked_before(question, connection_id)


@router.get("/ask/context")
def ask_context_endpoint(
    connection: str = Query(..., description="connection id"),
    question: str = Query(..., description="the question to ground"),
    canvas: str = Query("", description="canvas id — scopes the custom-instructions block"),
    principal=Depends(get_principal),
):
    """The grounding-context receipt (flag ``ask.context_receipt``) — the exact
    grounding blocks the SQL writer would be given for this question on this
    connection: schema slice, glossary, governed-metric bindings, ambiguity-ledger
    priors, dialect rules, trusted templates, and the active agent/pack brief.

    The input-side twin of the Trust Receipt. Read-only, deterministic (re-derives
    the same blocks the answer path assembles from the same producers).
    """
    from pramanyx.agent.grounding import build_grounding_context
    from pramanyx.db.connection import open_connection_for
    try:
        db = open_connection_for(connection)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Connection {connection!r} not found")
    try:
        schema = _get_schema_cached(connection, db) or ""
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "grounding receipt: schema fetch best-effort; schema-dependent blocks skipped",
                 counter="ask.context_receipt.schema")
        schema = ""
    ctx = build_grounding_context(question, connection, db=db, schema=schema,
                                  eff_schema=getattr(db, "_schema_name", None),
                                  canvas_id=canvas)
    return {"receipt": ctx.to_dict(), "markdown": ctx.to_markdown()}


def _resolve_ask_agent(req: "AskRequest"):
    """The user-defined agent this ask runs as, or None (no agent_id named)."""
    if not req.agent_id:
        return None
    from pramanyx.custom_agents import get_agent
    from pramanyx.metastore import scoped_to_workspace
    agent = get_agent(req.agent_id)
    if agent is None or not scoped_to_workspace([agent], key="connection_id"):
        raise HTTPException(status_code=404, detail=f"No such agent '{req.agent_id}'")
    if not agent.enabled:
        raise HTTPException(status_code=409, detail=f"agent '{agent.name}' is disabled")
    return agent


def _apply_agent_bindings(req: "AskRequest", agent, conn_id: str) -> str:
    """Enforce the agent's connection + schema bindings on this ask.

    Fail-closed: an EXPLICIT conflicting value is a 409, never a silent
    override; an unset/default value is bound to the agent's. Returns the
    effective connection id."""
    if agent.connection_id:
        if req.connection_id not in (BUILTIN_ID, agent.connection_id):
            raise HTTPException(
                status_code=409,
                detail=f"agent '{agent.name}' is bound to connection "
                       f"'{agent.connection_id}' (asked: '{req.connection_id}')")
        conn_id = agent.connection_id
    if agent.schema_scope:
        if req.schema_name and req.schema_name != agent.schema_scope:
            raise HTTPException(
                status_code=409,
                detail=f"agent '{agent.name}' is scoped to schema "
                       f"'{agent.schema_scope}' (asked: '{req.schema_name}')")
        req.schema_name = agent.schema_scope
    return conn_id


def _current_agent_id() -> str:
    """The active user-agent's id for state seeding ("" when none)."""
    from pramanyx.custom_agents.context import current_agent
    agent = current_agent()
    return agent.id if agent is not None else ""




async def _stream_as_agent(agent, stream: AsyncGenerator[str, None]) -> AsyncGenerator[str, None]:
    """Run the ask stream with the user-agent contextvar active, so the prompt
    brief and the document-retrieval scope see the agent everywhere (threads
    included — ContextThreadPoolExecutor propagates contextvars)."""
    from pramanyx.custom_agents.context import activate_agent, release_agent
    token = activate_agent(agent)
    try:
        yield _sse("agent", {"agent_id": agent.id, "name": agent.name,
                             "connection_id": agent.connection_id,
                             "doc_count": len(agent.doc_ids)})
        async for event in stream:
            yield event
    finally:
        release_agent(token)


#: SSE types the session log needs to notice. Checked as cheap substrings before
#: paying for a JSON parse — the stream is mostly high-frequency delta frames and
#: an observability sink must not tax every one of them.
_SESSION_LOG_SNIFF = ('"start"', '"error"', '"headline"', '"receipt_id"', '"already_running"')


@dataclass
class _TurnEnd:
    """Who writes a door turn's end — its FINAL_RESPONSE — in the session log, which is written once.

    The door writes it (`stream_with_session_log`) when its reader reads the stream to the end. A deep run is a job that
    goes on without a reader (the K1 bridge, `_job_streamed_body`, sets ``carried``), so when the reader leaves first —
    a closed panel, a restarted coworker, a client past its deadline — the end is handed to the job, which writes it
    when the run ends, with the run's own outcome. Until 2026-11-24 the door wrote the reader's cancel as the run's end:
    0237d0fc finished with its report while its trace said it failed ("Cancelled via cancel scope …").
    """
    run_id: str
    door: str
    conn_id: str
    claimed: bool
    t0: float
    carried: bool = False
    #: When the reader left a carried run (ms after the turn began): the end is then the job's to write.
    reader_left_ms: Optional[float] = None
    #: The run's outcome, set by the job when it ends — read by a reader that leaves after that, before reading it.
    outcome: Optional[dict] = None


_TURN_END: contextvars.ContextVar[Optional[_TurnEnd]] = contextvars.ContextVar("pramanyx_turn_end", default=None)


def _write_turn_end(turn: _TurnEnd, outcome: dict) -> None:
    """Write a carried run's end, which its reader did not stay to read: its error as the door would have recorded it,
    then — for a turn the door records (not one the coworker claimed) — its final response, saying when the reader left."""
    from pramanyx.obs import session_log
    if outcome.get("error"):
        session_log.emit(session_log.EXECUTION_ERROR, name=turn.door, trace_id=turn.run_id,
                         investigation_id=outcome.get("inv_id"), conn_id=turn.conn_id, ok=False,
                         payload={"message": str(outcome["error"])[:2000]})
    if turn.claimed:
        return
    import time as _t
    session_log.emit(
        session_log.FINAL_RESPONSE, name=turn.door, trace_id=turn.run_id,
        investigation_id=outcome.get("inv_id"), conn_id=turn.conn_id, ok=bool(outcome.get("ok")),
        duration_ms=round((_t.monotonic() - turn.t0) * 1000, 1),
        payload={**({"headline": outcome["headline"]} if outcome.get("headline") else {}),
                 **({"receipt_id": outcome["receipt_id"]} if outcome.get("receipt_id") else {}),
                 **({"error": str(outcome["error"])[:2000]} if outcome.get("error") else {}),
                 **({"reader_left_ms": turn.reader_left_ms} if turn.reader_left_ms is not None else {})})


async def stream_with_session_log(
    stream: AsyncGenerator[str, None], *, question: str, conn_id: str,
    door: str = "ask", depth: str = "", canvas_id: str = "", schema: str = "",
    purpose: str = "", agent_id: str = "", focus: Optional[dict] = None,
) -> AsyncGenerator[str, None]:
    """Record the run in the session log (flag ``obs.session_log``).

    Takes primitives rather than a request model so every door can use it —
    ``/ask`` (via ``build_ask_stream``) and the
    legacy ``/chat``, which has its own endpoint and would otherwise stay dark.

    Applied INNERMOST so the outer session/agent wrappers have already pinned
    their contextvars by the time this emits — identity attribution then costs
    nothing to thread.

    This is where the quick path stops being invisible. ``new_trace`` is called
    in exactly one place, inside the deep path, so a quick turn minted no trace
    id at all; binding one here means every span the run opens inherits it,
    quick and deep alike, with no change to the emitters themselves.

    On the deep path the investigation keeps its own id for its spans (it is
    created further down, after routing). Rather than fight that, we sniff it off
    the ``start`` frame and record it as ``investigation_id``, so the two
    correlate without either side having to know about the other.

    A no-op wrapper when the flag is off: no id is minted, nothing is parsed.
    """
    from pramanyx.obs import session_log
    if not session_log.enabled():
        async for event in stream:
            yield event
        return

    import json as _json
    import time as _t
    import uuid as _uuid
    from pramanyx import telemetry as _tel

    # A question the coworker asked is a step of the coworker's turn, and its work is recorded INSIDE that turn's
    # trace and that step — not as a second run beside it (`routers/coworker.py`). The turn's own request and end are
    # the coworker's to record, so neither is written again here; a failure still is.
    from contextlib import ExitStack
    from pramanyx.org.context import reset_session_id, set_session_id
    from pramanyx.routers.coworker import claimed_for
    claim = claimed_for(question, conn_id)
    run_id = claim["trace_id"] if claim else _uuid.uuid4().hex[:8]
    inv_id: str | None = None
    failed: str | None = None
    headline: str = ""
    receipt_id: str | None = None
    t0 = _t.monotonic()
    turn = _TurnEnd(run_id=run_id, door=door, conn_id=conn_id, claimed=bool(claim), t0=t0)
    handed_over = False
    # Arc TC, TC-2 — the turn is a run too, named by the same id as its trace: an edit or an action it makes says so
    with ExitStack() as _bound:
        _bound.enter_context(_tel.bind_trace(run_id))
        _bound.enter_context(_tel.bind_run(run_id, "chat"))
        _bound.callback(_TURN_END.reset, _TURN_END.set(turn))   # unwound as the trace's binding is
        if claim:
            _bound.enter_context(_tel.bind_parent_span(claim["span_id"]))
            _bound.callback(reset_session_id, set_session_id(f"coworker:{claim['session']}"))
        if not claim:
            session_log.emit(
                session_log.USER_REQUEST, name=door, trace_id=run_id, conn_id=conn_id,
                payload={"question": question, "depth": depth, "canvas_id": canvas_id,
                         "schema": schema, "purpose": purpose, "agent_id": agent_id,
                         # SP-15 — the object the palette was summoned from ({kind, id}), so
                         # the Ask door's uptake is a reading of the log, not a guess.
                         **({"focus": focus} if focus else {})},
            )
        try:
            async for event in stream:
                if any(h in event for h in _SESSION_LOG_SNIFF):
                    try:
                        frame = _json.loads(event[6:]) if event.startswith("data: ") else {}
                    except Exception:
                        frame = {}
                    kind = frame.get("type")
                    if kind == "start" and frame.get("investigation_id"):
                        inv_id = frame["investigation_id"]
                    elif kind == "headline":
                        # The answer, not just that there was one. A run whose
                        # output was never captured cannot become a test case,
                        # which is what the rest of this arc is for.
                        headline = str(frame.get("headline") or "")[:2000]
                    elif kind == "receipt_id":
                        receipt_id = frame.get("receipt_id")
                    elif kind == "already_running":
                        # handed a run already under way (`agent/one_run.py`): what it was told is its answer
                        headline = headline or str(frame.get("already_running") or "")[:2000]
                    elif kind == "error":
                        failed = str(frame.get("message") or "")[:2000]
                        session_log.emit(
                            session_log.EXECUTION_ERROR, name=door, trace_id=run_id,
                            investigation_id=inv_id, conn_id=conn_id, ok=False,
                            payload={"message": failed},
                        )
                yield event
        except BaseException as exc:
            if turn.carried and isinstance(exc, (asyncio.CancelledError, GeneratorExit)):
                # The reader left a run its job carries on: that is not the run failing. Its end is the job's to write
                # when the run ends (`_job_streamed_body`) — or, when it already has, it is written here from the job's
                # outcome, which this reader left before reading.
                if turn.outcome is None:
                    turn.reader_left_ms = round((_t.monotonic() - t0) * 1000, 1)
                    handed_over = True
                else:
                    handed_over = True
                    _write_turn_end(turn, turn.outcome)
                raise
            # A cancelled or crashed stream must leave the same evidence as a
            # clean failure — otherwise the log's most interesting runs are
            # exactly the ones missing from it. `failed` must be set too, or the
            # finally below closes the run as ok=True and the log calls the
            # crash a success.
            failed = str(exc)[:2000]
            session_log.emit(
                session_log.EXECUTION_ERROR, name=door, trace_id=run_id,
                investigation_id=inv_id, conn_id=conn_id, ok=False,
                error_class=type(exc).__name__,
                payload={"message": str(exc)[:2000]},
            )
            raise
        finally:
            if not claim and not handed_over:
                session_log.emit(
                    session_log.FINAL_RESPONSE, name=door, trace_id=run_id,
                    investigation_id=inv_id, conn_id=conn_id, ok=failed is None,
                    duration_ms=round((_t.monotonic() - t0) * 1000, 1),
                    payload={**({"headline": headline} if headline else {}),
                             **({"receipt_id": receipt_id} if receipt_id else {}),
                             **({"error": failed} if failed else {})},
                )


async def _stream_leaving(left: Optional[dict], stream: AsyncGenerator[str, None]) -> AsyncGenerator[str, None]:
    """Run the ask stream with the clarification the person went ahead without in scope, so the receipt every door of
    the turn writes keeps it (`trust.answer_tried`)."""
    from pramanyx.trust.answer_tried import leave, unleave
    token = leave(left)
    try:
        async for event in stream:
            yield event
    finally:
        unleave(token)


async def _stream_with_session(session_id: str, stream: AsyncGenerator[str, None],
                               principal_ref: str = "") -> AsyncGenerator[str, None]:
    """Run the ask stream with the conversation session contextvar active, so the
    telemetry seam can attribute the investigation trace to its session ambiently
    (MLflow Sessions view) — propagates into the deep-run job + waves like the
    agent persona does. No-op wrapper when there's no session id.

    RC-4 pins the ASKER here too, for the same ambient reason: `trace_identity()` already
    reads `current_user_id()`, so attributing the turn is one contextvar, not a change to
    the telemetry seam. That is why a headless door could go unattributed for so long
    without anything looking broken — the machinery was reading a value nobody set.

    The body-supplied `principal_ref` is honoured ONLY when no authenticated user is
    already in scope. A request cannot name itself into someone else's identity: with the
    identity middleware on, `current_user_id()` is already set from a verified header and
    wins. This is a way for a TRUSTED headless caller to say who it is acting for — never
    a way for any caller to claim to be someone.
    """
    from pramanyx.org.context import (current_user_id, reset_session_id, reset_user_id,
                                    set_session_id, set_user_id)
    token = set_session_id(session_id or "")
    user_token = None
    if principal_ref and not current_user_id():
        user_token = set_user_id(said_asker(principal_ref))
    try:
        async for event in stream:
            yield event
    finally:
        if user_token is not None:
            reset_user_id(user_token)
        reset_session_id(token)


#: The doors that name an outside asker by a prefix of their own (`routers/doors.py`, the MCP client).
_DOOR_PREFIXES = ("api:", "teams:", "slack:", "webhook:", "a2a:", "automation:", "agent-ops")


def said_asker(principal_ref: str) -> str:
    """Who a body says is asking, kept as what it is: a label a caller chose (People, 2026-11-15). Until then it went
    through the identity links and became the request's person, which document access and every write read — so a
    body saying ``slack:U…`` was that linked person, and one saying ``ana@example.com`` was Ana. Now it is never a
    person: a door's own prefix stays as the door wrote it, and anything else is marked ``said:``. A person comes
    from sign-in or a delegation, never from a body."""
    raw = str(principal_ref or "").strip()[:128]
    if not raw:
        return ""
    return raw if raw.startswith(_DOOR_PREFIXES) else f"said:{raw}"


def is_said_asker(who: str) -> bool:
    """Whether ``who`` is a label :func:`said_asker` made — a door's or a caller's word for who asks — and so not a
    person."""
    return str(who or "").strip().lower().startswith((*_DOOR_PREFIXES, "said:"))


def _early(inv_id: str) -> dict:
    """``{"answered_early": <what it says>}`` on a report the person had answered now (punch list 89), else nothing."""
    from pramanyx.agent import answer_now
    return {"answered_early": answer_now.SAID} if answer_now.was_asked(inv_id) else {}


def _job_id_for_investigation(inv_id: str) -> Optional[str]:
    """The kernel job running (or that ran) this investigation — read from the
    journal, where every investigation.* event made inside a job is job-stamped; else
    the job whose payload names it (a row its door made as it claimed the question,
    `agent/one_run.take`, before any job existed — the job names it while queued)."""
    from pramanyx.kernel.ledger import Ledger
    ledger = Ledger.default()
    for e in ledger.events(kind="investigation.created", limit=300):
        if (e.get("payload") or {}).get("investigation_id") == inv_id and e.get("job_id"):
            return e.get("job_id")
    for job in ledger.jobs_where(kinds=["investigation"], limit=300):
        if (job.get("payload") or {}).get("investigation_id") == inv_id:
            return job.get("id")
    return None


@router.post("/investigations/{inv_id}/cancel")
def cancel_investigation_route(inv_id: str):
    """Cancel an in-flight investigation by cancelling its supervised kernel job.
    The job's CancelledError unwinds the stream's finally (which reconciles the
    'running' row to failed); the kernel records the job CANCELLED."""
    from pramanyx.kernel.jobs import kernel
    job_id = _job_id_for_investigation(inv_id)
    if not job_id:
        raise HTTPException(status_code=404, detail="No kernel job found for this investigation")
    cancelled = kernel().cancel(job_id, reason="cancelled on request")
    return {"investigation_id": inv_id, "job_id": job_id, "cancelled": cancelled}


def _update_access(inv_id: str, request: Request, response: Response):
    from pramanyx.agent import analysis_update
    from pramanyx.metastore import accessible_catalog_ids
    from pramanyx.rbac import Permission
    from pramanyx.rbac.agent_gate import is_agent_request
    from pramanyx.rbac.deps import require_permission
    from pramanyx.workspace.context import current_workspace_id

    response.headers["Cache-Control"] = "private, no-store"
    if is_agent_request(request):
        raise HTTPException(403, "Only the person who started this analysis can update it.")
    for permission in (Permission.RESOURCE_READ, Permission.ANALYSIS_RUN):
        require_permission(permission)(request)
    row = analysis_update.owned(inv_id)
    data = row["payload"]
    inv = get_investigation(inv_id)
    visible = accessible_catalog_ids(current_workspace_id())
    if (not inv or not inv.get("session_id") or inv.get("asked_by") != data["author"]
            or inv["connection_id"] != data["connection"]
            or (visible is not None and data["connection"] not in visible)):
        raise HTTPException(404, "This analysis is unavailable.")
    _seen_or_404(inv["session_id"])
    if inv["status"] != "running" and data["state"] in {"open", "queued", "checking"}:
        return {**row, "payload": {**data, "state": "interrupted"}}
    return row


@router.get("/investigations/{inv_id}/scope")
def analysis_scope(inv_id: str, request: Request, response: Response):
    from pramanyx.agent.analysis_update import view
    return view(_update_access(inv_id, request, response))


@router.post("/investigations/{inv_id}/scope")
def update_analysis_scope(inv_id: str, body: ScopeChange, request: Request, response: Response):
    from pramanyx.agent.analysis_update import submit
    if _update_access(inv_id, request, response)["payload"]["state"] == "interrupted":
        raise HTTPException(409, "The analysis stopped. Ask a follow-up.")
    return submit(inv_id, body)


@router.post("/investigations/{inv_id}/review")
def review_answer(inv_id: str, body: ReviewRequest, request: Request, response: Response):
    from pramanyx.agent.answer_review import review
    from pramanyx.rbac import Permission
    from pramanyx.rbac.deps import require_permission
    from pramanyx.routers.record import channel_session

    def load():
        row = _update_access(inv_id, request, response)
        if body.action in ("share", "draft"):
            require_permission(Permission.RESOURCE_WRITE)(request)
        if body.action in ("share", "preview"):
            require_permission(Permission.RESOURCE_EXPORT)(request)
        room = channel_session(row["payload"]["connection"], request, response)[2]
        return room, row, get_investigation(inv_id)

    def authorize(scope, actor):
        from pramanyx.govern import actions
        actions.guard("collab.snapshot", scope, actor=actor)

    return review(inv_id, body, load, authorize)


@router.post("/investigations/{inv_id}/answer-now")
def answer_now_route(inv_id: str, request: Request):
    """Answer now (punch list 89): the person stops a running deep analysis and has it answer from what it has found —
    where cancelling answers nothing. Every place the run decides whether to keep going goes to its write-up, which says
    it was answered early. A person's own word: an agent is refused. 409 for a run that is not running."""
    from pramanyx.agent import answer_now
    from pramanyx.rbac.agent_gate import is_agent_request
    if is_agent_request(request):
        raise HTTPException(status_code=403, detail="answering now is the person's own call; an agent cannot make it")
    inv = get_investigation(inv_id)
    if not inv:
        raise HTTPException(status_code=404, detail="No such investigation")
    if str(inv.get("status") or "") not in ("running", "pending", "started"):
        raise HTTPException(status_code=409, detail="It is not running: there is nothing to answer early.")
    if _queued(inv_id):
        raise HTTPException(status_code=409, detail="It has not started: it is waiting for a free analysis slot, "
                                                    "so there is nothing to answer early. Cancel it instead.")
    answer_now.ask(inv_id)
    return {"investigation_id": inv_id, "answering_now": True}






@router.get("/investigations")
def get_investigations(limit: int = 50, workspace_id: str | None = None, mine: bool = False, offset: int = 0,
                       kind: str = "", q: str = "", status: str = "", run_id: str = ""):
    """Recent investigations/chats. When `workspace_id` is given, only those whose
    connection belongs to that workspace are returned (data-path tenancy). ``mine`` keeps the caller's own questions
    (2026-11-17: a person's own coworker lists theirs, not everyone's); on an install without sign-in there is one
    person, and it changes nothing.

    Pages over every run (R7b, 2026-12-09): ``offset`` with ``limit``, and ``kind`` / ``q`` / ``status`` narrow in the
    store before the page is cut — a search reaches a run of any age, not the newest page. `GET /investigations/counts`
    says how many there are under the same filters."""
    from pramanyx.db.history import RUN_KINDS
    if kind not in RUN_KINDS or status not in ("", "unfinished"):
        raise HTTPException(status_code=422, detail="kind is investigation or chat; status is unfinished")
    rows = list_investigations(limit=max(0, min(int(limit), 1000)), offset=max(0, int(offset)), kind=kind, q=q,
                               status=status, run_id=run_id, **_list_scope(workspace_id, mine))
    return _as_asked(rows)


@router.get("/investigations/counts")
def get_investigation_counts(workspace_id: str | None = None, mine: bool = False, q: str = ""):
    """How many runs there are — every one, under the list's own filters (``q`` searches as the list does): runs, deep
    analyses, conversations, the questions they fold into, how many did not finish, run or wait now, and the oldest
    run's start. The run list's figures are these, so a page of 50 never reads as the whole (R7b)."""
    from pramanyx.db.history import count_investigations
    return count_investigations(q=q, **_list_scope(workspace_id, mine))


def _list_scope(workspace_id: str | None, mine: bool) -> dict:
    """The run list's scope as the store's filters: the caller's own questions (``mine``, with sign-in on) and the
    workspace's connections (``connection_ids``; absent when the workspace names none — every connection)."""
    from pramanyx.db.history import person_now
    from pramanyx.metastore import accessible_catalog_ids
    asked_by = person_now() if mine and not _single_person() else ""
    allowed = accessible_catalog_ids(workspace_id)
    return {"asked_by": asked_by, **({"connection_ids": set(allowed)} if allowed is not None else {})}


@router.get("/investigations/recommendations")
def get_recommendations(workspace_id: str | None = None, limit: int = 100):
    """The deep analyses that recommended something, newest first, each with its recommendations as its report keeps
    them and what became of each (`playbook.outcomes`) — read in the store, over every deep analysis, not the newest
    page of runs of any kind (R7b, 2026-12-09: the Inbox read the newest 20 runs, kept the deep ones — none that day —
    and said "No recommendation in the newest 20 deep analyses" while 254 carried one). ``with_recommendations`` is how
    many deep analyses carry one; ``deep_analyses`` how many finished deep analyses were read; ``runs`` holds the newest
    ``limit`` of them, so a capped page says so."""
    from pramanyx.db.history import deep_runs_with_recommendations
    from pramanyx.playbook.outcomes import load_all_outcomes
    scope = _list_scope(workspace_id, False)
    found, read = deep_runs_with_recommendations(connection_ids=scope.get("connection_ids"))
    cap = max(1, min(int(limit), 1000))
    page = _as_asked(found[:cap])
    ids = {r["id"] for r in page}
    outcomes: dict[str, list] = {}
    for o in load_all_outcomes():
        if o.inv_id in ids:
            outcomes.setdefault(o.inv_id, []).append(o.model_dump())
    return {"runs": [{**r, "outcomes": outcomes.get(r["id"], [])} for r in page],
            "with_recommendations": len(found), "deep_analyses": read, "limit": cap}


def _as_asked(rows: list[dict]) -> list[dict]:
    """Each row's question as it was ASKED (`automations.temporal.ask_of`): a scheduled run's question carries the
    code-written context it was answered under, and a list of recent questions read "[Scheduled-run context — written
    by code, not inferred] …" for every one of them (the coworker's "Asked lately", 2026-11-15). The stored question
    is untouched; only the list shows the ask.

    ``scheduled`` says which rows a schedule ran, read here from the stored question before it is stripped — the one
    place that still sees the code-written context. Home's lead and its standing questions tested the stripped text for
    that context and so never found a scheduled run (R7b, 2026-12-09); a reader tests this field, never the words."""
    from pramanyx.automations.temporal import ask_of, is_scheduled_question
    out = []
    for r in rows:
        raw = str(r.get("question") or "")
        out.append({**r, "question": ask_of(raw) if raw else r.get("question"),
                    "scheduled": is_scheduled_question(raw)})
    return out


@router.get("/investigations/indexed-ids")
def get_indexed_ids():
    from pramanyx.tools.prior_analyses import INVESTIGATIONS_COLLECTION
    from pramanyx.semantic.vector_store import scroll_payloads
    payloads = scroll_payloads(INVESTIGATIONS_COLLECTION)
    return {"ids": [p["inv_id"] for p in payloads if p.get("inv_id")]}


@router.get("/investigations/{inv_id}")
def get_investigation_detail(inv_id: str, principal=Depends(get_principal)):
    from pramanyx.security.authz import check_owner
    check_owner("investigation", inv_id, principal)  # SEC-05: no cross-org read
    inv = investigation_for_reader(inv_id)
    if not inv:
        raise HTTPException(status_code=404, detail="Investigation not found")
    if inv.get("status") == "running":
        inv["progress"] = _progress_of(inv)
    return inv


def _progress_of(inv: dict) -> dict:
    """How far a running run has got — how long it has run, its steps so far and the last one — read off the steps its
    trace records (`session_log` STEP). A run read back while it goes on reads as moving, not stuck: the coworker read
    a bare 'running' four times in half a minute and asked the question again (2026-11-24)."""
    from pramanyx.util.time import age_hours

    out: dict = {"steps": 0, "last_step": "", "running_for_s": None}
    hours = age_hours(str(inv.get("started_at") or ""))
    if hours < 9999:                                        # 9999: a start time that does not parse
        out["running_for_s"] = max(0, int(hours * 3600))
    trace_id = inv.get("trace_id") or ""
    if not trace_id:
        if _queued(str(inv.get("id") or "")):
            out["queued"] = True
        return out
    try:
        from pramanyx.kernel.ledger import Ledger
        from pramanyx.obs import session_log
        from pramanyx.org.context import current_org_id
        steps = Ledger.default().session_events(trace_id=trace_id, kind=session_log.STEP,
                                                org_id=current_org_id() or None, limit=500, ascending=True)
    except Exception as exc:  # noqa: BLE001 — a run's progress is a courtesy; its status stands without it
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "a running run's progress could not be read", counter="investigations.progress")
        return out
    out["steps"] = len(steps)
    if steps:
        out["last_step"] = str((steps[-1].get("payload") or {}).get("tool") or steps[-1].get("name") or "")
        # each step in words, so a reader of the running run sees its stages, not a count (2026-12-10: the coworker drew
        # "Asking: <question>" and nothing else for the whole of a deep run)
        from pramanyx.agent.progress import step_said
        out["stages"] = [step_said(str((e.get("payload") or {}).get("tool") or e.get("name") or ""),
                                   e.get("ok") is not False and (e.get("payload") or {}).get("ok") is not False,
                                   e.get("row_count") if isinstance(e.get("row_count"), int) else None)
                         for e in steps[-40:]]
    elif _queued(str(inv.get("id") or "")):                 # a run that has taken no step may still wait
        out["queued"] = True
    return out


def _queued(inv_id: str) -> bool:
    """A run its door named as it claimed the question (`agent/one_run.take`) whose job still waits for a free slot."""
    from pramanyx.db.history import queued_run_ids
    return bool(inv_id) and inv_id in queued_run_ids()


@router.get("/investigations/{inv_id}/graph")
def get_investigation_graph(inv_id: str, principal=Depends(get_principal)):
    """A deep run's phases, as Agent Ops draws them — read from the run's own report (the analyst's phases, in the order
    they landed). Until 2026-11-27 this read the older graph engine's checkpoint and its fixed topology; one deep engine
    answers now and it keeps no checkpoint, so a run is described by what it recorded. The wire shape is unchanged."""
    from pramanyx.security.authz import check_owner

    check_owner("investigation", inv_id, principal)
    inv = get_investigation(inv_id)
    if not inv:
        raise HTTPException(status_code=404, detail="Investigation not found")
    report = inv.get("report") if isinstance(inv.get("report"), dict) else {}
    phases = [{"phase_id": str(p.get("phase_id") or ""), "phase_name": str(p.get("phase_name") or ""),
               "phase_icon": p.get("phase_icon") or "", "status": str(p.get("status") or ""),
               "summary": p.get("summary") or "", "skipped_reason": p.get("skipped_reason") or ""}
              for p in (report.get("phases") or report.get("investigation_phases") or [])
              if isinstance(p, dict) and not p.get("_hidden")]
    return {
        "investigation_id": inv_id, "status": inv.get("status") or "", "question": inv.get("question") or "",
        "branch": "ada" if phases else "unknown", "topology": [], "phases": phases, "sub_questions": [],
        "interrupt": {"paused": False, "gate": None, "basis": None, "clarify_pending": None},
        "checkpoint": {"exists": False, "step": None, "last_writers": []}, "resume": None,
    }


@router.post("/investigations/{inv_id}/recheck")
def recheck_investigation(inv_id: str, principal=Depends(get_principal)) -> dict:
    """Idea 5 — re-run a chat answer's own query NOW and compare it with what was said: the
    numbers that moved by 5% or more, and whether they are late rows or a restatement. The
    re-check is recorded on the answer. Nothing is sent: the person asking is looking at it."""
    from pramanyx.answer import recheck
    from pramanyx.db.history import get_chat_answer
    from pramanyx.security.authz import check_owner

    check_owner("investigation", inv_id, principal)
    answer = get_chat_answer(inv_id)
    if answer is None:
        raise HTTPException(status_code=404, detail="No chat answer with this id")
    entry = recheck.recheck_and_tell(answer, notify=False)
    return {**entry, "text": recheck.correction_text(answer, entry)
            if entry.get("status") == "changed" else ""}


@router.get("/investigations/{inv_id}/rechecks")
def investigation_rechecks(inv_id: str, principal=Depends(get_principal)) -> dict:
    """Idea 5 — every re-check of a chat answer, oldest first: what its query returned each
    time it was re-run, and whether the person was told. Empty until one ran."""
    from pramanyx.db.history import get_chat_answer
    from pramanyx.security.authz import check_owner

    check_owner("investigation", inv_id, principal)
    answer = get_chat_answer(inv_id)
    if answer is None:
        raise HTTPException(status_code=404, detail="No chat answer with this id")
    return {"investigation_id": inv_id,
            "rechecks": list((answer.get("report") or {}).get("rechecks") or [])}


@router.get("/investigations/{inv_id}/envelope")
def investigation_envelope(inv_id: str, principal=Depends(get_principal)) -> dict:
    """CP-4 — the stored answer envelope: the fields a door selects from.

    For a door that was not on the stream — a scheduled send, an export, a later reader.
    404 when the turn predates the envelope or never settled into one.
    """
    from pramanyx.security.authz import check_owner

    check_owner("investigation", inv_id, principal)
    inv = investigation_for_reader(inv_id)
    if not inv:
        raise HTTPException(status_code=404, detail="Investigation not found")
    # P6 — the envelope the report supports today: a version-1 fold under a concluded report is
    # brought up to the report's figures, exhibits and gaps on read (`envelope_of_report`).
    from pramanyx.answer.envelope import envelope_of_report
    env = envelope_of_report(inv.get("report") or {}, question=str(inv.get("question") or ""))
    if not env:
        raise HTTPException(status_code=404, detail="This answer carries no envelope")
    return env


def _require_export_access(inv: dict, principal) -> None:
    """Apply current catalog and conversation access to each report, including decks."""
    from pramanyx.metastore.sync import require_visible
    from pramanyx.org.context import current_org_id
    from pramanyx.routers.receipt import visible_receipt
    from pramanyx.security.authz import check_owner

    if principal is None:
        return
    check_owner("investigation", inv["id"], principal)
    if inv.get("org_id") != current_org_id() or not inv.get("connection_id"):
        raise HTTPException(404, "Answer unavailable")
    require_visible(inv["connection_id"])
    if inv.get("session_id"):
        _seen_or_404(inv["session_id"])
    elif inv.get("kind") == "chat":
        from pramanyx.db.history import person_now
        if not inv.get("asked_by") or inv["asked_by"] != person_now():
            raise HTTPException(404, "Answer unavailable")
    report = inv.get("report")
    envelope = report.get("envelope") if isinstance(report, dict) else None
    if isinstance(envelope, dict) and (receipt := (envelope.get("provenance") or {}).get("receipt_id")):
        visible_receipt(receipt)


def _report_for_export(inv_id: str, principal) -> dict:
    from pramanyx.security.authz import check_owner

    check_owner("investigation", inv_id, principal)
    inv = investigation_for_reader(inv_id)
    if not inv:
        raise HTTPException(status_code=404, detail="Investigation not found")
    _require_export_access(inv, principal)
    return inv


@router.head("/investigations/{inv_id}/export", include_in_schema=False)
def check_export_access(inv_id: str, principal=Depends(get_principal)):
    """Revalidate a completed transfer without rendering or narrating the report again."""
    from fastapi.responses import Response

    _report_for_export(inv_id, principal)
    return Response(status_code=204, headers={"Cache-Control": "private, no-store"})


@router.get("/investigations/{inv_id}/export")
def export_investigation(inv_id: str, format: str = "pdf", narrate: bool = False,
                         principal=Depends(get_principal)):
    """Download a stored analysis as PDF, PowerPoint, Excel or Word (`format=pdf|pptx|xlsx|docx`). Built from the
    answer's stored report, never from code a model wrote; Excel carries every stored row.

    `narrate=true` prepends an LLM-authored executive summary (best-effort; the
    export still succeeds if the model is slow or unavailable)."""
    from fastapi.responses import Response

    inv = _report_for_export(inv_id, principal)
    fmt = (format or "pdf").lower()
    if fmt not in ("pdf", "pptx", "xlsx", "docx"):
        raise HTTPException(status_code=400, detail="format must be one of pdf, pptx, xlsx, docx")

    # Imported after the authz/existence checks so a caller who may not read this
    # investigation learns nothing about the deployment's configuration, and guarded
    # separately from the render below: `pramanyx.export` pulls the extra's whole dependency
    # closure at import time, and an ImportError here is the same CONFIGURATION state as
    # ExportUnavailable — not a fault. Catching it only around export_report() let the
    # matplotlib import escape as a 500.
    try:
        from pramanyx.export import ExportUnavailable, export_report
    except ImportError as exc:
        logger.warning("export requested but its extra failed to import: %s", exc)
        raise HTTPException(status_code=501, detail=(
            "Report export needs the 'export' extra (reportlab, python-pptx, matplotlib). "
            f"Install it with:  uv sync --extra export   —  underlying import error: {exc}"))

    try:
        # The router resolves the effective currency (org override → profile) and injects
        # it — the platform-side export must not import agent-side settings itself.
        _sym = resolve_currency_symbol(inv.get("connection_id") or "", inv.get("schema_name"))
        data, filename, media_type = export_report(inv, fmt, narrate=narrate, money_symbol=_sym)
    except ExportUnavailable as exc:
        # A deployment without the `export` extra is a CONFIGURATION state, not a fault:
        # say so, and name the fix. A 500 would send the operator hunting a bug.
        logger.warning("export requested but unavailable: %s", exc)
        raise HTTPException(status_code=501, detail=str(exc))
    except Exception:  # never leak a stack trace to the client
        logger.exception("export failed for %s", inv_id)
        raise HTTPException(status_code=500, detail="export failed")
    # Rendering and optional narration can outlast a grant.
    _require_export_access(inv, principal)
    return Response(
        content=data,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "private, no-store"},
    )


@router.get("/exports/answers")
def export_answers_route(ids: str, title: str = "", principal=Depends(get_principal)):
    """Several answers as one PowerPoint deck, in the order given (punch list 92, 2026-11-18): a conversation's answers,
    each drawn from its stored report as its own export draws it. `ids` is a comma-separated list of investigation ids,
    at most 30; each must be the caller's to read, and one that is not, or is gone, refuses the whole deck by name."""
    from fastapi.responses import Response
    from pramanyx.security.authz import check_owner

    wanted = [i for i in dict.fromkeys(x.strip() for x in (ids or "").split(",")) if i]
    if not wanted:
        raise HTTPException(status_code=400, detail="Name the answers the deck is made of (ids=a,b,c)")
    if len(wanted) > 30:
        raise HTTPException(status_code=400, detail="A deck holds at most 30 answers; choose the ones it is for")
    invs = []
    for inv_id in wanted:
        check_owner("investigation", inv_id, principal)
        inv = investigation_for_reader(inv_id)
        if not inv:
            raise HTTPException(status_code=404, detail=f"Answer {inv_id} is not there any more")
        _require_export_access(inv, principal)
        invs.append(inv)
    try:
        from pramanyx.export import ExportUnavailable, export_answers
    except ImportError as exc:
        logger.warning("deck export requested but its extra failed to import: %s", exc)
        raise HTTPException(status_code=501, detail=(
            "Report export needs the 'export' extra (reportlab, python-pptx, matplotlib). "
            f"Install it with:  uv sync --extra export   —  underlying import error: {exc}"))
    try:
        symbols = [resolve_currency_symbol(inv.get("connection_id") or "", inv.get("schema_name")) for inv in invs]
        data, filename, media_type = export_answers(invs, title=title, money_symbols=symbols)
    except ExportUnavailable as exc:
        logger.warning("deck export requested but unavailable: %s", exc)
        raise HTTPException(status_code=501, detail=str(exc))
    except Exception:  # never leak a stack trace to the client
        logger.exception("deck export failed for %s", ",".join(wanted))
        raise HTTPException(status_code=500, detail="export failed")
    for inv in invs:
        _require_export_access(inv, principal)
    return Response(content=data, media_type=media_type,
                    headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "private, no-store"})


@router.delete("/investigations", status_code=200)
def clear_investigations(workspace_id: str | None = None):
    """Bulk-delete investigations the caller can see — platform-wide, or scoped to a
    workspace's connections when `workspace_id` is given. Cascades the RAG vector
    index; the runs' findings stay in the Record, which supersedes and never deletes. Returns a count summary of what was removed."""
    from pramanyx.db.purge import purge_investigations_bulk
    from pramanyx.metastore import accessible_catalog_ids

    allowed = accessible_catalog_ids(workspace_id)
    # allowed is None → unscoped (clear everything); else restrict to those connections.
    return purge_investigations_bulk(None if allowed is None else list(allowed))


@router.delete("/investigations/{inv_id}", status_code=204)
def delete_investigation_endpoint(inv_id: str, principal=Depends(get_principal)):
    """Delete one investigation and its footprint (history row, RAG vector entry). Its
    findings stay in the Record, which supersedes and never deletes. 404 if it doesn't exist."""
    from pramanyx.db.purge import purge_investigation_artifacts
    from pramanyx.security.authz import check_owner
    check_owner("investigation", inv_id, principal)  # SEC-05: no cross-org delete
    counts = purge_investigation_artifacts(inv_id)
    if not counts.get("investigations"):
        raise HTTPException(status_code=404, detail="Investigation not found")


@router.post("/investigations/reindex", dependencies=[gate(Capability.DEEP_ANALYSIS)])
def reindex_investigations():
    from pramanyx.tools.prior_analyses import index_investigation
    rows = list_investigations(limit=1000)
    indexed, skipped = 0, 0
    for row in rows:
        if not row.get("headline"):
            skipped += 1
            continue
        full = get_investigation(row["id"])
        if not full or not full.get("report"):
            skipped += 1
            continue
        key_findings = [f.get("claim", "") for f in (full["report"].get("key_findings") or [])]
        index_investigation(inv_id=row["id"], question=row["question"], headline=row["headline"], key_findings=key_findings, connection_id=row.get("connection_id", ""))
        indexed += 1
    return {"indexed": indexed, "skipped": skipped}


# ── group conversations (2026-11-17) ─────────────────────────────────────────────────────────────────────────────
# The user: "there cannot be shared conversations unless users add other users in it". A thread is its owner's and the
# people they add (`db/history.py`); every door that lists, reads, asks in, renames or deletes one checks that first.
# One a person may not see answers "not found", as one that does not exist does — a guess at an id learns nothing.


def _single_person() -> bool:
    from pramanyx.security.authz import require_identity_enabled
    return not require_identity_enabled()


def _thread_door(session_id: str) -> None:
    """Before a question is asked in a thread: a new thread becomes the asker's; another person's is refused unless
    they were added to it. Each question is asked as the person asking — the request is theirs."""
    if not session_id:
        return
    from pramanyx.db.history import claim_thread, may_see_thread, person_now, thread_people
    people = thread_people(session_id)
    if not people["owner"] and not people["askers"]:
        claim_thread(session_id, person_now())
        return
    if not may_see_thread(session_id, person_now(), single_person=_single_person()):
        raise HTTPException(status_code=404, detail="Session not found")


def _seen_or_404(session_id: str) -> dict:
    from pramanyx.db.history import may_see_thread, person_now, thread_people
    if not may_see_thread(session_id, person_now(), single_person=_single_person()):
        raise HTTPException(status_code=404, detail="Session not found")
    return thread_people(session_id)


def _owner_only(session_id: str, what: str) -> dict:
    """A thread's owner renames it, deletes it and chooses who is in it; on an install without sign-in, the one
    person. A member may leave."""
    from pramanyx.db.history import person_now
    people = _seen_or_404(session_id)
    if not _single_person() and people["owner"] and people["owner"] != person_now():
        raise HTTPException(status_code=403, detail=f"Only {people['owner']}, who began this conversation, {what}.")
    return people


@router.get("/chat-sessions")
def list_chat_sessions_route(conn_id: Optional[str] = None, limit: int = 30):
    """The caller's threads for the threads rail (CI-6a): the ones they began and the ones they were added to — id,
    title, turns, last activity, and who is in it. Org-scoped in the store, like the turns read."""
    from pramanyx.db.history import list_chat_sessions, person_now
    listed = list_chat_sessions(conn_id, limit=limit, person=person_now(), single_person=_single_person())
    return _with_running(listed, conn_id=conn_id or "", person=person_now(), single_person=_single_person())


def _with_running(listed: list[dict], *, conn_id: str, person: str, single_person: bool) -> list[dict]:
    """The list of conversations with the ones that have a turn UNDER WAY: marked ``running`` where listed, and added
    at the top where not — a conversation whose first turn has not been filed yet has no row to list, so the one a
    person most wants to get back to was the one missing (the 2026-12-08 audit). Read from the turns the door is
    carrying (`_RUNNING_TURNS`): the caller's own, in this organisation, on this connection."""
    from pramanyx.org.context import current_org_id
    org = current_org_id() or ""
    at = {str(t.get("session_id")): t for t in listed}
    first: list[dict] = []
    for session_id, turn in list(_RUNNING_TURNS.items()):
        if (turn.get("org") or "") != org or (conn_id and (turn.get("conn") or "") != conn_id):
            continue
        if not single_person and (turn.get("person") or "") != person:
            continue
        if session_id in at:
            at[session_id]["running"] = True
            continue
        first.append({"session_id": session_id, "title": str(turn.get("question") or "")[:200] or "(untitled)",
                      "renamed": False, "turns": 0, "last_at": turn.get("began") or "", "running": True,
                      "owner": turn.get("person") or "", "members": [], "shared": False})
    first.sort(key=lambda t: str(t["last_at"]), reverse=True)
    return first + listed


class ThreadMembersRequest(BaseModel):
    """The people a thread's owner adds: each by the email they sign in with."""
    members: list[str] = Field(default_factory=list, max_length=50)


@router.get("/chat-sessions/{session_id}/people")
def thread_people_route(session_id: str):
    """Who is in a conversation: who began it, who they added, who has asked in it."""
    from pramanyx.db.history import person_now
    people = _seen_or_404(session_id)
    return {**people, "you": person_now(), "single_person": _single_person()}


@router.put("/chat-sessions/{session_id}/members")
def set_thread_members_route(session_id: str, req: ThreadMembersRequest, request: Request):
    """Add people to a conversation, or take them out — its owner's choice, never an agent's. Each must be one of the
    organisation's people when the organisation has a people directory."""
    from pramanyx.rbac.agent_gate import is_agent_request
    if is_agent_request(request):
        raise HTTPException(status_code=403, detail="A person adds people to a conversation; an agent does not.")
    _owner_only(session_id, "chooses who is in it")
    import re as _re

    from pramanyx.db.history import set_thread_members
    from pramanyx.org.context import current_org_id
    from pramanyx.rbac.directory import people as directory
    wanted = [m.strip().lower() for m in req.members if m.strip()]
    bad = [m for m in wanted if not _re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", m)]
    if bad:
        raise HTTPException(status_code=422, detail=f"Not a person's sign-in email: {', '.join(bad[:5])}")
    known = {p.email.lower() for p in directory(current_org_id() or "default")}
    unknown = [m for m in wanted if known and m not in known]
    if unknown:
        raise HTTPException(status_code=422, detail=f"Not one of your organisation's people: {', '.join(unknown[:5])}")
    return {"session_id": session_id, "members": set_thread_members(session_id, wanted)}


@router.delete("/chat-sessions/{session_id}/members/me", status_code=204)
def leave_thread_route(session_id: str):
    """A member leaves a conversation they were added to."""
    from pramanyx.db.history import person_now, set_thread_members
    people = _seen_or_404(session_id)
    me = person_now()
    if me not in people["members"]:
        raise HTTPException(status_code=409, detail="You were not added to this conversation; its owner deletes it.")
    set_thread_members(session_id, [m for m in people["members"] if m != me])


class RenameChatSessionRequest(BaseModel):
    """A thread's user-chosen name. Empty clears it back to the opening question."""
    title: str = Field(default="", max_length=200,
                       description="The thread's display name; empty restores the derived title.")


@router.patch("/chat-sessions/{session_id}")
def rename_chat_session_route(session_id: str, req: RenameChatSessionRequest):
    """Rename a thread (CA-5). The rail's titles were derived from the opening
    question — a good default, a bad permanent name. Org-scoped in the store, like
    every other read and write keyed by a session id."""
    from pramanyx.db.history import rename_chat_session
    _owner_only(session_id, "renames it")
    if not rename_chat_session(session_id, req.title):
        raise HTTPException(status_code=404, detail="Session not found")
    return {"session_id": session_id, "title": req.title.strip()[:200]}


@router.delete("/chat-sessions/{session_id}", status_code=204)
def delete_chat_session_route(session_id: str):
    """Delete a thread and every turn's footprint — history rows, vector entries, the
    title override (CA-5); what its runs found stays in the Record.

    A real delete, not a hidden flag: the History panel's per-run delete already
    removes runs outright, and a thread the user asked to be gone that still steered
    future analysis from the RAG index would be the same lie CA-0 went after.
    """
    from pramanyx.db.purge import purge_chat_session_artifacts
    _owner_only(session_id, "deletes it")
    counts = purge_chat_session_artifacts(session_id)
    # FL-6 — a deep-only thread deletes by UNFILING its runs (they survive for
    # Fleet/agent history); that is a successful delete of the THREAD, so it
    # must not read as "not found" just because no chat row died.
    if not counts.get("investigations") and not counts.get("deep_runs_unfiled"):
        raise HTTPException(status_code=404, detail="Session not found")


@router.get("/chat-sessions/{session_id}/turns")
def get_chat_session_turns(session_id: str):
    _seen_or_404(session_id)
    turns = get_session_turns(session_id)
    if not turns:
        raise HTTPException(status_code=404, detail="Session not found")
    return [period_safe_turn(t) for t in turns]


def _staged_proposal_parts(trace_id: str) -> list[dict]:
    """`data-proposal_staged` parts for the proposals one run staged — the stream's own shape."""
    if not trace_id:
        return []
    from pramanyx.actions.inbox import proposals_for_trace
    return [{"type": "data-proposal_staged", "data": {
                "proposal_id": p.id, "kind": p.kind, "connection_id": p.connection_id,
                "action_id": p.action_id}}
            for p in proposals_for_trace(trace_id)]


from pramanyx.answer.written import as_read as _as_read, written_figures  # noqa: E402 — re-exported: the routers' answers use it
_FIGURE = re.compile(r"\d[\d,]*(?:\.\d+)?")


def narrative_below(narrative: str, headline: str) -> str:
    """The quick answer's narrative as it sits under its headline: no sentence that only repeats the headline's figures
    (the user's rule: never repeat a figure below an answer — LuxExperience's breakdown, 2026-11-27, listed all five
    platforms in the headline and again under it), and no figure written bare ("2643155.28" → "2,643,155.28")."""
    def norm(fig: str) -> str:
        f = fig.replace(",", "")
        return f.rstrip("0").rstrip(".") if "." in f else f
    said = {norm(f) for f in _FIGURE.findall(headline or "")}
    kept = []
    for sent in re.split(r"(?<=[.!?])\s+", (narrative or "").strip()):
        figs = {norm(f) for f in _FIGURE.findall(sent)}
        if len(figs) >= 2 and figs <= said:      # a list of the headline's figures said again — one figure with a
            continue                             # point of its own ("57% … B trails far behind") stays
        kept.append(sent)
    return written_figures(" ".join(kept).strip())


_BARE_FIGURE = re.compile(r"(?<![\w$€£¥.,])(\d[\d,]*(?:\.\d+)?)(?![\d,.]*\s*(?:%|USD|EUR|GBP|JPY|CHF|INR|AUD|CAD)\b)")


def sign_money(text: str, columns: list, rows: list, units: Optional[dict]) -> str:
    """A bare figure in an answer's sentence that IS a cell of one of its money columns, written with that column's
    currency sign: "Completed orders average 87.23 in order value" over a USD column reads "$87.23" (theLook,
    2026-11-30 — the table said dollars, the headline said nothing). Only where the money columns share one currency,
    and only for a figure the column actually holds."""
    from pramanyx.knowledge.triage import currency_symbol
    money = {str(c): str(u).split(":", 1)[1] for c, u in (units or {}).items() if str(u).startswith("currency:")}
    if not text or not money or len(set(money.values())) != 1:
        return text
    sym = currency_symbol(next(iter(money.values())))
    if not sym:
        return text
    idx = [i for i, c in enumerate(columns or []) if str(c) in money]
    cells: set = set()
    for r in (rows or [])[:200]:
        for i in idx:
            try:
                cells.add(round(float(str(list(r)[i]).replace(",", "")), 2))
            except (TypeError, ValueError, IndexError):
                pass

    def put(m: "re.Match") -> str:
        try:
            v = round(float(m.group(1).replace(",", "")), 2)
        except ValueError:
            return m.group(0)
        return f"{sym}{m.group(1)}" if v in cells else m.group(0)
    signed = _BARE_FIGURE.sub(put, text)
    # A writer may put the ISO code before the value. Once a verified
    # cell carries its own sign, keep just one currency indicator.
    code = next(iter(money.values()))
    return re.sub(rf"\b{re.escape(code)}\s+(?={re.escape(sym)}\d)", "", signed)


# `written_figures` lives with the answer (`pramanyx.answer.written`): the deep report is written by it too.


def figures_as_written(text: str, columns: list, rows: list, units: Optional[dict], sym: str = "",
                       codes: Optional[set] = None) -> str:
    """A sentence under an answer's headline written as the headline is: separators, a code after a figure as its sign,
    a bare cell of a money column with that column's sign, the dataset's confirmed currency. The narrative and each
    "What stands out" line go through it (theLook's canvas, 2026-11-30: the title said "$48,281.45" and the line beneath
    "Swim ranks fifth at 24397.24"); the coworker draws the same lines from the same event."""
    return sign_money(_apply_currency(written_figures(_as_read(text, columns, rows)), sym, codes),
                      columns, rows, units)   # the headline's order


_ATTEMPTS_DUMP = re.compile(r"(?:<failed_attempts>.*?</failed_attempts>\s*)?<last_exception>.*?</last_exception>"
                            r"|<failed_attempts>.*?</failed_attempts>", re.S | re.I)


def _stop_words(error: object) -> str:
    """Why a run stopped, in one line: a provider library's retry transcript stored before 2026-12-10 is read down to its
    cause (`kernel.errors.legible`) where it stands in the sentence, the words around it kept."""
    from pramanyx.kernel.errors import COMPONENT_UNAVAILABLE, component_failure, legible
    text = str(error or "")
    if component_failure(text):
        return COMPONENT_UNAVAILABLE
    text = _ATTEMPTS_DUMP.sub(lambda m: legible(m.group(0)), text)
    return " ".join(text.split())


def _stopped_report_of(t: dict) -> Optional[dict]:
    """The report a stopped run's kept stages make (`analyst.stopped_report`), or None when they returned no rows."""
    try:
        from pramanyx.agent.analyst import stopped_report
        why = _stop_words(t.get("error"))
        why = why.split(": ", 1)[1] if why.startswith("Stopped before answering") and ": " in why else why
        why = re.split(r"\s+It had finished \d+ stage", why)[0].strip() or "it stopped"
        return stopped_report({"question": t.get("question") or "", "investigation_phases": t.get("stopped_stages")},
                              why, str(t.get("connection_id") or ""))
    except Exception as exc:  # noqa: BLE001 — the run still reopens on why it stopped
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "a stopped run's kept stages could not be drawn as a report", counter="investigations.stopped_report")
        return None


def _turn_to_ui_messages(t: dict) -> list[dict]:
    """One stored chat turn as an AI-SDK `UIMessage` pair (CA-1).

    The persisted form and the streamed form are the same shape: text parts carry
    the prose (channel-stamped exactly as the live adapter stamps them), typed
    ``data-*`` parts carry the structure, and the web client's ``projectTurn``
    derives the turn from either without knowing which it got. That equivalence is
    what let the client's 40-field manual restore literal be deleted — restoring a
    thread is ``setMessages`` and nothing else.

    An interrupted turn carries a ``data-error`` part with the shared uncertainty
    sentence (kernel/jobs.py UNCERTAIN_RESULT): the partial it produced renders,
    and the tail says plainly that it is missing — a partial presented as complete
    is a worse lie than not restoring it.

    FL-6 — a DEEP row (kind='investigation') restores as the same wire shape the
    live run streamed: one ``data-answer_report`` part (the client's
    ``projectDeepReport`` renders the full report from it), a ``data-error`` tail
    for a non-complete status, and the investigate mode on the user message so
    the loading chrome keys correctly. A deep row that ended without a report
    restores as its question + the honest error alone.
    """
    from pramanyx.kernel.jobs import UNCERTAIN_RESULT

    t = period_safe_turn(t)
    # the answer's public receipt, as the stream sent it: its sources and "Why this number" are drawn from it
    receipt = [{"type": "data-receipt_id", "data": {"receipt_id": t["receipt_id"]}}] if t.get("receipt_id") else []
    # the answer object, as filed — LAST, where the live stream sends it (`stream_with_envelope`): a reopened thread draws
    # the same envelope the turn drew live, not one rebuilt from its parts. Absent on a turn filed before envelopes.
    envelope = [{"type": "data-envelope", "data": {"envelope": t["envelope"]}}] if isinstance(t.get("envelope"), dict) else []
    # the work it did, as the stream sent it, and how long it took: the turn's line reads "Completed in … · N steps" again
    work = [{"type": "data-converse_step", "data": step} for step in t.get("steps") or []]
    took = {"took_ms": t["took_ms"]} if t.get("took_ms") else {}

    if (t.get("kind") or "chat") == "investigation":
        parts = []
        status = t.get("status") or "complete"
        # a run that stopped and kept only the stages it finished: the report those stages make, opening on why it
        # stopped — as a run that stops now publishes it (`analyst.stopped_report`). Until 2026-12-10 such a run reopened
        # as its error alone ("no report was written" over six statements that had returned rows).
        if not t.get("deep_report") and status in ("failed", "cancelled", "timed_out") and t.get("stopped_stages"):
            t = {**t, "deep_report": _stopped_report_of(t)}
        old = t.get("deep_report") or {}
        if old.get("stopped"):
            # Old runs counted the intake specification as measured results.
            from pramanyx.kernel.errors import component_failure
            why = str(old["stopped"])
            if component_failure(why) or not any(p.get("phase_id") != "intake" for p in old.get("phases") or []):
                sanitized = _stopped_report_of({**t, "error": why, "stopped_stages": old.get("phases")})
                t = {**t, "deep_report": sanitized, "error": _stop_words(why)}
                if not sanitized:
                    status = "failed"
                    envelope = []
                    receipt = []
        if t.get("deep_report"):
            parts.append({"type": "data-answer_report", "data": {
                "answer_report": t["deep_report"],
                "query_mode": "investigate",
                "investigation_id": t["id"],
            }})
        parts.extend(receipt)
        parts.extend(work)
        if status == "handed_back":
            # An agent's repeat, handed the run of its question already under way (`agent/one_run.py`): nothing of its
            # own to replay, and nothing uncertain — the run it names answers the question.
            rid = str(t.get("handed_to") or "")
            parts.append({"type": "text", "state": "done", "text": (
                f"This question was already being analysed{f' (run {rid})' if rid else ''}, so it was handed that run "
                "rather than analysed twice.")})
        elif status != "complete":
            # why it stopped and what it had finished, in its own record's words (2026-12-08) — else that nothing said
            why = _stop_words(t.get("error"))
            parts.append({"type": "data-error", "data": {
                "message": (f"This deep analysis ended as {status}: {why}" if why
                            else f"This deep analysis ended as {status} — {UNCERTAIN_RESULT}."),
            }})
        parts.extend(envelope)
        return [
            {"id": f"{t['id']}-q", "role": "user",
             "parts": [{"type": "text", "text": t.get("question") or ""}],
             "metadata": {"mode": "investigate", "asked_by": t.get("asked_by") or ""}},
            {"id": t["id"], "role": "assistant", "parts": parts, **({"metadata": took} if took else {})},
        ]

    parts: list[dict] = [*work]
    if t.get("clarify"):
        parts.append({"type": "data-clarify", "data": t["clarify"]})
    elif t.get("headline"):
        parts.append({
            "type": "text", "text": t["headline"], "state": "done",
            "providerMetadata": {"pramanyx": {"channel": "headline"}},
        })
        parts.append({"type": "data-headline", "data": {"headline": t["headline"]}})
    if t.get("sql"):
        parts.append({"type": "data-sql", "data": {"sql": t["sql"]}})
    if t.get("columns"):
        parts.append({"type": "data-columns", "data": {"columns": t["columns"]}})
    if t.get("rows"):
        parts.append({"type": "data-rows", "data": {"rows": t["rows"]}})
    if t.get("chart_type"):
        parts.append({"type": "data-chart_type", "data": {"chart_type": t["chart_type"]}})
    if t.get("tables_used"):
        parts.append({"type": "data-tables_used", "data": {"tables": t["tables_used"]}})
    if t.get("latest_recheck"):
        # Idea 5 — the answer was re-checked and a number it gave has moved since. Only a
        # re-checked turn carries the part; every other turn restores exactly as before.
        parts.append({"type": "data-recheck", "data": t["latest_recheck"]})
    if t.get("intent") or t.get("approach"):
        parts.append({"type": "data-analysis", "data": {
            "intent": t.get("intent") or "", "steps": t.get("approach") or [],
        }})
    # WIRE-NAME BOUNDARY — the stored key is `insight` (report_json["insight"], a
    # persisted identity); the wire part is `narrative`, the platform's own word.
    if t.get("insight"):
        parts.append({"type": "data-narrative", "data": t["insight"]})
    if t.get("overview_report"):
        parts.append({"type": "data-overview_report",
                      "data": {"overview_report": t["overview_report"]}})
    # The approval cards the turn staged. The live `proposal_staged` frame is not stored, so a
    # reopened chat drew none (CT-5's survey: every proposal kind); the proposals the turn's
    # run staged are found by its trace and sent as the same part the stream sent.
    parts.extend(_staged_proposal_parts(t.get("trace_id") or ""))
    parts.extend(receipt)
    if (t.get("status") or "complete") == "interrupted":
        parts.append({"type": "data-error", "data": {
            "message": f"This answer was interrupted — {UNCERTAIN_RESULT}.",
        }})
    elif t.get("team_run"):
        # This is an opaque pointer. The team reader authorizes access on open.
        parts.append({"type": "data-done", "data": {"team_run": t["team_run"], "has_receipt": False}})
    elif t.get("sql"):
        # The turn id IS the receipt key; the receipt surface 404-noops gracefully
        # if this turn predates receipts.
        parts.append({"type": "data-done", "data": {"has_receipt": True, "inv_id": t["id"]}})
    elif t.get("status") == "complete" and envelope and not (t.get("clarify") or t.get("metric_prompt")):
        # A saved answer can explain why a figure was withheld. An export
        # handle does not make it a verified reading or a SQL receipt.
        parts.append({"type": "data-done", "data": {"has_receipt": False, "stored_report_id": t["id"]}})
    parts.extend(envelope)
    return [
        # Who asked it (group conversations, 2026-11-17): '' for a turn from before that was kept.
        {"id": f"{t['id']}-q", "role": "user",
         "parts": [{"type": "text", "text": t.get("question") or ""}],
         "metadata": {"asked_by": t.get("asked_by") or ""}},
        {"id": t["id"], "role": "assistant", "parts": parts, **({"metadata": took} if took else {})},
    ]


@router.get("/chat-sessions/{session_id}/messages")
def get_chat_session_messages(session_id: str, canvas_id: Optional[str] = None):
    """The thread as AI-SDK ``UIMessage[]`` (CA-1) — thread selection on the web
    is ``setMessages`` over this, the same shape the live stream accumulates.
    Org-scoped in the store, like the turns read. In a conversation more than one person is in, each question says
    who asked it."""
    _seen_or_404(session_id)
    turns = get_session_turns(session_id)
    if not turns:
        raise HTTPException(status_code=404, detail="Session not found")
    if canvas_id and any(t.get("canvas_id") != canvas_id for t in turns):
        raise HTTPException(409, "Conversation belongs to another canvas.")
    return [m for t in turns for m in _turn_to_ui_messages(t)]


@router.get("/chat-sessions/{session_id}/running")
def get_chat_session_running(session_id: str, canvas_id: Optional[str] = None):
    """The turn this conversation has under way, ``{question, kind}``, or 404 when none is — for a page that comes back
    to the conversation before the turn is filed: it shows the question while the reattached stream finishes the answer.
    Only to the person who asked it (on an install without sign-in, the one person)."""
    from pramanyx.db.history import person_now
    from pramanyx.org.context import current_org_id
    running = _RUNNING_TURNS.get(session_id)
    if (running is None or running.get("org", "") != (current_org_id() or "")
            or (not _single_person() and running.get("person") != person_now())):
        raise HTTPException(status_code=404, detail="No turn under way")
    if canvas_id and running.get("canvas") != canvas_id:
        raise HTTPException(409, "Conversation belongs to another canvas.")
    return {"question": running["question"], "kind": running.get("kind", "")}


def _running_session_of(inv_id: str) -> str:
    """The conversation a run that is still under way belongs to, or "" — for a run that is not running, has no
    conversation, or does not exist."""
    from pramanyx.db.history import get_investigation
    row = get_investigation(inv_id) or {}
    if str(row.get("status") or "") not in ("running", "paused"):
        return ""
    return str(row.get("session_id") or "")


@router.get("/investigations/{inv_id}/messages")
def get_run_messages(inv_id: str):
    """One run as the conversation draws it, ``{session_id, messages}`` — the conversation it was part of, or the run
    alone (`get_run_turns`). A past run opens in the one conversation, as a thread does, not in a panel of its own."""
    from pramanyx.db.history import get_run_turns
    session, turns = get_run_turns(inv_id)
    if not turns:
        # A run still under way has no turn to draw yet — but the conversation it is in can be opened, and the page
        # reattaches to its stream there (`GET /ask/stream/{session}`). Until 2026-12-09 this said "No finished run by
        # that id", so a running run could be reached from nowhere (the 2026-12-08 audit) and ⌘K re-asked it instead.
        under_way = _running_session_of(inv_id)
        if under_way:
            _seen_or_404(under_way)
            return {"session_id": under_way, "messages": [], "running": True}
        raise HTTPException(status_code=404, detail="No finished run by that id")
    if session:
        _seen_or_404(session)
    return {"session_id": session, "messages": [m for t in turns for m in _turn_to_ui_messages(t)]}


@router.get("/answer/{connection_id}/{inv_id}/receipt")
def get_answer_receipt(connection_id: str, inv_id: str):
    """K3-wide Trust Receipt for an agentic (deep-analysis) answer report — executed
    queries, input tables, registered metrics + B-7 enforcement verdict. 404 for
    investigations produced before receipts."""
    from pramanyx.kernel.ledger import Ledger
    # natural_key stays `ada:` — a persisted storage identity; renaming it would
    # orphan every receipt written before this rename. Only the URL path is de-deep-analysis'd.
    rec = Ledger.default().receipt(f"ada:{connection_id}:{inv_id}")
    from pramanyx.routers.receipt import require_receipt_sources
    return require_receipt_sources(rec, connection_id=connection_id)


@router.get("/ada/{connection_id}/{inv_id}/receipt", deprecated=True)
def get_ada_receipt(connection_id: str, inv_id: str):
    """@deprecated Use `/answer/{connection_id}/{inv_id}/receipt`. Kept one release
    for the acronym→answer rename (REC-U9)."""
    return get_answer_receipt(connection_id, inv_id)


@router.get("/chat/{connection_id}/{turn_id}/receipt")
def get_chat_receipt(connection_id: str, turn_id: str):
    """K3-wide Trust Receipt for a chat answer — the executed SQL, input tables,
    registered metrics available, and the guards that fired this turn. Makes
    every user-facing number self-justifying, not just explorer findings. 404
    until the answer is produced under the receipt-emitting path (older turns
    have none)."""
    from pramanyx.kernel.ledger import Ledger
    rec = Ledger.default().receipt(f"chat:{connection_id}:{turn_id}")
    from pramanyx.routers.receipt import require_receipt_sources
    return require_receipt_sources(rec, connection_id=connection_id)


def _record_acceptance(inv_id: str, outcome, req: "OutcomeRequest", principal):
    """CB-2 — on accept, decide the review now: the baseline measured with the answer's own
    definition (`report.spec`) and the date the platform asks whether it worked. Best-effort: a
    connection that cannot be measured leaves a note on the record, never a failed acceptance."""
    from pramanyx.playbook.outcomes import record_acceptance
    inv = get_investigation(inv_id) or {}
    report = inv.get("report") if isinstance(inv.get("report"), dict) else {}
    spec = report.get("spec") if isinstance(report, dict) else None
    connection_id = str(inv.get("connection_id") or "")
    accepted_by = _who_decided(principal)
    try:
        from pramanyx.db.measure import run_sql_for
        run_sql = (run_sql_for(connection_id, internal=True) if (spec and connection_id)
                   else (lambda sql: ([], [], "no connection")))
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the acceptance baseline could not open the connection; recorded unmeasured",
                 counter="outcomes.baseline_connection", conn_id=connection_id or None)
        why = f"connection unavailable: {str(exc)[:120]}"
        run_sql = lambda sql: ([], [], why)  # noqa: E731
    # Phase 1 of the 2027 study: the review date is PROPOSED from the connection's learned settling
    # lag when the person named none, so the review reads settled days; the decision below records
    # which rule set it. One date — the outcome record's and the decision's are the same day.
    from datetime import datetime as _datetime, timezone as _timezone
    now = _datetime.now(_timezone.utc)
    review_days, review_on_why = req.review_days, ""
    if review_days and int(review_days) > 0:
        review_on_why = f"{int(review_days)} days, as the person asked"
    else:
        from pramanyx.record.decisions import propose_review_on
        review_on, review_on_why = propose_review_on(connection_id, now)
        review_days = max((_datetime.fromisoformat(review_on).date() - now.date()).days, 1)
    outcome = record_acceptance(outcome, spec=spec, connection_id=connection_id, accepted_by=accepted_by,
                                run_sql=run_sql, review_days=review_days, now=now)
    _book_recommendation_decision(outcome, chosen="accept", decided_by=accepted_by, connection_id=connection_id,
                                  req=req, spec=spec, review_on_why=review_on_why)
    return outcome


def _book_recommendation_decision(outcome, *, chosen: str, decided_by: str, connection_id: str,
                                  req: "OutcomeRequest", spec: Optional[dict], review_on_why: str = "") -> None:
    """The acceptance (or decline) IS a decision; book it as a by-product (the 2027 study §K,
    `pramanyx/record/byproducts.py`). Best-effort: the outcome record stands when the booking fails."""
    try:
        from pramanyx.record.byproducts import decision_from_recommendation, expectation_from
        exp_fields = req.expectation.model_dump() if req.expectation is not None else None
        default_metric = (spec or {}).get("metric_label") or req.metric_name or ""
        expectation = expectation_from(exp_fields, default_metric=default_metric) if exp_fields is not None else None
        decision_from_recommendation(outcome, chosen=chosen, decided_by=decided_by or "unidentified",
                                     connection_id=connection_id, expectation=expectation,
                                     review_on=(outcome.review_at or "")[:10], review_on_why=review_on_why)
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "booking the decision in the Record is best-effort; the acceptance itself is logged",
                 counter="record.decision_from_recommendation", conn_id=connection_id or None)


def _who_decided(principal) -> str:
    """Who accepted or declined: the signed-in person, else the one the request acts for — never a
    name a client sends. Bare, as the playbook's outcome records have always kept it."""
    for attr in ("user_id", "email", "id", "sub", "name"):
        v = getattr(principal, attr, "") if principal is not None else ""
        if v:
            return str(v)
    from pramanyx.security.authz import caller
    return caller()


@router.post("/investigations/{inv_id}/recommendations/{rec_index}/outcome", status_code=201)
def log_recommendation_outcome(inv_id: str, rec_index: int, req: OutcomeRequest, principal=Depends(get_principal)):
    from pramanyx.playbook.outcomes import log_outcome, update_playbook_success_rates
    outcome = log_outcome(inv_id=inv_id, rec_index=rec_index, rec_text=req.rec_text, status=req.status, metric_name=req.metric_name, metric_before=req.metric_before, metric_after=req.metric_after)  # type: ignore[arg-type]
    if req.status == "accepted":
        try:
            outcome = _record_acceptance(inv_id, outcome, req, principal)
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "recording the acceptance baseline is best-effort; the acceptance itself is logged",
                     counter="outcomes.baseline")
    if req.status in ("verified", "implemented", "rejected"):
        # Phase 1 of the 2027 study: a decline before any acceptance is itself a decision (chosen:
        # decline); an answer after one is the decision's OUTCOME against its expectation.
        try:
            from pramanyx.record import decisions as _decisions
            from pramanyx.record.byproducts import outcome_from_review_answer
            _src = _decisions.Source(kind="recommendation", ref=outcome.id)
            if _decisions.latest_decision(_src) is None and req.status == "rejected":
                _inv = get_investigation(inv_id) or {}
                _report = _inv.get("report") if isinstance(_inv.get("report"), dict) else {}
                _book_recommendation_decision(outcome, chosen="decline", decided_by=_who_decided(principal),
                                              connection_id=str(_inv.get("connection_id") or ""), req=req,
                                              spec=_report.get("spec") if isinstance(_report, dict) else None)
            else:
                outcome_from_review_answer(outcome, status=req.status, answered_by=_who_decided(principal))
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "booking the outcome in the Record is best-effort; the answer itself is logged",
                     counter="record.outcome_from_review")
        update_playbook_success_rates()
    return outcome.model_dump()


@router.get("/investigations/{inv_id}/outcomes")
def get_investigation_outcomes(inv_id: str):
    from pramanyx.playbook.outcomes import load_outcomes_for_inv
    return [o.model_dump() for o in load_outcomes_for_inv(inv_id)]


# ── Evidence Ledger endpoints ─────────────────────────────────────────────────
# Served from the Record since 2026-11-30 (`record/deep_findings`): a deep analysis's findings are claims there, in the
# shape these routes have always returned, and a review is a new version naming the person — never an update.

class EvidenceFeedbackRequest(BaseModel):
    feedback: str   # "validated" | "disputed" | "needs_context"
    note: Optional[str] = None
    #: disputed, on a finding: what is true instead. A hypothesis takes only the note (why it is false).
    corrected: Optional[str] = None


def _connection_of_investigation(inv_id: str) -> str:
    row = get_investigation(inv_id) or {}
    return str(row.get("connection_id") or "")


@router.get("/investigations/evidence/recent")
def get_recent_evidence(connection_id: str, canvas_id: Optional[str] = None, limit: int = 50):
    """Return recent evidence claims across a scope (connection, optionally a canvas),
    newest-first — the scope-level Evidence layer: the deep findings the Record holds for the
    scope's investigations, as they now stand.

    Registered before /investigations/{inv_id}/evidence so the literal 'evidence'
    segment can't be captured as an investigation id.
    """
    from pramanyx.db.history import list_investigation_ids
    from pramanyx.record import deep_findings
    inv_ids = list_investigation_ids(connection_id, canvas_id)
    return [deep_findings.as_evidence(c)
            for c in deep_findings.recent(connection_id, inv_ids, max(1, min(int(limit), 500)))]


@router.get("/investigations/{inv_id}/evidence")
def get_investigation_evidence(inv_id: str):
    """Return all evidence claims for an investigation, in the order found — its deep findings as the Record holds
    them now. ``confidence`` is null: not counted, so not shown."""
    from pramanyx.record import deep_findings
    conn = _connection_of_investigation(inv_id)
    return [deep_findings.as_evidence(c) for c in deep_findings.of_investigation(conn, inv_id)]


@router.post("/investigations/{inv_id}/evidence/{claim_id}/feedback")
def submit_claim_feedback(inv_id: str, claim_id: str, req: EvidenceFeedbackRequest,
                          principal=Depends(get_principal), request: Request = None):
    """A person's review of a finding, booked in the Record as a new version naming them: validated confirms a
    measured finding, disputed marks it wrong (a finding with the corrected wording, a hypothesis with why), needs
    context records the review. Returns the finding as it now stands; 422 says why a review was refused."""
    from pramanyx.record import claims as _record_claims
    from pramanyx.record import deep_findings
    from pramanyx.security.authz import acting_person
    VALID = set(deep_findings.FEEDBACK)
    if req.feedback not in VALID:
        raise HTTPException(status_code=422, detail=f"feedback must be one of {VALID}")
    if req.feedback == "validated" and request is not None:
        from pramanyx.rbac.agent_gate import is_agent_request
        if is_agent_request(request):
            raise HTTPException(status_code=403, detail="a validation is a person's own click; an agent cannot give one")
    found = deep_findings.resolve(_connection_of_investigation(inv_id), inv_id, claim_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Claim not found")
    try:
        updated = deep_findings.review(found, req.feedback, by=acting_person(principal),
                                       note=req.note or "", corrected=req.corrected or "")
    except _record_claims.ClaimRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return deep_findings.as_evidence(updated)
