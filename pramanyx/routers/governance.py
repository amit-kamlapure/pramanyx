"""Governance surface (Wave G3) — usage attribution, the unified audit feed, usage caps.

Reporting routes report over stores that already exist and cost neither a warehouse query
nor a model call. The one write surface is the usage-cap pair (2026-09-06): the G4 cap
store shipped with ``set_cap``/``clear_cap`` and no route, so caps could be read by the
enforcement path and set by nobody — the complete-and-inert shape §7 of the roadmap names.

Authorization rides the existing declarative table in ``pramanyx/rbac/policy.py`` rather
than a decorator here — that table is the auditable map of the whole surface, and a route
that gated itself would be invisible to anyone reading it.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from pramanyx.obs.week import Week, report
from pramanyx.govern.run_cost import Plan
from pramanyx.govern.sql_budget import Conflict
from pramanyx.security.authz import connection_owner_guard

router = APIRouter(tags=["governance"])


@router.get("/usage")
def get_usage(
    by: str = Query(default="provider,model",
                    description="Comma-separated axes: provider, model, feature, "
                                "org_id, user_id, conn_id"),
    scan: int = Query(default=5000, ge=1, le=100_000),
    org_id: Optional[str] = None,
):
    """Model usage and cost, grouped by the requested axes.

    The response carries ``unattributed`` and ``coverage`` per axis alongside the rows.
    That is not padding: ``user_id`` is 0% populated in local mode, and a page that folded
    those into one blank-named group would present it as a real cohort. Cost likewise
    reports ``cost_is_complete`` — a model with no declared price contributes nothing to
    the total rather than being counted as free.
    """
    from pramanyx.obs.usage import AXES, ensure_catalogue_prices, usage_report
    from pramanyx.org.context import current_org_id

    org = current_org_id()
    if org_id is not None and org_id != org:
        raise HTTPException(status_code=403, detail="Usage is limited to the current organization.")
    axes = tuple(a.strip() for a in (by or "").split(",") if a.strip())
    if not axes:
        raise HTTPException(status_code=400, detail="`by` needs at least one axis")
    if unknown := [a for a in axes if a not in AXES]:
        raise HTTPException(
            status_code=400,
            detail=f"unknown axis/axes {unknown}; known: {sorted(AXES)}")
    # Ask the provider's catalogue for rates (at most hourly) BEFORE pricing, as the obs summary does: this reader never
    # did, so on a fresh API process Spend read "$0.00 at least" until something else loaded them (2026-10-12).
    ensure_catalogue_prices()
    return usage_report(axes=axes, org_id=org, scan=scan).to_dict()


@router.post("/usage/reconcile")
def reconcile_usage(body: Week, response: Response):
    """Read-only comparison of seven UTC days. Supplied charges are not persisted."""
    response.headers["Cache-Control"] = "private, no-store"
    try:
        return report(body)
    except PermissionError as exc:
        raise HTTPException(403, "The bill must belong to the active organization.") from exc
    except OverflowError as exc:
        raise HTTPException(413, "This week exceeds the comparison limit. No partial totals returned.") from exc


@router.get("/usage/cost-sql")
def get_cost_sql():
    """The copy-pasteable cost query against our own session log.

    Served rather than only documented so it stays the same string the module computes
    from — `pramanyx_ops` reads that table directly, and an agent writing its own SQL needs
    column names that are real today, not as of whenever a doc was last edited.
    """
    from pramanyx.obs.usage import COST_SQL

    return {"sql": COST_SQL, "table": "session_events", "kind": "llm_call"}


@router.get("/audit/feed")
def get_audit_feed(
    category: Optional[str] = Query(default=None,
                                    description="data_access | governance_change | "
                                                "action_decision | model_call | "
                                                "human_verdict | enforcement"),
    limit: int = Query(default=100, ge=1, le=1000),
    since: Optional[str] = Query(default=None, description="from this "
                                 "date or moment (ISO-8601), inclusive"),
    until: Optional[str] = Query(default=None, description="before this "
                                 "date or moment, exclusive"),
    cursor: Optional[str] = Query(default=None, description="the "
                                  "`next_cursor` of the page before"),
):
    """Governance events across every audit sink, newest first.

    Five sinks record governance-relevant events and none knows about the others; this
    reads them under one category vocabulary. An unknown category is a 400 rather than an
    empty list — "no events" and "that category does not exist" are different answers.

    `since`/`until` bound the window and `cursor` pages past the newest thousand — a position in the feed's own
    order, so a page never shifts as events arrive. Always: they came with Arc TC-5 and were read only while the
    organisation asked for a reason to read runs, a switch that says nothing about the feed (R7b, 2026-12-09: turning
    it on silently unlocked the dates and the export, and off the export answered 404 "Not Found").
    """
    from pramanyx.govern.audit_categories import CATEGORIES, BadWindow, feed, feed_page

    if not (since or until or cursor):
        # The newest events, as ever — `feed` degrades past a sink it cannot read rather than refusing the page.
        try:
            events = feed(category=category, limit=limit)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"categories": list(CATEGORIES), "category": category,
                "count": len(events), "events": [e.to_dict() for e in events]}
    try:
        page = feed_page(category=category, limit=limit, since=since, until=until, cursor=cursor)
    except BadWindow as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"categories": list(CATEGORIES), "category": category,
            "count": len(page["events"]), "events": [e.to_dict() for e in page["events"]],
            "since": page["since"], "until": page["until"],
            "next_cursor": page["next_cursor"]}


@router.get("/audit/feed/export")
def export_audit_feed(
    format: str = Query(default="csv", description="csv | jsonl"),
    category: Optional[str] = None,
    since: Optional[str] = None,
    until: Optional[str] = None,
):
    """The feed's whole window as a file, streamed page by page through the same cursor, with the same filters as the
    feed. Served whatever the organisation's settings: the reason-to-read switch gates reading a run's payload and
    exporting the ledger, never the audit feed (R7b)."""
    from fastapi.responses import StreamingResponse

    from pramanyx.govern.audit_categories import BadWindow, export_rows

    try:
        rows = export_rows(fmt=format, category=category, since=since, until=until)
    except BadWindow as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    media = "text/csv" if format == "csv" else "application/x-ndjson"
    name = f"pramanyx-governance-feed.{'csv' if format == 'csv' else 'jsonl'}"
    return StreamingResponse(rows, media_type=media,
                             headers={"Content-Disposition": f"attachment; filename={name}"})


@router.get("/governance/gate-map")
def get_gate_map():
    """Every door in and out, as a person reads it: where a statement reaches a warehouse and how
    its dialect is handled (the census the build is held to), and each law of the departure gate
    with what it held. A read; an install without the census says so."""
    from pramanyx.govern.gate_map import gate_map

    return gate_map()


# ── usage caps (G4's missing door, 2026-09-06) ────────────────────────────────


class CapIn(BaseModel):
    scope: str
    subject: str = "*"
    metric: str
    limit: float = Field(ge=0)
    window_hours: int = Field(default=24, ge=1)
    action: str = "alert"


@router.get("/governance/caps")
def list_usage_caps(observe: bool = True):
    """Every declared cap, with the vocabulary the form needs and — because a cap
    without its measurement is just a wish — the observed value of each cap's metric
    over its own window, read through the same rollup the usage page shows."""
    from pramanyx.govern.cap_store import list_caps
    from pramanyx.govern.usage_caps import ACTIONS, METRICS, SCOPES, observed_usage
    from pramanyx.org.context import current_org_id

    caps = [c.to_dict() for c in list_caps()]
    if observe and caps:
        org = current_org_id()
        seen: dict[tuple, dict] = {}
        for cap in caps:
            key = (cap["scope"], cap["subject"], cap["window_hours"])
            if key not in seen:
                try:
                    seen[key] = observed_usage(
                        org_id=org,
                        user_id=cap["subject"] if cap["scope"] == "user" else "",
                        window_hours=cap["window_hours"])
                except Exception as exc:
                    from pramanyx.kernel.errors import tolerate
                    tolerate(exc, "cap list: observed usage unreadable; caps still served",
                             counter="govern.caps.observe")
                    seen[key] = {}
            cap["observed"] = seen[key].get(cap["metric"])
    return {"caps": caps, "scopes": list(SCOPES), "metrics": list(METRICS),
            "actions": list(ACTIONS)}


@router.put("/governance/caps")
def put_usage_cap(body: CapIn):
    """Declare (or replace) one cap. The author is the identified caller — a limit
    nobody set is not a policy, so without a sign-in it is the person the request acts
    for (`authz.caller`), never blank and never the word ``operator``."""
    from pramanyx.govern.cap_store import set_cap
    from pramanyx.org.context import current_user_id
    from pramanyx.security.authz import caller

    try:
        cap = set_cap(body.scope, body.subject, body.metric, body.limit,
                      window_hours=body.window_hours, action=body.action,
                      set_by=current_user_id() or caller())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return cap.to_dict()


@router.delete("/governance/caps")
def delete_usage_cap(scope: str, metric: str, subject: str = "*",
                     window_hours: int = Query(default=24, ge=1)):
    """Remove one cap — a real delete, per the store's own law (a retired cap that
    still reads as present would keep refusing work after the operator lifted it)."""
    from pramanyx.govern.cap_store import clear_cap
    from pramanyx.org.context import current_user_id
    from pramanyx.security.authz import caller

    removed = clear_cap(scope, subject, metric, window_hours=window_hours,
                        cleared_by=current_user_id() or caller())
    if not removed:
        raise HTTPException(status_code=404, detail="no cap matches those dimensions")
    return {"removed": True, "scope": scope, "subject": subject, "metric": metric,
            "window_hours": window_hours}


@router.get("/governance/tags")
def get_governed_tags(key: str | None = None, securable_prefix: str | None = None,
                      limit: int = 200):
    """Browse the G2 governed-tag plane (read-only). S1/J13: the governance axis
    was write-only — tags existed in the store with no route and no UI, so a
    'Certified' securable could never LOOK certified. Writes stay with the
    clearance machinery; this is the render path."""
    from dataclasses import asdict

    from pramanyx.govern.tag_store import list_tags
    return [asdict(t) for t in
            list_tags(key=key, securable_prefix=securable_prefix, limit=limit)]


# ── certified and deprecated (the ontology study, Phase 1, 2026-11-17) ───────────────────────────────────────────────

class CertificationIn(BaseModel):
    kind: str = Field(min_length=1, max_length=20)      # table · document · dashboard · canvas
    ref: str = Field(min_length=1, max_length=300)      # the table's name, or the asset's id
    connection_id: str = Field("", max_length=80)
    schema_name: str = Field("", alias="schema", max_length=120)
    status: str = Field("", max_length=20)              # certified · deprecated · "" to clear
    why: str = Field("", max_length=400)


def _curator_or_owner(kind: str, ref: str, who: str, principal) -> bool:
    """A curator — whoever administers the organisation — certifies anything; a document's owner certifies their own."""
    from pramanyx.rbac.permissions import Permission
    from pramanyx.rbac.resolver import has_permission
    if has_permission(principal, Permission.ADMIN_MANAGE_ORG):
        return True
    if kind == "document":
        from pramanyx.knowledge.access import access_of
        from pramanyx.knowledge.indexer import get_document
        entry = get_document(ref) or {}
        owner = str(access_of(entry).get("owner") or "") if entry else ""
        return bool(owner) and owner.lower() == who.replace("user:", "").lower()
    return False


@router.put("/governance/certification", dependencies=[Depends(connection_owner_guard)])
def put_certification(body: CertificationIn, request: Request):
    """Certify or deprecate a table, document or dashboard — a curator's word (a document's owner's for
    their own), never an agent's. A deprecation says why. Clearing it is an empty ``status``."""
    from pramanyx.govern.certification import securable_for, set_certification
    from pramanyx.rbac.agent_gate import is_agent_request
    from pramanyx.security.authz import acting_person
    if is_agent_request(request):
        raise HTTPException(status_code=403, detail="certifying or deprecating an asset is a person's own call; an agent cannot make it")
    principal = getattr(request.state, "principal", None)
    who = acting_person(principal)
    if not _curator_or_owner(body.kind, body.ref, who, principal):
        raise HTTPException(status_code=403, detail="only a curator — the organisation's owner or an admin — certifies "
                                                    "or deprecates this; a document's owner does their own")
    try:
        securable = securable_for(body.kind, body.ref, connection_id=body.connection_id, schema=body.schema_name)
        now = set_certification(securable, body.status, by=who, why=body.why)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"securable": securable, "certification": now}


@router.get("/governance/certification", dependencies=[Depends(connection_owner_guard)])
def get_certification(kind: str, connection_id: str = "", ref: str = "", schema: str = ""):
    """What is certified or deprecated: one asset (``ref``), or every one of a kind (a connection's tables).

    A table is read under its ``schema``, as it is written (2026-11-23: the write named the schema and this read did
    not, so a table certified on its page read as uncertified the next time the page opened)."""
    from pramanyx.govern import certification as K
    try:
        if ref:
            return {"certification": K.certification_of(K.securable_for(kind, ref, connection_id=connection_id,
                                                                         schema=schema))}
        if kind == "table":
            if not connection_id:
                raise ValueError("a connection's tables are read by its id")
            return {"by_ref": K.tables_of(connection_id)}
        if kind not in K.KINDS:
            raise ValueError(f"one of {', '.join(K.KINDS)}")
        return {"by_ref": K.artifacts_of(kind)}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.get("/usage/sql/estimate")
def preview_sql_cost(response: Response):
    """Local price card at the current revision. No warehouse operation."""
    from pramanyx.govern.sql_budget import quote_run
    from pramanyx.govern.sql_meter import actor

    response.headers["Cache-Control"] = "private, no-store"
    return quote_run(actor())


@router.get("/usage/sql")
def sql_spend(response: Response):
    from pramanyx.govern.sql_budget import policy, spending
    from pramanyx.govern.sql_meter import actor

    response.headers["Cache-Control"] = "private, no-store"
    return {**policy(), **spending(actor())}


class SqlPlanChange(BaseModel):
    revision: int = Field(ge=0)
    plan: Plan | None


@router.put("/usage/sql/plan")
def configure_sql_spend(body: SqlPlanChange):
    from pramanyx.govern.sql_budget import configure
    from pramanyx.govern.sql_meter import actor

    try:
        return {"revision": configure(body.plan, author=actor(), expected=body.revision)}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/usage/sql/bills")
def record_sql_bill(body: Week):
    from pramanyx.govern.sql_budget import record_bill
    from pramanyx.govern.sql_meter import actor

    try:
        return record_bill(body, author=actor())
    except PermissionError as exc:
        raise HTTPException(403, "Use the active organization.") from exc
    except OverflowError as exc:
        raise HTTPException(413, "Too much activity to record this bill.") from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
