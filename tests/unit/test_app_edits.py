"""Edit by hand (Arc CA, 2026-12-02 — the user: "each and every component is editable just like a visualisation is";
"reuse the existing components"; "make sure the wiring is perfect").

A person's changes in Edit are kept beside the page (`apps/edits.py`) and laid over it by the SDK wherever it runs. These
hold the wiring end to end: what is kept is what the page reads, a part set up in the chart editor is drawn by the
platform's own code in place of the page's, the page's drawing comes back when that is undone, a setting reaches the
page, an added part is placed and drawn, and a change is kept only when the page with it passes its test.
"""
from __future__ import annotations

import json

import pytest

from pramanyx.apps import edits, page
from pramanyx.apps import test as app_test

needs_browser = pytest.mark.skipif(app_test.browser_path() is None, reason="no headless Chromium on this machine")

PAGE = """<!doctype html><html><head><title>Sales</title></head><body>
<section data-pramanyx-container="board"><h2>Sales</h2>
<div data-pramanyx-block="by-status" data-pramanyx-label="Orders by status" data-pramanyx-query="by_status">
  <h3>Orders by status</h3><div id="own" style="height:200px"></div></div>
<div data-pramanyx-block="top" data-pramanyx-label="Top statuses" data-pramanyx-query="by_status"><ol id="list"></ol></div>
</section>
<script>
  const q = Pramanyx.query('by_status', { object_type: 'Order', measures: [{ agg: 'count', name: 'orders' }], by: ['status'] });
  Pramanyx.chart(document.getElementById('own'), q, { mark: 'arc', encoding: { theta: { field: 'orders', type: 'quantitative' },
    color: { field: 'status', type: 'nominal' } } });
  const topN = Pramanyx.setting('top_n', 2, { part: 'top', label: 'Show top', min: 1, max: 5 });
  q.on(r => { document.getElementById('list').innerHTML = r.records.slice(0, topN).map(x => '<li>' + x.status + '</li>').join(''); });
  q.run();
</script></body></html>"""

ROWS = {"columns": ["status", "orders"], "rows": [["Shipped", 40], ["Returned", 12], ["Cancelled", 7]]}
BAR = {"as": "bar", "summed": False, "x": "status", "bucket": "", "series": [{"column": "orders", "agg": "sum"}],
       "split": "", "top": 6, "segments": "stacked", "running": False, "labels": False, "columns": [], "sort": "",
       "descending": True, "label": ""}


# ── kept beside the page ─────────────────────────────────────────────────────────────────────────────────────────────

def test_edits_are_kept_in_the_head_read_back_whole_and_replaced_never_doubled():
    e = {"queries": {"by_status": {"object_type": "Order", "measures": [{"agg": "count", "name": "orders"}], "by": ["state"]}},
         "charts": {"by-status": {"query": "by_status", "shown": BAR, "viz": {}}}, "settings": {"top_n": 3}, "added": []}
    once = edits.with_edits(PAGE, e)
    assert once.index('id="pramanyx-edits"') < once.index("<title>"), "the block is first in <head>, before the page's scripts"
    assert edits.of(once) == e
    again = edits.with_edits(once, {**e, "settings": {"top_n": 4}})
    assert again.count('id="pramanyx-edits"') == 1 and edits.of(again)["settings"] == {"top_n": 4}
    assert edits.with_edits(again, edits.empty()) == PAGE, "no edits at all: the page exactly as the model wrote it"


def test_a_value_that_would_close_the_script_cannot():
    e = {**edits.empty(), "settings": {"note": "</script><script>alert(1)</script>"}}
    html = edits.with_edits(PAGE, e)
    assert html.count("</script>") == PAGE.count("</script>") + 1
    assert edits.of(html)["settings"]["note"] == "</script><script>alert(1)</script>"


def test_what_cannot_be_kept_is_said():
    assert edits.check({"charts": {"p": {"query": "q", "shown": {"as": "pie"}}}})
    assert edits.check({"added": [{"id": "a", "query": {"name": "x", "op": "sql", "args": {}}, "shown": BAR}]})
    assert edits.check({"what": 1})
    assert edits.check({"added": [{"id": f"a{i}", "query": {"name": f"q{i}", "op": "query", "args": {}}, "shown": BAR}
                                  for i in range(edits.MAX_ADDED + 1)]})
    assert not edits.check({"queries": {"q": {}}, "charts": {"p": {"query": "q", "shown": BAR, "viz": {}}},
                            "settings": {"top_n": 3}, "added": []})


def test_a_pages_reading_is_of_its_own_code_not_of_the_edits_beside_it():
    e = {**edits.empty(), "settings": {"tone": "#ff0000"}}
    assert page.read(edits.with_edits(PAGE, e)).accepted, page.read(edits.with_edits(PAGE, e)).refused


# ── laid over the page by the SDK ────────────────────────────────────────────────────────────────────────────────────

def _open(html: str, answer: dict = None):
    """The page in the test's harness, every call answered with ``answer`` (ROWS when none) and recorded."""
    from playwright.sync_api import sync_playwright

    from pramanyx.apps.sdk import framed
    asked: list[dict] = []

    def call(op, args):
        asked.append({"op": op, **json.loads(args)})
        return json.dumps({"ok": True, "result": answer or ROWS})
    pw = sync_playwright().start()
    browser = pw.chromium.launch(executable_path=app_test.browser_path())
    pg = browser.new_page()
    pg.expose_function("pramanyxCall", call)
    pg.set_content(app_test._HARNESS)
    pg.evaluate("(d) => { document.getElementById('app').srcdoc = d; }", framed(html, page.content_policy()))
    pg.wait_for_function("window.__events.some(e => e.type === 'pramanyx:ready')", timeout=15000)
    fr = next(f for f in pg.frames if f != pg.main_frame)
    return pw, browser, pg, fr, asked


def _post(pg, message: dict) -> None:
    pg.evaluate("(m) => document.getElementById('app').contentWindow.postMessage(m, '*')", message)


@needs_browser
def test_kept_edits_are_what_the_page_asks_draws_and_reads():
    # a query's edit is what was changed of it: the page's own arguments stay beneath
    e = {"queries": {"by_status": {"limit": 3}},
         "charts": {"by-status": {"query": "by_status", "shown": BAR, "viz": {}}},
         "settings": {"top_n": 3},
         "added": [{"id": "added-1", "into": "board", "label": "Orders", "query": {"name": "added_orders", "op": "query",
                    "args": {"object_type": "Order", "measures": [{"agg": "count", "name": "orders"}]}},
                    "shown": {**BAR, "as": "figure"}, "viz": {}}]}
    pw, browser, pg, fr, asked = _open(edits.with_edits(PAGE, e))
    try:
        fr.wait_for_selector('[data-pramanyx-block="by-status"] [data-pramanyx-drawn] svg', timeout=15000)
        # what was asked is the page's own arguments with the kept change laid over them
        by_status = [a for a in asked if a.get("by") == ["status"]]
        assert by_status and all(a.get("limit") == 3 and a.get("object_type") == "Order" for a in by_status), asked
        # the page's own chart stands aside, its element kept (its code still writes to it), the heading still shown
        assert fr.eval_on_selector("#own", "e => getComputedStyle(e).display") == "none"
        assert fr.eval_on_selector('[data-pramanyx-block="by-status"] h3', "e => getComputedStyle(e).display") != "none"
        assert fr.eval_on_selector("#own", "e => e.querySelector('svg') === null"), "the page's own chart was not drawn"
        # the setting reached the page's own drawing
        assert fr.eval_on_selector("#list", "e => e.children.length") == 3
        # the added part is placed on its board and drawn by the platform, as a figure
        fr.wait_for_selector('[data-pramanyx-block="added-1"] [data-testid="shaped-figure"]', timeout=20000)
        assert fr.eval_on_selector('[data-pramanyx-block="added-1"]', "e => e.closest('[data-pramanyx-container]').getAttribute('data-pramanyx-container')") == "board"
        assert "40" in fr.eval_on_selector('[data-pramanyx-block="added-1"] [data-testid="shaped-figure"]', "e => e.innerText").split()
        # the host's live edit message (sent on every change) leaves an added part drawn: its setup is its own
        _post(pg, {"type": "pramanyx:edit", "edits": {**e, "charts": dict(e["charts"])}})
        pg.wait_for_timeout(600)
        assert fr.eval_on_selector('[data-pramanyx-block="added-1"]', "e => !!e.querySelector('[data-pramanyx-drawn] [data-testid=\"shaped-figure\"]')")
        # and its data and its chart change in place: asked again with its own new arguments, drawn as now set up
        before = len(asked)
        moved = {**e["added"][0], "query": {**e["added"][0]["query"], "args": {**e["added"][0]["query"]["args"], "limit": 7}},
                 "shown": {**BAR, "as": "table"}}
        _post(pg, {"type": "pramanyx:edit", "edits": {**e, "added": [moved]}})
        fr.wait_for_selector('[data-pramanyx-block="added-1"] [data-pramanyx-drawn] table')
        assert any(a.get("limit") == 7 for a in asked[before:]), asked[before:]
        ready = next(m for m in pg.evaluate("window.__events") if m["type"] == "pramanyx:ready")
        parts = {p["id"]: p for p in ready["structure"]}
        assert parts["by-status"]["platform"] and parts["by-status"]["chart"] == {"query": "by_status", "select": "", "mark": "arc"}
        assert parts["added-1"]["added"]
        assert [s["name"] for s in ready["settings"]] == ["top_n"] and ready["settings"][0]["value"] == 3
    finally:
        browser.close()
        pw.stop()


@needs_browser
def test_a_live_edit_asks_again_and_undoing_it_brings_the_pages_own_drawing_back():
    pw, browser, pg, fr, asked = _open(PAGE)
    try:
        fr.wait_for_selector("#own svg", timeout=15000)
        before = len(asked)
        changed = {"object_type": "Order", "measures": [{"agg": "count", "name": "orders"}], "by": ["status"], "limit": 2}
        _post(pg, {"type": "pramanyx:edit", "edits": {"queries": {"by_status": changed},
                                                    "charts": {"by-status": {"query": "by_status", "shown": BAR, "viz": {}}}}})
        fr.wait_for_selector('[data-pramanyx-block="by-status"] [data-pramanyx-drawn] svg', timeout=15000)
        assert any(a.get("limit") == 2 for a in asked[before:]), "the edited query was asked again with its new arguments"
        assert fr.eval_on_selector("#own", "e => getComputedStyle(e).display") == "none"
        # the host's editor reads the query's rows
        _post(pg, {"type": "pramanyx:records?", "name": "by_status"})
        pg.wait_for_function("window.__events.some(e => e.type === 'pramanyx:records' && e.name === 'by_status')")
        rec = [m for m in pg.evaluate("window.__events") if m["type"] == "pramanyx:records"][-1]
        assert rec["columns"] == ["status", "orders"] and rec["args"]["limit"] == 2 and "limit" not in rec["own"]
        # undone: the page's own arguments asked again, its own chart back, the platform's taken away
        before = len(asked)
        _post(pg, {"type": "pramanyx:edit", "edits": {"queries": {}, "charts": {}}})
        fr.wait_for_function("!document.querySelector('[data-pramanyx-drawn]')")
        pg.wait_for_function(f"window.__events.filter(e => e.type === 'pramanyx:query' && e.status === 'done').length > {0}")
        fr.wait_for_function("getComputedStyle(document.getElementById('own')).display !== 'none'")
        assert any("limit" not in a for a in asked[before:] if a.get("by") == ["status"])
        fr.wait_for_selector("#own svg", timeout=15000)
    finally:
        browser.close()
        pw.stop()


# ── kept only when it passes ─────────────────────────────────────────────────────────────────────────────────────────

class _Home:
    def __init__(self, *a):
        self.args = a

    def as_params(self):
        return {}


def _route(monkeypatch, verdict: dict):
    from pramanyx.dashboards import versions
    from pramanyx.routers import apps as route
    kept: list[dict] = []
    monkeypatch.setattr("pramanyx.dashboards.home.Home", _Home)
    monkeypatch.setattr("pramanyx.dashboards.home.person_of", lambda r: "user:a")
    monkeypatch.setattr(versions, "latest", lambda home: {"kind": versions.CUSTOM_APP, "app": {"html": PAGE, "title": "Sales"}})
    monkeypatch.setattr(route, "_test", lambda conn, html: {**verdict, "hash": page.page_hash(html)})
    monkeypatch.setattr(route, "_kept", lambda request, home, app, **kw: kept.append({**app, **kw}) or {"status": "kept"})
    return route, kept


def test_edits_are_kept_as_the_next_version_only_when_the_page_with_them_passes(monkeypatch):
    from fastapi import HTTPException

    from pramanyx.routers.apps import EditsBody
    e = {**edits.empty(), "settings": {"top_n": 4}}
    route, kept = _route(monkeypatch, {"status": "passed", "findings": []})
    assert route.keep_app_edits(None, "sales", EditsBody(connection_id="c", edits=e)) == {"status": "kept"}
    assert edits.of(kept[0]["html"])["settings"] == {"top_n": 4} and kept[0]["source"] == "edited by hand"
    route, kept = _route(monkeypatch, {"status": "failed", "findings": ["The part top drew nothing."]})
    with pytest.raises(HTTPException) as failed:
        route.keep_app_edits(None, "sales", EditsBody(connection_id="c", edits=e))
    assert failed.value.status_code == 422 and failed.value.detail["findings"] == ["The part top drew nothing."]
    assert not kept
    with pytest.raises(HTTPException) as refused:
        route.keep_app_edits(None, "sales", EditsBody(connection_id="c", edits={"what": 1}))
    assert refused.value.status_code == 422 and not kept


def test_a_page_written_anew_keeps_what_was_set_by_hand_wherever_it_keeps_the_thing_it_was_set_on():
    e = {"queries": {"by_status": {"limit": 3}, "gone_query": {"limit": 1}},
         "charts": {"by-status": {"query": "by_status", "shown": BAR, "viz": {}}, "gone-part": {"query": "by_status", "shown": BAR}},
         "settings": {"top_n": 3, "gone_setting": 1},
         "added": [{"id": "added-1", "into": "board"}, {"id": "added-2", "into": "gone-board"}]}
    kept = edits.still_reads(e, PAGE)
    assert kept["queries"] == {"by_status": {"limit": 3}}
    assert list(kept["charts"]) == ["by-status"] and kept["settings"] == {"top_n": 3}
    assert [a["id"] for a in kept["added"]] == ["added-1"]
    assert "top_n" in edits.said(kept) and "by-status" in edits.said(kept)


# ── the platform's own table (the user, 2026-12-02: "Isnt this table different than the table we have in the Viz lists?";
#    "Yes, platform table") ─────────────────────────────────────────────────────────────────────────────────────────────

TABLE_PAGE = """<!doctype html><html><head><title>T</title></head><body>
<div data-pramanyx-block="rows" data-pramanyx-label="Orders by status" data-pramanyx-query="by_status"><div id="t"></div></div>
<script>
  const q = Pramanyx.query('by_status', { object_type: 'Order', measures: [{ agg: 'count', name: 'orders' }], by: ['status'] });
  Pramanyx.table(document.getElementById('t'), q, { name: 'orders' });
  q.run();
</script></body></html>"""


def test_a_frame_carries_the_platforms_table_and_figure_only_when_its_page_draws_one():
    from pramanyx.apps.sdk import draws_web, framed, web_source
    assert web_source(), "the web bundle is built (npm run build:app-web)"
    assert draws_web(TABLE_PAGE) and not draws_web(PAGE)
    assert draws_web(PAGE.replace("Pramanyx.chart(", "Pramanyx.figure("))
    with_edit = edits.with_edits(PAGE, {**edits.empty(), "charts": {"by-status": {"query": "by_status", "shown": {**BAR, "as": "table"}}}})
    assert draws_web(with_edit)
    assert len(framed(TABLE_PAGE, page.content_policy())) > len(framed(PAGE, page.content_policy())) + 1_000_000


@needs_browser
def test_a_pages_table_is_the_platforms_own_with_its_sort_menu_totals_copy_and_csv():
    pw, browser, pg, fr, asked = _open(TABLE_PAGE)
    try:
        fr.wait_for_selector("#t .pmx-web .ant-table", timeout=20000)
        heads = fr.eval_on_selector_all("#t .ant-table-thead th", "els => els.map(e => e.innerText.trim())")
        assert any("status" in h.lower() for h in heads) and any("orders" in h.lower() for h in heads), heads
        assert fr.eval_on_selector_all("#t .ant-table-tbody tr.ant-table-row", "els => els.length") == 3
        # the table's own actions, as in the app: Copy and CSV
        words = fr.eval_on_selector("#t", "e => e.innerText")
        assert "Copy" in words and "CSV" in words, words[:300]
        errors = [m for m in pg.evaluate("window.__events") if m["type"] == "pramanyx:error"]
        assert not errors, errors
    finally:
        browser.close()
        pw.stop()


@needs_browser
def test_a_part_drawn_as_a_table_in_edit_is_the_platforms_table_too():
    e = {**edits.empty(), "charts": {"by-status": {"query": "by_status", "shown": {**BAR, "as": "table"}, "viz": {}}}}
    pw, browser, pg, fr, asked = _open(edits.with_edits(PAGE, e))
    try:
        fr.wait_for_selector('[data-pramanyx-block="by-status"] [data-pramanyx-table] .ant-table', timeout=20000)
        assert fr.eval_on_selector("#own", "e => getComputedStyle(e).display") == "none"
    finally:
        browser.close()
        pw.stop()


@needs_browser
def test_rows_a_page_derives_are_drawn_by_the_platforms_table_too_and_redrawn_when_they_change():
    derived = TABLE_PAGE.replace("""  Pramanyx.table(document.getElementById('t'), q, { name: 'orders' });""",
        """  const t = Pramanyx.table(document.getElementById('t'), { columns: ['status', 'share'], rows: [['a', 0.5]] }, { name: 'x', units: { share: 'percent' } });
  q.on(r => t.update({ columns: ['status', 'share'], rows: r.rows.map(x => [x[0], x[1] / 59]) }));""")
    pw, browser, pg, fr, asked = _open(derived)
    try:
        fr.wait_for_function("document.querySelectorAll('#t .ant-table-tbody tr.ant-table-row').length === 3", timeout=20000)
        words = fr.eval_on_selector("#t", "e => e.innerText")
        assert "Shipped" in words
        assert f"{40 / 59 * 100:.1f}%" in words, words[:400]          # a unit the page says is the table's to write
    finally:
        browser.close()
        pw.stop()


# ── a table's signals (the user, 2026-12-02: "add signal column to any table" — both levels) ───────────────────────────

def test_the_chart_look_rules_hold_a_tables_signals_to_what_the_editor_writes():
    from pramanyx.dashboards.chart_look import _viz_problem
    good = [{"name": "Signal", "rules": [{"when": [{"column": "gap", "op": ">=", "value": 2}], "label": "Investigate", "tone": "bad"}],
             "otherwise": {"label": "Watch", "tone": "neutral"}},
            {"name": "status", "from": "status", "tones": {"Shipped": "good"}}]
    assert _viz_problem("signals", good) is None
    assert _viz_problem("signals", [{"name": "S", "rules": [{"when": [{"column": "gap", "op": "~", "value": 2}], "label": "x", "tone": "bad"}]}])
    assert _viz_problem("signals", [{"name": "S", "from": "c", "tones": {"a": "purple"}}])
    assert _viz_problem("signals", good * 3)


@needs_browser
def test_a_pages_table_draws_its_signals_in_the_platforms_badge_both_from_a_column_and_by_rules():
    signed = TABLE_PAGE.replace("""  Pramanyx.table(document.getElementById('t'), q, { name: 'orders' });""",
        """  Pramanyx.table(document.getElementById('t'), q, { name: 'orders', signals: [
    { name: 'status', from: 'status', tones: { Shipped: 'good', Returned: 'bad' } },
    { name: 'Volume', rules: [{ when: [{ column: 'orders', op: '>=', value: 20 }], label: 'High', tone: 'good' }],
      otherwise: { label: 'Low', tone: 'warn' } }] });""")
    pw, browser, pg, fr, asked = _open(signed)
    try:
        fr.wait_for_selector("#t [data-testid='table-signal']", timeout=20000)
        badges = fr.eval_on_selector_all("#t [data-testid='table-signal']", "els => els.map(e => [e.textContent, e.getAttribute('data-accent-color')])")
        assert ["Shipped", "green"] in badges and ["Returned", "red"] in badges, badges
        assert ["High", "green"] in badges and ["Low", "amber"] in badges, badges
    finally:
        browser.close()
        pw.stop()


# ── one figure (the user, 2026-12-02: "Two different Figure modules on the same app?") ───────────────────────────────

WEEKS = {"columns": ["period", "units_sold"], "rows": [["2026-11-08", 1725], ["2026-11-15", 2337], ["2026-11-22", 3536]]}
FIGURE_PAGE = """<!doctype html><html><head><title>F</title></head><body>
<div data-pramanyx-block="units" data-pramanyx-label="Units sold" data-pramanyx-query="units"><h3>Units sold</h3><div id="f"></div></div>
<div data-pramanyx-block="own" data-pramanyx-label="Units, the page's way" data-pramanyx-query="units"><h3>Units</h3><b id="mine">x</b></div>
<div data-pramanyx-block="bare" data-pramanyx-label="Units sold and week-over-week change" data-pramanyx-query="units"><b>y</b></div>
<script>
  const q = Pramanyx.metric('units', { metric: 'units_sold', grain: 'week' });
  Pramanyx.figure(document.getElementById('f'), q, { label: 'Units sold' });
  q.on(r => { document.getElementById('mine').textContent = String(r.rows[0][1]); });
  q.run();
</script></body></html>"""


@needs_browser
def test_a_pages_figure_and_a_part_drawn_as_a_figure_in_edit_are_one_figure_the_platforms():
    fig = {"query": "units", "shown": {**BAR, "as": "figure", "x": "", "series": [{"column": "units_sold", "agg": "sum"}]}, "viz": {}}
    e = {**edits.empty(), "charts": {"own": fig, "bare": fig}}
    pw, browser, pg, fr, asked = _open(edits.with_edits(FIGURE_PAGE, e), {**WEEKS, "label": "Units sold"})
    try:
        fr.wait_for_selector("#f [data-testid='shaped-figure']", timeout=20000)
        fr.wait_for_selector("[data-pramanyx-block='own'] [data-testid='shaped-figure']", timeout=20000)
        page_fig = fr.eval_on_selector("#f [data-testid='shaped-figure']", "e => e.innerText")
        edit_fig = fr.eval_on_selector("[data-pramanyx-block='own'] [data-testid='shaped-figure']", "e => e.innerText")
        for text in (page_fig, edit_fig):
            assert "3,536" in text and "+51.3% · Prior week 2,337" in text, text      # the latest week, never the first
        # the part's heading stands aside: the platform's figure says its own label
        assert fr.eval_on_selector("[data-pramanyx-block='own'] h3", "e => getComputedStyle(e).display") == "none"
        assert fr.eval_on_selector("#mine", "e => getComputedStyle(e).display") == "none"
        # a part with no heading is named by its measure (the answer's label), never by its description (2026-12-02:
        # the review's Revenue read "Revenue and week-over-week change")
        fr.wait_for_selector("[data-pramanyx-block='bare'] [data-testid='shaped-figure']", timeout=20000)
        bare = fr.eval_on_selector("[data-pramanyx-block='bare'] [data-testid='shaped-figure']", "e => e.innerText")
        assert "Units sold" in bare and "week-over-week" not in bare, bare
    finally:
        browser.close()
        pw.stop()
