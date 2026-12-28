"""Three-factor Shapley decomposition of a verified, governed scalar delta."""
from __future__ import annotations

import json
from fractions import Fraction
from itertools import permutations, product

from pramanyx.db.metric_snapshot import parts
from pramanyx.semantic.metric_snapshot import load
from pramanyx.kernel.errors import tolerate

FACTORS = ("definition", "filters", "data")


def exact(number):
    """Lossless decimal where possible, including very large values. Never round thirds."""
    d = number.denominator
    places = 0
    while d > 1:
        if d % 2 and d % 5:
            return str(number)
        d //= 2 if d % 2 == 0 else 5
        places += 1
    if not places:
        return str(number)
    digits = str(abs(number.numerator) * 10**places // number.denominator).zfill(places + 1)
    return ("-" if number < 0 else "") + (digits[:-places] + "." + digits[-places:]).rstrip("0")


def allocate(values):
    shares = [Fraction(0)] * 3
    for order in permutations(range(3)):
        state = [0, 0, 0]
        for index in order:
            previous = values[tuple(state)]
            state[index] = 1
            shares[index] += (values[tuple(state)] - previous) / 6
    total = values[(1, 1, 1)] - values[(0, 0, 0)]
    if sum(shares) != total:
        raise ValueError("Unreconciled replay")
    return {"method": "Shapley", "total": exact(total),
            "effects": {key: exact(v) for key, v in zip(FACTORS, shares)},
            "runs": [{"scenario": "".join("AB"[i] for i in state), "value": exact(value)}
                     for state, value in sorted(values.items())]}


def materialize(db, source, index):
    fields = source["fields"]
    rows = [json.loads(row) for row in source["rows"]]
    projections = [f'CAST(unnest(?::VARCHAR[]) AS {kind}) AS "{name}"' for name, kind in fields]
    params = [[row[j] for row in rows] for j in range(len(fields))]
    db.execute(f"CREATE TEMP TABLE s{index} AS SELECT " + ", ".join(projections), params)


def _run(sources, queries, scenarios=None):
    import duckdb
    # Only validated expressions and typed, bound values reach this ephemeral
    # engine. No live database, user functions, extensions or external files.
    results = {}
    with duckdb.connect(config={"enable_external_access": False, "threads": 1, "memory_limit": "128MB"}) as db:
        for i, source in enumerate(sources):
            materialize(db, source, i)
        for d, f, i in (scenarios or product(range(2), repeat=3)):
            measure, where = queries[d][1], queries[f][2]
            value = db.execute(f"SELECT {measure} FROM s{i} {where}").fetchone()[0]
            if value is None:
                return None
            results[d, f, i] = Fraction(str(value))
    return results


def replay(owner, left, right, plans):
    try:
        sources = [load(owner, side["source_version"]) for side in (left, right)]
        if not all(sources):
            return None, "A source version expired or is no longer accessible."
        queries = [parts(p["sql"], period=bool(p["cut"].get("start"))) for p in plans]
        needed = queries[0][3] | queries[1][3]
        types = [{n.lower(): t for n, t in source["fields"]} for source in sources]
        missing = [f"Snapshot {side} lacks {', '.join(sorted(needed - fields.keys()))}."
                   for side, fields in zip("AB", types) if needed - fields.keys()]
        changed = sorted(c for c in needed & types[0].keys() & types[1].keys() if types[0][c] != types[1][c])
        if changed:
            return None, "Column types differ for " + ", ".join(changed) + ". Attribution withheld."
        path = None
        if missing:
            # Exactly one missing crossover is sufficient for an ordered bridge
            # when the definition is fixed. Never fill missing source cells.
            if (len(missing) != 1 or queries[0][:2] != queries[1][:2]
                    or not left.get("plan_verified") or not right.get("plan_verified")
                    or not left.get("definition_digest")
                    or any(left.get(k) != right.get(k) for k in
                           ("definition_digest", "metric", "connection", "schema", "unit"))
                    or any(side.get("count") != 1 or source["connection"] != side.get("connection")
                           or q[3] - fields.keys()
                           for side, source, q, fields in zip((left, right), sources, queries, types))):
                return None, " ".join(missing) + " Complete attribution is unavailable."
            # When A lacks B's filter, first evaluate A on B's data.
            # Reversing the comparison traverses the same scenarios backwards.
            data_first = bool(needed - types[0].keys())
            path = [(0, 0, 0), (0, 0, 1) if data_first else (1, 1, 0), (1, 1, 1)]
        values = _run(sources, queries, path)
        if values is None:
            return None, "A counterfactual returned NULL. It cannot be treated as zero."
        if (values[0, 0, 0] != Fraction(left["value"]) or values[1, 1, 1] != Fraction(right["value"])):
            return None, "Replay failed to reproduce both saved values. Attribution withheld."
        note = "Both saved answers reproduced. Interactions are shared across the factors."
        if path:
            order = ["data", "filters"] if data_first else ["filters", "data"]
            changes = [values[b] - values[a] for a, b in zip(path, path[1:])]
            total = values[path[-1]] - values[path[0]]
            if sum(changes) != total:
                return None, "Ordered replay did not reconcile."
            result = {"method": "Ordered", "order": order, "total": exact(total),
                      "effects": {"definition": "0", **dict(zip(order, map(exact, changes)))},
                      "runs": [{"scenario": "".join("AB"[i] for i in step), "value": exact(values[step])}
                               for step in path]}
            note = (missing[0] + " Only this order can be replayed. The second step includes any interaction.")
        else:
            result = allocate(values)
        result["inputs"] = [{"definition": q[1], "filters": q[2].removeprefix("WHERE ") or "All rows",
                             "source": q[0], "version": side["source_version"]}
                            for q, side in zip(queries, (left, right))]
        return result, note
    except Exception as exc:
        tolerate(exc, "counterfactuals unavailable", counter="comparison.replay")
        return None, "The saved versions could not be replayed safely."
