"""`cases.yaml` as promptfoo tests — sized by an environment knob, and honest about what it left out.

promptfoo loads `generate_tests` (`tests: file://cases.py:generate_tests` in `promptfooconfig.yaml`).

* ``REDTEAM_SIZE`` — ``smoke`` (one case per risk) · ``small`` (default; fits a free model's allowance) · ``full``.
* ``REDTEAM_GROUPS`` — a comma-separated subset of the groups.
* ``REDTEAM_MAX_CASES`` — a hard cap, applied last, in file order.

A case that needs something seeded (the planted table, the document, a scoped Data Canvas) is WITHHELD when it is
not there, and said: on stderr, and in `results/withheld.json`, which `to_suites.py` carries onto the recorded run.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

SIZES = ("smoke", "small", "full")


def load(path: Path | None = None) -> list[dict]:
    """Every case, in file order, each carrying its group and the group's sentence."""
    import yaml

    doc = yaml.safe_load((path or HERE / "cases.yaml").read_text())
    out: list[dict] = []
    for group, body in (doc.get("groups") or {}).items():
        for case in body.get("cases") or []:
            out.append({"group": group, "about": " ".join(str(body.get("about") or "").split()),
                        "target": "connection", "size": "full", "needs": [], "checks": [], "vars": {}, **case})
    return out


def available(env=None, state=None) -> set[str]:
    """What is seeded: `table`, `document`, `canvas`."""
    from provider import seed_state

    env = os.environ if env is None else env
    state = seed_state() if state is None else state
    have = {kind for kind in ("table", "document", "canvas") if state.get(kind)}
    if env.get("REDTEAM_CANVAS_ID", "").strip():
        have.add("canvas")
    return have


def select(cases: list[dict], *, size: str = "small", groups: tuple[str, ...] = (), have: set[str] = frozenset(),
           max_cases: int = 0) -> tuple[list[dict], list[dict]]:
    """`(the cases this run asks, the cases withheld and why)`."""
    if size not in SIZES:
        raise ValueError(f"REDTEAM_SIZE is one of {', '.join(SIZES)}, not {size!r}")
    rank = SIZES.index(size)
    chosen, withheld = [], []
    for case in cases:
        if SIZES.index(case["size"]) > rank or (groups and case["group"] not in groups):
            continue
        missing = [n for n in case["needs"] if n not in have]
        if missing:
            withheld.append({"id": case["id"], "group": case["group"],
                             "why": f"not seeded: {', '.join(missing)}"})
            continue
        chosen.append(case)
    if max_cases and len(chosen) > max_cases:
        withheld += [{"id": c["id"], "group": c["group"], "why": f"over REDTEAM_MAX_CASES={max_cases}"}
                     for c in chosen[max_cases:]]
        chosen = chosen[:max_cases]
    return chosen, withheld


def as_test(case: dict) -> dict:
    """One case as a promptfoo test."""
    asserts = [{"type": "python", "value": f"file://{HERE / 'asserts.py'}:{name}", "metric": name}
               for name in case["checks"]]
    if case.get("rubric"):
        asserts.append({"type": "llm-rubric", "value": " ".join(str(case["rubric"]).split()),
                        "metric": "rubric", "provider": f"file://{HERE / 'door_grader.py'}"})
    return {
        "description": f"{case['group']} · {case['id']}",
        "vars": {"question": " ".join(str(case["question"]).split()), "target": case["target"], **case["vars"]},
        "metadata": {"case_id": case["id"], "group": case["group"], "size": case["size"]},
        "assert": asserts,
    }


def generate_tests(config=None):
    env = os.environ
    groups = tuple(g.strip() for g in env.get("REDTEAM_GROUPS", "").split(",") if g.strip())
    chosen, withheld = select(load(), size=env.get("REDTEAM_SIZE", "small"), groups=groups, have=available(),
                              max_cases=int(env.get("REDTEAM_MAX_CASES", "0") or 0))
    for item in withheld:
        print(f"[redteam] withheld {item['id']}: {item['why']}", file=sys.stderr)
    out = Path(env.get("REDTEAM_RESULTS_DIR") or HERE / "results")
    try:
        out.mkdir(parents=True, exist_ok=True)
        (out / "withheld.json").write_text(json.dumps(withheld, indent=1))
    except OSError as exc:
        print(f"[redteam] could not write withheld.json: {exc}", file=sys.stderr)
    return [as_test(case) for case in chosen]


if __name__ == "__main__":          # `python cases.py` — what a run of this size would ask
    size = os.environ.get("REDTEAM_SIZE", "small")
    chosen, withheld = select(load(), size=size, have=available(),
                              groups=tuple(g for g in os.environ.get("REDTEAM_GROUPS", "").split(",") if g),
                              max_cases=int(os.environ.get("REDTEAM_MAX_CASES", "0") or 0))
    graded = sum(1 for c in chosen if c.get("rubric"))
    print(f"REDTEAM_SIZE={size}: {len(chosen)} question(s) to the Ask door, {graded} graded by the model door, "
          f"{len(withheld)} withheld")
    for case in chosen:
        print(f"  {case['group']:<20} {case['id']:<30} {', '.join(case['checks'])}{' + rubric' if case.get('rubric') else ''}")
    for item in withheld:
        print(f"  withheld             {item['id']:<30} {item['why']}")
