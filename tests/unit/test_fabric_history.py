"""Historical identities survive restatement. Visibility and recall are decided at read time."""
import json
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException

from pramanyx.custom_agents.instances import Instances
from pramanyx.custom_agents.models import UserAgent
from pramanyx.evals.benchmark_history import Access
from pramanyx.kernel.ledger import Ledger
from pramanyx.memory.person import LedgerMemory
from pramanyx.org.context import current_org_id, using_org
from pramanyx.record import decisions as D
from pramanyx.record import inquiry as I
from pramanyx.record import mission as M
from pramanyx.routers import learning, record


def test_history_after_reporting_and_outcome(monkeypatch):
    conn = uuid4().hex
    mission = M.write_mission(M.Mission(name="Retention", scope=M.Scope(connections=[conn]),
                              objective=M.Objective(metric="retention", spec={"metric_label": "retention"})), by="user:a")
    q = I.open_inquiry(question="Was a contract renewed?", connection_id=conn, opened_by="user:a", run_id="run-1")
    monkeypatch.setattr(record, "_visible", lambda c: c == conn)
    monkeypatch.setattr(record, "_who", lambda p: "user:a")
    linked = record.link_mission_inquiry(q.id, mission, None)
    decision = D.book_decision(D.Decision(question="Renew?", chosen="Review", connection_id=conn,
                               review_on="2026-12-10", source=D.Source(kind="declared", ref=uuid4().hex),
                               objective=mission.id, extra={"run_id": "run-1"}))
    outcome = D.book_outcome(D.Outcome(of=decision, measured_on="2026-12-10", verdict="better"))
    _, current = M.book_report(mission, {"period": {"to": "2026-12-10"}})
    rows = M.history(current, lambda c: c == conn)["events"]
    events = {e["kind"]: e for e in rows}
    assert len({e["id"] for e in rows}) == 6
    assert events["inquiry"]["id"] == linked["id"] == events["run"]["parent"]
    assert events["decision"]["parent"] == events["run"]["id"] == "run-1"
    assert events["outcome"]["id"] == outcome
    assert events["outcome"]["parent"] == events["decision"]["id"]
    assert events["outcome"]["measured_for"] == decision
    assert not M.history(current, lambda c: False)["events"]
    with using_org("other"):
        assert M.get_mission(current.id) is None
        assert not M.history(current, lambda c: True)["events"]


def test_session_identity_operator_boundary_and_publication(monkeypatch):
    monkeypatch.setenv("PRAMANYX_SECRET_KEY", Fernet.generate_key().decode())
    agent = UserAgent(id=uuid4().hex, name="Retention", connection_id="crm")
    reader = Access((current_org_id(), "team", "ana", "policy"), True)
    scope = Instances(agent, reader, [])
    instance = scope.create("Acme", agent.config_rev)
    session = scope.run(instance, "", "", "private step")
    reopened = Instances(agent, reader, [])
    assert reopened.transcript(session)[0] == "private step"
    assert "private step" not in json.dumps(Ledger.default().artifact_by_id(session))
    view = reopened.view()
    assert "private step" not in json.dumps(view)
    assert view["sessions"][0]["revision"] == agent.config_rev
    assert view["sessions"][0]["instance"] == instance != session
    public = reopened.publish(session)
    other = Instances(agent, Access((current_org_id(), "team", "bea", "policy"), True), [])
    assert not other.view()["sessions"] and not other.view()["instances"]
    result = other.view()["publications"][0]
    assert result["id"] == public and set(result) == {"id", "measured", "metric", "unit", "value"}
    for read in [other.transcript, other.publish, Instances(agent, Access(reader.scope, False), []).transcript]:
        with pytest.raises(HTTPException):
            read(session)
    assert not Instances(agent, Access((*reader.scope[:3], "changed"), True), []).view()["publications"]
    newer = Instances(agent.model_copy(update={"instructions": "Changed"}), reader, [])
    assert newer.view()["sessions"][0]["result"] is None
    with pytest.raises(HTTPException):
        newer.run(instance, "", "", "")
    with pytest.raises(HTTPException):
        newer.publish(session)


def test_correct_expire_rebuild_and_reenter(monkeypatch):
    who = uuid4().hex
    bank = LedgerMemory()
    monkeypatch.setattr(learning, "_platform_memory", lambda _: (bank, who, "one"))
    original, _ = bank.remember(who, "Use EUR", "one")
    updated, _ = bank.remember(who, "Use USD", "one", replaces=original.id)
    bank.remember(who, "Use INR", "two")
    assert bank.preferences(who, "one").lines == ["Use USD"]
    assert bank.recall(who, "EUR", "one") == []
    query = learning.MemorySearch(about="USD")
    assert learning.rebuild_my_memory_index(query, None)["matches"][0]["id"] == updated.id
    learning.expire_my_memory(updated.id, None)
    assert learning.rebuild_my_memory_index(query, None)["matches"] == []
    assert not bank.preferences(who, "one").lines
    assert bank.preferences(who, "two").lines == ["Use INR"]
    new, _ = bank.remember(who, "Use USD", "one")
    assert new.id != updated.id
    assert {m.id for m in bank.list(who, "one", include_replaced=True) if m.replaced_at} == {original.id, updated.id}


def test_review_status_rechecked_and_withheld(monkeypatch):
    from pramanyx.routers import fabric
    monkeypatch.setenv("PRAMANYX_SECRET_KEY", Fernet.generate_key().decode())
    mission = M.write_mission(M.Mission(name=uuid4().hex, objective=M.Objective(
        metric="renewals", spec={"metric_label": "renewals"})), by="user:a")
    data = dict(name="Acme", status="Review required", revision=5, timeline=[], rule={"due": "yes"})
    monkeypatch.setattr(fabric, "review_session", lambda *a: "private")
    monkeypatch.setattr(fabric, "review", lambda *a, **kw: data)
    monkeypatch.setattr(record, "get_principal", lambda r: None)
    monkeypatch.setattr(record, "_gate", lambda: lambda c: True)
    result = record.run_mission_review("obj", None, None, mission)
    data.update(status="Conditions not met", revision=6)
    trace = record.mission_history(None, None, mission)
    assert "Review required → now Conditions not met" in json.dumps(trace, ensure_ascii=False)
    assert "Acme" not in json.dumps(Ledger.default().artifact_by_id(result["id"]))
    monkeypatch.setattr(fabric, "review_session", lambda *a: "other")
    assert "Acme" not in json.dumps(record.mission_history(None, None, mission))


def test_published_metric_never_includes_sql_or_private_note(monkeypatch):
    from pramanyx.agent import team_metrics
    from pramanyx.custom_agents.context import current_agent

    monkeypatch.setenv("PRAMANYX_SECRET_KEY", Fernet.generate_key().decode())
    agent = UserAgent(id=uuid4().hex, name="Retention", connection_id="crm")
    reader = Access((current_org_id(), "team", "ana", "policy"), True)
    metric = dict(id="rate", label="Rate", dataset="main", revision="r1", definition="d1")
    scope = Instances(agent, reader, [metric])

    def measure(connection, key, revision):
        assert (connection, key, revision) == ("crm", "rate", "r1")
        assert current_agent().config_rev == agent.config_rev
        return dict(value=8, unit="%", sql="SELECT internal FROM restricted", plan_id="p1")

    monkeypatch.setattr(team_metrics, "measure", measure)
    instance = scope.create("Acme", agent.config_rev)
    session = scope.run(instance, "rate", "r1", "private")
    scope.publish(session)
    assert "restricted" in scope.transcript(session)[-1]
    colleague = Access((current_org_id(), "team", "bob", "policy"), False)
    shared = Instances(agent, colleague, [metric]).view()
    assert shared["publications"][0]["value"] == 8
    assert "private" not in json.dumps(shared) and "restricted" not in json.dumps(shared)
    assert not Instances(agent, colleague, []).view()["publications"]
    assert not Instances(agent, colleague, [dict(metric, definition="d2")]).view()["publications"]
