"""Phase 2. Check the bound plan, the executed result and the display contract together."""
import duckdb
import pytest

from pramanyx.dashboards.focus_paths import Paths, filters_for
from pramanyx.semantic.metric_engine import NotCompiled, compile_metric
from pramanyx.semantic.query_planner import Planner
from tests.unit import test_metric_views_m3 as shop
from tests.unit.test_metric_semantic_correctness import FIXTURE, METRICS, compile_ask, metric, role_graph

graph = shop.graph


@pytest.fixture
def orders():
    with duckdb.connect() as db:
        db.execute(FIXTURE)
        yield db


def ticket(graph, **kwargs):
    return compile_metric(METRICS["ticket"], graph, resolve=METRICS.get, **kwargs)


def test_receipt_and_shared_graph(graph, monkeypatch, orders):
    monkeypatch.setattr("pramanyx.db.connection.result_cache_tenancy", lambda: "fixture")
    before = graph.model_dump()
    c = compile_ask(graph, "ticket", by=["order_to_customer.country"])
    logical = c.semantic_plan.explain()["logical_plan"]
    assert logical["strategy"] == "fused"
    assert logical["optimization"] == "aggregate_before_join"
    assert {i["contribution"]["key"] for i in logical["inputs"]} == {"order_id"}
    assert c.sql.count("FROM orders") == c.sql.count("JOIN customers") == 1
    assert dict(orders.execute(c.sql).fetchall()) == {"US": 40, "DE": 50}
    assert graph.model_dump() == before


def test_discovery_and_dashboard_use_identical_roles(graph):
    g, bill = role_graph(graph, "both")
    planner = Planner(g, METRICS.get)
    paths = Paths.for_metric(planner, METRICS["ticket"])
    start = planner.anchor(METRICS["ticket"]).id
    focus = {"table": "customers", "column": "country", "value": "DE"}
    assert filters_for(paths, start, [focus])[1][0]["requires_role"]
    for via in (bill, "order_to_customer"):
        path = via + ".country"
        assert paths.column_of(start, path)["via"] == via
        filters, missed = filters_for(paths, start, [{**focus, "via": via}])
        assert not missed and filters[0]["path"] == path
        assert ticket(g, filters=filters).links[0]["link"] == via


def test_different_populations_are_aligned(graph, orders):
    metrics = dict(METRICS, purchases=metric("purchases", "COUNT(*)", filters=["status = 'paid'"]))
    c = compile_metric(metrics["ticket"], graph, resolve=metrics.get, by=["status"])
    assert c.logical["strategy"] == "align"
    assert dict(orders.execute(c.sql).fetchall()) == {None: None, "∅": None, "paid": 50}


def test_conditional_reduction(graph, orders):
    g = graph.model_copy(deep=True)
    by = ["order_to_customer.country"]
    filtered = ticket(g, by=by, filters=[{"path": "status", "op": "=", "value": "paid"}])
    assert not filtered.physical
    assert orders.execute(filtered.sql).fetchall() == [("DE", 50)]
    avg = compile_metric(metric("average", "AVG(total_amount)"), g, by=by)
    assert not avg.physical
    g.entities["Order"].properties["total_amount"].data_type = "DOUBLE"
    assert not ticket(g, by=by).physical
    g.entities["Order"].properties["customer_id"].distinct_fraction = 0.96
    assert not compile_metric(METRICS["buyers"], g, by=by).physical


def test_count_partial_preserves_nulls_and_type(graph, orders):
    orders.execute("UPDATE orders SET total_amount = NULL WHERE customer_id = 2")
    c = compile_metric(metric("known", "COUNT(total_amount)"), graph, by=["order_to_customer.country"])
    result = orders.execute(c.sql)
    assert str(result.description[-1][1]) == "BIGINT"
    assert dict(result.fetchall()) == {"DE": 0, "US": 3}


def offset(graph, start="2024-02-01", end="2024-04-01", by=None, **options):
    return compile_metric(METRICS["revenue"], graph, grain="month", start=start, end=end, by=by,
                          window={"kind": "offset", "n": 1, **options})


def test_calendar_lookback_and_observed_are_distinct(graph, orders):
    feb = offset(graph, end="2024-03-01", missing="null")
    assert feb.logical["calendar"]["history_start"].startswith("2024-01-01")
    assert [(d.month, v) for d, v in orders.execute(feb.sql).fetchall()] == [(2, 30)]
    for opts, expected in [({}, [None]), ({"missing": "null"}, [30, None]),
                           ({"missing": "zero"}, [30, 0]), ({"basis": "observed"}, [30])]:
        assert [v for _, v in orders.execute(offset(graph, **opts).sql).fetchall()] == expected


def test_calendar_does_not_turn_present_null_into_zero(graph, orders):
    orders.execute("UPDATE orders SET total_amount = NULL WHERE status IS NULL")
    c = offset(graph, by=["status"], missing="zero")
    out = {(k, d.month): v for k, d, v in orders.execute(c.sql).fetchall()}
    assert out[None, 2] is None and out[None, 3] == 0 and out["∅", 2] == 20


def test_explicit_zone_uses_local_bounds_across_dst(graph, orders):
    g = graph.model_copy(deep=True)
    g.entities["Order"].properties["order_date"].data_type = "TIMESTAMPTZ"
    orders.execute("ALTER TABLE orders ALTER COLUMN order_date TYPE TIMESTAMPTZ")
    orders.execute("""UPDATE orders SET order_date = CASE order_id
        WHEN 1 THEN TIMESTAMPTZ '2024-03-10 04:59:00+00'
        WHEN 2 THEN TIMESTAMPTZ '2024-03-11 03:59:00+00'
        ELSE TIMESTAMPTZ '2024-03-11 04:00:00+00' END""")
    c = compile_metric(METRICS["revenue"], g, grain="day", start="2024-03-10", end="2024-03-11",
                       window={"kind": "last", "timezone": "America/New_York"})
    assert [v for _, v in orders.execute(c.sql).fetchall()] == [20]
    with pytest.raises(NotCompiled, match="valid IANA"):
        offset(g, timezone="No/Such_Zone")
    with pytest.raises(NotCompiled, match="timestamp with time zone"):
        offset(graph, timezone="UTC")


def test_bounds_and_fill_rules(graph):
    with pytest.raises(NotCompiled, match="calendar"):
        offset(graph, basis="observed", missing="zero")
    with pytest.raises(NotCompiled, match="both"):
        offset(graph, end=None, missing="null")
    with pytest.raises(NotCompiled, match="10000"):
        offset(graph, start="1000-01-01", missing="zero")


def test_final_ties_break_by_key(graph, orders):
    orders.execute("UPDATE orders SET total_amount = 10")
    for c in (ticket(graph, by=["status"], limit=1),
              compile_metric(metric("avg_amt", "AVG(total_amount)"), graph, by=["status"], limit=1)):
        assert orders.execute(c.sql).fetchall() == [("paid", 10)]


def test_order_and_line_grain(graph, orders):
    orders.execute("CREATE OR REPLACE TABLE orders AS SELECT * FROM (VALUES (1,100),(2,40)) o(order_id,total_amount)")
    orders.execute("CREATE TABLE order_items AS SELECT * FROM (VALUES "
                   "(1,10,2,20),(1,10,2,20),(1,10,2,20),(1,10,2,20),(1,10,2,20),(2,40,1,40)) "
                   "AS i(order_id, unit_price, quantity, line_total)")

    graph = graph.model_copy(deep=True)
    for name in ("unit_price", "line_total"):
        graph.entities["OrderItem"].properties[name].quantity_column = "quantity"

    def lines(expr):
        m = shop._m("lines", source="order_items", measure=f"SUM({expr})")
        return compile_metric(m, graph).sql

    assert orders.execute(ticket(graph).sql).fetchone() == (70,)
    for expr in ("unit_price * quantity", "line_total"):
        assert orders.execute(lines(expr)).fetchone() == (140,)
    for expr in ("unit_price", "unit_price * quantity * quantity", "line_total * quantity"):
        with pytest.raises(NotCompiled, match="quantity"):
            lines(expr)


def test_distinct_not_additive_and_fiscal_edges(graph, orders, monkeypatch):
    with pytest.raises(NotCompiled, match="window its inputs"):
        compile_metric(METRICS["buyers"], graph, grain="month", window={"kind": "cumulative"})
    monkeypatch.setattr("pramanyx.kernel.clock.fiscal_start", lambda: 2)
    c = compile_metric(METRICS["revenue"], graph, grain="quarter", window={"kind": "last"})
    assert [(d.month, v) for d, v in orders.execute(c.sql).fetchall()] == [(11, 20), (2, 90)]
    assert c.logical["calendar"]["fiscal_start"] == 2


def test_unknown_denominator_does_not_inherit_numerator_currency(graph):
    metrics = dict(METRICS, revenue=metric("revenue", "SUM(total_amount)", unit="USD"),
                   purchases=metric("purchases", "SUM(order_id)"))
    plan = Planner(graph, metrics.get).bind(metrics["ticket"], {})
    assert plan.unit is None
    metrics["purchases"] = METRICS["purchases"]
    assert Planner(graph, metrics.get).bind(metrics["ticket"], {}).unit == "USD"


def test_profile_hint_does_not_override_approved_total(graph):
    assert graph.entities["Order"].properties["total_amount"].measure_grain == "per_unit"
    assert "SUM(t0.total_amount)" in ticket(graph).sql


def test_nested_dependencies_are_read_once(graph):
    reads = []

    def lookup(name):
        reads.append(name)
        return METRICS.get(name)

    m = metric("combined", "MEASURE(ticket) + MEASURE(revenue)")
    c = compile_metric(m, graph, resolve=lookup, grain="month",
                       window={"kind": "offset", "n": 1}, start="2024-03-01")
    assert c.logical["strategy"] == "align"
    assert sorted(reads) == ["purchases", "revenue", "ticket"]
