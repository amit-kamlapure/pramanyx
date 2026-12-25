"""Offline protocol exchanges through the mounted integration router and a local mirror."""
import base64
from contextlib import nullcontext
import hmac
import json
import time
from uuid import uuid4

from cryptography.fernet import Fernet
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
import pytest

from pramanyx.connectors.api import base_sync
from pramanyx.connectors.extensions import api_releases
from pramanyx.connectors.registry import build_connector
from pramanyx.pipeline import incremental
from pramanyx.routers import fabric as reviews, integration_mirrors as channels, integrations, marketplace

SECRET = "whsec_fixture_only_0123456789"
ORIGIN = "https://hooks.example.test"


@pytest.fixture(params=["stripe", "hubspot", "frappe"])
def granted(request, monkeypatch, tmp_path):
    engine = request.param
    table, column = ("tickets", "hs_pipeline_stage") if engine == "hubspot" else ("invoices", "status")
    if engine == "frappe":
        column = "outstanding_amount"
    monkeypatch.setenv("PRAMANYX_SECRET_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("PRAMANYX_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(base_sync, "_STATE_ROOT", tmp_path)
    monkeypatch.setattr(base_sync, "_SYNC_ROOT", tmp_path / "api_sync")
    key = "secret_key" if engine == "stripe" else "access_token"
    meta = (dict(base_url="https://erp.example.test", api_key="fixture", api_secret="fixture")
            if engine == "frappe" else {key: "fixture"})
    db = build_connector(engine, "", connection_id=engine, meta={**meta, "objects": table})
    value = "65.25" if engine == "frappe" else "approved"
    monkeypatch.setattr(db, "_fetch_page", lambda *a, **kw: (
        [{db.key_column: "42", column: value, "email": "private@example.test", "customer": "private-customer"}], None))
    assert db.sync_all() == {table: 1}
    for mod in (reviews, incremental, marketplace):
        monkeypatch.setattr(mod, "get_conn_type", lambda conn: engine)
    monkeypatch.setattr(incremental, "get_meta", lambda conn: db._meta)
    monkeypatch.setattr(reviews.fabric_mirrors, "get_meta", lambda conn: db._meta)
    monkeypatch.setattr(reviews, "pipeline_scope", lambda *a, **kw: "scope")
    monkeypatch.setattr(reviews, "open_source", lambda conn: nullcontext(db))
    monkeypatch.setattr(channels, "assignment", lambda *a, **kw: nullcontext(({}, lambda: None)))
    for mod in (reviews, incremental):
        monkeypatch.setattr(mod, "source_visible", lambda *a: True)
    owner = uuid4().hex
    manifest = next(m for m in api_releases() if m.engine == engine and m.table == "main." + table and m.column == column)
    grant = marketplace.Grant(document=manifest.model_dump_json(), fingerprint=manifest.fingerprint,
                              conn_id=engine, external_id="42", name="Review", revision=0)
    item = marketplace.install("new", grant, Request({"type": "http", "headers": []}), owner)
    app = FastAPI()
    app.include_router(integrations.router)
    app.dependency_overrides[reviews.review_session] = lambda: owner
    with TestClient(app) as client:
        yield client, "/integrations/mirrors/" + item["id"], engine, owner
    db.close()


def signed(engine, path, raw, delta=0):
    stamp = str(int(time.time()) + delta)
    if engine == "frappe":
        mac = hmac.digest(SECRET.encode(), raw, "sha256")
        return {"content-type": "application/json", "X-Frappe-Webhook-Signature": base64.b64encode(mac).decode()}
    if engine == "stripe":
        mac = hmac.digest(SECRET.encode(), stamp.encode() + b"." + raw, "sha256").hex()
        return {"content-type": "application/json", "stripe-signature": f"t={stamp},v1=other,v1={mac}"}
    stamp += "000"
    mac = hmac.digest(SECRET.encode(), ("POST" + ORIGIN + path).encode() + raw + stamp.encode(), "sha256")
    return {"content-type": "application/json", "x-hubspot-request-timestamp": stamp,
            "x-hubspot-signature-v3": base64.b64encode(mac).decode()}


def event(engine, path, record="42"):
    if engine == "frappe":
        return dict(channel=path.split("/")[-1], doctype="Sales Invoice", name=record,
                    modified="2026-12-02 12:00:01.456789", status="untrusted")
    if engine == "stripe":
        return dict(object="event", id="evt_42", type="invoice.paid", livemode=False,
                    data=dict(object=dict(id=record, object="invoice", status="untrusted")))
    return [dict(subscriptionId=1, eventId=2, occurredAt=3, objectId=int(record), portalId=9,
                 subscriptionType="ticket.propertyChange", propertyName="hs_pipeline_stage",
                 propertyValue="untrusted")]


def webhook(engine):
    return dict(action="enable_webhook", secret=SECRET, origin=ORIGIN,
                account={"stripe": "test", "hubspot": "9", "frappe": ""}[engine])


def test_delivery_is_signed_scoped_durable_and_idempotent(granted, tmp_path):
    client, url, engine, owner = granted
    setup = client.put(url, json=webhook(engine))
    assert setup.status_code == 200 and SECRET not in setup.text
    path = setup.json()["hook_path"]
    raw = json.dumps(event(engine, path)).encode()
    auth = signed(engine, path, raw)
    assert client.post(path, content=raw + b" ", headers=auth).status_code == 401
    if engine != "frappe":
        assert client.post(path, content=raw, headers=signed(engine, path, raw, -400)).status_code == 401
        assert client.post(path, content=raw, headers=signed(engine, path, raw, 400)).status_code == 401
    other = json.dumps(event(engine, path, "43")).encode()
    assert client.post(path, content=other, headers=signed(engine, path, other)).status_code == 204
    assert client.get(url).json()["latest"] is None
    for _ in range(2):
        assert client.post(path, content=raw, headers=auth).status_code == 204
    assert client.get(url).json()["latest"]["count"] == 1
    stored = (tmp_path / "integration_channels.db").read_bytes()
    assert SECRET.encode() not in stored and b"untrusted" not in stored
    assert client.put(url, json={"action": "disable_webhook"}).status_code == 200
    assert client.post(path, content=raw, headers=auth).status_code == 401


def test_mcp_protocol_and_revocation(granted, monkeypatch):
    client, url, engine, owner = granted
    key = client.put(url, json={"action": "enable_mcp"}).json()["key_once"]
    assert key not in client.get(url).text
    headers = {"accept": "application/json, text/event-stream", "x-mirror-key": key}

    def rpc(method, **params):
        return client.post(url + "/mcp", headers=headers,
                           json=dict(jsonrpc="2.0", id=1, method=method, params=params))

    assert client.post(url + "/mcp", json={}).status_code == 401
    init = rpc("initialize", protocolVersion="2025-03-26", capabilities={}, clientInfo={"name": "test", "version": "1"})
    assert "tools" in init.json()["result"]["capabilities"]
    tool, = rpc("tools/list").json()["result"]["tools"]
    assert tool["annotations"]["readOnlyHint"] and engine in tool["name"]
    assert rpc("tools/call", name=tool["name"], arguments={"id": "43"}).json()["result"]["isError"]
    assert rpc("tools/call", name="write", arguments={}).json()["result"]["isError"]
    read = rpc("tools/call", name=tool["name"], arguments={})
    expected = "65.250000000" if engine == "frappe" else "approved"
    assert read.json()["result"]["structuredContent"]["value"] == expected, read.text
    assert "private-customer" not in read.text
    assert "private@example.test" not in read.text
    assert client.put(url, json={"action": "disable_mcp"}).status_code == 200
    assert rpc("tools/list").status_code == 401
    monkeypatch.setattr(channels, "manages_shared_integrations", lambda _: False)
    assert client.put(url, json={"action": "enable_mcp"}).status_code == 403


def test_withdrawal_closes_both_channels(granted):
    client, url, engine, owner = granted
    hook = client.put(url, json=webhook(engine)).json()["hook_path"]
    marketplace.revoke(url.split("/")[-1], marketplace.Revocation(revision=1), owner)
    raw = json.dumps(event(engine, hook)).encode()
    assert client.post(hook, content=raw, headers=signed(engine, hook, raw)).status_code == 403
    assert client.get(url).status_code == 410


def test_invalid_scope_and_body_are_not_ingested(granted):
    client, url, engine, owner = granted
    config = webhook(engine)
    invalid = client.put(url, json={**config, "origin": "http://example.test"})
    assert invalid.status_code == 422 and SECRET not in invalid.text
    path = client.put(url, json=config).json()["hook_path"]
    wrong = event(engine, path)
    if engine == "hubspot":
        wrong[0]["portalId"] = 10
    elif engine == "frappe":
        wrong["doctype"] = "CRM Deal"
    else:
        wrong["livemode"] = True
    raw = json.dumps(wrong).encode()
    assert client.post(path, content=raw, headers=signed(engine, path, raw)).status_code == 403
    duplicate = b'{"id":"1","id":"2"}'
    assert client.post(path, content=duplicate, headers=signed(engine, path, duplicate)).status_code == 400
    oversized = b"x" * (256 * 1024 + 1)
    assert client.post(path, content=oversized, headers=signed(engine, path, oversized)).status_code == 413
    if engine == "hubspot":
        assert client.post(path, content=raw, headers=signed(engine, "/wrong", raw)).status_code == 401
    assert client.get(url).json()["latest"] is None


@pytest.mark.parametrize("granted", ["frappe"], indirect=True)
def test_frappe_signed_version_survives_reenable_and_cannot_change_evidence(granted):
    client, url, engine, owner = granted
    settings = client.put(url, json=webhook(engine)).json()
    path = settings["hook_path"]
    assert settings["doctype"] == "Sales Invoice" and path.endswith(settings["channel"])
    before = reviews.fabric.history(owner, url.split("/")[-1])

    def deliver(**changes):
        raw = json.dumps({**event(engine, path), **changes}).encode()
        return client.post(path, content=raw, headers=signed(engine, path, raw)).status_code

    assert deliver(channel="another-installation") == 403
    assert deliver(modified=None) == 400
    assert deliver(modified="2026-02-30 12:00:00") == 400
    assert deliver() == 204
    assert client.put(url, json={"action": "disable_webhook"}).status_code == 200
    assert client.put(url, json=webhook(engine)).status_code == 200
    assert deliver(modified="2026-12-02T12:00:01.456789", status="other") == 204
    assert client.get(url).json()["latest"]["count"] == 1
    assert deliver(modified="2026-12-02 12:00:01.456790") == 204
    assert client.get(url).json()["latest"]["count"] == 2
    assert reviews.fabric.history(owner, url.split("/")[-1]) == before


def test_mcp_rechecks_access_and_key_on_every_request(granted, monkeypatch):
    client, url, engine, owner = granted
    key = client.put(url, json={"action": "enable_mcp"}).json()["key_once"]
    body = dict(jsonrpc="2.0", id=1, method="tools/list")
    headers = {"accept": "application/json, text/event-stream", "x-mirror-key": key}
    assert client.post(url + "/mcp", headers={**headers, "origin": ORIGIN}, json=body).status_code == 403
    assert client.post(url + "/mcp", headers={**headers, "x-mirror-key": "invalid"}, json=body).status_code == 401
    monkeypatch.setattr(reviews, "source_visible", lambda *args: False)
    assert client.post(url + "/mcp", headers=headers, json=body).status_code == 403
    client.app.dependency_overrides[reviews.review_session] = lambda: "other"
    assert client.get(url).status_code == 404


def test_channel_revision_and_explicit_mcp_rotation(granted):
    client, url, engine, _ = granted
    initial = client.get(url).json()["revision"]
    enabled = client.put(url, json=dict(action="enable_mcp", revision=initial))
    assert enabled.headers["cache-control"] == "no-store"
    settings = enabled.json()
    assert client.put(url, json=dict(action="enable_mcp")).status_code == 409
    assert client.put(url, json=dict(webhook(engine), revision=initial)).status_code == 409
    rotated = client.put(url, json=dict(action="rotate_mcp", revision=settings["revision"])).json()
    assert rotated["key_once"] != settings["key_once"]
    assert client.put(url, json=dict(action="disable_mcp", revision=settings["revision"])).status_code == 409
    for key, code in [(settings["key_once"], 401), (rotated["key_once"], 200)]:
        response = client.post(url + "/mcp", headers={"x-mirror-key": key, "accept": "application/json, text/event-stream"},
                               json=dict(jsonrpc="2.0", id=1, method="tools/list", params={}))
        assert response.status_code == code
