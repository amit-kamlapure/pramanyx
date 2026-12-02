"""Arc CA, CA-2/CA-3 — a custom app's calls answered by the platform's own doors, and its page tested in a headless browser.

The doors are the real ones (the object door, the listing door), on the ecommerce samples graph and database the object
tests use. The browser test runs only where a headless Chromium is on the machine; elsewhere it is skipped, and the test
that says "not tested" holds instead.
"""
from __future__ import annotations

import pytest

from pramanyx.apps import calls, test as app_test
from tests.unit.test_object_actions import CONN, _Borrowed, db, graph  # noqa: F401 — fixtures by name

needs_browser = pytest.mark.skipif(app_test.browser_path() is None, reason="no headless Chromium on this machine")


@pytest.fixture
def served(graph, monkeypatch):  # noqa: F811
    monkeypatch.setattr("pramanyx.routers.objects._served_graph", lambda conn, schema: graph)
    return graph


def test_a_query_is_answered_by_the_object_door_with_its_statement(served):
    out = calls.dispatch(CONN, "query", {"object_type": "Order", "measures": [{"agg": "count", "name": "orders"}],
                                         "by": ["status"]})
    assert out["ok"], out
    result = out["result"]
    assert result["columns"][-1] == "orders" and result["rows"] and "SELECT" in result["sql"].upper()


def test_a_wrong_call_is_said_in_words_never_raised(served):
    unknown = calls.dispatch(CONN, "drop_table", {})
    assert not unknown["ok"] and "no call named 'drop_table'" in unknown["error"]
    refused = calls.dispatch(CONN, "query", {"object_type": "Spaceship", "measures": [{"agg": "count"}]})
    assert not refused["ok"] and "Spaceship" in refused["error"]
    malformed = calls.dispatch(CONN, "query", {"object_type": "Order"})
    assert not malformed["ok"] and "measures" in malformed["error"]


def test_values_and_rows_serve_a_filter_and_the_objects_behind_a_figure(served):
    values = calls.dispatch(CONN, "values", {"path": "Order.status"})
    assert values["ok"] and values["result"]["rows"], values
    listed = calls.dispatch(CONN, "rows", {"entity": "Order", "columns": ["status"], "limit": 5})
    assert listed["ok"] and 0 < len(listed["result"]["rows"]) <= 5, listed
    assert all(len(r) == len(listed["result"]["columns"]) for r in listed["result"]["rows"]), "a header for every value"
    catalog = calls.dispatch(CONN, "catalog", {})
    assert catalog["ok"] and "Order" in str(catalog["result"])


PAGE = """<!doctype html><html><head><title>Orders</title></head><body>
<div data-pramanyx-block="by-status" data-pramanyx-label="Orders by status" data-pramanyx-query="byStatus">
  <table id="t"></table></div>
<div data-pramanyx-block="pick" data-pramanyx-label="Status"><select id="s"></select></div>
<script>
const byStatus = Pramanyx.query('byStatus', {object_type: 'Order', measures: [{agg: 'count', name: 'orders'}],
                                             by: ['status']});
byStatus.on(r => { document.getElementById('t').innerHTML =
  r.records.map(x => '<tr><td>' + x.status + '</td><td>' + x.orders + '</td></tr>').join(''); });
byStatus.run();
Pramanyx.values('Order.status').then(r => {
  const s = document.getElementById('s');
  s.innerHTML = '<option value="">All</option>' + r.records.map(x => '<option>' + x.status + '</option>').join('');
  s.addEventListener('change', () => byStatus.where(s.value ? [{path: 'status', op: '=', value: s.value}] : []));
});
</script></body></html>"""


@needs_browser
def test_a_page_that_works_passes_its_test_through_the_real_doors(served):
    verdict = app_test.run(CONN, PAGE)
    assert verdict["status"] == app_test.PASSED, verdict["findings"]
    assert verdict["blocks"] == 2 and verdict["controls"] >= 1
    assert [q["name"] for q in verdict["queries"]] == ["byStatus"] and verdict["queries"][0]["rows"] > 0


@needs_browser
def test_a_page_that_breaks_fails_with_what_a_person_would_meet(served):
    broken = PAGE.replace("by: ['status']", "by: ['colour']").replace(
        "</body>", "<div data-pramanyx-block=\"empty\" data-pramanyx-label=\"Nothing yet\"></div></body>")
    verdict = app_test.run(CONN, broken)
    said = " ".join(verdict["findings"])
    assert verdict["status"] == app_test.FAILED
    assert "The query byStatus failed" in said and "colour" in said
    assert "The block empty (Nothing yet) drew nothing." in said


def test_with_no_browser_a_page_is_never_passed(monkeypatch):
    monkeypatch.setattr(app_test, "browser_path", lambda: None)
    verdict = app_test.run(CONN, PAGE)
    assert verdict["status"] == app_test.NOT_TESTED and "not tested" in verdict["findings"][0]


def test_a_metric_the_platform_does_not_hold_is_said_back(served):
    out = calls.dispatch(CONN, "metric", {"metric": "no_such_metric_anywhere"})
    assert not out["ok"] and out["error"], out
    assert not calls.dispatch(CONN, "metric", {})["ok"]


def test_lineage_walks_each_path_to_its_property_and_says_what_it_cannot(served):
    from pramanyx.apps.lineage import lineage_for
    out = lineage_for(CONN, [{"name": "byStatus", "op": "query",
                              "args": {"object_type": "Order", "measures": [{"agg": "count"}], "by": ["status"],
                                       "filters": [{"path": "colour", "op": "=", "value": "red"}]}}])
    paths = {p["as"]: p for p in out[0]["paths"]}
    assert out[0]["entity"] == "Order"
    assert paths["breakdown"]["entity"] == "Order" and paths["breakdown"]["property"] == "status" and paths["breakdown"]["role"]
    assert "has no property named colour" in paths["filter"]["said"]
    unknown = lineage_for(CONN, [{"name": "m", "op": "metric", "args": {"metric": "no_such_metric"}}])
    assert "no metric of this name" in unknown[0]["metric"]["said"]


@needs_browser
def test_text_a_reader_cannot_tell_from_its_background_is_a_finding(served):
    """2026-12-02: a page coloured its chosen buttons' text with the accent, and the house filled them with the accent — the
    labels vanished, and the test passed. A label must be readable to pass."""
    hidden = PAGE.replace("</body>", "<div data-pramanyx-block=\"note\" data-pramanyx-label=\"A note\">"
                          "<span style=\"color:var(--t1);background:var(--t1)\">Invisible words</span></div></body>")
    verdict = app_test.run(CONN, hidden)
    assert any("“Invisible words” in note cannot be read" in f for f in verdict["findings"]), verdict["findings"]
    assert verdict["status"] == app_test.FAILED
