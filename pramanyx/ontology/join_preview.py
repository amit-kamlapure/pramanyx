"""Measure the effect of a proposed relationship on row grain before serving it."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

from pramanyx.ontology.backing import object_from
from pramanyx.ontology.cardinality import quote_ident


class Unmeasured(ValueError):
    pass


def measure(db, graph, fields):
    from pramanyx.ontology.declared import has_column

    sides = []
    amount = fields.get("measure")
    impact = ""
    for side in ("from", "to"):
        entity = graph.entities.get(fields.get(side + "_entity"))
        column = has_column(entity, fields.get(side + "_column") or "") if entity else None
        source = object_from(entity, "o") if entity else ""
        if not column or not source:
            raise Unmeasured("Choose an existing property on each entity.")
        col = "o." + quote_ident(column)
        aggregate = ""
        if side == "from" and amount:
            amount = has_column(entity, amount)
            if not amount:
                raise Unmeasured("Choose a numeric source property.")
            aggregate = f", SUM(o.{quote_ident(amount)}) AS subtotal"
            impact = """, SUM(a.subtotal), SUM(a.subtotal * b.n),
                SUM(CASE WHEN b.n IS NULL THEN a.subtotal END),
                SUM(CASE WHEN b.n > 1 THEN a.subtotal * (b.n - 1) END)"""
        sides.append(f"SELECT {col} AS k, COUNT(*) AS n{aggregate} FROM {source} GROUP BY {col}")

    # A key with L left rows and R right rows produces L*R pairs. Count the
    # multiplicities first so even a bad many-to-many join stays bounded by keys.
    sql = f"""
        WITH lhs AS ({sides[0]}), rhs AS ({sides[1]})
        SELECT (SELECT SUM(n) FROM lhs), SUM(CASE WHEN a.k IS NULL THEN a.n ELSE 0 END),
               SUM(CASE WHEN a.k IS NOT NULL AND b.n IS NULL THEN a.n ELSE 0 END),
               SUM(CASE WHEN a.k IS NOT NULL THEN a.n - 1 ELSE 0 END),
               SUM(CASE WHEN b.n > 1 THEN a.n * (b.n - 1) ELSE 0 END),
               SUM(CASE WHEN b.n IS NOT NULL THEN a.n * b.n ELSE 0 END),
               (SELECT SUM(n) FROM rhs),
               (SELECT SUM(CASE WHEN k IS NULL THEN n ELSE 0 END) FROM rhs),
               (SELECT SUM(CASE WHEN k IS NOT NULL THEN n - 1 ELSE 0 END) FROM rhs)
               , SUM(a.n) {impact}
          FROM lhs a LEFT JOIN rhs b ON a.k = b.k
    """
    result = db.execute("ontology.join_preview", sql, sql_dialect="duckdb")
    if result.error or len(result.rows) != 1:
        raise Unmeasured("The warehouse could not measure this join. Check both column types and access.")
    try:
        rows, nulls, orphans, duplicates, extra, joined, targets, target_nulls, target_duplicates = (
            int(value) for value in result.rows[0][:9])
    except (ValueError, TypeError) as exc:
        raise Unmeasured("Both entities need readable rows to measure this join.") from exc
    if rows != int(result.rows[0][9]):
        raise Unmeasured("The join merges distinct target keys. Align both key types first.")
    totals = None
    if amount:
        try:
            # Warehouse adapters can represent a SQL null as the string "NULL".
            values = [None if v in (None, "NULL") else Decimal(str(v)) for v in result.rows[0][10:]]
            if any(v is not None and not v.is_finite() for v in values):
                raise Unmeasured("The source contains non-finite amounts.")
            before, after, lost, added = values
        except InvalidOperation as exc:
            raise Unmeasured("Choose a numeric source property.") from exc
        totals = {"column": amount, "before": before, "after": after,
                  "lost": lost if nulls + orphans else 0, "added": added if extra else 0}
    label = ("N" if duplicates else "1") + ":" + ("N" if target_duplicates else "1")
    expected = fields.get("cardinality")
    reason = ""
    if not joined:
        reason = "No rows match. Check the keys before publishing."
    elif label == "N:N":
        reason = "Both keys repeat. Choose a unique key or use a bridge with a defined grain."
    elif expected and any(want == "1" and got == "N" for want, got in zip(expected, label)):
        reason = f"Expected {expected}, measured {label}. A key expected to be unique repeats."
    return {"totals": totals, "rows": rows, "nulls": nulls, "orphans": orphans, "duplicates": duplicates,
            "extra": extra, "joined": joined, "targets": targets, "target_nulls": target_nulls,
            "target_duplicates": target_duplicates, "cardinality": label, "blocked": reason}


def preview(connection, schema, fields, *, simulate=False):
    from pramanyx.db.connection import open_connection_for_with_schema
    from pramanyx.ontology.overrides import viewing
    from pramanyx.ontology.store import load_latest_ontology

    with viewing("draft"):
        graph = load_latest_ontology(connection, schema)
    if graph is None:
        raise Unmeasured("Build this dataset's ontology before checking links.")
    db = open_connection_for_with_schema(connection, schema)
    try:
        result = measure(db, graph, fields)
        if simulate:
            from pramanyx.ontology.link_impact import simulate_link
            result["impact"] = simulate_link(connection, schema, db, graph, fields, result)
        return result
    finally:
        db.close()


def check_release(connection, schema, entries, *, simulate=False):
    from pramanyx.ontology.release import ReleaseRefused

    checked = {}
    for kind, target, draft, _ in entries:
        if kind != "link" or not draft or not draft.fields.get("declared") or draft.fields.get("withdrawn"):
            continue
        try:
            outcome = preview(connection, schema, draft.fields, simulate=simulate)
        except Exception as exc:
            raise ReleaseRefused(f"Cannot verify {target}. Check the keys and source access before publishing.") from exc
        if outcome["blocked"]:
            raise ReleaseRefused(f"{target}: {outcome['blocked']}")
        previous = (draft.binding.get("link") or {}).get("measured_cardinality")
        saved = (draft.binding.get("link") or {}).get("join_check")
        if saved and any(not saved[k] and outcome[k] for k in ("extra", "orphans", "nulls")):
            raise ReleaseRefused(f"{target} now drops or repeats rows. Recreate the draft to review the new counts.")
        if previous != outcome["cardinality"]:
            raise ReleaseRefused(f"{target} changed from {previous} to {outcome['cardinality']}. "
                                 "Measure the link again before publishing.")
        checked[target] = outcome
    return checked
