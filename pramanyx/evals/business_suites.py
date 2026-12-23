"""Private, append-only business rule releases in the encrypted benchmark store.

A source is an approved CSV grant for this suite only. No warehouse grant,
training, provider call or customer action is implied by a local rule release.
"""
from __future__ import annotations

import csv
import io
import json
import math
import time
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from pramanyx.evals import benchmark_history as history
from pramanyx.evals import store
from pramanyx.evals.cohort import fingerprint
from pramanyx.secretvault import decrypt_secret, is_encrypted

CODE = fingerprint(Path(__file__).read_text())
HEADER = "id,kind,value,expected"
STALE = "Stale revision. Refresh and review the latest evidence before acting."


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)


class Source(Input):
    source: str = Field(min_length=1, max_length=100)
    csv_text: str = Field(min_length=1, max_length=50_000)
    approved: Literal[True]


class Create(Source):
    name: str = Field(min_length=1, max_length=100)
    baseline: float


class Shadow(Input):
    action: Literal["shadow"]
    threshold: float


class Append(Source):
    action: Literal["append"]


class Revoke(Input):
    action: Literal["revoke"]
    grant: int = Field(ge=1)


class Decision(Input):
    action: Literal["approve", "release", "breach"]
    revision: str = Field(pattern="^[a-f0-9]{64}$")


class TryRule(Input):
    action: Literal["try"]
    value: float


class Change(Input):
    head: str = Field(pattern="^[a-f0-9]{64}$")
    command: Annotated[Shadow | Append | Revoke | Decision | TryRule, Field(discriminator="action")]


def _cases(source: Source):
    rows = []
    ids = set()
    try:
        reader = csv.reader(io.StringIO(source.csv_text), strict=True)
        if next(reader) != HEADER.split(","):
            raise ValueError
        for cells in reader:
            key, kind, value, expected = [c.strip() for c in cells]
            if (not key or len(key) > 80 or key in ids or kind not in ("case", "exception")
                    or not math.isfinite(float(value)) or expected not in ("0", "1") or len(rows) >= 500):
                raise ValueError
            ids.add(key)
            rows.append(dict(id=key, kind=kind, value=float(value), expected=int(expected)))
        if not rows:
            raise ValueError
    except (ValueError, StopIteration, csv.Error) as exc:
        raise HTTPException(422, f"Use {HEADER} with 1–500 unique IDs, case or exception, "
                                 "a finite number and a reviewed 0 or 1.") from exc
    return rows


def _private(reader):
    # Keep this evidence out of general benchmark listings, lookup and export.
    return history.Access((*reader.scope[:3], "business-suite:" + fingerprint(reader.scope)), reader.traces)


def _prefix(key):
    return f"suite-{key}-"


def _reports(reader, prefix):
    scope = _private(reader).scope
    with closing(store._connect()) as db:
        rows = db.execute(f"SELECT id, evidence FROM eval_benchmark_reports WHERE {history._WHERE} "
                          "AND id LIKE ? ORDER BY id", (*scope, prefix)).fetchall()
    for row in rows:
        evidence = row["evidence"]
        raw = decrypt_secret(evidence) if is_encrypted(evidence) else None
        record = json.loads(raw) if raw else {}
        if record.get("scope") != list(scope) or record["report"]["run"]["id"] != row["id"]:
            raise HTTPException(409, "Suite integrity check failed. Evidence withheld.")
        yield record["report"]


def index(reader):
    items, tasks = [], []
    for r in _reports(reader, "suite-%-00000001"):
        if r["action"] == "task":
            tasks.append(load(reader, r["suite"]).summary())
        else:
            items.append(dict(id=r["suite"], name=r["name"], at=r["run"]["at"]))
    tasks.sort(key=lambda item: item["at"], reverse=True)
    return dict(org=reader.scope[0], owner=reader.scope[2], tasks=tasks,
                suites=sorted(items, key=lambda i: i["at"], reverse=True))


def _score(cases, active, threshold):
    predictions = [int(c["value"] >= threshold) for c in cases]
    correct = sum(p == c["expected"] for c, p in zip(cases, predictions))
    prior = sum(int(c["value"] >= active) == c["expected"] for c in cases)
    missed = sum(c["kind"] == "exception" and p != c["expected"] for c, p in zip(cases, predictions))
    return dict(predictions=predictions, correct=correct, prior=prior, total=len(cases), missed=missed)


def _audit(cases, active, threshold, score):
    """Recompute each classification from the pinned input and veto any regression."""
    good = old = 0
    reasons = []
    if {c["expected"] for c in cases} != {0, 1}:
        reasons.append("Both outcome classes are required.")
    for c, result in zip(cases, score["predictions"], strict=True):
        if result != (0 if c["value"] < threshold else 1):
            raise HTTPException(409, "Shadow predictions failed independent verification.")
        good += result == c["expected"]
        was_correct = (0 if c["value"] < active else 1) == c["expected"]
        old += was_correct
        if was_correct and result != c["expected"] and "Case regression." not in reasons:
            reasons.append("Case regression.")
    if (good, old) != (score["correct"], score["prior"]):
        raise HTTPException(409, "Shadow score failed independent verification.")
    if good <= old:
        reasons.append("No improvement over the active rule.")
    if score["missed"]:
        reasons.append("An exception failed.")
    return reasons


class Suite:
    def __init__(self, reader, key):
        self.reader = reader
        self.key = key
        self.head = fingerprint([reader.scope, key])
        self.events = []
        self.sources = {}
        self.versions = []
        self.runs = []
        self.stack = []
        self.pending = None
        self.revoked = set()

    def _record(self, event):
        seq = len(self.events) + 1
        if (event["parent"] != self.head or event["suite"] != self.key
                or event["run"]["id"] != _prefix(self.key) + f"{seq:08}"):
            raise HTTPException(409, "Suite history incomplete. Release blocked.")
        self.events.append(event)
        self.head = fingerprint(event)

    def _apply(self, event):
        self._record(event)
        action = event["action"]
        if action == "create":
            self.stack.append(dict(revision=self.head, threshold=event["baseline"], grants=[], number=0))
        if action in ("create", "append"):
            self.sources[len(self.events)] = event
            self.versions.append([i for i in self.sources if i not in self.revoked])
        elif action == "revoke":
            self.revoked.add(event["grant"])
            self.stack = [r for r in self.stack if not self.blocked(r)]
        elif action == "shadow":
            self.runs.append(dict(event["audit"], revision=self.head, number=len(self.runs) + 1))
            self.pending = self.runs[-1]
            return
        elif action == "approve":
            self.pending["approved"] = True
            return
        elif action == "release":
            self.stack.append(self.pending)
        elif action == "breach":
            self.stack.pop()
        self.pending = None

    def blocked(self, run):
        return bool(self.revoked.intersection(run["grants"]))

    def _write(self, action, **fields):
        run = dict(id=_prefix(self.key) + f"{len(self.events)+1:08}", at=datetime.now(timezone.utc).isoformat(),
                   total=len(fields.get("cases", [])), connection="", agent_id="")
        event = dict(run=run, summary=dict(counts={}, scored=0), suite=self.key, action=action,
                     parent=self.head, actor=self.reader.scope[2], **fields)
        try:
            # Unique sequence within this scope is the compare-and-swap, including across processes.
            history._save(_private(self.reader), event, "private")
        except Exception as exc:
            if any(_reports(self.reader, run["id"])):
                raise HTTPException(409, STALE) from exc
            raise HTTPException(503, "Cannot save encrypted evidence. Refresh before retrying.") from exc
        self._apply(event)
        return self.view()

    def add(self, body):
        if any(s["source"].casefold() == body.source.casefold() for s in self.sources.values()):
            raise HTTPException(409, "Source already registered. Use a distinct approved source.")
        cases = _cases(body)
        fields = dict(source=body.source, cases=cases, fingerprint=fingerprint(cases))
        if isinstance(body, Create):
            return self._write("create", name=body.name, baseline=body.baseline, **fields)
        return self._write("append", **fields)

    def cases(self):
        if self.revoked.intersection(self.versions[-1]):
            raise HTTPException(409, "Source revoked. This suite version and its runs are blocked.")
        return [c for i in self.versions[-1] for c in self.sources[i]["cases"]]

    def change(self, change):
        if change.head != self.head:
            raise HTTPException(409, STALE)
        cmd = change.command
        if isinstance(cmd, Append):
            return self.add(cmd)
        if isinstance(cmd, Revoke):
            if cmd.grant not in self.sources or cmd.grant in self.revoked:
                raise HTTPException(409, "Source grant unavailable.")
            return self._write("revoke", grant=cmd.grant, revision=self.stack[-1]["revision"])
        active = self.stack[-1]
        if isinstance(cmd, TryRule):
            return dict(self.view(), result=int(cmd.value >= active["threshold"]))
        if isinstance(cmd, Shadow):
            cases = self.cases()
            score = _score(cases, active["threshold"], cmd.threshold)
            reasons = _audit(cases, active["threshold"], cmd.threshold, score)
            audit = dict(grants=self.versions[-1], version=len(self.versions), base=active["revision"],
                         threshold=cmd.threshold, score=score, reasons=reasons, code=CODE,
                         expires=time.time() + 86400, approved=False)
            return self._write("shadow", audit=audit)
        if cmd.action == "breach":
            if not active["number"] or active["revision"] != cmd.revision:
                raise HTTPException(409, STALE)
            return self._write("breach", revision=cmd.revision, restored=self.stack[-2]["revision"])
        p = self.pending
        if (not p or p["revision"] != cmd.revision or p["base"] != active["revision"]
                or p["code"] != CODE or p["expires"] <= time.time() or self.blocked(p)):
            raise HTTPException(409, STALE)
        if p["approved"] != (cmd.action == "release"):
            raise HTTPException(409, "A fresh approval for this exact revision is required.")
        if p["reasons"] or _audit(self.cases(), active["threshold"], p["threshold"], p["score"]):
            raise HTTPException(409, "Independent audit vetoed this rule.")
        return self._write(cmd.action, revision=cmd.revision)

    def view(self):
        sources = []
        for i, e in self.sources.items():
            grant = dict(grant=i, count=len(e["cases"]), revoked=i in self.revoked)
            if i not in self.revoked:
                grant.update(source=e["source"], cases=e["cases"], fingerprint=e["fingerprint"])
            sources.append(grant)
        runs = []
        for r in self.runs:
            summary = dict(number=r["number"], revision=r["revision"], version=r["version"], blocked=self.blocked(r))
            if not summary["blocked"]:
                summary.update(r)
                summary["stale"] = r is not self.pending or r["code"] != CODE or r["expires"] <= time.time()
            runs.append(summary)
        active = self.stack[-1]
        return dict(id=self.key, head=self.head, name=self.events[0]["name"], sources=sources, runs=runs,
                    versions=[dict(grants=g, blocked=bool(self.revoked.intersection(g))) for g in self.versions],
                    active=dict(number=active["number"], threshold=active["threshold"], revision=active["revision"]),
                    log=self.log())

    def log(self):
        return [dict(at=e["run"]["at"], actor=e["actor"], action=e["action"],
                    revision=e.get("revision", fingerprint(e)), restored=e.get("restored"), grant=e.get("grant"))
               for e in self.events]


def create(reader, body: Create):
    return Suite(reader, uuid.uuid4().hex).add(body)


def load(reader, key):
    suite = Suite(reader, key)
    for event in _reports(reader, _prefix(key) + "%"):
        if not suite.events and event["action"] == "task":
            from pramanyx.evals.portfolio import Task
            suite = Task(reader, key)
        suite._apply(event)
    if not suite.events:
        raise HTTPException(404, "Suite unavailable or access has changed.")
    return suite
