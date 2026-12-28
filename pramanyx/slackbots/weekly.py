"""Private weekly cards. Socket Mode authenticates the event, never its data access."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from datetime import date, datetime, timezone
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from pramanyx.custom_agents.context import activate_agent, release_agent
from pramanyx.custom_agents.store import get_agent
from pramanyx.db.connection import result_cache_tenancy
from pramanyx.db.history import person_now
from pramanyx.db.registry import get_connection_org
from pramanyx.govern.outbound import external_call
from pramanyx.identity.store import links_for_user
from pramanyx.kernel.ledger import Ledger
from pramanyx.org.context import current_org_id
from pramanyx.secretvault import decrypt_secret, encrypt_secret
from pramanyx.security.authz import local_operator, require_identity_enabled
from pramanyx.slackbots import store, trading
from pramanyx.workspace.context import current_workspace_id, workspace_scope
from pramanyx.workspace.store import default_workspace_id, get_workspace

log = logging.getLogger(__name__)
CARDS = "slack.weekly.v1"
TTL = 7 * 86400
LEASE = 300
LIMIT = 1000
DENIED = "This private briefing is unavailable. Check your Slack link and metric access."


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["start", "refresh", "previous", "date", "begin", "range", "compare", "channel",
                    "country", "metric", "drill", "ask", "reset", "explore"]
    value: str = Field(default="", max_length=64)
    team: str = Field(pattern=r"^T[A-Z0-9]{3,30}$")
    user: str = Field(pattern=r"^[UW][A-Z0-9]{3,30}$")
    channel: str = Field(pattern=r"^D[A-Z0-9]{3,30}$")
    ts: str = Field(pattern=r"^[0-9]{9,14}\.[0-9]{1,9}$")
    card: str = Field(default="", pattern=r"^[a-f0-9]{32}$")
    revision: int = Field(default=0, ge=0)
    selected: date | None = None


def require(ok):
    if not ok:
        raise HTTPException(403, DENIED)


def principal(event, bot_id):
    # A runtime credential is not a delegated enterprise session. Only the linked
    # operator of a single-user install can use this first private surface.
    who = person_now()
    require(not require_identity_enabled() and who and who == local_operator().lower())
    return linked_principal(event, bot_id, who)


def linked_principal(event, bot_id, who):
    """Recheck a known reader's link and installation. This grants no authority to act as them."""
    link = next((r for r in links_for_user(who)
                 if r["provider"] == "slack" and r["external_id"] == event.user), None)
    require(link)
    bot = store.get_bot_decrypted(bot_id)
    require(bot and bot.enabled and bot.bot_token and bot.team_id == event.team
            and bot.bot_user_id and (not bot.owner or bot.owner == who))
    org = current_org_id()
    require(bot.connection_id and get_connection_org(bot.connection_id) == org)
    agent = get_agent(bot.agent_id) if bot.agent_id else None
    require(agent and agent.enabled and agent.connection_id == bot.connection_id and agent.schema_scope)
    require(not bot.workspace_id or not agent.workspace_id or bot.workspace_id == agent.workspace_id)
    workspace = bot.workspace_id or agent.workspace_id or default_workspace_id()
    scope = get_workspace(workspace)
    require(scope and bot.connection_id in scope.connection_ids)
    access = dict(org=org, workspace=workspace, agent=agent.id, agent_rev=agent.config_rev, schema=agent.schema_scope,
                  conn=bot.connection_id, bot=bot_id, installation=bot.bot_user_id,
                  team=event.team, user=event.user, channel=event.channel, owner=who, linked=link["linked_at"])
    return access, bot, agent


@contextmanager
def authorized(event, bot_id, expected=None, *, briefing=True):
    access, bot, agent = principal(event, bot_id)
    with workspace_scope(access["workspace"]):
        activation = activate_agent(agent)
        try:
            access["policy"] = result_cache_tenancy()
            if briefing:
                access["metrics"] = trading.definitions(access["conn"], access["schema"])
            if expected is not None:
                require(access == expected)
            yield access, bot
        finally:
            release_agent(activation)


class SlackRefusal(Exception):
    pass


def slack(token, method, **body):
    request = urllib.request.Request("https://slack.com/api/" + method,
                                     data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json; charset=utf-8",
                                              "Authorization": "Bearer " + token})
    for attempt in range(2):
        try:
            with external_call("slack", method):
                with urllib.request.urlopen(request, timeout=15) as response:
                    reply = json.load(response)
            if not reply.get("ok"):
                raise SlackRefusal(reply.get("error", "unknown"))
            return reply
        except urllib.error.HTTPError as exc:
            if exc.code != 429 or attempt:
                raise
            delay = int(exc.headers.get("Retry-After", "1"))
            if not 1 <= delay <= 20:
                raise
            time.sleep(delay)


def _audit(ledger, card, state, result):
    ledger.emit("slack.weekly", {"card": card, "revision": state["revision"], "outcome": result,
                                "actor": state["access"]["owner"], "end": state["end"]},
                conn_id=state["access"]["conn"])


def _claim(ledger, bot_id, event, access):
    today = datetime.now(timezone.utc).date()
    now = time.time()
    if event.action == "start":
        require(not event.card and not event.revision)
        end = trading.period_end(event.selected, today)
        card = secrets.token_hex(16)
        key = ".".join((access["org"], bot_id, event.team, event.channel, event.ts))
        if not ledger.kv_put_if_absent(CARDS + ".starts", key, card, max_entries=LIMIT):
            return None
        old = dict(access=access, revision=0, ts="", end=str(end), expires=now + TTL)
        working = dict(old, busy=now + LEASE)
        if not ledger.kv_put_if_absent(CARDS, card, working, max_entries=LIMIT):
            return None
    else:
        card = event.card
        old = ledger.kv_get(CARDS, card)
        require(old and old["access"] == access and old["ts"] == event.ts and old["expires"] > now)
        if event.revision != old["revision"] or old.get("busy", 0) > now:
            return None
        end = date.fromisoformat(old["end"])
        working = dict(old, busy=now + LEASE)
        if not ledger.kv_replace_if(CARDS, card, old, working):
            return None
    return card, old, working, end


def run(bot_id, event):
    ledger = Ledger.default()
    with authorized(event, bot_id) as (access, bot):
        claim = _claim(ledger, bot_id, event, access)
        if not claim:
            return
        card, old, working, end = claim
        try:
            # Resolve the actual 1:1 DM from the installation, even for a signed event.
            channel = slack(bot.bot_token, "conversations.open", users=event.user)["channel"]["id"]
            require(channel == event.channel)
            start = time.monotonic()
            previous = json.loads(decrypt_secret(old["snapshot"])) if old.get("snapshot") else None
            settings = trading.DEFAULT.copy()
            if event.action == "reset":
                end = trading.period_end(None, datetime.now(timezone.utc).date())
            elif previous:
                end, settings = trading.selection(previous, event.action, event.value, event.selected)
                trading.period_end(end, datetime.now(timezone.utc).date())
            _audit(ledger, card, {**working, "end": str(end)}, "reading")
            if event.action == "explore" and previous and previous.get("options"):
                data = previous
                data["expanded"] = not data.get("expanded", False)
            elif event.action == "ask":
                data = previous
                trading.answer(data, event.value, old["revision"])
            else:
                data = trading.measure(access["conn"], access["schema"], end, settings,
                                       previous.get("options") if previous else None)
                data["expanded"] = event.action != "start"
            log.info("Briefing %s data_ms=%d", event.action, (time.monotonic() - start) * 1000)
            data.pop("compute", None)
            render_started = time.monotonic()
            spec = trading.chart(data)
            reuse = previous and previous.get("rendered_chart") == spec
            data["rendered_chart"] = spec

            def image(token):
                if reuse and old.get("image"):
                    return old["image"]
                try:
                    return trading.private_chart(data, token)
                except Exception as exc:
                    log.warning("Weekly chart unavailable (%s)", type(exc).__name__)
                    return None

            with authorized(event, bot_id, access) as (_, current):
                native = None if reuse and old.get("image") else trading.native_chart(data)
                file_id = None if native else image(current.bot_token)
            revision = old["revision"] + 1
            base = os.environ.get("PRAMANYX_WEB_URL", "").rstrip("/") or "http://localhost:3000"
            params = urllib.parse.urlencode({"revision": revision, "workspace": access["workspace"]})
            url = f"{base}/weekly/{card}?{params}"
            data.update(revision=revision, schema=access["schema"],
                        versions={k: v["version"] for k, v in access["metrics"].items()})
            updated = dict(access=access, revision=revision, ts=old["ts"], end=str(end),
                           expires=old["expires"], snapshot=encrypt_secret(json.dumps(data)))
            # A stalled query that lost its lease may never edit the message.
            publishing = dict(working, busy=time.time() + LEASE)
            publish_started = time.monotonic()
            with authorized(event, bot_id, access) as (_, current):
                require(old["expires"] > time.time())
                if not ledger.kv_replace_if(CARDS, card, working, publishing):
                    return
                working = publishing
                dest = {"channel": channel}
                method = "chat.postMessage"
                if old["ts"]:
                    method = "chat.update"
                    dest["ts"] = old["ts"]
                # A freshly uploaded private image can still be processing. Only
                # retry explicit Slack refusals, never a timeout or ambiguous send.
                waited = False
                while True:
                    try:
                        reply = slack(current.bot_token, method, **dest,
                                      **trading.compose(data, card, revision, url, file_id, native,
                                                        workspace=access["workspace"]))
                        break
                    except SlackRefusal as exc:
                        if str(exc) not in ("invalid_blocks", "file_not_found", "invalid_arguments"):
                            raise
                        if native:
                            log.warning("Slack refused native chart (%s)", exc)
                            native = None
                            with authorized(event, bot_id, access) as (_, current):
                                file_id = image(current.bot_token)
                        elif file_id and not waited:
                            waited = True
                            time.sleep(2)
                        elif file_id:
                            log.warning("Slack refused private briefing image (%s)", exc)
                            file_id = None
                        else:
                            raise
                        with authorized(event, bot_id, access):
                            require(ledger.kv_get(CARDS, card) == working)
                updated["image"] = file_id
                updated["ts"] = reply["ts"]
                require(reply["channel"] == channel and (not old["ts"] or reply["ts"] == old["ts"]))
                if not ledger.kv_replace_if(CARDS, card, working, updated):
                    raise RuntimeError("Weekly delivery could not be confirmed")
                _audit(ledger, card, updated, "published")
                log.info("Weekly briefing published revision=%d image=%s native=%s render_ms=%d publish_ms=%d", revision,
                         bool(file_id), bool(native), (publish_started - render_started) * 1000,
                         (time.monotonic() - publish_started) * 1000)
        except Exception:
            ledger.kv_replace_if(CARDS, card, working, old)
            _audit(ledger, card, old, "failed")
            raise


async def queue(bot_id, event):
    from pramanyx.kernel.jobs import kernel
    # Refuse invalid or unlinked users before starting any analytical work.
    access, _, _ = await asyncio.to_thread(principal, event, bot_id)
    if event.action != "start":
        saved = Ledger.default().kv_get(CARDS, event.card)
        require(saved and saved["access"]["user"] == event.user and saved["ts"] == event.ts
                and saved["access"]["bot"] == bot_id and saved["access"]["channel"] == event.channel
                and saved["expires"] > time.time())

    async def job():
        try:
            await asyncio.to_thread(run, bot_id, event)
        except Exception as exc:
            log.warning("Weekly briefing %s failed (%s)", event.action, type(exc).__name__)
            # Avoid reporting raw query, token, or transport details to the DM.
            try:
                _, bot, _ = await asyncio.to_thread(principal, event, bot_id)
                dm = await asyncio.to_thread(slack, bot.bot_token, "conversations.open", users=event.user)
                if dm["channel"]["id"] == event.channel:
                    message = ("I couldn’t update the briefing. Check the dates (1–31 past days), "
                               "metric access and data coverage.")
                    if event.action != "start":
                        try:
                            last = await asyncio.to_thread(open_card, event.card, event.revision)
                            message += (f" The last result is unchanged ({last['start']} – {last['end']}, "
                                        f"read {last['read_at']}). Use Refresh to restore its controls.")
                        except Exception:
                            message += " Reopen the latest card or request a new briefing."
                    await asyncio.to_thread(slack, bot.bot_token, "chat.postMessage", channel=event.channel,
                                            text=message)
            except Exception as failure:
                log.warning("Weekly error notification unavailable (%s)", type(failure).__name__)
            raise RuntimeError("Private briefing unavailable") from None

    key = f"weekly:{bot_id}:{event.channel}:{event.ts}:{event.revision}"
    await kernel().submit("slack_briefing", job, conn_id=access["conn"], org_id=access["org"], idempotency_key=key)
    return {"accepted": True}


def open_card(card, revision):
    record = Ledger.default().kv_get(CARDS, card)
    require(record and record.get("snapshot") and record["expires"] > time.time())
    a = record["access"]
    require(person_now() == a["owner"] and (current_workspace_id() or default_workspace_id()) == a["workspace"])
    event = Event(action="refresh", card=card, user=a["user"], channel=a["channel"], team=a["team"],
                  ts=record["ts"], revision=revision)
    with authorized(event, a["bot"], a):
        if record["revision"] != revision:
            raise HTTPException(409, "This briefing changed. Open the latest revision in Slack.")
        raw = decrypt_secret(record["snapshot"])
        require(raw)
        data = json.loads(raw)
        if "notes" in data:
            data["notes"] = trading.briefing_notes(data["notes"])
        if "settings" in data:
            data["chart"] = data.pop("rendered_chart", None) or trading.chart(data)
        data.pop("options", None)
        return data
