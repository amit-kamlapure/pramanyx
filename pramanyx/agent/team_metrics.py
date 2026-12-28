"""Coworker specialists select an approved scalar and, optionally, one numeric cut."""

from __future__ import annotations

import logging
import math
import re
import sys
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

import sqlglot
from sqlglot import exp
from fastapi import HTTPException

from pramanyx.custom_agents.context import current_agent, excluded_measure
from pramanyx.db.admission import governed_read
from pramanyx.db.connection import result_cache_tenancy
from pramanyx.db.metric_snapshot import source_fingerprint
from pramanyx.db.registry import get_connection_org, list_connections
from pramanyx.govern.retrieval_trim import caller_clearances
from pramanyx.govern.tags import check
from pramanyx.metastore import accessible_catalog_ids
from pramanyx.metastore.models import (
    catalog_securable,
    schema_securable,
    table_securable,
)
from pramanyx.ontology.models import OntologyGraph
from pramanyx.ontology.security import masked
from pramanyx.ontology.visibility import is_table_off
from pramanyx.org.context import current_actor, current_org_id, current_user_id
from pramanyx.rbac.principal_grant import outside
from pramanyx.security.authz import require_identity_enabled
from pramanyx.security.pii import kind_by_name
from pramanyx.security.sandbox import get_budget
from pramanyx.semantic import metric_engine as engine
from pramanyx.semantic.answer_comparison import receipt_owner
from pramanyx.semantic.execution_plan import (
    definition_digest,
    matches_receipt,
    read_statement,
)
from pramanyx.semantic.metric_statement import statement_tables
from pramanyx.semantic.metric_structure import measure_refs, structured
from pramanyx.semantic.metrics import (
    ALL_DATASETS,
    MetricDefinition,
    approved_dependency,
    home_schema,
    list_metrics,
    scheduled_dataset,
)
from pramanyx.workspace.context import current_workspace_id

_NUMERIC = re.compile(
    r"(?:U?(?:TINY|SMALL|MEDIUM|BIG|HUGE)?INT(?:EGER|2|4|8|16|32|64|128)?|"
    r"FLOAT(?:4|8|32|64)?|REAL|DOUBLE(?: PRECISION)?|(?:BIG)?(?:DECIMAL|NUMERIC)|NUMBER)"
    r"(?:\s*\(\s*\d+(?:\s*,\s*\d+)?\s*\))?",
    re.I,
)


def _access(connection: str) -> tuple[dict, str]:
    org, workspace, user = current_org_id(), current_workspace_id(), current_user_id()
    if not current_actor() or (
        require_identity_enabled() and (not user.strip() or user == "anonymous")
    ):
        raise HTTPException(
            403, "A verified identity is required to read team metrics."
        )
    allowed = accessible_catalog_ids(workspace)
    agent = current_agent()
    if (
        type(connection) is not str
        or not connection.strip()
        or not workspace
        or not allowed
        or connection not in allowed
        or (
            agent
            and (
                (agent.connection_id and agent.connection_id != connection)
                or (agent.workspace_id and agent.workspace_id != workspace)
                or (agent.owner and agent.owner != org)
            )
        )
    ):
        raise HTTPException(404, "Connection unavailable in this workspace.")
    rows = [c for c in list_connections(org_id=org) if c["id"] == connection]
    clearances = caller_clearances()
    if (
        len(rows) != 1
        or get_connection_org(connection) not in (None, org)
        or not check(catalog_securable(connection), clearances).allowed
    ):
        raise HTTPException(404, "Connection unavailable in this workspace.")
    policy = result_cache_tenancy()
    if (policy or "").startswith("rp-blocked:") or (
        require_identity_enabled() and not policy
    ):
        raise HTTPException(403, "Cannot verify the current data policy.")
    row = rows[0]
    scope = source_fingerprint(
        [
            org,
            workspace,
            user,
            receipt_owner(),
            policy,
            sorted(clearances),
            connection,
            row["conn_type"],
            row.get("schema_name"),
            agent.id if agent else None,
        ]
    )
    return row, scope


def connection_name(connection: str) -> str:
    row, _ = _access(connection)
    return row.get("name") or connection


def _visible(connection, schema, tables):
    clearances = caller_clearances()
    for table in tables:
        parts = [p.strip('"`[] ') for p in table.split(".")]
        dataset = parts[-2] if len(parts) > 1 else schema or ""
        if (
            is_table_off(connection, dataset, parts[-1])
            or not check(schema_securable(connection, dataset), clearances).allowed
            or not check(
                table_securable(connection, dataset, parts[-1]), clearances
            ).allowed
        ):
            return False
    return True


def _fields(entity) -> list[str]:
    # Only direct, readable numeric properties. A link path would change the population.
    return sorted(
        name
        for name, prop in entity.properties.items()
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name)
        and _NUMERIC.fullmatch(prop.data_type.strip())
        and not (
            prop.is_primary_key
            or prop.is_foreign_key
            or prop.is_derived
            or prop.semantic_type == "identifier"
            or masked(entity, name)
        )
    )


def _match_fields(entity, dimensions):
    """Only direct, non-sensitive categories with lossless group keys."""
    families = {
        "text": r"(?:(?:N?VAR)?CHAR(?:ACTER)?(?: VARYING)?|TEXT|STRING)(?:\s*\(\d+\))?",
        "integer": r"U?(?:TINY|SMALL|MEDIUM|BIG|HUGE)?INT(?:EGER|2|4|8|16|32|64|128)?",
        "date": r"DATE",
        "boolean": r"BOOL(?:EAN)?",
    }
    keys = {entity.identity_key}
    if entity.backing:
        keys.update(entity.backing.key_columns or [])
        keys.add(entity.backing.primary_key)
    fields = {}
    for name in dimensions:
        prop = entity.properties[name]
        if (
            name in keys
            or name in entity.sensitive
            or kind_by_name(name)
            or prop.semantic_type.casefold() in {"identifier", "measure"}
        ):
            continue
        for family, pattern in families.items():
            if re.fullmatch(pattern, prop.data_type.strip(), re.I):
                fields[name] = family
                break
    return fields


def _dependencies(metric, connection, schema) -> dict[str, MetricDefinition] | None:
    """Resolve each reference once, so approval, revision and execution use the same definitions."""
    agent = current_agent()
    resolved = {}

    def visit(parent, ancestors):
        for ref in measure_refs(parent.measure):
            if ref in ancestors:
                return False
            if ref in resolved:
                continue
            child = approved_dependency(ref, connection, schema)
            if (
                not child
                or not structured(child)
                or child.window
                or (agent and excluded_measure(agent.instructions, child))
                or not visit(child, ancestors | {ref})
            ):
                return False
            resolved[ref] = child
        return True

    return resolved if visit(metric, {metric.name}) else None


@dataclass
class _Choice:
    entry: dict
    metric: MetricDefinition
    schema: str | None
    graph: OntologyGraph | None
    dependencies: dict[str, MetricDefinition]


def _summable(metric: MetricDefinition) -> bool:
    """Only a declared total or a simple additive aggregate can reconcile."""
    if metric.additivity:
        return metric.additivity.lower() == "additive"
    if not structured(metric) or measure_refs(metric.measure):
        return False
    try:
        node = sqlglot.parse_one(metric.measure)
    except sqlglot.errors.SqlglotError:
        return False
    return isinstance(node, (exp.Count, exp.Sum)) and not node.find(exp.Distinct)


def _unambiguous_metric(group: list[MetricDefinition]) -> MetricDefinition | None:
    """Resolve an explicit dataset registration alongside its legacy SQL-inferred copy.

    The explicit version can add stewardship metadata, never change computation,
    drop restrictions or disambiguate conflicting approvals. All other collisions
    stay unavailable. The selected definition still goes through normal access,
    compilation, revision and execution checks.
    """
    if len(group) == 1:
        return group[0]
    if len(group) != 2:
        return None
    legacy, named = sorted(group, key=lambda m: bool(m.schema_name))
    if legacy.schema_name or not named.schema_name or home_schema(legacy) == ALL_DATASETS:
        return None
    if home_schema(legacy) != named.schema_name or named.status != "approved":
        return None
    old, new = legacy.model_dump(), named.model_dump()
    additions = {
        "target_period", "target_direction", "target_value", "warning_threshold",
        "critical_threshold", "benchmark_source", "freshness_check_sql", "freshness_sla",
        "quality_tests", "wrong_usage_examples",
    }
    for field, value in old.items():
        if field in {"schema_name", "owner"} or value == new[field]:
            continue
        if field not in additions or value not in (None, [], ""):
            return None
    return named


def _choices(connection: str, selected: str | None = None) -> Iterator[_Choice]:
    """Resolve IDs only against the live scoped registry. Keep graph and dependencies local to this call."""
    from pramanyx.routers.ontology import served_ontology_graph

    row, scope = _access(connection)
    agent = current_agent()
    requested = (agent.schema_scope or None) if agent else None
    metrics = list_metrics(connection_id=connection, schema_name=requested)
    graphs = {}

    def identifier(m):
        home = home_schema(m)
        key = m.name if home == ALL_DATASETS else f"{home}.{m.name}"
        return (
            key
            if re.fullmatch(r"[\w.-]+", key)
            else "m_" + source_fingerprint([home, m.name])
        )

    candidates = defaultdict(list)
    for metric in metrics:
        candidates[identifier(metric).casefold()].append(metric)
    for group in candidates.values():
        metric = _unambiguous_metric(group)
        if metric is None:
            continue
        key = identifier(metric)
        if selected is not None and key != selected:
            continue
        if (
            not metric.name.strip()
            or metric.status != "approved"
            or metric.window
            or (agent and excluded_measure(agent.instructions, metric))
        ):
            continue
        home = home_schema(metric)
        schema = requested if home == ALL_DATASETS else home
        if schema == ALL_DATASETS:
            schema = None
        try:
            schema = scheduled_dataset(schema)
        except ValueError:
            logging.getLogger(__name__).debug("Skipping metric outside the schedulable datasets")
            continue
        graph, fields, dependencies, entities = None, [], {}, []
        dimensions = []
        if structured(metric):
            if schema not in graphs:
                graphs[schema] = served_ontology_graph(connection, schema)
            graph = graphs[schema]
            if (
                not graph
                or graph.connection_id != connection
                or (
                    schema
                    and graph.schema_name
                    and graph.schema_name != "default"
                    and graph.schema_name.casefold() != schema.casefold()
                )
            ):
                continue
            dependencies = _dependencies(metric, connection, schema)
            if dependencies is None:
                continue
            try:
                entities = [
                    engine.entity_of(m, graph)
                    for m in [metric, *dependencies.values()]
                    if not measure_refs(m.measure)
                ]
            except engine.NotCompiled:
                logging.getLogger(__name__).debug("Skipping metric without a compiled entity")
                continue
            if not entities or any(outside(e) for e in entities):
                continue
            if all(e.id == entities[0].id for e in entities):
                fields = _fields(entities[0])
                # No linked entities, identifiers, derived columns or masked attributes.
                dimensions = sorted(
                    name
                    for name, prop in entities[0].properties.items()
                    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name)
                    and not (
                        prop.is_primary_key
                        or prop.is_foreign_key
                        or prop.is_derived
                        or prop.semantic_type == "identifier"
                        or masked(entities[0], name)
                    )
                )
        elif not metric.sql.strip():
            continue

        dataset = (
            schema or getattr(graph, "schema_name", None) or row.get("schema_name")
        )
        tables = {
            t
            for m in [metric, *dependencies.values()]
            for t in [*m.tables, m.source, *statement_tables(m.sql)]
            if t
        }
        if not _visible(connection, dataset, tables):
            continue
        # A release can change row policies or source bindings without changing the physical schema.
        authority = [
            e.model_dump(
                mode="json",
                include={"id", "backing", "bindings", "row_policies", "sensitive"},
            )
            for e in entities
        ]
        match_fields = _match_fields(entities[0], dimensions) if dimensions else {}
        # A saved field needs a stable meaning across readings. Exclude samples
        # and profiling statistics, which change when new rows arrive.
        match_origins = {
            name: source_fingerprint(
                [
                    dataset,
                    entities[0].id,
                    entities[0].source_tables,
                    entities[0]
                    .properties[name]
                    .model_dump(
                        mode="json",
                        include={
                            "name",
                            "display_name",
                            "data_type",
                            "semantic_type",
                            "description",
                            "format",
                            "unit",
                        },
                    ),
                ]
            )
            for name in match_fields
        }
        # A saved assignment can travel between colleagues with the same
        # permissions. A query receipt and its execution revision never can.
        inputs = [
            dataset,
            definition_digest(metric),
            fields,
            dimensions,
            match_fields,
            authority,
            getattr(graph, "schema_fingerprint", None),
            {k: definition_digest(v) for k, v in dependencies.items()},
        ]
        revision = source_fingerprint([scope, *inputs])
        roster_revision = source_fingerprint([
            connection, row["conn_type"], row.get("schema_name"),
            sorted(caller_clearances()), agent.id if agent else None, *inputs,
        ])
        # A common calendar key is derived only from the approved time binding.
        # It is never passed to the compiler as a physical property or a filter.
        if dimensions and metric.time_column and "calendar_month" not in dimensions:
            try:
                date_key = engine.metric_time_property(metric, entities[0])
            except engine.NotCompiled:
                date_key = None
            if (
                date_key in dimensions
                and date_key not in entities[0].sensitive
                and not kind_by_name(date_key)
            ):
                if _summable(metric) and "month_of_year" not in dimensions:
                    match_fields["month_of_year"] = "seasonal month"
                    match_origins["month_of_year"] = source_fingerprint(
                        [
                            dataset,
                            entities[0].id,
                            entities[0].source_tables,
                            date_key,
                            "seasonal month",
                        ]
                    )
                match_fields["calendar_month"] = "month"
                match_origins["calendar_month"] = source_fingerprint(
                    [
                        dataset,
                        entities[0].id,
                        entities[0].source_tables,
                        date_key,
                        "month",
                    ]
                )
        label = metric.label or metric.name
        description = " · ".join(
            filter(None, [label, dataset, metric.unit, metric.caveats])
        )
        yield _Choice(
            dict(
                id=key,
                label=label,
                definition=definition_digest(metric),
                dataset=dataset,
                dated=bool(metric.time_column),
                additive=_summable(metric),
                description=description,
                fields=fields,
                dimensions=dimensions,
                match_fields=match_fields,
                match_origins=match_origins,
                revision=revision,
                roster_revision=roster_revision,
            ),
            metric,
            schema,
            graph,
            dependencies,
        )


def catalog(connection: str) -> list[dict]:
    return [choice.entry for choice in _choices(connection)]


class NoObservations(ValueError):
    """No aggregate was defined on the selected population."""


class IncompleteGroups(ValueError):
    """The grouped reading may have hit a query or policy cap."""


def _scalar(rows) -> int | float:
    if len(rows) != 1 or len(rows[0]) != 1:
        raise ValueError("The approved metric must return exactly one figure.")
    try:
        number = Decimal(str(rows[0][0]))
    except InvalidOperation:
        raise ValueError("The approved metric returned no numeric figure.") from None
    if not number.is_finite() or not math.isfinite(float(number)):
        raise ValueError(
            "The approved metric returned a figure outside the supported range."
        )
    if number == number.to_integral_value():
        return int(number)
    if not float(number):
        raise ValueError("The approved metric is too small to represent accurately.")
    return float(number)


@governed_read
def measure(
    connection: str,
    metric_id: str,
    revision: str,
    field: str = "",
    op: str = "",
    value: float = 0.0,
    *,
    dimension: str = "",
    start: str = "",
    end: str = "",
    restrictions: tuple = (),
    match_groups: bool = False,
) -> dict:
    """Read the current definition through the same guarded doors as the Metrics page."""
    if (
        any(type(s) is not str for s in (metric_id, revision, field, op))
        or not metric_id
        or not revision
        or type(value) not in (float, int)
        or not -sys.float_info.max <= value <= sys.float_info.max
    ):
        raise ValueError("Invalid metric selection or numeric cutoff.")
    choice = next(_choices(connection, metric_id), None)
    if not choice or choice.entry["revision"] != revision:
        raise ValueError(
            "This approved metric is unavailable or has changed. Refresh the team plan."
        )
    filters = []
    if field or op or value:
        if field not in choice.entry["fields"] or op not in (">", ">=", "<", "<=", "="):
            raise ValueError("Choose a listed numeric field and comparison.")
        filters.append({"path": field, "op": op, "value": value})

    for path, operator, operand in restrictions:
        if operator in ("=", "!=") and isinstance(operand, str):
            if (
                path not in choice.entry["dimensions"]
                or not operand
                or len(operand) > 100
            ):
                raise ValueError("Invalid category filter.")
        elif (
            path not in choice.entry["fields"]
            or operator not in (">", ">=", "<", "<=", "=", "!=")
            or type(operand) not in (float, int)
            or not math.isfinite(operand)
        ):
            raise ValueError("Invalid numeric filter.")
        filters.append({"path": path, "op": operator, "value": operand})
    period = {}
    if start or end:
        from datetime import date

        if not choice.entry["dated"] or date.fromisoformat(start) >= date.fromisoformat(
            end
        ):
            raise ValueError("Check the approved date and time interval.")
        period = {"start": start, "end": end}
    family = choice.entry["match_fields"].get(dimension)
    monthly = match_groups and family in ("month", "seasonal month")
    if dimension and not monthly and dimension not in choice.entry["dimensions"]:
        raise ValueError("Choose an available grouping field.")
    if match_groups and dimension not in choice.entry["match_fields"]:
        raise ValueError("Choose a readable category for matching.")
    # Leave a sentinel row below the connector cap. A budget-sized result
    # could already be truncated and cannot establish which groups overlap.
    limit = min(241, get_budget(connection).max_rows) if match_groups else 1000
    if match_groups and limit < 2:
        raise IncompleteGroups("The source budget cannot verify a complete breakdown.")
    by = [dimension] if dimension and not monthly else []
    if monthly:
        period["grain"] = "month"
    group_column = "period" if monthly else dimension
    metric, schema = choice.metric, choice.schema
    if structured(metric):
        with engine.runner(connection, schema, choice.graph) as run:
            compiled, columns, rows = run(
                metric,
                resolve=choice.dependencies.get,
                by=by,
                filters=filters,
                limit=limit,
                **period,
            )
        plan = compiled.semantic_plan
        if match_groups and (
            len(columns) != 2
            or columns[0].casefold() != group_column.casefold()
            or columns[1].casefold() == group_column.casefold()
        ):
            raise ValueError("Cannot verify the grouping column.")
    else:
        plan, rows = read_statement(metric, connection, schema, **period)

    if not plan:
        raise ValueError("The reading has no governed execution plan.")
    binding = plan.explain()
    payload = {"sql": plan.sql, "answer_policy": result_cache_tenancy()}
    if (
        not matches_receipt(binding, payload, connection)
        or binding["definition_digest"] != definition_digest(metric)
        or binding["cut"].get("filters", []) != filters
        or binding["cut"].get("by", []) != by
        or (binding["cut"].get("grain") or "") != period.get("grain", "")
        or (
            match_groups
            and (
                binding["cut"].get("limit") != limit
                or (
                    choice.entry["dataset"]
                    and binding["schema"] != choice.entry["dataset"]
                )
                or {d["definition_digest"] for d in binding["dependencies"]}
                != {definition_digest(d) for d in choice.dependencies.values()}
            )
        )
        or any(
            (binding["cut"].get(k) or "") != period.get(k, "") for k in ("start", "end")
        )
    ):
        raise ValueError("The executed plan does not match the approved reading.")
    sources = statement_tables(plan.sql, binding["dialect"])
    if not _visible(connection, binding["schema"], sources):
        raise ValueError("Access to the underlying tables has changed.")
    latest = next(_choices(connection, metric_id), None)
    if (
        not latest
        or latest.entry["revision"] != revision
        or (dimension and dimension not in latest.entry["dimensions"] and not monthly)
        or (monthly and latest.entry["match_fields"].get(dimension) != family)
    ):
        raise ValueError(
            "Metric access or definition changed during the read. Refresh the team plan."
        )
    unit, _ = engine.unit_of(metric, choice.dependencies.get)
    if not rows or (len(rows) == 1 and len(rows[0]) == 1 and rows[0][0] is None):
        raise NoObservations("No matching values for this selection.")
    if match_groups and len(rows) >= min(limit, get_budget(connection).max_rows):
        raise IncompleteGroups("Narrow the selection to fewer groups.")
    if dimension and (len(rows) >= 1000 or any(len(r) != 2 for r in rows)):
        raise ValueError(
            "Choose a breakdown with fewer than 1,000 groups and a measurable result."
        )
    if monthly:
        # Normalize date vs midnight timestamp spelling only. Never collapse
        # different years or sum monthly aggregates after the warehouse read.
        normalized = []
        for stamp, value in rows:
            if stamp is None or str(stamp) == "NULL":
                normalized.append((None, value))
                continue
            if not re.fullmatch(
                r"\d{4}-(?:0[1-9]|1[0-2])-01(?:[ T]00:00:00(?:\.0+)?(?:Z|\+00:00)?)?",
                str(stamp),
            ):
                raise ValueError("The source did not return month boundaries.")
            normalized.append((str(stamp)[:7], value))
        rows = normalized
    return {
        **(
            {
                "groups": [
                    [None if match_groups and key is None else str(key), _scalar([[v]])]
                    for key, v in rows
                ]
            }
            if dimension
            else {"value": _scalar(rows)}
        ),
        "unit": unit or "",
        "plan_id": binding["id"],
        "sql": plan.sql,
        "tables": binding["tables"] or sources,
    }
