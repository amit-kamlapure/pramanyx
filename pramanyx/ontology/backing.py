"""Object backings, measured (ON-1: the noun decouples from the table).

An object type is read FROM a backing — its table today, a keyed SELECT when a human sets
one. Either way the claim that its key is unique per instance is MEASURED here, the way
ON-0a measures every other claim: ``COUNT(*)``, ``COUNT(key)``, ``COUNT(DISTINCT key)``
over the backing's rows. A table backing that fails the check also corrects the entity's
``grain_verified`` — the builder's grain flag was a profile-derived inference, and on one
warehouse it read "verified" over 114 repeated keys. A human-set query backing lives in the
overrides tree; its uniqueness verdict is written onto the override's binding so the
overlay can carry it at read time without a database in hand.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from pramanyx.ontology.cardinality import quote_ident, quote_table
from pramanyx.ontology.models import Backing, OntologyEntity, OntologyGraph, propose_display_property

logger = logging.getLogger(__name__)


@dataclass
class BackingMeasurement:
    entity_id: str
    kind: str
    rows: Optional[int] = None
    non_null: Optional[int] = None
    distinct: Optional[int] = None
    unique: Optional[bool] = None
    note: str = ""


def measure_key(db: Any, from_clause: str, primary_key: str) -> tuple[Optional[tuple[int, int, int]], str]:
    """(rows, non-null keys, distinct keys) over a FROM fragment, or (None, why)."""
    if not from_clause or not primary_key:
        return None, "no backing or no primary key to measure"
    col = quote_ident(primary_key)
    sql = f"SELECT COUNT(*), COUNT({col}), COUNT(DISTINCT {col}) FROM {from_clause}"
    try:
        result = db.execute("__backing_probe__", sql, sql_dialect="duckdb", internal=True)
    except Exception as exc:  # noqa: BLE001 — an unprobeable backing is unmeasured, not a failure
        return None, f"probe raised: {exc}"[:200]
    if getattr(result, "error", None) or not getattr(result, "rows", None):
        return None, f"probe failed: {getattr(result, 'error', '') or 'no rows'}"[:200]
    try:
        row = result.rows[0]
        return (int(row[0]), int(row[1]), int(row[2])), ""
    except (TypeError, ValueError, IndexError):
        return None, "probe returned an unreadable row"


def measure_backing(db: Any, backing: Backing, entity_id: str = "") -> BackingMeasurement:
    m = BackingMeasurement(entity_id=entity_id, kind=backing.kind)
    counts, why = measure_key(db, backing.from_clause(), backing.primary_key)
    if counts is None:
        m.note = why
        return m
    m.rows, m.non_null, m.distinct = counts
    if backing.key_columns:
        m.unique = (m.rows == m.non_null == m.distinct) if m.rows else None
        m.note = f"{' + '.join(backing.key_columns)} · {m.distinct} distinct over {m.rows} rows"
        return m
    # A join may ignore NULLs, but a row identity must cover every row.
    m.unique = (m.rows == m.non_null == m.distinct) if m.rows else None
    m.note = (f"{backing.primary_key}: {m.distinct} distinct over {m.non_null} non-null rows"
              f" ({m.rows - m.non_null} missing)"
              + (" — NOT unique per row" if m.unique is False else ""))
    return m


def key_projection(table: str, keys: list[str], primary: str) -> str:
    # Always quote the identifiers. The compiler recognises only this precise
    # projection, which adds one column without changing rows or join columns.
    def quoted(name: str) -> str:
        return '"' + name.replace('"', '""') + '"'

    values = [f"CAST({quoted(col)} AS VARCHAR)" for col in keys]
    expr = " || ".join(f"LENGTH({v}) || ':' || {v}" for v in values)
    return f"SELECT *, {expr} AS {quoted(primary)} FROM {quoted(table)}"


def preserves_measured_table(entity: OntologyEntity, table: str, join_column: str) -> bool:
    b = entity.backing
    return bool(b and b.verified is True and b.kind == "query" and len(b.key_columns) > 1
                and b.table == table and entity.source_tables == [table]
                and join_column.casefold() != b.primary_key.casefold()
                and b.sql == key_projection(table, b.key_columns, b.primary_key))


def bind_sqlite_keys(graph: OntologyGraph, db: Any) -> None:
    """Apply the file's primary keys to a fresh graph, before any human overrides.

    Consumers expect a single identity column. Project a collision-resistant,
    length-prefixed tuple for compound keys and keep the physical columns for
    explanation. Missing parts yield NULL. Only a successful probe verifies it.
    """
    for entity in graph.entities.values():
        if len(entity.source_tables) != 1:
            continue
        table = entity.source_tables[0]
        info = db.table_info(table)
        keys = [c[1] for c in sorted(info, key=lambda c: c[5]) if c[5]]
        if not keys:
            continue
        primary = keys[0]
        sql = None
        if len(keys) > 1:
            primary = f"{entity.api_name}_key"
            while primary.lower() in {c[1].lower() for c in info}:
                primary += "_"
            sql = key_projection(table, keys, primary)
        backing = Backing(kind="query" if sql else "table", table=table, sql=sql,
                          primary_key=primary, key_columns=keys)
        counts, why = measure_key(db, backing.from_clause() if sql else quote_table(table), primary)
        if counts is not None:
            rows, present, distinct = counts
            backing.rows = rows
            backing.verified = (rows == present == distinct) if rows else None
            why = f"{distinct:,} distinct, {rows - present:,} missing across {rows:,} rows" if rows else "empty table"
        backing.verification_note = f"{' + '.join(keys)} · {why}"
        entity.identity_key = primary
        entity.grain_verified = backing.verified is True
        entity.backing = backing
        for prop in entity.properties.values():
            prop.is_primary_key = prop.name in keys


def preview_backing(db: Any, entity: OntologyEntity, sql: str, primary_key: str, describe: Callable) -> dict:
    """What a keyed SELECT would change if it became ``entity``'s backing — read, never written. Whether it can be
    read; its rows and whether its key is unique over them (the count the measure door records); and against the
    type's properties, the ones it keeps, the ones it drops — the compiler reads every property from the backing, so a
    dropped one stops resolving — and the columns it adds, which the type does not hold. ``current`` is what the type
    is read from now, so a person sees the change and not only the proposal."""
    from pramanyx.ontology.bindings import SELECT_PATTERN
    b = entity.backing
    reads_query = b is not None and b.kind == "query" and bool(b.sql)
    current = {"reads": "query" if reads_query else "table",
               "source": ((b.sql if reads_query else (b.table if b is not None else None))
                          or (entity.source_tables[0] if entity.source_tables else "")),
               "key": (b.primary_key if b is not None else "") or entity.identity_key,
               "rows": b.rows if b is not None else None, "unique": b.verified if b is not None else None}
    sql, key = (sql or "").strip().rstrip(";").strip(), (primary_key or "").strip()
    out: dict = {"readable": False, "note": "", "rows": None, "unique": None, "unique_note": "", "columns": [],
                 "kept": [], "dropped": [], "added": [], "current": current}
    if not sql or not key:
        out["note"] = "a query backing needs `sql` and `primary_key`"
        return out
    if not SELECT_PATTERN.match(sql) or ";" in sql:
        out["note"] = "a backing's `sql` is one SELECT"
        return out
    try:
        columns, error = describe(f"({sql}) AS b")
    except Exception as exc:  # noqa: BLE001 — an unreadable SELECT is previewed as unreadable, and says why
        columns, error = {}, f"{type(exc).__name__}: {exc}"
    if error or not columns:
        out["note"] = f"its SELECT could not be read: {error or 'no columns'}"[:300]
        return out
    names = [str(c) for c in columns]
    lower = {n.lower(): n for n in names}
    properties = list((entity.properties or {}).keys())
    held = {name.lower() for name in properties}
    out.update(readable=True, columns=names, kept=[name for name in properties if name.lower() in lower],
               dropped=[name for name in properties if name.lower() not in lower],
               added=[n for n in names if n.lower() not in held])
    if key.lower() not in lower:
        out["note"] = f"its SELECT has no column '{key}' to be the key"
        return out
    m = measure_backing(db, Backing(kind="query", sql=sql, primary_key=lower[key.lower()]), entity.id)
    out.update(rows=m.rows, unique=m.unique, unique_note=m.note)
    return out


@dataclass
class BackingReport:
    measurements: list[BackingMeasurement] = field(default_factory=list)
    grain_confirmed: list[str] = field(default_factory=list)   # the flag said unverified; the key IS unique
    grain_refuted: list[str] = field(default_factory=list)     # the flag said verified; the key is NOT unique
    overrides_measured: list[str] = field(default_factory=list)

    def summary(self) -> dict:
        return {"entities": len(self.measurements),
                "unique": [m.entity_id for m in self.measurements if m.unique is True],
                "not_unique": [{"entity": m.entity_id, "note": m.note} for m in self.measurements if m.unique is False],
                "unmeasurable": [m.entity_id for m in self.measurements if m.unique is None],
                "grain_confirmed": list(self.grain_confirmed),
                "grain_refuted": list(self.grain_refuted),
                "overrides_measured": list(self.overrides_measured)}


def _measure_entity_grain(db: Any, entity: OntologyEntity, backing: Backing) -> BackingMeasurement:
    """Check whether an inferred tuple is wider than the actual row grain.

    Catalog estimates can miss a unique ID. A distinct pair containing that ID
    is then trivially unique. Only reconsider an unbound profile proposal, never
    a catalog PK, a declared identity or a query backing.
    """
    if (entity.origin != "table" or backing.kind != "table" or not backing.table
            or backing.primary_key or entity.identity_key or len(backing.key_columns) < 2):
        return measure_backing(db, backing, entity.id)

    # Limit exact counts to this entity's own ID spellings. Trying every FK
    # would promote accidental uniqueness on small snapshots.
    root = entity.api_name.replace("_", "").casefold()
    names = {"id", "uuid", root + "id", root + "key"}
    candidates = [col for col in entity.properties if col.replace("_", "").casefold() in names]
    if len(candidates) > len(names):
        return BackingMeasurement(entity.id, backing.kind, note="ambiguous identifier spellings")
    checks = [(col, measure_backing(db, Backing(table=quote_table(backing.table), primary_key=col), entity.id))
              for col in candidates]
    verified = [(col, check) for col, check in checks if check.unique is True]
    if len(verified) != 1 or any(check.unique is None for _, check in checks):
        return BackingMeasurement(
            entity.id, backing.kind, rows=next((m.rows for _, m in checks if m.rows is not None), None),
            note=" + ".join(backing.key_columns) + " · candidate grain, no unambiguous single identifier",
        )
    key, result = verified[0]
    result.note += " · checked against proposed grain " + " + ".join(backing.key_columns)
    backing.primary_key = entity.identity_key = key
    backing.key_columns = []
    for prop in entity.properties.values():
        prop.is_primary_key = prop.name == key
    if entity.display_property is None or not entity.display_property.name:
        entity.display_property = propose_display_property(entity)
    return result


def apply_backing_measurements(graph: OntologyGraph, db: Any) -> BackingReport:
    """Measure every entity's backing key; stamp `backing.verified`; correct a table
    backing's `grain_verified` when the data contradicts it (the data wins, the flag's
    old value survives in the note)."""
    report = BackingReport()
    for entity in graph.entities.values():
        if entity.backing is None:
            continue
        m = _measure_entity_grain(db, entity, entity.backing)
        report.measurements.append(m)
        entity.backing.rows = m.rows
        if m.unique is None:
            entity.backing.verified = None
            entity.backing.verification_note = m.note
            continue
        entity.backing.verified = m.unique
        entity.backing.verification_note = m.note
        if entity.backing.kind == "table" and entity.grain_verified != m.unique:
            entity.backing.verification_note = f"grain_verified was {entity.grain_verified}; measured {m.unique} — {m.note}"
            entity.grain_verified = m.unique
            (report.grain_confirmed if m.unique else report.grain_refuted).append(entity.id)
    if report.grain_refuted:
        logger.info("[ontology:%s] grain REFUTED by measurement on %s", graph.connection_id, report.grain_refuted)
    return report


def measure_override_backings(connection_id: str, schema_name: Optional[str], db: Any,
                              report: Optional[BackingReport] = None) -> BackingReport:
    """Measure the key of every human-set query backing in the overrides tree and record
    the verdict on the override's binding (`unique`, `unique_note`), so the overlay carries
    `verified` at read time. Best-effort; an unreadable tree measures nothing."""
    report = report if report is not None else BackingReport()
    try:
        from pramanyx.ontology.overrides import load_overrides, save_override
        overrides = load_overrides(connection_id, schema_name or "default")
    except Exception:  # noqa: BLE001
        return report
    for ov in overrides:
        if ov.target_kind != "entity" or not isinstance(ov.fields.get("backing"), dict):
            continue
        spec = ov.fields["backing"]
        backing = Backing(**{k: v for k, v in spec.items() if k in Backing.model_fields})
        if backing.kind != "query":
            continue
        m = measure_backing(db, backing, ov.target_id)
        entry = dict(ov.binding.get("backing") or {"bound": True, "note": ""})
        entry.update({"unique": m.unique, "unique_note": m.note, "rows": m.rows,
                      "sql": (backing.sql or "").strip(), "primary_key": backing.primary_key})
        ov.binding["backing"] = entry
        try:
            save_override(connection_id, schema_name or "default", ov)
            report.overrides_measured.append(ov.target_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("override backing measurement not saved for %s: %s", ov.target_id, exc)
        report.measurements.append(m)
    return report


def entity_from_clause(entity: OntologyEntity) -> str:
    """The FROM fragment an object is queried through — the seam ON-2's compiler reads."""
    if entity.backing is not None and entity.backing.from_clause():
        return entity.backing.from_clause()
    return entity.source_tables[0] if entity.source_tables else ""


def object_from(entity: OntologyEntity, alias: str) -> str:
    """The aliased FROM fragment an object type's rows are read through — its keyed SELECT as a subquery, else its
    table — or "" when it has neither. One spelling for the compiler, the object pages and the binding probe."""
    b = entity.backing
    if b is not None and b.kind == "query" and b.sql:
        return f"({b.sql.strip().rstrip(';')}) AS {alias}"
    table = (b.table if b is not None else None) or (entity.source_tables[0] if entity.source_tables else "")
    return f"{quote_table(table)} AS {alias}" if table else ""
