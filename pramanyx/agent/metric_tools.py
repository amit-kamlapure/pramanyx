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
ROWS_HANDED = 1000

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
    from pramanyx.custom_agents.context import current_agent, excluded_measure
    from pramanyx.metastore import scoped_to_workspace
    if not scoped_to_workspace([{"connection_id": connection_id}]):
        return {"refused": "This connection is unavailable in this workspace."}
    name = str(args.get("metric") or "").strip()
    matches = [m for m in list_metrics(connection_id=connection_id, schema_name=schema_scope) if m.name == name]
    if not matches:
        return {"refused": f"no metric named {name!r} on this connection"}
    if ambiguous_dataset(matches):
        return {"refused": f"Select a dataset for metric {name!r}"}
    m = matches[0]
    agent = current_agent()
    if agent and excluded_measure(agent.instructions, m):
        return {"refused": "This measure is excluded by the selected agent. Do not reconstruct it using SQL."}
    if m.status != "approved":
        return {"refused": f"metric {name!r} is not approved"}
    from pramanyx.semantic.metric_structure import structured
    if not structured(m) and not any(args.get(k) for k in ("by", "grain", "filters", "window")):
        from pramanyx.semantic.execution_plan import read_statement
        try:
            plan, rows = read_statement(m, connection_id, schema_scope, start=args.get("start"), end=args.get("end"))
        except (RuntimeError, ValueError, KeyError) as exc:
            return {"refused": str(exc)}
        compiled = E.Compiled(sql=plan.sql, columns=[name], value=name, semantic_plan=plan)
        return _answer(m, compiled, [name], rows, connection_id, emit, user_question, None)
    try:
        graph = served_ontology_graph(connection_id, schema_scope)
    except Exception as exc:  # noqa: BLE001 — an unbuilt ontology is said, and the model writes its own SQL
        return {"refused": f"this connection's ontology could not be read ({type(exc).__name__})"}
    if graph is None:
        return {"refused": "This dataset needs an ontology to group the metric."}
    resolve = lambda ref: approved_dependency(ref, connection_id, schema_scope)  # noqa: E731
    try:
        with E.runner(connection_id, schema_scope, graph, snapshot={}) as run:
            compiled, columns, rows = run(m, resolve=resolve, by=list(args.get("by") or []), grain=args.get("grain") or None,
                                          start=args.get("start") or None, end=args.get("end") or None,
                                          filters=list(args.get("filters") or []), limit=ROWS_HANDED)
    except E.AmbiguousRole as e:
        return {"refused": str(e), "clarify_relationship": True}
    except (E.NotCompiled, ObjectQueryRefused) as e:
        return {"refused": f"The metric cannot be calculated as requested. {e}"}
    except RuntimeError as e:
        return {"error": str(e)[:500]}
    return _answer(m, compiled, columns, rows, connection_id, emit, user_question, resolve)


def _answer(m, compiled, columns, rows, connection_id, emit, user_question, resolve):
    from pramanyx.semantic import metric_engine as E
    plan = compiled.semantic_plan
    unit, unit_why = E.unit_of(m, resolve)
    shown = [m.name if c == compiled.value else c for c in columns]
    if emit is not None:
        from types import SimpleNamespace

        from pramanyx.agent.converse_tools import surface_primitive_answer
        surface_primitive_answer(emit, connection_id, compiled.sql,
                                 SimpleNamespace(columns=shown, rows=rows[:ROWS_HANDED], row_count=len(rows), doors=[]),
                                 [plan.receipt()] if plan else [], user_question=user_question, body="converse.query_metric",
                                 source_snapshot=plan.snapshot if plan else None)
    answer = {"metric": m.name, "label": m.label, "unit": unit, "unit_note": unit_why,
            "columns": shown, "rows": rows[:ROWS_HANDED],
            "sql": compiled.sql, "said": compiled.caveats,
            **({"semantic_plan": plan.explain()} if plan else {}),
            "joined_through": [f"{ln.get('link')} ({ln.get('cardinality')})" for ln in compiled.links]}
    if plan and emit is None:
        from pramanyx.semantic.answer_comparison import record_metric
        return record_metric(answer, "agent", plan.snapshot)
    return answer


def metric_tools(connection_id: str, *, schema_scope: Optional[str] = None, emit=None,
                 user_question: str = "") -> list[ToolSpec]:
    """``[query_metric]`` — the metric engine, always on (2026-11-30): the core of how a governed metric is read."""
    return [ToolSpec(
        name="query_metric",
        description=(
            "Read an approved metric as one figure, by dimension or over a period. Explain it with the returned "
            "metric plan. Use filters for additional conditions. If refused, explain the refusal. "
            "Never present a separate SQL calculation as an approved metric."),
        parameters=_PARAMS,
        run=lambda a: query_metric(connection_id, a, schema_scope=schema_scope, emit=emit, user_question=user_question),
    )]

