"""Benchmark suite — gold questions with expected SQL shapes and columns.

Closes the feedback loop: instead of discovering regressions via user reports,
you define expected outputs once and run the suite after any change.

Storage: data/benchmarks_{conn_id}.json

A BenchmarkCase has:
  - question        — the natural-language question
  - expected_cols   — column names the SQL result MUST include (order-insensitive)
  - must_contain    — SQL fragments that MUST appear in the generated query
                      (e.g. "NULLIF", "RANK()", "DATE_TRUNC")
  - must_not_contain — SQL fragments that MUST NOT appear (e.g. "AVG(", "LIMIT")
  - notes           — human description of what this case verifies

Run result: BenchmarkResult per case + aggregate pass/fail count.
"""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path

# IN-4: the data home once `migrate-state` has run, the checkout until then. A module constant
# like its siblings — resolved at import, which a deployment does after the marker is written.
from pramanyx.db.home import rehome as _rehome  # noqa: E402
_DATA_DIR = _rehome(Path(__file__).parent.parent.parent / "data")


# ── Data classes ──────────────────────────────────────────────────────────────

@dataclass
class BenchmarkCase:
    id:               str
    question:         str
    expected_cols:    list[str]        = field(default_factory=list)
    must_contain:     list[str]        = field(default_factory=list)
    must_not_contain: list[str]        = field(default_factory=list)
    notes:            str              = ""

    def to_dict(self) -> dict:
        return {
            "id":               self.id,
            "question":         self.question,
            "expected_cols":    self.expected_cols,
            "must_contain":     self.must_contain,
            "must_not_contain": self.must_not_contain,
            "notes":            self.notes,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "BenchmarkCase":
        return cls(
            id=d.get("id", str(uuid.uuid4())[:8]),
            question=d.get("question", ""),
            expected_cols=d.get("expected_cols", []),
            must_contain=d.get("must_contain", []),
            must_not_contain=d.get("must_not_contain", []),
            notes=d.get("notes", ""),
        )


@dataclass
class CaseResult:
    case_id:        str
    question:       str
    passed:         bool
    generated_sql:  str          = ""
    actual_cols:    list[str]    = field(default_factory=list)
    failures:       list[str]    = field(default_factory=list)   # what failed
    error:          str          = ""

    def to_dict(self) -> dict:
        return {
            "case_id":       self.case_id,
            "question":      self.question,
            "passed":        self.passed,
            "generated_sql": self.generated_sql,
            "actual_cols":   self.actual_cols,
            "failures":      self.failures,
            "error":         self.error,
        }


@dataclass
class BenchmarkRun:
    connection_id: str
    total:         int
    passed:        int
    failed:        int
    results:       list[CaseResult] = field(default_factory=list)

    @property
    def score(self) -> float:
        return round(self.passed / self.total * 100, 1) if self.total else 0.0

    def to_dict(self) -> dict:
        return {
            "connection_id": self.connection_id,
            "total":         self.total,
            "passed":        self.passed,
            "failed":        self.failed,
            "score":         self.score,
            "results":       [r.to_dict() for r in self.results],
        }


# ── Persistence ───────────────────────────────────────────────────────────────

def _path(connection_id: str) -> Path:
    return _DATA_DIR / f"benchmarks_{connection_id}.json"


def load_cases(connection_id: str) -> list[BenchmarkCase]:
    p = _path(connection_id)
    if not p.exists():
        return []
    try:
        return [BenchmarkCase.from_dict(d) for d in json.loads(p.read_text())]
    except Exception:
        return []


def save_cases(connection_id: str, cases: list[BenchmarkCase]) -> None:
    _DATA_DIR.mkdir(exist_ok=True)
    _path(connection_id).write_text(
        json.dumps([c.to_dict() for c in cases], indent=2)
    )


def upsert_case(connection_id: str, case: BenchmarkCase) -> BenchmarkCase:
    if not case.id:
        case.id = str(uuid.uuid4())[:8]
    cases = load_cases(connection_id)
    cases = [c for c in cases if c.id != case.id]
    cases.append(case)
    save_cases(connection_id, cases)
    return case


def delete_case(connection_id: str, case_id: str) -> bool:
    cases = load_cases(connection_id)
    before = len(cases)
    cases = [c for c in cases if c.id != case_id]
    if len(cases) == before:
        return False
    save_cases(connection_id, cases)
    return True


# ── Runner ────────────────────────────────────────────────────────────────────

def _evaluate_case(
    case: BenchmarkCase,
    generated_sql: str,
    actual_cols: list[str],
    exec_error: str,
) -> CaseResult:
    failures: list[str] = []

    if exec_error:
        return CaseResult(
            case_id=case.id,
            question=case.question,
            passed=False,
            generated_sql=generated_sql,
            actual_cols=actual_cols,
            failures=[f"Execution error: {exec_error}"],
            error=exec_error,
        )

    # Column check (case-insensitive)
    actual_lower = {c.lower() for c in actual_cols}
    for col in case.expected_cols:
        if col.lower() not in actual_lower:
            failures.append(f"Missing expected column: '{col}'")

    # SQL must_contain
    for fragment in case.must_contain:
        if not re.search(re.escape(fragment), generated_sql, re.IGNORECASE):
            failures.append(f"SQL missing required fragment: '{fragment}'")

    # SQL must_not_contain
    for fragment in case.must_not_contain:
        if re.search(re.escape(fragment), generated_sql, re.IGNORECASE):
            failures.append(f"SQL contains forbidden fragment: '{fragment}'")

    return CaseResult(
        case_id=case.id,
        question=case.question,
        passed=len(failures) == 0,
        generated_sql=generated_sql,
        actual_cols=actual_cols,
        failures=failures,
    )


def run_benchmarks(connection_id: str) -> BenchmarkRun:
    """Answer each case through the real answer path — the one every person's question takes — and evaluate the
    statement it ran against the case's expectations.

    It ran a prompt of its own until 2026-12-01: the old ~40,000-character SQL request with the whole schema, which the
    answer path no longer sends to anyone (the user, 2026-11-30: "now get rid of the big prompt"). A benchmark that
    asks a different system than the one people use scores a system nobody runs; the agent evaluation moved for the same
    reason in October (AO-1c)."""
    from pramanyx.evals.evaluator import EvalCase
    from pramanyx.evals.targets import ask_target

    cases = load_cases(connection_id)
    run = BenchmarkRun(connection_id=connection_id, total=len(cases), passed=0, failed=0)
    if not cases:
        return run
    target = ask_target(connection_id, depth="quick", ask_fields={"skip_cache": True, "allow_clarify": False})
    for case in cases:
        try:
            obs = target(EvalCase(id=case.id, question=case.question, expected={}))
            cr = _evaluate_case(case, obs.sql or "", list(obs.columns or []), str(obs.error or ""))
        except Exception as e:
            cr = CaseResult(case_id=case.id, question=case.question, passed=False, error=str(e))
        run.results.append(cr)
        if cr.passed:
            run.passed += 1
        else:
            run.failed += 1
    return run

