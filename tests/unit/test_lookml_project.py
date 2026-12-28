"""Model-scoped proposals must follow source meaning across edits to files and directories."""
import duckdb
import pytest

from pramanyx.intake.bi_models import map_project_zip
from tests.unit.test_bi_model_imports import _zip
from tests.unit.test_metric_semantic_correctness import FIXTURE

VIEW = """view: orders {
 sql_table_name: orders ;;
 dimension: status {sql: ${TABLE}.status ;;}
 measure: amount {type: sum sql: ${TABLE}.total_amount ;;}
 measure: paid {type: count filters: [status: "paid"]}
 measure: buyers {type: count_distinct sql: ${TABLE}.customer_id ;;}
}"""


def read(files):
    sections, notes = map_project_zip(_zip(files))
    with duckdb.connect() as con:
        con.execute(FIXTURE)
        con.execute("CREATE TABLE a AS SELECT * FROM orders WHERE status='paid'")
        con.execute("CREATE TABLE b AS SELECT * FROM orders WHERE status IS NULL")
        return {m["name"]: con.execute(m["sql"]).fetchone()[0] for m in sections.get("metrics", [])}, notes


@pytest.mark.parametrize("folder", ["finance", "zfinance"])
def test_models_and_include_order(folder):
    files = {"orders.view.lkml": VIEW,
             f"{folder}/a.view.lkml": "view: +orders {sql_table_name: a ;;}",
             "b.view.lkml": "view: +orders {sql_table_name: b ;;}"}
    for model, order in [("finance", ["b", folder+"/a"]), ("marketing", [folder+"/a", "b"])]:
        files[model+".model.lkml"] = "".join(f'include: "/{v}.view"\n' for v in ["orders", *order]) + "explore: orders {}"
    result, _ = read(files)
    assert result["finance_orders_amount"] == 100 and result["marketing_orders_amount"] == 10
    assert result["finance_orders_paid"] == 2 and result["marketing_orders_paid"] == 0
    assert read(dict(reversed(list(files.items()))))[0] == result


def test_scoped_filters_and_inheritance():
    files = {"v.view.lkml": VIEW.replace("orders {", "base {").replace("sql_table_name: orders", "sql_table_name: @{source}"),
             "manifest.lkml": 'constant: source { value: "orders" }',
             "m.model.lkml": """include: "/v.view"
              view: orders { extends: [base] }
              explore: orders {sql_always_where: ${orders.status} = 'paid' ;;}"""}
    got, _ = read(files)
    assert got["orders_amount"] == 100 and got["base_amount"] == 220
    assert got["orders_buyers"] == 1 and got["orders_paid"] == 2
    files["m.model.lkml"] = 'include: "/v.view"\nexplore: base {access_filter: {field: base.status user_attribute: r}}'
    got, notes = read(files)
    assert not got and "access" in str(notes)
    files["m.model.lkml"] = 'include: "/missing.view"\nexplore: orders {}'
    got, notes = read(files)
    assert not got and "include" in str(notes)
