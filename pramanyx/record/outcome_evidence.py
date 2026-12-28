"""Personal projection of recorded decision corrections. Never run the measurement on read."""
from __future__ import annotations

from fastapi import HTTPException, Request, Response

from pramanyx.kernel.kept_reading import KeptReading
from pramanyx.org.context import current_org_id, current_user_id
from pramanyx.record import claims, decisions as D, outcome_review


def _unavailable():
    return HTTPException(404, "Outcome review unavailable.", headers={"Cache-Control": "private, no-store"})


# The badge is read on every page. Keep only candidate IDs and timestamps,
# never authorization, amounts or the rows shown to the reader.
_candidates = KeptReading("outcome_review_candidates", 30.0, include_visits=False)


def _pending_ids(ledger, owner, connections):
    offset = 0
    found = {}
    while True:
        page = ledger.artifacts_of_kind(D.DECISION_KIND, offset=offset, limit=300)
        for art in page:
            data = art["payload"]
            if (art["conn_id"] not in connections or data.get("owner") != owner
                    or not data.get("reopened_by") or not data.get("outcome")):
                continue
            event = ((data.get("extra") or {}).get("reopened") or [{}])[-1]
            oid = data["outcome"]
            if event.get("outcome") == oid and event.get("restated_as") == data["reopened_by"]:
                found[oid] = (art["id"], art["conn_id"], event.get("at"))
        if len(page) < 300:
            return found
        offset += len(page)


def inbox_reviews(request: Request, scope) -> list[dict]:
    """One private Inbox item per pending correction, backed by the decision itself.

    Recompute access outside the shared page cache, including on badge reads.
    Opening the Inbox link is distinct from acknowledging the evidence.
    """
    from pramanyx.record.needs_you_pages import row

    if not scope.connections:
        return []
    try:
        reader, ws = _reader(request, Response())
    except HTTPException:
        return []
    if scope.workspace_id and scope.workspace_id != ws:
        return []
    owner = "user:" + reader.principal.user_id
    ledger = D._ledger()
    newest = ledger.artifacts_of_kind(D.DECISION_KIND, limit=1)
    if not newest:
        return []
    connections = frozenset(scope.connections)
    key = (current_org_id(), ws, owner, connections, newest[0]["id"])
    candidates, _ = _candidates.read(key, lambda: _pending_ids(ledger, owner, connections))
    rows = []
    for oid, (decision, conn, at) in candidates.items():
        if ledger.artifact_latest("outcome_review:" + oid):
            continue
        try:
            status = evidence(decision, request, Response())["review"]
        except HTTPException:
            continue
        if status != "pending":
            continue
        item = row("outcome_review", oid, "A decision outcome changed", tab="record",
                   connection_id=conn, since=at, layer="decisions", workspace_id=ws, conn=conn, id=decision)
        rows.append(dict(item, key="outcome_review:" + oid, lane="for_you", connection_name=""))
    return rows


def _reader(request, response):
    from pramanyx.routers.record import require_record_session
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
            or not reader.permits(ws) or "catalog" not in require_record_session(request, response)):
        raise _unavailable()
    return reader, ws


def _comparison(d):
    from pramanyx.db.connection import result_cache_tenancy, result_replay_allowed
    from pramanyx.evals.benchmark_history import query_evidence_gate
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
    if not versions or versions[-1].extra.get("previous_outcome"):
        raise _unavailable()
    pred = claims.get(d.expectation_claim)
    metric = get_metric(pred.statement.metric, connection_id=conn, require_unambiguous=True)
    allowed = query_evidence_gate(conn)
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
    from pramanyx.routers.record import record_connection_visible

    response.headers["Cache-Control"] = "private, no-store"
    try:
        reader, ws = _reader(request, response)
        d = D.get_decision(decision_id)
        if not d or d.owner != "user:" + reader.principal.user_id or not record_connection_visible(d.connection_id):
            raise _unavailable()
        comparison = _comparison(d)
        event = (d.extra.get("reopened") or [{}])[-1]
        current = D.latest_decision(d.source)
        active = (current and current.id == d.id and d.reopened_by and event.get("outcome") == d.outcome
                  and event.get("restated_as") == d.reopened_by)
        if opening:
            if not reader.permits(ws) or not record_connection_visible(d.connection_id):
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
        if not reader.permits(ws) or not record_connection_visible(d.connection_id):
            raise _unavailable()
        from pramanyx.rbac import Permission
        from pramanyx.rbac.resolver import has_permission
        can_recheck = bool(current and current.id == d.id and not d.reopened_by
                           and has_permission(reader.principal, Permission.RESOURCE_WRITE)
                           and has_permission(reader.principal, Permission.ANALYSIS_RUN))
        return dict(**comparison, review=status, can_recheck=can_recheck)
    except HTTPException:
        raise
    except (ValueError, KeyError, TypeError, AttributeError):
        raise _unavailable() from None
    except Exception:
        raise HTTPException(503, "Could not verify outcome access.") from None


def remeasure(decision_id: str, request: Request, response: Response) -> dict:
    """Private, explicit action. The caller cannot supply SQL, dates, a figure or a recipient."""
    from contextlib import contextmanager

    from pramanyx.db.connection import result_cache_tenancy, result_replay_allowed
    from pramanyx.evals.benchmark_history import query_evidence_gate
    from pramanyx.knowledge.period_brief import connection_runner
    from pramanyx.routers.record import record_connection_visible

    view = evidence(decision_id, request, response)
    if not view["can_recheck"]:
        raise HTTPException(409, "Open the latest settled decision to check its outcome.")

    @contextmanager
    def checked_runner(conn, *, cached=False):
        def allowed(sql):
            reader, ws = _reader(request, response)
            return (reader.permits(ws) and record_connection_visible(conn) and query_evidence_gate(conn)(sql, "")
                    and result_replay_allowed(conn, sql, result_cache_tenancy()))

        # The metric compiler normalizes query failures, so repeat the check
        # outside it before any receipt or corrected outcome can be recorded.
        with connection_runner(conn, cached=False) as (run, dialect):
            statements = []

            def execute(sql):
                statements.append(sql)
                if not allowed(sql):
                    raise _unavailable()
                return run(sql)

            yield execute, dialect
            if not all(map(allowed, statements)):
                raise _unavailable()

    try:
        return outcome_review.recheck(decision_id, checked_runner)
    except HTTPException:
        raise
    except ValueError:
        raise HTTPException(409, "Could not confirm the same measurement. Refresh the decision and check again.") from None
    except Exception:  # noqa: BLE001 — keep adapter errors and source details private
        raise HTTPException(503, "Could not verify the outcome. Refresh the decision before retrying.") from None
