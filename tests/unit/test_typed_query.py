"""A question the platform could not read on its own is asked of a model as ONE typed query — never as SQL — over a small
catalog of what it names; the platform's compiler writes the SQL (2026-11-30, the user: "now get rid of the big prompt").

The model is a stand-in here: each test hands it the reply a model gave, and checks what the platform does with it —
compiles and runs it on the samples warehouse, sends a refusal back with the compiler's reason, or says what one query
cannot express. No test calls a model.
"""
from __future__ import annotations

import json
import uuid
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from pramanyx.agent import typed_query as TQ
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
    monkeypatch.setattr("pramanyx.kernel.clock.fiscal_start", lambda: 1)
    return "tq" + uuid.uuid4().hex[:6]


class _Model:
    """The model, stood in: each call returns the next reply, and every request it was sent is kept."""
    def __init__(self, *replies):
        self.replies, self.asked = list(replies), []

    def complete(self, *, system, user, response_model, **_):
        self.asked.append((system, user))
        return response_model(**self.replies.pop(0))


def _rows(con, sql):
    def cell(v):
        return round(float(v), 4) if isinstance(v, (float, Decimal)) else v
    return sorted(tuple(cell(v) for v in row) for row in con.execute(sql).fetchall())


def test_the_catalog_is_what_the_question_names_and_nothing_else(conn):
    text, chosen, _ = TQ.catalog_for("What share of orders paid by crypto were cancelled?", conn)
    assert chosen[0].id == "Order" and "segments: " in text and "payment_method [" in text
    assert "Review" not in {e.id for e in chosen[:1]}
    assert len(text) < 3000, "a small catalog, not the warehouse"
    assert TQ.catalog_for("How is the weather?", conn) == ("", [], TQ.catalog_for("How is the weather?", conn)[2])


def test_canvas_limits_candidates_and_links_without_changing_the_cached_catalog(conn, warehouse):
    from pramanyx.db.doors import Held, held_to

    question = "Count orders by customer payment method"
    _, _, original = TQ.catalog_for(question, conn)
    assert "Customer" in original.entities
    with held_to(Held("Trading", ("ecommerce.orders",), "ecommerce")):
        text, chosen, scoped = TQ.catalog_for(question, conn)
        assert [e.id for e in chosen] == ["Order"]
        assert "payment_method" in text and "links:" not in text
        assert set(scoped.entities) == {"Order"} and not scoped.relationships
        query = {"object_type": "order", "by": ["payment_method"], "measures": [{"agg": "count"}]}
        got = TQ.ask(question, conn, provider=_Model({"query_json": json.dumps(query)}))
        assert got.tables == ["orders"] and got.compiled
        assert _rows(warehouse, got.sql) == _rows(warehouse, (
            "SELECT payment_method, count(*) FROM orders GROUP BY payment_method"))
    with held_to(Held("Other", ("other.orders",), "ecommerce")):
        assert TQ.catalog_for(question, conn)[:2] == ("", [])
    assert "Customer" in TQ.catalog_for(question, conn)[2].entities and original.relationships


def test_named_grouping_cannot_be_replaced_with_another_category(conn):
    query = {"object_type": "order", "by": ["status"], "measures": [{"agg": "count"}]}
    model = _Model({"query_json": json.dumps(query)},
                   {"query_json": json.dumps({**query, "by": ["payment_method"]})})
    got = TQ.ask("Show one row per payment method, with the order count.", conn, provider=model)
    assert got.compiled and got.attempts == 2 and got.query["by"] == ["payment_method"]
    assert "requested property payment_method" in model.asked[1][1]


def test_a_typed_query_is_compiled_and_run_by_the_platform(conn, warehouse):
    query = {"object_type": "order", "filters": [{"path": "payment_method", "op": "=", "value": "crypto"}],
             "measures": [{"name": "cancelled_share", "agg": "count", "where": [{"path": "status", "value": "cancelled"}],
                           "divide_by": {"agg": "count"}, "scale": 100, "decimals": 2}]}
    model = _Model({"query_json": json.dumps(query)})
    got = TQ.ask("What share of orders paid by crypto were cancelled?", conn, provider=model, today="TODAY: 2026-11-30")
    assert got.compiled and got.attempts == 1 and got.query == query
    assert "SELECT" in got.sql and "TODAY: 2026-11-30" in model.asked[0][1] and "QUESTION:" in model.asked[0][1]
    assert _rows(warehouse, got.sql) == _rows(warehouse, (
        "SELECT ROUND(100.0 * SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) / COUNT(*), 2) FROM orders "
        "WHERE payment_method = 'crypto'"))
    assert got.chars < 6000 and got.steps and got.caption


def test_a_refusal_goes_back_with_the_compilers_reason(conn):
    wrong = {"object_type": "order", "measures": [{"agg": "sum", "path": "no_such_column"}]}
    right = {"object_type": "order", "measures": [{"agg": "sum", "path": "total_amount"}]}
    model = _Model({"query_json": json.dumps(wrong)}, {"query_json": json.dumps(right)})
    got = TQ.ask("What is the total order amount?", conn, provider=model)
    assert got.compiled and got.attempts == 2
    assert "THE COMPILER REFUSED IT" in model.asked[1][1] and "no_such_column" in model.asked[1][1]


def test_what_one_query_cannot_express_is_said_and_nothing_is_compiled(conn):
    model = _Model({"query_json": "", "unanswerable": "the margin is a difference of two columns"})
    got = TQ.ask("What is the gross margin by product category?", conn, provider=model)
    assert not got.compiled and got.unanswerable == "the margin is a difference of two columns"
    assert got.tables, "the last resort's tables are the question's own"


def test_a_reply_that_is_not_json_is_asked_again(conn):
    good = {"object_type": "order", "measures": [{"agg": "count"}]}
    model = _Model({"query_json": "orders, counted"}, {"query_json": "```json\n" + json.dumps(good) + "\n```"})
    got = TQ.ask("How many orders are there?", conn, provider=model)
    assert got.compiled and got.attempts == 2 and "NOT A JSON OBJECT" in model.asked[1][1]


def test_a_question_naming_nothing_is_not_asked(conn):
    model = _Model()
    assert TQ.ask("How is the weather?", conn, provider=model) is None and model.asked == []


def test_the_definitions_a_question_names_reach_every_request():
    """theLook's context evals, 2026-12-01: "How did 'Repeat buyer' change …" failed — "the answer was not given it": the
    old request carried the connection's glossary matched to the question, and the requests that replaced it did not."""
    import inspect

    from pramanyx.routers import investigations as inv
    src = inspect.getsource(inv._answer_core)
    assert '_qctx.text("glossary")' in src and "glossary" in inv._ANSWER_CONTEXT
    assert "(_steering, history_section)" in src and "                _steering,\n" in src


def test_a_superlative_preserves_joint_leaders_but_an_explicit_limit_stays_exact(conn, warehouse):
    query = {"object_type": "order", "by": ["payment_method"], "order_by": "orders", "limit": 1,
             "measures": [{"name": "orders", "agg": "count"}]}
    def run(question):
        model = _Model({"query_json": json.dumps(query)})
        answer = TQ.ask(question, conn, provider=model)
        assert answer.compiled
        return _rows(warehouse, answer.sql)

    warehouse.execute("BEGIN TRANSACTION")
    try:
        warehouse.execute("DELETE FROM orders")
        warehouse.execute("INSERT INTO orders (order_id, payment_method) VALUES (1, 'card'), (2, 'cash')")
        assert run("Which payment method has the most orders?") == [("card", 1), ("cash", 1)]
        assert run("Which single payment method has the most orders?") == [("card", 1)]
        assert run("Which payment method has the most orders? Break ties by name.") == [("card", 1)]
        assert run("Which payment method has the most orders? Use alphabetical order in ties.") == [("card", 1)]
        assert run("Which payment method has the most orders? Include ties.") == [("card", 1), ("cash", 1)]
        reverse = TQ.ask("Which payment method has the most orders? Break ties in reverse alphabetical order.",
                         conn, provider=_Model({"query_json": json.dumps(query)}))
        assert not reverse.compiled and "descending" in reverse.unanswerable
    finally:
        warehouse.execute("ROLLBACK")


def test_repeated_invalid_plan_stops_before_third_call(conn):
    bad = {"object_type": "order", "measures": [{"agg": "sum", "path": "unknown_property"}]}
    model = _Model({"query_json": json.dumps(bad)}, {"query_json": json.dumps(dict(reversed(list(bad.items()))))})
    got = TQ.ask("What is the total order amount?", conn, provider=model)
    assert got.attempts == 2 and not got.compiled and "unknown_property" in got.refused


def test_scalar_reply_can_be_repaired(conn):
    good = {"object_type": "order", "measures": [{"agg": "count"}]}
    model = _Model({"query_json": "null"}, {"query_json": json.dumps(good)})
    got = TQ.ask("How many orders are there?", conn, provider=model)
    assert got.compiled and got.attempts == 2


def test_catalog_projection_keeps_graph_and_links(conn):
    from pramanyx.semantic.object_query import object_catalog

    _, _, graph = TQ.catalog_for("How many orders are there?", conn)
    full = object_catalog(graph)["object_types"]
    reduced = object_catalog(graph, entity_ids={"Order"})["object_types"]
    assert reduced == [t for t in full if t["id"] == "Order"] and reduced
    assert object_catalog(graph, entity_ids=set())["object_types"] == []
    assert len(graph.entities) > 1


def test_only_one_overlay_read_per_plan(conn, monkeypatch):
    calls = []
    monkeypatch.setattr("pramanyx.actions.overlay.accepted_object_edits", lambda cid: calls.append(cid) or [])
    good = {"object_type": "order", "measures": [{"agg": "count"}]}
    got = TQ.ask("How many orders are there?", conn, provider=_Model({"query_json": json.dumps(good)}))
    assert got.compiled and calls == [conn]


def test_multi_metric_request_never_takes_the_single_measure_reader(monkeypatch):
    from types import SimpleNamespace

    from pramanyx.agent import structured_reading

    metrics = [SimpleNamespace(name=n, status="approved") for n in ("alpha", "beta")]
    names = SimpleNamespace(named=metrics, ambiguous=False)
    monkeypatch.setattr("pramanyx.semantic.metrics.resolve_metric_names", lambda *args: names)
    assert structured_reading.read("Compare alpha with beta", "example") is None


@pytest.mark.parametrize("bad", [
    {"object_type": "order", "measures": [{"agg": "count"}], "having": "count > 5"},
    {"object_type": "order", "measures": [{"agg": "count", "distinct": True}]},
    {"object_type": "order", "measures": [{"agg": "count", "where": [
        {"path": "status", "value": "new", "negate": True}]}]},
])
def test_unrepresented_clauses_never_disappear(bad):
    from pramanyx.semantic.object_query import ObjectQueryRefused

    with pytest.raises(ObjectQueryRefused, match="Unsupported clause"):
        TQ._check_shape(bad)


def test_related_row_filters_reach_the_typed_planner():
    assert '"exists"|"not_exists"' in TQ.SYSTEM
    TQ._check_shape({"object_type": "parent", "measures": [{"agg": "count"}],
                     "filters": [{"path": "children", "op": "not_exists"}]})


@pytest.mark.parametrize(("patch", "reason"), [
    ({"filters": [{"path": "sensor", "value": 0, "values": [1]}]}, "only one"),
    ({"filters": [{"path": "alarm", "value": False, "value_path": "signal"}]}, "only one"),
    ({"filters": [{"path": "alarm", "op": "not_null", "value": "active"}]}, "no comparison"),
    ({"measures": [{"where": [{"path": "pulses", "op": "exists", "value": 4}]}]}, "no comparison"),
    ({"measures": [{"divide_by": {"metric": "exposure", "agg": "avg"}}]}, "approved metric"),
    ({"measures": [{"agg": "count", "decimals": 14}]}, "decimals"),
    ({"time": "detected_at"}, "grain"),
    ({"descending": False}, "order_by"),
])
def test_incompatible_operands_are_refused_even_on_known_fields(patch, reason):
    from pramanyx.semantic.object_query import ObjectQueryRefused

    with pytest.raises(ObjectQueryRefused, match=reason):
        TQ._check_shape({"object_type": "sensor", "measures": [{"agg": "count"}], **patch})


def test_request_reuses_resolved_metrics_and_catalog_even_on_repair(conn, monkeypatch):
    from types import SimpleNamespace

    def unexpected(*args, **kwargs):
        pytest.fail("Repeated a lookup already made by this request")

    monkeypatch.setattr("pramanyx.semantic.metrics.metrics_named_in", unexpected)
    metric = SimpleNamespace(name="captured", status="approved", label="Captured", entity="Order",
                             sql="COUNT(*)", filters=["status = 'paid'"])
    question = "How many orders were captured?"
    prepared = TQ.prepare_catalog(question, conn, schema_scope=None, names=SimpleNamespace(named=[metric]))
    assert "APPROVED METRIC captured" in prepared[0] and "status = 'paid'" in prepared[0]
    monkeypatch.setattr(TQ, "prepare_catalog", unexpected)
    model = _Model({"query_json": "?"}, {"unanswerable": "no corresponding period"})
    got = TQ.ask(question, conn, prepared=prepared, provider=model)
    assert got.attempts == 2 and all(prepared[0] in user for _, user in model.asked)


@pytest.fixture
def observatory(conn, monkeypatch):
    from pramanyx.ontology.models import EntityProperty, OntologyEntity

    fields = {"pulse_id": "key", "sensor_id": "identifier", "receiver_id": "key", "note": "dimension"}
    pulse = OntologyEntity(id="Pulse", display_name="Pulse", source_tables=["pulses"],
                           identity_key="pulse_id", grain_verified=True,
                           properties={n: EntityProperty(name=n, semantic_type=role,
                                       sample_values=["x" * 5000] if n == "note" else [])
                                       for n, role in fields.items()})
    graph = OntologyGraph(connection_id=conn, schema_fingerprint="demo", entities={pulse.id: pulse})
    monkeypatch.setattr("pramanyx.routers.ontology.served_ontology_graph", lambda cid, s=None: graph)
    return conn


@pytest.mark.parametrize("wrong", [
    {"agg": "count"}, {"agg": "count", "path": "sensor_id"}, {"agg": "count_distinct", "path": "pulse_id"},
])
def test_distinct_entity_is_counted_at_its_own_grain(observatory, wrong):
    question = "How many distinct sensors are in the pulses?"
    correct = {"agg": "count_distinct", "path": "sensor_id"}
    model = _Model(*({"query_json": json.dumps({"object_type": "pulse", "measures": [m]})}
                     for m in (wrong, correct)))
    got = TQ.ask(question, observatory, provider=model)
    assert got.compiled and got.attempts == 2
    assert "count_distinct on sensor_id" in model.asked[1][1]
    with duckdb.connect() as db:
        db.execute("CREATE TABLE pulses AS SELECT * FROM (VALUES (1,5), (2,5), (3,8)) t(pulse_id,sensor_id)")
        assert db.execute(got.sql).fetchall() == [(2,)]


def test_catalog_holds_identifiers_and_omits_masked_or_oversized_values(observatory, monkeypatch):
    monkeypatch.setattr("pramanyx.ontology.security.masked", lambda e, n: n == "receiver_id")
    text = TQ.catalog_for("Count pulses by note", observatory)[0]
    assert "sensor_id" in text and "pulse_id" in text and "note" in text
    assert "receiver_id" not in text and "xxx" not in text


def test_catalog_keeps_related_links_out_of_unrelated_questions(conn):
    text, _, _ = TQ.catalog_for("How many customers?", conn)
    assert "customer_to_review" not in text and "full_name [" not in text
    text, _, _ = TQ.catalog_for("How many customers have reviews?", conn)
    assert "customer_to_review" in text


def test_partial_name_can_supply_a_second_subject_even_with_a_direct_match(conn):
    graph = OntologyGraph.model_validate(json.loads(GRAPH.read_text()))
    chosen = TQ._chosen("Count items by product category", graph, [])
    assert {"OrderItem", "Product"} <= {e.id for e in chosen}


def test_duplicated_filter_cannot_silently_drop_a_condition(observatory):
    bad = {"query_json": '{"object_type":"pulse","measures":[{"agg":"count"}],'
                         '"filters":[{"path":"sensor_id","value":1}],"filters":[]}'}
    model = _Model(bad, {"unanswerable": "missing a filter"})
    got = TQ.ask("Count pulses from sensor 1", observatory, provider=model)
    assert not got.compiled and got.attempts == 2
    assert "duplicate field 'filters'" in model.asked[1][1]


def test_partial_plan_with_an_explicit_limitation_is_not_executed(observatory):
    model = _Model({"query_json": '{"object_type":"pulse","measures":[{"agg":"count"}]}',
                    "unanswerable": "missing the weekly running sum"})
    got = TQ.ask("Give the weekly running sum of pulses", observatory, provider=model)
    assert not got.compiled and "weekly running sum" in got.unanswerable
