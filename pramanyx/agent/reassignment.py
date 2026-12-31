"""Compare two allocations of the same net amount on complete pairs."""
from __future__ import annotations

import re
from datetime import timedelta
from itertools import permutations

from pramanyx.agent.adjusted_amounts import (
    COMPONENT_FIELDS, IDENTIFIER, parse_day, calculation_tool, supports_breakdown, validate_components,
)
from pramanyx.agent.tool_loop import ToolSpec

GUIDANCE = (
    "For a change between two category assignments of retained amounts, use reassign_amounts "
    "first if the question requires both labels populated and matches its scope. "
    "The first two amount columns follow the origin and destination respectively. "
    "Distinguish incoming from net, amount share from count share and allocation from causation. "
    "Incoming and outgoing counts are distinct moved records, even when their retained amount is zero. "
    "Keep differences in count separate from differences in value. "
    "Only a change of label counts as moved. A matching pair is included and does not reveal the number of interactions. "
    "Do not infer specific routes or causes from aggregate flows. "
    "Use run_sql for other populations, filters, grains, formulas or unresolved checks."
)
_DESCRIPTION = (
    "Same retained amount allocated under two category columns of a third table. All parents "
    "in one inclusive date range with both labels populated. Subtract matching deductions "
    "on days 0 through days inclusive, retaining parents without deductions. Verifies unique "
    "keys, reports amounts by category before and after, incoming and outgoing on changed "
    "pairs only, signed net change, incoming/outgoing/net record counts per category, eligible and moved counts, shares and controls. "
    "Requires one assignment per included key. Use run_sql for extra filters or incomplete pairs."
)
_BINDINGS = {k: v for k, v in COMPONENT_FIELDS.items() if k not in ('group_by', 'split')}
_BINDINGS.update(assignments="Qualified table with both category columns and the same parent key",
                 origin="Original category column", destination="New category column")
REASSIGNMENT_CONTROLS = [f"{name}_reconciliation_delta" for name in ("original", "new", "incoming", "outgoing", "net")]


def _compatible(sources, facts, deductions, assignments):
    if len(sources) != 3 or set(sources) != {facts, deductions, assignments}:
        return False
    parent, events, labels = (dict(sources[t]) for t in (facts, deductions, assignments))
    return (supports_breakdown({facts: sources[facts], deductions: sources[deductions]}, "duckdb")
            and any(parent[k] == events[k] == labels[k]
                    and sum(t.upper() == "VARCHAR" for c, t in labels.items() if c != k) >= 2
                    for k in parent.keys() & events.keys() & labels.keys()))


def _allocation_labels(origin: str, destination: str, key: str) -> tuple[str, str, str, str]:
    """Keep the role names in query order. Split off a shared dimension when unambiguous."""
    left, right = origin.lower().split("_"), destination.lower().split("_")
    dimension = "category"
    # Keep the full names for unrelated fields, identifiers and ambiguous suffixes.
    if (min(len(left), len(right)) > 1 and left[-1] == right[-1]
            and left[-1] not in {"id", "key", "code", "name", "label", "value"}
            and left[-1].isalpha() and all(left + right)):
        dimension = left.pop()
        right.pop()
    before, after = "_".join(left), "_".join(right)
    if before == after or {before, after} & {"incoming", "outgoing"}:
        before, after = "from_" + before, "to_" + after
    entity = re.sub(r"_(?:id|key)$", "", key.lower())
    return dimension, before, after, entity if entity not in {"id", "key", "amount"} else "record"


def _comparison_columns(entity: str, unit: str) -> str:
    """Keep both denominators and the gross-to-retained check in the same receipt."""
    return f""",
 CASE WHEN is_total THEN ROUND(moved_v/NULLIF(moved_n,0),6) END AS switched_avg_retained_{unit},
 CASE WHEN is_total THEN ROUND((total_v-moved_v)/NULLIF(n-moved_n,0),6) END AS unchanged_avg_retained_{unit},
 CASE WHEN is_total THEN n-moved_n END AS "unchanged_{entity}_count",
 CASE WHEN is_total THEN total_v-moved_v END AS unchanged_retained_{unit},
 CASE WHEN is_total THEN ROUND(100*moved_v/NULLIF(total_v,0)-100*moved_n/NULLIF(n,0),6) END AS share_gap_pp,
 CASE WHEN is_total THEN gross_total END AS total_gross_{unit},
 CASE WHEN is_total THEN deducted_total END AS total_deductions_{unit},
 CASE WHEN is_total THEN gross_total-deducted_total-total_v END AS retention_reconciliation_delta"""


def compile_sql(sources: dict, spec: dict, *, averages: bool = False) -> str:
    if (set(spec) != set(_BINDINGS) | {"days"} or any(not isinstance(spec[k], str) for k in _BINDINGS)
            or type(spec["days"]) is not int or not 0 <= spec["days"] <= 3660):
        raise ValueError("Invalid assignment specification")
    facts, events, labels = (spec[k] for k in ("facts", "deductions", "assignments"))
    if not _compatible(sources, facts, events, labels) or not all(IDENTIFIER.fullmatch(p) for p in labels.split(".")):
        raise ValueError("Expected three scoped tables with a shared key and two category columns")
    unit = validate_components({t: sources[t] for t in (facts, events)}, spec, ())
    key, origin, dest = (spec[k] for k in ("key", "origin", "destination"))
    cols = dict(sources[labels])
    if (len({key, origin, dest}) != 3 or cols.get(key) != dict(sources[facts])[key]
            or any(not IDENTIFIER.fullmatch(n) or cols.get(n, "").upper() != "VARCHAR" for n in (origin, dest))):
        raise ValueError("Expected distinct visible category columns and a matching key")
    dimension, before, after, entity = _allocation_labels(origin, dest, key)
    start, end, days = parse_day(spec["start"]), parse_day(spec["end"]), spec["days"]
    if start > end:
        raise ValueError("Invalid period boundaries")
    last = end + timedelta(days=days)
    day, gross, event, when, amount = (spec[k] for k in ("day", "gross", "event_key", "event_day", "amount"))
    facts, events, labels = ('"' + t.replace('.', '"."') + '"' for t in (facts, events, labels))
    # Independent totals from the original grains, before the join to aggregated deductions.
    comparison = _comparison_columns(entity, unit) if averages else ""
    amounts = """, (SELECT SUM(gross_value) FROM eligible) AS gross_total,
        (SELECT COALESCE(SUM(adjustment),0) FROM matched) AS deducted_total""" if averages else ""
    # Check uniqueness before excluding incomplete labels. Never choose an arbitrary
    # assignment or multiply a parent's amount by its number of deduction events.
    return f"""
WITH parents AS (
 SELECT "{key}" AS entity_id, "{day}" AS booked, "{gross}" AS gross_value
 FROM {facts} WHERE "{day}" BETWEEN DATE '{start}' AND DATE '{end}'
), assigned AS (
 SELECT p.*, a."{origin}" AS src, a."{dest}" AS dst
 FROM parents p JOIN {labels} a ON a."{key}" = p.entity_id
), eligible AS (
 SELECT * FROM assigned WHERE TRIM(src) <> '' AND TRIM(dst) <> ''
), matched AS (
 SELECT p.entity_id, e."{event}" AS event_id, e."{amount}" AS adjustment
 FROM eligible p JOIN {events} e ON e."{key}" = p.entity_id
 WHERE e."{when}" BETWEEN DATE '{start}' AND DATE '{last}'
 AND e."{when}" BETWEEN p.booked AND p.booked + {days}
), deducted AS (
 SELECT entity_id, SUM(adjustment) AS deduction FROM matched GROUP BY entity_id
), population AS (
 SELECT p.src, p.dst, p.gross_value - COALESCE(d.deduction,0) AS retained
 FROM eligible p LEFT JOIN deducted d ON p.entity_id = d.entity_id
 WHERE (SELECT COUNT(*) = COUNT(DISTINCT entity_id) FROM parents)
 AND (SELECT COUNT(*) = COUNT(DISTINCT entity_id) FROM assigned)
 AND (SELECT COUNT(*) = COUNT(gross_value) FROM eligible)
 AND (SELECT COUNT(*) = COUNT(DISTINCT event_id) AND COUNT(*) = COUNT(adjustment) FROM matched)
), entries AS (
 SELECT src AS category, retained AS prior_value, 0 AS new_value, 0 AS incoming,
        CASE WHEN src <> dst THEN retained ELSE 0 END AS outgoing,
        0 AS received, CASE WHEN src <> dst THEN 1 ELSE 0 END AS sent FROM population
 UNION ALL
 SELECT dst, 0, retained, CASE WHEN src <> dst THEN retained ELSE 0 END, 0,
        CASE WHEN src <> dst THEN 1 ELSE 0 END, 0 FROM population
), summary AS (
 SELECT category, SUM(prior_value) AS v0, SUM(new_value) AS v1,
        SUM(incoming) AS inc, SUM(outgoing) AS outflow, SUM(received) AS n_in, SUM(sent) AS n_out FROM entries GROUP BY category
), controls AS (
 SELECT COUNT(*) AS n, COUNT(*) FILTER (WHERE src <> dst) AS moved_n,
        SUM(retained) AS total_v, SUM(CASE WHEN src <> dst THEN retained ELSE 0 END) AS moved_v{amounts}
 FROM population
), combined AS (
 SELECT FALSE AS is_total, * FROM summary
 UNION ALL SELECT TRUE, 'Total', SUM(v0), SUM(v1), SUM(inc), SUM(outflow), SUM(n_in), SUM(n_out) FROM summary
)
SELECT category AS "{dimension}", v0 AS "{before}_retained_{unit}", v1 AS "{after}_retained_{unit}",
 inc AS incoming_retained_{unit}, outflow AS outgoing_retained_{unit}, v1-v0 AS net_change_{unit},
 n_in AS "incoming_{entity}_count", n_out AS "outgoing_{entity}_count", n_in-n_out AS "net_{entity}_count",
 CASE WHEN is_total THEN n END AS "eligible_{entity}_count", CASE WHEN is_total THEN moved_n END AS "moved_{entity}_count",
 CASE WHEN is_total THEN ROUND(100*moved_v/NULLIF(total_v,0),6) END AS moved_amount_share_pct,
 CASE WHEN is_total THEN ROUND(100*moved_n/NULLIF(n,0),6) END AS "moved_{entity}_share_pct",
 CASE WHEN is_total THEN v0-total_v END AS original_reconciliation_delta,
 CASE WHEN is_total THEN v1-total_v END AS new_reconciliation_delta,
 CASE WHEN is_total THEN inc-moved_v END AS incoming_reconciliation_delta,
 CASE WHEN is_total THEN outflow-moved_v END AS outgoing_reconciliation_delta,
 CASE WHEN is_total THEN v1-v0 END AS net_reconciliation_delta{comparison}
FROM combined CROSS JOIN controls
WHERE (SELECT COUNT(*) BETWEEN 1 AND 19 AND COUNT(*) FILTER (
 WHERE LOWER(TRIM(category)) IN ('total','overall','grand total','all') OR v1-v0 <> inc-outflow) = 0 FROM summary)
 AND (SELECT SUM(n_in) FROM summary) = moved_n AND (SELECT SUM(n_out) FROM summary) = moved_n
ORDER BY is_total, v1-v0 DESC, category"""


def breakdown_tool(sources: dict, dialect: str, run_sql, *, question: str = "") -> ToolSpec | None:
    if (dialect != "duckdb" or len(sources) != 3
            or not any(_compatible(sources, *tables) for tables in permutations(sources))):
        return None
    props = {k: {"type": "string", "description": v} for k, v in _BINDINGS.items()}
    props["days"] = {"type": "integer", "description": "Inclusive final day after the parent date"}
    # The report verifies every displayed quantity against query evidence.
    # Include the comparison even when averages are only implicit in a share gap.
    from pramanyx.answer.scale import requests_allocation_notes
    averages = requests_allocation_notes(question) or bool(re.search(r"\b(?:averages?|avg|mean|aov)\b", question, re.I))
    description = _DESCRIPTION
    controls = REASSIGNMENT_CONTROLS
    if averages:
        description += (
            " The Total row also gives separate switched and unchanged average retained values, "
            "the amount share minus count share in percentage points, unchanged count and value, "
            "gross, deductions and reconciliation. Use these directly for the requested comparison."
        )
        controls = [*REASSIGNMENT_CONTROLS, "retention_reconciliation_delta"]
    return calculation_tool("reassign_amounts", description, props, list(props),
                            lambda spec: compile_sql(sources, spec, averages=averages), lambda _: controls, run_sql)
