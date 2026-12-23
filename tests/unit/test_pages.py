"""Isolated HTTP tests for the Pages tree, its private revisions and Discover."""
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient

from pramanyx.db import registry
from pramanyx.discover import items
from pramanyx.org.context import using_org
from pramanyx.routers import discover, knowledge, pages, profiles
from pramanyx.security.authz import Principal
from pramanyx.semantic import areas

ROOT = "/pages/c1"
BO = {"user": "bo"}


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("PRAMANYX_ARTIFACTS_DB", str(tmp_path / "artifacts.db"))
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    monkeypatch.setattr(registry, "list_connections", lambda: [{"id": "c1"}, {"id": "c2"}])
    monkeypatch.setattr(registry, "get_connection_org", lambda cid: "another" if cid == "foreign" else None)
    monkeypatch.setattr(registry, "is_registered", lambda cid: cid in {"c1", "c2"})
    monkeypatch.setattr("pramanyx.metastore.accessible_catalog_ids", lambda ws: {"c2"} if ws == "second" else None)
    monkeypatch.setattr("pramanyx.rbac.store.roles_for_user", lambda org, user: ["viewer" if user == "read" else "analyst"])
    monkeypatch.setattr(profiles, "allowed_tools", lambda req, ws: {"discover"} if ws == "limited"
                        else {"discover", "documents"})
    monkeypatch.setattr(areas, "areas_for", lambda cid, workspace_id: [{"id": "sales"}] if cid == "c1" else [])
    monkeypatch.setattr(knowledge, "list_documents_endpoint", lambda: [])
    monkeypatch.setattr(items, "_certified", lambda kind: {})
    monkeypatch.setattr(items, "_placed_tags", lambda kind: {})

    async def identity(request: Request):
        user = request.headers.get("user", "ana")
        org = request.headers.get("org", "default")
        if user:
            request.state.principal = Principal(user, org)
        with using_org(org):
            yield

    app = FastAPI(dependencies=[Depends(identity)])
    app.include_router(pages.router)
    app.include_router(discover.router)
    with TestClient(app) as client:
        yield client


def create(api, **changes):
    response = api.post(ROOT, json={"kind": "page", "title": "A guide", **changes})
    assert response.status_code == 201, response.text
    return response.json()


def path(page):
    return ROOT + "/" + page["id"]


def edit(api, page, **changes):
    response = api.put(path(page), json={**page, **changes})
    assert response.status_code == 200, response.text
    return response.json()


def test_only_author_can_read_a_draft_or_commit_it(api):
    draft = create(api, body="Private material", author="user:bo", owner="user:bo")
    assert draft["author"] == "user:ana" and draft["owner"] == "user:bo"
    assert draft["revision"] == 1 and draft["can_edit"]
    response = api.get(ROOT)
    assert response.headers["cache-control"] == "private, no-store"
    assert response.json() == {"me": "user:ana", "pages": [draft], "can_write": True}
    assert api.get(ROOT, headers=BO).json()["pages"] == []
    assert api.get(ROOT, headers={"X-Pramanyx-Agent": "mcp"}).json()["pages"] == []
    assert api.put(path(draft), json=draft, headers=BO).status_code == 404
    assert api.delete(path(draft) + "?revision=1", headers=BO).status_code == 404
    public = edit(api, draft, state="published")
    assert api.put(path(public), json=public, headers=BO).status_code == 403
    assert api.delete(path(public) + "?revision=2", headers=BO).status_code == 403


def test_publish_edit_publish_delete_and_discover(api):
    create(api, kind="folder", state="published")
    create(api, title="Secret standalone")
    page = create(api, title="Guide", domain="sales", body="**Inventory**", description="Catalog",
                  synonyms=["stockroom"], sources=["manual"], state="published")
    draft = edit(api, page, state="draft", title="Secret", body="classified", description="hidden",
                 synonyms=["unreleased"], domain="", owner="private")
    draft = edit(api, draft, body="classified again")
    assert draft["published"]["revision"] == 1 and draft["published"]["title"] == "Guide"
    assert draft in api.get(ROOT).json()["pages"]
    assert {**page, "can_edit": False} in api.get(ROOT, headers=BO).json()["pages"]
    assert "classified" not in api.get(ROOT, headers=BO).text
    for query in ("stockroom", "inventory"):
        result = api.get("/discover/search", params={"kind": "document", "connection_id": "c1", "q": query})
        assert result.status_code == 200, result.text
        hit, = result.json()["items"]
        assert hit["name"] == "Guide" and hit["area"] == "sales" and "body" not in hit
        assert hit["detail"]["page_id"] == page["id"]
        if query == "stockroom":
            assert hit["matched"] == ["a synonym"]
        assert hit["href"] == "/?tab=documents&conn=c1&page_id=" + page["id"]
        assert "Secret" not in result.text and "classified" not in result.text
        assert not result.json()["said"]
    assert not api.get("/discover/search?q=classified&kind=document").json()["items"]
    assert not api.get("/discover/search?q=Guide&kind=document&connection_id=c2").json()["items"]
    assert not api.get("/discover/search?q=Guide&kind=document", headers={"org": "second"}).json()["items"]
    assert not api.get("/discover/search?q=Guide&kind=document&workspace_id=limited").json()["items"]
    updated = edit(api, draft, state="published")
    assert updated["published"] is None and updated["revision"] == 4
    assert {**updated, "can_edit": False} in api.get(ROOT, headers=BO).json()["pages"]
    assert api.delete(path(updated) + "?revision=4").status_code == 204
    assert not api.get("/discover/search?q=classified&kind=document").json()["items"]
    assert api.put(path(updated), json=updated).status_code == 404


def test_tree_and_old_public_parent_are_protected(api):
    first = create(api, kind="folder", state="published")
    second = create(api, kind="folder", parent_id=first["id"], state="published")
    for parent in (first, second):
        assert api.put(path(first), json={**first, "parent_id": parent["id"]}).status_code == 422
    private = create(api, kind="folder")
    page = create(api, parent_id=second["id"], state="published")
    assert api.put(path(page), json={**page, "parent_id": private["id"]}).status_code == 422
    assert api.put(path(page), json={**page, "kind": "folder"}).status_code == 422
    for parent in (page["id"], private["id"], "missing"):
        assert api.post(ROOT, json={"kind": "page", "title": "Child", "parent_id": parent}, headers=BO).status_code == 422
    moved = edit(api, page, state="draft", parent_id=private["id"])
    for parent in (second, private):
        assert api.delete(path(parent) + "?revision=1").status_code == 409
    edit(api, moved, state="published", parent_id="")
    assert api.delete(path(second) + "?revision=1").status_code == 204


def test_optimistic_writes_are_atomic(api):
    page = create(api)
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda title: api.put(path(page), json={**page, "title": title}), ["A", "B"]))
    assert sorted(r.status_code for r in responses) == [200, 409]
    assert api.delete(path(page)).status_code == 422
    assert api.delete(path(page) + "?revision=1").status_code == 409
    assert api.put(path(page), json={"kind": "page", "title": "No revision"}).status_code == 422
    assert api.get(ROOT).json()["pages"][0]["revision"] == 2


def test_scope_role_profile_domain_and_payload(api):
    page = create(api, state="published")
    assert api.get(ROOT, headers={"user": ""}).status_code == 401
    assert api.get(ROOT, headers={"user": "anonymous"}).status_code == 401
    assert api.get("/pages/foreign").status_code == 403
    assert api.get("/pages/missing").status_code == 404
    assert api.get(ROOT + "?workspace_id=second").status_code == 404
    assert api.get(ROOT + "?workspace_id=limited").status_code == 403
    assert api.post(ROOT + "?workspace_id=limited", json=page).status_code == 403
    assert api.get("/pages/c2").json()["pages"] == []
    assert api.get(ROOT, headers={"org": "second"}).json()["pages"] == []
    assert api.put("/pages/c2/" + page["id"], json=page).status_code == 404
    assert api.get(ROOT, headers={"user": "read"}).json()["can_write"] is False
    assert api.post(ROOT, json=page, headers={"user": "read"}).status_code == 403
    for invalid in ({"domain": "other"}, {"domain": "missing"}, {"title": "   "}, {"id": "bad"},
                    {"state": "live"}, {"revision": True}, {"related": [{"kind": "bogus", "id": "foo"}]}):
        assert api.put(path(page), json={**page, **invalid}).status_code == 422


def test_related_refs_checked_again_for_each_reader(api, monkeypatch):
    def assets(scope):
        return items.Found(items=[items.Item("canvas", "private", "Mine")]) if scope.person == "user:ana" else items.Found()

    monkeypatch.setitem(items.READERS, "canvas", assets)
    monkeypatch.setattr(profiles, "allowed_tools", lambda req, ws: {"documents", "discover", "canvases"})
    linked = create(api, related=[{"kind": "canvas", "id": "private"}], state="published")
    assert linked["related_names"] == ["Mine"]
    assert api.get(ROOT).json()["pages"][0]["related_names"] == ["Mine"]
    assert api.get(ROOT, headers=BO).json()["pages"][0]["related_names"] == []
    assert api.get(ROOT).json()["pages"][0]["related"] == linked["related"]
    assert api.get(ROOT, headers=BO).json()["pages"][0]["related"] == []
    assert api.post(ROOT, headers=BO, json={"kind": "page", "title": "Test", "related": linked["related"]}).status_code == 422


def test_page_clearance_on_library_search_and_mutations(api, monkeypatch):
    from pramanyx.govern.tags import Tag

    page = create(api, state="published")
    restricted = Tag("artifact:document:page:" + page["id"], "tier", "restricted")
    monkeypatch.setattr("pramanyx.govern.tag_store.list_tags", lambda key, limit: [restricted] if key == "tier" else [])
    assert api.get(ROOT).json()["pages"] == []
    assert api.put(path(page), json=page).status_code == 403
    assert api.delete(path(page) + "?revision=1").status_code == 403
    result = api.get("/discover/search?q=guide&kind=document").json()
    assert not result["items"] and result["withheld"]["document"] == 1
    restricted = Tag("catalog:c1", "tier", "restricted")
    assert api.get(ROOT).status_code == 403
    assert api.post(ROOT, json={"kind": "page", "title": "Guide"}).status_code == 403


def test_concurrent_moves_cannot_create_a_cycle(api):
    first, second = [create(api, kind="folder", state="published", title=title) for title in ("A", "B")]

    def move(pair):
        child, parent = pair
        return api.put(path(child), json={**child, "parent_id": parent["id"]}).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(move, [(first, second), (second, first)])) == [200, 422]


def test_discover_cache_partitions_shared_connections_by_org_and_agent(api, monkeypatch):
    from pramanyx.discover.service import gather

    create(api, state="published")
    scope = items.Scope(None, "user:ana", {"c1": "Catalog"})
    assert len(gather(scope, ("document",))["document"].items) == 1
    with using_org("second"):
        assert not gather(scope, ("document",))["document"].items
    monkeypatch.setattr("pramanyx.custom_agents.context.agent_doc_ids", lambda: set())
    assert not gather(scope, ("document",))["document"].items


def test_registered_pages_use_app_auth_without_starting_server(monkeypatch):
    from pramanyx.api import app

    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    monkeypatch.setenv("PRAMANYX_IDENTITY_FROM_PROXY", "1")
    # No lifespan startup. An unsigned request must stop at the app's auth dependency.
    client = TestClient(app)
    for method, url in (("GET", ROOT), ("POST", ROOT), ("PUT", ROOT + "/id"), ("DELETE", ROOT + "/id?revision=1")):
        assert client.request(method, url).status_code == 401


def test_page_search_quotes_readable_text_and_keeps_column_names(api):
    body = "## Retention\n\n| Field | Meaning |\n| --- | --- |\n| user\\_id | **Repeat buyers** |"
    create(api, title="Guide", domain="sales", body=body, state="published")
    for q in ("retention", "buyers"):
        result = api.get("/discover/search", params={"kind": "document", "connection_id": "c1", "q": q})
        hit, = result.json()["items"]
        assert hit["citation"]["excerpt"] == "Retention Field Meaning user_id Repeat buyers"
    assert api.get(ROOT).json()["pages"][0]["body"] == body


def test_files_follow_the_visible_revision_and_never_leak_through_library(api):
    upload = {"name": "freight.csv", "content": "YSwxCg=="}
    ext = {"name": "Guide", "url": "https://example.com/guide"}
    draft = create(api, attachments=[upload, ext])
    first = draft["attachments"][0]
    assert first["size"] == 4 and not first["content"]
    assert upload["content"] not in api.get(ROOT).text
    url = path(draft) + "/files/" + first["id"]
    assert api.get(url + "?revision=1", headers=BO).status_code == 404
    assert api.get(url + "?revision=1").content == b"a,1\n"
    assert api.post(ROOT, json={"kind": "page", "title": "Copy", "attachments": [first]}).status_code == 422
    live = edit(api, draft, state="published")
    result = api.get(url + "?revision=2", headers=BO)
    assert result.content == b"a,1\n" and "attachment" in result.headers["content-disposition"]
    assert api.get(url + "?revision=2&workspace_id=limited").status_code == 403
    private = edit(api, live, attachments=[], state="draft")
    assert api.get(url + "?revision=3").status_code == 404
    assert api.get(url + "?revision=2", headers=BO).status_code == 200
    edit(api, private, state="published")
    assert api.get(url + "?revision=2").status_code == 404


@pytest.mark.parametrize("bad", [{"name": "x", "url": "javascript:alert(1)"},
                                 {"name": "../a.txt", "content": "YQ=="}, {"name": "x.html", "content": "YQ=="},
                                 {"name": "a.csv", "content": "bad++"}, {"name": "a.csv", "id": "unknown"}])
def test_bad_page_attachment(api, bad):
    assert api.post(ROOT, json={"kind": "page", "title": "X", "attachments": [bad]}).status_code == 422


def test_inline_entity_reference_respects_current_profile(api, monkeypatch):
    from types import SimpleNamespace

    enabled = {"documents", "discover", "ontology"}
    monkeypatch.setattr(profiles, "allowed_tools", lambda req, ws: enabled)
    entity = SimpleNamespace(display_name="Restricted orders", description="Order details",
                             source_tables=["private_table"], identity_key="order_id")
    graph = SimpleNamespace(schema_name="sales", entities={"order": entity})
    monkeypatch.setattr("pramanyx.routers.ontology.served_ontology_graph", lambda *_: graph)
    ref = dict(kind="entity", id="sales/order", citation="a" * 32)
    page = create(api, related=[ref], state="published")
    assert page["related_details"][0]["tables"] == "private_table"
    enabled.remove("ontology")
    restricted = api.get(ROOT, headers=BO).json()["pages"][0]
    assert not restricted["related_details"] and not restricted["related"] and not restricted["related_names"]
    assert "private_table" not in str(restricted)
    assert api.post(ROOT, json={"kind": "page", "title": "Test", "related": [ref]}).status_code == 422


def test_page_rich_document_is_authoritative_and_revision_scoped(api):
    import json

    doc = {"type":"doc","content":[{"type":"paragraph","content":[
        {"type":"text","text":"Margin","marks":[{"type":"underline"}]},
        {"type":"pageCitation","attrs":{"token":"a"*32}}
    ]}]}
    data = json.dumps(doc)
    page = create(api, editor_doc=data, body="unrelated content",state="published")
    assert page["body"] == "Margin"
    assert page["editor_doc"] == data
    draft = edit(api, page, state="draft", editor_doc=data.replace("Margin","Cost"))
    assert draft["body"] == "Cost"
    public = api.get(ROOT, headers=BO).json()["pages"][0]
    assert public["body"] == "Margin" and public["editor_doc"] == data
    for bad in ("invalid",data.replace("paragraph","iframe"),data.replace("a"*32,"other")):
        assert api.put(path(draft), json={**draft,"editor_doc":bad}).status_code == 422
    assert edit(api, draft, editor_doc="", body="Plain")["body"] == "Plain"


def test_rich_table_sizes_and_text_shape():
    import json

    from pramanyx.knowledge.page_rich import page_text

    paragraph = {"type": "paragraph", "content": [{"type": "text", "text": "Revenue"}]}
    cell = {"type": "tableHeader", "attrs": {"colwidth": [120]}, "content": [paragraph]}
    row = {"type": "tableRow", "content": [cell]}
    doc = {"type": "doc", "content": [{"type": "table", "content": [row]}]}
    assert page_text(json.dumps(doc)) == "Revenue"
    for widths in ([0, 120], [5000], ["wide"], [False]):
        cell["attrs"]["colwidth"] = widths
        with pytest.raises(ValueError, match="column widths"):
            page_text(json.dumps(doc))
    cell["attrs"]["colwidth"] = None
    paragraph["text"] = "Hidden"
    with pytest.raises(ValueError, match="Unexpected page text"):
        page_text(json.dumps(doc))
