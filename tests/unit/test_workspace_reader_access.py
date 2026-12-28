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
    # Keep the source attached and the receipt intact. Losing the grant alone must close every URL.
    assert store.revoke_grant("user:" + USER, "workspace:default", "catalog_read")
    for path in paths:
        response = client.get(path, headers=SCOPED)
        assert response.status_code == 404 and response.json() == {"detail": "No such receipt"}, path
    grant()
    for path in paths:
        assert client.get(path, headers=SCOPED).status_code == 200, path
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


@pytest.mark.parametrize("suffix", ["sync", "knowledge-sync", "sheets/refresh"])
def test_refresh_checks_workspace_before_connector_access(signed, monkeypatch, suffix):
    from pramanyx.db import registry
    from pramanyx.routers import actions

    client, cid = signed
    url = f"/connections/{cid}/{suffix}"

    def unexpected(*args, **kwargs):
        pytest.fail("A denied refresh must not open a connector or read its configuration")

    monkeypatch.setattr(actions, "open_connection_for", unexpected)
    monkeypatch.setattr(actions, "get_dsn", unexpected)
    monkeypatch.setattr(registry, "get_conn_type", unexpected)
    assert client.post(url, headers=HEADERS).status_code == 403
    assert client.post(url, headers=SCOPED).status_code == 403
    grant()
    assert client.post(url + "?workspace_id=other", headers=SCOPED).status_code == 400
    assert client.post(url, headers=[*SCOPED.items(), (WS, "default")]).status_code == 400
    spaces.create_workspace("Empty", workspace_id="empty", connection_ids=[])
    grant(space="empty")
    assert client.post(url, headers={**HEADERS, WS: "empty"}).status_code == 404
    store.revoke_grant("user:" + USER, "workspace:default", "catalog_read")
    assert client.post(url, headers=SCOPED).status_code == 403


@pytest.mark.parametrize("withdraw", ["workspace", "role", "publication"])
def test_sheet_refresh_rechecks_authority_before_next_tab_and_publication(
        signed, tmp_path, monkeypatch, withdraw):
    from contextlib import contextmanager

    from pramanyx.connectors.api import gsheets
    from pramanyx.db import registry
    from pramanyx.rbac import store as roles

    client, _ = signed
    grant()
    cache = tmp_path / "exports"
    monkeypatch.setattr(gsheets, "_CACHE_DIR", cache)
    cid = registry.add_connection("Synthetic", "gsheets", "gsheet://synthetic", {"sheets": "A,B"})
    path = f"/connections/{cid}/sheets/refresh"
    calls = []

    def download(url, dest):
        calls.append(url)
        dest.write_text(f"amount\n{len(calls)}\n")
        if len(calls) == 3:
            if withdraw == "workspace":
                assert store.revoke_grant("user:" + USER, "workspace:default", "catalog_read")
            elif withdraw == "role":
                assert roles.revoke_role("default", USER, "analyst")
                roles.assign_role("default", USER, "viewer")

    monkeypatch.setattr(gsheets, "_download_csv", download)
    assert client.post(path, headers=SCOPED).status_code == 200
    snapshot, = cache.glob("*.duckdb")
    prior = snapshot.read_bytes()
    if withdraw == "publication":
        lock = gsheets._publication_lock

        @contextmanager
        def revoke_in_lock(path):
            with lock(path):
                assert store.revoke_grant("user:" + USER, "workspace:default", "catalog_read")
                yield

        monkeypatch.setattr(gsheets, "_publication_lock", revoke_in_lock)

    response = client.post(path, headers=SCOPED)
    assert response.status_code in (403, 404)
    assert len(calls) == (4 if withdraw == "publication" else 3)
    assert snapshot.read_bytes() == prior


@pytest.mark.parametrize("provider", ["confluence", "notion"])
def test_knowledge_sync_stops_on_grant_loss_during_document_read(signed, monkeypatch, provider):
    from threading import Event
    from types import SimpleNamespace

    import requests

    from pramanyx.connectors import knowledge
    from pramanyx.db import registry

    client, _ = signed
    grant()
    config = ({"base_url": "https://wiki.invalid", "api_token": "fixture", "username": "user",
               "space_keys": "one"} if provider == "confluence" else {"integration_token": "fixture"})
    cid = registry.add_connection("Docs", provider, provider + "://", config)
    reads, indexed = [], []
    closed = Event()

    def request(session, method, url, **kwargs):
        reads.append(method)
        if len(reads) == 1:
            data = {"results": [{"id": "page", "ancestors": [{"id": "parent"}],
                                 "body": {"storage": {"value": "Hello"}}}]}
        else:
            assert store.revoke_grant("user:" + USER, "workspace:default", "catalog_read")
            data = {"results": []}
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: data)

    monkeypatch.setattr(requests.Session, "request", request)
    monkeypatch.setattr(requests.Session, "close", lambda self: closed.set())
    monkeypatch.setattr(knowledge, "index_page", lambda **doc: indexed.append(doc))
    url = f"/connections/{cid}/knowledge-sync"
    assert client.post(url, headers=SCOPED).status_code == 202
    assert closed.wait(5)
    assert len(reads) == 2 and not indexed
    assert client.post(url, headers=SCOPED).status_code == 403
    grant()
    assert not client.get(url + "/status", headers=SCOPED).json()["last_sync"]


def test_restored_report_without_sql_is_not_a_receipt():
    from pramanyx.routers.investigations import _turn_to_ui_messages

    turn = dict(id="reply35", kind="chat", status="complete", headline="No verified amount",
                envelope={"headline": "No verified amount"})

    def done(**changes):
        parts = _turn_to_ui_messages(turn | changes)[1]["parts"]
        return [part["data"] for part in parts if part["type"] == "data-done"]

    assert done() == [{"has_receipt": False, "stored_report_id": "reply35"}]
    assert not done(status="interrupted")
    assert not done(metric_prompt=True)
    assert not done(envelope=None)
    assert done(team_run="team35") == [{"has_receipt": False, "team_run": "team35"}]
    assert done(sql="select 1") == [{"has_receipt": True, "inv_id": "reply35"}]


@pytest.mark.parametrize("deck", [False, True])
def test_export_rechecks_workspace_and_session_after_render(signed, monkeypatch, deck):
    from pramanyx import export
    from pramanyx.db import history
    from pramanyx.org.context import reset_user_id, set_user_id
    from pramanyx.rbac.store import assign_role

    client, cid = signed
    grant()
    token = set_user_id(USER)
    try:
        run = history.save_chat_turn("Synthetic", cid, "No verified amount", "", session_id="trial35")
        history.claim_thread("trial35", USER)
    finally:
        reset_user_id(token)
    calls = []

    def render(*args, **kwargs):
        calls.append("render")
        if len(calls) == 2:
            assert store.revoke_grant("user:" + USER, "workspace:default", privilege="catalog_read")
        return b"report", "answer.pdf", "application/pdf"

    monkeypatch.setattr(export, "export_answers" if deck else "export_report", render)
    path = "/exports/answers?ids=" + run if deck else f"/investigations/{run}/export"
    peer = "peer35@example.invalid"
    assign_role("default", peer, "analyst")
    grant("user:" + peer)
    if not deck:
        verified = client.head(path + "?narrate=true", headers=SCOPED)
        assert verified.status_code == 204 and not verified.content
        assert "no-store" in verified.headers["cache-control"]
        assert client.head(path, headers={**SCOPED, "X-Pramanyx-User": peer}).status_code == 404
        assert client.head(path, headers=HEADERS).status_code == 403
    assert client.get(path, headers={**SCOPED, "X-Pramanyx-User": peer}).status_code == 404
    assert client.get(path, headers=HEADERS).status_code == 403
    assert client.get(path + ("&" if deck else "?") + "workspace_id=other", headers=SCOPED).status_code == 400
    assert not calls
    before = client.get(path, headers=SCOPED)
    assert before.status_code == 200, before.text
    assert before.content == b"report" and "no-store" in before.headers["cache-control"]
    after = client.get(path, headers=SCOPED)
    assert after.status_code == 404 and b"report" not in after.content
    if not deck:
        assert client.head(path, headers=SCOPED).status_code == 403
    assert client.get(path, headers=SCOPED).status_code == 403
    assert len(calls) == 2


def test_export_checks_secondary_catalog_for_every_answer_in_a_deck(signed, tmp_path, monkeypatch):
    from pramanyx import export
    from pramanyx.db import history
    from pramanyx.db.registry import add_connection

    client, cid = signed
    grant()
    secondary = add_connection("Secondary", "duckdb", str(tmp_path / "other.db"))
    rid = Ledger.default().artifact_write("builder", "combined", {
        "answer_workspace": "default", "connection_ids": [cid, secondary]}, conn_id=cid)
    first, second = [
        history.save_chat_turn(name, cid, "Revenue", "", session_id="multi35")
        for name in ("Single", "Combined")
    ]
    history.claim_thread("multi35", USER)
    assert history.attach_envelope(second, {"headline": "Revenue", "provenance": {"receipt_id": rid}})
    calls = []

    def render(*args, **kwargs):
        calls.append("render")
        return b"report", "answer.pdf", "application/pdf"

    monkeypatch.setattr(export, "export_answers", render)
    monkeypatch.setattr(export, "export_report", render)
    deck = f"/exports/answers?ids={first},{second}"
    assert client.get(deck, headers=SCOPED).status_code == 200
    spaces.update_workspace("default", connection_ids=[cid])
    assert client.get(f"/investigations/{first}/export", headers=SCOPED).status_code == 200
    for path in (deck, f"/investigations/{second}/export"):
        response = client.get(path, headers=SCOPED)
        assert response.status_code == 404 and "content-disposition" not in response.headers
    assert len(calls) == 2
