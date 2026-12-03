"""What qualifies an answer reaches the reader, not only the stored receipt (2026-12-01: found while building the
answer's time limit — the envelope a reader is shown collects caveats from guard receipts, and the caveats the answer
core attaches to its result went only to the stored receipt).
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from tests.unit.test_answer_deadline import _said
from tests.unit.test_object_actions import CONN, _Borrowed, db, graph  # noqa: F401 — fixtures by name
from tests.unit.test_object_security_live_receipts import _Coder, _NoModel


@pytest.fixture
def core(db, graph, monkeypatch):  # noqa: F811
    monkeypatch.setattr("pramanyx.db.connection.open_connection_for", lambda conn, *a, **k: _Borrowed(db))
    monkeypatch.setattr("pramanyx.db.connection.open_connection_for_with_schema", lambda *a, **k: _Borrowed(db))
    monkeypatch.setattr("pramanyx.routers.investigations.write_answer_receipt", lambda **kw: {})
    monkeypatch.setattr("pramanyx.routers.ontology.served_ontology_graph", lambda conn, schema=None: graph)

    def run(question, coder):
        from pramanyx.routers.investigations import _answer_core
        monkeypatch.setattr("pramanyx.llm.provider.get_provider", lambda role="coder", *a, **k: coder)
        frames: list = []
        try:
            _answer_core(question, f"{CONN}-cav-{uuid.uuid4().hex[:6]}", [], skip_clarify=True,
                         emit=lambda kind, payload: frames.append((kind, payload)))
        except _NoModel:
            pass
        return frames
    return run


def test_a_semantic_objection_the_repair_could_not_settle_is_said_with_the_answer(core, monkeypatch):
    issue = "It counts cancelled orders as placed ones."
    monkeypatch.setattr("pramanyx.sql.inspect.inspect",
                        lambda *a, **k: SimpleNamespace(valid=False, issues=[issue], suggested_fix=""))
    frames = core("list the orders by status", _Coder("SELECT status, COUNT(*) AS n FROM ecommerce.orders GROUP BY 1"))
    assert any(k == "rows" for k, _ in frames), "the statement ran"
    assert issue in _said(frames), "the objection the repair left standing reaches the reader"


def test_with_no_model_to_write_the_sentence_the_platforms_answer_still_headlines_one(core):
    """2026-12-02, the model plan's quota spent: the platform answered "How many orders were placed in the last 30
    days?" itself, no model could write the sentence, and the reader was shown "Count: 10,089". Every model call here
    fails as a provider that is down would; the headline the reader is left with states the figure as a sentence."""
    frames = core("How many orders are there?", _Coder())
    rows = [p for k, p in frames if k == "rows"]
    assert rows, "the platform's statement ran"
    headline = [p["headline"] for k, p in frames if k == "headline"][-1]
    n = rows[-1]["rows"][0][-1]
    assert headline == f"Order count was {int(n):,}.", headline
