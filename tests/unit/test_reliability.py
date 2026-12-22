"""Year-one CSV examples use observed shipping outcomes, plus adversarial edits.

Northwind Orders 10248–61, 10350–63, 10450–63: unshipped after six days,
rank by shorter required lead time vs ISO weekday, segment carrier 2 vs other.
theLook orders 5–20, 105, 135–150, 205, 265–280: unshipped after two days, rank by item
count vs creation hour, segment single vs multi-item. The current rules are
illustrative policies. Order 205 spells user 5 as thelook:5 to demonstrate a reviewed alias.
"""
from contextlib import closing
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from pramanyx.evals import benchmark_history as history
from pramanyx.evals import cohort, reliability, store
from pramanyx.routers import profiles, training


def sample(name="thelook"):
    csv = (Path(__file__).parents[1] / "fixtures" / "reliability" / f"{name}.csv").read_text()
    return cohort.Trial(csv_text=csv, as_of="2026-02-01", max_age=7, authorized=True,
                        purpose="Review unshipped orders", metric="recall", capacity=2, false_cost=10,
                        min_gain=.05, max_cost=100, max_ms=100, min_segment=.1)


@pytest.fixture
def reader(monkeypatch, tmp_path):
    monkeypatch.setenv("PRAMANYX_SECRET_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(store, "_DB_PATH", tmp_path / "evals.db")
    return history.Access(("org", "ws", "user:owner", "policy"), True)


def test_data_issues_and_leakage_block_fit(reader):
    # A copy seeded with a duplicate, a missing label, a stale row, a rare group
    # and a label copy that is also from the future on the first row.
    trial = sample("thelook-blocked")
    errors = " ".join(cohort.inspect(trial)[0]["errors"])
    for issue in ("duplicates Row 2", "missing", "underrepresents rare", "stale", "future field proxy", "Label proxy"):
        assert issue in errors
    with pytest.raises(HTTPException, match="Resolve cohort"):
        reliability.run(reader, trial)


def test_aliases_outcome_maturity_and_insufficient_samples():
    trial = sample()
    trial.csv_text = trial.csv_text.replace("5,5,,", "5,5,alias,").replace("135,35,,", "135,35,alias,")
    trial.csv_text = trial.csv_text.replace("2026-01-03", "2026-01-06", 2)
    report, parts = cohort.inspect(trial)
    assert "incomplete" in str(report["excluded"])
    assert "5" not in [r["id"] for r in parts["train"]]
    trial.csv_text = trial.csv_text.replace("2026-01-06,0,3,5", "2026-01-03,0,3,5")
    report, parts = cohort.inspect(trial)
    assert "135 · 35 linked" in str(report["excluded"])
    groups = [r["group"] for part in parts.values() for r in part]
    assert len(groups) == len(set(groups))
    trial.csv_text = trial.csv_text.replace(",1,", ",0,")
    assert "rare or insufficient" in str(cohort.inspect(trial)[0]["errors"])


@pytest.mark.parametrize("name", ["northwind", "thelook"])
def test_real_samples_receipts_limits_and_veto(name, reader):
    trial = sample(name)
    report, parts = cohort.inspect(trial)
    assert not report["errors"]
    if name == "thelook":
        assert len(report["excluded"]) == 2
        assert "incomplete" in report["excluded"][0] and "thelook:5" in report["excluded"][1]
    run = reliability.run(reader, trial)
    assert reliability.run(reader, trial) == run
    claim = reliability.Claim(**run)
    result = reliability.verify(reader, claim)
    assert result["verified"] and result["keep_current"]
    assert "uncertain" in str(result["reasons"])
    assert set(result["results"]) == {"current", "simple", "candidate"}
    assert len({v["reviewed"] for v in result["results"].values()}) == 1
    assert len(result["predictions"]) == len(parts["test"])
    candidate = result["results"]["candidate"]
    assert (candidate["hits"], candidate["reviewed"], candidate["cost"]) == (
        (2, 4, 20) if name == "northwind" else (0, 2, 20)
    )
    assert not reliability.verify(reader, claim.model_copy(update={"score": claim.score + .1}))["verified"]
    assert not reliability.verify(reader, reliability.Claim(run_id="missing", score=0))["verified"]
    for i in range(4):
        scope = list(reader.scope)
        scope[i] += "changed"
        assert not reliability.verify(history.Access(tuple(scope), True), claim)["verified"]
    trial.capacity += 1
    with pytest.raises(HTTPException, match="fresh customers"):
        reliability.run(reader, trial)
    with closing(store._connect()) as db:
        db.execute("UPDATE eval_benchmark_reports SET evidence='bad' WHERE id=?", (claim.run_id,))
        db.commit()
    with pytest.raises(HTTPException, match="vetoed"):
        reliability.verify(reader, claim)


def test_confident_gain_still_requires_all_limits():
    plan = sample().model_dump()
    rows = [dict(week=i, id=str((i,j)), segment="all", label=j, current=1-j, simple=1-j, candidate=j)
            for i in range(100) for j in (0, 1)]
    plan.update(capacity=1)
    assert not reliability._audit(rows, plan, 1)["reasons"]
    assert "time" in str(reliability._audit(rows, plan, 101)["reasons"])
    plan.update(max_cost=0, min_segment=1)
    rows[1]["candidate"] = -1
    reasons = str(reliability._audit(rows, plan, 1)["reasons"])
    assert "cost" in reasons and "recall" in reasons


def test_factory_routes_enforce_profile_admin_training_and_purpose(reader, monkeypatch):
    app = FastAPI()
    app.include_router(training.router)
    client = TestClient(app)
    base = "/ai-factory/reliability/"
    body = sample().model_dump(mode="json")
    monkeypatch.setattr(history, "access", lambda _: reader)
    monkeypatch.setattr(profiles, "allowed_tools", lambda _: set())
    assert client.post(base+"run", json=body).status_code == 403
    monkeypatch.setattr(profiles, "allowed_tools", lambda _: {"ai-factory"})
    monkeypatch.setattr(history, "access", lambda _: history.Access(reader.scope, False))
    assert client.post(base+"run", json=body).status_code == 403
    monkeypatch.setattr(history, "access", lambda _: reader)
    monkeypatch.setattr("pramanyx.orgsettings.allows.allows", lambda _: False)
    assert client.post(base+"run", json=body).status_code == 409
    monkeypatch.setattr("pramanyx.orgsettings.allows.allows", lambda _: True)
    assert client.post(base+"run", json={**body, "authorized": False}).status_code == 422
    data = {k:body[k] for k in ("csv_text", "as_of", "max_age")}
    assert not client.post(base+"check", json=data).json()["errors"]
    response = client.post(base+"run", json=body)
    assert response.status_code == 200
    assert client.post(base+"verify", json=response.json()).json()["verified"]


def test_missing_fit_or_modified_baseline_cannot_pass(reader, monkeypatch):
    trial = sample()
    trial.metric = "precision"
    run = reliability.run(reader, trial)
    claim = reliability.Claim(**run)
    report = reliability.verify(reader, claim)
    assert report["verified"] and report["score"] == report["results"]["candidate"]["precision"]
    read = reliability._read

    def altered(scope, key):
        saved = read(scope, key)
        if key == claim.run_id:
            saved["predictions"][0]["simple"] += 100
        return saved

    monkeypatch.setattr(reliability, "_read", altered)
    assert not reliability.verify(reader, claim)["verified"]
    monkeypatch.setattr(reliability, "_read", lambda r, k: None if k.endswith("-fit") else read(r, k))
    assert not reliability.verify(reader, claim)["verified"]
