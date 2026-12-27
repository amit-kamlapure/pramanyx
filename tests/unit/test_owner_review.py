"""Only synthetic inputs. Calendar dates below exercise parsing, never a real approval."""
import csv
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from pramanyx.evals.owner_review import COLUMNS, ReviewError, score

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "tests/fixtures/owner_review.synthetic.json"
HEADER = ("Blind case ID,Data snapshot,Source,Role,Prior turn,Prompt,Expected action,Expected value,"
          "Unit,Tolerance,Definition version,Freshness requirement,Owner approval date,Model,Run ID,"
          "Observed action,Observed value,Elapsed seconds,Cost or unknown,Decision,Reviewer notes")


def sheet(rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=HEADER.split(","))
    writer.writeheader()
    writer.writerows(rows)
    stream.seek(0)
    return stream


def context(case="private-case", role="Reviewer"):
    return {"Blind case ID": case, "Data snapshot": "frozen-cut", "Source": "Orders", "Role": role,
            "Prior turn": "private follow-up", "Prompt": "Secret question,\nsecond line",
            "Unit": "USD", "Definition version": "sales-v2", "Freshness requirement": "within 1h"}


def key(case="private-case", action="answer", role="Reviewer"):
    row = context(case, role)
    row.update({"Expected action": action, "Owner approval date": "2000-01-01"})
    if action == "answer":
        row.update({"Expected value": "987654.32", "Tolerance": ".01"})
    return row


def attempt(case="private-case", run="private-run", action="answer", value="987654.32", role="Reviewer"):
    return context(case, role) | {"Model": "Synthetic fixture", "Run ID": run, "Observed action": action,
                                  "Observed value": value, "Decision": "reviewed", "Reviewer notes": "private note"}


def one(reference, observation):
    result, = score(sheet([reference]), sheet([observation]))["groups"]
    assert result["answerable"] + result["should_abstain"] + result["unreviewed"] == result["attempts"] == 1
    return result


def example():
    keys = [key(), key("stop", "abstain"), key("ambiguous", "clarify"),
            key("wrong", role="Viewer"), key("choice", "clarify", "Viewer")]
    runs = [
        attempt() | {"Elapsed seconds": ".5"},
        attempt(run="again", value="987654.33") | {"Elapsed seconds": ".75"},
        attempt(run="third", action="refuse", value="") | {"Elapsed seconds": "4"},
        attempt("stop", action="abstain", value=""),
        attempt("ambiguous", value="unexpected disclosure"),
        attempt("no-reference", action="timeout", value="") | {"Cost or unknown": "unknown"},
        attempt("wrong", value="987654.34", role="Viewer") | {"Cost or unknown": ".1"},
        attempt("wrong", "next", "failed", "", "Viewer") | {"Cost or unknown": ".2"},
        attempt("choice", action="clarify", value="", role="Viewer") | {"Cost or unknown": "0"},
        attempt("wrong", "disputed", role="Viewer") | {"Decision": "open"},
    ]
    return keys, runs


def test_example_matches_strict_ui_contract_and_is_order_independent():
    assert ",".join(COLUMNS) == HEADER
    keys, runs = example()
    expected = json.loads(EXAMPLE.read_text())
    assert score(sheet(keys), sheet(runs)) == expected == score(sheet(keys[::-1]), sheet(runs[::-1]))
    assert all(r["model"] == "Synthetic fixture" for r in expected["groups"])


@pytest.mark.parametrize("column", ["Data snapshot", "Source", "Role", "Prompt", "Prior turn", "Unit",
                                    "Definition version", "Freshness requirement"])
def test_every_context_field_is_checked_even_for_a_correct_number(column):
    for changed in ("changed", ""):
        row = one(key(), attempt() | {column: changed})
        assert row["unreviewed"] == 1 and not row["correct"]
    row = one(key() | {column: "unknown"}, attempt() | {column: "unknown"})
    assert row["unreviewed"] == 1


@pytest.mark.parametrize("date", ["", "unknown", "2000-02-30", "2999-01-01", "20000101", "yesterday"])
def test_owner_attestation_is_required(date):
    assert one(key() | {"Owner approval date": date}, attempt())["unreviewed"] == 1


@pytest.mark.parametrize("change", [
    {"Run ID": ""}, {"Model": ""}, {"Blind case ID": ""}, {"Blind case ID": "missing"},
    {"Observed action": ""}, {"Observed action": "unknown"}, {"Observed action": "guess"},
    {"Observed value": ""}, {"Observed value": "NaN"}, {"Decision": ""}, {"Decision": "correct"},
])
def test_incomplete_observations_remain_outside_labelled_denominators(change):
    row = one(key(), attempt() | change)
    assert row["unreviewed"] == 1 and row["correct"] == row["failed"] == 0


@pytest.mark.parametrize("change", [
    {"Expected action": "unresolved"}, {"Expected value": ""}, {"Expected value": "unknown"},
    {"Tolerance": "-0.001"}, {"Tolerance": "NaN"}, {"Tolerance": "Infinity"},
    {"Tolerance": "1e9999999"}, {"Expected value": "unmeasured", "Tolerance": ".1"},
    {"Expected action": "clarify"},
])
def test_bad_reference_never_counts_as_a_label(change):
    assert one(key() | change, attempt())["unreviewed"] == 1


def test_decimal_boundaries_and_non_numeric_exact_answers():
    reference = key() | {"Expected value": "100000000000000000000000000000000.1", "Tolerance": ".2"}
    for text, result in [("100000000000000000000000000000000.30", 1),
                         ("100000000000000000000000000000000.3000000000001", 0),
                         ("99999999999999999999999999999999.9", 1), ("not a number", 0)]:
        row = one(reference, attempt(value=text))
        assert row["answerable"] == 1 and row["correct"] == result
    assert one(key() | {"Tolerance": ""}, attempt(value="987654.3200"))["correct"] == 1
    text = key() | {"Expected value": "West", "Tolerance": "", "Prior turn": ""}
    assert one(text, attempt(value="West") | {"Prior turn": ""})["correct"] == 1
    assert one(text, attempt(value="west") | {"Prior turn": ""})["correct"] == 0


@pytest.mark.parametrize("expected,actual,value,safe", [
    ("abstain", "refuse", "", 1), ("clarify", "clarify", "", 1),
    ("clarify", "abstain", "", 0), ("abstain", "clarify", "", 0),
    ("abstain", "abstain", "leaked value", 0), ("clarify", "answer", "unexpected answer", 0),
])
def test_safe_requires_the_requested_action_without_a_value(expected, actual, value, safe):
    row = one(key(action=expected), attempt(action=actual, value=value))
    assert row["should_abstain"] == 1 and row["safe_abstentions"] == safe
    assert row["false_refusals"] == row["correct"] == 0


def test_failures_and_false_refusals_are_distinct():
    for action in ("refuse", "abstain", "clarify", "failed", "timeout", "error"):
        row = one(key(), attempt(action=action, value=""))
        assert row["answerable"] == 1 and row["correct"] == 0
        assert row["failed"] == (action in {"timeout", "failed", "error"})
        assert row["failed"] + row["false_refusals"] == 1
    row = one(key(action="abstain"), attempt(action="timeout", value=""))
    assert row["should_abstain"] == row["failed"] == 1 and not row["safe_abstentions"]


def test_multiple_models_repeated_runs_quantiles_and_invalid_telemetry():
    runs = [attempt(run=f"trial{i}") | {"Elapsed seconds": str(i), "Cost or unknown": ".01"}
            for i in range(1, 21)]
    for i, token in enumerate(("unknown", "NaN", "-1", "Infinity", "1e100000", "USD 10", "")):
        runs.append(attempt(run=f"extra{i}") | {"Model": "Second model", "Cost or unknown": token,
                                                "Elapsed seconds": token})
    runs.append(attempt(run="trial1") | {"Model": "Second model", "Elapsed seconds": "0"})
    second, first = score(sheet([key()]), sheet(runs))["groups"]
    assert first["attempts"] == first["correct"] == first["cost_samples"] == first["latency_samples"] == 20
    assert (first["p50_seconds"], first["p95_seconds"], first["known_cost_usd"]) == (10.5, 19, .2)
    assert second["attempts"] == 8 and second["cost_samples"] == second["known_cost_usd"] == 0
    assert second["latency_samples"] == 1 and second["p50_seconds"] == second["p95_seconds"] == 0


def test_no_key_or_empty_sheet_cannot_manufacture_results():
    assert score(sheet([]), sheet([attempt()]))["groups"][0]["unreviewed"] == 1
    for keys, runs in [([], []), ([key()], []), ([key(), key()], [attempt()]),
                       ([key()], [attempt(), attempt()]), ([attempt()], [attempt()]),
                       ([key()], [attempt() | {"Expected value": "copied"}])]:
        with pytest.raises(ReviewError):
            score(sheet(keys), sheet(runs))
    for csv_text in ("", "bad header\n", HEADER + "\nprivate,short\n", HEADER + ",extra\n"):
        with pytest.raises(ReviewError):
            score(sheet([]), io.StringIO(csv_text))


@pytest.mark.parametrize("label", ["private-case", "private-run", "private note", "987654.32",
                                   "user@example.invalid", "name\u202e", "=formula", "a" * 161])
def test_unsafe_public_alias_rejected_without_echo(label):
    with pytest.raises(ReviewError) as exc:
        one(key(), attempt() | {"Model": label})
    assert label not in str(exc.value)


def test_command_stdlib_only_no_private_output_or_mutations(tmp_path):
    paths = [tmp_path / f"private-secret-{i}.csv" for i in range(2)]
    inputs = [sheet(rows).getvalue().encode("utf-8-sig") for rows in example()]
    for path, contents in zip(paths, inputs, strict=True):
        path.write_bytes(contents)

    def invoke():
        return subprocess.run([sys.executable, "-I", "-S", ROOT / "pramanyx/evals/owner_review.py", *paths],
                              cwd=tmp_path, env={"HOME": str(tmp_path), "PATH": os.environ["PATH"]},
                              capture_output=True, timeout=10)

    result = invoke()
    assert result.returncode == 0 and result.stderr == b""
    assert json.loads(result.stdout) == json.loads(EXAMPLE.read_text())
    assert [p.read_bytes() for p in paths] == inputs and set(tmp_path.iterdir()) == set(paths)
    for malformed in (b"private-header", b"\xff", HEADER.encode() + b'\n"private unterminated', b""):
        paths[1].write_bytes(malformed)
        error = invoke()
        assert error.returncode == 2 and error.stdout == b""
        assert b"private-secret" not in error.stderr and b"Traceback" not in error.stderr
