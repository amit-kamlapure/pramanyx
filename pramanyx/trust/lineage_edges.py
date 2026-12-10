"""DE-4 (ROADMAP §3.51; §6 item 37(f)) — column lineage ON THE RECEIPT.

The receipt already records the tables a statement read as ``("input", "table:t", None)``.
This module adds, beside them, one row per physical column the statement read —

    ("column", "column:<table>.<column>", '{"roles":["output","filter"],"confidence":"certain","as":["n"]}')

— and one row that says whether columns were traced at all —

    ("lineage", "level:column", None)            columns traced
    ("lineage", "level:table", "<why>")           tables only: no schema, a SELECT * over several
                                                  tables, a statement sqlglot could not qualify

so a reader can tell "read no column" from "columns were not traced", and an older receipt
with neither row reads as *not traced*. An output that rests on a table and no column — a
``COUNT(*)`` — is a ``("column", "table:<table>", …)`` row with a note, never dropped.

No store of its own: the Ledger's lineage table holds the edges (one store per concept).
Nothing here raises into an answer path; a producer that cannot trace writes its tables as
before and the level row says so.
"""
from __future__ import annotations

import json
from typing import Any, Iterable, Optional

RELATION = "column"
LEVEL_RELATION = "lineage"
_RANK = {"certain": 3, "likely": 2, "possible": 1}


def dialect_for_connection(connection_id: str | None) -> Optional[str]:
    """The connection's declared dialect from its class, no connection opened; None when the
    type is unknown, which parses generically (the door already proved the statement parses)."""
    if not connection_id:
        return None
    try:
        from pramanyx.db import registry
        from pramanyx.db.connection import connection_traits
        # The type alone, one row read (`registry.get_conn_type`). This listed EVERY connection to find one — the
        # registry, the settings file and the builtins, per metric per read: Discover's metric reader spent most of
        # its time here (R8, 2026-12-09). It once read `type`, which no row carries, so every connection parsed
        # generically: a BigQuery statement's backticks failed (2026-10-13); the type is the registry's `conn_type`.
        return connection_traits(registry.get_conn_type(str(connection_id)))["dialect"]
    except Exception:
        return None


def column_edges(sqls: Iterable[str], *, dialect: str | None = None, schema_text: str | None = None,
                 schema_map: dict | None = None, limit: int = 6) -> list[tuple[str, str, Optional[str]]]:
    """The Ledger lineage rows for the columns these statements read. Empty for no statements."""
    statements = [s for s in (sqls or []) if s][:limit]
    if not statements:
        return []
    from pramanyx.sql.lineage import column_lineage

    if schema_map is None and schema_text:
        try:
            from pramanyx.db.schema_render import sqlglot_schema
            schema_map = sqlglot_schema(schema_text)
        except Exception:
            schema_map = None

    cols: dict[str, dict[str, Any]] = {}
    notes: list[str] = []
    level = "column"
    for sql in statements:
        try:
            lin = column_lineage(sql, dialect=dialect, schema=schema_map or None)
        except Exception as exc:  # a tracer that fails must not take the receipt with it
            level = "table"
            notes.append(f"lineage failed ({type(exc).__name__}); tables only")
            continue
        if lin.level == "table":
            level = "table"
            if lin.note:
                notes.append(lin.note)
            continue
        if lin.note:
            notes.append(lin.note)
        for e in lin.edges():
            if not e.get("table"):
                continue
            ref = f"column:{e['table']}.{e['column']}" if e.get("column") else f"table:{e['table']}"
            slot = cols.setdefault(ref, {"roles": set(), "confidence": None, "as": set()})
            slot["roles"].add(e["role"])
            if e.get("as"):
                slot["as"].add(e["as"])
                # DE-close: an output that is an expression over this column, not the column itself —
                # a reader looking the column up live must not take the expression's values for its own.
                if e.get("role") == "output" and e.get("direct") is False:
                    slot.setdefault("computed", set()).add(e["as"])
            if e.get("note"):
                slot["note"] = e["note"]
            c = e.get("confidence")
            if c and (slot["confidence"] is None or _RANK[c] > _RANK[slot["confidence"]]):
                slot["confidence"] = c

    rows: list[tuple[str, str, Optional[str]]] = []
    for ref in sorted(cols):
        s = cols[ref]
        detail: dict[str, Any] = {"roles": sorted(s["roles"]), "confidence": s["confidence"]}
        if s["as"]:
            detail["as"] = sorted(s["as"])
        if s.get("computed"):
            detail["computed"] = sorted(s["computed"])
        if s.get("note"):
            detail["note"] = s["note"]
        rows.append((RELATION, ref, json.dumps(detail, separators=(",", ":"))))
    note = "; ".join(dict.fromkeys(notes)) or None
    rows.append((LEVEL_RELATION, f"level:{level}", note))
    return rows


def payload_columns(rows: Iterable[tuple[str, str, Optional[str]]]) -> list[str]:
    """``table.column`` for every column row — the compact form the receipt payload and the
    context graph's finding node carry, so `govern/lineage.py` reads it instead of text."""
    return [ref[len("column:"):] for rel, ref, _ in rows if rel == RELATION and ref.startswith("column:")]


def columns_from_lineage(lineage: Iterable[dict]) -> dict[str, Any]:
    """What a receipt's lineage rows say about columns, for a reader.

    ``level`` is ``"column"``, ``"table"`` or ``None`` — None for a receipt written before
    columns were traced, which is not the same as reading none."""
    out: dict[str, Any] = {"level": None, "note": None, "columns": [], "tables_only": []}
    for e in lineage or []:
        rel, ref = e.get("relation"), str(e.get("ref") or "")
        if rel == LEVEL_RELATION and ref.startswith("level:"):
            out["level"] = ref[len("level:"):]
            out["note"] = e.get("detail") or None
            continue
        if rel != RELATION:
            continue
        try:
            detail = json.loads(e.get("detail") or "{}")
        except (TypeError, ValueError):
            detail = {}
        if ref.startswith("column:"):
            table, _, column = ref[len("column:"):].rpartition(".")
            out["columns"].append({"table": table, "column": column, "roles": detail.get("roles") or [],
                                   "confidence": detail.get("confidence"), "as": detail.get("as") or []})
        elif ref.startswith("table:"):
            out["tables_only"].append({"table": ref[len("table:"):], "roles": detail.get("roles") or [],
                                       "as": detail.get("as") or [], "note": detail.get("note")})
    return out


def column_keys(lineage: Iterable[dict]) -> Optional[list[str]]:
    """``table.column`` (bare table, lower-cased) for a receipt whose columns were traced; None
    when they were not, so a caller falls back to the table scope rather than to nothing."""
    info = columns_from_lineage(lineage)
    if info["level"] != "column":
        return None
    return sorted({f"{c['table'].split('.')[-1].lower()}.{c['column'].lower()}" for c in info["columns"]})


def _named(ref: Any) -> str:
    """What a lineage ref names: the part after its kind, ``table:orders`` → ``orders``."""
    return str(ref or "").split(":", 1)[1] if ":" in str(ref or "") else ""


def _same_thing(a: str, b: str) -> bool:
    """The object ``Order`` and the table ``orders`` are one thing, however each is spelled."""
    one, other = (x.rsplit(".", 1)[-1].lower().removesuffix("s") for x in (a, b))
    return one == other


def sources_from_lineage(lineage: Iterable[dict]) -> dict[str, Any]:
    """What an answer stood on, for a person to open: the approved metrics it was held to (and any it departed from), the
    Definitions it was given, the documents it cites (``document_cited`` — an answer the uploaded documents gave, R7b),
    and the ontology's objects and tables it read, each once. A link between two objects names two things and opens as
    neither, so it is left out. A document merely GIVEN to a model (the documents block) is not a source: only one the
    answer says it rests on."""
    metrics: dict[str, bool] = {}
    documents: dict[str, str] = {}
    definitions: list[str] = []
    objects: list[str] = []
    tables: list[str] = []
    for edge in lineage or []:
        relation, ref = edge.get("relation"), str(edge.get("ref") or "")
        name = _named(ref)
        if not name:
            continue
        if relation in ("metric_used", "trusted_metric"):
            metrics.setdefault(name, False)
        elif relation == "metric_drift":
            metrics[name] = True
        elif relation == "document_cited" and ref.startswith("document:"):
            documents.setdefault(name, str(edge.get("detail") or "").strip() or name)
        elif relation == "input" and ref.startswith("table:") and name not in tables:
            tables.append(name)
        elif relation == "grounded_in_graph" and "-->" not in ref:
            if ref.startswith("glossary_term:definition:"):
                term = str(edge.get("detail") or "").strip() or ref.removeprefix("glossary_term:definition:").replace("-", " ")
                if term not in definitions:
                    definitions.append(term)
            elif ref.startswith("table:") and name not in objects:
                objects.append(name)
    read = objects + [t for t in tables if not any(_same_thing(t, o) for o in objects)]
    return {"metrics": [{"name": n, "departed": d} for n, d in metrics.items()], "definitions": definitions,
            "documents": [{"id": i, "name": n} for i, n in documents.items()], "objects": read}
