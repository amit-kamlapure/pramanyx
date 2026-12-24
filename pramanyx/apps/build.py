"""A custom app, written whole by a model and tested before it is kept (Arc CA, CA-5).

One set of tools, behind two doors — the in-app "describe the app" box (`POST /apps/custom/build/stream`, run here on the
platform's own tool loop) and the Coworker (the same tools over MCP, `mcp/server.py`). Either way:

    app_catalog  what there is to ask for on this connection — entities, properties, links, segments, governed metrics
    app_try      run one call the page will make, as the person, and see its first rows or the platform's refusal
    app_write    keep the page: read it (`apps/page.py`), open it in a headless browser (`apps/test.py`), keep the
                 version with the verdict, and say back every finding to fix

The model writes the whole page (the user, 2026-12-02: "Im okay to let model write the whole page provided we test it
first"). Nothing it writes reaches a reader until its page passed: a version is a draft, and publishing a custom app is
refused until its exact page passed its test (`dashboards/versions.untested`).
"""
from __future__ import annotations

import json
import re
import threading
from datetime import date
from typing import Any, Callable, Optional

#: Where an app's build is traced.
SITE = "apps.build"
#: Steps the model may take: the catalog, the queries it tries, the pages it writes and rewrites.
MAX_STEPS = 24
#: The most pages one build writes: a page that has not passed after these is kept as it stands, with its findings.
MAX_WRITES = 4
#: The longest description of an app a person may write.
MAX_PROMPT = 6000
#: The most rows a tried call shows the model.
TRY_ROWS = 8

Hear = Callable[[dict], None]

SYSTEM = """You build ONE app for a person: a single, complete HTML page that runs inside the Pramanyx platform and gets \
every figure from the platform. You design and write the whole page — what it shows, how it is laid out, what a reader \
can do on it. Nobody gives you a template: compose it for this person's purpose the way a good product designer would.

How to think about it:
- Start from what the person needs to know or do, and what they will ask first; lead with that. Put each figure beside \
what makes it meaningful — an earlier period, a target, the whole it is part of — and say what it is compared with.
- Choose each view for its question: a trend over time, a ranking, a share of a whole, a distribution, a map, a table \
of the objects behind a figure, or a bespoke visual when nothing standard says it. Vary them; never repeat one form for \
everything.
- Make it interactive where interaction answers a question: a click on a mark filters the rest of the page, a control \
changes the period or a split, a row opens the objects behind a figure. Every control must change something a reader can \
see.
- Say what a reader needs to trust what they see, where they see it: which dates are covered, a partial last period, \
data that starts late. Never decoration, never filler text.

The platform's house — the page is held to it, and refused otherwise:
- Fonts, colours and sizes are the platform's. The page is given its fonts (var(--font-sans) for words, var(--font-mono) for \
figures), its tokens (var(--bg-0) page, var(--bg-1..4) surfaces, var(--t1..t4) text from strongest, var(--card-edge), \
var(--accent), var(--good), var(--bad), var(--warn), var(--r1..r3) radii) and classes on its type scale (.px-card, \
.px-label, .px-meta, .px-lead, .px-figure, .px-num, .px-good, .px-bad; h1 22px, h2 18px, h3 14px). Write no colour \
literal; font sizes only 11, 12, 13, 14, 15, 18, 22, 28 px.
- The page sits on the dashboard's ground, under its title row, its gutter already given: its outermost element has no \
side padding and at most 8px above, so its edge lines up with a dashboard's cards. It sets no max-width of its own.
- Every chart is Pramanyx.chart(el, query, vegaLiteSpec, {select}): a Vega-Lite spec with NO data of its own (the \
query's records are its data), drawn in the platform's theme. With select: "<field>", a click on a mark filters every \
query linked from that query (Pramanyx.link) by that field, and the chosen marks stay lit. No other chart library. For a \
bespoke visual drawn by hand (SVG or canvas), colour series with Pramanyx.color(i) and read tokens with \
Pramanyx.token("--t2"). Prefer Pramanyx.chart for every bar, line, area or scatter: a person edits it later in the \
platform's chart editor; a visual drawn by hand can only be changed by asking.
- Every figure (one number: a total, a rate, a count) is Pramanyx.figure(el, query, {label, measure, units}): the \
platform's own figure — a query with a grain is read at its latest period, with its change on the period before \
("+51.3% · Prior week 2,337"). A number the page works out itself: f = Pramanyx.figure(el, {value, prior: {value, \
period: "week"}, format: "money" | "percent"}, {label}), then f.update({...}). Write no figure of your own.
- Every table of a query's rows is Pramanyx.table(el, query, {name}): the platform's own result table, as every other \
surface draws one — sort and a menu on each column, totals, Copy and CSV. Rows the page derives itself (a change, a \
gap, a signal across queries) are drawn by the same table: t = Pramanyx.table(el, {columns, rows}, {name, units}), then \
t.update({columns, rows}) when they change. Write no <table> of your own. Say each column's unit in units — \
{"<column>": "currency:USD" | "ratio" | "pp"} — and give the table the numbers themselves: a percent as a fraction, \
"ratio" (0.102 for 10.2%, 1.7 for +170%), a gap between two percentages in points (2.2 for +2.2 points). The table formats them, as it does \
everywhere. A column of signals (a word saying what a row calls for) is drawn in colour with signals: \
[{"name": "<column>", "from": "<column>", "tones": {"<word>": "good" | "warn" | "bad" | "info" | "neutral"}}] — or \
worked out by the table itself: [{"name": "Signal", "rules": [{"when": [{"column", "op": > >= < <= = != contains, \
"value"}], "label", "tone"}], "otherwise": {"label", "tone"}}], a person may change later.
- Pramanyx.setting(name, fallback, {part, label, min?, max?, step?, options?, unit?}) returns a value the page draws \
with — a top N, a threshold, a target — that a person may change later in Edit without asking for a change. Read every \
such number through it (never a literal in the code), with `part` the data-pramanyx-block id it belongs to.

For live planning inputs, expose a named Pramanyx.setting per input, and recompute dependent figures from it. \
The native Live data panel in Edit links these settings to sheet fields and handles reviewed writes and declared \
actions. Set data-pramanyx-setting on each editable input to its exact setting name. Never simulate a save or send write requests from HTML.
When a person wants a linked editable planning table, reserve a full-width 132px-high empty \
<div data-pramanyx-workbook="inputs"></div> for the native linked sheet's current record. Keep it in the layout \
above calculated outputs. Label this Planning table. The Saved row is protected, the Plan row is editable. Use input listeners on mapped controls to redraw all dependent values when the grid \
changes. A preset must update those controls too. The host handles the grid, review and saving.

Data comes ONLY through the `Pramanyx` object the platform injects (never import it). Every call runs as the person \
reading the page, under their row policies. You write no SQL.
- Pramanyx.metric(name, {metric, by?, grain?, start?, end?, filters?, window?, limit?}) — a GOVERNED metric by its \
catalog name. `by` takes property paths of the metric's entity or through its links by link name \
(e.g. "order_item_to_product.category"). grain: day|week|month|quarter|year (the result has a `period` column). \
start is inclusive, end EXCLUSIVE, both ISO dates. filters: [{path, op, value} or {path, op:"in", values:[…]}].
- Pramanyx.query(name, {object_type, measures:[{agg: count|count_distinct|sum|avg|min|max, path?, name}], by?, \
filters?, time?, grain?, start?, end?, segment?, order_by?, descending?, limit?}) — an aggregate the catalog has no \
metric for. `time` names the timestamp a grain or a period reads.
- Pramanyx.rows(name, {entity, columns?, filters?, segment?, order_by?, descending?, limit?, offset?}) — the objects \
behind a figure (the first column is the key).
- Pramanyx.funnel(name, {object_type, journey, step, steps:[…2 to 8 values, in order], start, end, time?, by?, \
within_hours?, filters?, segment?}) — journeys (rows sharing a `journey` value: a session, a customer) counted at each \
step, each reached strictly after the one before, over every row in the range. Answer: rows (step_index, step, journeys, \
of_entered, of_previous, entered, lost_from_previous, final; when split `by`'s value first and share_of_step, vs_all, standing) and result.funnel {entered, converted, conversion, by_step, \
biggest_drop {from, to, share_lost}, median_minutes_to_convert}. Every funnel is this — never worked out in the page.
- Pramanyx.cohort(name, {object_type, key, time?, grain?: day|week|month|quarter|year, cohorts?, periods?, end?, \
measures?: [{agg: count|sum, path?, name}], filters?, segment?}) — each `key` (a customer) in the cohort of its FIRST \
row's period, read over all its history, followed `periods` after. Answer rows: cohort, period_index, period, \
cohort_members, members, share, each measure, <measure>_per_member, <measure>_per_member_to_date, young (true: a period \
the data has not reached or not finished — no value, said as such). Every cohort and retention table is this. With \
members: {cohort: a cohort's first day, period_index: n} it lists WHO is in that one cell instead — rows <key>, each \
measure, last_seen; at most 480, largest first, said when cut. A click on a cohort cell that shows its members asks this.
- Pramanyx.values("Entity.path") — a property's values with counts, for a control's choices.
- q.on(fn) hears every answer: fn(result) with result.columns, result.rows, result.records (rows as objects keyed by \
column), result.sql. q.run(overrides?) runs it; q.where(filters) replaces its own filters and runs it. Make each \
named query once, at the top of the page: to read in parts (a range of ids at a time) or again for another scope, run \
the same query with other arguments — a second query of the same name is refused.
- Pramanyx.link(fromQuery, [toQueries], path) then Pramanyx.select(fromQuery, [values]) — a reader's pick on one \
query filters the others by that path, applied by the platform; select(fromQuery, []) clears it.
A failed call rejects with the platform's reason; pass q.on(fn, onError) to show it in the block instead.

Rules the page is held to (it is refused or fails its test otherwise):
1. One whole document, <!doctype html> to </html>, under 300 KB. Scripts only from cdn.jsdelivr.net, cdnjs.cloudflare.com \
or unpkg.com at exact versions (none is needed for charts).
2. No fetch, XMLHttpRequest, WebSocket, EventSource, sendBeacon, localStorage, sessionStorage or indexedDB.
3. Mark every part: data-pramanyx-block="<id>" data-pramanyx-label="<what it shows>" data-pramanyx-query="<query \
names>" on each figure, chart, table and control group; data-pramanyx-container="<id>" on groups of parts. A person \
changes the app later by picking a part: keep ids stable and meaningful, give each part the queries it reads by their \
names, and read a query's columns by its measures' names (a person may change what a measure counts, never its name).
4. Every block draws something: when a query returns no rows, write in the block what has none.
5. Controls are real <button>, <select> or <input> inside a block; each must work when used.
6. Figures are the platform's: format them, never recompute a governed figure in the page. A figure the page derives \
(a share, a change) says so in its label.
7. Run every query on load, so the page is never empty. Use the full width.
8. Every number is worked out by the platform over all the data it covers, never by the page over rows it was handed: \
the platform returns at most 1,000 rows or groups and cuts off the rest, so a total, a rate, a count or a funnel added up \
in the page from them is a sample. Ask for the numbers themselves — measures (count, count_distinct, sum, avg) by the few \
groups the page shows (a step, a week, a centre), over the period the page says. A query the platform cut off fails the \
test. A list of rows (Pramanyx.rows) may be cut off; the table then says it shows the first rows.

How to work: call app_catalog once. Call app_try for every call the page will make, with its real arguments, and fix \
each until it answers. Then call app_write with the whole page. If it is refused or its test finds anything, fix EVERY \
point and call app_write again with the whole corrected page. When the test passed, stop and say in one sentence what \
the app shows.

When you are asked to CHANGE an app, its page as it stands is given to you: change what is asked — and, when one block \
is named, that block and what it needs — and keep everything else exactly as it was."""


def _graph_catalog(connection_id: str, schema: Optional[str]) -> dict:
    from pramanyx.apps.calls import dispatch
    out = dispatch(connection_id, "catalog", {}, schema_name=schema)
    return out.get("result") or {} if out.get("ok") else {}


def catalog_words(connection_id: str, schema: Optional[str] = None) -> str:
    """What there is to ask for, compactly: each entity with its properties by role, its usable links (to-one first),
    its segments and the governed metrics keyed to it — with each metric's label and how it is defined."""
    from pramanyx.apps.lineage import tables_of
    cat = _graph_catalog(connection_id, schema)
    tables = tables_of(connection_id, schema)
    lines: list[str] = []
    for t in cat.get("object_types") or []:
        name = t.get("id") or t.get("object_type")
        props = t.get("properties") or {}
        table = tables.get(str(name), "")
        lines.append(f"## {name} ({t.get('display_name') or name}) — key {t.get('key')}, time {t.get('time') or '—'}"
                     + (f", table {table} (its properties are its columns)" if table else ""))
        for role, names in props.items():
            if names:
                lines.append(f"  {role}: {', '.join(names)}")
        links = [lk for lk in t.get("links") or [] if lk.get("usable", True)]
        if links:
            lines.append("  links: " + "; ".join(f"{lk['name']} → {lk.get('to')} ({lk.get('cardinality')})" for lk in links))
        if t.get("segments"):
            lines.append(f"  segments: {', '.join(t['segments'])}")
        if t.get("metrics"):
            lines.append(f"  metrics: {', '.join(t['metrics'])}")
    metrics = _metric_lines(connection_id)
    if metrics:
        lines.append("\n## Governed metrics (Pramanyx.metric)")
        lines.extend(metrics)
    return "\n".join(lines) or "This connection has no ontology yet: there is nothing a custom app can ask for."


def _metric_lines(connection_id: str) -> list[str]:
    try:
        from pramanyx.semantic.metrics import list_metrics
        rows = list_metrics(connection_id=connection_id)
    except Exception:  # noqa: BLE001 — the catalog's metric names still stand without their words
        return []
    out = []
    for m in rows:
        status = str(getattr(m, "status", "") or "")
        if status == "deprecated":
            continue
        label = getattr(m, "label", "") or ""
        about = " ".join(str(getattr(m, "description", "") or "").split())[:160]
        out.append(f"- {m.name} ({status or 'draft'}): {label}" + (f" — {about}" if about else ""))
    return out[:120]


def _tried(out: dict) -> dict:
    if not out.get("ok"):
        return {"ok": False, "error": out.get("error")}
    r = out.get("result") or {}
    rows = r.get("rows") or []
    return {"ok": True, "columns": r.get("columns"), "rows": rows[:TRY_ROWS], "row_count": len(rows),
            **({"truncated": True} if r.get("truncated") else {})}


_ID = re.compile(r"[^a-z0-9]+")


def app_id_for(title: str) -> str:
    """An id for a new app from its name: lowercase words joined by dashes, with a short tail of its own."""
    import uuid
    slug = _ID.sub("-", (title or "app").lower()).strip("-")[:36] or "app"
    return f"{slug}-{uuid.uuid4().hex[:6]}"


def tools(connection_id: str, owner: str, *, prompt: str, approved_by: str, built_by: dict,
          app_id: Optional[str] = None, schema: Optional[str] = None, hear: Optional[Hear] = None,
          stop: Optional[threading.Event] = None, kept_edits: Optional[dict] = None) -> tuple[list, dict]:
    """The three tools, and the state they share (``state["app_id"]``, ``state["last"]``)."""
    from pramanyx.agent.tool_loop import ToolSpec
    from pramanyx.apps import edits as _edits
    from pramanyx.apps import page as _page
    from pramanyx.apps import test as _test
    from pramanyx.apps.calls import dispatch
    from pramanyx.dashboards import versions
    from pramanyx.dashboards.home import Home
    state: dict[str, Any] = {"app_id": app_id, "writes": 0, "last": None}
    say = hear or (lambda frame: None)

    def check_stop() -> None:
        if stop is not None and stop.is_set():
            raise _Left()

    def catalog(_args: dict) -> dict:
        check_stop()
        say({"type": "reading", "what": "the catalog"})
        return {"catalog": catalog_words(connection_id, schema), "today": date.today().isoformat()}

    def try_call(args: dict) -> dict:
        check_stop()
        op, call_args = str(args.get("op") or ""), args.get("args") or {}
        if isinstance(call_args, str):
            try:
                call_args = json.loads(call_args)
            except ValueError:
                return {"ok": False, "error": "args must be a JSON object"}
        out = _tried(dispatch(connection_id, op, call_args, schema_name=schema))
        say({"type": "tried", "op": op, "ok": out["ok"], "rows": out.get("row_count"), "error": out.get("error")})
        return out

    def write(args: dict) -> dict:
        check_stop()
        html, title = str(args.get("html") or ""), " ".join(str(args.get("title") or "").split())
        description = str(args.get("description") or "")
        # what a person set by hand stays laid over the page wherever the new page keeps what it was set on
        html = _edits.with_edits(html, _edits.still_reads(kept_edits or _edits.empty(), html))
        if state["writes"] >= MAX_WRITES:
            return {"kept": False, "said": f"{MAX_WRITES} pages were written already. Stop and say what is left to fix."}
        seen = _page.read(html)
        if not seen.accepted:
            say({"type": "refused", "points": len(seen.refused), "said": list(seen.refused)})
            return {"kept": False, "refused": list(seen.refused),
                    "said": "The page was not kept. Fix every point and call app_write again with the whole page."}
        state["writes"] += 1
        state["app_id"] = state["app_id"] or app_id_for(title)
        say({"type": "testing", "round": state["writes"], "bytes": len(html.encode("utf-8"))})
        verdict = _test.run(connection_id, html, schema_name=schema)
        check_stop()
        home = Home(connection_id, owner, state["app_id"])
        kept = versions.keep_app(home, {"html": html, "title": title or "Custom app", "description": description,
                                        "prompt": prompt, "built_by": built_by, "test": verdict},
                                 approved_by=approved_by, source=f"written by {built_by.get('door') or 'a model'}")
        verdict.pop("preview", None)                 # kept as the keeper's preview; never said back
        state["last"] = {"status": kept.status, "version": kept.version, "test": verdict, "app_id": state["app_id"],
                         "title": title}
        say({"type": "tested", "round": state["writes"], "status": verdict.get("status"),
             "findings": verdict.get("findings") or [], "kept": kept.status, "version": kept.version,
             "app_id": state["app_id"]})
        if kept.status not in (versions.KEPT, versions.UNCHANGED):
            return {"kept": False, "refused": list(kept.sentences)}
        if verdict.get("status") == _test.PASSED:
            return {"kept": True, "app_id": state["app_id"], "test": "passed",
                    "said": "Kept and passed its test. Stop, and say in one sentence what the app shows."}
        return {"kept": True, "app_id": state["app_id"], "test": verdict.get("status"),
                "findings": verdict.get("findings") or [],
                "said": "Kept as a draft: its test found the points above. Fix every one and call app_write again with "
                        "the whole page." if verdict.get("status") == _test.FAILED else
                        "Kept, but not tested: " + "; ".join(verdict.get("findings") or [])}

    specs = [
        ToolSpec(name="app_catalog", run=catalog,
                 description="What this connection offers a custom app: entities with their properties, links, segments, "
                             "and the governed metrics. Call it once, first.",
                 parameters={"type": "object", "properties": {}}),
        ToolSpec(name="app_try", run=try_call,
                 description="Run one call the page will make (op: metric, query, rows or values; args exactly as the page "
                             "passes them), as the person, and see its columns and first rows — or the platform's reason.",
                 parameters={"type": "object", "properties": {
                     "op": {"type": "string", "enum": ["metric", "query", "rows", "values", "funnel", "cohort"]},
                     "args": {"type": "object", "description": "The call's arguments, as the page passes them."}},
                     "required": ["op", "args"]}),
        # A written page's "no" is a draft to fix, never the end (`tool_loop`'s refusal stop): on 2026-12-02 two refused
        # pages silenced app_write, and the model wrote the whole page fifteen times more, none of them read.
        ToolSpec(name="app_write", run=write, concludes=True,
                 description="Keep the whole page: it is read, opened in a headless browser and tested, and kept with the "
                             "verdict. Returns every finding to fix.",
                 parameters={"type": "object", "properties": {
                     "title": {"type": "string", "description": "The app's name, a few words."},
                     "description": {"type": "string", "description": "One line on what it is for."},
                     "html": {"type": "string", "description": "The whole page, <!doctype html> to </html>."}},
                     "required": ["title", "html"]}),
    ]
    return specs, state


class _Left(Exception):
    """The person left or pressed Stop: the model is asked nothing more."""


def build(connection_id: str, owner: str, prompt: str, *, approved_by: str, app_id: Optional[str] = None,
          schema: Optional[str] = None, provider: Any = None, hear: Optional[Hear] = None,
          stop: Optional[threading.Event] = None, target: str = "", door: str = "the Apps area") -> dict:
    """Have a model write a custom app for ``prompt`` and test it, keeping each page it writes as a version. Returns what
    became of it: the app's id, its last verdict, and the model's closing sentence."""
    from pramanyx.agent.tool_loop import run_tool_loop
    prompt = (prompt or "").strip()[:MAX_PROMPT]
    if not prompt:
        return {"built": False, "sentences": ["Say what the app should show and do."]}
    if provider is None:
        from pramanyx.llm.provider import get_provider
        provider = get_provider("coder")
    model = str(getattr(provider, "model", "") or "")
    kept_prompt = prompt
    kept_edits: Optional[dict] = None
    from pramanyx.apps import edits
    if app_id:
        from pramanyx.dashboards import versions
        from pramanyx.dashboards.home import Home
        live = versions.latest(Home(connection_id, owner, app_id))
        if live and live.get("kind") == versions.CUSTOM_APP and (live.get("app") or {}).get("html"):
            was = live["app"]
            # the app's own prompt grows with each change asked of it, so its Prompt says what it was asked to be
            kept_prompt = f"{was.get('prompt') or ''}\n\nChanged{f' ({target})' if target else ''}: {prompt}".strip()
            attr = ("data-pramanyx-container" if f'data-pramanyx-container="{target}"' in (was.get("html") or "")
                    else "data-pramanyx-block")
            aim = (f"Change the part {attr}=\"{target}\" (and what is inside it): {prompt}" if target
                   else f"Change the app: {prompt}")
            kept_edits = edits.of(was["html"])
            by_hand = edits.said(kept_edits)
            prompt = (f"{aim}\n\nThe app \"{was.get('title')}\" was asked to be:\n{was.get('prompt') or ''}\n\n"
                      + (f"A person also set these by hand; they are laid over the page you write wherever it keeps the "
                         f"same query names, part ids and setting names, so keep those unless asked otherwise:\n{by_hand}\n\n"
                         if by_hand else "")
                      + f"Its page as it stands (keep its title, ids and everything not asked about):\n{edits.without(was['html'])}")
    specs, state = tools(connection_id, owner, prompt=kept_prompt, approved_by=approved_by, app_id=app_id, schema=schema,
                         hear=hear, stop=stop, built_by={"door": door, "model": model}, kept_edits=kept_edits)
    (hear or (lambda f: None))({"type": "started"})
    def on_step(_step: Any) -> None:
        # the loop's own cancellation seam: raised here it unwinds (a tool's own raise would be handed to the model)
        if stop is not None and stop.is_set():
            raise _Left()

    try:
        result = run_tool_loop(provider, SYSTEM, prompt, specs, max_steps=MAX_STEPS, conn_id=connection_id, site=SITE,
                               on_step=on_step)
    except _Left:
        return {"built": False, "sentences": ["Stopped. What was kept so far stays as a draft."], **_said(state)}
    return {"built": bool(state.get("last")), "answer": result.answer or "", "stop_reason": result.stop_reason,
            **_said(state)}


def _said(state: dict) -> dict:
    last = state.get("last") or {}
    test = last.get("test") or {}
    return {"app_id": state.get("app_id") or "", "version": last.get("version"), "title": last.get("title") or "",
            "test": test.get("status") or "", "findings": test.get("findings") or []}


# ── CP-2 (the user's decision, 2026-12-02): an app is COMPOSED from the platform's own components ─────────────────────

COMPOSE_SYSTEM = """You compose ONE app for a person as a DASHBOARD of the platform's own components — figures, governed \
metric breakdowns, breakdowns that filter the page when clicked, charts, tables of objects and global filters — laid out \
on sections. It is drawn in the platform's own style with its Vega-Lite charts, and the person can edit every part of it \
afterwards: move, resize, re-set, add, take off, and filter the page from any breakdown.

How to work: call app_catalog once — it gives the dashboard grammar (every component and its props) and what this \
connection offers (entities, their properties and tables, links, segments, governed metrics). Call app_try for the \
queries behind the pieces you plan, as the platform will run them (a MetricBreakdown is a metric with by; an \
ObjectBreakdown is a query with by; a figure is a query with no by), and fix each until it answers. Then call app_keep \
with the whole spec. If it is refused, fix EVERY point and call app_keep again. When it is kept, stop and say in one \
sentence what the app shows.

Compose for the person's purpose: a title naming it, figures across the top, breakdowns and charts beneath, the objects \
at the bottom, and filters a reader uses to narrow it. Prefer a governed metric (MetricBreakdown) whenever one measures \
what is asked. Use only entities, paths, metrics, tables and columns the catalog names. Use sections laid out in \
columns to put things side by side. Titles and labels name things; they never state a figure. When the person asks for \
something no component can show, compose the rest and say in your closing sentence what is missing."""


def compose_tools(connection_id: str, owner: str, *, approved_by: str, built_by: dict, app_id: Optional[str] = None,
                  schema: Optional[str] = None, hear: Optional[Hear] = None,
                  stop: Optional[threading.Event] = None) -> tuple[list, dict]:
    """The composer's tools — the catalog with the dashboard grammar, a call tried, the spec kept — and their state."""
    from pramanyx.agent.tool_loop import ToolSpec
    from pramanyx.apps.calls import dispatch
    from pramanyx.dashboards import validate as _validate
    from pramanyx.dashboards import versions
    from pramanyx.dashboards.home import Home
    state: dict[str, Any] = {"app_id": app_id, "keeps": 0, "last": None}
    say = hear or (lambda frame: None)

    def catalog(_args: dict) -> dict:
        say({"type": "reading", "what": "the catalog and the dashboard grammar"})
        return {"grammar": _validate.grammar(pieces=True) or "", "catalog": catalog_words(connection_id, schema),
                "today": date.today().isoformat()}

    def try_call(args: dict) -> dict:
        op, call_args = str(args.get("op") or ""), args.get("args") or {}
        if isinstance(call_args, str):
            try:
                call_args = json.loads(call_args)
            except ValueError:
                return {"ok": False, "error": "args must be a JSON object"}
        out = _tried(dispatch(connection_id, op, call_args, schema_name=schema))
        say({"type": "tried", "op": op, "ok": out["ok"], "rows": out.get("row_count"), "error": out.get("error")})
        return out

    def keep(args: dict) -> dict:
        spec = args.get("spec")
        if isinstance(spec, str):
            try:
                spec = json.loads(spec)
            except ValueError:
                return {"kept": False, "refused": ["spec must be a JSON object"]}
        if not isinstance(spec, dict):
            return {"kept": False, "refused": ["spec must be the whole dashboard, a JSON object"]}
        if state["keeps"] >= MAX_WRITES:
            return {"kept": False, "said": f"{MAX_WRITES} drafts were refused already. Stop and say what is left to fix."}
        state["keeps"] += 1
        title = versions.title_of(spec) or "App"
        state["app_id"] = state["app_id"] or app_id_for(title)
        say({"type": "keeping", "round": state["keeps"]})
        kept = versions.keep(Home(connection_id, owner, state["app_id"]), spec, approved_by=approved_by,
                             source=f"composed by {built_by.get('door') or 'a model'}", written_by_model=True)
        state["last"] = {"status": kept.status, "version": kept.version, "app_id": state["app_id"], "title": title,
                         "sentences": list(kept.sentences)}
        say({"type": "kept" if kept.status in (versions.KEPT, versions.UNCHANGED) else "refused",
             "round": state["keeps"], "points": len(kept.sentences), "app_id": state["app_id"], "version": kept.version})
        if kept.status in (versions.KEPT, versions.UNCHANGED):
            return {"kept": True, "app_id": state["app_id"], "version": kept.version,
                    "said": "Kept. Stop, and say in one sentence what the app shows."}
        return {"kept": False, "refused": list(kept.sentences),
                "said": "Not kept. Fix every point and call app_keep again with the whole spec."}

    specs = [
        ToolSpec(name="app_catalog", run=catalog,
                 description="The dashboard grammar (every component and its props) and what this connection offers. "
                             "Call it once, first.",
                 parameters={"type": "object", "properties": {}}),
        ToolSpec(name="app_try", run=try_call,
                 description="Run one query behind a piece you plan (op: metric, query, rows or values), as the person, and "
                             "see its columns and first rows — or the platform's reason.",
                 parameters={"type": "object", "properties": {
                     "op": {"type": "string", "enum": ["metric", "query", "rows", "values", "funnel", "cohort"]},
                     "args": {"type": "object"}}, "required": ["op", "args"]}),
        ToolSpec(name="app_keep", run=keep, concludes=True,
                 description="Keep the whole dashboard spec as the person's app. Every piece is checked against the "
                             "ontology and the rules; a refusal lists every point to fix.",
                 parameters={"type": "object", "properties": {
                     "spec": {"type": "object", "description": "The whole dashboard: {root, state?, elements}."}},
                     "required": ["spec"]}),
    ]
    return specs, state


def compose(connection_id: str, owner: str, prompt: str, *, approved_by: str, app_id: Optional[str] = None,
            schema: Optional[str] = None, provider: Any = None, hear: Optional[Hear] = None,
            stop: Optional[threading.Event] = None, door: str = "the Apps area") -> dict:
    """Have a model compose an app — a dashboard of the platform's own components — for ``prompt``, kept as a draft version
    the person can edit in the builder. With ``app_id`` the dashboard that stands is handed over and replaced whole."""
    from pramanyx.agent.tool_loop import run_tool_loop
    prompt = (prompt or "").strip()[:MAX_PROMPT]
    if not prompt:
        return {"built": False, "sentences": ["Say what the app should show and do."]}
    if provider is None:
        from pramanyx.llm.provider import get_provider
        provider = get_provider("coder")
    specs, state = compose_tools(connection_id, owner, approved_by=approved_by, app_id=app_id, schema=schema, hear=hear,
                                 stop=stop, built_by={"door": door, "model": str(getattr(provider, "model", "") or "")})
    if app_id:
        from pramanyx.dashboards import versions
        from pramanyx.dashboards.home import Home
        live = versions.latest(Home(connection_id, owner, app_id))
        if live and live.get("spec"):
            prompt = f"{prompt}\n\nThis changes the app that stands. Its spec as it stands:\n{json.dumps(live['spec'])}"
    (hear or (lambda f: None))({"type": "started"})

    def on_step(_step: Any) -> None:
        if stop is not None and stop.is_set():
            raise _Left()

    try:
        result = run_tool_loop(provider, COMPOSE_SYSTEM, prompt, specs, max_steps=MAX_STEPS, conn_id=connection_id,
                               site="apps.compose", on_step=on_step)
    except _Left:
        return {"built": False, "sentences": ["Stopped. Nothing more was kept."], **_composed(state)}
    return {"built": bool(state.get("last") and state["last"]["status"] in ("kept", "unchanged")),
            "answer": result.answer or "", "stop_reason": result.stop_reason, **_composed(state)}


def _composed(state: dict) -> dict:
    last = state.get("last") or {}
    return {"app_id": state.get("app_id") or "", "version": last.get("version"), "title": last.get("title") or "",
            "test": "", "findings": [] if last.get("status") in ("kept", "unchanged") else list(last.get("sentences") or [])}
