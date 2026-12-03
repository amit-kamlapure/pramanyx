"""Where each figure on a custom app comes from (Arc CA, CA-4): Inspect's Lineage.

Read off what the platform holds, never off the page: for a governed metric, its own definition — its label, status, the
statement it is defined by, its filters, its tables and caveats; for every path a call names (a measure's, a breakdown's,
a filter's), the walk from the call's entity across each link by name to the property it ends on, and the table and column
that property is read from. A path the ontology does not hold is said, never guessed.
"""
from __future__ import annotations

from typing import Any, Optional


def _catalog(connection_id: str, schema: Optional[str]) -> dict:
    from pramanyx.apps.calls import dispatch
    out = dispatch(connection_id, "catalog", {}, schema_name=schema)
    return (out.get("result") or {}) if out.get("ok") else {}


def tables_of(connection_id: str, schema: Optional[str]) -> dict[str, str]:
    """Each entity's first source table, by its id."""
    try:
        from pramanyx.ontology.store import load_latest_ontology
        graph = load_latest_ontology(connection_id, schema)
    except Exception:  # noqa: BLE001 — lineage without its tables still says the walk
        return {}
    entities = getattr(graph, "entities", None) or []
    if isinstance(entities, dict):                   # a graph keeps its entities by id
        entities = list(entities.values())
    return {e.id: (e.source_tables[0] if e.source_tables else "") for e in entities if hasattr(e, "id")}


class _Walker:
    def __init__(self, connection_id: str, schema: Optional[str]):
        cat = _catalog(connection_id, schema)
        self.types = cat.get("object_types") or []
        self.by_id = {t.get("id"): t for t in self.types}
        self.by_snake = {t.get("object_type"): t for t in self.types}
        self.tables = tables_of(connection_id, schema)

    def entity(self, name: str) -> Optional[dict]:
        """An entity by its id, its snake name, or — as a metric names its source — a table it is built from."""
        found = self.by_id.get(name) or self.by_snake.get(name) or \
            next((t for t in self.types if str(t.get("id", "")).lower() == str(name).lower()), None)
        if found is None and name:
            bare = str(name).split(".")[-1].lower()
            owner = next((e for e, table in self.tables.items() if table and table.split(".")[-1].lower() == bare), None)
            found = self.by_id.get(owner) if owner else None
        return found

    def walk(self, start: str, path: str) -> dict:
        """From ``start`` along ``path`` (links by name, then a property): each step, and where the property is read."""
        here = self.entity(start)
        if here is None:
            return {"path": path, "said": f"{start} is not an entity this connection holds"}
        steps: list[str] = [here["id"]]
        parts = [p for p in (path or "").split(".") if p]
        for part in parts[:-1]:
            link = next((lk for lk in here.get("links") or [] if lk.get("name") == part), None)
            if link is None:
                return {"path": path, "steps": steps, "said": f"{here['id']} has no link named {part}"}
            nxt = self.entity(str(link.get("to")))
            if nxt is None:
                return {"path": path, "steps": steps, "said": f"the link {part} reaches nothing this connection holds"}
            steps.append(f"{part} → {nxt['id']} ({link.get('cardinality')})")
            here = nxt
        prop = parts[-1] if parts else ""
        roles = here.get("properties") or {}
        role = next((r for r, names in roles.items() if prop in (names or [])), "")
        table = self.tables.get(here["id"], "")
        out = {"path": path, "steps": steps, "entity": here["id"], "property": prop, "role": role,
               "column": f"{table}.{prop}" if table and prop else ""}
        if prop and not role:
            out["said"] = f"{here['id']} has no property named {prop}"
        return out


def _metric(connection_id: str, name: str) -> dict:
    try:
        from pramanyx.semantic.metrics import get_metric
        m = get_metric(name, connection_id=connection_id)
    except Exception:  # noqa: BLE001
        m = None
    if m is None:
        return {"kind": "metric", "name": name, "said": "no metric of this name is registered for this connection"}
    return {"kind": "metric", "name": m.name, "label": m.label, "status": getattr(m, "status", ""),
            "definition": m.sql, "tables": list(m.tables or []), "filters": list(m.filters or []),
            "unit": m.unit or "", "caveats": m.caveats or "", "description": getattr(m, "description", "") or "",
            "entity": getattr(m, "source", None) or ""}


def lineage_of(connection_id: str, op: str, args: dict, *, schema: Optional[str] = None,
               walker: Optional[_Walker] = None) -> dict:
    """One call's lineage: what it is answered from, and every path it names walked to its column."""
    w = walker or _Walker(connection_id, schema)
    args = args or {}
    out: dict[str, Any] = {"op": op, "paths": []}
    if op == "metric":
        m = _metric(connection_id, str(args.get("metric") or args.get("name") or ""))
        out["metric"] = m
        start = str(m.get("entity") or (m.get("tables") or [""])[0])
        if start and w.entity(start):
            start = w.entity(start)["id"]          # a metric's source is a table: the entity built from it
    elif op == "rows":
        start = str(args.get("entity") or "")
    elif op == "values":
        path = str(args.get("path") or "")
        start, _, rest = path.partition(".")
        out["paths"].append(w.walk(start, rest))
        return out
    else:
        start = str(args.get("object_type") or "")
        for m in args.get("measures") or []:
            if isinstance(m, dict) and m.get("metric"):
                out.setdefault("metrics", []).append(_metric(connection_id, str(m["metric"])))
            elif isinstance(m, dict) and m.get("path"):
                out["paths"].append({**w.walk(start, str(m["path"])), "as": f"{m.get('agg', 'count')} measure"})
    for p in args.get("by") or []:
        out["paths"].append({**(w.walk(start, str(p)) if start else {"path": p}), "as": "breakdown"})
    for f in args.get("filters") or []:
        if isinstance(f, dict) and f.get("path"):
            out["paths"].append({**(w.walk(start, str(f["path"])) if start else {"path": f["path"]}), "as": "filter"})
    for c in args.get("columns") or []:
        out["paths"].append({**(w.walk(start, str(c)) if start else {"path": c}), "as": "column"})
    if start:
        out["entity"] = start
        out["table"] = w.tables.get((w.entity(start) or {}).get("id", ""), "")
    return out


def lineage_for(connection_id: str, calls: list[dict], *, schema: Optional[str] = None) -> list[dict]:
    """Every call's lineage, the catalog read once."""
    w = _Walker(connection_id, schema)
    return [{"name": c.get("name") or "", **lineage_of(connection_id, str(c.get("op") or ""), c.get("args") or {},
                                                      schema=schema, walker=w)} for c in calls[:60]]
