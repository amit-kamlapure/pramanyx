"""Local product releases, actual quality checks and independent competing writers."""
import json
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from threading import Event

import duckdb
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from pramanyx.db import pool, registry
from pramanyx.org import context
from pramanyx.pipeline import data_product as dp
from pramanyx.pipeline import incremental, partition_repair as repair
from pramanyx.quality import product_release, results
from pramanyx.routers.data_products import create_router

DAYS = [f"2026-11-{d:02d}" for d in range(1, 6)]
HISTORY = DAYS[1:4]
SPEC = dp.Definition(fact_table="main.sales", fact_key="id", day_column="sold",
                     amount_column="amount", foreign_key="sku", dimension_table="main.products",
                     dimension_key="sku", metric="Net sales")


@pytest.fixture
def mart(tmp_path, monkeypatch):
    monkeypatch.setenv("PRAMANYX_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("PRAMANYX_SECRET_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("PRAMANYX_LOCAL_USER", "repair-owner")
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "0")
    monkeypatch.setattr(registry, "REGISTRY_DB", tmp_path / "registry.db")
    monkeypatch.setattr(results, "_DB_PATH", tmp_path / "quality.db")
    path = str(tmp_path / "repair.duckdb")
    with duckdb.connect(path) as db:
        db.execute("CREATE TABLE products(sku VARCHAR)")
        db.execute("INSERT INTO products VALUES ('private-sku')")
        db.execute("CREATE TABLE sales(id INTEGER, sold DATE, amount DECIMAL(12,2), sku VARCHAR)")
        db.executemany("INSERT INTO sales VALUES (?, ?, ?, 'private-sku')",
                       [(n, d, n) for n, d in enumerate(DAYS, 1)] + [(6, HISTORY[0], 3)])

    token = context.set_actor("repair-owner")
    try:
        cid = registry.add_connection("Local sales", "duckdb", path)
        key = (cid, incremental.pipeline_scope(cid, None), "sales")

        def change(sql):
            pool.evict_conn(cid)
            with duckdb.connect(path) as db:
                db.execute(sql)

        yield key, change
    finally:
        pool.evict_conn(cid)
        context.reset_actor(token)


def publish(key):
    raw_id = dp.capture(*key, SPEC)["raw_id"]
    first = dp.rebuild(*key, raw_id, expected_revision=0, gate=product_release.gate)
    assert first["status"] == "published", first["checks"]
    return dp.current(*key)


def selection(raw_id, days=HISTORY, revision=1):
    return repair.PlanRequest(raw_id=raw_id, days=days, expected_revision=revision)


def confirm(plan, **changes):
    body = {k: plan[k] for k in ("raw_id", "expected_revision", "days", "plan_id")}
    return repair.RepairExecution(**(body | changes))


def test_router_requires_preview_and_fresh_confirmation(mart):
    key, _ = mart
    first = publish(key)
    app = FastAPI()
    app.include_router(create_router(gate=product_release.gate))
    url = f"/pipelines/{key[0]}/data-products/{key[2]}"
    request = selection(first["raw_id"]).model_dump()
    with TestClient(app) as client:
        assert client.post(url + "/rebuild", json=request).status_code == 422
        assert client.post(url + "/repair/execute", json=request).status_code == 422
        assert client.post(url + "/repair/plan", json=request | {"owner": "other"}).status_code == 422
        response = client.post(url + "/repair/plan", json=request)
        assert response.status_code == 200, response.text
        assert "private-sku" not in response.text
        approved = confirm(response.json()).model_dump()
        assert client.post(url + "/repair/execute", json=approved | {"days": DAYS}).status_code == 409
        assert client.get(url).json() == first
        result = client.post(url + "/repair/execute", json=approved)
        assert result.status_code == 200 and result.json()["status"] == "published"
        assert result.json()["plan_id"] == approved["plan_id"]
        assert client.post(url + "/repair/execute", json=approved).status_code == 409
        assert client.get(url).json()["revision"] == 2


def test_three_days_during_today_refresh_require_new_review(mart, monkeypatch):
    key, change = mart
    initial = publish(key)
    change("UPDATE sales SET amount=amount+10 WHERE id IN (2,3,4,5)")
    raw_id = dp.capture(*key, SPEC)["raw_id"]

    def unexpected(*args, **kwargs):
        pytest.fail("A repair attempted to deliver or start an automation")

    monkeypatch.setattr("pramanyx.notifications.executor.fire_action", unexpected)
    monkeypatch.setattr("pramanyx.automations.engine.run_automation", unexpected)
    monkeypatch.setattr("pramanyx.automations.engine.claim_delivery", unexpected)
    preview = repair.plan(*key, selection(raw_id, HISTORY[::-1]))
    assert preview == repair.plan(*key, selection(raw_id))
    assert len(dp.history(*key)) == 1
    assert preview["owner"] == "repair-owner" and preview["metric"] == "Net sales"
    assert preview["inputs"] == ["main.sales", "main.products"]
    assert preview["delivery_suppressed"] and preview["alerts_suppressed"]
    assert preview["estimated_work"] == dict(fact_rows=6, dimension_rows=1, partitions_to_rebuild=3,
                                              partitions_to_retain=2, manifest_rows=5)
    assert preview["impacted_outputs"] == [
        dict(day=p["day"], action="replace", previous_version=p["version"], previous_rows=p["row_count"])
        for p in initial["partitions"][1:4]]
    assert "private-sku" not in json.dumps(preview) and key[1] not in json.dumps(preview)

    checked, resume = Event(), Event()

    def pause_at_publication(candidate):
        checks = product_release.gate(candidate)
        checked.set()
        if not resume.wait(15):
            raise TimeoutError()
        return checks

    with ThreadPoolExecutor(max_workers=1) as worker:
        future = worker.submit(copy_context().run, repair.execute, *key, confirm(preview), gate=pause_at_publication)
        try:
            assert checked.wait(15)
            today = dp.rebuild(*key, raw_id, expected_revision=1, days=DAYS[-1:], gate=product_release.gate)
            assert today["status"] == "published" and today["revision"] == 2
        finally:
            resume.set()
        with pytest.raises(HTTPException) as conflict:
            future.result(timeout=15)
        assert conflict.value.status_code == 409

    interim = dp.current(*key)["partitions"]
    assert interim[:-1] == initial["partitions"][:-1] and interim[-1]["revenue"] == "15.00"
    with pytest.raises(HTTPException) as stale:
        repair.execute(*key, confirm(preview), gate=product_release.gate)
    assert stale.value.status_code == 409

    updated = repair.plan(*key, selection(raw_id, revision=2))
    assert updated["plan_id"] != preview["plan_id"]
    result = repair.execute(*key, confirm(updated), gate=product_release.gate)
    assert result["status"] == "published" and result["revision"] == 3
    assert result["plan_id"] == updated["plan_id"] and result["action"] == "repair"
    assert result["delivery_suppressed"] and result["alerts_suppressed"]
    assert result["days"] == HISTORY and "private-sku" not in json.dumps(result)
    parts = dp.current(*key)["partitions"]
    assert parts[0] == interim[0] and parts[-1] == interim[-1]
    assert [p["revenue"] for p in parts] == ["1.00", "15.00", "13.00", "14.00", "15.00"]
    assert all(p["version"] != old["version"] and p["raw_id"] == raw_id
               for p, old in zip(parts[1:4], interim[1:4]))
    assert [r["revision"] for r in dp.history(*key)] == [3, 2, 1]


def test_no_head_wrong_definition_and_foreign_scope(mart):
    key, _ = mart
    raw_id = dp.capture(*key, SPEC)["raw_id"]
    with pytest.raises(HTTPException) as missing:
        repair.plan(*key, selection(raw_id, revision=0))
    assert missing.value.status_code == 409
    publish(key)
    other = dp.capture(*key, SPEC.model_copy(update={"metric": "Another metric"}))
    for raw, code in [(other["raw_id"], 409), ("0" * 32, 404)]:
        with pytest.raises(HTTPException) as error:
            repair.plan(*key, selection(raw))
        assert error.value.status_code == code
    with pytest.raises(HTTPException) as denied:
        repair.plan(key[0], "another-scope", key[2], selection(raw_id))
    assert denied.value.status_code == 403
    assert len(dp.history(*key)) == 1


def test_execute_binds_capture_days_actor_and_revision(mart):
    key, _ = mart
    first = publish(key)
    another = dp.capture(*key, SPEC)["raw_id"]
    preview = repair.plan(*key, selection(first["raw_id"]))
    for changes in (dict(raw_id=another), dict(days=[DAYS[0]]), dict(plan_id="0" * 64), dict(expected_revision=2)):
        with pytest.raises(HTTPException) as conflict:
            repair.execute(*key, confirm(preview, **changes), gate=lambda _: pytest.fail("unreviewed repair"))
        assert conflict.value.status_code == 409
    token = context.set_actor("different-owner")
    try:
        with pytest.raises(HTTPException) as denied:
            repair.execute(*key, confirm(preview), gate=product_release.gate)
        assert denied.value.status_code == 403
    finally:
        context.reset_actor(token)
    with pytest.raises(HTTPException) as unavailable:
        repair.execute(*key, confirm(preview), gate=None)
    assert unavailable.value.status_code == 503
    assert len(dp.history(*key)) == 1 and dp.current(*key) == first


def test_missing_day_and_changed_source_hold_then_add(mart):
    key, change = mart
    first = publish(key)
    days = [DAYS[1], "2026-11-06"]
    preview = repair.plan(*key, selection(first["raw_id"], days))
    assert preview["impacted_outputs"][1] == dict(day=days[-1], action="add", previous_version=None, previous_rows=0)
    assert preview["estimated_work"]["manifest_rows"] == 6
    missing = repair.execute(*key, confirm(preview), gate=product_release.gate)
    assert missing["status"] == "held" and missing["revision"] == 1
    assert any(c["name"] == "missing_day" and c["violations"] == 1 for c in missing["checks"])
    assert dp.current(*key) == first

    existing = repair.plan(*key, selection(first["raw_id"]))
    change("INSERT INTO sales VALUES (7, '2026-11-06', 17, 'private-sku')")
    stale = repair.execute(*key, confirm(existing), gate=product_release.gate)
    assert stale["status"] == "held" and any(c["status"] == "stale" for c in stale["checks"])
    assert stale["alerts_suppressed"] and stale["delivery_suppressed"]
    assert dp.current(*key) == first

    fresh = dp.capture(*key, SPEC)
    review = repair.plan(*key, selection(fresh["raw_id"], days))
    added = repair.execute(*key, confirm(review), gate=product_release.gate)
    assert added["status"] == "published" and added["revision"] == 2
    assert dp.current(*key)["partitions"][-1]["revenue"] == "17.00"
    with pytest.raises(HTTPException) as replay:
        repair.execute(*key, confirm(review), gate=product_release.gate)
    assert replay.value.status_code == 409
    assert [r["status"] for r in dp.history(*key)] == ["published", "held", "held", "published"]


def test_repair_cannot_republish_a_day_absent_from_the_capture(mart):
    key, change = mart
    first = publish(key)
    change("DELETE FROM sales WHERE sold='2026-11-02'; UPDATE sales SET amount=15 WHERE id=5")
    app = FastAPI()
    app.include_router(create_router(gate=product_release.gate))
    url = f"/pipelines/{key[0]}/data-products/{key[2]}"
    with TestClient(app) as client:
        raw = client.post(url + "/capture", json=SPEC.model_dump()).json()
        assert raw["fact_count"] == 4
        request = selection(raw["raw_id"], DAYS[-1:]).model_dump()
        plan = client.post(url + "/repair/plan", json=request).json()
        held = client.post(url + "/repair/execute", json=confirm(plan).model_dump()).json()
        assert held["status"] == "held" and held["revision"] == 1
        assert held["missing_retained_days"] == plan["missing_retained_days"] == [DAYS[1]]
        assert dict(name="missing_retained_day", status="stale", violations=1) in held["checks"]
        assert held["alerts_suppressed"] and held["delivery_suppressed"]
        assert client.get(url + "/history").json()[0]["missing_retained_days"] == [DAYS[1]]
        assert client.get(url).json() == first

        # Selecting that day cannot authorize its removal either.
        request["days"] = [DAYS[1]]
        plan = client.post(url + "/repair/plan", json=request).json()
        missing = client.post(url + "/repair/execute", json=confirm(plan).model_dump()).json()
        assert missing["status"] == "held" and client.get(url).json() == first
        assert dict(name="missing_day", status="fail", violations=1) in missing["checks"]

        full = client.post(url + "/rebuild", json=dict(raw_id=raw["raw_id"], expected_revision=1)).json()
        assert full["status"] == "published" and full["revision"] == 2
        assert [(p["day"], p["revenue"]) for p in client.get(url).json()["partitions"]] == [
            (DAYS[0], "1.00"), (DAYS[2], "3.00"), (DAYS[3], "4.00"), (DAYS[4], "15.00")]
        assert client.get(url, params={"release_id": first["release_id"]}).json() == first


def test_direct_repair_checks_all_retained_days_and_empty_facts_stay_held(mart):
    key, change = mart
    first = publish(key)
    change("DELETE FROM sales WHERE id IN (1, 5)")
    raw = dp.capture(*key, SPEC)
    held = dp.rebuild(*key, raw["raw_id"], days=HISTORY, expected_revision=1, gate=product_release.gate)
    assert held["status"] == "held" and held["missing_retained_days"] == [DAYS[0], DAYS[4]]
    assert dict(name="missing_retained_day", status="stale", violations=2) in held["checks"]
    assert dp.current(*key) == first

    change("DELETE FROM sales")
    empty = dp.capture(*key, SPEC)
    for days in (None, HISTORY):
        held = dp.rebuild(*key, empty["raw_id"], days=days, expected_revision=1, gate=product_release.gate)
        assert held["status"] == "held" and held["revision"] == 1
        assert dict(name="empty_facts", status="fail", violations=1) in held["checks"]
        assert dp.current(*key) == first


def test_incomplete_read_cannot_remove_a_day_or_advance_the_head(mart, monkeypatch):
    key, change = mart
    first = publish(key)
    change("DELETE FROM sales WHERE sold='2026-11-02'")
    raw = dp.capture(*key, SPEC)
    saved = dp.snapshots(*key)
    # Force the combined fact and dimension read past its bound.
    monkeypatch.setattr(dp, "MAX_ROWS", raw["fact_count"])
    with pytest.raises(HTTPException) as overflow:
        dp.capture(*key, SPEC)
    assert overflow.value.status_code == 422 and dp.snapshots(*key) == saved
    held = dp.rebuild(*key, raw["raw_id"], expected_revision=1, gate=product_release.gate)
    assert held["status"] == "held" and any(c["status"] == "unavailable" for c in held["checks"])
    assert dp.current(*key) == first


@pytest.mark.parametrize("changes", [
    {"days": []}, {"days": None}, {"days": [DAYS[0]] * 2}, {"days": ["2026-02-29"]},
    {"days": ["20261103"]}, {"days": ["2026-11-01T00:00:00"]}, {"days": [1]},
    {"expected_revision": True}, {"expected_revision": -1}, {"raw_id": "invalid"},
    {"owner": "forged"}, {"scope": "forged"}, {"checks": []}, {"gate": "pass"},
    {"delivery_suppressed": False}, {"alerts_suppressed": False},
])
def test_strict_requests(changes):
    body = dict(raw_id="a" * 32, expected_revision=1, days=HISTORY) | changes
    with pytest.raises(ValidationError):
        repair.PlanRequest(**body)
    with pytest.raises(ValidationError):
        repair.RepairExecution(**body, plan_id="b" * 64)
