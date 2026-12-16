"""Three-factor Shapley decomposition of a verified, governed scalar delta."""
from __future__ import annotations

import json
from fractions import Fraction
from itertools import permutations, product

from pramanyx.db.metric_snapshot import load, parts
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


def _run(sources, queries):
    import duckdb
    # Only validated expressions and typed, bound values reach this ephemeral
    # engine. No live database, user functions, extensions or external files.
    results = {}
    with duckdb.connect(config={"enable_external_access": False, "threads": 1, "memory_limit": "128MB"}) as db:
        for i, source in enumerate(sources):
            materialize(db, source, i)
        for d, f, i in product(range(2), repeat=3):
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
        if missing:
            return None, " ".join(missing) + " The difference is known, but its causes cannot be replayed."
        changed = sorted(c for c in needed if types[0][c] != types[1][c])
        if changed:
            return None, "Column types differ for " + ", ".join(changed) + ". Attribution withheld."
        values = _run(sources, queries)
        if values is None:
            return None, "A counterfactual returned NULL. It cannot be treated as zero."
        if (values[0, 0, 0] != Fraction(left["value"]) or values[1, 1, 1] != Fraction(right["value"])):
            return None, "Replay failed to reproduce both saved values. Attribution withheld."
        result = allocate(values)
        result["inputs"] = [{"definition": q[1], "filters": q[2].removeprefix("WHERE ") or "All rows",
                             "source": q[0], "version": side["source_version"]}
                            for q, side in zip(queries, (left, right))]
        return result, "Both saved answers reproduced. Interactions are shared across the factors."
    except Exception as exc:
        tolerate(exc, "counterfactuals unavailable", counter="comparison.replay")
        return None, "The saved versions could not be replayed safely."
