"""Review a fresh, receipted measurement of an approved decision's original window.

Internal only. The decision version is the durable request for review. Opening the
request records a receipt in the same ledger. Neither operation sends a message.
"""
from __future__ import annotations

import datetime as dt
import math
from contextlib import contextmanager
from uuid import uuid4

from pramanyx.org.context import current_actor, current_org_id, current_user_id
from pramanyx.record import claims, decisions as D


def _approved(d):
    return (d.source.kind == "approval" and d.chosen == "approve") or bool(d.extra.get("approvals"))


def measurement_scope(d: D.Decision) -> str:
    """Pin the approved definition and read policy with the initial scheduled review."""
    from pramanyx.db.connection import result_cache_tenancy
    from pramanyx.db.metric_snapshot import source_fingerprint
    from pramanyx.semantic.execution_plan import definition_digest
    from pramanyx.semantic.metrics import get_metric

    if not _approved(d) or not d.connection_id or not d.expectation_claim:
        return ""
    pred = claims.get(d.expectation_claim)
    if not pred or pred.extra.get("segment"):
        return ""
    try:
        metric = get_metric(pred.statement.metric, connection_id=d.connection_id, require_unambiguous=True)
    except ValueError:
        # Do not infer a scope for an ambiguous definition or block the original review.
        return ""
    if not metric or metric.status != "approved":
        return ""
    return source_fingerprint([d.connection_id, d.expectation_claim, definition_digest(metric), result_cache_tenancy()])


def _reviewer(d):
    from pramanyx.routers.record import record_connection_visible
    from pramanyx.security.authz import require_identity_enabled

    who = current_user_id() or ("" if require_identity_enabled() else current_actor())
    if (not who or who == "anonymous" or not d or not d.connection_id or not _approved(d)
            or d.owner != "user:" + who or not record_connection_visible(d.connection_id)):
        raise ValueError("This decision is unavailable for review.")
    return d.owner


@contextmanager
def review_lease(d: D.Decision):
    """Serialize settlement, correction and opening across versions of one decision.

    Callers retain their own access checks and must pass the lease to each write.
    """
    ledger = D._ledger()
    claim = (f"outcome-review:{current_org_id()}:{d.key}", uuid4().hex)
    if not ledger.try_claim(*claim, lease_s=90):
        raise ValueError("Review in progress. Refresh this decision.")
    try:
        yield ledger, claim
    finally:
        ledger.release_claim(*claim)


@contextmanager
def _locked(decision_id):
    d = D.get_decision(decision_id)
    _reviewer(d)
    with review_lease(d) as (ledger, claim):
        latest = D.latest_decision(d.source)
        _reviewer(latest)
        if (latest.connection_id, latest.expectation_claim) != (d.connection_id, d.expectation_claim):
            raise ValueError("The decision changed. Reopen the current version.")
        yield ledger, latest, claim


def _check_reading(d, prior, reading_id, *, runner=None):
    """Never promote a typed correction or a cached, superseded or differently scoped figure."""
    from pramanyx.knowledge.period_brief import connection_runner
    from pramanyx.record import reviews
    from pramanyx.semantic import metric_time as mt
    from pramanyx.semantic.metrics import get_metric

    scope = measurement_scope(d)
    if (not scope or scope != prior.extra.get("measurement_scope") or prior.extra.get("segment")
            or prior.extra.get("review") != "decision_loop" or prior.actual is None or prior.baseline is None):
        raise ValueError("The original measurement and its scope must be verified before review.")
    reading = claims.get(reading_id)
    if (not reading or reading.superseded_by or reading.kind != "reading" or reading.tier != "measured"
            or reading.about.kind != "connection" or reading.about.key != d.connection_id
            or reading.recorded_at < prior.recorded_at):
        raise ValueError("Choose a current measured reading on the same connection.")
    s = reading.statement
    pred = claims.get(d.expectation_claim)
    window = mt.Window("current", dt.date.fromisoformat(s.range_start), dt.date.fromisoformat(s.range_end))
    if (s.metric != pred.statement.metric or reviews._label(window) != prior.extra.get("review_window")
            or s.value is None or not math.isfinite(s.value)):
        raise ValueError("Use the decision's original metric and review period.")
    runs = [w.ref for w in reading.warrants if w.kind == "run"]
    receipt = D._ledger().artifact_by_id(runs[0]) if len(runs) == 1 else None
    if (not receipt or receipt["kind"] != "chat_answer" or receipt["conn_id"] != d.connection_id
            or receipt["superseded_by"] or receipt["payload"].get("body") != "decide.figure"
            or receipt["payload"].get("reading") != dict(metric=s.metric, start=s.range_start,
                                                        end=s.range_end, value=s.value)):
        raise ValueError("The reading needs the matching measurement receipt.")
    metric = get_metric(s.metric, connection_id=d.connection_id, require_unambiguous=True)
    with (runner or connection_runner)(d.connection_id, cached=False) as (run, dialect):
        sql, why = mt.measure_sql(metric, [window], dialect=dialect)
        if why or not sql or sql != receipt["payload"].get("sql"):
            raise ValueError("The statement no longer matches the reading.")
        rows, why = mt.run_measure(metric, [window], run, dialect=dialect)
    if (why or len(rows) != 1 or not rows[0]["n"] or rows[0]["value"] is None
            or float(rows[0]["value"]) != s.value or measurement_scope(d) != scope
            or claims.latest(reading.key).id != reading.id):
        raise ValueError("The source no longer confirms the reading. Measure it again.")
    return reading


def apply_reading(decision_id: str, reading_id: str) -> str:
    """Append a changed actual and reopen once. A retry can finish an interrupted pair of writes."""
    with _locked(decision_id) as lock:
        return _apply_locked(decision_id, reading_id, lock)


def recheck(decision_id: str, runner) -> dict:
    """Use only the recorded metric and closed UTC dates. Serialize the read with settlement."""
    from pramanyx.record import byproducts

    with _locked(decision_id) as lock:
        ledger, d, _ = lock
        prior = D.outcome_by_id(d.outcome)
        scope = measurement_scope(d)
        if (d.id != decision_id or d.reopened_by or not prior or not scope
                or prior.extra.get("measurement_scope") != scope
                or prior.extra.get("review") != "decision_loop" or prior.extra.get("segment")
                or prior.actual is None or prior.baseline is None):
            raise ValueError("Refresh the current decision.")
        start, last = map(dt.date.fromisoformat, prior.extra["review_window"].split(" → "))
        end = last + dt.timedelta(days=1)
        if start >= end or end > dt.datetime.now(dt.UTC).date():
            raise ValueError("The review window must be closed.")
        head = ledger.artifact_latest(prior.key)
        if head["id"] != prior.id:
            # A process may have stopped after appending the outcome, before
            # reopening. Reverify that exact receipt instead of replacing it.
            reading = head["payload"]["extra"]["reading"]
        else:
            metric = claims.get(d.expectation_claim).statement.metric
            reading, why = byproducts.reading_claim(d.connection_id, metric, start.isoformat(), end.isoformat(),
                                                    runner=runner, rechecking=prior)
            if why:
                raise ValueError("No confirmed reading.")
            if not reading:
                if D.latest_decision(d.source).id != d.id or measurement_scope(d) != prior.extra["measurement_scope"]:
                    raise ValueError("The decision changed.")
                return {"changed": False, "decision_id": d.id}
        oid = _apply_locked(decision_id, reading, lock, runner=runner)
        latest = D.latest_decision(d.source)
        if latest.outcome != oid or _reviewer(latest) != d.owner:
            raise ValueError("The decision changed.")
        return {"changed": oid != prior.id, "decision_id": latest.id}


def _apply_locked(decision_id, reading_id, lock, *, runner=None):
    from pramanyx.record.byproducts import against_expectation

    ledger, d, lease = lock
    prior = D.outcome_by_id(d.outcome)
    if not prior:
        raise ValueError("Review the decision first.")
    if prior.extra.get("measurement_scope") != measurement_scope(d):
        raise ValueError("The review scope changed.")
    for event in d.extra.get("reopened", []):
        if event.get("restated_as") == reading_id and event.get("outcome"):
            return event["outcome"]
    if d.id != decision_id or d.reopened_by:
        raise ValueError("Resolve the open review or refresh the decision before correcting it.")
    reading = _check_reading(d, prior, reading_id, runner=runner)
    actual = reading.statement.value
    if actual == prior.actual:
        return prior.id
    against, _ = against_expectation(d, actual, prior.baseline)
    why = "The measured total changed. The original baseline is retained. This comparison cannot establish cause."
    updated = D.Outcome(
        of=d.id, measured_on=reading.recorded_at[:10], actual=actual, baseline=prior.baseline,
        verdict="cannot_tell", why=why, against_expectation=against, measured_by="system:review",
        extra={"previous_outcome": prior.id, "previous_decision": d.id, "reading": reading.id,
               "measurement_scope": prior.extra["measurement_scope"], "review": "decision_loop",
               "review_window": prior.extra["review_window"]},
    )
    data = updated.model_dump(exclude={"id", "key", "recorded_at"})
    head = ledger.artifact_latest(prior.key)
    if D.latest_decision(d.source).id != d.id:
        raise ValueError("The decision changed during review.")
    if head["id"] == prior.id:
        oid = ledger.artifact_write(
            D.OUTCOME_KIND, prior.key, data, conn_id=d.connection_id, claim=lease,
            lineage=[("outcome_of", d.id, "corrected reading"), ("supersedes", prior.id, why),
                     ("relied_on", reading.id, "measured for the same window")])
    elif head["kind"] == D.OUTCOME_KIND and head["payload"] == data:
        oid = head["id"]
    else:
        raise ValueError("The outcome changed. Reopen this decision.")
    _reviewer(d)
    if D.latest_decision(d.source).id != d.id:
        raise ValueError("The decision changed during review.")
    d.outcome = oid
    d.reopened_by = reading.id
    d.extra["reopened"] = [*d.extra.get("reopened", []), {
        "at": D._now(), "claim": prior.extra.get("reading", ""), "restated_as": reading.id,
        "why": why, "outcome": oid, "previous_outcome": prior.id,
    }]
    D.book_decision(d, claim=lease)
    return oid


def versions(decision_id: str) -> list[D.Outcome]:
    """Newest first, starting at the version this reader actually opened."""
    d = D.get_decision(decision_id)
    _reviewer(d)
    current = D.outcome_by_id(d.outcome)
    if not current:
        return []
    scope = measurement_scope(d)
    versions = []
    for art in D._ledger().artifact_versions(current.key, limit=500):
        if art["id"] != current.id and not versions:
            continue
        o = D._outcome_from(art)
        source = D.get_decision(o.of) if o else None
        if (not source or source.key != d.key or source.connection_id != d.connection_id
                or not scope or o.extra.get("measurement_scope") != scope):
            raise ValueError("Could not verify outcome history.")
        versions.append(o)
    if not versions:
        raise ValueError("The requested outcome is outside the available review history.")
    return versions


def take_review(decision_id: str) -> str | None:
    """Once-only internal receipt for the current owner. Opening does not settle a decision."""
    with _locked(decision_id) as (ledger, d, lease):
        if decision_id != d.id or not d.reopened_by or not d.outcome:
            return None
        event = (d.extra.get("reopened") or [{}])[-1]
        if event.get("outcome") != d.outcome or event.get("restated_as") != d.reopened_by:
            return None
        key = f"outcome_review:{d.outcome}"
        if ledger.artifact_latest(key):
            return None
        outcome = D.outcome_by_id(d.outcome)
        if not outcome or measurement_scope(d) != outcome.extra.get("measurement_scope"):
            raise ValueError("The review scope changed.")
        ledger.artifact_write("outcome_review", key, {"decision": d.id, "outcome": d.outcome,
                              "reviewer": _reviewer(d)}, conn_id=d.connection_id, claim=lease,
                              lineage=[("reviews", d.outcome, "internal review opened")])
        return d.outcome
