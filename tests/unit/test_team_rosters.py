"""Saved teams are scoped recipes. Reusing one cannot reuse an approval or measured value."""
import sqlite3
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from pramanyx.routers import goal_teams as teams


@pytest.fixture
def owner(tmp_path, monkeypatch):
    monkeypatch.setattr(teams.store, "_connect", lambda: sqlite3.connect(tmp_path / "rosters.db"))
    ctx = dict(owner="alice", person="user:alice", team="sales", org="org", audience="sales-scope",
               revision="v1", connection="A", model="current")
    run = dict(state="complete", revision="v1", mode="compare", request_limit=5, goal="Compare orders",
               tasks=[dict(role=role, brief="Measure orders", reading={"field": role}, label="Orders",
                           revision="1", state="done", result="SECRET") for role in ("east", "west")])
    with teams.storage() as db:
        db.execute("INSERT INTO coworker_goals VALUES(?,?,?,0,?)", ("alice", "source", 1, teams.pack(run)))
    return ctx


def test_private_roster_requires_fresh_review(owner):
    [team] = teams.save_team("source", teams.SaveTeam(name="Order desk"), owner)
    with teams.storage() as db:
        assert not teams.roster_list(db, dict(owner, owner="bob"))
        raw = db.execute("SELECT record FROM coworker_rosters").fetchone()[0]
        assert teams.is_encrypted(raw) and "Order desk" not in raw
    a, b = [teams.reuse_team(team["id"], owner) for _ in range(2)]
    assert a["id"] != b["id"]
    assert a["state"] == "planned" and a["review"]["state"] == "pending"
    assert a["model"] == "current" and a["planning"] is None
    assert all(t["state"] == "pending" for t in a["tasks"])
    assert "SECRET" not in str(a)
    with pytest.raises(HTTPException, match="Metrics changed"):
        teams.reuse_team(team["id"], dict(owner, revision="v2"))
    assert teams.remove_team(team["id"], owner) == []


def test_department_scope_and_withdrawal(owner, monkeypatch):
    member = SimpleNamespace(team="sales", active=True)
    monkeypatch.setattr(teams.directory, "person", lambda org, person: member)
    with pytest.raises(HTTPException, match="Department changed"):
        teams.save_team("source", teams.SaveTeam(name="Sales", department="other"), owner)
    [team] = teams.save_team("source", teams.SaveTeam(name="Sales", department="sales"), owner)
    peer = dict(owner, person="user:bob", owner="bob")
    assert teams.reuse_team(team["id"], peer)["state"] == "planned"
    with pytest.raises(HTTPException, match="unavailable"):
        teams.remove_team(team["id"], peer)
    with pytest.raises(HTTPException, match="unavailable"):
        teams.reuse_team(team["id"], dict(peer, audience="different"))
    member.active = False
    with pytest.raises(HTTPException, match="unavailable"):
        teams.reuse_team(team["id"], peer)


def test_private_numbers_remain_local_for_independent_review():
    from pramanyx.agent.goal_team import handoff, inspect

    run = dict(mode="independent", goal="Do the reported numbers match?", tasks=[
        dict(role=role, label=role, reading={}, evidence=dict(plan_id=role, unit="", value="73612.91"))
        for role in ("Sales", "Finance")
    ])
    info = inspect(run)
    assert info["same_number"] is True
    prompt = handoff(run, info)
    assert prompt["numeric_equality_checked"] and "73612" not in str(prompt) and "same_number" not in prompt
    run["tasks"][1]["evidence"]["value"] = "73612.92"
    assert inspect(run)["same_number"] is False
    run["tasks"][1]["evidence"]["unit"] = "kg"
    assert "same_number" not in inspect(run)


def test_department_rebinds_readings_and_rechecks_access(owner, monkeypatch):
    people = {p: SimpleNamespace(team="sales", active=True) for p in ("user:alice", "user:bob")}
    monkeypatch.setattr(teams.directory, "person", lambda org, person: people[person])

    def catalog(person):
        return [dict(id=key, revision=f"{person}-{key}", roster_revision=f"definition-{key}")
                for key in ("east", "west")]

    owner["catalog"] = catalog("alice")
    with teams.storage() as db:
        _, source = teams.get(db, owner, "source")
        for task, metric in zip(source["tasks"], owner["catalog"]):
            task.update(reading={"metric_id": metric["id"]}, revision=metric["revision"])
        db.execute("UPDATE coworker_goals SET record=?", (teams.pack(source),))
    [saved] = teams.save_team("source", teams.SaveTeam(name="Revenue", department="sales"), owner)
    peer = dict(owner, person="user:bob", owner="bob", revision="v2", catalog=catalog("bob"))
    with teams.storage() as db:
        assert not teams.roster_list(db, peer)[0]["stale"]
    fresh = teams.reuse_team(saved["id"], peer)
    assert fresh["revision"] == "v2"
    assert [t["revision"] for t in fresh["tasks"]] == ["bob-east", "bob-west"]
    assert all(t["state"] == "pending" for t in fresh["tasks"])
    with pytest.raises(HTTPException, match="Metrics changed"):
        teams.reuse_team(saved["id"], dict(peer, catalog=peer["catalog"][:1]))
    with pytest.raises(HTTPException, match="unavailable"):
        teams.detail(fresh["id"], dict(peer, team="other", audience="other"))
    people["user:alice"].active = False
    with pytest.raises(HTTPException, match="unavailable"):
        teams.detail(fresh["id"], peer)


def test_department_scope_requires_equivalent_access(monkeypatch):
    from pramanyx.ontology import security
    from pramanyx.rbac import resolver, row_policy

    member = SimpleNamespace(user_id="alice")
    groups = {"sales"}
    monkeypatch.setattr(security, "reader", lambda: SimpleNamespace(
        principals=["user:" + member.user_id], groups={"user:" + member.user_id: groups}))
    monkeypatch.setattr(resolver, "resolve_roles", lambda principal: ["editor"])

    def audience():
        return teams.department_audience("shop", "office", member, "orders", "sales")

    alice = audience()
    member.user_id = "bob"
    assert alice and audience() == alice
    groups.add("finance")
    assert audience() != alice
    groups.remove("finance")
    monkeypatch.setattr(row_policy, "resolve_row_filters", lambda roles, org, user: {"orders": user})
    bob = audience()
    member.user_id = "alice"
    assert audience() != bob
    assert not teams.department_audience("shop", "office", None, "orders", "sales")


@pytest.mark.parametrize(("total", "passed"), [(78912, True), (78913, False)])
def test_review_knows_a_sum_was_checked_without_receiving_figures(monkeypatch, total, passed):
    from pramanyx.agent import goal_team

    def accept(system, prompt, schema, model):
        assert prompt["numeric_equality_checked"] and prompt["checks_passed"] is passed
        assert prompt["arithmetic_check"] == "total_equals_sum_of_groups"
        assert not any(str(n) in str(prompt) for n in (total, 41000, 37912))
        return schema(verdict="accept", issue=""), {}

    monkeypatch.setattr(goal_team.team_inference, "ask", accept)
    run = dict(mode="reconcile", goal="Reconcile revenue", model="fixture", tasks=[
        dict(role=role, label="Revenue", reading={}, evidence=dict(plan_id=role, unit="USD", value=value))
        for role, value in [("all", total), ("above", 41000), ("rest", 37912)]
    ])
    result, _ = goal_team.review(run)
    assert result["state"] == ("done" if passed else "held")
