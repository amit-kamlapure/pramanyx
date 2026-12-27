"""Signed catalog authority, including historical receipts and integration enumeration."""
import pytest

from pramanyx.kernel.ledger import Ledger
from pramanyx.metastore import store
from pramanyx.rbac import groups
from pramanyx.security import service_principals as sp
from pramanyx.workspace import store as spaces

WS = "X-Pramanyx-Workspace"
NS = "/api/2.1/unity-catalog/catalogs"
USER = "reader18@example.invalid"
HEADERS = {"X-Pramanyx-Org": "default", "X-Pramanyx-User": USER}
SCOPED = {**HEADERS, WS: "default"}


@pytest.fixture
def signed(client, monkeypatch, tmp_path):
    from pramanyx.db import registry
    from pramanyx.rbac.store import assign_role

    monkeypatch.setattr(store, "_DB_PATH", tmp_path / "catalog.db")
    monkeypatch.setattr(spaces, "_DB_PATH", tmp_path / "spaces.db")
    monkeypatch.setattr(registry, "REGISTRY_DB", tmp_path / "registry.db")
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    monkeypatch.setenv("PRAMANYX_IDENTITY_FROM_PROXY", "1")
    monkeypatch.setenv("PRAMANYX_RBAC_AUTO_BOOTSTRAP", "0")
    assign_role("default", USER, "analyst")
    spaces.ensure_default_workspace()
    cid = registry.add_connection("Only in Finance", "duckdb", str(tmp_path / "finance.db"))
    spaces.create_workspace("Other", workspace_id="other", connection_ids=[cid])
    return client, cid


def grant(who="user:" + USER, space="default"):
    return store.add_grant(who, "workspace:" + space, privilege="catalog_read", source="explicit")


def test_default_is_not_implicit_and_group_removal_is_immediate(signed):
    client, cid = signed
    assert client.get("/workspaces", headers=HEADERS).json() == []
    assert client.get("/workspaces/default", headers=HEADERS).status_code == 404
    for route in (NS, "/catalog/tree", "/connections", "/saved-queries", "/exploration/" + cid + "/datasets"):
        assert client.get(route, headers=SCOPED).status_code == 403
    groups.upsert_group("default", "finance18", "Finance")
    groups.add_member("default", "finance18", "user:" + USER)
    grant("group:finance18")
    assert [w["id"] for w in client.get("/workspaces", headers=HEADERS).json()] == ["default"]
    assert client.get(NS + "/" + cid, headers=SCOPED).status_code == 200
    assert client.get(NS, headers=HEADERS).status_code == 403
    assert client.get(NS, headers={**HEADERS, WS: "other"}).status_code == 403
    assert client.get(NS + "?workspace_id=default", headers=HEADERS).status_code == 200
    assert client.get(NS + "?workspace_id=other", headers=SCOPED).status_code == 400
    assert client.get(NS + "?workspace_id=default&workspace_id=other", headers=HEADERS).status_code == 400
    assert client.get(NS, headers=[*SCOPED.items(), (WS, "other")]).status_code == 400
    groups.remove_member("default", "finance18", "user:" + USER)
    assert client.get(NS, headers=SCOPED).status_code == 403
    grant()
    assert client.get(NS, headers=SCOPED).status_code == 200
    store.revoke_grant("user:" + USER, "workspace:default", "catalog_read")
    assert client.get(NS, headers=SCOPED).status_code == 403


def test_integration_requires_verified_key_and_explicit_org_scope(signed):
    client, cid = signed

    def credentials(areas):
        _, key = sp.mint("sync18", org_id="default", by="admin", areas=areas, connections=[cid])
        return {sp.NAME_HEADER: "sync18", sp.KEY_HEADER: key}

    for areas in ([], ["catalog:read"]):
        headers = credentials(areas)
        assert client.get(NS, headers=headers).status_code == 403
    assert client.get(NS, headers={**headers, WS: "default"}).status_code == 403
    grant("service:sync18")
    assert [r["id"] for r in client.get(NS, headers={**headers, WS: "default"}).json()["catalogs"]] == [cid]
    headers = credentials(["catalog:read", "catalog:read:org"])
    assert [r["id"] for r in client.get(NS, headers=headers).json()["catalogs"]] == [cid]
    assert [r["id"] for r in client.get("/connections", headers=headers).json()] == [cid]
    for suffix in ("settings", "instructions", "schema/profile", "tables/orders/sample"):
        assert client.get(f"/connections/{cid}/{suffix}", headers=headers).status_code == 403
    assert client.get(NS, headers={**HEADERS, "X-Pramanyx-User": "service:sync18"}).status_code == 403
    assert client.get(NS, headers={**headers, WS: "other"}).status_code == 403
    sp.revoke("sync18", by="admin")
    assert client.get(NS, headers=headers).status_code == 401


def test_historical_receipt_checks_secondary_catalog_and_every_projection(signed, tmp_path):
    from pramanyx.db.registry import add_connection

    client, cid = signed
    grant()
    secondary = add_connection("Second", "duckdb", str(tmp_path / "second.db"))
    ledger = Ledger.default()
    rid = ledger.artifact_write("builder", "historical-multi", {
        "sql": "select hidden from orders", "answer_workspace": "default",
        "connection_ids": [cid, secondary]}, conn_id=cid, lineage=[("input", "table:orders", None)])
    paths = ["/receipt/" + rid + suffix for suffix in ("", "/sources", "/trace")]
    for path in paths:
        assert client.get(path, headers=SCOPED).status_code == 200
    spaces.update_workspace("default", connection_ids=[cid])
    for path in paths:
        for headers in (HEADERS, SCOPED):
            response = client.get(path, headers=headers)
            assert response.status_code == 404
            assert response.json() == {"detail": "No such receipt"}
    assert ledger.receipt_by_id(rid)["artifact"]["payload"]["sql"] == "select hidden from orders"


@pytest.mark.parametrize(("kind", "prefix", "routes"), [
    ("chat_answer", "chat", ("chat",)),
    ("ada_report", "ada", ("answer", "ada")),
])
def test_legacy_and_exact_receipts_share_owner_and_scope_checks(signed, kind, prefix, routes, monkeypatch):
    from pramanyx.org import context
    from pramanyx.rbac.store import assign_role
    from pramanyx.semantic.answer_comparison import attribution
    from pramanyx.workspace.context import workspace_scope

    client, cid = signed
    grant()
    other = "peer@example.invalid"
    assign_role("default", other, "analyst")
    grant("user:" + other)
    user = context.set_user_id(USER)
    actor = context.set_actor("user:" + USER)
    try:
        with workspace_scope("default"):
            payload = {**attribution(None, None, "ask_panel"), "sql": "select 42"}
            rid = Ledger.default().artifact_write(kind, f"{prefix}:{cid}:legacy", payload, conn_id=cid)
    finally:
        context.reset_actor(actor)
        context.reset_user_id(user)
    paths = [f"/{route}/{cid}/legacy/receipt" for route in routes]
    paths.extend("/receipt/" + rid + suffix for suffix in ("", "/sources", "/trace"))
    for path in paths:
        assert client.get(path, headers=SCOPED).status_code == 200, path
        assert client.get(path, headers={**SCOPED, "X-Pramanyx-User": other}).status_code == 404, path
        assert client.get(path, headers=HEADERS).status_code == 404, path
    with monkeypatch.context() as different_policy:
        different_policy.setattr("pramanyx.db.connection.result_cache_tenancy", lambda: "changed")
        for path in paths:
            assert client.get(path, headers=SCOPED).status_code == 404, path
    spaces.update_workspace("default", connection_ids=[])
    for path in paths:
        response = client.get(path, headers=SCOPED)
        assert response.status_code == 404 and "select 42" not in response.text, path


def test_open_tab_loses_profile_and_preference_access_on_revoke(signed):
    client, _ = signed
    grant()
    route = "/profiles/me?workspace=default"
    assert client.get(route, headers=SCOPED).status_code == 200
    assert client.get(route, headers=HEADERS).status_code == 200
    assert client.get("/profiles/me", headers=HEADERS).status_code == 403
    assert client.get(route + "&workspace=other", headers=SCOPED).status_code == 403
    assert client.get(route, headers={**SCOPED, WS: "other"}).status_code == 403
    store.revoke_grant("user:" + USER, "workspace:default", "catalog_read")
    response = client.get(route, headers=SCOPED)
    assert response.status_code == 403
    assert response.json() == {"detail": {"code": "workspace_access_required"}}
    assert "no-store" in response.headers["Cache-Control"]
    assert client.post("/profiles/preferences", headers=SCOPED, json={
        "action": "reset", "workspace": "default"}).status_code == 403
    grant()
    assert client.get(route, headers=SCOPED).status_code == 200
