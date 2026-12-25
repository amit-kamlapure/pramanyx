"""Private task models in the business suite event stream.

The approved reference is case-based. A compact classifier can answer only
repeated, unanimous inputs. Cost counts model lookups, including misses.
"""
from __future__ import annotations

import csv
import io
import math
import time
import uuid
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from statistics import mean
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import Field

from pramanyx.evals import business_suites as suites
from pramanyx.evals.cohort import fingerprint

CODE = fingerprint([suites.CODE, Path(__file__).read_text()])
HEADER = "id,entity,cohort,predict,label_at,value,expected,reviewed"


class Outcomes(suites.Source):
    through: date


class TaskCreate(Outcomes):
    task: Literal["local"]
    name: str = Field(min_length=1, max_length=100)
    accuracy: int = Field(ge=1, le=100)


class Training(Outcomes):
    action: Literal["training"]


class Batch(Outcomes):
    action: Literal["evaluate", "monitor"]
    revision: str = Field(pattern="^[a-f0-9]{64}$")


class Replay(suites.Input):
    action: Literal["replay"]
    authorized: Literal[True]


class Retire(suites.Input):
    action: Literal["retire"]
    revision: str = Field(pattern="^[a-f0-9]{64}$")


class Promotion(suites.Input):
    action: Literal["approve", "release"]
    revision: str = Field(pattern="^[a-f0-9]{64}$")


class TaskChange(suites.Input):
    task: Literal["local"]
    head: str = Field(pattern="^[a-f0-9]{64}$")
    command: Annotated[Training | Batch | Replay | Retire | suites.Revoke | Promotion | suites.TryRule,
                       Field(discriminator="action")]


def _outcomes(body, sources):
    if body.through > datetime.now(timezone.utc).date():
        raise HTTPException(422, "Evidence date cannot be in the future.")
    # A withdrawn ID cannot be reintroduced with another grant. Keep entity
    # groups on one side of the holdout boundary even under different IDs.
    role = getattr(body, "action", "training")
    ids, entities, copies = set(), set(), set()
    for source in sources:
        for row in source["cases"]:
            ids.add(row["id"])
            copies.add((row["entity"], row["predict"], row["value"]))
            if role != "training" or source["role"] != "training":
                entities.add(row["entity"])
    cases = []
    held = dict(unreviewed=0, immature=0)
    try:
        reader = csv.reader(io.StringIO(body.csv_text), strict=True)
        if next(reader) != HEADER.split(","):
            raise ValueError
        for i, cells in enumerate(reader):
            key, entity, cohort, start, end, x, y, reviewed = [c.strip() for c in cells]
            predict, label_at = date.fromisoformat(start), date.fromisoformat(end)
            value = float(x)
            if (i >= 500 or not all(0 < len(s) <= 80 for s in (key, entity, cohort))
                    or not math.isfinite(value) or abs(value) > 1e100 or predict >= label_at
                    or reviewed not in ("0", "1") or y not in ("", "0", "1")):
                raise ValueError
            if reviewed == "0":
                held["unreviewed"] += 1
                continue
            if label_at > body.through:
                held["immature"] += 1
                continue
            if not y:
                raise ValueError
            copy = (entity, predict.isoformat(), value)
            if key in ids or entity in entities or copy in copies:
                raise HTTPException(409, "Duplicate outcome or overlapping held-out entity. Use fresh evidence.")
            ids.add(key)
            copies.add(copy)
            cases.append(dict(id=key, entity=entity, cohort=cohort, predict=predict.isoformat(),
                              label_at=label_at.isoformat(), value=value, expected=int(y)))
    except (ValueError, StopIteration, csv.Error) as exc:
        raise HTTPException(422, f"Use {HEADER}, ISO dates, a numeric value and binary labels and reviews.") from exc
    if not cases:
        raise HTTPException(422, "No reviewed, mature outcomes at this cutoff.")
    return dict(cases=cases, source=body.source, role=role, through=body.through.isoformat(),
                held=held, fingerprint=fingerprint(cases))


def _key(value):
    return str(value or 0.0)


def _fit(train):
    groups = defaultdict(list)
    for row in train:
        groups[_key(row["value"])].append(row["expected"])
    return {key: ys[0] for key, ys in groups.items() if len(ys) >= 2 and len(set(ys)) == 1}


def _route(reference, model, value):
    """One probe for the compact table, one read per case for exact nearest neighbors."""
    cost = int(model is not None)
    if model is not None:
        result = model.get(_key(value))
        if result is not None:
            return dict(result=result, route="Compact", cost=cost)
    nearest = math.inf
    votes = []
    for row in reference:
        cost += 1
        distance = abs(row["value"] - value)
        if distance < nearest:
            nearest, votes = distance, []
        if distance == nearest:
            votes.append(row["expected"])
    return dict(result=int(sum(votes) * 2 > len(votes)), route="Fallback" if model is not None else "Reference",
                cost=cost)


def _score(reference, model, incumbent, rows, floor):
    routed = [_route(reference, model, r["value"]) for r in rows]
    prior = [_route(reference, incumbent, r["value"]) for r in rows]
    correct = sum(p["result"] == r["expected"] for p, r in zip(routed, rows))
    old = sum(p["result"] == r["expected"] for p, r in zip(prior, rows))
    cost = sum(p["cost"] for p in routed)
    before = sum(p["cost"] for p in prior)
    reasons = []
    if {r["expected"] for r in rows} != {0, 1}:
        reasons.append("Both held-out outcomes are required.")
    if correct < old or correct * 100 < floor * len(rows):
        reasons.append("Quality fell below the incumbent or agreed minimum.")
    if cost >= before:
        reasons.append("No net savings after fallback.")
    return dict(total=len(rows), correct=correct, prior=old, cost=cost, before=before,
                fallback=sum(p["route"] == "Fallback" for p in routed), reasons=reasons, predictions=routed)


def _stats(rows, predictions):
    n = len(rows)
    if not n:
        return None
    p = mean(r["expected"] == y["result"] for r, y in zip(rows, predictions))
    # Wilson 95% interval for the observed proportion.
    z = 1.96
    center = p + z*z/(2*n)
    radius = z * math.sqrt((p*(1-p) + z*z/(4*n))/n)
    return dict(n=n, accuracy=p, low=(center-radius)/(1+z*z/n), high=(center+radius)/(1+z*z/n),
                input=mean(r["value"] for r in rows), label=mean(r["expected"] for r in rows),
                positive=mean(y["result"] for y in predictions),
                fallback=mean(y["route"] == "Fallback" for y in predictions))


def _investigate(reference, model, original, rows, floor):
    changes = []
    for cohort in [None, *sorted({r["cohort"] for r in original + rows})]:
        def sample(batch):
            subset = [r for r in batch if cohort is None or r["cohort"] == cohort]
            return _stats(subset, [_route(reference, model, r["value"]) for r in subset])

        old, new = sample(original), sample(rows)
        failed = bool(new and new["accuracy"] * 100 < floor)
        signals = []
        if old and new:
            for k, name in (("input", "input mean"), ("label", "outcome rate"),
                            ("positive", "prediction rate"), ("fallback", "fallback rate")):
                if old[k] != new[k]:
                    signals.append(name)
        changes.append(dict(cohort=cohort, old=old, new=new, failed=failed, signals=signals))
    stopped = any(c["failed"] for c in changes)
    affected = {s for c in changes if c["failed"] for s in c["signals"]}
    repair = []
    if "outcome rate" in affected:
        repair.append("Check label definitions and maturity dates.")
    if affected.intersection({"input mean", "fallback rate"}):
        repair.append("Check input units and coverage of recurring values.")
    if "prediction rate" in affected:
        repair.append("Review changed decisions against the reference.")
    if stopped:
        repair.append("Review failed cohorts and require fresh training evidence, evaluation and approval.")
    return dict(changes=changes, stopped=stopped, repair=" ".join(repair))


class Task(suites.Suite):
    """Reduce immutable evidence without re-fitting on read or monitoring."""

    def __init__(self, reader, key):
        super().__init__(reader, key)
        self.active = self.draft = self.investigation = None
        self.retired = set()

    def _apply(self, event):
        self._record(event)
        seq = len(self.events)
        action = event["action"]
        if "cases" in event:
            self.sources[seq] = event
        if action == "replay":
            self.draft = dict(event["candidate"], revision=self.head, number=len(self.runs)+1)
            self.runs.append(self.draft)
        elif action == "evaluate":
            self.draft.update(score=event["score"], evaluation=seq, expires=event["expires"],
                              grants=[*self.draft["grants"], seq])
        elif action == "approve":
            self.draft["approved"] = True
        elif action == "release":
            self.active, self.draft = self.draft, None
            self.active["released"] = True
            self.investigation = None
        elif action == "monitor":
            self.investigation = seq
            if event["report"]["stopped"]:
                self.active["stopped"] = True
                self.active = self.draft = None
        elif action in ("retire", "breach"):
            self.retired.add(event["revision"])
            if self.active and self.active["revision"] == event["revision"]:
                self.active = self.draft = None
        elif action in ("training", "revoke"):
            self.draft = None
            if action == "revoke":
                self.revoked.add(event["grant"])
                if self.active and self.blocked(self.active):
                    self.active = None

    @property
    def reference(self):
        return [] if 1 in self.revoked else self.sources[1]["cases"]

    @property
    def floor(self):
        return self.events[0]["accuracy"]

    def training(self):
        return [i for i, s in self.sources.items() if i not in self.revoked and s["role"] == "training"]

    def train_rows(self, grants):
        return [row for i in grants for row in self.sources[i]["cases"]]

    def base(self):
        return self.active["revision"] if self.active else fingerprint(self.events[0])

    def change(self, change):
        if not isinstance(change, TaskChange) or change.head != self.head:
            raise HTTPException(409, suites.STALE)
        cmd = change.command
        if isinstance(cmd, suites.Revoke):
            if cmd.grant not in self.sources or cmd.grant in self.revoked:
                raise HTTPException(409, "Source grant unavailable.")
            return self._write("revoke", grant=cmd.grant, revision=self.base())
        if isinstance(cmd, Retire):
            if not any(r.get("released") and r["revision"] == cmd.revision
                       and cmd.revision not in self.retired for r in self.runs):
                raise HTTPException(409, suites.STALE)
            return self._write("retire", revision=cmd.revision)
        if not self.reference:
            raise HTTPException(409, "Reference grant revoked. Routing stopped.")
        incumbent = self.active["model"] if self.active else None
        if isinstance(cmd, suites.TryRule):
            return dict(self.view(), prediction=_route(self.reference, incumbent, cmd.value))
        if isinstance(cmd, Outcomes):
            if any(s["source"].casefold() == cmd.source.casefold() for s in self.sources.values()):
                raise HTTPException(409, "Source already registered.")
            fields = _outcomes(cmd, self.sources.values())
            if isinstance(cmd, Training):
                return self._write("training", **fields)
        if isinstance(cmd, Replay):
            grants = self.training()
            if any(r["training"] == grants for r in self.runs):
                return self.view()
            train = self.train_rows(grants)
            model = _fit(train)
            if not model or {r["expected"] for r in train} != {0, 1}:
                raise HTTPException(409, "Need both outcomes and a repeated input with unanimous labels.")
            candidate = dict(training=grants, grants=grants, count=len(train), base=self.base(),
                             model=model, code=CODE, approved=False)
            return self._write("replay", candidate=candidate)
        if cmd.action == "monitor":
            if not self.active or cmd.revision != self.active["revision"]:
                raise HTTPException(409, suites.STALE)
            original = self.sources[self.active["evaluation"]]["cases"]
            # A stale batch must never replace a more recent drift reading, even
            # after a monitoring grant is revoked. Keep comparison to the release baseline.
            _later(original, fields["cases"])
            for batch in self.sources.values():
                if batch.get("role") == "monitor" and batch["revision"] == cmd.revision:
                    _later(batch["cases"], fields["cases"])
            report = _investigate(self.reference, incumbent, original, fields["cases"], self.floor)
            return self._write("monitor", revision=cmd.revision, report=report, **fields)
        p = self.draft
        if (not p or cmd.revision != p["revision"] or p["base"] != self.base() or p["code"] != CODE
                or self.blocked(p)):
            raise HTTPException(409, suites.STALE)
        if cmd.action == "evaluate":
            if "score" in p:
                raise HTTPException(409, "Already evaluated. Add fresh training evidence.")
            _later(self.train_rows(p["training"]), fields["cases"])
            score = _score(self.reference, p["model"], incumbent, fields["cases"], self.floor)
            return self._write("evaluate", revision=cmd.revision, score=score, expires=time.time()+86400, **fields)
        if "score" not in p or time.time() >= p["expires"] or p["approved"] != (cmd.action == "release"):
            raise HTTPException(409, "Fresh evaluation and exact approval required.")
        rows = self.sources[p["evaluation"]]["cases"]
        score = _score(self.reference, p["model"], incumbent, rows, self.floor)
        if score["reasons"] or score != p["score"]:
            raise HTTPException(409, "Evaluation vetoed this release.")
        return self._write(cmd.action, revision=cmd.revision)

    def summary(self):
        return dict(id=self.key, name=self.events[0]["name"], at=self.events[0]["run"]["at"],
                    owner=self.reader.scope[2], accuracy=self.floor,
                    permitted=[s["source"] for i, s in self.sources.items() if i not in self.revoked],
                    revision=self.base(), active=self.active["number"] if self.active else 0,
                    cost=len(self.reference), reference=fingerprint(self.events[0]),
                    score={k: self.active["score"][k] for k in ("cost", "total")} if self.active else None)

    def view(self):
        sources = []
        for i, s in self.sources.items():
            grant = dict(grant=i, role=s["role"], revoked=i in self.revoked)
            if i not in self.revoked:
                grant.update({k: s[k] for k in ("source", "through", "cases", "held", "fingerprint")})
            sources.append(grant)
        models = []
        for r in self.runs:
            summary = dict(number=r["number"], revision=r["revision"], blocked=self.blocked(r),
                           retired=r["revision"] in self.retired, released=r.get("released", False))
            if not summary["blocked"]:
                summary.update(r, pending=r is self.draft and r["code"] == CODE
                               and time.time() < r.get("expires", math.inf))
            models.append(summary)
        check = self.sources.get(self.investigation) if self.investigation not in self.revoked else None
        if check and any(s["revision"] == check["revision"] and s["blocked"] for s in models):
            check = None
        visible = {m["revision"]: m["number"] for m in models if not m["blocked"]}
        checks = [dict(version=visible[s["revision"]], grant=i, source=s["source"],
                       through=s["through"], stopped=s["report"]["stopped"], cases=len(s["cases"]))
                  for i, s in self.sources.items() if i not in self.revoked and s["role"] == "monitor"
                  and s["revision"] in visible]
        return dict(task="local", head=self.head, **self.summary(), sources=sources, models=models, checks=checks,
                    replayed=any(r["training"] == self.training() for r in self.runs),
                    report=check["report"] if check else None,
                    log=self.log())


def _later(prior, rows):
    if min(r["predict"] for r in rows) <= max(r["label_at"] for r in prior):
        raise HTTPException(409, "Use predictions after the previous outcome window has closed.")


def create(reader, body):
    return Task(reader, uuid.uuid4().hex)._write("task", name=body.name, accuracy=body.accuracy,
                                               **_outcomes(body, []))
