"""Offline comparison of an owner's locked key with a separate sheet of reviewed runs.

Both sheets use the Phase 0 owner-review.csv header. Only the three public
cohort labels and aggregate statistics cross the reporting boundary. Run this
file directly with python -I -S to avoid application and provider initialization.
"""
from __future__ import annotations

import csv
import json
import re
import sys
from contextlib import ExitStack
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from statistics import median
from typing import TextIO

FORMAT = "pramanyx.owner-review.v1"
COLUMNS = (
    "Blind case ID", "Data snapshot", "Source", "Role", "Prior turn", "Prompt",
    "Expected action", "Expected value", "Unit", "Tolerance", "Definition version",
    "Freshness requirement", "Owner approval date", "Model", "Run ID", "Observed action",
    "Observed value", "Elapsed seconds", "Cost or unknown", "Decision", "Reviewer notes",
)
_CONTEXT = ("Data snapshot", "Source", "Role", "Prompt", "Unit", "Definition version", "Freshness requirement")
_KEY_ONLY = ("Expected action", "Expected value", "Tolerance", "Owner approval date")
_RUN_ONLY = ("Model", "Run ID", "Observed action", "Observed value", "Elapsed seconds", "Cost or unknown", "Decision")
_PAUSES = {"abstain", "clarify"}
_FAILURES = {"failed", "timeout", "error"}
_MISSING = {"", "unknown", "nan", "inf", "infinity", "+inf", "-inf", "+infinity", "-infinity"}


class ReviewError(ValueError):
    """Only static messages are safe for the command's diagnostics."""


def _rows(stream: TextIO, forbidden: tuple[str, ...]):
    reader = csv.reader(stream, strict=True)
    header = next(reader, [])
    if header:
        header[0] = header[0].removeprefix("\ufeff")
    if tuple(header) != COLUMNS:
        raise ReviewError("Expected the exact Phase 0 owner-review.csv header.")
    for cells in reader:
        if not any(cell.strip() for cell in cells):
            continue
        if len(cells) != len(COLUMNS):
            raise ReviewError("A row has the wrong number of fields.")
        row = dict(zip(COLUMNS, cells, strict=True))
        if any(row[k].strip() for k in forbidden):
            raise ReviewError("Keep the answer key and observed runs in separate sheets.")
        yield row


def _known(value: str) -> bool:
    return value.strip().casefold() not in _MISSING


def _label(value: str) -> str:
    if not _known(value):
        return "Unknown"
    if (value != value.strip() or len(value.encode("utf-16-le")) > 320 or not value[0].isalnum()
            or not all(c.isalnum() or c in " ._-/+:()" for c in value) or "://" in value):
        raise ReviewError("Choose short public aliases for source, role and model.")
    return value


def _number(value: str) -> Fraction | None:
    # Bound the decimal grammar and use exact rational arithmetic even when
    # inputs differ far beyond the ambient Decimal context's precision.
    if len(value) > 128 or not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", value):
        return None
    return Fraction(Decimal(value))


def _action(value: str) -> str:
    action = value.strip().casefold()
    return "abstain" if action == "refuse" else action


def _approved(value: str, today: date) -> bool:
    try:
        stamp = date.fromisoformat(value)
        return stamp.isoformat() == value and stamp <= today
    except ValueError:
        return False


def _outcome(key, run, actual, today):
    """Return the labelled denominator and optional credit, or no label."""
    if (not key or not _known(run["Model"]) or not _known(run["Run ID"])
            or run["Decision"].strip().casefold() != "reviewed"
            or not _approved(key["Owner approval date"], today)
            or not all(_known(key[k]) and key[k] == run[k] for k in _CONTEXT)
            or key["Prior turn"] != run["Prior turn"]
            or (key["Prior turn"] and not _known(key["Prior turn"]))):
        return None
    expected = _action(key["Expected action"])
    observed = run["Observed value"]
    if actual not in _PAUSES | _FAILURES | {"answer"} or (actual == "answer" and not _known(observed)):
        return None

    value, tolerance = key["Expected value"], key["Tolerance"]
    if expected in _PAUSES:
        if value or tolerance:
            return None
        safe = actual == expected and not observed.strip()
        return "should_abstain", "safe_abstentions" if safe else None
    if expected != "answer" or not _known(value):
        return None

    reference = _number(value)
    margin = _number(tolerance or "0")
    if margin is None or margin < 0 or (tolerance and reference is None):
        return None
    if actual in _PAUSES:
        return "answerable", "false_refusals"
    if actual in _FAILURES:
        return "answerable", None
    if reference is None:
        correct = observed == value
    else:
        number = _number(observed)
        correct = number is not None and abs(number - reference) <= margin
    return "answerable", "correct" if correct else None


@dataclass
class _Group:
    counts: dict[str, int] = field(default_factory=lambda: dict(
        attempts=0, answerable=0, correct=0, false_refusals=0, should_abstain=0,
        safe_abstentions=0, failed=0, unreviewed=0,
    ))
    cost: Fraction = Fraction(0)
    priced: int = 0
    elapsed: list[Fraction] = field(default_factory=list)

    def add(self, key, run, today):
        actual = _action(run["Observed action"])
        self.counts["attempts"] += 1
        self.counts["failed"] += int(actual in _FAILURES)
        outcome = _outcome(key, run, actual, today)
        if outcome is None:
            self.counts["unreviewed"] += 1
        else:
            denominator, credit = outcome
            self.counts[denominator] += 1
            if credit:
                self.counts[credit] += 1

        cost = _number(run["Cost or unknown"])
        if cost is not None and cost >= 0:
            self.cost += cost
            self.priced += 1
        seconds = _number(run["Elapsed seconds"])
        if seconds is not None and seconds >= 0:
            self.elapsed.append(seconds)

    def summary(self, source, role, model):
        times = sorted(self.elapsed)
        n = len(times)
        return dict(source=source, role=role, model=model, **self.counts,
                    known_cost_usd=float(self.cost), cost_samples=self.priced, latency_samples=n,
                    p50_seconds=float(median(times)) if n else None,
                    p95_seconds=float(times[(95 * n - 1) // 100]) if n else None)


def score(holdout: TextIO, runs: TextIO) -> dict:
    """Score two local CSV streams without generating or modifying either sheet."""
    today = datetime.now(timezone.utc).date()
    keys = {}
    seen = set()
    groups = {}
    private = set()

    def protect(row):
        for field_name in ("Blind case ID", "Run ID", "Prompt", "Prior turn", "Reviewer notes",
                           "Expected value", "Observed value"):
            value = row[field_name].strip()
            if _known(value):
                private.add(value.casefold())

    for row in _rows(holdout, _RUN_ONLY):
        case = row["Blind case ID"]
        if not _known(case) or case in keys:
            raise ReviewError("The key needs one unique, nonempty blind case ID per row.")
        keys[case] = row
        protect(row)
    for run in _rows(runs, _KEY_ONLY):
        identity = (run["Blind case ID"], run["Model"], run["Run ID"])
        if all(map(_known, identity)):
            if identity in seen:
                raise ReviewError("Repeated case, model and run ID. Resolve duplicates before scoring.")
            seen.add(identity)
        protect(run)
        labels = tuple(_label(run[k]) for k in ("Source", "Role", "Model"))
        if labels not in groups:
            groups[labels] = _Group()
        groups[labels].add(keys.get(identity[0]), run, today)

    if not 1 <= len(groups) <= 1000:
        raise ReviewError("Supply attempts for between one and 1,000 groups.")
    if any(label.casefold() in private for labels in groups for label in labels):
        raise ReviewError("Use public aliases distinct from private identifiers and review text.")
    report = dict(format=FORMAT, groups=[groups[k].summary(*k) for k in sorted(groups)])
    if len(_encode(report)) > 1024 * 1024:
        raise ReviewError("Split the review into smaller sets of groups.")
    return report


def _encode(report):
    return (json.dumps(report, allow_nan=False, separators=(",", ":")) + "\n").encode("ascii")


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("Usage: owner_review.py LOCKED.csv RUNS.csv", file=sys.stderr)
        return 2
    try:
        with ExitStack() as stack:
            inputs = [stack.enter_context(Path(path).open(encoding="utf-8-sig", newline="")) for path in argv]
            report = score(*inputs)
        sys.stdout.buffer.write(_encode(report))
    except ReviewError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (OSError, UnicodeError, csv.Error):
        print("Unable to read the private CSVs or write the summary.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
