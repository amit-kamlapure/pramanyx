"""Opt-in Collab watches and human decisions on the Business Fabric journal."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator

from pramanyx.db.metric_snapshot import source_fingerprint
from pramanyx.pipeline import fabric, fabric_refresh, runner
from pramanyx.record import buzz, collab_agents
from pramanyx.secretvault import encrypt_secret, is_encrypted
from pramanyx.security.authz import get_principal
from pramanyx.slackbots import trading
from pramanyx.slackbots.trading import DEFINITION_HASH_KEY

TOKEN = "collab-daily"
DAY = timedelta(days=1)
UTC = timezone.utc
_DELIVERY_LEASE_SECONDS = 30


class Thread(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    audience: str = Field(min_length=1, max_length=128)
    source: str = Field(min_length=1, max_length=64)
    agent: str = Field(min_length=1, max_length=128)
    team: bool = False


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    metric: Literal[trading.AMOUNT_METRIC, trading.CONVERSION_METRIC]
    direction: Literal["rise", "fall", "either"]
    percent: FiniteFloat = Field(gt=0, le=100000)
    quiet_from: int | None = Field(None, ge=0, le=23)
    quiet_until: int | None = Field(None, ge=0, le=23)

    @model_validator(mode="after")
    def quiet(self):
        if ((self.quiet_from is None) != (self.quiet_until is None)
                or self.quiet_from is not None and self.quiet_from == self.quiet_until):
            raise ValueError("Choose two different hours.")
        return self


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    decision: str = Field(min_length=1, max_length=500)
    due: date
    goal: Literal["at least", "at most"]
    target: FiniteFloat


class WatchChange(Thread):
    action: Literal["open", "preview", "start", "check", "stop", "propose", "approve", "decline", "review", "close",
                    "acknowledge", "correct", "offer_handoff", "accept_handoff", "cancel_handoff"]
    revision: int = Field(ge=0)
    rule: Rule | None = None
    proposal: Proposal | None = None
    preview: str = Field(default="", max_length=64)
    incident_id: str = Field(default="", max_length=64)
    correction: str = Field(default="", max_length=500)
    recipient: str = Field(default="", max_length=260)
    offer_revision: int | None = Field(default=None, gt=0, strict=True)
    confirmed: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def fields_match(self):
        if ((self.action in {"preview", "start"}) != bool(self.rule)
                or (self.action == "propose") != bool(self.proposal)
                or (self.action == "start") != bool(self.preview)
                or (self.action in {"acknowledge", "correct"}) != bool(self.incident_id)
                or (self.action == "correct") != bool(self.correction)
                or (self.action == "offer_handoff") != bool(self.recipient)
                or (self.action in {"accept_handoff", "cancel_handoff"}) != (self.offer_revision is not None)
                or (self.action in {"offer_handoff", "accept_handoff"}) != self.confirmed):
            raise ValueError("Check the details of this action.")
        return self


def require(ok, message="This investigation is unavailable.", status=409):
    if not ok:
        raise HTTPException(status, message)


def locate(connection, thread, request):
    """Re-derive the exact visible source, agent and destination on every read and write."""
    from pramanyx.routers import record
    from pramanyx.routers.fabric import review_session

    person = review_session(request, Response())
    team = record.channel_session(connection, request, Response())[2]
    if thread.team and team.shared_policy:
        # Background reads have no request-bound catalog reader.
        principal = get_principal(request)
        require(principal and team.who == "user:" + principal.user_id, status=403)
        try:
            fabric_refresh.require_reader(principal, connection)
        except Exception as exc:
            raise HTTPException(403, "Cannot verify current team watch access.") from exc
    agent = next((a for a in collab_agents.directory(connection) if a["id"] == thread.agent and a.get("bound")), None)
    require(agent)
    room = team if thread.team else collab_agents.AgentChat(team, agent)
    require(room.audience == thread.audience)
    posts = {p["id"]: p for p in room.discussion()["posts"]}
    source = posts.get(thread.source)
    require(source and not source.get("unverified") and not source.get("failed"))
    if thread.team:
        root = source
        meta = (source.get("shared") or {}).get("snapshot", {}).get("monitor")
        require(meta and meta["agent"] == agent["id"] and not root.get("reply_to"))
    else:
        meta = source.get("origin") or {}
        root = posts.get(source.get("answer_to"))
        require(meta.get("source") == "Slack briefing" and meta.get("connection") == connection
                and source.get("agent") == thread.agent and root and root.get("slack_root")
                and root["id"] == source["reply_to"] and root["sender"] == room.who
                and root["ask_connection"] == connection)
    owner = source_fingerprint(["collab-watch", room.scope])
    key = source_fingerprint([owner, source["id"]])
    return room, root, meta, agent, person, owner, key


def binding(meta, agent, rule):
    filters = meta.get("filters")
    if filters is None and meta.get("question", "").endswith("Acquisition channel All · Country All"):
        filters = {}
    require(isinstance(filters, dict) and set(filters) <= set(trading.DIMENSIONS),
            "Reopen a fresh briefing to verify the filters.")
    label = trading.LABELS[rule.metric]
    version = meta.get("versions", {}).get(label)
    require(version is not None, "This metric was not in the briefing.")
    return {
        "metric": rule.metric, "schema": meta["schema"], "filters": filters, "version": version,
        DEFINITION_HASH_KEY: meta.get("revenue_digest") if rule.metric == trading.AMOUNT_METRIC else None,
        "agent": agent["id"], "agent_revision": agent["revision"],
    }


def read_days(connection, scope, end, count=2):
    from pramanyx.custom_agents.context import activate_agent, release_agent
    from pramanyx.custom_agents.store import get_agent

    agent = get_agent(scope["agent"])
    schema, name = scope["schema"], scope["metric"]
    require(agent and agent.enabled and agent.connection_id == connection and schema
            and agent.schema_scope == schema and agent.config_rev == scope["agent_revision"])
    token = activate_agent(agent)
    try:
        metric = trading.definitions(connection, schema)[name]
        require(metric["version"] == scope["version"] and
                (not scope[DEFINITION_HASH_KEY] or metric[DEFINITION_HASH_KEY] == scope[DEFINITION_HASH_KEY]),
                "The metric changed. Reopen a current briefing.")
        start = end - DAY * (count - 1)
        data = trading.read(connection, schema, name, (start, end + DAY), scope["filters"], [], True)
        require(trading.definitions(connection, schema)[name] == metric, "Metric changed during the read.")
        values = trading._values(data["rows"], name, daily=True)
        days = [start + DAY * i for i in range(count)]
        require(set(values) == set(days), "Missing a complete daily reading. Check the source and try again.", 503)
        return {
            "days": [d.isoformat() for d in days], "values": [str(values[d]) for d in days],
            "notes": data["notes"], DEFINITION_HASH_KEY: metric[DEFINITION_HASH_KEY],
            "metric": name, "version": metric["version"],
        }
    except (KeyError, ValueError, ArithmeticError):
        raise HTTPException(409, "Could not verify the approved daily measure.") from None
    finally:
        release_agent(token)


def evaluate(rule, data):
    old, new = map(Decimal, data["values"])
    change = (new - old) * 100 / abs(old) if old else None
    threshold = Decimal(str(rule.percent))
    crossed = change is not None and {"rise": change >= threshold, "fall": change <= -threshold,
                                       "either": abs(change) >= threshold}[rule.direction]
    return dict(**data, change=str(change) if change is not None else None, crossed=crossed)


def resume_at(rule, now):
    start, stop = rule.quiet_from, rule.quiet_until
    if start is None or (now.hour - start) % 24 >= (stop - start) % 24:
        return now
    return now.replace(hour=stop, minute=0, second=0, microsecond=0) + (DAY if stop <= now.hour else timedelta())


def _quiet_until(rule):
    now = datetime.now(UTC)
    end = resume_at(rule, now)
    return end if end != now else None


def _defer(claim, end):
    # Waiting for quiet hours or a lease is neither success nor failure. Completed readings and
    # delivery receipts survive. Resume the same attempt with its error intact.
    with fabric.journal() as db:
        db.execute(f"UPDATE fabric_refresh SET due=?, tries=? WHERE {fabric_refresh._CLAIM}",
                   (end.timestamp(), claim[-2] - 1, *claim))


def amount(metric, value):
    n = Decimal(value)
    return f"${n:,.2f}" if metric == trading.AMOUNT_METRIC else f"{n:,.2f}%"


def latest(events, *kinds):
    return next((e for e in reversed(events) if e["kind"] in kinds), None)


def _opening_revision(events):
    """Recover the opening even from journals that predate incident IDs."""
    opened = None
    for prior in reversed(events):
        if prior["kind"] not in ("Watch started", "Checked"):
            continue
        if prior["reading"]["change"] is not None:
            if not prior["reading"]["crossed"]:
                break
            if prior.get("incident"):
                return prior["incident"]["opened_revision"]
            opened = prior["revision"]
        if prior["kind"] == "Watch started":
            break
    return opened


def _record(db, owner, key, events, event, actor):
    """Record recovery on the reading itself, independently of any human decision."""
    if event["kind"] in ("Watch started", "Checked") and event["reading"]["change"] is not None:
        opened = _opening_revision(events) if event["kind"] == "Checked" else None
        crossed = event["reading"]["crossed"]
        if crossed or opened is not None:
            transition = "opened" if opened is None else "continued" if crossed else "recovered"
            first = opened or len(events) + 1
            incident = dict(id=source_fingerprint([key, first]), opened_revision=first, transition=transition)
            event = dict(event, incident=incident)
    return fabric.insert(db, owner, key, events, event, actor)


def _latest_incident(current):
    """Point into the visible timeline. A retry or unknown change carries no verdict."""
    last = next((e for e in reversed(current) if e.get("incident")), None)
    if not last:
        return None
    mark = last["incident"]
    opened = mark["opened_revision"]
    # The opening can predate incident IDs. Check only actual threshold readings,
    # never proposal baselines or follow-up measurements.
    breach = next((e for e in reversed(current)
                   if e["revision"] >= opened and e["kind"] in ("Watch started", "Checked")
                   and e["reading"]["crossed"]), None)
    if not breach:
        return None
    incident = dict(id=mark["id"], opened_revision=opened, last_breach_revision=breach["revision"],
                    recovered_revision=last["revision"] if mark["transition"] == "recovered" else None)
    for event in current:
        if event.get("incident_id") == mark["id"]:
            if event["kind"] == "Acknowledged":
                incident["acknowledged_revision"] = event["revision"]
            elif event["kind"] == "Correction recorded":
                incident["correction_revision"] = event["revision"]
    return incident


def project(events):
    head = latest(events, "Watch started")
    if not head:
        return {}
    current = events[head["revision"] - 1:]
    accepted = latest(current, "Handoff accepted")
    offer = latest(current, "Handoff offered", "Handoff cancelled", "Handoff accepted", "Stopped")
    proposed = latest(current, "Proposed")
    state = latest(current, "Proposed", "Approved", "Declined", "Measured", "Closed")
    return dict(head=head, reading=latest(current, "Checked", "Watch started")["reading"],
                owner=(accepted or head)["actor"], generation=(accepted or head)["revision"],
                offer=offer if offer and offer["kind"] == "Handoff offered" else None,
                proposal=proposed, stage=state["kind"] if state else "", outcome=latest(current, "Measured"),
                stopped=bool(latest(current, "Stopped")), incident=_latest_incident(current))


def next_event(events, body, now):
    state = project(events)
    stage = state["stage"]
    if body.action in ("acknowledge", "correct"):
        incident = state["incident"]
        require(not state["stopped"] and incident and incident["id"] == body.incident_id
                and not incident["recovered_revision"], "Reopen the current incident.")
        evidence = dict(incident_id=incident["id"], opened_revision=incident["opened_revision"],
                        breach_revision=incident["last_breach_revision"])
        if body.action == "acknowledge":
            require(not incident.get("acknowledged_revision"), "This incident was already acknowledged.")
            return dict(kind="Acknowledged", **evidence)
        return dict(kind="Correction recorded", correction=body.correction, **evidence)
    if body.action == "propose":
        require(not state["stopped"], "Start a new watch first.")
        require(stage not in ("Proposed", "Approved"), "Finish the open decision first.")
        p = body.proposal
        require(now.date() <= p.due <= now.date() + DAY * 365, "Choose a review day within the next year.")
        if state["reading"]["metric"] != trading.AMOUNT_METRIC:
            require(0 <= p.target <= 100, "Use a conversion target from 0 to 100%.")
        else:
            require(round(p.target, 2) == p.target, "Enter a dollar target to the nearest cent.")
        return dict(kind="Proposed", **p.model_dump(mode="json"), baseline=state["reading"])
    if body.action in ("approve", "decline"):
        require(stage == "Proposed", "This proposal has already been considered.")
        p = state["proposal"]
        if body.action == "approve":
            require(date.fromisoformat(p["due"]) >= now.date(), "Decline the expired proposal and set a new date.")
        return dict(kind="Approved" if body.action == "approve" else "Declined", proposal=p["revision"])
    if body.action == "stop":
        require(not state["stopped"])
        return dict(kind="Stopped")
    if body.action == "close":
        require(stage in ("Approved", "Proposed"))
        return dict(kind="Closed", proposal=state["proposal"]["revision"])
    raise HTTPException(422, "Choose a decision action.")



def measure(connection, state, today):
    """Only a closed due day may settle a decision. Early checks remain progress."""
    proposal = state["proposal"]
    due = date.fromisoformat(proposal["due"])
    day = min(due, today - DAY)
    data = read_days(connection, state["head"]["binding"], day, 1)
    target, actual = Decimal(str(proposal["target"])), Decimal(data["values"][0])
    if data["metric"] == trading.AMOUNT_METRIC:
        actual = round(actual, 2)
    met = actual >= target if proposal["goal"] == "at least" else actual <= target
    return dict(kind="Measured" if day == due else "Progress", proposal=proposal["revision"],
                reading=data, met=met if day == due else None)


def notice(event):
    reading = event["reading"]
    name = trading.LABELS[reading["metric"]]
    actual = amount(reading["metric"], reading["values"][-1])
    day = reading["days"][-1]
    if event["kind"] == "Measured":
        verdict = "met" if event["met"] else "missed"
        return f"Review · {name} {actual} on {day} UTC. Target {verdict}. This does not establish cause."
    before = amount(reading["metric"], reading["values"][0])
    return (f"{name} moved {Decimal(reading['change']):+.2f}% to {actual} on {day} UTC "
            f"from {before} the day before.")


def _outbox(root_id, events, generation):
    """Only send current alerts. Check all equivalent historical receipt keys."""
    keys, current = {}, {}
    for event in events:
        kind = event["kind"]
        if kind == "Measured":
            identity = ["outcome", event["proposal"]]
            distinct = tuple(identity)
        elif kind in ("Watch started", "Checked") and event["reading"]["crossed"]:
            data = event["reading"]
            definition_hash = data[DEFINITION_HASH_KEY]
            identity = [data["days"], data["metric"], data["values"], definition_hash]
            # Compare exact decimals, while retaining the original spelling in the ledger key.
            distinct = (tuple(data["days"]), data["metric"], tuple(map(Decimal, data["values"])), definition_hash)
        else:
            continue
        key = "watch-" + source_fingerprint([root_id, identity])
        keys.setdefault(distinct, set()).add(key)
        if event["revision"] >= generation:
            current.setdefault(distinct, (key, event))
    for distinct, (key, event) in current.items():
        yield key, event, keys[distinct]


def deliver(room, root, events):
    """Return the resume time if quiet hours or an existing lease block the outbox."""
    head = latest(events, "Watch started")
    rule = Rule(**head["rule"])
    prefix = room._prefix("mission_post")
    for key, event, receipts in _outbox(root["id"], events, head["revision"]):
        if any(room.ledger.artifact_latest(prefix + receipt) for receipt in receipts):
            continue
        if end := _quiet_until(rule):
            return end
        claim = (room.answer_scope(key), uuid4().hex)
        if not room.ledger.try_claim(*claim, lease_s=_DELIVERY_LEASE_SECONDS):
            # A crash releases the worker lock but leaves this separate lease.
            # Both normal retries would arrive before it expires. Wait past the
            # strict expiry boundary without spending an attempt or stealing it.
            retry = datetime.now(UTC) + timedelta(seconds=_DELIVERY_LEASE_SECONDS + 1)
            return resume_at(rule, retry)
        try:
            if not room.ledger.artifact_latest(prefix + key):
                if end := _quiet_until(rule):
                    return end
                room._write("mission_post", key, dict(
                    sender="agent:" + head["analyst"], channel=root["channel"], reply_to=root["id"],
                    text=notice(event), watch_event=event["revision"], watch_source=head["source"],
                    watch_incident=event.get("incident", {}).get("id"),
                    watch_agent=head["binding"]["agent"], warnings=event["reading"]["notes"]), room.subject, claim=claim)
                buzz.changed(room.scope)
        finally:
            room.ledger.release_claim(*claim)


def check_access(connection, thread, request, original):
    current = locate(connection, thread, request)
    require(current[4:] == original[4:] and current[3] == original[3] and current[2] == original[2]
            and current[0].who == original[0].who, "Access changed during the check.")
    return current


def view(loc, events, request, team):
    room, _, _, _, _, owner, key = loc
    state = project(events)
    status = fabric_refresh.status(owner, key).get(TOKEN, {})
    if state and status.get("enabled") and status.get("error"):
        expected = str(datetime.now(UTC).date() - DAY)
        if state["reading"]["days"][-1] < expected:
            status["delayed_day"] = expected
    controller = state.get("owner", room.who)
    principal = get_principal(request)
    offer = state.get("offer")
    handoff = None
    if team and status.get("enabled") and principal and not principal.profile_groups:
        handoff = dict(recipient=offer["recipient"] if offer else None,
                       offer_revision=offer["revision"] if offer else None,
                       can_accept=bool(offer and offer["recipient"] == room.who))
    return dict(revision=len(events), available=fabric_refresh.available(), status=status,
                mine=controller == room.who, owner=controller, handoff=handoff,
                stage=state.get("stage", ""), incident=state.get("incident"), timeline=events)


def start(loc, request, body, events, now):
    room, root, meta, agent, person, owner, key = loc
    rule = body.rule
    state = project(events)
    require(not state or not fabric_refresh.status(owner, key).get(TOKEN, {}).get("enabled"),
            "A watch is already running.")
    require(not state or state["stage"] not in ("Approved", "Proposed"), "Resolve the current decision first.")
    scope = binding(meta, agent, rule)
    data = read_days(room.connection, scope, now.date() - DAY)
    scope[DEFINITION_HASH_KEY] = data[DEFINITION_HASH_KEY]
    reading = evaluate(rule, data)
    event = dict(kind="Watch started", source=body.source, root=root["id"], analyst=agent["name"],
                 binding=scope, rule=rule.model_dump(), reading=reading)
    fingerprint = source_fingerprint([owner, key, person, body.revision, event])
    check_access(room.connection, body, request, loc)
    if body.action == "preview":
        return dict(preview=fingerprint, reading=reading, analyst=agent["name"], filters=scope["filters"])
    require(fingerprint == body.preview, "The reading or rule changed. Preview it again.")
    require(fabric_refresh.available(), "The background scheduler is offline.", 503)
    principal = get_principal(request)
    require(not principal or not principal.profile_groups, "Session-only permissions cannot run in the background.", 403)
    auth = runner.authority(room.connection)
    generation = len(events) + 1
    config = encrypt_secret(json.dumps(dict(grant=[owner, key, TOKEN, generation], auth=auth, person=person,
                                             thread=body.model_dump(include=set(Thread.model_fields)))))
    require(is_encrypted(config), "Cannot seal the watch.", 503)
    with fabric.journal() as db:
        updated = _record(db, owner, key, events, event, room.who)
        db.execute("""INSERT INTO fabric_refresh(owner,object_id,token,generation,config,due)
                      VALUES (?,?,?,?,?,?) ON CONFLICT(owner,object_id,token) DO UPDATE SET
                      generation=excluded.generation, config=excluded.config, due=excluded.due,
                      tries=0, checked=NULL, succeeded=NULL, repeats=0, error=''""",
                   (owner, key, TOKEN, generation, config, resume_at(rule, now).timestamp()))
    return view(loc, updated, request, body.team)


def operate(connection_id: str, body: WatchChange, request: Request, response: Response):
    from pramanyx.record import collab_watch_handoff

    response.headers["Cache-Control"] = "private, no-store"
    loc = locate(connection_id, body, request)
    room, _, _, _, _, owner, key = loc
    if body.action == "open":
        return view(loc, fabric.history(owner, key), request, body.team)
    with runner.exclusive(owner, "fabric:" + key) as acquired:
        require(acquired, "A check is running. Reopen the watch in a moment.")
        events = fabric.history(owner, key)
        require(len(events) == body.revision, "Decision changed. Reopen before continuing.")
        state = project(events)
        if body.action in ("offer_handoff", "accept_handoff", "cancel_handoff"):
            require(state and not state["stopped"], "Choose an active channel watch.")
            updated = collab_watch_handoff.change(loc, request, body, events, state)
            return view(loc, updated, request, body.team)
        require(not events or state["owner"] == room.who, "Only the watch owner can change this review.", 403)
        signed_control = bool(state and (state["generation"] != state["head"]["revision"]
                              or (body.action in ("acknowledge", "correct") and get_principal(request))))
        if signed_control:
            collab_watch_handoff.require_controller(room, request)
        now = datetime.now(UTC)
        if body.action in ("preview", "start"):
            return start(loc, request, body, events, now)
        require(events)
        if body.action in ("review", "check", "approve"):
            require(state["head"]["binding"]["agent_revision"] == loc[3]["revision"],
                    "The analyst changed. Restart the watch with a fresh preview.")
        if body.action == "review":
            require(state["stage"] == "Approved", "Approve a proposal before measuring it.")
            event = measure(connection_id, state, now.date())
        elif body.action == "check":
            require(not state["stopped"])
            scope = state["head"]["binding"]
            reading = evaluate(Rule(**state["head"]["rule"]), read_days(connection_id, scope, now.date() - DAY))
            event = dict(kind="Checked", reading=reading)
        else:
            if body.action in ("propose", "acknowledge", "correct"):
                require(fabric_refresh.status(owner, key).get(TOKEN, {}).get("enabled"), "Start a new watch first.")
            event = next_event(events, body, now)
        check_access(connection_id, body, request, loc)
        with fabric.journal() as db:
            updated = _record(db, owner, key, events, event, room.who)
            if signed_control:
                collab_watch_handoff.require_controller(room, request)
            if body.action == "stop":
                db.execute("""UPDATE fabric_refresh SET due=NULL, config='', error=''
                              WHERE owner=? AND object_id=? AND token=?""", (owner, key, TOKEN))
            elif event["kind"] in ("Measured", "Checked"):
                due = resume_at(Rule(**state["head"]["rule"]), now).timestamp()
                db.execute("""UPDATE fabric_refresh SET due=? WHERE owner=? AND object_id=? AND token=? AND due>?""",
                           (due, owner, key, TOKEN, due))
        if body.action not in ("acknowledge", "correct"):
            buzz.changed(room.scope)
        return view(loc, updated, request, body.team)


def dispatch(claim, config):
    """Called under the Fabric scheduler's cross-process lock and retry lease."""
    owner, key, _, generation, attempt, _ = claim
    thread = Thread(**config["thread"])
    auth = config["auth"]
    connection = auth["conn_id"]
    with runner._acting(auth) as principal:
        request = Request({"type": "http", "headers": [], "state": {"principal": principal}})
        loc = locate(connection, thread, request)
        room, root, _, agent, person = loc[:5]
        require((person, owner, key) == (config["person"], *loc[5:]))
        events = fabric.history(owner, key)
        state = project(events)
        head = state["head"]
        scope = head["binding"]
        require(state["generation"] == generation and room.who == state["owner"] and not state["stopped"]
                and agent["revision"] == scope["agent_revision"] and fabric_refresh.active(claim))
        if generation != head["revision"]:
            from pramanyx.record.collab_watch_handoff import member_access
            member_access(auth, principal)
        rule = Rule(**head["rule"])
        # Flush any previously committed notifications even if today's source is unavailable.
        if end := _quiet_until(rule) or deliver(room, root, events):
            return _defer(claim, end)
        pending = []
        now = datetime.now(UTC)
        if state["reading"]["days"][-1] < str(now.date() - DAY):
            if end := _quiet_until(rule):
                return _defer(claim, end)
            data = read_days(connection, scope, now.date() - DAY)
            pending.append(dict(kind="Checked", reading=evaluate(rule, data), automatic=True))
        review_deferred = None
        if state["stage"] == "Approved" and state["proposal"]["due"] < str(now.date()):
            review_deferred = _quiet_until(rule)
            if not review_deferred:
                pending.append(dict(**measure(connection, state, now.date()), automatic=True))
        check_access(connection, thread, request, loc)
        require(fabric_refresh.active(claim))
        if generation != head["revision"]:
            member_access(auth, principal)
        with fabric.journal() as db:
            for event in pending:
                events = _record(db, owner, key, events, dict(event, generation=generation, attempt=attempt),
                                 room.who)
        # A read already in flight can finish in quiet hours. Save its evidence
        # above, but never mark an outstanding review or notice as completed.
        if review_deferred:
            return _defer(claim, review_deferred)
        if pending and (end := deliver(room, root, events)):
            return _defer(claim, end)
        now = datetime.now(UTC)
        due = resume_at(rule, now)
        if due == now:
            due = resume_at(rule, (now + DAY).replace(hour=1, minute=0, second=0, microsecond=0))
        with fabric.journal() as db:
            updated = db.execute(f"""UPDATE fabric_refresh SET due=?, tries=0, checked=?, succeeded=?, error=''
                                    WHERE {fabric_refresh._CLAIM}""",
                                 (due.timestamp(), now.isoformat(), now.isoformat(), *claim))
            if updated.rowcount == 1 and attempt > 1 and not pending:
                # An outbox replay can finish without taking another reading.
                fabric.insert(db, owner, key, events, dict(kind="Retry completed", automatic=True,
                              generation=generation, attempt=attempt), room.who)
