"""Explain a two-period percentage from additive counts. No causal inference.

Symmetric rate decomposition (Kitagawa). The rate effect holds weights at
their two-period mean. The mix effect holds segment rates at their mean.
Their sum is the exact change in the ratio of totals, in percentage points.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import re

D = Decimal
NAME = r"[A-Za-z_][A-Za-z0-9_]*"


def counts(metric):
    # Admit only simple percentages over two additive columns. No averages
    # of averages, windowed metrics, distinct users or joined populations.
    formula = (metric.measure or metric.sql).strip()
    match = re.fullmatch(
        rf"100(?:\.0+)?\s*\*\s*SUM\(\s*({NAME})\s*\)\s*/\s*"
        rf"NULLIF\(\s*SUM\(\s*({NAME})\s*\)\s*,\s*0\s*\)", formula, re.I)
    if not match or match[1].lower() == match[2].lower():
        return None
    return match.groups()


def statement(metric, data, periods, where):
    num, den = counts(metric)
    dim = data["dimension"]
    # Keep excluded rows only as counts, never as part of the denominator.
    excluded = f"{dim} = '{data['value']}'" if data.get("value") else "1 = 0"
    return (f"SELECT CASE WHEN {periods[0]} THEN 1 ELSE 2 END AS period_id, "
            f"{dim} AS segment, CASE WHEN {excluded} THEN 1 ELSE 0 END AS omitted, "
            f"SUM({num}) AS numerator, SUM({den}) AS denominator, "
            f"SUM(CASE WHEN {num} IS NULL OR {den} IS NULL OR {num} < 0 OR {den} < 0 "
            f"THEN 1 ELSE 0 END) AS incomplete FROM {metric.source or metric.tables[0]} "
            f"WHERE {where} GROUP BY 1, 2, 3 ORDER BY 1, 2")


def _number(x):
    return format(x.quantize(D("0.01")), "f").rstrip("0").rstrip(".")


def explain(result, metric, data):
    if (result.get("error") or result.get("caveats") or result.get("truncated")
            or [str(c).lower() for c in result.get("columns", [])] !=
            ["period_id", "segment", "omitted", "numerator", "denominator", "incomplete"]):
        return None, "The full segment breakdown could not be verified."
    groups = [{}, {}]
    omitted = False
    try:
        for period, segment, skip, n, d, bad in result["rows"]:
            if segment is None or str(segment).strip().lower() in ("", "none", "null"):
                return None, "Some records have no segment. Check coverage before comparing."
            if str(skip) == "1":
                omitted = True
                continue
            if str(period) not in ("1", "2") or str(skip) != "0" or int(bad):
                raise ValueError
            group = groups[int(period) - 1]
            n, d = D(str(n)), D(str(d))
            if (not n.is_finite() or not d.is_finite() or n < 0 or d <= 0 or str(segment) in group
                    or n != int(n) or d != int(d) or max(n, d) > 2**53 - 1):
                raise ValueError
            group[str(segment)] = (n, d)
    except (TypeError, KeyError, ValueError, InvalidOperation):
        return None, "Check missing counts, duplicate segments and zero denominators."
    if data.get("value") and not omitted:
        return None, "No matching rows were found. Check the spelling and case of the value."
    if not groups[0] or groups[0].keys() != groups[1].keys():
        return None, "The segments differ between periods. Check new or missing groups before attributing the change."
    totals = [(sum(n for n, d in g.values()), sum(d for n, d in g.values())) for g in groups]
    rates = [100*n/d for n, d in totals]
    change = rates[1] - rates[0]
    drivers, mix, within = [], D(0), D(0)
    for key, (a, b) in groups[0].items():
        c, d = groups[1][key]
        old, new = 100*a/b, 100*c/d
        w0, w1 = b/totals[0][1], d/totals[1][1]
        performance = (new-old)*(w0+w1)/2
        composition = (w1-w0)*(old+new)/2
        mix += composition
        within += performance
        drivers.append(dict(segment=key, before=float(old), after=float(new),
                            previousCount=int(a), currentCount=int(c), previousBase=int(b), currentBase=int(d),
                            rateEffect=float(performance), mixEffect=float(composition),
                            contribution=float(performance + composition)))
    if abs(mix + within - change) > D("0.0000001"):
        return None, "The breakdown does not reconcile to the total change."
    drivers.sort(key=lambda x: x["contribution"], reverse=change > 0)
    top = drivers[0]
    num, den = [s.replace("_", " ") for s in counts(metric)]
    dim = data["dimension"].replace("_", " ")
    headline = f"{metric.label} {'fell' if change < 0 else 'rose' if change > 0 else 'went'} from {_number(rates[0])}% to {_number(rates[1])}%"
    share = D(str(top["contribution"])) / change * 100 if change else None
    if change and len(drivers) > 1:
        lead = (f"{top['segment']} accounted for {_number(share)}% of the net "
                f"{'decline' if change < 0 else 'increase'} "
                f"({_number(abs(D(str(top['contribution']))))} of {_number(abs(change))} percentage points).")
    elif change:
        lead = f"Only {top['segment']} remained in the comparison."
    else:
        lead = "The overall rate was unchanged."
    stable = all(x["previousBase"] == x["currentBase"] for x in drivers)
    if change and all(x["before"] == x["after"] for x in drivers):
        lead = f"The shift in {dim} mix explains the full change. Every group’s rate held steady."
        old_share = 100 * D(top["previousBase"]) / totals[0][1]
        new_share = 100 * D(top["currentBase"]) / totals[1][1]
        explanation = (f"{top['segment']} converted at {_number(D(str(top['before'])))}% in both periods. "
                       f"Its share of the total went from {_number(old_share)}% to {_number(new_share)}%.")
    elif stable:
        unit = "deliveries" if den == "delivered" else den
        evidence = (f"{top['segment']} went from {_number(D(str(top['before'])))}% to "
                    f"{_number(D(str(top['after'])))}% on {top['currentBase']:,} {unit} in each period.")
        if change and len(drivers) > 1:
            part = abs(top["previousCount"] - top["currentCount"])
            net = abs(totals[0][0] - totals[1][0])
            lead = (f"{top['segment']} accounted for {part:,} of the {net:,} "
                    f"{'lost' if change < 0 else 'additional'} {num} ({_number(share)}% of the net change).")
        explanation = f"{evidence} Both {unit} and the {dim} mix held steady."
    else:
        explanation = (f"Changes in rates within groups contributed {_number(within)} percentage points. "
                       f"Changes in the {dim} mix contributed {_number(mix)} percentage points.")
    return dict(headline=headline, summary=lead + " " + explanation, dimension=dim, numerator=num, denominator=den,
                periods=data["periods"], before=float(rates[0]), after=float(rates[1]), drivers=drivers,
                mix=float(mix), within=float(within), change=float(change)), ""
