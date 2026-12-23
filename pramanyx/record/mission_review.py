"""The Record's in-app mission thread and decision comparisons. No relay or approval path."""
from __future__ import annotations

import json
import uuid
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat

from pramanyx.db.metric_snapshot import source_fingerprint
from pramanyx.kernel.ledger import Ledger
from pramanyx.rbac import directory
from pramanyx.record import decisions as D
from pramanyx.record import mission as M
from pramanyx.secretvault import decrypt_secret, encrypt_secret, is_encrypted


class ReviewChange(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    audience: str


class ChannelChange(ReviewChange):
    channel: str = Field(default="General", min_length=1, max_length=48, pattern=r"^[\w][\w .-]*$")


class MissionPost(ChannelChange):
    kind: Literal["message"]
    text: str = Field(min_length=1, max_length=2000)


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


class Review:
    def __init__(self, m, scope, visible):
        org, workspace, owner, policy = scope
        self.org, self.m = org, m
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
        _, self.decisions = M.linked_work(m, M.mission_versions(m, visible), visible)

    def _prefix(self, kind):
        return f"{kind}:{self.scope}:"

    def _write(self, kind, key, data, ref):
        payload = dict(data, by=self.who, revision=self.m.version, scope=self.scope, ref=ref)
        sealed = encrypt_secret(json.dumps(payload))
        if not is_encrypted(sealed):
            raise HTTPException(503, "Cannot seal the record.")
        self.ledger.artifact_write(kind, self._prefix(kind) + key, {"sealed": sealed},
                                   conn_id=next(iter(self.m.scope.connections), None),
                                   lineage=[("mission", self.m.id, ""), ("source", ref, "")])

    def _read(self, kind, row):
        if not row:
            return None
        sealed = row["payload"].get("sealed")
        if (row["org_id"] != self.org or row["kind"] != kind or not is_encrypted(sealed)
                or not (plain := decrypt_secret(sealed))):
            raise HTTPException(409, "Review evidence unavailable.")
        data = json.loads(plain)
        if data.pop("scope") != self.scope or data["by"] not in self.members:
            raise HTTPException(409, "Mission membership changed.")
        return dict(data, id=row["id"], at=row["created_at"])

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

    def view(self):
        rows = self.ledger.artifacts_by_key_prefix(self._prefix("mission_post"), kind="mission_post")
        posts = sorted((self._read("mission_post", r) for r in rows), key=lambda x: x["at"])
        return dict(by=self.who, members=self.members, audience=self.audience, posts=posts,
                    limited=len(rows) >= 5000 or len(self.decisions) >= 2000,
                    comparisons=[self._evaluation(d) for d in self.decisions])

    def save(self, change):
        if change.audience != self.audience:
            raise HTTPException(409, "Mission or audience changed. Refresh before sending.")
        if isinstance(change, (MissionPost, MissionStatus)):
            if isinstance(change, MissionPost):
                post = dict(text=change.text, sender=self.who)
            else:
                missing = sum(not d.outcome for d in self.decisions)
                post = dict(sender="agent:mission-status",
                            text=f"{self.m.state} · {len(self.decisions)} visible decisions · {missing} awaiting outcomes")
            post["channel"] = change.channel
            self._write("mission_post", uuid.uuid4().hex, post, self.m.id)
            return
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
