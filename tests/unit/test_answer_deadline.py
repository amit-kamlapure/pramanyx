"""One answer's time: past it, the answer stops improving itself and says what stands (2026-12-01, the user: "what
happens when the time limit reaches for retries? There must be a contextually logical handling").

The deadline itself, the typed query's tries, and the answer core run on the samples database with a stand-in model and
a deadline already spent: each step that only improves an answer is not taken, the steps that produce one are, and the
answer says what was cut. No model is called.
"""
from __future__ import annotations

import json
import time
import uuid

import pytest

from pramanyx.agent import deadline as D
from tests.unit.test_object_actions import CONN, _Borrowed, db, graph  # noqa: F401 — fixtures by name
from tests.unit.test_object_security_live_receipts import _Coder, _NoModel  # noqa: F401


def test_a_step_is_skipped_only_once_the_time_is_spent_and_each_cut_is_said():
    assert D.skip("anything") is False, "no answer running: nothing is cut"
    token = D.start(60)
    try:
        assert D.skip("a repair") is False and D.current().cut == []
    finally:
        D.reset(token)
    token = D.start(0.01)
    try:
        time.sleep(0.02)
        assert D.skip("a repair") and D.skip("the semantic check")
        said = D.current().said()
        assert said.startswith("Answered at the time limit (") and "a repair; the semantic check" in said
    finally:
        D.reset(token)


def test_the_deadline_is_a_share_of_the_responders_time_budget(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr("pramanyx.kernel.agents.effective_governance",
                        lambda agent, ws=None: SimpleNamespace(time_budget_s=300))
    assert D.seconds_for("c") == min(D.DEFAULT_SECONDS, 300 * D.SHARE_OF_BUDGET)
    monkeypatch.setattr("pramanyx.kernel.agents.effective_governance",
                        lambda agent, ws=None: SimpleNamespace(time_budget_s=1200))
    assert D.seconds_for("c") == D.DEFAULT_SECONDS, "a raised budget never stretches how long an answer improves itself"
    monkeypatch.setattr("pramanyx.kernel.agents.effective_governance",
                        lambda agent, ws=None: SimpleNamespace(time_budget_s=100))
    assert D.seconds_for("c") == 40, "a tighter budget tightens it"
    monkeypatch.setattr("pramanyx.kernel.agents.effective_governance",
                        lambda agent, ws=None: SimpleNamespace(time_budget_s=None))
    assert D.seconds_for("c") == D.DEFAULT_SECONDS


class _NotJson:
    def __init__(self):
        self.calls = 0

    def complete(self, *, system, user, response_model, **_):
        self.calls += 1
        return response_model(query_json="orders, counted")


def test_the_typed_query_makes_no_further_try_once_the_time_is_spent(monkeypatch, tmp_path):
    from pramanyx.agent import typed_query as TQ
    from pramanyx.ontology.models import OntologyGraph
    from tests.unit.test_typed_query import GRAPH
    path = tmp_path / "metrics.json"
    path.write_text("[]")
    monkeypatch.setenv("PRAMANYX_METRICS_PATH", str(path))
    g = OntologyGraph.model_validate(json.loads(GRAPH.read_text()))
    monkeypatch.setattr("pramanyx.routers.ontology.served_ontology_graph", lambda cid, s=None: g)
    monkeypatch.setattr("pramanyx.actions.overlay.accepted_object_edits", lambda cid: [])
    model = _NotJson()
    token = D.start(0)
    try:
        time.sleep(0.01)
        got = TQ.ask("How many orders are there?", "tq-deadline", provider=model)
        assert model.calls == 1 and got.attempts == 1 and not got.compiled, "one try, then the last resort"
        assert "another try at the typed query" in D.current().said()
    finally:
        D.reset(token)
    model = _NotJson()
    assert TQ.ask("How many orders are there?", "tq-deadline", provider=model).attempts == 1 + TQ.REPAIRS, \
        "with time, every try is made"


# ── the answer core, out of time ───────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def core(db, graph, monkeypatch):  # noqa: F811
    monkeypatch.setattr("pramanyx.db.connection.open_connection_for", lambda conn, *a, **k: _Borrowed(db))
    monkeypatch.setattr("pramanyx.db.connection.open_connection_for_with_schema", lambda *a, **k: _Borrowed(db))
    monkeypatch.setattr("pramanyx.routers.investigations.write_answer_receipt", lambda **kw: {})
    monkeypatch.setattr("pramanyx.routers.ontology.served_ontology_graph", lambda conn, schema=None: graph)
    monkeypatch.setattr("pramanyx.agent.deadline.seconds_for", lambda conn="": 0.0)   # spent before it starts

    def run(question, coder):
        from pramanyx.routers.investigations import _answer_core
        monkeypatch.setattr("pramanyx.llm.provider.get_provider", lambda role="coder", *a, **k: coder)
        frames: list = []
        try:
            # its own connection id: an answer saved here is recalled as an earlier answer only on this one
            result = _answer_core(question, f"{CONN}-deadline-{uuid.uuid4().hex[:6]}", [], skip_clarify=True,
                                  emit=lambda kind, payload: frames.append((kind, payload)))
        except _NoModel:
            result = None
        return result, frames
    return run


def _said(frames) -> list[str]:
    """The caveats the reader is shown: the answer's envelope, folded from the frames as the app folds them."""
    from pramanyx.answer.envelope import EnvelopeFolder
    folder = EnvelopeFolder(question="q", connection_id=CONN)
    for kind, payload in frames:
        folder.feed(kind, payload)
    return list(folder.finish().caveats)


def test_out_of_time_a_partial_reading_is_the_answer_and_the_words_it_did_not_apply_are_said(core):
    coder = _Coder("SELECT 1")
    result, frames = core("How many orders are there by status, and which looks unusual?", coder)
    assert coder.prompts == [], "no model was asked to complete the statement"
    assert result is not None and result.outcome == "answered", result
    rows = [p for k, p in frames if k == "rows"]
    assert rows and rows[-1].get("rows"), "the platform's statement ran"
    said = _said(frames)
    assert any(c.startswith("Answered at the time limit") and "given as it stands, without" in c for c in said), said
    assert any(p.get("action") == "as_it_stands" for k, p in frames if k == "guard_receipt")
    receipts = [p for k, p in frames if k == "guard_receipt" and p.get("guard") == "time_limit"]
    assert receipts and receipts[0]["action"] == "answered_at_the_limit"


def test_out_of_time_a_statement_a_model_wrote_is_neither_judged_nor_repaired_and_that_is_said(core, monkeypatch):
    judged = []
    monkeypatch.setattr("pramanyx.sql.inspect.inspect", lambda *a, **k: judged.append(1))
    coder = _Coder("SELECT status, COUNT(*) AS n FROM ecommerce.orders GROUP BY 1")
    result, frames = core("list the orders by status", coder)
    assert len(coder.prompts) == 1, "the statement is written: an answer needs one"
    assert judged == [], "the semantic check is not run"
    said = _said(frames)
    assert any("the semantic check of the statement against the question" in c for c in said), said


def test_the_cores_clock_is_reset_when_it_ends_so_no_caller_carries_a_spent_one(core):
    """The full suite, 2026-12-01: a test that ran the core in its own thread left a deadline behind, and twenty minutes
    later the typed query's tests found it spent and made one try instead of three."""
    from tests.unit.test_object_security_live_receipts import _Coder
    assert D.current() is None
    core("How many orders are there by status?", _Coder())
    assert D.current() is None
