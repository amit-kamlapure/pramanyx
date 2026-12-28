"""Explicit catalog scope for synthetic integrations through the real API gates."""
from uuid import uuid4

import pytest

from pramanyx.db import registry
from pramanyx.mcp import policy
from pramanyx.metastore import store as metastore
from pramanyx.rbac import principal_grant
from pramanyx.security import service_principals as services
from pramanyx.workspace import store as workspaces

MINT = "/ledger/v1/principals/service"
UC = "/api/2.1/unity-catalog/catalogs"
TREE = "/catalog/tree"
READ = "catalog:read"
ORG = "catalog:read:org"


def _mint(client, areas):
    name = "reader-" + uuid4().hex[:10]
    response = client.post(MINT, json={"name": name, "areas": areas})
    assert response.status_code == 201
    return {services.NAME_HEADER: name, services.KEY_HEADER: response.json()["key"]}


def test_org_scope_is_never_implicit_and_invalid_rotation_keeps_the_old_grant(client):
    for grant in (None, {}, {"areas": []}, {"areas": [READ]}, {"areas": [ORG]}, {"areas": [READ, "ledger:read"]}):
        assert not principal_grant.allows_org_catalog_read(grant)
    headers = _mint(client, [READ, "ledger:read"])
    name = headers[services.NAME_HEADER]
    new_name = "new-" + uuid4().hex[:10]
    for candidate in (name, new_name):
        r = client.post(MINT, json={"name": candidate, "areas": [ORG, "ledger:read"]})
        assert r.status_code == 422 and "requires catalog:read" in r.json()["detail"]
    assert services.get(new_name) is None
    me = client.get(MINT + "/me", headers=headers)
    assert me.status_code == 200 and me.json()["grant"]["areas"] == [READ, "ledger:read"]
    assert ORG in me.json()["areas"]


def test_rotation_preserves_or_explicitly_removes_org_scope_without_adding_other_rights(client):
    headers = _mint(client, [READ, ORG])
    name = headers[services.NAME_HEADER]
    assert client.post(MINT, json={"name": name}).status_code == 201
    assert principal_grant.allows_org_catalog_read(services.grant(name))
    assert client.post(MINT, json={"name": name, "areas": [READ]}).status_code == 201
    assert services.grant(name)["areas"] == [READ]


@pytest.mark.parametrize("path", [UC, TREE])
def test_read_requires_workspace_authority_or_the_explicit_pair(client, monkeypatch, path):
    # No connector reads, including when an unscoped request reaches the handler.
    monkeypatch.setattr(registry, "list_connections", lambda **_: [])
    monkeypatch.setenv("PRAMANYX_AGENT_POLICY_LEVEL", "read")
    ws = workspaces.create_workspace("Private catalog")
    reader = _mint(client, [READ])
    subject = services.principal_id(reader[services.NAME_HEADER])
    scope = "workspace:" + ws.id
    scoped = {**reader, "X-Pramanyx-Workspace": ws.id}
    try:
        assert client.get(path, headers=scoped).status_code == 403
        metastore.add_grant(subject, scope, privilege="catalog_read", source="explicit")
        assert client.get(path, headers=scoped).status_code == 200
        assert client.get(path, headers=reader).status_code == 403
        assert client.get(path, headers=_mint(client, [])).status_code == 403
        org = _mint(client, [READ, ORG])
        assert client.get(path, headers=org).status_code == 200
        other = client.get(path, headers=_mint(client, ["ledger:read"]))
        assert other.status_code == 403 and other.json()["detail"]["code"] == policy.CODE_AREA
        monkeypatch.setenv("PRAMANYX_AGENT_POLICY_TOOLS", "list_connections")
        for headers in (scoped, org):
            denied = client.get(path, headers={**headers, policy.TOOL_HEADER: "blocked"})
            assert denied.status_code == 403 and denied.json()["detail"]["code"] == policy.CODE_TOOL
    finally:
        metastore.revoke_grant(subject, scope, privilege="catalog_read")
        workspaces.delete_workspace(ws.id)


def test_org_scope_does_not_override_connection_policy_or_other_areas(client, monkeypatch):
    headers = _mint(client, [READ, ORG])
    rows = [{"id": cid, "name": cid} for cid in ("permitted", "other")]
    monkeypatch.setattr(registry, "list_connections", lambda **_: rows)
    monkeypatch.setenv("PRAMANYX_AGENT_POLICY_CONNECTIONS", "permitted")
    listing = client.get(UC, headers=headers)
    assert listing.status_code == 200
    assert [item["name"] for item in listing.json()["catalogs"]] == ["permitted"]
    blocked = client.get("/catalog/other/tables/history", params={"table": "orders"}, headers=headers)
    assert blocked.status_code == 403 and blocked.json()["detail"]["code"] == policy.CODE_CONNECTION
    ledger = client.get("/ledger/v1/contract", headers=headers)
    assert ledger.status_code == 403 and ledger.json()["detail"]["code"] == policy.CODE_AREA


@pytest.mark.parametrize("path", [UC, UC + "/{name}", TREE, "/catalog/{conn_id}/tables/history"])
def test_only_catalog_gets_are_added(path):
    assert principal_grant.area_of("GET", path) == READ
    assert policy.route_level("GET", path) == "read"
    for method in ("POST", "PATCH", "PUT", "DELETE"):
        assert principal_grant.area_of(method, path) is None
    assert principal_grant.area_of("GET", "/catalog-admin/tree") is None
    assert principal_grant.area_of("GET", "/api/2.1/unity-catalogue/catalogs") is None
