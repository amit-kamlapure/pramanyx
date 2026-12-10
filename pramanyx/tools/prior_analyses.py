"""Index and search past investigations — and the few-shot SQL memory — via semantic search.

Written from:
  - the ``investigation_index`` ingestion sink (agent/bootstrap.py) when a deep run completes;
  - :func:`index_answer` when a quick answer's envelope is filed (routers/investigations.py ``_fold_envelope``).
Read from (2026-12-09 — until then NO prompt read it, whatever this said: 897 examples and 570 investigations
were indexed on the live install and shown only on ``GET /ask/context``):
  - the quick answer's SQL writer, through the one context builder (`agent/grounding.sql_examples` →
    :func:`accepted_examples`): the queries of answers a person said were right, each cited on the answer's receipt;
  - the statement miner (`sql/query_log_miner`) and the History page's "indexed" mark (the investigations collection).
The investigation "cache hit" reader (`find_similar_investigation`) had no caller and is gone.

PENDING item 24 (the ML review's point 2, at answer time): this memory is the self-improving loop that exists without
training, and it learned from almost nothing — only deep runs wrote to it, never a quick answer or a chat turn; a
query a person rejected stayed an example forever; nothing checked the guards before a query was remembered; every
deep sub-query was filed under the top-level question although the SQL writer searches it by hypothesis; deleting
an investigation left its SQL examples behind; and a dead vector store or embedder was indistinguishable from "no
similar question was ever asked". Now every clean answer is remembered, the verdict store is the tombstone every
write and read checks (:func:`pramanyx.feedback.verdicts.overruled`), and an unreachable memory is said.
"""
from __future__ import annotations

import hashlib
import logging
import re
import time

logger = logging.getLogger(__name__)

INVESTIGATIONS_COLLECTION = "pramanyx_investigations"
SQL_EXAMPLES_COLLECTION   = "pramanyx_sql_examples"


# ── Saying so — an unreachable memory is never "nothing similar" ──────────────

_LAST_SAID: dict[str, float] = {}
_SAY_EVERY_S = 60.0


def _said(exc: BaseException, what: str, counter: str) -> str:
    """Count every time the memory could not be reached, log it (and journal it) at most once a minute per kind, and
    return the reason a reader can be shown. Once a minute because a dead embedder fails EVERY answer: a warning per
    answer would drown the log it is meant to be read in."""
    now = time.monotonic()
    if now - _LAST_SAID.get(counter, float("-inf")) >= _SAY_EVERY_S:
        _LAST_SAID[counter] = now
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, f"few-shot memory: {what}", counter=counter)
    else:
        try:
            from pramanyx.stats import stats
            stats.inc(f"tolerated.{counter}")
        except Exception:  # noqa: BLE001 — counting must never cost the answer
            pass
    return str(exc) if isinstance(exc, _Unreachable) else f"the vector store did not answer ({type(exc).__name__})"


class _Unreachable(RuntimeError):
    """The memory could not be written or read: no backend, or it did not answer."""


def _backend_or_raise() -> None:
    from pramanyx.semantic.vector_store import available
    if not available():
        raise _Unreachable("no vector store is configured on this deployment")


def _embed(texts: list[str]) -> list[list[float]]:
    from pramanyx.semantic.embedder import embed
    try:
        return embed(texts)
    except Exception as exc:  # noqa: BLE001 — re-raised as what the reader needs to know
        raise _Unreachable(f"the embedding service did not answer: {type(exc).__name__}") from exc


# ── The tombstone ─────────────────────────────────────────────────────────────

def _overruled(connection_id: str = "") -> tuple[set[str], set[str]]:
    """The answers a person overruled and the SQL they ran (`verdicts.overruled`). Raises when the verdict store cannot
    be read: every caller fails CLOSED — memory that cannot be checked is not written or served."""
    from pramanyx.feedback.verdicts import overruled
    return overruled(connection_id)


def same_query(sql: str) -> str:
    """One query however it was written down (`_same_query_key`) — what "the statement changed" is judged by where a
    correction is applied (`routers/investigations`)."""
    return _same_query_key(sql)


def _same_query_key(sql: str) -> str:
    """One query however it was written down: comments, quoting and qualifiers are not a different example
    (2026-11-30: one question's query was given three times — bare, with the asker's comment, and dataset-qualified)."""
    s = re.sub(r"/\*.*?\*/|--[^\n]*", " ", str(sql or ""), flags=re.S).replace("`", "").replace('"', "")
    s = re.sub(r"\b\w+\.(?=\w)", "", s)
    return _sql_key(s)


def _sql_key(sql: str) -> str:
    from pramanyx.feedback.verdicts import sql_key
    return sql_key(sql)


def forget_answer(inv_id: str) -> int:
    """Evict one answer from memory — its investigation entry and every SQL example it taught. Called when a person
    rejects or corrects it and when it is deleted. Returns the points removed; never raises (the verdict is the
    authority either way — see :func:`pramanyx.feedback.verdicts.overruled`)."""
    if not inv_id:
        return 0
    try:
        from pramanyx.semantic.vector_store import available, delete_by_filter, match_filter
        if not available():
            return 0
        filt = match_filter("inv_id", inv_id)
        return sum(delete_by_filter(c, filt) or 0 for c in (INVESTIGATIONS_COLLECTION, SQL_EXAMPLES_COLLECTION))
    except Exception as exc:  # noqa: BLE001
        _said(exc, "an overruled answer could not be evicted; searches still refuse it",
              "prior_analyses.forget_failed")
        return 0


# ── Indexing ──────────────────────────────────────────────────────────────────

def index_investigation(
    inv_id: str,
    question: str,
    headline: str,
    key_findings: list[str],
    connection_id: str = "",
) -> None:
    """Embed and upsert one completed investigation. Best-effort — never raises; an overruled one is not written
    (the reindex endpoint and every backfill go through here, so an evicted investigation cannot come back)."""
    try:
        if inv_id in _overruled()[0]:
            return
        _index(inv_id, question, headline, key_findings, connection_id)
    except Exception as exc:  # noqa: BLE001
        _said(exc, "a finished investigation was not remembered", "prior_analyses.index_failed")


def _index(inv_id: str, question: str, headline: str, key_findings: list[str], connection_id: str) -> None:
    from pramanyx.semantic.vector_store import ensure_collection, upsert

    _backend_or_raise()
    # Embed a rich summary so the search surface covers multiple angles
    text = "\n".join([question, headline] + key_findings[:5])
    vector = _embed([text])[0]

    ensure_collection(INVESTIGATIONS_COLLECTION)
    upsert(INVESTIGATIONS_COLLECTION, [{
        "id": inv_id,
        "vector": vector,
        "payload": {
            "inv_id": inv_id,
            "question": question,
            "headline": headline,
            "key_findings": key_findings[:5],
            "connection_id": connection_id,
        },
    }])


# ── SQL examples — (question, SQL) pairs from successful past executions ──────

_SQL_EXAMPLES_MIN_SCORE = 0.70
_SQL_EXAMPLES_MIN_ROWS  = 1   # must have returned at least one row to be useful


def index_sql_examples(
    inv_id: str,
    question: str,
    query_history: list,
    connection_id: str = "",
    *,
    hypotheses: list | None = None,
) -> None:
    """Index every clean QueryResult from a run as a few-shot SQL example. Never raises.

    Clean means: no error, at least one row, and no guard caveat on the result (a query a guard flagged but could
    not repair is not an example to copy). Nothing is written for an answer a person has overruled, nor a query
    they overruled on this connection. A result that belongs to a hypothesis is filed under that hypothesis's text —
    the question its SQL answered, and what the SQL writer searches by — with the run's question kept beside it.
    """
    try:
        _index_sql_examples(inv_id, question, query_history, connection_id, hypotheses or [])
    except Exception as exc:  # noqa: BLE001
        _said(exc, "a run's SQL was not remembered as examples", "prior_analyses.index_failed")


def _field(obj, name: str, default=None):
    return getattr(obj, name, default) if not isinstance(obj, dict) else obj.get(name, default)


def _index_sql_examples(inv_id: str, question: str, query_history: list, connection_id: str,
                        hypotheses: list) -> int:
    """The examples written — 0 when none was clean, or the answer or its query was overruled."""
    from pramanyx.semantic.vector_store import ensure_collection, upsert

    answers, queries = _overruled(connection_id)
    if inv_id in answers:
        return 0
    by_hypothesis = {str(_field(h, "id", "")): str(_field(h, "description", "") or "")
                     for h in hypotheses if _field(h, "id")}

    examples: list[tuple[str, str, list, int]] = []
    for qr in query_history:
        error, sql = _field(qr, "error"), str(_field(qr, "sql", "") or "")
        row_count, columns = _field(qr, "row_count", 0) or 0, _field(qr, "columns", []) or []
        # Only clean, non-empty results — and none a guard flagged or a person overruled
        if (error or not sql.strip() or row_count < _SQL_EXAMPLES_MIN_ROWS or _field(qr, "caveats")
                or _sql_key(sql) in queries):
            continue
        asked = by_hypothesis.get(str(_field(qr, "hypothesis_id", "") or "")) or question
        examples.append((asked, sql, columns, row_count))
    if not examples:
        return 0

    _backend_or_raise()
    # Embed question + sql together so retrieval is sensitive to both intent and pattern
    vectors = _embed([f"{asked}\n{sql}" for asked, sql, _, _ in examples])
    ensure_collection(SQL_EXAMPLES_COLLECTION)
    upsert(SQL_EXAMPLES_COLLECTION, [{
        # Stable ID — same question+sql on the same connection always overwrites
        "id": hashlib.sha1(f"{connection_id}:{asked}:{sql}".encode()).hexdigest(),
        "vector": vector,
        "payload": {
            "inv_id": inv_id,
            "question": asked,
            "asked": question,
            "sql": sql,
            "columns": columns,
            "row_count": row_count,
            "connection_id": connection_id,
        },
    } for (asked, sql, columns, row_count), vector in zip(examples, vectors)])
    return len(examples)


def index_answer(inv_id: str) -> bool:
    """Remember a QUICK answer's SQL as a few-shot example, once its envelope is filed (PENDING item 24). True when
    it was remembered.

    Only deep runs fed this memory, so the answers most people get — the quick path's, the chat's — taught it nothing.
    An answer is remembered when it asked a question that stands alone (a follow-up such as "now break that down"
    does not), its query ran and returned rows, and its guards were clean (`answer.envelope.guards_clean` — the one
    definition the training corpus's bronze tier reads too). Examples only, never the investigation cache: a quick
    answer is not an investigation, and must not short-circuit one."""
    if not inv_id:
        return False
    try:
        from pramanyx.agent.followup import is_followup
        from pramanyx.answer.envelope import guards_clean
        from pramanyx.db.history import get_chat_answer
        answer = get_chat_answer(inv_id)
        if not answer:
            return False
        report = answer.get("report") or {}
        question, sql = str(answer.get("question") or "").strip(), str(report.get("sql") or "").strip()
        rows = report.get("rows") or []
        if not (question and sql and rows) or is_followup(question) or not guards_clean(report.get("envelope")):
            return False
        return _index_sql_examples(inv_id, question, [{"sql": sql, "row_count": len(rows),
                                                       "columns": report.get("columns") or []}],
                                   str(answer.get("connection_id") or ""), []) > 0
    except Exception as exc:  # noqa: BLE001
        _said(exc, "a quick answer was not remembered as an example", "prior_analyses.index_failed")
        return False


def search_sql_examples(
    question: str,
    connection_id: str = "",
    top_k: int = 3,
) -> str:
    """Return a formatted few-shot block of accepted SQL examples for this question.

    Returns an empty string when the memory is unreachable or has no match above the score threshold —
    safe to inject directly into any prompt. Unreachable is SAID, though never into the prompt: counted, logged, and
    shown on the grounding receipt (:func:`search_sql_examples_checked`)."""
    return search_sql_examples_checked(question, connection_id, top_k)[0]


def search_sql_examples_checked(question: str, connection_id: str = "", top_k: int = 3) -> tuple[str, str]:
    """``(block, note)``: the few-shot block, and — when the memory could not be searched — why, for a reader.

    ``note`` is "" when the search ran, hits or not: an empty block then means nothing similar was remembered, and
    only then."""
    block, note, _used = accepted_examples(question, connection_id, top_k)
    return block, note


def accepted_examples(question: str, connection_id: str = "", top_k: int = 2) -> tuple[str, str, list[dict]]:
    """``(block, note, used)`` — the examples a SQL writer is shown for ``question``, and each one's provenance.

    Only a query from an answer a PERSON SAID WAS RIGHT is an example (2026-12-09): its latest standing verdict is
    ``accept`` (`verdicts.accepted`). Until then this memory held every clean query any run had issued — 897 on the
    live install — and no prompt read it. An unjudged query stays remembered and unread; a 👍 is what makes it an
    example, a 👎 or a withdrawn 👍 what stops it being one.

    ``used`` is what the answer's receipt cites: ``{inv_id, question, score, verdict_id, by, at, why}``."""
    try:
        return _accepted_examples(question, connection_id, top_k)
    except Exception as exc:  # noqa: BLE001
        return "", "past SQL was not searched: " + _said(exc, "past SQL was not searched",
                                                         "prior_analyses.search_failed"), []


def _search_sql_examples(question: str, connection_id: str, top_k: int) -> str:
    return _accepted_examples(question, connection_id, top_k)[0]


def _accepted_examples(question: str, connection_id: str, top_k: int) -> tuple[str, str, list[dict]]:
    from pramanyx.feedback.verdicts import accepted
    from pramanyx.semantic.vector_store import search

    said_right = accepted(connection_id)
    if not said_right:
        return "", "", []                 # nothing a person accepted: nothing to search for
    _backend_or_raise()
    vector = _embed([question])[0]
    query_filter = _connection_filter(connection_id)
    # Over-fetch: most of the nearest are unjudged, and the tombstone below may refuse some
    hits = search(SQL_EXAMPLES_COLLECTION, vector, top_k=max(top_k * 12, 40), query_filter=query_filter)
    answers, queries = _overruled(connection_id)

    examples: list[str] = []
    used: list[dict] = []
    shown: set[str] = set()
    for hit in hits:
        p = hit["payload"]
        verdict = said_right.get(p.get("inv_id") or "")
        if (verdict is None or hit["score"] < _SQL_EXAMPLES_MIN_SCORE or p.get("inv_id") in answers
                or _sql_key(p.get("sql", "")) in queries):
            continue
        same = _same_query_key(p.get("sql", ""))
        if same in shown:
            continue
        shown.add(same)
        who = str(verdict.get("judged_by") or "").removeprefix("user:") or "a person"
        when = str(verdict.get("created_at") or "")[:10]
        examples.append(f"Q: {p['question']}\nSQL:\n{p['sql']}")
        used.append({"inv_id": p.get("inv_id") or "", "question": p.get("question") or "",
                     "score": round(float(hit["score"]), 3), "verdict_id": verdict.get("id"), "by": who, "at": when,
                     "why": (f"a similar question (similarity {float(hit['score']):.2f}) whose answer "
                             f"{who} said was right on {when}")})
        if len(examples) == top_k:
            break

    if not examples:
        return "", "", []

    lines = ["SQL EXAMPLES FROM THIS DATABASE — each answered a similar question and a person said the answer was "
             "right. Follow their table and column naming, their joins and their filters where the question is the "
             "same kind; they are examples, not this question's answer:"]
    for i, ex in enumerate(examples, 1):
        lines.append(f"\n-- Example {i}\n{ex}")
    lines.append("")
    return "\n".join(lines), "", used


def remember_accepted(inv_id: str) -> bool:
    """A person said this answer was right: its query is remembered as an example whatever its guards said (their
    word outranks a guard's doubt), so the 👍 itself is what makes it one. True when it is in memory afterwards.
    Chat answers only — a deep run's queries were remembered when it ran."""
    if not inv_id:
        return False
    try:
        from pramanyx.agent.followup import is_followup
        from pramanyx.db.history import get_chat_answer
        answer = get_chat_answer(inv_id)
        if not answer:
            return False
        report = answer.get("report") or {}
        question, sql = str(answer.get("question") or "").strip(), str(report.get("sql") or "").strip()
        rows = report.get("rows") or []
        if not (question and sql and rows) or is_followup(question):
            return False
        return _index_sql_examples(inv_id, question, [{"sql": sql, "row_count": len(rows),
                                                       "columns": report.get("columns") or []}],
                                   str(answer.get("connection_id") or ""), []) > 0
    except Exception as exc:  # noqa: BLE001
        _said(exc, "an accepted answer was not remembered as an example", "prior_analyses.index_failed")
        return False


# ── Helpers ───────────────────────────────────────────────────────────────────

def _connection_filter(connection_id: str):
    """A backend-neutral connection_id filter, or None if empty.

    Neutral (vector_store.match_filter) rather than a Qdrant model: the pgvector
    backend never installs qdrant_client, and the seam translates for whichever
    backend is active. None when no backend is available — the value is moot then:
    every caller checks the backend first (`_backend_or_raise`) and says so."""
    if not connection_id:
        return None
    from pramanyx.semantic.vector_store import available, match_filter
    if not available():
        return None
    return match_filter("connection_id", connection_id)
