"""A dashboard's filters, followed by its ontology pieces (Arc CA, CP-4; the user, 2026-12-02: "there is no possibility to make
certain component filter after the dashboard created").

A dashboard's filters — its global filters and the marks a reader clicked — are said as a table and a column
(`dashboards/focus.py`), because a card is a statement and is cut where it reads that table. A piece bound to the ontology asks
by entity and path instead. This translates one into the other: from the piece's own entity, across links that point to
one row each (never fanning out, so no row is counted twice), to the entity built from the filter's table, ending on the
property that is its column. The result is a path filter the object door and the metric engine already apply.

A filter no such walk reaches is never dropped in silence: it is returned as unfollowed, with why, and the piece says it.
"""
from __future__ import annotations

from collections import deque
from typing import Any, Optional

#: The most links a filter is followed across — as `focus.MAX_HOPS`.
MAX_HOPS = 3
_TO_ONE = ("N:1", "1:1")
_CHOOSE_ROLE = "choose a relationship"


def _catalog(connection_id: str, schema: Optional[str]) -> list[dict]:
    from pramanyx.apps.calls import dispatch
    out = dispatch(connection_id, "catalog", {}, schema_name=schema)
    return ((out.get("result") or {}).get("object_types") or []) if out.get("ok") else []


class Paths:
    """The connection's entities, their tables and to-one links, read once for every filter of one read."""

    def __init__(self, connection_id: str, schema: Optional[str] = None, *, types: Optional[list[dict]] = None,
                 tables: Optional[dict[str, str]] = None):
        from pramanyx.apps.lineage import tables_of
        self.types = types if types is not None else _catalog(connection_id, schema)
        self.tables = tables if tables is not None else tables_of(connection_id, schema)
        self.by_id = {t.get("id"): t for t in self.types}
        self.by_snake = {t.get("object_type"): t for t in self.types}
        self.metric_dimensions = None

    @classmethod
    def for_metric(cls, planner, metric):
        """Use the same authorized, role-specific intersection as metric discovery."""
        entities = planner.graph.entities.values()
        tables = {e.id: e.source_tables[0] for e in entities if e.source_tables}
        paths = cls("", types=[{"id": e.id, "object_type": e.api_name} for e in entities], tables=tables)
        paths.metric_dimensions = planner.dimensions(metric)
        return paths

    def entity_of(self, name: str) -> str:
        """The entity id for an id, a snake name, or a table an entity is built from; "" when none."""
        hit = self.by_id.get(name) or self.by_snake.get(name)
        if hit:
            return str(hit.get("id"))
        bare = str(name or "").split(".")[-1].lower()
        return next((e for e, t in self.tables.items() if t and t.split(".")[-1].lower() == bare), "")

    def _props(self, entity: str) -> set[str]:
        return {p for names in (self.by_id.get(entity, {}).get("properties") or {}).values() for p in names or []}

    def _routes(self, start: str, target: str, *, to_one: bool):
        # Track visited entities per path. A global visited set erased every competing role.
        queue = deque([(start, (), {start})])
        while queue:
            here, links, seen = queue.popleft()
            if here == target:
                yield links
                continue
            if len(links) >= MAX_HOPS:
                continue
            for lk in self.by_id.get(here, {}).get("links") or []:
                if not lk.get("usable", True) or (to_one and lk.get("cardinality") not in _TO_ONE):
                    continue
                nxt = self.entity_of(str(lk.get("to")))
                if nxt and nxt not in seen:
                    queue.append((nxt, (*links, str(lk["name"])), seen | {nxt}))

    def path_to(self, start: str, table: str, column: str, *, via: str = "") -> tuple[str, str]:
        """Return only an explicit or unique route to the requested column."""
        target = self.entity_of(table)
        if not target:
            return "", f"{table} is not a table any entity of this connection is built from"
        if self.metric_dimensions is not None:
            options = [d["path"] for d in self.metric_dimensions
                       if d["reach"] == f"{target}.{column}" and (not via or via == d["via"])]
            if len(options) > 1:
                return "", f"{_CHOOSE_ROLE} from {start} to {target} before filtering"
            if not options:
                return "", "this dimension is unavailable on one or more metric inputs"
            return options[0], ""
        if column not in self._props(target):
            return "", f"{target} has no property {column}"
        routes = self._routes(start, target, to_one=True)
        if via:
            routes = (r for r in routes if ".".join(r) == via)
        first = next(routes, None)
        if first is None:
            if via:
                return "", f"the selected relationship {via} is unavailable from {start}"
            return "", f"no link from {start} reaches {target} without counting a row twice"
        if next(routes, None) is not None:
            return "", f"{_CHOOSE_ROLE} from {start} to {target} before filtering"
        return ".".join((*first, column)), ""

    def member_path(self, start: str, table: str, column: str) -> str:
        """A membership filter may traverse a to-many link, but still needs one unambiguous route."""
        target = self.entity_of(table)
        if not target or column not in self._props(target):
            return ""
        routes = self._routes(start, target, to_one=False)
        first = next(routes, None)
        return ".".join((*first, column)) if first is not None and next(routes, None) is None else ""

    def column_of(self, start: str, path: str) -> Optional[dict]:
        """The table and column a path from ``start`` ends on — what a click on its value filters the dashboard by."""
        if self.metric_dimensions is not None:
            choices = [d for d in self.metric_dimensions if d["path"] == path or d["reach"] == path]
            if len(choices) != 1:
                return None
            choice = choices[0]
            target, column = choice["reach"].split(".", 1)
            table = self.tables.get(target)
            if not table:
                return None
            result = {"table": table, "column": column}
            if choice["via"] and not self.path_to(start, table, column)[0]:
                result["via"] = choice["via"]
            return result
        here = start
        parts = [p for p in (path or "").split(".") if p]
        for part in parts[:-1]:
            link = next((lk for lk in self.by_id.get(here, {}).get("links") or [] if lk.get("name") == part), None)
            here = self.entity_of(str((link or {}).get("to") or ""))
            if not here:
                return None
        table = self.tables.get(here, "")
        if not table or not parts:
            return None
        result = {"table": table, "column": parts[-1]}
        if len(parts) > 1 and not self.path_to(start, table, parts[-1])[0]:
            result["via"] = ".".join(parts[:-1])
        return result


def filters_for(paths: Paths, start: str, focus: list[dict]) -> tuple[list[dict], list[dict]]:
    """Each dashboard filter as a path filter from ``start``: ``(filters, unfollowed)``, the second with each one's why."""
    filters: list[dict] = []
    unfollowed: list[dict] = []
    for f in focus or []:
        table, column = str(f.get("table") or ""), str(f.get("column") or "")
        if not table or not column:
            continue
        path, why = paths.path_to(start, table, column, via=str(f.get("via") or ""))
        if not path:
            item = {"table": table, "column": column, "why": why}
            if f.get("via") or why.startswith(_CHOOSE_ROLE):
                item["requires_role"] = True
            unfollowed.append(item)
            continue
        # the web says eq · in · not_in · between · dates · contains (`web/lib/dashboards/focus.ts`)
        op = str(f.get("op") or ("in" if f.get("values") else "eq"))
        if op in ("between", "dates"):
            low, high = f.get("low"), f.get("high")
            if low not in (None, "") and high not in (None, ""):
                filters.append({"path": path, "op": "between", "values": [low, high]})
            elif low not in (None, ""):
                filters.append({"path": path, "op": ">=", "value": low})
            elif high not in (None, ""):
                filters.append({"path": path, "op": "<=", "value": high})
        elif op == "contains":
            filters.append({"path": path, "op": "contains", "value": f.get("value")})
        elif f.get("values"):
            filters.append({"path": path, "op": "not_in" if op == "not_in" else "in", "values": list(f["values"])})
        elif f.get("value") is not None:
            filters.append({"path": path, "op": "!=" if op == "not_in" else "=", "value": f.get("value")})
    return filters, unfollowed


def said(unfollowed: list[dict]) -> list[str]:
    return [f"Not filtered by {u['table']}.{u['column']}: {u['why']}." for u in unfollowed]


def entity_of_metric(paths: Paths, metric: Any) -> str:
    """The entity a governed metric is read over: its source, or the table its statement reads, as an entity."""
    for name in (getattr(metric, "source", None), *(getattr(metric, "tables", None) or [])):
        hit = paths.entity_of(str(name or ""))
        if hit:
            return hit
    return ""
