"""Check the replay contract apart from the four live product doors."""
import json
from fractions import Fraction
from itertools import product
from uuid import uuid4

import duckdb
import pytest

from pramanyx.db import metric_snapshot as snapshot
from pramanyx.kernel.ledger import Ledger
from pramanyx.semantic.counterfactual import allocate, exact, replay


@pytest.mark.parametrize("sql", [
    "SELECT SUM(x) FROM t JOIN b USING(id)",
    "SELECT SUM(x) FROM t GROUP BY city",
    "SELECT SUM(x) FROM t HAVING COUNT(*) > 5",
    "SELECT SUM(x) FROM t WHERE random() > 0.5",
    "SELECT SUM(x) FROM t WHERE x IN (SELECT x FROM b)",
    "SELECT SUM(x) FROM t WHERE date = current_date",
    "SELECT SUM(x) FROM t LIMIT 2",
    "SELECT SUM(x) FROM t UNION ALL SELECT SUM(x) FROM b",
    "SELECT SUM(x) FROM t; SELECT 1",
    "SELECT SUM(x) FROM generate_series(4)",
    "SELECT SUM(x) FILTER (WHERE paid) FROM t",
    "SELECT SUM(x) OVER () FROM t",
])
def test_unsupported(sql):
    with pytest.raises(ValueError):
        snapshot.parts(sql)


def test_exact_interactions():
    states = list(product(range(2), repeat=3))
    # A pure three-way interaction is shared equally, including repeating thirds.
    values = {s: Fraction(all(s)) for s in states}
    assert set(allocate(values)["effects"].values()) == {"1/3"}
    assert exact(Fraction("9999999999999999999999999999999999.0001")) == "9999999999999999999999999999999999.0001"
    assert exact(Fraction("-0.0125")) == "-0.0125"
    # Offsetting changes still have a breakdown when total change is zero.
    values = {s: Fraction(s[0] * s[1] * 6 - s[2] * 6) for s in states}
    assert allocate(values)["effects"] == {"definition": "3", "filters": "3", "data": "-6"}
    assert allocate(values)["total"] == "0"


@pytest.fixture
def stored():
    owner = uuid4().hex

    def write(amount="2.25", sql="SELECT SUM(amount) FROM sales WHERE region = 'east'", kind="DECIMAL(12,2)"):
        plan = {"sql": sql, "cut": {}, "id": uuid4().hex}
        source = {"fields": [["amount", kind], ["region", "VARCHAR"]], "connection": "c",
                  "projection": "SELECT amount, region FROM sales",
                  "rows": [json.dumps([amount, "east"]), json.dumps(["1.00", "west"])]}
        version = snapshot.save(owner, plan, {"plan": plan["id"], "source": source})
        return {"value": amount, "source_version": version}, plan

    return owner, write


def test_decimal_and_string_filters(stored):
    owner, write = stored
    a, old = write()
    b, new = write("2.26", "SELECT SUM(amount) FROM sales")
    b["value"] = "3.26"
    result, note = replay(owner, a, b, [old, new])
    assert result, note
    assert result["effects"] == {"definition": "0", "data": "0.01", "filters": "1"}
    assert result["total"] == "1.01"
    assert "west" not in json.dumps(result)
    b["value"] = "3.27"
    result, note = replay(owner, a, b, [old, new])
    assert result is None and "reproduce" in note


def test_no_fabricated_zeros_or_coercion(stored):
    owner, write = stored
    a, old = write()
    b, new = write(sql="SELECT SUM(amount) FROM sales WHERE amount > 300")
    result, note = replay(owner, a, b, [old, new])
    assert result is None and "NULL" in note
    b, new = write(kind="DOUBLE")
    result, note = replay(owner, a, b, [old, new])
    assert result is None and "types" in note


def test_snapshot_privacy_integrity_retention(stored, monkeypatch):
    owner, write = stored
    monkeypatch.setattr(snapshot, "VERSION_LIMIT", 2)
    a, _ = write()
    version = a["source_version"]
    assert write()[0]["source_version"] == version
    b, _ = write("2.26")
    store = "metric_versions_" + owner
    ledger = Ledger.default()
    sealed = ledger.kv_get(store, version)
    assert sealed.startswith("enc:v1:") and '"region"' not in sealed
    assert snapshot.load(owner, version)
    assert not snapshot.load("other", version)
    with monkeypatch.context() as patch:
        patch.setattr(snapshot, "permitted", lambda *_: False)
        assert not snapshot.load(owner, version)
    with monkeypatch.context() as patch:
        patch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
        assert not snapshot.load(owner, version)
    ledger.kv_put(store, b["source_version"], sealed)
    assert not snapshot.load(owner, b["source_version"])
    write("2.27")
    assert not snapshot.load(owner, version)


def test_purging_a_connection_removes_only_its_evidence():
    ledger = Ledger.default()
    owner = uuid4().hex
    saved = []
    for _ in range(2):
        conn = uuid4().hex
        receipt = ledger.artifact_write("chat_answer", uuid4().hex, {}, conn_id=conn)
        ledger.kv_put("answer_values_" + owner, receipt, {"count": 1})
        version = snapshot.save(owner, {"id": "test"}, {"plan": "test", "source": {
            "connection": conn, "projection": "SELECT amount FROM sales", "rows": []}})
        saved.append((conn, receipt, version))
    ledger.purge_connection(saved[0][0])
    for i, (_, receipt, version) in enumerate(saved):
        assert bool(ledger.kv_get("answer_values_" + owner, receipt)) == bool(i)
        assert bool(snapshot.load(owner, version)) == bool(i)


def test_pin_never_changes_the_answer_or_public_shape(tmp_path, monkeypatch):
    from pramanyx.db.connection import DuckDBConnection
    from pramanyx.semantic.execution_plan import bind
    from pramanyx.semantic.metrics import MetricDefinition
    path = tmp_path / "sales.duckdb"
    with duckdb.connect(str(path)) as writer:
        writer.execute("CREATE TABLE sales AS SELECT i, i%2=0 AS paid, 'private' AS note FROM range(5) r(i)")
    db = DuckDBConnection(path)
    sql = "SELECT SUM(s.i) AS amount FROM sales AS s WHERE s.paid"
    plan = bind(MetricDefinition(name="sales", label="Sales", sql=sql, status="approved"), "c", "main")
    try:
        for limit in (5, 4):
            monkeypatch.setattr(snapshot, "ROW_LIMIT", limit)
            with snapshot.pin(plan) as pinned:
                result = db.execute("metrics.statement", sql)
            assert result.rows == [["6"]] and result.columns == ["amount"]
            assert ("source" in pinned) == (limit == 5)
            assert "private" not in json.dumps(pinned)
        with snapshot.pin(plan) as pinned:
            db.execute("metrics.statement", "SELECT COUNT(*) FROM sales")
        assert "source" not in pinned
    finally:
        db.close()
