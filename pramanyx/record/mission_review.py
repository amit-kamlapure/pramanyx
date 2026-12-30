"""Participant-only mission channels, conversation references and decision comparisons."""
from __future__ import annotations

import base64
import json
import re
import uuid
from functools import cached_property
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator

from pramanyx.db.metric_snapshot import source_fingerprint
from pramanyx.kernel.ledger import Ledger
from pramanyx.rbac import directory
from pramanyx.record import buzz
from pramanyx.record.investigation import Point, resolve_point
from pramanyx.record import decisions as D
from pramanyx.record import mission as M
from pramanyx.secretvault import decrypt_secret, encrypt_secret, is_encrypted


class ReviewChange(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    audience: str


class ChannelChange(ReviewChange):
    channel: str = Field(default="General", min_length=1, max_length=48, pattern=r"^[\w][\w .-]*$")


# Only permalinks. Never dereference a pasted URL or store arbitrary query strings,
# invitations, webhooks or authentication material as conversation references.
_CONVERSATION = re.compile(
    r"https://(?:"
    r"[a-z0-9][a-z0-9-]*\.slack\.com/archives/[CGD][A-Z0-9]+/p[0-9]{16}"
    r"(?:\?thread_ts=[0-9]+\.[0-9]+&cid=[CGD][A-Z0-9]+)?"
    r"|teams\.microsoft\.com/l/message/19(?:%3A|:)[a-zA-Z0-9_-]+(?:%40|@)thread\.(?:tacv2|v2)/[0-9]+"
    r"|github\.com/[a-zA-Z0-9_-]+/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*/(?:issues|pull)/[0-9]+"
    r"(?:#(?:issuecomment-|discussion_r)[0-9]+)?"
    r")"
)


class SharedFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=160)
    data: str = Field(min_length=4, max_length=2796204, repr=False)

    @model_validator(mode="after")
    def validate_file(self):
        if (not re.fullmatch(r"[\w -][\w .()-]*\.(?:pdf|png|jpg|jpeg|txt|csv|md|json)", self.name, re.I)
                or len(base64.b64decode(self.data, validate=True)) > 2 * 1024 * 1024):
            raise ValueError("Choose a supported file up to 2 MB.")
        return self


class MissionPost(ChannelChange):
    point: Point | None = None
    kind: Literal["message", "channel", "handoff", "reaction", "pin"]
    text: str = Field(default="", max_length=2000)
    reply_to: str = Field(default="", max_length=64)
    conversation: str = Field(default="", max_length=1000)

    active: bool | None = None
    attachment: SharedFile | None = None

    @model_validator(mode="after")
    def check_post(self):
        if self.point and (self.kind != "message" or not self.reply_to or self.attachment):
            raise ValueError("Point notes belong to a discussion thread.")
        if self.attachment and self.kind != "message":
            raise ValueError("Attach a file to a message.")
        if self.kind == "pin":
            if not self.reply_to or self.text or self.conversation or self.active is None:
                raise ValueError("Choose a message to pin.")
            return self
        if self.kind == "reaction":
            if (self.active is None or not self.reply_to or self.conversation
                    or self.text not in ("👍", "❤️", "🎉", "👀", "✅", "🙏", "😂", "🚀")):
                raise ValueError("Choose a reaction and message.")
            return self
        if self.active is not None:
            raise ValueError("Only reactions have an active state.")
        if self.kind == "channel":
            if self.text or self.conversation or self.reply_to or "channel" not in self.model_fields_set:
                raise ValueError("Provide just a channel name.")
        elif not self.text:
            raise ValueError("Write a message or a handoff summary.")
        if self.kind == "handoff":
            if not _CONVERSATION.fullmatch(self.conversation):
                raise ValueError("Use a Slack or Teams message permalink or GitHub issue or pull request link.")
        elif self.conversation:
            raise ValueError("Only a handoff can link a conversation.")
        return self


class MissionStatus(ChannelChange):
    kind: Literal["status"]


class DecisionLimits(ReviewChange):
    kind: Literal["limits"]
    decision: str
    baseline: FiniteFloat
    direction: Literal["up", "down", "hold"]
    cost: FiniteFloat = Field(ge=0)
    seconds: FiniteFloat = Field(ge=0)


class DecisionUsage(ReviewChange):
    kind: Literal["usage"]
    decision: str
    outcome: str
    cost: FiniteFloat = Field(ge=0)
    seconds: FiniteFloat = Field(ge=0)
    evidence: str = Field(min_length=1, max_length=500)


def compare(limits, outcome, usage):
    """Descriptive comparison only. Never infer a result from the decision or its verdict."""
    actual = outcome.actual if outcome else None
    baseline = limits["baseline"] if limits else outcome.baseline if outcome else None
    delta = actual - baseline if actual is not None and baseline is not None else None
    checks = dict(metric="unknown", cost="unknown", service="unknown")
    if limits:
        if delta is not None:
            met = {"up": delta > 0, "down": delta < 0, "hold": delta == 0}[limits["direction"]]
            checks["metric"] = "met" if met else "missed"
        if usage and actual is not None:
            for check, field in (("cost", "cost"), ("service", "seconds")):
                checks[check] = "met" if usage[field] <= limits[field] else "exceeded"
    result = ("unknown" if "unknown" in checks.values() else
              "met" if set(checks.values()) == {"met"} else "missed")
    return dict(result=result, checks=checks, actual=actual, baseline=baseline, delta=delta)


class ChannelLog:
    """An immutable, encrypted discussion scoped by the server, never by the client."""
    lineage = "mission"

    def _prefix(self, kind):
        return f"{kind}:{self.scope}:"

    def _write(self, kind, key, data, ref, *, claim=None):
        # All publishers, including agents, scheduled delivery and Slack handoffs.
        if kind in ("mission_post", "mission_channel"):
            from pramanyx.record.collab_hub import check_post, locked
            name = data.get("channel") or "General"
            if (isinstance(self, TeamChannels) and name != "General") or getattr(self, "group_owner", None):
                with locked(self, "channel:" + self._channel_id(name)) as guard:
                    check_post(self, name)
                    if kind == "mission_channel" and self.ledger.artifact_latest(self._prefix(kind) + key):
                        return
                    return self._store(kind, key, data, ref, claim=claim or guard)
        return self._store(kind, key, data, ref, claim=claim)

    def _store(self, kind, key, data, ref, *, claim):
        payload = dict(data, by=self.who, revision=self.revision, scope=self.scope, ref=ref)
        sealed = encrypt_secret(json.dumps(payload))
        if not is_encrypted(sealed):
            raise HTTPException(503, "Cannot seal the record.")
        return self.ledger.artifact_write(kind, self._prefix(kind) + key, {"sealed": sealed},
                                   conn_id=self.connection, claim=claim,
                                   lineage=[(self.lineage, self.subject, ""), ("source", ref, "")])

    def _read(self, kind, row):
        if not row:
            return None
        sealed = row["payload"].get("sealed")
        if (row["org_id"] != self.org or row["kind"] != kind or not is_encrypted(sealed)
                or not (plain := decrypt_secret(sealed))):
            raise HTTPException(409, "Review evidence unavailable.")
        data = json.loads(plain)
        if data.pop("scope") != self.scope or (self.members and data["by"] not in self.members):
            raise HTTPException(409, "Mission membership changed.")
        return dict(data, id=row["id"], at=row["created_at"])

    def _channel_id(self, name):
        # Stable across mission edits. A link carries neither the name nor any grant.
        return source_fingerprint([self.scope, name])

    def answer_scope(self, key):
        return "collab:" + source_fingerprint([self.org, self.scope, key])

    def _linked_posts(self, target):
        """Resolve the channel.post link only inside this already authorized room."""
        channel, _, post_id = target.partition(".")
        unavailable = HTTPException(404, "Message unavailable.")
        if not channel or not post_id or len(target) > 256 or "." in post_id:
            raise unavailable
        linked = {}

        def load(key):
            if key not in linked:
                row = self.ledger.artifact_by_id(key)
                if (not row or row["org_id"] != self.org or row["kind"] != "mission_post"
                        or row["conn_id"] != self.connection or row["superseded_by"]
                        or not row["natural_key"].startswith(self._prefix("mission_post"))):
                    raise unavailable
                post = self._read("mission_post", row)
                if self._channel_id(post.get("channel") or "General") != channel:
                    raise unavailable
                linked[key] = post
            return linked[key]

        # Never chase an arbitrary chain. Reader projection may need both the
        # original thread root and the question answered by this particular reply.
        post = load(post_id)
        root = post.get("reply_to") or post_id
        if load(root).get("reply_to"):
            raise unavailable
        if question := post.get("answer_to"):
            if (load(question).get("reply_to") or question) != root:
                raise unavailable
        return linked

    def discussion(self, *, target=""):
        cursor = buzz.cursor(self.scope)
        linked = self._linked_posts(target) if target else {}
        rows = self.ledger.artifacts_by_key_prefix(self._prefix("mission_post"), kind="mission_post")
        posts = [self._read("mission_post", r) for r in rows if r["id"] not in linked]
        posts.extend(linked.values())
        return self._discussion(posts, cursor, len(rows) >= 5000, linked=bool(linked))

    def _discussion(self, posts, cursor, posts_limited, *, linked=False):
        """Share the reader projection with bounded search windows."""
        from pramanyx.answer.collab import thread_for_reader
        posts.sort(key=lambda x: (x["at"], x["id"]))
        posts = thread_for_reader(posts)
        created = self.ledger.artifacts_by_key_prefix(self._prefix("mission_channel"), kind="mission_channel")
        # Old posts retain their channels without a migration or a write during a read.
        names = {"General", *(p.get("channel") or "General" for p in posts)}
        owners = {item["channel"]: item["by"] for r in created if (item := self._read("mission_channel", r))}
        names.update(owners)
        channels = [dict(name=name, id=self._channel_id(name))
                    for name in sorted(names, key=lambda n: (n != "General", n.casefold(), n))]
        reactions = self.ledger.artifacts_by_key_prefix(self._prefix("mission_reaction"), kind="mission_reaction")
        pins = self.ledger.artifacts_by_key_prefix(self._prefix("mission_pin"), kind="mission_pin")
        pinned = {entry["ref"] for row in pins if (entry := self._read("mission_pin", row))["active"]}
        totals = {}
        for row in reactions:
            reaction = self._read("mission_reaction", row)
            if reaction["active"]:
                emoji = reaction["emoji"]
                by_post = totals.setdefault(reaction["ref"], {})
                entry = by_post.setdefault(emoji, dict(emoji=emoji, count=0, mine=False))
                entry["count"] += 1
                entry["mine"] |= reaction["by"] == self.who
        answered = {p["answer_to"]: p for p in posts if p.get("answer_to")}
        resolved = {p["clarifies"] for p in posts if p.get("clarifies")}
        by_id = {p["id"]: p for p in posts}
        for post in posts:
            # Only the original sender can resume an interrupted question.
            retry = post.pop("request_id", None)
            if retry and post["id"] not in answered:
                key = source_fingerprint([post["by"], retry])
                active = self.ledger.claim_active(self.answer_scope(key))
                post["analysis_state"] = "checking" if active else "interrupted"
                if not active and post["by"] == self.who:
                    post["retry_id"] = retry
            if post.get("clarification_for"):
                original = by_id.get(post.get("answer_to"))
                if (original and post.get("agent") and post.get("clarifying")
                        and original["by"] == post["clarification_for"] == post["by"]):
                    done = post["id"] in resolved or self.ledger.artifact_latest(
                        self._prefix("mission_post") + "clarified-" + post["id"])
                    post["analysis_state"] = "clarified" if done else "waiting"
                    post["needs_input"] = not done and post["by"] == self.who
            elif post.get("answer_to") and post.get("agent"):
                post["analysis_state"] = ("interrupted" if post.get("failed") else
                                          "review" if post.get("unverified") else "finished")
            if post["id"] in pinned:
                post["pinned"] = True
            if items := totals.get(post["id"]):
                post["reactions"] = list(items.values())
        from pramanyx.record.collab_hub import decorate
        limited = decorate(self, posts, channels, owners)
        if linked and limited:
            raise HTTPException(409, "Message or reader history incomplete. Refresh this conversation.")
        return dict(cursor=cursor, by=self.who, members=self.members, audience=self.audience, mission=self.subject,
                    reader=self.reader, channels=channels, posts=posts,
                    limited=posts_limited or limited or max(len(created), len(reactions), len(pins)) >= 5000)

    def attachment(self, post_id):
        row = self.ledger.artifact_by_id(post_id)
        if (not row or row["org_id"] != self.org or row["kind"] != "mission_post"
                or not row["natural_key"].startswith(self._prefix("mission_post")) or row["superseded_by"]):
            raise HTTPException(404, "Attachment unavailable.")
        post = self._read("mission_post", row)
        if not post.get("attachment"):
            raise HTTPException(404, "Attachment unavailable.")
        key = row["natural_key"].removeprefix(self._prefix("mission_post"))
        file = self._read("mission_file", self.ledger.artifact_latest(self._prefix("mission_file") + key))
        if not file or file["ref"] != key or file["by"] != post["by"]:
            raise HTTPException(404, "Attachment unavailable.")
        return {"name": post["attachment"]["name"], "data": file["data"]}

    def _reply_root(self, change):
        # artifact_by_id is global. Check tenant, exact audience prefix and kind
        # before opening anything, and never reveal why a foreign id failed.
        row = self.ledger.artifact_by_id(change.reply_to)
        if (row and row["org_id"] == self.org and row["kind"] == "mission_post"
                and row["natural_key"].startswith(self._prefix("mission_post")) and not row["superseded_by"]):
            root = self._read("mission_post", row)
            if (root.get("channel") or "General") == change.channel and (change.kind in ("reaction", "pin") or not root.get("reply_to")):
                return root["id"]
        raise HTTPException(409, "Thread unavailable in this channel.")

    def _post(self, change):
        if isinstance(change, MissionPost) and change.reply_to:
            target = self._reply_root(change)
            if change.kind == "pin":
                self._write("mission_pin", target, dict(active=change.active), target)
                buzz.changed(self.scope)
                return
            if change.kind == "reaction":
                key = source_fingerprint([target, self.who, change.text])
                self._write("mission_reaction", key, dict(emoji=change.text, active=change.active), target)
                buzz.changed(self.scope)
                return
        # Preserve create-on-first-post for existing clients, even when a later
        # scan of the post ledger no longer includes that first message.
        key = self._channel_id(change.channel)
        if change.channel != "General" and not self.ledger.artifact_latest(self._prefix("mission_channel") + key):
            self._write("mission_channel", key, dict(channel=change.channel), self.subject)
        if change.kind == "channel":
            buzz.changed(self.scope)
            return
        if isinstance(change, MissionStatus):
            missing = sum(not d.outcome for d in self.decisions)
            post = dict(sender="agent:mission-status",
                        text=f"{self.m.state} · {len(self.decisions)} visible decisions · {missing} awaiting outcomes")
        else:
            post = dict(text=change.text, sender=self.who)
            if change.point:
                posts = [p for p in self.discussion()["posts"] if p.get("channel") == change.channel]
                post["evidence"] = resolve_point(posts, change.reply_to, change.point, self.connection)
                post["point"] = change.point.model_dump()
            if change.reply_to:
                post["reply_to"] = change.reply_to
            if change.kind == "handoff":
                post["conversation"] = change.conversation
        post["channel"] = change.channel
        token = uuid.uuid4().hex
        if isinstance(change, MissionPost) and change.attachment:
            file = change.attachment
            self._write("mission_file", token, dict(data=file.data), token)
            post["attachment"] = dict(name=file.name, size=len(base64.b64decode(file.data, validate=True)))
        self._write("mission_post", token, post, self.subject)
        buzz.changed(self.scope)
        return


class TeamChannels(ChannelLog):
    """Open to readers of one connection in this workspace and policy partition."""
    lineage = "connection"

    def __init__(self, connection, scope, visible):
        from pramanyx.org.context import current_org_id
        from pramanyx.record.collab_team_scope import shared_scope

        org, workspace, owner, policy = scope
        if (not workspace or not owner or not connection or org != current_org_id()
                or not visible(connection) or policy.startswith("rp-blocked:")):
            raise HTTPException(404, "Connection unavailable.")
        self.org = org
        self.connection = connection
        self.subject = connection
        self.revision = 0
        self.members = []
        self.who = "user:" + owner.removeprefix("local:") if owner.startswith("local:") else owner
        individual = source_fingerprint(["team", org, workspace, policy, connection, owner.startswith("local:")])
        self.ledger = Ledger.default()
        self.scope = shared_scope(connection, scope, self.ledger, individual)
        self.shared_policy = self.scope != individual
        # AgentChat derives its private history key from this personal reader.
        self.reader = source_fingerprint([individual, self.who])
        self.audience = source_fingerprint([self.scope, self.subject, self.who])

    def save(self, change: MissionPost):
        if not isinstance(change, MissionPost) or change.audience != self.audience:
            raise HTTPException(409, "Channel access changed. Reopen Channels before posting.")
        self._post(change)


class Review(ChannelLog):
    def __init__(self, m, scope, visible):
        org, workspace, owner, policy = scope
        self.org, self.m = org, m
        self.subject, self.revision = m.id, m.version
        self.connection = next(iter(m.scope.connections), None)
        local = owner.startswith("local:")
        self.who = "user:" + owner.removeprefix("local:") if local else owner
        self.members = []
        for member in sorted({m.written_by, m.owner}):
            if not member.startswith("user:"):
                continue
            if local:
                if member == self.who:
                    self.members.append(member)
            else:
                person = directory.person(org, member)
                # A typed owner alone is no credential. Require directory membership
                # for a second recipient who has never authored the mission.
                if (person and person.active) or (not person and member == m.written_by):
                    self.members.append(member)
        if self.who not in self.members:
            raise HTTPException(403, "Only current mission participants can open this discussion.")
        self.scope = source_fingerprint([org, workspace, policy, m.key, sorted(m.scope.connections), self.members])
        self.audience = source_fingerprint([self.scope, m.id, self.who])
        self.ledger = Ledger.default()
        self.visible = visible
        # Browser read positions survive edits, but never follow another reader or audience.
        self.reader = source_fingerprint([self.scope, self.who])

    @cached_property
    def decisions(self):
        # Listing channels must not scan all inquiries and decisions for every mission.
        return M.linked_work(self.m, M.mission_versions(self.m, self.visible), self.visible)[1]

    def _entry(self, kind, ref):
        row = self.ledger.artifact_latest(self._prefix(kind) + ref)
        data = self._read(kind, row)
        if data and data["ref"] != ref:
            raise HTTPException(409, "Review reference changed.")
        return data

    def _evaluation(self, d):
        source = d.id
        outcome = None
        usage = None
        if d.outcome:
            art = self.ledger.artifact_by_id(d.outcome)
            if (art and art["org_id"] == self.org and art["kind"] == D.OUTCOME_KIND
                    and (art["conn_id"] or "") == d.connection_id and not art["superseded_by"]):
                candidate = D.outcome_by_id(d.outcome)
                prior = self.ledger.artifact_by_id(candidate.of)
                if (prior and prior["org_id"] == self.org and prior["natural_key"] == d.key
                        and (prior["conn_id"] or "") == d.connection_id):
                    outcome, source = candidate, candidate.of
                    usage = self._entry("decision_usage", d.outcome)
        limits = self._entry("decision_limits", source)
        return dict(decision=d.id, question=d.question, source=source, limits=limits, usage=usage,
                    outcome=outcome.id if outcome else "", measured=outcome.measured_on if outcome else "",
                    booked_baseline=outcome.baseline if outcome else None,
                    withheld=bool(d.outcome and not outcome), **compare(limits, outcome, usage))

    def view(self, *, target=""):
        data = self.discussion(target=target)
        data["limited"] |= len(self.decisions) >= 2000
        data["comparisons"] = [self._evaluation(d) for d in self.decisions]
        return data

    def save(self, change):
        current = M.latest(self.m.key)
        if change.audience != self.audience or not current or current.id != self.m.id:
            raise HTTPException(409, "Mission or audience changed. Refresh before sending.")
        if isinstance(change, (MissionPost, MissionStatus)):
            return self._post(change)
        d = next((d for d in self.decisions if d.id == change.decision), None)
        if not d:
            raise HTTPException(409, "Decision changed or unavailable. Refresh the mission.")
        row = self._evaluation(d)
        data = change.model_dump(exclude={"kind", "audience"})
        if isinstance(change, DecisionLimits):
            if d.outcome or row["limits"]:
                raise HTTPException(409, "Set limits once, before booking the outcome.")
            self._write("decision_limits", d.id, data, d.id)
        else:
            if not row["limits"] or not row["outcome"] or change.outcome != row["outcome"] or row["actual"] is None:
                raise HTTPException(409, "Refresh the recorded limits and measured outcome.")
            self._write("decision_usage", d.outcome, data, d.outcome)


def activity(posts, who):
    """Compact summaries of accessible threads, mentions and sent messages."""
    threads = {}
    result = []
    mention = re.compile(r"(?<![\w.+@%-])@(?:user:)?" + re.escape(who.removeprefix("user:")) + r"(?![\w+@%-]|\.\w)", re.I)
    for post in posts:
        if root := post.get("reply_to"):
            threads.setdefault(root, []).append(post)
    for post in posts:
        replies = threads.get(post["id"], [])
        flags = []
        if replies:
            flags.append("Threads")
        if post["sender"] == who:
            flags.append("Sent")
        if mention.search(re.sub(r"```[\s\S]*?```|`[^`]*`|https?://\S+", "", post["text"])):
            flags.append("Mentions")
        if post.get("needs_input"):
            flags.append("Needs input")
        if flags:
            last = replies[-1] if replies else post
            result.append(dict(id=post["id"], flags=flags, at=last["at"], sender=post["sender"],
                               text=post["text"][:220], replies=len(replies),
                               last=last["text"][:180] if replies else "", author=last["sender"]))
    return sorted(result, key=lambda item: item["at"], reverse=True)[:50]


def channel_index(connection_id, scope, visible, *, team=None, with_activity=False, collect=None):
    """Current participant channels only. Do not send other missions or full transcripts."""
    from pramanyx.org.context import current_org_id

    if not connection_id or not visible(connection_id) or scope[0] != current_org_id():
        raise HTTPException(404, "Connection unavailable.")
    missions = M.list_missions(conn_id=connection_id, limit=500)
    limited = len(missions) >= 500
    channels = []

    def append(review, title, connections, shared=False):
        nonlocal limited
        try:
            if collect:
                collect(review, title)
                return
            data = review.discussion()
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
            limited = True
            return
        limited |= data["limited"]
        latest, incoming, groups = {}, {}, {}
        for post in data["posts"]:
            name = post.get("channel") or "General"
            latest[name] = post
            groups.setdefault(name, []).append(post)
            if post["sender"] != review.who:
                incoming[name] = post["at"] + "/" + post["id"]
        for channel in data["channels"]:
            name = channel["name"]
            last = latest.get(name, {})
            channels.append(dict(**channel, **({"activity": activity(groups.get(name, []), review.who)} if with_activity else {}),
                                 mission=review.subject, title=title, team=shared, members=review.members,
                                 connections=connections,
                                 reader=review.reader, incoming=incoming.get(name, ""),
                                 at=last.get("at", ""), sender=last.get("sender", ""),
                                 preview=last.get("text", "")[:160]))

    if team:
        append(team, "Team", [connection_id], shared=True)
    for m in missions:
        if not all(visible(c) for c in m.scope.connections):
            continue
        try:
            review = Review(m, scope, visible)
        except HTTPException as exc:
            if exc.status_code != 403:
                raise
            continue
        append(review, m.name, m.scope.connections)
    channels.sort(key=lambda row: row["at"], reverse=True)
    return dict(channels=channels, limited=limited)
