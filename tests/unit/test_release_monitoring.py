"""A new live deployment can be measured against its own approved evidence."""
import pytest
from fastapi import HTTPException

from pramanyx.evals import continuous, deployment, production


def test_only_the_active_promotion_can_anchor_monitoring(monkeypatch):
    live = deployment.Route("service", "new", "v2", "new", "ws")
    prior = dict(active="v2", restore={"version": "v1"},
                 events=[dict(id="event", action="Promoted", version="v2")],
                 audit=[dict(id="event", report="approved")])
    monkeypatch.setattr(deployment, "route", lambda conn: live)
    monkeypatch.setattr(deployment, "_state", lambda *_: (live, "", {}, prior, "stamp"))
    report = dict(run=dict(kind="Candidate", revision="rev", verified=True, total=1, live="v1", version="v2"),
                  answers=[dict(case="orders", status="pass", fingerprint="123", verification="verified")],
                  summary=dict(gate={"verdict": "Passed"}))
    monkeypatch.setattr(production, "evidence", lambda *_: report)
    args = (None, "shop", "", "approved")
    assert continuous.workload(*args, monitoring=True)[1].cases == ["orders"]
    with pytest.raises(HTTPException):
        continuous.workload(*args)  # no chained promotion
    for field, value in [("audit", [dict(id="other", report="approved")]), ("restore", None), ("active", "v3")]:
        with monkeypatch.context() as patch:
            patch.setitem(prior, field, value)
            with pytest.raises(HTTPException):
                continuous.workload(*args, monitoring=True)
    report["answers"][0]["verification"] = "fallback"
    with pytest.raises(HTTPException):
        continuous.workload(*args, monitoring=True)


def test_monitor_distinguishes_reference_drift_from_regression():
    before = dict(run=dict(verified=True, total=1),
                  answers=[dict(case="orders", status="pass", fingerprint="1", verification="verified")])
    after = dict(run=before["run"], answers=[dict(before["answers"][0], status="fail")],
                 summary=dict(counts={"fail": 1}))
    assert production.regression(before, after, 100, 0)["verdict"] == "Blocked"
    after["answers"][0]["fingerprint"] = "2"
    assert production.regression(before, after, 100, 0)["verdict"] == "Inconclusive"


def test_release_monitor_and_rollback_share_one_durable_history(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from pramanyx.kernel.ledger import Ledger

    ledger = Ledger(tmp_path / "release.sqlite")
    reader = SimpleNamespace(scope=("org", "retail", "owner", "audience"))
    workspace = SimpleNamespace(id="retail", name="Retail", is_default=False, connection_ids=["shop"])
    monkeypatch.setattr(deployment, "get_workspace", lambda _: workspace)
    monkeypatch.setattr(deployment, "list_workspaces", lambda: [workspace])
    monkeypatch.setattr(deployment, "workspace_for_connection", lambda _: workspace.id)
    monkeypatch.setattr(deployment.agents, "_ledger", lambda: ledger)
    monkeypatch.setattr(deployment, "binding_current", lambda org, target: org == "org")
    monkeypatch.setattr(deployment.provider, "resolve_binding",
                        lambda role, model=None: ("service", model or "default", "local"))

    def governance(agent, scope=None):
        raw = ledger.kv_get(deployment.agents._GOV_STORE, f"{scope}:{agent}") if scope else None
        return SimpleNamespace(enabled=True, model=(raw or {}).get("model", "old"))

    monkeypatch.setattr(deployment.agents, "effective_governance", governance)
    args = reader, "shop"
    initial = deployment.routing_stamp(*args)
    target = deployment.route("shop", "new")
    deployment.change(*args, initial, target=target, report_id="candidate")
    assert deployment.route("shop") == target
    assert deployment.active_report(*args) == "candidate"
    with pytest.raises(HTTPException) as stale:
        deployment.change(*args, initial)
    assert stale.value.status_code == 409
    assert deployment.active_report(*args) == "candidate"

    current = deployment.routing_stamp(*args)
    deployment.change(*args, current)
    assert deployment.route("shop").model == "old"
    assert deployment.active_report(*args) == ""
    _, _, raw, prior, _ = deployment._state(*args)
    assert "model" not in raw
    assert [e["action"] for e in prior["events"]] == ["Promoted", "Rolled back"]
    assert [a["id"] for a in prior["audit"]] == [e["id"] for e in prior["events"]]
