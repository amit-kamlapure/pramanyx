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
def call(monkeypatch, tmp_path, request):
    from pramanyx import custom_agents
    from pramanyx.agent import team_inference

    monkeypatch.setattr(custom_agents, "list_agents", lambda: [])
    monkeypatch.setattr(team_inference, "model", lambda: "")
    monkeypatch.delenv("PRAMANYX_DB_URL", raising=False)
    monkeypatch.setenv("PRAMANYX_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(queue, "time", SimpleNamespace(time=lambda: 100))
    binding = dict(id="a" * 64, metric="returned_items", schema="orders", label="Returned items")
    monkeypatch.setattr(workload, "require_plan", lambda *args: SimpleNamespace(explain=lambda: binding))
    samples = getattr(request, "param", ["60", "80"])
    spec = dict(plan=binding["id"], request_id=tmp_path.name, samples=len(samples), retries=1, seconds=45)
    identifier = queue.submit(workload.owner(AUTH), AUTH, spec)
    claim = queue.claim("first")
    for i, value in enumerate(samples):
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
    checkpoint = call("start")["runs"][-1]
    for action in ("activate", "rollback", "promote"):
        with pytest.raises(HTTPException):
            call(action, version=2)
    result = call("evaluate", version=2, expected=[False, False])
    report = result["versions"][1]["evaluation"]
    assert report["passed"] and report["previous"] == 0 and report["correct"] == 2
    assert report["by"] == "alice" and report["active"] == result["active"] == 1
    assert report["source"] == result["source"]
    assert len(sent) == 2  # only the two proposals
    with pytest.raises(HTTPException):
        call("promote", version=2, token="wrong")
    with pytest.raises(HTTPException):
        call("promote", version=2, token=report["id"], auth={**AUTH, "person": "mallory"})
    result = call("promote", version=2, token=report["id"])
    assert result["active"] == 2
    assert result["events"][-1]["approved"] == report["id"]
    assert result["events"][-1]["by"] == "alice"
    assert call("restore", token=call("authorize")["token"])["runs"][0] == dict(checkpoint, flagged=True)
    assert call("rollback", version=1)["active"] == 1
    assert call("rollback", version=2)["active"] == 2


def test_evaluation_replays_every_prefix_and_rejection_is_final(call):
    from pydantic import ValidationError

    call("generate", goal="Flag any above 70")
    call("test", version=1)
    call("activate", version=1)
    with pytest.raises(HTTPException, match="unchanged"):
        call("improve", version=1, goal="Flag any above 70.0")
    call("improve", version=1, goal="Flag average below 70")
    with pytest.raises(HTTPException):
        call("evaluate", version=2, expected=[False])
    with pytest.raises(ValidationError):
        call("evaluate", version=2, expected=[0, 0])
    result = call("evaluate", version=2, expected=[False, False])
    report = result["versions"][1]["evaluation"]
    assert report["cases"] == [
        dict(expected=False, prior=False, candidate=True, active=False),
        dict(expected=False, prior=True, candidate=False, active=True),
    ]
    assert not report["passed"] and report["reason"]
    with pytest.raises(HTTPException):
        call("promote", version=2, token=report["id"])
    assert call("reject", version=2)["active"] == 1
    for action in ("reject", "evaluate", "activate", "promote", "rollback", "improve", "test"):
        with pytest.raises(HTTPException):
            call(action, version=2, goal="Flag any above 20", token=report["id"])
    assert call()["versions"][1]["rejected"]
    call("improve", version=1, goal="Flag any above 71")
    tied = call("evaluate", version=3, expected=[False, True])
    assert "No improvement" in tied["versions"][2]["evaluation"]["reason"]


def test_retest_and_active_switch_invalidate_pending_evidence(call):
    for n, limit in enumerate((50, 70), 1):
        call("generate", goal=f"Flag any above {limit}")
        call("test", version=n)
    call("activate", version=1)
    call("improve", version=1, goal="Flag latest above 90")
    for action, version in [("test", 3), ("test", 1), ("activate", 2), ("rollback", 1)]:
        state = call("evaluate", version=3, expected=[False, False])
        report = state["versions"][2]["evaluation"]
        assert report["passed"] and report["active"] == state["active"]
        updated = call(action, version=version)
        assert "evaluation" not in updated["versions"][2]
        assert updated["events"][-2]["evaluation"] == report
        with pytest.raises(HTTPException):
            call("promote", version=3, token=report["id"])
    state = call("evaluate", version=3, expected=[False, False])
    with pytest.raises(HTTPException):
        call("promote", version=3, token=report["id"])
    fresh = state["versions"][2]["evaluation"]["id"]
    assert call("promote", version=3, token=fresh)["active"] == 3


def test_approval_does_not_cover_changed_evidence_or_another_candidate(call):
    call("generate", goal="Flag any above 50")
    call("test", version=1)
    call("activate", version=1)
    for version, threshold in [(2, 90), (3, 95)]:
        call("improve", version=1, goal=f"Flag any above {threshold}")
        state = call("evaluate", version=version, expected=[False, False])
    token = state["versions"][1]["evaluation"]["id"]
    with pytest.raises(HTTPException, match="exact passing evaluation"):
        call("promote", version=3, token=token)
    with pytest.raises(HTTPException, match="Revision changed"):
        call("promote", version=2, token=token, revision=state["revision"] - 1)

    # Even if a rule were replaced without advancing the event count, the reviewed
    # comparison could not approve the new definition under the old revision number.
    identifier = queue.dashboard(workload.owner(AUTH), AUTH)["jobs"][0]["id"]
    with queue._transaction() as (db, _):
        job = queue._find(db, identifier)
        job["studio"]["versions"][1]["limit"] = "91"
        queue._save(db, job)
    with pytest.raises(HTTPException, match="exact passing evaluation"):
        call("promote", version=2, token=token)
    assert call()["active"] == 1


def test_proposal_pins_agent_identity_and_rechecks_release_before_promotion(call, monkeypatch):
    from pramanyx import custom_agents
    from pramanyx.agent import team_inference
    from pramanyx.custom_agents.models import UserAgent

    author = UserAgent(id="reviewer", name="Review", instructions="Check orders", owner="org",
                       workspace_id="sales", connection_id="thelook")
    other = author.model_copy(update={"id": "other"})
    roster = [author, other]
    gate = dict(required=True, ready=True, reason="Release withheld.")
    monkeypatch.setattr(custom_agents, "list_agents", lambda: roster)
    monkeypatch.setattr(custom_agents.store, "release_status", lambda _: gate)
    monkeypatch.setattr(team_inference, "model", lambda: "test/model")
    requests = []

    def propose(system, payload, schema, model):
        requests.append(payload)
        limit = "90" if "prior_rule" in payload else "50"
        return schema(method="maximum", direction="above", limit=limit), {"model": "served"}

    monkeypatch.setattr(team_inference, "ask", propose)
    params = dict(author=author.id, agent_revision=author.config_rev, model="test/model")
    for invalid in ("50.01", "50,200", "1,50", "50x"):
        with pytest.raises(HTTPException, match="explicit numeric threshold"):
            call("generate", goal=f"Flag any above {invalid}.", **params)
    assert len(requests) == 4
    requests.clear()
    call("generate", goal="Flag any above 50. Use all samples.", **params)
    call("test", version=1)
    call("activate", version=1)
    for substitute in (other.id, "coworker", ""):
        with pytest.raises(HTTPException, match="original workflow author"):
            call("improve", version=1, goal="Flag any above 90", **{**params, "author": substitute})
    proposal = call("improve", version=1, goal="Flag any above 90", **params)["versions"][1]
    assert proposal["agent"] == author.id and proposal["agent_revision"] == author.config_rev
    assert proposal["model"] == "served" and proposal["requested_model"] == "test/model"
    state = call("evaluate", version=2, expected=[False, False])
    approval = dict(version=2, token=state["versions"][1]["evaluation"]["id"])
    roster[0] = author.model_copy(update={"instructions": "Different policy"})
    with pytest.raises(HTTPException, match="Agent unavailable"):
        call("promote", **approval)
    roster[0] = author
    gate["ready"] = False
    with pytest.raises(HTTPException, match="Release withheld"):
        call("promote", **approval)
    gate["ready"] = True
    monkeypatch.setattr(team_inference, "model", lambda: "changed")
    with pytest.raises(HTTPException, match="Model changed"):
        call("promote", **approval)
    assert call()["active"] == 1 and len(requests) == 2
    monkeypatch.setattr(team_inference, "model", lambda: "test/model")
    assert call("promote", **approval)["active"] == 2
    gate["ready"] = False
    with pytest.raises(HTTPException, match="Release withheld"):
        call("rollback", version=1)
    assert call()["active"] == 2


@pytest.mark.parametrize("call", [["60", "80", "65"]], indirect=True)
@pytest.mark.parametrize("holdout", [True, False])
def test_optimizer_never_uses_final_verdict_to_choose_or_relabel(call, holdout):
    call("generate", goal="Flag every above 65")
    call("test", version=1)
    call("activate", version=1)
    labels = [False, True, holdout]
    result = call("optimize", version=1, expected=labels)
    candidate = result["versions"][1]
    report = result["events"][-1]["evaluation"]
    assert result["active"] == 1 and candidate["method"] == "last"
    assert candidate["training_scores"] == {"last": 2, "minimum": 1, "maximum": 2, "mean": 2}
    assert report == candidate["evaluation"] and report["passed"] is not holdout
    with pytest.raises(HTTPException):
        call("optimize", version=1, expected=labels)
    if holdout:
        with pytest.raises(HTTPException):
            call("promote", version=2, token=report["id"])
        with pytest.raises(HTTPException, match="final check"):
            call("test", version=2)
        with pytest.raises(HTTPException, match="baseline"):
            call("improve", version=2, goal="Flag latest above 100")
        with pytest.raises(HTTPException):
            call("evaluate", version=2, expected=[False, True, False])
    else:
        assert call("promote", version=2, token=report["id"])["active"] == 2


def test_matching_active_rule_is_not_a_promotable_improvement(call):
    for threshold in (50, 100):
        rule = call("generate", goal=f"Flag any above {threshold}")
        number = len(rule["versions"])
        call("test", version=number)
        call("activate", version=number)
    call("improve", version=1, goal="Flag latest above 90")
    result = call("evaluate", version=3, expected=[False, False])
    report = result["versions"][2]["evaluation"]
    assert not report["passed"] and "active" in report["reason"]
    with pytest.raises(HTTPException):
        call("promote", version=3, token=report["id"])
