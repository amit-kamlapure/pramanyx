"""Published visuals share a definition, never another reader's results."""
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import duckdb
import pytest
from fastapi import HTTPException, Request, Response

from pramanyx.cards.models import StoredCard
from pramanyx.dashboards import cards, sharing, versions
from pramanyx.dashboards.delivery_access import reading_as
from pramanyx.dashboards.home import Home
from pramanyx.db import registry
from pramanyx.kernel.ledger import Ledger
from pramanyx.metastore import store as catalog
from pramanyx.org import context
from pramanyx.rbac import groups, row_policy
from pramanyx.rbac.store import assign_role
from pramanyx.routers import cards as card_routes
from pramanyx.routers import dashboards
from pramanyx.security.authz import Principal
from pramanyx.workspace import store as spaces

AUTHOR, FULL, NORTH = ("author@example.invalid", "analyst@example.invalid", "viewer@example.invalid")
BOARD = "orders"


@pytest.fixture
def shared(tmp_path, monkeypatch):
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    monkeypatch.setattr(registry, "REGISTRY_DB", tmp_path / "sources.db")
    ledger = Ledger(tmp_path / "ledger.db")
    monkeypatch.setattr(Ledger, "default", staticmethod(lambda: ledger))
    monkeypatch.setitem(row_policy.ROW_POLICIES, "viewer", {"orders": "region = 'North'"})
    path = tmp_path / "orders.duckdb"
    with duckdb.connect(str(path)) as db:
        db.execute("CREATE TABLE orders AS SELECT * FROM (VALUES ('North',113),('South',998)) t(region,amount)")
    org = "visual-" + uuid4().hex
    with context.using_org(org):
        conn = registry.add_connection("Orders", "duckdb", str(path))
        ws = next(w.id for w in spaces.list_workspaces() if w.is_default)
        groups.upsert_group(org, "sales", "Sales")
        for user in (AUTHOR, FULL, NORTH):
            assign_role(org, user, "viewer" if user == NORTH else "analyst")
            groups.add_member(org, "sales", "user:" + user)
            catalog.add_grant("user:" + user, "workspace:" + ws, "catalog_read")
        home = Home(conn, AUTHOR, BOARD)
        spec = json.loads(Path("web/lib/dashboards/premise.fixture.json").read_text())
        elements = spec["elements"]
        elements["sec-headline"]["children"] = []
        del elements["alert-rate"], elements["card-rate"], elements["card-net"]
        elements["tab-watches"]["props"]["hidden"] = True
        definitions = {
            "rows": ("SELECT region, amount FROM orders ORDER BY region", {}),
            "trend": ("SELECT DATE '2026-01-01' AS day, sum(amount) AS amount FROM orders", {}),
            "figure": ("SELECT sum(amount) FROM orders", {}),
        }
        for kind in ("table", "figure", "bar", "line", "area", "scatter"):
            setup = {"as": kind, "x": "amount" if kind == "scatter" else "region",
                     "series": [{"column": "amount", "agg": "sum"}]}
            definitions["query-" + kind] = ("SELECT region, amount FROM orders", {"shown": setup})
        ids = {}
        for name, (sql, render) in definitions.items():
            card = cards.place(home, StoredCard(id=uuid4().hex[:8], kind="chart" if name != "figure" else "kpi",
                                                title=name, sql=sql, render=render))
            ids[name] = card.id
            elements[name] = {"type": "Card", "props": {"card": card.id}, "children": []}
            elements["sec-headline"]["children"].append(name)
        hidden = cards.place(home, StoredCard(id=uuid4().hex[:8], title="Hidden", sql="SELECT 41"))
        elements["watch-rate"]["props"]["card"] = hidden.id
        spec["queries"] = {"summary": {"op": "sql", "label": "Sales",
                                       "args": {"sql": "SELECT sum(amount) AS total FROM orders"}}}
        elements["view"] = {"type": "QueryView", "props": {"query": "summary", "label": "Sales",
                                                           "shown": {"as": "table"}}, "children": []}
        elements["sec-headline"]["children"].append("view")
        actor = "user:" + AUTHOR
        kept = versions.keep(home, spec, approved_by=actor, source="fixture", written_by_model=False)
        assert kept.kept, kept.sentences
        released = versions.publish(home, [{"kind": "group", "id": "sales", "name": "Sales"}], approved_by=actor)
        assert released.kept, released.sentences
        private = cards.place(home, StoredCard(id=uuid4().hex[:8], title="Draft only", sql="SELECT 42"))
        elements[spec["root"]]["props"]["title"] = "Draft only"
        spec["queries"]["summary"]["args"]["sql"] = "SELECT 987654 AS draft_total"
        elements["rows"]["props"]["card"] = private.id
        assert versions.keep(home, spec, approved_by=actor, source="fixture", written_by_model=False).kept
        yield org, ws, conn, ids, hidden.id, private.id


def request(user):
    req = Request({"type": "http"})
    req.state.principal = Principal(user, context.current_org_id())
    return req


def test_local_reader_only_when_sign_in_is_off(monkeypatch):
    from pramanyx.dashboards.home import NOBODY_IN_PARTICULAR

    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "0")
    monkeypatch.setenv("PRAMANYX_LOCAL_USER", "fixture-operator")
    local = sharing.reader_access(NOBODY_IN_PARTICULAR)
    assert local["reader"] == "fixture-operator" and local == sharing.reader_access(NOBODY_IN_PARTICULAR)
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    with pytest.raises(sharing.Refused):
        sharing.reader_access(NOBODY_IN_PARTICULAR)


def test_current_reader_and_only_published_visible_placements(shared):
    org, ws, conn, ids, hidden, private = shared
    scopes = set()
    for person in (FULL, NORTH):
        with reading_as(person, ws):
            response = Response()
            result = dashboards.read_shared_dashboard(request(person), AUTHOR, BOARD, conn, response=response)
            assert "no-store" in response.headers["cache-control"]
            assert result["reader_access"]["reader"] == person
            scopes.add(result["reader_access"]["scope"])
            assert {c["id"] for c in result["cards"]} == set(ids.values())
            assert all(c["publication"]["version"] == 2 for c in result["cards"])
            assert all(x not in json.dumps(result) for x in (hidden, private, "Draft only", "draft_total"))
            for key in (hidden, private):
                with pytest.raises(HTTPException) as error:
                    card_routes.read_published_card(request(person), key, conn, AUTHOR, BOARD, 2)
                assert error.value.status_code == 404
    assert len(scopes) == 2
    assert groups.remove_member(org, "sales", "user:" + NORTH)
    with reading_as(NORTH, ws):
        for key in ids.values():
            with pytest.raises(HTTPException) as error:
                card_routes.read_published_card(request(NORTH), key, conn, AUTHOR, BOARD, 2)
            assert error.value.status_code == 404


def test_reader_policy_reaches_rows_trends_figures_and_all_query_shapes(shared):
    _, ws, conn, ids, _, _ = shared
    for person, amount in [(FULL, 1111), (NORTH, 113)]:
        with reading_as(person, ws):
            for name, key in ids.items():
                result = card_routes.read_published_card(request(person), key, conn, AUTHOR, BOARD, 2)
                assert not result["error"], (name, result)
                if name in ("trend", "figure", "query-figure"):
                    assert int(result["rows"][0][-1]) == amount, (name, result)
                else:
                    assert len(result["rows"]) == (2 if person == FULL else 1), (name, result)
                if name.startswith("query-"):
                    assert result["shown"]["as"] == name.removeprefix("query-")
                if person == NORTH:
                    values = {str(value) for row in result["rows"] for value in row}
                    assert "113" in values and values.isdisjoint({"South", "998", "1111"}), (name, result)


def test_mounted_two_readers_and_the_existing_general_query_permission(shared, monkeypatch):
    from fastapi.testclient import TestClient

    from pramanyx.api import app

    monkeypatch.setenv("PRAMANYX_TIER", "enterprise")
    org, ws, conn, ids, *_ = shared
    client = TestClient(app)
    path = f"/dashboards/shared/{AUTHOR}/{BOARD}"
    q = {"connection_id": conn}
    key = ids["query-bar"]
    placed = {**q, "dashboard_id": BOARD, "version": 2, "owner": AUTHOR}
    for person, count in [(FULL, 2), (NORTH, 1)]:
        headers = {"X-Pramanyx-Org": org, "X-Pramanyx-User": person, "X-Pramanyx-Workspace": ws}
        read = client.get(path, params=q, headers=headers)
        assert read.status_code == 200, read.text
        assert read.json()["reader_access"]["reader"] == person and "draft_total" not in read.text
        bar = client.post(f"/cards/{key}/published", params=placed, headers=headers)
        assert bar.status_code == 200 and len(bar.json()["rows"]) == count, bar.text
        assert bar.headers["cache-control"] == "private, no-store"
        # A named SQL query uses the general app route. Dashboard audience
        # membership gives no permission to submit arbitrary SQL there.
        result = client.post("/apps/call", params=q, headers=headers, json={
            **q, "op": "sql", "args": {"sql": "SELECT sum(amount) AS total FROM orders"}})
        if person == FULL:
            assert result.status_code == 200 and result.json()["ok"], result.text
        else:
            assert result.status_code == 403, result.text
    assert groups.remove_member(org, "sales", "user:" + NORTH)
    assert client.get(path, params=q, headers=headers).status_code == 404
    assert client.post(f"/cards/{key}/published", params=placed, headers=headers).status_code == 404


def test_workspace_grant_lost_while_listing_publications(shared, monkeypatch):
    from fastapi.testclient import TestClient

    from pramanyx.api import app

    monkeypatch.setenv("PRAMANYX_TIER", "enterprise")
    org, ws, conn, *_ = shared
    original = sharing.shared_with

    def listed(*args):
        items = original(*args)
        assert items and catalog.revoke_grant("user:" + NORTH, "workspace:" + ws, "catalog_read")
        return items

    monkeypatch.setattr(sharing, "shared_with", listed)
    headers = {"X-Pramanyx-Org": org, "X-Pramanyx-User": NORTH, "X-Pramanyx-Workspace": ws}
    result = TestClient(app).get("/dashboards/shared", params={"connection_id": conn}, headers=headers)
    assert result.status_code == 404 and "reader_access" not in result.text


def test_revocation_while_preparing_static_or_live_visuals(shared, monkeypatch):
    org, ws, conn, *_ = shared

    def revoke(*_):
        assert groups.remove_member(org, "sales", "user:" + NORTH)
        return {}

    monkeypatch.setattr(dashboards, "_pinned", revoke)
    with reading_as(NORTH, ws), pytest.raises(HTTPException) as error:
        dashboards.read_shared_dashboard(request(NORTH), AUTHOR, BOARD, conn)
    assert error.value.status_code == 404


def test_published_image_and_recorded_question_require_exact_current_placement(shared, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from pramanyx.api import app
    from pramanyx.automations import store as automations
    from pramanyx.control_plane import vending
    from pramanyx.dashboards import images, questions
    from pramanyx.files import store as files

    monkeypatch.setenv("PRAMANYX_TIER", "enterprise")
    monkeypatch.setattr(files, "_DB_PATH", tmp_path / "volumes.db")
    monkeypatch.setattr(vending, "STORAGE_ROOT", tmp_path / "uploads")
    org, ws, conn, *_ = shared
    home = Home(conn, AUTHOR, BOARD)
    actor = "user:" + AUTHOR
    png = b"\x89PNG\r\n\x1a\n" + bytes(64)
    image = images.put_image(conn, "sample.png", png, "image/png", uploaded_by=actor)["object"]
    effect = SimpleNamespace(kind="investigate", config={"session_id": questions.SESSION_PREFIX + "fixture"})
    automation = SimpleNamespace(conn_id=conn, enabled=True, effects=[effect])
    monkeypatch.setattr(automations, "get_automation", lambda key: automation if key == "question01" else None)
    monkeypatch.setattr(questions, "read", lambda key, first: {"saved": first})
    spec = versions.published(home.key)["spec"]
    for kind, props in [("Question", {"automation": "question01", "first": "seed01"}),
                        ("Image", {"object": image, "caption": "Published image"})]:
        key = kind.lower()
        spec["elements"][key] = {"type": kind, "props": props, "children": []}
        spec["elements"]["sec-headline"]["children"].append(key)
    kept = versions.keep(home, spec, approved_by=actor, source="fixture", written_by_model=False)
    assert kept.kept, kept.sentences
    published = versions.publish(home, [{"kind": "group", "id": "sales", "name": "Sales"}], approved_by=actor)
    assert published.kept, published.sentences
    client = TestClient(app, headers={"X-Pramanyx-Org": org, "X-Pramanyx-User": NORTH, "X-Pramanyx-Workspace": ws})
    params = {"connection_id": conn, "owner": AUTHOR, "dashboard_id": BOARD, "version": published.version}
    image_url = f"/dashboards/images/{image}"
    question_url = "/dashboards/questions/question01"
    for url, args in [(image_url, params), (question_url, {**params, "first": "seed01"})]:
        result = client.get(url, params=args)
        assert result.status_code == 200 and "no-store" in result.headers["cache-control"], result.text
        if url == question_url:
            assert result.json() == {"saved": "seed01"}
        else:
            assert result.content == png
        assert client.get(url, params={**args, "version": 2}).status_code == 404
        assert client.get(url, params={**args, "dashboard_id": ""}).status_code == 404
    assert client.get(question_url, params={**params, "first": "other1"}).status_code == 404
    assert client.get("/dashboards/questions/question02", params={**params, "first": "seed01"}).status_code == 404
    assert client.get("/dashboards/images/unplaced", params=params).status_code == 404

    def withdrawing(*args, **kwargs):
        assert groups.remove_member(org, "sales", "user:" + NORTH)
        return {"saved": "withheld"}

    monkeypatch.setattr(questions, "read", withdrawing)
    denied = client.get(question_url, params={**params, "first": "seed01"})
    assert denied.status_code == 404 and "withheld" not in denied.text
    assert client.get(image_url, params=params).status_code == 404


def test_hidden_query_definitions_excluded_without_losing_visible_dependencies():
    spec = {"queries": {name: {"op": "sql", "args": {"sql": f"SELECT '{name}'"}}
                        for name in ("private", "both", "parameter")},
            "values": {"rate": {"from": {"by": "query", "card": "parameter"}}},
            "elements": {
                "tabs": {"type": "Tabs", "children": ["show", "hide"]},
                "show": {"type": "Tab", "props": {"name": "A"}, "children": ["visible"]},
                "hide": {"type": "Tab", "props": {"name": "B", "hidden": True},
                         "children": ["private", "both", "parameter"]},
                **{key: {"type": "QueryView", "props": {"query": "both" if key == "visible" else key}}
                   for key in ("visible", "private", "both", "parameter")},
            }}
    visible = sharing.without_hidden_pages(spec)
    assert set(visible["queries"]) == {"both", "parameter"}
    assert "private" not in json.dumps(visible) and "private" in spec["queries"]
