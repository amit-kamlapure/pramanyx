"""Bounded replay of local grouped metric queries against projected, encrypted source rows."""
from __future__ import annotations

import json

from sqlglot import exp, parse_one
from sqlglot.optimizer.scope import traverse_scope

from pramanyx.db import metric_snapshot as snap
from pramanyx.ontology.release import ReleaseRefused
from pramanyx.semantic import metric_roles
from pramanyx.semantic.answer_comparison import MAX_GROUPS
from pramanyx.semantic.counterfactual import materialize


def _layout(sql):
    """Resolve only physical sources. Reject dynamic relations and unbounded replay constructs."""
    tree = parse_one(sql, read="duckdb")
    if (not isinstance(tree, exp.Select) or tree.find(exp.Anonymous, exp.Command, exp.Unnest,
                                                      exp.GenerateSeries, exp.Offset, exp.TableSample)
            or any(c.args.get("recursive") for c in tree.find_all(exp.With))):
        raise ReleaseRefused("This statement requires a different replay method.")
    sources = {}
    for scope in traverse_scope(tree):
        for alias, (_, table) in scope.selected_sources.items():
            if not isinstance(table, exp.Table):
                continue
            if not isinstance(table.this, exp.Identifier) or not all(snap._NAME.fullmatch(p.name) for p in table.parts):
                raise ReleaseRefused("Only ordinary tables support grouped protection.")
            name = ".".join(p.sql(dialect="duckdb") for p in table.parts)
            fields, tables = sources.setdefault(name, (set(), []))
            tables.append(table)
            fields.update(c.name.lower() for c in scope.columns if c.table == alias)
    if not sources or len(sources) > 4 or any(not cols for cols, _ in sources.values()):
        raise ReleaseRefused("Choose a grouped calculation over one to four explicit sources.")
    return tree, sources


def _authorized(connection, projection):
    from pramanyx.db.connection import security_pre
    return snap.permitted(connection, projection) and not security_pre(connection, "metrics.assurance", projection)


def _typed(rows, desc):
    if len(rows) > MAX_GROUPS:
        raise ReleaseRefused("More than 1,000 groups cannot be protected.")
    result = {}
    for row in rows:
        cells = [None if v is None else str(v) for v in row]
        key = json.dumps(cells[:-1], separators=(",", ":"))
        if key in result or len(key) > 512:
            raise ReleaseRefused("Group keys must be complete and unique.")
        result[key] = cells[-1]
    return {"types": [str(d[1]) for d in desc], "groups": result}


def capture(conn, plan, sink):
    """One DuckDB statement reads the original query and exact input projections on one snapshot."""
    _, layout = _layout(plan.sql)
    binding = plan.explain()
    connection = binding["connection_id"]
    if plan.counterpart:
        _, extra = _layout(plan.counterpart["sql"])
        if set(extra) != set(layout):
            raise ReleaseRefused("The alternative role needs a separate fixture.")
        for name, (cols, _) in extra.items():
            layout[name][0].update(cols)
    sources, reads = {}, []
    desc = conn.execute(f"SELECT * FROM ({plan.sql}) LIMIT 0").description
    if not snap._NUMBER.fullmatch(str(desc[-1][1])):
        raise ReleaseRefused("Protection requires a numeric measure.")
    for table, (columns, _) in sorted(layout.items()):
        if len(columns) > 32 or any(not snap._NAME.fullmatch(c) for c in columns):
            raise ReleaseRefused("The source projection is outside the supported width.")
        projection = "SELECT " + ", ".join(f'"{c}"' for c in sorted(columns)) + " FROM " + table
        if not _authorized(connection, projection):
            raise ReleaseRefused("This source projection cannot be retained.")
        fields = [(d[0], str(d[1])) for d in conn.execute(projection + " LIMIT 0").description]
        if any(not snap._NAME.fullmatch(k) or not (snap._NUMBER.fullmatch(t) or t == "VARCHAR") for k, t in fields):
            raise ReleaseRefused("A source column cannot be frozen losslessly.")
        bounded = f"({projection} LIMIT {snap.ROW_LIMIT + 1})"
        lengths = [f'coalesce(octet_length(encode("{k}")),0)' for k, t in fields if t == "VARCHAR"]
        size = "sum(" + "+".join(lengths) + ")" if lengths else "0"
        count, width = conn.execute(f"SELECT count(*), {size} FROM {bounded}").fetchone()
        if count > snap.ROW_LIMIT or (width or 0) > snap.BYTE_LIMIT:
            raise ReleaseRefused("The source exceeds the frozen fixture limit.")
        reads.append(f"(SELECT list(r) FROM {bounded} AS r)")
        sources[table] = {"projection": projection, "fields": fields}
    answers, *records = conn.execute(
        f"SELECT (SELECT list(a) FROM ({plan.sql}) AS a), " + ", ".join(reads)).fetchone()
    rows = [tuple(r[d[0]] for d in desc) for r in answers or []]
    if sum(len(r or []) for r in records) > snap.ROW_LIMIT:
        raise ReleaseRefused("More than 10,000 source rows cannot be protected.")
    for source, values in zip(sources.values(), records):
        source["rows"] = sorted(json.dumps([None if r[k] is None else str(r[k]) for k, _ in source["fields"]])
                                for r in values or [])
    fixture = {"connection": connection, "relations": sources, "expected": _typed(rows, desc)}
    if plan.counterpart:
        fixture["counterpart"] = plan.counterpart
    if len(json.dumps(fixture)) > snap.BYTE_LIMIT:
        raise ReleaseRefused("The grouped snapshot exceeds 2 MB.")
    sink.update(source=fixture, plan=binding["id"])
    return rows, desc


def authorized(src):
    return snap.local_only() and all(_authorized(src["connection"], r["projection"])
                                     for r in src["relations"].values())


def _evaluate(db, sql, sources):
    tree, layout = _layout(sql)
    if set(layout) != set(sources):
        raise ReleaseRefused("The protected tables changed. Review the source mapping.")
    for i, (name, src) in enumerate(sorted(sources.items())):
        fields, tables = layout[name]
        if fields - {k.lower() for k, _ in src["fields"]}:
            raise ReleaseRefused("A required column is outside the frozen fixture.")
        for t in tables:
            t.replace(exp.to_table(f"s{i}").as_(t.alias_or_name))
    # Remove the display limit only. No partially displayed answer can become a complete baseline.
    limits = list(tree.find_all(exp.Limit))
    if limits:
        if len(limits) != 1 or limits[0].parent is not tree.args["from_"].this.this:
            raise ReleaseRefused("A nested limit prevents complete verification.")
        limits[0].parent.set("limit", None)
    cur = db.execute(tree.limit(MAX_GROUPS + 1).sql(dialect="duckdb"))
    return _typed(cur.fetchall(), cur.description)


def _links(plan):
    return sorted({(l.get("relationship_id"), l["from"], l["to"], l["on"], l["cardinality"])
                  for l in plan["links"]})


def _meaning(node):
    """Compare business semantics independently of labels, physical rewrites and alias spelling."""
    return (node.get("metric"), node.get("unit"), node.get("additive"), node.get("calendar"),
            node.get("window"), node.get("contribution"), [_meaning(c) for c in node.get("inputs", [])])


def field_contract(graph, fixture):
    """Keep ontology types distinct from the SQL fixture's actual column types."""
    result = {}
    for table, source in fixture["relations"].items():
        bare = table.split(".")[-1].strip('"').lower()
        for entity in graph.entities.values():
            if any(t.lower().split(".")[-1] == bare for t in entity.source_tables):
                for name, _ in source["fields"]:
                    p = entity.properties.get(name)
                    if p:
                        result[f"{entity.id}.{name}"] = [p.data_type, p.unit, p.measure_grain, p.quantity_column]
    return result


def replay(case, metric, candidate, graph):
    import duckdb
    from pramanyx.actions.overlay import accepted_object_edits
    from pramanyx.ontology.store import load_latest_ontology
    from pramanyx.semantic.execution_plan import compile_plan
    from pramanyx.semantic.metrics import approved_dependency, home_schema

    plan, src = case["plan"], case["source"]
    conn, schema = case["connection"], case["schema"]
    if (src["connection"] != conn or snap.source_fingerprint(src) != case["version"].split(".")[0]
            or not authorized(src)):
        raise ReleaseRefused("The grouped fixture is no longer authorized.")
    if not metric or home_schema(metric) != plan["dataset"] or metric.unit != plan.get("unit"):
        raise ReleaseRefused("The metric scope or unit changed.")
    if graph is None:
        graph = load_latest_ontology(conn, None if schema == "*" else schema)
    if graph is None:
        raise ReleaseRefused("Required ontology unavailable.")

    if "group_fields" in case and case["group_fields"] != field_contract(graph, src):
        raise ReleaseRefused("A required field, unit or type changed. Review the grouped binding.")

    def resolve(ref):
        if candidate and candidate.name == ref:
            return candidate.model_copy(update={"status": "approved"})
        return approved_dependency(ref, conn, schema)

    cut = metric_roles.rebind(graph, plan)
    new = compile_plan(metric.model_copy(update={"status": "approved"}), conn, schema, graph, "duckdb",
                       overlay=accepted_object_edits(conn), resolve=resolve, **cut).semantic_plan.explain()
    if _links(plan) != _links(new) or metric_roles.contract(plan) != metric_roles.contract(new):
        raise ReleaseRefused("The executed relationship no longer matches the protected role.")
    if new["logical_plan"]["unit"] != plan["logical_plan"]["unit"]:
        raise ReleaseRefused("The calculated unit changed.")
    with duckdb.connect(config={"enable_external_access": False, "threads": 1, "memory_limit": "128MB"}) as db:
        for i, (_, source) in enumerate(sorted(src["relations"].items())):
            materialize(db, source, i)
        old = _evaluate(db, plan["sql"], src["relations"])
        if old != src["expected"]:
            raise ReleaseRefused("The original grouped answer was incomplete or could not be reproduced.")
        actual = _evaluate(db, new["sql"], src["relations"])
        alternative = src.get("counterpart")
        compared = {}
        if alternative:
            other_cut = metric_roles.rebind(graph, alternative)
            other = compile_plan(metric.model_copy(update={"status": "approved"}), conn, schema, graph, "duckdb",
                                 overlay=accepted_object_edits(conn), resolve=resolve, **other_cut).semantic_plan.explain()
            if _links(other) != _links(alternative) or metric_roles.contract(other) != metric_roles.contract(alternative):
                raise ReleaseRefused("The alternative relationship changed.")
            reference = _evaluate(db, alternative["sql"], src["relations"])
            revised = _evaluate(db, other["sql"], src["relations"])
            keys = sorted(set(old["groups"]) | set(reference["groups"]))
            compared = {"role": cut["by"][0], "alternative": other_cut["by"][0],
                        "alternative_changed": reference != revised,
                        "contrast": [{"key": json.loads(k), "chosen": old["groups"].get(k, "absent"),
                                      "other": reference["groups"].get(k, "absent")} for k in keys
                                     if old["groups"].get(k, "absent") != reference["groups"].get(k, "absent")][:2]}
    a, b = old["groups"], actual["groups"]
    changed = [k for k in sorted(set(a) | set(b)) if k not in a or k not in b or a[k] != b[k]]
    reason = ""
    if old["types"] != actual["types"]:
        reason = "The result types changed."
    elif changed:
        reason = "The grouped answer changed."
    elif compared.get("alternative_changed"):
        reason = "The alternative relationship answer changed."
    elif metric.status != "approved" or (candidate and candidate.status != "approved"):
        reason = "The approved definition would no longer be available."
    elif plan["measure"] != new["measure"] or _meaning(plan["logical_plan"]) != _meaning(new["logical_plan"]):
        reason = "The calculation or population changed despite matching values on this fixture."
    return {**compared, "actual": f"{len(b)} groups", "reason": reason, "changed_groups": len(changed),
            "examples": [{"key": json.loads(k), "before": a.get(k, "absent"), "after": b.get(k, "absent")}
                         for k in changed[:3]]}
