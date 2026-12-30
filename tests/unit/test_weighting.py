"""Narrative weighting depends on the two complete receipts, never a guessed base."""
import json
from types import SimpleNamespace

import pytest

from pramanyx.agent.comparison_plans import comparison_context
from pramanyx.answer.weighting import weighting_note

COLUMNS = ["market", "bill_count", "pooled_share_pct", "brand_share_pct", "market_mean_usd",
           "mix_adjustment_usd", "brand", "brand_total_effect_usd", "reconciliation_delta"]
ROWS = [["East", 5, 50, 25, 20, 5, "Alpha", -20, 0], ["West", 15, 50, 75, 100, -25, "Alpha", -20, 0]]


def receipts():
    first = dict(result_id="rank", row_count=2,
                 columns=["brand", "bill_count", "observed_mean_usd", "standardized_mean_usd",
                          "signed_adjustment_usd", "observed_rank", "standardized_rank"],
                 rows=[["Alpha", 20, 80, 60, -20, 1, 1], ["Beta", 20, 48, 50, 2, 2, 2]])
    detail = dict(result_id="mix", row_count=2, columns=COLUMNS, rows=[r[:] for r in ROWS])
    grids = [first, detail]
    turn = SimpleNamespace(intake={"comparison_plan": {"kind": "mix"}},
                           measured_by_code=[("sql", json.dumps(g)) for g in grids])
    report = dict(phases=[dict(status="complete", findings=[dict(g, finding_id=g["result_id"])]) for g in grids],
                  exhibits=[dict(claim="checked", finding_id=g["result_id"]) for g in grids])
    return turn, report


def test_weighting_on_bills():
    turn, report = receipts()
    text = comparison_context(turn, report, "Compare")
    assert "For Alpha" in text and "share across all groups" in text
    assert "West accounts for the largest downward contribution" in text and "75.00% to 50.00%" in text
    assert "−25.00 percentage points" in text and "+25.00 percentage points" in text
    assert "$100.00 per bill" in text and "subtracts $25.00" in text
    assert "East accounts for the largest offset" in text and "25.00% to 50.00%" in text and "adds $5.00" in text
    report["executive_summary"] = text
    assert not comparison_context(turn, report, "Compare")


def test_net_direction_can_oppose_largest_component():
    rows = [["North", 5, 35, 25, 90, 9, "Alpha", 3, 0],
            ["South", 5, 35, 25, 80, 8, "Alpha", 3, 0],
            ["West", 10, 30, 50, 70, -14, "Alpha", 3, 0]]
    note = weighting_note("Explain", COLUMNS, rows)
    assert "North accounts for the largest upward contribution" in note and "West accounts for the largest offset" in note
    assert "South" not in note
    rows[1][4:6] = [90, 9]
    for r in rows:
        r[7] = 4
    assert not weighting_note("Explain", COLUMNS, rows)


@pytest.mark.parametrize("q", ["one sentence", "table only", "No percentages", "Just the answer"])
def test_brief(q):
    assert not weighting_note(q, COLUMNS, ROWS)


@pytest.mark.parametrize("issue", ["redacted", "wrong owner", "bad number", "code", "residual", "short row"])
def test_invalid(issue):
    rows = [r[:] for r in ROWS]
    columns = COLUMNS[:]
    if issue == "code":
        columns[4] = "market_mean_gbp"
    elif issue == "short row":
        rows[0].pop()
    else:
        pos, value = {"redacted": (0, "[hidden]"), "wrong owner": (6, "Beta"),
                      "bad number": (3, "nan"), "residual": (8, 1)}[issue]
        rows[0][pos] = value
    assert not weighting_note("Explain", columns, rows)


@pytest.mark.parametrize("issue", ["hidden", "changed", "missing", "uncited", "untrusted", "partial", "contradiction",
                                   "different plan", "additional query", "hidden phase", "pending"])
def test_no_context_for_unverified_receipts(issue):
    turn, report = receipts()
    phase = report["phases"][1]
    detail = phase["findings"][0]
    if issue == "hidden":
        detail["_hidden"] = True
    elif issue == "hidden phase":
        phase["_hidden"] = True
    elif issue == "changed":
        detail["rows"][0][0] = "Substituted"
    elif issue == "missing":
        report["phases"].pop()
    elif issue == "uncited":
        report["exhibits"].pop()
    elif issue == "untrusted":
        detail["trust_caveat"] = "stale"
    elif issue == "partial":
        detail["partial"] = True
    elif issue == "contradiction":
        report["contradiction_report"] = {"count": 1}
    elif issue == "different plan":
        turn.intake["comparison_plan"]["kind"] = "swing"
    elif issue == "additional query":
        turn.measured_by_code.append(("other", "{}"))
    else:
        phase["status"] = "running"
    assert not comparison_context(turn, report, "Explain")


def test_named_contributors_get_the_missing_numbers_without_repeating_ranking():
    lead = "West led the decline as the largest driver. East was the main offset."
    note = weighting_note("Explain", COLUMNS, ROWS, lead)
    assert "largest" not in note
    assert "The weight for West falls from 75.00% to 50.00%" in note
    assert "The weight for East rises from 25.00% to 50.00%" in note
    assert not weighting_note("Explain", COLUMNS, ROWS, lead + " " + note)


def test_nearby_shares_do_not_collapse_to_one_percentage():
    rows = [["North", 5002, 50, 50.02, 1000, -0.20, "Alpha", -0.18, 0],
            ["South", 4998, 50, 49.98, 100, 0.02, "Alpha", -0.18, 0]]
    note = weighting_note("Explain", COLUMNS, rows, "North has a pooled share of 50.00%.")
    assert "50.02% to 50.00%" in note and "49.98% to 50.00%" in note


@pytest.mark.parametrize(("pooled", "expected"), [("51.016", "+0.55 percentage points"), ("51.019", "")])
def test_share_difference_precedes_display_rounding(pooled, expected):
    from decimal import Decimal

    share = Decimal(pooled)
    delta = share - Decimal("50.464")
    net = delta * Decimal("0.8")
    rows = [["East", 50464, share, "50.464", 100, delta, "Alpha", net, 0],
            ["West", 49536, 100-share, "49.536", 20, -delta/5, "Alpha", net, 0]]
    note = weighting_note("Explain", COLUMNS, rows)
    assert "50.46% to 51.02%" in note
    if expected:
        assert expected in note
    else:
        assert "percentage point" not in note


@pytest.mark.parametrize("q", ["no calculations", "chart only", "two sentences", "briefly", "no steps"])
def test_calculation_steps_respect_output_request(q):
    turn, report = receipts()
    assert not comparison_context(turn, report, q)


def test_mix_check_uses_observed_and_adjusted_means():
    turn, report = receipts()
    text = comparison_context(turn, report, "Explain")
    assert "1. For Alpha" in text and "4. **Check the total**" in text
    assert "$60.00 − $80.00 = −$20.00 per bill" in text
    report["executive_summary"] = "1. Establish the weights.\n2. Compute the result."
    assert not comparison_context(turn, report, "Explain")


def test_rounding_and_signed_negative_operand():
    from decimal import Decimal
    from pramanyx.answer.calculation_steps import difference

    assert difference(Decimal("5.006"), Decimal("1.004"), "usd") == "$5.01 − $1.00 ≈ $4.00"
    assert difference(Decimal("5"), Decimal("-1"), "usd") == "$5.00 − (−$1.00) = $6.00"


def test_existing_details_get_count_basis_and_check():
    turn, report = receipts()
    report["executive_summary"] = ("West fell from 75% to 50% at $100.00 for −$25.00. "
                                   "East rose from 25% to 50% at $20.00 for +$5.00.")
    text = comparison_context(turn, report, "Explain")
    assert "15 of Alpha’s 20 bills" in text and "$100.00" not in text
    assert "$60.00 − $80.00 = −$20.00" in text


def test_worked_product_has_fraction_and_does_not_repeat_the_rate():
    turn, report = receipts()
    report["executive_summary"] = "West accounts for −$25.00, partly offset by East at +$5.00."
    text = comparison_context(turn, report, "Explain")
    assert "−0.250000 × $100.00 ≈ −$25.00 per bill" in text
    assert "0.250000 × $20.00 ≈ $5.00 per bill" in text
    assert text.count("$100.00") == 1


def test_requested_steps_show_products_and_the_sum_of_all_categories():
    rows = [["North", 5, 35, 25, 90, 9, "Alpha", 3, 0],
            ["South", 5, 35, 25, 80, 8, "Alpha", 3, 0],
            ["West", 10, 30, 50, 70, -14, "Alpha", 3, 0]]
    _, report = receipts()
    groups = report["phases"][0]["findings"][0]
    groups["rows"][0][2:5] = [77.5, 80.5, 3]
    text = weighting_note("Explain step by step", COLUMNS, rows, groups=groups)
    assert "0.100000 × $90.00 ≈ $9.00" in text
    assert "−0.200000 × $70.00 ≈ −$14.00" in text
    assert "$17.00 − $14.00 = $3.00 per bill" in text
    assert "$80.50 − $77.50 = $3.00 per bill" in text
    assert not weighting_note("one sentence", COLUMNS, rows, groups=groups)
