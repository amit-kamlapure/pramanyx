"""A comparison needs a measured base, not just a suggestive result shape."""
import pytest

from pramanyx.answer.scale import comparison_card, report_scale, scale_rule, scale_sentence

COLUMNS = ["subset_accounts", "total_accounts", "subset_revenue_usd", "total_revenue_usd"]
ROWS = [[3, 10, "120.00", "260.00"]]

UNIT_QUESTION = "Compare revenue per account with all eligible accounts."
UNIT_COLUMNS = COLUMNS + ["subset_revenue_per_account_usd", "total_revenue_per_account_usd"]


def test_explicit_inclusive_average_never_adds_the_complement():
    q = "Compare their revenue per account with that of all eligible accounts."
    line = scale_sentence(q, UNIT_COLUMNS, [ROWS[0] + [40, 26]],
                          "Subscribers averaged $40, compared with $26 across all accounts.")
    assert line == "This group accounted for 30.0% of accounts and 46.2% of revenue."
    assert "remaining accounts" in scale_sentence("Compare revenue per account with other accounts across all markets.",
                                                 COLUMNS, ROWS)


def test_comparison_context_uses_the_inclusive_base_and_skips_covered_figures():
    card = comparison_card(UNIT_QUESTION, UNIT_COLUMNS, [ROWS[0] + [40, 26]],
                           "3 accounts generated $120.", "Revenue per account averaged $40 vs. $26 across 10 accounts.")
    assert [f["value"] for f in card["facts"]] == ["$260.00", "53.85% higher"]
    card = comparison_card(UNIT_QUESTION + " Count once per purchase.", UNIT_COLUMNS + ["conflicting_keys", "result_status"],
                           [[2, 10, 40, 250, 20, 25, "0", "OK"]],
                           "2 accounts generated $40.", "Revenue per account averaged $20 versus $25.")
    assert card["facts"][-1]["value"] == "20.00% lower"


@pytest.mark.parametrize("extra,columns,rows,text", [
    ("", UNIT_COLUMNS, [[3, 10, 120, 260, 40, 20]], "$40 versus $20"),
    ("", UNIT_COLUMNS, [[3, 10, 120, 260, 40, None]], "$40 versus $26"),
    ("", UNIT_COLUMNS, [[3, 10, 120, 260, 40, 26]], "$40 versus $260"),
    ("", UNIT_COLUMNS, [[3, 10, 120, 260, 40, 26]] * 2, "$40 versus $26"),
    ("", UNIT_COLUMNS + ["conflicting_keys"], [[3, 10, 120, 260, 40, 26, 1]], "$40 versus $26"),
    ("", UNIT_COLUMNS + ["result_status"], [[3, 10, 120, 260, 40, 26, "partial"]], "$40 versus $26"),
    (" Count once per purchase.", UNIT_COLUMNS, [[3, 10, 120, 260, 40, 26]], "$40 versus $26"),
    ("", UNIT_COLUMNS[:-1] + ["total_cost_per_account_usd"], [[3, 10, 120, 260, 40, 26]], "$40 versus $26"),
    (" Table only", UNIT_COLUMNS, [[3, 10, 120, 260, 40, 26]], "$40 versus $26"),
])
def test_comparison_cannot_certify_incomplete_or_incompatible_results(extra, columns, rows, text):
    assert not comparison_card(UNIT_QUESTION + extra, columns, rows, "3 generated $120.", text)


def test_same_result_supplies_comparison_and_complement():
    line = scale_sentence("How many accounts and how much revenue?", COLUMNS, ROWS)
    assert "30.0% of accounts and 46.2% of revenue" in line
    assert "per account" in line and "$40.00" in line and "$20.00" in line
    assert "per order" not in line
    assert not scale_sentence("", COLUMNS, ROWS, line)


def test_keep_units_and_ignore_already_stated_shares():
    assert scale_sentence("", COLUMNS, ROWS, "30% and 46.15%") == (
        "Revenue per account averaged $40.00 in this group versus $20.00 for the remaining accounts.")
    assert "per" not in scale_sentence("", COLUMNS[:2], [[3, 10]])


@pytest.mark.parametrize("prompt", ["Just the number", "Table only", "No context", "Give me figures only",
                                     "Without commentary", "One sentence"])
def test_respect_requested_output(prompt):
    assert not scale_rule(prompt)
    assert not scale_sentence(prompt, COLUMNS, ROWS)


@pytest.mark.parametrize("row", [[0, 0], [1.5, 4], [5, 4], [-1, 3], [None, 4], ["NaN", 4], [3, "Infinity"], [2], [1, 1]])
def test_invalid_or_redundant_share(row):
    assert not scale_sentence("", COLUMNS[:2], [row])


@pytest.mark.parametrize("metric", ["discount_rate", "median_cost", "profit_margin", "user_id", "growth_pct"])
def test_no_share_of_nonadditive_measure(metric):
    assert not scale_sentence("", ["subset_" + metric, "total_" + metric], [[2, 8]])


def test_no_mixed_measures_or_unrelated_totals():
    assert not scale_sentence("", ["subset_units", "total_value"], [[1, 4]])
    assert not scale_sentence("", ["subset_orders", "total_orders", "total_orders"], [[1, 2, 3]])
    assert not scale_sentence("", ["units"], [[50], [25], [25]])


def test_concentration_requires_reconciled_unique_ranked_groups():
    cols = ["region", "subset_units", "total_units"]
    rows = [["North", 6, 10], ["South", 3, 10], ["West", 1, 10]]
    assert "90.0% of units" in scale_sentence("", cols, rows)
    for other in (rows[:2], rows[::-1], rows[:2] + [["West", 1, 11]], rows[:2] + [["North", 1, 10]],
                  rows[:2] + [["West", 0, 10]]):
        assert not scale_sentence("", cols, other)


def test_only_cited_complete_findings_and_no_duplicate_closing_shares():
    f = dict(finding_id="sales", columns=COLUMNS, rows=ROWS)
    r = dict(phases=[{"findings": [f]}], exhibits=[])
    assert not report_scale("", r)
    r["exhibits"].append({"finding_id": "sales"})
    assert report_scale("", r)
    for key in ("stopped", "evidence_status", "answered_early"):
        assert not report_scale("", dict(r, **{key: True}))
    r["closing_summary"] = "30% of accounts and 46.15% of revenue."
    assert "%" not in report_scale("", r)
    f["_hidden"] = True
    assert not report_scale("", r)


def test_empty_subgroup_and_empty_base_are_different():
    assert scale_sentence("", COLUMNS[:2], [[0, 1240]]) == "None of the 1,240 eligible accounts matched."
    assert not scale_sentence("", COLUMNS[:2], [[0, 1240]], "0 of 1,240 accounts")
    assert not scale_sentence("", COLUMNS[:2], [[0, 0]])
    assert not scale_sentence("", COLUMNS[2:], [[0, 1240]])


@pytest.mark.parametrize("metric", ["sales_change_usd", "sales_usd_change", "delta_revenue_gbp"])
def test_offset_measures_share_of_gross_movement_and_requires_reconciliation(metric):
    cols = ["region", metric]
    rows = [["East", 30], ["West", -60], ["North", 10], ["Total", -20]]
    assert scale_sentence("", cols, rows) == "Gains offset 66.7% of the losses."
    assert scale_sentence("", cols, [[k, -v] for k, v in rows]) == "Losses absorbed 66.7% of the gains."
    assert not scale_sentence("", cols, rows, "Gains covered 66.67% of losses")
    assert not scale_sentence("", cols, rows[:-1])
    assert not scale_sentence("", cols, rows[:-1] + [["Total", -10]])
    assert not scale_sentence("", ["region", "sales_change_pct"], rows)


@pytest.mark.parametrize("facts", [
    [{"label": "Revenue per account", "value": "$40.00 in the group vs $26.00 overall"}],
    [{"label": "Revenue per account — group", "value": "$40"},
     {"label": "Revenue per account — overall", "value": "$26"}],
    [{"label": "Revenue/account", "value": "$40 vs $26"}],
])
def test_card_owns_unit_comparison_without_hiding_new_shares(facts):
    line = scale_sentence("", COLUMNS, ROWS, parts=[{"kind": "fact_set", "facts": facts}])
    assert line == "This group accounted for 30.0% of accounts and 46.2% of revenue."


def test_match_card_share_by_measure_and_preserve_unrelated_comparisons():
    parts = [{"kind": "fact_set", "facts": [
        {"label": "Share of accounts", "value": "30%"},
        {"label": "Revenue per order", "value": "$40"},
        {"label": "Cost per account", "value": "$10"},
    ]}]
    line = scale_sentence("", COLUMNS, [[3, 10, 60, 200]], parts=parts)
    assert "30.0% of revenue" in line and "30.0% of accounts" not in line
    distinct = scale_sentence("", COLUMNS, ROWS, parts=parts)
    assert "Revenue per account" in distinct
    assert "$10" not in distinct


def test_visible_zero_base_and_offset_are_not_repeated():
    facts = [{"label": "Eligible accounts", "value": "1,240"}, {"label": "Gains offset", "value": "50.0%"}]
    parts = [{"kind": "fact_set", "facts": facts}]
    assert not scale_sentence("", COLUMNS[:2], [[0, 1240]], parts=parts)
    assert not scale_sentence("", ["region", "sales_change_usd"],
                              [["East", 20], ["West", -40], ["Total", -20]], parts=parts)
