"""Opt-in channels for the first field of one private Marketplace installation."""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from pramanyx.connectors.extensions import API_MIRROR_ENGINES, FRAPPE_DOCTYPES, ConnectorManifest
from pramanyx.db.admission import assignment
from pramanyx.integrations import mirror_hooks as hooks, mirror_mcp, mirror_store as store
from pramanyx.pipeline import fabric
from pramanyx.pipeline.incremental import source_digest
from pramanyx.rbac.deps import gate_permission
from pramanyx.rbac.permissions import Permission
from pramanyx.rbac.resolver import manages_shared_integrations
from pramanyx.routers import fabric as reviews
from pramanyx.security.authz import get_principal

router = APIRouter(tags=["integrations"])
_PATH = "/integrations/mirrors/{installation}"
_HOOK = "/hooks/integrations/"
_ACCESS = [gate_permission(p) for p in (Permission.RESOURCE_READ, Permission.ANALYSIS_RUN,
                                      Permission.ADMIN_MANAGE_ORG)]


def _grant(events):
    if (not events or "connector" not in events[0] or events[-1]["kind"] == "Withdrawn"
            or any(e["kind"] == "Held" or e.get("remapped") for e in events)):
        raise HTTPException(403, "Installation unavailable or mapping changed.")
    manifest = ConnectorManifest.model_validate(events[0]["connector"])
    if manifest.engine not in API_MIRROR_ENGINES:
        raise HTTPException(422, "Choose a Frappe, HubSpot or Stripe installation.")
    return manifest


def _binding(request, owner, installation):
    if not manages_shared_integrations(get_principal(request)):
        raise HTTPException(403, "Deployment administrator required.")
    events = reviews._events(request, owner, installation)
    manifest = _grant(events)
    src = events[0]["source"]
    channel = source_digest([owner, installation, manifest.fingerprint, src])
    current = store.load(channel)
    data = current or dict(owner=owner, installation=installation, engine=manifest.engine,
                           table=manifest.table, column=manifest.column, record=src["external_id"],
                           secret="", account="", origin="", key_hash="")
    return channel, data, events


def _status(channel, data):
    result = dict(revision=data.get("generation", ""), hook_path=_HOOK + channel, webhook=bool(data["secret"]), mcp=bool(data["key_hash"]),
                  account=data["account"], origin=data["origin"], latest=store.latest(channel),
                  tool="read_" + data["engine"] + "_" + data["table"].split(".")[1] + "_" + data["column"])
    if data["engine"] == "frappe":
        result["doctype"] = FRAPPE_DOCTYPES[data["table"]]
        result["channel"] = channel
    return result


@router.get(_PATH, dependencies=_ACCESS)
def status(installation: str, request: Request, owner: str = Depends(reviews.review_session)):
    channel, data, _ = _binding(request, owner, installation)
    return _status(channel, data)


def _configure(request, owner, installation, body):
    channel, data, _ = _binding(request, owner, installation)
    previous = data.copy() if "generation" in data else None
    # Check the snapshot the administrator actually reviewed, then CAS again on save.
    if isinstance(body, dict) and "revision" in body:
        body = body.copy()
        if body.pop("revision") != data.get("generation", ""):
            raise HTTPException(409, "Channel settings changed. Reload before retrying.")
    token = None
    if body == {"action": "enable_mcp"} and data["key_hash"]:
        raise HTTPException(409, "MCP is already enabled. Reload to rotate its key.")
    if body == {"action": "rotate_mcp"} and (not data["key_hash"] or not previous):
        raise HTTPException(409, "Enable MCP first.")
    if body == {"action": "enable_mcp"} or body == {"action": "rotate_mcp"}:
        token = secrets.token_urlsafe(32)
        data["key_hash"] = hashlib.sha256(token.encode()).hexdigest()
    elif body == {"action": "disable_mcp"}:
        data["key_hash"] = ""
    elif body == {"action": "disable_webhook"}:
        data.update(secret="", origin="", account="")
    elif (isinstance(body, dict) and set(body) == {"action", "origin", "secret", "account"}
          and body["action"] == "enable_webhook" and all(isinstance(v, str) for v in body.values())):
        origin, account, secret = body["origin"].rstrip("/"), body["account"], body["secret"]
        if not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::[0-9]{1,5})?", origin):
            raise HTTPException(422, "Enter the public HTTPS origin without a path.")
        if not re.fullmatch(r"[!-~]{20,256}", secret):
            raise HTTPException(422, "Enter the provider signing secret.")
        if data["engine"] == "stripe":
            if account not in ("test", "live") or not secret.startswith("whsec_"):
                raise HTTPException(422, "Choose Stripe mode and an endpoint signing secret.")
        elif data["engine"] == "frappe":
            if account:
                raise HTTPException(422, "Frappe uses the installed document and signing secret.")
        elif not re.fullmatch("[1-9][0-9]{0,19}", account):
            raise HTTPException(422, "Enter the HubSpot portal ID.")
        data.update(secret=secret, origin=origin, account=account)
    else:
        raise HTTPException(422, "Unknown settings.")
    data.pop("generation", None)
    data["generation"] = store.save(channel, data, previous)
    result = _status(channel, data)
    if token:
        result["key_once"] = token
    return result


@router.put(_PATH, dependencies=_ACCESS)
async def configure(installation: str, request: Request, response: Response, owner: str = Depends(reviews.review_session)):
    response.headers["Cache-Control"] = "no-store"
    # Manual parsing keeps secret values out of FastAPI validation errors.
    body = hooks.parse(await hooks.bounded_json(request, 2048))
    return await run_in_threadpool(_configure, request, owner, installation, body)


@router.post(_HOOK + "{channel}")
async def receive(channel: str, request: Request):
    if not re.fullmatch("[a-f0-9]{64}", channel) or request.url.query:
        raise HTTPException(401, "Invalid signature.")
    raw = await hooks.bounded_json(request)

    def accept():
        data = store.load(channel)
        if not data or not data["secret"]:
            raise HTTPException(401, "Invalid signature.")
        hooks.verify(data["engine"], request.headers, raw, data["origin"] + _HOOK + channel, data["secret"])
        events = fabric.history(data["owner"], data["installation"])
        _grant(events)
        store.record(channel, data["generation"], hooks.notices(data, raw, channel=channel))

    await run_in_threadpool(accept)
    return Response(status_code=204)


@router.post(_PATH + "/mcp", dependencies=_ACCESS)
async def mcp(installation: str, request: Request, owner: str = Depends(reviews.review_session)):
    if request.headers.get("origin") or request.url.query:
        raise HTTPException(403, "Use a direct MCP client.")
    raw = await hooks.bounded_json(request, 16384)
    channel, data, events = await run_in_threadpool(_binding, request, owner, installation)
    keys = request.headers.getlist("x-mirror-key")
    if len(keys) != 1 or not hmac.compare_digest(data["key_hash"], hashlib.sha256(keys[0].encode()).hexdigest()):
        raise HTTPException(401, "Invalid mirror key.")

    def read():
        first = events[0]
        source = first["source"]
        conn = source["conn_id"]
        with assignment(conn, check_before_publish=True) as (_, check):
            change = reviews.Change(op="observe", revision=len(events), conn_id=conn, table=data["table"],
                                    key=source["key"], external_id=data["record"], column=data["column"],
                                    field=first["field"])
            observed = reviews._snapshot(request, [], change)
            _, current, fresh = _binding(request, owner, installation)
            if (observed["kind"] != "Observed" or observed["source"] != source or observed["schema"] != first["schema"]
                    or current.get("generation") != data["generation"] or len(fresh) != len(events)):
                raise ValueError("Grant changed")
            check()
            return dict(provider=data["engine"], table=data["table"], field=data["column"],
                        record=data["record"], value=observed["value"], synced_at=observed["verified"],
                        latest_notice=store.latest(channel))

    return mirror_mcp.transport(request, raw, _status(channel, data)["tool"], read)
