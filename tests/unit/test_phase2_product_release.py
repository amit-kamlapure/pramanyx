"""Private revenue captures and real governed checks, using only disposable local stores."""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta

import duckdb
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient

from pramanyx.db import pool, registry
from pramanyx.org import context
from pramanyx.pipeline import data_product as dp
from pramanyx.pipeline import incremental
from pramanyx.quality import product_release, results
from pramanyx.routers.data_products import create_router

SPEC = dp.Definition(fact_table="main.orders", fact_key="id", day_column="placed",
                     amount_column="paid", foreign_key="buyer", dimension_table="main.buyers",
                     dimension_key="id", metric="Daily revenue")
PRODUCT = "daily"
GATE = product_release.gate


@pytest.fixture
def mart(tmp_path, monkeypatch):
    monkeypatch.setenv("PRAMANYX_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("PRAMANYX_SECRET_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("PRAMANYX_LOCAL_USER", "release-operator")
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "0")
    monkeypatch.setattr(registry, "REGISTRY_DB", tmp_path / "registry.db")
    monkeypatch.setattr(results, "_DB_PATH", tmp_path / "quality.db")
    path = tmp_path / "orders.duckdb"
    with duckdb.connect(str(path)) as db:
        db.execute("CREATE TABLE buyers(id VARCHAR)")
        db.execute("INSERT INTO buyers VALUES ('private-person'), ('NULL')")
        db.execute("CREATE TABLE orders(id INTEGER, placed DATE, paid INTEGER, buyer VARCHAR)")
        db.execute("""INSERT INTO orders VALUES
            (1, '2026-01-01', 10, 'private-person'), (2, '2026-01-01', 20, 'NULL')""")
    token = context.set_actor("release-operator")
    try:
        conn = registry.add_connection("Fixture", "duckdb", str(path))

        def change(sql):
            pool.evict_conn(conn)
            with duckdb.connect(str(path)) as db:
                db.execute(sql)

        yield (conn, incremental.pipeline_scope(conn, None), PRODUCT), change
    finally:
        pool.evict_conn(conn)
        context.reset_actor(token)


def release(key, raw, revision=0, **kwargs):
    return dp.rebuild(*key, raw["raw_id"], expected_revision=revision, gate=GATE, **kwargs)


def checks(receipt):
    return {c["name"]: c for c in receipt["checks"] if c["name"].startswith("quality_")}


def test_null_key_then_check_access_loss_leave_original_dated_total(mart):
    key, change = mart
    good = dp.capture(*key, SPEC)
    first = release(key, good)
    assert first["status"] == "published", first
    head = dp.current(*key)
    part, = head["partitions"]
    assert (part["revenue"], part["captured_at"]) == ("30", good["captured_at"])
    evidence = results.results_for_run(first["release_id"])
    assert len(evidence) == 3
    for result in evidence:
        check = checks(first)[result.rule_name]
        assert check["status"] == "pass" and check["checked_at"] == result.checked_at
        assert check["check_id"] == result.id and result.id.startswith(good["raw_id"] + ":")
        assert not result.blocking and result.criticality == "error"
    change("UPDATE orders SET id=NULL, paid=90 WHERE id=1")
    bad = dp.capture(*key, SPEC)
    failed = release(key, bad, 1)
    assert failed["status"] == "held" and failed["revision"] == 1
    broken = checks(failed)["quality_fact_key"]
    assert broken["status"] == "fail" and broken["violations"] == 1
    assert any(r.blocking and r.id == broken["check_id"] for r in results.results_for_run(failed["release_id"]))
    assert dp.current(*key) == head

    # Remove only a disposable source relation. Sealed capture and pipeline store remain readable.
    change("DROP TABLE orders")
    denied = release(key, bad, 1)
    assert denied["status"] == "held" and denied["revision"] == 1
    assert checks(denied)["quality_access"]["status"] == "unavailable"
    assert denied["raw_id"] == failed["raw_id"] and denied["release_id"] != failed["release_id"]
    assert not results.results_for_run(denied["release_id"])
    assert dp.history(*key) == [denied, failed, first]
    assert dp.current(*key) == head
    assert "private-person" not in json.dumps(dp.history(*key))


def test_stale_projection_with_same_counts_and_total_must_be_recaptured(mart):
    key, change = mart
    raw = dp.capture(*key, SPEC)
    assert release(key, raw)["status"] == "published"
    head = dp.current(*key)
    change("UPDATE orders SET paid=30-paid")
    stale = release(key, raw, 1)
    assert stale["status"] == "held", stale
    assert checks(stale)["quality_raw_version"]["status"] == "stale"
    assert dp.current(*key) == head
    fresh = dp.capture(*key, SPEC)
    assert release(key, fresh, 1)["status"] == "published"


def test_unreadable_quality_store_holds_even_when_all_source_counts_pass(mart, tmp_path, monkeypatch):
    key, _ = mart
    raw = dp.capture(*key, SPEC)
    assert release(key, raw)["status"] == "published"
    before = dp.current(*key)
    monkeypatch.setattr(results, "_DB_PATH", tmp_path)  # a directory cannot serve as a quality database
    held = release(key, raw, 1)
    assert held["status"] == "held"
    assert checks(held)["quality_evidence"]["status"] == "unavailable"
    assert dp.current(*key) == before
    assert str(tmp_path) not in json.dumps(held)


def test_check_specific_denial_is_independent_of_access_to_snapshot(mart, monkeypatch):
    key, _ = mart
    raw = dp.capture(*key, SPEC)
    first = release(key, raw)
    assert first["status"] == "published"
    calls = []

    def denied(conn_id, label, sql):
        calls.append((conn_id, label, sql))
        raise PermissionError("private diagnostic")

    monkeypatch.setattr(product_release, "gate_user_sql", denied)
    held = release(key, raw, 1)
    assert held["status"] == "held"
    assert calls and calls[0][:2] == (key[0], "expectations")
    assert checks(held)["quality_fact_key"]["status"] == "unavailable"
    assert not results.results_for_run(held["release_id"])
    assert "private diagnostic" not in str(held)
    assert dp.current(*key)["release_id"] == first["release_id"]


@pytest.mark.parametrize("condition", ["missing", "wrong_version", "expired"])
def test_only_fresh_readable_evidence_for_this_attempt_can_pass(mart, monkeypatch, condition):
    key, _ = mart
    read = results.results_for_run

    def changed(run):
        rows = read(run)
        if condition == "missing":
            return []
        if condition == "expired":
            return [replace(row, checked_at="2001-01-01T00:00:00Z") for row in rows]
        return [replace(row, run_id="earlier") for row in rows]

    monkeypatch.setattr(results, "results_for_run", changed)
    held = release(key, dp.capture(*key, SPEC))
    assert held["status"] == "held" and dp.current(*key) is None
    assert checks(held)["quality_evidence"]["status"] == ("unavailable" if condition == "missing" else "stale")


@pytest.mark.parametrize(("loss", "reason", "status"), [
    ("none", "quality_historical_manifest", "pass"),
    ("missing", "quality_historical_evidence", "unavailable"),
    ("policy", "quality_historical_evidence", "stale"),
    ("failed", "quality_historical_evidence", "fail"),
    ("access", "quality_dimension_key", "unavailable"),
])
def test_rollback_requires_current_access_and_each_retained_days_original_approval(
        mart, monkeypatch, loss, reason, status):
    key, change = mart
    change("INSERT INTO orders VALUES (3, '2026-01-02', 7, 'NULL')")
    first = release(key, dp.capture(*key, SPEC))
    change("UPDATE orders SET paid=25 WHERE id=2")
    partial = release(key, dp.capture(*key, SPEC), 1, days=["2026-01-01"])
    mixed = dp.current(*key)["partitions"]
    assert [(p["raw_id"], p["revenue"]) for p in mixed] == [
        (partial["raw_id"], "35"), (first["raw_id"], "7")]
    change("UPDATE orders SET paid=99")
    assert release(key, dp.capture(*key, SPEC), 2)["status"] == "published"
    latest = dp.current(*key)

    if loss == "access":
        # Deny only the third check. Both sealed captures and the live tables remain readable.
        policy = product_release.gate_user_sql

        def deny_dimension(conn_id, label, sql):
            if "buyers" in sql:
                raise PermissionError
            return policy(conn_id, label, sql)

        monkeypatch.setattr(product_release, "gate_user_sql", deny_dimension)
    elif loss != "none":
        # Damage just one approval of the retained day in this fixture's disposable database.
        mutation = {
            "missing": "DELETE FROM quality_results WHERE id=?",
            "policy": "UPDATE quality_results SET ruleset_fingerprint='different' WHERE id=?",
            "failed": "UPDATE quality_results SET passed=0, violations=1 WHERE id=?",
        }[loss]
        original_id = checks(first)["quality_fact_key"]["check_id"]
        with closing(sqlite3.connect(results._DB_PATH)) as db, db:
            assert db.execute(mutation, (original_id,)).rowcount == 1

    attempt = dp.rollback(*key, partial["release_id"], expected_revision=3, gate=GATE)
    assert checks(attempt)[reason]["status"] == status
    assert not results.results_for_run(attempt["release_id"])
    if loss == "none":
        assert attempt["status"] == "published" and attempt["revision"] == 4
        assert attempt["manifest_digest"] == partial["manifest_digest"]
        assert dp.current(*key)["partitions"] == mixed
    else:
        assert attempt["status"] == "held" and attempt["revision"] == 3
        assert dp.current(*key) == latest


def test_rollback_judges_freshness_at_original_publication_without_refreshing_proof(mart, monkeypatch):
    key, change = mart
    first = release(key, dp.capture(*key, SPEC))
    original = results.results_for_run(first["release_id"])
    change("UPDATE orders SET paid=0")
    assert release(key, dp.capture(*key, SPEC), 1)["status"] == "published"
    future = (datetime.fromisoformat(first["published_at"]) + timedelta(days=2)).isoformat()
    staleness = results.Result.staleness
    monkeypatch.setattr(results.Result, "staleness", lambda self, *, now=None: staleness(self, now=now or future))
    assert original and all(row.staleness() == "stale" for row in original)
    restored = dp.rollback(*key, first["release_id"], expected_revision=2, gate=GATE)
    assert restored["status"] == "published"
    assert not results.results_for_run(restored["release_id"])
    assert results.results_for_run(first["release_id"]) == original


def test_rollback_cannot_infer_approval_for_a_pre_gate_publication(mart):
    key, _ = mart
    raw = dp.capture(*key, SPEC)
    old = dp.rebuild(*key, raw["raw_id"], expected_revision=0)
    assert old["status"] == "published" and not old["gate_required"]
    checked = release(key, raw, 1)
    assert checked["status"] == "published"
    attempt = dp.rollback(*key, old["release_id"], expected_revision=2, gate=GATE)
    assert attempt["status"] == "held"
    assert checks(attempt)["quality_historical_evidence"]["status"] == "unavailable"
    assert dp.current(*key)["release_id"] == checked["release_id"]


def test_mounted_router_refuses_client_results_and_rechecks_repairs_and_rollback(mart):
    key, change = mart
    app = FastAPI()
    app.include_router(create_router(gate=GATE))
    url = f"/pipelines/{key[0]}/data-products/{PRODUCT}"
    with TestClient(app) as client:
        def post(action, **data):
            response = client.post(f"{url}/{action}", json=data)
            assert response.status_code == 200, response.text
            return response.json()

        original = post("capture", **SPEC.model_dump())
        body = dict(expected_revision=0, raw_id=original["raw_id"])
        assert client.post(url + "/rebuild", json={**body, "checks": [{"status": "pass"}]}).status_code == 422
        first = post("rebuild", **body)
        assert first["status"] == "published"
        change("UPDATE orders SET paid=25 WHERE id=2")
        second = post("capture", **SPEC.model_dump())
        selection = dict(expected_revision=1, raw_id=second["raw_id"], days=["2026-01-01"])
        assert client.post(url + "/rebuild", json=selection).status_code == 422
        before = client.get(url).json()
        plan = post("repair/plan", **selection)
        assert plan["release_id"] == first["release_id"]
        assert client.get(url).json() == before
        assert client.post(url + "/repair/execute", json=selection).status_code == 422
        repaired = post("repair/execute", **selection, plan_id=plan["plan_id"])
        assert repaired["status"] == "published" and len(checks(repaired)) == 3
        assert repaired["plan_id"] == plan["plan_id"]
        assert repaired["delivery_suppressed"] and repaired["alerts_suppressed"]
        head = client.get(url).json()
        assert head["partitions"][0]["revenue"] == "35"
        rollback = dict(release_id=first["release_id"], expected_revision=2)
        # A fresh reading of today's table would fail. Only the historical data was approved.
        change("UPDATE orders SET id=NULL WHERE id=2")
        restored = post("rollback", **rollback)
        assert restored["status"] == "published" and restored["revision"] == 3
        assert checks(restored)["quality_historical_manifest"]["status"] == "pass"
        assert client.get(url).json()["partitions"] == before["partitions"]
        assert restored["captured_at"] == original["captured_at"]
        assert not results.results_for_run(restored["release_id"])
        assert {c["check_id"] for c in checks(first).values()}.isdisjoint(
            c["check_id"] for c in checks(restored).values())
