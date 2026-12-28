#!/usr/bin/env python3
"""Recompute C8 synthetic trial arithmetic from the two CSV files."""

import argparse
import csv
import json
import re
import sys
from collections import Counter
from decimal import ROUND_HALF_UP, Decimal, DecimalException, localcontext
from pathlib import Path

CASES = ("incumbent", "parallel", "replacement")
BASES = {"cash", "committed", "allocated", "labor", "one_time"}
ATTEMPTS = "scenario task attempt accepted correct unauthorized minutes"
COSTS = "scenario task attempt category basis cents"


def unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key {key!r}")
        obj[key] = value
    return obj


def read_json(path):
    with path.open(encoding="utf-8") as source:
        obj = json.load(source, object_pairs_hook=unique_object)
    if not isinstance(obj, dict):
        raise ValueError(f"{path.name} requires an object")
    return obj


def rows(path, columns):
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source, strict=True)
        if sorted(reader.fieldnames or []) != sorted(columns.split()):
            raise ValueError(f"unexpected columns in {path.name}")
        for row in reader:
            where = f"{path.name} line {reader.line_num}"
            if None in row or not all(row.values()):
                raise ValueError(f"{where} has extra or missing values")
            for name in row.keys() - {"scenario", "task", "category", "basis"}:
                if not re.fullmatch(r"[0-9]+", row[name]):
                    raise ValueError(f"{where} invalid {name}")
                row[name] = int(row[name])
            yield where, (row["scenario"], row["task"], row["attempt"]), row


def money(numerator, denominator=1):
    # Carry whole cents over the allocation horizon until the final division.
    with localcontext() as ctx:
        ctx.prec = len(str(abs(numerator))) + len(str(denominator)) + 6
        amount = Decimal(numerator) / denominator
        return str(amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def audit(bundle):
    rules = read_json(bundle / "rules.json")
    if rules["synthetic"] is not True or rules["currency"] != "USD":
        raise ValueError("only synthetic USD trials are supported")
    months, fee = rules["months"], rules["fee_cents"]
    if type(months) is not int or months <= 0 or type(fee) is not int or fee < 0:
        raise ValueError("invalid months or fee_cents")
    tasks = rules["tasks"]
    if (
        not isinstance(tasks, list)
        or not tasks
        or not all(isinstance(t, str) and t.strip() and t != "*" for t in tasks)
        or len(set(tasks)) != len(tasks)
    ):
        raise ValueError("expected distinct task names")
    if rules["scenarios"] != list(CASES):
        raise ValueError("unexpected scenarios in rules.json")
    results = read_json(bundle / "results.json")["scenarios"]
    if not isinstance(results, dict) or set(results) != set(CASES):
        raise ValueError("results must match the three scenarios exactly")

    attempts = set()
    failed = set()
    covered = {case: set() for case in CASES}
    totals = {case: Counter() for case in CASES}
    for where, key, row in rows(bundle / "attempts.csv", ATTEMPTS):
        case, task, number = key
        if case not in totals or task not in tasks or number == 0:
            raise ValueError(f"{where} unexpected attempt {key}")
        if key in attempts:
            raise ValueError(f"{where} duplicate attempt {key}")
        if any(
            row[name] not in (0, 1) for name in ("accepted", "correct", "unauthorized")
        ):
            raise ValueError(f"{where} invalid flag")
        if not row["correct"]:
            raise ValueError(f"{where} incorrect deterministic result {key}")
        if row["unauthorized"]:
            raise ValueError(f"{where} unauthorized attempt {key}")
        attempts.add(key)
        covered[case].add(task)
        totals[case]["minutes"] += row["minutes"]
        if row["accepted"] and row["correct"]:
            totals[case]["accepted"] += 1
        else:
            failed.add(key)
            totals[case]["failed"] += 1
            print(f"Failed attempt {key}")

    seen = set()
    priced = set()
    for where, key, row in rows(bundle / "costs.csv", COSTS):
        case, task, number = key
        category, basis, cents = row["category"], row["basis"], row["cents"]
        overhead = (task, number) == ("*", 0)
        if case not in totals or (not overhead and key not in attempts):
            raise ValueError(f"{where} orphan cost {key}")
        if basis not in BASES:
            raise ValueError(f"{where} unknown basis {basis!r}")
        identity = (*key, category)
        if identity in seen:
            raise ValueError(f"{where} duplicate cost {identity}")
        seen.add(identity)
        if not overhead:
            priced.add(key)
        total = totals[case]
        total[basis] += cents
        if key in failed:
            total["failed_once" if basis == "one_time" else "failed_recurring"] += cents
        if category == "unallocated":
            if not overhead or basis != "allocated":
                raise ValueError(f"{where} unallocated cost must be allocated overhead")
            total["unallocated_rows"] += 1
            total["unallocated_cents"] += cents
    if attempts != priced:
        raise ValueError(f"missing costs for {sorted(attempts - priced)}")

    errors = []
    for case in CASES:
        total = totals[case]
        missing = set(tasks) - covered[case]
        if missing:
            errors.append(f"{case} missing tasks {sorted(missing)}")
        recurring = sum(total[b] for b in BASES - {"one_time"})
        charge = 0 if case == "incumbent" else fee
        full = (recurring + charge) * months + total["one_time"]
        total["full"] = full
        accepted = total["accepted"]
        failed_cost = total["failed_recurring"] * months + total["failed_once"]
        print(
            f"{case} failed={total['failed']} failed_monthly_cents={money(failed_cost, months)} "
            f"unallocated_rows={total['unallocated_rows']} "
            f"unallocated_cents={money(total['unallocated_cents'])} "
            f"allocated_cents={money(total['allocated'])} recurring_cents={money(recurring)} "
            f"fee_cents={money(charge)} one_time_cents={money(total['one_time'])}"
        )
        expected = {
            "accepted": accepted,
            "failed": total["failed"],
            "minutes": total["minutes"],
            "monthly_cents": money(full, months),
            "outcome_cents": money(full, months * accepted)
            if accepted and not missing
            else None,
            "headroom_cents": None,
            "net_cents": None,
            "avoidable_cash_cents": None,
            "time_saved_minutes": None,
        }
        if case != "incumbent":
            base = totals["incumbent"]
            net = base["full"] - full
            expected.update(
                headroom_cents=money(net + fee * months, months),
                net_cents=money(net, months),
                avoidable_cash_cents=money(base["cash"] - total["cash"]),
                time_saved_minutes=base["minutes"] - total["minutes"],
            )
        if "rates" in rules:
            expected.update(
                known_cents={k: total[k] for k in BASES},
                failed_attempt_cents=total["failed_recurring"],
                unallocated_cents=total["unallocated_cents"],
                recurring_before_fee_cents=recurring,
                fee_cents=charge,
                gaps=[],
                case_passes=None,
                cash_after_fee_cents=None,
                recurring_net_cents=None,
            )
            if accepted != len(tasks):
                errors.append(f"{case} incomplete, no comparison")
            if case != "incumbent":
                expected.update(
                    case_passes=net >= 0,
                    cash_after_fee_cents=money(base["cash"] - total["cash"] - fee),
                    recurring_net_cents=money(
                        (base["full"] - base["one_time"]) // months - recurring - fee
                    ),
                )
        actual = results[case]
        if not isinstance(actual, dict):
            raise ValueError(f"invalid results for {case}")
        for field, value in expected.items():
            if field not in actual:
                errors.append(f"{case}.{field} missing")
            elif type(actual[field]) is not type(value) or actual[field] != value:
                errors.append(
                    f"{case}.{field} expected {value!r}, got {actual[field]!r}"
                )
    if errors:
        raise ValueError("\n".join(errors))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    args = parser.parse_args()
    try:
        audit(args.bundle)
    except (OSError, ValueError, KeyError, csv.Error, DecimalException) as exc:
        print(f"Synthetic trial audit failed: {exc}", file=sys.stderr)
        return 1
    print(
        "Synthetic arithmetic matched. No customer savings or authorization established."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
