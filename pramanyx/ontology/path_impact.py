"""Read-only chain simulation. The warehouse returns grouped multiplicities, never join keys."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from fractions import Fraction

from pramanyx.db.metric_snapshot import parts, source_fingerprint
from pramanyx.kernel.errors import tolerate
from pramanyx.kernel.ledger import Ledger
from pramanyx.ontology.backing import object_from
from pramanyx.ontology.cardinality import quote_ident
from pramanyx.ontology.declared import has_column
from pramanyx.ontology.join_preview import Unmeasured, measure
from pramanyx.ontology.link_impact import table_identity
from pramanyx.semantic.counterfactual import exact
from pramanyx.semantic.execution_plan import definition_digest
from pramanyx.semantic.metrics import home_schema, list_metrics, value_query

MAX_GROUPS = 2000
MAX_HOPS = 4
MAX_VERSIONS = 100


def extend_targets(graph, extra, connection):
    """Build an ephemeral table-only namespace. Never reinterpret query backings in a different schema."""
    from pramanyx.ontology.models import Backing

    schema = extra.schema_name
    if not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*", schema):
        raise Unmeasured("This schema cannot be safely qualified.")
    entities = dict(graph.entities)
    for name, entity in extra.entities.items():
        backing = entity.backing
        if backing and (backing.kind != "table" or backing.connection_id not in ("", connection)):
            continue
        table = (backing.table if backing else "") or next(iter(entity.source_tables), "")
        if table.startswith(schema + "."):
            table = table[len(schema)+1:]
        if not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*", table):
            continue
        key = f"{schema}.{name}"
        if key in entities:
            raise Unmeasured("Ambiguous entity name. Refresh both schemas.")
        entities[key] = entity.model_copy(update={"backing": Backing(table=f"{schema}.{table}")})
    if len(entities) == len(graph.entities):
        raise Unmeasured("No eligible tables in the selected schema.")
    binding = source_fingerprint([graph.schema_fingerprint, schema, extra.schema_fingerprint])
    return graph.model_copy(update={"entities": entities, "schema_fingerprint": binding})


def _measurements(connection, schema, entity):
    """Only additive definitions at the selected source grain can be reweighted."""
    import sqlglot
    from sqlglot import exp

    table = (entity.backing.table if entity.backing else None) or (entity.source_tables or [""])[0]
    for metric in list_metrics(connection_id=connection, schema_name=schema):
        if metric.status != "approved" or (entity.backing and entity.backing.kind == "query"):
            continue
        try:
            relation, agg, predicate, _, _ = parts(value_query(metric).strip().rstrip(";"))
            source = sqlglot.parse_one("SELECT * FROM " + relation, read="duckdb").find(exp.Table)
            if table_identity(".".join(p.name for p in source.parts), schema) != table_identity(table, schema):
                continue
            measure = sqlglot.parse_one(agg, read="duckdb")
            if not (isinstance(measure, exp.Sum) and isinstance(measure.this, exp.Column)
                    or isinstance(measure, exp.Count) and isinstance(measure.this, exp.Star)):
                continue
            yield {"id": definition_digest(metric), "name": metric.name, "label": metric.label or metric.name,
                   "unit": metric.unit, "dataset": home_schema(metric), "version": metric.version, "aggregate": agg, "predicate": predicate}
        except Exception as exc:
            tolerate(exc, "unsupported path measure", counter="ontology.path_measure")


def _path(graph, start, links):
    if not 1 <= len(links) <= MAX_HOPS:
        raise Unmeasured("Choose one to four relationships.")
    entities = [start]
    edges = []
    for link in links:
        target = link["target"]
        if target in entities or target not in graph.entities:
            raise Unmeasured("Each step must lead to a different entity in this schema.")
        origin = entities[-1]
        a, b = graph.entities[origin], graph.entities[target]
        left, right = has_column(a, link["left"]), has_column(b, link["right"])
        if not left or not right or not object_from(b, "t"):
            raise Unmeasured("Choose an existing property on both sides of each link.")
        if link.get("relationship"):
            rel = graph.relationships.get(link["relationship"])
            if not rel or rel.via or rel.traversal != "join" or (
                (origin, target, left, right) not in (
                    (rel.from_entity, rel.to_entity, rel.from_col, rel.to_col),
                    (rel.to_entity, rel.from_entity, rel.to_col, rel.from_col))):
                raise Unmeasured("A relationship changed. Refresh the ontology before continuing.")
        edges.append({"from": origin, "to": target, "left": left, "right": right,
                      "relationship": link.get("relationship") or ""})
        entities.append(target)
    return edges


def _compile(graph, start, edges, aggregate, predicate):
    # Work backwards. For each target key retain counts for every possible
    # stopping point. One row per key avoids materializing the cross product.
    ctes = []
    n = len(edges)
    for i in reversed(range(n)):
        edge = edges[i]
        table = object_from(graph.entities[edge["to"]], "t")
        incoming = "t." + quote_ident(edge["right"])
        counts = [f"COUNT(*) AS m{i}"]
        if i + 1 < n:
            outgoing = "t." + quote_ident(edges[i+1]["left"])
            table += f" LEFT JOIN step{i+1} d ON {outgoing} = d.path_key"
            counts.extend(f"SUM(COALESCE(d.m{j}, 0)) AS m{j}" for j in range(i+1, n))
        ctes.append(f"step{i} AS (SELECT {incoming} AS path_key, {', '.join(counts)} "
                    f"FROM {table} WHERE {incoming} IS NOT NULL GROUP BY {incoming})")
    table = object_from(graph.entities[start], "s")
    if not table:
        raise Unmeasured("No readable source for this entity.")
    # Keep metric predicates and measure names in their original namespace.
    value = "1" if aggregate == "COUNT(*)" else aggregate[4:-1]
    key = quote_ident(edges[0]["left"])
    ctes.append(f"source_rows AS (SELECT s.{key} AS k0, {value} AS amount FROM {table} {predicate})")
    weights = ", ".join(f"COALESCE(d.m{i}, 0)" for i in range(n))
    return (f"WITH {', '.join(ctes)} SELECT {weights}, COUNT(*), SUM(a.amount), "
            f"(SELECT COUNT(*) FROM source_rows) FROM source_rows a LEFT JOIN step0 d ON a.k0 = d.path_key "
            f"GROUP BY {weights} LIMIT {MAX_GROUPS + 1}")


def _read(db, sql, hops):
    result = db.execute_bounded("ontology.path_impact", sql, MAX_GROUPS + 1, sql_dialect="duckdb")
    if result.error:
        raise Unmeasured("The warehouse could not run this path. Check key types, numeric measures and access.")
    if len(result.rows) > MAX_GROUPS:
        raise Unmeasured("Too many different match counts. Shorten the path.")
    buckets = []
    for row in result.rows:
        weights = [int(x) for x in row[:hops]]
        if any(x < 0 or x > 10**15 for x in weights) or any(a == 0 and b for a, b in zip(weights, weights[1:])):
            raise Unmeasured("The warehouse returned inconsistent match counts.")
        amount = None if row[-2] in (None, "NULL") else exact(Fraction(str(row[-2])))
        buckets.append([weights, int(row[-3]), amount])
    if result.rows and sum(b[1] for b in buckets) != int(result.rows[0][-1]):
        raise Unmeasured("Incomplete groups or incompatible key types. No snapshot was saved.")
    return sorted(buckets)


def _key_evidence(db, graph, edge):
    """Measure one directed equality over both backings, independent of path filters."""
    try:
        check = measure(db, graph, {
            "from_entity": edge["from"], "from_column": edge["left"],
            "to_entity": edge["to"], "to_column": edge["right"],
        })
    except Unmeasured as exc:
        return {"unavailable": str(exc)}
    except Exception as exc:
        from fastapi import HTTPException
        if isinstance(exc, HTTPException):
            raise
        tolerate(exc, "key diagnostics unavailable", counter="ontology.path_keys")
        return {"unavailable": "Could not measure these keys separately."}

    left = check["rows"] - check["nulls"]
    right = check["targets"] - check["target_nulls"]
    # Zero non-null keys cannot establish a one side. Return aggregates only.
    return {
        "cardinality": check["cardinality"] if left and right else None,
        "leftDistinct": str(left - check["duplicates"]),
        "rightDistinct": str(right - check["target_duplicates"]),
        "matched": str(left - check["orphans"]),
        **{k: str(check[k]) for k in ("rows", "targets", "nulls", "target_nulls", "orphans", "extra")},
    }


def summarize(buckets, depth, counting):
    """Recompute per-stage effects for the inner join and a source-grain semi join."""
    stages = []
    population = sum(b[1] for b in buckets)
    for i in range(-1, depth):
        matched = rows = multiple = peak = 0
        total = retained = Fraction(0)
        numeric = counting
        for weights, count, amount in buckets:
            copies = 1 if i == -1 else weights[i]
            if not copies:
                continue
            matched += count
            rows += count * copies
            peak = max(peak, copies)
            if copies > 1:
                multiple += count
            if amount is not None:
                numeric = True
                retained += Fraction(amount)
                total += Fraction(amount) * copies
        baseline = stages[0]["value"] if stages else None
        stages.append({"rows": str(rows), "dropped": str(population - matched), "extra": str(rows - matched),
                       "multiple": str(multiple), "peak": str(peak), "matched": str(matched),
                       "lost": exact(Fraction(baseline) - retained) if baseline is not None else None,
                       "repeated": exact(total - retained) if numeric else None,
                       "value": exact(total) if numeric else None, "once": exact(retained) if numeric else None})
    return stages


def _scope(connection, schema):
    from pramanyx.db.connection import result_cache_tenancy
    from pramanyx.semantic.answer_comparison import receipt_owner
    from pramanyx.workspace.context import current_workspace_id
    scope = source_fingerprint([receipt_owner(), current_workspace_id(), connection, schema, result_cache_tenancy()])
    # A connection-wide purge must cover every owner and policy revision.
    return scope + "." + hashlib.sha256(connection.encode()).hexdigest()


def _records(scope):
    from pramanyx.secretvault import decrypt_secret, is_encrypted

    store = "join_versions_" + scope
    for key, sealed in reversed(list(Ledger.default().kv_load_all(store).items())):
        try:
            record = json.loads(decrypt_secret(sealed)) if is_encrypted(sealed) else {}
            if record.get("scope") != scope:
                continue
            if source_fingerprint([scope, record["binding"], record["buckets"]]) == key:
                yield key, record
        except Exception as exc:
            tolerate(exc, "unreadable path snapshot", counter="ontology.path_snapshot")


def _saved_paths(scope, graph, start, metrics):
    """Show only recipes still selectable on this source. Values require a fresh read."""
    paths = {}
    for _, record in _records(scope):
        recipe = record.get("recipe")
        if not recipe or recipe["source"] != start or record["binding"] in paths:
            continue
        if record["schema"] != graph.schema_fingerprint:
            continue
        if recipe["metric"] and not any(m["id"] == recipe["metric"] for m in metrics):
            continue
        if recipe["column"] and not has_column(graph.entities[start], recipe["column"]):
            continue
        try:
            _path(graph, start, recipe["links"])
        except Unmeasured as exc:
            tolerate(exc, "saved path no longer matches the draft", counter="ontology.path_outdated")
            continue
        paths[record["binding"]] = recipe
    return list(paths.values())


def _history(scope, binding, buckets, version, spec, schema_fingerprint):
    from pramanyx.secretvault import encrypt_secret, is_encrypted

    operation, selected = spec["operation"], spec["version"]
    if operation == "save":
        if selected != version:
            raise Unmeasured("The source changed since the preview. Run the simulation again.")
        record = {"scope": scope, "binding": binding, "buckets": buckets, "schema": schema_fingerprint,
                  "recipe": {k: spec[k] for k in ("source", "links", "metric", "column")},
                  "captured": datetime.now(timezone.utc).isoformat()}
        sealed = encrypt_secret(json.dumps(record))
        if not is_encrypted(sealed):
            raise Unmeasured("Snapshot encryption is unavailable.")
        Ledger.default().kv_put_if_absent("join_versions_" + scope, version, sealed, max_entries=MAX_VERSIONS)
    compare = spec.get("compare_version") if operation == "replay" else ""
    versions, frozen, other = [], None, None
    for key, record in _records(scope):
        if record["binding"] == binding:
            versions.append({"id": key, "captured": record["captured"]})
            if compare and key == compare:
                other = record["buckets"]
            if operation != "preview" and key == selected:
                frozen = record["buckets"]
    if operation in ("replay", "save") and frozen is None:
        raise Unmeasured("This snapshot expired or your scope changed. Run a new simulation.")
    if compare and (compare == selected or other is None):
        raise Unmeasured("Select two distinct, accessible versions of this path.")
    return versions, frozen, other


def simulate(connection, schema, graph, spec):
    from pramanyx.db.connection import open_connection_for_with_schema
    from pramanyx.automations.schedules_view import metric_impact

    start = spec["source"]
    if not graph or start not in graph.entities:
        raise Unmeasured("Select an entity from the current ontology.")
    entity = graph.entities[start]
    metrics = list(_measurements(connection, schema, entity))
    if spec["operation"] == "options":
        prefix = (spec.get("additional_schema") or "") + "."
        targets = {k: {c: p.data_type for c, p in e.properties.items()}
                   for k, e in graph.entities.items() if k.startswith(prefix)}
        return {"metrics": metrics, "targets": targets, "paths": _saved_paths(_scope(connection, schema), graph, start, metrics)}
    edges = _path(graph, start, spec["links"])
    aggregate, predicate, schedules = "COUNT(*)", "", []
    metric = None
    if spec["metric"]:
        metric = next((m for m in metrics if m["id"] == spec["metric"]), None)
        if not metric:
            raise Unmeasured("The approved metric changed. Select the current definition.")
        aggregate, predicate = metric["aggregate"], metric["predicate"]
        schedules = [a["name"] for a in metric_impact(
            {"connection": connection, "metric": metric["name"], "schema": metric["dataset"]}, {})["items"]]
    elif spec["column"]:
        col = has_column(entity, spec["column"])
        dtype = entity.properties[col].data_type if col else ""
        if not re.match(r"^(?:U?(?:BIG|HUGE|SMALL|TINY|MEDIUM)?INT|NUMERIC|DECIMAL|FLOAT|DOUBLE|REAL|NUMBER|MONEY)", (dtype or "").upper()):
            raise Unmeasured("Choose a numeric source column.")
        aggregate = f"SUM({quote_ident(col)})"
    sql = _compile(graph, start, edges, aggregate, predicate)
    try:
        db = open_connection_for_with_schema(connection, schema)
        try:
            # Even replay requires a successful, freshly authorized warehouse read.
            scope = _scope(connection, schema)
            buckets = _read(db, sql, len(edges))
            dialect = db.dialect
            # At most four grouped probes, only on an explicit live preview.
            # They are never persisted or attributed to a historical snapshot.
            evidence = ([_key_evidence(db, graph, edge) for edge in edges]
                        if spec["operation"] == "preview" else [])
        finally:
            db.close()
    except Unmeasured:
        raise
    except Exception as exc:
        from fastapi import HTTPException
        if isinstance(exc, HTTPException):
            raise
        tolerate(exc, "warehouse unavailable during impact simulation", counter="ontology.path_connection")
        raise Unmeasured("Cannot read this warehouse. Check connection access and sign-in, then retry.") from exc
    binding = source_fingerprint([sql, dialect, edges, metric, graph.schema_fingerprint])
    version = source_fingerprint([scope, binding, buckets])
    versions, frozen, other = _history(scope, binding, buckets, version, spec, graph.schema_fingerprint)
    counting = aggregate == "COUNT(*)"
    stages = summarize(other if other is not None else buckets, len(edges), counting)
    snapshot = summarize(frozen, len(edges), counting) if frozen is not None else None
    if snapshot:
        for live, saved in zip(stages, snapshot):
            for field in ("value", "once"):
                live[field + "_delta"] = (
                    exact(Fraction(live[field]) - Fraction(saved[field]))
                    if live[field] is not None and saved[field] is not None else None
                )
    return {"engine": dialect, "version": version, "versions": versions, "edges": edges, "stages": stages,
            "evidence": evidence,
            "snapshot": snapshot, "compared": spec.get("compare_version") if other is not None else "",
            "groups": len(buckets), "aggregate": aggregate, "predicate": predicate, "schedules": schedules}
