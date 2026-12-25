"""Unattended Fabric reads against one synthetic SQLite field, with no live scheduler."""

import asyncio
import sqlite3
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI, HTTPException, Request, Response

from pramanyx.db import admission
from pramanyx.org.context import current_actor, reset_actor, set_actor, using_org
from pramanyx.pipeline import fabric, fabric_refresh as refresh, runner
from pramanyx.pipeline.incremental import TemporaryRead
from pramanyx.routers import fabric as api
from pramanyx.workspace.context import current_workspace_id, workspace_scope


@pytest.fixture
def field(monkeypatch, tmp_path):
    monkeypatch.setenv("PRAMANYX_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("PRAMANYX_SECRET_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("PRAMANYX_LOCAL_USER", "reviewer")
    monkeypatch.delenv("PRAMANYX_REQUIRE_IDENTITY", raising=False)
    monkeypatch.setattr(refresh, "available", lambda: True)
    monkeypatch.setattr(api, "allowed_tools", lambda *_: {"catalog"})
    monkeypatch.setattr(api, "result_cache_tenancy", lambda: "policy")
    monkeypatch.setattr(api, "pipeline_scope", lambda *a, **kw: "scope")
    monkeypatch.setattr(api, "source_visible", lambda *a: True)
    monkeypatch.setattr(admission, "_scope", lambda _: ("synthetic", 2))
    monkeypatch.setattr(admission, "_PATH", tmp_path / "admission.db")
    monkeypatch.setattr(api, "get_conn_type", lambda _: "sqlite")
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE payments(id TEXT, state TEXT)")
    db.execute("INSERT INTO payments VALUES ('1','Paid')")
    source = SimpleNamespace(table_info=lambda _: db.execute("PRAGMA table_info(payments)"))
    monkeypatch.setattr(api, "open_source", lambda _: nullcontext(source))
    ctx = SimpleNamespace(db=db, reads=0, hook=None, token="")

    def read(handle, conn, sql, limit, params):
        assert current_actor() == "reviewer" and current_workspace_id() == "team"
        ctx.reads += 1
        if ctx.hook:
            ctx.hook()
        return db.execute(sql, params).fetchall()

    monkeypatch.setattr(api, "read_source", read)
    request = Request({"type": "http", "headers": []})
    actor = set_actor("reviewer")
    try:
        with using_org("business"), workspace_scope("team"):
            owner = api.review_session(request, Response())
            obj = api.change("new", api.Change(op="create", name="Acme", revision=0), request, owner)
            key = obj["id"]
            ctx.owner, ctx.key = owner, key
            ctx.history = lambda: fabric.history(owner, key)
            ctx.review = lambda: api.review(key, request, None, owner)
            ctx.status = lambda: refresh.status(owner, key)[ctx.token]

            def send(op, **kwargs):
                body = api.Change(op=op, revision=len(ctx.history()), record=kwargs.pop("record", ctx.token), **kwargs)
                return api.change(key, body, request, owner)

            ctx.send = send
            ctx.mapping = dict(conn_id="billing", table="main.payments", key="id",
                               column="state", field="Payment", external_id="1")
            fact = send("observe", **ctx.mapping)["facts"][0]
            ctx.token = fact["token"]
            yield ctx
    finally:
        reset_actor(actor)
        db.close()


def due(field):
    with fabric.journal() as db:
        db.execute("UPDATE fabric_refresh SET due=0 WHERE owner=? AND object_id=? AND due IS NOT NULL",
                   (field.owner, field.key))
    refresh.tick()


def test_durable_opt_in_dedupe_and_corrections(field, monkeypatch):
    f = field
    assert not f.review()["background"]
    refresh.tick()
    assert f.reads == 1
    f.send("start_refresh")
    with fabric.journal() as db:
        config = db.execute("SELECT config FROM fabric_refresh").fetchone()[0]
        assert "reviewer" not in config and "billing" not in config
    with using_org("elsewhere"), workspace_scope(None):
        refresh.tick()
        assert current_workspace_id() is None
    refresh.tick()
    assert f.reads == 2 and f.status()["repeats"] == 1
    with admission.policy_store() as db:
        assert db.execute("SELECT reads,assignments FROM cloud_daily").fetchone() == (1, 0)
    assert len(f.history()) == 3 and f.status()["succeeded"]
    for value in ("Failed", "Paid"):
        f.db.execute("UPDATE payments SET state=?", (value,))
        due(f)
        assert f.review()["facts"][0]["value"] == value
        assert f.history()[-1]["automatic"]
    assert len(f.history()) == 5
    monkeypatch.setattr(refresh, "available", lambda: False)
    f.send("stop_refresh")
    assert not f.status()["enabled"]
    with pytest.raises(HTTPException) as offline:
        f.send("start_refresh")
    assert offline.value.status_code == 503


@pytest.mark.parametrize("op", ["stop_refresh", "withdraw", "restart", "remap"])
def test_late_result_cannot_reopen_grant(field, op):
    f = field
    f.send("start_refresh")
    f.db.execute("UPDATE payments SET state='Changed'")

    def cancel():
        f.hook = None
        if op == "restart":
            f.send("stop_refresh")
            f.send("start_refresh")
        elif op == "remap":
            f.send("observe", **dict(f.mapping, column="id"), remap=True)
        else:
            f.send(op)

    f.hook = cancel
    refresh.tick()
    assert f.status()["enabled"] == (op == "restart")
    assert "Changed" not in str(f.history())
    assert not f.status()["succeeded"]


@pytest.mark.parametrize("gate", ["profile", "policy", "column", "role"])
def test_revocation_blocks_publication_and_future_reads(field, monkeypatch, gate):
    f = field
    f.send("start_refresh")
    f.db.execute("UPDATE payments SET state='Sensitive'")

    def revoke():
        if gate == "profile":
            monkeypatch.setattr(api, "allowed_tools", lambda *_: set())
        elif gate == "policy":
            monkeypatch.setattr(api, "result_cache_tenancy", lambda: "new")
        elif gate == "role":
            from pramanyx.rbac import resolver
            monkeypatch.setattr(resolver, "has_permission", lambda *_: False)
        else:
            monkeypatch.setattr(api, "source_visible", lambda *_: False)

    f.hook = revoke
    refresh.tick()
    due(f)
    assert not f.status()["enabled"] and f.status()["error"]
    assert "Sensitive" not in str(f.history()) and f.reads == 2


def test_bounded_retries_and_last_good_on_hold(field):
    f = field
    f.send("start_refresh")

    def outage():
        raise TemporaryRead()

    f.hook = outage
    for attempt in (1, 2, 3):
        due(f)
        assert f.status()["attempts"] == attempt
        assert f.status()["enabled"] == (attempt < 3)
        assert f.review()["facts"][0]["value"] == "Paid"
    f.hook = None
    f.send("start_refresh")
    f.db.execute("DELETE FROM payments")
    refresh.tick()
    assert not f.status()["enabled"] and f.review()["held"]
    assert f.review()["facts"][0]["value"] == "Paid"
    with pytest.raises(HTTPException):
        f.send("start_refresh")


def test_crash_claim_and_stale_tick(field):
    f = field
    f.send("start_refresh")
    key = (f.owner, f.key, f.token, len(f.history()))
    assert refresh._claim(key)
    refresh._dispatch(*key)
    assert f.reads == 1
    due(f)
    assert f.reads == 2 and f.status()["attempts"] == 0
    f.send("stop_refresh")
    f.send("start_refresh")
    refresh._dispatch(*key)
    assert f.reads == 2
    refresh.tick()
    assert f.reads == 3


def test_router_lifespan_uses_existing_scheduler(monkeypatch):
    jobs = {}
    scheduler = SimpleNamespace(running=True, get_job=jobs.get, remove_job=jobs.pop,
                                add_job=lambda fn, trigger, **kw: jobs.update({kw["id"]: fn}))
    monkeypatch.setattr(runner, "_scheduler", lambda: scheduler)
    app = FastAPI()
    app.include_router(api.router)

    async def run():
        async with app.router.lifespan_context(app):
            assert refresh.available() and list(jobs.values()) == [refresh.tick]
        assert not jobs

    asyncio.run(run())


@pytest.mark.parametrize("changed", [True, False])
def test_concurrent_manual_revision_rolls_back_checkpoint(field, changed):
    f = field
    f.send("start_refresh")
    if changed:
        f.db.execute("UPDATE payments SET state='Failed'")

    def manual_write():
        f.hook = None
        f.send("report", name="Support", field="Ticket", value="Open", event_id="ticket", external_id="1")

    f.hook = manual_write
    refresh.tick()
    assert f.status()["enabled"] and f.status()["attempts"] == 0
    assert not f.status()["checked"] and f.status()["repeats"] == 0
    assert f.history()[-1]["field"] == "Ticket"
    due(f)
    assert f.status()["succeeded"]
    assert f.review()["facts"][0]["value"] == ("Failed" if changed else "Paid")


def test_denied_before_read_and_no_automatic_restart(field, monkeypatch):
    f = field
    f.send("start_refresh")
    monkeypatch.setattr(api, "source_visible", lambda *_: False)
    refresh.tick()
    assert not f.status()["enabled"]
    monkeypatch.setattr(api, "source_visible", lambda *_: True)
    due(f)
    assert f.reads == 1
    with fabric.journal() as db:
        assert db.execute("SELECT config FROM fabric_refresh").fetchone()[0] == ""


def test_background_change_reassesses_approval_once(field):
    f = field
    record = f.review()["facts"][0]["source"]["record"]
    f.send("link", record=record, relation="Same object", reason="Verified")
    f.send("rule", conditions={"Payment": "Paid"})
    approved = f.send("approve")["approval"]
    f.send("start_refresh")
    refresh.tick()
    assert f.review()["approval"] == approved
    f.db.execute("UPDATE payments SET state='Failed'")
    due(f)
    assert not f.review()["approval"] and f.review()["status"] == "Conditions not met"
    revision = len(f.history())
    due(f)
    assert len(f.history()) == revision


def test_unchanged_field_gets_periodic_freshness_receipt(field, monkeypatch):
    f = field
    f.send("start_refresh")
    future = datetime.now(timezone.utc) + timedelta(hours=13)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return future

    monkeypatch.setattr(refresh, "datetime", Clock)
    monkeypatch.setattr(fabric, "now_iso_z", future.isoformat)
    refresh.tick()
    assert f.history()[-1]["kind"] == "Repeated"
    assert f.history()[-1]["automatic"]
    assert f.review()["facts"][0]["verified"] == future.isoformat()
    due(f)
    assert len(f.history()) == 4


@pytest.fixture
def mirror(field, tmp_path, monkeypatch, request):
    """Exercise the provider parsers and real DuckDB mirror with offline pages."""
    from contextlib import closing
    from pramanyx.connectors.api import base_sync
    from pramanyx.connectors.api.hubspot import HubSpotConnector
    from pramanyx.connectors.api.stripe import StripeConnector
    from pramanyx.pipeline import fabric_mirrors

    f = field
    engine, obj = getattr(request, "param", ("hubspot", "tickets"))
    provider = HubSpotConnector if engine == "hubspot" else StripeConnector
    f.pages, f.measurements, f.value, f.on_page = [], [], "old", None
    f.meta = {"objects": obj}
    monkeypatch.setattr(base_sync, "_STATE_ROOT", tmp_path)
    monkeypatch.setattr(base_sync, "_SYNC_ROOT", tmp_path / "mirrors")

    def get(url, **kwargs):
        f.pages.append(url.split("/")[-1])
        if f.on_page:
            f.on_page()
        records = [] if f.value is None else [{"id": "1", "status": f.value}]
        if engine == "hubspot":
            data = {"results": [{"id": "1", "properties": r} for r in records]}
        else:
            data = dict(object="list", data=records, has_more=False)
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: data)

    class Offline(provider):
        def __init__(self):
            base_sync.ScopedApiSync.__init__(self, connection_id="synthetic", meta=f.meta.copy())
            self._session = SimpleNamespace(get=get, close=lambda: None)

    with closing(Offline()) as db:
        db.sync_object(obj)
    f.pages.clear()
    monkeypatch.setattr(fabric_mirrors, "get_meta", lambda _: f.meta.copy())
    monkeypatch.setattr(fabric_mirrors, "open_connection_for", lambda _: Offline())
    monkeypatch.setattr(api, "get_conn_type", lambda c: engine if c == "synthetic" else "sqlite")
    monkeypatch.setattr(api, "open_source", lambda _: closing(Offline()))
    monkeypatch.setattr(api, "visible_columns",
                        lambda db, conn, table: dict.fromkeys(db._table_columns(obj), "VARCHAR"))

    def read(db, conn, sql, limit, params):
        f.measurements.append(conn)
        return db._duckdb.execute(sql.replace(":record_id", "$record_id"), params).fetchall()

    monkeypatch.setattr(api, "read_source", read)
    f.source = dict(conn_id="synthetic", table="main." + obj, key=provider.key_column,
                    column="status", field="Status", external_id="1")
    f.token = f.send("observe", **f.source)["facts"][-1]["token"]
    f.measurements.clear()
    f.value = "corrected"
    f.obj, f.engine, f.open = obj, engine, Offline
    return f


@pytest.mark.parametrize("mirror", [("hubspot", "contacts"), ("hubspot", "tickets"), ("stripe", "invoices")],
                         indirect=True)
def test_opt_in_syncs_only_selected_collection_before_read(mirror):
    import time

    f = mirror
    with pytest.raises(HTTPException) as missing:
        f.send("start_refresh")
    assert missing.value.status_code == 422 and not f.pages
    first = f.token
    f.send("start_refresh", mirror_minutes=15)
    f.token = f.send("observe", **dict(f.source, field="Also status"))["facts"][-1]["token"]
    f.send("start_refresh", mirror_minutes=5)
    assert not f.pages
    refresh.tick()
    assert f.pages == [f.obj]
    view = f.review()
    assert [r["value"] for r in view["facts"][-2:]] == ["corrected", "corrected"]
    for token, minutes in [(first, 15), (f.token, 5)]:
        status = view["background"][token]
        assert status["mirror_minutes"] == minutes
        assert abs(status["due"] - time.time() - minutes * 60) < 5
    refresh.tick()
    assert f.pages == [f.obj]


@pytest.mark.parametrize("failure", ["timeout", "denied", "stop", "access", "configuration", "invalid"])
def test_failed_sync_never_revalidates_the_old_mirror(mirror, monkeypatch, failure):
    from contextlib import closing
    from pramanyx.pipeline import fabric_mirrors

    f = mirror
    f.send("start_refresh", mirror_minutes=5)

    def fail():
        if failure == "timeout":
            raise TimeoutError("private provider response")
        if failure == "invalid":
            raise ValueError("private provider response")
        if failure == "stop":
            f.send("stop_refresh")
        if failure == "access":
            monkeypatch.setattr(fabric_mirrors, "has_permission", lambda *_: False)

    f.on_page = fail
    if failure == "denied":
        monkeypatch.setattr(fabric_mirrors, "has_permission", lambda *_: False)
    if failure == "configuration":
        f.meta["objects"] = "deals"
    refresh.tick()
    assert not f.measurements
    assert f.pages == ([] if failure in ("denied", "configuration") else [f.obj])
    assert f.status()["enabled"] == (failure == "timeout")
    assert not f.status()["succeeded"] and "private" not in str(f.status())
    assert f.history()[-1]["kind"] in ("Refresh started", "Refresh stopped")
    f.meta["objects"] = f.obj
    with closing(f.open()) as db:
        assert db._duckdb.execute("SELECT status FROM tickets").fetchone() == ("old",)
    if failure == "timeout":
        f.on_page = None
        due(f)
        assert f.review()["facts"][-1]["value"] == "corrected"


def test_provider_deletion_holds_last_accepted_field(mirror):
    f = mirror
    f.value = None
    f.send("start_refresh", mirror_minutes=60)
    refresh.tick()
    assert f.review()["held"][-1]["token"] == f.token
    assert f.review()["facts"][-1]["value"] == "old"
    assert not f.status()["enabled"]


def test_mirror_requires_sync_authority_at_opt_in(mirror, monkeypatch):
    from pramanyx.pipeline import fabric_mirrors

    monkeypatch.setattr(fabric_mirrors, "has_permission", lambda *_: False)
    with pytest.raises(HTTPException) as denied:
        mirror.send("start_refresh", mirror_minutes=15)
    assert denied.value.status_code == 403
    refresh.tick()
    assert not mirror.pages and not mirror.review()["background"]


def test_local_mirror_read_does_not_renew_stale_evidence(mirror):
    from contextlib import closing

    f = mirror
    with closing(f.open()) as db:
        state = db._load_state()
        old = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
        state[f.obj]["last_sync"] = old
        db._save_state(state)
    record = f.review()["facts"][-1]["source"]["record"]
    f.send("link", record=record, relation="Same object", reason="Reviewed")
    view = f.send("refresh", conn_id="synthetic")
    assert view["facts"][-1]["verified"] == old
    assert view["fields"]["Status"]["reason"] == "Refresh required"
    assert not f.pages
    f.value = "old"
    f.send("start_refresh", mirror_minutes=5)
    refresh.tick()
    assert f.review()["fields"]["Status"]["value"] == "old"


@pytest.mark.parametrize("code,retry", [(429, True), (503, True), (403, False)])
def test_provider_error_classification(mirror, code, retry):
    f = mirror

    def fail():
        exc = RuntimeError("private info")
        exc.response = SimpleNamespace(status_code=code)
        raise exc

    f.on_page = fail
    f.send("start_refresh", mirror_minutes=15)
    refresh.tick()
    assert f.status()["enabled"] == retry
    assert "private" not in f.status()["error"]
    assert not f.measurements and not f.status()["succeeded"]


def test_revocation_during_staging_preserves_the_shared_table(mirror, monkeypatch):
    from contextlib import closing

    f = mirror
    stage = f.open._load_records

    def revoke(db, *args):
        stage(db, *args)
        f.send("stop_refresh")

    monkeypatch.setattr(f.open, "_load_records", revoke)
    f.send("start_refresh", mirror_minutes=15)
    refresh.tick()
    assert not f.status()["enabled"] and not f.measurements
    with closing(f.open()) as db:
        assert db._duckdb.execute("SELECT status FROM tickets").fetchone() == ("old",)


@pytest.mark.parametrize("mirror", [("stripe", "invoices")], indirect=True)
def test_next_cycle_fetches_again_after_coalescing_window(mirror, monkeypatch):
    from pramanyx.connectors.api import base_sync
    from pramanyx.pipeline import fabric_mirrors

    f = mirror
    f.send("start_refresh", mirror_minutes=5)
    refresh.tick()
    assert f.pages == ["invoices"]

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(minutes=5)

    monkeypatch.setattr(base_sync, "datetime", Later)
    monkeypatch.setattr(fabric_mirrors, "datetime", Later)
    f.value = "paid"
    due(f)
    assert f.pages == ["invoices", "invoices"]
    assert f.review()["facts"][-1]["value"] == "paid"


@pytest.mark.parametrize("obj,doctype,values,watch", [
    ("deals", "CRM Deal", dict(status="Won", deal_value=120.75, organization="North", currency="USD"), "deal_value"),
    ("leads", "CRM Lead", dict(status="Open", source="Referral"), "status"),
    ("customers", "Customer", dict(customer_group="Retail", territory="West"), "customer_group"),
    ("invoices", "Sales Invoice", dict(status="Unpaid", currency="USD", customer="C-42", grand_total=120.75,
                                      outstanding_amount=65.25, docstatus=1, due_date="2026-12-25",
                                      posting_date="2026-12-01"), "outstanding_amount"),
    ("issues", "Issue", dict(status="Open", priority="High", customer="C-42"), "status"),
])
def test_frappe_marketplace_to_background_verification(field, monkeypatch, tmp_path, obj, doctype, values, watch):
    import json
    from contextlib import closing
    from decimal import Decimal
    from urllib.parse import unquote

    import requests

    from pramanyx.connectors import extensions
    from pramanyx.connectors.api import base_sync
    from pramanyx.connectors.registry import build_connector
    from pramanyx.pipeline import fabric_mirrors, incremental
    from pramanyx.routers import marketplace

    meta = dict(base_url="https://erp.example.test", api_key="fixture", api_secret="fixture", objects=obj)
    monkeypatch.setattr(base_sync, "_STATE_ROOT", tmp_path)
    monkeypatch.setattr(base_sync, "_SYNC_ROOT", tmp_path / "api_sync")
    calls = []
    record = "DOC-'42 / é"
    rows = [{"name": record, **values, "email": "withheld@example.test"}, {"name": "Z-NULL"}]

    def get(session, url, **kwargs):
        params = kwargs["params"]
        assert unquote(url.split("/")[-1]) == doctype
        assert json.loads(params["fields"]) == ["name", *values]
        calls.append(obj)
        data = [] if "filters" in params else rows
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps({"data": data}).encode()
        return response

    def connect(conn):
        return build_connector("frappe", "", connection_id=conn, meta=meta.copy())

    monkeypatch.setattr(requests.Session, "get", get)
    for module in (api, incremental, marketplace):
        monkeypatch.setattr(module, "get_conn_type", lambda _: "frappe")
    for module in (fabric_mirrors, incremental):
        monkeypatch.setattr(module, "get_meta", lambda _: meta.copy())
        monkeypatch.setattr(module, "open_connection_for", connect)
    monkeypatch.setattr(incremental, "source_visible", lambda *_: True)
    monkeypatch.setattr(api, "open_source", incremental.open_source)
    monkeypatch.setattr(api, "read_source", incremental.read_source)
    req = Request({"type": "http", "headers": []})
    releases = [m for m in extensions.releases() if m.package == "frappe-" + obj]
    assert [(m.object_type, m.key, m.column) for m in releases] == [(doctype, "name", col) for col in values]
    for m in releases:
        assert extensions.propose("frappe", m.table, ["name", *values], doctype, m.field).column == m.column
    with pytest.raises(ValueError, match="supported API"):
        extensions.parse_manifest(json.dumps(releases[0].model_dump() | {"column": "email"}))
    with closing(connect("erp")) as db:
        assert db.sync_all() == {obj: 2}
        if obj == "invoices":
            assert db._duckdb.execute(
                "SELECT SUM(grand_total), SUM(outstanding_amount), COUNT(customer) FROM invoices"
            ).fetchone() == (Decimal("120.75"), Decimal("65.25"), 1)
        if obj == "deals":
            assert db._duckdb.execute("SELECT SUM(deal_value) FROM deals").fetchone() == (Decimal("120.75"),)
    calls.clear()
    key = "new"
    for revision, release in enumerate(releases):
        grant = marketplace.Grant(document=release.model_dump_json(), fingerprint=release.fingerprint,
                                  conn_id="erp", external_id=record, name="Frappe", revision=revision)
        key = marketplace.install(key, grant, req, field.owner)["id"]
    view = api.review(key, req, None, field.owner)
    for fact in view["facts"]:
        value = values[fact["source"]["measure"]]
        if isinstance(value, float):
            assert Decimal(fact["value"]) == Decimal(str(value))
        else:
            assert fact["value"] == str(value)
    assert not calls and "withheld@example.test" not in str(view)
    token = next(f["token"] for f in view["facts"] if f["source"]["measure"] == watch)
    start = api.Change(op="start_refresh", revision=view["revision"], record=token, mirror_minutes=5)
    api.change(key, start, req, field.owner)
    numeric = isinstance(values[watch], float)
    rows[0][watch] = 0 if numeric else "updated"
    refresh.tick()
    view = api.review(key, req, None, field.owner)
    assert calls == [obj, obj]
    fact = next(f for f in view["facts"] if f["token"] == token)
    assert fact["automatic"]
    assert (Decimal(fact["value"]) == 0 if numeric else fact["value"] == "updated")
    assert view["background"][token]["succeeded"] == fact["verified"]
    assert view["background"][token]["mirror_minutes"] == 5
    if numeric:
        with pytest.raises(HTTPException) as missing:
            marketplace.install("new", grant.model_copy(update={"revision": 0, "external_id": "Z-NULL"}),
                                req, field.owner)
        assert missing.value.status_code == 409 and "non-empty" in missing.value.detail
    meta["base_url"] = "https://replacement.example.test"
    with pytest.raises(HTTPException) as changed:
        api.review(key, req, None, field.owner)
    assert changed.value.status_code == 403


@pytest.mark.parametrize("code", [408, 429, 500, 502, 503, 504, 403])
def test_direct_http_error_preserves_last_good_and_retries_only_transient(field, code):
    field.send("start_refresh")

    def unavailable():
        raise HTTPException(code, "private details")

    field.hook = unavailable
    due(field)
    assert field.status()["enabled"] == (code != 403)
    assert field.review()["facts"][0]["value"] == "Paid"
    if code != 403:
        field.hook = None
        due(field)
        assert field.status()["attempts"] == 0
