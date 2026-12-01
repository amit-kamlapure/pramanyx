"""What people wrote about columns reaches the SQL writer beside the Data Catalog (the grounding audit, 2026-11-26: the
catalog replaced the annotated schema and only relationships were put back)."""
from __future__ import annotations

from types import SimpleNamespace as NS

from pramanyx.semantic import glossary as G


def test_a_columns_notes_and_what_empty_means_are_said(monkeypatch):
    monkeypatch.setattr(G, "load_merged_glossary", lambda path=None, connection_id=None: {"tables": {
        "orders": {"description": "One row per order", "columns": {
            "status": {"description": "Where the order is", "values": "Complete, Cancelled", "caveats": "Returned counts as Complete"}}}}})
    graph = NS(entities={"order": NS(source_tables=["thelook.orders"], properties={
        "shipped_at": NS(null_meaning="not shipped yet"), "status": NS(null_meaning="")})})
    notes = G.column_notes(["thelook.orders"], "c1", graph=graph)
    assert "- orders: One row per order" in notes
    assert "- orders.status: Where the order is | values: Complete, Cancelled | ⚠ Returned counts as Complete" in notes
    assert "- orders.shipped_at: an empty value means not shipped yet" in notes
    assert G.column_notes(["users"], "c1", graph=graph) == ""


def test_the_quick_path_puts_the_declared_filters_on_its_statement_before_it_runs():
    """The grounding audit, 2026-11-26: the quick core ran its statement through its own door, never the shared
    executor that applies a declared metric's filters — revenue could include cancelled lines under a governed badge."""
    import inspect

    from pramanyx.routers import investigations as inv
    src = inspect.getsource(inv._answer_core)
    guard, run = src.index("enforce_metric_filters(final_sql"), src.index("result = _execute_chat_sql(db, final_sql)")
    assert guard < run, "the declared filters go on before the statement runs"


def test_a_declared_rule_read_off_another_table_is_said_by_the_shared_check():
    from pramanyx.ontology.rule_check import rule_misread
    frame = {"start": {"table": "thelook.orders", "entity": "order"}, "rules": [
        {"usable": True, "entity": "order", "id": "completed_orders", "matched": "completed orders", "words": "orders whose status is Complete",
         "filters": [{"path": "status", "values": ["Complete"]}]}]}
    wrong = "SELECT COUNT(*) FROM order_items WHERE status = 'Complete'"
    right = "SELECT COUNT(*) FROM orders WHERE status = 'Complete'"
    assert "declared rule completed_orders" in rule_misread(frame, wrong, "bigquery")
    assert rule_misread(frame, right, "bigquery") == ""


def test_a_statement_that_drops_the_declared_rule_for_another_column_is_said():
    """LuxExperience, 2026-11-30: a repair turned "tier in ('VIP', 'Top Customer')" into "is_top_customer = TRUE" — one
    door counted 107 VIP customers where the others counted 1,689."""
    from pramanyx.ontology.rule_check import rule_misread
    frame = {"start": {"table": "luxexperience.customers", "entity": "customer"}, "rules": [
        {"usable": True, "entity": "customer", "id": "vip_customer", "matched": "VIP customers",
         "words": "customers whose tier is VIP or Top Customer", "filters": [{"path": "tier", "values": ["VIP", "Top Customer"]}]}]}
    swapped = ("SELECT region, COUNT(*) FROM (SELECT region, customer_id FROM luxexperience.customers "
               "WHERE is_top_customer = TRUE GROUP BY region, customer_id) AS v GROUP BY region")
    kept = ("SELECT region, COUNT(DISTINCT customer_id) FROM luxexperience.customers "
            "WHERE tier IN ('VIP', 'Top Customer') GROUP BY region")
    said = rule_misread(frame, swapped, "postgres")
    assert "does not apply" in said and "customers.tier in ('VIP', 'Top Customer')" in said
    assert rule_misread(frame, kept, "postgres") == ""
    assert rule_misread(frame, "SELECT COUNT(*) FROM luxexperience.orders", "postgres") == "", "its table not read: not this rule's"
    import inspect

    from pramanyx.routers import investigations as inv
    src = inspect.getsource(inv._answer_core)
    assert src.index("rule_misread(_rule_frame, final_sql") < src.index("result = _execute_chat_sql(db, final_sql)")
