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

    def entity_of(self, name: str) -> str:
        """The entity id for an id, a snake name, or a table an entity is built from; "" when none."""
        hit = self.by_id.get(name) or self.by_snake.get(name)
        if hit:
            return str(hit.get("id"))
        bare = str(name or "").split(".")[-1].lower()
        return next((e for e, t in self.tables.items() if t and t.split(".")[-1].lower() == bare), "")

    def _props(self, entity: str) -> set[str]:
        return {p for names in (self.by_id.get(entity, {}).get("properties") or {}).values() for p in names or []}

    def path_to(self, start: str, table: str, column: str) -> tuple[str, str]:
        """``(path, why_not)``: the path from ``start`` to ``table``'s ``column`` across to-one links, or why there is none."""
        target = self.entity_of(table)
        if not target:
            return "", f"{table} is not a table any entity of this connection is built from"
        if column not in self._props(target):
            return "", f"{target} has no property {column}"
        seen, queue = {start}, deque([(start, [])])
        while queue:
            here, links = queue.popleft()
            if here == target:
                return ".".join([*links, column]), ""
            if len(links) >= MAX_HOPS:
                continue
            for lk in self.by_id.get(here, {}).get("links") or []:
                if not lk.get("usable", True) or str(lk.get("cardinality")) not in _TO_ONE:
                    continue
                nxt = self.entity_of(str(lk.get("to")))
                if nxt and nxt not in seen:
                    seen.add(nxt)
                    queue.append((nxt, [*links, str(lk.get("name"))]))
        return "", f"no link from {start} reaches {target} without counting a row twice"

    def member_path(self, start: str, table: str, column: str) -> str:
        """The path from ``start`` to ``table``'s ``column`` across any links — a FILTER's path, never a grouping's: an
        object is kept when any object it reaches holds the value (an order shipped from a centre, whichever of its
        lines did), so an object reaching several is in each. "" when none reaches it."""
        target = self.entity_of(table)
        if not target or column not in self._props(target):
            return ""
        seen, queue = {start}, deque([(start, [])])
        while queue:
            here, links = queue.popleft()
            if here == target:
                return ".".join([*links, column])
            if len(links) >= MAX_HOPS:
                continue
            for lk in self.by_id.get(here, {}).get("links") or []:
                if not lk.get("usable", True):
                    continue
                nxt = self.entity_of(str(lk.get("to")))
                if nxt and nxt not in seen:
                    seen.add(nxt)
                    queue.append((nxt, [*links, str(lk.get("name"))]))
        return ""

    def column_of(self, start: str, path: str) -> Optional[dict]:
        """The table and column a path from ``start`` ends on — what a click on its value filters the dashboard by."""
        here = start
        parts = [p for p in (path or "").split(".") if p]
        for part in parts[:-1]:
            link = next((lk for lk in self.by_id.get(here, {}).get("links") or [] if lk.get("name") == part), None)
            here = self.entity_of(str((link or {}).get("to") or ""))
            if not here:
                return None
        table = self.tables.get(here, "")
        return {"table": table, "column": parts[-1]} if table and parts else None


def filters_for(paths: Paths, start: str, focus: list[dict]) -> tuple[list[dict], list[dict]]:
    """Each dashboard filter as a path filter from ``start``: ``(filters, unfollowed)``, the second with each one's why."""
    filters: list[dict] = []
    unfollowed: list[dict] = []
    for f in focus or []:
        table, column = str(f.get("table") or ""), str(f.get("column") or "")
        if not table or not column:
            continue
        path, why = paths.path_to(start, table, column)
        if not path:
            unfollowed.append({"table": table, "column": column, "why": why})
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
