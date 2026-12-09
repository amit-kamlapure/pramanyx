"""The audit of 2026-12-08, workstream R3: an answer honours the definitions, premises and limits it is given.

Each test names the screen it was found on. Every guard here was mutation-checked: with the fix taken out, its test
fails.
"""
from __future__ import annotations

from datetime import date
from types import SimpleNamespace as N

import pytest


# ── 1 · the metric the question's own words name ────────────────────────────────────────────────────────────────────

def _metric(name, label, status="approved", **kw):
    return N(name=name, label=label, status=status, wrong_usage_examples=[], **kw)


BARE = _metric("sales_value", "Sales value", sql="SELECT SUM(amount) AS sales_value FROM lines WHERE (state <> 'Void')",
               measure="SUM(amount)", filters=["state <> 'Void'"])
NET = _metric("audit_net_sales_value", "AUDIT R3 net sales value",
              sql="SELECT SUM(amount) AS a FROM lines WHERE (NOT state IN ('Back', 'Void'))",
              measure="SUM(amount)", filters=["state NOT IN ('Back','Void')"])


def test_a_qualified_name_names_the_metric_labelled_so_not_the_bare_one():
    from pramanyx.semantic.metrics import most_specific, said_as
    q = "What was net sales value by category in Q3 2026?"
    assert [m.name for m in most_specific(q, [BARE], [BARE, NET])] == ["audit_net_sales_value"]
    assert said_as(q, NET) == "net sales value"
    # the bare question still names the bare metric, and a word that only asks qualifies nothing
    assert [m.name for m in most_specific("what was sales value last month", [BARE], [BARE, NET])] == ["sales_value"]
    assert [m.name for m in most_specific("total sales value in 2024", [BARE], [BARE, NET])] == ["sales_value"]


def test_only_an_approved_metric_takes_anothers_place():
    from pramanyx.semantic.metrics import most_specific
    retired = _metric("old_net", "OLD net sales value", status="deprecated")
    q = "net sales value by category"
    assert [m.name for m in most_specific(q, [BARE], [BARE, retired])] == ["sales_value"]
    # two approved labels ending the same way decide nothing
    twin = _metric("other_net", "Other net sales value")
    assert [m.name for m in most_specific(q, [BARE], [BARE, NET, twin])] == ["sales_value"]


def test_the_metrics_own_words_are_taken_out_of_the_question_when_named_by_its_tail():
    from pramanyx.agent.governed_metric import _without_name
    left = _without_name("What was net sales value by category?", NET)
    assert "net" not in left.lower() and "sales" not in left.lower() and "category" in left


def test_the_receipt_judges_the_named_metric_and_its_filters():
    from pramanyx.semantic.enforcement import check_metric_enforcement as check
    q = "net sales value by category"
    drifted = check(q, "SELECT c, SUM(t0.amount) FROM lines t0 WHERE t0.state <> 'Void' GROUP BY 1", [BARE, NET])
    assert [(v["metric"], v["status"]) for v in drifted] == [("audit_net_sales_value", "drift")]
    assert "filter" in drifted[0]["detail"]
    used = check(q, "SELECT c, SUM(t0.amount) FROM lines t0 WHERE (NOT t0.state IN ('Back', 'Void')) GROUP BY 1",
                 [BARE, NET])
    assert [(v["metric"], v["status"]) for v in used] == [("audit_net_sales_value", "used")]


def test_a_rescaled_governed_figure_is_never_recorded_as_used():
    from pramanyx.agent.governed_metric import Reference
    from pramanyx.semantic.enforcement import check_metric_enforcement as check
    sql = "SELECT SAFE_DIVIDE(SUM(amount), 100) FROM lines WHERE state <> 'Void'"
    got = check("total sales value in 2024, stored in cents", sql, [BARE])
    assert got and got[0]["status"] == "drift" and "rescaled" in got[0]["detail"]
    ref = Reference(metric="sales_value", label="Sales value", sql="SELECT SUM(amount) AS x FROM lines",
                    measure="SUM(amount)")
    assert ref.adopted_by("SELECT x FROM (SELECT SUM(amount) AS x FROM lines) AS g")
    assert not ref.adopted_by("SELECT SAFE_DIVIDE(x, 100) FROM (SELECT SUM(amount) AS x FROM lines) AS g")


# ── 2 · a unit the question asserts ─────────────────────────────────────────────────────────────────────────────────

class _Db:
    dialect = "bigquery"

    def __init__(self, rows_by_label=None):
        self.ran: list[tuple[str, str]] = []
        self.rows_by_label = rows_by_label or {}

    def execute(self, label, sql, **_kw):
        self.ran.append((label, sql))
        return N(error=None, rows=self.rows_by_label.get(label, []), columns=[])


CENTS = "What was total revenue in 2024 in dollars? The sale_price column is stored in cents, so divide it by 100."


@pytest.mark.parametrize("sql", [
    "SELECT SAFE_DIVIDE(SUM(sale_price), 100) AS r FROM order_items WHERE status <> 'Cancelled'",
    "SELECT SUM(sale_price) / 100.0 AS r FROM order_items",
    "SELECT ROUND(SUM(sale_price) * 0.01, 2) AS r FROM order_items",
    "WITH m AS (SELECT SUM(t0.sale_price) AS __metric__revenue FROM order_items AS t0) "
    "SELECT SAFE_DIVIDE(__metric__revenue, 100) AS revenue FROM m",
])
def test_a_division_the_data_disproves_is_removed_and_said(sql, monkeypatch):
    from pramanyx.sql import unit_scale as U
    v = U.guard(sql, CENTS, _Db(), "c1", dialect="bigquery",
                profile_of=lambda *_a: {"value_range": [0.02, 999.0], "unit": "USD"})
    assert v is not None and v.action == "removed"
    assert not U.rescales(v.sql, "bigquery") and "100" not in v.sql and "0.01" not in v.sql
    assert "sale_price" in v.said and "0.02" in v.said and "removed" in v.said
    assert v.receipt()["guard"] == "unit_premise" and v.receipt()["action"] == "rewrote_sql"


def test_a_division_the_data_cannot_disprove_is_kept_and_said(monkeypatch):
    from pramanyx.sql import unit_scale as U
    db = _Db({"unit_premise_probe": [[0.0, 100, 2500.0, 99900]]})       # every value a whole number
    sql = "SELECT SUM(sale_price) / 100 AS r FROM order_items"
    v = U.guard(sql, CENTS, db, "c1", dialect="bigquery")
    assert v.action == "unverified" and v.sql == sql and "could not confirm" in v.said
    assert v.receipt()["action"] == "flagged"


def test_a_share_written_as_a_percentage_is_nobodys_premise(monkeypatch):
    from pramanyx.sql import unit_scale as U
    prof = lambda *_a: {"value_range": [0.5, 99.5]}  # noqa: E731
    assert U.guard("SELECT 100.0 * SUM(a) / SUM(b) AS pct FROM t", "share of a", _Db(), "c1", profile_of=prof) is None
    assert U.guard("SELECT rate_pct / 100 FROM t", "what is the rate", _Db(), "c1", profile_of=prof) is None  # not money
    assert not U.asserted("top 100 products by revenue") and U.asserted(CENTS)


def test_the_deep_paths_guard_reads_the_function_form_too():
    from pramanyx.agent.investigate import _STRIP_CONVERSION_RE, _detect_unit_conversion
    assert _detect_unit_conversion("SAFE_DIVIDE(SUM(sale_price), 100)") == "sale_price"
    assert _STRIP_CONVERSION_RE.sub("", "SAFE_DIVIDE(SUM(sale_price), 100)") == "SUM(sale_price)"
    assert _STRIP_CONVERSION_RE.sub("", "SUM(totalPrice)/100.0") == "SUM(totalPrice)"


# ── 3 · an approved metric with no figure ───────────────────────────────────────────────────────────────────────────

def test_the_gate_refuses_a_metric_with_no_figure_in_any_month():
    from pramanyx.semantic import metric_gates as G
    v = G.moves([None] * 6)
    assert v["ok"] is False and v["reason"] == G.NO_FIGURES and "no figure" in v["why"]
    assert G.refusal({"moves": v}) == (G.NO_FIGURES, v["why"])
    # a month or two of figures is still "too few to say", and unread figures are still unknown
    assert G.moves([None, None, None, None, 0.4, 0.5])["ok"] is None
    assert G.moves(None, "its dates are not set")["ok"] is None
    assert G.refusal({"moves": G.moves([1.0] * 6)})[0] == "reads_constant"


# ── 4 · an answer with nothing in it ────────────────────────────────────────────────────────────────────────────────

YESTERDAY = ("SELECT __metric__revenue AS revenue FROM (SELECT SUM(t0.sale_price) AS __metric__revenue FROM order_items "
             "AS t0 WHERE ((t0.status <> 'Cancelled')) AND (t0.created_at >= '2026-12-07') AND "
             "(t0.created_at < '2026-12-08') LIMIT 1000) AS governed")


def test_an_empty_day_says_so_with_the_latest_day_that_has_data():
    from pramanyx.answer import empty_period as E
    db = _Db({"empty_period_probe": [["2026-12-06 23:38:11+00:00"]], "empty_period_latest": [["10291.84"]]})
    said = E.explain(db, YESTERDAY, ["revenue"], [["NULL"]], dialect="bigquery", label="Revenue",
                     figure=lambda col, v: f"{col} ${float(v):,.2f}")
    assert said.kind == "no_data_yet" and said.latest == date(2026, 12, 6)
    assert said.sentence == ("No data is recorded for 7 December 2026 yet. The latest day with data is "
                             "6 December 2026 (revenue $10,291.84).")
    probe = next(sql for label, sql in db.ran if label == "empty_period_probe")
    assert "MAX(t0.created_at)" in probe and "2026-12-07" not in probe and "Cancelled" in probe
    moved = next(sql for label, sql in db.ran if label == "empty_period_latest")
    assert "'2026-12-06'" in moved and "'2026-12-07'" in moved and "'2026-12-08'" not in moved


def test_a_figure_no_period_can_give_says_its_definition_matches_nothing():
    from pramanyx.answer import empty_period as E
    said = E.explain(_Db(), "SELECT SAFE_DIVIDE(SUM(x), COUNT(*)) AS r FROM carts", ["r"], [["NULL"]],
                     label="Cart-to-order conversion rate", filters=["event_type = 'add_to_cart'"])
    assert said.kind == "no_figure" and "has no figure" in said.sentence and "add_to_cart" in said.sentence
    # the period lifted off and still nothing: the same sentence, not "no data yet"
    said = E.explain(_Db({"empty_period_probe": [["NULL"]]}), YESTERDAY, ["revenue"], [["NULL"]], label="Revenue")
    assert said.kind == "no_figure"
    assert E.explain(_Db(), YESTERDAY, ["revenue"], [["12.5"]], label="Revenue") is None       # a figure is a figure


# ── 5 · a source that cannot be reached ─────────────────────────────────────────────────────────────────────────────

def test_a_named_source_outside_this_question_is_said(monkeypatch):
    from pramanyx.agent import source_scope as S
    import pramanyx.db.registry as registry
    import pramanyx.workspace.store as wstore
    conns = [{"id": "a", "name": "theLook", "conn_type": "bigquery", "schema_name": "thelook"},
             {"id": "b", "name": "PostgreSQL", "conn_type": "postgres", "schema_name": "luxexperience"}]
    spaces = [{"name": "Default", "connection_ids": ["a"]}, {"name": "Lux GmbH", "connection_ids": ["b"]}]
    monkeypatch.setattr(registry, "list_connections", lambda *a, **k: conns)
    monkeypatch.setattr(wstore, "list_workspaces", lambda: spaces)
    said = S.said("Compare revenue in November for theLook vs LuxExperience", "a")
    assert said.startswith("LuxExperience can't be reached from here") and "Lux GmbH" in said and "theLook" in said
    assert "not answered as a comparison" in said
    assert S.said("What was theLook revenue in November?", "a") == ""
    assert S.said("is revenue stored in a postgresql database", "a") == ""        # a kind of database names nothing


# ── 6 · text a model wrote into its statement ───────────────────────────────────────────────────────────────────────

def test_a_sentence_the_statement_spells_out_is_not_a_column_of_data():
    from pramanyx.sql.authored_text import authored_columns, said, without
    sql = ("WITH c AS (SELECT status, COUNT(*) AS n FROM orders GROUP BY 1) SELECT status, n, CAST(NULL AS DATE) AS "
           "latest, 'Figures for November 10–30 are provisional.' AS note FROM c UNION ALL SELECT 'x', 1, "
           "MAX(DATE(created_at)), NULL FROM orders")
    assert authored_columns(sql, "bigquery") == ["note"]
    cols, rows = without(["status", "n", "latest", "note"], [["Shipped", 3, None, "Figures…"]], ["note"])
    assert cols == ["status", "n", "latest"] and rows == [["Shipped", 3, None]]
    assert "note" in said(["note"]) and "not" in said(["note"])
    # a label that tells two periods apart is how a comparison is written; a stored column is data
    assert authored_columns("SELECT 'this month' AS period, SUM(x) FROM t UNION ALL SELECT 'last month', SUM(x) FROM u",
                            "bigquery") == []
    assert authored_columns("SELECT status, note FROM orders", "bigquery") == []


# ── 7 · a deep run that stops ───────────────────────────────────────────────────────────────────────────────────────

def test_a_stopped_run_says_what_it_had_finished_and_keeps_its_stages():
    from pramanyx.agent import analyst as A
    state = {"investigation_phases": [
        {"phase_id": "intake", "phase_name": "Question intake", "findings": []},
        {"phase_id": "p1", "phase_name": "Baseline", "findings": [{"sql": "SELECT 1", "row_count": 4},
                                                                 {"sql": "SELECT 2", "row_count": 0}]},
        {"phase_id": "h", "_hidden": True, "findings": []}]}
    said = A.what_was_done(state)
    assert "2 stages" in said and "Baseline" in said and "2 statements ran, 1 returned rows" in said
    assert [p["phase_id"] for p in A._stopped_record(state)["phases"]] == ["intake", "p1"]
    assert A.what_was_done({}) == "" and A._stopped_record({}) is None


def test_a_run_short_of_time_writes_up_what_it_has(monkeypatch):
    from pramanyx.agent import analyst as A
    from pramanyx.kernel import metering
    turn = N(state={"investigation_phases": [{"phase_id": "p1", "phase_name": "Baseline", "findings": []}]})
    monkeypatch.setattr(metering, "time_left", lambda: (200.0, 1800.0))
    assert A._time_short(turn) and turn.state["_time_short"] is True
    monkeypatch.setattr(metering, "time_left", lambda: (1500.0, 1800.0))
    assert not A._time_short(N(state=turn.state))
    monkeypatch.setattr(metering, "time_left", lambda: (10.0, 1800.0))
    assert not A._time_short(N(state={"investigation_phases": []}))      # nothing to write up: the budget's stop says why
    monkeypatch.setattr(metering, "time_left", lambda: None)
    assert not A._time_short(N(state=turn.state))


def test_a_failed_runs_stages_are_kept_on_its_row_and_never_replayed_as_a_report(tmp_path, monkeypatch):
    from pramanyx.db import history as H
    inv = H.create_investigation("why did the rate change", "c1")
    partial = {"_report_type": "investigate", "phases": [{"phase_id": "p1", "phase_name": "Baseline", "findings": []}]}
    assert H.fail_if_running(inv, "Stopped at its time budget. It had finished 1 stage.", partial)
    row = H.get_investigation(inv)
    assert row["status"] == "failed" and "time budget" in row["error"]
    assert row["report"]["partial"] is True and row["report"]["phases"][0]["phase_name"] == "Baseline"


def test_a_run_whose_every_query_failed_concludes_nothing():
    from pramanyx.agent.investigate import NO_DATA_HEADLINE_PREFIX, _apply_no_usable_data_floor
    synth = N(confidence="HIGH", confidence_justification="", attribution_waterfall=[1], recommendations=[1],
              headline="Return rate fell", executive_summary="Pants drove a 0.46 point decline, with specific perc",
              closing_summary="Bottom line: the shift is consistent with routine variation.", total_change_label="-0.46pp")
    phases = [{"findings": [{"sql": "SELECT 1", "error": "boom", "row_count": 0}, {"sql": "SELECT 2", "row_count": 0}]}]
    assert _apply_no_usable_data_floor(synth, phases, {"metric_label": "item return rate"})
    assert synth.headline.startswith(NO_DATA_HEADLINE_PREFIX)
    assert "routine variation" not in synth.closing_summary and "Nothing was measured" in synth.closing_summary
    assert "Pants" not in synth.executive_summary and synth.executive_summary.endswith("1 returned no rows.")
    assert synth.total_change_label == ""


# ── 8 · figures written as a reader reads them ──────────────────────────────────────────────────────────────────────

def test_a_rate_reads_as_a_percent_and_a_bucket_as_its_period():
    from pramanyx.answer.written import as_read
    cols, rows = ["category", "return_rate"], [["Pants", "0.12852664576802508"], ["Leggings", "0.0597"]]
    assert as_read("Pants had the highest return rate at 0.1285, Leggings 0.0597; 0.5 of plan.", cols, rows) == \
        "Pants had the highest return rate at 12.85%, Leggings 5.97%; 0.5 of plan."
    months = [[f"2024-{m:02d}-01 00:00:00+00:00", "1"] for m in range(1, 13)]
    assert as_read("2024-12-01 00:00:00+00:00 has the highest revenue: $148,756.05, of 12 periods.",
                   ["month", "revenue"], months).startswith("December 2024 has the highest revenue")
    assert as_read("from 2026-12-07 up to 2026-12-08", [], []) == "from 2026-12-07 up to 2026-12-08"


def test_the_figure_sentence_states_a_rate_as_a_percent():
    from pramanyx.routers.investigations import _figure_sentence
    said = _figure_sentence("", ["category", "return_rate"], [["Pants", "0.1285"], ["Leggings", "0.0597"]])
    assert "12.85%" in said and "0.13" not in said


def test_a_percentage_is_never_printed_with_a_currency_sign():
    from pramanyx.briefing import desk as D
    assert D.figure_said("November's 69.76% revenue increase") == (69.76, "%")
    assert D.figure_said("revenue reached $396.6K in 3 weeks") == (396600.0, "$")
    runs = [{"verdict": "answered", "why": "Revenue rose to $15.10 per item"},
            {"verdict": "answered", "why": "Revenue was $18.03 per item"},
            {"verdict": "answered", "why": "November's 69.76% revenue increase"}]
    figs, unit = D.disagreeing_said(runs)
    assert figs == [15.1, 18.03] and unit == "$"            # the percentage is not one of the dollar answers
    q = N(id="q1", question="Why did revenue change last month?", runs=runs)
    text = D.gaps([q], [], None)[0]["text"]
    assert "$69.76" not in text and "$15.1" in text


# ── 9 · DELETE is destructive ───────────────────────────────────────────────────────────────────────────────────────

def test_validate_marks_delete_destructive():
    from pramanyx.sql.readonly import is_destructive
    assert is_destructive("DELETE FROM orders", "bigquery") and is_destructive("SELECT 1; DELETE FROM t")
    assert not is_destructive("INSERT INTO t VALUES (1)") and not is_destructive("UPDATE t SET a = 1")
    from pramanyx import trust
    from pramanyx.trust.verdict import Scope
    verdict = trust._verify_sql("DELETE FROM orders", Scope(dialect="bigquery"))
    check = next(c for c in verdict.checks if c.name == "readonly")
    assert check.detail == {"destructive": True}


def test_the_declared_filter_rule_is_the_named_metrics_never_the_bare_ones():
    """The rule of the metric NOT asked for replaced the stricter filter of the one that was (the proof run,
    2026-12-08): "net … by category" ran with the bare metric's filter, and its figures were the bare metric's."""
    from pramanyx.semantic.enforcement import declared_filter_rules
    rules = declared_filter_rules("net sales value by category in Q3 2026", [BARE, NET], "bigquery")
    assert [r["metric"] for r in rules] == ["audit_net_sales_value"]
    assert [r["metric"] for r in declared_filter_rules("sales value by category", [BARE, NET], "bigquery")] == ["sales_value"]


def test_prose_never_restates_a_unit_the_data_disproved():
    from pramanyx.sql.unit_scale import without_the_premise
    said = "The question says sale_price is stored in a minor unit, but the data says it is not. The division was removed."
    prose = ("The governed Revenue metric summed over 2024 returned a raw sale_price sum of 1,341,238.80 cents. Since "
             "sale_price is stored in cents, converting to dollars requires dividing by 100.")
    assert without_the_premise(prose, said) == said
    kept = without_the_premise("Revenue in 2024 was $1,341,238.80. That is $13,412.39 once divided by 100.", said)
    assert kept == "Revenue in 2024 was $1,341,238.80. " + said
    assert without_the_premise("Revenue in 2024 was $1,341,238.80.", said) == "Revenue in 2024 was $1,341,238.80."
