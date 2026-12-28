"""Roadmap 43. Drive FastMCP and the Answers HTTP contract in process on synthetic data."""
import asyncio
import json
from types import SimpleNamespace

import duckdb
import httpx
import pytest
from fastapi import FastAPI, Request
from mcp.server.fastmcp.exceptions import ToolError

from pramanyx.mcp import client, policy, server
from pramanyx.security import delegation


@pytest.fixture
def person(tmp_path, monkeypatch):
    monkeypatch.setenv("PRAMANYX_SYSTEM_DB", str(tmp_path / "ledger.db"))
    monkeypatch.setenv("PRAMANYX_LOCAL_USER", "operator@example.invalid")
    monkeypatch.delenv("PRAMANYX_REQUIRE_IDENTITY", raising=False)
    monkeypatch.setattr(server, "_policy_cache", {})
    monkeypatch.setattr(server, "_opened", {})
    monkeypatch.setattr(server, "_LIVE_SOURCES", set())
    kept = tmp_path / "person"
    monkeypatch.setenv("PRAMANYX_DELEGATION_FILE", str(kept))
    return kept


def connect(monkeypatch, transport):
    api = client.PramanyxClient(base_url="http://testserver", transport=transport,
                                org="other", user="server", bearer="synthetic")
    monkeypatch.setattr(server, "_client", api)
    return api


async def call_tool(tool, **arguments):
    result = await server.mcp.call_tool(tool, arguments)
    return result if isinstance(result, dict) else json.loads(result[0].text)


def call(tool, **arguments):
    return asyncio.run(call_tool(tool, **arguments))


def seed_orders(tmp_path):
    from pramanyx.db import registry
    from pramanyx.ontology import store as ontology
    from pramanyx.ontology.models import EntityProperty, OntologyEntity, OntologyGraph
    from pramanyx.semantic.metrics import MetricDefinition, save_metric
    from pramanyx.workspace import store as workspaces

    database = tmp_path / "orders.duckdb"
    with duckdb.connect(str(database)) as db:
        db.execute("CREATE SCHEMA sales; CREATE TABLE sales.orders AS SELECT * FROM (VALUES "
                   "(1, 12, 'east', true), (2, 5, 'east', true), (3, 40, 'west', true), "
                   "(4, 500, 'east', false)) t(id, amount, region, paid)")
    workspace = workspaces.create_workspace("Read scope").id
    conn = registry.add_connection("Orders", "duckdb", str(database), workspace_id=workspace)
    fields = {"id": "INTEGER", "amount": "INTEGER", "region": "VARCHAR", "paid": "BOOLEAN"}
    entity = OntologyEntity(id="Order", display_name="Order", source_tables=["sales.orders"], identity_key="id",
                            grain_verified=True, properties={k: EntityProperty(name=k, data_type=t)
                                                            for k, t in fields.items()})
    graph = OntologyGraph(connection_id=conn, schema_name="sales", schema_fingerprint="sales-v1",
                          entities={"Order": entity})
    ontology.save_ontology(conn, "sales", graph.schema_fingerprint, graph)
    save_metric(MetricDefinition(name="revenue", label="Revenue", connection=conn, schema_name="sales",
                                 source="orders", measure="SUM(amount)", filters=["paid = true"],
                                 sql="SELECT SUM(amount) FROM sales.orders WHERE paid = true",
                                 status="approved", version=3, unit="USD", tables=["sales.orders"]))
    return conn, workspace


@pytest.fixture
def orders(tmp_path, monkeypatch, person):
    from pramanyx.db import registry
    from pramanyx.ontology import store as ontology
    from pramanyx.util.json_store import KeyedJsonStore
    from pramanyx.workspace import store as workspaces

    monkeypatch.setattr(registry, "REGISTRY_DB", tmp_path / "registry.db")
    monkeypatch.setattr(workspaces, "_DB_PATH", tmp_path / "workspaces.db")
    monkeypatch.setattr(ontology, "_store", KeyedJsonStore(tmp_path / "ontology.json"))
    metrics_path = tmp_path / "metrics.json"
    metrics_path.write_text("[]")
    monkeypatch.setenv("PRAMANYX_METRICS_PATH", str(metrics_path))
    return seed_orders(tmp_path)


@pytest.mark.parametrize("identity", [False, True], ids=["local", "proxy-editor"])
def test_delegated_read_matches_answers_and_both_saved_receipts(person, tmp_path, monkeypatch, identity, orders):
    from pramanyx.api import app
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.workspace import store as workspaces

    if identity:
        from pramanyx.rbac import store
        monkeypatch.setattr(store, "_DB_PATH", tmp_path / "roles.db")
        monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
        monkeypatch.setenv("PRAMANYX_IDENTITY_FROM_PROXY", "1")
        monkeypatch.setenv("PRAMANYX_RBAC_AUTO_BOOTSTRAP", "0")
        store.assign_role("default", "reader@example.invalid", "analyst")

    conn, workspace = orders
    from pramanyx.metastore.store import add_grant
    add_grant("user:reader@example.invalid", "workspace:" + workspace, privilege="catalog_read", source="explicit")
    monkeypatch.setenv("PRAMANYX_AGENT_POLICY_LEVEL", "read")
    monkeypatch.setenv("PRAMANYX_AGENT_POLICY_TOOLS", "get_metric")
    monkeypatch.setenv("PRAMANYX_AGENT_POLICY_CONNECTIONS", conn)
    transport = httpx.ASGITransport(app=app)
    connect(monkeypatch, transport)
    headers = {"X-Pramanyx-Workspace": workspace, "X-Pramanyx-Org": "default",
               "X-Pramanyx-User": "reader@example.invalid"}
    filters = [{"path": "region", "op": "=", "value": "east"}]

    async def compare():
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver", headers=headers) as ui:
            issued = (await ui.post("/auth/delegation")).raise_for_status().json()
            assert issued["user_id"] == "reader@example.invalid"
            person.write_text(issued["token"])
            metrics = (await ui.get("/metrics", params={"connection_id": conn})).raise_for_status().json()
            selected = next(m for m in metrics if m["name"] == "revenue")
            body = {"connection_id": conn, "metric": "revenue", "schema_name": selected["home_schema"],
                    "coworker_digest": selected["definition_digest"], "filters": filters}
            response = await ui.post("/metrics/query", json=body)
            assert response.status_code == 200, response.text
            answer = response.json()
            tool = await call_tool("get_metric", connection=conn, name="revenue", schema="sales", filters=filters)
            assert tool.get("rows") == answer["rows"], tool
            assert int(tool["value"]) == 17 and tool["unit"] == "USD"
            assert tool["caller"] == "delegated" and issued["token"] not in json.dumps(tool)
            assert tool["scope"] == {"workspace_id": workspace, "connection_id": conn,
                                     "schema": "sales", "dataset": "sales"}
            assert tool["sql"] == answer["sql"]
            assert tool["semantic_plan"] == answer["semantic_plan"]
            assert tool["semantic_plan"]["cut"]["filters"] == filters
            assert tool["receipt_id"] and tool["receipt_id"] != answer["receipt_id"]
            params = {"left": answer["receipt_id"], "right": tool["receipt_id"]}
            diff = (await ui.get("/answer-comparisons/difference", params=params)).raise_for_status().json()
            assert diff["same_plan"] and [row["delta"] for row in diff["rows"]] == ["0"]
            for side in ("left", "right"):
                receipt = diff[side]
                assert receipt["plan_verified"] and receipt["plan_id"] == answer["semantic_plan"]["id"]
                assert receipt["definition_digest"] == selected["definition_digest"]
                assert receipt["cut"]["filters"] == filters and receipt["schema"] == "sales"
            for key, value in [("X-Pramanyx-User", "other@example.invalid"), ("X-Pramanyx-Workspace", "")]:
                assert (await ui.get("/answer-comparisons/difference", params=params, headers={key: value})).status_code == 404

    asyncio.run(compare())
    another = workspaces.create_workspace("Another scope", connection_ids=[conn])
    add_grant("user:reader@example.invalid", "workspace:" + another.id, privilege="catalog_read", source="explicit")
    with pytest.raises(ToolError, match="No unique workspace"):
        call("get_metric", connection=conn, name="revenue", schema="sales", filters=filters)
    calls = [event["payload"] for event in Ledger.default().events(kind="mcp.tool_call", limit=50)
             if event["payload"].get("connection") == conn and event["payload"]["route"] == "/metrics/query"]
    assert len(calls) == 1
    audit = calls[0]
    assert audit["actor"] == "reader@example.invalid" and audit["tool"] == "get_metric"
    assert audit["allowed"] and audit["required_level"] == audit["policy_level"] == "read"
    assert audit["args"]["query"]["workspace_id"] == workspace
    assert audit["args"]["body"]["coworker_digest"] and audit["args"]["body"]["filters"] == filters


def test_expiry_stops_new_action_even_if_sign_in_is_off(person, monkeypatch):
    from pramanyx.routers.authcfg import router
    from pramanyx.security.authz import resolve_actor

    clock = SimpleNamespace(time=lambda: 1000)
    monkeypatch.setattr(delegation, "time", clock)
    secret, expiry = delegation.mint("reader@example.invalid", "default")
    person.write_text(secret)
    app = FastAPI()
    app.include_router(router)
    actions = []

    @app.get("/org-settings/agent-policy")
    def allowed():
        return {"effective": {"level": "act"}}

    @app.post("/jobs/{job}/cancel")
    def cancel(job: str, request: Request):
        assert "authorization" not in request.headers and client.IDENTITY_ORG_HEADER not in request.headers
        assert request.headers[client.IDENTITY_USER_HEADER] == "reader@example.invalid"
        assert request.headers[client.TOOL_HEADER] == "cancel_job"
        actions.append((job, resolve_actor(request)))
        return {"cancelled": job}

    connect(monkeypatch, httpx.ASGITransport(app=app))
    assert call("cancel_job", job_id="first") == {"cancelled": "first"}
    clock.time = lambda: expiry
    with pytest.raises(ToolError, match="Delegation") as error:
        call("cancel_job", job_id="second")
    assert actions == [("first", "reader@example.invalid")]
    assert secret not in str(error.value)
    assert client.CURRENT_DELEGATION.get() is None and not client.CURRENT_TOOL.get()


def test_read_policy_change_is_specific_to_the_tool():
    assert policy.route_level("POST", "/metrics/query", "get_metric") == policy.tool_level("get_metric") == "read"
    assert policy.route_level("POST", "/metrics/query", "other") == "act"
    assert policy.route_level("POST", "/metrics/{name}/transition", "get_metric") == "act"


@pytest.mark.parametrize("contents", [None, "", "malformed", "abc\n" * 12])
def test_configured_host_without_a_usable_person_never_uses_server_credentials(person, monkeypatch, contents):
    if contents is not None:
        person.write_text(contents)
    connect(monkeypatch, httpx.MockTransport(lambda request: pytest.fail("unexpected API call")))
    with pytest.raises(ToolError, match="(?i)delegation"):
        call("cancel_job", job_id="held")


def test_revocation_between_policy_and_dispatch_cannot_switch_people(person, monkeypatch):
    from pramanyx.routers.authcfg import router

    original, _ = delegation.mint("first@example.invalid", "default")
    replacement, _ = delegation.mint("second@example.invalid", "default")
    person.write_text(original)
    app = FastAPI()
    app.include_router(router)

    @app.get("/org-settings/agent-policy")
    def rotate():
        assert delegation.revoke(original)
        person.write_text(replacement)
        return {"effective": {"level": "act"}}

    @app.post("/jobs/{job}/cancel")
    def cancel():
        pytest.fail("actor changed before dispatch")

    connect(monkeypatch, httpx.ASGITransport(app=app))
    with pytest.raises(ToolError, match="Delegation"):
        call("cancel_job", job_id="held")
    assert client.CURRENT_DELEGATION.get() is None


@pytest.mark.parametrize("fault", ["receipt", "version", "scope", "filter", "rows"])
def test_scalar_with_unverifiable_evidence_returns_no_figure(monkeypatch, fault):
    monkeypatch.delenv("PRAMANYX_DELEGATION_FILE", raising=False)
    filters = [{"path": "region", "op": "=", "value": "east"}]
    seen = []

    def respond(request):
        seen.append(request.url.path)
        if request.url.path == "/metrics":
            return httpx.Response(200, json=[{"name": "revenue", "status": "approved", "home_schema": "sales",
                                              "definition_digest": "v3"}])
        assert request.url.path == "/metrics/query"
        body = json.loads(request.content)
        assert body["coworker_digest"] == "v3" and body["schema_name"] == "sales"
        assert body["filters"] == filters and "sql" not in body
        plan = {"id": "p", "connection_id": "c", "schema": "sales", "dataset": "sales", "metric": "revenue",
                "sql": "SELECT 17", "definition_digest": "v3", "cut": {"filters": filters}}
        plan.update({"version": {"definition_digest": "v4"}, "scope": {"schema": "staging"},
                     "filter": {"cut": {}}}.get(fault, {}))
        return httpx.Response(200, json={"semantic_plan": plan, "sql": plan["sql"],
                                         "receipt_id": "" if fault == "receipt" else "r",
                                         "rows": [] if fault == "rows" else [[17]]})

    api = connect(monkeypatch, httpx.MockTransport(respond))
    result = asyncio.run(api.get_metric(connection="c", name="revenue", filters=filters))
    assert result.get("grouped_error") and not {"rows", "value", "receipt_id", "semantic_plan"}.intersection(result)
    assert seen == ["/metrics", "/metrics/query"]


def test_service_revoked_after_admission_never_acts_as_server(person, monkeypatch):
    from pramanyx.mcp import callers

    monkeypatch.setattr(callers, "_answers", {})
    headers = {client.SERVICE_NAME_HEADER: "reader", client.SERVICE_KEY_HEADER: "fixture-key"}
    context = SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(headers=headers)))
    monkeypatch.setattr(server.mcp, "get_context", lambda: context)
    seen = []

    def respond(request):
        assert request.url.path == "/ledger/v1/principals/service/me"
        assert request.headers[client.SERVICE_NAME_HEADER] == "reader"
        assert client.DELEGATION_HEADER not in request.headers and "authorization" not in request.headers
        seen.append(request.url.path)
        if len(seen) == 1:
            return httpx.Response(200, json={"name": "reader", "grant": {"areas": ["catalog:read"]}})
        return httpx.Response(401)

    api = connect(monkeypatch, httpx.MockTransport(respond))
    status, _ = asyncio.run(callers.answer("reader", "fixture-key", api))
    assert status == 200
    with pytest.raises(ToolError, match="active principal"):
        call("get_metric", connection="c", name="revenue")
    assert len(seen) == 2 and client.CURRENT_CALLER.get() is None


def test_api_rechecks_delegation_on_the_action_with_sign_in_disabled(person, monkeypatch):
    from fastapi.testclient import TestClient

    from pramanyx.api import app
    from pramanyx.security import service_principals

    api = TestClient(app)
    clock = SimpleNamespace(time=lambda: 1000)
    monkeypatch.setattr(delegation, "time", clock)
    secret, expires = delegation.mint("reader@example.invalid", "default")
    headers = {delegation.HEADER: secret, client.AGENT_HEADER: "mcp", client.TOOL_HEADER: "remember_for_me",
               client.IDENTITY_ORG_HEADER: "default", client.IDENTITY_USER_HEADER: "operator@example.invalid"}
    assert api.get("/auth/delegation", headers=headers).status_code == 200
    clock.time = lambda: expires
    for credential in (secret, "", "invalid"):
        refused = api.post("/me/memories", headers={**headers, delegation.HEADER: credential},
                           json={"text": "Should never persist"})
        assert refused.status_code == 401
    fresh, _ = delegation.mint("reader@example.invalid", "default")
    assert api.get("/auth/delegation", headers={delegation.HEADER: fresh}).status_code == 200
    assert delegation.revoke(fresh)
    assert api.post("/me/memories", headers={delegation.HEADER: fresh}, json={"text": "Revoked"}).status_code == 401
    assert api.get("/me/memories").json()["memories"] == []
    assert api.get("/me/memories", headers={service_principals.NAME_HEADER: "unknown"}).status_code == 401


def test_service_metric_post_honours_area_connection_entity_workspace_and_role(orders, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from pramanyx.api import app
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.rbac import store
    from pramanyx.security import service_principals as services
    from pramanyx.semantic.metrics import MetricDefinition, save_metric
    from pramanyx.workspace.store import create_workspace

    conn, space = orders
    api = TestClient(app)
    monkeypatch.setenv("PRAMANYX_AGENT_POLICY_LEVEL", "read")
    monkeypatch.setenv("PRAMANYX_AGENT_POLICY_TOOLS", "get_metric")
    monkeypatch.setattr(store, "_DB_PATH", tmp_path / "rbac.db")
    monkeypatch.setenv("PRAMANYX_RBAC_AUTO_BOOTSTRAP", "0")
    monkeypatch.setenv("PRAMANYX_IDENTITY_FROM_PROXY", "1")

    def reader(name, area="catalog:read", entity="Order", connection=conn):
        _, key = services.mint(name, org_id="default", by="owner@example.invalid", connections=[connection],
                               areas=[area], entities=[entity])
        from pramanyx.metastore.store import add_grant
        add_grant("service:" + name, "workspace:" + space, privilege="catalog_read", source="explicit")
        return {services.NAME_HEADER: name, services.KEY_HEADER: key, client.TOOL_HEADER: "get_metric",
                "X-Pramanyx-Workspace": space}

    allowed = reader("catalog")
    definition_hash = api.get("/metrics", params={"connection_id": conn}, headers=allowed).json()[0]["definition_digest"]
    body = {"connection_id": conn, "metric": "revenue", "schema_name": "sales", "coworker_digest": definition_hash,
            "filters": [{"path": "region", "op": "=", "value": "east"}]}

    def query(headers, payload=body, **kwargs):
        return api.post("/metrics/query", headers=headers, json=payload, **kwargs)

    permitted = query(allowed).raise_for_status().json()
    assert int(permitted["rows"][0][0]) == 17 and permitted["receipt_id"]
    assert permitted["semantic_plan"]["cut"]["filters"] == body["filters"]
    assert query(reader("other-area", area="objects:read")).json()["detail"]["code"] == policy.CODE_AREA
    assert query(reader("other-entity", entity="Customer")).json()["detail"]["code"] == policy.CODE_ENTITY
    limited = reader("other-scope", connection="elsewhere")
    assert query(limited, params={"conn_id": "elsewhere"}).json()["detail"]["code"] == policy.CODE_GRANT_CONNECTION
    assert api.get("/metrics", headers=limited, params={"conn_id": "elsewhere"}).status_code == 403
    assert query({**allowed, client.TOOL_HEADER: "other"}).status_code == 403
    assert query(allowed, {**body, "capture_for_review": True}).status_code == 403
    assert query(allowed, {**body, "sql": "SELECT 1"}).status_code == 403
    assert query({**allowed, "X-Pramanyx-Workspace": create_workspace("Empty").id}).status_code == 404
    assert query({**allowed, delegation.HEADER: delegation.mint("user", "default")[0]}).status_code == 401
    assert api.post("/metrics/revenue/transition", headers=allowed, json={}).status_code == 403
    save_metric(MetricDefinition(name="opaque", label="Opaque", connection=conn, schema_name="sales",
                                 status="approved", sql="SELECT SUM(amount) FROM sales.orders"))
    assert query(allowed, {**body, "metric": "opaque"}).json()["detail"]["code"] == policy.CODE_ENTITY
    save_metric(MetricDefinition(name="draft", label="Draft", connection=conn, schema_name="sales",
                                 status="draft", sql="SELECT SUM(amount) FROM sales.orders"))
    assert query(allowed, {"connection_id": conn, "metric": "draft", "schema_name": "sales"}).status_code == 403
    monkeypatch.setenv("PRAMANYX_AGENT_POLICY_CONNECTIONS", "elsewhere")
    assert query(allowed, params={"connection_id": "elsewhere"}).json()["detail"]["code"] == policy.CODE_CONNECTION
    monkeypatch.setenv("PRAMANYX_AGENT_POLICY_CONNECTIONS", conn)
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    assert query(allowed).json()["detail"]["error"] == "permission_denied"
    store.assign_role("default", "service:catalog", "analyst")
    assert query(allowed).status_code == 200
    services.revoke("catalog", by="owner@example.invalid")
    monkeypatch.delenv("PRAMANYX_REQUIRE_IDENTITY")
    assert query(allowed).status_code == 401
    events = [e["payload"] for e in Ledger.default().events(kind="mcp.tool_call", limit=100)
              if e["payload"]["route"] == "/metrics/query" and e["payload"]["allowed"]]
    assert len(events) == 2 and all(e["actor"] == "service:catalog" and e["connection"] == conn for e in events)


def test_catalog_service_tool_reads_only_the_permitted_connection(orders, monkeypatch):
    from pramanyx.api import app
    from pramanyx.security import service_principals as services

    conn, space = orders
    from pramanyx.metastore.store import add_grant
    add_grant("service:scoped-reader", "workspace:" + space, privilege="catalog_read", source="explicit")
    _, key = services.mint("scoped-reader", org_id="default", by="owner@example.invalid",
                           connections=[conn], areas=["catalog:read"], entities=["Order"])
    from starlette.datastructures import Headers
    headers = Headers({services.NAME_HEADER: "scoped-reader", services.KEY_HEADER: key,
                       "X-Pramanyx-Workspace": space})
    context = SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(headers=headers)))
    monkeypatch.setattr(server.mcp, "get_context", lambda: context)
    monkeypatch.setenv("PRAMANYX_AGENT_POLICY_LEVEL", "read")
    connect(monkeypatch, httpx.ASGITransport(app=app))
    result = call("get_metric", connection=conn, name="revenue", schema="sales",
                  filters=[{"path": "region", "op": "=", "value": "east"}])
    assert result["caller"] == "service" and result["receipt_id"] and int(result["value"]) == 17
    assert result["scope"]["connection_id"] == conn and key not in json.dumps(result)
    assert result["scope"]["workspace_id"] == space
    assert client.CURRENT_WORKSPACE.get() is None
    with pytest.raises(ToolError, match=policy.CODE_GRANT_CONNECTION):
        call("get_metric", connection="outside", name="revenue", schema="sales")
