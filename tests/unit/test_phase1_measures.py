"""Evidence follows the actual output column, including the exclusions applied to it."""

import pytest

from pramanyx.semantic.enforcement import check_metric_enforcement
from tests.fixtures.measure_scope import FILTER, metrics


def verdicts(sql):
    defs = list(metrics("retail"))[:2]
    return {
        v["metric"]: v["status"]
        for v in check_metric_enforcement(
            "Compare Gross Revenue and Net Revenue", sql, defs
        )
    }


@pytest.mark.parametrize(
    "net",
    [
        f"SUM(amount) FILTER (WHERE {FILTER})",
        f"SUM(CASE WHEN {FILTER} THEN amount ELSE 0 END)",
        f"SUM(IF({FILTER}, amount, 0))",
    ],
)
def test_two_same_formula_projections_are_matched_separately(net):
    sql = f"SELECT SUM(amount) AS gross_revenue, {net} AS net_revenue FROM orders"
    assert verdicts(sql) == {"gross_revenue": "used", "net_revenue": "used"}


@pytest.mark.parametrize(
    "net",
    [
        "SUM(amount)",
        "SUM(amount) FILTER (WHERE status <> 'cancelled')",
        "SUM(CASE WHEN status <> 'Cancelled' OR region='East' THEN amount END)",
        "SUM(IF(status <> 'Cancelled', 0, amount))",
        "SUM(amount) FILTER (WHERE status = 'Cancelled')",
    ],
)
def test_the_correct_exclusion_in_a_sibling_column_is_insufficient(net):
    sql = f"SELECT SUM(amount) FILTER (WHERE {FILTER}) AS other_value, {net} AS net_revenue FROM orders"
    assert verdicts(sql)["net_revenue"] == "drift"


def test_an_unrelated_sum_cannot_validate_a_different_measure():
    sql = f"SELECT SUM(amount) AS helper, COUNT(*) AS net_revenue FROM orders WHERE {FILTER}"
    assert verdicts(sql)["net_revenue"] == "drift"


def test_a_proposed_metric_cannot_pass_an_approved_definition_check():
    pending = list(metrics("retail"))[-1]
    assert not any(
        v["status"] == "used"
        for v in check_metric_enforcement("Pending Definition", pending.sql, [pending])
    )


def test_approved_reads_and_independent_rollup(tmp_path, monkeypatch):
    import uuid

    from pramanyx.db import registry
    from pramanyx.org import context
    from pramanyx.routers.metrics import _MetricQuery, query_metric
    from tests.fixtures.measure_scope import seed

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PRAMANYX_METRICS_PATH", str(tmp_path / "measures.json"))
    monkeypatch.setattr(registry, "REGISTRY_DB", tmp_path / "registry.db")
    with context.using_org("metrics" + uuid.uuid4().hex[:8]):
        conn = seed()

        def result(name, by):
            req = _MetricQuery(
                metric=name, connection_id=conn, schema_name="main", by=by
            )
            return query_metric(req)

        for name, total in [
            ("gross_revenue", 230),
            ("net_revenue", 160),
            ("net_order_value", 40),
        ]:
            read = result(name, [])
            assert float(read["rows"][0][-1]) == total
            plan = read["semantic_plan"]
            assert plan["metric"] == name and plan["version"] == 2
            assert plan["effective_from"] == "2026-12-01T00:00:00Z"
            assert plan["filters"] == ([] if name == "gross_revenue" else [FILTER])
            assert plan["measure"] and plan["aggregation_grain"] == "Whole selection"
        grouped = result("net_order_value", ["region"])
        values = {k: float(v) for k, v in grouped["rows"]}
        assert values == pytest.approx({"West": 90, "East": 70 / 3})
        assert sum(values.values()) / 2 != pytest.approx(40)
        assert grouped["semantic_plan"]["aggregation_grain"] == "region"
