"""A person's one read-only scope correction inside a running two-period analysis.

The ledger version is the arbitration point between queuing, withdrawal and
finishing. The model never sees a command and cannot choose its authority.
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import re
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from pramanyx.agent import rate_change
from pramanyx.db.history import person_now
from pramanyx.kernel.errors import tolerate
from pramanyx.kernel.ledger import ArtifactChanged, Ledger
from pramanyx.workspace.context import current_workspace_id

KIND = "analysis_update"
IDENT = r"[A-Za-z_][A-Za-z_0-9]*"


class ScopeChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["exclude", "withdraw", "format"]
    command: UUID
    revision: int = Field(ge=1)
    dimension: str = Field(default="", max_length=128)
    value: str = Field(default="", max_length=80, pattern=r"^[\w .-]*$")


def _key(run):
    return f"{KIND}:{run}"


def current(run):
    return Ledger.default().artifact_latest(_key(run))


def _write(run, data, previous=None):
    ledger = Ledger.default()
    key = _key(run)
    return ledger.artifact_write(KIND, key, data, conn_id=data["connection"],
                                 lineage=[("run", run, data["state"])],
                                 expected_versions={key: previous["version"]} if previous else None,
                                 create_with=None if previous else lambda _: None)


def _move(run, row, **change):
    _write(run, {**row["payload"], **change}, row)


def view(row):
    data = row["payload"]
    return dict(revision=row["version"], **{k: data[k] for k in
                ("state", "metric", "source", "action", "dimensions", "periods", "command", "dimension", "value", "reason") if k in data})


def owned(run):
    row = current(run)
    data = row and row["payload"]
    if (not data or not person_now() or data["author"] != person_now()
            or data["workspace"] != current_workspace_id()):
        raise HTTPException(404, "This analysis is unavailable.")
    return row


def submit(run, change):
    row = owned(run)
    data = row["payload"]
    cid = str(change.command)
    dim, value = change.dimension, change.value.strip()
    same = data.get("command") == cid
    if change.action != "withdraw" and same:
        if (data.get("action", "exclude"), data["dimension"], data["value"]) != (change.action, dim, value):
            raise HTTPException(409, "This update already has a different filter.")
        return view(row)
    if change.action == "withdraw" and same and data["state"] == "withdrawn":
        return view(row)
    if row["version"] != change.revision:
        raise HTTPException(409, "The analysis moved on. Check its current status.")
    try:
        if change.action == "withdraw":
            if not same or data["state"] != "queued":
                raise HTTPException(409, "That update can no longer be withdrawn.")
            _move(run, row, state="withdrawn")
        else:
            if data["state"] != "open":
                raise HTTPException(409, "The scope has closed. Ask a follow-up.")
            if change.action == "format" and (dim or value):
                raise HTTPException(422, "A presentation change cannot change the scope.")
            if change.action == "exclude" and (dim not in data["dimensions"] or not value):
                raise HTTPException(422, "Choose a declared dimension and a value.")
            _move(run, row, state="queued", action=change.action, command=cid, dimension=dim, value=value)
    except ArtifactChanged:
        # A concurrent duplicate can observe its own committed receipt.
        latest = owned(run)
        if latest["payload"].get("command") == cid:
            return submit(run, change)
        raise HTTPException(409, "This analysis changed before the update arrived.") from None
    return view(owned(run))


def definition(connection, schema, intake):
    from pramanyx.semantic.metrics import list_metrics
    matches = []
    for m in list_metrics(connection_id=connection, schema_name=schema):
        table = m.source or (m.tables[0] if len(m.tables) == 1 else "")
        formula = (m.measure or m.sql).strip()
        if (m.status != "approved" or m.window or m.time_kind in ("cohort", "stock")
                or not re.fullmatch(rf"{IDENT}(?:\.{IDENT})*", table)
                or not re.fullmatch(IDENT, m.time_column or "")
                or table != intake.get("metric_table") or intake.get("date_column") not in
                (m.time_column, f"{table}.{m.time_column}")
                or formula != str(intake.get("metric_sql") or "").strip()
                or list(m.filters) != list(intake.get("metric_filters") or [])
                or not re.search(r"\b(?:COUNT|AVG|SUM|MIN|MAX)\s*\(", formula, re.I)
                or re.search(r"\b(?:SELECT|OVER)\b|;", formula, re.I)):
            continue
        matches.append(m)
    return matches[0] if len(matches) == 1 else None


def start(run, connection, schema, intake):
    if not run or not person_now():
        return None
    try:
        dates = [date.fromisoformat(str(intake.get(f"{which}_{edge}") or ""))
                 for which in ("comparison", "observation") for edge in ("start", "end")]
    except ValueError:
        return None
    a, b, c, d = dates
    if (not (a <= b < c <= d < date.max) or intake.get("other_measures")
            or any(intake.get(k) for k in ("period_without_rows", "no_prior_period", "cross_sectional", "descriptive_only"))):
        return None
    metric = definition(connection, schema, intake)
    if metric is None:
        return None
    dimensions = [x for x in metric.dimensions if re.fullmatch(IDENT, x)]
    if not dimensions:
        return None
    data = dict(state="open", connection=connection, workspace=current_workspace_id(),
                author=person_now(), metric=metric.label, metric_version=metric.version,
                source=intake["metric_table"], metric_key=metric.name, schema=schema,
                dimensions=dimensions, periods=[x.isoformat() for x in dates])
    _write(run, data)
    return metric


def pending(run):
    return current(run)["payload"]["state"] == "queued"


def claim_or_finish(run):
    # The only transitions competing here are open -> queued -> withdrawn.
    for _ in range(3):
        row = current(run)
        state = row["payload"]["state"]
        if state == "withdrawn":
            return None
        if state not in ("open", "queued"):
            raise RuntimeError("Analysis already closed")
        try:
            _move(run, row, state="checking" if state == "queued" else "closed")
            return current(run) if state == "queued" else None
        except ArtifactChanged as exc:
            tolerate(exc, "Concurrent analysis update, retrying against the latest revision",
                     counter="analysis_update.retry")
    raise RuntimeError("Analysis changed while finishing")


def interrupt(run):
    for _ in range(3):
        row = current(run)
        if not row or row["payload"]["state"] not in ("open", "queued", "checking"):
            return
        try:
            _move(run, row, state="interrupted")
            return
        except ArtifactChanged as exc:
            tolerate(exc, "Concurrent analysis update, retrying against the latest revision",
                     counter="analysis_update.retry")


def comparison(metric, data):
    """One statement for both periods. Never average an already aggregated rate."""
    a, b, c, d = [date.fromisoformat(x) for x in data["periods"]]
    dim, value = data["dimension"], data.get("value", "")
    if (dim not in metric.dimensions or not re.fullmatch(IDENT, dim)
            or (not value and not rate_change.counts(metric))
            or (value and not re.fullmatch(r"[\w .-]{1,80}", value))):
        raise ValueError("Unavailable filter")
    table, day = metric.source or metric.tables[0], metric.time_column
    periods = [f"({day} >= '{x}' AND {day} < '{y + timedelta(days=1)}')" for x, y in [(a, b), (c, d)]]
    where = " AND ".join([f"({' OR '.join(periods)})", *(f"({f})" for f in metric.filters)])
    if rate_change.counts(metric):
        return rate_change.statement(metric, data, periods, where)
    return ("SELECT period_id, SUM(CASE WHEN segment_id = 2 THEN n ELSE 0 END) AS eligible_rows, "
            "MAX(CASE WHEN segment_id = 2 THEN amount END) AS measured_value, "
            "SUM(CASE WHEN segment_id = 1 THEN n ELSE 0 END) AS excluded_rows, "
            "SUM(CASE WHEN segment_id = 0 THEN n ELSE 0 END) AS missing_rows FROM "
            f"(SELECT CASE WHEN {periods[0]} THEN 1 ELSE 2 END AS period_id, "
            f"CASE WHEN {dim} IS NULL THEN 0 WHEN {dim} = '{value}' THEN 1 ELSE 2 END AS segment_id, "
            f"COUNT(*) AS n, {metric.measure or metric.sql} AS amount "
            f"FROM {table} WHERE {where} GROUP BY 1, 2) scoped GROUP BY period_id ORDER BY period_id")


def equivalent(requested, executed):
    import sqlglot
    try:
        left, right = sqlglot.parse(requested), sqlglot.parse(executed)
        return len(left) == 1 and left == right
    except sqlglot.errors.SqlglotError:
        return False


def checked_rows(result):
    if result.get("error") or result.get("truncated") or result.get("caveats"):
        return [], "The revised query could not be verified. Check the definition and source."
    rows = result.get("rows") or []
    if [str(x).lower() for x in result.get("columns", [])] != [
            "period_id", "eligible_rows", "measured_value", "excluded_rows", "missing_rows"] or any(len(r) != 5 for r in rows):
        return [], "The revised comparison is incomplete."
    try:
        rows = [(int(a), int(b), c, int(d), int(e)) for a, b, c, d, e in rows]
    except (TypeError, ValueError):
        return [], "The revised comparison is incomplete."
    if any(r[4] != 0 for r in rows):
        return [], "Some rows have no value for this dimension. Confirm how to treat them."
    if not any(r[3] > 0 for r in rows):
        return [], "No matching rows were found. Check the spelling and case of the value."
    kept = rows
    try:
        if [r[0] for r in kept] == [1, 2] and all(r[1] > 0 and Decimal(str(r[2])).is_finite() for r in kept):
            return kept, ""
    except (InvalidOperation, ValueError, TypeError) as exc:
        tolerate(exc, "Revised metric has no usable numeric value", counter="analysis_update.invalid_value")
    return [], "Both periods need eligible rows and a defined metric value."


def check_access(run, metric, schema, intake, auth):
    from pramanyx.kernel import cancellation, metering
    from pramanyx.kernel.job_auth import require_job_identity
    from pramanyx.metastore import accessible_catalog_ids
    from pramanyx.org.context import current_org_id
    from pramanyx.rbac import Permission
    from pramanyx.rbac.resolver import has_permission
    from pramanyx.security.authz import Principal, require_identity_enabled
    cancellation.checkpoint()
    metering.check_budget()
    data = owned(run)["payload"]
    require_job_identity(auth, current_org_id())
    who = Principal(user_id=auth["person"], org_id=current_org_id()) if require_identity_enabled() else None
    visible = accessible_catalog_ids(current_workspace_id())
    if ((visible is not None and data["connection"] not in visible)
            or not all(has_permission(who, p) for p in (Permission.RESOURCE_READ, Permission.ANALYSIS_RUN))
            or definition(data["connection"], schema, intake) != metric):
        raise PermissionError("Access or metric definition changed. Start a new analysis.")


def revise(run, row, metric, turn, schema, canvas, question, auth):
    from pramanyx.agent.analyst import record_evidence, refusal_for_rule
    from pramanyx.agent.converse_tools import run_sql

    data = row["payload"]
    label = f"Exclude {data['value']} from {data['dimension']} in both periods"
    # This callback updates the live chat stream. It does not write to the event ledger.
    send_progress = turn.emit
    send_progress("status", {"text": "Checking the revised comparison…", "replacing_scope": True})
    # No phase, conclusion, partial report or narrative from the previous
    # scope is eligible for a new answer, including on cancellation.
    previous = turn.state.get("investigation_phases") or []
    turn.state["investigation_phases"] = []
    turn.state.pop("deep_findings", None)
    turn.emitted_phases = 0
    turn.phase_tools_run.clear()
    turn.conclusion = None
    turn.evidence_rows = 0
    turn.windows_measured.clear()
    check_access(run, metric, schema, turn.intake, auth)
    args = {"sql": comparison(metric, data)}
    result = refusal_for_rule(turn, args) or run_sql(
        data["connection"], args, user_question=question, canvas_id=canvas, schema_scope=schema)
    check_access(run, metric, schema, turn.intake, auth)
    change = None
    if rate_change.counts(metric):
        change, reason = rate_change.explain(result, metric, data)
    else:
        kept, reason = checked_rows(result)
    if result.get("sql") and not equivalent(args["sql"], result["sql"]):
        reason = "A guard changed the query. Review the revised scope before comparing."
    if not reason:
        if change:
            result = {**result, "rows": [r for r in result["rows"] if str(r[2]) == "0"]}
            result["row_count"] = len(result["rows"])
        record_evidence(turn, args, result)
        if not turn.state["investigation_phases"]:
            reason = "The comparison could not be recorded."
    a, b, c, d = data["periods"]
    receipt = dict(revision=2, instruction=label, metric_version=metric.version,
                   state="needs_review" if reason else "applied", command=data["command"])
    if reason:
        headline, summary = "The updated comparison needs review", reason
    elif change:
        headline = change["headline"]
        summary = f"Both periods exclude {data['value']}. " + change["summary"]
        turn.state["investigation_phases"][0]["findings"][0].update(chart_type="none", title="Eligible segment counts")
    else:
        unit = "%" if metric.unit == "%" and re.search(r"100(?:[.]0+)? *[*]|[*] *100\b", metric.measure or metric.sql) else ""
        headline = f"{metric.label} went from {kept[0][2]}{unit} to {kept[1][2]}{unit}"
        summary = (f"{label}. {a} to {b} included {kept[0][1]} rows. {c} to {d} included "
                   f"{kept[1][1]} rows. The comparison alone does not establish a cause.")
    report = dict(headline=headline, executive_summary=summary, metric=metric.label,
                  observation_period=f"{c} to {d}", comparison_basis=f"{a} to {b}",
                  metric_definition=metric.measure or metric.sql, scope_update=receipt,
                  total_change_label="", phases=[] if reason else turn.state["investigation_phases"],
                  recommendations=[], attribution_waterfall=[], confidence="LOW",
                  confidence_justification=reason or "Only the two periods were checked.",
                  data_gaps=[x for x in (reason, metric.caveats) if x])
    if change and not reason:
        report["rate_change"] = change
    return report, previous, reason


def initial_breakdown(run, metric, turn, schema, canvas, question, auth):
    from pramanyx.agent.analyst import record_evidence, refusal_for_rule, record_measured_results
    from pramanyx.agent.converse_tools import run_sql
    import json

    data = owned(run)["payload"]
    if data["state"] != "open" or not rate_change.counts(metric):
        return None
    named = [d.removeprefix(f"{turn.intake['metric_table']}.")
             for d in turn.intake.get("named_dimensions") or []]
    if any(d not in data["dimensions"] for d in named):
        return None
    if len(named or data["dimensions"]) != 1:
        return None
    check_access(run, metric, schema, turn.intake, auth)
    data = {**data, "dimension": (named or data["dimensions"])[0]}
    args = {"sql": comparison(metric, data)}
    result = refusal_for_rule(turn, args) or run_sql(
        data["connection"], args, user_question=question, canvas_id=canvas, schema_scope=schema)
    check_access(run, metric, schema, turn.intake, auth)
    if result.get("sql") and not equivalent(args["sql"], result["sql"]):
        return None
    change, reason = rate_change.explain(result, metric, data)
    if reason:
        return None
    before = len(turn.state.get("investigation_phases") or [])
    record_evidence(turn, args, result)
    if len(turn.state.get("investigation_phases") or []) <= before:
        return None
    record_measured_results(turn, before)
    turn.state["investigation_phases"][-1]["findings"][0].update(chart_type="none", title="Segment counts")
    turn.measured_by_code.append((args["sql"], json.dumps(change, ensure_ascii=False)))
    return change


def finish(run, row, reason):
    _move(run, row, state="needs_review" if reason else "applied", reason=reason)

def present(report, row):
    """Only rearrange complete, grounded statements. Never ask a model to rewrite numbers."""
    data = row["payload"]
    if not report or report.get("evidence_status") or report.get("stopped"):
        return "There was no verified comparison to format."
    rate = report.get("rate_change")
    if rate:
        items = [rate["headline"], rate["summary"],
                 f"Within groups {rate['within']:+.3g} percentage points. Mix {rate['mix']:+.3g} percentage points."]
    else:
        body = report.get("executive_summary", "").strip()
        items = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", body, maxsplit=2)
        if len(items) != 3 or "\n" in body or not report.get("exhibits"):
            return "The answer did not have three verified statements to format."
    report["executive_summary"] = "\n".join("- " + item for item in items)
    report["scope_update"] = dict(revision=2, state="applied", command=data["command"],
                                  instruction="Explain the result in three bullets", metric_version=data["metric_version"])
    return ""
