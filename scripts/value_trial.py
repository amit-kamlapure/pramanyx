"""Prepare and score invented work logs against a pinned local release. No customer mode."""

from __future__ import annotations

import argparse
import csv
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json
from pathlib import Path

SCENARIOS = ["incumbent", "parallel", "replacement"]
TASKS = ["report", "handoff", "refund"]
RUN = "scenario task attempt accepted correct unauthorized minutes".split()
COST = "scenario task attempt category basis cents".split()
DIRECT = {
    "execution": "cash",
    "egress": "cash",
    "ai": "cash",
    "engineer": "labor",
    "reviewer": "labor",
}
OVERHEAD = {
    "setup": "one_time",
    "migration": "one_time",
    "license": "cash",
    "storage": "cash",
    "idle": "cash",
    "prepaid": "committed",
    "support": "labor",
    "shared": "allocated",
    "unallocated": "allocated",
}
BASES = sorted(set(DIRECT.values()) | set(OVERHEAD.values()))


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def document(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, sort_keys=True, indent=2, allow_nan=False)
        stream.write("\n")


def _runner():
    # Load only the sibling runner, never executable code from the evidence directory.
    import runpy

    return runpy.run_path(str(Path(__file__).with_name("benchmark_retail.py")))


def verify_benchmark(folder, reference):
    """Re-score the complete history before relying on a local release's pass flag."""
    runner = _runner()
    cases = runner["inputs"](reference)
    spec = json.loads((reference / "LOCK.json").read_text())
    for name, checksum in spec["sha256"].items():
        require(sha(reference / name) == checksum, "Changed reference file")
    key = json.loads((reference / "private/expected.json").read_text())
    expected = {r["id"]: r for r in key}
    questions = {c["id"]: c for c in cases}
    require(
        len(expected) == len(questions) == len(cases) == 54
        and questions.keys() == expected.keys(),
        "Invalid reference",
    )
    manifest = json.loads((folder / "manifest.json").read_text())
    build = json.loads((folder.parent / "build.json").read_text())
    require(
        manifest["version"] == spec["version"]
        and manifest["reference"] == runner["LOCK"]
        and manifest["cases"] == cases
        and manifest["input_hashes"] == spec["sha256"]
        and manifest["runner_sha256"]
        == build["files"]["scripts/benchmark_retail.py"]
        == sha(Path(__file__).with_name("benchmark_retail.py"))
        and manifest["build"] == build.get("commit", build.get("revision"))
        and manifest["web"] == build["web"]
        and manifest["mode"] == "deterministic SQL only"
        and manifest["timezone"] == "UTC calendar dates"
        and manifest["currency"] == "USD integer cents, no rounding",
        "Workload manifest does not match the reference and build",
    )
    history = (folder / "history.jsonl").read_bytes()
    rows = [json.loads(line) for line in history.splitlines()]
    scorecard = runner["summarize"](rows, expected, questions)
    scorecard["sha256"] = hashlib.sha256(history).hexdigest()
    require(
        scorecard["passed"] and len(rows) == 432, "Incomplete or incorrect benchmark"
    )
    for row in rows:
        direct = row["path"] == "direct"
        require(
            row.get("sql") == runner["query"](questions[row["id"]], direct=direct),
            "Unexpected benchmark SQL",
        )
        require(
            row.get("attempt") == 1 and "error" not in row,
            "Unresolved benchmark attempt",
        )
        stages = ["execution_ms", "transfer_ms", "elapsed_ms", "wall_ms"]
        if not direct:
            require(
                row.get("cached") is False and row.get("status") == 200,
                "Expected a live response",
            )
            stages.extend(["display_ms", "queue_ms", "access_ms"])
        elif row["position"] == 1:
            stages.append("access_ms")
        for stage in stages:
            value = row.get(stage)
            require(
                type(value) in (float, int) and 0 <= value < float("inf"),
                "Invalid benchmark timing",
            )
    recorded = json.loads((folder / "summary.json").read_text())
    require(
        json.dumps(recorded, sort_keys=True, allow_nan=False)
        == json.dumps(scorecard, sort_keys=True, allow_nan=False),
        "Workload evidence disagrees with the raw history",
    )
    return scorecard


def lock(folder, release, reference=None):
    """Lock invented design and the C7 evidence before writing any simulated attempts."""
    archive = release / "retail-pilot.zip"
    current = (release / "pilot.installed").exists()
    build = json.loads(
        (release / ("pilot.installed" if current else "pilot2.installed")).read_text()
    )
    recovery = release / ("upgrade" if current else "upgrade7") / "results.json"
    case = json.loads(recovery.read_text())
    if current:
        require(
            case.get("access_recovery")
            == {
                "retained_offboarding": True,
                "stale_inventory_denied": True,
                "non_admin_denied": True,
                "quarantine_verified": True,
                "old_credentials_denied": True,
                "fresh_login_verified": True,
            },
            "Missing completed rollback checks",
        )
    require(build["sha256"] == sha(archive), "Wrong release")
    reference = (
        reference or release.resolve().parents[1] / "Roadmap-evidence/phase-0/reference"
    )
    summary = verify_benchmark(release / "orders", reference)
    require(
        case["case_history_verified"] == ["restart", "rollback", "upgrade"],
        "Missing case recovery evidence",
    )
    require(
        case["lost_case_changes"] == 0
        and len(case["receipts"]) == len(set(case["receipts"])) == 4
        and all(isinstance(s, str) and s.strip() for s in case["receipts"])
        and [r["net_sales"] for r in case["readings"]] == [15000, 12000, 9000, 9000]
        and [r["gross_sales"] for r in case["readings"]] == [15000, 12000, 12000, 12000]
        and [r["posted_refunds"] for r in case["readings"]] == [0, 0, 3000, 3000],
        "Missing decision history",
    )
    rules = dict(
        synthetic=True,
        currency="USD",
        months=12,
        fee_cents=10000,
        comparison={
            "fee": "Charge once a month to parallel and replacement only. Customer pays for infrastructure.",
            "cash": "Compare avoidable recurring cash before and after fee. Exclude one-time costs and locked commitments from that change.",
            "time": "Task minutes include retries and review. Report support separately. Staff costs include both task and support time.",
            "monthly": "Add recurring cash, commitments, labor, shared costs including unallocated overhead, fee and one-time costs divided by months. Count each item once.",
            "outcome": "Divide total monthly cost by accepted correct outcomes. Missing coverage or zero accepted means unknown.",
            "decision": "Compare only complete matched tasks. Nonnegative monthly difference from the incumbent passes the modeled cost test. Zero is break-even. Negative headroom fails even at zero fee.",
        },
        scenarios=SCENARIOS,
        tasks=TASKS,
        release_sha256=build["sha256"],
        case_sha256=sha(recovery),
        benchmark_sha256=summary["sha256"],
        eligibility="Synthetic finance analyst plus an authorized peer in each scenario. West reader sees West only. Revoked reader must be refused. No people observed.",
        workload="One matched monthly work basket per scenario. Same three tasks, one accepted result per task. Include every failed attempt, retry and reviewer minute.",
        profiles={
            "report": "Finance all regions, West only control",
            "handoff": "Finance starter and authorized colleague",
            "refund": "Finance decision owner",
        },
        window="28 and 29 February 2024 UTC. The reference benchmark runs through 15 March. Completed orders on order date. Refunds on posting date. Integer USD cents.",
        acceptance={
            "report": "Tie 15000 to 12000 and West on day two to 5000. Preserve permissions.",
            "handoff": "Peer accepts the same decline and evidence. Private decision stays with its owner.",
            "refund": "Manual recheck subtracts one 3000 refund. Accept 9000 with one private review and unchanged second check.",
        },
        stop="Halt for unauthorized access or delivery, an incorrect deterministic result or changed comparison rules. No claims from partial coverage.",
        cost_basis="Invented monthly USD cents. Engineer and support 150 cents/minute, reviewer 100. Support minutes fixed per scenario. One-time items amortized straight-line. Shared cost is separate from unavoidable prepaid spend.",
        rates={"engineer": 150, "reviewer": 100, "support": 150},
        support_minutes=dict(zip(SCENARIOS, [30, 45, 120])),
        preview_warehouse_alone="Preview. No live qualification or prices. Excluded until separately authorized.",
        replacement="Counterfactual only. No compute, migration authorization or company invoice.",
    )
    folder.mkdir(mode=0o700)
    document(folder / "rules.json", rules)
    return sha(folder / "rules.json")


def load_rules(folder, pin):
    require(sha(folder / "rules.json") == pin, "Plan changed after lock")
    plan = json.loads((folder / "rules.json").read_text())
    require(
        plan.get("synthetic") is True
        and plan["scenarios"] == SCENARIOS
        and plan["tasks"] == TASKS
        and plan["currency"] == "USD"
        and type(plan["months"]) is int
        and 1 <= plan["months"] <= 120
        and type(plan["fee_cents"]) is int
        and plan["fee_cents"] >= 0,
        "Use a locked synthetic plan",
    )
    return plan


def simulate(folder, pin):
    plan = load_rules(folder, pin)
    # Engineer minutes, reviewer minutes, execution, egress, AI. The first of two attempts is incomplete.
    attempts = [
        [
            [(75, 15, 3500, 1000, 0)],
            [(40, 10, 2000, 500, 0), (80, 15, 3200, 900, 0)],
            [(75, 20, 3100, 600, 0)],
        ],
        [
            [(25, 10, 2100, 700, 300)],
            [(35, 10, 2500, 650, 700)],
            [(5, 5, 450, 100, 100), (25, 15, 1600, 500, 300)],
        ],
        [
            [(20, 10, 900, 450, 200)],
            [(25, 10, 1300, 300, 600)],
            [(10, 5, 500, 300, 200), (20, 10, 850, 400, 200)],
        ],
    ]
    fixed = [
        [0, 0, 12000, 2500, 3500, 30000, 30, 4000, 900],
        [18000, 54000, 12000, 2800, 3000, 30000, 45, 4000, 900],
        [150000, 540000, 5000, 5000, 1800, 30000, 120, 5300, 900],
    ]
    with (
        (folder / "attempts.csv").open("x", newline="") as a,
        (folder / "costs.csv").open("x", newline="") as c,
    ):
        runs, costs = csv.writer(a), csv.writer(c)
        runs.writerow(RUN)
        costs.writerow(COST)
        for s, groups, overheads in zip(SCENARIOS, attempts, fixed, strict=True):
            for k, n in zip(OVERHEAD, overheads, strict=True):
                costs.writerow([s, "*", 0, k, OVERHEAD[k], n * plan["rates"].get(k, 1)])
            for task, group in zip(TASKS, groups, strict=True):
                for index, (eng, review, execution, egress, ai) in enumerate(group, 1):
                    key = [s, task, index]
                    runs.writerow(key + [int(index == len(group)), 1, 0, eng + review])
                    for k, amount in zip(
                        DIRECT, [execution, egress, ai, eng, review], strict=True
                    ):
                        costs.writerow(
                            key + [k, DIRECT[k], amount * plan["rates"].get(k, 1)]
                        )


def rows(path, fields):
    with path.open(newline="", encoding="utf-8") as stream:
        source = csv.reader(stream, strict=True)
        require(next(source, None) == fields, "File layout changed")
        for values in source:
            require(
                len(values) == len(fields) and values[0] in SCENARIOS,
                "Unexpected scenario or column",
            )
            yield values


def number(text):
    require(
        text.isascii()
        and text.isdigit()
        and len(text) <= 12
        and str(int(text)) == text,
        "Invalid integer amount",
    )
    return int(text)


def money(value):
    return str(Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def score(folder, pin):
    plan = load_rules(folder, pin)
    attempts = {}
    for scenario, task, n, a, c, u, minutes in rows(folder / "attempts.csv", RUN):
        key = scenario, task, number(n)
        require(
            task in TASKS and key[-1] > 0 and key not in attempts,
            "Duplicate or unknown attempt",
        )
        require(
            a in ("0", "1") and c == "1" and u == "0",
            "Stop for incorrect deterministic result or unauthorized action",
        )
        attempts[key] = (int(a), number(minutes))
    cells = {}
    for s, t, n, cat, basis, amount in rows(folder / "costs.csv", COST):
        key = s, t, number(n)
        overhead = (t, n) == ("*", "0")
        require(overhead or key in attempts, "Cost without a matching attempt")
        expected = OVERHEAD if overhead else DIRECT
        require(
            expected.get(cat) == basis and cat not in cells.setdefault(key, {}),
            "Duplicate or misclassified cost",
        )
        cells[key][cat] = number(amount) if amount else None
    results = {}
    exact = {}
    for s in SCENARIOS:
        spent = dict.fromkeys(BASES, 0)
        failed_cost = 0
        work = {key: v for key, v in attempts.items() if key[0] == s}
        missing = []
        for task in TASKS:
            ids = sorted(k[-1] for k in work if k[1] == task)
            if not ids or ids != list(range(1, len(ids) + 1)):
                missing.append(task + " attempt coverage")
            require(
                not any(work[s, task, i][0] for i in ids[:-1]),
                "Attempt after acceptance",
            )
        overhead_key = (s, "*", 0)
        for key in [overhead_key, *work]:
            record = cells.get(key, {})
            for cat, basis in (OVERHEAD if key == overhead_key else DIRECT).items():
                if record.get(cat) is None:
                    missing.append(f"{key[1]} {key[2]} {cat}")
                    continue
                spent[basis] += record[cat]
                if key in work and not work[key][0]:
                    failed_cost += record[cat]
            if key in work and all(
                record.get(k) is not None for k in ("engineer", "reviewer")
            ):
                require(
                    all(
                        record[k] % plan["rates"][k] == 0
                        for k in ("engineer", "reviewer")
                    )
                    and sum(
                        record[k] // plan["rates"][k] for k in ("engineer", "reviewer")
                    )
                    == work[key][1],
                    "Labor does not match the work log",
                )
        overhead = cells.get(overhead_key, {})
        if overhead.get("support") is not None:
            require(
                overhead["support"]
                == plan["support_minutes"][s] * plan["rates"]["support"],
                "Unmatched support hours",
            )
        accepted = sum(v[0] for v in work.values())
        minutes = sum(v[1] for v in work.values())
        fee = 0 if s == "incumbent" else plan["fee_cents"]
        recurring = sum(spent.values()) - spent["one_time"]
        all_in = Decimal(recurring + fee) + Decimal(spent["one_time"]) / plan["months"]
        exact[s] = all_in
        results[s] = dict(
            accepted=accepted,
            failed=len(work) - accepted,
            minutes=minutes,
            gaps=missing,
            known_cents=spent,
            unallocated_cents=overhead.get("unallocated"),
            failed_attempt_cents=failed_cost if not missing else None,
            fee_cents=fee,
            recurring_before_fee_cents=recurring if not missing else None,
            monthly_cents=money(all_in) if not missing else None,
            outcome_cents=money(all_in / accepted)
            if accepted and not missing
            else None,
            headroom_cents=None,
            net_cents=None,
            avoidable_cash_cents=None,
            time_saved_minutes=None,
            cash_after_fee_cents=None,
            recurring_net_cents=None,
            case_passes=None,
        )
    baseline = results["incumbent"]
    for s in SCENARIOS[1:]:
        current = results[s]
        if not all(
            r["accepted"] == len(TASKS) and not r["gaps"] for r in (baseline, current)
        ):
            continue
        cash = baseline["known_cents"]["cash"] - current["known_cents"]["cash"]
        net = exact["incumbent"] - exact[s]
        current.update(
            headroom_cents=money(net + plan["fee_cents"]),
            net_cents=money(net),
            avoidable_cash_cents=money(cash),
            cash_after_fee_cents=money(cash - plan["fee_cents"]),
            recurring_net_cents=money(
                baseline["recurring_before_fee_cents"]
                - current["recurring_before_fee_cents"]
                - plan["fee_cents"]
            ),
            time_saved_minutes=baseline["minutes"] - current["minutes"],
            case_passes=net >= 0,
        )
    return dict(
        synthetic=True,
        rules_sha256=pin,
        inputs={name: sha(folder / name) for name in ("costs.csv", "attempts.csv")},
        scenarios=results,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("lock", "simulate", "score", "verify"))
    parser.add_argument("folder", type=Path)
    parser.add_argument("--release", type=Path)
    parser.add_argument("--pin")
    parser.add_argument(
        "--reference", type=Path, help="Private orders-v1 reference for lock"
    )
    args = parser.parse_args()
    if args.command == "lock":
        if not args.release:
            parser.error("Provide the C7 directory")
        print(lock(args.folder, args.release, args.reference))
        return
    if not args.pin:
        parser.error("Provide the independently retained plan checksum")
    if args.command == "simulate":
        simulate(args.folder, args.pin)
        return
    result = score(args.folder, args.pin)
    output = args.folder / "results.json"
    if args.command == "score":
        document(output, result)
    else:
        require(json.loads(output.read_text()) == result, "Scores or inputs changed")
        print("Reproduced synthetic results")


if __name__ == "__main__":
    main()
