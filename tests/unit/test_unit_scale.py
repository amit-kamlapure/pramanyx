"""A storage premise needs evidence about the value being divided."""
from unittest.mock import Mock

import pytest

from pramanyx.sql import unit_scale


def _profile(*_):
    return {"value_range": [7.8, 4860]}


def test_computed_minor_units_survive_aggregation_differences_and_reconciliation():
    sql = """
        WITH paired AS (
            SELECT COUNT(*) AS n,
                   CAST(100 * SUM(amount - COALESCE(refund, 0)) FILTER (WHERE period = 1) AS HUGEINT) AS a,
                   CAST(100 * SUM(amount - COALESCE(refund, 0)) FILTER (WHERE period = 2) AS HUGEINT) AS b
            FROM sales
        ), effects AS (
            SELECT *, (b - a) * n AS numerator FROM paired
        ), amounts AS (
            SELECT *, (numerator - (b - a) * n) / n AS gap FROM effects
        )
        SELECT CAST(SUM(a) AS DECIMAL(22, 0)) * 0.01, SUM(b) / 100,
               CAST(SUM(b - a) AS DECIMAL(22, 0)) * 0.01, SUM(ABS(gap)) * 0.01
        FROM amounts
    """
    profile = Mock(side_effect=_profile)
    db = Mock()
    assert unit_scale.guard(sql, "Compare in cents", db, "c", dialect="duckdb", profile_of=profile) is None
    profile.assert_not_called()
    db.execute.assert_not_called()
    assert unit_scale.rescales(sql, "duckdb") == []
    assert unit_scale.strip(sql, "duckdb") == sql


@pytest.mark.parametrize("sql", [
    "SELECT SUM(ROUND(amount * 1000)) / 1000 FROM sales",
    "SELECT 0.01 * SUM(x) FROM (SELECT CAST(100 * amount AS BIGINT) AS x FROM sales) s",
    "WITH a AS (SELECT ROUND(amount * 100) AS amount FROM sales) SELECT amount / 100 FROM a",
    "SELECT SUM(amount) * 100 AS total, total / 100 FROM sales",
    "SELECT SUM(amount) / SUM(cost) / 100 FROM sales",
    "SELECT COUNT(amount) / 100 FROM sales",
    "SELECT SUM(amount * 100 + fee) / 100 FROM sales",
])
def test_computed_units_are_not_storage_claims(sql):
    assert unit_scale.guard(sql, "", None, "c", dialect="duckdb", profile_of=_profile) is None
    assert unit_scale.strip(sql, "duckdb") == sql


def test_only_the_stored_amount_is_rewritten_even_with_reused_aliases():
    sql = """
        WITH raw AS (SELECT SUM(s.price) AS total FROM shop.sales s),
             scaled AS (SELECT SUM(s.amount) * 100 AS total FROM payments s)
        SELECT raw.total / 100 AS wrong, scaled.total * 0.01 AS correct,
               p.rate_pct / 100 AS rate
        FROM raw CROSS JOIN scaled CROSS JOIN rates p
    """
    profile = Mock(side_effect=_profile)
    v = unit_scale.guard(sql, "", None, "c", dialect="duckdb", profile_of=profile)
    assert v.action == "removed" and v.column == "price"
    profile.assert_called_once_with("c", "sales", "price")
    assert "raw.total AS wrong" in v.sql
    assert "scaled.total * 0.01 AS correct" in v.sql
    assert "p.rate_pct / 100 AS rate" in v.sql
    assert unit_scale.guard(v.sql, "", None, "c", dialect="duckdb", profile_of=_profile) is None


def test_later_output_name_does_not_mask_a_mistaken_division():
    sql = "SELECT SUM(price) / 100 AS wrong, SUM(price * 100) * 0.01 AS price FROM sales"
    v = unit_scale.guard(sql, "", None, "c", dialect="duckdb", profile_of=_profile)
    assert v.action == "removed"
    assert "SUM(price) AS wrong" in v.sql and "SUM(price * 100) * 0.01 AS price" in v.sql


@pytest.mark.parametrize("expression", [
    "SUM(DISTINCT price)", "SUM(price) FILTER (WHERE discount > 0)",
    "SUM(CASE WHEN discount > 0 THEN price ELSE 0 END)", "ROUND(AVG(COALESCE(price, 0)), 2)",
])
def test_stored_value_is_checked_through_aliases_and_wrappers(expression):
    sql = (f"WITH a AS (SELECT {expression} AS x FROM sales), b AS (SELECT * FROM a) "
           "SELECT CAST(x AS DECIMAL(20, 2)) * 0.001 AS result FROM b")
    v = unit_scale.guard(sql, "", None, "c", dialect="duckdb", profile_of=_profile)
    assert v.action == "removed" and v.column == "price" and v.factor == 1000
    assert "0.001" not in v.sql
    assert v.receipt()["action"] == "rewrote_sql"


def test_one_profile_cannot_disprove_another_columns_unit():
    sql = "SELECT SUM(price) / 100, SUM(refund) / 100 FROM sales"
    v = unit_scale.guard(sql, "", None, "c", profile_of=lambda c, t, col: _profile() if col == "price" else None)
    assert v.action == "unverified" and v.column == "refund" and v.sql == sql


def test_joined_projection_does_not_hide_a_real_storage_premise():
    sql = ("WITH ids AS (SELECT id FROM customers) "
           "SELECT SUM(amount) / 100, AVG(amount) * 0.01 FROM sales JOIN ids USING (id)")
    profile = Mock(side_effect=_profile)
    v = unit_scale.guard(sql, "", None, "c", profile_of=profile)
    assert v.action == "removed" and len(v.rescales) == 2
    assert not unit_scale.rescales(v.sql)
    profile.assert_called_once_with("c", "sales", "amount")


def test_asserted_unit_still_checks_a_plain_column_without_a_money_name():
    sql = "WITH x AS (SELECT SUM(v) AS a FROM measurements) SELECT SAFE_DIVIDE(a, 100) FROM x"
    assert unit_scale.guard(sql, "", None, "c", profile_of=_profile) is None
    v = unit_scale.guard(sql, "Stored in cents", None, "c", dialect="bigquery", profile_of=_profile)
    assert v.action == "removed" and v.column == "v" and "100" not in v.sql


def test_text_match_alone_cannot_authorize_a_rewrite():
    sql = "SELECT SUM(amount) / 100 FROM sales"
    v = unit_scale.guard(sql, "", None, "c", dialect="unknown_dialect", profile_of=_profile)
    assert v.action == "unverified" and v.sql == sql
    assert unit_scale.strip(sql, "unknown_dialect") == sql
