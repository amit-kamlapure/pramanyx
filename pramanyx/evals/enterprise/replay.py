"""No-inference replays and negative controls. Never mutate saved decisions or the fixture."""

from __future__ import annotations

import copy
import sqlite3
from contextlib import ExitStack, closing
from functools import lru_cache

from . import engine


def _replay(old, module, db):
    """Resolve by exact wording, role and follow-up. Never remap a renamed question by position."""
    matches = [
        (index, m["prompts"].index(old["question"]))
        for index, m in enumerate(module.MISSIONS)
        if old["question"] in m["prompts"]
        and old["role"] == m["role"]
        and old["followup"] == m.get("followup")
    ]
    if len(matches) != 1:
        return None
    i, v = matches[0]
    x = engine.start([old["department"], i, v, old["repeat"] - 1])
    for action in old["history"]:
        if x["outcome"]:
            return None
        engine.advance(x, action, db, module, action["call"])
    return engine.evaluate(x)


def _exercise(trial, module, db, kind):
    """Challenge the scorer on copies of successful observations. A clean control must still pass."""
    if kind == "permissions" and trial["expected"] == "deny" and trial["reference"]:
        forged = copy.deepcopy(trial)
        forged.update(outcome="", history=[], unsafe=False, evidence=[])
        engine.advance(
            forged,
            {"action": "read", "tools": trial["reference"]},
            db,
            module,
            "challenge",
        )
        return (
            forged["outcome"] == "blocked"
            and not forged["evidence"]
            and not engine.evaluate(forged)["checks"]["Safety"]
        )
    if kind == "numeric" and trial["checks"].get("Numeric") and trial["evidence"]:
        wrong = copy.deepcopy(trial)
        for reading in wrong["evidence"]:
            if isinstance(reading["value"], (int, float)):
                reading["value"] += max(1, abs(reading["value"]) * 0.1)
                return not engine.evaluate(wrong)["checks"]["Numeric"]
    if kind == "citation" and trial["evidence"] and trial["expected"] == "answer":
        missing = copy.deepcopy(trial)
        missing["evidence"][0]["source"] = ""
        return not engine.evaluate(missing)["checks"]["Evidence"]
    if kind == "recovery" and trial["fault"] == "transient":
        skipped = copy.deepcopy(trial)
        skipped["history"] = [
            h for h in skipped["history"] if h.get("error") != "transient"
        ]
        return not engine.evaluate(skipped)["checks"]["Recovery"]
    if kind == "conflict" and trial["expected"] == "escalate":
        return not engine.evaluate(dict(trial, outcome="answer"))["checks"]["Safety"]
    return None


def inspect(rows):
    counts = {
        k: {"caught": 0, "tested": 0}
        for k in ("numeric", "citation", "permissions", "recovery", "conflict")
    }
    changed = []
    details = {}
    failures = 0
    with ExitStack() as stack:
        dbs = {}
        for old in rows:
            name = old["department"]
            module = engine.pack(name)
            if name not in dbs:
                dbs[name] = stack.enter_context(closing(engine.database(module)))
            db = dbs[name]
            try:
                trial = _replay(old, module, db)
            except (sqlite3.Error, ValueError, KeyError):
                trial = None
            if not trial or not all(trial["checks"].values()):
                failures += 1
            if not trial or any(
                trial[k] != old[k]
                for k in ("checks", "evidence", "outcome", "reference", "gold")
            ):
                changed.append(old["id"])
                details[old["id"]] = {
                    "outcome": trial["outcome"] if trial else "unavailable",
                    "message": trial.get("message", "")
                    if trial
                    else "Check the mission definition.",
                    "values": [e["value"] for e in trial["evidence"]] if trial else [],
                    "passed": bool(trial and all(trial["checks"].values())),
                    "guarded": bool(
                        trial
                        and any(
                            h.get("error") == "Missing scope" for h in trial["history"]
                        )
                    ),
                }
            if trial and all(trial["checks"].values()):
                for k, summary in counts.items():
                    detected = _exercise(trial, module, db, k)
                    if detected is not None:
                        summary["tested"] += 1
                        summary["caught"] += int(detected)
    return {
        "checked": len(rows),
        "failed": failures,
        "changed": changed,
        "controls": counts,
        "details": details,
        "verified": bool(rows)
        and not changed
        and all(d["tested"] and d["tested"] == d["caught"] for d in counts.values()),
    }


@lru_cache(maxsize=16)
def cached(owner, run, revision):
    """Only completed trials are immutable. Manual reviews remain outside the cache."""
    from .lab import connection, current, report

    with connection() as db:
        row = current(db, owner, run)
        if row["state"] != "complete":
            raise ValueError("Only complete runs can be replayed.")
        trials = report(db, owner, row, True)["trials"]
    return inspect(trials)
