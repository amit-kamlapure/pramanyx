"""Administration of explicit workspace catalog readers, separate from workspace membership."""
from __future__ import annotations

import hashlib
import time
from contextlib import contextmanager

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, StrictStr

from pramanyx.automations.metric_lock import reserve
from pramanyx.govern import actions
from pramanyx.identity import provisioning
from pramanyx.metastore import store
from pramanyx.metastore.models import Grant, group_principal, principal_kind, user_principal, workspace_principal
from pramanyx.org.context import current_org_id
from pramanyx.rbac import directory, groups, offboarding
from pramanyx.rbac import store as roles
from pramanyx.rbac.agent_gate import is_agent_request
from pramanyx.rbac.permissions import Permission
from pramanyx.rbac.resolver import has_permission
from pramanyx.security import service_principals as services
from pramanyx.security.authz import get_principal
from pramanyx.workspace.store import get_workspace

router = APIRouter(tags=["workspaces"])
_PATH = "/workspaces/{workspace_id}/readers"
_PRIVILEGE = "catalog_read"


class WorkspaceReaderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    principal: StrictStr


class ReaderOption(BaseModel):
    principal: str
    label: str


class WorkspaceReader(BaseModel):
    id: str
    principal: str | None
    label: str


class WorkspaceReaders(BaseModel):
    readers: list[WorkspaceReader]
    options: list[ReaderOption]


def _person(user: str) -> bool:
    return bool(user and user.isprintable() and user == user.strip()
                and user.lower() not in {"anonymous", "*"} and ":" not in user)


def _active(org: str, user: str, person: directory.Person | None) -> bool:
    # Check eligibility as of now, without binding any SCIM subject.
    return (_person(user) and (person is None or person.active)
            and not offboarding.disabled(org, user)
            and provisioning.allowed(org, user, int(time.time())))


def _admin(request: Request, workspace_id: str) -> tuple[str, str, str]:
    actor = get_principal(request)
    org = current_org_id()
    # has_permission(None, ...) means the identity-off local owner. This surface
    # is specifically for signed administrators, including its people lookup.
    if (not actor or not org or actor.org_id != org or services.headers_present(request)
            or getattr(request.state, "agent_principal", None) or is_agent_request(request)
            or not has_permission(actor, Permission.ADMIN_MANAGE_ORG)
            or not _active(org, actor.user_id, directory.person(org, actor.user_id))):
        raise HTTPException(403, "A signed-in organization administrator is required.")
    workspace = get_workspace(workspace_id)
    if not workspace or workspace.org_id != org:
        raise HTTPException(404, "Workspace not found.")
    return org, workspace_principal(workspace.id), actor.user_id


def _options(org: str) -> dict[str, str]:
    # A free-form group member or a historic grant alone is not proof of an
    # active account. Directory suspension overrides even a retained role.
    people = {p.email: p for p in directory.people(org, include_inactive=True)}
    users = set(people) | {a.user_id for a in roles.list_assignments(org)}
    options = {}
    for user in sorted(users):
        person = people.get(user.lower())
        if _active(org, user, person):
            options[user_principal(user)] = (person and person.name) or user
    for group in groups.list_groups(org):
        if (group.org_id == org and group.kind == groups.FUNCTION
                and groups.valid_group_id(group.id) and group.id.isprintable()):
            options[group_principal(group.id)] = group.name or group.id
    for row in services.list_principals(org_id=org):
        name = row.get("name")
        if (row.get("org_id") == org and row.get("active") is True and not row.get("revoked_at")
                and isinstance(name, str) and services._NAME.fullmatch(name)):
            options[services.principal_id(name)] = name
    return options


def _grants(org: str, scope: str) -> list[Grant]:
    return [g for g in store.list_grants(org_id=org, securable=scope)
            if g.org_id == org and g.securable == scope and g.privilege == _PRIVILEGE
            and principal_kind(g.principal) in {"user", "group", "service"}]


def _reader(grant: Grant, options: dict[str, str]) -> WorkspaceReader:
    if grant.principal not in options:
        # Stale records must remain revocable without disclosing old identities.
        return WorkspaceReader(id=grant.id, principal=None, label=f"Unavailable {principal_kind(grant.principal)}")
    return WorkspaceReader(id=grant.id, principal=grant.principal, label=options[grant.principal])


def _audit(org: str, scope: str, actor: str, target: str, decision: str, grant_id: str = ""):
    def principal_hash(value: str) -> str:
        return hashlib.sha256(f"{org}\0{value}".encode()).hexdigest()

    actions.audit("workspace.catalog_read", scope, decision, actor=principal_hash(user_principal(actor)),
                  detail=f"{principal_kind(target)}={principal_hash(target)} grant={grant_id}")


@contextmanager
def _management(request: Request, workspace_id: str, response: Response, *, write: bool = False):
    response.headers["Cache-Control"] = "private, no-store"
    try:
        org, scope, actor = _admin(request, workspace_id)
        if not write:
            yield org, scope, actor
            return
        # The store revokes by unique tuple. Serialize lookup through mutation
        # across local workers so a stale request cannot delete a replacement.
        with reserve(f"workspace-readers:{scope}") as acquired:
            if not acquired:
                raise HTTPException(409, "Readers are changing. Refresh and try again.")
            yield org, scope, actor
    except HTTPException:
        raise
    except Exception:
        # Store exceptions may include principal names. A write can have
        # committed before the completion audit fails, so require a fresh read.
        raise HTTPException(503, "Unable to verify workspace readers. Refresh before retrying.") from None


@router.get(_PATH)
def list_workspace_readers(workspace_id: str, request: Request, response: Response) -> WorkspaceReaders:
    with _management(request, workspace_id, response) as (org, scope, _):
        options = _options(org)
        grants = _grants(org, scope)
        for grant in grants:
            if grant.source != "explicit":
                options.pop(grant.principal, None)
        readers = [_reader(g, options) for g in grants if g.source == "explicit"]
        return WorkspaceReaders(readers=readers,
                                options=[ReaderOption(principal=p, label=v) for p, v in options.items()])


@router.post(_PATH)
def add_workspace_reader(workspace_id: str, body: WorkspaceReaderRequest,
                         request: Request, response: Response) -> WorkspaceReader:
    with _management(request, workspace_id, response, write=True) as (org, scope, actor):
        target = body.principal
        options = _options(org)
        if target not in options:
            raise HTTPException(400, "Choose an active organization identity.")
        for grant in _grants(org, scope):
            if grant.principal == target:
                if grant.source != "explicit":
                    raise HTTPException(409, "This reader is managed elsewhere.")
                return _reader(grant, options)
        _audit(org, scope, actor, target, "grant_requested")
        grant = store.add_grant(target, scope, _PRIVILEGE, source="explicit", org_id=org)
        _audit(org, scope, actor, target, "granted", grant.id)
        return _reader(grant, options)


@router.delete(_PATH + "/{grant_id}")
def remove_workspace_reader(workspace_id: str, grant_id: str, request: Request, response: Response) -> dict[str, bool]:
    with _management(request, workspace_id, response, write=True) as (org, scope, actor):
        grant = next((g for g in _grants(org, scope) if g.id == grant_id and g.source == "explicit"), None)
        if not grant:
            raise HTTPException(404, "Reader grant not found.")
        _audit(org, scope, actor, grant.principal, "revoke_requested", grant.id)
        if not store.revoke_grant(grant.principal, scope, _PRIVILEGE, org_id=org):
            raise HTTPException(409, "Reader changed. Refresh and try again.")
        _audit(org, scope, actor, grant.principal, "revoked", grant.id)
        return {"removed": True}
