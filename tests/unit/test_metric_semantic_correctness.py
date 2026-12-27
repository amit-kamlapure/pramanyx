"""Semantic planner regressions. Compare fresh governed SQL with independent typed row multisets."""
import itertools
from collections import Counter

import duckdb
import pytest

from pramanyx.agent.governed_metric import dimensions_asked
from pramanyx.semantic import metric_engine as engine
from pramanyx.semantic.execution_plan import compile_plan
from tests.unit import test_metric_views_m3 as shop
from tests.unit.test_metric_views_m3 import AVERAGE, REVENUE, _m, resolve

FIXTURE = """
CREATE TABLE customers(customer_id INT, country VARCHAR);
INSERT INTO customers VALUES (1,'US'),(2,'DE'),(3,'US');
CREATE TABLE orders(order_id INT, customer_id INT, billing_id INT, total_amount INT, status VARCHAR, order_date DATE);
INSERT INTO orders VALUES
 (1,1,2,10,NULL,DATE '2024-01-05'),
 (2,1,2,20,'∅',DATE '2024-01-21'),
 (3,2,1,40,'paid',DATE '2024-03-07'),
 (4,2,1,60,'paid',DATE '2024-03-09'),
 (5,3,2,90,'∅',DATE '2024-03-14');
"""

CHANGES = {
    "original": "",
    "missing_payer": "update orders set billing_id=999 where order_id=1",
    "missing_customer": "update orders set customer_id=999 where order_id=3",
    "nullable_fk": "update orders set customer_id=null where order_id=4",
    "all_null_amounts": "update orders set total_amount=null where order_id in (3,4)",
    "zero_and_credit": "update orders set total_amount=case when order_id=1 then 0 else -total_amount end",
    "shared_country": "update customers set country='US'",
    "remove_marker": "update orders set status='literal' where status='∅'",
    "empty": "delete from orders",
}


def metric(name, expr, **kw):
    source = {} if "MEASURE(" in expr else {"source": "orders", "time_column": "orders.order_date"}
    return _m(name, measure=expr, **source, **kw).model_copy(update={"status": "approved"})


METRICS = {m.name: m for m in (
    metric("revenue", "SUM(total_amount)"), metric("purchases", "COUNT(*)"),
    metric("buyers", "COUNT(DISTINCT customer_id)"), metric("ticket", "MEASURE(revenue)/MEASURE(purchases)"),
)}


graph = shop.graph


@pytest.fixture(params=["original", "renamed", "reordered", "both"])
def roles(graph, request, monkeypatch):
    monkeypatch.setattr("pramanyx.db.connection.result_cache_tenancy", lambda: "fixture")
    return role_graph(graph, request.param)


def role_graph(graph, variant):
    g = graph.model_copy(deep=True)
    rel = g.relationships["Customer_RELATES_TO_Order"]
    props = g.entities["Order"].properties
    props["billing_id"] = props["customer_id"].model_copy(update={"name": "billing_id", "display_name": "Billing ID"})
    bill = "order_to_billing_customer" if variant in ("renamed", "both") else "bill"
    g.relationships["billing"] = rel.model_copy(update={
        "id": "billing", "verb": "billed", "api_name": "billed_orders", "reverse_api_name": bill,
        "to_col": "billing_id", "join_sql": "ecommerce.customers.customer_id = ecommerce.orders.billing_id",
    })
    if variant in ("reordered", "both"):
        g.relationships = dict(reversed(list(g.relationships.items())))
    return g, bill


def compile_ask(g, name, **ask):
    return compile_plan(METRICS[name], "m3-t", "ecommerce", g, "duckdb", overlay=[], resolve=METRICS.get, **ask)


@pytest.mark.parametrize("case", CHANGES)
def test_five_governed_queries(roles, case):
    g, bill = roles
    queries = [
        ("ticket", {"by": ["order_to_customer.country"]},
         "select country,sum(total_amount)/count(*) from orders left join customers using(customer_id) group by 1"),
        ("ticket", {"by": [bill + ".country"]},
         "select country,sum(total_amount)/count(*) from orders left join customers on billing_id=customers.customer_id group by 1"),
        ("ticket", {"by": ["status"]}, "select status,sum(total_amount)/count(*) from orders group by 1"),
        ("buyers", {"by": ["order_to_customer.country"]},
         "select country,count(distinct orders.customer_id) from orders left join customers using(customer_id) group by 1"),
        ("revenue", {"grain": "month"}, "select date_trunc('month',order_date),sum(total_amount) from orders group by 1"),
    ]
    with duckdb.connect() as db:
        db.execute(FIXTURE)
        if CHANGES[case]:
            db.execute(CHANGES[case])
        for name, ask, reference in queries:
            plan = compile_ask(g, name, **ask)
            expected = Counter(db.execute(reference).fetchall())
            assert Counter(db.execute(plan.sql).fetchall()) == expected, (name, ask)
            if ask.get("by") and "." in ask["by"][0]:
                rel = "billing" if ask["by"][0].startswith(bill + ".") else "Customer_RELATES_TO_Order"
                assert {h["relationship_id"] for h in plan.semantic_plan.explain()["links"]} == {rel}


def test_role_identity_in_filters_and_questions(roles):
    g, bill = roles
    with pytest.raises(engine.AmbiguousRole):
        compile_ask(g, "ticket", by=["Customer.country"])
    with pytest.raises(engine.AmbiguousRole):
        compile_ask(g, "ticket", filters=[{"path": "Customer.country", "value": "DE"}])
    dims = engine.dimensions(METRICS["ticket"], g, METRICS.get)
    with pytest.raises(engine.AmbiguousRole):
        dimensions_asked("Ticket by country", dims)
    assert dimensions_asked("Ticket by customer country", dims) == ["order_to_customer.country"]
    if bill == "order_to_billing_customer":
        assert dimensions_asked("Ticket by billing country", dims) == [bill + ".country"]
    plan = compile_ask(g, "ticket", by=["order_to_customer.country"],
                       filters=[{"path": bill + ".country", "op": "=", "value": "DE"}])
    with duckdb.connect() as db:
        db.execute(FIXTURE)
        assert db.execute(plan.sql).fetchall() == [("US", 40)]
    assert {h["relationship_id"] for h in plan.links} == {"billing", "Customer_RELATES_TO_Order"}


def test_restricted_role_choices_are_not_disclosed(roles):
    from pramanyx.rbac import principal_grant
    g, bill = roles
    token = principal_grant.hold(["Order"], lambda *_: {})
    try:
        assert not any(d["reach"] == "Customer.country"
                       for d in engine.dimensions(METRICS["ticket"], g, METRICS.get))
        with pytest.raises(engine.NotCompiled) as error:
            compile_ask(g, "ticket", by=["Customer.country"])
        assert bill not in str(error.value) and "order_to_customer" not in str(error.value)
    finally:
        principal_grant.release(token)


def test_governed_metric_routes_preserve_roles(graph, tmp_path, monkeypatch):
    import asyncio

    import httpx

    from pramanyx.api import app
    from pramanyx.db.registry import add_connection
    from pramanyx.mcp.client import PramanyxClient
    from pramanyx.ontology.store import save_ontology
    from pramanyx.semantic.metrics import save_metric

    path = tmp_path / "roles.duckdb"
    with duckdb.connect(str(path)) as db:
        db.execute("CREATE SCHEMA ecommerce; SET schema='ecommerce'")
        db.execute(FIXTURE)
    metrics = tmp_path / "metrics.json"
    metrics.write_text("[]")
    monkeypatch.setenv("PRAMANYX_METRICS_PATH", str(metrics))
    conn = add_connection("Role test", "duckdb", str(path))
    g, bill = role_graph(graph, "both")
    g.connection_id, g.schema_name = conn, "ecommerce"
    save_ontology(conn, "ecommerce", g.schema_fingerprint, g)
    for m in METRICS.values():
        save_metric(m.model_copy(update={"connection": conn, "schema_name": "ecommerce", "tables": ["orders"]}))
    client = PramanyxClient(base_url="http://testserver", transport=httpx.ASGITransport(app=app))
    for via, expected in [("order_to_customer", {"DE": 50, "US": 40}), (bill, {"DE": 40, "US": 50})]:
        result = asyncio.run(client.get_metric(connection=conn, schema="ecommerce", name="ticket", by=[via + ".country"]))
        assert {key: float(value) for key, value in result["rows"]} == expected
        assert {link["link"] for link in result["semantic_plan"]["links"]} == {via}
    question = "What is ticket by country?"
    held = asyncio.run(client.ask(question, conn, schema="ecommerce"))
    assert not held.get("sql") and "relationship" in held["answer"]
    prompt = asyncio.run(client.ask(question, conn, schema="ecommerce", allow_clarify=True))
    assert prompt["status"] == "needs_clarification"
    assert len(prompt["clarification"]["options"]) == 2


@pytest.mark.parametrize("reverse", [False, True])
def test_diamond_to_a_shared_customer(graph, reverse):
    g = graph.model_copy(deep=True)
    rel = g.relationships["Customer_RELATES_TO_Order"]
    customer = g.entities["Customer"]
    g.relationships = {}
    props = g.entities["Order"].properties
    props["billing_id"] = props["customer_id"].model_copy(update={"name": "billing_id"})
    for role, col in [("Buyer", "customer_id"), ("Payer", "billing_id")]:
        # Two intermediary entities, each backed by the same unique set of customer keys.
        g.entities[role] = customer.model_copy(update={"id": role, "api_name": role.lower()})
        g.relationships[role] = rel.model_copy(update={
            "id": role, "from_entity": role, "to_col": col, "reverse_api_name": role.lower()})
        g.relationships[role + "_person"] = rel.model_copy(update={
            "id": role + "_person", "to_entity": role, "to_table": "customers", "reverse_api_name": "person",
            "api_name": "as_" + role.lower(), "measured_cardinality": "1:1"})
    if reverse:
        g.relationships = dict(reversed(list(g.relationships.items())))
    with pytest.raises(engine.AmbiguousRole):
        engine.compile_metric(METRICS["ticket"], g, resolve=METRICS.get, by=["Customer.country"])
    with duckdb.connect() as db:
        db.execute(FIXTURE)
        for role, expected in [("buyer", {"DE": 50, "US": 40}), ("payer", {"DE": 40, "US": 50})]:
            c = engine.compile_metric(METRICS["ticket"], g, resolve=METRICS.get, by=[role + ".person.country"])
            assert dict(db.execute(c.sql).fetchall()) == expected


def test_two_hops_offered_and_compiled(graph):
    path = "order_item_to_order.order_to_customer.country"
    for m in (REVENUE, AVERAGE):
        assert path in {d["path"] for d in engine.dimensions(m, graph, resolve)}
        result = engine.compile_metric(m, graph, by=[path], resolve=resolve)
        assert len({h["relationship_id"] for h in result.links}) == 2


def test_missing_first_branch_and_composite_key_collisions(graph):
    metrics = {k: metric(k, "SUM(total_amount)", filters=[f"order_id = {i}"]) for i, k in enumerate("abc", 1)}
    with duckdb.connect() as db:
        db.execute(FIXTURE)
        db.execute("update orders set status=case when order_id=1 then 'old' else 'new' end")
        for order in itertools.permutations(metrics):
            m = metric("combined", "+".join(f"COALESCE(MEASURE({k}),0)" for k in order))
            plan = engine.compile_metric(m, graph, resolve=metrics.get, by=["status"])
            assert sorted(db.execute(plan.sql).fetchall()) == [("new", 60), ("old", 10)]
        db.execute("update orders set status=case order_id when 1 then 'a|b' when 2 then 'a' else '' end")
        db.execute("update orders set customer_id=order_id where order_id<=2")
        db.execute("update customers set country=case customer_id when 1 then 'c' when 2 then 'b|c' else null end")
        plan = engine.compile_metric(METRICS["ticket"], graph, resolve=METRICS.get,
                                     by=["status", "order_to_customer.country"])
        expected = db.execute("select status,country,avg(total_amount) from orders left join customers using(customer_id) group by 1,2")
        assert Counter(expected.fetchall()) == Counter(db.execute(plan.sql).fetchall())


def test_windows_use_calendar_and_only_limit_the_displayed_rows(graph):
    with duckdb.connect() as db:
        db.execute(FIXTURE)
        def rows(kind, n, **kw):
            c = engine.compile_metric(METRICS["revenue"], graph, grain="month", window={"kind": kind, "n": n}, **kw)
            return db.execute(c.sql).fetchall()
        assert [v for _, v in rows("offset", 1)] == [None, None]
        assert [v for _, v in rows("trailing", 2)] == [30, 190]
        db.execute("insert into orders values (6,1,2,15,'paid',date '2024-02-28')")
        assert [v for _, v in rows("offset", 1, start="2024-03-01")] == [15]
        assert [v for _, v in rows("trailing", 2, start="2024-03-09")] == [165]
        db.execute("create or replace table orders as select i::varchar status,date '2024-01-01' order_date,"
                   "i total_amount from range(10001) t(i)")
        assert len(rows("cumulative", 1, by=["status"], limit=5)) == 5
        result = engine.compile_metric(METRICS["ticket"], graph, resolve=METRICS.get, by=["status"], limit=5)
        assert [v for _, v in db.execute(result.sql).fetchall()] == [10000, 9999, 9998, 9997, 9996]
