"""A segment's values across quarters cannot replace an overall quarterly count."""
from types import SimpleNamespace

import pytest

from pramanyx.agent.report_checks import check_grounding, reconcile_with_tables, withhold_untraced


def test_comparison_query_does_not_turn_the_quarter_into_a_six_month_period():
    from pramanyx.agent.analyst import statement_window

    q2 = "d >= '2026-04-01' AND d < '2026-07-01'"
    q3 = "d >= '2026-07-01' AND d < '2026-10-01'"
    assert statement_window(f"SELECT CASE WHEN {q3} THEN 'Q3' WHEN {q2} THEN 'Q2' END") is None
    assert statement_window(f"SELECT CASE WHEN {q3} THEN 'Q3' END FROM orders WHERE {q3}") == (
        "2026-07-01", "2026-09-30")


def _report(summary):
    by_period = {"columns": ["segment", "period", "total"],
                 "rows": [["Store", "Calendar Q2 prior quarter", 2673],
                          ["Store", "Calendar Q3", 2034],
                          ["Online", "Calendar Q2 prior quarter", 1394],
                          ["Online", "Calendar Q3", 1592]]}
    by_platform = {"columns": ["platform", "q2_orders", "q3_orders", "signed_change"],
                   "rows": [["Store", 2673, 2034, -639], ["Online", 1394, 1592, 198],
                            ["Sum of platforms", 4067, 3626, -441],
                            ["Overall distinct orders", 4067, 3626, -441]]}
    return {"executive_summary": summary, "phases": [{"findings": [by_period, by_platform]}]}


@pytest.mark.parametrize("join", ["; the platform counts sum to ", ", bringing the overall counts to ",
                                  " while the platform counts sum to ", "\nAll platforms combined had "])
@pytest.mark.parametrize("reverse", [False, True])
def test_platform_does_not_own_later_totals(join, reverse):
    text = "Online rose from 1,394 to 1,592 (+198)" + join + "4,067 in Q2 and 3,626 in Q3, down 441."
    report = _report(text)
    if reverse:
        report["phases"][0]["findings"].reverse()
    assert reconcile_with_tables(report) == []
    assert report["executive_summary"] == text


def test_ambiguous_period_selection_cannot_supply_a_replacement():
    report = _report("Online had 2,900 orders in Q3.")
    report["phases"][0]["findings"].pop()
    assert reconcile_with_tables(report) == []  # Neither a combined count nor a guessed period.


@pytest.mark.parametrize("wrong", ["1,550", "1,394"])
def test_correction_still_works_when_period_and_segment_are_identified(wrong):
    report = _report(f"Online in Calendar Q3 had {wrong} orders.")
    assert reconcile_with_tables(report)[0]["now"] == "1,592"


@pytest.mark.parametrize("comparison", ["versus", "vs.", "compared with", "down from", "after", "following"])
@pytest.mark.parametrize("include_totals", [True, False])
def test_second_period_can_be_named_after_its_value(comparison, include_totals):
    text = (f"Calendar Q3 2026 recorded 3,626 distinct orders {comparison} "
            "4,067 in calendar Q2, a change of −441.")
    totals = {"columns": ["period", "distinct_orders"],
              "rows": [["Calendar Q2 2026", 4067], ["Calendar Q3 2026", 3626]]}
    report = _report(text)
    if include_totals:
        report["phases"][0]["findings"].insert(0, totals)
    assert reconcile_with_tables(report) == []
    assert report["executive_summary"] == text


def test_a_comparison_does_not_inherit_the_subject_even_with_only_one_period_in_the_table():
    text = "Online recorded 1,592 versus 1,394 last year."
    report = _report(text)
    report["phases"][0]["findings"] = [{"columns": ["segment", "orders"], "rows": [["Online", 1592]]}]
    assert reconcile_with_tables(report) == []


def test_date_is_not_a_count_or_a_reason_to_drop_a_supported_sentence():
    text = "Orders fell from 4,067 in Q2 (2026-04-01 through 2026-06-30) to 3,626 in Q3."
    evidence = "Q2 4067 | Q3 3626"
    assert check_grounding(text, evidence) == []
    synth = SimpleNamespace(headline="", executive_summary=text + " We lost 30 orders.", closing_summary="")
    issues = check_grounding(synth.executive_summary, evidence)
    assert issues and issues[0].figures == ("30",)
    withhold_untraced(synth, issues)
    assert text in synth.executive_summary
    assert "We lost" not in synth.executive_summary


def test_a_date_in_the_data_cannot_prove_a_quantity():
    assert check_grounding("We lost 30 orders.", "through 2026-06-30")
    assert check_grounding("We lost 987 orders on 2026-06-30.", "Orders 4067")


def test_cast_literal_followup_does_not_keep_a_stale_relative_comparison():
    from pramanyx.agent.analyst import _attach_measured_period, statement_window
    bounds = statement_window("WHERE d >= CAST('2025-02-01' AS DATE) AND d < CAST('2025-04-01' AS DATE)")
    assert bounds == ("2025-02-01", "2025-03-31")
    assert statement_window("WHERE d >= CAST('2025-02-01' AS DATE)") is None
    report = {"observation_period": "Last month", "comparison_basis": "Prior month"}
    measured = [{"tool": "run_sql", "start": bounds[0], "end": bounds[1]}]
    _attach_measured_period(report, {"observation_start": "2025-11-01", "observation_end": "2025-11-30"}, measured)
    assert "2025" in report["observation_period"] and not report["comparison_basis"]
    unpinned = {"observation_period": "Last month", "comparison_basis": "Prior month"}
    _attach_measured_period(unpinned, {}, measured)
    assert unpinned["observation_period"] == report["observation_period"] and not unpinned["comparison_basis"]
    pair = {"observation_period": "March", "comparison_basis": "February"}
    _attach_measured_period(pair, {"observation_start": "2025-03-01", "observation_end": "2025-03-31",
                                   "comparison_start": "2025-02-01", "comparison_end": "2025-02-28"}, measured)
    assert pair["observation_period"] == "March" and pair["comparison_basis"] == "February"


def test_multiple_cohort_dates_do_not_display_an_unverified_rolling_default():
    from pramanyx.agent.analyst import _attach_measured_period
    sql = "SELECT d < '2025-01-01', d < '2025-04-01', d < '2025-07-01' FROM purchases"
    report = {"observation_period": "Last 3 months (most recent in data)", "comparison_basis": "Prior quarter",
              "phases": [{"findings": [{"sql": sql}]}]}
    _attach_measured_period(report, {}, [])
    assert not report["observation_period"] and not report["comparison_basis"]
    report["observation_period"] = "Calendar Q2"
    _attach_measured_period(report, {}, [])
    assert report["observation_period"] == "Calendar Q2"


def _paired_tables(text, other_dimension="team", column="incoming_retained_usd"):
    return dict(executive_summary=text, phases=[dict(findings=[
        dict(columns=["team", "q1_net_credit_usd", "q3_net_credit_usd", "net_credit_swing_usd"],
             rows=[["North", -1520, -640, 880], ["South", 1520, 640, -880]]),
        dict(columns=[other_dimension, column, "outgoing_retained_usd", "net_change_usd"],
             rows=[["South", 2810, 1290, 1520], ["North", 1290, 2810, -1520]]),
        dict(columns=["team", "incoming_retained_usd", "outgoing_retained_usd", "net_change_usd"],
             rows=[["North", 1580, 2220, -640], ["South", 2220, 1580, 640]])])])


@pytest.mark.parametrize("reverse", [True, False])
def test_quarter_amount_and_net_swing_are_different_measures(reverse):
    text = "North in Q1 had $1,290 incoming and $2,810 outgoing. North in Q3 had $1,580 incoming."
    report = _paired_tables(text)
    if reverse:
        report["phases"][0]["findings"].reverse()
    assert reconcile_with_tables(report) == []
    assert report["executive_summary"] == text


@pytest.mark.parametrize("dimension,field", [("product", "incoming_retained_usd"),
                                              ("team", "incoming_retained_eur"), ("team", "order_count")])
def test_unrelated_match_cannot_protect_a_wrong_amount(dimension, field):
    report = _paired_tables("North in Q1 had $1,290 incoming.", dimension, field)
    assert reconcile_with_tables(report)


@pytest.mark.parametrize(("text","amount"), [
    ("North in Q1 had $1,580 incoming.", "$1,290"),
    ("North in Q3 had $1,290 incoming.", "$1,580"),
    ("North in Q1 had $1,290 outgoing.", "$2,810"),
    ("North in Q3 had outgoing credit of $1,580.", "$2,220"),
])
def test_quarter_amount_is_bound_to_its_direction(text, amount):
    report = _paired_tables(text)
    assert reconcile_with_tables(report)[0]["now"] == amount


def test_quarter_flow_equation_keeps_its_minus_operator():
    text = "North in Q1, $1,290 incoming − $2,810 outgoing = −$1,520."
    report = _paired_tables(text)
    assert reconcile_with_tables(report) == []
    assert report["executive_summary"] == text


@pytest.mark.parametrize("reverse", [True, False])
def test_flow_equation_binds_each_operand_to_its_own_quarter(reverse):
    text = ("North worked example: Q3 minus Q1 incoming credit was $1,580 − $1,290 = +$290. "
            "North Q1 minus Q3 outgoing credit was $2,810 − $2,220 = +$590.")
    report = _paired_tables(text)
    if reverse:
        report["phases"][0]["findings"].reverse()
    assert reconcile_with_tables(report) == []
    assert report["executive_summary"] == text


def test_flow_equation_checks_both_operands_and_the_signed_result():
    report = _paired_tables("North Q3 minus Q1 outgoing credit was $1,580 − $1,290 = +$590.")
    fixes = reconcile_with_tables(report)
    assert len(fixes) == 3
    assert "$2,220 − $2,810 = -$590" in report["executive_summary"]


@pytest.mark.parametrize("reverse", [True, False])
def test_unlabelled_flow_equation_uses_measured_change_not_nearest_net(reverse):
    text = ("For North, switched-only incoming credit changed by $1,580 − $1,290 = +$290, "
            "and outgoing credit changed by $2,220 − $2,810 = −$590.")
    report = _paired_tables(text)
    findings = report["phases"][0]["findings"]
    findings[0]["columns"].extend(["incoming_change_usd", "outgoing_change_usd"])
    findings[0]["rows"][0].extend([290, -590])
    findings[0]["rows"][1].extend([-590, 290])
    if reverse:
        findings.reverse()
    assert reconcile_with_tables(report) == []
    assert report["executive_summary"] == text


@pytest.mark.parametrize("reverse", [True, False])
def test_chronological_flows_do_not_read_as_subtractions_or_swings(reverse):
    text = ("North incoming credit rose from $1,290 to $1,580. "
            "North outgoing fell from $2,810 to $2,220.")
    report = _paired_tables(text)
    findings = report["phases"][0]["findings"]
    findings[0]["columns"].extend(["incoming_change_usd", "outgoing_change_usd"])
    findings[0]["rows"][0].extend([290, -590])
    findings[0]["rows"][1].extend([-590, 290])
    if reverse:
        findings.reverse()
    assert reconcile_with_tables(report) == []
    report["executive_summary"] = "North incoming rose from $1,580 to $1,290."
    assert [x["now"] for x in reconcile_with_tables(report)] == ["$1,290", "$1,580"]


@pytest.mark.parametrize("reverse", [True, False])
def test_verified_subtraction_survives_unstructured_lead_in(reverse):
    text = "North recomputed with the measured amounts: $1,580.00 − $1,290.00 = +$290.00."
    report = _paired_tables(text)
    findings = report["phases"][0]["findings"]
    findings[0]["columns"].extend(["incoming_change_usd", "outgoing_change_usd"])
    findings[0]["rows"][0].extend([290, -590])
    findings[0]["rows"][1].extend([-590, 290])
    if reverse:
        findings.reverse()
    assert reconcile_with_tables(report) == []
    assert report["executive_summary"] == text
    # The general correction heuristic can abstain. Check the proof
    # itself so an abstention cannot masquerade as verified arithmetic.
    from pramanyx.agent.report_checks import _FIG_RE, _tables_of, _verified_flow_terms
    anchored = [(t, t.selections("North")) for t in _tables_of(report)]
    for sample, expected in [(text, True), (text.replace("$1,290.00", "$1,300.00").replace("$290.00", "$280.00"), False),
                             (text.replace("+$290.00", "−$290.00"), False), (text.replace("$", "€"), False)]:
        operands = [m for m in _FIG_RE.finditer(sample) if m.group("cur")]
        assert len(operands) == 3
        assert all(_verified_flow_terms(sample, anchored, anchored[0], m) is expected for m in operands[:2])
