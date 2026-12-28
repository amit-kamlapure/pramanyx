"""Personal Record lineage. Registration belongs to the parent application."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from pramanyx.db.connection import result_cache_tenancy, result_replay_allowed
from pramanyx.evals.benchmark_history import query_evidence_gate
from pramanyx.govern.decision_lineage import Trace, readable_artifact
from pramanyx.kernel.ledger import Ledger
from pramanyx.ontology.security_sql import history_snapshot
from pramanyx.rbac import Permission
from pramanyx.rbac.deps import gate_permission
from pramanyx.record import private_channels
from pramanyx.routers import record
from pramanyx.security.authz import connection_owner_guard, get_principal, require_identity_enabled
from pramanyx.sql.rls import PolicyRefused

router = APIRouter(prefix="/record/decisions/{decision_id}/lineage", tags=["record"],
                   dependencies=[Depends(connection_owner_guard), gate_permission(Permission.RESOURCE_READ)])


def _trace(decision_id: str, request: Request, response: Response) -> Trace:
    record.require_record_session(request, response)
    if require_identity_enabled() and not get_principal(request):
        raise HTTPException(403, "Sign in to view decision lineage.")
    decision = Ledger.default().artifact_by_id(decision_id)
    if (not decision or decision["kind"] != "decision" or not decision["conn_id"]
            or not record.record_connection_visible(decision["conn_id"]) or not readable_artifact(decision)):
        raise HTTPException(404, "Decision unavailable.")
    graph = Trace(decision)
    permitted = query_evidence_gate(graph.connection)
    policy = result_cache_tenancy()

    def can_read(sql: str, schema: str) -> bool:
        # Recheck masks and object rules even when the reader's identity
        # and roles still match the receipt. No statement is executed.
        try:
            return permitted(sql, schema) and (not sql or result_replay_allowed(graph.connection, sql, policy))
        except PolicyRefused:
            return False

    with history_snapshot(graph.connection):
        graph.walk(can_read)
    return graph


@router.get("")
def decision_lineage(graph: Trace = Depends(_trace)) -> dict:
    return graph.result()


@router.post("", dependencies=[gate_permission(Permission.RESOURCE_WRITE)])
def save_decision_lineage(graph: Trace = Depends(_trace)) -> dict:
    return graph.result(save=True)


@router.get("/recipients")
def column_recipients(request: Request, response: Response, column: str = Query(min_length=1, max_length=1024),
                      graph: Trace = Depends(_trace)) -> dict:
    # Bind the reader's current invitations and same-policy eligibility.
    scope, visible, team = record.channel_session(graph.connection, request, response)
    inbox = None if scope[2].startswith("local:") else private_channels._Inbox(scope, team)
    result = graph.reverse(column, inbox, channels=(scope, visible, team))
    if result is None:
        raise HTTPException(404, "Column unavailable for this decision.")
    return result
