"""A one-figure answer that is a part of a whole says its share (LuxExperience, the Answer Pairs of 2026-11-30)."""
from pramanyx.answer.part_of_whole import share_said, whole_of

Q = "How many orders were cancelled in fiscal year 2025?"


def test_the_whole_is_the_statement_without_the_condition_the_question_named():
    w = whole_of("SELECT COUNT(*) AS n FROM orders WHERE status = 'Cancelled' AND fiscal_year = 2025", Q)
    assert w is not None and w.sql == "SELECT COUNT(*) AS n FROM orders WHERE fiscal_year = 2025"
    assert w.columns == ["status"] and w.counts and w.noun == "orders"
    assert share_said(801, 19901, w) == "That is 4.0% of all 19,901 orders, every status included."


def test_a_period_an_exclusion_an_identifier_and_an_unnamed_rule_stay_on_the_whole():
    sql = ("SELECT COUNT(DISTINCT order_id) FROM orders WHERE status = 'Cancelled' AND order_date >= '2025-02-01' "
           "AND platform <> 'TEST' AND customer_id = 42 AND channel IN ('web', 'app')")
    w = whole_of(sql, Q)
    assert w is not None
    assert "status" not in w.sql and "order_date >= '2025-02-01'" in w.sql and "platform <> 'TEST'" in w.sql
    assert "customer_id = 42" in w.sql and "channel IN ('web', 'app')" in w.sql, "a rule the question never named"


def test_a_declared_filter_the_question_does_not_name_is_never_taken_off():
    """Revenue's declared rule is written into the statement by the executor; the question never says it."""
    assert whole_of("SELECT SUM(sale_price) FROM order_items WHERE status IN ('Complete', 'Shipped')",
                    "What was revenue last year?") is None


def test_a_sum_says_the_share_of_the_total_and_a_named_segment_is_the_part():
    w = whole_of("SELECT SUM(gmv) FROM orders WHERE platform = 'Mytheresa' AND fiscal_year = 2025",
                 "What was Mytheresa's GMV in fiscal year 2025?")
    assert w is not None and not w.counts
    assert share_said(2850890.61, 8599428.04, w) == "That is 33.2% of the 8,599,428.04 total, every platform included."


def test_only_one_count_or_sum_grouped_by_nothing_has_a_whole():
    for sql in ("SELECT status, COUNT(*) FROM orders WHERE status = 'Cancelled' GROUP BY status",
                "SELECT AVG(total) FROM orders WHERE status = 'Cancelled'",
                "SELECT COUNT(*), SUM(total) FROM orders WHERE status = 'Cancelled'",
                "SELECT COUNT(*) FROM orders",
                "SELECT COUNT(*) FROM orders WHERE fiscal_year = 2025"):
        assert whole_of(sql, Q) is None, sql


def test_no_share_is_said_where_the_figures_cannot_make_one():
    w = whole_of("SELECT COUNT(*) FROM orders WHERE status = 'Cancelled'", Q)
    assert share_said(801, 0, w) == "" and share_said(900, 800, w) == "" and share_said("n/a", 10, w) == ""


def test_a_whole_no_larger_than_its_part_says_no_share():
    """Audit 2026-12-10: "how many order items were returned in November 2026?" answered 916, then "That is 100.0% of all
    916 order items, every status included." The status condition came off, but the November bound sat on `returned_at`,
    so the derived whole still counted only returned items. A whole equal to its part did not widen: it is no whole,
    and a 100% share says something false about the data."""
    w = whole_of("SELECT COUNT(*) FROM orders WHERE status = 'Cancelled'", Q)
    assert share_said(916, 916, w) == "" and share_said("916", "916.0", w) == ""
    assert share_said(801, 19901, w).startswith("That is 4.0%")


def test_a_vip_rule_named_in_the_question_is_the_part():
    w = whole_of("SELECT COUNT(*) FROM customers WHERE segment IN ('VIP', 'Top Customer')",
                 "How many VIP customers are there?")
    assert w is not None and w.sql == "SELECT COUNT(*) FROM customers"
