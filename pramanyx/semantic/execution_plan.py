"""Bind a governed read before executing it. A plan identifies a calculation, never cached rows."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, replace

from pramanyx.semantic.metrics import home_schema, value_query


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _digest(value):
    return hashlib.sha256(_json(value).encode()).hexdigest()


@dataclass(frozen=True)
class MetricPlan:
    sql: str
    _binding: str
    snapshot: dict | None = field(default=None, compare=False, repr=False)
    counterpart: dict | None = field(default=None, compare=False, repr=False)

    def explain(self) -> dict:
        return json.loads(self._binding)

    def resolved(self, names) -> MetricPlan:
        """Seal the winner into the receipt without disclosing alternative names or examples."""
        if not names.preferred:
            return self
        plan = self.explain()
        if plan["metric"] not in names.preferred:
            return self
        prior, why = plan.pop("id"), plan.pop("why")
        plan["resolution"] = {
            "metric": plan["metric"], "version": plan["version"], "connection": plan["connection_id"],
            "schema": plan["schema"], "reason": "approved_name_over_synonym",
        }
        plan["id"] = _digest(plan)
        plan["why"] = why.removesuffix(f"plan {prior[:12]}") + f"approved name takes precedence over synonyms · plan {plan['id'][:12]}"
        # A scalar read can already have captured an input under the pre-resolution
        # id. Only carry it across this metadata-only change if it matched exactly.
        snapshot = self.snapshot
        if snapshot and snapshot.get("plan") == prior:
            snapshot = {**snapshot, "plan": plan["id"]}
        return replace(self, _binding=_json(plan), snapshot=snapshot)

    def matches(self, result) -> bool:
        from pramanyx.sql.user_errors import without_stamp
        actual = getattr(result, "sql", None)
        return bool(actual) and without_stamp(actual).strip().rstrip(";") == self.sql

    def receipt(self) -> dict:
        plan = self.explain()
        return {"guard": "semantic_plan", "action": "passed", "detail": plan["why"], "semantic_plan": plan}


def matches_receipt(plan, payload, connection):
    """Verify the stored binding and statement, independent of the current definition."""
    from pramanyx.sql.user_errors import without_stamp

    if (not isinstance(plan, dict) or plan.get("format_version") != 1
            or not plan.get("definition_digest") or plan.get("connection_id") != connection
            or not isinstance(payload.get("sql"), str) or not plan.get("sql")
            or payload.get("answer_policy") != plan.get("policy")):
        return False
    binding = {k: v for k, v in plan.items() if k not in ("id", "why")}
    return (plan.get("id") == _digest(binding)
            and without_stamp(payload["sql"]).strip().rstrip(";") == plan["sql"])


def definition_digest(m):
    return _digest(m.model_dump(mode="json"))


def _revision(m):
    return {"metric": m.name, "version": m.version, "owner_scope": m.connection,
            "dataset": home_schema(m), "definition_digest": definition_digest(m)}


def bind(metric, connection_id, schema, *, sql=None, graph=None, links=None, dependencies=(), dialect="duckdb", logical=None,
         selected_paths=None, **cut):
    """Capture immutable evidence from the selected definition and the exact statement to submit."""
    from pramanyx.db.connection import result_cache_tenancy
    from pramanyx.semantic.metric_structure import split
    if metric.status != "approved":
        raise ValueError(f"Metric {metric.name!r} is not approved")
    statement = (sql if sql is not None else value_query(metric)).strip().rstrip(";")
    if not statement:
        raise ValueError("An approved metric needs an executable statement")
    scope = schema or getattr(graph, "schema_name", None) or home_schema(metric)
    parts, _ = split(metric, dialect)
    measure = metric.measure or (parts or {}).get("measure")
    filters = (parts or {}).get("filters", metric.filters or [])
    axes = list(cut.get("by") or [])
    if cut.get("grain"):
        axes.append(str(cut["grain"]))
    binding = {
        "format_version": 1, "connection_id": connection_id, "schema": scope,
        **_revision(metric), "label": metric.label, "unit": metric.unit, "sql": statement,
        # Approval activates this revision immediately (governance.apply_transition).
        # Legacy approvals without a timestamp have no inferred effective date.
        "effective_from": getattr(metric, "approved_at", None),
        "aggregation_grain": " · ".join(axes) or "Whole selection",
        "measure": measure, "filters": list(filters), "tables": list(metric.tables or []),
        "dialect": dialect, "time_column": metric.time_column,
        "dependencies": [_revision(m) for m in sorted(dependencies, key=lambda m: m.name)],
        "links": links or [], "cut": {k: v for k, v in cut.items() if v not in (None, [], {}, "")},
        "ontology": getattr(graph, "schema_fingerprint", None), "policy": result_cache_tenancy(),
        "data": "live",
        "reproduction": "Live read. Only the plan can be reproduced without a retained source snapshot.",
        "model_scope": {"connection": connection_id, "schema": scope, "dataset": home_schema(metric)},
        "selected_paths": selected_paths or [],
        "filter_scope": {"mandatory": list(filters), "requested": cut.get("filters") or []},
    }
    if logical:
        binding["logical_plan"] = logical
    binding["id"] = _digest(binding)
    dataset = scope if scope != "*" else "connection default"
    details = [metric.label or metric.name, dataset, f"approved v{metric.version}", metric.unit]
    if cut.get("by"):
        details.append("by " + ", ".join(cut["by"]))
    if cut.get("grain"):
        details.append(str(cut["grain"]))
    if cut.get("start") or cut.get("end"):
        details.append(f"{cut.get('start') or 'start'} to {cut.get('end') or 'now'} (exclusive)")
    if measure and len(measure) <= 100:
        details.append(measure)
    if filters:
        details.append("where " + " and ".join(map(str, filters)))
    binding["why"] = " · ".join(d for d in [*details, "live data", f"plan {binding['id'][:12]}"] if d)
    return MetricPlan(statement, _json(binding))


def statement_plan(metric, connection_id, schema, dialect, *, start=None, end=None, as_of=None):
    """Bind a current or period value without requiring a dimensional ontology."""
    from datetime import date

    from pramanyx.kernel.clock import person_clock, today_for
    from pramanyx.semantic import metric_time as mt
    if not start and not end:
        return bind(metric, connection_id, schema, dialect=dialect)
    if not start or not end:
        raise ValueError("A whole statement requires both a start and an exclusive end date")
    first, stop = date.fromisoformat(start), date.fromisoformat(end)
    if stop <= first:
        raise ValueError("End date must follow start date")
    day = date.fromisoformat(as_of) if as_of else today_for(person_clock())
    cut, reason = mt.measure_sql(metric, [mt.Window("current", first, stop, as_of=day)], dialect=dialect)
    if not cut:
        raise ValueError(reason or "This metric cannot be measured over a period")
    import sqlglot
    from sqlglot import exp
    query = exp.select(exp.alias_(exp.column("_v"), metric.name)).from_(
        exp.Subquery(this=sqlglot.parse_one(cut, read=dialect), alias=exp.TableAlias(this=exp.to_identifier("governed"))))
    return bind(metric, connection_id, schema, dialect=dialect, sql=query.sql(dialect=dialect),
                start=start, end=end, as_of=day.isoformat())


def compile_plan(metric, connection_id, schema, graph, dialect, *, overlay, resolve, **cut):
    """Use one dependency per name throughout compilation, including nested MEASURE references."""
    import sqlglot
    from sqlglot import exp

    from pramanyx.semantic import metric_engine as engine
    dependencies = {}

    def lookup(name):
        if name not in dependencies:
            child = resolve(name) if resolve else None
            if child is None or child.status != "approved":
                raise engine.NotCompiled(f"Missing or unapproved metric dependency {name!r}")
            dependencies[name] = child
        return dependencies[name]

    from pramanyx.semantic.metric_roles import selected
    compiled = engine.compile_metric(metric, graph, dialect=dialect, resolve=lookup, overlay=overlay, **cut)
    paths = selected(metric, graph, lookup, compiled.bound_request)
    columns = [exp.alias_(exp.column(c), metric.name) if c == compiled.value else exp.column(c)
               for c in compiled.columns]
    projection = exp.select(*columns)
    window = cut.get("window") or {}
    simple_window = (window.get("kind") in ("offset", "trailing", "cumulative")
                     and window.get("missing", "omit") == "omit")
    if dialect == "duckdb" and (not window or simple_window) and compiled.logical.get("strategy") != "align":
        # Object-query rendering already parsed the child. Simple windows add only
        # compiler-owned framing and quoted identifiers. Render just the new projection.
        statement = f"{projection.sql(dialect=dialect)} FROM ({compiled.sql}) AS governed"
    else:
        query = projection.from_(exp.Subquery(this=sqlglot.parse_one(compiled.sql, read=dialect),
                                             alias=exp.TableAlias(this=exp.to_identifier("governed"))))
        statement = query.sql(dialect=dialect)
    plan = bind(metric, connection_id, schema, dialect=dialect, sql=statement, graph=graph,
                links=compiled.links, dependencies=dependencies.values(), logical=compiled.logical, selected_paths=paths, **cut)
    compiled.sql = plan.sql
    compiled.columns = [metric.name if c == compiled.value else c for c in compiled.columns]
    compiled.value = metric.name
    compiled.semantic_plan = plan
    return compiled


class MetricOntologyUnavailable(ValueError):
    """A governed calculation cannot proceed without its scoped ontology."""


def read_scalar(metric, connection_id, schema):
    """Use the interactive ontology compiler for structured scheduled answers."""
    from pramanyx.semantic.metric_structure import structured
    if metric.status != "approved":
        raise ValueError("This metric needs approval.")
    if not structured(metric):
        return read_statement(metric, connection_id, schema)
    from fastapi import HTTPException
    from pramanyx.routers.ontology import served_ontology_graph
    from pramanyx.semantic.metric_engine import runner
    from pramanyx.semantic.metrics import approved_dependency

    scope = None if schema == "*" else schema
    try:
        graph = served_ontology_graph(connection_id, scope)
    except HTTPException as exc:
        raise ValueError("The metric ontology is unavailable for this schedule.") from exc
    if graph is None:
        raise MetricOntologyUnavailable("This measure needs an ontology for the selected data.")

    def resolve(ref):
        return approved_dependency(ref, connection_id, scope)

    snapshot = {}
    with runner(connection_id, scope, graph, snapshot=snapshot) as run:
        compiled, _, rows = run(metric, resolve=resolve, by=[], filters=[], limit=1000)
    plan = compiled.semantic_plan
    if not plan or plan.explain()["definition_digest"] != definition_digest(metric):
        raise ValueError("Scheduled metric could not be verified.")
    return replace(plan, snapshot=snapshot), rows


def read_statement(metric, connection_id, schema, **period):
    """Bind and run on the same scoped connection, including for a whole-statement period."""
    from pramanyx.db.connection import open_connection_for, open_connection_for_with_schema
    db = (open_connection_for_with_schema(connection_id, schema) if schema and schema != "*"
          else open_connection_for(connection_id))
    try:
        plan = statement_plan(metric, connection_id, schema, db.dialect, **period)
        from pramanyx.semantic.metric_snapshot import pin
        with pin(plan) as snapshot:
            rows = run_statement(plan, db)
        return replace(plan, snapshot=snapshot), rows
    finally:
        db.close()


def run_statement(plan: MetricPlan, db):
    """Execute on the caller's scoped connection with the usual SQL guards."""
    from pramanyx.sql.executor import execute_guarded
    result = execute_guarded(db, plan.sql, query_id="metrics.statement")
    if result.error:
        raise RuntimeError(result.error)
    if not plan.matches(result):
        raise RuntimeError("The executed SQL changed. Review the metric before using this result.")
    rows = list(result.rows or [])
    if len(rows) > 1 or (rows and len(rows[0]) != 1):
        raise RuntimeError("A current metric value must have one column and at most one row")
    return [[None if row[0] == "NULL" else row[0]] for row in rows]
