"""A Slack click selects one answer. Only a personal Collab session can import it."""
from __future__ import annotations

import json
import os
import re
import secrets
import time
from contextlib import nullcontext
from typing import Literal
from urllib.parse import urlencode
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from pramanyx.answer import collab
from pramanyx.db.history import get_investigation
from pramanyx.db.metric_snapshot import source_fingerprint
from pramanyx.identity import provisioning
from pramanyx.identity.store import get_link
from pramanyx.kernel.ledger import Ledger
from pramanyx.org.context import current_user_id
from pramanyx.rbac import Permission
from pramanyx.rbac.deps import require_permission
from pramanyx.record import buzz, collab_agents
from pramanyx.secretvault import decrypt_secret, encrypt_secret, is_encrypted
from pramanyx.security import delegation, oidc, sessions
from pramanyx.slackbots import trading, weekly
from pramanyx.workspace.context import current_workspace_id

CLICKS = "slack.collab.click.v1"
INCOMPLETE = "Incomplete result. Some requested data could not be included."
UNKNOWN_COVERAGE = "Coverage unknown. This saved reply doesn’t say whether all requested data was included."


class Click(BaseModel):
    model_config = ConfigDict(extra="forbid")
    team: str
    channel: str
    user: str
    ts: str
    value: str = Field(pattern=r"^[a-f0-9]{32}\.(weekly\.[a-f0-9]{32}\.[1-9][0-9]{0,8}|answer\.[a-f0-9-]{8,64})$")


class Offer(BaseModel):
    team: str
    channel: str
    user: str
    ts: str
    answer: str = Field(pattern=r"^[a-f0-9-]{8,64}$")


def require(ok):
    if not ok:
        raise HTTPException(403, "This private Slack answer is unavailable. Check your link and access.")


def continue_button(source, workspace):
    token = secrets.token_hex(16)
    base = os.environ.get("PRAMANYX_WEB_URL", "").rstrip("/") or "http://localhost:3000"
    params = urlencode(dict(view="channels", workspace_id=workspace, slack=token))
    return dict(type="button", action_id="collab_continue", style="primary",
                value=f"{token}.{source}", url=f"{base}/coworker?{params}",
                text={"type": "plain_text", "text": "Continue in Collab"})


def offer(bot_id, body):
    """Only offer a completed answer to the linked reader of its actual DM."""
    event = weekly.Event(action="refresh", **body.model_dump(exclude={"answer"}))
    ledger = Ledger.default()
    with weekly.authorized(event, bot_id, briefing=False) as (access, bot):
        _answer(body.answer, access)
        dest = weekly.slack(bot.bot_token, "conversations.open", users=event.user)
        require(dest["channel"]["id"] == event.channel)
        session = get_investigation(body.answer)["session_id"]
        thread = session.split(":")[-1]
        require(not thread or re.fullmatch(r"\d+\.\d+", thread))
        button = continue_button("answer." + body.answer, access["workspace"])
        key = button["value"].split(".")[0]
        sealed = encrypt_secret(json.dumps(dict(access=access, value=button["value"], at=time.time())))
        require(is_encrypted(sealed))
        # Reserve before adding a receipt. Duplicate events must not evict
        # the one delivered button from the bounded offer store.
        sent = source_fingerprint([access, body.answer])
        reservation = uuid4().hex
        if not ledger.kv_put_if_absent(CLICKS + ".sent", sent, reservation, max_entries=weekly.LIMIT):
            return {"ready": True}
        try:
            ledger.kv_put(CLICKS + ".offers", key, sealed, max_entries=weekly.LIMIT)
        except Exception:
            ledger.kv_delete_if(CLICKS + ".sent", sent, reservation)
            raise
        try:
            weekly.slack(bot.bot_token, "chat.postMessage", channel=event.channel,
                         **({"thread_ts": thread} if thread else {}),
                         text="Continue this answer privately in Pramanyx Collab",
                         blocks=[{"type": "actions", "elements": [button]}], unfurl_links=False)
        except weekly.SlackRefusal:
            # A definite rejection allows a retry. A timeout may have delivered.
            ledger.kv_delete_if(CLICKS + ".offers", key, sealed)
            ledger.kv_delete_if(CLICKS + ".sent", sent, reservation)
            raise
    return {"ready": True}


def _signed_access(event, bot_id):
    # The supervisor is an administrator. Never use its identity or policy as
    # the recipient's, or switch the request into the recipient's context.
    require(weekly.require_identity_enabled() and oidc.configured() and oidc.audience())
    who = get_link("slack", event.user)
    require(who and who != "anonymous" and who == who.strip().lower())
    access, bot, _ = weekly.linked_principal(event, bot_id, who)
    require(bot.owner == who)
    access["issuer"] = source_fingerprint([oidc.issuer(), oidc.audience(), sessions.session_identity_binding()])
    if provisioning.managed() or "PRAMANYX_DEPLOYMENT_ORG" in os.environ:
        try:
            access["membership"] = provisioning.job_membership(access["org"], who)
        except PermissionError:
            raise HTTPException(403, weekly.DENIED) from None
    return access


def _signed_reader(access, request, team):
    require(not delegation.presented(request) and current_user_id() == access["owner"]
            and team.who == "user:" + access["owner"] and team.org == access["org"]
            and current_workspace_id() == access["workspace"])
    return team.reader


def bind_signed_answer(bot_id, body: Offer, posted_ts, request, response):
    """Bind a completed DM turn at its signed source, before a simulated click.

    Internal only. The fixture supplies the DM message timestamp. There is no
    browser endpoint to mint this receipt and no signed Slack delivery here.
    """
    event = weekly.Event(action="refresh", **body.model_dump(exclude={"answer"}))
    access = _signed_access(event, bot_id)
    team = _personal_team(access["conn"], request, response)
    reader = _signed_reader(access, request, team)
    answer = _answer(body.answer, access, thread=event.ts)
    button = continue_button("answer." + body.answer, access["workspace"])
    signed = dict(reader=reader, answer=source_fingerprint(answer), thread=event.ts, posted=posted_ts)
    sealed = encrypt_secret(json.dumps(dict(access=access, value=button["value"], signed=signed, at=time.time())))
    require(is_encrypted(sealed))
    Ledger.default().kv_put(CLICKS + ".offers", button["value"].split(".")[0], sealed, max_entries=weekly.LIMIT)
    return button


def _answer(inv_id, access, *, thread=None):
    # Session ids are conversation-wide. Never substitute its latest turn.
    row = get_investigation(inv_id)
    require(row and row["status"] == "complete" and row["org_id"] == access["org"]
            and row["connection_id"] == access["conn"] and row["agent_id"] == access["agent"]
            and (row.get("session_id") or "").startswith("slack:" + access["channel"] + ":"))
    if "issuer" in access:
        # A historical Slack label cannot establish who ran a signed turn.
        stamp = (row.get("report") or {}).get("agent") or {}
        require(thread and row["session_id"] == f"slack:{access['channel']}:{thread}"
                and row["asked_by"] == access["owner"] and stamp.get("id") == access["agent"]
                and stamp.get("rev") == access["agent_rev"])
    else:
        require(row["asked_by"] in (access["owner"], "slack:" + access["user"].lower()))
    env = (row.get("report") or {}).get("envelope") or {}
    provenance = env.get("provenance") or {}
    require(not env.get("error") and row["question"] and (env.get("headline") or env.get("body"))
            and provenance.get("investigation_id", inv_id) in ("", inv_id, None))
    question = row["question"]
    text = "\n".join(dict.fromkeys(v for v in (env.get("headline"), env.get("body")) if v))
    require(not collab.declined(text))
    grid = env.get("grid")
    info = dict(source="Slack", at=row["completed_at"], question=question,
                chart=env.get("chart"), figures=env.get("figures") or [], run=inv_id)
    # A reviewed snapshot includes warnings. Preserve missing coverage without
    # forwarding the private gap narrative (which can name tables and questions).
    warnings = list(env.get("caveats") or [])
    gaps = env.get("gaps")
    if isinstance(gaps, str):
        info["coverage"] = "partial" if gaps.strip() else "no_gaps_reported"
    if str(gaps or "").strip() and INCOMPLETE not in warnings:
        warnings.insert(0, INCOMPLETE)
    answer = collab.compose(dict(text=env.get("headline") or text, details=env.get("body") or "",
                                grid=grid, warnings=warnings,
                                receipt=provenance.get("receipt_id"), origin=info,
                                sources=provenance.get("tables_used") or []),
                            guards=provenance.get("guard_receipts") or [])
    require(not answer.get("unverified"))
    return question, answer


def _briefing(event):
    saved = weekly.open_card(event.card, event.revision)
    settings, spec = saved["settings"], saved["chart"]
    scope = (f"{saved['start']} – {saved['end']} UTC vs {saved['prior']} – {saved['prior_end']}. "
             f"Acquisition channel {settings['channel'] or 'All'} · Country {settings['country'] or 'All'}")
    figures = [dict(label=k["label"], value=k["value"], note=k["change"]) for k in saved["kpis"]]
    question = f"Executive briefing · {scope}"
    answer = saved.get("answer")
    text = saved["insight"]
    if answer:
        text += f"\n{answer['question']} {answer['text']}"
    origin = dict(source="Slack briefing", at=saved["read_at"], revision=event.revision,
                  filters={k: settings[k] for k in ("channel", "country") if settings.get(k)},
                  period=[saved["start"], saved["end"]], comparison=[saved["prior"], saved["prior_end"]],
                  question=question, figures=figures, chart={"chart_type": spec["type"]},
                  breakdown=saved["breakdown"], drill=settings["drill"], focus=settings["metric"],
                  reads=saved.get("reads", []),
                  versions={k["label"]: saved["versions"][k["metric"]] for k in saved["kpis"]})
    return question, dict(text=text, origin=origin, grid=dict(columns=spec["columns"], rows=spec["rows"]),
                          warnings=saved["notes"])


def approve(bot_id, click):
    """Socket Mode attests the actual DM click. No browser request can grant itself a click."""
    token, kind, identifier, *revision = click.value.split(".")
    event = weekly.Event(action="refresh", **click.model_dump(exclude={"value"}),
                         **({"card": identifier, "revision": int(revision[0])} if revision else {}))
    ledger = Ledger.default()
    signed = None
    if weekly.require_identity_enabled():
        require(kind == "answer")
        access = _signed_access(event, bot_id)
        authority = nullcontext((access, None))
    else:
        authority = weekly.authorized(event, bot_id, briefing=kind == "weekly")
    with authority as (access, _):
        if event.card:
            card = ledger.kv_get(weekly.CARDS, identifier)
            require(card and card["ts"] == event.ts and card["access"] == access and card["expires"] > time.time())
            if card["revision"] != event.revision:
                raise HTTPException(409, "Open the latest Slack briefing.")
        else:
            receipt = ledger.kv_get(CLICKS + ".offers", token)
            require(is_encrypted(receipt))
            offer = json.loads(decrypt_secret(receipt) or "{}")
            require(offer.get("value") == click.value and offer.get("access") == access
                    and 0 <= time.time() - offer["at"] < weekly.TTL)
            if "issuer" in access:
                signed = offer.get("signed")
                require(signed and signed["posted"] == event.ts)
            else:
                _answer(identifier, access)
        sealed = encrypt_secret(json.dumps(dict(access=access, click=click.model_dump(), signed=signed, at=time.time())))
        require(is_encrypted(sealed))
        ledger.kv_put(CLICKS, token, sealed, max_entries=weekly.LIMIT)
    return {"ready": True}


def _personal_team(connection, request, response):
    from pramanyx.routers import record

    for permission in (Permission.RESOURCE_READ, Permission.RESOURCE_WRITE, Permission.ANALYSIS_RUN):
        require_permission(permission)(request)
    return record.channel_session(connection, request, response)[2]


def resume(token, request, response):
    ledger = Ledger.default()
    encrypted = ledger.kv_get(CLICKS, token)
    if not encrypted:
        raise HTTPException(425, "Waiting for Slack to confirm your click.")
    require(is_encrypted(encrypted))
    raw = decrypt_secret(encrypted)
    require(raw)
    grant = json.loads(raw)
    access, click = grant["access"], Click(**grant["click"])
    require(0 <= time.time() - grant["at"] < 300 and token == click.value.split(".")[0])
    signed = grant.get("signed")
    require(bool(signed) == weekly.require_identity_enabled())
    require(access["owner"] == weekly.person_now() and access["workspace"] == current_workspace_id())
    team = _personal_team(access["conn"], request, response)
    agent = next((a for a in collab_agents.directory(access["conn"]) if a["id"] == access["agent"]), None)
    require(agent and team.org == access["org"])
    room = collab_agents.AgentChat(team, agent)
    _, kind, identifier, *revision = click.value.split(".")
    event = weekly.Event(action="refresh", **click.model_dump(exclude={"value"}),
                         **({"card": identifier, "revision": int(revision[0])} if revision else {}))
    if signed:
        require(kind == "answer" and signed["posted"] == event.ts
                and _signed_reader(access, request, team) == signed["reader"]
                and _signed_access(event, access["bot"]) == access)
        answer = _answer(identifier, access, thread=signed["thread"])
        require(source_fingerprint(answer) == signed["answer"])
        authority = nullcontext()
    else:
        answer = None
        authority = weekly.authorized(event, access["bot"], access, briefing=kind == "weekly")
    with authority:
        key = "slack-" + source_fingerprint([room.reader, access["bot"], kind, identifier, revision])
        claim = (room.answer_scope(key), uuid4().hex)
        if not ledger.try_claim(*claim, lease_s=60):
            raise HTTPException(425, "Opening the private thread.")
        try:
            root = _import(room, key, claim, event, identifier, access, answer)
        finally:
            ledger.release_claim(*claim)
    return dict(connection=room.connection, channel=room.subject, root=root)


def _import(room, key, claim, event, identifier, access, checked_answer=None):
    ledger = room.ledger
    prefix = room._prefix("mission_post")
    prior = ledger.artifact_latest(prefix + key)
    if prior and ledger.artifact_latest(prefix + "answer-" + key):
        return prior["id"]
    question, answer = checked_answer or (_briefing(event) if event.card else _answer(identifier, access))
    if not ledger.artifact_latest(room._prefix("collab_started") + "dm"):
        room._write("collab_started", "dm", {}, room.subject, claim=claim)
    root = prior["id"] if prior else room._write("mission_post", key, dict(
        sender=room.who, channel="General", question=question, text=question,
        addressed=room.agent["id"], ask_connection=room.connection, slack_root=True), room.subject, claim=claim)
    answer["origin"].update(schema=access["schema"], connection=room.connection)
    if event.card and (definition_hash := access["metrics"]["revenue"].get(trading.DEFINITION_HASH_KEY)):
        answer["origin"]["revenue_digest"] = definition_hash
    room._write("mission_post", "answer-" + key, dict(
        **answer, sender="agent:" + room.agent["name"], channel="General", agent=room.agent["id"],
        answer_to=root, reply_to=root), room.subject, claim=claim)
    ledger.emit("slack.collab", dict(actor=room.who, root=root, source=answer["origin"]["source"]),
                conn_id=room.connection)
    buzz.changed(room.scope)
    return root


class Share(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    agent: str = Field(min_length=1, max_length=128)
    answer: str = Field(min_length=1, max_length=64)
    audience: str = Field(min_length=1, max_length=128)
    destination: str = Field(min_length=1, max_length=128)
    note: str = Field(min_length=1, max_length=500)
    mode: Literal["link", "snapshot"]
    confirm: str = Field(default="", pattern=r"^([a-f0-9]{64})?$")


def _snapshot(post):
    # Only the visible metrics and result cells. No prompts, SQL, private
    # follow-ups, provenance objects or arbitrary chart configuration.
    origin = post["origin"]
    grid = post.get("grid") or {}
    rows = grid.get("rows") or []
    figures = [{key: str(item[key]) for key in ("label", "value", "note") if item.get(key) is not None}
               for item in origin["figures"]]
    if not figures and not rows:
        raise HTTPException(422, "No figures available. Share a note and link instead.")
    if len(rows) > 100 or len(json.dumps(rows)) > 32768:
        raise HTTPException(422, "Too many cells to review here. Share a note and link instead.")
    extra = {}
    if origin.get("source") == "Slack briefing" and origin.get("filters") is not None:
        # Enable a separate, explicit team watch. Never transfer a private grant or thread ID.
        extra["monitor"] = dict(agent=post["agent"], schema=origin["schema"], filters=origin["filters"],
                                versions=origin.get("versions", {}), revenue_digest=origin.get("revenue_digest"))
    # An old import could lose the gap notice. Do not reopen a private run
    # or silently treat an empty warning list as proof of full coverage.
    warnings = list(post.get("warnings") or [])
    if origin.get("source") == "Slack" and INCOMPLETE not in warnings:
        if origin.get("coverage") == "partial":
            warnings.insert(0, INCOMPLETE)
        elif origin.get("coverage") != "no_gaps_reported" and UNKNOWN_COVERAGE not in warnings:
            warnings.insert(0, UNKNOWN_COVERAGE)
    return dict(at=origin["at"], figures=figures, columns=grid.get("columns") or [], rows=rows, **extra,
                revision=origin.get("revision"), versions=origin.get("versions", {}),
                period=origin.get("period"), comparison=origin.get("comparison"),
                scope=origin["question"] if origin.get("revision") else "",
                warnings=warnings)


def share(connection, body, request, response):
    """Recompute the exact preview against the current reader and room before committing."""
    team = _personal_team(connection, request, response)
    require(team.audience == body.audience)
    destination = next((c for c in team.discussion()["channels"] if c["id"] == body.destination), None)
    agent = next((a for a in collab_agents.directory(connection) if a["id"] == body.agent), None)
    require(destination and agent)
    room = collab_agents.AgentChat(team, agent)
    posts = {p["id"]: p for p in room.discussion()["posts"]}
    answer = posts.get(body.answer)
    require(answer and answer.get("agent") == body.agent
            and not answer.get("failed") and not answer.get("unverified"))
    root = posts.get(answer.get("answer_to"))
    if answer.get("method") == "breakdown":
        # A verified drill-down belongs to the same briefing. Only the new
        # grouped rows and reviewed scope go out, never the question or DM.
        require(root and root["sender"] == team.who and root.get("ask_connection") == connection
                and root.get("reply_to") == answer.get("reply_to"))
        original = posts.get((root.get("point") or {}).get("source"))
        require(original and original.get("agent") == body.agent and not original.get("unverified")
                and not original.get("failed") and (original.get("origin") or {}).get("source") == "Slack briefing"
                and original.get("reply_to") == original.get("answer_to") == answer.get("reply_to"))
        root = posts.get(original["answer_to"])
        answer = {**answer, "origin": {**original["origin"], "figures": [], "at": answer["at"]}}
    require(answer.get("origin"))
    require(root and root.get("slack_root") and root["sender"] == team.who
            and root["id"] == answer.get("reply_to") and root.get("ask_connection") == connection)
    if body.mode == "link":
        params = urlencode(dict(view="channels", workspace_id=current_workspace_id(), conn=connection,
                                missionChannel=room.subject, missionMessage=room.subject + "." + root["id"]))
        content = dict(link="/coworker?" + params)
    else:
        content = dict(snapshot=_snapshot(answer))
    post = dict(channel=destination["name"], sender=team.who, text=body.note, shared=content)
    fingerprint = source_fingerprint([team.audience, body.answer, body.destination, post])
    if not body.confirm:
        return dict(preview=post, digest=fingerprint)
    if fingerprint != body.confirm:
        raise HTTPException(409, "The preview changed. Review it again.")
    key = "share-" + fingerprint
    claim = (team.answer_scope(key), uuid4().hex)
    if not team.ledger.try_claim(*claim, lease_s=30):
        raise HTTPException(409, "Sharing in progress. Check the channel.")
    try:
        existing = team.ledger.artifact_latest(team._prefix("mission_post") + key)
        if existing:
            return dict(id=existing["id"])
        message = team._write("mission_post", key, post, team.subject, claim=claim)
        team.ledger.emit("collab.shared", dict(actor=team.who, mode=body.mode, post=message), conn_id=connection)
        buzz.changed(team.scope)
        return dict(id=message)
    finally:
        team.ledger.release_claim(*claim)
