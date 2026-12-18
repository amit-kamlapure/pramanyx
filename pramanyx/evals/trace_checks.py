"""Versioned comparisons of recorded execution. Never replay a side effect or retain a payload."""
from collections import Counter
from contextlib import closing
from decimal import Decimal, InvalidOperation
from itertools import zip_longest
import json
from typing import Literal, Optional
from uuid import uuid4

from pydantic import BaseModel, Field

from pramanyx.evals import store
from pramanyx.obs import session_log as log
from pramanyx.org.context import current_actor, current_org_id, current_user_id
from pramanyx.workspace.context import current_workspace_id


class BaselineSettings(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    match_tools: bool = True
    match_sql_rows: bool = False
    match_values: bool = False
    expected_number: Optional[str] = Field(default=None, max_length=80)
    max_cost_usd: Optional[float] = Field(default=None, ge=0, le=100000, allow_inf_nan=False)
    max_ms: Optional[int] = Field(default=None, ge=1, le=86400000)
    max_tokens: Optional[int] = Field(default=None, ge=0, le=1000000000)
    previous_id: Optional[str] = None


class Observation(BaseModel):
    trace_id: str
    outcome: Literal["passed", "failed", "unknown"]
    tools: list[str]
    incomplete: int
    errors: int
    duration_ms: Optional[float]
    tokens: Optional[int]
    cost_usd: Optional[float] = None
    sql_calls: int = 0
    null_projections: Optional[int] = None
    sql_rows: Optional[int] = None


class Baseline(BaseModel):
    id: str
    version: int
    created_at: str
    settings: BaselineSettings
    source: Observation


class Check(BaseModel):
    label: str
    expected: str
    actual: str
    status: Literal["passed", "failed", "unknown"]


class Comparison(BaseModel):
    id: str
    created_at: str
    baseline_id: str
    name: str
    version: int
    candidate: Observation
    checks: list[Check]
    status: Literal["passed", "failed", "unknown"]


class EvaluationView(BaseModel):
    current: Observation
    values_available: bool = False
    baselines: list[Baseline]
    history: list[Comparison]


class Unavailable(Exception):
    pass


class Conflict(Exception):
    pass


def _scope() -> tuple[str, str, str]:
    owner = current_user_id() or current_actor()
    if not owner:
        raise Unavailable("Sign in to manage trace evaluations.")
    return current_org_id(), current_workspace_id() or "", owner


def _sql_checks(calls: list[dict], exits: list[dict]) -> dict:
    """Aggregate evidence only. A retry need not be the statement used in the answer."""
    from pramanyx.sql.authored_text import placeholder_columns

    sql = [e for e in calls if e.get("name") in ("sql.execute", "sql.execute.retry", "tool.sql")]
    if not sql:
        return {}
    missing = False
    placeholders = 0
    for event in sql:
        statement = (event.get("payload") or {}).get("input")
        if not isinstance(statement, str) or not statement.strip() or len(statement) >= 2000:
            missing = True  # span attributes may be truncated at the recording limit
            continue
        columns = placeholder_columns(statement)
        if columns is None:
            missing = True
        else:
            placeholders += len(columns)
    summary = {"sql_calls": len(sql), "null_projections": placeholders if placeholders or not missing else None}
    if len(sql) == 1 and sql[0].get("span_id"):
        results = [e for e in exits if e.get("span_id") == sql[0]["span_id"]]
        if len(results) == 1 and results[0].get("ok") is True:
            summary["sql_rows"] = results[0].get("row_count")
    return summary


def _tool_records(events: list[dict]) -> tuple[list[dict], list[dict]]:
    """Pair conversation steps with the ordered step list emitted at turn end.

    Ordinary calls use span ids. Converse and Analyst instead log one result
    per step and a single summary. Only reconcile a complete, matching list.
    Leave missing, reordered or clipped records for the gap check.
    """
    records = []
    pending = {"converse": [], "analyst": []}
    for i, event in enumerate(events):
        if event["kind"] not in (log.TOOL_CALL, log.TOOL_CALL_RESULT):
            continue
        payload = event.get("payload") or {}
        body = payload.get("body")
        if not event.get("span_id") and isinstance(body, str) and body in pending:
            if event["kind"] == log.TOOL_CALL_RESULT:
                pending[body].append(len(records))
            elif event.get("name") == "ask." + body:
                steps, pending[body] = pending[body], []
                names = [records[j].get("name") for j in steps]
                if payload.get("tools") == names and event.get("row_count") == len(names):
                    for j in steps:
                        records[j] = {**records[j], "span_id": ("step", i, j)}
                    continue
        records.append(event)
    calls, exits = [], []
    for record in records:
        if record["kind"] == log.TOOL_CALL:
            calls.append(record)
        else:
            if isinstance(record.get("span_id"), tuple):
                calls.append({**record, "kind": log.TOOL_CALL})
            exits.append(record)
    return calls, exits


def observe(trace_id: str) -> Observation:
    events = log.recover_session(trace_id, org_id=current_org_id(), limit=2001)
    if not events:
        raise Unavailable("Trace unavailable.")
    if len(events) > 2000:
        raise ValueError("This trace exceeds 2,000 events. Partial comparisons are disabled.")
    calls, exits = _tool_records(events)
    starts = Counter(e["span_id"] for e in calls if e.get("span_id"))
    ends = Counter(e["span_id"] for e in exits if e.get("span_id"))
    incomplete = sum((starts - ends).values()) + sum((ends - starts).values())
    incomplete += sum(not e.get("span_id") for e in calls + exits)
    incomplete += sum(e.get("ok") is None for e in exits)
    incomplete += sum(not e.get("name") for e in calls)
    finals = [e for e in events if e["kind"] == log.FINAL_RESPONSE]
    final = finals[0] if len(finals) == 1 else {}
    outcome = {True: "passed", False: "failed"}.get(final.get("ok"), "unknown")
    models = [e for e in events if e["kind"] == log.LLM_CALL]
    tokens = None
    if all(e.get("prompt_tokens") is not None and e.get("completion_tokens") is not None for e in models):
        tokens = sum(e["prompt_tokens"] + e["completion_tokens"] for e in models)
    from pramanyx.obs.usage import cost_of_call
    costs = [cost_of_call(e) if log.refused(e) or (
        e.get("total_tokens") is not None and e.get("prompt_tokens") is not None
        and e.get("completion_tokens") is not None) else (0, False) for e in models]
    cost = sum(usd for usd, _ in costs) if all(priced for _, priced in costs) else None
    return Observation(
        cost_usd=cost,
        trace_id=trace_id, outcome=outcome, tools=[e.get("name") or "?" for e in calls],
        incomplete=incomplete, duration_ms=final.get("duration_ms"), tokens=tokens,
        errors=sum(e.get("ok") is False or e["kind"] == log.EXECUTION_ERROR for e in events),
        **_sql_checks(calls, exits),
    )


def _saved_values(run: Observation) -> Optional[tuple[str, int, Counter]]:
    """Read one complete answer belonging to this user. Never retain cells in evaluations."""
    if run.sql_calls != 1 or run.sql_rows is None or not 0 < run.sql_rows < 1000:
        return None  # history caps rows at 1,000
    from pramanyx.db.history import by_trace, person_now
    from pramanyx.security.authz import org_visible_conn_ids
    from pramanyx.workspace.store import workspace_connection_ids
    try:
        answers = by_trace(run.trace_id, limit=2)
        if len(answers) != 1:
            return None
        answer = answers[0]
        conn = answer.get("connection_id")
        if (answer.get("trace_id") != run.trace_id or answer.get("kind") != "chat"
                or answer.get("status") != "complete" or not conn
                or answer.get("org_id") != current_org_id() or not person_now()
                or answer.get("asked_by") != person_now()):
            return None
        for allowed in (org_visible_conn_ids(), workspace_connection_ids(current_workspace_id())):
            if allowed is not None and conn not in allowed:
                return None
        report = answer.get("report") or {}
        rows, columns = report.get("rows"), report.get("columns")
        if (not columns or not rows or len(rows) != run.sql_rows
                or any(not isinstance(r, list) or len(r) != len(columns) for r in rows)):
            return None
        # Keep types, column order and duplicate counts. Ignore row order and display aliases.
        return conn, len(columns), Counter(json.dumps(r, sort_keys=True, allow_nan=False) for r in rows)
    except Exception:
        # Removed history or unavailable permissions cannot establish equivalence.
        return None


def _value_check(source: Observation, run: Observation) -> Check:
    expected = _saved_values(source)
    actual = expected if source.trace_id == run.trace_id else _saved_values(run)
    if expected is None or actual is None or expected[0] != actual[0]:
        status, said = "unknown", "unavailable or different connection"
    elif expected == actual:
        status, said = "passed", "matched"
    else:
        status, said = "failed", "different values or columns"
    return Check(label="Saved values", expected="same cells", actual=said, status=status)


def _number_check(base: Baseline, run: Observation) -> Check:
    source = _saved_values(base.source)
    candidate = source if run.trace_id == base.source.trace_id else _saved_values(run)
    status, actual = "unknown", "one complete numeric answer required"
    if source and candidate and candidate[0] == source[0] and candidate[1] == 1 and run.sql_rows == 1:
        cell = json.loads(next(iter(candidate[2])), parse_float=Decimal, parse_int=Decimal)[0]
        expected = Decimal(base.settings.expected_number)
        if isinstance(cell, Decimal):
            status, actual = ("passed", "matched") if cell == expected else ("failed", "different number")
        else:
            status, actual = "failed", "non-numeric result"
    return Check(label="Reviewed answer", expected="exact number", actual=actual, status=status)


def compare(base: Baseline, run: Observation) -> Comparison:
    rules = base.settings
    checks = [Check(label="Final result", expected="passed", actual=run.outcome, status=run.outcome),
              Check(label="Error events", expected="0", actual=str(run.errors),
                    status="failed" if run.errors else "passed"),
              Check(label="Tool records", expected="complete", actual=(
                  f"{run.incomplete} gaps" if run.incomplete else "complete"),
                  status="unknown" if run.incomplete else "passed")]
    if run.null_projections or base.source.null_projections is not None:
        count = run.null_projections
        checks.append(Check(label="SQL fields set to NULL", expected="0",
                            actual="unverified" if count is None else str(count),
                            status="unknown" if count is None else "failed" if count else "passed"))
    if rules.match_sql_rows:
        checks.append(Check(label="Rows from one query", expected=str(base.source.sql_rows),
                            actual="unverified" if run.sql_rows is None else str(run.sql_rows),
                            status="unknown" if run.sql_rows is None or base.source.sql_rows is None
                            else "passed" if run.sql_rows == base.source.sql_rows else "failed"))
    if rules.match_values:
        checks.append(_value_check(base.source, run))
    if rules.expected_number is not None:
        checks.append(_number_check(base, run))
    if rules.max_cost_usd is not None:
        cost = run.cost_usd
        checks.append(Check(label="Estimated model cost (USD)", expected=f"≤ {rules.max_cost_usd:g}",
                            actual="unpriced" if cost is None else f"{cost:.8g}",
                            status="unknown" if cost is None else "passed" if cost <= rules.max_cost_usd else "failed"))
    if rules.match_tools:
        diff = next(((i, a, b) for i, (a, b) in enumerate(zip_longest(base.source.tools, run.tools), 1)
                     if a != b), None)
        if diff:
            step, expected, actual = diff
            checks.append(Check(label=f"Tool at step {step}", expected=expected or "end",
                                actual=actual or "end", status="failed"))
        else:
            checks.append(Check(label="Tool order", expected="1 call" if len(run.tools) == 1 else f"{len(run.tools)} calls",
                                actual="matched", status="passed"))
    for label, limit, value in (("Duration (ms)", rules.max_ms, run.duration_ms),
                                ("Model tokens", rules.max_tokens, run.tokens)):
        if limit is not None:
            checks.append(Check(label=label, expected=f"≤ {limit:,}",
                                actual="unrecorded" if value is None else f"{value:,.3f}".rstrip("0").rstrip("."),
                                status="unknown" if value is None else "passed" if value <= limit else "failed"))
    states = {c.status for c in checks}
    return Comparison(id=uuid4().hex, created_at=store._now(), baseline_id=base.id,
                      name=rules.name, version=base.version, candidate=run, checks=checks,
                      status="failed" if "failed" in states else "unknown" if "unknown" in states else "passed")


_WHERE = "org_id=? AND workspace_id=? AND owner_id=?"


def view(trace_id: str) -> EvaluationView:
    scope = _scope()
    run = observe(trace_id)
    with closing(store._connect()) as c:
        baselines = c.execute(f"SELECT record FROM trace_baselines WHERE {_WHERE} "
                              "ORDER BY created_at DESC", scope).fetchall()
        history = c.execute(f"SELECT record FROM trace_comparisons WHERE {_WHERE} AND trace_id=? "
                            "ORDER BY created_at DESC LIMIT 20", (*scope, trace_id)).fetchall()
    return EvaluationView(current=run, values_available=_saved_values(run) is not None,
                          baselines=[Baseline(**json.loads(r[0])) for r in baselines],
                          history=[Comparison(**json.loads(r[0])) for r in history])


def save(trace_id: str, rules: BaselineSettings) -> Baseline:
    scope = _scope()
    rules.name = rules.name.strip()
    if not rules.name:
        raise ValueError("Name this baseline.")
    if rules.expected_number is not None:
        try:
            if not Decimal(rules.expected_number).is_finite():
                raise ValueError("Enter a finite number.")
        except InvalidOperation as exc:
            raise ValueError("Enter a numeric reference answer.") from exc
    source = observe(trace_id)
    if source.null_projections:
        raise ValueError("A recorded query supplied a constant NULL. Choose a trace without placeholders.")
    if rules.match_sql_rows and source.sql_rows is None:
        raise ValueError("Row matching requires one SQL query with a recorded row count.")
    if rules.match_values and _saved_values(source) is None:
        raise ValueError("Value matching requires your complete saved answer from one query, with 1–999 rows.")
    if source.outcome != "passed" or source.errors or source.incomplete:
        raise ValueError("Choose a successful trace with complete tool records.")
    key = rules.name.casefold()
    with closing(store._connect()) as c:
        previous = c.execute(f"SELECT id, version FROM trace_baselines WHERE {_WHERE} AND name_key=? "
                             "ORDER BY version DESC LIMIT 1", (*scope, key)).fetchone()
        if (previous[0] if previous else None) != rules.previous_id:
            raise Conflict("This name has another version. Refresh and select the latest baseline.")
        base = Baseline(id=uuid4().hex, created_at=store._now(), source=source, settings=rules,
                        version=previous[1] + 1 if previous else 1)
        if compare(base, source).status != "passed":
            raise ValueError("Check the reference answer, cost coverage and limits against this trace.")
        inserted = c.execute("INSERT INTO trace_baselines "
                             "(org_id, workspace_id, owner_id, id, name_key, version, created_at, record) "
                             "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                             (*scope, base.id, key, base.version, base.created_at, base.model_dump_json()))
        if inserted.rowcount != 1:
            raise Conflict("Another version was saved. Refresh and try again.")
        c.commit()
    return base


def evaluate(trace_id: str, baseline_id: str) -> Comparison:
    scope = _scope()
    run = observe(trace_id)
    with closing(store._connect()) as c:
        row = c.execute(f"SELECT record FROM trace_baselines WHERE {_WHERE} AND id=?",
                        (*scope, baseline_id)).fetchone()
        if not row:
            raise Unavailable("Baseline unavailable.")
        result = compare(Baseline(**json.loads(row[0])), run)
        c.execute("INSERT INTO trace_comparisons "
                  "(org_id, workspace_id, owner_id, id, baseline_id, trace_id, created_at, record) "
                  "VALUES (?,?,?,?,?,?,?,?)", (*scope, result.id, baseline_id, trace_id,
                                              result.created_at, result.model_dump_json()))
        c.commit()
    return result
