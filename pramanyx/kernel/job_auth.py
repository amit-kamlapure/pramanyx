"""The authority a job runs on — written once, when it is submitted (Track C1).

A job outlives the request that started it: it queues, runs, pauses, resumes after a restart. Until
2026-11-06 the job row carried its organisation and nothing else (``jobs.org_id``), so nobody could
say whose authority a running job was spending, with which roles, under which policy — and nothing
could re-check it later. The 10× program's Track C (`docs/TENX_PROGRAM_2026-11-05.md` §3) puts that
authority on the row, immutably; C2 will re-evaluate it at every effect (a send, an export, an action).

What is recorded, and nothing more than is known:

* ``person`` — who the job acts for: the identified caller when identity is enforced; the install's
  operator when it is not (one person owns the install); EMPTY when identity is enforced and no
  request named anyone — a clock, boot recovery, the platform itself. Empty is said, never filled in.
* ``org`` — the tenant the job runs in (the same value as ``jobs.org_id``).
* ``verified_by`` — how the person was known: ``oidc``, ``service principal``, ``proxy`` (a declared
  authenticating proxy), ``sign-in off`` (the operator, unverified by design), or ``none``.
* ``roles`` — the person's roles at submit; ``[]`` when there is no person.
* ``policy`` — the version of the route permission table (:func:`pramanyx.rbac.policy.policy_version`),
  so a later check can tell the rules changed under a waiting job.
* ``purpose`` — the job's kind; ``at`` — when the authority was taken.
"""
from __future__ import annotations

from typing import Optional


def job_auth_context(kind: str, org_id: Optional[str] = None) -> dict:
    """The authority a job submitted NOW runs on, from the request (or its absence) in context."""
    from pramanyx.org.context import current_actor, current_org_id, current_user_id
    from pramanyx.rbac.policy import policy_version
    from pramanyx.security.authz import Principal, identity_from_proxy, local_operator, require_identity_enabled
    from pramanyx.security.service_principals import PREFIX
    from pramanyx.util.time import now_iso_z

    org = org_id or current_org_id()
    if not require_identity_enabled():
        person, verified_by = current_actor() or local_operator(), "sign-in off"
    else:
        person = current_user_id()
        if not person:
            verified_by = "none"
        elif person.startswith(PREFIX):
            verified_by = "service principal"
        else:
            from pramanyx.security import oidc
            verified_by = "oidc" if oidc.configured() else "proxy" if identity_from_proxy() else "none"
    roles: list[str] = []
    if person:
        from pramanyx.rbac.resolver import resolve_roles
        roles = resolve_roles(Principal(user_id=person, org_id=org) if require_identity_enabled() else None)
    directory = {}
    if verified_by == "oidc":
        from pramanyx.cloud.boundary import hosted
        from pramanyx.identity.provisioning import job_membership, managed
        if managed():
            directory = _directory_stamp(org, person)
        elif hosted() and kind in {"cloud_metric", "incremental_pipeline"}:
            directory["membership"] = job_membership(org, person)
    return {**directory, "person": person, "org": org, "verified_by": verified_by, "roles": roles,
            "policy": policy_version(), "purpose": kind, "at": now_iso_z()}


def _directory_stamp(org: str, person: str) -> dict:
    """A membership generation and team snapshot for a managed person's job."""
    import hashlib
    import json
    from pramanyx.identity.provisioning import job_membership
    from pramanyx.rbac.groups import groups_of
    from pramanyx.security.sessions import session_identity_binding

    groups = groups_of(org, f"user:{person}")
    return {"membership": job_membership(org, person), "identity_binding": session_identity_binding(),
            "team_version": hashlib.sha256(json.dumps(sorted(groups)).encode()).hexdigest()}


def require_job_identity(auth: dict | None, org: str) -> None:
    """Check again on dequeue and at departure. An old job never resumes on a new login."""
    from pramanyx.identity.provisioning import managed
    from pramanyx.rbac.resolver import resolve_roles
    from pramanyx.security.authz import Principal

    stamped = isinstance(auth, dict) and "identity_binding" in auth
    if not stamped and not managed():
        return
    if not isinstance(auth, dict) or auth.get("error") or auth.get("org") != org:
        raise PermissionError("The job's directory authority is unavailable.")
    # Clocks have their own declarer checks. They are distinct from a failed capture.
    method, person = auth.get("verified_by"), auth.get("person")
    if not stamped and ((method == "none" and not person) or (method == "service principal" and person)):
        return
    if not person or method != "oidc" or not stamped:
        raise PermissionError("A managed job needs a verified directory identity.")
    try:
        current = _directory_stamp(org, person)
        roles = resolve_roles(Principal(user_id=person, org_id=org))
    except Exception as exc:
        raise PermissionError("The job owner's directory membership cannot be verified.") from exc
    if any(auth.get(key) != value for key, value in current.items()) or sorted(roles) != sorted(auth.get("roles") or []):
        raise PermissionError("The job owner's membership or permissions changed. Submit new work after sign-in.")
