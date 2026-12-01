"""The entity-column check reads an expression's closing word as no column, and a repair is told the reason that holds
(2026-12-01, measured on twenty hours of answers: the check read ``end`` of ``CASE … END AS average_order_value`` as
the source column of two correct average-order-value statements and sent each to a repair model; and four repairs the
chasm check alone asked for were told "Query returned 0 rows" of queries that returned 5 or 26)."""
from __future__ import annotations

import inspect

from pramanyx.tools.semantic_validator import check_entity_column_alignment

AOV = ("SELECT CASE WHEN COUNT(DISTINCT oi.order_id) <> 0 THEN SUM(oi.sale_price) / NULLIF(COUNT(DISTINCT oi.order_id), 0)"
       " ELSE NULL END AS average_order_value_aov FROM order_items oi INNER JOIN orders o ON oi.order_id = o.order_id"
       " WHERE o.status = 'Complete'")


def test_case_end_is_not_a_column_aliased_as_the_entity():
    assert check_entity_column_alignment("What is the average order value of completed orders?", AOV) == []


def test_a_real_wrong_source_is_still_caught():
    sql = "SELECT oi.product_id AS seller_id, COUNT(*) FROM order_items oi GROUP BY 1"
    assert check_entity_column_alignment("Which seller sold the most?", sql), "the check still does its job"


def test_a_repair_is_told_zero_rows_only_when_the_query_returned_none():
    from pramanyx.routers import investigations as inv
    src = inspect.getsource(inv._answer_core)
    assert "(_chasm_fix_hint if _chasm_fix_hint else None) or" in src
    assert '("Query returned 0 rows — the SQL logic is likely wrong." if _chat_zero_diag or not (result.rows or [])' in src
