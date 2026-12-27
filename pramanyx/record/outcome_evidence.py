"""Personal projection of recorded decision corrections. Never run the measurement on read."""
from __future__ import annotations

from fastapi import HTTPException, Request, Response

from pramanyx.org.context import current_org_id, current_user_id
from pramanyx.record import claims, decisions as D, outcome_review


def _unavailable():
    return HTTPException(404, "Outcome review unavailable.", headers={"Cache-Control": "private, no-store"})


def _reader(request, response):
    from pramanyx.routers.record import _record_session
    from pramanyx.security import delegation
    from pramanyx.security.authz import require_identity_enabled
    from pramanyx.workspace.catalog_access import reader_for
    from pramanyx.workspace.context import current_workspace_id

    reader = reader_for(request)
    ws = current_workspace_id()
    if (not require_identity_enabled() or not reader or reader.agent or reader.service or not ws
            or delegation.presented(request) or reader.principal.user_id != current_user_id()
            or reader.principal.org_id != current_org_id()
            or len(request.headers.getlist("x-pramanyx-workspace")) > 1
            or request.headers.get("x-pramanyx-workspace", ws) != ws
            or not reader.permits(ws) or "catalog" not in _record_session(request, response)):
        raise _unavailable()
    return reader, ws


def _comparison(d):
    from pramanyx.db.connection import result_cache_tenancy, result_replay_allowed
    from pramanyx.evals.benchmark_history import _evidence_gate
    from pramanyx.govern.decision_lineage import readable_artifact
    from pramanyx.routers.receipt import require_receipt_sources
    from pramanyx.semantic.metrics import get_metric

    ledger = D._ledger()
    conn = d.connection_id

    def artifact(ref):
        row = ledger.artifact_by_id(ref)
        if (not row or row["conn_id"] != conn or row["org_id"] != current_org_id()
                or not readable_artifact(row)):
            raise _unavailable()
        return row

    artifact(d.id)
    artifact(d.expectation_claim)
    versions = outcome_review.versions(d.id)
    if len(versions) < 2 or versions[-1].extra.get("previous_outcome"):
        raise _unavailable()
    pred = claims.get(d.expectation_claim)
    metric = get_metric(pred.statement.metric, connection_id=conn, require_unambiguous=True)
    allowed = _evidence_gate(conn)
    policy = result_cache_tenancy()
    window = versions[-1].extra["review_window"]
    rows = []
    for o in reversed(versions):
        source = D.get_decision(o.of)
        artifact(o.of)
        version = artifact(o.id)["version"]
        if (source.owner != d.owner or source.expectation_claim != d.expectation_claim
                or o.extra.get("review_window") != window or o.extra.get("review") != "decision_loop"
                or o.actual is None or o.baseline is None or o.baseline != versions[-1].baseline):
            raise _unavailable()
        receipt = None
        if rows:
            if o.extra.get("previous_outcome") != rows[-1]["id"]:
                raise _unavailable()
            reading = o.extra["reading"]
            artifact(reading)
            claim = claims.get(reading)
            receipt, = [w.ref for w in claim.warrants if w.kind == "run"]
            payload = artifact(receipt)["payload"]
            require_receipt_sources(ledger.receipt_by_id(receipt), connection_id=conn)
            sql = payload.get("sql")
            if (payload.get("body") != "decide.figure" or not sql or not allowed(sql, "")
                    or not result_replay_allowed(conn, sql, policy)
                    or payload.get("reading") != dict(metric=metric.name, value=o.actual,
                                                      start=claim.statement.range_start, end=claim.statement.range_end)):
                raise _unavailable()
        rows.append(dict(id=o.id, version=version, measured_on=o.measured_on, actual=o.actual,
                         against=o.against_expectation, receipt=receipt))
    return dict(window=window, metric=metric.label or metric.name, unit=metric.unit or "",
                owner=d.owner, review_on=d.review_on, baseline=versions[-1].baseline, versions=rows)


def evidence(decision_id: str, request: Request, response: Response, *, opening=False) -> dict:
    """Opening records one receipt per outcome. A retry reads the same opened state."""
    from pramanyx.routers.record import _visible

    response.headers["Cache-Control"] = "private, no-store"
    try:
        reader, ws = _reader(request, response)
        d = D.get_decision(decision_id)
        if not d or d.owner != "user:" + reader.principal.user_id or not _visible(d.connection_id):
            raise _unavailable()
        comparison = _comparison(d)
        event = (d.extra.get("reopened") or [{}])[-1]
        current = D.latest_decision(d.source)
        active = (current and current.id == d.id and d.reopened_by and event.get("outcome") == d.outcome
                  and event.get("restated_as") == d.reopened_by)
        if opening:
            if not reader.permits(ws) or not _visible(d.connection_id):
                raise _unavailable()
            if not active:
                raise HTTPException(409, "Open the current decision to review this change.")
            outcome_review.take_review(d.id)
        status = "history"
        if active:
            receipt = D._ledger().artifact_latest("outcome_review:" + d.outcome)
            if receipt and (receipt["kind"] != "outcome_review" or receipt["conn_id"] != d.connection_id
                            or receipt["payload"]["reviewer"] != d.owner or receipt["payload"]["outcome"] != d.outcome):
                raise _unavailable()
            if opening and not receipt:
                raise HTTPException(409, "Refresh the current decision.")
            status = "opened" if receipt else "pending"
        if not reader.permits(ws) or not _visible(d.connection_id):
            raise _unavailable()
        return dict(**comparison, review=status)
    except HTTPException:
        raise
    except (ValueError, KeyError, TypeError, AttributeError):
        raise _unavailable() from None
    except Exception:
        raise HTTPException(503, "Could not verify outcome access.") from None
