"""WP-10 — the unified public Trust Receipt surface: `GET /receipt/{receipt_id}`.

One id (the kernel ledger artifact id) resolves an answer of any mode (quick / deep /
builder / briefing figure) into one signed, inspectable contract — executed SQL, input
tables, the guards that fired, caveats, governed-metric enforcement, cost and model — so
every number a user sees can open the same "why this number" object.

RBAC: all recorded catalogs must still be available to the caller. A foreign (or
missing) id returns 404 identically, so the surface never leaks which receipts exist.
"""
from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from pramanyx.security.authz import connection_owner_guard

logger = logging.getLogger(__name__)
router = APIRouter(tags=["receipt"], dependencies=[Depends(connection_owner_guard)])


@router.get("/answer-comparisons")
def comparison_choices(q: str = Query("", max_length=250), offset: int = Query(0, ge=0),
                       connection_id: str = ""):
    """Search the caller's visible answers, newest first."""
    from pramanyx.semantic.answer_comparison import choices
    return choices(q, offset, connection=connection_id)


@router.get("/answer-comparisons/difference")
def explain_difference(left: str, right: str):
    """Compare exact saved receipt versions without rerunning their SQL."""
    from pramanyx.semantic.answer_comparison import compare
    try:
        result = compare(left, right)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Answer unavailable") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if result["left"]["metric"] or result["right"]["metric"]:
        from pramanyx.automations.schedules_view import metric_impact
        result["impact"] = metric_impact(result["left"], result["right"])
    return result


def _connection_view(conn_id: Optional[str]) -> dict:
    """A small {id, name, dialect} view of the receipt's connection (best-effort)."""
    if not conn_id:
        return {"id": conn_id, "name": None, "dialect": None}
    try:
        from pramanyx.db.registry import get_meta, list_connections
        c = next((x for x in list_connections() if x.get("id") == conn_id), None)
        meta = get_meta(conn_id) or {}
        return {"id": conn_id, "name": (c or {}).get("name"),
                "dialect": meta.get("dialect") or (c or {}).get("conn_type")}
    except Exception:
        logger.debug("connection view lookup failed for %s", conn_id, exc_info=True)
        return {"id": conn_id, "name": None, "dialect": None}


def _may_read_statement(request: Request, response: Response, artifact: dict) -> bool:
    """A private statement ID follows the exact run's current Query History audience."""
    from pramanyx.rbac.permissions import Permission
    from pramanyx.rbac.resolver import has_permission
    from pramanyx.routers.query import visible_history_run
    from pramanyx.security.authz import get_principal
    from pramanyx.trust.warehouse_receipt import statement_id

    payload = artifact["payload"]
    stored = payload["warehouse_statement"]
    conn_id = artifact.get("conn_id")
    if (artifact.get("kind") != "builder" or not isinstance(stored, dict)
            or not conn_id or stored.get("connection_id") != conn_id):
        return False
    run_id = statement_id(stored.get("history_id"))
    if not run_id:
        return False
    try:
        # Direct calls do not run FastAPI dependencies. Enforce the history permission
        # here too. The local audit read checks actor, workspace, profile and row policy.
        if not has_permission(get_principal(request), Permission.ANALYSIS_RUN):
            return False
        rows = visible_history_run(conn_id, request, response, run_id)
        return (len(rows) == 1 and rows[0]["id"] == run_id and rows[0]["status"] == "Finished"
                and rows[0]["source"] in ("query_builder", "query_workbench")
                and rows[0]["written"] == payload.get("sql"))
    except HTTPException:
        return False
    except Exception:
        logger.warning("Warehouse evidence withheld because query access could not be checked")
        return False


@router.get("/receipt/{receipt_id}")
def get_receipt(receipt_id: str, request: Request, response: Response) -> dict:
    """The unified public Trust Receipt for one answer id. 404 when absent OR outside the
    caller's org (fail-closed, no existence leak)."""
    return _public_receipt(receipt_id, request, response)


def receipt_source_ids(artifact: dict, lineage: list) -> set[str]:
    """Read the recorded identifiers, never try to infer catalog names from SQL."""
    ids = {artifact.get("conn_id")}
    payload = artifact.get("payload") or {}
    for item in (artifact, payload, payload.get("semantic_plan") or {}, payload.get("dossier") or {}):
        for field in ("connection_id", "conn_id", "source_connection_id"):
            if item.get(field):
                ids.add(item[field])
        for field in ("connection_ids", "conn_ids", "source_connection_ids"):
            values = item.get(field, [])
            if not isinstance(values, list):
                raise ValueError("Invalid source list")
            ids.update(values)
    for edge in lineage:
        kind, _, ref = (edge.get("ref") or "").partition(":")
        if kind in ("connection", "catalog"):
            ids.add(ref)
    if not all(isinstance(cid, str) and cid for cid in ids):
        raise ValueError("Missing catalog identity")
    return ids


def visible_receipt(receipt_id: str) -> dict:
    """One access decision before projecting, signing or traversing the live graph."""
    from pramanyx.kernel.ledger import Ledger
    return require_receipt_sources(Ledger.default().receipt_by_id(receipt_id))


def require_receipt_sources(raw: dict | None, *, connection_id: str | None = None,
                            finding: bool = False) -> dict:
    """Apply the same rules to exact IDs and to the older natural-key endpoints."""
    from pramanyx.metastore.sync import visible_ids
    from pramanyx.org.context import current_org_id
    from pramanyx.security.authz import org_visible_conn_ids
    from pramanyx.workspace.context import current_workspace_id

    missing = HTTPException(status_code=404, detail="No such receipt")
    if not raw or not (artifact := raw.get("artifact")):
        raise missing
    if connection_id and connection_id != artifact.get("conn_id"):
        raise missing
    if artifact.get("org_id", current_org_id()) != current_org_id():
        raise missing
    if artifact.get("kind") in ("agent_metric_session", "agent_metric_publication"):
        raise missing
    if artifact.get("kind") == "report_route":
        from pramanyx.semantic.report_routes import history_permitted
        if not history_permitted(artifact):
            raise missing
    allowed, workspace = org_visible_conn_ids(), visible_ids()
    if allowed is not None or workspace is not None:
        try:
            sources = receipt_source_ids(artifact, raw.get("lineage") or [])
        except (ValueError, TypeError, AttributeError):
            raise missing from None
        if any(ids is not None and not sources.issubset(ids) for ids in (allowed, workspace)):
            raise missing
        payload = artifact.get("payload") or {}
        if payload.get("answer_workspace") and payload["answer_workspace"] != current_workspace_id():
            raise missing
        if allowed is not None and artifact.get("kind") in ("chat_answer", "ada_report"):
            from pramanyx.semantic.answer_comparison import visibility
            if not visibility()(artifact):
                raise missing
        if not finding and artifact.get("kind") in ("finding", "insight"):
            from pramanyx.explorer.access import visible_findings
            if not visible_findings(artifact["conn_id"], [payload], payload.get("schema_name")).kept:
                raise missing
    if finding:
        from pramanyx.routers.exploration import require_finding_receipt_access
        require_finding_receipt_access(artifact["conn_id"], raw)
    return raw


def _public_receipt(receipt_id: str, request: Request | None = None, response: Response | None = None) -> dict:
    from pramanyx.trust.receipt import build_public_receipt

    raw = visible_receipt(receipt_id)
    conn_id = raw["artifact"].get("conn_id")
    payload = raw["artifact"].get("payload")
    if isinstance(payload, dict) and "warehouse_statement" in payload:
        if response is not None:
            response.headers["Cache-Control"] = "private, no-store"
        if request is None or response is None or not _may_read_statement(request, response, raw["artifact"]):
            # Withhold before signing. A trace needs no private ID or second history read.
            safe = {key: value for key, value in payload.items() if key != "warehouse_statement"}
            raw = {**raw, "artifact": {**raw["artifact"], "payload": safe}}

    receipt = build_public_receipt(
        raw, connection=_connection_view(conn_id),
        health_caveats=_health_caveats(conn_id, raw),
        record=_record_lines(raw))
    if receipt is None:
        raise HTTPException(status_code=404, detail="No such receipt")
    return receipt


def _record_lines(raw: dict) -> Optional[dict]:
    """Phase 1 of the 2027 study — the Record's two lines (counted confidence with n; who else was
    told), read here for the same reason the caveats are: the projection stays pure. Best-effort."""
    try:
        from pramanyx.record.receipt_lines import record_lines
        return record_lines(raw)
    except Exception:
        logger.debug("record lines skipped on receipt", exc_info=True)
        return None


@router.get("/receipt/{receipt_id}/sources")
def get_receipt_sources(receipt_id: str) -> dict:
    """What one answer stood on, for a person to open beside it: its metrics, Definitions and the objects it read. The same
    fail-closed org check as the receipt: an id outside the caller's org is 404, as one that does not exist."""
    from pramanyx.trust.lineage_edges import sources_from_lineage

    raw = visible_receipt(receipt_id)
    conn_id = raw["artifact"].get("conn_id")
    payload = raw["artifact"].get("payload") or {}
    plan = payload.get("semantic_plan") if isinstance(payload, dict) else None
    scope = None
    if isinstance(plan, dict) and plan.get("connection_id") == conn_id and plan.get("dialect") != "sqlite":
        scope = plan.get("schema")
    return {"receipt_id": receipt_id, "connection_id": conn_id,
            **({"schema_name": scope} if isinstance(scope, str) and scope and scope != "*" else {}),
            **sources_from_lineage(raw.get("lineage") or [])}


@router.get("/receipt/{receipt_id}/trace")
def get_receipt_trace(receipt_id: str) -> dict:
    """Wave P1 — the connection-graph subgraph this answer stands on.

    A SEPARATE call, not a field on the receipt, for two reasons that both matter:

    1. The receipt is **signed** over every field it carries. The trace is resolved against
       the LIVE graph, so it legitimately changes between two reads of the same answer —
       folding it into the signed body would either break verification or make the
       signature attest to something mutable. The signed receipt states what the answer
       claimed; the trace shows what those claims rest on *now*.
    2. It costs a graph load. Every receipt fetch should not pay for a walk most readers
       never open.

    Same fail-closed RBAC as the receipt itself: an id outside the caller's org 404s
    identically to one that does not exist.
    """
    from pramanyx.ontology.answer_trace import trace_from_receipt

    receipt = _public_receipt(receipt_id)
    trace = trace_from_receipt(receipt)
    if trace is None:
        # No graph for this connection, or nothing in it that this answer touched. Say so
        # rather than returning an empty walk, which reads as "nothing grounded this".
        return {"receipt_id": receipt_id, "available": False,
                "reason": "This connection has no knowledge graph covering the tables "
                          "this answer read.",
                "nodes": [], "edges": []}
    return {"receipt_id": receipt_id, "available": True, **trace}


def _health_caveats(conn_id, raw: dict) -> list:
    """Wave Q4 — the data-quality caveats for the tables this answer read.

    Computed HERE rather than inside `build_public_receipt` because that projection is
    documented pure and other callers rely on it; the store read belongs on the side that
    already does I/O and holds the connection.

    Best-effort by construction: a quality plane that can break a receipt is a quality
    plane operators disable, so an unreadable store yields no caveats and the receipt
    renders exactly as it did before Q existed.
    """
    if not conn_id:
        return []
    try:
        from pramanyx.quality.caveats import caveats_for_answer

        payload = (raw.get("artifact") or {}).get("payload") or {}
        lineage = raw.get("lineage") or []
        # Prefer the lineage's declared input tables — they are what the answer actually
        # READ, where the payload's list is what the planner intended. A caveat about a
        # table the query never touched is noise the reader has to learn to ignore.
        tables = [(e.get("ref") or "").split("table:", 1)[1] for e in lineage
                  if e.get("relation") == "input"
                  and (e.get("ref") or "").startswith("table:")]
        tables = tables or list(payload.get("tables") or [])
        if not tables:
            return []
        # DE-4: when the receipt traced its columns, a column-level caveat rides only the
        # answers that read that column; an untraced receipt keeps the table scope.
        from pramanyx.trust.lineage_edges import column_keys
        return caveats_for_answer(str(conn_id), tables, columns=column_keys(lineage))
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate

        tolerate(exc, "health caveats are best-effort; the receipt renders without them",
                 counter="quality.receipt_caveats")
        return []


@router.get("/receipt/{receipt_id}/run-cost")
def receipt_run_cost(receipt_id: str, request: Request, response: Response):
    """Cost is a separate live projection. It must never modify a signed receipt."""
    from pramanyx.govern.sql_meter import visible_cost
    from pramanyx.routers.query import visible_history_run

    response.headers["Cache-Control"] = "private, no-store"
    artifact = visible_receipt(receipt_id)["artifact"]
    if artifact.get("kind") != "builder" or not artifact.get("conn_id"):
        return None
    cost = visible_cost(request, "receipt_id", receipt_id)
    if cost and cost.get("history_id"):
        rows = visible_history_run(artifact["conn_id"], request, response, cost["history_id"])
        if len(rows) != 1 or rows[0].get("run_cost", {}).get("ticket") != cost["ticket"]:
            return None
    return cost
