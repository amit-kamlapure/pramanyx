"""Private, offline agent reviews. Only the production measure exclusion rule is tested."""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from pramanyx.agent import team_metrics
from pramanyx.custom_agents import context, list_agents
from pramanyx.custom_agents.instances import Instances
from pramanyx.custom_agents.models import INSTRUCTIONS_MAX
from pramanyx.db.metric_snapshot import source_fingerprint

KIND = "agent_peer_review"
STALE = "Review changed or evidence unavailable. Refresh before acting."


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    head: str


class Propose(Command):
    action: Literal["propose"]
    peer: str
    omit: list[str] = Field(max_length=500)


class Correct(Command):
    action: Literal["correct"]
    metric: str
    unit: str = Field(min_length=1, max_length=60)
    minutes: int = Field(strict=True, ge=1, le=480)


class Decision(Command):
    action: Literal["compare", "reject", "dismiss"]
    id: str


Change = Annotated[Propose | Correct | Decision, Field(discriminator="action")]


def _cases(agent):
    # Bind the same scope as a session for catalog eligibility only. Activation
    # would also open a run. No warehouse execution or agent run belongs here.
    token = context._active.set(agent)
    try:
        cases = []
        for choice in team_metrics._choices(agent.connection_id):
            m, entry = choice.metric, choice.entry
            cases.append(dict(id=entry["id"], label=entry["label"], revision=entry["revision"],
                              version=m.version, unit=(m.unit or "").strip(),
                              measures=[dict(name=d.name, label=d.label)
                                        for d in [m, *choice.dependencies.values()]]))
        return sorted(cases, key=lambda c: c["id"])
    finally:
        context._active.reset(token)


def _allows(instructions, case):
    return not any(context.excluded_measure(instructions, SimpleNamespace(**m)) for m in case["measures"])


def _suggest(peer, cases):
    """Transfer only the peer's own operative exclusions that affect this target."""
    rules = []
    for line in re.split(r"[.!?;\n]+", peer.instructions):
        if re.match(r"^\s*(?:[-*]\s*)?exclude\s+", line, re.I) and any(
                not _allows(line, c) for c in cases):
            rules.append(line.strip() + ".")
    return "\n".join(rules)


def _score(agent, candidate, cases):
    results = []
    for case in cases:
        before = _allows(agent.instructions, case)
        after = _allows(candidate.instructions, case)
        results.append(dict(id=case["id"], before=before, after=after, expected=case["expected"]))
    return dict(rows=results, before=sum(r["before"] == r["expected"] for r in results),
                after=sum(r["after"] == r["expected"] for r in results),
                regressions=sum(r["before"] == r["expected"] != r["after"] for r in results))


class Reviews:
    def __init__(self, agent, reader):
        self.agent = agent
        self.owner = reader.scope[2]
        self.cases = _cases(agent)
        self.metrics = {c["id"]: c for c in self.cases}
        self.store = Instances(agent, reader, [])
        org, workspace = reader.scope[:2]
        self.peers = {}
        for p in list_agents():
            if (p.enabled and p.id != agent.id and p.connection_id == agent.connection_id
                    and p.workspace_id in ("", workspace) and p.owner in ("", org)
                    and p.schema_scope == agent.schema_scope):
                rule = _suggest(p, self.cases)
                if rule and len(agent.instructions) + len(rule) + 1 <= INSTRUCTIONS_MAX:
                    self.peers[p.id] = dict(id=p.id, name=p.name, revision=p.config_rev, rule=rule)
        self.rows = []
        self.withheld = 0
        for row in self.store._rows(KIND):
            if self._current(row):
                self.rows.append(row)
            else:
                self.withheld += 1
        self.head = source_fingerprint([
            self.store.owner, agent.config_rev, self.cases, self.peers, sorted(r["id"] for r in self.rows),
        ])

    def _current(self, row):
        if row["target"] != self.agent.config_rev:
            return False
        if row["kind"] == "peer" and self.peers.get(row["peer"]["id"]) != row["peer"]:
            return False
        return all(self.metrics.get(c["id"], {}).get("revision") == c["revision"] for c in row["cases"])

    def view(self):
        return dict(head=self.head, owner=self.owner, revision=self.agent.config_rev,
                    metrics=self.cases, peers=list(self.peers.values()), reviews=self.rows,
                    withheld=self.withheld)

    def _save(self, row):
        previous = row.get("id")
        data = {k: v for k, v in row.items() if k not in ("at", "id")}
        data.update(owner=self.owner, target=self.agent.config_rev)
        return self.store._write(KIND, data, "supersedes" if previous else "definition",
                                 previous or self.agent.id, key=row["key"])

    def _candidate(self, peer):
        return self.agent.model_copy(update={"instructions": self.agent.instructions + "\n" + peer["rule"]})

    def _open(self, kind):
        return next((r for r in self.rows if r["kind"] == kind and r["status"] == "open"), None)

    def change(self, cmd: Change):
        if cmd.head != self.head:
            raise HTTPException(409, STALE)
        if isinstance(cmd, Propose):
            peer = self.peers.get(cmd.peer)
            if (not peer or self._open("peer") or len(self.cases) < 2
                    or not set(cmd.omit).issubset(self.metrics)):
                raise HTTPException(409, STALE)
            cases = [dict(c, expected=c["id"] not in cmd.omit) for c in self.cases]
            return self._save(dict(kind="peer", status="open", key=uuid.uuid4().hex, peer=peer,
                                   candidate=self._candidate(peer).config_rev, cases=cases, frozen=source_fingerprint(cases)))
        if isinstance(cmd, Correct):
            metric = self.metrics.get(cmd.metric)
            group = self._open("units") or dict(kind="units", status="open", key=uuid.uuid4().hex, cases=[])
            if not metric or metric["unit"] or any(c["id"] == cmd.metric for c in group["cases"]):
                raise HTTPException(409, "Choose another approved measure without a declared unit.")
            group["cases"].append(dict(metric, correction=cmd.unit, minutes=cmd.minutes,
                                       recorded=datetime.now(timezone.utc).isoformat()))
            group["minutes"] = sum(c["minutes"] for c in group["cases"])
            return self._save(group)
        row = self._open("units" if cmd.action == "dismiss" else "peer")
        if not row or row["id"] != cmd.id:
            raise HTTPException(409, STALE)
        if cmd.action == "compare":
            candidate = self._candidate(row["peer"])
            if ("score" in row or candidate.config_rev != row["candidate"]
                    or source_fingerprint(row["cases"]) != row["frozen"]):
                raise HTTPException(409, STALE)
            row["score"] = _score(self.agent, candidate, row["cases"])
        elif cmd.action == "reject":
            row["status"] = "rejected"
        else:
            if len(row["cases"]) < 2:
                raise HTTPException(409, "A recurring correction needs two distinct measures.")
            row["status"] = "dismissed"
        return self._save(row)
