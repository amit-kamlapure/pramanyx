"""Real card routes and store, with a fresh private file for each test."""
import sqlite3
from contextlib import closing

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from pramanyx.api import app
from pramanyx.cards import store
from pramanyx.cards.models import StoredCard
from pramanyx.db import registry
from pramanyx.org.context import using_org
from pramanyx.rbac import store as roles


@pytest.fixture(autouse=True)
def signed(tmp_path, monkeypatch):
    monkeypatch.delenv("PRAMANYX_DB_URL", raising=False)
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    monkeypatch.setenv("PRAMANYX_IDENTITY_FROM_PROXY", "1")
    monkeypatch.setattr(store, "_DB_PATH", tmp_path / "cards.db")
    monkeypatch.setattr(roles, "_DB_PATH", tmp_path / "roles.db")
    monkeypatch.setattr(registry, "REGISTRY_DB", tmp_path / "registry.db")
    for org in ("cards-a", "cards-b"):
        roles.assign_role(org, "same@example.test", "analyst")


def headers(org):
    from pramanyx.metastore.store import add_grant
    from pramanyx.workspace.store import create_workspace

    with using_org(org):
        workspace = create_workspace("Shared builtin", connection_ids=["workspace"])
        add_grant("user:same@example.test", f"workspace:{workspace.id}", "catalog_read", source="explicit")
    return {"X-Pramanyx-Org": org, "X-Pramanyx-User": "same@example.test",
            "X-Pramanyx-Workspace": workspace.id}


def test_shared_connection_does_not_share_cards():
    a, b = headers("cards-a"), headers("cards-b")
    payload = dict(connection_id="workspace", scope="connection", scope_ref="workspace",
                   kind="note", body="A's note")
    client = TestClient(app)
    created = client.post("/cards", headers=a, json=payload)
    assert created.status_code == 201
    card = created.json()
    path = "/cards/" + card["id"]
    assert client.get("/cards", headers=a).json() == [card]
    for params in ({}, {"connection_id": "workspace"}, {"scope": "connection", "scope_ref": "workspace"}):
        assert client.get("/cards", headers=b, params=params).json() == []
    assert client.get(path, headers=b).status_code == 404
    for suffix, body in (("run", {}), ("graduate", {"warning_threshold": 1}), ("field", {"column": "x"})):
        assert client.post(f"{path}/{suffix}", headers=b, json=body).status_code == 404
    assert client.put(path, headers=b, json=payload).status_code == 404
    assert client.delete(path, headers=b).status_code == 404
    with using_org("cards-b"):
        with pytest.raises(PermissionError):
            store.upsert_card(StoredCard(**card))
        assert store.purge_scope("connection", "workspace") == 0
    assert client.get(path, headers=a).json() == card
    assert client.put(path, headers=a, json={**payload, "body": "changed"}).status_code == 200
    assert client.delete(path, headers=a).status_code == 204


def test_guard_destination_and_original(tmp_path):
    with using_org("cards-a"):
        conn = registry.add_connection("Orders", "sqlite", str(tmp_path / "orders.db"))
        card = store.upsert_card(StoredCard(connection_id=conn))
    with using_org("cards-b"):
        assert store.get_card(card.id) is None
        assert not store.delete_card(card.id)
        assert not store.list_cards(connection_id=conn)
        for item in (StoredCard(connection_id=conn), card):
            with pytest.raises(HTTPException) as refused:
                store.upsert_card(item)
            assert refused.value.status_code == 403
        with pytest.raises(PermissionError):
            store.upsert_card(card.model_copy(update={"connection_id": "workspace"}))
    with using_org("cards-a"):
        assert store.get_card(card.id) == card


def test_legacy_cards_keep_recorded_owner_and_local_data(tmp_path, monkeypatch):
    with using_org("cards-a"):
        conn = registry.add_connection("Orders", "sqlite", str(tmp_path / "orders.db"))
        owned = store.upsert_card(StoredCard(connection_id=conn))
        ambiguous = store.upsert_card(StoredCard(connection_id="workspace"))
    # Recreate the pre-migration schema in this test's disposable file.
    with closing(sqlite3.connect(store._DB_PATH)) as db, db:
        db.execute("DROP INDEX idx_dashboard_cards_org")
        db.execute("ALTER TABLE dashboard_cards DROP COLUMN org_id")
        db.execute("PRAGMA user_version=1")
    with using_org("cards-b"):
        assert store.list_cards() == []
    with using_org("cards-a"):
        assert store.list_cards() == [owned]
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "0")
    assert store.get_card(ambiguous.id) == ambiguous
    assert store.get_card(owned.id) == owned
    assert list((tmp_path / "backups").glob("cards.db.*"))


def test_same_email_layout_and_display_config_are_separate():
    user = "same@example.test"
    with using_org("cards-a"):
        store.set_layout("workspace", user, {"card": {"w": 4}})
        store.set_viz_config("canvas:one", "x", user, {"color": "red"})
    with using_org("cards-b"):
        assert store.get_layout("workspace", user) == {}
        assert store.get_viz_configs("canvas:one", user) == {}
        store.set_layout("workspace", user, {"card": {"w": 5}})
        assert store.purge_scope("canvas", "one") == 0
    with using_org("cards-a"):
        assert store.get_layout("workspace", user) == {"card": {"w": 4}}
        assert store.get_viz_configs("canvas:one", user) == {"x": {"color": "red"}}
