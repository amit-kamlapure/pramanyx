"""Invite a colleague — Settings ▸ Access's doors (audit R9, 2026-12-09; `identity/invites.py`). Making, listing and
withdrawing an invite is role administration; accepting one is the signed-in person's own act, for themselves.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

router = APIRouter(tags=["access"])


class _Make(BaseModel):
    role: str = Field(description="viewer · analyst (shown as Editor) · owner")
    note: str = Field(default="", max_length=200, description="Who it is for, in the maker's words — kept with it.")


class _Accept(BaseModel):
    code: str = Field(min_length=4, max_length=40)


def _who(request: Request) -> str:
    from pramanyx.security.authz import acting_person, get_principal
    return acting_person(get_principal(request))


@router.get("/access/invites")
def list_invites() -> dict:
    """Every invite with its state (open · used · withdrawn · expired), and whether sign-in is on — with no identity
    provider an invite cannot be made, and ``said`` says why."""
    from pramanyx.identity import invites
    return {**invites.state_of_sign_in(), "invites": invites.listing()}


@router.post("/access/invites", status_code=201)
def make_invite(body: _Make, request: Request) -> dict:
    """A one-time invite for a role. Its ``code`` is returned this once — the maker hands the link on; the platform
    sends nothing. Refused (409) while sign-in is off."""
    from pramanyx.identity import invites
    try:
        invite, code = invites.make(body.role, _who(request), note=body.note)
    except invites.InviteRefused as exc:
        raise HTTPException(status_code=409 if not invites.sign_in_on() else 422, detail=str(exc)) from exc
    return {**invite, "code": code}


@router.post("/access/invites/{invite_id}/withdraw")
def withdraw_invite(invite_id: str, request: Request) -> dict:
    from pramanyx.identity import invites
    try:
        return invites.withdraw(invite_id, _who(request))
    except invites.InviteRefused as exc:
        raise HTTPException(status_code=404 if "No such" in str(exc) else 409, detail=str(exc)) from exc


@router.post("/access/invites/accept")
def accept_invite(body: _Accept, request: Request) -> dict:
    """Redeem an invite for the person signed in: the role is theirs. Never for anyone else — the person comes from
    sign-in, never from the body."""
    from pramanyx.identity import invites
    from pramanyx.security.authz import get_principal
    principal = get_principal(request)
    if principal is None or not invites.sign_in_on():
        raise HTTPException(status_code=401, detail="Sign in first: an invite gives a role to the person signed in.")
    try:
        return invites.accept(body.code, principal.user_id)
    except invites.InviteRefused as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
