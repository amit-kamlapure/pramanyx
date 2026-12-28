"""Personal, read-only business reviews over explicitly granted source fields."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from pramanyx.db.admission import governed_read, reserve
from pramanyx.db.connection import result_cache_tenancy
from pramanyx.db.registry import get_conn_type
from pramanyx.org.context import current_org_id
from pramanyx.pipeline import fabric, fabric_mirrors, fabric_refresh, runner, stock_transfer
from pramanyx.pipeline.cdc import Held
from pramanyx.pipeline.incremental import (
    FABRIC_ENGINES,
    source_catalog,
    source_digest,
    SOURCE_IDENTIFIER,
    read_source,
    open_source,
    source_visible,
    pipeline_scope,
)
from pramanyx.rbac.agent_gate import is_agent_request
from pramanyx.rbac.deps import gate_permission
from pramanyx.rbac.permissions import Permission
from pramanyx.record import collab_watch
from pramanyx.routers.profiles import allowed_tools
from pramanyx.security.authz import (
    caller,
    connection_owner_guard,
    get_principal,
    require_identity_enabled,
)
from pramanyx.security.service_principals import headers_present
from pramanyx.workspace.context import current_workspace_id


def review_session(request: Request, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    if (
        is_agent_request(request)
        or headers_present(request)
        or "catalog" not in allowed_tools(request, current_workspace_id())
        or require_identity_enabled() != (get_principal(request) is not None)
    ):
        raise HTTPException(403, "Business Fabric requires a personal Catalog session.")
    return source_digest(
        [current_org_id(), current_workspace_id(), caller(), result_cache_tenancy()]
    )


router = APIRouter(
    prefix="/catalog/fabric",
    tags=["Business Fabric"],
    lifespan=fabric_refresh.lifespan,
    dependencies=[
        Depends(connection_owner_guard),
        gate_permission(Permission.RESOURCE_READ),
        gate_permission(Permission.ANALYSIS_RUN),
    ],
)


router.post("/collab/{connection_id}/watch", dependencies=[
    gate_permission(Permission.RESOURCE_WRITE),
])(collab_watch.operate)


class Change(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    op: Literal[
        "create",
        "observe",
        "report",
        "invoice",
        "link",
        "authority",
        "rule",
        "approve",
        "reject",
        "refresh",
        "start_refresh",
        "stop_refresh",
        "withdraw",
        "assign",
        "unassign",
        "dissent",
        "stock_location",
        "pin_transfer",
    ]
    location: stock_transfer.Location | None = None
    transfer: stock_transfer.StockMove | None = None
    preview_token: str = Field("", max_length=64)
    revision: int = Field(ge=0, strict=True)
    name: str = Field("", max_length=90)
    object_type: str = Field("Customer", max_length=50)
    conn_id: str = Field("", max_length=80)
    table: str = Field("", max_length=200)
    key: str = Field("", max_length=80)
    column: str = Field("", max_length=80)
    external_id: str = Field("", max_length=100)
    amount: str = Field("", max_length=22)
    currency: str = Field("", max_length=3)
    field: str = Field("", max_length=80)
    record: str = Field("", max_length=64)
    relation: Literal["Same object", "Related payer", "Separate", "Review"] = "Review"
    reason: str = Field("", max_length=240)
    event_id: str = Field("", max_length=100)
    value: str = Field("", max_length=200)
    version: str = Field("1", max_length=32)
    effective: datetime | None = None
    remap: bool = False
    mirror_minutes: Literal[5, 15, 60] | None = None
    disproof: str = Field("", max_length=240)
    citation: int = Field(0, ge=0, strict=True)
    conditions: dict[str, str] = Field(default_factory=dict, max_length=8)


def require(valid, why):
    if not valid:
        raise HTTPException(422, why)


def _check(request, source):
    conn = source["conn_id"]
    if not conn:
        return
    scope = pipeline_scope(conn, get_principal(request), fabric=True)
    if source.get("provider"):
        if get_conn_type(conn) != source["provider"]:
            raise HTTPException(403, "Provider changed. Review the connection.")
        scope = fabric_mirrors.binding(scope, conn, source["provider"], source["table"])
    if scope != source["scope"] or not source_visible(conn, source):
        raise HTTPException(
            403, "Evidence withheld. Review the source grants and policies."
        )


def _events(request, owner, object_id):
    events = fabric.history(owner, object_id)
    if not events:
        raise HTTPException(404, "Review unavailable.")
    if events[-1]["kind"] == "Withdrawn":
        raise HTTPException(410, "Review access was withdrawn.")
    checked = set()
    for event in events:
        source = event.get("source")
        if source and source_digest(source) not in checked:
            _check(request, source)
            checked.add(source_digest(source))
    return events


def visible_columns(db, conn, table):
    parts = table.split(".")
    require(
        len(parts) == 2 and all(SOURCE_IDENTIFIER.fullmatch(p) for p in parts),
        "Choose a supported table.",
    )
    if not source_visible(conn, {"table": table}):
        raise HTTPException(403, "Table withheld.")
    if get_conn_type(conn) == "sqlite":
        require(parts[0] == "main", "Choose the main schema.")
        return {
            row[1]: row[2] for row in db.table_info(parts[1]) if SOURCE_IDENTIFIER.fullmatch(row[1])
        }
    return next(
        (
            s["types"]
            for s in source_catalog(db, conn, all_tables=True)
            if s["table"] == table
        ),
        {},
    )


@router.get("/columns/{conn_id}")
def columns(
    request: Request, conn_id: str, table: str, owner: str = Depends(review_session)
) -> list[str]:
    pipeline_scope(conn_id, get_principal(request), fabric=True)
    with open_source(conn_id) as db:
        provider = get_conn_type(conn_id)
        if provider in fabric_mirrors.PROVIDERS:
            fabric_mirrors.collection(db, conn_id, provider, table)
        return [
            c
            for c in visible_columns(db, conn_id, table)
            if SOURCE_IDENTIFIER.fullmatch(c)
            and source_visible(conn_id, dict(table=table, key=c, measure=c))
        ]


def _snapshot(request, events, body, *, read_guard=None):
    conn, table, key, column = body.conn_id, body.table, body.key, body.column
    require(
        conn and body.external_id and body.field, "Select a record and business field."
    )
    scope = pipeline_scope(conn, get_principal(request), fabric=True)
    provider = get_conn_type(conn)
    mirror = provider in fabric_mirrors.PROVIDERS
    if mirror:
        scope = fabric_mirrors.binding(scope, conn, provider, table)
        if provider == "frappe":
            require(key == "name" and column != key, "Choose the Frappe document name and a separate field.")
    origin = source_digest([scope, table, key])
    source = dict(
        origin=origin,
        record=source_digest([origin, body.external_id])[:24],
        conn_id=conn,
        table=table,
        key=key,
        measure=column,
        external_id=body.external_id,
        scope=scope,
    )
    if mirror:
        source["provider"] = provider
    _check(request, source)
    with open_source(conn) as db:
        if mirror:
            obj = fabric_mirrors.collection(db, conn, provider, table)
            stamp = fabric_mirrors.checkpoint(db, obj)
            if not stamp:
                raise HTTPException(409, "Sync this collection successfully before reading the mirror.")
        cols = visible_columns(db, conn, table)
        types = [cols.get(key), cols.get(column)]
        issue = ""
        value = ""
        if None in types:
            issue = "Mapped column missing. Choose a replacement."
        else:
            name = ".".join(f'"{part}"' for part in table.split("."))
            # Bind the requested key in the source and detect non-unique keys.
            sql = f'SELECT CAST("{key}" AS TEXT), "{column}" FROM {name} WHERE CAST("{key}" AS TEXT) = :record_id LIMIT 2'
            if read_guard:
                read_guard()
            try:
                rows = read_source(db, conn, sql, 2, params={"record_id": body.external_id})
            except Held as exc:
                raise HTTPException(409, str(exc)) from None
            matches = [
                v
                for k, v in rows
                if k is not None and str(k) != "NULL" and str(k) == body.external_id
            ]
            if (
                len(matches) != 1
                or matches[0] is None
                or str(matches[0]) in ("", "NULL")
            ):
                issue = "Expected one key with a non-empty value. Check the source."
            else:
                value = str(matches[0])
                require(len(value) <= 500, "Choose a short scalar field.")
        if mirror and stamp != fabric_mirrors.checkpoint(db, obj):
            raise HTTPException(409, "Mirror changed during the read. Verify again.")
    _check(request, source)
    event = fabric.observation(
        events,
        source,
        body.field,
        value,
        " / ".join(t or "missing" for t in types),
        "",
        "",
        body.remap,
        issue,
    )
    if mirror:
        # A local re-read cannot extend the provider's freshness window.
        event["verified"] = stamp.isoformat()
    return event


def _change(request, events, body, *, read_guard=None):
    state = fabric.project(events)
    effective = ""
    if body.effective:
        require(
            body.effective.tzinfo is not None
            and body.effective <= datetime.now(timezone.utc),
            "Effective time must include a time zone and cannot be in the future.",
        )
        effective = body.effective.astimezone(timezone.utc).isoformat()
    if body.op == "invoice":
        import re
        require(body.record in state["records"] and body.external_id and effective,
                "Select a source record and supply the invoice ID and event timestamp.")
        require(re.fullmatch(r"-?[0-9]{1,16}(?:\.[0-9]{1,4})?", body.amount)
                and re.fullmatch("[A-Z]{3}", body.currency), "Use a decimal amount and three-letter currency.")
        require(not any(e["kind"] == "Invoice" and e["external_id"] == body.external_id
                        for e in events), "That invoice ID is already recorded in this review.")
        return dict(kind="Invoice", record=body.record, external_id=body.external_id,
                    amount=str(Decimal(body.amount)), effective=effective, currency=body.currency)
    if body.op == "report":
        require(
            all(
                [
                    body.name,
                    body.external_id,
                    body.event_id,
                    body.value,
                    body.field,
                    body.version,
                ]
            ),
            "Supply a source, record, event ID, field, value and schema version.",
        )
        origin = source_digest(["reported", body.name])
        source = dict(
            record=source_digest([origin, body.external_id])[:24],
            origin=origin,
            conn_id="",
            table=body.name,
            external_id=body.external_id,
            measure=body.field,
        )
        return fabric.observation(
            events,
            source,
            body.field,
            body.value,
            body.version,
            body.event_id,
            effective,
            body.remap,
        )
    if body.op == "observe":
        return _snapshot(request, events, body)
    if body.op == "refresh":
        item = next(
            (e for e in reversed(events) if e.get("token") == body.record), None
        )
        require(
            item and body.conn_id and item["source"]["conn_id"] == body.conn_id,
            "Choose a connected observation.",
        )
        s = item["source"]
        return _snapshot(
            request,
            events,
            body.model_copy(
                update=dict(
                    conn_id=s["conn_id"],
                    table=s["table"],
                    key=s["key"],
                    column=s["measure"],
                    external_id=s["external_id"],
                    field=item["field"],
                    remap=False,
                )
            ),
            read_guard=read_guard,
        )
    if body.op == "link":
        require(
            body.record in state["records"] and body.reason,
            "Select a source and give the review reason.",
        )
        return dict(
            kind="Relationship",
            effective=effective,
            record=body.record,
            relation=body.relation,
            reason=body.reason,
        )
    if body.op == "authority":
        require(
            body.field in state["fields"]
            and (
                not body.record
                or any(
                    i["field"] == body.field
                    and i["source"]["record"] == body.record
                    and state["records"][body.record]["relation"] == "Same object"
                    for i in state["facts"]
                )
            ),
            "Choose a linked source for this field.",
        )
        return dict(kind="Authority", field=body.field, record=body.record)
    if body.op == "rule":
        require(
            body.conditions
            and all(
                k in state["fields"] and v.strip() and len(v) <= 500
                for k, v in body.conditions.items()
            ),
            "Choose fields and expected values.",
        )
        return dict(kind="Rule", conditions=body.conditions)
    if body.op == "assign":
        require(body.name and body.value and body.field in state["fields"]
                and body.field not in state["agents"], "Choose an unassigned field, agent name and expected value.")
        return dict(kind="Assigned", field=body.field, name=body.name, expected=body.value)
    if body.op == "unassign":
        require(body.field in state["agents"], "No agent for this field.")
        return dict(kind="Unassigned", field=body.field)
    if body.op == "dissent":
        require(body.reason and body.disproof and body.reason.casefold() != body.disproof.casefold()
                and state["status"] == "Review required" and not state["approval"] and not state["rejection"],
                "Provide a distinct alternative and a way to test it before deciding.")
        field = next((k for k in state["rule"] if state["fields"][k]["revision"] == body.citation), None)
        require(field, "Cite a current input to this decision.")
        # Check whether the match survives without the record relied upon.
        record = events[body.citation - 1]["source"]["record"]
        without = dict(kind="Relationship", revision=len(events)+1, relation="Separate",
                       reason="Alternative", record=record)
        return dict(kind="Dissent", evidence=state["evidence"], field=field,
                    reason=body.reason, disproof=body.disproof, citation=body.citation,
                    without=fabric.project([*events, without])["status"])
    if body.op in ("approve", "reject"):
        require(
            state["status"] == "Review required"
            and not state["approval"]
            and not state["rejection"],
            "No review awaiting approval.",
        )
        refs = [e["revision"] for e in state["dissent"]]
        if body.op == "reject":
            require(body.reason, "Record a reason for rejecting this review.")
            return dict(kind="Rejected", dissent=refs, evidence=state["evidence"], reason=body.reason)
        return dict(kind="Approved", dissent=refs, evidence=state["evidence"])
    raise HTTPException(422, "Choose a review operation.")


def background_read(claim, auth, mapping, mirror_minutes):
    """Rebuild the owner's live authority without storing session headers or credentials."""
    owner, object_id, token = claim[:3]

    def authorize(principal, events=None):
        fabric_refresh.require_reader(principal, auth["conn_id"], claim=claim if events is not None else None,
                                      events=events)
        request = Request({"type": "http", "headers": [], "state": {"principal": principal}})
        if review_session(request, Response()) != owner:
            raise PermissionError
        return request

    @governed_read
    def read(conn_id):
        # Waiting for capacity may have outlived the grant.
        with runner._acting(auth) as current:
            request = authorize(current)
            events = _events(request, owner, object_id)
            fabric_refresh.require_reader(current, conn_id, claim=claim, events=events)
            fact = next((e for e in reversed(events) if e.get("token") == token), None)
            if not fact or fact["kind"] == "Held" or source_digest(fact["source"]) != mapping:
                raise PermissionError
            if not fabric_refresh.active(claim):
                return {}
            body = Change(op="refresh", revision=len(events), record=token, conn_id=conn_id)
            source = fact["source"]
            if source["conn_id"] != conn_id:
                raise PermissionError
            mirror = get_conn_type(conn_id) in fabric_mirrors.PROVIDERS

            def guard():
                with runner._acting(auth) as person:
                    if mirror:
                        fabric_mirrors.authorize(person, conn_id)
                    _check(authorize(person, events), source)
                    if not fabric_refresh.active(claim):
                        raise PermissionError

            if mirror:
                if not source.get("provider") or mirror_minutes not in (5, 15, 60):
                    raise PermissionError
                with fabric_mirrors.refreshed(source, guard) as stamp:
                    event = _change(request, events, body, read_guard=guard)
                    if event.get("verified") != stamp.isoformat():
                        raise PermissionError
            else:
                if mirror_minutes or source.get("provider"):
                    raise PermissionError
                event = _change(request, events, body, read_guard=guard)
            return dict(events=events, event=event)

    with runner._acting(auth) as principal:
        authorize(principal)
        result = read(auth["conn_id"])
    if "event" not in result:
        return None
    with runner._acting(auth) as principal:
        request = authorize(principal, result["events"])
        if mirror_minutes:
            fabric_mirrors.authorize(principal, auth["conn_id"])
        if source_digest(result["event"]["source"]) != mapping:
            raise PermissionError
        # Recheck the whole review, including permissions on its other evidence.
        _events(request, owner, object_id)
    return result["events"], result["event"]


def _view(object_id, events, through=None, *, owner=None):
    # Project copies so that preparing a response cannot remove replay guards.
    events = [dict(e, source=dict(e["source"])) if "source" in e else e for e in events]
    visible = events[:through]
    if not visible or (through and through > len(events)):
        raise HTTPException(404, "Revision unavailable.")
    clock = (
        datetime.fromisoformat(visible[-1]["received"].replace("Z", "+00:00"))
        if through
        else None
    )
    view = dict(
        id=object_id,
        name=events[0]["name"],
        object_type=events[0]["object_type"],
        revision=len(events),
        timeline=events,
        stock=list(stock_transfer.locations(visible).values()),
        transfers=[e for e in visible if e["kind"] == "Transfer preview"],
        **fabric.project(visible, clock),
    )
    if owner and through is None:
        view["background"] = fabric_refresh.status(owner, object_id)
        view["scheduler_available"] = fabric_refresh.available()
        for event in events:
            if event["kind"] == "Refresh started" and event.get("mirror_minutes"):
                if event["watch"] in view["background"]:
                    view["background"][event["watch"]]["mirror_minutes"] = event["mirror_minutes"]
    # Connection fingerprints are server-side guards, not part of field lineage.
    for event in events:
        if "source" in event:
            event["source"].pop("scope", None)
            event["source"].pop("origin", None)
            event.pop("signature", None)
    return view


@router.get("")
def reviews(request: Request, owner: str = Depends(review_session)) -> dict:
    items = []
    withheld = False
    for key in fabric.review_candidates(owner):
        try:
            events = _events(request, owner, key)
            first = events[0]
            items.append(
                dict(
                    id=key,
                    name=first["name"],
                    object_type=first["object_type"],
                    created=first["received"],
                    connections=sorted(
                        {
                            e["source"]["conn_id"]
                            for e in events
                            if e.get("source", {}).get("conn_id")
                        }
                    ),
                    subjects=list(
                        dict.fromkeys(
                            e["source"]["table"].split(".")[-1]
                            for e in events
                            if e.get("source")
                        )
                    ),
                )
            )
        except HTTPException as exc:
            if exc.status_code != 410:
                withheld = True
    items.sort(key=lambda row: row["created"], reverse=True)
    return dict(
        items=items,
        withheld=withheld,
        contract=dict(
            engines=FABRIC_ENGINES,
            read="Record key and one field",
            listen_seconds=fabric_refresh.INTERVAL,
            map="Reviewed links",
            act=False,
            verify="Read source again",
            valid_hours=24,
        ),
    )


@router.get("/reviews/{object_id}")
def review(
    object_id: str,
    request: Request,
    through: int | None = None,
    owner: str = Depends(review_session),
) -> dict:
    require(through is None or through >= 1, "Choose a positive revision.")
    return _view(object_id, _events(request, owner, object_id), through, owner=owner)


async def _admit_read(request: Request, body: Change, owner: str = Depends(review_session)):
    if body.op in ("observe", "refresh"):
        from contextlib import asynccontextmanager

        async with asynccontextmanager(reserve)(request):
            yield
    else:
        yield


@router.post(
    "/reviews/{object_id}",
    dependencies=[gate_permission(Permission.RESOURCE_WRITE), Depends(_admit_read)],
)
def change(
    object_id: str, body: Change, request: Request, owner: str = Depends(review_session)
) -> dict:
    if body.op == "create":
        require(
            body.name
            and body.object_type
            and object_id == "new"
            and body.revision == 0,
            "Name the new object and choose its type.",
        )
        events, object_id = [], uuid4().hex
        event = dict(kind="Created", name=body.name, object_type=body.object_type)
    else:
        events = _events(request, owner, object_id)
        if body.revision != len(events):
            raise HTTPException(409, "This review changed. Refresh before continuing.")
        if body.op in ("start_refresh", "stop_refresh"):
            principal = get_principal(request)
            if body.op == "start_refresh" and principal and principal.profile_groups:
                # Session-only profile groups cannot be verified by an unattended worker.
                raise HTTPException(403, "Background refresh cannot verify session-only profile groups.")
            updated = fabric_refresh.configure(owner, object_id, events, body.record, caller(),
                                               enable=body.op == "start_refresh", principal=principal,
                                               mirror_minutes=body.mirror_minutes)
            return _view(object_id, updated, owner=owner)
        if body.op == "withdraw":
            fabric.append(owner, object_id, events, {"kind": "Withdrawn"}, caller())
            return {"withdrawn": True}
        if body.op == "stock_location":
            require(body.location, "Supply the stock location.")
            event = stock_transfer.register(events, body.location)
        elif body.op == "pin_transfer":
            require(body.transfer, "Supply the transfer request.")
            result = stock_transfer.preview(events, fabric.project(events)["fields"], body.transfer)
            if body.preview_token != stock_transfer.token(owner, object_id, events, result):
                raise HTTPException(409, "Preview the current balances and commitments again.")
            event = dict(kind="Transfer preview", scenario=result)
        else:
            event = _change(request, events, body)
    return _view(object_id, fabric.append(owner, object_id, events, event, caller()), owner=owner)


@router.post("/reviews/{object_id}/transfer-preview")
def transfer_preview(object_id: str, body: stock_transfer.StockMove, request: Request,
                     owner: str = Depends(review_session)) -> dict:
    events = _events(request, owner, object_id)
    result = stock_transfer.preview(events, fabric.project(events)["fields"], body)
    return dict(revision=len(events), scenario=result,
                preview_token=stock_transfer.token(owner, object_id, events, result))


@router.get("/reviews/{object_id}/relationships")
def relationships(
    object_id: str,
    request: Request,
    effective: datetime,
    known: datetime | None = None,
    owner: str = Depends(review_session),
) -> dict:
    events = _events(request, owner, object_id)
    now = datetime.now(timezone.utc)
    known = known or now
    require(
        effective.tzinfo and known.tzinfo and effective <= known <= now,
        "Use zoned times from the past. Knowledge time must follow effective time.",
    )
    return dict(
        revision=len(events),
        effective=effective,
        known=known,
        edges=fabric.compare_relationships(events, effective, known),
    )


def waiting_reviews(request, workspace):
    """Re-evaluate the owner's subscriptions outside the shared Inbox cache.
    A new receipt replaces the one pending signal. An old decision cannot follow it.
    """
    from pramanyx.rbac.deps import require_permission

    if workspace and workspace != current_workspace_id():
        return []
    try:
        owner = review_session(request, Response())
        if "inbox" not in allowed_tools(request, current_workspace_id()):
            return []
        for perm in (
            Permission.RESOURCE_READ,
            Permission.ANALYSIS_RUN,
            Permission.RESOURCE_WRITE,
        ):
            require_permission(perm)(request)
    except HTTPException:
        return []
    rows = []
    for key in fabric.review_candidates(owner):
        try:
            events = _events(request, owner, key)
        except HTTPException as exc:
            # Previously accessible evidence can become unreadable after
            # key rotation or a missing revision. Keep other reviews available.
            if exc.status_code == 410:  # withdrawn between enumeration and read
                continue
            if exc.status_code not in (401, 403, 404, 409):
                raise
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "Review unavailable in this session", counter="fabric.review_unavailable")
            continue
        state = fabric.project(events)
        if (
            state["status"] != "Review required"
            or state["approval"]
            or state["rejection"]
        ):
            continue
        first = events[0]
        since = events[state["evidence"] - 1]["received"]
        rows.append(
            dict(
                source="fabric_review",
                lane="decide",
                id=key,
                title=first["name"],
                line=f"{first['object_type']} · Review evidence #{state['evidence']}",
                connection_id=None,
                connection_name="",
                since=since,
                waiting_ms=None,
                resolve=dict(
                    revision=str(len(events)), evidence=str(state["evidence"])
                ),
                key=f"fabric_review:{key}:{state['evidence']}",
            )
        )
    return sorted(rows, key=lambda r: r["since"], reverse=True)


@router.get("/reviews/{object_id}/decision")
def decision(object_id: str, through: int, corrected: int, request: Request,
             mode: Literal["event", "current", "period_end"] = "event",
             owner: str = Depends(review_session)) -> dict:
    from pramanyx.pipeline.fabric_decisions import explain
    return explain(_events(request, owner, object_id), through, corrected, mode)


@router.get("/reviews/{object_id}/replay")
def replay(object_id: str, through: int, left: int, right: int, request: Request,
           owner: str = Depends(review_session)) -> dict:
    return fabric.replay(_events(request, owner, object_id), through, left, right)


@router.get("/reviews/{object_id}/twin")
def twin(object_id: str, through: int, request: Request, owner: str = Depends(review_session)) -> dict:
    anchor = _events(request, owner, object_id)
    require(1 <= through <= len(anchor), "Choose an existing revision.")
    received = anchor[through - 1]["received"]
    at = datetime.fromisoformat(received.replace("Z", "+00:00"))
    objects = []
    withheld = False
    for key, revision in fabric.cuts(owner, object_id, through).items():
        try:
            # Authorize the entire live history before looking back in time.
            events = _events(request, owner, key)[:revision]
        except HTTPException as exc:
            if exc.status_code not in (403, 404, 409, 410):
                raise
            withheld = True
            continue
        state = fabric.project(events, at)
        objects.append(dict(
            id=key, name=events[0]["name"], type=events[0]["object_type"], revision=revision,
            status=state["status"], rule=state["rule"], fields=state["fields"],
            approval=state["approval"], rejection=state["rejection"],
            agents={k:v["name"] for k,v in state["agents"].items()},
            links=[dict(record=k, table=v["source"]["table"], key=v["source"]["external_id"],
                        relation=v["relation"], reason=v.get("reason",""))
                   for k,v in state["records"].items()]))
    objects.sort(key=lambda o: (o["id"] != object_id, o["name"], o["id"]))
    return dict(through=through, received=received, objects=objects, withheld=withheld)
