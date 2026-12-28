"""Disposable workspace grants for unattended Fabric field reads."""
from uuid import uuid4

import pytest
from fastapi import HTTPException

from pramanyx.metastore import store
from pramanyx.org.context import using_org
from pramanyx.pipeline import fabric_refresh as refresh, runner
from pramanyx.rbac import groups
from pramanyx.rbac.store import assign_role
from pramanyx.security import service_principals as services
from pramanyx.security.authz import Principal
from pramanyx.util.time import now_iso_z
from pramanyx.workspace.context import workspace_scope
from pramanyx.workspace.store import create_workspace


@pytest.fixture
def signed(monkeypatch):
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    monkeypatch.setenv("PRAMANYX_RBAC_AUTO_BOOTSTRAP", "0")
    with using_org("fixture-" + uuid4().hex) as org:
        user = "person@example.invalid"
        assign_role(org, user, "analyst")
        ws = create_workspace("Payments", connection_ids=["payments"]).id
        with workspace_scope(ws):
            yield Principal(user, org), ws


def started():
    return dict(claim=("owner", "review", "field", 1, 1, 0),
                events=[dict(kind="Refresh started", watch="field", received=now_iso_z())])


def test_workspace_and_connection_are_both_required(signed):
    principal, ws = signed
    who = "user:" + principal.user_id
    store.add_grant(who, "workspace:" + ws, "catalog_read", source="membership")
    with pytest.raises(PermissionError):
        refresh.require_reader(principal, "payments")
    store.add_grant(who, "workspace:" + ws, "catalog_read")
    refresh.require_reader(principal, "payments", **started())
    for missing in (None, Principal(principal.user_id, "elsewhere")):
        with pytest.raises(PermissionError):
            refresh.require_reader(missing, "payments")
    with pytest.raises(PermissionError):
        refresh.require_reader(principal, "other")
    with workspace_scope(None), pytest.raises(PermissionError):
        refresh.require_reader(principal, "payments")


def test_surviving_group_works_but_rejoining_does_not_restart(signed):
    person, ws = signed
    who = "user:" + person.user_id
    groups.upsert_group(person.org_id, "accounts", "Accounts")
    groups.add_member(person.org_id, "accounts", who)
    grant = (who, "workspace:" + ws, "catalog_read")
    store.add_grant(*grant)
    store.add_grant("group:accounts", "workspace:" + ws, "catalog_read")
    original = started()
    assert store.revoke_grant(*grant)
    refresh.require_reader(person, "payments", **original)
    assert groups.remove_member(person.org_id, "accounts", who)
    with pytest.raises(PermissionError):
        refresh.require_reader(person, "payments", **original)
    groups.add_member(person.org_id, "accounts", who)
    with pytest.raises(PermissionError):
        refresh.require_reader(person, "payments", **original)
    refresh.require_reader(person, "payments", **started())


def test_replacement_grant_cannot_authorize_an_old_refresh(signed):
    person, ws = signed
    grant = ("user:" + person.user_id, "workspace:" + ws, "catalog_read")
    store.add_grant(*grant)
    original = started()
    assert store.revoke_grant(*grant)
    store.add_grant(*grant)
    with pytest.raises(PermissionError):
        refresh.require_reader(person, "payments", **original)
    refresh.require_reader(person, "payments", **started())


@pytest.mark.parametrize("value", ["unchanged", "changed"])
def test_revocation_before_publication_rolls_back_and_stops(signed, monkeypatch, value):
    from cryptography.fernet import Fernet
    from pramanyx.org.context import reset_user_id, set_user_id
    from pramanyx.pipeline import fabric
    from pramanyx.routers import fabric as routes

    monkeypatch.setenv("PRAMANYX_SECRET_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("PRAMANYX_IDENTITY_FROM_PROXY", "1")
    monkeypatch.setattr(refresh, "available", lambda: True)
    person, ws = signed
    grant = ("user:" + person.user_id, "workspace:" + ws, "catalog_read")
    store.add_grant(*grant)
    owner, review = uuid4().hex, uuid4().hex
    source = dict(record="1", conn_id="payments")
    first = fabric.observation([], source, "Status", "unchanged", "text", "", "")
    token = first["token"]
    events = fabric.append(owner, review, [], first, person.user_id)
    user = set_user_id(person.user_id)
    try:
        events = refresh.configure(owner, review, events, token, person.user_id, enable=True,
                                   principal=person, mirror_minutes=None)
    finally:
        reset_user_id(user)

    def completed_read(*args):
        candidate = fabric.observation(events, source, "Status", value, "text", "", "")
        assert store.revoke_grant(*grant)
        return events, candidate

    monkeypatch.setattr(routes, "background_read", completed_read)
    key = owner, review, token, len(events)
    assert refresh._dispatch(*key)
    stopped = refresh.status(owner, review)[token]
    assert stopped["error"] and not stopped["enabled"] and not stopped["succeeded"] and not stopped["repeats"]
    with fabric.journal() as db:
        assert db.execute("SELECT config FROM fabric_refresh WHERE owner=? AND object_id=?",
                          (owner, review)).fetchone()[0] == ""
    assert not store.list_grants(principal=grant[0], securable=grant[1])
    store.add_grant(*grant)
    assert refresh._dispatch(*key)
    assert refresh.status(owner, review)[token] == stopped and fabric.history(owner, review) == events


def test_organization_scope_is_explicit_and_cannot_start_a_personal_refresh(signed, monkeypatch):
    from pramanyx.org.context import reset_user_id, set_user_id

    person, _ = signed
    principal = Principal(services.principal_id("fixture"), person.org_id)
    grant = dict(org_id=person.org_id, active=True, connections=["payments"])
    monkeypatch.setattr(services, "get", lambda name: grant if name == "fixture" else None)
    with workspace_scope(None):
        for areas in ([], ["catalog:read"], ["catalog:read:org"]):
            grant["areas"] = areas
            with pytest.raises(PermissionError):
                refresh.require_reader(principal, "payments")
        grant["areas"] = ["catalog:read", "catalog:read:org"]
        refresh.require_reader(principal, "payments")
        with pytest.raises(PermissionError):
            refresh.require_reader(principal, "other")
        token = set_user_id(principal.user_id)
        try:
            with pytest.raises(HTTPException) as denied:
                runner.authority("payments")
            assert denied.value.status_code == 403
        finally:
            reset_user_id(token)
    # Organization scope is never a fallback for a missing workspace grant.
    with pytest.raises(PermissionError):
        refresh.require_reader(principal, "payments")
