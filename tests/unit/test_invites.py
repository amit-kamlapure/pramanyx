"""Invite a colleague (audit R9; `identity/invites.py`): a one-time code for a role, made by role administration, redeemed
by the signed-in person for themselves — refused, with its sentence, while sign-in is off. The platform sends nothing."""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from pramanyx.identity import invites as I
from pramanyx.org.context import current_org_id
from pramanyx.rbac.store import list_assignments


@pytest.fixture
def sign_in(monkeypatch):
    monkeypatch.setattr("pramanyx.security.oidc.configured", lambda: True)


def _roles(user: str) -> list[str]:
    return [a.role for a in list_assignments(current_org_id()) if a.user_id == user]


def test_with_sign_in_off_no_invite_is_made_and_the_sentence_says_why(monkeypatch):
    monkeypatch.setattr("pramanyx.security.oidc.configured", lambda: False)
    with pytest.raises(I.InviteRefused, match="Invites need sign-in turned on"):
        I.make("viewer", "user:ana")
    assert I.state_of_sign_in()["sign_in_on"] is False


def test_an_invite_gives_its_role_once_to_the_signed_in_person_and_keeps_its_history(sign_in):
    invite, code = I.make("analyst", "user:ana", note="for Bo")
    assert invite["state"] == "open" and invite["role_words"] == "Editor" and "code_hash" not in invite
    bo = f"bo{uuid.uuid4().hex[:6]}@example.com"
    used = I.accept(code.lower(), bo)                     # case does not matter: a code read off one screen
    assert used["state"] == "used" and used["used_by"] == bo
    assert "analyst" in _roles(bo)
    with pytest.raises(I.InviteRefused, match="already used"):
        I.accept(code, f"eve{uuid.uuid4().hex[:6]}@example.com")
    listed = next(i for i in I.listing() if i["id"] == invite["id"])
    assert listed["state"] == "used" and "code_hash" not in listed


def test_a_withdrawn_or_wrong_code_gives_nothing(sign_in):
    invite, code = I.make("viewer", "user:ana")
    I.withdraw(invite["id"], "user:ana")
    who = f"x{uuid.uuid4().hex[:6]}@example.com"
    with pytest.raises(I.InviteRefused, match="withdrawn"):
        I.accept(code, who)
    with pytest.raises(I.InviteRefused, match="not right"):
        I.accept("ZZZZZZZZZZ", who)
    assert _roles(who) == []


def test_the_doors_with_the_body_the_page_sends(sign_in, monkeypatch):
    """Settings ▸ Access sends ``{role, note}`` to make one and ``{code}`` to accept; the person accepting comes from
    sign-in, never from the body."""
    from pramanyx.routers import invites as R
    app = FastAPI()
    app.include_router(R.router)
    client = TestClient(app)
    who = f"cy{uuid.uuid4().hex[:6]}@example.com"
    monkeypatch.setattr("pramanyx.security.authz.get_principal", lambda request: None)
    made = client.post("/access/invites", json={"role": "viewer", "note": "for Cy"})
    assert made.status_code == 201 and len(made.json()["code"]) == 10
    assert client.post("/access/invites/accept", json={"code": made.json()["code"]}).status_code == 401
    monkeypatch.setattr("pramanyx.security.authz.get_principal", lambda request: SimpleNamespace(user_id=who))
    got = client.post("/access/invites/accept", json={"code": made.json()["code"], "user_id": "someone-else"})
    assert got.status_code == 200 and got.json()["used_by"] == who and "viewer" in _roles(who)
    assert _roles("someone-else") == []
    listed = client.get("/access/invites").json()
    assert listed["sign_in_on"] is True and any(i["id"] == made.json()["id"] for i in listed["invites"])
    monkeypatch.setattr("pramanyx.security.oidc.configured", lambda: False)
    refused = client.post("/access/invites", json={"role": "viewer", "note": ""})
    assert refused.status_code == 409 and "Invites need sign-in turned on" in refused.json()["detail"]
