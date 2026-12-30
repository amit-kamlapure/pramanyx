"""Compile a grouped amount less dated deductions. No database access here.

The analyst chooses the bindings. Only a complete, matching specification
can use this operation. The ordinary run_sql tool executes the expanded SQL.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from pramanyx.agent.tool_loop import ToolSpec

COMPONENT_FIELDS = {
    "facts": "Qualified parent table, one row per entity",
    "key": "Unique parent ID, also the foreign key of the same name on deductions",
    "day": "Parent DATE column",
    "group_by": "Single parent category column",
    "gross": "Original amount column in currency units",
    "deductions": "Qualified table of positive amounts to subtract",
    "event_key": "Unique deduction event ID column",
    "event_day": "Deduction DATE column",
    "amount": "Deducted amount column in the same currency units",
    "start": "First parent day included, YYYY-MM-DD",
    "end": "Last parent day included, YYYY-MM-DD",
    "split": "First day of second period for symmetric decomposition, else empty string",
}
GUIDANCE = (
    "For a grouped comparison of original amounts against amounts after dated deductions, "
    "use adjusted_breakdown first when the complete scope matches. It compiles guarded SQL for "
    "the full population, including zero-deduction entities, distinct counts, percentage shares, "
    "ranks, lead gaps, checks and chart measures. Use split only for an explicit two-period "
    "symmetric decomposition. For groups without both periods, leave effects undefined and "
    "include entry_exit separately in the reconciliation. To compare two cumulative cutoffs "
    "in one query, set earlier_days and days with split empty. Distinguish per-entity and "
    "total losses, and cite each leader's exact value from its own row and column. "
    "For an enumerated breakdown verify the returned groups exactly. "
    "Use run_sql for a different population, formula, grouping, extra filters or unresolved checks."
)
_DESCRIPTION = (
    "Guarded, reconciled breakdown on an unfiltered population. "
    "For example, invoiced amounts less credits, sales less refunds. All parent records in the inclusive date range, grouped by one category. "
    "Subtract all matching event amounts from day 0 through days inclusive, keeping parents with no events. "
    "Checks keys and amounts, reconciles to independent totals. Empty split returns distinct counts, "
    "gross, deductions, retained, deduction share %, change, ranks and leads. With split returns symmetric "
    "volume and value-per-entity effects on retained amount by group and signed changes. "
    "With earlier_days instead, compares cumulative retained amounts per entity, ranks at both "
    "cutoffs, loss per entity, total loss and weighted reconciliation. Includes a total. "
    "Use run_sql for additional filters, cohorts, other formulas, other grains or ambiguous bindings."
)
IDENTIFIER = re.compile(r"[A-Za-z_]\w*")
_MONEY = re.compile(r"DECIMAL\(\d+,\s*2\)", re.I)


def parse_day(value: str) -> date:
    day = date.fromisoformat(value)
    if day.isoformat() != value:
        raise ValueError("Expected ISO date")
    return day


def validate_components(sources: dict, spec: dict, groups: tuple[str, ...]) -> str:
    """Validate the parent and deduction bindings and return their common unit."""
    facts, deductions = spec["facts"], spec["deductions"]
    if facts == deductions or {facts, deductions} != set(sources):
        raise ValueError("Expected two scoped tables")
    if any(not IDENTIFIER.fullmatch(part) for t in sources for part in t.split(".")):
        raise ValueError("Invalid relation")
    parent, child = dict(sources[facts]), dict(sources[deductions])
    key, day, gross = (spec[k] for k in ("key", "day", "gross"))
    parent_fields = (key, day, gross) + groups
    event, when, amount = (spec[k] for k in ("event_key", "event_day", "amount"))
    for cols, names in ((parent, parent_fields), (child, (key, event, when, amount))):
        if len(set(names)) != len(names) or any(not IDENTIFIER.fullmatch(n) or n not in cols for n in names):
            raise ValueError("Use distinct visible column names")
    if (parent[key] != child[key] or parent[day].upper() != "DATE" or child[when].upper() != "DATE"
            or not _MONEY.fullmatch(parent[gross]) or not _MONEY.fullmatch(child[amount])):
        raise ValueError("Requires matching keys, dates and fixed two-decimal amounts")
    unit = gross.rsplit("_", 1)[-1].lower()
    if not re.fullmatch("[a-z]{3}", unit) or not amount.lower().endswith("_" + unit):
        raise ValueError("Matching currency suffixes required")
    return unit


def compile_sql(sources: dict, spec: dict) -> str:
    if (set(spec) - {"earlier_days"} != set(COMPONENT_FIELDS) | {"days"} or any(not isinstance(spec[k], str) for k in COMPONENT_FIELDS)
            or type(spec["days"]) is not int or not 0 <= spec["days"] <= 3660):
        raise ValueError("Incomplete or invalid breakdown")
    start, end = parse_day(spec["start"]), parse_day(spec["end"])
    split = parse_day(spec["split"]) if spec["split"] else None
    if start > end or (split and not start < split <= end):
        raise ValueError("Invalid period boundaries")
    days = spec["days"]
    first = spec.get("earlier_days")
    if "earlier_days" in spec and (split or type(first) is not int or not 0 <= first < days):
        raise ValueError("Two increasing cutoffs require a single period")
    last_event = end + timedelta(days=days)
    facts, deductions = spec["facts"], spec["deductions"]
    key, day, group, gross = (spec[k] for k in ("key", "day", "group_by", "gross"))
    event, when, amount = (spec[k] for k in ("event_key", "event_day", "amount"))
    unit = validate_components(sources, spec, (group,))

    entity = re.sub(r"_(?:id|key)$", "", key, flags=re.I)
    adjustment = amount.rsplit("_", 1)[0]
    # Quote only validated components, including reserved table names.
    facts, deductions = ('"' + name.replace('.', '"."') + '"' for name in (facts, deductions))
    elapsed = early = earlier_value = ""
    if first is not None:
        elapsed = f', e."{when}" - p."{day}" AS elapsed_days'
        early = f', SUM("{amount}") FILTER (WHERE elapsed_days <= {first}) AS early_amount'
        earlier_value = f', p."{gross}" - COALESCE(d.early_amount,0) AS early_retained'
    # No guessed row deduplication. A conflicting base or event key, missing
    # value or ambiguous Total label invalidates the whole grid. Never return
    # a plausible subset when the preconditions for this calculation fail.
    sql = f"""
WITH parents AS (
 SELECT "{key}", "{day}", "{group}", "{gross}"
 FROM {facts} WHERE "{day}" BETWEEN DATE '{start}' AND DATE '{end}'
), matched AS (
 SELECT e."{key}", e."{event}", e."{amount}"{elapsed}
 FROM {deductions} e JOIN parents p ON e."{key}" = p."{key}"
 WHERE e."{when}" BETWEEN DATE '{start}' AND DATE '{last_event}'
 AND e."{when}" BETWEEN p."{day}" AND p."{day}" + {days}
), deducted AS (
 SELECT "{key}", SUM("{amount}") AS deducted_amount{early} FROM matched GROUP BY "{key}"
), population AS (
 SELECT p."{key}", p."{day}", p."{group}", p."{gross}" AS original_amount,
        COALESCE(d.deducted_amount,0) AS deduction, p."{gross}" - COALESCE(d.deducted_amount,0) AS retained{earlier_value}
 FROM parents p LEFT JOIN deducted d ON p."{key}" = d."{key}"
 WHERE (SELECT COUNT(*) = COUNT(DISTINCT "{key}") AND COUNT(*) = COUNT("{gross}")
        AND COUNT(*) = COUNT("{group}") AND COUNT(DISTINCT "{group}") BETWEEN 1 AND 19
        AND COUNT(*) FILTER (WHERE LOWER(TRIM(CAST("{group}" AS VARCHAR))) IN ('total','overall','grand total','all','')) = 0 FROM parents)
 AND (SELECT COUNT(*) = COUNT(DISTINCT "{event}") AND COUNT(*) = COUNT("{amount}") FROM matched)
)"""
    # The population total is computed from source measures, not rounded peer values.
    if first is not None:
        return sql + _windows(group, entity, unit, first, days)
    if not split:
        return sql + f""", summary AS (
 SELECT CAST("{group}" AS VARCHAR) AS category, COUNT(*) AS n, SUM(original_amount) AS g,
        SUM(deduction) AS d, SUM(retained) AS v FROM population GROUP BY "{group}"
), totals AS (
 SELECT COUNT(*) AS n, SUM(original_amount) AS g, SUM(deduction) AS d,
        SUM(original_amount)-SUM(deduction) AS v FROM population
), compared AS (
 SELECT *, LEAD(g) OVER (ORDER BY g DESC,category) AS next_g,
           LEAD(v) OVER (ORDER BY v DESC,category) AS next_v FROM summary
), combined AS (
 SELECT FALSE AS is_total,category,n,g,d,v,g-next_g AS prior_lead,v-next_v AS final_lead FROM compared
 UNION ALL SELECT TRUE,'Total',n,g,d,v,NULL,NULL FROM totals WHERE n>0
)
SELECT category AS "{group}", n AS "distinct_{entity}_count", g AS "gross_{gross}", d AS "{amount}",
 v AS "retained_{gross}", ROUND(100*d/NULLIF(g,0),4) AS "{adjustment}_share_pct", v-g AS "change_{unit}",
 CASE WHEN NOT is_total THEN RANK() OVER (PARTITION BY is_total ORDER BY g DESC) END AS gross_rank,
 CASE WHEN NOT is_total THEN RANK() OVER (PARTITION BY is_total ORDER BY v DESC) END AS retained_rank,
 prior_lead AS "gross_gap_to_next_{unit}", final_lead AS "retained_gap_to_next_{unit}",
 CASE WHEN is_total THEN (SELECT SUM(n) FROM summary)-n END AS count_reconciliation_delta,
 CASE WHEN is_total THEN (SELECT SUM(g) FROM summary)-g END AS gross_reconciliation_delta,
 CASE WHEN is_total THEN (SELECT SUM(d) FROM summary)-d END AS deduction_reconciliation_delta,
 CASE WHEN is_total THEN (SELECT SUM(v) FROM summary)-v END AS retained_reconciliation_delta
FROM combined ORDER BY is_total,g DESC,category"""
    return sql + _effects(day, group, unit, split)


def _windows(group: str, entity: str, unit: str, first: int, days: int) -> str:
    # Compare fractions by cross multiplication so display rounding and
    # floating point cannot change ranks. The population caps groups at 19.
    return f""", summary AS (
 SELECT CAST("{group}" AS VARCHAR) AS category, COUNT(*) AS n,
        SUM(early_retained) AS v0, SUM(retained) AS v1 FROM population GROUP BY "{group}"
), totals AS (
 SELECT COUNT(*) AS n, SUM(early_retained) AS v0, SUM(original_amount)-SUM(deduction) AS v1 FROM population
), ranked AS (
 SELECT FALSE AS is_total, s.*,
   (SELECT COUNT(*)+1 FROM summary r WHERE r.v0*s.n>s.v0*r.n) AS rank0,
   (SELECT COUNT(*)+1 FROM summary r WHERE r.v1*s.n>s.v1*r.n) AS rank1
 FROM summary s
), combined AS (
 SELECT *, v0/n-LEAD(v0/n) OVER (ORDER BY rank0,category) AS gap0,
           v1/n-LEAD(v1/n) OVER (ORDER BY rank1,category) AS gap1 FROM ranked
 UNION ALL SELECT TRUE,'Total',n,v0,v1,NULL,NULL,NULL,NULL FROM totals WHERE n>0
)
SELECT category AS "{group}", n AS "distinct_{entity}_count",
 v0/n AS "day_{first}_retained_per_{entity}_{unit}", v1/n AS "day_{days}_retained_per_{entity}_{unit}",
 (v0-v1)/n AS "loss_per_{entity}_{unit}", v0-v1 AS "total_loss_{unit}",
 rank0 AS day_{first}_rank, rank1 AS day_{days}_rank,
 CASE WHEN is_total THEN (SELECT SUM(v0-v1) FROM summary)-(v0-v1) END AS reconciliation_delta,
 CASE WHEN is_total THEN (SELECT SUM(n) FROM summary)-n END AS count_reconciliation_delta,
 gap0 AS "day_{first}_gap_to_next_{unit}", gap1 AS "day_{days}_gap_to_next_{unit}"
FROM combined ORDER BY is_total,rank1,category"""


def _effects(day: str, group: str, unit: str, split: date) -> str:
    # At fixed cent precision, the two terms share denominator 2*n0*n1.
    # Check the numerator identity before dividing or rounding either term.
    # Keep eight fractional cent digits for display totals. Never round
    # individual channel effects to whole cents before adding them.
    def scaled(term):
        return (f"SIGN({term}) * ((ABS({term}) * 100000000 + denom // 2) "
                f"// NULLIF(denom,0)) * 0.0000000001")

    return f""", periods AS (
 SELECT *, "{day}" < DATE '{split}' AS earlier FROM population
), parts AS (
 SELECT CAST("{group}" AS VARCHAR) AS category,
   COUNT(*) FILTER (WHERE earlier)::HUGEINT AS n0, COUNT(*) FILTER (WHERE NOT earlier)::HUGEINT AS n1,
   COALESCE((SUM(retained) FILTER (WHERE earlier)*100)::HUGEINT,0) AS t0,
   COALESCE((SUM(retained) FILTER (WHERE NOT earlier)*100)::HUGEINT,0) AS t1
 FROM periods GROUP BY "{group}"
), terms AS (
 SELECT *, 2*n0*n1 AS denom, (n1-n0)*(t1*n0+t0*n1) AS volume_num,
   (t1*n0-t0*n1)*(n1+n0) AS value_num FROM parts
), measured AS (
 SELECT *, {scaled('volume_num')} AS volume_amount, {scaled('value_num')} AS value_amount,
   CASE WHEN denom=0 THEN t1-t0 ELSE 0 END AS unmatched_cents
 FROM terms
), controls AS (
 SELECT COUNT(*) FILTER (WHERE earlier) AS n0, COUNT(*) FILTER (WHERE NOT earlier) AS n1,
   ((SUM(original_amount) FILTER (WHERE earlier)-SUM(deduction) FILTER (WHERE earlier))*100)::HUGEINT AS t0,
   ((SUM(original_amount) FILTER (WHERE NOT earlier)-SUM(deduction) FILTER (WHERE NOT earlier))*100)::HUGEINT AS t1
 FROM periods
), combined AS (
 SELECT FALSE AS is_total,category,n0,n1,t0,t1,volume_amount,value_amount,unmatched_cents FROM measured
 UNION ALL SELECT TRUE,'Total', n0,n1,t0,t1,(SELECT SUM(volume_amount) FROM measured),
  (SELECT SUM(value_amount) FROM measured),(SELECT SUM(unmatched_cents) FROM measured) FROM controls WHERE n0+n1>0
)
SELECT category AS "{group}", n0 AS earlier_count, n1 AS later_count,
 t0*0.01 AS earlier_retained_{unit}, t1*0.01 AS later_retained_{unit},
 ROUND(volume_amount,2) AS volume_effect_{unit}, ROUND(value_amount,2) AS value_effect_{unit},
 (t1-t0)*0.01 AS retained_change_{unit}, unmatched_cents*0.01 AS entry_exit_{unit},
 CASE WHEN is_total THEN ((SELECT SUM(t1-t0) FROM measured)-(t1-t0))/100 END AS reconciliation_delta,
 CASE WHEN is_total THEN (SELECT COUNT(*) FROM terms WHERE denom>0 AND volume_num+value_num<>(t1-t0)*denom) END AS identity_failures
FROM combined WHERE (SELECT MAX(denom) FROM terms)>0
ORDER BY is_total, ABS(t1-t0) DESC,category"""


def checked_result(result: dict, controls: list[str]) -> bool:
    """Only suggest reuse for complete, unwarned grids with zero control differences."""
    rows = result.get("rows") or []
    if (result.get("error") or result.get("caveats") or result.get("truncated")
            or result.get("what_to_change") or not result.get("result_id")
            or not rows or len(rows) != result.get("row_count") or rows[-1][0] != "Total"):
        return False
    total = dict(zip(result.get("columns", []), rows[-1]))
    try:
        return all(Decimal(str(total.get(c))) == 0 for c in controls)
    except InvalidOperation:
        return False


def supports_breakdown(sources: dict, dialect: str) -> bool:
    """Intake and execution must agree on the minimum schema for this operation."""
    if dialect != "duckdb" or len(sources) != 2:
        return False
    left, right = (dict(cols) for cols in sources.values())
    if not any(left[k] == right[k] for k in left.keys() & right.keys()):
        return False
    for table in (left, right):
        if (not any(t.upper() == "DATE" for t in table.values())
                or not any(_MONEY.fullmatch(t) for t in table.values())):
            return False
    return True


def breakdown_tool(sources: dict, dialect: str, run_sql) -> ToolSpec | None:
    """Offer only when both tables can express this operation."""
    if not supports_breakdown(sources, dialect):
        return None

    properties = {k: {"type": "string", "description": v} for k, v in COMPONENT_FIELDS.items()}
    properties["days"] = {"type": "integer", "description": "Inclusive last day after the parent date"}
    required = list(properties)
    properties["earlier_days"] = {"type": "integer", "description": (
        "Only for comparing two cumulative windows. Inclusive earlier cutoff from 0 to days-1. "
        "Omit for a single cutoff or a period split.")}
    return calculation_tool("adjusted_breakdown", _DESCRIPTION, properties, required,
                            lambda spec: compile_sql(sources, spec), _controls, run_sql)


def _controls(spec: dict) -> list[str]:
    return ["reconciliation_delta", "identity_failures"] if spec["split"] else (
        ["reconciliation_delta", "count_reconciliation_delta"] if "earlier_days" in spec else
        [f"{field}_reconciliation_delta" for field in ("count", "gross", "deduction", "retained")])


def calculation_tool(name, description, properties, required, compile_query, controls, run_sql) -> ToolSpec:
    """Use the ordinary SQL execution path, including its checks and receipt."""
    def execute(spec):
        try:
            sql = compile_query(spec)
        except (ValueError, OverflowError) as exc:
            return {"error": str(exc), "next_tool": "run_sql"}
        result = run_sql({"sql": sql})
        if isinstance(result, dict) and not result.get("rows") and not result.get("error"):
            return {"error": "No verified breakdown. Check scope, keys, missing amounts, "
                    "group count and period coverage with run_sql before answering.", "next_tool": "run_sql"}
        if isinstance(result, dict) and checked_result(result, controls(spec)):
            result["calculation_check"] = (
                "Complete grid. Total controls are zero. Check bindings, scope and coverage against the request. "
                "If fully answered, cite this result and conclude now. Use these rows for the chart. "
                "Do not rerun for aliases, formatting or duplicate controls. Investigate any missing evidence."
            )
        return result

    return ToolSpec(name=name, description=description, parameters={
        "type": "object", "properties": properties, "required": required, "additionalProperties": False,
    }, run=execute)
