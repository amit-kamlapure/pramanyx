"""The deep-analysis audit of 2026-12-10, fixed at each cause.

* a report's prose read against its own tables (run 1: "Search +$100.1K" over rows adding to $111,988);
* a change TESTED as a change — volume, value per row and total, with effect size (run 1's "significance" was a level
  z-score);
* a cohort whose N-day window is still open is said to be so (run 2: "September best" on 9 December);
* a provider's rate limit waited out, at its own Retry-After (runs 3, 4 died on a 429);
* a run that stops publishes what it finished, and says why (run 3: "no report was written" over six results).
"""
from __future__ import annotations

import copy
import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from pramanyx.agent.report_checks import reconcile_with_tables

TRAFFIC = json.loads((Path(__file__).parents[1] / "fixtures" / "deep_audit_traffic_age_rows.json").read_text())


def _report(**prose) -> dict:
    finding = {"finding_id": "f", "title": "Traffic Source × Age Band Contribution", "columns": TRAFFIC["columns"],
               "rows": copy.deepcopy(TRAFFIC["rows"]), "claim": prose.get("claim", ""),
               "interpretation": prose.get("interpretation", ""), "key_numbers": prose.get("key_numbers", []),
               "error": None}
    totals = {"finding_id": "t", "title": "Volume", "error": None,
              "columns": ["observation_period", "comparison_period", "obs_revenue", "comp_revenue", "revenue_change"],
              "rows": [["Q3_2026", "Q2_2026", "901637.94", "726082.74", "175555.20"]], "interpretation": "",
              "claim": "", "key_numbers": []}
    return {"headline": prose.get("headline", ""), "executive_summary": prose.get("summary", ""),
            "closing_summary": "", "phases": [{"phase_id": "d", "summary": prose.get("phase_summary", ""),
                                               "findings": [totals, finding]}]}


# ── prose against the report's own tables ─────────────────────────────────────────────────────────────────────────

def test_a_group_total_the_rows_contradict_is_rewritten_and_said():
    """Run 1, word for word: the Search rows add up to $111,988 (63.8% of the change); Organic's to $35,497 (20.2%)."""
    r = _report(interpretation="Search traffic contributed $100.1K (57.0% of total change) spread across all seven "
                               "age bands, led by 45-54 (+$25.7K, 14.6%). Organic Search added $31.5K (17.9%) across "
                               "age bands.")
    fixes = reconcile_with_tables(r)
    f = r["phases"][0]["findings"][1]
    assert f["interpretation"].startswith("Search traffic contributed $112.0K (63.8% of total change)")
    assert "led by 45-54 (+$25.7K, 14.6%)" in f["interpretation"], "a row's own figures stand"
    assert "Organic Search added $35.5K (20.2%)" in f["interpretation"]
    assert [(x["was"], x["now"]) for x in fixes] == [("$100.1K", "$112.0K"), ("57.0%", "63.8%"),
                                                     ("$31.5K", "$35.5K"), ("17.9%", "20.2%")]
    assert f["trust_caveat"].startswith("Corrected against its own table: “$100.1K” read $112.0K in the "
                                        "rows for Search")


def test_a_band_range_names_the_bands_inside_it():
    """'Search 35–64' was given as $76.8K, $72.8K and '50%' in one report; its rows give $60,983, 34.7%."""
    r = _report(summary="Search traffic across age bands 35–64 contributed $76.8K (43.7% of total change).",
                phase_summary="Search traffic across age bands 35–64 contributed 50% of the total revenue increase.",
                key_numbers=[{"label": "Search 35-64 combined", "value": "+$72,828", "delta": None}])
    reconcile_with_tables(r)
    assert "contributed $61.0K (34.7% of total change)" in r["executive_summary"]
    assert "Corrected against its own table" in r["executive_summary"], "a correction is said, never silent"
    assert r["phases"][0]["summary"].startswith("Search traffic across age bands 35–64 contributed 35% of the total")
    assert r["phases"][0]["findings"][1]["key_numbers"][0]["value"] == "+$60,983"


def test_a_named_period_reads_its_own_row():
    r = _report(interpretation="Revenue reached $901.6K, up 24.2% from Q2 2026 ($726.3K implied).")
    reconcile_with_tables(r)
    assert "($726.1K implied)" in r["phases"][0]["findings"][1]["interpretation"]


def test_a_whole_table_total_said_of_one_group_is_contradicted():
    """Run 5: "the full Mytheresa GMV change of €270.8K" was all four platforms' change."""
    r = {"headline": "", "closing_summary": "", "phases": [{"summary": "", "findings": [{
        "columns": ["platform", "gmv_change"], "error": None,
        "rows": [["Mytheresa", "70913"], ["NET-A-PORTER", "90000"], ["YOOX", "60000"], ["MR PORTER", "49880"]]}]}],
        "executive_summary": "The attribution covers the full Mytheresa GMV change of €270.8K in the orders table."}
    reconcile_with_tables(r)
    assert "Mytheresa GMV change of €70.9K" in r["executive_summary"]


def test_true_figures_are_left_alone():
    """A row's cell, a total said as one, a statistic of the rows and a figure named by no row are not touched."""
    text = ("Search 45-54 led with +$25.7K (14.6% of total change), of the $175.6K total increase. "
            "Search 45-54 revenue is 2.6σ above the segment mean ($114.0K vs mean $25.8K). Margins rose 3.1%.")
    r = _report(interpretation=text)
    assert reconcile_with_tables(r) == []
    assert r["phases"][0]["findings"][1]["interpretation"] == text
    assert "trust_caveat" not in r["phases"][0]["findings"][1]


def test_a_year_or_a_band_is_never_read_as_a_figure():
    r = _report(interpretation="Q3 2026 recorded 10,821 orders versus 8,645 in Q2 2026, a rise of 2,176 orders.")
    assert reconcile_with_tables(r) == []


# ── a change tested as a change ───────────────────────────────────────────────────────────────────────────────────

def test_a_change_is_tested_as_volume_value_and_total():
    from pramanyx.tools.stats import change_sentence, change_significance
    tests = change_significance(n_before=12225, n_after=15554, mean_before=59.39, mean_after=57.97,
                                sd_before=60.0, sd_after=59.0, days_before=91, days_after=92)
    by = {t.part: t for t in tests}
    assert set(by) == {"total", "volume", "value"}
    assert by["volume"].significant and by["volume"].statistic > 15            # 134 → 169 order lines a day
    assert by["value"].statistic_name == "Welch t" and abs(by["value"].effect) < 0.2       # a negligible effect
    assert by["total"].significant
    said = change_sentence(tests, measure="revenue", rows="order items", per_day=True, money="$")
    assert said.startswith("Tested as a change: revenue moved +22.8% per day (z = 12.0, p < 0.001)") and "a real change, not noise." in said
    assert "Welch t = " in said and "effect size d = -0.02, negligible" in said


def test_no_change_is_said_as_none():
    from pramanyx.tools.stats import change_sentence, change_significance
    tests = change_significance(n_before=1000, n_after=1010, mean_before=50.0, mean_after=50.2, sd_before=40.0,
                                sd_after=40.0)
    assert not any(t.significant for t in tests)
    assert "within what chance alone would give." in change_sentence(tests, measure="revenue", rows="orders",
                                                                       per_day=False)


def test_the_split_names_its_periods_and_measure_and_reads_the_spread():
    from pramanyx.agent.analyst import SPREAD_COLUMN, _attach_change_test, _change_sqls, change_names
    intake = {"metric_table": "thelook.order_items", "metric_sql": "SUM(sale_price)", "date_column": "created_at",
              "metric_label": "revenue", "observation_label": "Q3 2026", "comparison_label": "Q2 2026 (QoQ)",
              "observation_start": "2026-07-01", "observation_end": "2026-09-30",
              "comparison_start": "2026-04-01", "comparison_end": "2026-06-30"}
    names = change_names(intake)
    assert names == {"current": "Q3 2026", "before": "Q2 2026", "total": "revenue", "rows": "order_items",
                     "per_row": "revenue_per_order_item"}
    total = _change_sqls(intake, [])[0]
    assert "THEN 'Q3 2026'" in total and "THEN 'Q2 2026'" in total and "'before'" not in total
    assert f"STDDEV_SAMP(sale_price) AS {SPREAD_COLUMN}" in total
    finding = {"columns": ["period", "revenue", "order_items", "revenue_per_order_item", SPREAD_COLUMN],
               "rows": [["Q2 2026", 726082.74, 12225, 59.39, 60.0], ["Q3 2026", 901637.94, 15554, 57.97, 59.0]]}
    said = _attach_change_test(finding, intake)
    assert said.startswith("Tested as a change: revenue moved") and finding["stat_note"] == said
    assert finding["is_significant"] is True and {t["part"] for t in finding["change_test"]} == {"total", "volume",
                                                                                                 "value"}
    assert SPREAD_COLUMN not in finding["columns"] and all(len(r) == 4 for r in finding["rows"]), \
        "the spread was read for the test, not for the reader"


# ── a cohort whose window is open ─────────────────────────────────────────────────────────────────────────────────

COHORT_SQL = ("WITH first_orders AS (SELECT user_id, MIN(created_at) AS first_at FROM orders GROUP BY 1) "
              "SELECT DATE_TRUNC(f.first_at, MONTH) AS cohort_month, COUNT(DISTINCT f.user_id) AS users, "
              "COUNTIF(o.created_at <= TIMESTAMP_ADD(f.first_at, INTERVAL 90 DAY)) AS repeaters "
              "FROM first_orders f JOIN orders o USING (user_id) GROUP BY 1 ORDER BY 1")


def test_cohorts_whose_window_is_still_open_are_said_to_be():
    from pramanyx.sql.periods import open_cohort_windows
    rows = [["2026-07-01", 2000, 400], ["2026-08-01", 2217, 465], ["2026-09-01", 2357, 554],
            ["2026-10-01", 2000, 300], ["2026-11-01", 1900, 200]]
    said = open_cohort_windows(["cohort_month", "users", "repeaters"], rows, COHORT_SQL, today=date(2026, 12, 9))
    assert said.startswith("The cohorts from September 2026 on have not had 90 days yet")
    assert "no best, worst, ranking or trend" in said
    assert open_cohort_windows(["cohort_month", "users", "repeaters"], rows[:2], COHORT_SQL,
                               today=date(2026, 12, 9)) is None, "August's 90 days ended 29 November"


def test_a_window_counted_back_from_today_is_a_filter_not_an_outcome():
    from pramanyx.sql.periods import outcome_window_days
    assert outcome_window_days(COHORT_SQL) == 90
    assert outcome_window_days("SELECT MIN(d) FROM t WHERE d > CURRENT_DATE - INTERVAL 90 DAY") is None
    assert outcome_window_days("SELECT month, SUM(x) FROM t GROUP BY 1") is None


# ── a rate limit waited out ───────────────────────────────────────────────────────────────────────────────────────

class _Throttled(Exception):
    status_code = 429

    def __init__(self, retry_after=None):
        super().__init__("Error code: 429 - too many requests")
        self.response = SimpleNamespace(headers={"retry-after": retry_after} if retry_after else {})


def test_a_rate_limit_is_waited_out_at_the_providers_own_word(monkeypatch):
    from pramanyx.llm import provider
    calls, waits, slept = [], [], []

    def call():
        calls.append(1)
        if len(calls) < 3:
            raise _Throttled("45")
        return "answered"
    clock = {"t": 0.0}
    monkeypatch.setattr(provider.time, "monotonic", lambda: clock["t"])

    def sleep(s):
        slept.append(s)
        clock["t"] += s
    got = provider.patiently(call, waits=(5.0, 10.0), on_wait=lambda w, n, of: waits.append((w, n, of)), sleep=sleep)
    assert got == "answered" and len(calls) == 3
    assert waits == [(45.0, 1, 2), (45.0, 2, 2)], "the provider's Retry-After header, when longer than ours"
    assert sum(slept) == pytest.approx(90.0)


def test_a_rate_limit_that_outlasts_every_wait_raises_and_other_errors_at_once(monkeypatch):
    from pramanyx.llm import provider
    monkeypatch.setattr(provider.time, "monotonic", lambda: 0.0)
    with pytest.raises(_Throttled):
        provider.patiently(lambda: (_ for _ in ()).throw(_Throttled()), waits=(0.0,), sleep=lambda s: None)
    tries = []

    def broken():
        tries.append(1)
        raise ValueError("bad request")
    with pytest.raises(ValueError):
        provider.patiently(broken, waits=(0.0, 0.0), sleep=lambda s: None)
    assert tries == [1]


def test_wrap_up_during_a_wait_hands_back_none(monkeypatch):
    from pramanyx.llm import provider
    clock = {"t": 0.0}
    monkeypatch.setattr(provider.time, "monotonic", lambda: clock["t"])
    got = provider.patiently(lambda: (_ for _ in ()).throw(_Throttled()), waits=(30.0,), finish_now=lambda: True,
                             sleep=lambda s: clock.__setitem__("t", clock["t"] + s))
    assert got is None


# ── a stopped run publishes what it finished ──────────────────────────────────────────────────────────────────────

def _stages():
    return [{"phase_id": "intake", "phase_name": "Question Intake", "summary": "Measuring returns.", "findings": [],
             "status": "complete"},
            {"phase_id": "adhoc_1", "phase_name": "Return rate by category", "status": "complete",
             "summary": "Jeans returned 9.45% of items in 2026.",
             "findings": [{"finding_id": "a", "title": "Return rate by category", "sql": "SELECT 1",
                           "columns": ["category", "return_rate"], "rows": [["Jeans", "0.0945"], ["All", "0.1039"]],
                           "row_count": 2, "error": None, "interpretation": "", "key_numbers": [], "claim": ""}]}]


def test_a_stopped_run_publishes_its_finished_stages_and_says_why():
    from pramanyx.agent.analyst import stopped_report
    state = {"question": "Is our Jeans return rate high?", "investigation_phases": _stages(), "_ada_intake": {}}
    report = stopped_report(state, "The model provider refused: rate limited (HTTP 429).")
    assert report is not None and report["degraded"] is True
    assert report["answered_early"] == ("Stopped before it finished: The model provider refused: rate limited (HTTP "
                                        "429). This report is what its 1 finished stage found; no conclusion was "
                                        "written.")
    assert [p["phase_id"] for p in report["phases"]] == ["intake", "adhoc_1"]
    assert stopped_report({"investigation_phases": _stages()[:1]}, "x") is None, "nothing measured, nothing to report"


def test_a_stopped_runs_report_is_its_record_and_is_drawn_on_reopening():
    from pramanyx.agent.analyst import stopped_report
    from pramanyx.db import history
    inv = history.create_investigation("Is our Jeans return rate high?", "conn-stop", session_id="sess-stop-1210")
    report = stopped_report({"question": "q", "investigation_phases": _stages()}, "It ran out of time.")
    assert history.stop_with_report(inv, "It ran out of time.", report) is True
    assert history.stop_with_report(inv, "again", report) is False, "only a running run is ended"
    row = history.get_investigation(inv)
    assert row["status"] == "failed" and row["error"] == "It ran out of time."
    (turn,) = [t for t in history.get_session_turns("sess-stop-1210") if t["id"] == inv]
    assert turn["deep_report"]["answered_early"].startswith("Stopped before it finished: It ran out of time")


def test_a_run_that_stopped_before_its_report_was_written_reopens_on_the_stages_it_kept():
    """Run 73eef705 (2026-12-10) stopped on a provider's 429 before stopped reports were written: it kept its eight stages
    as a partial record, and reopened — from Agent runs, and after a reload — as the library's retry transcript alone."""
    from pramanyx.db import history
    from pramanyx.routers.investigations import _turn_to_ui_messages
    dump = ("Stopped before answering (9 model calls, 7 queries): <failed_attempts> <generation number=\"1\"> <exception> "
            "Error code: 429 - {'status': 429, 'title': 'Too Many Requests'} </exception> <completion> None </completion> "
            "</generation> </failed_attempts> <last_exception> Error code: 429 - {'status': 429, 'title': 'Too Many "
            "Requests'} </last_exception> It had finished 2 stages (Question Intake, Return rate by category): 1 "
            "statement ran, 1 returned rows. They are kept on this run's Activity; no report was written.")
    inv = history.create_investigation("Our return rate in Jeans looks high.", "conn-stop", session_id="sess-kept-1210")
    history.fail_investigation(inv, "failed", dump, partial={"_report_type": "investigate", "phases": _stages()})
    (turn,) = [t for t in history.get_session_turns("sess-kept-1210") if t["id"] == inv]
    assert turn["deep_report"] is None and turn["stopped_stages"], "the stages are its record, kept as they were"
    _q, answer = _turn_to_ui_messages(turn)
    (report,) = [p["data"]["answer_report"] for p in answer["parts"] if p["type"] == "data-answer_report"]
    assert report["answered_early"] == ("Stopped before it finished: Error code: 429 - {'status': 429, 'title': 'Too "
                                        "Many Requests'}. This report is what its 1 finished stage found; no conclusion "
                                        "was written.")
    assert [p["phase_id"] for p in report["phases"]] == ["intake", "adhoc_1"]
    (error,) = [p["data"]["message"] for p in answer["parts"] if p["type"] == "data-error"]
    assert "<failed_attempts>" not in error and error.startswith(
        "This deep analysis ended as failed: Stopped before answering (9 model calls, 7 queries): Error code: 429")
    assert error.endswith("no report was written.")


# ── what an answer read, said by its tables ───────────────────────────────────────────────────────────────────────

def test_a_warehouse_statement_names_the_tables_it_read_never_its_steps():
    """A BigQuery cohort statement did not parse as DuckDB, and the fallback read no backticked name: the answer's
    Sources said nothing of `orders` (the deep-analysis audit, 2026-12-10)."""
    from pramanyx.routers.investigations import _extract_tables
    sql = ("WITH user_orders AS (SELECT user_id, created_at FROM `thelook.orders` WHERE status != 'Cancelled'), "
           "first_orders AS (SELECT user_id, MIN(created_at) AS first_at FROM user_orders GROUP BY user_id) "
           "SELECT DATE_TRUNC(DATE(f.first_at, 'Asia/Calcutta'), MONTH) AS cohort_month, COUNTIF(o.created_at > "
           "f.first_at) AS repeaters FROM first_orders f JOIN user_orders o USING (user_id) GROUP BY 1")
    assert _extract_tables(sql) == ["orders"]
    assert _extract_tables("SELECT 1 FROM a; SELECT 2 FROM `p.d.b` JOIN c") == ["a", "b", "c"]


def test_a_question_asked_on_a_table_is_about_that_table(monkeypatch):
    """The Apps audit's B6: asked on `orders`, "what share of the rows are cancelled?" was answered from `order_items`."""
    from pramanyx.agent import converse_tools
    from pramanyx.routers.investigations import _page_prose
    monkeypatch.setattr(converse_tools, "describe_table", lambda conn, args: {"table": "orders", "schema": "status"})
    said = _page_prose(SimpleNamespace(kind="table", id="orders"), "c")
    assert "is about `orders`: answer it from `orders`" in said


def _by_source(summary: str) -> dict:
    """The re-run's table: two quarters side by side, revenue and item counts, no change column."""
    return {"headline": "", "closing_summary": "", "executive_summary": summary, "phases": [{"summary": "", "findings": [{
        "columns": ["traffic_source", "q3_revenue", "q2_revenue", "q3_items", "q2_items"], "error": None,
        "rows": [["Search", "621020.39", "509032.60", "10631", "8554"], ["Organic", "143540.31", "108043.38", "2512", "1838"],
                 ["Facebook", "52062.70", "40814.95", "931", "676"], ["Display", "39601.53", "31161.63", "680", "527"],
                 ["Email", "45413.01", "37030.18", "800", "630"]]}]}]}


def test_a_change_between_two_period_columns_is_read_and_never_against_a_count():
    """The re-run of 2026-12-10 "corrected" a true "+$11.2K" for Facebook to 11,068 — three sources' Q2 item counts.
    A money figure is never read against a count, and Q3 minus Q2 of one measure is what a change is."""
    true = "Search contributed +$112.0K, followed by Organic (+$35.5K) and Facebook (+$11.2K)."
    r = _by_source(true)
    assert reconcile_with_tables(r) == [] and r["executive_summary"] == true
    r = _by_source("Search contributed +$100.1K, followed by Organic (+$35.5K).")
    reconcile_with_tables(r)
    assert r["executive_summary"].startswith("Search contributed +$112.0K, followed by Organic (+$35.5K).")


def test_the_comparison_period_is_said_by_its_name():
    from pramanyx.agent.investigate import _comparison_basis
    assert _comparison_basis({"comparison_label": "Q2 2026 (PoP)"}) == "Q2 2026"
    assert _comparison_basis({"comparison_label": "Q2 2026 (QoQ)"}) == "Q2 2026"


def test_the_whole_said_as_the_whole_stands_beside_a_named_row():
    """The re-run of 2026-12-10: "Jeans … contributing 14.9% of the total $175.6K increase" — the table's total, said as
    one — was "corrected" to Jeans's own $106.9K."""
    text = ("Jeans delivered the largest absolute gain at $26,145 (32.4% growth), contributing 14.9% of the total "
            "$175.6K increase.")
    r = {"headline": "", "executive_summary": "", "closing_summary": "", "phases": [{"summary": "", "findings": [{
        "columns": ["product_category", "obs_revenue", "comp_revenue", "abs_change", "pct_change",
                    "pct_contribution_to_total_change"], "error": None, "interpretation": text, "claim": "",
        "key_numbers": [],
        "rows": [["Jeans", "106871.88", "80726.75", "26145.13", "32.387", "14.893"],
                 ["Sweaters", "69382.69", "54799.28", "14583.41", "26.612", "8.307"],
                 ["Rest", "725383.37", "590556.71", "134826.66", "22.83", "76.80"]]}]}]}
    assert reconcile_with_tables(r) == []
    assert r["phases"][0]["findings"][0]["interpretation"] == text


# ── a claim that something is absent, read against the report's own tables (run 2a0e1d72) ──────────────────────────

def test_a_breakdown_said_to_be_absent_that_a_table_holds_is_dropped_and_said():
    """Run 2a0e1d72, word for word: "Traffic source breakdown not available in evidence" over a table of the traffic
    sources' revenue in both quarters; "other categories not reported in evidence" after a semicolon; and a data gap
    the same table fills."""
    r = _report(summary="By age band, 45-54 grew most. By product category, Jeans grew 32.4%; other age bands not "
                        "reported in evidence. Traffic source breakdown not available in evidence.")
    r["data_gaps"] = ["Traffic source revenue breakdown by quarter not provided in evidence.",
                      "New versus returning customer split is not available."]
    fixes = reconcile_with_tables(r)
    summary = r["executive_summary"]
    assert summary.startswith("By age band, 45-54 grew most. By product category, Jeans grew 32.4%. Dropped as untrue "
                              "against its own tables: ")
    assert "“Traffic source breakdown not available in evidence” — its table by traffic source holds 35 rows" in summary
    assert "“other age bands not reported in evidence” — its table by age band holds 35 rows" in summary
    assert r["data_gaps"] == ["New versus returning customer split is not available."], "a gap no table fills stays"
    assert sorted(x["where"] for x in fixes) == ["data_gaps[0]", "executive_summary", "executive_summary"]
    assert all(x["now"] == "" for x in fixes)


def test_an_absence_no_table_fills_stays_said():
    """What the tables do not hold is still said: a new-versus-returning split, transaction counts, a channel the
    table does not break down by."""
    words = ("New versus returning customer split is not available. The data does not contain transaction counts or "
             "average order values. Campaign breakdown not available in evidence.")
    r = _report(interpretation=words)
    assert reconcile_with_tables(r) == []
    assert r["phases"][0]["findings"][1]["interpretation"] == words


def test_a_finding_that_says_its_own_breakdown_is_missing_loses_the_clause_and_says_so():
    r = _report(interpretation="Search led every band; the evidence does not include a traffic source split.")
    reconcile_with_tables(r)
    f = r["phases"][0]["findings"][1]
    assert f["interpretation"] == "Search led every band."
    assert "Dropped as untrue against its own tables: “the evidence does not include a traffic source split”" \
        in f["trust_caveat"]


# ── "Dates used" on an answer that sets two periods against each other ──────────────────────────────────────────────

def test_an_answer_comparing_two_periods_states_both():
    """The coworker's "Our return rate in Jeans looks high — vs other categories and last year" compared 2026 with 2025
    and every card read "Dates used: 1 January 2025 to 31 December 2025" (2026-12-10)."""
    from datetime import datetime, timezone
    from pramanyx.kernel import clock as C
    now = datetime(2026, 12, 10, 6, 0, tzinfo=timezone.utc)
    jeans = C.period_read("Our return rate in Jeans looks high — vs other categories and last year; why?",
                          "Asia/Calcutta", now)
    assert jeans["said"] == ("Dates used: 1 January 2026 to 10 December 2026, compared with 1 January 2025 to "
                             "31 December 2025 — counted from today, 10 December 2026, on the Asia/Calcutta clock.")
    assert (jeans["start"], jeans["compared_start"], jeans["compared_end"]) == ("2026-01-01", "2025-01-01", "2025-12-31")
    both = C.period_read("How did revenue this year compare with last year?", "Asia/Calcutta", now)
    assert both["said"].startswith("Dates used: 1 January 2026 to 10 December 2026, compared with 1 January 2025")
    before = C.period_read("orders last month compared with the month before", "Asia/Calcutta", now)
    assert before["said"].startswith("Dates used: 1 November 2026 to 30 November 2026, compared with 1 October 2026 to "
                                     "31 October 2026 —")
    # one period, nothing set against it: one period said, as before
    for q, said in (("orders by status last month", "Dates used: 1 November 2026 to 30 November 2026 —"),
                    ("sales over last year", "Dates used: 1 January 2025 to 31 December 2025 —"),
                    ("Why did revenue change last quarter?", "Dates used: 1 July 2026 to 30 September 2026 —")):
        got = C.period_read(q, "Asia/Calcutta", now)
        assert got["said"].startswith(said) and "compared" not in got["said"] and "compared_start" not in got, q


# ── a running deep run's stages, for the coworker to draw ───────────────────────────────────────────────────────────

def test_a_running_runs_progress_lists_its_stages_in_words(monkeypatch):
    """The coworker drew "Asking: <question>" for the whole of a deep run (2026-12-10): a running run's progress now
    carries each step it has taken, in words."""
    from types import SimpleNamespace
    from pramanyx.kernel import ledger
    from pramanyx.routers import investigations as inv

    events = [
        {"name": "baseline", "ok": True, "row_count": None, "payload": {"tool": "baseline", "ok": True}},
        {"name": "run_sql", "ok": True, "row_count": 26, "payload": {"tool": "run_sql", "ok": True}},
        {"name": "run_sql", "ok": False, "row_count": None, "payload": {"tool": "run_sql", "ok": False}},
        {"name": "decompose", "ok": True, "row_count": 5, "payload": {"tool": "decompose", "ok": True}},
        {"name": "(answer held)", "ok": False, "row_count": None, "payload": {"tool": "(answer held)", "ok": False}},
    ]
    monkeypatch.setattr(ledger.Ledger, "default", classmethod(lambda cls: SimpleNamespace(
        session_events=lambda **kw: events)))
    got = inv._progress_of({"id": "r1", "trace_id": "t1", "started_at": ""})
    assert got["steps"] == 5 and got["last_step"] == "(answer held)"
    assert got["stages"] == ["Set the baseline and looked for anomalies", "Ran a query · 26 rows",
                             "Ran a query — it did not work", "Broke the metric into its drivers",
                             "Held its draft answer back, to measure again"]
