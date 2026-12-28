"""One encrypted proposal per workspace. The reviewer sees aggregate evidence, never the private replay."""
from __future__ import annotations

import hashlib
import json
import os
import time
import uuid

from fastapi import HTTPException

from pramanyx.kernel import agents
from pramanyx.secretvault import decrypt_secret, encrypt_secret, is_encrypted
from pramanyx.training import runs

_STORE = "ml_release_reviews"


def _key(reader):
    return hashlib.sha256(json.dumps(reader.scope[:2]).encode()).hexdigest()


def _designated(reader):
    org, ws, _, _ = reader.scope
    try:
        people = json.loads(os.environ.get("PRAMANYX_ML_REVIEWERS", "{}"))[org][ws]
        if isinstance(people, list) and all(isinstance(p, str) and p.strip() == p and p for p in people):
            return {"user:" + person for person in people}
    except (ValueError, KeyError, TypeError):
        return set()
    return set()


def _read(reader):
    sealed = agents._ledger().kv_get(_STORE, _key(reader))
    if not sealed:
        return None, {}
    try:
        proposal = json.loads(decrypt_secret(sealed)) if is_encrypted(sealed) else {}
        if proposal["scope"] == list(reader.scope[:2]):
            return sealed, proposal
    except (KeyError, ValueError, TypeError):
        raise HTTPException(409, "Cannot verify this workspace's release review.") from None
    raise HTTPException(409, "Cannot verify this workspace's release review.")


def _write(reader, old, proposal):
    ledger = agents._ledger()
    sealed = encrypt_secret(json.dumps(proposal))
    if not is_encrypted(sealed):
        raise HTTPException(503, "Cannot secure a model review.")
    if old:
        # Retain each superseded encrypted revision without copying private replay details.
        ledger.kv_put_if_absent(_STORE + "_archive", hashlib.sha256(old.encode()).hexdigest(), old)
    written = (ledger.kv_replace_if(_STORE, _key(reader), old, sealed) if old else
               ledger.kv_put_if_absent(_STORE, _key(reader), sealed))
    if not written:
        raise HTTPException(409, "Another release review changed. Refresh before continuing.")


def _current(p, stamp, conn):
    return (p.get("stamp") == stamp and p.get("connection") == conn
            and p["created"] <= time.time() < p["expires"])


def _eligible(reader, p):
    from pramanyx.rbac import Permission
    from pramanyx.rbac.roles import role_permissions
    from pramanyx.rbac.store import roles_for_user

    # Check explicit assignments again at commit. Never rely on the reviewer's old session.
    allowed = set()
    for person in _designated(reader) - set(p["excluded"]):
        roles = roles_for_user(reader.scope[0], person.removeprefix("user:"))
        if any(Permission.ADMIN_MANAGE_ORG in role_permissions(role) for role in roles):
            allowed.add(person)
    return allowed


def _authority(org, owner):
    """Bind authority to the actual role grants and directory generation, even after reactivation."""
    from pramanyx.identity import provisioning
    from pramanyx.rbac import Permission, directory
    from pramanyx.rbac.roles import role_permissions
    from pramanyx.rbac.store import assignments_for_user
    from pramanyx.security import service_principals, sessions

    person = owner.removeprefix("user:")
    if not person or person.startswith(service_principals.PREFIX) or not owner.startswith("user:"):
        return None
    try:
        assignments = assignments_for_user(org, person)
        permissions = {p for grant in assignments for p in role_permissions(grant.role)}
        if not {Permission.ADMIN_MANAGE_ORG, Permission.RESOURCE_WRITE,
                Permission.RESOURCE_READ, Permission.ANALYSIS_RUN}.issubset(permissions):
            return None
        member = directory.person(org, person)
        if member and not member.active:
            return None
        generation = ""
        if provisioning.managed() or os.getenv("PRAMANYX_DEPLOYMENT_ORG"):
            generation = provisioning.job_membership(org, person)
            if generation and not member:
                return None
    except PermissionError:
        return None
    grants = [(g.role, g.created_at) for g in assignments]
    return hashlib.sha256(json.dumps([org, person, grants, generation, sessions._binding()]).encode()).hexdigest()


def _approved(reader, p):
    reviewer = p.get("reviewer")
    return bool(not p.get("rejected") and reviewer and reviewer in _eligible(reader, p)
                and p.get("reviewer_authority") and p["reviewer_authority"] == _authority(reader.scope[0], reviewer))


def revalidate(reader, conn, stamp, proposal):
    """Recheck the signed proposal on both sides of the MLflow write, under its lock."""
    from pramanyx.db.connection import result_cache_tenancy

    _, current = _read(reader)
    if (not reader.personal_release or not reader.traces or not proposal or current != proposal
            or not _current(current, stamp, conn) or reader.scope[2] != current["requester"]
            or not current.get("requester_authority")
            or current["requester_authority"] != _authority(reader.scope[0], reader.scope[2])
            or (result_cache_tenancy() or "") != reader.scope[3] or not _approved(reader, current)):
        raise HTTPException(409, "The release authority changed. Request a new review.")


def visible(reader, conn, stamp):
    _, p = _read(reader)
    if not reader.personal_release or not p or p.get("cancelled") or not _current(p, stamp, conn):
        return None
    owner = reader.scope[2]
    if owner != p["requester"] and owner not in _eligible(reader, p):
        return None
    signed = _approved(reader, p)
    return {k: p[k] for k in ("id", "action", "from_version", "to_version", "gate", "expires",
                               "from_checkpoint", "to_checkpoint", "requester")} | {
        "report_id": p["report"] if owner == p["requester"] else "",
        "approved": signed, "declined": bool(p.get("rejected")), "mine": owner == p["requester"],
        "can_review": owner != p["requester"] and not signed and not p.get("rejected")}


def cancel(reader, conn, stamp, request_id):
    from pramanyx.evals import deployment, model_registry

    with model_registry.registry(*reader.scope[:2]):
        old, p = _read(reader)
        if (not p or p["id"] != request_id or p.get("rejected") or not _current(p, stamp, conn)
                or deployment.routing_stamp(reader, conn) != stamp):
            raise HTTPException(409, "This proposal is no longer active.")
        if not reader.personal_release or reader.scope[2] != p["requester"] or not reader.traces:
            raise HTTPException(403, "Only the requester can cancel a release request.")
        p.update(cancelled=time.time(), rejected=True)
        _write(reader, old, p)
    return {"action": "Cancelled"}


def decide(reader, conn, stamp, request_id, approve):
    old, p = _read(reader)
    if (not p or p.get("rejected") or p["id"] != request_id or not _current(p, stamp, conn)
            or _approved(reader, p)):
        raise HTTPException(409, "This release request is no longer pending.")
    authority = _authority(reader.scope[0], reader.scope[2])
    if not reader.personal_release or not authority or reader.scope[2] not in _eligible(reader, p) or not reader.traces:
        raise HTTPException(403, "An independent designated ML reviewer is required.")
    if p.get("reviewer"):
        # A replacement decision invalidates stale confirmation buttons.
        p["id"] = uuid.uuid4().hex
    p.update(reviewer=reader.scope[2], reviewer_authority=authority, decided=time.time(), rejected=not approve)
    _write(reader, old, p)
    return {"action": "Approved" if approve else "Declined"}


def request_or_confirm(reader, conn, stamp, live, destination, versions, action, report, gate, review_id):
    requester = reader.scope[2]
    authority = _authority(reader.scope[0], requester)
    if not reader.personal_release or not authority or not reader.traces:
        raise HTTPException(403, "Sign in as an administrator to request a trained-model release.")
    excluded = {requester}
    for m in runs.models():
        if m["artifact_id"] in (live.release["publication"], destination.release["publication"]):
            for person in (m.get("trained_by"), m.get("published_by")):
                if not person:
                    raise HTTPException(409, "Missing trainer or publisher identity.")
                excluded.add("user:" + person)
    if not _eligible(reader, {"excluded": excluded}):
        raise HTTPException(409, "Designate an independent ML reviewer for this workspace first.")
    old, p = _read(reader)
    binding = {"scope": list(reader.scope[:2]), "connection": conn, "stamp": stamp,
                   "requester": requester, "requester_authority": authority, "excluded": sorted(excluded), "action": action, "report": report, "gate": gate,
                   "policy": hashlib.sha256(reader.scope[3].encode()).hexdigest(),
                   "previous": live.version, "version": destination.version,
                   "from_checkpoint": live.release["checkpoint"], "to_checkpoint": destination.release["checkpoint"],
                   "from_version": versions[0], "to_version": versions[1]}
    if review_id and (not p or p.get("id") != review_id or p.get("rejected") or not _current(p, stamp, conn)):
        raise HTTPException(409, "This review changed or expired. Refresh before applying a release.")
    if p and p["stamp"] == stamp and time.time() < p["expires"] and not p.get("rejected"):
        if not all(p.get(k) == v for k, v in binding.items()):
            raise HTTPException(409, "A different release is under review. Resolve that review first.")
        if p.get("reviewer"):
            if not _approved(reader, p):
                raise HTTPException(409, "Reviewer access changed. Refresh history and obtain a fresh approval.")
            if review_id:
                return p
            raise HTTPException(409, "Refresh the ML review before applying this release.")
        raise HTTPException(409, "Waiting for independent ML review.")
    now = time.time()
    _write(reader, old, dict(**binding, id=uuid.uuid4().hex, created=now, expires=now + 3600))
    return None
