"""Real isolated reductions, queue CAS and native canvas releases on a private worker receipt."""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from pramanyx.cloud_workers import queue, workload
from pramanyx.cloud_workers.studio import Change, studio
from pramanyx.dashboards import versions
from pramanyx.dashboards.home import Home

AUTH = dict(person="alice", org="org", workspace="sales", connection="thelook", purpose="cloud_metric")
TOOLS = {"agentic-ops", "dashboards"}


@pytest.fixture
def call(monkeypatch, tmp_path):
    monkeypatch.delenv("PRAMANYX_DB_URL", raising=False)
    monkeypatch.setenv("PRAMANYX_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(queue, "time", SimpleNamespace(time=lambda: 100))
    binding = dict(id="a" * 64, metric="returned_items", schema="orders", label="Returned items")
    monkeypatch.setattr(workload, "require_plan", lambda *args: SimpleNamespace(explain=lambda: binding))
    spec = dict(plan=binding["id"], request_id=tmp_path.name, samples=2, retries=1, seconds=45)
    identifier = queue.submit(workload.owner(AUTH), AUTH, spec)
    claim = queue.claim("first")
    for i, value in enumerate(["60", "80"]):
        assert queue.reserve_read(claim, i, 0)
        assert queue.checkpoint(claim, i, value)

    def change(action=None, *, auth=AUTH, tools=TOOLS, **kwargs):
        body = None
        if action:
            kwargs.setdefault("revision", change()["revision"])
            body = Change(action=action, **kwargs)
        return studio(auth, identifier, "alice", tools, body)
    return change


def test_native_release_and_rollback(call):
    for title, view in [("Initial", "table"), ("Revised", "figure")]:
        review = call("review_app", title=title, view=view, note="Check orders")
        with pytest.raises(HTTPException):
            call("release_app", token="old")
        result = call("release_app", token=review["review"]["approval"])
        assert result["releases"][-1]["title"] == title
    result = call("rollback_app", version=1)
    latest = versions.latest(Home("thelook", "alice", result["app"]))
    assert latest["spec"]["elements"]["cockpit"]["props"]["title"] == "Initial"
    assert latest["version"] == 3
    assert not latest["published_to"]


def test_pinned_checkpoint_and_expiring_authority(call, monkeypatch):
    for n, goal in enumerate(["Flag any above 70", "Flag every above 70"], 1):
        call("generate", goal=goal)
        with pytest.raises(HTTPException):
            call("activate", version=n)
        outcome = call("test", version=n)
        assert outcome["versions"][-1]["test"]["flagged"] is (n == 1)
        call("activate", version=n)
    run = call("start")["runs"][0]
    assert call("rollback", version=1)["active"] == 1
    token = call("authorize")["token"]
    assert token not in str(call())
    monkeypatch.setattr(queue.time, "time", lambda: 161)
    with pytest.raises(HTTPException) as denied:
        call("restore", token=token)
    assert denied.value.status_code == 403
    assert call()["runs"][0] == run
    fresh = call("authorize")["token"]
    result = call("restore", token=fresh)
    assert result["runs"][0] == dict(run, flagged=False)
    assert result["runs"][0]["version"] == 2
    assert result["active"] == 1


def test_scope_guards(call):
    for key in ("org", "workspace", "person", "connection", "policy"):
        with pytest.raises(HTTPException):
            call(auth={**AUTH, key: "different"})
    with pytest.raises(HTTPException):
        call(tools=set())
    with pytest.raises(HTTPException):
        call("review_app", tools={"agentic-ops"}, title="Review")
    with pytest.raises(HTTPException):
        call("generate", goal="Send to a customer")
    call("generate", goal="Flag latest below 30")
    with pytest.raises(HTTPException):
        call("test", version=1, revision=0)


def test_governed_agent_drafts_no_samples_or_tools(call, monkeypatch):
    from pramanyx import custom_agents
    from pramanyx.agent import team_inference
    from pramanyx.custom_agents.context import current_agent
    from pramanyx.custom_agents.models import UserAgent

    agent = UserAgent(id="auditor", name="Order review", instructions="Use the average.",
                      owner="org", connection_id="thelook", workspace_id="sales")
    hidden = [agent.model_copy(update={key: "other", "id": key})
              for key in ("workspace_id", "connection_id", "owner", "schema_scope")]
    monkeypatch.setattr(custom_agents, "list_agents", lambda: [agent, *hidden])
    gate = dict(required=True, ready=False, reason="Quality check required.")
    monkeypatch.setattr(custom_agents.store, "release_status", lambda _: gate)
    monkeypatch.setattr(team_inference, "model", lambda: "test/model")
    calls = []
    answer = dict(method="mean", direction="above", limit="51")

    def ask(system, payload, schema, expected_model):
        calls.append((current_agent(), payload, expected_model))
        return schema(**answer), {"model": "served-model"}

    monkeypatch.setattr(team_inference, "ask", ask)
    assert call()["authors"] == [dict(id="auditor", name=agent.name, revision=agent.config_rev)]
    goal = "Escalate for review if the average exceeds 51"
    params = dict(goal=goal, model="test/model", author="auditor", agent_revision=agent.config_rev)
    for override in ({}, {"model": "stale"}, {"agent_revision": "stale"}, {"author": "owner"}):
        with pytest.raises(HTTPException):
            call("generate", **{**params, **override})
    assert not calls
    gate["ready"] = True
    result = call("generate", **params)
    assert calls == [(agent, {"goal": goal, "instructions": agent.instructions}, "test/model")]
    assert current_agent() is None
    draft = result["versions"][0]
    assert draft["agent_revision"] == agent.config_rev and draft["model"] == "served-model"
    assert "test" not in draft and not result["active"]
    assert call("test", version=1)["versions"][0]["test"]["flagged"]
    for unsafe in ({"limit": "11"}, {"method": "execute"}, {"sql": "select 1"}):
        answer.update(dict(method="mean", limit="51"))
        answer.update(unsafe)
        with pytest.raises(HTTPException):
            call("generate", **params)
    assert current_agent() is None
    assert len(call()["versions"]) == 1


def test_saved_canvas_rechecks_scope(call):
    from pramanyx.apps.calls import dispatch
    from pramanyx.cloud_workers.studio import canvas_receipt

    job = queue.dashboard(workload.owner(AUTH), AUTH)["jobs"][0]
    args = dict(metric="returned_items", worker_receipt=job["id"])
    with pytest.raises(HTTPException):
        canvas_receipt(AUTH, TOOLS, args)
    review = call("review_app", title="Freight")
    call("release_app", token=review["review"]["approval"])
    assert canvas_receipt(AUTH, TOOLS, args)["result"]["rows"] == [["80"]]
    assert dispatch("thelook", "metric", args)["ok"] is False
    for overrides in ({"metric": "other"}, {"filters": ["x"]}, {"worker_receipt": "other"}):
        with pytest.raises(HTTPException):
            canvas_receipt(AUTH, TOOLS, {**args, **overrides})
    with pytest.raises(HTTPException):
        canvas_receipt({**AUTH, "org": "other"}, TOOLS, args)
    with pytest.raises(HTTPException):
        canvas_receipt(AUTH, {"dashboards"}, args)


def test_improvement_is_tested_without_replacing_the_active_rule(call, monkeypatch):
    from pramanyx.agent import team_inference

    sent = []

    def propose(system, prompt, schema, expected):
        sent.append(prompt)
        return schema(method="maximum", direction="above", limit="90"), {}

    monkeypatch.setattr(team_inference, "ask", propose)
    monkeypatch.setattr(team_inference, "model", lambda: "test/model")
    call("generate", goal="Flag any above 50")
    change = dict(author="coworker", version=1, goal="Raise the threshold to 90", model="test/model")
    with pytest.raises(HTTPException, match="tested rule"):
        call("improve", **change)
    assert not sent
    call("test", version=1)
    call("activate", version=1)
    state = call("improve", **change)
    assert sent == [dict(goal=change["goal"], instructions="",
                         prior_rule=dict(method="maximum", direction="above", limit="50"))]
    original, candidate = state["versions"]
    assert original["test"]["flagged"] and not candidate["test"]["flagged"]
    assert state["active"] == 1 and candidate["based_on"] == 1
    with pytest.raises(HTTPException, match="unchanged"):
        call("improve", **{**change, "version": 2})
    assert call("activate", version=2)["active"] == 2
    assert call("rollback", version=1)["active"] == 1
