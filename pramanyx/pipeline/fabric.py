"""Append-only business observations and reversible record resolution.

An object is a reviewer's explicit grouping of source keys. Never infer identity
from labels or equate the same key across installations. One journal row is the
receipt, checkpoint and decision input. Projection has no side effects.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from pramanyx.pipeline import runner
from pramanyx.pipeline.incremental import source_digest
from pramanyx.secretvault import decrypt_secret, encrypt_secret, is_encrypted
from pramanyx.util.time import now_iso_z


class RevisionConflict(HTTPException):
    def __init__(self):
        super().__init__(409, "Review changed. Refresh before continuing.")


@contextmanager
def journal():
    with runner.store() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS fabric_events (
            owner TEXT NOT NULL, object_id TEXT NOT NULL, revision INTEGER NOT NULL,
            event TEXT NOT NULL, PRIMARY KEY(owner, object_id, revision))""")
        db.execute("""CREATE TABLE IF NOT EXISTS fabric_refresh (
            owner TEXT NOT NULL, object_id TEXT NOT NULL, token TEXT NOT NULL,
            generation INTEGER NOT NULL, config TEXT NOT NULL, due DOUBLE PRECISION,
            tries INTEGER NOT NULL DEFAULT 0, checked TEXT, succeeded TEXT,
            repeats INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '',
            PRIMARY KEY(owner, object_id, token))""")
        db.execute("CREATE INDEX IF NOT EXISTS fabric_due ON fabric_refresh(due)")
        db.execute("""CREATE TABLE IF NOT EXISTS fabric_mirror_checks (
            scope TEXT PRIMARY KEY, stamp TEXT NOT NULL)""")
        db.commit()
        yield db


def _decode_event(sealed):
    plain = decrypt_secret(sealed) if is_encrypted(sealed) else None
    if not plain:
        raise HTTPException(409, "Evidence unavailable. Check the installation key.")
    try:
        event = json.loads(plain)
    except ValueError:
        event = None
    if not isinstance(event, dict) or not event.get("kind") or not event.get("revision"):
        raise HTTPException(409, "Invalid history. Restore the original receipts.")
    return event


def review_candidates(owner):
    """Skip terminal withdrawals without replaying every archived review on every Inbox poll.

    A last event can only exclude a review. Callers still read the full current
    history and check permissions before showing any evidence.
    """
    with journal() as db:
        rows = db.execute("""
            SELECT e.object_id, e.event FROM fabric_events e
            JOIN (SELECT owner, object_id, MAX(revision) AS latest FROM fabric_events
                  WHERE owner=? GROUP BY owner, object_id) t
              ON e.owner=t.owner AND e.object_id=t.object_id AND e.revision=t.latest
            """, (owner,)).fetchall()
    for key, sealed in rows:
        try:
            if _decode_event(sealed)["kind"] == "Withdrawn":
                continue
        except HTTPException as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "Latest event unreadable, retaining the review for a full history check")
        yield key


def history(owner, object_id):
    with journal() as db:
        rows = db.execute(
            "SELECT event FROM fabric_events WHERE owner=? AND object_id=? ORDER BY revision",
            (owner, object_id),
        ).fetchall()
    result = []
    for revision, (sealed,) in enumerate(rows, 1):
        event = _decode_event(sealed)
        if event["revision"] != revision:
            raise HTTPException(
                409, "Incomplete history. Restore the missing receipts."
            )
        result.append(event)
    return result


def append(owner, object_id, events, event, actor):
    with journal() as db:
        return insert(db, owner, object_id, events, event, actor)


def insert(db, owner, object_id, events, event, actor):
    """Commit the receipt and any change to its background grant together."""
    revision = len(events) + 1
    event = dict(event, revision=revision, received=now_iso_z(), actor=actor)
    react(events, event)
    if event["kind"] == "Withdrawn":
        db.execute("""UPDATE fabric_refresh SET due=NULL, config=''
                      WHERE owner=? AND object_id=?""", (owner, object_id))
    elif event["kind"] == "Held" or event.get("remapped"):
        # The grant is for one reviewed mapping. Never follow a remap silently.
        db.execute("""UPDATE fabric_refresh SET due=NULL, config='', error=?
                      WHERE owner=? AND object_id=? AND token=? AND due IS NOT NULL""",
                   ("Mapping held or changed. Check the field before restarting.",
                    owner, object_id, event["token"]))
    cursor = db.execute(
        """INSERT INTO fabric_events(owner,object_id,revision,event)
        VALUES(?,?,?,?) ON CONFLICT(owner,object_id,revision) DO NOTHING""",
        (owner, object_id, revision, encrypt_secret(json.dumps(event))),
    )
    if cursor.rowcount != 1:
        raise RevisionConflict()
    return [*events, event]


def observation(
    events, source, field, value, version, event_id, effective, remap=False, issue=""
):
    # A listener observes a snapshot. Repeated observations of A are stable,
    # while A → B → A is three distinct revisions. Manual feeds supply an ID.
    token = source_digest([source["record"], field])[:24]
    previous = [
        e for e in events if e.get("token") == token and e["kind"] == "Observed"
    ]
    last = previous[-1] if previous else None
    signature = source_digest([source, field, value, version, effective])
    if event_id:
        matches = [
            e
            for e in events
            if e.get("event_id") == event_id
            and e.get("source", {}).get("origin") == source["origin"]
        ]
        if matches and matches[0]["signature"] != signature:
            raise HTTPException(
                409, "This source reused an event ID with different evidence."
            )
        duplicate = next((e for e in matches if e["kind"] == "Observed"), None)
    else:
        duplicate = last if last and last["signature"] == signature else None
    held = [
        e
        for e in events
        if e.get("token") == token and e["kind"] in ("Held", "Observed")
    ]
    pending = held and held[-1]["kind"] == "Held"
    if duplicate and event_id:
        # A retry of an old event cannot release a hold or replace a newer observation.
        issue = ""
    elif pending and not remap:
        issue = issue or "Confirm a new mapping before resuming."
    elif last and effective and last["effective"] and effective < last["effective"]:
        issue = "Earlier effective time. Report a current revision to resolve ordering."
    elif last and not remap and (version != last["schema"] or source != last["source"]):
        issue = issue or "Source mapping changed. Verify the field and type."
    if issue:
        kind = "Held"
    elif duplicate and (event_id or not pending):
        kind = "Repeated"
    else:
        kind = "Observed"
    return dict(
        kind=kind,
        source=source,
        field=field,
        value=value if kind == "Observed" else "",
        event_id=event_id,
        effective=effective,
        schema=version,
        signature=signature,
        token=token,
        issue=issue,
        remapped=remap,
        previous=(duplicate or last or {}).get("revision"),
    )


def _expired(item, now):
    verified = datetime.fromisoformat(
        item.get("verified", item["received"]).replace("Z", "+00:00")
    )
    return verified + timedelta(days=1) <= now


def project(events, clock=None):
    records, facts, holds, owners = {}, {}, {}, {}
    rule, approval, revision = {}, None, 0
    rejection = None
    agents, objections = {}, []
    for event in events:
        kind = event["kind"]
        # Invoice attribution is a separate ledger. Adding a receipt must not
        # invalidate a decision made on the fields of the review.
        if kind in ("Refresh started", "Refresh stopped", "Invoice", "Stock location", "Transfer preview"):
            continue
        if kind == "Assigned":
            agents[event["field"]] = event
            continue
        if kind == "Unassigned":
            agents.pop(event["field"], None)
            continue
        if kind == "Dissent":
            objections.append(event)
            continue
        if kind == "Repeated":
            if not event["event_id"] and event["token"] in facts:
                # A new live check refreshes freshness. A redelivered message does not.
                previous = facts[event["token"]]
                if (
                    (approval or rejection)
                    and previous["field"] in rule
                    and records[previous["source"]["record"]]["relation"]
                    == "Same object"
                    and _expired(
                        previous,
                        datetime.fromisoformat(
                            event["received"].replace("Z", "+00:00")
                        ),
                    )
                ):
                    approval = rejection = None
                    revision = event["revision"]
                facts[event["token"]] = dict(previous, verified=event.get("verified", event["received"]))
            continue
        if kind == "Approved":
            approval = event["revision"]
            continue
        if kind == "Rejected":
            rejection = event["revision"]
            continue
        revision, approval, rejection = event["revision"], None, None
        if kind in ("Observed", "Held"):
            record = event["source"]["record"]
            records.setdefault(record, dict(source=event["source"], relation="Review"))
            token = event["token"]
            if kind == "Held":
                holds[token] = event
            else:
                holds.pop(token, None)
                facts[token] = event
        elif kind == "Relationship":
            records[event["record"]].update(
                relation=event["relation"], reason=event["reason"]
            )
        elif kind == "Authority":
            owners[event["field"]] = event["record"]
        elif kind == "Rule":
            rule = event["conditions"]
    fields = {}
    for item in facts.values():
        if records[item["source"]["record"]]["relation"] == "Same object":
            fields.setdefault(item["field"], []).append(item)
    now = clock or datetime.now(timezone.utc)
    resolved = {}
    for field, items in fields.items():
        selected = owners.get(field, "")
        eligible = [
            i for i in items if not selected or i["source"]["record"] == selected
        ]
        chosen = eligible[0] if eligible else None
        reason = (
            "Designated source"
            if selected
            else "Sources agree"
            if len(items) > 1
            else "Only linked source"
        )
        if not chosen:
            reason = "Designated source missing"
        elif any(i["token"] in holds for i in eligible):
            reason, chosen = "Mapping held", None
        elif len({i["value"] for i in eligible}) > 1:
            reason, chosen = "Conflicting sources", None
        elif any(_expired(i, now) for i in eligible):
            reason, chosen = "Refresh required", None
        resolved[field] = dict(
            value=chosen["value"] if chosen else None,
            reason=reason,
            revision=chosen["revision"] if chosen else None,
            owner=selected,
        )
    status = "No rule"
    if rule:
        actual = {key: resolved.get(key, {}).get("value") for key in rule}
        if None in actual.values() or any(
            records[e["source"]["record"]]["relation"] == "Same object"
            and e["field"] in rule
            for e in holds.values()
        ):
            status = "Unverified"
        else:
            status = "Review required" if actual == rule else "Conditions not met"
    return dict(
        agents=agents,
        dissent=[e for e in objections if e["evidence"] == revision],
        records=records,
        facts=list(facts.values()),
        held=list(holds.values()),
        fields=resolved,
        rule=rule,
        status=status,
        evidence=revision,
        rejection=rejection if status == "Review required" else None,
        approval=approval if status == "Review required" else None,
    )


def compare_relationships(events, instant, known):
    """Two cuts through the same edges. A correction replaces the prior assertion
    from its effective time. Transaction order breaks ties, including backfills.
    Only return edges (never later field values or unbounded receipt histories).
    """

    def stamp(value):
        return datetime.fromisoformat(value.replace("Z", "+00:00"))

    def edges(cut):
        result = {}
        for e in events:
            if e["kind"] != "Relationship" or stamp(e["received"]) > cut:
                continue
            effective = e.get("effective") or e["received"]
            if stamp(effective) <= instant:
                result[e["record"]] = dict(
                    relation=e["relation"],
                    revision=e["revision"],
                    reason=e["reason"],
                    effective=effective,
                    received=e["received"],
                    actor=e["actor"],
                )
        return result

    then = edges(instant)
    later = edges(known)
    return [dict(record=k, then=then.get(k), later=later[k]) for k in later]


def react(events, event):
    """Run the object's subscribed field agents inside the receipt, once per transition.

    These read-only agents watch a business condition. They can raise an exception
    or close it, but cannot decide a review, issue a query or contact a customer.
    """
    if event["kind"] not in {"Observed", "Held", "Authority", "Relationship"}:
        return
    at = datetime.fromisoformat(event["received"].replace("Z", "+00:00"))
    before = project(events, at)
    if not before["agents"]:
        return
    after = project([*events, event], at)
    wakes = []
    for field, agent in before["agents"].items():
        old, new = (s["fields"].get(field, {}) for s in (before, after))
        # A new event ID may report the same value. Wake on changes to the
        # effective field or its trust, never just a new receipt number.
        if all(old.get(k) == new.get(k) for k in ("value", "reason", "owner")):
            continue
        if new.get("value") is None:
            outcome = "Check evidence"
        elif new["value"] == agent["expected"]:
            outcome = "Within expectation"
        else:
            outcome = "Investigate change"
        wakes.append(dict(agent=agent["name"], assignment=agent["revision"], field=field,
                          outcome=outcome, expected=agent["expected"], prior=old.get("value"),
                          actual=new.get("value"), reason=new.get("reason", "No linked record")))
    if wakes:
        event["wakes"] = wakes


def replay(events, through, left, right):
    """Policies are the only interventions. Keep decision-time knowledge and clock fixed."""
    if not 1 <= through <= len(events):
        raise HTTPException(404, "Evidence revision unavailable.")
    policies = []
    for revision in (left, right):
        if not 1 <= revision <= len(events) or events[revision - 1]["kind"] != "Rule":
            raise HTTPException(422, "Choose two saved rule revisions.")
        policies.append(events[revision - 1]["conditions"])
    if left == right:
        raise HTTPException(422, "Choose distinct rule revisions.")
    inputs = events[:through]
    moment = inputs[-1]["received"]
    at = datetime.fromisoformat(moment.replace("Z", "+00:00"))
    state = project(inputs, at)
    results = []
    for number, rule in zip((left, right), policies):
        hypothetical = project([*inputs, dict(kind="Rule", conditions=rule, revision=through)], at)
        results.append(dict(revision=number, conditions=rule, status=hypothetical["status"]))
    return dict(through=through, received=moment, results=results, status=state["status"],
                approval=state["approval"], rejection=state["rejection"],
                inputs={k: state["fields"].get(k) for k in sorted(set().union(*policies))})


def cuts(owner, anchor, through):
    """Use journal insertion order, including ties within a clock tick.

    The journal is append-only. Never present an internal row id as a durable handle.
    """
    with journal() as db:
        rows = db.execute(
            """SELECT object_id, MAX(revision) FROM fabric_events WHERE owner=?
               AND rowid <= (SELECT rowid FROM fabric_events
               WHERE owner=? AND object_id=? AND revision=?) GROUP BY object_id""",
            (owner, owner, anchor, through),
        ).fetchall()
    return dict(rows)
