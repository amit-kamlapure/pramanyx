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
    finally:
        warehouse.execute("ROLLBACK")
