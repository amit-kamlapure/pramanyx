"""Premeasure bound comparisons with the ordinary, guarded analyst SQL tool."""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
import json
import re

from pramanyx.kernel.stage_timer import stage
from pramanyx.agent import reassignment
from pramanyx.agent.adjusted_amounts import checked_result, parse_day, validate_components


@stage("analyst.sql_generation")
def swing_queries(sources, current, earlier):
    """Retain both period receipts. Join by category, never position or rank."""
    if parse_day(earlier["end"]) >= parse_day(current["start"]):
        raise ValueError("Expected distinct, chronological periods")
    left, right = [reassignment.compile_sql(sources, spec)
                   for spec in (dict(current, **earlier), current)]
    dim = reassignment._allocation_labels(current["origin"], current["destination"], current["key"])[0]
    unit = current["gross"].rsplit("_", 1)[-1].lower()
    q0, q1 = (1 + (parse_day(spec["start"]).month - 1) // 3 for spec in (earlier, current))
    if q0 == q1:
        raise ValueError("Expected different quarters")
    sql = f"""
WITH earlier_period AS ({left}), later_period AS ({right}),
 shifts AS (
 SELECT COALESCE(a."{dim}",b."{dim}") AS category,
 COALESCE(a.net_change_{unit},0) AS n0, COALESCE(b.net_change_{unit},0) AS n1,
 COALESCE(b.incoming_retained_{unit},0)-COALESCE(a.incoming_retained_{unit},0) AS arrivals,
 COALESCE(b.outgoing_retained_{unit},0)-COALESCE(a.outgoing_retained_{unit},0) AS departures
 FROM earlier_period a FULL OUTER JOIN later_period b ON a."{dim}"=b."{dim}"
 WHERE EXISTS (SELECT 1 FROM earlier_period) AND EXISTS (SELECT 1 FROM later_period)
)
SELECT category AS "{dim}", n0 AS q{q0}_net_credit_{unit}, n1 AS q{q1}_net_credit_{unit},
 arrivals AS incoming_change_{unit}, departures AS outgoing_change_{unit},
 n1-n0 AS net_credit_swing_{unit}, n1-n0-arrivals+departures AS reconciliation_delta
FROM shifts ORDER BY category='Total', ABS(n1-n0) DESC, category"""
    return sql, left, right


@stage("analyst.sql_generation")
def mix_queries(sources, spec):
    """Direct standardization. Never turn an absent group's mean into zero."""
    group, stratum = spec["group"], spec["stratum"]
    unit = validate_components(sources, spec, (group, stratum))
    parent, child = spec["facts"], spec["deductions"]
    if any(dict(sources[parent])[col].upper() != "VARCHAR" for col in (group, stratum)):
        raise ValueError("Expected two categorical fields")
    start, end, days = parse_day(spec["start"]), parse_day(spec["end"]), spec["days"]
    if start > end or type(days) is not int or not 0 <= days <= 3660:
        raise ValueError("Invalid observation window")
    key, day, gross, event_id, when, amount = (spec[k] for k in
        ("key", "day", "gross", "event_key", "event_day", "amount"))
    entity = re.sub(r"_(?:id|key)$", "", key.lower())
    if entity in {"id", "key", ""}:
        entity = "record"
    parent, child = ('"' + t.replace('.', '"."') + '"' for t in (parent, child))
    base = f"""
WITH parents AS (
 SELECT "{key}" AS entity_id, "{day}" AS booked, "{gross}" AS gross_value,
 "{group}" AS segment, "{stratum}" AS stratum
 FROM {parent} WHERE "{day}" BETWEEN DATE '{start}' AND DATE '{end}'
), matched AS (
 SELECT p.entity_id, e."{event_id}" AS event_id, e."{amount}" AS deduction
 FROM parents p JOIN {child} e ON e."{key}"=p.entity_id
 WHERE e."{when}" BETWEEN DATE '{start}' AND DATE '{end + timedelta(days=days)}'
 AND e."{when}" BETWEEN p.booked AND p.booked+{days}
), deductions AS (
 SELECT entity_id, SUM(deduction) AS deducted FROM matched GROUP BY entity_id
), cells AS (
 SELECT segment, stratum, COUNT(*) AS n, SUM(gross_value-COALESCE(deducted,0)) AS v
 FROM parents p LEFT JOIN deductions d ON p.entity_id=d.entity_id
 WHERE (SELECT COUNT(*)=COUNT(DISTINCT entity_id) AND COUNT(*)=COUNT(gross_value)
        AND COUNT(*)=COUNT(segment) AND COUNT(*)=COUNT(stratum)
        AND COUNT(*) FILTER (WHERE LOWER(TRIM(segment)) IN ('','total','all','overall','grand total')
          OR LOWER(TRIM(stratum)) IN ('','total','all','overall','grand total'))=0 FROM parents)
 AND (SELECT COUNT(*)=COUNT(DISTINCT event_id) AND COUNT(*)=COUNT(deduction) FROM matched)
 GROUP BY segment,stratum
), weighted AS (
 SELECT *, v/n AS cell_mean, n/SUM(n) OVER (PARTITION BY segment) AS own_weight,
 SUM(n) OVER (PARTITION BY stratum)/SUM(n) OVER () AS pooled_weight
 FROM cells
 WHERE (SELECT COUNT(DISTINCT segment) BETWEEN 2 AND 19 AND COUNT(DISTINCT stratum) BETWEEN 2 AND 19
        AND COUNT(*)=COUNT(DISTINCT segment)*COUNT(DISTINCT stratum)
        AND SUM(n)=(SELECT COUNT(*) FROM parents)
        AND SUM(v)=(SELECT SUM(gross_value) FROM parents)-COALESCE((SELECT SUM(deduction) FROM matched),0)
        FROM cells)
), scores AS (
 SELECT segment, SUM(n) AS records, SUM(v)/SUM(n) AS observed,
 SUM(pooled_weight*cell_mean) AS standardized,
 SUM((pooled_weight-own_weight)*cell_mean) AS contributions
 FROM weighted GROUP BY segment
), scored AS (
 SELECT *, standardized-observed AS adjustment FROM scores
 WHERE NOT EXISTS (SELECT 1 FROM scores WHERE ABS(standardized-observed-contributions)>0.000001)
), top_group AS (
 SELECT * FROM scored ORDER BY ABS(adjustment) DESC, segment LIMIT 1
)
"""
    return (base + f"""
SELECT segment AS "{group}", records AS "{entity}_count",
 ROUND(observed,6) AS observed_mean_{unit}, ROUND(standardized,6) AS standardized_mean_{unit},
 ROUND(adjustment,6) AS signed_adjustment_{unit}, RANK() OVER (ORDER BY observed DESC) AS observed_rank,
 RANK() OVER (ORDER BY standardized DESC) AS standardized_rank
FROM scored ORDER BY observed_rank,segment""", base + f"""
SELECT stratum AS "{stratum}", n AS "{entity}_count", ROUND(100*pooled_weight,6) AS pooled_share_pct,
 ROUND(100*own_weight,6) AS "{group}_share_pct", ROUND(cell_mean,6) AS "{stratum}_mean_{unit}",
 ROUND((pooled_weight-own_weight)*cell_mean,6) AS mix_adjustment_{unit}, w.segment AS "{group}",
 ROUND(t.adjustment,6) AS "{group}_total_effect_{unit}",
 ROUND(t.contributions-t.adjustment,6) AS reconciliation_delta
FROM weighted w JOIN top_group t ON w.segment=t.segment
ORDER BY ABS((pooled_weight-own_weight)*cell_mean) DESC,stratum""")


def _values(grid):
    if (not isinstance(grid, dict) or not grid.get("result_id") or grid.get("error")
            or any(grid.get(k) for k in ("truncated", "caveats", "what_to_change", "trust_caveat"))
            or not grid.get("rows") or len(grid["rows"]) != grid.get("row_count")
            or len(set(grid.get("columns", []))) != len(grid.get("columns", []))
            or any(len(r) != len(grid["columns"]) for r in grid["rows"])):
        raise ValueError("Incomplete or caveated grid")
    rows = {r[0]: r for r in grid["rows"]}
    if len(rows) != len(grid["rows"]):
        raise ValueError("Repeated label")
    return rows


def _money(value):
    return Decimal(str(value))


def verify_swing(results):
    swing, a, b = map(_values, results)
    if (not all(checked_result(g, reassignment.REASSIGNMENT_CONTROLS) for g in results[1:])
            or swing.keys() != a.keys() | b.keys() or "Total" not in swing):
        return False
    for label, row in swing.items():
        x, y = [table.get(label, [0]*6) for table in (a, b)]
        prior, current, incoming, outgoing, shift, residual = map(_money, row[1:7])
        if (prior != _money(x[5]) or current != _money(y[5]) or current-prior != shift
                or incoming != _money(y[3])-_money(x[3]) or outgoing != _money(y[4])-_money(x[4])
                or residual != 0 or incoming-outgoing != shift):
            return False
    return all(sum(_money(row[i]) for row in swing.values() if row[0] != "Total") == 0
               and _money(swing["Total"][i]) == 0 for i in (1, 2, 5))


def verify_mix(results):
    groups, detail = map(_values, results)
    top = max(groups.values(), key=lambda r: abs(_money(r[4])))
    shift = _money(top[4])
    if sum(abs(_money(r[4])) == abs(shift) for r in groups.values()) != 1:
        return False
    if not all(abs(_money(r[3]) - _money(r[2]) - _money(r[4])) < Decimal("0.000002")
               and _money(r[1]) > 0 for r in groups.values()):
        return False
    # The receipts come from separate guarded queries. Recompute the two
    # means from the published counts and rounded cell means as a cross-check.
    if not all(_money(r[1]) > 0 and _money(r[2]) > 0 and _money(r[3]) > 0
               and abs(100*_money(r[1])/_money(top[1]) - _money(r[3])) <= Decimal("0.000001")
               and abs((_money(r[2])-_money(r[3]))*_money(r[4])/100-_money(r[5]))
               <= Decimal("0.000002") + abs(_money(r[4]))*Decimal("0.00000001")
               for r in detail.values()):
        return False
    observed = sum(_money(r[1])*_money(r[4]) for r in detail.values()) / _money(top[1])
    if abs(observed - _money(top[2])) > Decimal("0.000001"):
        return False
    return (all(r[6] == top[0] and _money(r[7]) == shift and _money(r[8]) == 0 for r in detail.values())
            and sum(_money(r[1]) for r in detail.values()) == _money(top[1])
            and abs(sum(_money(r[5]) for r in detail.values())-shift) < Decimal("0.00002")
            and all(abs(sum(_money(r[i]) for r in detail.values())-100) < Decimal("0.00002") for i in (2, 3)))


def measure(turn, sources, execute):
    """A partial or changed result never earns a completion hint."""
    intake = turn.intake
    plan = intake.get("comparison_plan")
    if not plan or intake.get("period_without_rows") or turn.measured_by_code:
        return ""
    spec = plan["scope"]
    if any(spec[k] != intake.get("observation_"+k) for k in ("start", "end")):
        return ""
    if plan["kind"] == "swing":
        earlier = plan["earlier"]
        if any(earlier[k] != intake.get("comparison_"+k) for k in ("start", "end")):
            return ""
        queries = swing_queries(sources, spec, earlier)
        check = verify_swing
        note = ("Signed net swing first, then earlier and later allocations respectively. "
                "Cite all three. Name the periods, deduction window, sign changes, largest absolute swing, its two components and both balances.")
    elif plan["kind"] == "mix":
        queries = mix_queries(sources, spec)
        check = verify_mix
        note = ("Pooled count weights, complete group-by-stratum coverage. Cite both grids. Give the leading mean and explain ranks, "
                "the largest absolute adjustment and the reconciliation. Describe an arithmetic decomposition, not a causal finding. "
                "Use signed contributions and rank positions. Avoid causal verbs such as drives or drove. "
                "Use the second caption to interpret the distribution without repeating figures.")
    else:
        return ""
    results = []
    for sql in queries:
        grid = execute({"sql": sql})
        _values(grid)
        results.append(grid)
    with stage("analyst.reconciliation"):
        if not check(results):
            return ""
    note += (" Describe changes with the measured statistic as the subject, including in the closing and captions. "
             "Distinguish changes in rank from changes in amount. Do not imply that an entity caused a change.")
    question = getattr(turn, "state", {}).get("question", "")
    if plan["kind"] == "swing":
        from pramanyx.answer.calculation_steps import swing_steps
        if swing_steps(question, results, ""):
            note += (" Give the conclusion first. Leave the arithmetic for the largest swing to the "
                     "verified worked example that follows. Do not repeat its equations in the lead.")
    if plan["kind"] == "mix":
        from pramanyx.answer.weighting import weighting_note
        detail = results[1]
        if weighting_note(question, detail["columns"], detail["rows"]):
            note += (" The verified narrative supplies the largest contribution and offset "
                     "with their weights and means. Avoid repeating those details.")
        else:
            note += " Explain the component weights, means and signed contributions, noting any ties."
    for sql, grid in zip(queries, results):
        # SQL remains visible on the original receipt. The reader already
        # has the validated operation, selected columns and period boundaries.
        data = {k: v for k, v in grid.items() if k != "sql"}
        turn.measured_by_code.append((sql, json.dumps(data, default=str, separators=(",", ":"))))
    return (f"Precomputed verified comparison. {note} Scope and field bindings: {json.dumps(plan)}. "
            "Use the question's quarter labels and year, without adding calendar dates. "
            "Check against the request. If complete, conclude now with a limitation, key figures and follow-ups. "
            "Use run_sql for unmet needs, never just to reformat.")


def report_draft(turn, steps, conclusion):
    """Only reuse an uninterrupted conclusion citing the exact verified result set."""
    if (len(steps) != 1 or steps[0].tool != "conclude" or not steps[0].ok or steps[0].refused
            or not turn.next_questions or len(conclusion.get("figures") or []) < 2):
        return None
    originals = [json.loads(payload) for _, payload in turn.measured_by_code]
    if any(g.get(key) for g in originals for key in ("too_few", "first_change_missing", "not_the_declared_measure")):
        return None
    ids = [g["result_id"] for g in originals]
    if set(ids) != {e.get("finding_id") for e in conclusion.get("exhibits", [])}:
        return None
    return {"ids": ids, "detail": steps[0].arguments.get("report_detail")}


def certified_grids(kind, ids, measured, exhibits):
    """Recheck the *published* grids, including any changes after the SQL tools ran."""
    check, count = {"mix": (verify_mix, 2), "swing": (verify_swing, 3)}[kind]
    if (len(ids) != count or len(set(ids)) != count or len(measured) != count or len(exhibits) != count
            or any(p.get("_hidden") or p.get("status") != "complete" or len(p.get("findings", [])) != 1
                   for p in measured)
            or any(not e.get("claim") for e in exhibits) or set(ids) != {e.get("finding_id") for e in exhibits}):
        return False
    grids = {}
    for phase in measured:
        f = phase["findings"][0]
        if f.get("_hidden") or f.get("error") or f.get("trust_caveat"):
            return False
        grids[f["finding_id"]] = dict(f, result_id=f["finding_id"])
    return set(grids) == set(ids) and check([grids[i] for i in ids])


def comparison_context(turn, report, question):
    """Explain only the exact, complete, cited comparison the reader sees."""
    kind = (turn.intake.get("comparison_plan") or {}).get("kind")
    count = {"mix": 2, "swing": 3}.get(kind)
    if (not count or len(turn.measured_by_code) != count or report.get("question_shape") == "check"
            or any(report.get(k) for k in ("evidence_status", "stopped", "answered_early", "partial"))
            or (report.get("contradiction_report") or {}).get("count")):
        return ""
    original = [json.loads(body) for _, body in turn.measured_by_code]
    if any(g.get(k) for g in original for k in ("too_few", "first_change_missing", "not_the_declared_measure")):
        return ""
    ids = [g["result_id"] for g in original]
    phases = [p for p in report.get("phases", []) if p.get("phase_id") != "intake"]
    if not certified_grids(kind, ids, phases, report.get("exhibits") or []):
        return ""
    by_id = {p["findings"][0]["finding_id"]: p["findings"][0] for p in phases}
    for source in original:
        shown = by_id[source["result_id"]]
        if (shown.get("partial") or shown["columns"] != source["columns"] or shown["rows"] != source["rows"]):
            return ""
    said = "\n".join(report.get(k) or "" for k in ("headline", "executive_summary", "closing_summary"))
    if kind == "swing":
        from pramanyx.answer.calculation_steps import swing_steps
        return swing_steps(question, [by_id[i] for i in ids], said)
    from pramanyx.answer.weighting import weighting_note
    detail = by_id[ids[1]]
    return weighting_note(question, detail["columns"], detail["rows"], said, groups=by_id[ids[0]])
