"""Local validation studies. Fixtures derived read-only from year-one Northwind and theLook.

Northwind indexes the first order for each customer with no repeat order in the
next 60 days as the positive label. The current score ranks shorter required
lead times first. Signal is ISO weekday. Dates before October 2016 are train,
then through December are tune, then test. Products use QuantityPerUnit containing
bottles or theLook category Jeans. Neither rule is a production claim.
"""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from pydantic import ValidationError

from pramanyx.evals import benchmark_history as history
from pramanyx.evals import store, studies

DATA = Path(__file__).parents[1] / "fixtures"


@pytest.fixture
def owner(tmp_path, monkeypatch):
    monkeypatch.setenv("PRAMANYX_SECRET_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(store, "_DB_PATH", tmp_path/"evals.db")
    return history.Access(("org", "workspace", "user:owner", "policy"), True)


def forecast():
    return studies.Forecast(
        kind="forecast", source="Northwind Orders year one", approved=True,
        question="Who might leave in 60 days?", target="No repeat purchase", horizon=60,
        as_of="2018-05-06", capacity=2, false_cost=10, max_cost=100, min_gain=.05,
        max_ms=500, budget=30, methods=["centroid", "logistic", "signal"],
        csv_text=(DATA/"studies/northwind-60.csv").read_text())


def prompts():
    return studies.Prompts(
        kind="prompts", source="theLook products year one", approved=True, target="Jeans",
        max_ms=500, min_gain=.05, budget=500, rule="jeans", original="1|jeans\n0|tops",
        revision="1|tops\n0|jeans", csv_text=(DATA/"studies/thelook-cases.csv").read_text())


def refuse():
    raise HTTPException(409, "Training disabled")


def test_approval_and_skip_without_training(owner):
    plan = forecast()
    with pytest.raises(ValidationError):
        studies.Forecast(**{**plan.model_dump(), "approved": False})
    with pytest.raises(HTTPException, match="disabled"):
        studies.run(owner, plan, refuse)
    assert not studies.recent(owner)
    plan.csv_text = ""
    skip = studies.run(owner, plan, refuse)
    assert skip["skipped"] and not skip["results"]
    plan.csv_text = (DATA/"reliability/thelook.csv").read_text()
    plan.as_of = studies.date(2026, 2, 1)
    mismatch = studies.run(owner, plan, refuse)
    assert mismatch["skipped"] and "60-day horizon" in mismatch["reasons"][0]
    assert skip["revision"] != mismatch["revision"]


def test_atomic_reservation_and_disjoint_worker_inputs(owner, monkeypatch):
    dispatched = []
    execute = studies._execute

    def track(payload):
        dispatched.append(payload)
        return execute(payload)

    monkeypatch.setattr(studies, "_execute", track)
    plan = forecast()
    result = studies.run(owner, plan, lambda: None)
    assert result["spent"] == 30 and result["stopped"] == ["signal"]
    assert len(dispatched) == len({r["pid"] for r in result["results"]}) == 3
    assert all(r["denied"] == ["files", "network"] for r in result["results"])
    for job in dispatched:
        assert set(job) <= {"inputs", "method", "train", "labels"}
        assert len(job["inputs"]) == 10 and all(len(row) == 2 for row in job["inputs"])
        if job["method"] != "current":
            assert len(job["train"]) == len(job["labels"]) == 21
    assert len(result["validation"]) == 10
    assert studies.read(owner, result["id"]) == result
    for index in range(4):
        scope = list(owner.scope)
        scope[index] += "-other"
        outsider = history.Access(tuple(scope), True)
        assert not studies.recent(outsider)
        with pytest.raises(HTTPException, match="unavailable"):
            studies.read(outsider, result["id"])


def test_malicious_worker_cannot_self_approve(monkeypatch):
    reply = dict(scores=[1], model={}, denied=["files", "network"], pid=1, ms=1, approved=True)
    monkeypatch.setattr(studies.subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=json.dumps(reply)))
    with pytest.raises(ValueError, match="Invalid worker receipt"):
        studies._execute(dict(inputs=[[0, 1]]))


def test_budget_and_prompt_regression_then_improvement(owner):
    plan = prompts()
    plan.budget = 1
    result = studies.run(owner, plan, refuse)
    assert result["spent"] == 0 and not result["results"]
    plan.budget = 500
    result = studies.run(owner, plan, lambda: None)
    _, original, revision = result["results"]
    assert original["quality"] == 1 and revision["quality"] == 0
    assert len(revision["regressions"]) == 8 and "Keep the original" in str(result["reasons"])
    plan.rule = "tops"
    plan.original, plan.revision = plan.revision, plan.original
    better = studies.run(owner, plan, lambda: None)
    assert better["choice"] == "revision" and better["results"][-1]["preferred"]
    assert better["revision"] != result["revision"]
    plan.csv_text = "id,text,label\n1,item,1\n1,item,0"
    with pytest.raises(HTTPException, match="unique validation"):
        studies.run(owner, plan, refuse)
