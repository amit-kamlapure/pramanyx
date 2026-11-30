"""The quick answer's SQL request carries what the question needs, once (the user, 2026-11-30: "the prompt must be lean -
just enough to give a direction and not load it with irrelevant context").

Measured on theLook for "What was revenue by product category last month?": one query given three times as examples,
four root-cause plays about cross-sell, a textbook schema's reference SQL, the deep analysis's synthesis rules, DAU and
delivery formulas in full, two metrics given twice, joins repeated, column notes for distribution centres and events,
and one earlier answer listed twice. Each rule below holds one of those out.
"""
from __future__ import annotations

from types import SimpleNamespace

from pramanyx.ontology.models import OntologyGraph, OntologyRelationship
from pramanyx.ontology.semantic_block import render_relationship_block


def test_one_query_written_three_ways_is_one_example():
    from pramanyx.tools.prior_analyses import _same_query_key
    bare = ("SELECT p.category, SUM(oi.sale_price) AS revenue FROM `order_items` oi JOIN `products` p "
            "ON oi.product_id = p.id GROUP BY p.category")
    commented = bare + "\n/* pramanyx asked_by=someone */"
    qualified = bare.replace("`order_items`", "`thelook.order_items`").replace("`products`", "`thelook.products`")
    assert _same_query_key(bare) == _same_query_key(commented) == _same_query_key(qualified)
    assert _same_query_key(bare) != _same_query_key(bare.replace("SUM", "AVG"))


def test_quick_rules_leave_out_the_deep_synthesis_posture():
    from pramanyx.rules import get_chat_rules_block
    block = get_chat_rules_block()
    assert "[SQL Correctness]" in block
    assert "Operating Posture" not in block
    assert "Before synthesis" not in block


def test_kb_patterns_can_leave_out_another_schemas_sql():
    from pramanyx.semantic.kb_retriever import _format_for_planning
    hit = {"title": "Revenue by Category", "tier": 2, "business_definition": "Total revenue per category.",
           "sql_example": "SELECT SUM(oi.quantity * oi.unit_price) FROM order_items oi"}
    assert "Reference SQL" in _format_for_planning([hit])
    lean = _format_for_planning([hit], reference_sql=False)
    assert "Reference SQL" not in lean and "unit_price" not in lean
    assert "Total revenue per category." in lean


def test_the_grounding_asks_for_patterns_without_reference_sql(monkeypatch):
    import pramanyx.semantic.kb_retriever as kb
    from pramanyx.agent import grounding
    seen = {}
    monkeypatch.setattr(kb, "retrieve_for_planning", lambda q, **k: seen.update(k) or "")
    grounding.kb_patterns("revenue by category", "c")
    assert seen == {"top_k": 1, "reference_sql": False}


def test_the_grounding_asks_for_plays_that_fit(monkeypatch):
    import pramanyx.playbook.retriever as pb
    from pramanyx.agent import grounding
    seen = {}
    monkeypatch.setattr(pb, "retrieve_for_metric_and_phases", lambda labels, **k: seen.update(k) or [])
    grounding.playbook_items("revenue by product category last month", "c")
    assert seen.get("fit") is True


def _contract(key, sql, label="", caveats=""):
    return SimpleNamespace(key=key, label=label, sql=sql, caveats=caveats, unit="", filters=[], injectable=True,
                           source="north_star")


def test_a_formula_the_catalog_already_names_is_not_given_again():
    from pramanyx.semantic.canonical import _beyond_the_catalog
    catalog = ("METRICS CATALOG (use these exact SQL expressions — do not re-derive):\n"
               "  ORDERITEM_SALE_PRICE (Order Line Revenue): SELECT SUM(sale_price)\n"
               "  Also approved (less relevant to this question): AVERAGE_ORDER_VALUE_AOV (Average Order Value (AOV))")
    contracts = [_contract("Average Order Value (AOV)", "SUM(sale_price)/COUNT(DISTINCT order_id)"),
                 _contract("orderitem_sale_price", "SUM(sale_price)"),
                 _contract("daily_active_users_dau", "AVG(dau)")]
    assert [c.key for c in _beyond_the_catalog(contracts, catalog)] == ["daily_active_users_dau"]


def test_formulas_the_question_is_not_about_go_by_name():
    from pramanyx.semantic.canonical import _relevant_contracts_block
    contracts = [_contract("daily_active_users_dau", "AVG(dau) FROM events", "Daily active users"),
                 _contract("delivery_on_time_rate", "COUNT(delivered) / COUNT(*)", "Delivery on time rate"),
                 _contract("dispatch_on_time_rate", "COUNT(shipped) / COUNT(*)", "Dispatch on time rate"),
                 _contract("average_delivery_time", "AVG(DATE_DIFF(delivered_at, shipped_at, DAY))",
                           "Average delivery time"),
                 _contract("gross_margin", "SUM(sale_price - cost)", "Gross margin revenue")]
    block = _relevant_contracts_block(contracts, "What was gross margin revenue by category last month?")
    assert "  - gross_margin = SUM(sale_price - cost)" in block
    assert "Also defined (this question names none of their words):" in block
    assert block.count(" = ") == 1                                  # only what the question names, in full
    assert "daily_active_users_dau" in block                        # the rest by name, so the writer knows they exist
    on_time = _relevant_contracts_block(contracts, "Is our delivery on time rate falling?")
    assert "  - delivery_on_time_rate = " in on_time and "  - gross_margin = " not in on_time
    none = _relevant_contracts_block(contracts, "How many orders were returned?")
    assert none.count(" = ") == 0 and "gross_margin" in none


def test_without_a_question_every_formula_is_given():
    from pramanyx.semantic.canonical import _relevant_contracts_block
    contracts = [_contract(f"m{i}", f"SUM(x{i})") for i in range(5)]
    assert _relevant_contracts_block(contracts, "").count(" = ") == 5


_SCHEMA = "\n".join([
    "TABLE: distribution_centers [id INT64, name STRING, latitude FLOAT64]",
    "TABLE: events [id INT64, user_id INT64, event_type STRING, created_at TIMESTAMP]",
    "TABLE: inventory_items [id INT64, product_id INT64, product_category STRING, cost FLOAT64]",
    "TABLE: order_items [id INT64, order_id INT64, product_id INT64, sale_price FLOAT64, status STRING]",
    "TABLE: products [id INT64, category STRING, name STRING, retail_price FLOAT64]",
    "TABLE: users [id INT64, city STRING]",
])


def test_column_notes_go_to_the_tables_the_question_is_about():
    from pramanyx.tools.schema_linker import tables_most_about
    tables = ["distribution_centers", "events", "inventory_items", "order_items", "products", "users"]
    top = tables_most_about("What was the sale price by product category?", _SCHEMA, tables, 3)
    assert "distribution_centers" not in top and "events" not in top
    assert "products" in top


def test_one_join_is_listed_once():
    def rel(rid, verb):
        return OntologyRelationship(id=rid, from_entity="Order", to_entity="User", verb=verb, cardinality="N:1",
                                    join_sql="orders.user_id = users.id", from_table="orders", from_col="user_id",
                                    to_table="users", to_col="id", join_confidence="verified", value_overlap=1.0)
    graph = OntologyGraph(connection_id="c", schema_fingerprint="f",
                          relationships={"R1": rel("R1", "placed_by"), "R2": rel("R2", "belongs_to")})
    block = render_relationship_block(graph, {"orders": ["order_id", "user_id"], "users": ["id"]})
    assert block.count("- orders.user_id → users.id") == 1


def test_a_note_that_only_says_the_columns_name_is_left_out():
    from pramanyx.semantic.glossary import restates_the_name
    assert restates_the_name("Unique identifier for the product.", "products", "id")
    assert restates_the_name("Display name of the product.", "products", "name")
    assert restates_the_name("Product category classification.", "products", "category")
    assert restates_the_name("Timestamp when the order item was created.", "order_items", "created_at")
    assert restates_the_name("Brand of the product associated with this inventory item.", "inventory_items",
                             "product_brand")
    assert not restates_the_name("Where the order is", "orders", "status")
    assert not restates_the_name("Identifier of the parent order; multiple order items can share the same order_id.",
                                 "order_items", "order_id")
    assert not restates_the_name("Gross amount in euros before refunds.", "orders", "amount")


def test_a_caveat_stays_without_the_name_said_back(tmp_path, monkeypatch):
    import pramanyx.semantic.glossary as g
    monkeypatch.setattr(g, "load_merged_glossary", lambda path=None, connection_id=None: {"tables": {"products": {
        "columns": {"id": {"description": "Unique identifier for the product."},
                    "brand": {"description": "Brand of the product.", "caveats": "Denormalized; repeated per item."},
                    "cost": {"description": "Cost to acquire or produce the product."}}}}})
    monkeypatch.setattr(g, "lookup_table", lambda meta, table, schema=None: meta.get(table, {}))
    notes = g.column_notes(["products"])
    assert "products.id" not in notes
    assert "- products.brand: ⚠ Denormalized; repeated per item." in notes
    assert "- products.cost: Cost to acquire or produce the product." in notes


def test_one_earlier_answer_is_one_baseline():
    from pramanyx.routers.investigations import build_prior_answers_section
    p = {"asked_at": "2026-11-30T10:00", "headline": "Outerwear led October revenue at $48,281.45.",
         "prior_result": "Outerwear & Coats=48281.45; Jeans=45657.16"}
    q = dict(p, headline="Outerwear led October product category revenue at $48,281.45.")
    assert build_prior_answers_section([p, q]).count("answered:") == 1
