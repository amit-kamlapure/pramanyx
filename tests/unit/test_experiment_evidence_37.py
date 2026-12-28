"""#37. Fit synthetic trials in the real private store. No runtime, registry or provider."""
import json
from contextlib import closing
from dataclasses import replace
from datetime import date, timedelta

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException

from pramanyx import telemetry
from pramanyx.evals import benchmark_history, cohort, experiment_evidence, reliability, store
from pramanyx.secretvault import decrypt_secret, encrypt_secret


@pytest.fixture
def reader(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "_DB_PATH", tmp_path / "evals.db")
    monkeypatch.setenv("PRAMANYX_SECRET_KEY", Fernet.generate_key().decode())
    return benchmark_history.Access(("synthetic", "workspace", "user:private-owner", "policy"), True)


def trial(version=1, *, weeks=20):
    # Both approved baselines rank the wrong two rows each week. A fitted negative
    # slope can recover both positives. Vary scale and groups between fresh trials.
    rows = [cohort.HEADER]
    for week, split in enumerate(["train", "tune"] + ["test"] * weeks):
        day = date(2024, 1, 1) + timedelta(weeks=week)
        for j in range(4):
            key = f"private-case-{version}-{week}-{j}"
            rows.append(f"{key},{key},,private-segment,{split},{day},{day},{day + timedelta(days=1)},"
                        f"{int(j < 2)},{j},{version * j}")
    return cohort.Trial(csv_text="\n".join(rows), as_of="2025-01-01", max_age=7,
                        purpose="private-purpose", authorized=True, metric="recall", capacity=2,
                        false_cost=1, min_gain=.05, max_cost=1, max_ms=1000, min_segment=.5)


def measure(reader, version=1, **kwargs):
    return reliability.Claim(**reliability.run(reader, trial(version, **kwargs)))


def test_exact_fit_and_held_out_results_survive_another_run(reader):
    with telemetry.bind_trace("0123abcd"):
        first = measure(reader)
    with telemetry.bind_trace("fedcba98"):
        second = measure(reader, 2)
        assert measure(reader) == first
        a = experiment_evidence.receipt(reader, first)
        b = experiment_evidence.receipt(reader, second)
    assert (a["trace_id"], b["trace_id"]) == ("0123abcd", "fedcba98")
    for field in ("evaluation_id", "fit_id", "dataset_revision", "artifact_sha256",
                  "test_sha256", "predictions_sha256", "receipt_id"):
        assert a[field] != b[field]
    assert a["evaluation_id"] == first.run_id
    assert a["fit_id"] == first.run_id + "-fit"
    assert (a["score"], a["cases"], a["reviewed"], a["hits"]) == (1, 80, 40, 40)
    assert a["code_sha256"] == reliability.CODE and a["python"]
    original = reliability.verify(reader, first)
    assert original["verified"] and not original["keep_current"]
    assert a["weeks"] == 20 and a["gain_lower_bounds"] == original["lower"]
    assert a["artifact_sha256"] == cohort.fingerprint(original["model"])
    assert a["test_sha256"] == original["receipt"]["test"]
    assert a["predictions_sha256"] == cohort.fingerprint(original["predictions"])
    assert "weights" not in json.dumps(a)
    reopened = experiment_evidence.retrieve(reader, a["receipt_id"])
    assert reopened == {"evidence": a, "artifact": original["model"]}
    assert "private-" not in json.dumps(reopened)
    assert not benchmark_history.recent(reader)
    # Pair one run’s ID with another run’s evaluation fingerprint.
    for bad in (second.run_id + "." + a["receipt_id"].split(".")[1], first.run_id,
                a["receipt_id"] + "0", a["fit_id"], None):
        with pytest.raises(HTTPException):
            experiment_evidence.retrieve(reader, bad)


@pytest.mark.parametrize("index", range(4))
def test_no_scope_transfer(reader, index):
    claim = measure(reader)
    receipt = experiment_evidence.receipt(reader, claim)
    assert receipt["trace_id"] is None
    scope = list(reader.scope)
    scope[index] += "-changed"
    for other in (replace(reader, scope=tuple(scope)), replace(reader, traces=False)):
        with pytest.raises(HTTPException):
            experiment_evidence.receipt(other, claim)
        with pytest.raises(HTTPException):
            experiment_evidence.retrieve(other, receipt["receipt_id"])


def test_veto_incorrect_claim_and_changed_code(reader, monkeypatch):
    vetoed = measure(reader, weeks=1)
    assert reliability.verify(reader, vetoed)["keep_current"]
    with pytest.raises(HTTPException):
        experiment_evidence.receipt(reader, vetoed)
    with telemetry.bind_trace("private-purpose"):
        claim = measure(reader, 2)
    with pytest.raises(HTTPException):
        experiment_evidence.receipt(reader, reliability.Claim(run_id=claim.run_id, score=.5))
    proof = experiment_evidence.receipt(reader, claim)
    assert proof["trace_id"] is None
    monkeypatch.setattr(reliability, "CODE", "changed")
    with pytest.raises(HTTPException):
        experiment_evidence.retrieve(reader, proof["receipt_id"])


@pytest.mark.parametrize("part", ["-plan", "-fit", "", "trace", "prediction", "unauthorized", "weights", "corrupt"])
def test_missing_or_changed_evidence_is_withheld(reader, part):
    claim = measure(reader)
    receipt = experiment_evidence.receipt(reader, claim)
    with closing(store._connect()) as db:
        if part in ("-plan", "-fit", ""):
            db.execute("DELETE FROM eval_benchmark_reports WHERE id=?", (claim.run_id + part,))
        elif part == "corrupt":
            db.execute("UPDATE eval_benchmark_reports SET evidence='invalid' WHERE id=?", (claim.run_id,))
        else:
            # Preserve a valid encrypted envelope. Changing a score without changing
            # rank or changing attribution must still invalidate the original pin.
            key = claim.run_id + {"unauthorized": "-plan", "weights": "-fit"}.get(part, "")
            blob = db.execute("SELECT evidence FROM eval_benchmark_reports WHERE id=?", (key,)).fetchone()[0]
            saved = json.loads(decrypt_secret(blob))
            report = saved["report"]
            if part == "trace":
                report["trace_id"] = "12345678"
            elif part == "prediction":
                report["predictions"][0]["candidate"] += .001
            elif part == "weights":
                report["model"]["weights"][0] += .001
            else:
                report["receipt"]["plan"]["authorized"] = False
            db.execute("UPDATE eval_benchmark_reports SET evidence=? WHERE id=?",
                       (encrypt_secret(json.dumps(saved)), key))
        db.commit()
    with pytest.raises(HTTPException):
        experiment_evidence.retrieve(reader, receipt["receipt_id"])


def test_local_mlflow_tracking_feasibility_only(reader, tmp_path, monkeypatch):
    """A test-only client writes identifiers locally. No automatic product export."""
    monkeypatch.setenv("MLFLOW_DISABLE_TELEMETRY", "true")
    monkeypatch.setenv("MLFLOW_ALLOW_FILE_STORE", "true")
    mlflow = pytest.importorskip("mlflow", minversion="3.0")
    uri = str(tmp_path / "mlruns")
    client = mlflow.MlflowClient(tracking_uri=uri, registry_uri=uri)
    experiment = client.create_experiment("synthetic-37")
    expected = {}
    for version, trace in enumerate(("1234abcd", "5678abcd"), start=1):
        with telemetry.bind_trace(trace):
            evidence = experiment_evidence.receipt(reader, measure(reader, version))
        fields = ("trace_id", "evaluation_id", "fit_id", "test_sha256", "artifact_sha256")
        tags = {field: evidence[field] for field in fields}
        run_id = client.create_run(experiment, tags=tags, run_name=f"trial-{version}").info.run_id
        client.log_metric(run_id, evidence["metric"], evidence["score"])
        client.set_terminated(run_id)
        expected[run_id] = evidence

    other = mlflow.MlflowClient(tracking_uri=uri, registry_uri=uri)
    assert {run.info.run_id for run in other.search_runs([experiment])} == set(expected)
    for run_id, evidence in expected.items():
        tracked = other.get_run(run_id)
        assert tracked.info.status == "FINISHED"
        assert tracked.data.metrics == {"recall": evidence["score"]}
        assert all(tracked.data.tags[k] == evidence[k] for k in fields)
        assert not other.list_artifacts(run_id)
        assert "private-" not in json.dumps(tracked.data.tags)
        with pytest.raises(HTTPException):
            experiment_evidence.retrieve(reader, run_id)
        assert experiment_evidence.retrieve(reader, evidence["receipt_id"])["evidence"] == evidence
