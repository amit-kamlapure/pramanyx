"""Admin — the cross-user view (VA-10's second half, buildable once identity landed).

§3.5's table called this row "genuinely missing — no admin routes exist", and §6.4's
decided asymmetry IS the design here: counts, costs, error rates and role assignments
are admin-visible without ceremony, because metadata answers "is this deployment
healthy". Reading a prompt or a response body stays a BREAK-GLASS behind the existing
audited doors (the prompt-capture window, ``trace.payload_access``) — this router
deliberately adds no payload read of any kind.

Authorization rides the declarative table in ``pramanyx/rbac/policy.py`` like the rest
of the governance surface. Attribution honesty rides the usage report's own contract:
``user_id`` coverage is served beside the rows, so a deployment where identity is off
reads as "0% attributed", never as one busy user named "".
"""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

router = APIRouter(tags=["admin"])


@router.get("/admin/users")
def list_users(scan: int = Query(default=5000, ge=1, le=100_000)):
    """Every user this org's ledger or role table knows, with their usage.

    The union matters: a user with a role and no calls yet is real (they were
    granted something), and a user with calls and no role is real (the ledger saw
    them) — a view built from either side alone would silently drop the other.
    """
    from pramanyx.obs.usage import UNATTRIBUTED, usage_report
    from pramanyx.org.context import current_org_id
    from pramanyx.rbac.store import list_assignments
    from pramanyx.security import oidc
    from pramanyx.security.authz import require_identity_enabled

    org = current_org_id() or "default"
    report = usage_report(axes=("user_id",), scan=scan)

    users: dict[str, dict] = {}
    for row in report.rows:
        d = row.to_dict()
        uid = str(d.pop("user_id", "") or "")
        if not uid or uid == UNATTRIBUTED:
            # The rollup keys a missing user as the UNATTRIBUTED placeholder, not "" —
            # the live drive caught this route rendering that placeholder as a user
            # with 3,167 calls. It belongs in the count below, never in the roster.
            continue
        users[uid] = {"user_id": uid, "roles": [], **d}

    for assignment in list_assignments(org):
        entry = users.setdefault(
            assignment.user_id,
            {"user_id": assignment.user_id, "roles": [], "calls": 0, "failures": 0,
             "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0,
             "calls_without_usage": 0, "unpriced_calls": 0, "cost_usd": 0.0,
             "cost_is_complete": True, "mean_ms": 0.0, "failure_rate": 0.0})
        entry["roles"].append(assignment.role)

    unattributed = report.unattributed.get("user_id", 0)
    return {
        "org_id": org,
        "users": sorted(users.values(), key=lambda u: (-u["calls"], u["user_id"])),
        "total_calls": report.total_calls,
        "unattributed_calls": unattributed,
        "coverage": (round(1 - unattributed / report.total_calls, 3)
                     if report.total_calls else 0.0),
        # Why attribution might be empty, stated rather than inferred by the reader.
        "identity_required": require_identity_enabled(),
        "oidc_configured": oidc.configured(),
    }


def require_deployment_admin(request: Request, response: Response) -> None:
    """Rolling backups span tenants. An owner in another org cannot inspect them."""
    from pramanyx.org.context import DEFAULT_ORG_ID, current_org_id
    from pramanyx.rbac.permissions import Permission
    from pramanyx.rbac.resolver import has_permission
    from pramanyx.security.authz import get_principal, require_identity_enabled

    principal = get_principal(request)
    if principal is None and require_identity_enabled():
        raise HTTPException(401, "Sign in to administer recovery.")
    if (current_org_id() != DEFAULT_ORG_ID or (principal and principal.org_id != DEFAULT_ORG_ID)
            or not has_permission(principal, Permission.ADMIN_MANAGE_ORG)):
        raise HTTPException(403, "Recovery requires a deployment administrator.")
    response.headers["Cache-Control"] = "no-store"


class RecoverySchedule(BaseModel):
    verify: Literal["off", "daily", "weekly"]
    rehearse: Literal["off", "daily", "weekly"]
    revision: str = Field(max_length=32)


class RecoveryAction(BaseModel):
    action: Literal["backup", "verify", "rehearse", "schedule"]
    schedule: RecoverySchedule | None = None
    name: str = Field(default="", max_length=255)
    digest: str = Field(default="", max_length=64)


@router.get("/admin/recovery", dependencies=[Depends(require_deployment_admin)])
def recovery_status():
    """Backup inventory and recent recovery actions. No stored paths or payloads."""
    from pramanyx.db import recovery

    try:
        return {**recovery.inventory(), "history": recovery.history()}
    except recovery.Refused as exc:
        raise HTTPException(409, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(503, "Cannot read the backup inventory or audit history.") from exc


@router.post("/admin/recovery", dependencies=[Depends(require_deployment_admin)])
def recovery_action(body: RecoveryAction):
    """Take a backup, run an isolated check or set the automatic check schedule."""
    import re

    from pramanyx.db import backups, recovery

    if (body.action == "schedule") != (body.schedule is not None):
        raise HTTPException(422, "Only schedule changes require verification and rehearsal frequencies.")
    if body.action in ("backup", "schedule"):
        if body.name or body.digest:
            raise HTTPException(422, "This action takes no existing backup name or digest.")
    elif not backups._FOLDER_RX.fullmatch(body.name) or not re.fullmatch("[0-9a-f]{64}", body.digest):
        raise HTTPException(422, "Select a listed backup and its manifest digest.")
    try:
        return recovery.run(body.action, body.name, body.digest,
                            schedule=body.schedule.model_dump() if body.schedule else None)
    except Exception as exc:
        raise HTTPException(503, "Cannot confirm the recovery audit record. Refresh before retrying.") from exc
