"""Private, deterministic weekly ranking trial and independent receipt audit.

Only the fixed evaluator sees final rows. There is no deployment or contact action.
"""
from __future__ import annotations

import json
import math
import platform
import time
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean, pvariance

from fastapi import HTTPException
from pydantic import BaseModel, Field

from pramanyx.evals import benchmark_history as history
from pramanyx.evals import cohort, store
from pramanyx.secretvault import decrypt_secret, is_encrypted

METHODS = ("current", "simple", "candidate")
PREFIX = history.RELIABILITY_PREFIX
CODE = cohort.fingerprint([Path(p).read_text() for p in (__file__, cohort.__file__)])


class Claim(BaseModel):
    run_id: str = Field(max_length=100)
    score: float = Field(allow_inf_nan=False)


def _save(reader, key, count, **body):
    run = dict(id=key, at=datetime.now(timezone.utc).isoformat(), total=count,
               connection="", agent_id="")
    history._save(reader, dict(run=run, summary=dict(counts={}, scored=0), **body), "private")


def _read(reader, key):
    if not key.startswith(PREFIX):
        return None
    with closing(store._connect()) as db:
        row = db.execute(f"SELECT evidence FROM eval_benchmark_reports WHERE {history._WHERE} AND id=?",
                         (*reader.scope, key)).fetchone()
    if not row:
        return None
    payload = decrypt_secret(row["evidence"]) if is_encrypted(row["evidence"]) else None
    if payload:
        saved = json.loads(payload)
        if saved["scope"] == list(reader.scope) and saved["report"]["run"]["id"] == key:
            return saved["report"]
    raise HTTPException(409, "Evidence integrity failed. Release vetoed.")


def _selected(rows, method, capacity):
    weeks = defaultdict(list)
    for r in rows:
        weeks[r["week"]].append(r)
    return {r["id"] for week in weeks.values()
            for r in sorted(week, key=lambda x: (-x[method], x["id"]))[:capacity]}


def _fit(train, tune, capacity):
    """Diagonal nearest-centroid classifier. Tune shrinkage on validation hits only.

    Both metrics have fixed denominators across rankings at the same weekly capacity.
    """
    columns = list(zip(*(r["x"] for r in train)))
    slopes = []
    variances = []
    for col in columns:
        avg = [mean(x for r, x in zip(train, col) if r["label"] == y) for y in (0, 1)]
        slopes.append(avg[1] - avg[0])
        variances.append(max(pvariance(col), 1e-12))
    trials = []
    for power in (1, 0.5):
        weights = [a / b**power for a, b in zip(slopes, variances)]
        rows = [dict(r, candidate=_predict(r, weights)) for r in tune]
        chosen = _selected(rows, "candidate", capacity)
        hits = sum(r["label"] for r in rows if r["id"] in chosen)
        trials.append(dict(hits=hits, weights=weights, power=power))
    return max(trials, key=lambda t: t["hits"])


def _predict(row, weights):
    return sum(x * w for x, w in zip(row["x"], weights))


def _reference(test):
    """Exactly the fields needed to reproduce both baselines and the labels."""
    return [dict(id=r["id"], week=r["week"], segment=r["segment"], label=r["label"],
                 current=r["x"][0], simple=r["x"][1]) for r in test]


def _execute(reader, key, test):
    """Final evaluator reads a sealed candidate. Never accepts weights or scores from the client."""
    locked = _read(reader, key + "-plan")
    fit = _read(reader, key + "-fit")
    reference = _reference(test)
    if (not locked or not fit or fit["pin"] != cohort.fingerprint(locked)
            or locked["receipt"]["test"] != cohort.fingerprint(reference)):
        raise HTTPException(409, "Final cohort or fitted model is unavailable. Release vetoed.")
    plan = locked["receipt"]["plan"]
    start = time.perf_counter_ns()
    scores = [_predict(r, fit["model"]["weights"]) for r in test]
    ms = (time.perf_counter_ns() - start) / 1e6
    predictions = [dict(r, candidate=value) for r, value in zip(reference, scores)]
    chosen = _selected(predictions, "candidate", plan["capacity"])
    hits = sum(r["label"] for r in predictions if r["id"] in chosen)
    total = len(chosen) if plan["metric"] == "precision" else sum(r["label"] for r in predictions)
    _save(reader, key, len(test), pin=cohort.fingerprint(fit), predictions=predictions, score=hits / total, ms=ms)
    return hits / total


def run(reader, body: cohort.Trial):
    report, parts = cohort.inspect(body)
    if report["errors"] or not body.purpose.strip():
        raise HTTPException(422, "Resolve cohort problems and specify the approved purpose before fitting.")
    # The first registration locks these final customer groups, including across CSV reorderings.
    key = PREFIX + cohort.fingerprint(sorted(r["group"] for r in parts["test"]))
    plan = body.model_dump(mode="json", exclude={"csv_text"})
    receipt = dict(plan=plan, revision=report["revision"], splits=cohort.fingerprint(parts),
                   features=report["features"], code=CODE, python=platform.python_version(),
                   test=cohort.fingerprint(_reference(parts["test"])),
                   model="nearest centroid", seed=None, prompt=None, owner=reader.scope[2])
    registration = key + "-plan"
    locked = _read(reader, registration)
    if locked:
        existing = _read(reader, key)
        if locked["receipt"] == receipt and existing:
            return dict(run_id=key, score=existing["score"], receipt=receipt, at=locked["run"]["at"])
        raise HTTPException(409, "This final cohort was reserved. Use fresh customers for a new trial.")
    count = len(parts["test"])
    try:
        _save(reader, registration, count, receipt=receipt)
    except Exception as exc:
        raise HTTPException(409, "Could not reserve this final cohort. No fit was started.") from exc
    locked = _read(reader, registration)
    if not locked or locked["receipt"] != receipt:
        raise HTTPException(409, "Registration unavailable. No fit was started.")
    model = _fit(parts["train"], parts["tune"], body.capacity)
    _save(reader, key + "-fit", len(parts["train"]), pin=cohort.fingerprint(locked), model=model)
    score = _execute(reader, key, parts["test"])
    return dict(run_id=key, score=score, receipt=receipt, at=locked["run"]["at"])


def _audit(rows, plan, ms):
    """Rebuild queues independently of fitting and of the execution scorer."""
    weeks = defaultdict(list)
    positives = Counter()
    for r in rows:
        weeks[r["week"]].append(r)
        positives[r["segment"]] += r["label"]
    results = {}
    reasons = []
    for method in METHODS:
        selected = []
        for week in weeks.values():
            ordered = sorted(sorted(week, key=lambda r: r["id"]), key=lambda r: r[method], reverse=True)
            selected.extend(ordered[:plan["capacity"]])
        found = Counter(r["segment"] for r in selected if r["label"])
        hits = sum(found.values())
        results[method] = dict(reviewed=len(selected), hits=hits, recall=hits / sum(positives.values()),
                               precision=hits / len(selected), cost=(len(selected)-hits)*plan["false_cost"],
                               segments={s: found[s]/n if n else None for s, n in positives.items()})
    candidate = results["candidate"]
    metric = plan["metric"]
    # For independent weeks, paired hit differences are bounded by ±min(slots, positives).
    # Hoeffding with two one-sided comparisons, family-wise error at most 5%.
    denom = sum(positives.values()) if metric == "recall" else candidate["reviewed"]
    bounds = [min(plan["capacity"], sum(r["label"] for r in w)) for w in weeks.values()]
    margin = math.sqrt(2 * math.log(40) * sum(b*b for b in bounds)) / denom
    lower = {}
    for baseline in METHODS[:2]:
        gain = candidate[metric] - results[baseline][metric]
        lower[baseline] = max(-1, gain - margin)
        if lower[baseline] <= plan["min_gain"]:
            reasons.append(f"Gain over {baseline} is uncertain or too small.")
    if candidate["cost"] > plan["max_cost"]:
        reasons.append("False alarm cost exceeds the limit.")
    if ms > plan["max_ms"]:
        reasons.append("Batch scoring time exceeds the limit.")
    for s, recall in candidate["segments"].items():
        if recall is None or recall < plan["min_segment"]:
            reasons.append(f"{s} recall is unmeasurable or below the limit.")
    return dict(results=results, lower=lower, weeks=len(weeks), reasons=reasons)


def verify(reader, claim: Claim):
    veto = dict(verified=False, keep_current=True)
    key = claim.run_id
    run = _read(reader, key)
    locked = _read(reader, key + "-plan")
    fit = _read(reader, key + "-fit")
    if (not run or not locked or not fit or fit.get("pin") != cohort.fingerprint(locked)
            or run.get("pin") != cohort.fingerprint(fit)):
        return dict(veto, reasons=["Run or pinned registration missing, changed or withheld. Release vetoed."])
    receipt = locked["receipt"]
    rows = run["predictions"]
    reference = [{k: v for k, v in r.items() if k != "candidate"} for r in rows]
    if (receipt["code"] != CODE or receipt["test"] != cohort.fingerprint(reference)
            or len(rows) != locked["run"]["total"]
            or len({r["id"] for r in rows}) != len(rows)):
        return dict(veto, reasons=["Code or prediction set changed. Release vetoed."])
    audit = _audit(rows, receipt["plan"], run["ms"])
    score = audit["results"]["candidate"][receipt["plan"]["metric"]]
    valid = score == run["score"] == claim.score
    if not valid:
        audit["reasons"].insert(0, "Reported score differs from pinned predictions. Release vetoed.")
    return dict(**audit, verified=valid, keep_current=bool(audit["reasons"]), score=score,
                receipt=receipt, at=locked["run"]["at"], ms=run["ms"], predictions=rows,
                prediction_hash=cohort.fingerprint(rows), model=fit["model"], run_id=key, executed=run["run"]["at"])
