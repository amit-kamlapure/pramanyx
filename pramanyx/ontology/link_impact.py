"""Read-only what-if for a proposed inner join. Never edit a metric or dispatch a schedule."""
from __future__ import annotations

from fractions import Fraction

from pramanyx.db.metric_snapshot import parts
from pramanyx.kernel.errors import tolerate
from pramanyx.ontology.backing import object_from
from pramanyx.ontology.cardinality import quote_ident
from pramanyx.ontology.declared import has_column
from pramanyx.semantic.answer_comparison import frozen_source, saved_metric_sources
from pramanyx.semantic.counterfactual import exact, materialize
from pramanyx.semantic.execution_plan import definition_digest
from pramanyx.semantic.metrics import home_schema, list_metrics, value_query

MAX_METRICS = 8
MAX_PAIRS = 100_000


def table_identity(name, schema):
    parts = name.replace('"', '').casefold().split(".")
    return [schema.casefold(), *parts] if len(parts) == 1 else parts


def _paired_sql(source, target, left, right, aggregate, predicate):
    # Both arms use the same filtered rows. Keep target columns out of the
    # aggregate's namespace, even when both tables contain the same names.
    return f"""WITH original_rows AS (SELECT o.* FROM {source} {predicate}),
        linked_rows AS (SELECT a.* FROM original_rows a INNER JOIN {target} ON a.{left} = b.{right})
        SELECT (SELECT {aggregate} FROM original_rows), (SELECT {aggregate} FROM linked_rows)"""


def _live(db, sql):
    result = db.execute("ontology.metric_impact", sql, sql_dialect="duckdb")
    if result.error or len(result.rows) != 1 or len(result.rows[0]) != 2:
        raise ValueError("Cannot measure both sides")
    return result.rows[0]


def _target_keys(db, target, key, count):
    # Only on an eligible local snapshot. Never return keys to the browser.
    if count > 10_000:
        return None
    sql = f"SELECT b.{key} FROM {target} WHERE b.{key} IS NOT NULL LIMIT 10001"
    result = db.execute_bounded("ontology.impact_keys", sql, 10001, sql_dialect="duckdb")
    if result.error or len(result.rows) != count:
        return None
    values = [str(r[0]) for r in result.rows]
    if any(not k.removeprefix("-").isdecimal() or len(k) > 20 for k in values):
        return None
    return values


def _replay(source, keys, left, aggregate, predicate, saved):
    import duckdb

    with duckdb.connect(config={"enable_external_access": False, "threads": 1, "memory_limit": "128MB"}) as engine:
        materialize(engine, source, 0)
        engine.execute("CREATE TEMP TABLE targets AS SELECT CAST(unnest(?::VARCHAR[]) AS HUGEINT) AS k", [keys])
        # Bound the actual frozen fan-out too. The saved population may be different.
        pairs = engine.execute(f"""SELECT sum(a.n*b.n) FROM
            (SELECT {left} AS k, count(*) AS n FROM s0 GROUP BY 1) a JOIN
            (SELECT k, count(*) AS n FROM targets GROUP BY 1) b ON a.k=b.k""").fetchone()[0]
        if (pairs or 0) > MAX_PAIRS:
            raise ValueError("Too many matches")
        sql = _paired_sql("s0 AS o", "targets AS b", left, "k", aggregate, predicate)
        before, after = engine.execute(sql).fetchone()
        if before is None or Fraction(str(before)) != Fraction(saved["value"]):
            raise ValueError("Saved value did not reproduce")
        return before, after


def _numbers(before, after):
    a, b = [None if v in (None, "NULL") else Fraction(str(v)) for v in (before, after)]
    return {"before": exact(a) if a is not None else None, "after": exact(b) if b is not None else None,
            "delta": exact(b - a) if a is not None and b is not None else None}


def simulate_link(connection, schema, db, graph, fields, check):
    from pramanyx.automations.schedules_view import metric_impact
    from pramanyx.cards.store import list_cards
    from pramanyx.db.metric_snapshot import local_only

    results, notes = [], []
    response = {"items": results, "notes": notes}
    try:
        entity = graph.entities[fields["from_entity"]]
        other = graph.entities[fields["to_entity"]]
        table = (entity.backing.table if entity.backing else None) or entity.source_tables[0]
        left = quote_ident(has_column(entity, fields["from_column"]))
        right = quote_ident(has_column(other, fields["to_column"]))
        target = object_from(other, "b")
        metrics = [m for m in list_metrics(connection_id=connection, schema_name=schema)
                   if m.status == "approved" and any(table_identity(t, schema) == table_identity(table, schema) for t in m.tables or [])]
        if len(metrics) > MAX_METRICS:
            notes.append(f"Showing the first {MAX_METRICS} of {len(metrics)} matching metrics.")
        metrics = metrics[:MAX_METRICS]
        if not metrics:
            notes.append("No approved metric lists this source table.")
            return response
        wanted = {definition_digest(m): value_query(m).strip().rstrip(";") for m in metrics}
        saved = saved_metric_sources(connection, schema, wanted)
        # SQLite has one physical dataset. A connection-wide definition is
        # recorded under "*" when the registry does not qualify its table.
        if db.dialect == "sqlite":
            defaults = {definition_digest(m): wanted[definition_digest(m)] for m in metrics if home_schema(m) == "*"}
            if defaults:
                saved.update(saved_metric_sources(connection, "*", defaults))
        keys = None
        attempted = False
        for m in metrics:
            item = {"name": m.label or m.name, "metric": m.name, "unit": m.unit, "version": m.version}
            results.append(item)
            try:
                scope = home_schema(m) if db.dialect == "sqlite" else schema
                links = metric_impact({"connection": connection, "metric": m.name, "schema": scope}, {})
                item["schedules"] = [a["name"] for a in links["items"]]
                if local_only():
                    item["cards"] = sum(1 for c in list_cards(connection_id=connection)
                                        if c.provenance.metric == m.name)
                if links["not_read"]:
                    notes.append("Some schedule references could not be checked.")
                key = definition_digest(m)
                relation, aggregate, predicate, _, _ = parts(wanted[key])
                import sqlglot
                parsed = sqlglot.parse_one("SELECT * FROM " + relation, read="duckdb").find(sqlglot.exp.Table)
                if (table_identity(".".join(p.name for p in parsed.parts), schema) != table_identity(table, schema)
                        or (entity.backing and entity.backing.kind == "query")
                        or check["joined"] > MAX_PAIRS or db.dialect not in ("duckdb", "sqlite")):
                    raise ValueError("Unsupported source")
                receipt = saved.get(key)
                if receipt:
                    item["receipt"] = receipt["id"]
                    item["origin"] = receipt["surface"]
                    item["recorded"] = receipt["value"]
                source = frozen_source(receipt) if receipt else None
                if source and source["connection"] == connection and db.dialect in ("duckdb", "sqlite"):
                    if not attempted:
                        attempted = True
                        keys = _target_keys(db, target, right, check["targets"] - check["target_nulls"])
                    if keys is not None and any(quote_ident(n) == left and "INT" in t for n, t in source["fields"]):
                        values = _replay(source, keys, left, aggregate, predicate, receipt)
                        item.update(_numbers(*values), basis="replay", source=receipt["source_version"][:12])
                        continue
                sql = _paired_sql(object_from(entity, "o"), target, left, right, aggregate, predicate)
                item.update(_numbers(*_live(db, sql)), basis="live")
            except Exception as exc:
                tolerate(exc, "metric simulation unavailable", counter="ontology.metric_impact")
                item["reason"] = "Could not verify this metric on the proposed join."
    except Exception as exc:
        tolerate(exc, "incomplete relationship simulation", counter="ontology.link_impact")
        notes.append("Impact is incomplete. Review access, source tables and saved answers.")
    return response
