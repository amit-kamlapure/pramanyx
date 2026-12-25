"""Role editions share context, never totals. Windows below are half-open."""
from collections import Counter
from contextlib import closing
from datetime import timedelta

DAY = timedelta(days=1)
CADENCE = {"day": "yesterday", "week": "last_week", "month": "last_month", "year": "last_year"}
REMIT = ("designation", "business_scope", "responsibilities", "priorities", "authority", "escalation")


def role_reader(conn_id, guide, reader):
    """Only published team guidance may influence a shared edition. Exclude personal overrides."""
    if not reader.group_id:
        return reader
    from pramanyx.org.context import current_org_id
    from pramanyx.rbac.profiles import database, load_profiles
    from pramanyx.workspace.store import workspace_for_connection

    workspace = workspace_for_connection(conn_id)
    with closing(database()) as db:
        rows = load_profiles(db, current_org_id())
    candidates = [p for row in rows.values() if not row["retired"] and (p := row["published"])
                  and p.briefing_group == reader.group_id and (not p.workspace or p.workspace == workspace)]
    if not candidates:
        return reader
    role = min(candidates, key=lambda p: (-bool(p.workspace), -p.priority, p.id))
    context = [f"{k.replace('_', ' ')} — {getattr(role, k)}" for k in REMIT if getattr(role, k)]
    focus = {s.strip().casefold() for s in role.focus}
    ids = [c.id for c in guide.checks if focus.intersection(
        s.casefold() for s in (c.id, c.label, str(getattr(c, "metric", ""))))]
    return reader.model_copy(update={"watches": " · ".join(filter(None, [reader.watches, *context])),
                                     "check_ids": list(dict.fromkeys(ids + reader.check_ids))})


def cadence(spec):
    """Recognise complete historical windows chosen in the date picker."""
    if getattr(spec, "preset", None) != "custom":
        return spec.period
    if spec.end == spec.start + DAY:
        return "day"
    if spec.start.weekday() == 0 and spec.end == spec.start + 7 * DAY:
        return "week"
    return spec.period


def saved_issue(conn_id, scope, reader, key):
    from pramanyx.briefing.versions import natural_key
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.knowledge.briefing import peek_entry
    from pramanyx.org.context import current_org_id

    role = reader.group_id or "_organisation"
    cached = peek_entry(f"{scope}#{key}@{role}")
    if isinstance(cached, dict) and cached.get("scope") == [current_org_id(), conn_id, scope]:
        return cached
    # Unstamped legacy caches must be corroborated by the tenant's version history.
    nk = natural_key(conn_id, scope_key=scope, range_key=key, recipe=f"edition@{role}")
    row = Ledger.default().artifact_latest(nk)
    payload = (row or {}).get("payload") or {}
    if payload.get("scope_key") == scope and payload.get("range_key") == key:
        return payload.get("briefing")
    return None


def history(scope, spec, reader, checks, *, conn_id="", lookup=None):
    """Prefer a complete child. Fill uncovered intervals with smaller non-overlapping issues.
    One preceding peer is for follow-up only. Never look outside this dataset/canvas and reader.
    """
    period = cadence(spec)
    if period not in CADENCE or spec.end - spec.start > 366 * DAY:
        return {}
    issues = []
    covered = 0

    def take(kind, start, end, peer=False):
        nonlocal covered
        def read(preset):
            key = f"range:{preset}:{start}..{end - DAY}"
            if lookup:
                return key, lookup(f"{scope}#{key}@{reader.group_id or '_organisation'}")
            return key, saved_issue(conn_id, scope, reader, key)

        key, entry = read(CADENCE[kind])
        if not isinstance(entry, dict) or entry.get("drawn_by_code"):
            key, entry = read("custom")
        if not isinstance(entry, dict):
            return False
        p = entry.get("period") or {}
        if (not entry.get("composed") or entry.get("drawn_by_code") or p.get("key") != key
                or p.get("start") != str(start) or p.get("end") != str(end)
                or (entry.get("reader") or {}).get("group_id") != reader.group_id
                or p.get("no_data") or p.get("under_way")):
            return False
        rows = [f for f in p.get("measured", []) if f.get("current") is not None]
        if not rows or any(f["id"] not in checks for f in rows):
            return False
        blocks = entry.get("blocks", [])
        title = next((b.get("title") or b.get("text") for b in blocks if b.get("type") == "lead"), "")
        if not title:
            return False
        proposal = next((b.get("text") or b.get("title") for b in blocks if b.get("type") == "decision"), "")
        issues.append(dict(preset=p.get("preset"), period=kind, start=str(start), last_day=str(end - DAY), previous=peer,
                           headline=title[:180], proposal=(proposal or "")[:240],
                           exceptions=[i for i in entry.get("floor", []) if i in checks],
                           generated_at=entry.get("generated_at")))
        if not peer:
            covered += (end - start).days
        return True

    start = spec.start
    if period == "day":
        take("day", start - DAY, start, True)
    elif not spec.under_way:
        take(period, start - 7 * DAY if period == "week" else spec.previous_start, start, True)
    while period != "day" and start < spec.end:
        month_end = (start.replace(day=28) + 4 * DAY).replace(day=1)
        if period == "year" and start.day == 1 and month_end <= spec.end and take("month", start, month_end):
            start = month_end
        elif (period in ("month", "year") and start.weekday() == 0
              and start + 7 * DAY <= min(spec.end, month_end) and take("week", start, start + 7 * DAY)):
            start += 7 * DAY
        else:
            take("day", start, start + DAY)
            start += DAY
    # Bound model input, retaining prior commitments, repeated exceptions and recent reporting.
    ranked = sorted(reversed(issues), key=lambda x: (not x["previous"], not x["proposal"], -len(x["exceptions"])))
    recurring = Counter(i for issue in issues if not issue["previous"] for i in issue["exceptions"])
    return {"exceptions_by_issue_count": dict(recurring), "covered_days": covered, "days": (spec.end - spec.start).days,
            "available": len(issues), "issues": ranked[:16]}
