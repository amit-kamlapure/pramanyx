"""Portable, declarative Fabric workflows. Only definitions cross workspaces."""

import hashlib
import json
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from pramanyx.connectors.extensions import ConnectorManifest, unique_json_object
from pramanyx.pipeline import fabric
from pramanyx.secretvault import encrypt_secret
from pramanyx.util.time import now_iso_z


class Definition(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class ReviewApp(Definition):
    title: str = Field(min_length=1, max_length=80)
    guidance: str = Field(min_length=1, max_length=240)
    layout: Literal["decision", "evidence"]


class Case(Definition):
    value: str = Field(min_length=1, max_length=100)
    review: bool


class Bundle(Definition):
    format: Literal["fabric-review/1"]
    connector: ConnectorManifest
    equals: str = Field(min_length=1, max_length=100)
    workflow: Literal["reread-compare-inbox"]
    app: ReviewApp
    evaluation: list[Case] = Field(min_length=2, max_length=12)

    @property
    def fingerprint(self):
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()

    @property
    def conditions(self):
        return {self.connector.field: self.equals}

    def steps(self, record):
        return [
            dict(
                kind="Relationship",
                record=record,
                relation="Same object",
                reason="Installer confirmed this single source record.",
            ),
            dict(kind="Rule", conditions=self.conditions),
        ]

    def evaluate(self):
        """Exercise the real decision projection in memory, including its link gate."""
        results = []
        now = now_iso_z()
        for case in self.evaluation:
            observation = dict(
                kind="Observed",
                source={"record": "case"},
                token="case",
                field=self.connector.field,
                value=case.value,
            )
            events = [observation, *self.steps("case")]
            state = fabric.project(
                [dict(e, revision=i, received=now) for i, e in enumerate(events, 1)]
            )
            actual = state["status"]
            expected = "Review required" if case.review else "Conditions not met"
            results.append(
                dict(
                    value=case.value,
                    expected=expected,
                    actual=actual,
                    passed=expected == actual,
                )
            )
        if {c.review for c in self.evaluation} != {True, False}:
            raise ValueError("Include a review case and a clear case.")
        return results


def parse(document):
    try:
        return Bundle.model_validate(json.loads(document, object_pairs_hook=unique_json_object))
    except RecursionError:
        raise ValueError("Invalid package.") from None


def activate(owner, key, event, bundle, actor):
    """Commit the grant, identity confirmation and rule together or none of them."""
    event["bundle"] = bundle.model_dump()
    events = [event, *bundle.steps(event["source"]["record"])]
    with fabric.journal() as db:
        for revision, item in enumerate(events, 1):
            item.update(actor=actor, received=now_iso_z(), revision=revision)
            cursor = db.execute(
                """INSERT INTO fabric_events(owner,object_id,revision,event)
                VALUES(?,?,?,?) ON CONFLICT(owner,object_id,revision) DO NOTHING""",
                (owner, key, revision, encrypt_secret(json.dumps(item))),
            )
            if cursor.rowcount != 1:
                raise HTTPException(
                    409, "Already installed. Refresh your installations."
                )
    return events


def status(events):
    bundle = Bundle.model_validate(events[0]["bundle"])
    state = fabric.project(events)
    record = events[0]["source"]["record"]
    # A later manual remap, new source or rule edit must not silently change the app.
    intact = (
        state["rule"] == bundle.conditions
        and state["records"][record]["relation"] == "Same object"
        and all(
            e["source"] == events[0]["source"]
            and e["field"] == bundle.connector.field
            and e["schema"] == events[0]["schema"]
            for e in events
            if "source" in e
        )
    )
    checks = bundle.evaluate()
    runs = [e["revision"] for e in events if e.get("workflow_run")]
    return dict(
        definition=bundle,
        fingerprint=bundle.fingerprint,
        intact=intact,
        decision=state["status"] if intact else "Definition changed",
        value=state["fields"].get(bundle.connector.field, {}).get("value")
        if intact
        else None,
        approval=state["approval"],
        rejection=state["rejection"],
        evaluation=checks,
        runs=runs,
    )
