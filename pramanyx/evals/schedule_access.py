"""Reauthorize unattended evaluations from live membership and permission records."""
from __future__ import annotations

import os
from contextlib import contextmanager

from pramanyx.cloud.boundary import hosted
from pramanyx.evals import deployment
from pramanyx.kernel.job_auth import job_auth_context
from pramanyx.licensing import Capability, has_capability
from pramanyx.org import context
from pramanyx.orgsettings.allows import allows
from pramanyx.rbac import Permission
from pramanyx.security import authz
from pramanyx.workspace.context import current_workspace_id, workspace_scope

_REQUIRED = {Permission.RESOURCE_READ, Permission.ANALYSIS_RUN, Permission.RESOURCE_WRITE}


class Refused(Exception):
    """Only fixed, user-safe reasons may cross the controls boundary."""


def _person(org, owner):
    from pramanyx.identity import provisioning
    from pramanyx.rbac import directory
    from pramanyx.rbac.roles import role_permissions
    from pramanyx.rbac.store import roles_for_user
    from pramanyx.security import oidc

    auth = job_auth_context("production_eval")
    auth.pop("at")
    actor = context.current_actor()
    pinned = os.getenv("PRAMANYX_DEPLOYMENT_ORG")
    if (not actor or actor == "anonymous" or actor != auth["person"] or org != auth["org"]
            or (pinned is not None and pinned != org)):
        raise Refused("The schedule owner or organization could not be confirmed.")
    if not authz.require_identity_enabled():
        if (hosted() or pinned is not None or provisioning.managed() or context.current_user_id()
                or actor != authz.local_operator() or owner != "local:" + actor):
            raise Refused("Only the local operator can schedule when sign-in is off.")
        return None, auth

    if (owner != "user:" + actor or context.current_user_id() != actor
            or auth["verified_by"] != "oidc" or not oidc.audience()):
        raise Refused("Scheduling requires a verified personal sign-in.")
    if hosted() and (not pinned or not oidc.hosted()):
        raise Refused("The hosted sign-in configuration cannot be verified.")
    # Read assignments directly. The interactive resolver may supply a default
    # role on missing membership or a store error. A clock must never do so.
    roles = roles_for_user(org, actor)
    permissions = {p for role in roles for p in role_permissions(role)}
    if roles != auth["roles"] or not _REQUIRED.issubset(permissions):
        raise Refused("Scheduling requires assigned read, analysis and write permissions.")
    member = directory.person(org, actor)
    if member and not member.active:
        raise Refused("The schedule owner is inactive.")
    auth["directory"] = bool(member)
    auth["issuer"] = [oidc.issuer(), oidc.audience(), os.getenv("PRAMANYX_OIDC_ORG_CLAIM")]
    if pinned or provisioning.managed():
        # Also consult tombstones after SCIM is switched off. A suspension and
        # reactivation changes the cutoff even when the same roles are restored.
        auth["membership"] = provisioning.job_membership(org, actor)
        if auth["membership"] and not member:
            raise Refused("Directory membership could not be confirmed.")
    return authz.Principal(user_id=actor, org_id=org), auth


def authority(scope, conn):
    """Same check at submission, before each case and before saving its report."""
    from pramanyx.automations.scheduler import production_eval_clock_running
    from pramanyx.db.connection import result_cache_tenancy
    from pramanyx.llm import provider
    from pramanyx.metastore import accessible_catalog_ids
    from pramanyx.workspace.store import get_workspace

    if not production_eval_clock_running():
        raise Refused("Production schedules require a running evaluation heartbeat on an always-on server.")
    org, workspace, owner, policy = scope
    if not org or not workspace or org != context.current_org_id() or workspace != current_workspace_id():
        raise Refused("Select the original organization and workspace.")
    principal, auth = _person(org, owner)
    ws = get_workspace(workspace)
    if (not ws or ws.org_id != org or conn not in (accessible_catalog_ids(workspace) or set())
            or not authz.authorize_resource("connection", conn, principal)
            or not has_capability(Capability.EVAL_SUITE, conn_id=conn, workspace_id=workspace)):
        raise Refused("Workspace or connection access could not be confirmed.")
    if ((principal and not policy.startswith("rp:")) or policy.startswith("rp-blocked:")
            or (result_cache_tenancy() or "") != policy):
        raise Refused("The read policy changed or could not be verified.")
    if not allows("scheduled_model_work"):
        raise Refused("Enable scheduled model work in Organization settings to schedule a replay.")
    live = deployment.route(conn)
    fallbacks = () if provider._flag("PRAMANYX_FALLBACK_DISABLED") else provider._fallback_backends()
    if live.backend in provider.SIGN_IN_BACKENDS or set(provider.SIGN_IN_BACKENDS).intersection(fallbacks):
        raise Refused("Unattended replay cannot use personal sign-in on the primary or fallback route.")
    if not live.model or not deployment.binding_current(org, live):
        raise Refused("Confirm a working organization route in inference settings before scheduling.")
    return deployment._digest(auth, scope, conn, live.version, fallbacks)


@contextmanager
def acting(scope):
    """The stored owner only supplies identity. Reauthorize before reading any workload."""
    org, workspace, owner, _ = scope
    mode, _, actor = owner.partition(":")
    signed = authz.require_identity_enabled()
    if not org or not workspace or not actor or mode != ("user" if signed else "local"):
        raise Refused("Sign-in mode or schedule owner changed.")
    with context.using_org(org), workspace_scope(workspace):
        actor_token = context.set_actor(actor)
        user_token = context.set_user_id(actor if signed else "")
        try:
            yield
        finally:
            context.reset_user_id(user_token)
            context.reset_actor(actor_token)
