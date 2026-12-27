"""Post into a channel AS a bot (RC-5.4).

The distinction this module exists to make: `notifications/executor.py` posts through an
incoming WEBHOOK, which arrives under the webhook's own identity, in a channel, with no
thread anyone can reply into. A scheduled run therefore dead-ends the moment it lands.

Posting with the bot's `chat:write` token instead arrives AS the bot — mentionable,
repliable, and threaded. That is what closes the loop: the reply lands in a thread whose
`ts` the bot already uses as the Pramanyx `session_id`, so a follow-up composes on the same
conversation, with the same agent, over the same connection. The difference between a bot
that notifies and one that behaves like a colleague is this function.
"""
from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable
from typing import Optional

logger = logging.getLogger(__name__)

_POST_URL = "https://slack.com/api/chat.postMessage"
#: A `slack_post` channel that means "the person this is for, by direct message" (2026-11-26): resolved at send time
#: to the Slack account they linked (`automations.engine._my_slack_dm`). A user id as the channel posts to their DM.
TO_ME = "@me"
#: Words of a request that ask for it in the person's own Slack messages — the only way `@me` survives a drafted
#: chain, as a channel survives only when the request names it (SP-7, `automations.propose`).
ASKS_FOR_ME = re.compile(
    r"\b(?:dm|direct[- ]message|slack)\s+(?:it\s+|this\s+|them\s+|that\s+)?(?:to\s+)?me\b"
    r"|\bmy\s+(?:own\s+)?(?:slack\s+)?(?:dms?|direct\s+messages?)\b"
    r"|\b(?:to\s+)?me\s+(?:on|in|via|by)\s+(?:slack|dm|direct\s+message)\b",
    re.IGNORECASE)
_GET_UPLOAD_URL = "https://slack.com/api/files.getUploadURLExternal"
_COMPLETE_UPLOAD_URL = "https://slack.com/api/files.completeUploadExternal"
_TIMEOUT_S = 15
#: The bytes hop gets its own budget: a chart is small, but it crosses to an S3-backed
#: URL rather than to Slack's API, and 15s is a latency bound tuned for a JSON call.
_UPLOAD_TIMEOUT_S = 30

#: A rendered chart is tens of kilobytes. Anything past this is not a chart any more —
#: refuse it here rather than discover it as a timeout against an upload URL.
_MAX_FILE_BYTES = 8 * 1024 * 1024

#: Slack rejects a payload over 40 KB outright, so an unbounded report becomes a silent
#: non-delivery. Trim well below it, with a visible marker — the same bound and the same
#: reasoning as the webhook path.
_MAX_TEXT = 30_000


#: Slack's errors for a post, said the way a person can act on them. Found scheduling a summary (2026-11-15): the
#: post passed every check and came back "channel_not_found", which says nothing about the fix.
_REFUSAL_SAID = {
    "channel_not_found": "the bot cannot see {channel}: invite it there (type /invite @<the bot's name> in the channel), "
                         "or name a channel it is already in",
    "not_in_channel": "the bot is not a member of {channel}: invite it there (type /invite @<the bot's name> in the channel)",
    "is_archived": "{channel} is archived",
    "invalid_auth": "Slack no longer accepts the bot's token: reconnect the bot",
    "account_inactive": "the bot's Slack app was removed or deactivated: reinstall it",
    "missing_scope": "the bot lacks the permission to post: reinstall it with chat:write",
}


def refusal_said(error: str, channel: str = "") -> str:
    """A refused post's reason in a person's words, with Slack's own code kept beside it."""
    said = _REFUSAL_SAID.get(str(error or ""), "")
    return (said.format(channel=channel or "that channel") + f" (Slack: {error})") if said else str(error or "unknown")


def post_as_bot(bot_token: str, channel: str, text: str,
                thread_ts: Optional[str] = None, *, delivery_key: str = "",
                departure_id: str = "", before_send: Callable[[], None] | None = None) -> tuple[bool, dict]:
    """``(ok, info)``. A caller's optional authorization may raise to hold its departure.

    ``info`` carries ``ts`` on success — the thread root a reply will land in, and the id
    that becomes the Pramanyx conversation for everything that follows.

    ``delivery_key`` (Track C3): one delivery's key, stable across its retries. Slack keeps no
    key of its own for chat.postMessage, so this side does (`notifications/sent_once.py`): a key
    already posted answers with that post's ``ts`` and posts nothing; one that may have posted
    answers ``uncertain`` and posts nothing.

    ``departure_id``: the departure the gate recorded for this post before it left. What became
    of the post is written onto it (`departure_store.record_delivery`) — the gate's `departed` is
    a verdict taken before the send, and a post Slack refused must not count as heard.
    """
    if not (bot_token or "").strip():
        _report(departure_id, "not_delivered")
        return False, {"error": "no bot token"}
    if not (channel or "").strip():
        _report(departure_id, "not_delivered")
        return False, {"error": "no channel"}

    body = (text or "").strip() or "(no message)"
    if len(body) > _MAX_TEXT:
        body = body[:_MAX_TEXT] + "\n\n…truncated."

    payload = {"channel": channel, "text": body}
    if thread_ts:
        payload["thread_ts"] = thread_ts

    req = urllib.request.Request(
        _POST_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {bot_token}",
                 "Content-Type": "application/json; charset=utf-8"},
    )
    # Track C3 — claimed before the post, settled on every way out of it below.
    from pramanyx.notifications import sent_once
    scope = f"slack:{channel}:{thread_ts or ''}"
    prior = sent_once.claim(scope, delivery_key)
    if prior is not None:
        why = sent_once.why_not_sent(prior)
        logger.info("slack post not sent: %s (%s)", why, delivery_key)
        if prior.get("state") == sent_once.DELIVERED:
            return True, {**(prior.get("result") or {}), "not_sent_again": why}
        return False, {"error": why, "uncertain": True}

    def _ended(outcome: str, result: Optional[dict] = None) -> None:
        sent_once.settle(scope, delivery_key, outcome, result=result)
        _report(departure_id, outcome)

    # VA-9a — through the outbound seam: budgeted before the send, visible in the
    # waterfall after it. `OutboundBlocked` is caught here because this function
    # promises never to raise and already has an honest failure shape to return.
    from pramanyx.govern.outbound import OutboundBlocked, external_call
    checking = False
    try:
        with external_call("slack", "chat.postMessage",
                           attributes={"channel": channel, "threaded": bool(thread_ts)}):
            if before_send is not None:
                checking = True
                before_send()
                checking = False
            with urllib.request.urlopen(req, timeout=_TIMEOUT_S) as resp:
                data = json.loads(resp.read().decode("utf-8") or "{}")
    except Exception as exc:
        if checking:
            # A refusal can itself be a ValueError. No request started and the
            # caller still needs to amend the original departure as held.
            sent_once.settle(scope, delivery_key, sent_once.NOT_DELIVERED)
            raise
        if isinstance(exc, OutboundBlocked):
            _ended(sent_once.NOT_DELIVERED)
            return False, {"error": exc.reason, "blocked": True}
        if not isinstance(exc, (urllib.error.URLError, TimeoutError, ValueError)):
            raise
        # Distinguished from a Slack refusal on purpose: a transport failure MAY have
        # delivered, and the engine treats "uncertain" differently from "failed" —
        # a retried maybe-delivered message is the duplicate that layer exists to stop.
        logger.warning("slack chat.postMessage unreachable: %s", exc)
        _ended(sent_once.UNCERTAIN)
        return False, {"error": str(exc), "uncertain": True}
    if not data.get("ok"):
        _ended(sent_once.NOT_DELIVERED)
        return False, {"error": data.get("error", "unknown")}
    info = {"ts": data.get("ts", ""), "channel": data.get("channel", "")}
    _ended(sent_once.DELIVERED, info)
    return True, info


def _report(departure_id: str, outcome: str) -> None:
    if departure_id:
        from pramanyx.govern.departure_store import record_delivery
        record_delivery(departure_id, outcome)


def upload_file(bot_token: str, channel_id: str, *, data: bytes, filename: str,
                title: str = "", thread_ts: Optional[str] = None,
                private: bool = False, before_send: Callable[[], None] | None = None) -> tuple[bool, dict]:
    """Put one file into a channel (or a thread). Authorization may stop any of the three hops.

    Three hops, because the one-shot `files.upload` Slack retired in 2025 is gone:
    ask for an upload URL, PUT the bytes at it, then complete — and only the third
    hop takes `channel_id`/`thread_ts`, which is what actually posts the file.

    ``channel_id`` must be an ID (``C…``), not ``#name``: `completeUploadExternal`
    does not resolve names. Callers that just posted get one for free — `post_as_bot`
    returns Slack's own resolved `channel` — which is why this takes an id and does
    not try to look one up.
    """
    if not (bot_token or "").strip():
        return False, {"error": "no bot token"}
    if private and (channel_id or thread_ts):
        return False, {"error": "private uploads cannot name a destination"}
    if not private and not (channel_id or "").strip():
        return False, {"error": "no channel"}
    if not data:
        return False, {"error": "no bytes"}
    if len(data) > _MAX_FILE_BYTES:
        return False, {"error": f"file is {len(data)} bytes, over the {_MAX_FILE_BYTES} cap"}

    name = (filename or "file").strip() or "file"
    from pramanyx.govern.outbound import OutboundBlocked, external_call
    checking = False

    def authorize():
        nonlocal checking
        if before_send is not None:
            checking = True
            before_send()
            checking = False

    try:
        # ── 1. where to put it ────────────────────────────────────────────────────
        # Form-encoded, not JSON: this one endpoint rejects an application/json body,
        # and the failure reads as a generic `invalid_arguments` that says nothing.
        form = urllib.parse.urlencode({"filename": name, "length": str(len(data))})
        req = urllib.request.Request(
            _GET_UPLOAD_URL, data=form.encode("utf-8"),
            headers={"Authorization": f"Bearer {bot_token}",
                     "Content-Type": "application/x-www-form-urlencoded"},
        )
        with external_call("slack", "files.getUploadURLExternal",
                           attributes={"bytes": len(data)}):
            authorize()
            with urllib.request.urlopen(req, timeout=_TIMEOUT_S) as resp:
                ticket = json.loads(resp.read().decode("utf-8") or "{}")
        if not ticket.get("ok"):
            return False, {"error": ticket.get("error", "unknown")}
        upload_url, file_id = ticket.get("upload_url", ""), ticket.get("file_id", "")
        if not upload_url or not file_id:
            return False, {"error": "upload ticket missing url or file id"}

        # ── 2. the bytes ──────────────────────────────────────────────────────────
        body, content_type = _multipart(name, data)
        put = urllib.request.Request(upload_url, data=body,
                                     headers={"Content-Type": content_type})
        with external_call("slack", "files.upload.bytes",
                           attributes={"bytes": len(data)}):
            authorize()
            with urllib.request.urlopen(put, timeout=_UPLOAD_TIMEOUT_S) as resp:
                resp.read()

        # ── 3. post it ────────────────────────────────────────────────────────────
        payload: dict = {"files": [{"id": file_id, "title": title or name}]}
        if not private:
            payload["channel_id"] = channel_id
        if thread_ts:
            payload["thread_ts"] = thread_ts
        done = urllib.request.Request(
            _COMPLETE_UPLOAD_URL, data=json.dumps(payload).encode("utf-8"),
            headers={"Authorization": f"Bearer {bot_token}",
                     "Content-Type": "application/json; charset=utf-8"},
        )
        with external_call("slack", "files.completeUploadExternal",
                           attributes={"channel": channel_id, "threaded": bool(thread_ts)}):
            authorize()
            with urllib.request.urlopen(done, timeout=_TIMEOUT_S) as resp:
                data_out = json.loads(resp.read().decode("utf-8") or "{}")
    except OutboundBlocked as blocked:
        return False, {"error": blocked.reason, "blocked": True}
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        if checking:
            raise
        # Same distinction `post_as_bot` draws, and it matters more here: hop 2 may
        # have landed. A retry that re-runs all three hops uploads a second copy.
        logger.warning("slack file upload unreachable: %s", exc)
        return False, {"error": str(exc), "uncertain": True}
    if not data_out.get("ok"):
        return False, {"error": data_out.get("error", "unknown")}
    return True, {"file_id": file_id}


def _multipart(filename: str, data: bytes) -> tuple[bytes, str]:
    """One file as multipart/form-data — what Slack's own SDKs PUT at an upload URL."""
    boundary = f"----pramanyx{uuid.uuid4().hex}"
    head = (f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            f"Content-Type: application/octet-stream\r\n\r\n").encode("utf-8")
    tail = f"\r\n--{boundary}--\r\n".encode("utf-8")
    return head + data + tail, f"multipart/form-data; boundary={boundary}"
