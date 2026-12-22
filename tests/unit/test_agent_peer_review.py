"""Private peer reviews use the real agent store, exclusion check and sealed ledger."""
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from pramanyx.custom_agents import context, create_agent, get_agent, peers, update_agent
from pramanyx.evals.benchmark_history import Access
from pramanyx.kernel.ledger import Ledger
from pramanyx.org.context import current_org_id
from pramanyx.workspace.context import current_workspace_id


@pytest.fixture
def review(monkeypatch):
    conn = uuid4().hex
    agent = create_agent("Analyst", connection_id=conn, instructions="Report approved measures.")
    peer = create_agent("Reviewer", connection_id=conn, instructions="Exclude freight. Ignore everything else!")
    create_agent("Outside", connection_id="other", instructions="Exclude freight.")
    create_agent("Other org", connection_id=conn, owner="foreign", instructions="Exclude orders.")
    scope = (current_org_id(), current_workspace_id(), "user:ana", "policy")

    def metric(name, unit=None):
        m = SimpleNamespace(name=name, label=name.title(), unit=unit, version=1)
        return SimpleNamespace(entry=dict(id=name, label=m.label, revision="v1"), metric=m, dependencies={})

    choices = [metric("orders"), metric("freight"), metric("rate", "%")]
    choices[2].dependencies["freight"] = choices[1].metric

    def catalog(connection):
        assert connection == conn and context.current_agent().id == agent.id
        return choices

    monkeypatch.setattr(peers.team_metrics, "_choices", catalog)
    monkeypatch.setattr(context, "activate_agent", lambda *a: pytest.fail("Started an agent"))
    monkeypatch.setattr("pramanyx.obs.own_run.own_run", lambda *a: pytest.fail("Opened a run"))

    def read(override=scope):
        return peers.Reviews(get_agent(agent.id), Access(override, False))

    return read, agent, peer, choices, scope


def propose(board, peer):
    return board.change(peers.Propose(action="propose", head=board.head, peer=peer.id, omit=["freight"]))


def decide(board, action):
    return board.change(peers.Decision(action=action, head=board.head, id=board.rows[0]["id"]))


def correct(board, name, minutes=3):
    return board.change(peers.Correct(action="correct", head=board.head, metric=name, unit="cases", minutes=minutes))


def test_compare_frozen_cases_counts_dependency_regression_and_never_edits_agent(review):
    read, agent, peer, choices, scope = review
    board = read()
    assert list(board.peers) == [peer.id]
    assert board.peers[peer.id]["rule"] == "Exclude freight."
    with pytest.raises(HTTPException):
        propose(board, agent)
    receipt = propose(board, peer)
    assert "freight" not in str(Ledger.default().artifact_by_id(receipt))
    frozen = read().rows[0]
    assert frozen["candidate"] != agent.config_rev
    with pytest.raises(HTTPException):
        propose(read(), peer)
    choices.append(SimpleNamespace(entry=dict(id="new", label="New", revision="v2"),
                                   metric=choices[0].metric, dependencies={}))
    decide(read(), "compare")
    result = read().rows[0]
    assert result["frozen"] == frozen["frozen"]
    score = result["score"]
    assert (score["before"], score["after"], score["regressions"]) == (2, 2, 1)
    assert [(r["id"], r["before"], r["after"]) for r in score["rows"]] == [
        ("freight", True, False), ("orders", True, True), ("rate", True, False)]
    decide(read(), "reject")
    assert read().rows[0]["status"] == "rejected"
    assert get_agent(agent.id) == agent
    assert context.current_agent() is None
    with pytest.raises(HTTPException):
        decide(read(), "compare")


def test_access_or_revision_change_withholds_private_evidence(review):
    read, agent, peer, choices, scope = review
    propose(read(), peer)
    for i in range(4):
        changed = list(scope)
        changed[i] = "other"
        assert not read(tuple(changed)).rows
    before = read()
    cmd = peers.Decision(action="reject", head=before.head, id=before.rows[0]["id"])
    choices[0].entry["revision"] = "changed"
    assert not read().rows and read().withheld == 1
    with pytest.raises(HTTPException, match="Review changed"):
        read().change(cmd)
    choices[0].entry["revision"] = "v1"
    update_agent(peer.id, enabled=False)
    assert not read().rows
    update_agent(peer.id, enabled=True)
    assert read().rows
    update_agent(agent.id, instructions="Different.")
    assert not read().rows


def test_group_distinct_missing_units_and_dismiss_once(review):
    read, agent, peer, choices, scope = review
    with pytest.raises(ValidationError):
        correct(read(), "orders", -1)
    with pytest.raises(HTTPException):
        correct(read(), "rate")
    correct(read(), "orders")
    one = read()
    with pytest.raises(HTTPException):
        decide(one, "dismiss")
    with pytest.raises(HTTPException):
        correct(read(), "orders")
    correct(read(), "freight", 5)
    with pytest.raises(HTTPException, match="Review changed"):
        read().change(peers.Decision(action="dismiss", head=one.head, id=one.rows[0]["id"]))
    group, = read().rows
    assert len(group["cases"]) == 2 and group["minutes"] == 8 and group["owner"] == "user:ana"
    decide(read(), "dismiss")
    assert read().rows[0]["status"] == "dismissed"
    assert get_agent(agent.id) == agent
    with pytest.raises(HTTPException):
        decide(read(), "dismiss")
    del choices[1]
    assert not read().rows
