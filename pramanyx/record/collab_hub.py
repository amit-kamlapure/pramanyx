"""Collab reader state, corrections and search over the caller's existing room views."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date
from time import sleep
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from pramanyx.record import buzz
from pramanyx.record import mission_review as mr

PREFS = "collab_reader"
EDIT = "collab_correction"
RULE = "collab_posting"


def position(post):
    return post["at"] + "/" + post["id"]


def latest(room, kind, key):
    return room._read(kind, room.ledger.artifact_latest(room._prefix(kind) + key)) or {}


@contextmanager
def locked(room, key):
    claim = room.answer_scope(key), uuid4().hex
    for attempt in range(12):
        if room.ledger.try_claim(*claim, lease_s=30):
            break
        sleep(0.01 * (attempt + 1))
    else:
        raise HTTPException(409, "Another change is saving. Refresh and try again.")
    try:
        yield claim
    finally:
        room.ledger.release_claim(*claim)


def policy(room, name, owners=None, rules=None):
    key = room._channel_id(name)
    owner = getattr(room, "group_owner", None)
    if not owner:
        if not isinstance(room, mr.TeamChannels) or name == "General":
            return {}
        owner = owners.get(name) if owners is not None else latest(room, "mission_channel", key).get("by")
    rule = rules.get(key, {}) if rules is not None else latest(room, RULE, key)
    if rule and rule["by"] != owner:
        raise HTTPException(409, "Channel owner changed.")
    mode = rule.get("mode", "open")
    return dict(owner=owner, mode=mode, policy_id=rule.get("id", ""),
                writable=mode == "open" or (mode == "announcements" and owner == room.who))


def check_post(room, name):
    if policy(room, name).get("writable") is False:
        raise HTTPException(403, "This channel is read-only.")


def editable(post):
    # Restrict to plain human conversation. Preserve original prompts, answers and evidence.
    return post["by"] == post["sender"] and not post["sender"].startswith("agent:") and not (
        set(post) - {"by", "sender", "id", "text", "at", "channel", "reply_to", "ref",
                     "revision", "pinned", "reactions"}
    )


def decorate(room, posts, channels, owners):
    # Fetch each kind once per room collection. Never fetch other readers' state.
    personal = room.ledger.artifacts_by_key_prefix(room._prefix(PREFS) + room.reader + ":", kind=PREFS)
    states = {item["ref"]: item for row in personal if (item := room._read(PREFS, row))}
    rules = {}
    if owners or getattr(room, "group_owner", None):
        rows = room.ledger.artifacts_by_key_prefix(room._prefix(RULE), kind=RULE)
        if len(rows) >= 5000:
            raise HTTPException(409, "Channel policy scan limit reached.")
        rules = {item["ref"]: item for row in rows if (item := room._read(RULE, row))}
    edits = room.ledger.artifacts_by_key_prefix(room._prefix(EDIT), kind=EDIT)
    changes = {e["ref"]: e for row in edits if (e := room._read(EDIT, row))}
    for post in posts:
        if editable(post):
            post["editable"] = post["by"] == room.who
            if (edit := changes.get(post["id"])) and edit["by"] == post["by"]:
                post.update(text=edit["text"], history=edit["history"], edit_id=edit["id"])
    for channel in channels:
        state = states.get(channel["id"], {})
        if state and state["by"] != room.who:
            raise HTTPException(409, "Reader changed.")
        channel.update(**policy(room, channel["name"], owners, rules), read_through=state.get("read_through", ""),
                       muted=state.get("muted", False), saved=state.get("saved", []),
                       following=state.get("following", []))
    return max(len(edits), len(personal)) >= 5000


class Change(mr.ChannelChange):
    destination: Literal["team", "private", "mission"]
    subject: str = Field(min_length=1, max_length=256)
    action: Literal["read", "save", "follow", "mute", "edit", "policy", "clarify"]
    post: str = Field(default="", max_length=100)
    active: bool | None = None
    version: str = Field(default="", max_length=100)
    text: str = Field(default="", max_length=2000)
    mode: Literal["open", "announcements", "archived"] | None = None


def manage(connection_id: str, body: Change, request: Request, response: Response):
    from pramanyx.routers import record

    _, _, room = record.channel_session(connection_id, request, response)
    if body.destination == "private":
        room = record.PC.private_session(connection_id, body.subject, request, response)
    elif body.destination == "mission":
        mission = record._history_mission(body.subject, request, response)
        if connection_id not in mission.scope.connections:
            raise HTTPException(409, "Connection outside this mission.")
        room = record._mission_discussion(request, mission)
    if (room.subject, room.audience) != (body.subject, body.audience):
        raise HTTPException(409, "Refresh this conversation.")
    key = room._channel_id(body.channel)
    personal = body.action not in ("policy", "edit", "clarify")
    target = room.reader + ":" + key if personal else key
    with locked(room, "channel:" + target) as claim:
        if body.action in ("read", "save", "follow", "clarify"):
            data = room.discussion(target=key + "." + body.post)
        else:
            data = room.discussion()
        channel = next((c for c in data["channels"] if c["id"] == key), None)
        if not channel:
            raise HTTPException(404, "Channel unavailable.")
        post = next((p for p in data["posts"] if p["id"] == body.post and
                     (p.get("channel") or "General") == body.channel), None)
        if body.action not in ("policy", "mute") and not post:
            raise HTTPException(404, "Message unavailable.")
        if body.action == "policy":
            if channel.get("owner") != room.who or not body.mode:
                raise HTTPException(403, "Only the channel owner can change posting.")
            if channel["policy_id"] != body.version:
                raise HTTPException(409, "Posting rules changed. Refresh first.")
            room._write(RULE, key, dict(mode=body.mode), key, claim=claim)
        elif body.action == "clarify":
            from pramanyx.rbac import Permission
            from pramanyx.rbac.deps import require_permission
            require_permission(Permission.RESOURCE_WRITE)(request)
            check_post(room, body.channel)
            if not post.get("needs_input") or post.get("clarification_for") != room.who:
                raise HTTPException(409, "Only the requester can answer an open clarification.")
            if not body.text:
                raise HTTPException(422, "Write a clarification.")
            # The channel lock above covers both the current request and the
            # single sealed response. Never interpret a reply as an approval.
            room._store("mission_post", "clarified-" + post["id"],
                        dict(sender=room.who, text=body.text, channel=body.channel,
                             reply_to=post["reply_to"], clarifies=post["id"]), room.subject, claim=claim)
        elif body.action == "edit":
            check_post(room, body.channel)
            if not post.get("editable") or not body.text:
                raise HTTPException(403, "Only your own plain messages can be edited.")
            if post.get("edit_id", "") != body.version:
                raise HTTPException(409, "This message changed. Refresh before editing.")
            if post["text"] == body.text:
                return {"changed": False}
            history = [*post.get("history", []), post["text"]]
            room._write(EDIT, post["id"], dict(text=body.text, history=history), post["id"], claim=claim)
        else:
            state = {k: channel[k] for k in ("saved", "following", "muted", "read_through")}
            if body.action == "read":
                if post["sender"] == room.who or state["read_through"] >= position(post):
                    return {"changed": False}
                state["read_through"] = position(post)
            elif body.active is None:
                raise HTTPException(422, "Choose on or off.")
            elif body.action == "mute":
                state["muted"] = body.active
            else:
                field = "saved" if body.action == "save" else "following"
                value = post["id"] if field == "saved" else post.get("reply_to") or post["id"]
                items = set(state[field])
                (items.add if body.active else items.discard)(value)
                state[field] = sorted(items)
            room._write(PREFS, target, state, key, claim=claim)
    if not personal:
        buzz.changed(room.scope)
    return {"changed": True}


class Search(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    query: str = Field(default="", max_length=256)
    sender: str = Field(default="", max_length=200)
    room: str = Field(default="", max_length=128)
    since: date | None = None
    until: date | None = None
    before: str = Field(default="", max_length=200)
    show: Literal["All", "Unread", "Following", "Saved", "Files", "Evidence"] = "All"


# Per request, across all authorized rooms. A result page needs only 41 matches.
_HEADER_LIMIT = 20_000
_POST_LIMIT = 10_000
_BATCH = 256


def _positions(room, limit):
    """Bound the indexed prefix probe before sorting. Natural keys are not time keys."""
    from pramanyx.org.context import current_org_id

    prefix = room._prefix("mission_post")
    ledger = room.ledger
    # Same tenant, current-version range and exact prefix check as artifacts_by_key_prefix.
    # Fetch only positions here, never thousands of sealed payloads for a dense query.
    with ledger._lock:
        rows = ledger._conn.execute(
            "SELECT created_at, id, natural_key FROM artifacts "
            "WHERE org_id=? AND natural_key>=? AND natural_key<? AND kind=? AND superseded_by IS NULL "
            "ORDER BY natural_key LIMIT ?",
            (current_org_id(), prefix, prefix + "\uffff", "mission_post", limit + 1),
        ).fetchall()
    positions = sorted((at + "/" + key for at, key, name in rows[:limit] if name.startswith(prefix)), reverse=True)
    return positions, len(rows) > limit


def _posts(room, positions):
    """Recheck the exact room on materialization. Decrypt outside the ledger lock."""
    from pramanyx.org.context import current_org_id

    ledger = room.ledger
    prefix = room._prefix("mission_post")
    for start in range(0, len(positions), _BATCH):
        ids = [pos.rsplit("/", 1)[1] for pos in positions[start:start + _BATCH]]
        marks = ",".join("?" for _ in ids)
        with ledger._lock:
            cur = ledger._conn.execute(
                f"SELECT * FROM artifacts WHERE org_id=? AND kind=? AND id IN ({marks}) AND superseded_by IS NULL",
                (current_org_id(), "mission_post", *ids),
            )
            rows = [ledger._artifact_row(cur, row) for row in cur.fetchall()]
        if len(rows) != len(ids) or any(not row["natural_key"].startswith(prefix) for row in rows):
            raise HTTPException(409, "Conversation changed. Refresh search.")
        for row in rows:
            yield room._read("mission_post", row)


def find(connection_id: str, body: Search, request: Request, response: Response):
    from pramanyx.record import collab_agents as agents
    from pramanyx.routers import record

    scope, visible, team = record.channel_session(connection_id, request, response)
    hits = []
    if body.since and body.until and body.since > body.until:
        raise HTTPException(422, "Choose an end date on or after the start date.")
    limited = False

    headers_left, posts_left = _HEADER_LIMIT, _POST_LIMIT
    room_term = body.room.casefold()

    def matches(data, title, team_room):
        channels = {c["name"]: c for c in data["channels"]}
        for p in reversed(data["posts"]):
            c = channels[p.get("channel") or "General"]
            label = title if c["name"] == "General" else title + " · " + c["name"]
            pos = position(p)
            if ((body.before and pos >= body.before) or (body.since and p["at"][:10] < str(body.since))
                    or (body.until and p["at"][:10] > str(body.until))
                    or body.sender.casefold() not in p["sender"].casefold()
                    or (room_term not in label.casefold() and not (
                        team_room and c["name"] == "General" and room_term == "general"))):
                continue
            unread = p["sender"] != data["by"] and pos > c["read_through"]
            followed = (p.get("reply_to") or p["id"]) in c["following"]
            if ((body.show == "Unread" and (not unread or (c["muted"] and not followed)))
                    or (body.show == "Following" and not followed)
                    or (body.show == "Saved" and p["id"] not in c["saved"])
                    or (body.show == "Files" and not p.get("attachment"))
                    or (body.show == "Evidence" and not any(p.get(k) for k in
                                                          ("evidence", "grid", "origin", "shared", "receipt")))):
                continue
            text = p["text"]
            if p.get("attachment"):
                text += " · " + p["attachment"]["name"]
            at = text.casefold().find(body.query.casefold())
            if at < 0:
                continue
            start = max(0, at - 68)
            yield dict(id=p["id"], channel=c["id"], title=label, sender=p["sender"], at=p["at"],
                       text=("…" if start else "") + text[start:start+340], unread=unread,
                       followed=followed, pos=pos)

    def collect(room, title):
        nonlocal limited, headers_left, posts_left
        if not headers_left or not posts_left:
            limited = True
            return
        positions, truncated = _positions(room, headers_left)
        headers_left -= len(positions)
        limited |= truncated
        # Only skip newer rows. Earlier questions can still affect how an answer is withheld.
        positions = [pos for pos in positions if (not body.before or pos < body.before)
                     and (not body.until or pos[:10] <= str(body.until))]
        local = []
        for start in range(0, len(positions), _BATCH):
            if body.since and positions[start][:10] < str(body.since):
                break
            if not posts_left:
                limited = True
                break
            batch = positions[start:start + min(_BATCH, posts_left)]
            posts_left -= len(batch)
            posts = list(_posts(room, batch))
            # Agent projections depend on earlier questions and routing history.
            # Never project an isolated answer without its preceding context.
            contextual = any(p.get("agent") for p in posts)
            if contextual:
                older = positions[start + len(batch):]
                if truncated or len(older) > posts_left:
                    limited = True
                    break
                posts_left -= len(older)
                posts.extend(_posts(room, older))
            data = room._discussion(posts, None, False)
            limited |= data["limited"]
            for hit in matches(data, title, room is team):
                local.append(hit)
                if len(local) == 41:
                    break
            if len(local) == 41 or contextual:
                break
            if len(batch) < _BATCH and start + len(batch) < len(positions):
                limited = True
                break
        # Commit only after the whole room passed its reader checks.
        hits.extend(local)
        hits.sort(key=lambda h: h["pos"], reverse=True)
        del hits[41:]

    index = mr.channel_index(connection_id, scope, visible, team=team, collect=collect)
    limited |= index["limited"]
    inbox = record.PC._inbox(connection_id, request, response, listing=True)
    if inbox:
        rows = inbox.ledger.artifacts_by_key_prefix(inbox._key(inbox.who), kind=record.PC._KIND)
        limited |= len(rows) >= 5000
        for row in rows:
            if room := inbox.open(row):
                collect(room, room.title)
    for agent in agents.directory(connection_id):
        chat = agents.AgentChat(team, agent)
        if chat.ledger.artifact_latest(chat._prefix("collab_started") + "dm"):
            collect(chat, chat.title)
    hits.sort(key=lambda h: h["pos"], reverse=True)
    return dict(items=hits[:40], more=len(hits) > 40, limited=limited)
