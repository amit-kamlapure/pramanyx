"""Dated, net-of-credits comparisons on an unrelated billing schema."""
from types import SimpleNamespace

import duckdb
import pytest

from pramanyx.agent import comparison_plans as plans
from pramanyx.agent import scoped_intake


BASE = dict(facts="store.bills", key="bill_id", gross="fee_usd", day="issue", deductions="store.credits",
            event_key="credit_id", amount="credit_usd", event_day="posted", days=2)
SWING = dict(BASE, assignments="store.teams", origin="old_team", destination="new_team",
             start="2024-07-01", end="2024-09-30")
EARLIER = dict(start="2024-01-01", end="2024-03-31")
MIX = dict(BASE, group="brand", stratum="market", start="2024-04-01", end="2024-09-30")


@pytest.fixture()
def shop():
    with duckdb.connect() as db:
        db.execute("""
        CREATE SCHEMA store;
        CREATE TABLE store.bills(bill_id INT, issue DATE, fee_usd DECIMAL(12,2), brand VARCHAR, market VARCHAR);
        CREATE TABLE store.teams(bill_id INT, old_team VARCHAR, new_team VARCHAR);
        CREATE TABLE store.credits(bill_id INT, credit_id INT, posted DATE, credit_usd DECIMAL(12,2));
        INSERT INTO store.bills VALUES (1,'2024-03-31',60,'Alpha','East'),(2,'2024-04-01',30,'Beta','East'),
          (3,'2024-07-01',120,'Alpha','East'),(4,'2024-09-30',15,'Beta','West'),
          (5,'2024-08-01',32,'Alpha','West'),(6,'2024-09-01',112,'Alpha','East');
        INSERT INTO store.credits VALUES (1,10,'2024-03-31',2),(1,11,'2024-04-02',3),
          (1,12,'2024-04-03',5),(4,13,'2024-10-02',5),(4,14,'2024-09-29',6);
        INSERT INTO store.teams VALUES (1,'A','B'),(2,'B','A'),(3,'C','B'),(4,'B','A'),
          (5,'C','C'),(6,'','A');
        """)
        tables = {"store."+t: [(r[0], r[1]) for r in db.sql("describe store."+t).fetchall()]
                  for t in ("bills", "credits", "teams")}
        yield db, tables


def run(db, queries):
    grids = []
    for i, query in enumerate(queries):
        result = db.sql(query)
        rows = result.fetchall()
        grids.append(dict(result_id=str(i), columns=result.columns, rows=rows, row_count=len(rows)))
    return grids


def test_swing_two_independent_quarters_inclusive_windows_and_new_category(shop):
    db, tables = shop
    grids = run(db, plans.swing_queries(tables, SWING, EARLIER))
    assert plans.verify_swing(grids)
    rows = {r[0]: r[1:] for r in grids[0]["rows"]}
    assert rows["A"] == (-55, 10, 10, -55, 65, 0)
    assert rows["B"] == (55, 110, 65, 10, 55, 0)
    assert rows["C"] == (0, -120, 0, 120, -120, 0)
    assert grids[2]["rows"][-1][1] == 162
    grids[0]["rows"][0] = ("C", 0, -119, 0, 119, -119, 0)
    assert not plans.verify_swing(grids)


def test_mix_reconciles_and_rejects_divergent_details(shop):
    db, tables = shop
    del tables["store.teams"]
    grids = run(db, plans.mix_queries(tables, MIX))
    assert plans.verify_mix(grids)
    assert grids[1]["columns"][4] == "market_mean_usd"
    assert grids[1]["columns"][7] == "brand_total_effect_usd"
    alpha, beta = grids[0]["rows"]
    assert alpha[0:2] == ("Alpha", 3)
    assert alpha[2:5] == pytest.approx((88, 82.4, -5.6))
    assert beta[2:5] == pytest.approx((20, 22, 2))
    assert sorted(r[2] for r in grids[1]["rows"]) == [40, 60]
    assert all(r[6] == "Alpha" for r in grids[1]["rows"])
    grids[1]["rows"].pop()
    with pytest.raises(ValueError):
        plans.verify_mix(grids)


@pytest.mark.parametrize("mutation", [
    "DELETE FROM store.bills WHERE market='West' AND brand='Beta'",
    "INSERT INTO store.bills SELECT * FROM store.bills WHERE bill_id=2",
    "INSERT INTO store.credits SELECT * FROM store.credits WHERE credit_id=13",
    "UPDATE store.bills SET market=NULL WHERE bill_id=3",
    "UPDATE store.bills SET fee_usd=NULL WHERE bill_id=5",
])
def test_incomplete_or_duplicated_populations_never_imputed(shop, mutation):
    db, tables = shop
    del tables["store.teams"]
    db.execute(mutation)
    assert not any(g["rows"] for g in run(db, plans.mix_queries(tables, MIX)))


def test_intake_binds_calendar_and_checks_scope(shop, monkeypatch):
    _, tables = shop
    del tables["store.teams"]
    monkeypatch.setattr(scoped_intake, "named_columns", lambda *args: tables)
    options = dict(fits=True, key=1, day=2, gross=3, group_by=4, stratum=5, event_key=7, event_day=8,
                   amount=9, cutoffs=[2])
    provider = SimpleNamespace(complete=lambda **kw: kw["response_model"](**options))
    question = ("Compare standardized brand ranking for calendar Q2 and Q3 2024 combined, pooled market weights, "
                "after credits on days 0 through 2.")
    scope = {}
    def read(q):
        return scoped_intake.read_components(q, "", "", "duckdb", lambda: provider, allocation_scope=scope)
    assert read(question).cross_sectional
    assert scope == {"kind": "mix", "scope": MIX}
    assert read(question.replace("Q3", "Q4")) is None
    assert read(question.replace("through 2", "through 3")) is None
    options["stratum"] = 4
    assert read(question) is None
    options["stratum"] = 5
    options["fits"] = False
    assert read(question) is None


def test_no_precomputation_after_scope_change():
    turn = SimpleNamespace(intake={"comparison_plan": {"kind":"mix", "scope": MIX}, "observation_start":"2024-05-01"},
                           measured_by_code=[])
    assert not plans.measure(turn, {}, lambda _: pytest.fail("scope changed"))


def test_publication_requires_all_accepted_grids_and_uninterrupted_conclusion(shop):
    db, tables = shop
    del tables["store.teams"]
    grids = run(db, plans.mix_queries(tables, MIX))
    phases = [dict(status="complete", findings=[dict(g, finding_id=g["result_id"])]) for g in grids]
    exhibits = [dict(finding_id=str(i), claim="verified") for i in range(2)]
    assert plans.certified_grids("mix", ["0","1"], phases, exhibits)
    assert not plans.certified_grids("mix", ["0","1"], phases, exhibits[:1])
    phases[1]["findings"][0]["trust_caveat"] = "uncertain"
    assert not plans.certified_grids("mix", ["0","1"], phases, exhibits)
    assert not plans.report_draft(None, [], {})


def test_swings_preserve_nonadjacent_boundaries_and_direction(shop, monkeypatch):
    _, tables = shop
    monkeypatch.setattr(scoped_intake, "named_columns", lambda *args: tables)
    reader = SimpleNamespace(complete=lambda **kw: kw["response_model"](
        fits=True, key=1, day=2, gross=3, group_by=11, event_key=7, event_day=8,
        amount=9, cutoffs=[2], destination=12, complete_pairs_only=True))
    question = ("Compare calendar Q1 vs Q3 2024 for bills with both teams after credits on days 0 through 2. "
                "Compute swing in incoming minus outgoing from old to new team.")
    scope = {}
    output = scoped_intake.read_components(question, "", "", "duckdb", lambda: reader, allocation_scope=scope)
    assert output.comparison_end == "2024-03-31" and output.observation_start == "2024-07-01"
    assert scope == {"kind": "swing", "scope": SWING, "earlier": EARLIER}
    for label in ("fiscal", "calendar excluding holidays", "calendar 2025"):
        assert scoped_intake.read_components(question.replace("calendar", label), "", "", "duckdb",
                                             lambda: reader) is None


def test_changed_weight_or_cell_mean_invalidates_receipt(shop):
    db, tables = shop
    del tables["store.teams"]
    grids = run(db, plans.mix_queries(tables, MIX))
    row = grids[1]["rows"][0]
    for index in [2, 3, 4]:
        changed = list(row)
        changed[index] += 1
        grids[1]["rows"][0] = changed
        assert not plans.verify_mix(grids)


def test_no_invented_winner_on_tie(shop):
    db, tables = shop
    del tables["store.teams"]
    db.execute("UPDATE store.bills SET fee_usd=100; DELETE FROM store.credits")
    assert not plans.verify_mix(run(db, plans.mix_queries(tables, MIX)))


def _swing_receipts(shop, *, include_leader=True):
    import json

    db, tables = shop
    if include_leader:
        db.execute("""
        INSERT INTO store.bills VALUES (7,'2024-02-01',25,'Beta','East');
        INSERT INTO store.teams VALUES (7,'B','C');
        """)
    results = run(db, plans.swing_queries(tables, SWING, EARLIER))
    serialized = [json.dumps(g, default=str) for g in results]
    turn = SimpleNamespace(intake={"comparison_plan": {"kind": "swing"}},
                           measured_by_code=[("sql", text) for text in serialized])
    grids = [json.loads(text) for text in serialized]
    phases = [dict(status="complete", findings=[dict(g, finding_id=g["result_id"])]) for g in reversed(grids)]
    return turn, dict(phases=phases, exhibits=[dict(finding_id=g["result_id"], claim="net") for g in grids])


def test_quarter_steps_follow_citations_and_subtract_a_negative(shop):
    turn, report = _swing_receipts(shop)
    text = plans.comparison_context(turn, report, "Explain the calculation")
    assert "1. **Q1**" in text and "2. **Q3**" in text
    assert "(−$120.00) − $25.00 = −$145.00" in text
    assert "(−$25.00) − $120.00 = −$145.00" in text
    report["executive_summary"] = text
    assert not plans.comparison_context(turn, report, "Explain it")


def test_missing_quarter_does_not_manufacture_flows(shop):
    turn, report = _swing_receipts(shop, include_leader=False)
    assert not plans.comparison_context(turn, report, "Explain it")


@pytest.mark.parametrize("issue", ["changed", "hidden", "extra", "uncited", "partial", "contradiction"])
def test_quarter_steps_require_all_three_unchanged_receipts(shop, issue):
    turn, report = _swing_receipts(shop)
    grid = report["phases"][0]["findings"][0]
    if issue == "changed":
        grid["columns"][0] = "renamed"
    elif issue == "hidden":
        grid["_hidden"] = True
    elif issue == "extra":
        turn.measured_by_code.append(("extra", "{}"))
    elif issue == "uncited":
        report["exhibits"].pop()
    elif issue == "partial":
        report["partial"] = True
    else:
        report["contradiction_report"] = {"count": 1}
    assert not plans.comparison_context(turn, report, "Explain it")


def test_complete_example_becomes_one_ordered_list_without_losing_scope():
    from pramanyx.answer.calculation_steps import numbered, with_steps
    note = numbered(["$8.00 − $9.00 = −$1.00.", "$6.00 − $4.00 = $2.00.", "$2.00 − (−$1.00) = $3.00."])
    story = ("Worked example — East. First, $8.00 − $9.00 = −$1.00. Next, $6.00 − $4.00 = $2.00. "
             "Finally, $2.00 − (−$1.00) = +$3.00.")
    summary = "East leads.\n\n" + story + "\n\nOnly includes completed orders."
    result = with_steps(summary, note)
    assert result.startswith("East leads.\n\n**How the numbers add up**\n\n1. Worked example")
    assert result.count("$8.00") == 1 and "3. Finally" in result
    assert result.endswith("Only includes completed orders.")
    for other in (story.replace("+$3.00", "+$4.00"), story.replace("$", "€"), "Brief context."):
        assert with_steps(other, note) == other + "\n\n" + note


def test_inline_numbering_and_direction_labels_are_preserved_as_one_list():
    from pramanyx.answer.calculation_steps import numbered, with_steps
    note = numbered(["£8.00 − £9.00 = −£1.00.", "£6.00 − £4.00 = £2.00.", "£2.00 − (−£1.00) = £3.00."])
    summary = ("Worked example. Step 1: £8.00 incoming − £9.00 outgoing = −£1.00. "
               "Step 2: £6.00 incoming − £4.00 outgoing = £2.00. Step 3: £2.00 − (−£1.00) = £3.00.")
    out = with_steps(summary, note)
    assert out.count("£8.00") == 1 and "Step 1:" not in out
    assert "2. £6.00 incoming" in out and "3. £2.00" in out
