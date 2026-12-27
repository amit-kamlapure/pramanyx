"""Private decision replay. Only retained receipts enter a comparison."""
from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from fastapi import HTTPException

from pramanyx.pipeline.fabric import project


def _at(value):
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not stamp.tzinfo:
        raise HTTPException(409, "Evidence has no time zone.")
    return stamp.astimezone(timezone.utc)


def _timeline(events):
    # Same supersession rule as compare_relationships. A later assertion replaces
    # the entire suffix from its effective instant, including earlier backfills.
    timelines = defaultdict(list)
    for e in events:
        if e["kind"] != "Relationship":
            continue
        if not e.get("record") or not e.get("revision"):
            raise HTTPException(409, "A relationship lacks a key or recorded revision.")
        spans = timelines[e["record"]]
        start = _at(e.get("effective") or e["received"])
        while spans and spans[-1][0] >= start:
            spans.pop()
        if spans:
            spans[-1][1] = start
        spans.append([start, None, e])
    for spans in timelines.values():
        for (_, end, _), (start, _, _) in zip(spans, spans[1:]):
            if end is None or end > start:
                raise HTTPException(409, "Overlapping relationship intervals.")
    return timelines


def _edge(spans, instant):
    index = bisect_right(spans, instant, key=lambda s: s[0]) - 1
    if index < 0:
        return None
    start, end, e = spans[index]
    if end and instant >= end:
        return None
    return dict(revision=e["revision"], relation=e["relation"], reason=e["reason"],
                effective=start.isoformat(), until=end.isoformat() if end else None,
                recorded=e["received"], late=_at(e["received"]) > start)


def _decision(inputs, links, clock, rule=None):
    # Never import new facts, approvals or authority changes from the correction.
    known = {e["source"]["record"] for e in inputs if e["kind"] == "Observed"}
    edges = {key: _edge(links.get(key, []), clock) for key in sorted(known)}
    evidence = [e for e in inputs if e["kind"] not in ("Relationship", "Rule", "Approved", "Rejected")]
    for record, edge in edges.items():
        if edge:
            evidence.append(dict(kind="Relationship", record=record, **edge))
    rule = rule or next((e for e in reversed(inputs) if e["kind"] == "Rule"), None)
    state = project([*evidence, *([rule] if rule else [])], clock)
    fields = {}
    for field, expected in state["rule"].items():
        resolved = state["fields"].get(field, {})
        fields[field] = dict(expected=expected, actual=resolved.get("value"),
                             revision=resolved.get("revision"),
                             reason=resolved.get("reason", "No linked evidence"))
    return dict(status=state["status"], rule=rule and rule["revision"], fields=fields, links=edges)


def _invoices(inputs, links, mode, current, now):
    totals = defaultdict(Decimal)
    rows, gaps = {}, []
    for e in inputs:
        if e["kind"] != "Invoice":
            continue
        key = e["record"]
        event = _at(e["effective"])
        instant = event
        if mode == "current":
            instant = current
        elif mode == "period_end":
            first = (event.replace(day=1) + timedelta(days=32)).replace(
                day=1, hour=0, minute=0, second=0, microsecond=0)
            instant = first - timedelta(microseconds=1)
        edge = _edge(links.get(key, []), instant) if instant <= now else None
        group = edge["relation"] if edge and edge["relation"] != "Review" else "Unresolved"
        if group == "Unresolved":
            gaps.append(e["revision"])
        month = event.strftime("%Y-%m")
        # Aggregate only after each event has its own [start, end) assignment.
        totals[month, e["currency"], group] += Decimal(e["amount"])
        rows[e["revision"]] = dict(invoice=e["external_id"], record=key, event=e["effective"],
                                   amount=e["amount"], currency=e["currency"], group=group,
                                   edge=edge, revision=e["revision"])
    return rows, totals, gaps


def explain(events, through, corrected, mode, now=None):
    if not 1 <= through <= corrected <= len(events):
        raise HTTPException(422, "Choose a decision and a mapping revision at or after it.")
    now = now or datetime.now(timezone.utc)
    old = events[:through]
    clock = _at(old[-1]["received"])
    original, revised, live = (_timeline(part) for part in (old, events[:corrected], events))
    then = _decision(old, original, clock)
    restated = _decision(old, revised, clock)
    latest_links = _decision(old, live, clock)
    rule = next((e for e in reversed(old) if e["kind"] == "Rule"), None)
    evidence = _decision(events, live, now, rule) if rule else None
    today = _decision(events, live, now)
    before, a, missed = _invoices(old, original, mode, clock, now)
    after, b, unresolved = _invoices(old, revised, mode, clock, now)
    current, c, gaps = _invoices(events, live, mode, now, now)
    changes = [dict(**row, after=after[k]["group"], corrected_edge=after[k]["edge"])
               for k, row in before.items() if row["group"] != after[k]["group"]]
    totals = []
    balances = defaultdict(Decimal)
    for key in sorted(set(a) | set(b) | set(c)):
        month, currency, group = key
        balances[month, currency] += b[key] - a[key]
        totals.append(dict(month=month, currency=currency, group=group,
                           original=str(a[key]), restated=str(b[key]), today=str(c[key])))
    missing = []
    if not rule:
        missing.append("No decision rule was retained at the selected revision.")
    if not before:
        missing.append("No invoice events were retained at the selected revision.")
    if missed or unresolved or gaps:
        missing.append("Unresolved invoices have a missing link, pending review or unfinished period.")
    if "Unverified" in (then["status"], restated["status"], today["status"]):
        missing.append("Some evidence is missing, conflicting, held or expired.")
    return dict(through=through, corrected=corrected, received=old[-1]["received"],
                as_of=now.isoformat(), mode=mode, original=then, restated=restated,
                latest_links=latest_links, current_with_original_rule=evidence, today=today,
                changes=changes, totals=totals, gaps=[missed, unresolved, gaps],
                original_invoices=list(before.values()), restated_invoices=list(after.values()),
                today_invoices=list(current.values()), missing=missing,
                reconciled=bool(before) and not any(balances.values()),
                decision=project(old, clock)["status"])
