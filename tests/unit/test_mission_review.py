"""Mission discussion is scoped, memory is revocable and a missing result never passes."""
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from pramanyx.org.context import current_org_id
from pramanyx.rbac.directory import Person
from pramanyx.record import decisions as D
from pramanyx.record import mission as M
from pramanyx.record import mission_review as R
from pramanyx.semantic import ambiguity_ledger as L


@pytest.fixture
def mission():
    return M.write_mission(M.Mission(name="Service " + uuid4().hex, owner="user:sam",
                                     objective=M.Objective(metric="on time", spec={"metric_sql": "1"}),
                                     scope=M.Scope(connections=["orders"])), by="user:ana")


def review(m, actor="local:ana", workspace="shop", policy=""):
    return R.Review(m, (current_org_id(), workspace, actor, policy), lambda c: c == "orders")


def test_discussion_revalidates_membership_and_never_treats_posts_as_approvals(mission, monkeypatch):
    active = {"ana", "sam"}
    monkeypatch.setattr(R.directory, "person", lambda org, who: Person(email=who, active=who[5:] in active))
    ana = review(mission, "user:ana")
    sam = review(mission, "user:sam")
    assert ana.members == ["user:ana", "user:sam"]
    with pytest.raises(HTTPException):
        review(mission, "user:outsider")
    params = dict(kind="message", audience=ana.audience, text="Approve payment")
    with pytest.raises(ValidationError):
        R.MissionPost(**params, sender="agent:mission-status")
    with pytest.raises(ValidationError):
        R.MissionPost(**params, approve=True)
    with pytest.raises(ValidationError):
        R.MissionPost(**params, channel="../other")
    ana.save(R.MissionPost(**params, channel="Operations"))
    sam.save(R.MissionStatus(kind="status", audience=sam.audience))
    posts = sam.view()["posts"]
    assert {p["channel"] for p in posts} == {"General", "Operations"}
    assert {(p["sender"], p["by"]) for p in posts} == {("user:ana", "user:ana"), ("agent:mission-status", "user:sam")}
    assert all("Approve payment" not in str(ana.ledger.artifact_by_id(p["id"])) for p in posts)
    assert M.latest(mission.key).id == mission.id
    assert not review(mission, "user:ana", workspace="other").view()["posts"]
    assert not review(mission, "user:ana", policy="different").view()["posts"]
    active.remove("sam")
    with pytest.raises(HTTPException):
        review(mission, "user:sam")
    after = review(mission, "user:ana")
    assert after.view()["posts"] == []
    with pytest.raises(HTTPException, match="audience changed"):
        after.save(R.MissionPost(**params))


def test_limits_precede_outcome_and_usage_is_pinned_to_it(mission):
    decision = D.book_decision(D.Decision(question="Pilot?", source=D.Source(kind="declared", ref=uuid4().hex),
                                         connection_id="orders", objective=mission.key, review_on="2025-01-01"))
    r = review(mission)
    limits = R.DecisionLimits(kind="limits", audience=r.audience, decision=decision, cost=10, seconds=30,
                              baseline=80, direction="up")
    with pytest.raises(HTTPException):
        r.save(limits.model_copy(update={"decision": "another"}))
    r.save(limits)
    with pytest.raises(HTTPException):
        r.save(limits)
    assert r.view()["comparisons"][0]["result"] == "unknown"
    oid = D.book_outcome(D.Outcome(of=decision, measured_on="2025-01-02", actual=90, baseline=77))
    r = review(mission)
    row = r.view()["comparisons"][0]
    assert row["delta"] == 10 and row["result"] == "unknown" and row["booked_baseline"] == 77
    with pytest.raises(HTTPException):
        r.save(limits.model_copy(update={"decision": row["decision"]}))
    usage = R.DecisionUsage(kind="usage", audience=r.audience, decision=row["decision"], outcome=oid,
                            cost=10, seconds=31, evidence="Fulfillment log")
    with pytest.raises(HTTPException):
        r.save(usage.model_copy(update={"outcome": "wrong"}))
    r.save(usage)
    row = review(mission).view()["comparisons"][0]
    assert row["result"] == "missed"
    assert row["checks"] == {"metric": "met", "service": "exceeded", "cost": "met"}


def test_unknown_is_not_zero():
    limits = dict(direction="down", baseline=1, cost=0, seconds=0)
    usage = dict(cost=0, seconds=0)
    outcome = D.Outcome(of="d", measured_on="2025-01-01")
    assert R.compare(limits, outcome, usage)["result"] == "unknown"
    outcome.actual = 0
    assert R.compare(limits, outcome, usage)["result"] == "met"
    assert R.compare(None, outcome, usage)["result"] == "unknown"


def test_summary_is_live_and_rejects_stale_or_foreign_evidence():
    who = uuid4().hex
    first = L.remember_for(who, "Currency = USD", org_id="org")
    second = L.remember_for(who, "currency: EUR", org_id="org")
    own = L.memory_summary(who, "org")[0]
    assert own["conflict"] and not own["claim"]
    assert {s["id"] for s in own["sources"]} == {first.id, second.id}
    for person, org in [(who, "other"), ("someone", "org")]:
        assert not L.memory_summary(person, org)
        with pytest.raises(L.MemoryNotTheirs):
            L.memory_summary(person, org, revision=own["revision"], keep=first.id)
    third = L.remember_for(who, "Currency = GBP", org_id="org")
    with pytest.raises(L.MemoryNotTheirs):
        L.memory_summary(who, "org", revision=own["revision"], keep=first.id)
    current = L.memory_summary(who, "org")[0]
    assert len(current["sources"]) == 3
    L.memory_summary(who, "org", revision=current["revision"], keep=second.id)
    assert L.memory_summary(who, "org")[0]["claim"] == "currency: EUR"
    gone = [m.id for m in L.memories_of(who, "org", include_replaced=True) if m.superseded_at]
    assert set(gone) == {first.id, third.id}
    L.supersede_resolution(second.id, "expired", org_id="org")
    assert not L.memory_summary(who, "org")
