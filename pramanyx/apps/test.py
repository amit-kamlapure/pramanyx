"""A custom app's test: its page opened in a headless browser before it reaches anyone (Arc CA, CA-3).

The user, 2026-12-02: *"Im okay to let model write the whole page provided we test it first"*. Reading a page says what it
must not do (`apps/page.py`); this says whether it works. The page is opened as the web app opens it:

- the same frame (`sandbox="allow-scripts"`, the same content policy);
- the same SDK (`apps/sdk.py`);
- every call it makes answered by the same dispatcher (`apps/calls.py`), as the person who asked for the test, so their row
  policies hold here too.

It then waits for the page to settle and looks at what a person would meet:

- **errors**: anything the page threw, logged as an error, or a load the frame's policy blocked;
- **queries**: every query the page made, and each that failed, with the platform's words;
- **blocks**: every part the page marks (`data-pramanyx-block`), and each that drew nothing;
- **controls**: every button, choice, slider, box and tab inside a marked part, each used once in turn (a choice moved to its
  next option, a slider to its ends, a box ticked), after which the page must still raise no error and fail no query.

A page passes when nothing was found. The verdict names the page by its hash, so a verdict never outlives the page it
tested (`dashboards/versions.keep_app`). With no browser to open it in, the verdict is ``not_tested`` and says so: a page
is never passed on a test that did not run.
"""
from __future__ import annotations

import contextvars
import glob
import json
import os
import time
from datetime import datetime, timezone
from typing import Any, Callable, Optional

#: How long the page may take to settle after it loads, and after each control is used.
SETTLE_S = 2.0
LOAD_TIMEOUT_S = 30.0
#: The most controls one test uses: a page with more is tested on its first ones, and says how many were left.
MAX_CONTROLS = 40

PASSED, FAILED, NOT_TESTED = "passed", "failed", "not_tested"

_HARNESS = """<!doctype html><html><head><meta charset="utf-8"></head><body style="margin:0">
<iframe id="app" sandbox="allow-scripts" style="border:0;width:1440px;height:2400px"></iframe>
<script>
  window.__events = [];
  const frame = document.getElementById('app');
  window.addEventListener('message', async (event) => {
    const m = event.data;
    if (!m || typeof m.type !== 'string' || !m.type.startsWith('pramanyx:')) return;
    if (m.type === 'pramanyx:call') {
      let answer;
      try { answer = JSON.parse(await window.pramanyxCall(m.op, JSON.stringify(m.args || {}))); }
      catch (e) { answer = { ok: false, error: String(e && e.message || e) }; }
      frame.contentWindow.postMessage({ type: 'pramanyx:result', id: m.id, ok: answer.ok,
                                        result: answer.result, error: answer.error }, '*');
      return;
    }
    window.__events.push(m);
  });
</script></body></html>"""


def browser_path() -> Optional[str]:
    """The headless browser to open pages in: `PRAMANYX_APP_TEST_BROWSER`, else the newest Chromium the machine already
    has for Playwright. None when there is none — the test then says it did not run."""
    named = os.environ.get("PRAMANYX_APP_TEST_BROWSER", "").strip()
    if named:
        return named if os.path.exists(named) else None
    cache = os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or os.path.expanduser("~/Library/Caches/ms-playwright")
    if not os.path.isdir(cache):
        cache = os.path.expanduser("~/.cache/ms-playwright")
    found = sorted(glob.glob(os.path.join(cache, "chromium_headless_shell-*", "*", "chrome-headless-shell")) +
                   glob.glob(os.path.join(cache, "chromium_headless_shell-*", "*", "headless_shell")),
                   key=lambda p: int("".join(c for c in p.split("chromium_headless_shell-")[1].split(os.sep)[0]
                                             if c.isdigit()) or 0))
    return found[-1] if found else None


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _settled(page: Any, *, after: int, timeout_s: float = SETTLE_S * 4) -> None:
    """Wait until no query the page started is still running, then a moment more for drawing."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        events = page.evaluate("window.__events.slice(%d)" % after) if after >= 0 else []
        state: dict[str, str] = {}
        for e in events:
            if e.get("type") == "pramanyx:query":
                state[e.get("name")] = e.get("status")
        if not any(s == "running" for s in state.values()):
            break
        page.wait_for_timeout(150)
    page.wait_for_timeout(int(SETTLE_S * 1000 / 2))


_CONTROLS_JS = """() => {
  const scope = document.querySelectorAll('[data-pramanyx-block] , [data-pramanyx-control]');
  const seen = new Set(); const out = [];
  const pick = 'button, select, input[type=range], input[type=checkbox], input[type=radio], [role=tab], ' +
               '[data-pramanyx-control]';
  scope.forEach(root => {
    const els = root.matches(pick) ? [root] : [];
    root.querySelectorAll(pick).forEach(e => els.push(e));
    els.forEach(el => {
      if (seen.has(el) || el.disabled) return;
      const r = el.getBoundingClientRect(); if (r.width === 0 && r.height === 0) return;
      seen.add(el);
      const i = out.length; el.setAttribute('data-pramanyx-test-control', String(i));
      const block = el.closest('[data-pramanyx-block]');
      out.push({ index: i, tag: el.tagName.toLowerCase(), type: (el.type || el.getAttribute('role') || ''),
                 label: (el.getAttribute('aria-label') || el.getAttribute('data-pramanyx-control') ||
                         (el.tagName === 'SELECT' || el.tagName === 'INPUT' ? (el.name || el.id || '') : el.innerText) ||
                         el.name || el.id || '').trim().split('\\n')[0].slice(0, 60),
                 block: block ? block.getAttribute('data-pramanyx-block') : '' });
    });
  });
  return out;
}"""

#: Text a reader cannot tell from what it sits on: its colour against the first opaque background behind it.
_UNREADABLE_JS = """() => {
  const rgb = c => { const m = (c || '').match(/rgba?\\(([^)]+)\\)/); if (!m) return null;
    const p = m[1].split(',').map(x => parseFloat(x)); return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 }; };
  const lum = c => { const f = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b); };
  const behind = el => { for (let e = el; e; e = e.parentElement) { const c = rgb(getComputedStyle(e).backgroundColor);
    if (c && c.a > 0.5) return c; } return rgb(getComputedStyle(document.body).backgroundColor) || { r: 0, g: 0, b: 0, a: 1 }; };
  const out = [];
  document.querySelectorAll('[data-pramanyx-block] *').forEach(el => {
    const own = Array.from(el.childNodes).some(n => n.nodeType === 3 && n.textContent.trim());
    const r = el.getBoundingClientRect();
    if (!own || r.width === 0 || r.height === 0 || getComputedStyle(el).visibility === 'hidden') return;
    const fg = rgb(getComputedStyle(el).color); if (!fg || fg.a < 0.1) return;
    const bg = behind(el); const a = lum(fg), b = lum(bg);
    const ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    if (ratio < 1.6 && out.length < 8) {
      const block = el.closest('[data-pramanyx-block]');
      out.push({ text: el.textContent.trim().slice(0, 40), block: block ? block.getAttribute('data-pramanyx-block') : '',
                 ratio: Math.round(ratio * 100) / 100 });
    }
  });
  return out;
}"""

_USE_JS = """(i) => {
  const el = document.querySelector('[data-pramanyx-test-control="' + i + '"]');
  if (!el) return 'gone';
  const fire = (t) => el.dispatchEvent(new Event(t, { bubbles: true }));
  if (el.tagName === 'SELECT') {
    if (el.options.length < 2) return 'one option';
    el.selectedIndex = (el.selectedIndex + 1) % el.options.length; fire('input'); fire('change'); return 'chose';
  }
  if (el.type === 'range') {
    const was = el.value; el.value = el.max || '100'; fire('input'); fire('change');
    el.value = el.min || '0'; fire('input'); fire('change'); el.value = was; fire('input'); fire('change'); return 'slid';
  }
  if (el.type === 'checkbox' || el.type === 'radio') { el.click(); return 'ticked'; }
  el.click(); return 'clicked';
}"""


def run(connection_id: str, html: str, *, schema_name: Optional[str] = None,
        call: Optional[Callable[[str, dict], dict]] = None, browser: Optional[str] = None) -> dict:
    """Open ``html`` as its frame would and test it. ``call`` answers the page's calls (default: the platform's own
    dispatcher, in the caller's context — the person who asked). Returns the verdict."""
    from pramanyx.apps import page as _page
    from pramanyx.apps.calls import dispatch
    from pramanyx.apps.sdk import framed
    started = time.monotonic()
    fingerprint = _page.page_hash(html)
    verdict: dict[str, Any] = {"hash": fingerprint, "ran_at": _now(), "findings": [], "queries": [], "controls": 0}
    # The native Live data panel sits outside the iframe. A successful page
    # query says nothing about whether the saved sheet link still works.
    from pramanyx.apps.release import sheet_check
    check = sheet_check(html)
    if check["finding"]:
        return {**verdict, "status": NOT_TESTED if check["status"] == "unchecked" else FAILED,
                "findings": [check["finding"]]}
    exe = browser or browser_path()
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return {**verdict, "status": NOT_TESTED, "findings": ["There is no headless browser here (Playwright is not "
                                                              "installed), so the page was not tested."]}
    if not exe:
        return {**verdict, "status": NOT_TESTED, "findings": ["There is no headless Chromium on this machine, so the page "
                                                              "was not tested."]}
    # The page's calls are answered in the asker's own context — their identity and row policies — whichever thread
    # the browser hands them back on.
    asker = contextvars.copy_context()
    answer = call or (lambda op, args: asker.run(dispatch, connection_id, op, args, schema_name=schema_name))
    errors: list[str] = []
    reported: set[str] = set()                       # errors already said against the control that raised them

    def on_console(msg: Any) -> None:
        if msg.type == "error":
            errors.append(f"console: {msg.text[:300]}")

    try:
        with sync_playwright() as pw:
            b = pw.chromium.launch(executable_path=exe)
            try:
                ctx = b.new_context(viewport={"width": 1440, "height": 1000})
                page = ctx.new_page()
                page.on("console", on_console)
                page.on("pageerror", lambda exc: errors.append(f"error: {str(exc)[:300]}"))
                page.expose_function("pramanyxCall", lambda op, args: json.dumps(answer(op, json.loads(args or "{}")),
                                                                                 default=str))
                page.set_content(_HARNESS)
                page.evaluate("(doc) => { document.getElementById('app').srcdoc = doc; }",
                              framed(html, _page.content_policy()))
                deadline = time.monotonic() + LOAD_TIMEOUT_S
                while time.monotonic() < deadline:
                    if page.evaluate("window.__events.some(e => e.type === 'pramanyx:ready')"):
                        break
                    page.wait_for_timeout(200)
                else:
                    verdict["findings"].append(f"The page did not finish loading within {int(LOAD_TIMEOUT_S)} s.")
                _settled(page, after=0)
                app_frame = next((f for f in page.frames if f != page.main_frame), None)
                loaded = page.evaluate("window.__events.length")
                structure = app_frame.evaluate("Pramanyx.structure()") if app_frame else []
                verdict["blocks"] = sum(1 for s in structure if s.get("kind") == "block")
                verdict["structure"] = structure
                # the page as its keeper sees it, before any control is used: their preview in the Apps list
                # (`dashboards/previews.py`; kept apart from the version by `versions.keep_app`)
                try:
                    import base64
                    shot = page.locator("#app").screenshot(type="jpeg", quality=55, timeout=5000)
                    if len(shot) <= 800_000:
                        verdict["preview"] = base64.b64encode(shot).decode("ascii")
                except Exception:  # noqa: BLE001 — a picture not taken leaves the card drawing its layout
                    pass
                for s in structure:
                    if s.get("kind") == "block" and not s.get("drawn"):
                        verdict["findings"].append(f"The block {s['id']} ({s.get('label') or 'no label'}) drew nothing.")
                for u in (app_frame.evaluate(_UNREADABLE_JS) if app_frame else []):
                    verdict["findings"].append(f"The text “{u['text']}” in {u['block'] or 'the page'} cannot be read: it is "
                                               f"almost the colour of what it sits on (contrast {u['ratio']}:1).")
                controls = app_frame.evaluate(_CONTROLS_JS) if app_frame else []
                left = max(0, len(controls) - MAX_CONTROLS)
                for c in controls[:MAX_CONTROLS]:
                    before_errors, before_events = len(errors), page.evaluate("window.__events.length")
                    try:
                        app_frame.evaluate(_USE_JS, c["index"])
                    except Exception as exc:  # noqa: BLE001 — a control that throws when used is the finding
                        errors.append(f"error: {str(exc)[:300]}")
                    _settled(page, after=before_events)
                    failed = [e for e in page.evaluate("window.__events.slice(%d)" % before_events)
                              if e.get("type") == "pramanyx:query" and e.get("status") == "failed"]
                    what = f"the {c['tag']} “{c['label'] or c['type'] or 'unnamed'}”" + \
                           (f" in {c['block']}" if c.get("block") else "")
                    raised = errors[before_errors:]
                    said_by_query = {str(e.get("error") or "") for e in failed}
                    raised = [r for r in raised if not any(q and q in r for q in said_by_query)]
                    if raised:
                        verdict["findings"].append(f"Using {what} raised: {raised[0][:240]}")
                    reported.update(errors[before_errors:])
                    for e in failed:
                        verdict["findings"].append(f"Using {what} made the query {e.get('name')} fail: "
                                                   f"{str(e.get('error') or '')[:240]}")
                verdict["controls"] = min(len(controls), MAX_CONTROLS)
                if left:
                    verdict["controls_left"] = left
                events = page.evaluate("window.__events")
            finally:
                b.close()
    except Exception as exc:  # noqa: BLE001 — a browser that could not run the page is said, never passed
        return {**verdict, "status": NOT_TESTED, "findings": [f"The headless browser could not open the page: "
                                                              f"{type(exc).__name__}: {str(exc)[:300]}"]}
    last: dict[str, dict] = {}
    for e in events[:loaded] if loaded else events:
        if e.get("type") == "pramanyx:query" and e.get("status") in ("done", "failed"):
            last[e.get("name")] = e
    for e in events:
        if e.get("type") == "pramanyx:error":
            errors.append(f"error: {str(e.get('message'))[:300]}")
    verdict["queries"] = [{k: q.get(k) for k in ("name", "op", "status", "rows", "ms", "error", "governed", "truncated")
                           if q.get(k) is not None} for q in last.values()]
    for q in last.values():
        if q.get("status") == "failed":
            verdict["findings"].insert(0, f"The query {q.get('name')} failed: {str(q.get('error') or '')[:300]}")
    # A grouped answer the platform cut off is a sample: whatever the page adds up from it (a total, a rate, a funnel)
    # reads as the data and is not (2026-12-02: Funnel Studio said "Last 30 days" over one day's first 1,000 event rows,
    # and passed). A list of rows may be cut off — it says it shows the first rows.
    for q in last.values():
        asked = q.get("args") if isinstance(q.get("args"), dict) else {}
        # a ranking by one of its own measures is a top N over all the data, not a sample; sorting by a key ranks nothing
        names = {str(m.get("name") or "") for m in asked.get("measures") or [] if isinstance(m, dict)} | {asked.get("metric")}
        ranks = bool(asked.get("order_by")) and asked.get("order_by") in names
        if q.get("status") == "done" and q.get("truncated") and q.get("op") != "rows" and not ranks:
            verdict["findings"].append(
                f"The query {q.get('name')} returned only its first {q.get('rows')} groups: the platform cut off the rest, "
                "so anything the page works out from it is a sample of the data, not the data. Ask the platform for the "
                "numbers themselves — measures (count, count_distinct, sum) by the few groups the page shows, over the "
                "whole period it says — or narrow what is grouped.")
    if not last:
        verdict["findings"].append("The page made no query: nothing on it comes from the platform.")
    core = lambda text: text.rsplit(": ", 1)[-1].strip()  # noqa: E731 — "error: Uncaught Error: boom" is "boom"
    told = {core(r) for r in reported}
    loaded_errors = [e for e in dict.fromkeys(errors) if core(e) not in told]
    for e in loaded_errors:
        if not any(e[:120] in f for f in verdict["findings"]):
            verdict["findings"].insert(0, f"The page raised an error: {e}")
    verdict["findings"] = list(dict.fromkeys(verdict["findings"]))[:40]
    verdict["took_ms"] = int((time.monotonic() - started) * 1000)
    verdict["status"] = PASSED if not verdict["findings"] else FAILED
    return verdict
