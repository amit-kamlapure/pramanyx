"""Recorded-style HTTP pages → real DuckDB mirrors → scoped Marketplace reads."""

import asyncio
import json
from contextlib import nullcontext
from uuid import uuid4

import pytest
import requests
from cryptography.fernet import Fernet
from fastapi import Request

from pramanyx.connectors import extensions
from pramanyx.connectors.api import base_sync
from pramanyx.connectors.registry import build_connector


@pytest.fixture
def replay(monkeypatch, tmp_path):
    monkeypatch.setattr(base_sync, "_STATE_ROOT", tmp_path)
    monkeypatch.setattr(base_sync, "_SYNC_ROOT", tmp_path / "api_sync")
    opened, calls, pages = [], [], []

    def send(self, method, url, **kwargs):
        calls.append((method, url, kwargs))
        assert kwargs["allow_redirects"] is False
        page = pages.pop(0)
        response = requests.Response()
        response.status_code = page if isinstance(page, int) else 200
        response._content = json.dumps(page).encode()
        return response

    monkeypatch.setattr(requests.Session, "request", send)

    def connect(engine, objects):
        key = "access_token" if engine == "hubspot" else "secret_key"
        conn = build_connector(engine, "", connection_id=engine, meta={key: "fixture", "objects": objects})
        opened.append(conn)
        return conn

    yield connect, pages, calls
    for conn in opened:
        conn.close()


def stripe(*records, more=False):
    return {"object": "list", "data": list(records), "has_more": more}


def hubspot(record, **properties):
    return {"id": record, "properties": properties, "archived": False}


@pytest.mark.parametrize("engine,objects", [("stripe", "invoices,../balance"), ("hubspot", "tickets/1"),
                                            ("stripe", ",,")])
def test_unapproved_objects_never_reach_http(replay, engine, objects):
    connect, _, calls = replay
    with pytest.raises(ValueError):
        connect(engine, objects)
    assert not calls


def test_probe_only_selected_collections_and_refuse_redirects(replay):
    connect, pages, calls = replay
    crm = connect("hubspot", " tickets, deals, tickets ")
    pages.extend([{"results": []}, 403])
    ok, message = crm.test()
    assert not ok and "deals" in message and "403" in message and "fixture" not in message
    assert [url.split("/")[-1] for _, url, _ in calls] == ["tickets", "deals"]
    assert all(opts["params"]["limit"] == 1 for _, _, opts in calls)
    billing = connect("stripe", "invoices")
    pages.extend([stripe(), 302])
    assert billing.test()[0]
    assert calls[-1][1] == "https://api.stripe.com/v1/invoices"
    assert not billing.test()[0]
    with pytest.raises(ValueError):
        billing.sync_object("customers")
    assert len(calls) == 4


def test_ticket_pages_and_changed_deal_keep_original_hubspot_ids(replay):
    connect, pages, calls = replay
    db = connect("hubspot", "tickets,deals")
    pages.extend([
        {"results": [hubspot("7", hs_pipeline_stage="1")], "paging": {"next": {"after": "opaque"}}},
        {"results": [hubspot("8", hs_pipeline_stage="1")]},
        {"results": [hubspot("9", dealstage="qualified", amount="200")]},
    ])
    assert db.sync_all() == {"tickets": 2, "deals": 1}
    assert calls[1][2]["params"]["after"] == "opaque"
    pages.extend([
        {"results": [hubspot("7", hs_pipeline_stage="3", hs_ticket_priority="HIGH")]},
        {"results": [hubspot("9", dealstage="closedwon", amount="250")]},
    ])
    assert db.sync_all() == {"tickets": 1, "deals": 1}
    for method, url, options in calls[-2:]:
        assert method == "POST" and url.endswith("/search")
        search = options["json"]["filterGroups"][0]["filters"][0]
        assert search["propertyName"] == "hs_lastmodifieddate" and search["operator"] == "GTE"
    assert db._duckdb.execute("SELECT hs_object_id, hs_pipeline_stage FROM tickets ORDER BY 1").fetchall() == [
        ("7", "3"), ("8", "1")]
    assert db._duckdb.execute("SELECT hs_object_id, amount FROM deals").fetchall() == [("9", "250")]
    status = db.sync_status()
    assert status["last_sync"] and status["last_sync_per_object"]["tickets"]["rows"] == 2


def test_paid_old_invoice_canceled_subscription_and_empty_snapshot(replay):
    connect, pages, calls = replay
    db = connect("stripe", "invoices,subscriptions")
    pages.extend([
        stripe({"id": "in_2", "status": "open"}, more=True),
        stripe({"id": "in_1", "status": "open", "created": 100}),
        stripe({"id": "sub_1", "status": "active"}),
        stripe({"id": "in_1", "status": "paid", "created": 100}),
        stripe({"id": "sub_1", "status": "canceled"}),
    ])
    assert db.sync_all() == {"invoices": 2, "subscriptions": 1}
    assert db.sync_all() == {"invoices": 1, "subscriptions": 1}
    assert calls[1][2]["params"]["starting_after"] == "in_2"
    assert all("created[gte]" not in opts["params"] for _, _, opts in calls)
    assert calls[-1][2]["params"]["status"] == "all"
    assert db._duckdb.execute("SELECT status FROM invoices").fetchall() == [("paid",)]
    assert db._duckdb.execute("SELECT status FROM subscriptions").fetchall() == [("canceled",)]
    pages.append(stripe())
    assert db.sync_object("invoices") == 0
    assert db._duckdb.execute("SELECT * FROM invoices").fetchall() == []


@pytest.mark.parametrize("bad", [429, {}, stripe(more=True), stripe({"id": "in_2"}, more=True), stripe({"id": ""})])
def test_bad_continuation_preserves_last_good_data_and_watermark(replay, bad):
    connect, pages, _ = replay
    db = connect("stripe", "invoices")
    pages.extend([stripe({"id": "in_1"}), stripe({"id": "in_2"}, more=True), bad])
    assert db.sync_all() == {"invoices": 1}
    before = db.sync_status()["last_sync"]
    assert db.sync_all() == {"invoices": -1}
    assert db.sync_status()["failed_objects"] == ["invoices"]
    assert db.sync_status()["last_sync"] == before
    assert db._duckdb.execute("SELECT id FROM invoices").fetchall() == [("in_1",)]
    pages.append(stripe({"id": "in_1"}))
    assert db.sync_all() == {"invoices": 1}
    assert db.sync_status()["failed_objects"] == []


@pytest.mark.parametrize("changes", [{"column": "subject"}, {"key": "email"}, {"table": "main.contacts"}])
def test_edited_api_manifests_cannot_expand_scope(changes):
    ticket = next(m for m in extensions.api_releases() if m.package == "hubspot-tickets")
    with pytest.raises(ValueError, match="supported API"):
        extensions.parse_manifest(json.dumps(ticket.model_dump() | changes))


@pytest.mark.parametrize("engine,table,record,page,expected", [
    ("hubspot", "deals", "7", {"results": [hubspot("7", dealstage="won", amount="300")]}, "won"),
    ("hubspot", "tickets", "8", {"results": [hubspot("8", hs_pipeline_stage="4", subject="private")]}, "4"),
    ("stripe", "invoices", "in_9", stripe({"id": "in_9", "status": "paid", "email": "private"}), "paid"),
    ("stripe", "subscriptions", "sub_1", stripe({"id": "sub_1", "status": "active"}), "active"),
])
def test_marketplace_reads_one_synced_record(replay, monkeypatch, engine, table, record, page, expected):
    from pramanyx.pipeline import incremental
    from pramanyx.routers import fabric as reviews
    from pramanyx.routers import marketplace as market

    connect, pages, calls = replay
    db = connect(engine, table)
    pages.append(page)
    assert db.sync_all() == {table: 1}
    assert engine in incremental.FABRIC_ENGINES
    monkeypatch.setenv("PRAMANYX_SECRET_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(reviews, "pipeline_scope", lambda *a, **kw: "private")
    monkeypatch.setattr(reviews, "open_source", lambda conn: nullcontext(db))
    monkeypatch.setattr(incremental, "get_meta", lambda conn: db._meta)
    monkeypatch.setattr(reviews.fabric_mirrors, "get_meta", lambda conn: db._meta)
    for module in (reviews, incremental, market):
        monkeypatch.setattr(module, "get_conn_type", lambda conn: engine)
    for module in (reviews, incremental):
        monkeypatch.setattr(module, "source_visible", lambda *a: True)
    request = Request({"type": "http", "headers": []})
    owner = uuid4().hex
    manifest = next(m for m in market.catalog(request, owner)["releases"] if m.package == f"{engine}-{table}")
    document = manifest.model_dump_json()
    preview = market.inspect_manifest(market.Document(document=document), owner)
    grant = market.Grant(document=document, fingerprint=preview["fingerprint"], external_id=record,
                         conn_id=engine, name="Review", revision=0)
    receipt = market.install("new", grant, request, owner)
    view = reviews.review(receipt["id"], request, None, owner)
    assert view["facts"][0]["value"] == expected
    assert view["facts"][0]["source"]["measure"] == manifest.column
    assert "subject" not in view["facts"][0] and "email" not in view["facts"][0]
    assert len(calls) == 1


def test_hubspot_failed_merge_rolls_back_then_empty_delta_keeps_rows(replay):
    connect, pages, _ = replay
    db = connect("hubspot", "deals")
    db._duckdb.execute("CREATE TABLE deals (hs_object_id VARCHAR, amount INTEGER)")
    db._duckdb.execute("INSERT INTO deals VALUES ('7', 150)")
    before = "2026-01-01T00:00:00+00:00"
    db._save_state({"deals": {"last_sync": before, "rows": 1}})
    pages.extend([{"results": [hubspot("7", amount="invalid")]}, {"results": []}])
    assert db.sync_all() == {"deals": -1}
    assert db.sync_status()["last_sync"] == before
    assert db.sync_all() == {"deals": 0}
    assert db.sync_status()["last_sync"] != before
    assert db._duckdb.execute("SELECT * FROM deals").fetchall() == [("7", 150)]


def test_hubspot_ambiguous_snapshot_cannot_replace_good_data(replay):
    connect, pages, _ = replay
    db = connect("hubspot", "tickets")
    ticket = hubspot("21", hs_pipeline_stage="3")
    pages.extend([{"results": [ticket]}, {"results": [ticket, ticket]}, {"results": [], "paging": []}])
    assert db.sync_all() == {"tickets": 1}
    assert db.sync_all(incremental=False) == {"tickets": -1}
    assert db.sync_all(incremental=False) == {"tickets": -1}
    assert db._duckdb.execute("SELECT hs_object_id FROM tickets").fetchall() == [("21",)]


def test_mirror_releases_follow_review_engine_support(monkeypatch):
    from pramanyx.pipeline import incremental

    monkeypatch.setattr(incremental, "FABRIC_ENGINES", ("duckdb", "sqlite"))
    assert not any(m.engine in extensions.API_MIRROR_ENGINES for m in extensions.releases())
    monkeypatch.setattr(incremental, "FABRIC_ENGINES", ("duckdb", "sqlite", "hubspot"))
    assert {m.package for m in extensions.releases() if m.engine in extensions.API_MIRROR_ENGINES} == {
        "hubspot-tickets", "hubspot-deals"}
    for m in extensions.api_releases():
        assert extensions.parse_manifest(m.model_dump_json()) == m
        assert m.act == "none" and m.read == "single-record"


def test_catalog_sync_and_status_handlers_reopen_the_same_mirror(replay, monkeypatch):
    from pramanyx.kernel import concurrency
    from pramanyx.routers import actions

    connect, pages, calls = replay
    tasks = []
    monkeypatch.setattr(actions, "open_connection_for", lambda engine: connect(engine, "invoices"))
    monkeypatch.setattr(concurrency, "spawn", lambda work, **kwargs: tasks.append(work))
    pages.append(stripe({"id": "in_1", "status": "open"}))

    async def run():
        await actions.trigger_sync("stripe")
        with pytest.raises(actions.HTTPException) as busy:
            await actions.trigger_sync("stripe")
        assert busy.value.status_code == 409
        await tasks.pop()
        return await actions.get_sync_status("stripe")

    status = asyncio.run(run())
    assert status["last_sync"] and status["synced_objects"] == ["invoices"]
    assert status["last_sync_per_object"]["invoices"]["rows"] == 1
    assert len(calls) == 1
