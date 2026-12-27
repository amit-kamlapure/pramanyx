"""45 historical checks at two sizes, PLUS independent previous-month checks."""

import datetime
from unittest.mock import patch

import duckdb
import pytest

from tests.unit.test_metric_views_m3 import _m, graph as fixture_graph
from pramanyx.semantic.execution_plan import compile_plan


@pytest.fixture(
    scope="module",
    params=[(False, False), (True, False), (False, True), (True, True)],
    ids=["base", "renamed", "reordered", "both"],
)
def plans(request):
    rename, reorder = request.param
    g = fixture_graph.__wrapped__()
    rel = g.relationships["Customer_RELATES_TO_Order"]
    props = g.entities["Order"].properties
    props["billing_id"] = props["customer_id"].model_copy(
        update={"name": "billing_id", "display_name": "Billing ID"}
    )
    g.relationships["billing"] = rel.model_copy(
        update={
            "id": "billing",
            "verb": "billed",
            "api_name": "billed_orders",
            "reverse_api_name": ("order_to_billing_customer" if rename else "bill"),
            "to_col": "billing_id",
            "join_sql": "ecommerce.customers.customer_id = ecommerce.orders.billing_id",
            "cardinality_note": "Synthetic billing relationship",
        }
    )
    if reorder:
        g.relationships = dict(reversed(list(g.relationships.items())))

    def m(name, expr):
        return _m(
            name,
            measure=expr,
            **(
                {}
                if name == "ticket"
                else dict(source="orders", time_column="orders.order_date")
            ),
        ).model_copy(update={"status": "approved"})

    metrics = {
        k: m(k, v)
        for k, v in dict(
            revenue="SUM(total_amount)",
            purchases="COUNT(*)",
            buyers="COUNT(DISTINCT customer_id)",
            ticket="MEASURE(revenue)/MEASURE(purchases)",
        ).items()
    }
    out = {}
    with patch("pramanyx.db.connection.result_cache_tenancy", return_value="fixture"):
        for key, dim, measure in [
            ("customer", "order_to_customer.country", "ticket"),
            (
                "billing",
                g.relationships["billing"].reverse_api_name + ".country",
                "ticket",
            ),
            ("status", "status", "ticket"),
            ("distinct", "order_to_customer.country", "buyers"),
            ("month", None, "revenue"),
            ("prior", None, "revenue"),
        ]:
            kw = dict(by=[dim]) if dim else dict(grain="month")
            if key == "prior":
                kw["window"] = dict(kind="offset", n=1)
            out[key] = compile_plan(
                metrics[measure],
                "m3-t",
                "ecommerce",
                g,
                "duckdb",
                overlay=[],
                resolve=metrics.get,
                **kw,
            ).sql
    return out


FIXTURE = """CREATE TABLE customers(customer_id INT, country VARCHAR);
INSERT INTO customers VALUES (1,'US'),(2,'DE'),(3,'US');
CREATE TABLE orders(order_id INT, customer_id INT, billing_id INT, total_amount INT, status VARCHAR, order_date DATE);
INSERT INTO orders VALUES
 (1,1,2,10,NULL,DATE '2024-01-05'),
 (2,1,2,20,'∅',DATE '2024-01-21'),
 (3,2,1,40,'paid',DATE '2024-03-07'),
 (4,2,1,60,'paid',DATE '2024-03-09'),
 (5,3,2,90,'∅',DATE '2024-03-14');
"""
REFERENCE = {
    "customer": "select country,sum(total_amount)/count(*) from orders o left join customers c on o.customer_id=c.customer_id group by 1",
    "billing": "select country,sum(total_amount)/count(*) from orders o left join customers c on o.billing_id=c.customer_id group by 1",
    "distinct": "select country,count(distinct o.customer_id) from orders o left join customers c on o.customer_id=c.customer_id group by 1",
    "status": "select status,sum(total_amount)/count(*) from orders group by 1",
    "month": "select date_trunc('month',order_date),sum(total_amount) from orders group by 1",
}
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


@pytest.mark.parametrize("scale", [False, True], ids=["5", "500k"])
def test_planner_45(plans, scale):
    assert len(REFERENCE) * len(CHANGES) == 45
    for case, change in CHANGES.items():
        with duckdb.connect(":memory:") as db:
            db.execute(FIXTURE)
            if change:
                db.execute(change)
            if scale:
                db.execute("set threads=1")
                db.execute("set timezone='UTC'")
                db.execute(
                    "create or replace table orders as select (i*5+order_id)::int order_id,customer_id,"
                    "billing_id,total_amount+(i%11)::int total_amount,status,order_date "
                    "from orders cross join range(100000) t(i)"
                )

            def rows(sql):
                return sorted(
                    [
                        (
                            None if k is None else str(k).split(" 00:00")[0],
                            None if v is None else round(float(v), 7),
                        )
                        for k, v in db.execute(sql).fetchall()
                    ],
                    key=repr,
                )

            for name, ref in REFERENCE.items():
                assert rows(plans[name]) == rows(ref), (case, name, scale)


examples = {
    "missing February": [("2024-01-05", 10), ("2024-03-08", 40)],
    "adjacent months": [
        ("2024-01-05", 10),
        ("2024-01-25", 20),
        ("2024-02-29", 40),
        ("2024-03-01", 50),
    ],
    "year crossing": [("2023-12-31", 17), ("2024-01-01", 30)],
    "refund and zero": [("2024-03-20", -4), ("2024-04-16", 0), ("2024-05-16", 8)],
    "null date and amount": [(None, 100), ("2024-04-07", None), ("2024-05-01", 5)],
    "empty": [],
}


@pytest.mark.parametrize("records", list(examples.values()), ids=list(examples))
def test_prior_calendar_month(plans, records):
    with duckdb.connect(":memory:") as db:
        db.execute("create table orders(order_date date,total_amount integer)")
        if records:
            db.executemany("insert into orders values (?,?)", records)
        groups = {}
        for d, v in records:
            if d:
                key = datetime.date.fromisoformat(d).replace(day=1)
                groups.setdefault(key, [])
                if v is not None:
                    groups[key].append(v)

        def previous(first):
            values = groups.get((first - datetime.timedelta(days=1)).replace(day=1), [])
            return sum(values) if values else None

        expected = [(str(k), previous(k)) for k in sorted(groups)]

        assert (
            sorted((str(d)[:10], v) for d, v in db.execute(plans["prior"]).fetchall())
            == expected
        )
