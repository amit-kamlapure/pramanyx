"""RC-2 — a conversational turn is filed, so the conversation is whole.

`_answer_core` writes a history row for every turn that runs a query, and
returns its id on the inner `done`. A converse turn that calls no tool — the
"are you sure?", the follow-up answered from the briefing or from context —
used to write nothing at all.

On the web that is invisible: the client holds the thread until a reload. On
every other door it is a hole. Slack keeps no client-side copy, so the
conversation a mention files under loses exactly the follow-ups that make it a
conversation, and the next turn rebuilds its history from a record missing the
one before it. Seen live in a thread before this was fixed.

These drive the REAL `_stream_converse` against a stubbed `converse()` and read
the history back, so the test fails if the filing is removed OR if it is written
somewhere the conversation cannot see.
"""
from __future__ import annotations

import asyncio
import json
import types

import pytest

from pramanyx.db.history import chat_session_turn_ids, get_investigation
from pramanyx.routers import investigations as inv

SESSION = "slack:C0TEST:1788000000.000100"


def _result(answer: str, steps=()):
    return types.SimpleNamespace(answer=answer, steps=list(steps), stop_reason="answered",
                                 injected_chars=0, reinjection_ratio=0.0)


@pytest.fixture
def offline(monkeypatch):
    """No provider, no prior-answer lookups — just the body under test."""
    monkeypatch.setattr(inv, "build_history_section", lambda h: "")
    monkeypatch.setattr(inv, "build_prior_answers_section", lambda a: "")
    monkeypatch.setattr(inv, "resolve_prior_answers", lambda *a, **k: [])
    monkeypatch.setattr("pramanyx.agent.converse_tools.ground_answer_numbers",
                        lambda answer, rows, question="": (answer, None))


def _drive(question: str, session_id: str = SESSION) -> list[dict]:
    """Run one converse turn and collect its frames."""
    async def _go():
        return [json.loads(chunk.split("data: ", 1)[1])
                for chunk in [c async for c in inv._stream_converse(question, "fixture", [],
                                                                    session_id=session_id)]
                if chunk.startswith("data: ")]
    return asyncio.run(_go())


def test_a_tool_less_turn_is_filed_under_its_conversation(offline, monkeypatch):
    monkeypatch.setattr("pramanyx.agent.converse_tools.converse",
                        lambda *a, **k: _result("Yes — the dip is inside normal variance."))

    before = set(chat_session_turn_ids(SESSION))
    frames = _drive("are you sure?")

    done = next(f for f in frames if f["type"] == "done")
    new = set(chat_session_turn_ids(SESSION)) - before
    assert len(new) == 1, "a turn answered without a tool must still join its conversation"

    # The row IS the one the turn reports, and it reads back as what the user saw.
    turn_id = new.pop()
    assert done["inv_id"] == turn_id
    row = get_investigation(turn_id)
    assert row["headline"] == "Yes — the dip is inside normal variance."
    # No SQL ran, so nothing claims a receipt.
    assert done["has_receipt"] is False


def test_a_turn_that_called_a_tool_is_not_filed_twice(offline, monkeypatch):
    """The tool's own row is the better one — it carries the SQL and the receipt.
    Two rows for one exchange would double-count every reader that counts turns."""
    monkeypatch.setattr("pramanyx.agent.converse_tools.converse",
                        lambda *a, **k: _result("East leads.", steps=[
                            types.SimpleNamespace(tool="answer_question", arguments={}, ok=True,
                                                  detail="", result_chars=10)]))

    # Stand in for `_answer_core`'s inner turn: it emits `done` with its row id,
    # which `_forward` keeps as the turn's identity.
    def _fake_converse(conn, q, *, tool_emit=None, on_step=None, **k):
        if on_step:
            on_step(types.SimpleNamespace(tool="answer_question", arguments={}, ok=True,
                                          detail="", result_chars=10))
        if tool_emit:
            tool_emit("sql", {"sql": "SELECT 1"})
            tool_emit("done", {"inv_id": "inner-row-1", "has_receipt": True})
        return _result("East leads.")

    monkeypatch.setattr("pramanyx.agent.converse_tools.converse", _fake_converse)

    before = set(chat_session_turn_ids(SESSION))
    frames = _drive("which region leads?")

    done = next(f for f in frames if f["type"] == "done")
    assert done["inv_id"] == "inner-row-1"
    assert done["has_receipt"] is True
    assert set(chat_session_turn_ids(SESSION)) == before, "the inner turn's row is the only one"


def test_filing_is_best_effort_and_never_costs_the_answer(offline, monkeypatch):
    """The answer has already been streamed by the time the row is written; a
    failed write must not turn a delivered answer into an error frame."""
    monkeypatch.setattr("pramanyx.agent.converse_tools.converse",
                        lambda *a, **k: _result("Yes."))
    monkeypatch.setattr(inv, "save_chat_turn",
                        lambda **k: (_ for _ in ()).throw(RuntimeError("history is locked")))

    frames = _drive("are you sure?")
    assert [f["type"] for f in frames if f["type"] == "error"] == []
    assert next(f for f in frames if f["type"] == "headline")["headline"] == "Yes."
    assert next(f for f in frames if f["type"] == "done")["inv_id"] == ""


@pytest.mark.parametrize("doors,already,expected", [
    (["validated:duckdb"], False, True),
    (["row-policy"], False, False),
    ([], True, False),
])
def test_receipted_query_gets_context_once(offline, monkeypatch, doors, already, expected):
    def run(conn, q, *, tool_emit, **kwargs):
        tool_emit("sql", {"sql": "SELECT 2 AS subset_accounts, 5 AS total_accounts"})
        tool_emit("columns", {"columns": ["subset_accounts", "total_accounts"], "doors": doors})
        tool_emit("rows", {"rows": [[2, 5]]})
        tool_emit("done", {"inv_id": "receipt-1", "has_receipt": True})
        if already:
            tool_emit("narrative", {"narrative": "This represents 40.0% of accounts."})
        return _result("Two accounts qualified.")

    monkeypatch.setattr("pramanyx.agent.converse_tools.converse", run)
    monkeypatch.setattr(inv, "_conversation_followups", lambda *a: [])
    frames = _drive("How many accounts qualified?")
    headline = next(f["headline"] for f in frames if f["type"] == "headline")
    assert ("40.0% of accounts" in headline) is expected


def test_closing_comparison_replaces_repeated_sentence_but_keeps_context(offline, monkeypatch):
    def run(conn, question, *, tool_emit, **kwargs):
        tool_emit("sql", {"sql": "SELECT 80, 36"})
        tool_emit("rows", {"rows": [[80, 36]]})
        tool_emit("narrative", {"narrative": "The gap was $80 versus $36. Counts exclude returns."})
        return _result("Average sales were $80 compared with $36.")

    monkeypatch.setattr("pramanyx.agent.converse_tools.converse", run)
    monkeypatch.setattr(inv, "_conversation_followups", lambda *a: [])
    frames = _drive("Compare average sales", "quick-close")
    assert [f["narrative"] for f in frames if f["type"] == "narrative"][-1] == "Counts exclude returns."


def test_rechecked_answer_keeps_only_selected_comparison_and_one_reply(offline, monkeypatch):
    from pramanyx.db.history import get_session_turns, save_chat_turn
    sid = "quick-recheck"
    q = "Compare the signup groups"
    ids = []

    def run(conn, question, *, tool_emit, **kwargs):
        for n in (12, 36):
            sql = f"SELECT {n} AS subset_users, 60 AS total_users"
            key = save_chat_turn(question, conn, "intermediate", sql, session_id=sid)
            ids.append(key)
            tool_emit("sql", {"sql": sql})
            tool_emit("columns", {"columns": ["subset_users", "total_users"]})
            tool_emit("rows", {"rows": [[n, 60]]})
            if n == 12:
                tool_emit("narrative", {"narrative": "The first group accounted for 20%."})
            tool_emit("done", {"inv_id": key, "has_receipt": True})
        return _result("36 users qualified.")

    async def ask():
        stream = inv._stream_converse(q, "fixture", [], session_id=sid)
        return [json.loads(c[6:]) async for c in inv.stream_with_envelope(
            stream, question=q, conn_id="fixture", session_id=sid) if c.startswith("data: ")]

    monkeypatch.setattr("pramanyx.agent.converse_tools.converse", run)
    monkeypatch.setattr(inv, "_conversation_followups", lambda *a: [])
    monkeypatch.setattr(inv, "_remember_answer", lambda *a: None)
    for _ in range(2):
        frames = asyncio.run(ask())
        env = next(f["envelope"] for f in frames if f["type"] == "envelope")
        assert "20%" not in env["body"] and env["body"].count("60.0%") == 1
    assert {t["id"] for t in get_session_turns(sid)} == set(ids[1::2])
    assert all(get_investigation(key) for key in ids)


@pytest.mark.parametrize("replace_card", [False, True])
def test_quick_comparison_respects_the_visible_fact_card(offline, monkeypatch, replace_card):
    def run(conn, q, *, tool_emit, **kwargs):
        tool_emit("sql", {"sql": "SELECT 2 AS subset_users, 10 AS total_users, "
                                 "60 AS subset_revenue_usd, 200 AS total_revenue_usd"})
        tool_emit("columns", {"columns": ["subset_users", "total_users", "subset_revenue_usd", "total_revenue_usd"]})
        tool_emit("rows", {"rows": [[2, 10, 60, 200]]})
        tool_emit("done", {"inv_id": "unit-test", "has_receipt": True})
        tool_emit("answer_parts", {"parts": [{"kind": "fact_set", "facts": [
            {"label": "Revenue per user", "value": "$30 for subscribers vs $20 overall"},
            {"label": "Share of users", "value": "20%"},
        ]}]})
        if replace_card:
            tool_emit("answer_parts", {"parts": [{"kind": "fact_set", "facts": [
                {"label": "Total users", "value": "10"}]}]})
        return _result("Two subscribers contributed $60.")

    monkeypatch.setattr("pramanyx.agent.converse_tools.converse", run)
    monkeypatch.setattr(inv, "_conversation_followups", lambda *a: [])
    frames = _drive("How much revenue came from subscribers?")
    answer = next(f["headline"] for f in frames if f["type"] == "headline")
    assert ("per user" in answer) is replace_card
    assert ("20.0% of users" in answer) is replace_card
    assert "30.0% of revenue" in answer
