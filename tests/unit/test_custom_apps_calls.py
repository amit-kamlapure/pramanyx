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


@needs_browser
def test_edit_picks_the_innermost_part_under_a_click_a_board_or_a_block_and_never_presses_it():
    """2026-12-02, live: Edit was open and a click on the shortlist's heading picked nothing — the heading sits in a board
    (a container of blocks), not in a block. A click picks the innermost part under it, block or container, and the click
    never reaches the page."""
    import json

    from playwright.sync_api import sync_playwright

    from pramanyx.apps import page as app_page
    from pramanyx.apps.sdk import framed
    doc = ("<!doctype html><html><head></head><body>"
           "<section data-pramanyx-container=\"board\"><h2>Shortlist</h2>"
           "<div data-pramanyx-block=\"promote\" data-pramanyx-label=\"Promote\">"
           "<button onclick=\"window.pressed = true\">Suits</button></div></section></body></html>")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=app_test.browser_path())
        try:
            pg = browser.new_page()
            pg.expose_function("pramanyxCall", lambda op, args: json.dumps({"ok": False, "error": "offline"}))
            pg.set_content(app_test._HARNESS)
            pg.evaluate("(d) => { document.getElementById('app').srcdoc = d; }", framed(doc, app_page.content_policy()))
            pg.wait_for_function("window.__events.some(e => e.type === 'pramanyx:ready')", timeout=10000)
            pg.evaluate("document.getElementById('app').contentWindow.postMessage({type: 'pramanyx:pick', on: true}, '*')")
            fr = next(f for f in pg.frames if f != pg.main_frame)
            fr.wait_for_function("document.documentElement.classList.contains('px-picking')")

            def picked() -> list:
                return [(e["id"], e["label"]) for e in pg.evaluate("window.__events") if e.get("type") == "pramanyx:picked"]
            fr.click("h2")
            pg.wait_for_function("window.__events.some(e => e.type === 'pramanyx:picked')")
            fr.click("button")
            pg.wait_for_function("window.__events.filter(e => e.type === 'pramanyx:picked').length === 2")
            assert picked() == [("board", "Shortlist"), ("promote", "Promote")]
            assert fr.evaluate("window.pressed === undefined"), "picking pressed the button"
            assert fr.evaluate("document.querySelector('[data-pramanyx-picked]').getAttribute('data-pramanyx-block')") == "promote"
        finally:
            browser.close()


@needs_browser
def test_a_grouped_answer_the_platform_cut_off_fails_the_test_and_a_list_of_rows_does_not(served):
    """2026-12-02: Funnel Studio said "Last 30 days" over one day's first 1,000 event rows, worked its funnel out in the
    page, and passed. A grouped answer that was cut off is a sample; a list of rows may be, and says so."""
    def cut(op, args):
        out = calls.dispatch(CONN, op, args)
        if out.get("ok"):
            out["result"]["truncated"] = True
        return out
    verdict = app_test.run(CONN, PAGE, call=cut)
    said = " ".join(verdict["findings"])
    assert verdict["status"] == app_test.FAILED and "The query byStatus returned only its first" in said, said
    listing = PAGE.replace("Pramanyx.query('byStatus', {object_type: 'Order', measures: [{agg: 'count', name: 'orders'}],\n"
                           "                                             by: ['status']});",
                           "Pramanyx.rows('byStatus', {entity: 'Order', columns: ['status'], limit: 5});")
    assert listing != PAGE
    assert "returned only its first" not in " ".join(app_test.run(CONN, listing, call=cut)["findings"])
    # the page's own limit, filled, is the same cut (Funnel Studio asked for limit 1000 and got 1000, "not truncated")
    own_limit = PAGE.replace("by: ['status']});", "by: ['status'], limit: 1});")
    assert own_limit != PAGE
    assert "The query byStatus returned only its first" in " ".join(app_test.run(CONN, own_limit)["findings"])
    ranked = PAGE.replace("by: ['status']});", "by: ['status'], limit: 1, order_by: 'orders', descending: true});")
    assert "returned only its first" not in " ".join(app_test.run(CONN, ranked)["findings"])
    by_key = PAGE.replace("by: ['status']});", "by: ['status'], limit: 1, order_by: 'status'});")
    assert "The query byStatus returned only its first" in " ".join(app_test.run(CONN, by_key)["findings"])


@needs_browser
def test_a_query_made_twice_under_one_name_fails_the_test_even_when_the_page_catches_it(served):
    """2026-12-02: Cohort Retention made 'order-history' once per chunk, caught the refusal, printed it, and passed."""
    twice = PAGE.replace("byStatus.run();", "byStatus.run();\ntry { Pramanyx.query('byStatus', {object_type: 'Order', "
                         "measures: [{agg: 'count', name: 'orders'}], by: ['status']}); } catch (e) { /* shown, not raised */ }")
    assert twice != PAGE
    said = " ".join(app_test.run(CONN, twice)["findings"])
    assert 'a query named "byStatus" already exists' in said, said


def test_the_platform_says_an_answer_was_cut_at_the_pages_own_limit_and_only_then(served):
    """Whether there was more is known, not guessed: one row past the limit is asked for and trimmed."""
    args = {"object_type": "Order", "measures": [{"agg": "count", "name": "orders"}], "by": ["status"]}
    every = calls.dispatch(CONN, "query", args)["result"]
    groups = len(every["rows"])
    assert groups >= 2 and not every.get("truncated")
    cut = calls.dispatch(CONN, "query", {**args, "limit": groups - 1})["result"]
    assert len(cut["rows"]) == groups - 1 and cut["truncated"] is True
    exact = calls.dispatch(CONN, "query", {**args, "limit": groups})["result"]
    assert len(exact["rows"]) == groups and not exact.get("truncated")


OVERTAKEN = """<!doctype html><html><head><title>O</title></head><body>
<div data-pramanyx-block="out" data-pramanyx-label="Orders by status" data-pramanyx-query="byStatus"><p id="out">waiting</p></div>
<script>
const q = Pramanyx.query('byStatus', {object_type: 'Order', measures: [{agg: 'count', name: 'orders'}], by: ['status']});
(async () => {
  const first = q.run();          // awaited by the page…
  q.run();                        // …and overtaken before it answers, as a frame's look or a canvas filter re-asks it
  const got = await first;
  document.getElementById('out').textContent = 'rows ' + got.records.length;   // as a real page reads it: null throws
})();
</script></body></html>"""


@needs_browser
def test_a_run_overtaken_by_a_newer_one_answers_with_the_newer_answer_never_with_nothing(served):
    """2026-12-02: Cohort Retention passed its test and failed live — "Cannot read properties of null (reading
    'records')": the frame re-asked its queries on learning the canvas's look, and the run the page awaited answered null."""
    verdict = app_test.run(CONN, OVERTAKEN)
    said = " ".join(verdict["findings"])
    assert verdict["status"] == app_test.PASSED, said


INK = """<!doctype html><html><head><title>I</title></head><body>
<div data-pramanyx-block="c" data-pramanyx-label="Orders by status" data-pramanyx-query="byStatus"><div id="c" style="width:400px"></div></div>
<script>
const ink = Pramanyx.token('--t1');
const q = Pramanyx.query('byStatus', {object_type: 'Order', measures: [{agg: 'count', name: 'orders'}], by: ['status']});
Pramanyx.chart(document.getElementById('c'), q, {width: 360, height: 160, config: {axis: {labelColor: ink, titleColor: ink}},
  mark: 'bar', encoding: {x: {field: 'status', type: 'nominal'}, y: {field: 'orders', type: 'quantitative'}}});
q.run();
</script></body></html>"""


@needs_browser
def test_a_chart_drawn_before_the_hosts_theme_is_in_the_house_never_on_vegas_white(served):
    """2026-12-02: Funnel Studio wrote its axes in the house's light ink and failed — light on white — because a chart
    drawn before the host's theme arrived had Vega's own white background."""
    verdict = app_test.run(CONN, INK)
    said = " ".join(verdict["findings"])
    assert "cannot be read" not in said, said


PARTS = """<!doctype html><html><head><title>P</title></head><body>
<div data-pramanyx-block="out" data-pramanyx-label="Orders in parts" data-pramanyx-query="part"><p id="out">waiting</p></div>
<script>
const q = Pramanyx.query('part', {object_type: 'Order', measures: [{agg: 'count', name: 'orders'}], by: ['status']});
(async () => {
  const statuses = (await Pramanyx.values('Order.status')).records.map(r => r.status).slice(0, 3);
  // one query, run at once in parts — each part must answer with its own rows
  const parts = await Promise.all(statuses.map(s => q.run({filters: [{path: 'status', op: '=', value: s}]})));
  parts.forEach((p, i) => {
    const got = p.records.map(r => r.status);
    if (got.length !== 1 || got[0] !== statuses[i]) throw new Error('part ' + statuses[i] + ' answered ' + JSON.stringify(got));
  });
  document.getElementById('out').textContent = 'parts ' + parts.length;
})();
</script></body></html>"""


@needs_browser
def test_one_query_run_at_once_in_parts_answers_each_part_with_its_own_rows(served):
    """2026-12-02: Cohort Retention read its cohorts in parts; an overtaken run answered with the newest run's answer, and
    every part showed the 2019 cohorts."""
    verdict = app_test.run(CONN, PARTS)
    said = " ".join(verdict["findings"])
    assert "answered" not in said and verdict["status"] == app_test.PASSED, said
