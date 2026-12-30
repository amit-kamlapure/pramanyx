"""Needs you — the Inbox's doors (the Atlas plan's §7.8, decision 2; the user, 2026-11-25: "Yes to all three, go ahead";
2026-11-26: "go ahead with the Inbox"). One view over every queue that waits on a person, by lane — what to decide,
alerts, the knowledge review by Area — each row read or not for the person signed in, and the count the rail shows.
Reading writes nothing (`record/needs_you.py`); marking read is the person's own record, one artifact for them.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from pramanyx.kernel.kept_reading import KeptReading

router = APIRouter(tags=["needs-you"])


def _scope(request: Request, workspace_id: Optional[str]):
    from pramanyx.routers.discover import scope_of
    return scope_of(request, workspace_id, None)


#: The view kept for a short while (2026-12-15). The rail asks for the count on every page and building it read every
#: queue — 0.55 s a page warm, 3.8 s cold, and one process's worth of CPU every other read on the page waited behind.
#: Kept for `KEPT_S` under who is looking, over which connections, and the newest event in the journal; never across a
#: content write this API served (`kernel.write_generation`). So a person's own mark, and any alert, run or proposal an event
#: announces, reads afresh at once; anything else shows within `KEPT_S`.
KEPT_S = 30.0
_kept = KeptReading("needs_you", KEPT_S, include_visits=False)


def _newest_event() -> int:
    try:
        from pramanyx.kernel.ledger import Ledger
        head = Ledger.default().events(limit=1)
        return int(head[0]["seq"]) if head else 0
    except Exception:  # noqa: BLE001 — an unreadable journal keeps nothing (the key is None below)
        return -1


def forget_kept() -> None:
    """Read the view afresh next time (tests; a person's own reset)."""
    _kept.forget()


def _needs_you(scope) -> dict:
    from pramanyx.discover.items import reading_key
    from pramanyx.record.needs_you import needs_you
    seq = _newest_event()
    key = None if seq < 0 else (reading_key(scope), seq)
    got, _said = _kept.read(key, lambda: needs_you(scope))
    return got


def _collab(request, scope):
    from urllib.parse import urlencode
    from fastapi import HTTPException, Response
    from pramanyx.routers.record import mission_channels
    from pramanyx.record.needs_you_pages import row
    from pramanyx.workspace.context import current_workspace_id
    from pramanyx.rbac.deps import require_permission
    from pramanyx.rbac.permissions import Permission

    from pramanyx.routers.profiles import allowed_tools
    if scope.workspace_id and scope.workspace_id != current_workspace_id():
        return []
    if "conversations" not in allowed_tools(request, current_workspace_id() or ""):
        return []
    try:
        require_permission(Permission.RESOURCE_READ)(request)
    except HTTPException:
        return []
    found = {}
    for cid in scope.connections:
        try:
            channels = mission_channels(cid, request, Response(), with_activity=True)["channels"]
        except HTTPException as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "Channel activity unavailable for this Inbox read")
            continue
        for channel in channels:
            for post in channel.get("activity", ()):
                waiting = "Needs input" in post["flags"]
                if not waiting and "Mentions" not in post["flags"]:
                    continue
                mid = channel["id"] + "." + post["id"]
                item = row("collab_clarification" if waiting else "collab_mention", mid,
                           "Coworker needs your clarification" if waiting else "You were mentioned in Collab",
                           tab="coworker",
                           connection_id=cid, since=post["at"], detail="Open the original message")
                item["resolve"]["href"] = "coworker?" + urlencode(dict(view="channels", conn=cid,
                    missionChannel=channel["id"], missionMessage=mid))
                found[mid] = dict(item, key="collab:" + mid, lane="for_you", connection_name=scope.connections[cid])
    return sorted(found.values(), key=lambda r: r["since"], reverse=True)


def _visible_maintenance(view, tools):
    # Resolve aliases as in the shell. Do not mutate the cached lanes or confuse
    # history readers with people allowed to start a new chat.
    aliases = {"health": "intelligence", "actions": "schedules", "monitors": "schedules",
               "evidence": "record", "graph": "ontology", "recents": "conversations"}
    lanes = []
    for lane in view["lanes"]:
        if lane["id"] != "look_after":
            lanes.append(lane)
            continue
        rows = [r for r in lane["rows"] if not r.get("page") or aliases.get(r["page"], r["page"]) in tools]
        unread = sum(not r["read"] for r in rows)
        lanes.append(dict(lane, rows=rows, count=len(rows), unread=unread))
        view = dict(view, badge=view["badge"] - lane["unread"] + unread, waiting=view["waiting"] - lane["count"] + len(rows))
    return dict(view, lanes=lanes)


def _personal(request, scope):
    # The shared view has a longer cache horizon than a private source grant.
    # Never merge private data into its cached dict, including its nested lists.
    from pramanyx.record.needs_you import read_marks
    from pramanyx.record.outcome_evidence import inbox_reviews
    from pramanyx.record.retail_case import inbox as retail_reviews
    from pramanyx.routers.cloud_workers import waiting_checks
    from pramanyx.routers.fabric import waiting_reviews

    from pramanyx.automations.operational import incidents
    from pramanyx.routers.profiles import allowed_tools
    view = _visible_maintenance(_needs_you(scope), allowed_tools(request, scope.workspace_id or "", navigation=True))
    for lane_id, source, read in (
        ("for_you", "Outcome reviews", lambda: inbox_reviews(request, scope)),
        ("for_you", "Retail reviews", lambda: retail_reviews(request, scope)),
        ("for_you", "Collab mentions", lambda: _collab(request, scope)),
        ("decide", "Business reviews", lambda: waiting_reviews(request, scope.workspace_id)),
        ("alerts", "Stopped schedules", lambda: incidents(request, scope)),
        ("alerts", "Metric checks", lambda: waiting_checks(request, scope)),
    ):
        try:
            rows = read()
            if not rows:
                continue
            marks = read_marks(scope.person)
        except Exception:  # noqa: BLE001 — keep unrelated queues available
            view = {**view, "said": [*view["said"], f"{source} unavailable."]}
            continue
        rows = [dict(row, read=row["key"] in marks) for row in rows]
        unread = sum(not row["read"] for row in rows)
        lanes = [dict(lane, count=lane["count"] + len(rows), unread=lane["unread"] + unread,
                      rows=rows + lane["rows"]) if lane["id"] == lane_id else lane for lane in view["lanes"]]
        view = dict(view, lanes=lanes, badge=view["badge"] + unread, waiting=view["waiting"] + len(rows))
    return view


@router.get("/needs-you")
def get_needs_you(request: Request, response: Response, workspace_id: Optional[str] = None) -> dict:
    """What waits on this person across the connections in view: ``lanes`` — to decide (staged proposals, automation
    approvals, paused deep runs, automations that cannot dispatch, decisions and inquiries due, sends owed), alerts
    (monitor and agent), what the platform's pages hold to look after, the knowledge review by Area — each row with
    ``key`` and ``read``; ``badge``, what this person has not opened that is theirs to act on (the one count); ``waiting``,
    how many wait in all."""
    response.headers["Cache-Control"] = "private, no-store"
    return _personal(request, _scope(request, workspace_id))


@router.get("/needs-you/count")
def get_needs_you_count(request: Request, response: Response, workspace_id: Optional[str] = None) -> dict:
    """The rail's count: what this person has not opened, by lane, and in all."""
    response.headers["Cache-Control"] = "private, no-store"
    got = _personal(request, _scope(request, workspace_id))
    lanes = {lane["id"]: (lane.get("mine_unread", lane["unread"]) if lane["id"] == "review" else lane["unread"])
             for lane in got["lanes"]}
    return {"badge": got["badge"], "waiting": got["waiting"], "lanes": lanes}


class Marks(BaseModel):
    #: the rows' keys, as the view gave them (`row_key`)
    keys: list[str] = Field(default_factory=list, max_length=2000)
    #: False marks them unread again
    read: bool = True


@router.post("/needs-you/read")
def mark_needs_you_read(req: Marks, request: Request, workspace_id: Optional[str] = None) -> dict:
    """Mark rows read (or unread) for the person signed in. Past `TIDY_AT` marks, those whose rows no longer wait are
    let go, read afresh then rather than on every mark."""
    from pramanyx.record.needs_you import TIDY_AT, mark, needs_you
    scope = _scope(request, workspace_id)
    from pramanyx.record.outcome_evidence import inbox_reviews
    from pramanyx.record.retail_case import inbox as retail_reviews

    keys = req.keys
    if any(key.startswith("outcome_review:") for key in keys):
        # A link in an open tab can outlive the underlying permission. Recheck
        # pending reviews before changing a read mark, including bulk requests.
        allowed = {row["key"] for source in (inbox_reviews, retail_reviews)
                   for row in source(request, scope)}
        keys = [key for key in keys if not key.startswith("outcome_review:") or key in allowed]
    marks = mark(scope.person, keys, read=req.read)
    if len(marks) > TIDY_AT:
        from pramanyx.routers.cloud_workers import waiting_checks
        from pramanyx.routers.fabric import waiting_reviews
        from pramanyx.automations.operational import incidents
        live = set(needs_you(scope, with_live=True)["live"])
        live.update(r["key"] for r in inbox_reviews(request, scope))
        live.update(r["key"] for r in retail_reviews(request, scope))
        live.update(r["key"] for r in waiting_reviews(request, scope.workspace_id))
        live.update(r["key"] for r in waiting_checks(request, scope))
        live.update(r["key"] for r in _collab(request, scope))
        live.update(r["key"] for r in incidents(request, scope))
        marks = mark(scope.person, [], live=live)
    return {"marked": len(keys), "read": len(marks)}
