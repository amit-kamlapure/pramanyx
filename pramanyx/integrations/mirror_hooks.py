"""Provider-signed change notices. Never turn a callback into a write or source fact."""
from __future__ import annotations

import base64
from datetime import datetime
import hmac
import json
import re
import time

from fastapi import HTTPException, Request

from pramanyx.connectors.extensions import FRAPPE_DOCTYPES, unique_json_object

MAX_BYTES = 256 * 1024
WINDOW = 300
STRIPE_EVENTS = {
    "main.invoices": {"invoice.created", "invoice.updated", "invoice.paid", "invoice.payment_failed",
                      "invoice.voided", "invoice.deleted", "invoice.marked_uncollectible"},
    "main.subscriptions": {"customer.subscription.created", "customer.subscription.updated",
                           "customer.subscription.deleted", "customer.subscription.paused",
                           "customer.subscription.resumed"},
}
HUBSPOT_EVENTS = {
    "main.deals": {"deal.creation", "deal.propertyChange", "deal.deletion"},
    "main.tickets": {"ticket.creation", "ticket.propertyChange", "ticket.deletion"},
}


async def bounded_json(request: Request, limit: int = MAX_BYTES) -> bytes:
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "Send JSON.")
    data = bytearray()
    async for part in request.stream():
        if len(data) + len(part) > limit:
            raise HTTPException(413, "Request too large.")
        data.extend(part)
    return bytes(data)


def parse(raw):
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=unique_json_object)
    except (ValueError, RecursionError):
        raise HTTPException(400, "Invalid JSON.") from None


def _header(headers, name):
    values = headers.getlist(name)
    return values[0] if len(values) == 1 else ""


def verify(engine, headers, raw, url, secret):
    if not secret:
        raise HTTPException(401, "Invalid signature.")
    now = time.time()
    valid = False
    if engine == "stripe":
        parts = [item.strip().partition("=") for item in _header(headers, "stripe-signature").split(",")]
        timestamps = [v for k, _, v in parts if k == "t"]
        if len(timestamps) == 1 and re.fullmatch("[0-9]{10}", timestamps[0]):
            stamp = timestamps[0]
            expected = hmac.digest(secret.encode(), stamp.encode() + b"." + raw, "sha256").hex()
            valid = abs(now - int(stamp)) <= WINDOW and any(
                hmac.compare_digest(expected.encode(), v.encode()) for k, _, v in parts if k == "v1")
    elif engine == "frappe":
        # Frappe v15 signs only the exact JSON bytes, with no delivery timestamp.
        expected = base64.b64encode(hmac.digest(secret.encode(), raw, "sha256"))
        valid = hmac.compare_digest(expected, _header(headers, "x-frappe-webhook-signature").encode())
    elif engine == "hubspot":
        stamp = _header(headers, "x-hubspot-request-timestamp")
        if re.fullmatch("[0-9]{13}", stamp) and abs(now - int(stamp) / 1000) <= WINDOW:
            # The configured canonical HTTPS URL has no query or percent escapes.
            message = b"POST" + url.encode() + raw + stamp.encode()
            expected = base64.b64encode(hmac.digest(secret.encode(), message, "sha256"))
            valid = hmac.compare_digest(expected, _header(headers, "x-hubspot-signature-v3").encode())
    if not valid:
        raise HTTPException(401, "Invalid signature.")


def notices(binding, raw, *, channel):
    """Only known events on this exact record. Ignore other records in provider batches."""
    payload = parse(raw)
    table, record = binding["table"], binding["record"]
    if binding["engine"] == "frappe":
        if not isinstance(payload, dict):
            raise HTTPException(400, "Expected a Frappe document notice.")
        doctype = FRAPPE_DOCTYPES[table]
        # Include the destination in the signed template. The provider's MAC
        # does not cover the URL, even when two sites reuse a signing secret.
        if payload.get("channel") != channel or payload.get("doctype") != doctype:
            raise HTTPException(403, "Unexpected Frappe channel or DocType.")
        name, modified = payload.get("name"), payload.get("modified")
        if not isinstance(name, str) or not name or not isinstance(modified, str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?", modified
        ):
            raise HTTPException(400, "Expected a document name and modification time.")
        try:
            version = datetime.fromisoformat(modified).isoformat()
        except ValueError:
            raise HTTPException(400, "Invalid modification time.") from None
        # Site-local document time identifies a revision, not request freshness.
        # mirror_store persists one event hash per channel (one granted record).
        return [(version, doctype + " changed")] if name == record else []

    if binding["engine"] == "stripe":
        if not isinstance(payload, dict) or payload.get("object") != "event":
            raise HTTPException(400, "Expected a Stripe event.")
        if payload.get("livemode") is not (binding["account"] == "live") or payload.get("account"):
            raise HTTPException(403, "Unexpected Stripe account or mode.")
        kind, event = payload.get("type"), payload.get("id")
        if not isinstance(kind, str) or kind not in STRIPE_EVENTS[table]:
            return []
        data = payload.get("data")
        obj = data.get("object") if isinstance(data, dict) else None
        if (not isinstance(obj, dict) or obj.get("object") != table.split(".")[1][:-1]
                or not isinstance(event, str) or not re.fullmatch("evt_[A-Za-z0-9_]{1,120}", event)):
            raise HTTPException(400, "Invalid Stripe event.")
        return [(event, kind)] if obj.get("id") == record else []

    if not isinstance(payload, list) or not 1 <= len(payload) <= 100:
        raise HTTPException(400, "Expected a HubSpot event batch.")
    result = []
    for item in payload:
        if not isinstance(item, dict) or str(item.get("portalId")) != binding["account"]:
            raise HTTPException(403, "Unexpected HubSpot account.")
        kind = item.get("subscriptionType")
        if not isinstance(kind, str) or kind not in HUBSPOT_EVENTS[table] or str(item.get("objectId")) != record:
            continue
        if kind.endswith(".propertyChange") and item.get("propertyName") != binding["column"]:
            continue
        # Event IDs alone need not be unique. Retry attempt numbers are deliberately excluded.
        identity = [str(item.get(k)) for k in ("subscriptionId", "eventId", "occurredAt")]
        if not all(re.fullmatch("[0-9]{1,20}", part) for part in identity):
            raise HTTPException(400, "Invalid HubSpot event.")
        result.append(("/".join([kind, *identity]), kind))
    return result
