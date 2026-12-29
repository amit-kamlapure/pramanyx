"""A question read into the platform's structure before any model writes SQL (2026-11-30).

The user: "the major thing that is making our platform blind is one big dinosaur of a prompt". Each complete reading
below is run on the bundled samples warehouse against the measured samples ontology and compared with a hand-written
reference — the platform answers these with no SQL written by a model. A partial reading leaves the words it does not
cover for a model, with the statement and only the tables it needs; a negation, a governed metric the platform cannot
compile, and a follow-up are never guessed past.
"""
from __future__ import annotations

import json
import uuid
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from pramanyx.agent import structured_reading as S
from pramanyx.demo.setup import _seed_ecommerce
from pramanyx.ontology.models import OntologyGraph

REPO = Path(__file__).resolve().parents[2]
GRAPH = REPO / "evals" / "ablation_samples_ecommerce_ontology_measured.json"


@pytest.fixture(scope="module")
def warehouse(tmp_path_factory):
    path = tmp_path_factory.mktemp("samples") / "samples.duckdb"
    con = duckdb.connect(str(path))
    _seed_ecommerce(con)
    con.execute("SET search_path = 'ecommerce'")
    yield con
    con.close()


@pytest.fixture
def conn(tmp_path, monkeypatch):
    path = tmp_path / "metrics.json"
    path.write_text("[]")
    monkeypatch.setenv("PRAMANYX_METRICS_PATH", str(path))
    graph = OntologyGraph.model_validate(json.loads(GRAPH.read_text()))
    monkeypatch.setattr("pramanyx.routers.ontology.served_ontology_graph", lambda cid, s=None: graph)
    monkeypatch.setattr("pramanyx.actions.overlay.accepted_object_edits", lambda cid: [])
    monkeypatch.setattr("pramanyx.kernel.clock.person_clock", lambda *a, **k: "UTC")
    monkeypatch.setattr("pramanyx.kernel.clock.fiscal_start", lambda: 1)
    return "sr" + uuid.uuid4().hex[:6]


def _rows(con, sql: str) -> list[tuple]:
    def cell(v):
        return round(float(v), 4) if isinstance(v, (float, Decimal)) else v
    return sorted(tuple(cell(v) for v in row) for row in con.execute(sql).fetchall())


@pytest.mark.parametrize("question, reference", [
    ("How many orders are there in each status?",
     "SELECT status, COUNT(*) FROM orders GROUP BY 1"),
    ("How many orders are there by payment method?",
     "SELECT payment_method, COUNT(*) FROM orders GROUP BY 1"),
    ("How many crypto orders are there?",                                 # a value the data holds
     "SELECT COUNT(*) FROM orders WHERE payment_method = 'crypto'"),
    ("How many orders were not shipped?",                                 # "not <verb>": its <verb>_at is empty
     "SELECT COUNT(*) FROM orders WHERE shipped_at IS NULL"),
    ("How many orders where shipped_at is null?",
     "SELECT COUNT(*) FROM orders WHERE shipped_at IS NULL"),
    ("How many orders whose payment method is not null?",
     "SELECT COUNT(*) FROM orders WHERE payment_method IS NOT NULL"),
    ("What is the average line total by product category?",              # an average, through a to-one link
     "SELECT p.category, AVG(oi.line_total) FROM order_items oi JOIN products p ON p.product_id = oi.product_id "
     "GROUP BY 1"),
    ("How many orders are there by status? Return the status and the count, largest first.",   # a layout instruction
     "SELECT status, COUNT(*) FROM orders GROUP BY 1"),
])
def test_a_complete_reading_is_answered_by_the_platform_and_equals_its_reference(conn, warehouse, question, reference):
    r = S.read(question, conn)
    assert r is not None and r.complete, (r and r.leftover)
    assert r.source == "object" and r.steps and r.caption
    assert _rows(warehouse, r.sql) == _rows(warehouse, reference)


def test_null_predicate_leaves_compounds_and_unknown_properties_for_planning():
    from types import SimpleNamespace

    obj = SimpleNamespace(properties={"gate": SimpleNamespace(display_name="Departure gate")})
    assert S._null_predicate("Count flights where departure gate is null", obj)[:2] == ("gate", "is_null")
    assert S._null_predicate("Count flights where terminal is null", obj) is None
    assert S._null_predicate("Count flights where gate is null or terminal is null", obj) is None
    obj.properties["departure_gate"] = SimpleNamespace()
    assert S._null_predicate("Count flights where departure gate is null", obj) is None


def test_a_segment_said_is_the_segment(conn):
    r = S.read("How many cancelled orders are there by payment method?", conn)
    assert r is not None and r.complete and r.query["segment"] == "cancelled_orders"
    assert not r.query["filters"], "one word, one filter: the segment already says cancelled"


def test_an_order_and_a_limit_said_are_kept(conn, warehouse):
    r = S.read("Which three payment methods have the most orders?", conn)
    assert r is not None and r.query["limit"] == 3 and r.query["descending"] is True
    assert len(warehouse.execute(r.sql).fetchall()) == 3


def test_a_value_said_after_a_negation_is_left_for_the_model_never_made_a_filter(conn):
    r = S.read("How many orders are not cancelled?", conn)
    assert r is not None and not r.complete
    assert "cancelled" in r.leftover
    assert "segment" not in r.query and not any(f.get("value") == "cancelled" for f in r.query["filters"])


def test_a_partial_reading_hands_a_model_the_statement_the_words_and_only_their_tables(conn):
    r = S.read("How many crypto orders arrived damaged?", conn)
    assert r is not None and not r.complete and set(r.leftover) >= {"arrived", "damaged"}
    req = r.request("How many crypto orders arrived damaged?", schema_tables="TABLE: orders [order_id VARCHAR]")
    assert r.sql.strip() in req and "arrived" in req and "TABLE: orders" in req
    assert "DATABASE SCHEMA" not in req and len(req) < 2500


def test_nothing_it_can_read_is_not_read(conn):
    assert S.read("Show me interesting trends and facts in the data set", conn) is None
    assert S.read("Why are so many orders cancelled?", conn) is None or not S.read(
        "Why are so many orders cancelled?", conn).complete


def test_a_governed_metric_the_platform_cannot_compile_is_never_answered_from_raw_columns(conn, monkeypatch):
    from pramanyx.semantic.metrics import MetricDefinition, save_metric
    save_metric(MetricDefinition(name="order_count", label="Order count", connection=conn, status="approved",
                                 sql="SELECT COUNT(*) FROM orders WHERE status <> 'cancelled'"))
    # named, approved, not offered to the engine, keyed to no object: no reading — the model path, which is told it
    assert S.read("What is the order count by status?", conn) is None


def test_a_label_names_its_metric_without_its_short_name_and_a_unit_names_none(conn):
    from pramanyx.semantic.metrics import MetricDefinition, metrics_named_in, save_metric
    save_metric(MetricDefinition(name="aov", label="Average Order Value (AOV)", connection=conn, status="approved",
                                 sql="SELECT 1"))
    save_metric(MetricDefinition(name="gmv", label="GMV (EUR)", connection=conn, status="approved", sql="SELECT 1"))
    assert [m.name for m in metrics_named_in("What is the average order value of completed orders?", conn)] == ["aov"]
    assert [m.name for m in metrics_named_in("What is our AOV?", conn)] == ["aov"]
    assert metrics_named_in("What is the total payment amount in EUR?", conn) == [], "a unit is not a metric's name"


def test_the_partial_requests_tables_are_the_statements_and_the_ones_its_words_name():
    from types import SimpleNamespace as NS

    from pramanyx.routers.investigations import _reading_tables
    schema = "TABLE: shop.orders [a INT]\nTABLE: shop.brands [b INT]\nTABLE: shop.events [c INT]"
    r = NS(sql="SELECT COUNT(*) FROM shop.orders AS t0", leftover=["brand", "late"])
    assert _reading_tables(r, schema) == ["shop.orders", "shop.brands"]


# ── the door: a plain question read completely is the core's, not the conversation's loop ──────────────────────────────

def _req(**kw):
    from pramanyx.routers.investigations import AskRequest
    return AskRequest(question=kw.pop("question", "How many orders are there in each status?"), connection_id="c", **kw)


def test_the_door_reads_only_a_plain_question(conn, monkeypatch):
    from pramanyx.routers import investigations as inv
    monkeypatch.setattr("pramanyx.agent.grounding.dialect_of", lambda c, db=None: "duckdb")
    assert inv._read_completely(_req(), conn) is True
    assert inv._read_completely(_req(question="How many orders are not cancelled?"), conn) is True, \
        "a few words for the core's model to add: still the core's"
    assert inv._read_completely(_req(question="Why did the number of orders by status change?"), conn) is False, \
        "why and what changed are the conversation's"
    assert inv._read_completely(_req(agent_id="a1"), conn) is False, "an agent's turn is the conversation's"
    assert inv._read_completely(_req(keep_going="go on"), conn) is False
    assert inv._read_completely(_req(focus={"kind": "dashboard", "dashboard": "d1"}), conn) is False, "on screen"
    assert inv._read_completely(_req(question="list the orders by status"), conn) is True, \
        "not read, but about an entity the catalog holds: the core asks it as one typed query (2026-12-01)"
    assert inv._read_completely(_req(question="Why are so many orders cancelled lately?"), conn) is False
    assert inv._read_completely(_req(question="How is the weather?"), conn) is False, "nothing the catalog holds"
    assert inv._read_completely(_req(question="and by payment method?",
                                     history=[{"question": "orders by status", "sql": "SELECT 1"}]), conn) is False


def test_a_question_read_completely_is_served_by_the_core(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from pramanyx.routers import investigations as inv
    served: dict = {}

    async def body(name, *a, **kw):
        served["body"] = name
        yield inv._sse("headline", {"headline": name})
        yield inv._sse("done", {})

    async def job(make, *a, **kw):
        async for sse in make():
            yield sse

    monkeypatch.setattr(inv, "_stream_converse", lambda *a, **k: body("converse"))
    monkeypatch.setattr(inv, "_stream_chat", lambda *a, **k: body("core"))
    monkeypatch.setattr(inv, "_job_streamed_body", job)
    monkeypatch.setattr(inv, "_metered_stream", lambda gen, budget=None: gen)
    monkeypatch.setattr("pramanyx.agent.converse_tools.binding_calls_tools", lambda: True)
    monkeypatch.setattr("pramanyx.licensing.has_capability", lambda *a, **k: True)
    monkeypatch.setattr("pramanyx.kernel.flags.flag_enabled", lambda n: False)
    app = FastAPI()
    app.include_router(inv.router)
    client = TestClient(app)
    for complete, want in ((True, "core"), (False, "converse")):
        monkeypatch.setattr(inv, "_read_completely", lambda req, c, _v=complete: _v)
        r = client.post("/ask", json={"question": "How many orders are there in each status?", "connection_id": "c",
                                      "depth": "quick", "session_id": "s", "skip_clarify": True})
        assert r.status_code == 200 and served["body"] == want, (complete, r.text[:400])


def test_a_reference_rounded_to_a_whole_float_keeps_its_place_and_a_count_does_not():
    """theLook, 2026-11-30: ROUND(AVG(age), 1) = 41.0 normalised to "41", and a right 41.01 scored wrong."""
    from pramanyx.custom_agents.quality import results_match
    assert results_match([["M", 41.0], ["F", 41.0]], [["M", 41.000740592474045], ["F", 41.01079136690637]])
    from decimal import Decimal          # the warehouse may hand it back as a Decimal or as text
    assert results_match([["M", Decimal("41.0")], ["F", Decimal("41.0")]], [["M", 41.0007], ["F", 41.0108]])
    assert results_match([["M", "41.0"], ["F", "41.0"]], [["M", "41.0007"], ["F", "41.0108"]])
    assert not results_match([["M", 41], ["F", 41]], [["M", 41.04], ["F", 41.01]]), "an integer may be a count"
    assert not results_match([["M", 41.0]], [["M", 41.2]])


def test_a_partial_requests_tables_include_the_one_holding_a_column_its_words_name():
    from types import SimpleNamespace as NS

    from pramanyx.routers.investigations import _reading_tables
    schema = ("TABLE: shop.order_items [id INT, product_id INT, sale_price FLOAT]\n"
              "TABLE: shop.products [id INT, brand STRING, department STRING]\nTABLE: shop.events [id INT, uri STRING]")
    r = NS(sql="SELECT SUM(sale_price) FROM shop.order_items AS t0", leftover=["brand", "five", "which"])
    assert _reading_tables(r, schema) == ["shop.order_items", "shop.products"]


def test_the_semantic_check_is_given_each_named_metrics_whole_definition(conn):
    """theLook, 2026-11-30: the check read only the question frame's parsed formula, judged a right AOV that kept the
    approved filter wrong, and its repair dropped the filter."""
    from pramanyx.routers.investigations import _approved_named
    from pramanyx.semantic.metrics import MetricDefinition, save_metric
    save_metric(MetricDefinition(name="aov", label="Average Order Value (AOV)", connection=conn, status="approved",
                                 source="order_items", measure="SAFE_DIVIDE(SUM(sale_price), COUNT(DISTINCT order_id))",
                                 filters=["status <> 'Cancelled'"],
                                 sql="SELECT SAFE_DIVIDE(SUM(sale_price), COUNT(DISTINCT order_id)) FROM order_items "
                                     "WHERE (status <> 'Cancelled')"))
    said = _approved_named("What was Average Order Value (AOV) over the last 30 days?", conn, None)
    assert "APPROVED METRIC Average Order Value (AOV)" in said and "its filters: status <> 'Cancelled'" in said
    assert _approved_named("How many orders are there?", conn, None) == ""


def test_a_repair_keeps_the_declared_filters(monkeypatch):
    from types import SimpleNamespace as NS

    from pramanyx.routers import investigations as inv
    monkeypatch.setattr("pramanyx.semantic.enforcement.rules_for_statement", lambda c, q, dialect="duckdb", schema_name=None: ["r"])
    monkeypatch.setattr("pramanyx.sql.metric_filter_guard.enforce_metric_filters",
                        lambda sql, rules, dialect="duckdb": (sql + " WHERE status <> 'Cancelled'", [{"metric": "aov"}]))
    db = NS(dialect="duckdb", dry_run=lambda s: (True, ""))
    assert inv._with_declared_filters("SELECT 1 FROM order_items", "c", "aov", db).endswith("status <> 'Cancelled'")
    db_bad = NS(dialect="duckdb", dry_run=lambda s: (False, "no"))
    assert inv._with_declared_filters("SELECT 1 FROM order_items", "c", "aov", db_bad) == "SELECT 1 FROM order_items"


def test_a_platform_answer_states_its_figure_when_the_narrator_cannot():
    from pramanyx.routers.investigations import _figure_sentence
    assert _figure_sentence("Gross Profit per Order (from 2026-10-31 up to 2026-11-30)", ["v"], [[52.314]]) == \
        "Gross Profit per Order from 2026-10-31 up to 2026-11-30 was 52.31."
    assert _figure_sentence("Customer count (by region)", ["region", "count"],
                            [["Europe", 1689], ["US", 1235]]) == "Europe has the highest count: 1,689, of 2 regions."
    assert _figure_sentence("x", ["a"], []) == ""


def test_with_no_model_to_write_it_the_answer_is_a_sentence_never_a_caption_with_its_figure():
    """The user, 2026-12-02: "I dont understand what mess this is" — with the model plan's quota spent, "How many orders
    were placed in the last 30 days?" was answered "Count: 10,089". The caption named its period, the period's digits
    were read as figures the rows refuted, and the headline was rewritten to its column's label and figure."""
    from pramanyx.routers.investigations import _figure_sentence, _ground_headline, _not_a_sentence
    caption = "count orders from 2026-11-01 up to 2026-12-01"
    assert _ground_headline(caption, ["count"], [["10089"]], "SELECT COUNT(*)") == caption   # dates are not figures
    assert _figure_sentence(caption, ["count"], [["10089"]]) == \
        "There were 10,089 orders from 2026-11-01 up to 2026-12-01."
    assert _figure_sentence("count OrderItem", ["count"], [[12]]) == "There were 12 order items."
    assert _figure_sentence("count_distinct user", ["n"], [[8]]) == "There were 8 distinct users."
    assert _figure_sentence("avg sale price by brand", ["brand", "avg"], [["A", 3], ["B", 9.5]]) == \
        "B has the highest avg: 9.50, of 2 brands."
    assert _figure_sentence("avg sale price", ["avg"], [[59.123]]) == "Average sale price was 59.12."
    assert _figure_sentence("", ["total_revenue"], [[10]]) == "Total revenue was 10."
    assert _not_a_sentence("Count: 10,089") and _not_a_sentence("Order counts by status")
    assert _not_a_sentence("Count: 10,089 — caution: a measure may be counted twice")
    assert not _not_a_sentence("There were 10,089 orders in the last 30 days.")


# ── a declared rule the question names is applied by the platform, not left to a model ─────────────────────────────

EU_CORE_RULE = {"id": "eu_core", "display_name": "EU core", "entity": "Customer", "kind": "value_set",
                "property": "country", "values": ["DE", "FR"], "verified": True}


@pytest.fixture
def ruled(conn, monkeypatch):
    """Lux, 2026-12-01: "EU markets", "YNAP" and "VIP customers" were declared rules the reading left to the model as
    words; the model missed them, the declared-rule check caught it, and a repair model rewrote the statement. Here the
    samples graph carries one declared rule, on the customer, as Lux's VIP rule is."""
    from pramanyx.ontology.models import BusinessRule
    graph = OntologyGraph.model_validate(json.loads(GRAPH.read_text()))
    graph.rules = {"eu_core": BusinessRule(**EU_CORE_RULE)}
    monkeypatch.setattr("pramanyx.routers.ontology.served_ontology_graph", lambda cid, s=None: graph)
    return conn


def test_a_declared_rule_the_question_names_is_a_filter_the_platform_applies(ruled, warehouse):
    r = S.read("How many orders were placed by EU core customers?", ruled, dialect="duckdb")
    assert r is not None and r.complete, r and r.leftover
    assert any("EU core" in s for s in r.steps)
    assert _rows(warehouse, r.sql) == _rows(warehouse, (
        "SELECT COUNT(*) FROM orders o JOIN customers c ON c.customer_id = o.customer_id WHERE c.country IN ('DE', 'FR')"))


def test_a_rule_the_question_negates_is_left_as_words(ruled):
    r = S.read("How many orders were placed by customers not EU core?", ruled, dialect="duckdb")
    assert r is None or "IN ('DE', 'FR')" not in r.sql


def test_a_governed_metric_is_narrowed_by_a_rule_and_its_top_n_by_the_platform(ruled, warehouse):
    from pramanyx.semantic.metrics import MetricDefinition, save_metric
    save_metric(MetricDefinition(name="order_revenue", label="Order revenue", connection=ruled, source="orders",
                                 measure="SUM(total_amount)", time_column="orders.order_date", sql="SELECT 1",
                                 status="approved"))
    r = S.read("Which two payment methods had the most order revenue from EU core customers?", ruled, dialect="duckdb")
    assert r is not None and r.source == "metric" and r.complete, r and r.leftover
    assert any("EU core" in s for s in r.steps) and any("top 2" in s for s in r.steps)
    assert _rows(warehouse, r.sql) == _rows(warehouse, (
        "SELECT o.payment_method, SUM(o.total_amount) AS v FROM orders o JOIN customers c ON c.customer_id = o.customer_id "
        "WHERE c.country IN ('DE', 'FR') GROUP BY 1 ORDER BY 2 DESC LIMIT 2"))


def test_a_breakdown_said_in_the_rules_own_words_is_by_the_rules_property():
    """"The EU markets … and the country": the markets are ship countries, not the customer's country."""
    from pramanyx.agent.governed_metric import _by_the_rules_property
    rule = [{"path": "ship_country", "op": "in", "values": ["Austria"]}]
    assert _by_the_rules_property(["order_to_customer.country"], rule) == ["ship_country"]
    assert _by_the_rules_property(["payment_method"], rule) == ["payment_method"]


@pytest.mark.parametrize("question, places", [
    ("What was YNAP's GMV in fiscal year 2025? Round to two decimal places.", 2),
    ("Average order value, rounded to 1 decimal", 1),
    ("How many orders were there, rounded to the nearest whole number?", 0),
    ("How many orders were there?", None),
])
def test_a_rounding_instruction_is_read_by_the_platform(question, places):
    """Lux, 2026-12-01: "round to two decimal places" was the only word left on two questions, each then completed by a
    model and judged by another."""
    n, said = S._rounding(question)
    assert n == places
    assert (not said) == (places is None)


def test_the_object_reading_rounds_its_measure_as_asked_and_leaves_no_word_over(conn, warehouse):
    r = S.read("What is the average total amount of orders? Round to two decimal places.", conn, dialect="duckdb")
    assert r is not None and r.complete, r and r.leftover
    assert r.query["measures"][0].get("decimals") == 2 and "ROUND(" in r.sql
    assert _rows(warehouse, r.sql) == _rows(warehouse, "SELECT ROUND(AVG(total_amount), 2) FROM orders")


def test_an_analytic_word_that_names_a_property_is_data_not_a_why(conn, monkeypatch):
    """LuxExperience, 2026-12-01: "For each return reason, what percentage of its returns broke the refund promise?" —
    "reason" is on the analytic list ("the reason why"), and the breakdown was sent to the conversation's loop: twelve
    model calls, and the per-reason shape lost. A returns table's ``reason`` is a property the question reads."""
    from types import SimpleNamespace as NS

    from pramanyx.routers import investigations as inv
    returns = NS(id="Return", properties={"reason": None, "return_id": None})
    monkeypatch.setattr("pramanyx.agent.grounding.dialect_of", lambda c, db=None: "duckdb")
    monkeypatch.setattr("pramanyx.agent.structured_reading.read", lambda *a, **k: None)
    monkeypatch.setattr("pramanyx.agent.typed_query.prepare_catalog", lambda *a, **k: ("Return\n  dimension: reason", [returns], None, None))
    assert inv._property_words([returns]) >= {"reason", "return"}
    assert inv._read_completely(_req(question="For each return reason, what share of returns broke the refund promise?"),
                                conn) is True
    assert inv._read_completely(_req(question="What share of returns broke the promise, by reason?"), conn) is True
    assert inv._read_completely(_req(question="What is the reason returns rose?"), conn) is False, \
        "the same word asking why is still a why"
    assert inv._read_completely(_req(question="Why did returns rise?"), conn) is False


def test_only_plain_counts_suggest_visible_object_dimensions(conn, monkeypatch):
    monkeypatch.setattr("pramanyx.ontology.security.masked", lambda ent, name, *a, **kw: name == "status")
    r = S.read("How many orders are there?", conn)
    assert r and r.complete and r.count_followups
    assert all("status" not in q and " by " in q for q in r.count_followups)
    monkeypatch.setattr("pramanyx.ontology.security.masked", lambda *a, **kw: None)
    assert not S.read("How many orders are there by status?", conn).count_followups
    assert not S.read("How many crypto orders are there?", conn).count_followups


def test_count_of_qualifying_groups_cannot_start_as_plain_row_count(conn):
    assert S.read("How many customers with at least two orders?", conn) is None
