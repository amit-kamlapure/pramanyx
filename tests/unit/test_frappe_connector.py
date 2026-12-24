"""Frappe list reads, actual mirror tables and the handlers behind Add data and Sync now."""

import asyncio
import json
import socket
from contextlib import closing
from datetime import date
from decimal import Decimal
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from cryptography.fernet import Fernet

from pramanyx.connectors.api import base_sync
from pramanyx.connectors.registry import build_connector, secret_field_keys

LOCAL = "http://127.0.0.1:18085"
OPT_IN = "PRAMANYX_FRAPPE_LOCAL_ORIGIN"
CONFIG = dict(base_url=LOCAL, api_key="fixture-key", api_secret="fixture-secret", objects="deals")
DEAL = {"name": "D-1", "status": "Won", "deal_value": 92.5}


@pytest.fixture(autouse=True)
def replay(monkeypatch, tmp_path):
    monkeypatch.setattr(base_sync, "_STATE_ROOT", tmp_path)
    monkeypatch.setattr(base_sync, "_SYNC_ROOT", tmp_path / "mirrors")
    monkeypatch.setenv(OPT_IN, LOCAL)
    monkeypatch.setenv("PRAMANYX_SECRET_KEY", Fernet.generate_key().decode())
    calls, pages = [], []

    def send(adapter, request, **options):
        calls.append((request, options, adapter))
        item = pages.pop(0)
        response = requests.Response()
        response.request = request
        response.status_code = item if isinstance(item, int) else 200
        response._content = json.dumps(item).encode()
        if item == 302:
            response.headers["Location"] = "https://redirect.invalid/"
        return response

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: [])
    return calls, pages


def connect(**changes):
    return build_connector("frappe", "", connection_id="mirror", meta=CONFIG | changes)


@pytest.mark.parametrize("site", [
    "http://localhost:18085", "http://127.0.0.1:18086", "http://example.com", LOCAL + "/api",
    "https://user:pass@example.com", "https://example.com#frag", "https://example.com?",
    "https://example.com/path", "https://127.0.0.1", "https://169.254.169.254", "https://[::1]",
    "https://[::ffff:127.0.0.1]", "https://example.com\\@localhost", "https://localhost",
    "https://example.com:99999", "https://127.1", "https://example.com\n", "",
])
def test_only_the_exact_local_exception_or_public_https(replay, monkeypatch, site):
    monkeypatch.setenv("PRAMANYX_ALLOW_PRIVATE_WEBHOOKS", "1")
    with pytest.raises(ValueError):
        connect(base_url=site)
    assert not replay[0]


def test_local_opt_in_is_exact_and_rechecked_on_reuse(replay, monkeypatch):
    monkeypatch.delenv(OPT_IN)
    with pytest.raises(ValueError, match=OPT_IN):
        connect()
    monkeypatch.setenv(OPT_IN, "1")
    with pytest.raises(ValueError, match=OPT_IN):
        connect()
    monkeypatch.setenv(OPT_IN, LOCAL)
    with closing(connect()) as db:
        monkeypatch.delenv(OPT_IN)
        assert not db.test()[0]
    assert not replay[0]


def test_public_transport_pins_address_preserves_tls_identity_and_rejects_mixed_dns(replay, monkeypatch):
    calls, pages = replay
    answers = [(socket.AF_INET, 1, 6, "", ("93.184.216.34", 443))]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: answers)
    pages.append({"data": []})
    with closing(connect(base_url="https://crm.example.com/")) as db:
        assert db.test()[0]
        request, options, adapter = calls[0]
        assert request.url.startswith("https://93.184.216.34:443/api/resource/CRM%20Deal?")
        assert request.headers["Host"] == "crm.example.com"
        assert options["verify"] and not options["proxies"]
        tls = adapter.poolmanager.connection_pool_kw
        assert tls["server_hostname"] == tls["assert_hostname"] == "crm.example.com"
        answers.append((socket.AF_INET, 1, 6, "", ("192.168.1.1", 443)))
        assert not db.test()[0]
        answers.clear()
        assert not db.test()[0]
        assert len(calls) == 1


@pytest.mark.parametrize("changes", [
    {"api_key": ""}, {"api_secret": None}, {"api_secret": "bad\r\nHeader"}, {"api_key": "key:other"},
    {"objects": "invoices,../User"}, {"objects": ",,"}, {"objects": ["deals"]},
])
def test_invalid_credentials_or_scope_never_sent(replay, changes):
    with pytest.raises(ValueError):
        connect(**changes)
    assert not replay[0]


def test_only_selected_doctypes_are_probed_and_errors_are_safe(replay):
    calls, pages = replay
    pages.extend([{"data": []}, 403, 302])
    with closing(connect(objects=" invoices, leads, invoices ")) as db:
        ok, reason = db.test()
        assert not ok and "leads" in reason and "403" in reason and "fixture" not in reason
        assert not db.test()[0]
        with pytest.raises(ValueError):
            db.sync_object("issues")
    assert [urlsplit(r.url).path for r, _, _ in calls] == [
        "/api/resource/Sales%20Invoice", "/api/resource/CRM%20Lead", "/api/resource/Sales%20Invoice"]
    for request, opts, _ in calls:
        assert request.method == "GET" and opts["timeout"]
        assert request.headers["Authorization"] == "token fixture-key:fixture-secret"
        assert "fixture" not in request.url
        assert parse_qs(urlsplit(request.url).query)["limit_page_length"] == ["1"]


def test_native_projection_and_primary_keys_even_for_initially_empty_tables(replay):
    from pramanyx.db.metadata import read_declared_metadata

    expected = {
        "deals": ("CRM%20Deal", "status", "deal_value", "organization", "currency"),
        "leads": ("CRM%20Lead", "status", "source"),
        "customers": ("Customer", "customer_group", "territory"),
        "invoices": ("Sales%20Invoice", "status", "currency", "customer", "grand_total",
                     "outstanding_amount", "docstatus", "due_date", "posting_date"),
        "issues": ("Issue", "status", "priority", "customer"),
    }
    calls, pages = replay
    pages.extend({"data": []} for _ in expected)
    with closing(connect(objects="")) as db:
        assert db.sync_all() == dict.fromkeys(expected, 0)
        assert db.sync_status()["synced_objects"] == sorted(expected)
        keys = read_declared_metadata(db).primary_keys
        assert {k.table: k.columns for k in keys} == dict.fromkeys(expected, ("name",))
        for obj, (request, _, _) in zip(expected, calls, strict=True):
            doctype, *projection = expected[obj]
            assert urlsplit(request.url).path == f"/api/resource/{doctype}"
            fields = json.loads(parse_qs(urlsplit(request.url).query)["fields"][0])
            assert fields == db._table_columns(obj) == ["name", *projection]


@pytest.mark.parametrize("bad", [
    429, 500, 206, 302, {}, {"data": None}, {"data": [], "exc": "private"},
    {"data": [None]}, {"data": [DEAL]}, {"data": [{"status": "Won"}]},
    {"data": [DEAL | {"name": " "}]}, {"data": [DEAL | {"status": {"private": 1}}]},
])
def test_bad_continuation_keeps_previous_snapshot_and_checkpoint(replay, bad):
    _, pages = replay
    pages.extend([{"data": [DEAL]}, {"data": []}, {"data": [DEAL | {"status": "Lost"}]}, bad])
    with closing(connect()) as db:
        assert db.sync_all() == {"deals": 1}
        before = db.sync_status()["last_sync"]
        assert db.sync_all() == {"deals": -1}
        assert db.sync_status()["last_sync"] == before
        assert db.sync_status()["failed_objects"] == ["deals"]
        assert db._duckdb.execute("SELECT status FROM deals").fetchall() == [("Won",)]
        pages.append({"data": []})
        assert db.sync_all() == {"deals": 0}
        assert db.sync_status()["failed_objects"] == []
        assert db._duckdb.execute("SELECT * FROM deals").fetchall() == []


def test_form_create_sync_status_and_query_with_capped_pages(replay, monkeypatch):
    from pramanyx.db import pool, registry
    from pramanyx.db.connection import open_connection_for
    from pramanyx.kernel import concurrency
    from pramanyx.routers import actions, connections

    calls, pages = replay
    tasks = []
    monkeypatch.setattr(connections, "_kickoff_exploration", lambda *a, **kw: False)
    monkeypatch.setattr(concurrency, "spawn", lambda work, **kw: tasks.append(work))
    assert secret_field_keys("frappe") == {"api_key", "api_secret"}
    pages.extend([{"data": [DEAL]}, {"data": [DEAL | {"email": "private", "notes": ["private"]}]},
                  {"data": [DEAL | {"name": "D-2", "deal_value": None}]}, {"data": []}])

    async def run():
        request = connections.AddConnectionRequest(name="Test", conn_type="frappe", dsn="", meta=CONFIG)
        created = await connections.create_connection(request, idempotency_key=None)
        conn_id = created["id"]
        try:
            assert "fixture" not in str(created)
            with registry._db() as store:
                stored = store.execute("SELECT meta FROM connections WHERE id=?", [conn_id]).fetchone()[0]
                assert "fixture" not in stored
            assert registry.get_meta(conn_id) == CONFIG
            await actions.trigger_sync(conn_id)
            await tasks.pop()
            status = await actions.get_sync_status(conn_id)
            assert status["last_sync"] and status["last_sync_per_object"]["deals"]["rows"] == 2
            with closing(open_connection_for(conn_id)) as db:
                assert db._table_columns("deals") == ["name", "status", "deal_value", "organization", "currency"]
                assert db._duckdb.execute("SELECT * FROM deals ORDER BY name").fetchall() == [
                    ("D-1", "Won", Decimal("92.5"), None, None), ("D-2", "Won", None, None, None)]
        finally:
            pool.evict_conn(conn_id)

    asyncio.run(run())
    params = [parse_qs(urlsplit(r.url).query) for r, _, _ in calls]
    assert all(p["order_by"] == ["name asc"] for p in params)
    assert [json.loads(p["filters"][0]) for p in params if "filters" in p] == [
        [["name", ">", "D-1"]], [["name", ">", "D-2"]]]


def test_reconciliation_amounts_dates_joins_and_sparse_fields(replay):
    _, pages = replay
    common = dict(customer="C1", currency="USD", docstatus=1, posting_date="2026-12-01")
    pages.extend([
        {"data": [
            common | dict(name="INV1", grand_total="12345678901234567890.10", outstanding_amount=0.1,
                          due_date="2026-12-31"),
            common | dict(name="INV2", grand_total=20.2, outstanding_amount="0.20", due_date=""),
            common | dict(name="DRAFT", grand_total=88, outstanding_amount=80, docstatus="0"),
            {"name": "SPARSE"},
        ]}, {"data": []},
        {"data": [{"name": "C1", "customer_group": "Retail"}]}, {"data": []},
        {"data": [DEAL | dict(organization="Acme", currency="USD")]}, {"data": []},
        {"data": [{"name": "I1", "customer": "C1", "subject": "private"}]}, {"data": []},
    ])
    with closing(connect(objects="invoices,customers,deals,issues")) as db:
        assert db.sync_all() == {"invoices": 4, "customers": 1, "deals": 1, "issues": 1}
        sql = db._duckdb.execute
        assert sql("""
            SELECT c.customer_group, i.currency, SUM(grand_total), SUM(outstanding_amount),
                   MIN(posting_date), MAX(due_date), SUM(docstatus)
            FROM invoices i JOIN customers c ON i.customer = c.name
            WHERE docstatus = 1 GROUP BY 1, 2
        """).fetchone() == ("Retail", "USD", Decimal("12345678901234567910.30"), Decimal("0.30"),
                            date(2026, 12, 1), date(2026, 12, 31), 2)
        assert sql("SELECT * FROM invoices WHERE name = 'SPARSE'").fetchone() == ("SPARSE",) + (None,) * 8
        assert sql("SELECT due_date FROM invoices WHERE name = 'INV2'").fetchone() == (None,)
        assert sql("SELECT organization, currency, SUM(deal_value) FROM deals GROUP BY 1, 2").fetchone() == (
            "Acme", "USD", Decimal("92.5"))
        assert sql("SELECT * FROM issues").fetchone() == ("I1", None, None, "C1")
        result = db.execute("reconciliation", """
            SELECT customer, currency, SUM(outstanding_amount) AS balance
            FROM invoices WHERE docstatus = 1 GROUP BY customer, currency
        """)
        assert not result.error and result.rows == [["C1", "USD", "0.300000000"]]


@pytest.mark.parametrize("invalid", [
    {"docstatus": 1.2}, {"outstanding_amount": "n/a"}, {"grand_total": "NaN"},
    {"grand_total": "0.0000000001"}, {"posting_date": "bad-date"},
])
def test_failed_conversion_rolls_back_keyed_replacement(replay, invalid):
    _, pages = replay
    pages.extend([{"data": [{"name": "A", "grand_total": 5}]}, {"data": []},
                  {"data": [{"name": "B", **invalid}]}, {"data": []}])
    with closing(connect(objects="invoices")) as db:
        assert db.sync_all() == {"invoices": 1}
        stamp = db.sync_status()["last_sync"]
        assert db.sync_all() == {"invoices": -1}
        assert db.sync_status()["last_sync"] == stamp
        assert db._duckdb.execute("SELECT name, grand_total FROM invoices").fetchall() == [("A", Decimal(5))]
