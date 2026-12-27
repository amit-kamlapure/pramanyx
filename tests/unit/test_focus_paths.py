"""Arc CA, CP-4 — a dashboard's filters, said as table and column, followed by its ontology pieces across to-one links.

The user, 2026-12-02: "there is no possibility to make certain component filter after the dashboard created". A global
filter on a dashboard cut its cards and left its governed-metric pieces as they were."""
from __future__ import annotations

from pramanyx.dashboards import focus_paths as FP

TYPES = [
    {"id": "OrderItem", "object_type": "order_item", "properties": {"key": ["id"], "measure": ["sale_price"],
                                                                    "dimension": ["status"]},
     "links": [{"name": "order_item_to_product", "to": "product", "cardinality": "N:1", "usable": True},
               {"name": "order_item_to_user", "to": "user", "cardinality": "N:1", "usable": True}]},
    {"id": "Product", "object_type": "product", "properties": {"key": ["id"], "dimension": ["category", "brand"]},
     "links": [{"name": "product_to_order_item", "to": "order_item", "cardinality": "1:N", "usable": True}]},
    {"id": "User", "object_type": "user", "properties": {"key": ["id"], "dimension": ["country"]}, "links": []},
]
TABLES = {"OrderItem": "thelook.order_items", "Product": "thelook.products", "User": "thelook.users"}


def paths() -> FP.Paths:
    return FP.Paths("c", types=TYPES, tables=TABLES)


def test_a_filter_on_another_entitys_column_is_followed_across_a_to_one_link():
    filters, unfollowed = FP.filters_for(paths(), "OrderItem", [
        {"table": "products", "column": "category", "op": "in", "values": ["Jeans"]},
        {"table": "thelook.order_items", "column": "status", "op": "eq", "value": "Complete"}])
    assert unfollowed == []
    assert filters == [{"path": "order_item_to_product.category", "op": "in", "values": ["Jeans"]},
                       {"path": "status", "op": "=", "value": "Complete"}]


def test_dashboard_focus_requires_the_selected_role_in_either_order():
    links = [*TYPES[0]["links"], {"name": "payer", "to": "user", "cardinality": "N:1"}]
    for order in (links, links[::-1]):
        p = FP.Paths("c", types=[{**TYPES[0], "links": order}, *TYPES[1:]], tables=TABLES)
        col = p.column_of("OrderItem", "payer.country")
        assert col["via"] == "payer"
        filters, held = FP.filters_for(p, "OrderItem", [{**col, "value": "DE"}])
        assert not held and filters == [{"path": "payer.country", "op": "=", "value": "DE"}]
        filters, held = FP.filters_for(p, "OrderItem", [{"table": "users", "column": "country", "value": "DE"}])
        assert not filters and held[0]["requires_role"]


def test_a_filter_no_to_one_walk_reaches_is_said_never_dropped():
    _, unfollowed = FP.filters_for(paths(), "Product", [{"table": "users", "column": "country", "value": "Brasil"}])
    assert unfollowed and "without counting a row twice" in unfollowed[0]["why"], "a to-many link is never walked"
    _, unknown = FP.filters_for(paths(), "OrderItem", [{"table": "products", "column": "colour", "value": "red"}])
    assert "has no property colour" in unknown[0]["why"]


def test_a_group_s_value_is_said_as_the_table_and_column_a_click_filters_by():
    assert paths().column_of("OrderItem", "order_item_to_product.category") == {"table": "thelook.products",
                                                                               "column": "category"}
    assert paths().column_of("OrderItem", "status") == {"table": "thelook.order_items", "column": "status"}


def test_dates_and_text_reach_the_object_door_as_its_own_conditions():
    filters, _ = FP.filters_for(paths(), "OrderItem", [
        {"table": "order_items", "column": "status", "op": "contains", "value": "Comp"},
        {"table": "order_items", "column": "sale_price", "op": "between", "low": 10, "high": 20}])
    assert filters == [{"path": "status", "op": "contains", "value": "Comp"},
                       {"path": "sale_price", "op": "between", "values": [10, 20]}]
