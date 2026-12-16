"""The metric engine where answers are made (2026-11-26): the bar found `query_metric` offered to the conversation and
called on none of theLook's nine questions — the answer core writes its SQL in one shot. A question naming a governed
metric now hands that core the metric compiled for it, where the bar is met; whether the answer started from it is
said, so the bar counts it.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

import pytest

from pramanyx.agent import governed_metric as G
from pramanyx.evals import metric_bar as B
from pramanyx.ontology.models import OntologyGraph
from pramanyx.semantic.metrics import MetricDefinition, save_metric
from tests.unit.test_object_bindings import GRAPH

DIMS = [{"path": "status", "via": ""}, {"path": "quantity", "via": ""}, {"path": "order.status", "via": "order"},
        {"path": "order.customer_id", "via": "order"}, {"path": "product.category", "via": "product"}]


@pytest.mark.parametrize("question, want", [
    ("Revenue by status?", ["status"]),
    ("Revenue for each product category", ["product.category"]),
    ("What was revenue last month?", []),
    ("Revenue in Complete status", []),
    ("Revenue by category and status", ["status", "product.category"]),
])
def test_a_breakdown_is_read_only_when_asked_and_by_dimensions_whose_words_are_named(question, want):
    assert G.dimensions_asked(question, DIMS) == want


THELOOK_DIMS = [
    {"path": "status", "via": "", "reach": "OrderItem.status"},
    {"path": "order_item_to_inventory_item.product_category", "via": "order_item_to_inventory_item",
     "reach": "InventoryItem.product_category"},
    {"path": "order_item_to_product.category", "via": "order_item_to_product", "reach": "Product.category"},
    {"path": "of_product.category", "via": "of_product", "reach": "Product.category"},
    {"path": "order_item_to_user.country", "via": "order_item_to_user", "reach": "User.country"},
]


@pytest.mark.parametrize("question, want", [
    # 2026-11-30: grouped by the product's category AND the inventory item's copy of it — 2,000 rows for 26
    ("What was revenue by product category last month?", ["order_item_to_product.category"]),
    ("Revenue by product category and user country", ["order_item_to_product.category", "order_item_to_user.country"]),
    ("Revenue by country", ["order_item_to_user.country"]),
    # "items" said elsewhere does not make it the inventory item's category (the engine-first demo, 2026-11-30)
    ("What is revenue by product category for order items that were not cancelled or returned?",
     ["order_item_to_product.category"]),
])
def test_one_thing_asked_is_grouped_by_once(question, want):
    assert G.dimensions_asked(question, THELOOK_DIMS) == want


def test_a_grain_is_read_from_its_words():
    assert (G.grain_asked("revenue by month"), G.grain_asked("monthly orders"), G.grain_asked("revenue")) == ("month", "month", None)


@pytest.fixture
def conn(tmp_path, monkeypatch):
    path = tmp_path / "metrics.json"
    path.write_text("[]")
    monkeypatch.setenv("PRAMANYX_METRICS_PATH", str(path))
    c = "gm" + uuid.uuid4().hex[:6]
    save_metric(MetricDefinition(name="order_revenue", label="Order revenue", connection=c, source="orders",
                                 measure="SUM(total_amount)", filters=["status <> 'cancelled'"], time_column="orders.order_date",
                                 sql="SELECT 1", status="approved"))
    save_metric(MetricDefinition(name="whole", label="Whole thing", connection=c, sql="SELECT 1 FROM a JOIN b ON 1 = 1"))
    graph = OntologyGraph.model_validate(json.loads(GRAPH.read_text()))
    monkeypatch.setattr("pramanyx.routers.ontology.served_ontology_graph", lambda cid, s=None: graph)
    return c


def test_it_is_always_on_and_compiles_what_the_question_names(conn, monkeypatch):
    monkeypatch.setattr("pramanyx.kernel.clock.person_clock", lambda *a, **k: "UTC")
    assert G.reference("What was order revenue by status?", conn) is not None, "never measured, and on all the same"
    ref = G.reference("What was order revenue by payment method over the last 7 days?", conn)
    assert G.reference("What was the whole thing?", conn) is None, "a draft is not governed"
    assert G.reference("How many customers?", conn) is None, "no governed metric named"
    assert ref is not None and ref.metric == "order_revenue" and ref.by == ["payment_method"]
    assert ref.start and ref.end and ref.end == datetime.now(timezone.utc).date().isoformat(), "the last 7 days end today, exclusive"
    assert "status <> 'cancelled'" in ref.sql and "AS order_revenue" in ref.sql
    assert "GOVERNED METRIC QUERY" in ref.prompt() and "Never re-derive" in ref.prompt()
    assert "A period is counted by orders.order_date" in ref.prompt() and "whatever its name suggests" in ref.prompt()
    assert ref.adopted_by(f"SELECT * FROM ({ref.sql}) t ORDER BY 2 DESC LIMIT 5 /* asked_by=x */")
    assert not ref.adopted_by("SELECT payment_method, SUM(total_amount) FROM orders GROUP BY 1"), "its filter dropped"
    assert ref.adopted_by("SELECT t0.payment_method, ROUND(SUM(total_amount), 2) AS r FROM orders AS t0 "
                          "WHERE status <> 'cancelled' GROUP BY 1"), "rewritten, its measure and filter kept"
    assert not ref.adopted_by("SELECT payment_method, SUM(total_amount - refund) FROM orders WHERE status <> 'cancelled' "
                              "GROUP BY 1"), "its formula changed"
    assert ref.frame(ref.sql)["adopted"] is True


def test_the_measurement_grades_each_answer_on_its_reference(monkeypatch):
    from pramanyx.evals.evaluator import EvalObservation
    monkeypatch.setattr(B, "questions", lambda c: [{"id": "q1", "question": "Revenue by country?", "reference_sql": "x"}])
    v = B.run("gm" + uuid.uuid4().hex[:6], target=lambda case: EvalObservation(rows=[["CN", 3]], meta={}),
              reference_rows=lambda s: [["CN", 3]])
    assert (v["cases"], v["passed"]) == (1, 1)


def test_a_metric_kept_as_a_statement_is_handed_its_own_statement_for_one_figure(conn, monkeypatch):
    from pramanyx.semantic.metrics import MetricDefinition, save_metric
    save_metric(MetricDefinition(name="click_rate", label="Email click rate", connection=conn, status="approved",
                                 sql="SELECT SUM(e.clicked) * 1.0 / NULLIF(SUM(e.sent), 0) FROM consent c JOIN email e ON "
                                     "e.customer_id = c.customer_id", time_column="consent.updated", time_kind="flow",
                                 tables=["consent", "email"]))
    monkeypatch.setattr("pramanyx.kernel.clock.person_clock", lambda *a, **k: "UTC")
    whole = G.reference("What is the Email click rate?", conn)
    period = G.reference("What was Email click rate over the last 30 days?", conn)
    assert G.reference("Email click rate by country", conn) is None, "a statement is one figure, never a breakdown"
    assert whole is not None and whole.sql.startswith("SELECT SUM(e.clicked)") and whole.start is None
    assert period is not None and period.start and "AS governed" in period.sql and "AS click_rate" in period.sql
    assert period.adopted_by(period.sql) and "consent.updated" in period.prompt()


def test_the_metrics_own_name_is_not_its_breakdown_or_grain():
    from types import SimpleNamespace as NS
    m = NS(label="Daily Active Users (DAU)", name="daily_active_users_dau")
    left = G._without_name("What was Daily Active Users (DAU) over the last 30 days?", m)
    assert G.grain_asked(left) is None and "last 30 days" in left
    assert G.grain_asked(G._without_name("Daily Active Users by month", m)) == "month"


@pytest.mark.parametrize("rest, plain", [
    ("What was  over the last 30 days?", True),
    ("What is the  so far this month?", True),
    ("What was  for Brazil over the last 30 days?", False),
    ("What was  for completed orders last month?", False),
    ("  by country", False),
])
def test_a_plain_ask_is_its_figure_and_nothing_else(rest, plain):
    assert G.plain_ask(rest) is plain


def test_a_plain_ask_of_a_governed_metric_is_run_by_the_platform(conn, monkeypatch):
    monkeypatch.setattr("pramanyx.kernel.clock.person_clock", lambda *a, **k: "UTC")
    plain = G.reference("What was Order revenue over the last 30 days?", conn)
    cut = G.reference("What was Order revenue for Brazil over the last 30 days?", conn)
    broken = G.reference("Order revenue by payment method", conn)
    assert plain.plain is True and cut.plain is False and broken.plain is False


def test_a_governed_metric_is_computed_one_way_the_compiler_only_for_what_none_governs():
    """The plan of record (2026-11-27): a governed metric is turned into SQL by the metric engine alone. The semantic
    compiler — a third compiler, behind a switch that was a feature flag — runs only when no governed reference applies,
    and never offers a compiled intent that names a metric."""
    import inspect

    from pramanyx.routers import investigations as inv
    src = inspect.getsource(inv._answer_core)
    # since 2026-11-30 the governed metric is read with the question's structure (`agent/structured_reading`), first;
    # what it does not read is asked as one typed query (`agent/typed_query`), and the semantic compiler's own model
    # call — a reference query inside the old request — is gone with that request
    assert src.index("_read_structure(") < src.index("_ask_typed(")
    assert "compile_question(" not in src
    assert "PRAMANYX_COMPILER\", " not in src


def test_a_whole_statement_metric_answers_its_one_figure_for_a_period_on_a_canvas(conn, monkeypatch):
    """2026-12-03, Metrics rebuilt as a canvas by hand: a metric kept as one whole statement was refused "cannot be
    grouped" when nothing was grouped. Its one figure over a period is measured as the Metrics page measures it; grouped,
    by a grain or under a condition it is still refused, with why."""
    import contextlib

    from fastapi import HTTPException

    from pramanyx.semantic import execution_plan
    from pramanyx.routers.metrics import answer_metric
    save_metric(MetricDefinition(name="click_rate", label="Email click rate", connection=conn, status="approved",
                                 sql="SELECT SUM(e.clicked) * 1.0 / NULLIF(SUM(e.sent), 0) FROM consent c JOIN email e ON "
                                     "e.customer_id = c.customer_id", time_column="consent.updated", time_kind="flow",
                                 tables=["consent", "email"]))
    ran: list[str] = []

    def read(metric, connection_id, schema, **period):
        plan = execution_plan.statement_plan(metric, connection_id, schema, "duckdb", **period)
        ran.append(plan.sql)
        assert "AS click_rate" in plan.sql
        return plan, [[0.25]]
    monkeypatch.setattr(execution_plan, "read_statement", read)
    got = answer_metric("click_rate", conn, start="2026-11-01", end="2026-12-01")
    assert got["columns"] == ["click_rate"] and got["rows"] == [[0.25]]
    assert len(ran) == 1 and "2026-11-01" in ran[0] and "2026-12-01" in ran[0], "measured for the period asked, once"
    assert "one whole statement" in got["caveats"][0] and got["sql"] == ran[0]
    from pramanyx.semantic import metric_engine as E

    @contextlib.contextmanager
    def engine(cid, schema, graph, *, snapshot=None):   # the engine as it compiles, no warehouse behind it
        yield lambda m, **ask: E.plan(m, graph)
    monkeypatch.setattr(E, "runner", engine)
    for asked in ({"by": ["country"]}, {"grain": "month"}, {"filters": [{"path": "x", "op": "=", "value": 1}]}):
        with pytest.raises(HTTPException) as e:
            answer_metric("click_rate", conn, start="2026-11-01", end="2026-12-01", **asked)
        assert "cannot be grouped" in str(e.value.detail)
    assert len(ran) == 1, "a refusal reads nothing"


def test_a_cohort_metric_on_a_canvas_counts_its_outcomes_before_the_day_it_is_read(monkeypatch):
    """2026-12-03, Metrics rebuilt as a canvas: theLook's November return rate read 10.1% on the canvas and 7.9% on the
    Metrics page — the engine counted every return, those dated after today too. Its outcome is counted before the day
    it is read, as the Metrics page counts it; a period compared with is read at the same age."""
    from datetime import date

    from pramanyx.apps.calls import _same_age
    from pramanyx.semantic.metric_engine import outcome_counted_by
    monkeypatch.setattr("pramanyx.kernel.clock.today_for", lambda *a, **k: date(2026, 12, 3))
    rate = MetricDefinition(name="return_rate", label="Return rate", connection="c", source="order_items",
                            measure="SUM(CASE WHEN NOT returned_at IS NULL THEN 1.0 ELSE 0.0 END) / NULLIF(COUNT(*), 0)",
                            sql="SELECT 1", time_column="order_items.created_at", time_kind="cohort",
                            outcome_column="order_items.returned_at")
    today = outcome_counted_by(rate, rate.measure)
    assert "NOT returned_at IS NULL AND CAST(returned_at AS DATE) < CAST('2026-12-03' AS DATE)" in today
    assert "CAST('2026-11-03' AS DATE)" in outcome_counted_by(rate, rate.measure, "2026-11-03")
    flow = MetricDefinition(name="revenue", label="Revenue", connection="c", source="order_items", measure="SUM(sale_price)",
                            sql="SELECT 1", time_column="order_items.created_at", time_kind="flow")
    assert outcome_counted_by(flow, "SUM(sale_price)") == "SUM(sale_price)", "a flow has no outcome to bound"
    # November asked on 3 December: October is read as of 3 November, two days after it ended, as November is
    monkeypatch.setattr("pramanyx.apps.calls.today_for", lambda *a, **k: date(2026, 12, 3), raising=False)
    assert _same_age("2026-12-01", "2026-11-01") == "2026-11-03"
    assert _same_age("2026-12-01", "2026-12-01") is None, "the period asked is read as of today"
    assert _same_age(None, "2026-11-01") is None


def test_a_measured_row_says_its_owner_and_stands_against_its_target():
    """2026-12-03, the Metrics ledger as a module: a row says who owns the metric and is scored against its target by the
    scorecard's one rule — and says nothing a metric does not declare."""
    from pramanyx.briefing.ranges import held_to
    m = MetricDefinition(name="return_rate", label="Return rate", connection="c", sql="SELECT 1", owner="Ops team",
                         approved_by="user1", target_value=0.08, target_direction="lower", warning_threshold=0.01,
                         critical_threshold=0.03)
    assert held_to(m, 0.079) == {"owner": "Ops team", "approved_by": "user1", "held_to": {
        "value": 0.08, "direction": "lower", "warning": 0.01, "critical": 0.03, "status": "green"}}
    assert held_to(m, 0.095)["held_to"]["status"] == "yellow" and held_to(m, 0.12)["held_to"]["status"] == "red"
    assert held_to(MetricDefinition(name="x", label="X", connection="c", sql="SELECT 1"), 1.0) == {}
