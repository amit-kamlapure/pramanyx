"""One-click reads from the current canvas. No generated SQL or caller-supplied expressions."""
from __future__ import annotations

import hashlib
import json

from fastapi import HTTPException

from pramanyx.canvas.scope import ExecutionScope
from pramanyx.db.doors import held_to
from pramanyx.ontology.derived import rule_filters
from pramanyx.ontology.platform_objects import is_platform
from pramanyx.semantic.execution_plan import definition_digest
from pramanyx.semantic.metrics import list_metrics


def canvas_metric_choices(canvas):
    if len(canvas.scopes) != 1:
        return
    source = canvas.scopes[0]
    scope = ExecutionScope(connection_id=source.connection_id, canvas_id=canvas.id,
                           canvas_name=canvas.name, declared_schema=source.schema_name, tables=tuple(source.tables))
    schema = scope.eff_schema
    conn = scope.connection_id
    if not schema:
        # Never pick whichever sibling ontology happened to be built last.
        from pramanyx.routers._shared import schemas_of_connection
        available = schemas_of_connection(conn)
        if len(available) != 1:
            return
        schema = available[0]

    def allowed(names):
        def qualified(name):
            clean = str(name).strip().replace('"', '').replace('`', '').casefold()
            return clean if "." in clean else f"{schema.casefold()}.{clean}"
        chosen = {qualified(t) for t in source.tables}
        return bool(names) and all(qualified(n).startswith(schema.casefold() + ".")
                                   and (not chosen or qualified(n) in chosen) for n in names)

    def option(kind, key, label, tables, fingerprint):
        # A selection pins the scope and definition. Rebuild the offers on click.
        raw = json.dumps([canvas.id, source.model_dump(), schema, kind, key, fingerprint], sort_keys=True)
        return {"id": hashlib.sha256(raw.encode()).hexdigest(), "kind": kind, "label": label,
                "tables": tables, "schema": schema}

    from pramanyx.routers.ontology import served_ontology_graph
    try:
        graph = served_ontology_graph(conn, schema)
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        graph = None
    if graph:
        for key, rule in (graph.rules or {}).items():
            entity = graph.entities.get(rule.entity)
            if not rule.verified or not entity or is_platform(entity) or not allowed(entity.source_tables):
                continue
            conditions = list(rule_filters(rule))
            if not conditions or any("." in str(c.get("path")) or c.get("value_path") for c in conditions):
                continue
            item = option("rule", key, rule.display_name or key, entity.source_tables,
                          [graph.schema_fingerprint, rule.model_dump(mode="json")])
            yield item, scope, (graph, entity, conditions)
    for metric in list_metrics(connection_id=conn, schema_name=schema):
        if metric.status != "approved" or not allowed(metric.tables or ([metric.source] if metric.source else [])):
            continue
        item = option("metric", metric.name, metric.label or metric.name,
                      metric.tables or [metric.source], definition_digest(metric))
        yield item, scope, metric


def choices(canvas):
    return [item for item, _, _ in canvas_metric_choices(canvas)]


def read(canvas, choice_id):
    for item, scope, definition in canvas_metric_choices(canvas):
        if item["id"] == choice_id:
            with held_to(scope.held()):
                if item["kind"] == "rule":
                    return _count(scope, *definition)
                return _metric(canvas.id, scope.connection_id, item["schema"], definition)
    raise HTTPException(409, "The canvas or definition changed. Refresh and select again.")


def _metric(canvas_id, conn, schema, metric):
    from pramanyx.routers.metrics import canvas_metric_result
    from pramanyx.semantic.answer_comparison import record_metric
    snapshot = {}
    result = canvas_metric_result(conn, schema, metric.name, snapshot)
    plan = result.get("semantic_plan") or {}
    if plan.get("definition_digest") != definition_digest(metric):
        raise HTTPException(409, "Could not confirm the approved definition. Refresh and retry.")
    rows = result.get("rows") or []
    if len(rows) != 1 or len(rows[0]) != 1:
        raise HTTPException(422, "This metric requires a breakdown. Open it in the Semantic Layer.")
    answer = record_metric(result, "canvas", snapshot, canvas_id=canvas_id)
    return {"value": rows[0][0], "why": plan["why"], "sql": plan["sql"], "unit": result.get("unit"),
            "caveats": result.get("caveats") or [], "receipt": answer.get("receipt_id")}


def _count(scope, graph, entity, conditions):
    from pramanyx.actions.overlay import accepted_object_edits
    from pramanyx.semantic.object_query import compile_object_query, ObjectQueryRefused
    from pramanyx.sql.executor import execute_guarded
    db = scope.open()
    try:
        compiled = compile_object_query({
            "object_type": entity.api_name,
            "measures": [{"name": "objects", "agg": "count"},
                         {"name": "admitted", "agg": "count", "where": conditions}],
        }, graph, dialect=db.dialect, overlay=accepted_object_edits(scope.connection_id))
        if compiled.cross_source is not None:
            raise HTTPException(422, "A rule count must stay within this connection.")
        # Normal reader execution, with the same canvas hold as a question.
        result = execute_guarded(db, compiled.sql, query_id="canvas.rule_count")
        if result.error or not result.rows:
            raise HTTPException(422, "Could not count these objects in this canvas.")
        counts = dict(zip(result.columns, result.rows[0]))
        if any(not str(counts.get(key)).isdecimal() for key in ("admitted", "objects")):
            raise HTTPException(422, "A count is unavailable under the current access policy.")
        return {"value": int(counts["admitted"]), "total": int(counts["objects"]),
                "conditions": conditions, "sql": compiled.sql, "why": entity.display_name or entity.id}
    except ObjectQueryRefused as exc:
        raise HTTPException(422, exc.reason) from exc
    finally:
        db.close()
