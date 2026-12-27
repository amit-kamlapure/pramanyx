"""Offline tests against the product router, governed DuckDB and persistent pipeline store."""
import json

import duckdb
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from pramanyx.db import registry
from pramanyx.db.pool import evict_conn
from pramanyx.org.context import reset_actor, set_actor
from pramanyx.pipeline import data_product as dp, incremental, runner
from pramanyx.routers.data_products import create_router

SPEC = dict(fact_table="main.orders", fact_key="id", day_column="placed", amount_column="paid",
            foreign_key="buyer", dimension_table="main.buyers", dimension_key="id", metric="Daily revenue")
PRODUCT = "daily-sales"
DAYS = ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"]


@pytest.fixture
def product(tmp_path, monkeypatch):
    monkeypatch.setenv("PRAMANYX_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("PRAMANYX_LOCAL_USER", "private-operator")
    monkeypatch.setenv("PRAMANYX_SECRET_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "0")
    monkeypatch.setattr(registry, "REGISTRY_DB", tmp_path / "registry.db")
    path = str(tmp_path / "source.duckdb")
    with duckdb.connect(path) as db:
        db.execute("CREATE TABLE buyers (id VARCHAR)")
        db.execute("INSERT INTO buyers VALUES ('private-buyer'), ('NULL')")
        db.execute("CREATE TABLE orders (id INTEGER, placed DATE, paid DECIMAL(32,4), buyer VARCHAR)")
        db.execute("""INSERT INTO orders VALUES
            (1, '2026-12-01', 10.1010, 'private-buyer'),
            (2, '2026-12-01', -0.0101, 'NULL'),
            (3, '2026-12-02', 9007199254740993.0001, 'NULL'),
            (4, '2026-12-03', 12, 'private-buyer'),
            (5, '2026-12-04', 19, 'NULL')""")
    actor = set_actor("private-operator")
    conn = registry.add_connection("Private revenue", "duckdb", path)

    def change(sql):
        evict_conn(conn)
        with duckdb.connect(path) as db:
            db.execute(sql)

    try:
        yield (conn, incremental.pipeline_scope(conn, None), PRODUCT), change
    finally:
        evict_conn(conn)
        reset_actor(actor)


def _client(gate=None):
    app = FastAPI()
    app.include_router(create_router(gate=gate))
    return TestClient(app)


def test_physical_rebuild_hold_and_rollback(product, monkeypatch):
    key, change = product
    url = f"/pipelines/{key[0]}/data-products/{PRODUCT}"
    with _client() as client:
        def post(action, **body):
            response = client.post(f"{url}/{action}", json=body)
            assert response.status_code == 200, response.text
            assert "private-buyer" not in response.text
            return response.json()

        assert client.get(url).json() is None
        raw = post("capture", **SPEC)
        change("UPDATE orders SET paid=77 WHERE id=1")
        changed = post("capture", **SPEC)
        change("INSERT INTO buyers VALUES ('private-buyer')")
        bad = post("capture", **SPEC)
        assert client.get(url + "/snapshots").json() == [bad, changed, raw]
        change("DROP TABLE orders; DROP TABLE buyers")
        monkeypatch.setattr(incremental, "open_source", lambda *_: pytest.fail("reopened live source"))
        first = post("rebuild", raw_id=raw["raw_id"], expected_revision=0)
        assert first["status"] == "published"
        assert first["revision"] == 1 and first["owner"] == "private-operator"
        assert first["grain"] == "day" and first["metric"] == "Daily revenue"
        assert first["through_day"] == DAYS[-1] and first["captured_at"] == raw["captured_at"]
        before = client.get(url).json()
        assert [(p["day"], p["revenue"], p["row_count"]) for p in before["partitions"]] == [
            (DAYS[0], "10.0909", 2), (DAYS[1], "9007199254740993.0001", 1),
            (DAYS[2], "12.0000", 1), (DAYS[3], "19.0000", 1)]
        hold = post("rebuild", raw_id=bad["raw_id"], expected_revision=1)
        assert hold["status"] == "held" and hold["revision"] == 1
        assert [c for c in hold["checks"] if c["status"] == "fail"] == [
            dict(name="duplicate_dimension_key", status="fail", violations=1)]
        assert client.get(url).json() == before
        assert client.post(url + "/rollback", json=dict(release_id=hold["release_id"],
                                                        expected_revision=1)).status_code == 404
        with runner.store() as db:
            rows = db.execute("SELECT DISTINCT release_id FROM product_days").fetchall()
            assert rows == [(first["release_id"],)]
            sealed = db.execute("SELECT sealed FROM product_raw").fetchall()
            assert all(dp.is_encrypted(row[0]) and "private-buyer" not in row[0] for row in sealed)
        second = post("rebuild", raw_id=changed["raw_id"], expected_revision=1)
        assert client.get(url).json()["partitions"][0]["revenue"] == "76.9899"
        restored = post("rollback", release_id=first["release_id"], expected_revision=2)
        assert restored["rollback_of"] == first["release_id"]
        assert restored["revision"] == 3 and restored["captured_at"] == first["captured_at"]
    with _client() as reopened:
        assert reopened.get(url).json()["partitions"] == before["partitions"]
        assert reopened.get(url + "/history").json() == [restored, second, hold, first]


def _capture(key, **overrides):
    return dp.capture(*key, dp.Definition(**{**SPEC, **overrides}))["raw_id"]


def test_three_day_repair_conflict_preserves_latest_day(product):
    key, change = product
    first = dp.rebuild(*key, _capture(key), expected_revision=0)
    initial = dp.current(*key)["partitions"]
    change("UPDATE orders SET paid=4.20 WHERE id<5")
    repair = _capture(key)
    change("UPDATE orders SET paid=80 WHERE id=5")
    today = _capture(key)

    def race(_):
        dp.rebuild(*key, today, days=DAYS[3:], expected_revision=1)
        return [dict(name="quality", status="pass")]

    with pytest.raises(HTTPException) as conflict:
        dp.rebuild(*key, repair, days=DAYS[:3], expected_revision=1, gate=race)
    assert conflict.value.status_code == 409
    interim = dp.current(*key)["partitions"]
    assert interim[:3] == initial[:3] and interim[3]["revenue"] == "80.0000"
    fixed = dp.rebuild(*key, repair, days=DAYS[:3], expected_revision=2)
    assert fixed["revision"] == 3 and fixed["days"] == DAYS[:3]
    parts = dp.current(*key)["partitions"]
    assert parts[3] == interim[3] and parts[3]["raw_id"] == today
    assert all(p["raw_id"] == repair and p["version"] != old["version"]
               for p, old in zip(parts[:3], initial[:3]))
    assert [p["revenue"] for p in parts] == ["8.4000", "4.2000", "4.2000", "80.0000"]
    held = dp.rebuild(*key, repair, days=["2026-12-05"], expected_revision=3)
    assert held["status"] == "held" and dp.current(*key)["partitions"] == parts
    with pytest.raises(HTTPException) as mismatch:
        dp.rebuild(*key, _capture(key, metric="Different"), days=DAYS[:1], expected_revision=3)
    assert mismatch.value.status_code == 409
    dp.rollback(*key, first["release_id"], expected_revision=3)
    dp.rollback(*key, fixed["release_id"], expected_revision=4)
    assert dp.current(*key)["partitions"] == parts


def test_gate_binds_immutable_projection_and_detects_source_drift(product):
    key, change = product
    raw = _capture(key)
    seen = []

    def quality(candidate):
        seen.append(candidate)
        assert dp.verify_candidate(candidate)
        assert not dp.verify_candidate(dict(candidate, definition={**SPEC, "metric": "Other"}))
        with incremental.open_source(key[0]) as db:
            fresh = dp.verify_candidate(candidate, db)
        return [dict(name="binding", status="pass" if fresh else "stale", check_id=candidate["release_id"],
                     checked_at="2026-12-04T19:00:00Z")]

    change("CREATE OR REPLACE TABLE orders AS SELECT * FROM orders ORDER BY id DESC")
    first = dp.rebuild(*key, raw, expected_revision=0, gate=quality)
    assert first["status"] == "published" and first["checks"][-1]["check_id"] == first["release_id"]
    change("UPDATE orders SET paid = paid + 1 WHERE id=1")
    held = dp.rebuild(*key, raw, expected_revision=1, gate=quality)
    assert held["status"] == "held" and held["checks"][-1]["status"] == "stale"
    assert "private-buyer" not in json.dumps(seen)
    assert dp.current(*key)["release_id"] == first["release_id"]
    second = dp.rebuild(*key, _capture(key), expected_revision=1, gate=quality)
    assert second["status"] == "published"
    held = dp.rollback(*key, first["release_id"], expected_revision=2, gate=quality)
    assert held["status"] == "held" and held["checks"][-1]["status"] == "stale"
    assert dp.current(*key)["release_id"] == second["release_id"]
    assert dp.rollback(*key, first["release_id"], expected_revision=2)["status"] == "held"


def test_router_gate_failures_stay_with_attempt(product):
    key, _ = product
    raw = _capture(key)
    url = f"/pipelines/{key[0]}/data-products/{PRODUCT}/rebuild"
    responses = iter([
        [dict(name="access", status="fail", violations=1)],
        [dict(name="access", status="unavailable")],
        [], [dict(name="access", status="pass", violations=1)],
        [dict(name="access", status="unknown")], [dict(name="access", status="pass", data="private-buyer")],
    ])

    def gate(candidate):
        candidate["checks"].clear()
        try:
            return next(responses)
        except StopIteration:
            raise RuntimeError("private-buyer") from None

    with _client(gate) as client:
        body = dict(raw_id=raw, expected_revision=0)
        assert client.post(url, json=dict(body, checks=[])).status_code == 422
        for status in ["fail"] + ["unavailable"] * 6:
            receipt = client.post(url, json=body).json()
            assert receipt["status"] == "held" and receipt["revision"] == 0
            assert len(receipt["checks"]) > 1 and receipt["checks"][-1]["status"] == status
    attempts = dp.history(*key)
    assert len({a["release_id"] for a in attempts}) == 7
    assert "private-buyer" not in json.dumps(attempts)
    assert dp.current(*key) is None
    assert dp.rebuild(*key, raw, expected_revision=0)["status"] == "held"


def test_invalid_keys_and_amounts_are_counted_without_values(product):
    key, change = product
    change("""INSERT INTO buyers VALUES (NULL), ('unused'), ('unused');
        INSERT INTO orders VALUES (1, NULL, NULL, NULL), (NULL, '2026-12-01', 0, 'unknown')""")
    raw = _capture(key)
    receipt = dp.rebuild(*key, raw, expected_revision=0, gate=lambda _: [dict(name="ok", status="pass")])
    assert receipt["status"] == "held"
    assert {c["name"]: c["violations"] for c in receipt["checks"] if c["status"] == "fail"} == dict(
        null_dimension_key=1, duplicate_dimension_key=1, null_fact_key=1, duplicate_fact_key=1,
        null_foreign_key=1, missing_dimension=1, invalid_day=1, invalid_amount=1)
    assert dp.current(*key) is None


def test_replay_permissions_scope_and_snapshot_integrity(product, monkeypatch):
    key, _ = product
    raw = _capture(key)
    dp.rebuild(*key, raw, expected_revision=0)
    with pytest.raises(HTTPException) as unavailable:
        dp.rebuild(*key[:2], "other", raw, expected_revision=0)
    assert unavailable.value.status_code == 404
    with pytest.raises(HTTPException) as denied:
        dp.current(key[0], "another-scope", PRODUCT)
    assert denied.value.status_code == 403
    with monkeypatch.context() as patch:
        patch.setattr(dp, "result_replay_allowed", lambda conn, sql, tenancy: "buyers" not in sql)
        for action in (dp.history, dp.snapshots, dp.current):
            with pytest.raises(HTTPException) as denied:
                action(*key)
            assert denied.value.status_code == 403
        with pytest.raises(HTTPException):
            _capture(key)
        with pytest.raises(HTTPException):
            dp.rebuild(*key, raw, expected_revision=1)
    with runner.store() as db:
        db.execute("UPDATE product_raw SET sealed='{}'")
    with pytest.raises(HTTPException) as broken:
        dp.rebuild(*key, raw, expected_revision=1)
    assert broken.value.status_code == 503
    assert dp.current(*key)["revision"] == 1
    with runner.store() as db:
        db.execute("UPDATE product_days SET revenue='0'")
    with pytest.raises(HTTPException) as corrupt:
        dp.current(*key)
    assert corrupt.value.status_code == 503


def test_capture_refuses_overflow_and_invalid_inputs(product, monkeypatch):
    key, change = product
    with _client() as client:
        url = f"/pipelines/{key[0]}/data-products/{PRODUCT}"
        for field in (dict(fact_table="orders; DROP TABLE buyers"), dict(owner="another"),
                      dict(amount_column="id"), dict(foreign_key="absent"), dict(day_column="paid")):
            assert client.post(url + "/capture", json={**SPEC, **field}).status_code == 422
        with monkeypatch.context() as patch:
            patch.setattr(dp, "MAX_ROWS", 6)
            assert client.post(url + "/capture", json=SPEC).status_code == 422
        assert dp.snapshots(*key) == []
        raw = _capture(key)
        for days in ([], ["2026-02-31"], ["20261202"], DAYS * 2, DAYS[:1]):
            assert client.post(url + "/rebuild", json=dict(raw_id=raw, expected_revision=0,
                                                           days=days)).status_code == 422
        change("ALTER TABLE orders ALTER paid TYPE DOUBLE")
        assert client.post(url + "/capture", json=SPEC).status_code == 422
        assert len(dp.snapshots(*key)) == 1


def test_product_list_before_dynamic_pipeline_route_filters_all_sources_and_owners(product, monkeypatch):
    key, change = product
    conn, scope, _ = key
    change("CREATE TABLE other_buyers AS SELECT * FROM buyers")
    app = FastAPI()
    app.include_router(create_router())
    app.include_router(incremental.router)
    url = f"/pipelines/{conn}/data-products"
    with TestClient(app) as client:
        assert client.get(url).json() == []
        _capture(key)
        _capture(key)
        _capture((conn, scope, "another"))
        _capture((conn, scope, "mixed"))
        _capture((conn, scope, "mixed"), dimension_table="main.other_buyers")
        _capture((conn, scope, "restricted"), dimension_table="main.other_buyers")
        assert client.get(url).json() == ["another", PRODUCT, "mixed", "restricted"]
        with monkeypatch.context() as patch:
            patch.setenv("PRAMANYX_LOCAL_USER", "different-operator")
            actor = set_actor("different-operator")
            try:
                assert client.get(url).json() == []
                _capture((conn, incremental.pipeline_scope(conn, None), "different"))
                assert client.get(url).json() == ["different"]
            finally:
                reset_actor(actor)
        with monkeypatch.context() as patch:
            patch.setattr(incremental, "source_visible", lambda conn, source: source["table"] != "main.other_buyers")
            assert dp.products(conn, scope) == ["another", PRODUCT]
            assert client.get(url).json() == ["another", PRODUCT]
            assert client.get(url + "/mixed/snapshots").status_code == 403
        monkeypatch.setattr(dp, "result_replay_allowed", lambda conn, sql, tenancy: "paid" not in sql)
        assert client.get(url).json() == []


def test_verified_mixed_rollback_replays_each_origin_offline(product, monkeypatch):
    key, change = product
    seen = []

    def verify(candidate):
        if candidate["action"] == "rollback":
            seen.append(dp.verify_rollback(candidate))
        return [dict(name="review", status="pass", check_id=candidate["release_id"])]

    first = dp.rebuild(*key, _capture(key), expected_revision=0, gate=verify)
    change("UPDATE orders SET paid=8.00 WHERE id=5")
    second = dp.rebuild(*key, _capture(key), expected_revision=1, days=DAYS[3:], gate=verify)
    mixed = dp.current(*key)["partitions"]
    change("UPDATE orders SET paid=0")
    latest = dp.rebuild(*key, _capture(key), expected_revision=2, gate=verify)
    monkeypatch.setattr(incremental, "open_source", lambda *_: pytest.fail("rollback reopened source"))
    restored = dp.rollback(*key, second["release_id"], expected_revision=3, gate=verify)
    assert restored["status"] == "published" and dp.current(*key)["partitions"] == mixed
    assert seen[0]["origins"] == {first["release_id"]: first, second["release_id"]: second}
    assert [p["origin_release_id"] for p in seen[0]["partitions"]] == (
        [first["release_id"]] * 3 + [second["release_id"]])
    dp.rollback(*key, latest["release_id"], expected_revision=4, gate=verify)
    before = dp.current(*key)
    with runner.store() as db:
        db.execute("UPDATE product_raw SET sealed='broken' WHERE raw_id=?", (first["raw_id"],))
    held = dp.rollback(*key, second["release_id"], expected_revision=5, gate=verify)
    assert held["status"] == "held" and held["checks"][0]["status"] == "unavailable"
    assert dp.current(*key) == before


def test_receipt_write_failure_rolls_back_physical_rows(product):
    import sqlite3

    key, change = product
    first = dp.rebuild(*key, _capture(key), expected_revision=0)
    before = dp.current(*key)
    change("UPDATE orders SET paid=0")
    raw = _capture(key)
    with runner.store() as db:
        db.execute("""CREATE TRIGGER stop_publication BEFORE INSERT ON product_releases
            BEGIN SELECT RAISE(ABORT, 'receipt interrupted'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="receipt interrupted"):
        dp.rebuild(*key, raw, expected_revision=1)
    with runner.store() as db:
        assert db.execute("SELECT COUNT(*) FROM product_days").fetchone() == (4,)
        db.execute("DROP TRIGGER stop_publication")
    assert dp.current(*key) == before and dp.history(*key) == [first]
    assert dp.rebuild(*key, raw, expected_revision=1)["revision"] == 2


def test_discovery_reserves_the_path_connection_without_a_query_parameter(product, monkeypatch):
    from pramanyx.db import admission
    from pramanyx.routers import product_sources

    (conn_id, _, _), _change = product
    app = FastAPI()
    app.include_router(product_sources.router)
    reserved = []
    original = admission._scope

    def observe(connection):
        reserved.append(connection)
        return original(connection)

    monkeypatch.setattr(admission, "_scope", observe)
    with TestClient(app) as client:
        for suffix in ("", "?conn_id=unrelated"):
            response = client.get(f"/pipelines/{conn_id}/product-sources{suffix}")
            assert response.status_code == 200, response.text
            assert {s["table"] for s in response.json()} == {"main.orders", "main.buyers"}
    assert reserved == [conn_id, conn_id]
