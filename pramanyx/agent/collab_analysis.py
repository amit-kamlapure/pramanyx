"""Prepare Collab questions for analysis and verify metric attribution against the result."""
from __future__ import annotations

import logging
import re

log = logging.getLogger(__name__)


# In a passive count question "by customers" names the actor. The query
# planner also uses "by" for grouping. Use active voice for these unambiguous
# cases only, preserving explicit grouping, time windows and the original post.
_ACTIONS = {"sent back": "send back", "returned": "return", "purchased": "purchase",
            "placed": "place", "bought": "buy", "ordered": "order", "cancelled": "cancel",
            "canceled": "cancel", "submitted": "submit"}
_PASSIVE_COUNT = re.compile(
    r"^(how many [\w -]+?) (?:were|was) (" + "|".join(_ACTIONS) + r") by "
    r"((?:our |the )?(?:customers|shoppers|users|buyers))"
    r"(?=$|[.,?!]| (?:across|in|on|during|for|since|last|this|per|by|over|from)\b)", re.I)


def analysis_question(question: str) -> str:
    active = _PASSIVE_COUNT.sub(
        lambda m: f"{m[1]} did {m[3]} {_ACTIONS[m[2].lower()]}", question, count=1)
    # "Across" normally asks the metric compiler for a breakdown.
    if active != question and not re.search(r"\b(per|each|by|trend|monthly|weekly|daily)\b", active, re.I):
        return re.sub(r"\bacross all available (?:months|weeks|days|years)(?=[?.!]|$)", "overall", active, flags=re.I)
    return active


def metric_question(question, connection, schema):
    """Match e.g. 'approved ticket count' to 'Tickets' only in the scoped catalog.
    Leave exact names, ambiguous matches and all user qualifiers intact."""
    match = re.search(r"\bapproved ([\w-]+(?: [\w-]+){0,4}?) count\b", question, re.I)
    if not match:
        return question
    from pramanyx.semantic.metrics import home_schema, list_metrics

    try:
        catalog = list_metrics(connection_id=connection, schema_name=schema or None)
    except Exception as exc:
        log.info("Metric name resolution unavailable (%s)", type(exc).__name__)
        return question

    def terms(m):
        return {(m.label or "").casefold(), m.name.replace("_", " ").casefold()}

    singular = match[1].casefold()
    if any(singular + " count" in terms(m) for m in catalog):
        return question
    matches = [m for m in catalog if m.status == "approved" and singular + "s" in terms(m)]
    # A legacy definition and a schema-scoped copy can express the same count.
    # Resolve the spelling only. The governed engine still selects the definition
    # and enforces its usage rules, scope and cutoff.
    identities = {(m.connection, home_schema(m).casefold(), m.name, m.sql, m.time_column, m.unit)
                  for m in matches}
    if len(identities) != 1 or not re.fullmatch(r"[\w-]+", matches[0].name):
        return question
    return question[:match.start()] + "approved metric " + matches[0].name + question[match.end():]


def _calculation(statement: str):
    """Compare a scalar aggregate with its governed projection, including schema and WHERE."""
    import sqlglot
    from sqlglot import exp

    def source(query):
        clause = query.args.get("from_") or query.args.get("from")
        return clause.this if clause else None

    query = sqlglot.parse_one(statement)
    if not isinstance(query, exp.Select) or len(query.expressions) != 1:
        return None
    table = source(query)
    # The metric engine renames its result through a pass-through SELECT.
    # Only unwrap a direct column reference, never arithmetic or another filter.
    if isinstance(table, exp.Subquery):
        ref = query.expressions[0].unalias()
        inner = table.this
        if (not isinstance(ref, exp.Column) or not isinstance(inner, exp.Select)
                or len(inner.expressions) != 1 or ref.name != inner.expressions[0].alias
                or any(v for k, v in query.args.items() if k not in {"expressions", "from", "from_"})):
            return None
        query = inner
        table = source(query)
    if not isinstance(table, exp.Table) or query.args.get("joins") or query.find(exp.Subquery):
        return None
    measure = query.expressions[0].unalias().unnest()
    if not isinstance(measure, exp.AggFunc) or query.args.get("group"):
        return None
    # The platform caps result rows after aggregation. A positive limit on
    # one scalar does not change the calculation.
    limit = query.args.get("limit")
    if limit and isinstance(limit.expression, exp.Literal) and limit.expression.is_int and int(limit.expression.this) > 0:
        query.set("limit", None)
    for col in query.find_all(exp.Column):
        if col.table and col.table == table.alias_or_name:
            col.set("table", None)
    table.set("alias", None)
    query.set("expressions", [measure])
    where = query.args.get("where")
    if where:
        where.set("this", where.this.unnest())
    return query


def checked_measure(question: str, connection: str, schema: str, sql: str, *, plan=None) -> str:
    """Use the same formula and filter verdict as the receipt, never just a name match."""
    if not sql or not re.search(r"\bapproved\b", question, re.I):
        return ""
    from pramanyx.semantic.enforcement import check_metric_enforcement
    from pramanyx.semantic.execution_plan import definition_digest, matches_receipt
    from pramanyx.semantic.metrics import ambiguous_dataset, metrics_named_in

    try:
        metrics = [m for m in metrics_named_in(question, connection, schema) if m.status == "approved"]
        if len({m.name for m in metrics}) != 1 or ambiguous_dataset(metrics):
            return ""
        # A bound plan can include governed joins or a requested time window.
        # Prefer that exact receipt to inferring the calculation from SQL.
        if plan:
            from pramanyx.db.connection import result_cache_tenancy
            payload = {"sql": sql, "answer_policy": result_cache_tenancy()}
            if not matches_receipt(plan, payload, connection):
                return ""
            for metric in metrics:
                if plan["definition_digest"] == definition_digest(metric):
                    return metric.label or metric.name.replace("_", " ")
            return ""
        executed = _calculation(sql)
        if executed is None or not all(_calculation(m.sql) == executed for m in metrics):
            return ""
        if any(v["status"] == "used" for v in check_metric_enforcement(question, sql, metrics)):
            return metrics[0].label or metrics[0].name.replace("_", " ")
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "leave out the chat attribution when the definition cannot be checked",
                 counter="collab.metric_attribution")
    return ""
