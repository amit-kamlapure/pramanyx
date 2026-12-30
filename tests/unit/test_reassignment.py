"""Two alternative allocations of one portfolio, verified independently of the model."""
from decimal import Decimal

import duckdb
import pytest

from pramanyx.agent.reassignment import breakdown_tool, compile_sql

SPEC = dict(facts="shop.bills", key="id", day="issued", gross="cost_usd",
            deductions="shop.credits", event_key="event_id", event_day="posted", amount="credit_usd",
            start="2024-02-01", end="2024-02-29", days=2,
            assignments="shop.teams", origin="opening", destination="closing")


@pytest.fixture
def tables():
    with duckdb.connect() as db:
        db.execute("""
        CREATE SCHEMA shop;
        CREATE TABLE shop.bills(id INT, issued DATE, cost_usd DECIMAL(12,2));
        CREATE TABLE shop.credits(id INT, event_id INT, posted DATE, credit_usd DECIMAL(12,2));
        CREATE TABLE shop.teams(id INT, opening VARCHAR, closing VARCHAR);
        INSERT INTO shop.bills VALUES (1,'2024-02-29',40.01),(2,'2024-02-01',12),(3,'2024-02-22',80),
          (4,'2024-02-22',100),(5,'2024-02-22',90),(6,'2024-03-01',72),(7,'2024-02-24',10);
        INSERT INTO shop.credits VALUES (1,10,'2024-02-29',1),(1,11,'2024-03-02',2),
          (1,12,'2024-03-03',50),(1,13,'2024-02-28',75),(3,14,'2024-02-23',3);
        INSERT INTO shop.teams VALUES (1,'A','B'), (2,'B','B'), (3,'C','A'),
          (4,'A',NULL),(5,' ','A'),(6,'D','A');
        """)
        yield db, {t: [r[:2] for r in db.execute(f"describe {t}").fetchall()]
                   for t in ("shop.bills", "shop.credits", "shop.teams")}


def test_single_guarded_call_conserves_each_flow(tables):
    db, sources = tables
    calls = []

    def run(args):
        calls.append(args)
        rows = db.execute(args["sql"]).fetchall()
        return dict(rows=rows, columns=[c[0] for c in db.description], row_count=len(rows), result_id="receipt")

    tool = breakdown_tool(sources, "duckdb", run)
    r = tool.run(SPEC)
    assert "calculation_check" in r and r["result_id"] == "receipt" and len(calls) == 1
    rows = {r[0]: r[1:] for r in r["rows"]}
    assert set(rows) == {"A","B","C","Total"}
    assert rows["A"][:5] == (Decimal("37.01"),77,77,Decimal("37.01"),Decimal("39.99"))
    assert rows["B"][:5] == (12,Decimal("49.01"),Decimal("37.01"),0,Decimal("37.01"))
    assert rows["C"][:5] == (77,0,0,77,-77)
    total = rows["Total"]
    assert total[:10] == (Decimal("126.01"),)*2 + (Decimal("114.01"),)*2 + (0,2,2,0,3,2)
    assert total[10] == pytest.approx(100*114.01/126.01)
    assert total[11] == pytest.approx(200/3)
    assert total[12:] == (0,)*5
    assert tool.run(dict(SPEC, days=0))["rows"][-1][1] == Decimal("131.01")


@pytest.mark.parametrize("change", [
    "insert into shop.teams values (1,'A',NULL)",
    "insert into shop.bills select * from shop.bills where id=1",
    "insert into shop.credits select * from shop.credits where event_id=11",
    "update shop.credits set credit_usd=NULL where event_id=11",
    "update shop.bills set cost_usd=NULL where id=3",
    "update shop.teams set closing=' TOTAL '",
    "update shop.teams set opening=NULL",
    "insert into shop.bills select i,'2024-02-02',1 from range(10,31) t(i); "
    "insert into shop.teams select i,'A',i::varchar from range(10,31) t(i)",
])
def test_no_partial_result(tables, change):
    db, sources = tables
    db.execute(change)
    tool = breakdown_tool(sources, "duckdb", lambda args: dict(rows=db.execute(args["sql"]).fetchall()))
    assert tool.run(SPEC)["next_tool"] == "run_sql"


def test_zero_denominator_and_no_transfers(tables):
    db, sources = tables
    db.execute("delete from shop.credits; update shop.bills set cost_usd=0; update shop.teams set closing=opening")
    total = db.execute(compile_sql(sources, SPEC)).fetchall()[-1]
    assert total[1:6] == (0,)*5 and total[10:12] == (0, None)


def test_only_authorized_fields_and_supported_requests(tables):
    _, sources = tables
    assert breakdown_tool(sources, "postgres", None) is None
    assert breakdown_tool(dict(sources, extra=[]), "duckdb", None) is None
    assert breakdown_tool(sources | {"shop.teams": [("id","VARCHAR")]}, "duckdb", None) is None
    tool = breakdown_tool(sources, "duckdb", lambda _: pytest.fail("must not run"))
    for bad in ({"origin":"closing"}, {"destination":"secret"}, {"origin":"id"}, {"days":True},
                {"days":-1}, {"end":"2023-03-01"}, {"assignments":"hidden"}, {"filter":"x"},
                {"gross":"cost_usd + 1"}, {"event_day":"issued"}):
        assert tool.run(SPEC | bad)["next_tool"] == "run_sql"
    for issue in ({"truncated":True}, {"caveats":["warning"]}, {"result_id":None}, {}):
        r = dict(rows=[["Total",1]], row_count=1, columns=["category","net_reconciliation_delta"], result_id="id")
        tool = breakdown_tool(sources, "duckdb", lambda _: r | issue)
        assert "calculation_check" not in tool.run(SPEC)


def test_roles_follow_bindings_and_comparison_uses_measured_totals(tables):
    from pramanyx.answer.scale import scale_sentence

    db, sources = tables
    # Different entity, currency and grouping from the customer walkthrough.
    db.execute("ALTER TABLE shop.teams RENAME COLUMN opening TO starting_team")
    db.execute("ALTER TABLE shop.teams RENAME COLUMN closing TO ending_team")
    sources["shop.teams"] = [r[:2] for r in db.execute("describe shop.teams").fetchall()]
    for a, b in [("starting", "ending"), ("ending", "starting")]:
        rows = db.execute(compile_sql(sources, SPEC | dict(origin=a+"_team", destination=b+"_team"))).fetchall()
        cols = [c[0] for c in db.description]
        assert cols[:3] == ["team", a+"_retained_usd", b+"_retained_usd"]
        line = scale_sentence("", cols, rows)
        assert "changed team" in line and "higher" in line and f"${Decimal('114.01') / 2:.2f}" in line and "$12.00" in line
        assert not scale_sentence("table only", cols, rows)
        assert not scale_sentence("", cols, rows, line)
        assert not scale_sentence("", cols, rows[1:])
        assert not scale_sentence("", cols, rows[:-1])
        for index, bad in [(5, 7), (11, 0), (12, 62), (9, 2), (10, 0), (14, "NULL"), (17, 1)]:
            total = list(rows[-1])
            total[index] = bad
            assert not scale_sentence("", cols, rows[:-1]+[total])


def test_lower_mean_and_equal_means(tables):
    from pramanyx.answer.scale import scale_sentence

    db, sources = tables
    db.execute("UPDATE shop.bills SET cost_usd=200 WHERE id=2")
    sql = compile_sql(sources, SPEC)
    rows = db.execute(sql).fetchall()
    cols = [c[0] for c in db.description]
    assert cols[:3] == ["category", "opening_retained_usd", "closing_retained_usd"]
    assert "lower" in scale_sentence("", cols, rows)
    db.execute("delete from shop.credits; update shop.bills set cost_usd=100")
    assert not scale_sentence("", cols, db.execute(sql).fetchall())


def test_report_explains_only_visible_reconciled_shares_in_place(tables):
    from pramanyx.answer.scale import summary_with_scale

    db, sources = tables
    rows = db.execute(compile_sql(sources, SPEC)).fetchall()
    finding = {"finding_id": "r", "columns": [c[0] for c in db.description], "rows": rows}
    parts = ["The leading group changed.", f"{rows[-1][11]:.2f}% of value and {rows[-1][12]:.2f}% of records moved.",
             "The amounts reconcile."]
    report = {"phases": [{"findings": [finding]}], "exhibits": [{"finding_id": "r"}],
              "executive_summary": "\n\n".join(parts)}
    result = summary_with_scale("", report)
    first, middle, last = result.split("\n\n")
    assert (first, last) == (parts[0], parts[2])
    assert middle.startswith(parts[1]) and "$12.00" in middle
    assert summary_with_scale("", report | {"executive_summary": result}) is None
    assert summary_with_scale("", report | {"exhibits": []}) is None
    # A difference between two periods cannot inherit one period's denominator.
    multi = dict(report, phases=[{"findings": [finding, dict(finding, finding_id="other")]}],
                 exhibits=[{"finding_id": "other"}, {"finding_id": "r"}],
                 executive_summary="The largest change was in the second period.")
    assert summary_with_scale("", multi) is None
    assert summary_with_scale("no commentary", report) is None
    finding["trust_caveat"] = "provisional"
    assert summary_with_scale("", report) is None


def test_requested_averages_share_one_population_and_receipt(tables):
    from pramanyx.answer.scale import scale_sentence

    db, sources = tables
    calls = []

    def run(args):
        calls.append(args)
        rows = db.execute(args["sql"]).fetchall()
        return dict(rows=rows, columns=[c[0] for c in db.description], row_count=len(rows), result_id="receipt")

    tool = breakdown_tool(sources, "duckdb", run, question="Compare average amounts by assignment.")
    result = tool.run(SPEC)
    assert len(calls) == 1 and "calculation_check" in result
    rows, cols = result["rows"], result["columns"]
    assert rows[-1][18:22] == (57.005, 12, 1, 12)
    assert rows[-1][22] == pytest.approx(100*(114.01/126.01 - 2/3))
    assert rows[-1][23:] == (Decimal("132.01"), 6, 0)
    assert "higher" in scale_sentence("", cols, rows)
    for idx in range(18, 26):
        changed = list(rows[-1])
        changed[idx] += 1
        assert not scale_sentence("", cols, rows[:-1]+[changed])
    db.execute("UPDATE shop.teams SET closing = opening WHERE id IN (1,2,3)")
    total = tool.run(SPEC)["rows"][-1]
    assert total[18] is None and total[19] == pytest.approx(126.01/3)
    db.execute("UPDATE shop.teams SET closing = 'Other' WHERE id IN (1,2,3)")
    total = tool.run(SPEC)["rows"][-1]
    assert total[18] == pytest.approx(126.01/3) and total[19] is None
    db.execute("DELETE FROM shop.credits; UPDATE shop.bills SET cost_usd=0")
    total = tool.run(SPEC)["rows"][-1]
    assert total[11] is None and total[22] is None


def test_receipt_requires_exact_scope_and_one_verified_result(tables):
    from pramanyx.agent.checked_summary import AllocationReceipt, with_report_fields
    from pramanyx.agent.tool_loop import LoopStep, ToolSpec

    db, sources = tables
    warnings = {}

    def run(args):
        rows = db.execute(args["sql"]).fetchall()
        return dict(rows=rows, columns=[c[0] for c in db.description], row_count=len(rows),
                    result_id="bills", **warnings)

    receipt = AllocationReceipt(SPEC)
    tool = receipt.observe(breakdown_tool(sources, "duckdb", run))
    finish = ToolSpec("conclude", "", {"properties": {}, "required": []}, run, concludes=True)
    enriched = with_report_fields(finish)
    assert enriched.concludes and enriched.run is run
    assert "report_detail" in enriched.parameters["required"]
    assert finish.parameters == {"properties": {}, "required": []}
    detail = {"basis": "The flows balance."}
    steps = [LoopStep(tool.name, SPEC, True), LoopStep("conclude", {"report_detail": detail}, True)]
    cited = {"exhibits": [{"finding_id": "bills"}]}
    assert not receipt.draft(steps, cited)
    tool.run(SPEC)
    assert receipt.draft(steps, cited) == detail
    assert not receipt.draft(steps, {"exhibits": [{"finding_id": "other"}]})
    assert not receipt.draft(steps + [steps[0]], cited)
    steps[1].refused = True
    assert not receipt.draft(steps, cited)
    steps[1].refused = False
    for change in [dict(days=3), dict(origin="closing", destination="opening")]:
        tool.run(dict(SPEC, **change))
        assert not receipt.draft(steps, cited)
    for key in ("caveats", "truncated", "too_few", "not_the_declared_measure"):
        warnings.clear()
        warnings[key] = True
        tool.run(SPEC)
        assert not receipt.draft(steps, cited)


@pytest.mark.parametrize("averages", [False, True])
def test_complete_conclusion_still_requires_report_checks_and_controls(tables, monkeypatch, averages):
    from pramanyx.agent import checked_summary as summaries
    from pramanyx.agent.followups import report_questions

    db, sources = tables
    rows = db.execute(compile_sql(sources, SPEC, averages=averages)).fetchall()
    finding = dict(rows=rows, columns=[c[0] for c in db.description], row_count=len(rows), finding_id="bills")
    phases = [{"phase_id": "intake"}, {"phase_id": "measure", "findings": [finding]}]
    conclusion = dict(headline="Team A gained the most", answer="Team A gained $39.99.",
                      exhibits=[dict(finding_id="bills", claim="Team A gained $39.99.")],
                      figures=[dict(label="Gain", value="$39.99")], gaps="Only complete pairs are counted.")
    detail = dict(closing="The total stayed the same.", next_check="Check the invoices by week.",
                  basis="Both totals reconcile.", confidence="HIGH")
    calls = []

    def checks(*args, **kwargs):
        calls.append((args, kwargs))
        return []

    def draft():
        return summaries.checked_summary(detail, conclusion, phases, "Compare teams", "rows", "descriptive", frozenset())

    monkeypatch.setattr(summaries, "run_report_checks", checks)
    candidate = draft()
    assert candidate.executive_summary == conclusion["answer"]
    assert candidate.recommendations[0].action == detail["next_check"]
    assert calls[0][0][1:] == ("Compare teams", "rows", phases, "descriptive")
    report = dict(phases=phases, exhibits=conclusion["exhibits"])
    assert len(report_questions("Compare teams", report)) == 2
    assert report_questions("Compare teams. No follow-ups.", report) == []
    for key in ("trust_caveat", "truncated", "_hidden", "error"):
        finding[key] = True
        assert draft() is None
        if key != "truncated":
            assert not report_questions("Compare teams", report)
        del finding[key]
    detail["basis"] = ""
    assert draft() is None
    detail["basis"] = "Both totals reconcile."
    total = rows[-1]
    rows[-1] = (*total[:-1], 1)
    assert draft() is None
    rows[-1] = total
    assert len(calls) == 1
    monkeypatch.setattr(summaries, "run_report_checks", lambda *a, **kw: ["unsupported figure"])
    assert draft() is None


def test_count_flow_is_independent_of_value_and_direction(tables):
    from pramanyx.answer.allocation import balanced_counts

    db, sources = tables
    # Two in-window deductions fully refund A's outgoing bill. B's own bill stays.
    db.execute("UPDATE shop.bills SET cost_usd=3 WHERE id=1")
    for origin, destination, sign in [("opening", "closing", 1), ("closing", "opening", -1)]:
        rows = db.execute(compile_sql(sources, SPEC | dict(origin=origin, destination=destination))).fetchall()
        cols = [c[0] for c in db.description]
        assert balanced_counts(cols, rows)
        flows = {r[0]: r[6:9] for r in rows}
        assert flows["A"] == (1, 1, 0)
        assert flows["B"][2] == sign and flows["C"][2] == -sign
        assert flows["Total"] == (2, 2, 0)
        assert next(r for r in rows if r[0] == "B")[3:6] == (0, 0, 0)
    db.execute("UPDATE shop.teams SET closing=opening WHERE id IN (1,2,3)")
    rows = db.execute(compile_sql(sources, SPEC)).fetchall()
    assert balanced_counts([c[0] for c in db.description], rows)
    assert all(r[6:9] == (0, 0, 0) for r in rows)


def test_count_validation_and_no_second_explanation(tables):
    from pramanyx.answer.allocation import balanced_counts
    from pramanyx.answer.scale import scale_sentence

    db, sources = tables
    rows = db.execute(compile_sql(sources, SPEC)).fetchall()
    cols = [c[0] for c in db.description]
    for index, value in [(6, -1), (7, 1.5), (8, 7), (6, None), (6, "NaN")]:
        bad = [list(r) for r in rows]
        bad[0][index] = value
        assert not balanced_counts(cols, bad)
        assert not scale_sentence("", cols, bad)
    old = [r[:6] + r[9:] for r in rows]
    assert scale_sentence("", cols[:6] + cols[9:], old) == scale_sentence("", cols, rows)
    said = "Switched bills had higher average retained value than unchanged bills."
    sentence = scale_sentence("", cols, rows, said)
    assert "$12.00" in sentence and "higher" not in sentence and "because" not in sentence
    assert not scale_sentence("", cols, rows, said + " " + sentence)


def test_verified_conclusion_attaches_receipt_and_can_reopen(tables):
    from pramanyx.agent.analyst import _CONCLUDE_PARAMS
    from pramanyx.agent.checked_summary import AllocationReceipt, ToolSpec, with_report_fields

    db, sources = tables

    def run(args):
        rows = db.execute(args["sql"]).fetchall()
        return dict(rows=rows, columns=[c[0] for c in db.description], row_count=len(rows), result_id="bills")

    tool = breakdown_tool(sources, "duckdb", run)
    finish = with_report_fields(ToolSpec("conclude", "", _CONCLUDE_PARAMS, lambda a: a, concludes=True))
    roster = [tool, finish, ToolSpec("run_sql", "", {}, run)]
    original = roster.copy()
    receipt = AllocationReceipt(SPEC)
    observed = receipt.observe(tool, roster)
    observed.run(SPEC | {"days": 0})
    assert roster == original and not receipt.result_id
    observed.run(SPEC)
    assert [t.name for t in roster] == ["conclude", "investigate_gap"]
    assert roster[0].concludes and "figures" not in roster[0].parameters["properties"]
    result = roster[0].run(dict(claim="Transfers", follow_up="Which team received more?"))
    assert result["exhibits"] == [{"result": "bills", "claim": "Transfers"}]
    assert result["next_questions"][0]["result"] == "bills"
    assert [x["value"] for x in result["figures"]] == ["$126.01", "$114.01", "3", "2"]
    assert "refused" in roster[1].run({"missing": ""})
    roster[1].run({"missing": "An additional breakdown"})
    assert roster == original and not receipt.result_id


@pytest.mark.parametrize("averages", [True, False])
def test_allocation_notes_require_reconciled_inputs_and_intent(tables, averages):
    from pramanyx.answer.scale import allocation_notes, scale_sentence

    db, sources = tables
    rows = db.execute(compile_sql(sources, SPEC, averages=averages)).fetchall()
    columns = [c[0] for c in db.description]
    question = "Reconcile totals and compare shares"
    comparison, check = allocation_notes(question, columns, rows)
    assert "66.67%" in comparison and "$12.00" in comparison
    assert "$126.01" in check and "$114.01" in check
    assert ("$132.01" in check) == averages
    assert not scale_sentence("", columns, rows, comparison)
    for q in ["table only", "compare shares", "reconcile totals", question + ", table only"]:
        assert not allocation_notes(q, columns, rows)
    for i in (2, 6, 12, 17, len(columns) - 1):
        changed = [list(r) for r in rows]
        changed[-1][i] += 1
        assert not allocation_notes(question, columns, changed)


def test_sparse_portfolio_figures_are_evidence_only_on_their_own_row():
    from pramanyx.agent.report_checks import _Table, _check_text

    table = _Table(["team", "retained_usd", "total_gross_usd", "total_deductions_usd"],
                   [["A", 600, None, None], ["B", 900, "NULL", "NULL"], ["Total", 1500, 2194, 694]])
    line = "Both allocations total $1,500.00 ($2,194.00 gross less $694.00 in deductions)."
    assert _check_text(line, [table]) == (line, [])
    assert 2194 not in table.cells([0]) and 2194 in table.cells([2])
    assert 2 not in table.num
    assert _check_text("Both allocations total $1,560.00.", [table])[1]


def test_allocation_notes_do_not_repeat_visible_evidence(tables):
    from pramanyx.answer.scale import allocation_notes

    db, sources = tables
    rows = db.execute(compile_sql(sources, SPEC, averages=True)).fetchall()
    columns = [c[0] for c in db.description]
    question = "Reconcile both methods and compare the shares."
    first, second = allocation_notes(question, columns, rows)
    assert allocation_notes(question, columns, rows, first) == (second,)
    assert allocation_notes(question, columns, rows, first + " " + second) == ()
    directional, _ = allocation_notes(question, columns, rows, "Switched bills had higher average value.")
    assert "because" not in directional and "$12.00" in directional


def test_category_analysis_and_receipt_reach_the_normal_validator_together(tables):
    from pramanyx.agent.analyst import _CONCLUDE_PARAMS
    from pramanyx.agent.checked_summary import AllocationReceipt, ToolSpec, with_report_fields

    db, sources = tables

    def run(args):
        rows = db.execute(args["sql"]).fetchall()
        return dict(rows=rows, columns=[c[0] for c in db.description], row_count=len(rows), result_id="bills")

    question = "Compare the shares and reconcile both flows."
    tool = breakdown_tool(sources, "duckdb", run, question=question)
    finish = with_report_fields(ToolSpec("conclude", "", _CONCLUDE_PARAMS, lambda a: a, concludes=True))
    roster = [tool, finish, ToolSpec("run_sql", "", {}, run)]
    receipt = AllocationReceipt(SPEC, question=question)
    measured = receipt.observe(tool, roster).run(SPEC)
    assert "share_gap_pp" in measured["columns"] and "unchanged_record_count" in measured["columns"]
    assert "category_analysis" in roster[0].parameters["required"]
    assert roster[0].parameters["properties"]["gaps"]["minLength"] == 1
    result = roster[0].run({"category_analysis": "Team A gained $39.99.", "claim": "Team B gained $37.01."})
    assert result["answer"].startswith("Team A gained $39.99.")
    for value in ("66.67%", "$132.01", "$126.01", "$114.01", "$12.00"):
        assert result["answer"].count(value) == 1
    assert result["exhibits"][0]["result"] == "bills"


def test_share_checked_against_breakdown_key_before_parent_annotation():
    from pramanyx.agent.report_checks import _Table, _check_text

    parent = _Table(["account", "orders", "largest_region"], [
        ["Alpha", 1635, "West"], ["Beta", 6058, "East"],
    ])
    breakdown = _Table(["region", "total_orders", "subset_orders", "pooled_share", "account_share"], [
        ["West", 1953, 631, 1953 / 7693, 631 / 1635],
        ["East", 5740, 1004, 5740 / 7693, 1004 / 1635],
    ])
    line = "West moved from 38.59% to 25.39%."
    for tables in ([parent, breakdown], [breakdown, parent]):
        assert _check_text(line, tables) == (line, [])
        assert _check_text(line.replace("25.39%", "21.25%"), tables)[0] == line
        assert _check_text("Alpha represented 21.25%.", tables) == ("Alpha represented 21.25%.", [])
