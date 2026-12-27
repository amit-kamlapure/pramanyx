"""Synthetic orgs, temporary stores and the reader router without global policy middleware."""
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from pramanyx.automations import store as automations
from pramanyx.automations.metric_lock import reserve
from pramanyx.govern import actions
from pramanyx.metastore import store
from pramanyx.org.context import using_org
from pramanyx.rbac import directory, groups, offboarding
from pramanyx.rbac import store as roles
from pramanyx.rbac.agent_gate import AGENT_HEADER, AGENT_MARK
from pramanyx.rbac.permissions import Permission
from pramanyx.rbac.policy import required_permission
from pramanyx.routers import workspace_readers
from pramanyx.routers.groups import router as generic
from pramanyx.security import service_principals as services
from pramanyx.security.authz import Principal
from pramanyx.workspace import store as workspaces

ORG = "isolated-org"
ADMIN = "manager@example.test"
URL = "/workspaces/w1/readers"
SCOPE = "workspace:w1"
USER = "user:member@example.test"


@pytest.fixture
def client(tmp_path, monkeypatch):
    for module, db in [(store, "metastore"), (roles, "rbac"), (workspaces, "workspaces"), (automations, "runs")]:
        monkeypatch.setattr(module, "_DB_PATH", tmp_path / f"{db}.db")
    monkeypatch.setenv("PRAMANYX_SYSTEM_DB", str(tmp_path / "system.db"))
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    monkeypatch.setenv("PRAMANYX_RBAC_DEFAULT_ROLE", "viewer")
    for key in ("PRAMANYX_SCIM_REQUIRED", "PRAMANYX_SCIM_TOKEN", "PRAMANYX_DEPLOYMENT_ORG"):
        monkeypatch.delenv(key, raising=False)

    app = FastAPI()
    app.include_router(workspace_readers.router)
    app.include_router(generic)
    app.state.actor = Principal(user_id=ADMIN, org_id=ORG)

    @app.middleware("http")
    async def bind(request, call_next):
        request.state.principal = app.state.actor
        request.state.agent_principal = getattr(app.state, "agent", None)
        with using_org(ORG):
            return await call_next(request)

    with using_org("other"):
        workspaces.create_workspace("Other", workspace_id="other-space")
        roles.assign_role("other", "foreign", "owner")
        groups.upsert_group("other", "external", "External")
    with using_org(ORG):
        workspaces.create_workspace("Private", workspace_id="w1")
        workspaces.create_workspace("Second", workspace_id="w2")
        roles.assign_role(ORG, ADMIN, "owner")
        roles.assign_role(ORG, "editor", "editor")
        roles.assign_role(ORG, "past@example.test", "viewer")
        groups.upsert_group(ORG, "finance", "Finance Group")
        directory.apply_import(ORG, "email,name\npast@example.test,Inactive\n")
        directory.apply_import(ORG, "email,name\nmember@example.test,Example Member\n")
        # No service keys are created or read.
        for name, org, active in [("daily_job-1", ORG, True), ("former", ORG, False),
                                  ("foreign-job", "other", True), ("X", ORG, True), ("a", ORG, True)]:
            services._put({"name": name, "org_id": org, "active": active, "note": "private note"})
        with TestClient(app) as api:
            yield api


def add(client, principal):
    return client.post(URL, json={"principal": principal})


@pytest.mark.parametrize("target", [USER, "user:editor", "group:finance", "service:daily_job-1"])
def test_scoped_lifecycle_idempotence_and_audit(client, target):
    result = client.get(URL)
    assert result.headers["cache-control"] == "private, no-store"
    assert result.json()["readers"] == []
    assert {o["principal"] for o in result.json()["options"]} == {
        USER, f"user:{ADMIN}", "user:editor", "group:finance", "service:daily_job-1",
    }
    assert "private note" not in result.text
    posted = add(client, target)
    assert posted.status_code == 200
    reader = posted.json()
    assert reader["principal"] == target
    assert add(client, target).json() == reader
    assert client.get(URL).json()["readers"] == [reader]
    assert client.get("/workspaces/w2/readers").json()["readers"] == []
    grant, = store.list_grants(org_id=ORG)
    assert (grant.id, grant.securable, grant.source, grant.privilege, grant.principal) == (
        reader["id"], SCOPE, "explicit", "catalog_read", target)
    assert client.delete(f"{URL}/{grant.id}").json() == {"removed": True}
    assert client.delete(f"{URL}/{grant.id}").status_code == 404
    assert store.list_grants(org_id=ORG) == []
    events = [e for e in actions.recent_audit() if e["action"] == "workspace.catalog_read"]
    assert sorted(e["decision"] for e in events) == ["grant_requested", "granted", "revoke_requested", "revoked"]
    assert all(grant.id in e["detail"] for e in events if e["decision"] in ("granted", "revoked"))
    for name in (ADMIN, target.split(":")[1], "Finance Group", "Example Member", "Private"):
        assert name not in json.dumps(events)


def test_denied_even_without_app_policy(client):
    grant = store.add_grant(USER, SCOPE, "catalog_read")
    for user in ("anonymous", "service:daily_job-1", "agent:worker"):
        roles.assign_role(ORG, user, "owner")
    for actor in [None, Principal("foreign", "other"), Principal("editor", ORG), Principal("unassigned", ORG),
                  Principal("anonymous", ORG), Principal("service:daily_job-1", ORG), Principal("agent:worker", ORG)]:
        client.app.state.actor = actor
        assert client.get(URL).status_code == 403
        assert add(client, "group:finance").status_code == 403
        assert client.delete(f"{URL}/{grant.id}").status_code == 403
    client.app.state.actor = Principal(ADMIN, ORG)
    assert client.get(URL, headers={AGENT_HEADER: AGENT_MARK}).status_code == 403
    assert client.get(URL, headers={services.NAME_HEADER: "daily_job-1"}).status_code == 403
    client.app.state.agent = client.app.state.actor
    assert add(client, USER).status_code == 403
    assert store.list_grants() == [grant]


def test_unknown_or_foreign_workspace(client):
    for key in ["unknown", "other-space"]:
        path = f"/workspaces/{key}/readers"
        assert client.get(path).status_code == 404
        assert client.post(path, json={"principal": USER}).status_code == 404
        assert client.delete(f"{path}/record").status_code == 404


def test_only_active_org_identities_and_fixed_grant_shape(client, monkeypatch):
    roles.assign_role(ORG, "service:former", "owner")
    roles.assign_role(ORG, "anonymous", "viewer")
    monkeypatch.setattr(offboarding, "disabled", lambda org, user: user == "editor")
    for target in ("", "user:*", "user:anonymous", "user:editor", "user:service:former", "user:past@example.test",
                   "user:foreign", "user:unknown", "group:external", "group:owner", "group:missing",
                   "agent:worker", "workspace:w1", "service:former", "service:foreign-job", "service:X",
                   "service:a", "service:daily_job-1 ", "service:missing", USER + "\n"):
        response = add(client, target)
        assert response.status_code == 400, target
    for field in ("org_id", "source", "privilege", "securable", "id"):
        assert client.post(URL, json={"principal": USER, field: "override"}).status_code == 422
    assert not store.list_grants()
    monkeypatch.setattr(offboarding, "disabled", lambda org, user: user == ADMIN)
    assert add(client, USER).status_code == 403


def test_wrong_scope_source_and_stale_id_never_revoke(client):
    others = [
        store.add_grant(USER, SCOPE, "catalog_read", org_id="other"),
        store.add_grant(USER, "workspace:w2", "catalog_read"),
        store.add_grant(USER, SCOPE, "view"),
        store.add_grant("group:finance", SCOPE, "catalog_read", source="membership"),
        store.add_grant("agent:worker", SCOPE, "catalog_read"),
        store.add_grant(SCOPE, "catalog:c1", "usage"),
    ]
    assert client.get(URL).json()["readers"] == []
    assert add(client, "group:finance").status_code == 409
    old = add(client, USER).json()["id"]
    assert client.delete(f"{URL}/{old}").status_code == 200
    new = add(client, USER).json()
    for record in [old, USER, *(g.id for g in others)]:
        assert client.delete(f"{URL}/{record}").status_code == 404
    assert client.get(URL).json()["readers"] == [new]
    assert all(g in store.list_grants(org_id=g.org_id) for g in others)


def test_stale_identity_is_redacted_and_removable(client):
    record = add(client, "service:daily_job-1").json()["id"]
    services._put({"name": "daily_job-1", "org_id": ORG, "active": False})
    assert add(client, "service:daily_job-1").status_code == 400
    roster = client.get(URL)
    assert "daily_job-1" not in roster.text
    assert roster.json()["readers"] == [{"id": record, "principal": None, "label": "Unavailable service"}]
    assert client.delete(f"{URL}/{record}").status_code == 200


def test_refuse_overlapping_mutations_or_unavailable_audit(client, monkeypatch):
    grant = store.add_grant(USER, SCOPE, "catalog_read")
    with reserve(f"workspace-readers:{SCOPE}") as acquired:
        assert acquired
        assert add(client, "group:finance").status_code == 409
        assert client.delete(f"{URL}/{grant.id}").status_code == 409

    def unavailable(*args, **kwargs):
        raise RuntimeError(ADMIN)

    monkeypatch.setattr(actions, "audit", unavailable)
    for response in [add(client, "group:finance"), client.delete(f"{URL}/{grant.id}")]:
        assert response.status_code == 503 and ADMIN not in response.text
    assert store.list_grants() == [grant]


def test_generic_level_grant_cannot_create_reader_even_without_policy(client):
    assert required_permission("POST", "/access/grants") == Permission.ADMIN_MANAGE_ROLES
    assert required_permission("DELETE", "/access/grants") == Permission.ADMIN_MANAGE_ROLES
    client.app.state.actor = Principal("editor", ORG)
    response = client.post("/access/grants", json={"principal": USER, "securable": SCOPE, "level": "catalog_read"})
    assert response.status_code in (400, 403)
    assert not store.list_grants()


def test_reader_authority_is_additive_scoped_and_rechecked(client):
    from pramanyx.workspace.catalog_access import Reader

    groups.add_member(ORG, "finance", USER)
    person = Reader(Principal(USER.removeprefix("user:"), ORG), service=False, agent=False)
    service = Reader(Principal("service:daily_job-1", ORG), service=True, agent=True)
    assert not person.permits("w1") and not service.permits("w1")
    direct, inherited, machine = [add(client, p).json()["id"] for p in (USER, "group:finance", "service:daily_job-1")]
    assert person.permits("w1") and service.permits("w1")
    assert not person.permits("w2") and not service.permits("w2")
    assert client.delete(f"{URL}/{direct}").is_success
    assert person.permits("w1")
    assert client.delete(f"{URL}/{inherited}").is_success
    assert not person.permits("w1") and service.permits("w1")
    assert client.delete(f"{URL}/{machine}").is_success
    assert not service.permits("w1")
