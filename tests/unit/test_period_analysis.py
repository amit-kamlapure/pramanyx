from datetime import date
from types import SimpleNamespace as N


from pramanyx.agent.period_analysis import Choice, choose, periods, reconcile
from pramanyx.semantic.period_operators import compile_options

MONTHS = periods("April and May 2024")


def graph():
    return N(
        schema_name="shop",
        entities={
            t: N(source_tables=[t], identity_key=k)
            for t, k in dict(
                sales="id",
                lines="line_id",
                credits="credit_id",
                events="visit_id",
                ads="id",
            ).items()
        },
        relationships={
            t: N(
                from_table=t,
                from_col=key,
                to_table=parent,
                to_col=key,
                join_confidence="declared",
            )
            for t, key, parent in [
                ("lines", "id", "sales"),
                ("credits", "line_id", "lines"),
                ("ads", "id", "sales"),
                ("events", "id", "sales"),
            ]
        },
    )


COLS = dict(
    sales=["id", "day", "amount"],
    lines=["line_id", "id", "units", "price", "cost"],
    credits=["line_id", "credit_id", "paid", "amount"],
    events=["visit_id", "id", "converted", "day"],
    ads=["id", "campaign_id"],
)


def metric(sql, **kwargs):
    return N(
        **{
            **dict(
                status="approved",
                time_kind="flow",
                unit="EUR",
                label="measure",
                sql=sql,
                window=None,
                filters=[],
                until_column=None,
                time_column="sales.day",
                settles_after_days=None,
            ),
            **kwargs,
        }
    )


def result(op, rows):
    return dict(
        result_id="abc",
        columns=list(op.columns),
        row_count=len(rows),
        rows=[[l, *r] for l, r in zip(op.calendar.labels, rows)],
    )


def test_quarterly_and_semantic_selection():
    cal = periods("Q1–Q3 2025")
    assert cal == periods("2025 Q1, Q2 and Q3")
    assert cal.starts[-1] == date(2025, 7, 1)
    assert not periods("Q4 2025 vs Q1 2026")
    m = metric("SELECT SUM(amount) FROM sales")
    ops = compile_options([m], graph(), "shop", COLS, cal)
    assert len(ops) == 1 and "2025-10-01" in ops[0].sql
    for index, restricted in [(1, False), (1, True), (0, False), (9, False)]:
        provider = N(
            complete=lambda **kw: Choice(operation=index, restricted=restricted)
        )
        assert bool(choose("question", ops, "shop", provider)) == (
            index == 1 and not restricted
        )
    r = result(ops[0], [[5], [10], [3]])
    assert "€7.00" in reconcile(ops[0], r)[1]
    for error in [
        dict(truncated=True),
        dict(caveats=["unconfirmed"]),
        dict(rows=r["rows"][::-1]),
        dict(row_count=4),
    ]:
        assert not reconcile(ops[0], {**r, **error})
    m.status = "draft"
    assert not compile_options([m], graph(), "shop", COLS, cal)


def test_refunds_are_aggregated_once_and_require_a_declared_join():
    m = metric(
        "SELECT SUM(l.units*l.price)-COALESCE(SUM(CASE WHEN c.paid IS NOT NULL THEN c.amount ELSE 0 END),0) FROM sales s JOIN lines l ON s.id=l.id LEFT JOIN credits c ON c.line_id=l.line_id WHERE s.id>0",
        time_kind="cohort",
        outcome_column="credits.paid",
    )
    (op,) = compile_options([m], graph(), "shop", COLS, MONTHS)
    assert "GROUP BY c.line_id" in op.sql and "s.id > 0" in op.sql
    assert reconcile(op, result(op, [["30", "10", "20"], ["15", "5", "10"]]))
    for row in [[30, 10, 30], [30, 10, None]]:
        assert not reconcile(op, result(op, [row, [15, 5, 10]]))
    g = graph()
    g.relationships["credits"].join_confidence = "inferred"
    assert not compile_options([m], g, "shop", COLS, MONTHS)
    assert not compile_options([m], graph(), "different", COLS, MONTHS)


def test_coverage_does_not_invent_a_denominator():
    m = metric(
        "SELECT SUM(CASE WHEN converted THEN 1 ELSE 0 END)*1.0/NULLIF(COUNT(*),0) FROM events",
        unit="ratio",
        time_column="events.day",
    )
    op = next(
        o
        for o in compile_options([m], graph(), "shop", COLS, MONTHS)
        if o.key == "campaign_id"
    )
    assert "EXISTS" in op.sql and "tags.id = events.id" in op.sql
    assert reconcile(op, result(op, [[100, 10, 0.1, 10, 0], [100, 20, 0.2, 20, 0]]))
    assert not reconcile(
        op, result(op, [[100, 10, 0.1, 10, 90], [100, 20, 0.2, 20, 80]])
    )


def test_spread_needs_both_approved_formulas():
    join = " FROM lines l JOIN sales s ON l.id=s.id"
    profit = metric("SELECT SUM(l.units*(l.price-l.cost))" + join)
    ratio = metric(
        "SELECT (SUM(l.price*l.units)-SUM(l.cost*l.units))/NULLIF(SUM(l.price*l.units),0)*100"
        + join,
        unit="percent",
    )
    assert not compile_options([profit], graph(), "shop", COLS, MONTHS)
    (op,) = compile_options([profit, ratio], graph(), "shop", COLS, MONTHS)
    rows = [[10, 100, 50, 50, 50], [20, 200, 120, 80, 40]]
    assert "rose by €30.00" in reconcile(op, result(op, rows))[0]
    rows[1][4] = 45
    assert not reconcile(op, result(op, rows))


def test_planned_periods_reach_chat_with_one_call_and_real_rows(
    monkeypatch, tmp_path, faux_llm
):
    import duckdb
    from pramanyx.agent import analyst
    from pramanyx.db.connection import DuckDBConnection
    from pramanyx.semantic.metrics import MetricDefinition

    path = str(tmp_path / "periods.duckdb")
    with duckdb.connect(path) as db:
        db.execute("create schema shop")
        db.execute("create table shop.sales(day date, amount decimal(12,2))")
        db.execute(
            "insert into shop.sales values ('2024-01-01',5), ('2024-03-31',5), ('2024-04-01',24), ('2024-07-31',30), ('2024-10-01',500)"
        )
    conn = DuckDBConnection(path)
    monkeypatch.setattr(conn, "dialect", "postgres")
    g = graph()
    g.connection_id = "sample"
    scope = N(
        open=lambda: conn, connection_id="sample", eff_schema="shop", schema_context=""
    )
    spec = MetricDefinition(
        name="bookings",
        label="Bookings",
        unit="EUR",
        status="approved",
        time_kind="flow",
        time_column="sales.day",
        tables=["sales"],
        sql="SELECT SUM(amount) FROM sales",
    )
    monkeypatch.setattr("pramanyx.semantic.metrics.list_metrics", lambda **kw: [spec])
    monkeypatch.setattr("pramanyx.agent.framing.served_graph", lambda *a: g)
    monkeypatch.setattr(
        "pramanyx.agent.framing.resolve_frame",
        lambda *a, **kw: N(rules=[], moments=[], candidates=lambda: []),
    )
    monkeypatch.setattr(
        "pramanyx.canvas.scope.resolve_execution_scope", lambda *a, **kw: scope
    )
    monkeypatch.setattr(
        "pramanyx.routers._shared.get_schema_cached",
        lambda *a, **kw: (
            "TABLE: shop.sales  (5 rows)\n  day  date\n  amount  numeric\n"
        ),
    )
    statements = []

    def query(cid, args, **kw):
        statements.append(args["sql"])
        with duckdb.connect(path, read_only=True) as db:
            cur = db.execute(args["sql"])
            rows = cur.fetchall()
            return dict(
                columns=[c[0] for c in cur.description], rows=rows, row_count=len(rows)
            )

    monkeypatch.setattr("pramanyx.agent.converse_tools.run_sql", query)
    faux_llm.set_responses(['{"operation":1,"restricted":false}'])
    try:
        answer = analyst.run_analyst(
            "sample", "Trace bookings across Q1–Q3 2024", persist=False
        )
        assert len(statements) == 1 and len(faux_llm.calls()) == 1
        assert answer.checked_comparison and "€20.00" in answer.report["headline"]
        assert "€14.00" in answer.report["executive_summary"]
        assert (
            answer.report["exhibits"][0]["finding_id"]
            == answer.report["phases"][0]["findings"][0]["finding_id"]
        )
    finally:
        conn.close()


def test_keyed_metric_is_a_binding_and_process_alternatives_reach_selector(monkeypatch):
    from pramanyx.agent import period_analysis as plan

    g = graph()
    g.connection_id = "warehouse"
    spec = metric("SELECT SUM(amount) FROM sales")
    target = N(kind="metric", label=spec.label)
    frame = N(
        rules=[],
        moments=[N(process_label="Example", stage="received", timestamp="received_at")],
        candidates=lambda: [target, N(kind="promise", label="Processing time")],
    )
    monkeypatch.setattr("pramanyx.agent.framing.served_graph", lambda *a: g)
    monkeypatch.setattr("pramanyx.agent.framing.resolve_frame", lambda *a, **kw: frame)
    monkeypatch.setattr("pramanyx.semantic.metrics.list_metrics", lambda **kw: [spec])
    menu = []
    monkeypatch.setattr(
        plan,
        "choose",
        lambda question, options, scope, alternatives: menu.append(
            (options, alternatives)
        ),
    )

    def select():
        plan.plan(
            "Measure for Q1–Q3 2024",
            "warehouse",
            "shop",
            "TABLE: shop.sales  (5 rows)\n  day  date\n  amount  numeric\n",
            "postgres",
        )
        return menu[-1]

    ops, alt = select()
    assert len(ops) == 1 and alt == [
        "Example / received by received_at",
        "Processing time",
    ]
    target.label = "Other measure"
    assert not select()[0]


def test_two_refunds_on_one_line_do_not_repeat_sale_or_reinclude_excluded_orders():
    import duckdb

    m = metric(
        "SELECT SUM(l.units*l.price)-COALESCE(SUM(CASE WHEN c.paid IS NOT NULL THEN c.amount ELSE 0 END),0) FROM sales s JOIN lines l ON s.id=l.id LEFT JOIN credits c ON c.line_id=l.line_id WHERE s.id>0",
        time_kind="cohort",
        outcome_column="credits.paid",
    )
    (op,) = compile_options([m], graph(), "shop", COLS, MONTHS)
    with duckdb.connect() as db:
        db.execute("CREATE SCHEMA shop")
        db.execute("CREATE TABLE shop.sales(id int,day date)")
        db.execute(
            "INSERT INTO shop.sales VALUES(0,'2024-04-01'), (1,'2024-04-02'),(2,'2024-05-15')"
        )
        db.execute("CREATE TABLE shop.lines(id int,line_id int,units int, price int)")
        db.execute(
            "INSERT INTO shop.lines VALUES(0,100,4,200),(1,101,2,75),(2,102,1,50)"
        )
        db.execute("CREATE TABLE shop.credits(line_id int,paid date,amount int)")
        db.execute(
            "INSERT INTO shop.credits VALUES(101,'2024-04-20',35),(101,'2024-05-01',15),(102,NULL,7)"
        )
        assert db.execute(op.sql).fetchall() == [
            ("April 2024", 150, 50, 100),
            ("May 2024", 50, 0, 50),
        ]

        cursor = db.execute(op.sql)
        rows = [[str(v) for v in r] for r in cursor.fetchall()]
        converted = dict(
            result_id="id",
            rows=rows,
            row_count=len(rows),
            columns=[c[0] for c in cursor.description],
        )
        assert reconcile(op, converted)
        db.execute("INSERT INTO shop.lines VALUES (1,101,2,75)")
        bad = db.execute(op.sql).fetchall()
        assert len(bad) == 1 and not reconcile(
            op, dict(converted, rows=bad, row_count=len(bad))
        )
