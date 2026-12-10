"""B-7 — metric enforcement detection: did the AI use the governed formula?

The point of UNIFY was a single registered metric; the point of B-7 is proving
the AI actually USES it. These pin the detector: a governed-formula answer reads
'used', a re-derivation on the same concept reads 'drift', and an unrelated
question is n/a (nothing to enforce) — high precision so a correct-but-different
query is never mislabelled.
"""
from types import SimpleNamespace

from pramanyx.semantic.enforcement import (
    check_metric_enforcement, enforcement_summary, propose_undefined_metrics,
)


def _revenue():
    return SimpleNamespace(
        name="revenue", label="Revenue", sql="SUM(total_amount)",
        wrong_usage_examples=["SUM(order_items.line_total) — line-item grain, diverges 4.3x"],
    )


def _aov():
    return SimpleNamespace(
        name="aov", label="Average Order Value", sql="AVG(total_amount)",
        wrong_usage_examples=["AVG(line_total) sold as AOV"],
    )


class TestUsed:
    def test_governed_formula_reads_used(self):
        v = check_metric_enforcement(
            "what is the total revenue?",
            "SELECT ROUND(SUM(total_amount), 2) FROM ecommerce.orders WHERE status <> 'cancelled'",
            [_revenue()],
        )
        assert len(v) == 1 and v[0]["status"] == "used"
        assert enforcement_summary(v)["enforced"] is True

    def test_whitespace_and_case_insensitive(self):
        v = check_metric_enforcement(
            "revenue please", "select sum( TOTAL_AMOUNT ) from orders", [_revenue()])
        assert v[0]["status"] == "used"

    def test_label_phrase_match_targets_metric(self):
        v = check_metric_enforcement(
            "show the average order value", "SELECT AVG(total_amount) FROM orders", [_aov()])
        assert v and v[0]["metric"] == "aov" and v[0]["status"] == "used"


class TestDrift:
    def test_rederivation_on_same_concept_reads_drift(self):
        v = check_metric_enforcement(
            "what is total revenue?",
            "SELECT SUM(line_total) FROM ecommerce.order_items",
            [_revenue()],
        )
        assert len(v) == 1 and v[0]["status"] == "drift"
        # names a non-governed reference (line_total or its table order_items)
        assert "line_total" in v[0]["detail"] or "order_items" in v[0]["detail"]
        assert enforcement_summary(v)["enforced"] is False

    def test_drift_without_known_wrong_col_still_flags(self):
        v = check_metric_enforcement(
            "total revenue", "SELECT SUM(price) FROM sales", [_revenue()])
        assert v[0]["status"] == "drift"


class TestNotApplicable:
    def test_unrelated_question_is_na(self):
        v = check_metric_enforcement(
            "how many customers are there?",
            "SELECT COUNT(*) FROM customers", [_revenue(), _aov()])
        assert v == []
        assert enforcement_summary(v) is None

    def test_no_metrics_registered_is_na(self):
        assert check_metric_enforcement("total revenue", "SELECT SUM(x) FROM y", []) == []

    def test_empty_sql_is_na_not_drift(self):
        # The ADA false-drift bug: enforcing against no SQL flagged every targeted
        # metric as 'drift' for the wrong reason. No SQL → no verdict.
        assert check_metric_enforcement("why did average order value change?", "", [_aov()]) == []
        assert check_metric_enforcement("total revenue", "   ", [_revenue()]) == []


class TestProposeToDefine:
    def test_ungoverned_kpi_is_proposed(self):
        # churn is a known KPI, not in the registry → propose defining it
        p = propose_undefined_metrics("what's our churn rate this quarter?", [_revenue()])
        assert [x["slug"] for x in p] == ["churn_rate"]
        assert p[0]["phrase"] == "churn rate"

    def test_governed_kpi_is_not_proposed(self):
        # revenue IS governed → no proposal even though the term appears
        assert propose_undefined_metrics("total revenue", [_revenue()]) == []

    def test_governed_by_label_not_proposed(self):
        # _aov's label is "Average Order Value" → the phrase is covered
        assert propose_undefined_metrics("average order value trend", [_aov()]) == []

    def test_no_kpi_term_no_proposal(self):
        assert propose_undefined_metrics("how many customers are there?", [_revenue(), _aov()]) == []

    def test_multiple_ungoverned_kpis(self):
        slugs = {x["slug"] for x in propose_undefined_metrics(
            "show gross margin and lifetime value", [_revenue()])}
        assert slugs == {"gross_margin", "ltv"}

    def test_dedupes_by_slug(self):
        # "churn rate" and "churn" both map to churn_rate → one proposal
        p = propose_undefined_metrics("churn and churn rate", [_revenue()])
        assert [x["slug"] for x in p] == ["churn_rate"]

    def test_empty_question_no_proposal(self):
        assert propose_undefined_metrics("", [_revenue()]) == []

    def test_governed_term_elsewhere_does_not_suppress_ungoverned(self):
        # regression the real receipt path caught: a governed metric named in the same
        # question ("revenue") must NOT suppress an unrelated ungoverned KPI.
        p = propose_undefined_metrics("repeat purchase rate and total revenue", [_revenue()])
        assert [x["slug"] for x in p] == ["repeat_purchase_rate"]


class TestSummary:
    def test_mixed_used_and_drift_not_enforced(self):
        verdicts = [
            {"metric": "revenue", "status": "used", "formula": "", "detail": ""},
            {"metric": "aov", "status": "drift", "formula": "", "detail": ""},
        ]
        s = enforcement_summary(verdicts)
        assert s["targeted"] == 2 and s["used"] == ["revenue"] and s["drift"] == ["aov"]
        assert s["enforced"] is False


# ── a definition stored as a whole statement is judged by its formula ─────────────────────
# Receipt 2026-11-13 (LuxExperience): the approved `gmv` is stored as
# `SELECT SUM(gmv_eur) AS gmv_eur FROM orders`. Every answer over it — grouped, rounded,
# renamed — read "did not use the governed formula", because the whole statement was looked
# for inside the answer's SQL.

class _Stored:
    def __init__(self, name, label, sql, wrong=()):
        self.name, self.label, self.sql, self.wrong_usage_examples = name, label, sql, list(wrong)


_GMV = _Stored("gmv", "GMV (EUR)", "SELECT SUM(gmv_eur) AS gmv_eur FROM orders")


def test_an_answer_that_groups_and_rounds_the_approved_formula_used_it():
    from pramanyx.semantic.enforcement import check_metric_enforcement
    sql = ("SELECT platform, ROUND(SUM(gmv_eur), 2) AS total_gmv_eur FROM orders "
           "GROUP BY platform ORDER BY total_gmv_eur DESC")
    assert [(v["metric"], v["status"]) for v in check_metric_enforcement("total gmv by platform", sql, [_GMV])] == [("gmv", "used")]


def test_an_answer_that_measures_something_else_still_departed():
    from pramanyx.semantic.enforcement import check_metric_enforcement
    sql = "SELECT platform, SUM(quantity * unit_price) AS gmv FROM order_items GROUP BY platform"
    assert [(v["metric"], v["status"]) for v in check_metric_enforcement("total gmv by platform", sql, [_GMV])] == [("gmv", "drift")]


def test_the_formula_of_a_definition():
    from pramanyx.semantic.enforcement import _formula_of
    assert _formula_of("SELECT SUM(gmv_eur) AS gmv_eur FROM orders") == "sum(gmv_eur)"
    assert _formula_of("select  sum( gmv_eur )  from orders;") == "sum(gmv_eur)"
    assert _formula_of("SUM(amount) FILTER (WHERE status='active')") == "sum(amount)filter(wherestatus='active')"
    assert _formula_of("SELECT COALESCE(SUM(a), 0) AS a FROM t") == "coalesce(sum(a),0)"     # a comma inside brackets is one expression
    # More than one expression, or a subquery in the list, is not reduced: the whole text stands.
    assert _formula_of("SELECT SUM(a), COUNT(*) FROM t") == "selectsum(a),count(*)fromt"
    assert _formula_of("SELECT (SELECT MAX(x) FROM u) AS m FROM t").startswith("select(select")


def test_a_formula_in_brackets_and_a_metric_written_as_parts_are_found_in_an_answer_that_rounds_them():
    """2026-11-26, theLook's context evals: Revenue, ``SELECT (SUM(sale_price)) AS revenue …``, read "departed" against
    an answer of ``ROUND(SUM(sale_price), 2)`` — the brackets were looked for, not the formula."""
    from types import SimpleNamespace as NS

    from pramanyx.semantic.enforcement import check_metric_enforcement
    answer = "SELECT ROUND(SUM(sale_price), 2) AS revenue_usd FROM order_items WHERE status <> 'Cancelled'"
    statement = NS(name="revenue", label="Revenue", sql="SELECT (SUM(sale_price)) AS revenue FROM order_items",
                   wrong_usage_examples=[])
    parts = NS(name="revenue", label="Revenue", sql="SELECT (SUM(sale_price)) AS revenue FROM order_items",
               measure="SUM(sale_price)", wrong_usage_examples=[])
    for m in (statement, parts):
        assert check_metric_enforcement("What was Revenue last month?", answer, [m])[0]["status"] == "used"
    other = NS(name="revenue", label="Revenue", sql="", measure="SUM(sale_price - discount)", wrong_usage_examples=[])
    assert check_metric_enforcement("What was Revenue last month?", answer, [other])[0]["status"] == "drift"
    ratio = NS(name="r", label="Ratio", sql="SELECT (SUM(a)) / (SUM(b)) FROM t", wrong_usage_examples=[])
    assert check_metric_enforcement("Ratio?", "SELECT SUM(a) / SUM(b) FROM t", [ratio])[0]["status"] == "drift", \
        "brackets that are not around the whole stay"


# ── a form its owners warned against: an identifier their warning names, said in their words ──────────────────────
# Audit 2026-12-08 (theLook Q7, LuxExperience Q4; the owner's screenshot of conversation j5cb63gblf9l0er036ev6l): the
# answer said "a metric is computed in a form its owners warned against" on SQL that was the approved form, and on a
# person's own correction. Every ≥3-letter word of the owners' prose was read as a "column" and matched as a substring of
# the statement — "cancelled" in the warning matched the `'Cancelled'` of the very filter the warning asks for, and
# "rate" matched the statement's own alias.

_THELOOK_RETURN_WARNINGS = [
    "Reading it over a population that still contains cancelled lines: a cancelled line never shipped, so it was never "
    "eligible to be returned, and leaving it in the denominator understates the rate. Filter cancellations out of the "
    "population first — the formula cannot, because not every warehouse marks them the same way.",
    "Counting return ROWS rather than returned lines: one returned line can carry several rows in a returns table, "
    "which inflates the numerator.",
    "Reading a period's rate without its lag: a line sold on the last day of the period has not had time to be "
    "returned, so a recent window always reads low until the return window closes.",
]


def _thelook_return_rate():
    return SimpleNamespace(
        name="return_rate", label="Return rate", status="approved",
        sql="SELECT SUM(CASE WHEN NOT returned_at IS NULL THEN 1.0 ELSE 0.0 END) / NULLIF(COUNT(*), 0) AS return_rate "
            "FROM order_items",
        wrong_usage_examples=list(_THELOOK_RETURN_WARNINGS))


def test_the_owners_prose_is_not_a_column_and_the_correction_it_asks_for_is_no_warned_form():
    from pramanyx.semantic.enforcement import warned_forms
    corrected = ("SELECT __metric__return_rate AS return_rate FROM (SELECT SUM(CASE WHEN (NOT t0.returned_at IS NULL AND "
                 "CAST(t0.returned_at AS DATE) < CAST('2026-12-09' AS DATE)) THEN 1.0 ELSE 0.0 END) / NULLIF(SUM(CASE "
                 "WHEN t0.status <> 'Cancelled' THEN 1 ELSE 0 END), 0) AS __metric__return_rate FROM order_items AS t0 "
                 "LIMIT 1000) AS governed")
    m = _thelook_return_rate()
    [v] = check_metric_enforcement("What is our item return rate? — Order Line", corrected, [m])
    assert v["status"] == "drift" and v["detail"] == "did not use the governed formula" and "warning" not in v
    assert warned_forms("What is our item return rate? — Order Line", corrected, [m]) == []
    # a model's own spelling of the rate, aliased `item_return_rate`, is not a warned form either
    model = ("SELECT SUM(CASE WHEN returned_at IS NOT NULL THEN 1 ELSE 0 END) / COUNT(*) AS item_return_rate "
             "FROM order_items")
    assert warned_forms("What is our item return rate?", model, [m]) == []


def test_the_metric_the_question_names_most_specifically_is_the_one_judged():
    """LuxExperience Q4: "Item return rate by platform" ran the approved `item_return_rate` verbatim and was told it read
    `return_rate`'s warnings — the check was handed the warned metrics alone, so it never saw the one asked for."""
    from pramanyx.semantic.enforcement import warned_forms
    item = SimpleNamespace(
        name="item_return_rate", label="Item Return Rate", status="approved",
        sql="SELECT SUM(CASE WHEN r.return_date IS NOT NULL THEN 1 ELSE 0 END) * 1.0 / NULLIF(COUNT(*), 0) AS "
            "item_return_rate FROM order_items oi LEFT JOIN returns r ON r.order_item_id = oi.order_item_id",
        wrong_usage_examples=[])   # theLook's shape: the metric asked for carries no warnings of its own
    ret = SimpleNamespace(
        name="return_rate", label="Return rate", status="approved",
        sql="SELECT SUM(CASE WHEN NOT return_date IS NULL THEN 1.0 ELSE 0.0 END) / NULLIF(COUNT(*), 0) FROM returns",
        wrong_usage_examples=["Reading refunds as returns: refund_amount is money, a return is goods."])
    answer = ("SELECT o.platform, SUM(CASE WHEN r.return_date IS NOT NULL THEN 1 ELSE 0 END) * 1.0 / NULLIF(COUNT(*), 0) "
              "AS item_return_rate, SUM(r.refund_amount) AS refunded FROM order_items oi JOIN orders o "
              "ON o.order_id = oi.order_id LEFT JOIN returns r ON r.order_item_id = oi.order_item_id GROUP BY o.platform")
    q = "Item return rate by platform this year"
    assert {v["metric"] for v in check_metric_enforcement(q, answer, [item, ret])} == {"item_return_rate"}
    assert warned_forms(q, answer, [item, ret]) == []
    # handed `return_rate` alone (the old call), its warning WOULD be read into an answer it was never asked for
    assert [v["metric"] for v in warned_forms(q, answer, [ret])] == ["return_rate"]


def test_a_real_warned_form_is_said_with_the_warning_whole():
    from pramanyx.semantic.enforcement import warned_form_said, warned_forms
    long_tail = " ".join(["the line grain diverges from order totals"] * 12)
    rev = SimpleNamespace(name="revenue", label="Revenue", status="approved", sql="SUM(total_amount)",
                          wrong_usage_examples=[f"SUM(order_items.line_total) — {long_tail}."])
    sql = "SELECT SUM(oi.line_total) AS revenue FROM order_items oi"
    [v] = warned_forms("total revenue", sql, [rev])
    assert v["detail"] == "used a non-governed form (references order_items)" or "line_total" in v["detail"]
    said = warned_form_said([v], [rev])
    assert said.startswith("Revenue is computed in a form its owners warned against — they wrote: “SUM(order_items.")
    assert said.endswith("order totals.”"), "quoted whole, never cut mid-sentence"
    # a string literal is a value, never the column a warning names
    off_formula = "SELECT SUM(amount) FROM orders WHERE note <> 'line_total'"
    assert check_metric_enforcement("total revenue", off_formula, [rev])[0]["status"] == "drift"
    assert warned_forms("total revenue", off_formula, [rev]) == []


class TestThePlatformsOwnStatement:
    """2026-12-10, the deep-analysis audit: every answer that ran the metric engine's own statement for theLook's return
    rate carried "return_rate · not used as approved". The engine counts a cohort's outcome only before today
    (`metric_engine.outcome_counted_by`) and a translation can guard the divisor twice; the detector looked for the
    formula as written and found neither."""

    @staticmethod
    def _return_rate():
        measure = "SUM(CASE WHEN NOT returned_at IS NULL THEN 1.0 ELSE 0.0 END) / NULLIF(COUNT(*), 0)"
        return SimpleNamespace(name="return_rate", label="Return rate", measure=measure, filters=[],
                               sql=f"SELECT {measure} AS return_rate FROM order_items", time_kind="cohort",
                               outcome_column="order_items.returned_at", wrong_usage_examples=[])

    def test_the_engines_as_of_bound_reads_used(self):
        from pramanyx.semantic.metric_engine import outcome_counted_by
        from pramanyx.sql.engine_fit import from_duckdb
        m = self._return_rate()
        bounded = outcome_counted_by(m, m.measure, "2026-12-10")
        assert bounded != m.measure                                   # the premise: the engine does bound it
        for dialect in ("duckdb", "bigquery", "snowflake"):
            sql = from_duckdb(f"SELECT p.category, {bounded} AS return_rate FROM order_items oi JOIN products p "
                              "ON p.id = oi.product_id WHERE oi.created_at < '2026-12-10' GROUP BY 1", dialect)
            v = check_metric_enforcement("what is the return rate by category", sql, [m])
            assert [x["status"] for x in v] == ["used"], (dialect, sql)

    def test_a_divisor_guarded_twice_reads_used(self):
        sql = ("SELECT SUM(CASE WHEN NOT returned_at IS NULL THEN 1.0 ELSE 0.0 END) / NULLIF(NULLIF(COUNT(*), 0), 0) "
               "FROM order_items")
        assert check_metric_enforcement("return rate", sql, [self._return_rate()])[0]["status"] == "used"

    def test_a_different_formula_still_reads_drift(self):
        m = self._return_rate()
        for sql in ("SELECT COUNT(returned_at) / COUNT(*) FROM order_items",
                    # a bound on another column, or a guard against something other than zero, is not the engine's
                    "SELECT SUM(CASE WHEN (NOT returned_at IS NULL AND CAST(shipped_at AS DATE) < CAST('2026-12-10' "
                    "AS DATE)) THEN 1.0 ELSE 0.0 END) / NULLIF(COUNT(*), 0) FROM order_items",
                    "SELECT SUM(CASE WHEN NOT returned_at IS NULL THEN 1.0 ELSE 0.0 END) / NULLIF(NULLIF(COUNT(*), 1), 0) "
                    "FROM order_items"):
            assert check_metric_enforcement("return rate", sql, [m])[0]["status"] == "drift", sql

    def test_the_statement_as_the_canvas_ran_it_reads_used(self):
        """The statement the canvas showed under "return_rate · not used as approved", as it ran: qualified columns
        (`NOT t0.returned_at`), the engine's as-of bound, the divisor guarded twice. Whitespace collapsed before the
        qualifiers came off made `NOT t0.` one name, and the NOT went with it."""
        sql = ("SELECT * FROM (SELECT j1.category AS category, SUM(CASE WHEN (NOT t0.returned_at IS NULL AND "
               "CAST(t0.returned_at AS DATE) < CAST('2026-12-10' AS DATE)) THEN 1.0 ELSE 0.0 END) / "
               "NULLIF(NULLIF(COUNT(*), 0), 0) AS __metric__return_rate FROM order_items AS t0 LEFT JOIN products AS j1 "
               "ON t0.product_id = j1.id GROUP BY 1 ORDER BY 2 DESC LIMIT 1000) AS governed")
        v = check_metric_enforcement("What is the return rate by product category?", sql, [self._return_rate()])
        assert [x["status"] for x in v] == ["used"]


class TestARunsOwnPeriodSplit:
    """Run 2a0e1d72 (2026-12-10): the deep run's decomposition statement split theLook's revenue into Q2 and Q3 with
    ``SUM(IF(is_q2, sale_price, 0))``, kept the metric's ``status <> 'Cancelled'``, and read "revenue · not used as
    approved" — "used a non-governed form (references order_items)": the formula was not found as written, and the
    warning that names order_items as the RIGHT table was read as naming a wrong form."""

    REV = SimpleNamespace(
        name="revenue", label="Revenue", status="approved", measure="SUM(sale_price)", filters=["status <> 'Cancelled'"],
        sql="SELECT SUM(sale_price) AS revenue FROM order_items WHERE (status <> 'Cancelled')",
        wrong_usage_examples=[
            "SUM(sale_price) with no status filter — includes Cancelled items that never shipped, overstating revenue.",
            "Summing from orders instead of order_items — theLook carries the money on the ITEM, so an order-grain sum "
            "has no amount column to read."])
    Q = "Why did revenue change between Q2 and Q3 2026? Break it down by product category, traffic source and age band"
    # the statement as the run executed it (its CTEs shortened to the parts the check reads)
    RUN = ("WITH base AS (SELECT oi.created_at < '2026-07-01' AS is_q2, oi.sale_price, COALESCE(u.traffic_source,"
           "'Unknown') AS source FROM order_items oi LEFT JOIN users u ON oi.user_id=u.id WHERE oi.created_at >= "
           "'2026-04-01' AND oi.created_at < '2026-10-01' AND oi.status <> 'Cancelled'), segments AS (SELECT source, "
           "SUM(IF(is_q2,sale_price,0)) AS q2_revenue, SUM(IF(is_q2,0,sale_price)) AS q3_revenue FROM base GROUP BY 1) "
           "SELECT *, 100*SAFE_DIVIDE(q3_revenue-q2_revenue,q2_revenue) AS change_pct FROM segments")

    def test_the_runs_period_split_reads_used(self):
        assert [v["status"] for v in check_metric_enforcement(self.Q, self.RUN, [self.REV])] == ["used"]

    def test_a_case_when_split_reads_used(self):
        sql = ("SELECT SUM(CASE WHEN created_at < '2026-07-01' THEN sale_price ELSE 0 END) AS q2, "
               "SUM(CASE WHEN created_at >= '2026-07-01' THEN sale_price END) AS q3 FROM order_items "
               "WHERE status <> 'Cancelled'")
        assert check_metric_enforcement(self.Q, sql, [self.REV])[0]["status"] == "used"

    def test_the_split_without_the_metrics_filter_still_departs(self):
        sql = self.RUN.replace(" AND oi.status <> 'Cancelled'", "")
        v = check_metric_enforcement(self.Q, sql, [self.REV])
        assert v[0]["status"] == "drift" and "status <> 'Cancelled'" in v[0]["detail"]

    def test_a_split_of_something_else_still_departs(self):
        for sql in ("SELECT SUM(IF(is_q2, retail_price, 0)) FROM order_items WHERE status <> 'Cancelled'",
                    "SELECT SUM(IF(is_q2, sale_price, 1)) FROM order_items WHERE status <> 'Cancelled'",
                    "SELECT SUM(CASE WHEN is_q2 THEN sale_price ELSE cost END) FROM order_items WHERE status <> 'Cancelled'"):
            assert check_metric_enforcement(self.Q, sql, [self.REV])[0]["status"] == "drift", sql

    def test_the_table_the_metric_is_read_from_is_never_a_warned_form(self):
        sql = "SELECT SUM(retail_price) FROM order_items WHERE status <> 'Cancelled'"
        v = check_metric_enforcement(self.Q, sql, [self.REV])
        assert v[0]["status"] == "drift" and "warning" not in v[0], v
        assert v[0]["detail"] == "did not use the governed formula"
        # a warned identifier the definition does not read is still named
        warned = SimpleNamespace(**{**vars(self.REV), "wrong_usage_examples": ["Never sum line_total: it double counts."]})
        v = check_metric_enforcement(self.Q, "SELECT SUM(line_total) FROM order_items", [warned])
        assert v[0]["detail"] == "used a non-governed form (references line_total)"

    def test_a_metric_that_is_itself_a_conditional_sum_is_found_as_written(self):
        m = SimpleNamespace(**{**vars(self.REV), "name": "shipped_revenue", "label": "Shipped revenue", "filters": [],
                               "measure": "SUM(CASE WHEN status = 'Shipped' THEN sale_price ELSE 0 END)"})
        sql = "SELECT SUM(CASE WHEN status = 'Shipped' THEN sale_price ELSE 0 END) FROM order_items"
        assert check_metric_enforcement("shipped revenue", sql, [m])[0]["status"] == "used"
