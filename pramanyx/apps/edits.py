"""What a person changed in an app's Edit without the model, kept beside the page (Arc CA, 2026-12-02 — the user: "each
and every component is editable just like a visualisation is"; "reuse the existing components").

A custom app is a page a model wrote. A person changes a part of it by hand in Edit, with the platform's own editors: a
query's arguments in the dashboards' piece setup, a chart in the one chart editor, a setting the page exposes, a part
added to a board. None of that rewrites the page's code. It is kept as one JSON block in the page's <head>:

    <script type="application/json" id="pramanyx-edits">{"queries": {...}, "charts": {...}, "settings": {...},
                                                          "added": [...]}</script>

and the SDK (`sdk.js`) lays it over the page wherever the page runs — the app, its test, Edit's preview. The page as the
model wrote it is unchanged beneath, so asking the model for a change later hands it both, and a version is still one
document: its test opens exactly what a reader opens.

    queries   what was changed of a named query's arguments, laid over the page's own (`Pramanyx.query(name, …)`)
    charts    a part drawn by the platform: {query, shown, viz} — the one chart editor's setup over that query's rows
    settings  a value a page reads through `Pramanyx.setting(name, fallback, …)`
    added     a part placed on a board: {id, into, label, query: {name, op, args}, shown, viz}
"""
from __future__ import annotations

import json
import re
from typing import Any

ID = "pramanyx-edits"
#: The most a page's edits may hold — a person's changes by hand, never a second page.
MAX_BYTES = 200_000
MAX_ADDED = 12
_OPS = ("query", "metric", "rows", "funnel", "cohort")
_NAME = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")
_BLOCK = re.compile(r"<script\b[^>]*\bid\s*=\s*[\"']" + ID + r"[\"'][^>]*>(.*?)</script\s*>", re.I | re.S)
_HEAD = re.compile(r"<head\b[^>]*>", re.I)
_AS = ("table", "figure", "bar", "line", "area", "scatter")


def empty() -> dict:
    return {"queries": {}, "charts": {}, "settings": {}, "added": []}


def valid_binding(b: Any) -> bool:
    """Only references travel with the app. No cell data, SQL, destinations or credentials."""
    if not isinstance(b, dict) or set(b) != {"sheet", "fields", "settings", "action"}:
        return False
    sheet, fields, settings, action = (b[k] for k in ("sheet", "fields", "settings", "action"))
    if not isinstance(sheet, str) or not isinstance(action, str) or not (sheet or action):
        return False
    if sheet and not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", sheet):
        return False
    if action and not _NAME.fullmatch(action):
        return False
    if not isinstance(fields, list) or len(fields) > 32 or bool(fields) != bool(sheet):
        return False
    if any(not isinstance(c, str) or not re.fullmatch(r"c[0-9]{1,9}", c) for c in fields):
        return False
    return (len(set(fields)) == len(fields) and isinstance(settings, dict) and len(settings) <= 32
            and all(isinstance(k, str) and _NAME.fullmatch(k) and k not in {"constructor", "prototype", "__proto__"}
                    and v in fields for k, v in settings.items()))


def of(html: str) -> dict:
    """The edits a page holds — none when it holds none, or holds what cannot be read."""
    m = _BLOCK.search(html or "")
    if not m:
        return empty()
    try:
        got = json.loads(m.group(1))
    except ValueError:
        return empty()
    out = empty()
    if isinstance(got, dict):
        for k in ("queries", "charts", "settings"):
            if isinstance(got.get(k), dict):
                out[k] = got[k]
        if isinstance(got.get("added"), list):
            out["added"] = got["added"]
        if valid_binding(got.get("binding")):
            out["binding"] = got["binding"]
    return out


def without(html: str) -> str:
    """The page as the model wrote it: its edits taken out (what a reading of its own code reads)."""
    return _BLOCK.sub("", html or "")


def is_empty(edits: dict) -> bool:
    return not any(edits.get(k) for k in ("queries", "charts", "settings", "added", "binding"))


def check(edits: Any) -> list[str]:
    """Each thing about the edits that cannot be kept, as a sentence — none when they can."""
    if not isinstance(edits, dict):
        return ["The edits are not an object of queries, charts, settings and added parts."]
    said: list[str] = []
    unknown = sorted(set(edits) - {"queries", "charts", "settings", "added", "binding"})
    if "binding" in edits and not valid_binding(edits["binding"]):
        said.append("Choose valid live fields or a declared action before saving.")
    if unknown:
        said.append(f"The edits hold what Edit does not keep: {', '.join(unknown)}.")
    if len(json.dumps(edits, default=str)) > MAX_BYTES:
        said.append(f"The edits are larger than {MAX_BYTES:,} bytes.")
    for name, args in (edits.get("queries") or {}).items():
        if not _NAME.match(str(name)) or not isinstance(args, dict):
            said.append(f"The query {name!r} is kept with arguments that are not an object.")
    for part, setup in (edits.get("charts") or {}).items():
        said += _setup_said(f"The part {part!r}", setup)
    for name, value in (edits.get("settings") or {}).items():
        if not _NAME.match(str(name)) or not isinstance(value, (int, float, str, bool)) or isinstance(value, str) and len(value) > 200:
            said.append(f"The setting {name!r} is not a number, a word or yes/no.")
    added = edits.get("added") or []
    if not isinstance(added, list):
        said.append("The added parts are not a list.")
        added = []
    if len(added) > MAX_ADDED:
        said.append(f"At most {MAX_ADDED} parts are added by hand; ask for a larger change instead.")
    ids: set[str] = set()
    for a in added:
        if not isinstance(a, dict) or not _NAME.match(str(a.get("id") or "")):
            said.append("An added part has no id of its own.")
            continue
        if a["id"] in ids:
            said.append(f"Two added parts are both called {a['id']!r}.")
        ids.add(a["id"])
        q = a.get("query")
        if not isinstance(q, dict) or not _NAME.match(str(q.get("name") or "")) or q.get("op") not in _OPS \
                or not isinstance(q.get("args"), dict):
            said.append(f"The added part {a['id']!r} reads no query it can ask (a name, query/metric/rows, arguments).")
        said += _setup_said(f"The added part {a['id']!r}", {"query": (q or {}).get("name"), "shown": a.get("shown"),
                                                            "viz": a.get("viz") or {}})
    return said


def _setup_said(who: str, setup: Any) -> list[str]:
    if not isinstance(setup, dict) or not _NAME.match(str(setup.get("query") or "")):
        return [f"{who} is drawn from no query."]
    shown = setup.get("shown")
    if not isinstance(shown, dict) or shown.get("as") not in _AS or not isinstance(shown.get("series"), list):
        return [f"{who} has no setup the chart editor made (what it is drawn as, and its measures)."]
    if not isinstance(setup.get("viz", {}), dict):
        return [f"{who}'s chart settings are not an object."]
    return []


def with_edits(html: str, edits: dict) -> str:
    """The page with these edits as its own (replacing any it held); none at all, the block taken out."""
    page = without(html)
    if is_empty(edits):
        return page
    data = {k: edits.get(k) or ({} if k != "added" else []) for k in ("queries", "charts", "settings", "added")}
    if valid_binding(edits.get("binding")):
        data["binding"] = edits["binding"]
    text = json.dumps(data,
                      separators=(",", ":"), ensure_ascii=False, default=str)
    # inside <script> nothing may close it: "</" is written "<\/", which JSON reads the same
    safe = text.replace("</", "<" + "\\" + "/")
    block = f'<script type="application/json" id="{ID}">{safe}</script>'
    m = _HEAD.search(page)
    if m:
        return page[:m.end()] + block + page[m.end():]
    return block + page


def _named(html: str, name: str) -> bool:
    return f"'{name}'" in html or f'"{name}"' in html or f"`{name}`" in html


def _part_in(html: str, part: str) -> bool:
    return any(f'{attr}="{part}"' in html or f"{attr}='{part}'" in html
               for attr in ("data-pramanyx-block", "data-pramanyx-container"))


def still_reads(edits: dict, html: str) -> dict:
    """The edits a page written anew still has a place for: a query it still asks by that name, a part it still marks,
    a setting it still reads, a board it still has. A change asked of the model keeps what a person set by hand wherever
    the new page keeps the thing it was set on; what the page no longer has goes with it."""
    page = without(html)
    added = [a for a in edits.get("added") or [] if isinstance(a, dict) and (not a.get("into") or _part_in(page, str(a["into"])))]
    added_queries = {str((a.get("query") or {}).get("name") or "") for a in added}
    queries = {n: v for n, v in (edits.get("queries") or {}).items() if _named(page, n)}
    charts = {p: s for p, s in (edits.get("charts") or {}).items()
              if isinstance(s, dict) and _part_in(page, p) and (_named(page, str(s.get("query") or "")) or s.get("query") in added_queries)}
    settings = {n: v for n, v in (edits.get("settings") or {}).items() if _named(page, n)}
    out = {"queries": queries, "charts": charts, "settings": settings, "added": added}
    if valid_binding(edits.get("binding")):
        b = edits["binding"]
        out["binding"] = {**b, "settings": {k: v for k, v in b["settings"].items() if _named(page, k)}}
    return out


def said(edits: dict) -> str:
    """What a person set by hand, in a line each, for the model asked to change the page beneath it."""
    lines = [f"- the query {n} is asked with {json.dumps(v, default=str)} laid over the page's own arguments"
             for n, v in (edits.get("queries") or {}).items()]
    lines += [f"- the part {p} is drawn by the platform's chart from the query {s.get('query')}" for p, s in (edits.get("charts") or {}).items()]
    lines += [f"- the setting {n} is {json.dumps(v)}" for n, v in (edits.get("settings") or {}).items()]
    lines += [f"- a part {a.get('id')} ({a.get('label')}) was added to {a.get('into') or 'the page'}" for a in edits.get("added") or []]
    return "\n".join(lines)
