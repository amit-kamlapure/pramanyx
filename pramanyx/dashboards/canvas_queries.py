"""A canvas's named queries, run before a model's draft is offered (Arc CA, the model composes — the user, 2026-12-02:
"Model composes").

A card is run before it is offered (`propose.py`); so is a query a model names. Each of a draft's queries is asked once,
through the door a custom app's call and a query view go through (`apps/calls.dispatch`), as the person the draft is for
— so a query they may not read is refused here, to the model, and never offered. Each view is then held to the columns
its query returns: a view that draws a column the query does not return is refused with the columns it does return, so
the model can repair it in one round instead of guessing.

A condition that compares with a value is asked with the value's start, or without it while the value holds none.
"""
from __future__ import annotations

from typing import Any, Optional

#: The rows a draft's query is asked for: enough to know its columns, never a whole table.
PROBE_ROWS = 200
_CHARTS = ("bar", "line", "area", "scatter")


def _start_of(spec: dict, name: str) -> Any:
    v = ((spec.get("values") or {}).get(name) or {}) if isinstance(spec.get("values"), dict) else {}
    return v.get("value") if isinstance(v, dict) else None


def asked(spec: dict, q: dict) -> dict:
    """A query's arguments as a draft is checked with: each condition that reads a value given its start, or left out."""
    args = dict(q.get("args") or {})
    filters = []
    for f in args.get("filters") or []:
        if not isinstance(f, dict):
            continue
        if "value_from" not in f:
            filters.append(f)
            continue
        start = _start_of(spec, str(f.get("value_from")))
        if start in (None, "", []):
            continue
        rest = {k: v for k, v in f.items() if k != "value_from"}
        filters.append({**rest, "op": "in", "values": start} if isinstance(start, list) else {**rest, "value": start})
    args["filters"] = filters
    if q.get("op") == "query":
        args["limit"] = min(int(args.get("limit") or PROBE_ROWS), PROBE_ROWS)
    return args


def check(connection_id: str, spec: Any, *, schema: Optional[str] = None) -> list[str]:
    """A sentence for each query a draft names that is refused, and each view that draws what its query does not return —
    none when every one reads."""
    if not isinstance(spec, dict) or not isinstance(spec.get("queries"), dict) or not spec["queries"]:
        return []
    from pramanyx.apps.calls import dispatch
    said: list[str] = []
    columns: dict[str, list[str]] = {}
    for name, q in spec["queries"].items():
        if not isinstance(q, dict) or q.get("op") not in ("metric", "query", "funnel", "cohort"):
            continue                                  # the rules say what a query must be
        out = dispatch(connection_id, str(q["op"]), asked(spec, q), schema_name=schema)
        if not out.get("ok"):
            said.append(f'The query "{name}" was refused: {out.get("error")}')
            continue
        columns[name] = [str(c) for c in (out.get("result") or {}).get("columns") or []]
    for key, el in (spec.get("elements") or {}).items():
        if not isinstance(el, dict) or el.get("type") != "QueryView":
            continue
        p = el.get("props") or {}
        have = columns.get(str(p.get("query") or ""))
        shown = p.get("shown") if isinstance(p.get("shown"), dict) else {}
        if have is None or shown.get("as") == "table":
            continue
        named = []
        if shown.get("as") in _CHARTS:
            named += [("along its bottom", shown.get("x"))]
            if shown.get("split"):
                named += [("as its colour", shown.get("split"))]
        named += [("as a measure", s.get("column")) for s in shown.get("series") or [] if isinstance(s, dict)]
        for where, column in named:
            if column and column not in have:
                said.append(f'The view "{key}" draws "{column}" {where}, which the query "{p.get("query")}" does not return. '
                            f'It returns: {", ".join(have) or "no columns"}.')
        if shown.get("as") in _CHARTS and not shown.get("x"):
            said.append(f'The view "{key}" is a {shown.get("as")} with nothing along its bottom: name "x", one of: {", ".join(have)}.')
        if not any(isinstance(s, dict) and s.get("column") for s in shown.get("series") or []):
            said.append(f'The view "{key}" draws no measure: name one in "series", one of: {", ".join(have)}.')
    return said
