"""The answer path's governed metric read — the metric-views plan's M5 (`docs/METRIC_VIEWS_PLAN_2026-11-25.md` §4.5
item 4).

`query_metric` hands the model a governed metric grouped by dimensions, by a grain over a period, as the metric engine
compiles it (`semantic/metric_engine.py`): the platform's own figure, never a formula the model re-derives. Always
offered since 2026-11-30 — the engine is the core of how a governed metric is read, and `evals/metric_bar.py` measures
it. (Its forerunner, the object compiler offered as `query_objects`, was deleted on 2026-10-04 after it lost to the
model's own path, 10 of 16 against 16 of 16; a wrong engine answer is now a defect to fix, not a reason to switch it off.)
"""
from __future__ import annotations

from typing import Optional

from pramanyx.agent.tool_loop import ToolSpec

#: The most rows handed back to the model — the groups a metric-by-dimension answer reads.
ROWS_HANDED = 200

_PARAMS = {
    "type": "object",
    "properties": {
        "metric": {"type": "string", "description": "The governed metric's name, as the Semantic Layer keeps it"},
        "by": {"type": "array", "items": {"type": "string"},
               "description": "Dimensions to group by: the metric source's columns, or one a link reaches (`user.country`)"},
        "grain": {"type": "string", "enum": ["day", "week", "month", "quarter", "year"]},
        "start": {"type": "string", "description": "ISO date the period starts on (inclusive)"},
        "end": {"type": "string", "description": "ISO date the period ends before (exclusive)"},
        "filters": {"type": "array", "items": {"type": "object"},
                    "description": "Further conditions on top of the metric's own: {path, op, value} — op is one of "
                                   "=, !=, in, not_in, >, >=, <, <="},
    },
    "required": ["metric"],
}


def query_metric(connection_id: str, args: dict, *, schema_scope: Optional[str] = None, emit=None,
                 user_question: str = "") -> dict:
    """One governed metric, grouped and cut as asked — its rows, the statement it ran, its unit and the links it joined
    through — or why the engine does not compile it (the model then writes its own SQL, as it always could).

    With `emit` (a streaming turn), its result goes out in the same frames a `run_sql` result does — the statement, the
    columns, the rows and a receipt — so an answer that stands on it shows that table and that SQL, and is graded on
    them: without them, the turn's shown result was whatever query ran before (the bar's first run on theLook,
    2026-11-26, graded one such answer on a 2,000-row exploration)."""
    from pramanyx.routers.ontology import served_ontology_graph
    from pramanyx.semantic import metric_engine as E
    from pramanyx.semantic.metrics import ambiguous_dataset, approved_dependency, list_metrics
    from pramanyx.semantic.object_query import ObjectQueryRefused
    name = str(args.get("metric") or "").strip()
    matches = [m for m in list_metrics(connection_id=connection_id, schema_name=schema_scope) if m.name == name]
    if not matches:
        return {"refused": f"no metric named {name!r} on this connection"}
    if ambiguous_dataset(matches):
        return {"refused": f"Select a dataset for metric {name!r}"}
    m = matches[0]
    if m.status != "approved":
        return {"refused": f"metric {name!r} is not approved"}
    try:
        graph = served_ontology_graph(connection_id, schema_scope)
    except Exception as exc:  # noqa: BLE001 — an unbuilt ontology is said, and the model writes its own SQL
        return {"refused": f"this connection's ontology could not be read ({type(exc).__name__})"}
    if graph is None:
        return {"refused": "this connection has no ontology yet — write the SQL instead"}
    resolve = lambda ref: approved_dependency(ref, connection_id, schema_scope)  # noqa: E731
    try:
        with E.runner(connection_id, schema_scope, graph) as run:
            compiled, columns, rows = run(m, resolve=resolve, by=list(args.get("by") or []), grain=args.get("grain") or None,
                                          start=args.get("start") or None, end=args.get("end") or None,
                                          filters=list(args.get("filters") or []), limit=ROWS_HANDED)
    except (E.NotCompiled, ObjectQueryRefused) as e:
        return {"refused": f"the engine does not compile it: {e} — write the SQL instead"}
    except RuntimeError as e:
        return {"error": str(e)[:500]}
    unit, unit_why = E.unit_of(m, resolve)
    shown = [m.name if c == compiled.value else c for c in columns]
    if emit is not None:
        from types import SimpleNamespace

        from pramanyx.agent.converse_tools import surface_primitive_answer
        surface_primitive_answer(emit, connection_id, compiled.sql,
                                 SimpleNamespace(columns=shown, rows=rows[:ROWS_HANDED], row_count=len(rows), doors=[]),
                                 [], user_question=user_question, body="converse.query_metric")
    return {"metric": m.name, "label": m.label, "unit": unit, "unit_note": unit_why,
            "columns": shown, "rows": rows[:ROWS_HANDED],
            "sql": compiled.sql, "said": compiled.caveats,
            "joined_through": [f"{ln.get('link')} ({ln.get('cardinality')})" for ln in compiled.links]}


def metric_tools(connection_id: str, *, schema_scope: Optional[str] = None, emit=None,
                 user_question: str = "") -> list[ToolSpec]:
    """``[query_metric]`` — the metric engine, always on (2026-11-30): the core of how a governed metric is read."""
    return [ToolSpec(
        name="query_metric",
        description=(
            "Read a GOVERNED metric grouped by dimensions, by a period: the platform compiles it from the metric's "
            "approved definition — its measure, its filters, joins only through the ontology's links — so the figure is "
            "the one every page shows. Use it when a question is a defined metric by a dimension (\"revenue by "
            "country\", \"orders per month\"); add `filters` for the question's own conditions. If it is refused, write "
            "the SQL with run_sql."),
        parameters=_PARAMS,
        run=lambda a: query_metric(connection_id, a, schema_scope=schema_scope, emit=emit, user_question=user_question),
    )]

