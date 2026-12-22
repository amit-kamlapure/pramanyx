"""Owner-approved validation studies. Only the coordinator handles outcomes and decisions."""
from __future__ import annotations

import csv
import io
import json
import math
import platform
import subprocess
import sys
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from pramanyx.evals import benchmark_history as history
from pramanyx.evals import cohort, reliability, store, study_worker

PREFIX = history.RELIABILITY_PREFIX + "study-"
WORKER = Path(study_worker.__file__).resolve()
CODE = cohort.fingerprint([WORKER.read_text(), Path(__file__).read_text(), reliability.CODE])
POOL = ThreadPoolExecutor(max_workers=6, thread_name_prefix="study")


class Agreement(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)
    source: str = Field(min_length=1, max_length=160)
    target: str = Field(min_length=3, max_length=240)
    budget: int = Field(ge=1, le=10_000_000)
    min_gain: float = Field(ge=0, le=1)
    max_ms: float = Field(gt=0, le=60000)
    approved: Literal[True]


class Forecast(Agreement):
    kind: Literal["forecast"]
    question: str = Field(min_length=3, max_length=600)
    horizon: int = Field(ge=1, le=3650)
    as_of: date
    capacity: int = Field(ge=1, le=5000)
    false_cost: float = Field(ge=0, le=1e9)
    max_cost: float = Field(ge=0, le=1e12)
    csv_text: str = Field(max_length=500000)
    methods: list[Literal["centroid", "logistic", "signal"]] = Field(min_length=1, max_length=3)

    @field_validator("methods")
    @classmethod
    def distinct(cls, value):
        if len(set(value)) != len(value):
            raise ValueError("Choose distinct trials.")
        return value


class Prompts(Agreement):
    kind: Literal["prompts"]
    rule: str = Field(min_length=1, max_length=300)
    original: str = Field(min_length=1, max_length=4000)
    revision: str = Field(min_length=1, max_length=4000)
    csv_text: str = Field(min_length=1, max_length=100000)


def _text(plan):
    try:
        reader = csv.DictReader(io.StringIO(plan.csv_text.lstrip("\ufeff")), strict=True)
        rows = list(reader)
        if (reader.fieldnames != ["id", "text", "label"] or not 2 <= len(rows) <= 500
                or any(None in r or not (r["id"] or "").strip() or len(r["id"]) > 80
                       or not study_worker.words(r["text"] or "") for r in rows)
                or len({r["id"] for r in rows}) != len(rows)
                or len({r["text"].casefold().strip() for r in rows}) != len(rows)
                or {r["label"] for r in rows} != {"0", "1"}):
            raise ValueError
    except (ValueError, csv.Error) as exc:
        raise HTTPException(422, "Use id,text,label with 2–500 unique validation cases and both labels 0 and 1.") from exc
    try:
        for prompt in (plan.original, plan.revision):
            study_worker.examples(prompt)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if not study_worker.words(plan.rule) or plan.original == plan.revision:
        raise HTTPException(422, "Provide a keyword rule and two different prompts.")
    inputs = [r["text"] for r in rows]
    jobs = []
    for method in ("rule", "original", "revision"):
        instruction = getattr(plan, method)
        # One local credit per input word, including the instructions on every case.
        cost = sum(len(study_worker.words(v)) for v in inputs) + len(rows)*len(study_worker.words(instruction))
        jobs.append((cost, dict(method=method, inputs=inputs, instruction=instruction)))
    return rows, jobs


def _forecast(plan):
    if not plan.csv_text:
        return [], [], [], [f"No approved cohort with complete {plan.horizon}-day outcomes. Supply a dated snapshot."]
    report, parts = cohort.inspect(cohort.Cohort(csv_text=plan.csv_text, as_of=plan.as_of, max_age=7))
    if report["errors"]:
        return [], [], [], report["errors"][:8]
    source = csv.DictReader(io.StringIO(plan.csv_text.lstrip("\ufeff")))
    for raw in source:
        row = {k.strip(): v.strip() for k, v in raw.items()}
        if (date.fromisoformat(row["label_at"])-date.fromisoformat(row["predict"])).days != plan.horizon:
            return [], [], [], [f"The labels do not cover the confirmed {plan.horizon}-day horizon. Do not relabel a shorter outcome."]
    train, validation = parts["train"], parts["tune"]
    jobs = []
    for method in ["current", *plan.methods]:
        payload = dict(method=method, inputs=[r["x"] for r in validation])
        if method in ("centroid", "logistic"):
            payload.update(train=[r["x"] for r in train], labels=[r["label"] for r in train])
        jobs.append((len(validation), payload))
    return validation, jobs, report["features"], []


def _execute(payload):
    # One disposable interpreter per method. No inherited service env, API object,
    # validation answers, case identifiers, final snapshot, handles or approval channel.
    with tempfile.TemporaryDirectory(prefix="study-") as temp:
        result = subprocess.run([sys.executable, "-I", "-S", str(WORKER)], input=json.dumps(payload).encode(),
                                cwd=temp, env={}, capture_output=True, check=True, close_fds=True, timeout=15)
    data = json.loads(result.stdout)
    if (set(data) != {"model", "scores", "pid", "ms", "denied"} or data["denied"] != ["files", "network"]
            or len(data["scores"]) != len(payload["inputs"]) or not all(map(math.isfinite, data["scores"]))):
        raise ValueError("Invalid worker receipt")
    return data


def _score(plan, rows, result):
    values = result.pop("scores")
    if isinstance(plan, Forecast):
        selected = reliability._selected([dict(r, rank=x) for r, x in zip(rows, values)], "rank", plan.capacity)
        hits = sum(r["label"] for r in rows if r["id"] in selected)
        return dict(quality=hits/sum(r["label"] for r in rows), cost=(len(selected)-hits)*plan.false_cost,
                    precision=hits/len(selected), predictions=values)
    misses = [r["id"] for r, x in zip(rows, values) if int(r["label"]) != x]
    return dict(quality=1-len(misses)/len(rows), misses=misses, predictions=values)


def _decide(plan, results):
    if not results:
        return "none", ["Budget too low for the approved baseline. No trial started."]
    baseline = best = results[0]
    reasons = []
    if isinstance(plan, Prompts):
        reasons.append("Text classification uses example-conditioned unigram language models. The keyword rule needs no examples.")
        if len(results) < 3:
            reasons.append("Prompt comparison incomplete. Keep the original.")
        else:
            original, candidate = results[1:]
            regressions = sorted(set(candidate["misses"]) - set(original["misses"]))
            candidate["regressions"] = regressions
            if regressions:
                reasons.append("Keep the original. The revision regressed on " + ", ".join(regressions) + ".")
            elif (candidate["quality"] <= original["quality"]
                  or candidate["quality"]-original["quality"] < plan.min_gain or candidate["ms"] > plan.max_ms):
                reasons.append("Keep the original. The revision did not clear the gain and latency limits.")
            else:
                reasons.append("The revision improves validation accuracy without losing any previously correct case.")
                candidate["preferred"] = True
    else:
        reasons.append("Structured scores support classical ML. No text is needed. Compare weekly recall against the approved rule.")
    for result in results[1:]:
        if result["method"] == "revision" and not result.get("preferred"):
            continue
        if (result["ms"] > plan.max_ms or (isinstance(plan, Forecast) and result["cost"] > plan.max_cost)
                or result["quality"]-baseline["quality"] < plan.min_gain):
            continue
        if result["quality"] > best["quality"]:
            best = result
    if best == baseline and (baseline["ms"] > plan.max_ms or (
            isinstance(plan, Forecast) and baseline["cost"] > plan.max_cost)):
        reasons.append("The approved baseline also exceeds the limits. No eligible method.")
        return "none", reasons
    if best == baseline:
        reasons.append("Keep the approved rule. No eligible alternative achieved a sufficient quality gain.")
    else:
        reasons.append(f"Prefer {best['method']} for independent review. It achieved the highest eligible validation quality.")
    return best["method"], reasons


def run(reader, plan, allow_training):
    if isinstance(plan, Forecast):
        rows, jobs, features, skip = _forecast(plan)
    else:
        rows, jobs = _text(plan)
        features, skip = [], []
    remaining, reserved = plan.budget, []
    for cost, payload in jobs:
        if cost > remaining:
            break
        remaining -= cost
        reserved.append((cost, payload))
    if reserved:
        allow_training()
    key = PREFIX + uuid.uuid4().hex
    terms = plan.model_dump(mode="json", exclude={"csv_text"})
    revision = cohort.fingerprint([CODE, terms, plan.csv_text])
    # Write intent and the full reservation before submitting a single worker.
    record = dict(id=key, revision=revision, terms=terms, owner=reader.scope[2], code=CODE,
                  environment=platform.python_version(), snapshot=cohort.fingerprint(plan.csv_text),
                  cases=len(rows), spent=plan.budget-remaining, stopped=[p["method"] for _, p in jobs[len(reserved):]])
    reliability._save(reader, key+"-plan", len(rows), agreement=record)
    submissions = [(cost, job["method"], POOL.submit(_execute, job)) for cost, job in reserved]
    results = []
    for cost, method, future in submissions:
        try:
            result = future.result()
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            raise HTTPException(409, "Isolated trial failed. No candidate accepted.") from exc
        metrics = _score(plan, rows, result)
        results.append(dict(method=method, units=cost, **result, **metrics))
    choice, reasons = ("none", skip) if skip else _decide(plan, results)
    if record["stopped"]:
        reasons.append("Budget stop. Remaining trials were not dispatched.")
    record.update(choice=choice, reasons=reasons, results=results, skipped=bool(skip), features=features,
                  validation=[dict(id=r["id"], label=int(r["label"]), week=r.get("week")) for r in rows])
    reliability._save(reader, key, len(rows), study=record)
    return record


def read(reader, key):
    if key.startswith(PREFIX) and len(key) == len(PREFIX)+32:
        saved = reliability._read(reader, key)
        if saved and "study" in saved:
            return saved["study"]
    raise HTTPException(404, "Study unavailable in this workspace or access has changed.")


def recent(reader):
    with closing(store._connect()) as db:
        rows = db.execute(f"SELECT id, created_at FROM eval_benchmark_reports WHERE {history._WHERE} "
                          "AND id LIKE ? AND id NOT LIKE ? ORDER BY created_at DESC LIMIT 25",
                          (*reader.scope, PREFIX+"%", "%-plan")).fetchall()
    return [dict(row) for row in rows]
