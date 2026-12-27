"""Production controls, mounted under the eval router's license, owner and analysis gates."""
from __future__ import annotations

import os
from dataclasses import replace
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from pramanyx.evals import benchmark_history, continuous, deployment, production
from pramanyx.evals.agent_benchmark import agent_choices
from pramanyx.licensing import Capability, gate, has_capability
from pramanyx.rbac import Permission
from pramanyx.rbac.agent_gate import is_agent_request
from pramanyx.rbac.deps import gate_permission
from pramanyx.security import delegation, service_principals
from pramanyx.security.authz import require_identity_enabled
from pramanyx.security.exposure import on_this_machine

router = APIRouter(prefix="/evals/production/{conn_id}")
WRITE = [gate_permission(Permission.RESOURCE_WRITE)]
ADMIN = [*WRITE, gate_permission(Permission.ADMIN_MANAGE_ORG), gate(Capability.SECURITY_SUITE)]


def access(conn_id: str, request: Request, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    if not require_identity_enabled() and (not request.client or not on_this_machine(request.client.host)):
        raise HTTPException(403, "Production controls require a local operator or a verified sign-in.")
    if not has_capability(Capability.EVAL_SUITE, conn_id=conn_id):
        raise HTTPException(403, "Production evaluations are unavailable for this connection.")
    reader = benchmark_history.access(request)
    personal = (require_identity_enabled() and not is_agent_request(request)
                and not delegation.presented(request) and not service_principals.headers_present(request)
                and not reader.scope[2].startswith("user:" + service_principals.PREFIX))
    return replace(reader, personal_release=personal)


def admin(conn_id: str, reader=Depends(access)):
    if not reader.traces or not has_capability(Capability.SECURITY_SUITE, conn_id=conn_id):
        raise HTTPException(403, "Workspace routing requires organization administration access.")
    return reader


def _local_operator(request, reader):
    """A direct request to this installation from its own operator."""
    from pramanyx.cloud.boundary import hosted
    from pramanyx.org.context import DEFAULT_ORG_ID, current_actor, current_org_id, current_user_id
    from pramanyx.security.authz import get_principal, local_operator

    if (require_identity_enabled() or hosted() or "PRAMANYX_DEPLOYMENT_ORG" in os.environ
            or get_principal(request) is not None or current_user_id()
            or current_org_id() != DEFAULT_ORG_ID or reader.scope[0] != DEFAULT_ORG_ID
            or current_actor() != local_operator() or reader.scope[2] != "local:" + local_operator()
            or service_principals.headers_present(request) or delegation.presented(request) or is_agent_request(request)
            or not request.client or not on_this_machine(request.client.host) or not on_this_machine(request.url.hostname)):
        return False
    origin = request.headers.get("origin")
    if origin is None:
        return True
    try:
        parsed = urlsplit(origin)
        return parsed.scheme in ("http", "https") and on_this_machine(parsed.hostname)
    except ValueError:
        return False


@router.get("/controls")
def controls(conn_id: str, request: Request, agent_id: str = "", reader=Depends(access)):
    agent_choices(conn_id, agent_id)
    live = deployment.route(conn_id)
    manages = reader.traces and has_capability(Capability.SECURITY_SUITE, conn_id=conn_id)
    return dict(live=live.version, schedule=continuous.state(reader, conn_id, agent_id),
                unavailable=continuous.availability(reader, conn_id, request)[1],
                signed_in=require_identity_enabled(),
                deployment=deployment.describe(reader, conn_id, local=_local_operator(request, reader)) if manages else None)


@router.get("/version-details", dependencies=ADMIN)
def version_details(conn_id: str, request: Request, agent_id: str = "", reader=Depends(admin)):
    """An explicit admin read. Never attach binding names to the report or option labels."""
    from pramanyx.llm.provider import SIGN_IN_BACKENDS
    from pramanyx.security.credentials import KEY_SHAPES, SECRET_ASSIGN

    local = _local_operator(request, reader)
    live = deployment.route(conn_id)
    personal = live.backend in SIGN_IN_BACKENDS
    if ((not local and (personal or not require_identity_enabled()))
            or service_principals.headers_present(request) or delegation.presented(request) or is_agent_request(request)):
        raise HTTPException(403, "Version details require a direct administrator session.")
    versions = production.version_history(reader, conn_id, agent_id)
    versions[live.version] = (live.backend, live.model)
    for _, target in deployment.choices(conn_id, personal=personal).values():
        versions[target.version] = (target.backend, target.model)
    return {version: dict(provider=backend, model=model) for version, (backend, model) in versions.items()
            if (local or backend not in SIGN_IN_BACKENDS)
            and all(v and v.isprintable() and "://" not in v and not KEY_SHAPES.search(v)
                    and not SECRET_ASSIGN.search(v) for v in (backend, model))}


def _stream(events):
    return StreamingResponse(events, media_type="application/x-ndjson",
                             headers={"Cache-Control": "private, no-store", "X-Accel-Buffering": "no"})


@router.post("/check", dependencies=WRITE)
def run_check(conn_id: str, body: continuous.Check, reader=Depends(access)):
    return _stream(continuous.check(reader, conn_id, body))


@router.post("/candidate", dependencies=ADMIN)
def evaluate_candidate(conn_id: str, body: continuous.Trial, request: Request, reader=Depends(admin)):
    if body.personal_trial and not _local_operator(request, reader):
        raise HTTPException(403, "Only the local operator can approve a personal trial.")
    return _stream(continuous.check(reader, conn_id, body))


@router.post("/schedule", dependencies=WRITE)
def start_schedule(conn_id: str, body: continuous.Schedule, request: Request, reader=Depends(access)):
    continuous.schedule(reader, conn_id, body, request)
    return continuous.state(reader, conn_id, body.agent_id)


@router.delete("/schedule/{schedule_id}", dependencies=WRITE)
def stop_schedule(conn_id: str, schedule_id: str, agent_id: str = "", reader=Depends(access)):
    continuous.stop(reader, conn_id, agent_id, schedule_id)
    return {"stopped": True}


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stamp: str = Field(pattern=r"^[0-9a-f]{64}$")
    workspace_id: str = Field(min_length=1)
    confirmed: Literal[True]


class Change(Confirmation):
    review_id: str = Field(default="", pattern=r"^[0-9a-f]{32}$|^$")


class Promote(Change):
    agent_id: str = ""
    report: str = Field(pattern=r"^prod-[0-9a-f]{32}$")
    allow_paid: bool = False


@router.post("/promote", dependencies=ADMIN)
def promote(conn_id: str, body: Promote, reader=Depends(admin)):
    if body.workspace_id != reader.scope[1]:
        raise HTTPException(409, "Refresh after switching workspace.")
    return continuous.promote(reader, conn_id, body.agent_id, body.report, body.stamp, body.allow_paid, body.review_id)


@router.post("/rollback", dependencies=ADMIN)
def rollback(conn_id: str, body: Change, reader=Depends(admin)):
    if body.workspace_id != reader.scope[1]:
        raise HTTPException(409, "Refresh after switching workspace.")
    agent_choices(conn_id, "")
    return deployment.change(reader, conn_id, body.stamp, review_id=body.review_id)


class ModelReview(Confirmation):
    request_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    approve: bool
    cancel: bool = False


@router.post("/model-review", dependencies=ADMIN)
def model_review(conn_id: str, body: ModelReview, request: Request, reader=Depends(admin)):
    from pramanyx.evals import release_review

    if (not require_identity_enabled() or is_agent_request(request) or delegation.presented(request)
            or service_principals.headers_present(request)):
        raise HTTPException(403, "ML review requires an independent signed-in person.")
    agent_choices(conn_id, "")
    if (body.workspace_id != reader.scope[1] or deployment.routing_stamp(reader, conn_id) != body.stamp
            or deployment._scope(body.workspace_id, conn_id)):
        raise HTTPException(409, "Refresh and review the current workspace.")
    if body.cancel:
        if body.approve:
            raise HTTPException(422, "Choose one release action.")
        return release_review.cancel(reader, conn_id, body.stamp, body.request_id)
    return release_review.decide(reader, conn_id, body.stamp, body.request_id, body.approve)
