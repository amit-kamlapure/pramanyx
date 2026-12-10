"""Invite a colleague (audit R9, 2026-12-09; the owner: "build; works when sign-in is on; the platform sends no email").

The audit's new user looked for a way to bring a colleague in and found only "Assign a role" to a typed user id. An
invite is a one-time code for a role, made by a person who manages roles: they hand the link to their colleague
themselves (the platform sends nothing), the colleague opens it, signs in with the organisation's identity provider,
and the role is theirs. Each side is proven by the person holding it: only who was given the link has the code, and
only the signed-in person can redeem it, for themselves.

It needs sign-in: with no identity provider there is nobody to give a role to — every request is the install's one
operator — so making one is refused with that sentence, and the Access page says it before anyone tries.

An invite is a ledger artifact (kind ``access_invite``), one per invite, its versions kept: made, used (by whom, when)
or withdrawn (by whom) — superseded, never deleted. Only the code's hash is kept; the code is returned once, to the
person who made it. It works for :data:`DAYS` days and once.
"""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from pramanyx.org.context import current_org_id

KIND = "access_invite"
#: How long an invite works.
DAYS = 7
#: No 0/O, 1/I/L: a code may be read off one screen and typed into another.
_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
#: Said wherever an invite cannot be made because nobody can sign in.
NEEDS_SIGN_IN = ("Invites need sign-in turned on: with no identity provider every request is the install's one operator, "
                 "so there is nobody to give a role to. Turn sign-in on (PRAMANYX_OIDC_ISSUER and its audience), then "
                 "invite.")


class InviteRefused(ValueError):
    """The door said no, and why — the person's to read."""


def sign_in_on() -> bool:
    """Whether a person can sign in here — an identity provider is configured."""
    from pramanyx.security import oidc
    return oidc.configured()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(at: datetime) -> str:
    return at.isoformat(timespec="seconds")


def normalise(code: str) -> str:
    return "".join(ch for ch in str(code or "").upper() if ch.isalnum())


def _hash(code: str) -> str:
    return hashlib.sha256(normalise(code).encode()).hexdigest()


def _ledger():
    from pramanyx.kernel.ledger import Ledger
    return Ledger.default()


def _view(art: dict, now: Optional[datetime] = None) -> dict:
    p = dict(art.get("payload") or {})
    p.pop("code_hash", None)
    at = (now or _now()).isoformat(timespec="seconds")
    p["state"] = ("used" if p.get("used_by") else "withdrawn" if p.get("withdrawn_by")
                  else "expired" if str(p.get("expires_at") or "") < at else "open")
    return p


def make(role: str, by: str, *, note: str = "", now: Optional[datetime] = None) -> tuple[dict, str]:
    """A new invite for ``role``, made by ``by``; returns it and its code — the code once, for the maker to hand on."""
    from pramanyx.rbac.roles import get_role, is_builtin_role
    if not sign_in_on():
        raise InviteRefused(NEEDS_SIGN_IN)
    role = (role or "").strip().lower()
    if not is_builtin_role(role):
        raise InviteRefused(f"There is no role “{role}”.")
    at = now or _now()
    code = "".join(secrets.choice(_ALPHABET) for _ in range(10))
    invite_id = "inv_" + secrets.token_hex(6)
    payload = {"id": invite_id, "role": role, "role_words": get_role(role).display if get_role(role) else role,
               "note": (note or "")[:200], "made_by": by, "made_at": _iso(at),
               "expires_at": _iso(at + timedelta(days=DAYS)), "code_hash": _hash(code),
               "used_by": "", "used_at": "", "withdrawn_by": "", "withdrawn_at": ""}
    _ledger().artifact_write(KIND, f"{KIND}:{invite_id}", payload, lineage=[("invited_as", role, by)])
    return _view({"payload": payload}, at), code


def listing(now: Optional[datetime] = None) -> list[dict]:
    """Every invite of this organisation, newest first, each with its state: open · used · withdrawn · expired."""
    return [_view(a, now) for a in _ledger().artifacts_of_kind(KIND, org_id=current_org_id(), limit=200)]


def _latest(invite_id: str) -> Optional[dict]:
    art = _ledger().artifact_latest(f"{KIND}:{invite_id}")
    return dict(art.get("payload") or {}) if art else None


def withdraw(invite_id: str, by: str, now: Optional[datetime] = None) -> dict:
    p = _latest(invite_id)
    if p is None:
        raise InviteRefused("No such invite.")
    if p.get("used_by"):
        raise InviteRefused(f"It was already used by {p['used_by']}; take the role away in Access instead.")
    p.update(withdrawn_by=by, withdrawn_at=_iso(now or _now()))
    _ledger().artifact_write(KIND, f"{KIND}:{invite_id}", p, lineage=[("withdrawn_by", by, None)])
    return _view({"payload": p}, now)


def accept(code: str, person: str, now: Optional[datetime] = None) -> dict:
    """Redeem a code for ``person`` — the signed-in person, for themselves: the role is theirs in this organisation."""
    from pramanyx.rbac.store import assign_role
    who = str(person or "").strip()
    if not who:
        raise InviteRefused("Sign in first: an invite gives a role to the person signed in.")
    at = now or _now()
    want = _hash(code)
    for art in _ledger().artifacts_of_kind(KIND, org_id=current_org_id(), limit=500):
        p = dict(art.get("payload") or {})
        if p.get("code_hash") != want:
            continue
        state = _view({"payload": p}, at)["state"]
        if state != "open":
            raise InviteRefused({"used": "That invite was already used.", "withdrawn": "That invite was withdrawn.",
                                 "expired": "That invite has expired. Ask for a new one."}[state])
        assign_role(current_org_id(), who, p["role"])
        p.update(used_by=who, used_at=_iso(at))
        _ledger().artifact_write(KIND, f"{KIND}:{p['id']}", p, lineage=[("used_by", who, p["role"])])
        return _view({"payload": p}, at)
    raise InviteRefused("That invite code is not right. Check the link, or ask for a new one.")


def state_of_sign_in() -> dict[str, Any]:
    return {"sign_in_on": sign_in_on(), "said": "" if sign_in_on() else NEEDS_SIGN_IN, "days": DAYS}


__all__ = ["DAYS", "InviteRefused", "KIND", "NEEDS_SIGN_IN", "accept", "listing", "make", "sign_in_on",
           "state_of_sign_in", "withdraw"]
