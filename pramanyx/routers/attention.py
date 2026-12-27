"""The attention budget's doors (the 2027 study §I; phase 2, P2-2) — the four ranking terms
published, each addressee's slots and what was held this week, and the slots a person sets.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel

from pramanyx.govern import attention as A
from pramanyx.security.authz import get_principal

router = APIRouter(tags=["attention"])


def _reviewer(request: Request, principal) -> bool:
    from pramanyx.org.context import current_org_id
    from pramanyx.rbac.agent_gate import is_agent_request
    from pramanyx.rbac.permissions import Permission
    from pramanyx.rbac.resolver import has_permission
    from pramanyx.security import delegation

    return bool(request and principal and principal.org_id == current_org_id()
                and principal.user_id and ":" not in principal.user_id
                and principal.user_id.lower() not in {"anonymous", "default", "person", "local operator", "*"}
                and not delegation.presented(request) and not is_agent_request(request)
                and has_permission(principal, Permission.ADMIN_MANAGE_ORG))


@router.get("/attention/terms")
def get_terms() -> dict:
    """The four triage terms, their weights and how each is read today — published so the
    hand-set weights can be argued with and moved."""
    return {"terms": list(A.TERMS), "default_slots_per_week": A.DEFAULT_SLOTS_PER_WEEK,
            "held_state": A.HELD_BUDGET,
            "note": ("a departure arrives one at a time, so the score cannot reorder what already left; "
                     "it rides every row and every hold, and a held row scoring above a departed one is the "
                     "measurement that moves the weights or the slots")}


@router.get("/attention/budget")
def get_budget(addressee: str = Query(..., description="a target (a channel) or a person the gate addresses"),
               request: Request = None, response: Response = None, principal=Depends(get_principal)) -> dict:
    if response is not None:
        response.headers["Cache-Control"] = "private, no-store"
    return A.budget_view(addressee, admin=_reviewer(request, principal))


@router.get("/attention/held")
def get_held(addressee: Optional[str] = None, limit: int = 100) -> dict:
    """What the budget held this week and why, newest first — the list, never a silence."""
    return {"week_start": A.week_start()[:10],
            "held": A.held_this_week(addressee, limit=max(1, min(int(limit), 500)))}


class SlotsBody(BaseModel):
    addressee: str
    slots: int


@router.post("/attention/slots")
def post_slots(body: SlotsBody, principal=Depends(get_principal), request: Request = None) -> dict:
    """A person sets an addressee's slots a week (0 holds everything unattended to that place)."""
    admin = _reviewer(request, principal)
    review = request.headers.get("X-Pramanyx-Budget-Review", "") if request else ""
    try:
        n = A.set_slots(body.addressee, body.slots, admin=admin, review=review)
    except PermissionError:
        raise HTTPException(status_code=403, detail="Delivery limit cannot be changed.")
    except A.ReviewChanged:
        raise HTTPException(status_code=409, detail="Refresh and review this delivery limit again.")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return A.budget_view(body.addressee, admin=admin) | {"set_to": n}
