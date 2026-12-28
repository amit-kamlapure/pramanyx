"""An appointment belongs to one published release. Its handoffs are the ownership record."""
from __future__ import annotations

import time

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictStr

from pramanyx.db.metric_snapshot import source_fingerprint
from pramanyx.identity import provisioning
from pramanyx.kernel import lifecycle
from pramanyx.kernel.ledger import ArtifactChanged, Ledger
from pramanyx.metastore.sync import accessible_catalog_ids
from pramanyx.ontology import release, release_journal
from pramanyx.ontology.edit_lock import serialized_edit
from pramanyx.org.context import current_org_id
from pramanyx.rbac import directory, offboarding, store
from pramanyx.rbac.agent_gate import is_agent_request
from pramanyx.rbac.permissions import Permission
from pramanyx.rbac.resolver import has_permission
from pramanyx.security import authz, service_principals
from pramanyx.util.time import now_iso_z
from pramanyx.workspace.catalog_access import Reader
from pramanyx.workspace.context import current_workspace_id

KIND = "ontology_release_handoff"
_CHANGED = "The active release or its owner changed. Refresh before assigning an owner."


class Assignment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    release_id: StrictStr = Field(min_length=1)
    version: StrictStr = Field(min_length=1)
    owner_id: StrictStr = Field(min_length=1, max_length=254)


class Handoff(BaseModel):
    from_owner: str | None
    to_owner: str
    by: str
    at: str


class Ownership(BaseModel):
    release_id: str = ""
    current_owner: str | None = None
    owner_needs_review: bool = Field(default_factory=bool, exclude_if=lambda flag: not flag)
    may_assign: bool = False
    version: str = ""
    handoffs: list[Handoff] = Field(default_factory=list)


class ReleaseReview(BaseModel):
    connection_id: str
    schema_name: str
    published: dict | None
    releases: list[dict]
    draft: list[dict]
    review_id: str
    checkpoint: dict | None
    ownership: Ownership


def _active(user: str, *, member: bool = False) -> bool:
    """As for workspace readers, a grant or group entry alone cannot establish an account."""
    if (not user or not user.isprintable() or any(c.isspace() for c in user) or ":" in user
            or user.lower() in {"anonymous", "*", "default", "person"}):
        return False
    org = current_org_id()
    person = directory.person(org, user)
    if (person and not person.active) or offboarding.disabled(org, user):
        return False
    if member and not ((person and person.email == user) or store.roles_for_user(org, user)):
        return False
    if not provisioning.allowed(org, user, int(time.time())):
        return False
    if member and provisioning.managed():
        try:
            provisioning.job_membership(org, user)  # requires an already verified identity
        except PermissionError:
            return False
    return True


def _eligible(user: str) -> bool:
    target = authz.Principal(user_id=user, org_id=current_org_id())
    return _active(user, member=True) and Reader(target, service=False, agent=False).permits(
        current_workspace_id())


def check_scope(request: Request) -> None:
    ws = current_workspace_id()
    headers = request.headers.getlist("x-pramanyx-workspace")
    params = request.query_params.getlist("workspace_id")
    if (len(headers) > 1 or len(params) > 1 or any(v != (ws or "") for v in headers + params)
            or any(len(request.headers.getlist(k)) > 1 for k in (authz.IDENTITY_ORG_HEADER, authz.IDENTITY_USER_HEADER))
            or any(len(request.query_params.getlist(k)) > 1 for k in ("connection_id", "schema_name"))):
        raise HTTPException(400, "Select one identity, workspace, connection and schema.")


def authority(request: Request, conn: str, *, write: bool = False) -> authz.Principal | None:
    """Only signed people with catalog access can see who took responsibility."""
    actor = authz.get_principal(request)
    if (service_principals.headers_present(request) or getattr(request.state, "agent_principal", None)
            or is_agent_request(request)):
        if not write:
            return None  # Keep the existing agent review, withholding appointment details.
        raise HTTPException(403, "Only a signed-in administrator can assign an owner.")
    if actor is None and not write and not authz.require_identity_enabled():
        return None
    if not actor or actor.org_id != current_org_id() or not _active(actor.user_id):
        raise HTTPException(403, "An active signed-in account is required.")
    if write and not has_permission(actor, Permission.ADMIN_MANAGE_ORG):
        raise HTTPException(403, "Only an organization administrator can assign an owner.")
    ws = current_workspace_id()
    authz.check_owner("connection", conn, actor)
    if not ws or not Reader(actor, service=False, agent=False).permits(ws):
        raise HTTPException(403, "Select a workspace you can access.")
    if conn not in (accessible_catalog_ids(ws) or set()):
        raise HTTPException(404, "Catalog unavailable in this workspace.")
    return actor


def _version(head: dict, handoff_id: str | None) -> str:
    # A workspace gates access to the release. Switching workspaces invalidates the
    # review even when both expose the same connection and the same publication.
    return source_fingerprint([current_org_id(), current_workspace_id(), head["natural_key"],
                               head["id"], handoff_id])


def _state(
    conn: str, schema: str, actor: authz.Principal, *, pending: bool = False,
) -> tuple[Ownership, dict | None, dict | None]:
    ledger = Ledger.default()
    head = ledger.artifact_latest(release._key(conn, schema))
    if not head:
        return Ownership(), None, None
    if (head["kind"] != release.KIND or head["conn_id"] != conn
            or lifecycle.state_of(head["payload"]) != "published"):
        raise HTTPException(409, _CHANGED)
    release_id = release.release_id(conn, schema, head["version"])
    key = f"{KIND}:{head['id']}"
    latest = None
    handoffs = []
    for row in ledger.iter_revisions(KIND, key):
        payload = row["payload"]
        if (row["conn_id"], payload["schema_name"], payload["release_id"]) != (conn, schema, release_id):
            raise HTTPException(409, _CHANGED)
        latest = latest or row
        handoffs.append(Handoff.model_validate(payload))
    state = Ownership(release_id=release_id, version=_version(head, latest and latest["id"]),
                      handoffs=handoffs, current_owner=handoffs[0].to_owner if handoffs else None,
                      may_assign=not pending and has_permission(actor, Permission.ADMIN_MANAGE_ORG))
    return state, head, latest


@serialized_edit
def review(conn: str, schema: str, actor: authz.Principal | None) -> ReleaseReview:
    result = release.review(conn, schema)
    release_id = (result["published"] or {}).get("id", "")
    if actor is None:
        return ReleaseReview(**result, ownership=Ownership(release_id=release_id))
    pending = (result["checkpoint"] or {}).get("phase") == "applying"
    state, _, _ = _state(conn, schema, actor, pending=pending)
    if state.release_id != release_id:
        raise HTTPException(409, _CHANGED)
    # An appointment survives a revoked grant. Keep the audit trail intact,
    # but flag the mismatch to administrators without disclosing why.
    if state.current_owner and has_permission(actor, Permission.ADMIN_MANAGE_ORG):
        state.owner_needs_review = not _eligible(state.current_owner)
    return ReleaseReview(**result, ownership=state)


@serialized_edit
def assign(conn: str, schema: str, request: Request, body: Assignment) -> Ownership:
    actor = authority(request, conn, write=True)
    if not actor:
        raise HTTPException(403, "Only a signed-in administrator can assign an owner.")
    try:
        release_journal.require_idle(conn, schema)
    except release.ReleaseRefused as exc:
        raise HTTPException(409, str(exc)) from None
    state, head, latest = _state(conn, schema, actor)
    if not head or body.release_id != state.release_id:
        raise HTTPException(409, _CHANGED)
    if not state.may_assign:
        raise HTTPException(403, "Only an organization administrator can assign an owner.")
    if body.version != state.version:
        # Only a retry of the last committed request can use a consumed version.
        if not (latest and latest["payload"]["reviewed"] == body.version
                and state.handoffs[0].by == actor.user_id and state.current_owner == body.owner_id
                and latest["payload"]["workspace_id"] == current_workspace_id()):
            raise HTTPException(409, _CHANGED)
    if not _eligible(body.owner_id):
        raise HTTPException(422, "Choose an active member who can read this workspace catalog.")
    if body.owner_id == state.current_owner:
        return state

    handoff = Handoff(from_owner=state.current_owner, to_owner=body.owner_id, by=actor.user_id, at=now_iso_z())
    key = f"{KIND}:{head['id']}"
    expected = {head["natural_key"]: head["version"]}
    if latest:
        expected[key] = latest["version"]
    try:
        # One append both appoints and audits. Check both heads in its transaction,
        # including the first-write-only constraint when there is no prior owner.
        written = Ledger.default().artifact_write(
            KIND, key, dict(handoff.model_dump(), workspace_id=current_workspace_id(),
                            schema_name=schema, release_id=state.release_id, reviewed=state.version),
            conn_id=conn, expected_versions=expected, create_with=None if latest else lambda db: None,
            lineage=[("release", head["id"], state.release_id)],
        )
    except ArtifactChanged:
        raise HTTPException(409, _CHANGED) from None
    except Exception:
        raise HTTPException(503, "Could not confirm the handoff. Refresh before retrying.") from None
    # Return the revision we committed even if another worker has already published.
    return Ownership(release_id=state.release_id, current_owner=body.owner_id, may_assign=True,
                     version=_version(head, written), handoffs=[handoff, *state.handoffs])
