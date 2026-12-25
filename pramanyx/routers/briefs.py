"""Scheduled briefing subscriptions — CRUD + test delivery.

A subscription pushes a connection's briefing on a recurring schedule through an
existing notification trigger. See pramanyx/briefing/.

The canonical paths are ``/briefing/subscriptions*``. The older ``/briefs/*`` paths stay
registered as thin ``deprecated=True`` aliases that delegate to the handlers below, so a
client pinned to them keeps working for one release.
"""
from __future__ import annotations

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from pramanyx.licensing import Capability, gate
from pramanyx.security.authz import connection_owner_guard


def _brief_owner_guard(request: Request) -> None:
    """Object-level authz (SEC-05 / DATA-06): a by-id subscription route is reachable
    only by the org that owns the underlying connection. No-op on the list/create
    routes (no ``sub_id``) and in localhost mode."""
    from pramanyx.security.authz import check_owner, get_principal
    if (sid := request.path_params.get("sub_id")):
        from pramanyx.briefing.store import get_subscription
        from pramanyx.workspace.context import current_workspace_id
        sub = get_subscription(sid)
        if sub and sub.workspace_wide and current_workspace_id() != sub.workspace_id:
            raise HTTPException(404, "Subscription not found")
        principal = get_principal(request)
        check_owner("brief", sid, principal)
        if principal and request.url.path.endswith("/test"):
            # A preview or manual delivery must not open another user's app
            # through that user's still-valid subscription.
            from pramanyx.dashboards import sharing
            if sub and sub.content == "dashboard":
                try:
                    sharing.read_shared(sub.conn_id, sub.dashboard_owner, sub.dashboard, reader=principal.user_id)
                except sharing.Refused as exc:
                    raise HTTPException(status_code=403, detail=str(exc)) from exc


#: DATA-06 — every connection a door of this router names belongs to the caller's org (identity on).
router = APIRouter(tags=["briefing"], dependencies=[Depends(_brief_owner_guard), Depends(connection_owner_guard)])


@router.post("/briefing/workspace/edition")
def write_workspace_edition(request: Request, workspace_id: str, preset: str | None = None,
                            start: date | None = None, end: date | None = None, reader: str | None = None):
    from pramanyx.briefing.workspace import generate
    from pramanyx.routers.exploration import resolve_briefing_reader

    if not preset and not (start and end):
        raise HTTPException(422, "Choose an edition period.")
    try:
        parts = generate(workspace_id, preset, resolve_briefing_reader(request, reader), start=start, end=end)
    except LookupError as exc:
        raise HTTPException(409, str(exc)) from exc
    return parts[0][2]["workspace_issue"]


class _SubscriptionBody(BaseModel):
    workspace_id: str = ""
    workspace_wide: bool = False
    conn_id:    str
    name:       str
    trigger_id: str = ""
    # Arc BR-5 — a Slack bot and channel instead of a trigger; the Briefing's scope; the
    # automation it replaces. Sent only by a client that knows them.
    bot_id:     str = ""
    channel:    str = ""
    schema_name: str = ""
    briefing_group: str = ""
    supersedes: str = ""
    period:     str = "week"        # "week" | "day" | "month" | "year"
    send_cron:  str = ""            # optional explicit cron; derived from period if blank
    enabled:    bool = True
    content:    str = "alert_summary"      # "alert_summary" | "briefing" | "dashboard"
    # The dashboards study's R21 — the published dashboard a subscription sends, whose it is, its file, and an address to email.
    dashboard:  str = ""
    dashboard_owner: str = ""
    file_format: str = ""
    email_to:   str = ""
    #: Audit R9 (2026-12-09) — send a first copy at once, or wait for the first scheduled time (the default: SP-7's rule
    #: for a schedule made by a person). A new subscription had no previous run, so the heartbeat sent it on its next
    #: tick while the app's dialog said "the first send goes at its next time". Read on create only.
    first_copy_now: bool = False


def _validate_destination(body: "_SubscriptionBody") -> None:
    """A subscription delivers through an Action Hub trigger or a Slack bot and channel, and
    replaces only an automation of its own connection. Refused with the reason."""
    from pramanyx.notifications.store import get_trigger
    if body.workspace_wide:
        if body.content != "briefing" or not body.workspace_id or body.schema_name or body.supersedes or body.email_to:
            raise HTTPException(422, "Choose a workspace Briefing without a fixed schema.")
        if not body.trigger_id and not body.bot_id:
            return
    if body.email_to:
        from pramanyx.automations.email import is_address
        if body.content != "dashboard":
            raise HTTPException(status_code=422, detail="only a dashboard subscription goes by email")
        if not is_address(body.email_to):
            raise HTTPException(status_code=422, detail="that is not an email address")
        return
    if body.bot_id:
        from pramanyx.slackbots.store import get_bot
        if get_bot(body.bot_id) is None:
            raise HTTPException(status_code=400, detail="Slack bot not found")
        if not body.channel.strip():
            raise HTTPException(status_code=422, detail="a Slack bot needs a channel to post in")
    elif not get_trigger(body.trigger_id):
        raise HTTPException(status_code=400, detail="Delivery trigger not found — create an Action Hub trigger first")
    if body.supersedes:
        from pramanyx.automations.store import get_automation
        replaced = get_automation(body.supersedes)
        if replaced is None or replaced.conn_id != body.conn_id:
            raise HTTPException(status_code=422, detail="the automation it replaces is not one of this connection's")


def _dashboard_reader(body: "_SubscriptionBody", request: Request) -> tuple[str, str]:
    """Whose dashboard a subscription sends and who reads it: a person subscribes only to a published version they may read."""
    from pramanyx.dashboards import sharing
    from pramanyx.dashboards.home import person_of
    from pramanyx.dashboards.subscribe import FORMATS, check_recipient
    if body.file_format not in FORMATS:
        raise HTTPException(status_code=422, detail="a dashboard is sent as a PDF or a PNG")
    person = person_of(request)
    owner = body.dashboard_owner or person
    try:
        sharing.read_shared(body.conn_id, owner, body.dashboard, reader=person)
        check_recipient(body.conn_id, owner, body.dashboard, body.email_to)
    except sharing.Refused as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return owner, person


def _validate_period(period: str, content: str = "alert_summary") -> None:
    if content == "alert_summary" and period in ("week", "day"):
        return
    from pramanyx.briefing.models import CONTENTS
    from pramanyx.knowledge import period_brief
    if period not in period_brief.PERIODS:
        raise HTTPException(status_code=422, detail=period_brief.refusal(period))
    if content not in CONTENTS:
        raise HTTPException(status_code=422, detail="content must be 'alert_summary', 'briefing' or 'dashboard'")
    if content == "alert_summary":
        raise HTTPException(status_code=422, detail=(
            f"there is no {period}ly alert summary — only daily and weekly ones; a {period} "
            "subscription sends the Briefing written for its period (content 'briefing')"))


@router.get("/briefing/organisation")
def get_organisation_briefing():
    """The organisation first (the 2027 study §E item 2): every visible connection's latest kept
    Briefing folded into one view — as-of, version, headline, lede, measured figures — and, for a
    connection with none kept, a row that says so. No narrative is written across connections."""
    from pramanyx.briefing.organisation import organisation_briefing
    return organisation_briefing()


def _may_see(conn_id: str) -> bool:
    from pramanyx.security.authz import org_visible_conn_ids
    visible = org_visible_conn_ids()
    return visible is None or not conn_id or conn_id in visible


@router.get("/briefing/deliveries")
def list_briefing_deliveries(conn_id: str, covers: str, scope_key: str = "", recipe: str = "") -> dict:
    """Every delivery of one Briefing — the scope and range the page is showing — newest first, each
    naming the version that left and whether it has been restated since. A read; nothing is sent."""
    from pramanyx.briefing import deliveries
    if not _may_see(conn_id):
        raise HTTPException(status_code=404, detail="No such connection")
    return deliveries.deliveries_of(conn_id, {"period": {"covers": covers, "period": recipe}},
                                    scope_key=scope_key or conn_id)


@router.get("/briefing/deliveries/{delivery_id}")
def get_briefing_delivery(delivery_id: str) -> dict:
    """One delivery with the Briefing as it was sent — the version it cites, not today's."""
    from pramanyx.briefing import deliveries
    row = deliveries.delivery(delivery_id)
    if row is None or not _may_see(row.get("connection_id") or ""):
        raise HTTPException(status_code=404, detail="No such delivery")
    return row


@router.get("/briefing/subscriptions")
def list_briefing_subscriptions(conn_id: Optional[str] = None):
    from pramanyx.briefing.store import list_subscriptions
    from pramanyx.security.authz import org_visible_conn_ids
    from pramanyx.workspace.context import current_workspace_id
    workspace = current_workspace_id()
    org_conns = org_visible_conn_ids()  # DATA-06: only this org's subscriptions
    from pramanyx.metastore import scoped_to_workspace
    subs = [
        s for s in list_subscriptions(conn_id)
        if (org_conns is None or s.conn_id in org_conns)
        and (not s.workspace_wide or s.workspace_id == workspace)
    ]
    subs = scoped_to_workspace(subs, key="conn_id")  # …then to the active workspace
    return {"subscriptions": [s.to_dict() for s in subs]}


@router.get("/briefs/subscriptions", deprecated=True)
def list_brief_subscriptions(conn_id: Optional[str] = None):
    """DEPRECATED alias of ``GET /briefing/subscriptions``.

    Identical payload — it delegates to the handler above. Use ``/briefing/subscriptions``.
    """
    return list_briefing_subscriptions(conn_id)


@router.post("/briefing/subscriptions", status_code=201, dependencies=[gate(Capability.SCHEDULED_BRIEFS)])
def create_briefing_subscription(body: _SubscriptionBody, request: Request):
    from pramanyx.briefing.models    import BriefSubscription
    from pramanyx.briefing.store     import save_subscription
    from pramanyx.security.authz   import check_owner, get_principal

    check_owner("connection", body.conn_id, get_principal(request))  # DATA-06: no cross-org subscribe
    if body.workspace_wide:
        from pramanyx.briefing.workspace import connections
        from pramanyx.workspace.context import current_workspace_id
        if current_workspace_id() != body.workspace_id or body.conn_id not in connections(body.workspace_id):
            raise HTTPException(403, "Choose a connection in this workspace.")
    _validate_period(body.period, body.content)
    _validate_destination(body)
    owner, reader = _dashboard_reader(body, request) if body.content == "dashboard" else ("", "")
    if body.briefing_group:
        from pramanyx.briefing.guide import function_groups
        if body.content != "briefing" or body.briefing_group not in {g["id"] for g in function_groups()}:
            raise HTTPException(422, "Select an existing Briefing team.")
    sub = BriefSubscription(
        conn_id=body.conn_id, name=body.name, trigger_id=body.trigger_id,
        workspace_wide=body.workspace_wide, workspace_id=body.workspace_id if body.workspace_wide else "",
        period=body.period, send_cron=body.send_cron, enabled=body.enabled,
        content=body.content, bot_id=body.bot_id, channel=body.channel.strip(),
        schema_name=body.schema_name, supersedes=body.supersedes,
        **({"dashboard": body.dashboard, "dashboard_owner": owner, "file_format": body.file_format,
            "email_to": body.email_to.strip(), "reader": f"user:{reader}"} if body.content == "dashboard" else
           {"reader": f"group:{body.briefing_group}"} if body.briefing_group else {}),
    )
    saved = save_subscription(sub)
    # No scheduler sync: the automation heartbeat reads the subscription store live
    # each tick (virtual adoption), so a saved row is already scheduled.
    return {**saved.to_dict(), **_first_send(saved, body.first_copy_now)}


def _first_send(sub, now_too: bool) -> dict:
    """When the first copy goes, and make it so (audit R9). Waiting for the first scheduled time is the heartbeat's own
    "it was checked and did nothing" mark, written as the subscription is made: the engine counts a check as a previous
    run (`engine._schedule_fired`), so the cron is next due at its first time — no new state. ``now_too``: no mark, so
    the next tick (within a minute, when the schedulers run) sends a first copy."""
    from datetime import datetime, timezone

    from pramanyx.automations.adopt import BRIEF_PREFIX
    from pramanyx.automations.engine import next_fire_utc
    from pramanyx.automations.store import record_check
    now = datetime.now(timezone.utc)
    if not now_too:
        record_check(f"{BRIEF_PREFIX}{sub.id}", now.isoformat(), "not_fired", "made — it waits for its first scheduled time")
    first = next_fire_utc(sub.resolved_cron(), now, "")
    return {"first_copy_now": now_too,
            "first_send_at": "" if now_too else (first.strftime("%Y-%m-%dT%H:%M:%SZ") if first else "")}


@router.post(
    "/briefs/subscriptions",
    status_code=201,
    dependencies=[gate(Capability.SCHEDULED_BRIEFS)],
    deprecated=True,
)
def create_brief_subscription(body: _SubscriptionBody, request: Request):
    """DEPRECATED alias of ``POST /briefing/subscriptions``.

    Same body, same payload, same persisted subscription — it delegates to the handler
    above. Use ``/briefing/subscriptions``.
    """
    return create_briefing_subscription(body, request)


@router.put("/briefing/subscriptions/{sub_id}", dependencies=[gate(Capability.SCHEDULED_BRIEFS)])
def update_briefing_subscription(sub_id: str, body: _SubscriptionBody):
    from pramanyx.briefing.store     import get_subscription, save_subscription

    existing = get_subscription(sub_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Subscription not found")
    if existing.workspace_wide and (body.conn_id != existing.conn_id or body.content != "briefing"):
        raise HTTPException(422, "A workspace schedule cannot change owners or content.")
    if (body.period, body.content) != (existing.period, existing.content):
        # validated only when it CHANGES: a subscription saved under an earlier rule can still be
        # paused or renamed (branch review, 2026-09-24)
        _validate_period(body.period, body.content)

    existing.conn_id    = body.conn_id
    existing.name       = body.name
    existing.trigger_id = body.trigger_id
    existing.period     = body.period
    existing.send_cron  = body.send_cron
    existing.enabled    = body.enabled
    existing.content    = body.content
    # Arc BR-5 fields change only when SENT: an editor that does not know them keeps them
    for k in ("bot_id", "channel", "schema_name", "supersedes", "file_format", "email_to"):
        if k in body.model_fields_set:
            setattr(existing, k, getattr(body, k))
    if {"bot_id", "channel", "trigger_id", "supersedes", "email_to"} & body.model_fields_set:
        _validate_destination(_SubscriptionBody(**existing.model_dump(include=set(_SubscriptionBody.model_fields))))
    if existing.content == "dashboard" and existing.enabled:
        from pramanyx.dashboards import sharing
        from pramanyx.dashboards.subscribe import check_recipient
        try:
            check_recipient(existing.conn_id, existing.dashboard_owner, existing.dashboard, existing.email_to)
        except sharing.Refused as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    saved = save_subscription(existing)
    return saved.to_dict()


@router.put(
    "/briefs/subscriptions/{sub_id}",
    dependencies=[gate(Capability.SCHEDULED_BRIEFS)],
    deprecated=True,
)
def update_brief_subscription(sub_id: str, body: _SubscriptionBody):
    """DEPRECATED alias of ``PUT /briefing/subscriptions/{sub_id}``.

    Same body, same payload — it delegates to the handler above. Use ``/briefing/…``.
    """
    return update_briefing_subscription(sub_id, body)


@router.delete("/briefing/subscriptions/{sub_id}", status_code=204)
def delete_briefing_subscription(sub_id: str):
    from pramanyx.briefing.store     import delete_subscription
    if not delete_subscription(sub_id):
        raise HTTPException(status_code=404, detail="Subscription not found")


@router.delete("/briefs/subscriptions/{sub_id}", status_code=204, deprecated=True)
def delete_brief_subscription(sub_id: str):
    """DEPRECATED alias of ``DELETE /briefing/subscriptions/{sub_id}``. Use ``/briefing/…``."""
    delete_briefing_subscription(sub_id)


@router.post("/briefing/subscriptions/{sub_id}/test")
def test_briefing_subscription(sub_id: str, dry_run: bool = False):
    """Deliver the briefing immediately and return the outcome (status + preview). With
    ``dry_run`` (Arc BR-5) it is built and judged at the departure gate exactly as a send
    would be, and NOT sent: the preview and the verdict, nothing leaves."""
    if dry_run:
        from pramanyx.briefing.delivery import preview_subscription
        from pramanyx.briefing.store import get_subscription
        sub = get_subscription(sub_id)
        if sub is None:
            raise HTTPException(status_code=404, detail="Subscription not found")
        return preview_subscription(sub)
    from pramanyx.briefing.scheduler import trigger_now
    result = trigger_now(sub_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Subscription not found")
    return result


@router.post("/briefs/subscriptions/{sub_id}/test", deprecated=True)
def test_brief_subscription(sub_id: str):
    """DEPRECATED alias of ``POST /briefing/subscriptions/{sub_id}/test``.

    Identical payload — it delegates to the handler above. Use ``/briefing/…``.
    """
    return test_briefing_subscription(sub_id)
