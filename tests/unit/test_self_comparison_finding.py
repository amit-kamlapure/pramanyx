"""A decomposition that compared a window against itself does not earn a place — CA-2.

Specimen cb37be54: `obs_traffic == comp_traffic` on every row, `abs_change = 0` everywhere
("Desktop 38475 | 38475 | 0", "SmartPhone 58314 | 58314 | 0"). `_is_zero_variance_ranking`
could not see it — its measure-column vocabulary had no `abs_change` — so the tautology reached
the narrator, who wrote "no significant variation ⇒ broad volume-based shift".
"""
from __future__ import annotations

from pramanyx.agent.investigate import (
    _finding_earns_place,
    _is_self_comparison_finding,
    _is_zero_variance_ranking,
    _measure_col_index,
)

SPECIMEN = {
    "title": "Traffic Decomposition by Device Class",
    "columns": ["DEVICE_CLASS", "obs_traffic", "comp_traffic", "abs_change"],
    "rows": [["Desktop", "38475", "38475", "0"], ["SmartPhone", "58314", "58314", "0"],
             ["unknown", "2826", "2826", "0"], ["Tablet", "1125", "1125", "0"]],
    "interpretation": "no measurable change in their contribution",
}


def test_the_specimen_is_a_self_comparison_and_earns_no_place():
    assert _is_self_comparison_finding(SPECIMEN)
    assert _finding_earns_place(SPECIMEN) is False


def test_change_column_is_the_measure_and_zero_everywhere_is_zero_variance():
    assert _measure_col_index(SPECIMEN["columns"]) == 3          # abs_change, not obs_traffic
    assert _is_zero_variance_ranking(SPECIMEN)


def test_a_real_decomposition_earns_its_place():
    real = {
        "columns": ["OS_NAME", "obs_traffic", "comp_traffic", "abs_change", "pct_change"],
        "rows": [["macOS", "10360", "5171", "5189", "1.0"], ["iOS", "18636", "14627", "4009", "0.27"],
                 ["Android", "9332", "5797", "3535", "0.61"]],
        "interpretation": "macOS doubled",
    }
    assert not _is_self_comparison_finding(real)
    assert not _is_zero_variance_ranking(real)
    assert _finding_earns_place(real) is True


def test_a_single_row_flat_period_is_a_fact_not_a_tautology():
    # one row whose obs equals comp is a genuinely flat period — a stated fact, kept
    flat = {"columns": ["period_label", "obs_value", "comp_value", "abs_change"],
            "rows": [["Total", "100", "100", "0"]], "interpretation": ""}
    assert _is_self_comparison_finding(flat) is False
    assert _is_zero_variance_ranking(flat) is False
    assert _finding_earns_place(flat) is True


def test_legacy_measure_vocabulary_still_resolves():
    assert _measure_col_index(["city", "share_pct"]) == 1
    assert _measure_col_index(["city", "n"]) is None


def test_control_totals_do_not_hide_a_real_group_difference():
    for control in ["customer_reconciliation_delta", "recon_diff", "delta_residual", "adjustment_delta"]:
        result = {"columns": ["region", "orders", "repeat_rate_pct", control],
                  "rows": [["A", 70, 20, None], ["B", 30, 60, None], ["Total", 100, 32, 0]]}
        assert _finding_earns_place(result)
        if control != "adjustment_delta":
            for row in result["rows"]:
                row[-1] = 0
            assert _finding_earns_place(result)


def test_balanced_parts_do_not_hide_varying_rates_or_mask_real_self_comparisons():
    result = {"columns": ["site", "visits", "paid", "free", "paid_rate_pct", "bucket_change", "overall_change"],
              "rows": [["A", 10, 8, 2, 80, 0, 0], ["B", 20, 4, 16, 20, 0, None]],
              "sql": "SELECT site, visits, paid, free, paid_rate_pct, paid + free - visits AS bucket_change FROM t"}
    assert _finding_earns_place(result)
    assert result["columns"][-2] == "bucket_change"
    for expr in ("paid - free", "visits - visits", "paid + free - missing", "paid + paid - visits"):
        assert not _finding_earns_place({**result, "sql": f"SELECT {expr} AS bucket_change FROM t"})
    result["rows"][1][-1] = 0
    assert not _finding_earns_place(result)
    result["rows"][1][-1] = None
    result["rows"][0][1] = 15
    assert not _finding_earns_place(result)
