"""Single-organization SCIM 2.0 Users endpoint for an IdP provisioning connector."""
from __future__ import annotations

import hmac
import json
import os
import re
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from pramanyx.identity import provisioning as users
from pramanyx.security.authz import check_deployment_org

_CORE = "urn:ietf:params:scim:schemas:core:2.0:"
_USER = _CORE + "User"
_API = "urn:ietf:params:scim:api:messages:2.0:"
_MEDIA = "application/scim+json"


def _response(body, status=200):
    return JSONResponse(body, status_code=status, media_type=_MEDIA, headers={"Cache-Control": "no-store"})


def _error(status, detail, kind=None):
    data = {"schemas": [_API + "Error"], "status": str(status), "detail": detail}
    if kind:
        data["scimType"] = kind
    result = _response(data, status)
    if status == 401:
        result.headers["WWW-Authenticate"] = "Bearer"
    return result


class _ScimRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request):
            try:
                return await handler(request)
            except HTTPException as exc:
                return _error(exc.status_code, exc.detail)
            except (RequestValidationError, ValueError):
                return _error(400, "Check the SCIM attributes and value types.", "invalidValue")
            except Exception as exc:
                if isinstance(exc, (users.Conflict, sqlite3.IntegrityError)) or getattr(exc, "pgcode", "") == "23505":
                    return _error(409, "Duplicate identity or concurrent change. Refresh the user.", "uniqueness")
                raise

        return handle


def _authorize(request: Request):
    token = os.getenv("PRAMANYX_SCIM_TOKEN", "")
    org = os.getenv("PRAMANYX_DEPLOYMENT_ORG")
    if not org or len(token) < 32:
        raise HTTPException(404, "Provisioning is disabled.")
    headers = request.headers.getlist("authorization")
    scheme, _, key = (headers[0] if len(headers) == 1 else "").partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(key.encode(), token.encode()):
        raise HTTPException(401, "Invalid provisioning credential.")
    check_deployment_org()
    return org


router = APIRouter(prefix="/scim/v2", tags=["SCIM"], route_class=_ScimRoute,
                   dependencies=[Depends(_authorize)])


def _resource(row):
    data = {"schemas": [_USER], "id": row["resource_id"], "userName": row["email"],
            "active": bool(row["active"]), "displayName": row["name"], "title": row["title"],
            "emails": [{"value": row["email"], "primary": True, "type": "work"}],
            "meta": {"resourceType": "User"}}
    if row["external_id"]:
        data["externalId"] = row["external_id"]
    return data


def _get(org, uid):
    row = users.lookup(org, uid)
    if not row:
        raise HTTPException(404, "Unknown user.")
    return row


@router.get("/ServiceProviderConfig")
def configuration():
    return _response({"schemas": [_CORE + "ServiceProviderConfig"], "patch": {"supported": True},
                      "bulk": {"supported": False, "maxOperations": 0, "maxPayloadSize": 0},
                      "filter": {"supported": True, "maxResults": 200},
                      "changePassword": {"supported": False}, "sort": {"supported": False},
                      "etag": {"supported": False},
                      "authenticationSchemes": [{"type": "oauthbearertoken", "name": "Bearer",
                                                 "description": "Organization provisioning token"}]})


@router.get("/Users")
def list_users(filter: str = "", startIndex: int = 1, count: int = 100, org=Depends(_authorize)):
    field = value = None
    if filter:
        match = re.fullmatch(r'\s*(userName|externalId|id)\s+eq\s+("(?:[^"\\]|\\.)*")\s*', filter, re.I)
        if not match:
            return _error(400, "Use equality on userName, externalId or id.", "invalidFilter")
        field, value = match[1].lower(), json.loads(match[2])
    start = max(1, startIndex)
    total, rows = users.search(org, field, value, start - 1, max(0, min(count, 200)))
    return _response({"schemas": [_API + "ListResponse"], "totalResults": total,
                      "startIndex": start, "itemsPerPage": len(rows), "Resources": [_resource(r) for r in rows]})


@router.get("/Users/{uid}")
def get_user(uid: str, org=Depends(_authorize)):
    return _response(_resource(_get(org, uid)))


def _apply(profile, attributes, *, strict=False):
    if not isinstance(attributes, dict) or not attributes:
        raise ValueError
    for key, value in attributes.items():
        field = key.lower().removeprefix(_USER.lower() + ":")
        if field == "username":
            email = users.email_key(value)
            if profile.get("email", email) != email:
                raise HTTPException(400, "userName is immutable.")
            profile["email"] = email
        elif field == "active":
            if isinstance(value, str) and value.lower() in ("true", "false"):
                value = value.lower() == "true"
            if not isinstance(value, bool):
                raise ValueError
            profile["active"] = value
        elif field in ("displayname", "title", "externalid"):
            if not isinstance(value, str) or len(value) > 512:
                raise ValueError
            attr = {"displayname": "name", "externalid": "external_id"}.get(field, field)
            profile[attr] = value or (None if attr == "external_id" else "")
        elif field == "name" and isinstance(value, dict):
            if not profile.get("name") and value.get("formatted"):
                _apply(profile, {"displayName": value["formatted"]})
        elif strict:
            raise HTTPException(400, "Unsupported SCIM attribute.")


@router.post("/Users", status_code=201)
def create_user(body: dict, org=Depends(_authorize)):
    profile = {"active": True}
    _apply(profile, body)
    if not profile.get("email"):
        raise ValueError
    row = users.save(org, profile)
    result = _response(_resource(row), 201)
    result.headers["Location"] = "Users/" + row["resource_id"]
    return result


@router.put("/Users/{uid}")
def replace_user(uid: str, body: dict, org=Depends(_authorize)):
    old = _get(org, uid)
    profile = {"active": bool(old["active"]), "email": old["email"]}
    _apply(profile, body)
    return _response(_resource(users.save(org, profile, old)))


@router.patch("/Users/{uid}")
def patch_user(uid: str, body: dict, org=Depends(_authorize)):
    old = _get(org, uid)
    profile = dict(old)
    operations = body.get("Operations", body.get("operations"))
    if not isinstance(operations, list) or not operations:
        raise ValueError
    for op in operations:
        if not isinstance(op, dict):
            raise ValueError
        action, path = str(op.get("op")).lower(), op.get("path")
        if path is not None and not isinstance(path, str):
            raise ValueError
        if action == "remove" and path and path.lower() in ("displayname", "title", "externalid"):
            _apply(profile, {path: ""})
        elif action in ("replace", "add"):
            value = op.get("value")
            _apply(profile, {path: value} if path else value, strict=True)
        else:
            return _error(400, "Unsupported patch operation.", "invalidPath")
    return _response(_resource(users.save(org, profile, old)))


@router.delete("/Users/{uid}", status_code=204)
def delete_user(uid: str, org=Depends(_authorize)):
    old = _get(org, uid)
    users.save(org, old, old, delete=True)
    return Response(status_code=204)
