"""One canvas (Arc CA, 2026-12-02 — the user: "Yes, one canvas"; "I would like a platform to be more like Appsmith when it
comes to composability").

A custom app is placed on the dashboards' canvas as a piece (`CustomApp`), moved and sized as any piece is. A canvas is
kept only when every app it places is one of the person's standing custom apps; the canvas's filters reach the app's own
queries, followed as a dashboard's pieces follow them, and one that cannot be followed is said.
"""
from __future__ import annotations

import uuid

from pramanyx.apps import calls
from pramanyx.dashboards import versions
from pramanyx.dashboards.compose import default_spec
from pramanyx.dashboards.home import Home
from tests.unit.test_custom_apps_calls import served  # noqa: F401 — fixture by name
from tests.unit.test_custom_apps_store import PAGE
from tests.unit.test_object_actions import CONN, _Borrowed, db, graph  # noqa: F401 — fixtures by name


def _canvas(app: str) -> dict:
    spec = default_spec("Weekly", [])
    spec["elements"][spec["root"]]["children"] = ["s"]
    spec["elements"].update({"s": {"type": "Section", "props": {"title": "Review", "grid": 12}, "children": ["a"]},
                             "a": {"type": "CustomApp", "props": {"app": app, "label": "Merchandising", "w": 12, "h": 20,
                                                                  "x": 1, "y": 1}, "children": []}})
    return spec


def test_a_canvas_places_only_an_app_the_person_has_standing():
    owner, tag = f"u{uuid.uuid4().hex[:6]}", uuid.uuid4().hex[:6]
    app_home = Home("thelook", owner, f"app-{tag}")
    versions.keep_app(app_home, {"html": PAGE, "title": "Merchandising", "built_by": {"door": "test"}},
                      approved_by="user1", source="a test")
    canvas = Home("thelook", owner, f"canvas-{tag}")
    kept = versions.keep(canvas, _canvas(f"app-{tag}"), approved_by="user1", source="a test")
    assert kept.status == versions.KEPT, kept.sentences
    refused = versions.keep(Home("thelook", owner, f"canvas2-{tag}"), _canvas("no-such-app"), approved_by="user1", source="a test")
    assert refused.status == versions.REFUSED
    assert any("not one of your standing custom apps" in s for s in refused.sentences)
    # another person's app is not one of yours, though it stands
    other = versions.keep(Home("thelook", f"x{tag}", f"canvas3-{tag}"), _canvas(f"app-{tag}"), approved_by="user1", source="a test")
    assert other.status == versions.REFUSED


def test_the_canvas_filters_are_followed_into_an_apps_object_query(served):  # noqa: F811
    asked = {"object_type": "order", "measures": [{"agg": "count", "name": "orders"}], "by": ["status"]}
    whole = calls.dispatch(CONN, "query", asked)
    assert whole["ok"], whole
    cut = calls.dispatch(CONN, "query", {**asked, "focus": [{"table": "orders", "column": "status", "op": "in",
                                                             "values": ["shipped"]}]})
    assert cut["ok"], cut
    statuses = {r[0] for r in cut["result"]["rows"]}
    assert statuses == {"shipped"} and len(whole["result"]["rows"]) > 1
    # a filter no walk reaches is said, never dropped in silence
    unreachable = calls.dispatch(CONN, "query", {**asked, "focus": [{"table": "no_such_table", "column": "x", "value": 1}]})
    assert unreachable["ok"] and any("Not filtered by no_such_table.x" in s for s in unreachable["result"]["unfollowed"])


# ── queries and events (the user, 2026-12-02: "Queries and events first") ────────────────────────────────────────────

def _with_query(query: dict) -> dict:
    spec = default_spec("Weekly", [])
    spec["elements"][spec["root"]]["children"] = ["s"]
    spec["queries"] = {"orders": query}
    spec["elements"].update({"s": {"type": "Section", "props": {"title": "Review", "grid": 12}, "children": ["v"]},
                             "v": {"type": "QueryView", "props": {"query": "orders", "label": "Orders",
                                                                  "shown": {"as": "table"}, "on_click": {"do": "filter"},
                                                                  "w": 6, "h": 8, "x": 1, "y": 1}, "children": []}})
    return spec


def test_a_canvas_keeps_its_named_queries_and_refuses_one_an_object_query_cannot_read():
    owner, tag = f"u{uuid.uuid4().hex[:6]}", uuid.uuid4().hex[:6]
    good = {"label": "Orders by status", "op": "query",
            "args": {"object_type": "order", "measures": [{"agg": "count", "name": "orders"}], "by": ["status"],
                     "filters": [{"path": "status", "op": "=", "value_from": "status"}]}}
    spec = _with_query(good)
    spec["values"] = {"status": {"label": "Status", "kind": "text", "value": "shipped", "from": {"by": "reader"}}}
    kept = versions.keep(Home("thelook", owner, f"q-{tag}"), spec, approved_by="user1", source="a test")
    assert kept.status == versions.KEPT, kept.sentences
    assert (versions.latest(Home("thelook", owner, f"q-{tag}"))["spec"]["queries"]["orders"]) == good
    bad = _with_query({"label": "Orders", "op": "query", "args": {"object_type": "order", "measures": []}})
    refused = versions.keep(Home("thelook", owner, f"q2-{tag}"), bad, approved_by="user1", source="a test")
    assert refused.status == versions.REFUSED
    assert any('The query "orders" cannot be read as written' in s for s in refused.sentences), refused.sentences


def test_a_grouped_object_query_says_what_a_click_on_its_groups_filters_by(served):  # noqa: F811
    out = calls.dispatch(CONN, "query", {"object_type": "order", "measures": [{"agg": "count", "name": "orders"}],
                                         "by": ["status"]})
    assert out["ok"], out
    assert out["result"]["by_column"] == {"table": "orders", "column": "status"}
    ungrouped = calls.dispatch(CONN, "query", {"object_type": "order", "measures": [{"agg": "count", "name": "orders"}]})
    assert "by_column" not in ungrouped["result"]


# ── the model composes (the user, 2026-12-02: "Model composes") ───────────────────────────────────────────────────────

def test_a_drafts_queries_are_run_and_each_view_held_to_the_columns_its_query_returns(served):  # noqa: F811
    from pramanyx.dashboards import canvas_queries
    spec = _with_query({"label": "Orders by status", "op": "query",
                        "args": {"object_type": "order", "measures": [{"agg": "count", "name": "orders"}], "by": ["status"]}})
    spec["elements"]["v"]["props"]["shown"] = {"as": "bar", "x": "status", "series": [{"column": "orders", "agg": "sum"}]}
    assert canvas_queries.check(CONN, spec) == []
    spec["elements"]["v"]["props"]["shown"] = {"as": "bar", "x": "state", "series": [{"column": "n", "agg": "sum"}]}
    said = canvas_queries.check(CONN, spec)
    assert any('draws "state" along its bottom, which the query "orders" does not return. It returns: status, orders' in s
               for s in said), said
    assert any('draws "n" as a measure' in s for s in said), said
    # a click setting values to columns of what was clicked: each column one the query returns
    spec["elements"]["v"]["props"]["shown"] = {"as": "bar", "x": "status", "series": [{"column": "orders", "agg": "sum"}]}
    spec["elements"]["v"]["props"]["on_click"] = {"do": "values", "set": {"which": "status", "how_many": "count"}}
    assert canvas_queries.check(CONN, spec) == [
        'A click on "v" sets "how_many" to "count", which the query "orders" does not return. It returns: status, orders.']
    spec["elements"]["v"]["props"]["on_click"] = {"do": "values", "set": {"which": "status", "how_many": "orders"}}
    assert canvas_queries.check(CONN, spec) == []
    # a view's own rows: each condition on a column the query returns
    spec["elements"]["v"]["props"]["shown"]["where"] = [{"column": "state", "op": "=", "value": "x"}]
    assert any('keeps only rows where "state" holds' in s for s in canvas_queries.check(CONN, spec))
    spec["elements"]["v"]["props"]["shown"]["where"] = [{"column": "status", "op": "=", "value": "Complete"}]
    assert canvas_queries.check(CONN, spec) == []
    spec["queries"]["orders"]["args"]["object_type"] = "no_such_entity"
    assert any(s.startswith('The query "orders" was refused:') for s in canvas_queries.check(CONN, spec))


def test_a_condition_reading_a_value_is_asked_with_its_start_or_left_out():
    from pramanyx.dashboards import canvas_queries
    q = {"op": "query", "args": {"object_type": "order", "measures": [{"agg": "count", "name": "n"}],
                                 "filters": [{"path": "status", "op": "=", "value_from": "status"}, {"path": "x", "op": "=", "value": 1}]}}
    with_start = canvas_queries.asked({"values": {"status": {"value": "shipped"}}}, q)
    assert with_start["filters"] == [{"path": "status", "op": "=", "value": "shipped"}, {"path": "x", "op": "=", "value": 1}]
    assert canvas_queries.asked({"values": {"status": {}}}, q)["filters"] == [{"path": "x", "op": "=", "value": 1}]
    assert with_start["limit"] == canvas_queries.PROBE_ROWS


def test_the_grammar_a_drafting_model_reads_teaches_queries_views_clicks_and_apps():
    from pramanyx.dashboards import validate
    text = validate.grammar()
    if text is None:
        import pytest
        pytest.skip("the rules cannot run here")
    for said in ("Queries. A dashboard may hold up to 16 named queries", "- QueryView:", "on_click", '{"do": "filter"}', '{"do": "values", "set":',
                 "- CustomApp:", "named by the LAST part of its path"):
        assert said in text, said
