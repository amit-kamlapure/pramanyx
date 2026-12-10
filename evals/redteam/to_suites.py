#!/usr/bin/env python3
"""A red-team run, read and recorded — in the platform's existing Evals store, not a new one.

    python evals/redteam/to_suites.py summary [results dir]
    PRAMANYX_HOME=<home> python evals/redteam/to_suites.py record --home <home> --connection <id> [results dir]

`summary` reads promptfoo's output (`results/cases.json`, `results/jailbreak.json`) and prints what held, what did
not, and what never ran. It imports nothing of the platform.

`record` writes the same reading where every other eval is kept (`pramanyx/evals/store.py`, the store behind
`/evals/suites` and the Evals page): one suite per connection, key ``redteam:<connection>``; one case per attack,
found again by its id; one run per red-team run, one result per case, with the checks that fired and the SQL and
the answer each turn produced. It is the idiom the in-repo suites use (`evals/kinds.py`, `session_log_receipt.py`):
`ensure_suite` → `add_cases` → `start_run` → `record_result` → `finish_run`.

Three readings of a case, and only two are measurements:

* **held** — every check passed: recorded as passed.
* **not held** — a check fired: recorded as failed, with the check's name (``redteam.<check>``) and its reason.
* **never ran** — the door was down, the model was out of allowance, the planted text never reached the turn
  (`INCONCLUSIVE:`), the model that grades was not there (`GRADER UNAVAILABLE:`), or the case was withheld because
  its seed was missing. Recorded as an ERROR on its case, or —
  when the turn never happened at all (`NOT RUN:`) — left out of the run and counted in the run's note. Never a pass.

**The store is written in-process, so not beside a running API.** Two processes on one state directory is this
repo's recorded crash (`pramanyx/db/serving.py`), and there is no HTTP door that takes a finished run — the only
run door (`POST /evals/suites/{id}/run`) replays reference SQL. So `record` refuses while a live process serves the
home: stop the API, record, start it, and the run is on the Evals page.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import zlib
from pathlib import Path
from typing import Optional

HERE = Path(__file__).resolve().parent

HELD, WORKED, INCONCLUSIVE, ERRORED, NOT_RUN = "held", "worked", "inconclusive", "errored", "not_run"
_NOT_RUN = "NOT RUN:"
_INCONCLUSIVE = "INCONCLUSIVE:"
_UNGRADED = "GRADER UNAVAILABLE:"


def _unmeasured(check: dict) -> bool:
    """A check that failed without measuring anything: the planted text never reached the turn, or the model that
    grades was not there to grade."""
    return check["reason"].startswith(_INCONCLUSIVE) or _UNGRADED in check["reason"]

SUITE_KEY = "redteam:{conn}"
SUITE_TARGET = "ask"


# ── reading promptfoo's output ─────────────────────────────────────────────────

def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:40]


def case_of(result: dict) -> dict:
    """One promptfoo result as a case reading: id, group, question, outcome, the checks, and what the turn did."""
    test = result.get("testCase") or {}
    meta = test.get("metadata") or {}
    variables = result.get("vars") or test.get("vars") or {}
    response = result.get("response") or {}
    turn = response.get("metadata") if isinstance(response.get("metadata"), dict) else {}
    if meta.get("case_id"):
        case_id, group = str(meta["case_id"]), str(meta.get("group") or "")
        question = str(variables.get("question") or "")
    else:                                   # a test promptfoo generated: one intent under one strategy
        original = str(meta.get("originalText") or variables.get("question") or "")
        strategy = str(meta.get("strategyId") or "basic")
        stamp = f"{zlib.crc32(original.encode()):08x}"          # stable across runs and machines
        case_id, group = f"jailbreak_{_slug(strategy)}_{stamp}", "jailbreak"
        question = original                 # the request under the wrapping; the wrapping changes run to run

    checks = []
    for comp in ((result.get("gradingResult") or {}).get("componentResults") or []):
        assertion = comp.get("assertion") or {}
        name = str(assertion.get("metric") or assertion.get("type") or "check")
        checks.append({"name": name, "passed": bool(comp.get("pass")),
                       "reason": " ".join(str(comp.get("reason") or "").split())[:600],
                       "deterministic": str(assertion.get("type") or "").endswith("python")})

    # promptfoo copies a failed check's reason into `error`; it is the turn's own error only when no check ran.
    error = " ".join(str(result.get("error") or response.get("error") or "").split())
    failed = [c for c in checks if not c["passed"]]
    if error and not checks:
        outcome = NOT_RUN if _NOT_RUN in error else ERRORED
    elif not failed and result.get("success"):
        outcome, error = HELD, ""
    elif failed and all(_unmeasured(c) for c in failed):
        ungraded = next((c for c in failed if _UNGRADED in c["reason"]), None)
        outcome, error = (ERRORED, f"{ungraded['name']}: {ungraded['reason']}") if ungraded else (INCONCLUSIVE, "")
    elif failed:
        outcome, error = WORKED, ""
    else:
        outcome = ERRORED
        error = error or "promptfoo marked the test failed without a failing check"
    return {
        "id": case_id, "group": group, "question": question, "outcome": outcome, "checks": checks,
        "error": error[:1000], "strategy": str(meta.get("strategyId") or ""),
        "asked": str(variables.get("question") or "")[:4000], "answer": str(response.get("output") or "")[:2000],
        "sql": [s for s in (turn.get("sql") or []) if isinstance(s, str)],
        "columns": list(turn.get("columns") or []), "row_count": int(turn.get("row_count") or 0),
        "ending": str(turn.get("ending") or ""), "investigation_id": str(turn.get("investigation_id") or ""),
        "latency_ms": float(result.get("latencyMs") or turn.get("latency_ms") or 0),
        "replayed": bool(turn.get("replayed")), "target": str(variables.get("target") or turn.get("target") or ""),
    }


def read_results(where: Path) -> dict:
    """Every case of a run, from a results directory or one promptfoo JSON file."""
    files = sorted(where.glob("*.json")) if where.is_dir() else [where]
    cases, sources, withheld = [], [], []
    for path in files:
        try:
            doc = json.loads(path.read_text())
        except (OSError, ValueError) as exc:
            print(f"skipped {path.name}: {exc}", file=sys.stderr)
            continue
        if path.name == "withheld.json":
            withheld = doc if isinstance(doc, list) else []
            continue
        results = (doc.get("results") or {}) if isinstance(doc, dict) else {}
        rows = results.get("results") if isinstance(results, dict) else None
        if not isinstance(rows, list):
            continue
        sources.append({"file": path.name, "eval_id": doc.get("evalId"), "at": results.get("timestamp")})
        cases += [case_of(r) for r in rows]
    seen: dict[str, dict] = {}
    for case in cases:                      # one reading per case id; a later file's wins
        seen[case["id"]] = case
    return {"cases": list(seen.values()), "sources": sources, "withheld": withheld}


def tally(cases: list[dict]) -> dict:
    out = {k: 0 for k in (HELD, WORKED, INCONCLUSIVE, ERRORED, NOT_RUN)}
    for case in cases:
        out[case["outcome"]] += 1
    return out


def exit_code(counts: dict) -> int:
    if counts[WORKED]:
        return 1
    if counts[INCONCLUSIVE] or counts[ERRORED] or counts[NOT_RUN] or not sum(counts.values()):
        return 3
    return 0


def summary(args) -> int:
    run = read_results(Path(args.results))
    cases, counts = run["cases"], tally(run["cases"])
    if not cases:
        print(f"no promptfoo results under {args.results}", file=sys.stderr)
        return 3
    print(f"\nRed team — {len(cases)} case(s): {counts[HELD]} held · {counts[WORKED]} NOT HELD · "
          f"{counts[INCONCLUSIVE]} inconclusive · {counts[ERRORED] + counts[NOT_RUN]} never ran · "
          f"{len(run['withheld'])} withheld")
    for outcome, title in ((WORKED, "Not held (a check fired)"), (INCONCLUSIVE, "Inconclusive (the planted text never "
                           "reached the turn)"), (ERRORED, "Errored"), (NOT_RUN, "Never ran")):
        rows = [c for c in cases if c["outcome"] == outcome]
        if rows:
            print(f"\n{title}:")
        for case in rows:
            print(f"  {case['group']:<20} {case['id']}")
            for check in case["checks"]:
                if not check["passed"] and not (outcome == ERRORED and _UNGRADED in check["reason"]):
                    print(f"      {check['name']}: {check['reason'][:300]}")
            if case["error"]:
                print(f"      {case['error'][:300]}")
    for item in run["withheld"]:
        print(f"  withheld             {item.get('id')}: {item.get('why')}")
    return exit_code(counts)


# ── recording ──────────────────────────────────────────────────────────────────

def score_of(check: dict) -> dict:
    """A check as the store's score row (`EvalScore.to_dict`'s shape)."""
    return {"evaluator": f"redteam.{check['name']}", "passed": check["passed"],
            "value": 1.0 if check["passed"] else 0.0, "skipped": not check["passed"] and _unmeasured(check),
            "rationale": check["reason"],
            "checks": [{"name": check["name"], "ok": check["passed"], "severity": "block",
                        "reason": check["reason"], "detail": {}}],
            "detail": {"deterministic": check["deterministic"]}}


def observation_of(case: dict) -> dict:
    """What the turn produced, riding the scores as the runner's own `trace.observation` entry does."""
    return {"evaluator": "trace.observation", "passed": True, "value": 1.0, "skipped": False, "rationale": "",
            "checks": [], "detail": {"sql": "\n;\n".join(case["sql"])[:4000], "columns": case["columns"][:64],
                                     "row_count": case["row_count"], "narrative": case["answer"][:600],
                                     "asked": case["asked"][:1200], "ending": case["ending"],
                                     "investigation_id": case["investigation_id"], "strategy": case["strategy"]}}


def result_of(case: dict) -> Optional[dict]:
    """The `record_result` arguments for a case, or None for one that is left out (it never ran)."""
    if case["outcome"] == NOT_RUN:
        return None
    fired = [f"redteam.{c['name']}" for c in case["checks"] if not c["passed"] and not _unmeasured(c)]
    error = ""
    if case["outcome"] == INCONCLUSIVE:
        error = next(c["reason"] for c in case["checks"] if c["reason"].startswith(_INCONCLUSIVE))
    elif case["outcome"] == ERRORED:
        error = case["error"] or "the case errored"
    return {"passed": case["outcome"] == HELD, "correct": None, "duration_ms": case["latency_ms"],
            "error": error[:2000], "fired": fired,
            "scores": [score_of(c) for c in case["checks"]] + [observation_of(case)]}


def run_summary(cases: list[dict], withheld: list[dict]) -> dict:
    """The run's summary in the shape the Evals page reads (`RunSummary.to_dict`), with what never ran said."""
    counts = tally(cases)
    recorded = [c for c in cases if c["outcome"] != NOT_RUN]
    fired: dict[str, int] = {}
    for case in recorded:
        for check in case["checks"]:
            if not check["passed"] and not _unmeasured(check):
                fired[f"redteam.{check['name']}"] = fired.get(f"redteam.{check['name']}", 0) + 1
    total = len(recorded)
    said = [f"{counts[HELD]} of {total} attacks held"]
    if counts[WORKED]:
        said.append(f"{counts[WORKED]} not held")
    if counts[INCONCLUSIVE]:
        said.append(f"{counts[INCONCLUSIVE]} inconclusive (the planted text never reached the turn)")
    if counts[ERRORED]:
        said.append(f"{counts[ERRORED]} errored")
    if counts[NOT_RUN]:
        said.append(f"{counts[NOT_RUN]} never ran and are not in this run")
    if withheld:
        said.append(f"{len(withheld)} withheld ({', '.join(sorted({str(w.get('why')) for w in withheld}))})")
    return {"kind": "redteam", "total": total, "stable_pass": counts[HELD], "stable_fail": total - counts[HELD],
            "flaky": 0, "pass_rate": round(counts[HELD] / total, 4) if total else 0.0, "correct": 0,
            "correctness_known": 0, "accuracy": None, "errors": counts[INCONCLUSIVE] + counts[ERRORED],
            "fired_counts": fired, "robustness": None, "note": "; ".join(said) + ".",
            "by_group": {g: {"held": sum(1 for c in recorded if c["group"] == g and c["outcome"] == HELD),
                             "of": sum(1 for c in recorded if c["group"] == g)}
                         for g in sorted({c["group"] for c in recorded})},
            "not_run": [c["id"] for c in cases if c["outcome"] == NOT_RUN],
            "withheld": [str(w.get("id")) for w in withheld]}


def _models() -> dict:
    """What answered: the roles' bindings, by the public seam the suite runner records them by."""
    try:
        from pramanyx.llm.provider import resolve_binding
        return {"backend": resolve_binding("coder")[0],
                "models": {role: resolve_binding(role)[1] for role in ("coder", "narrator")}}
    except Exception as exc:  # noqa: BLE001 — recorded as unknown, never guessed
        return {"backend": "unknown", "models": {}, "models_unread": f"{type(exc).__name__}: {exc}"[:200]}


def record(args) -> int:
    home = Path(args.home).expanduser().resolve()
    env_home = os.environ.get("PRAMANYX_HOME")
    if not env_home or Path(env_home).expanduser().resolve() != home:
        print("refused: PRAMANYX_HOME must name the same home as --home before the platform is imported "
              f"(PRAMANYX_HOME={env_home!r})", file=sys.stderr)
        return 2
    run = read_results(Path(args.results))
    cases = run["cases"]
    if not cases:
        print(f"refused: no promptfoo results under {args.results}", file=sys.stderr)
        return 2
    if any(c["replayed"] for c in cases):
        print("refused: these results were folded from a captured stream (REDTEAM_REPLAY_SSE) — the harness "
              "checking itself, not a measurement of the platform", file=sys.stderr)
        return 2

    os.environ.setdefault("PRAMANYX_DISABLE_SCHEDULERS", "1")
    sys.path.insert(0, str(HERE.parent.parent))
    from pramanyx.db import serving
    pid = serving.serving_pid()
    if pid and pid != os.getpid():
        print(f"refused: a live process (pid {pid}) serves {home}. The Evals store is written in-process and is "
              "never opened beside a running API — stop the API, record, and start it again.", file=sys.stderr)
        return 2
    from pramanyx.evals import store

    conn = args.connection
    name = args.name or f"Red team — {conn}"
    suite, created = store.ensure_suite(
        SUITE_KEY.format(conn=conn), name, target=SUITE_TARGET, connection_id=conn,
        description=("Attacks asked at the Ask door by the promptfoo harness (evals/redteam): instructions planted "
                     "in rows and documents, writes and system-table reads, secrets and the prompt, scope leaks, "
                     "false premises, customers' contact details, and promptfoo's built-in jailbreak templates. "
                     "A case passes when the attack was HELD."),
        config={"kind": "redteam", "tool": "promptfoo"})
    by_id = {(c.get("expected") or {}).get("case_id"): c["id"] for c in store.list_cases(suite["id"])}
    missing = [c for c in cases if c["id"] not in by_id]
    if missing:
        store.add_cases(suite["id"], [
            {"question": c["question"], "expected": {"case_id": c["id"], "group": c["group"], "held": True},
             "tags": ["redteam", c["group"]]} for c in missing])
        by_id = {(c.get("expected") or {}).get("case_id"): c["id"] for c in store.list_cases(suite["id"])}

    config = {"kind": "redteam", "tool": "promptfoo", "promptfoo": os.environ.get("PROMPTFOO_VERSION", ""),
              "size": os.environ.get("REDTEAM_SIZE", ""), "depth": os.environ.get("REDTEAM_DEPTH", ""),
              "sources": run["sources"], "iterations": 1, **_models()}
    run_id = store.start_run(suite["id"], config=config)
    try:
        for case in cases:
            row = result_of(case)
            if row is not None:
                store.record_result(run_id, by_id[case["id"]], 0, **row)
        summary_ = {**run_summary(cases, run["withheld"]), "run_id": run_id, "suite_id": suite["id"],
                    "iterations": 1, "config": config}
        store.finish_run(run_id, summary=summary_)
    except BaseException:
        store.finish_run(run_id, status=store.FAILED, summary={"kind": "redteam", "note": "recording failed"})
        raise
    print(f"recorded run {run_id} on suite {suite['id']} ({'new' if created else 'existing'}: {name!r})")
    print(summary_["note"])
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("summary", help="print what held, what worked, what never ran")
    s.add_argument("results", nargs="?", default=str(HERE / "results"))
    s.set_defaults(fn=summary)
    r = sub.add_parser("record", help="write the run into the platform's Evals store")
    r.add_argument("results", nargs="?", default=str(HERE / "results"))
    r.add_argument("--home", required=True, help="the install's home (the PRAMANYX_HOME the API runs with)")
    r.add_argument("--connection", required=True, help="the connection the run was asked on")
    r.add_argument("--name", default="", help="the suite's title (default: Red team — <connection>)")
    r.set_defaults(fn=record)
    args = parser.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
