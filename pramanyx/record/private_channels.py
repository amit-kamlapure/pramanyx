"""Private Coworker conversations. Include router on the Record router for its ownership guard."""
from __future__ import annotations

import os
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from pramanyx.db.metric_snapshot import source_fingerprint
from pramanyx.rbac import Permission, directory, groups, store
from pramanyx.rbac.deps import gate_permission
from pramanyx.rbac.row_policy import resolve_row_filters
from pramanyx.record import buzz
from pramanyx.record.mission_review import ChannelLog, MissionPost, activity
from pramanyx.security.authz import Principal

router = APIRouter(prefix="/record/private-channels/{connection_id}",
                   dependencies=[gate_permission(Permission.RESOURCE_READ)])
_WRITE = [gate_permission(Permission.RESOURCE_WRITE)]
_KIND = "private_channel"


class StartConversation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    members: list[str] = Field(min_length=1, max_length=50)
    title: str = Field(default="", max_length=120, pattern=r"^[^\x00-\x1f]*$")


def channel_access_partition(org, user):
    # No fallback role. Identical role names alone do not imply identical row or object access.
    roles = store.roles_for_user(org, user)
    if not roles:
        return None
    return roles, resolve_row_filters(roles, org, user), sorted(groups.groups_of(org, "user:" + user))


def _membership(org, who, person):
    """A directory import cannot revive a suspended or replaced managed identity."""
    from pramanyx.identity import provisioning

    if not person or not person.active or ":" in person.email or who != "user:" + person.email:
        return None
    if provisioning.managed() or "PRAMANYX_DEPLOYMENT_ORG" in os.environ:
        try:
            return provisioning.job_membership(org, person.email)
        except PermissionError:
            return None
    return ""


class PrivateChannel(ChannelLog):
    lineage = "private_channel"

    def __init__(self, inbox, members, nonce, title):
        self.org, self.connection, self.ledger = inbox.org, inbox.connection, inbox.ledger
        self.who, self.members, self.revision = inbox.who, members, 0
        # Bind the whole roster, including each reader's live policy. The object-policy
        # cache token can include the individual login even for equivalent grants.
        self.scope = source_fingerprint([inbox.scope, nonce, [(m, inbox.keys[m]) for m in members]])
        self.subject = self._channel_id("General")
        self.reader = source_fingerprint([self.scope, self.who])
        self.audience = source_fingerprint([self.scope, self.subject, self.who])
        self.title = title or ", ".join(inbox.names[m] for m in members if m != self.who)

    def _read(self, kind, row):
        if row and row["conn_id"] != self.connection:
            raise HTTPException(409, "Conversation unavailable.")
        return super()._read(kind, row)

    def save(self, change: MissionPost):
        if change.audience != self.audience:
            raise HTTPException(409, "Channel access changed. Reopen Channels before posting.")
        if change.channel != "General" or change.kind == "channel":
            raise HTTPException(422, "Post in this conversation.")
        self._post(change)

    def summary(self, with_activity=False):
        discussion = self.discussion()
        posts = discussion["posts"]
        state = discussion["channels"][0]
        last = posts[-1] if posts else {}
        incoming = next((p["at"] + "/" + p["id"] for p in reversed(posts) if p["sender"] != self.who), "")
        return dict(**({"activity": activity(posts, self.who)} if with_activity else {}),
                    private=True, id=self.subject, mission=self.subject, name="General", title=self.title,
                    read_through=state["read_through"], muted=state["muted"],
                    connections=[self.connection], members=self.members, reader=self.reader, incoming=incoming,
                    at=last.get("at", ""), sender=last.get("sender", ""), preview=last.get("text", "")[:160])


class _Inbox(ChannelLog):
    """One request. Look up only this reader's sealed invitations, never scan other people's threads."""
    lineage = "connection"

    def __init__(self, scope, team):
        from pramanyx.ontology.security import reader

        self.org, self.workspace, self.who, policy = scope
        self.connection = self.subject = team.connection
        self.ledger, self.revision, self.members = team.ledger, 0, []
        membership = _membership(self.org, self.who, directory.person(self.org, self.who))
        self.partition = channel_access_partition(self.org, self.who.removeprefix("user:"))
        if (membership is None or not self.partition or reader().principals != [self.who]
                or not policy.startswith("rp:")):
            raise HTTPException(403, "Sign in as an active coworker to use private conversations.")
        self.scope = source_fingerprint(["private", self.org, self.workspace, self.connection, self.partition])
        self.keys = {self.who: source_fingerprint([self.scope, self.who, policy, membership])}
        self.names = {}

    def eligible(self, who, person=None):
        from pramanyx.db.connection import result_cache_tenancy
        from pramanyx.evals.schedule_access import acting
        from pramanyx.routers.profiles import allowed_tools

        if who in self.keys:
            return True
        if not who.startswith("user:"):
            return False
        person = person or directory.person(self.org, who)
        membership = _membership(self.org, who, person)
        if membership is None:
            return False
        user = person.email
        if channel_access_partition(self.org, user) != self.partition:
            return False
        # Evaluate the same workspace profile without borrowing the sender's headers or
        # profile groups. Only the server's directory and existing assignments are inputs.
        probe = Request({"type": "http", "headers": []})
        probe.state.principal = Principal(user_id=user, org_id=self.org)
        with acting((self.org, self.workspace, who, "")):
            if not {"record", "conversations"} <= allowed_tools(probe, self.workspace):
                return False
            policy = result_cache_tenancy()
        if not policy or not policy.startswith("rp:"):
            return False
        self.keys[who] = source_fingerprint([self.scope, who, policy, membership])
        self.names[who] = person.name or user
        return True

    def _key(self, who, private_id=""):
        return self._prefix(_KIND) + self.keys[who] + ":" + private_id

    def open(self, row):
        if not row or row["conn_id"] != self.connection or row["superseded_by"]:
            return None
        entry = self._read(_KIND, row)
        members = entry["members"]
        # Never shrink or expand a group in response to access changes.
        if (len(members) < 2 or self.who not in members or entry["by"] not in members
                or members != sorted(set(members))
                or not all(self.eligible(m) for m in members)):
            return None
        log = PrivateChannel(self, members, entry["nonce"], entry["title"])
        if entry["ref"] != log.subject or row["natural_key"] != self._key(self.who, log.subject):
            return None
        # The first member's copy is written last. An interrupted fan-out cannot
        # make a partly delivered conversation available.
        if self.who != members[0] and not self.ledger.artifact_latest(self._key(members[0], log.subject)):
            return None
        if len(members) > 2:
            log.group_owner = entry["by"]
        return log

    def start(self, body):
        members = sorted({self.who, *body.members})
        if len(members) < 2 or not all(self.eligible(m) for m in members):
            raise HTTPException(422, "Choose active coworkers with access to this channel.")
        direct = len(members) == 2
        nonce, title = ("", "") if direct else (uuid4().hex, body.title)
        log = PrivateChannel(self, members, nonce, title)
        if direct and self.ledger.artifact_latest(self._key(members[0], log.subject)):
            return log.subject
        for member in reversed(members):
            self._write(_KIND, self.keys[member] + ":" + log.subject,
                        dict(members=members, nonce=nonce, title=title), log.subject)
        return log.subject

    def index(self, with_activity=False):
        for person in directory.people(self.org):
            self.eligible("user:" + person.email, person)
        people = [dict(id=k, name=v) for k, v in sorted(self.names.items(), key=lambda item: item[1].casefold())]
        rows = self.ledger.artifacts_by_key_prefix(self._key(self.who), kind=_KIND)
        channels = [log.summary(with_activity) for row in rows if (log := self.open(row))]
        channels.sort(key=lambda c: c["at"], reverse=True)
        return dict(people=people, channels=channels)


def _inbox(connection_id, request, response, *, listing=False):
    from pramanyx.routers.record import channel_session

    scope, _, team = channel_session(connection_id, request, response)
    if scope[2].startswith("local:"):
        if listing:
            return None
        raise HTTPException(403, "Sign in as an active coworker to use private conversations.")
    return _Inbox(scope, team)


def private_session(connection_id: str, private_id: str, request: Request, response: Response) -> PrivateChannel:
    if private_id.startswith("agent-"):
        from pramanyx.record.collab_agents import AgentChat, directory
        from pramanyx.routers.record import channel_session

        team = channel_session(connection_id, request, response)[2]
        for agent in directory(connection_id):
            chat = AgentChat(team, agent)
            if chat.subject == private_id:
                return chat
        raise HTTPException(404, "Conversation unavailable.")
    inbox = _inbox(connection_id, request, response)
    log = inbox.open(inbox.ledger.artifact_latest(inbox._key(inbox.who, private_id)))
    if not log:
        raise HTTPException(404, "Private conversation unavailable.")
    return log


@router.get("")
def private_channels(connection_id: str, request: Request, response: Response, with_activity: bool = False, agents: bool = False):
    inbox = _inbox(connection_id, request, response, listing=True)
    result = inbox.index(with_activity) if inbox else {"people": [], "channels": []}
    if agents:
        from pramanyx.record.collab_agents import AgentChat, directory
        from pramanyx.routers.record import channel_session

        team = channel_session(connection_id, request, response)[2]
        result["channels"].extend(AgentChat(team, a).summary(with_activity) for a in directory(connection_id))
    return result


@router.post("", dependencies=_WRITE)
def start_private_channel(connection_id: str, request: Request, response: Response, body: StartConversation):
    return {"id": _inbox(connection_id, request, response).start(body)}


@router.get("/{private_id}")
def private_discussion(log=Depends(private_session), target: str = ""):
    return log.discussion(target=target)


@router.post("/{private_id}", dependencies=_WRITE)
def post_private_channel(body: MissionPost, log=Depends(private_session)):
    log.save(body)
    return {"saved": True}


@router.get("/{private_id}/changes")
async def private_updates(cursor: str, log=Depends(private_session)):
    return await buzz.watch(log.scope, cursor)
