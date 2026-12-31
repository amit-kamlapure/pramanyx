"""Executable checks for compact, guarded grouped calculations."""
from decimal import Decimal

import duckdb
import pytest

from pramanyx.agent.adjusted_amounts import breakdown_tool, compile_sql


SPEC = dict(facts="demo.bills", key="bill_key", group_by="region", day="issued", gross="fee_usd",
            deductions="demo.credits", event_key="credit_id", event_day="credited", amount="credit_usd",
            start="2024-01-01", end="2024-02-29", days=2, split="")


@pytest.fixture
def tables():
    with duckdb.connect() as conn:
        conn.execute("""
            CREATE SCHEMA demo;
            CREATE TABLE demo.bills(bill_key INT, region VARCHAR, issued DATE, fee_usd DECIMAL(15,2));
            CREATE TABLE demo.credits(bill_key INT, credit_id INT, credited DATE, credit_usd DECIMAL(15,2));
            INSERT INTO demo.bills VALUES
              (1,'a','2024-01-01',40),(2,'a','2024-02-01',11),(3,'a','2024-02-29',21),
              (4,'b','2024-01-31',100),(5,'b','2024-02-28',0),(6,'c','2024-03-01',99);
            INSERT INTO demo.credits VALUES
              (1,1,'2024-01-01',2),(1,2,'2024-01-03',3),(1,3,'2024-01-04',100),
              (2,4,'2024-01-31',200),(3,5,'2024-03-02',1),(6,6,'2024-03-01',88);
        """)
        yield conn, {t: [r[:2] for r in conn.execute(f"DESCRIBE {t}").fetchall()]
                     for t in ("demo.bills", "demo.credits")}


def test_executable_breakdown_and_receipt(tables):
    conn, sources = tables
    calls = []

    def execute(args):
        calls.append(args)
        return {"rows": conn.execute(args["sql"]).fetchall(), "result_id": "receipt"}

    tool = breakdown_tool(sources, "duckdb", execute)
    result = tool.run(SPEC)
    assert result["result_id"] == "receipt" and len(calls) == 1
    a = {r[0]: r[1:] for r in result["rows"]}
    assert a["a"][:4] == (3, 72, 6, 66)
    assert a["b"][:4] == (2, 100, 0, 100)
    assert a["Total"][:4] == (5, 172, 6, 166)
    assert a["Total"][-4:] == (0, 0, 0, 0)
    assert tool.run(dict(SPEC, days=0))["rows"][-1][3] == 2


def test_effects_reconcile_before_rounding(tables):
    conn, sources = tables
    query = compile_sql(sources, dict(SPEC, split="2024-02-01"))
    a = {r[0]: r[1:] for r in conn.execute(query).fetchall()}
    assert a["a"][:4] == (1, 2, 35, 31)
    assert a["a"][4:7] == (25.25, -29.25, -4)
    assert a["b"][4:7] == (0, -100, -100)
    assert a["Total"][-4:] == (Decimal("-104.00"), 0, 0, 0)


def test_missing_period_is_a_separate_contribution(tables):
    conn, sources = tables
    conn.execute("UPDATE demo.bills SET region='new', fee_usd=80 WHERE bill_key=5")
    query = compile_sql(sources, dict(SPEC, split="2024-02-01"))
    rows = {r[0]: r[1:] for r in conn.execute(query).fetchall()}
    assert rows["new"][:8] == (0, 1, 0, 80, None, None, 80, 80)
    assert rows["b"][:8] == (1, 0, 100, 0, None, None, -100, -100)
    assert rows["Total"][4:] == (25.25, -29.25, -24, -20, 0, 0)


def test_two_cutoffs_one_population_inclusive_and_weighted(tables):
    conn, sources = tables
    query = compile_sql(sources, dict(SPEC, earlier_days=0))
    rows = {r[0]: r[1:] for r in conn.execute(query).fetchall()}
    assert rows["a"][:7] == (3, 70/3, 22, 4/3, 4, 2, 2)
    assert rows["b"][:7] == (2, 50, 50, 0, 0, 1, 1)
    assert rows["b"][-2:] == pytest.approx((50 - 70/3, 28))
    assert rows["Total"] == (5, 34, 33.2, 0.8, 4, None, None, 0, 0, None, None)


@pytest.mark.parametrize("params", [{}, {"earlier_days": 1}, {"split": "2024-02-01"}])
def test_reuse_hint_only_on_complete_reconciled_results(tables, params):
    conn, sources = tables
    spec = dict(SPEC, **params)
    cursor = conn.execute(compile_sql(sources, spec))
    columns = [c[0] for c in cursor.description]
    rows = [list(r) for r in cursor.fetchall()]
    result = dict(columns=columns, rows=rows, result_id="r", row_count=len(rows))
    tool = breakdown_tool(sources, "duckdb", lambda a: result.copy())
    assert "calculation_check" in tool.run(spec)
    for field, value in [("truncated", True), ("caveats", ["check grain"]), ("row_count", 20)]:
        result[field] = value
        assert "calculation_check" not in tool.run(spec)
        result.pop(field)
    result["row_count"] = len(rows)
    for value in [1, None, "NULL"]:
        rows[-1][next(i for i,c in enumerate(columns) if "reconciliation_delta" in c)] = value
        assert "calculation_check" not in tool.run(spec)


def test_ranks_use_unrounded_means_and_allow_ties(tables):
    conn, sources = tables
    conn.execute("DELETE FROM demo.credits")
    conn.execute("UPDATE demo.bills SET fee_usd=10")
    conn.execute("INSERT INTO demo.credits VALUES (1,1,'2024-01-02',0.01)")
    rows = conn.execute(compile_sql(sources, dict(SPEC, earlier_days=0))).fetchall()
    assert [(r[0], r[6], r[7]) for r in rows[:-1]] == [("b", 1, 1), ("a", 1, 2)]


@pytest.mark.parametrize("change", [
    {"split": "2024-01-01"}, {"start": "2024-03-02"}, {"days": -1}, {"days": True},
    {"days": "2"}, {"event_day": "issued"}, {"facts": "other.bills"}, {"group_by": "made_up"},
    {"gross": "fee_usd + 0"}, {"amount": "credit_id"}, {"key": "region"}, {"extra": "unknown"},
    {"earlier_days": True}, {"earlier_days": None}, {"earlier_days": -1}, {"earlier_days": 2},
    {"earlier_days": 1, "split": "2024-02-01"},
])
def test_invalid_bindings_never_call_executor(tables, change):
    tool = breakdown_tool(tables[1], "duckdb", lambda a: pytest.fail("unexpected execution"))
    assert tool.run(dict(SPEC, **change))["next_tool"] == "run_sql"


@pytest.mark.parametrize("update", [
    "UPDATE demo.bills SET fee_usd=NULL WHERE bill_key=1",
    "UPDATE demo.bills SET region='Total' WHERE bill_key=1",
    "UPDATE demo.credits SET credit_usd=NULL WHERE credit_id=1",
    "INSERT INTO demo.bills SELECT * FROM demo.bills WHERE bill_key=3",
    "INSERT INTO demo.credits SELECT * FROM demo.credits WHERE credit_id=2",
    "DELETE FROM demo.bills WHERE issued<'2024-02-01'",
])
def test_bad_grain_or_undefined_mean_requires_investigation(tables, update):
    conn, sources = tables
    conn.execute(update)
    tool = breakdown_tool(sources, "duckdb", lambda a: {"rows": conn.execute(a["sql"]).fetchall()})
    assert "error" in tool.run(dict(SPEC, split="2024-02-01"))


def test_scope_and_dialect(tables):
    _, sources = tables
    assert breakdown_tool(sources, "bigquery", None) is None
    assert breakdown_tool({}, "duckdb", None) is None
    sources["demo.credits"] = [x for x in sources["demo.credits"] if x[0] != "bill_key"]
    assert breakdown_tool(sources, "duckdb", None) is None


def test_half_cents_and_fractional_totals(tables):
    conn, sources = tables
    conn.execute("DELETE FROM demo.credits")
    conn.execute("DELETE FROM demo.bills")
    for region, k in (("North", 0), ("South", 3)):
        conn.execute("""INSERT INTO demo.bills VALUES
           (?, ?, '2024-01-03', 1.00), (?, ?, '2024-02-04', 1.00), (?, ?, '2024-02-05', 1.01)""",
                     [k, region, k+1, region, k+2, region])
    query = compile_sql(sources, dict(SPEC, split="2024-02-01"))
    rows = conn.execute(query).fetchall()
    # Each group's value effect is 0.0075. Add before rounding.
    assert rows[0][6] == Decimal("0.01")
    assert rows[-1][5:8] == (Decimal("2.01"), Decimal("0.02"), Decimal("2.02"))
    assert rows[-1][-2:] == (0, 0)
