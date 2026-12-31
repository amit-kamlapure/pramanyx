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


def test_verified_duplicate_checks_do_not_become_ranking_measures():
    from copy import deepcopy

    from pramanyx.agent.investigate import _phases_cited, _prune_and_rank_phases, _one_phase_evidence

    sql = """WITH controls AS (
        SELECT COUNT(*) - COUNT(DISTINCT visit_id) AS visit_check_delta,
               COUNT(*) - COUNT(DISTINCT ticket_id) AS ticket_check_diff FROM visits
    ) SELECT site, response_rate, controls.* FROM rates CROSS JOIN controls"""
    finding = {"finding_id": "observed", "sql": sql, "row_count": 2, "error": None,
               "columns": ["site", "response_rate", "visit_check_delta", "ticket_check_diff"],
               "rows": [["East", 16, 0, 0], ["West", 43, 0, 0]]}
    original = deepcopy(finding)
    other = {**finding, "finding_id": "other", "rows": [["North", 19, 0, 0], ["South", 37, 0, 0]]}
    phases = _prune_and_rank_phases([{"phase_id": "p", "phase_name": "rates", "findings": [finding, other]}])
    cited, _ = _phases_cited(phases, ["observed"])
    assert cited[0]["findings"] == [original]
    evidence = _one_phase_evidence(cited[0])
    assert "West | 43 | 0 | 0" in evidence and "South" not in evidence

    for invalid in (sql.replace("DISTINCT visit_id", "visit_id"),
                    sql.replace("COUNT(*)", "COUNT(ticket_id)"),
                    sql.replace("FROM visits", "FROM visits GROUP BY site"),
                    sql.replace("controls.* FROM rates CROSS JOIN controls",
                                "visit_check_delta, ticket_check_diff FROM rates"),
                    sql.replace("DISTINCT ticket_id", "visit_id"),
                    sql.replace("FROM visits", ", 0 AS visit_check_delta FROM visits")):
        assert not _finding_earns_place({**finding, "sql": invalid})
    assert not _finding_earns_place({**finding, "rows": [["East", 16, 0, 0], ["West", 16, 0, 0]]})
    assert not _finding_earns_place({**finding, "_suppressed": True})
    assert not _finding_earns_place({**finding, "columns": [*finding["columns"], "traffic_change"],
                                    "rows": [row + [0] for row in finding["rows"]]})


def test_mixed_controls_are_verified_independently_in_either_order():
    import duckdb

    duplicate = "controls.visit_check_delta AS visit_check_delta"
    balance = "paid + free - visits AS bucket_change"
    with duckdb.connect() as conn:
        for projection in (f"{duplicate}, {balance}", f"{balance}, {duplicate}"):
            sql = f"""WITH controls AS (
                SELECT COUNT(*) - COUNT(DISTINCT visit_id) AS visit_check_delta
                FROM (VALUES (1), (2)) AS events(visit_id)
            ) SELECT site, response_rate, paid, free, visits, {projection}
              FROM (VALUES ('East', 16, 1, 3, 4), ('West', 43, 2, 5, 7))
                   AS rates(site, response_rate, paid, free, visits) CROSS JOIN controls"""
            result = conn.sql(sql)
            finding = {"sql": sql, "columns": result.columns, "rows": result.fetchall()}
            columns = finding["columns"].copy()
            assert _finding_earns_place(finding)
            assert finding["columns"] == columns
            assert _finding_earns_place({**finding, "sql": sql.replace(duplicate, "controls.*")})
            aliases = ", ".join(f"{name} AS {name}" for name in columns)
            passthrough = f"SELECT {aliases} FROM ({sql}) AS checked"
            assert _finding_earns_place({**finding, "sql": passthrough})
            # Neither proven control can excuse another unexplained zero.
            for invalid in (sql.replace("DISTINCT visit_id", "visit_id"),
                            sql.replace("paid + free - visits", "paid - paid"),
                            sql.replace(duplicate, "0 AS visit_check_delta"),
                            sql.replace(duplicate, f"{duplicate}, 0 AS visit_check_delta"),
                            sql.replace(balance, f"{balance}, 0 AS bucket_change"),
                            passthrough.replace("bucket_change AS bucket_change", "0 AS bucket_change"),
                            passthrough.replace("visit_check_delta AS", "visit_check_delta * 0 AS")):
                assert not _finding_earns_place({**finding, "sql": invalid})
