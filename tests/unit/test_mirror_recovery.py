"""Real API page parsers and DuckDB commits. No provider, server or shared state."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import requests

from pramanyx.connectors.api import base_sync
from pramanyx.connectors.api.hubspot import HubSpotConnector
from pramanyx.connectors.api.stripe import StripeConnector
from pramanyx.pipeline import fabric_mirrors

OLD = [{"id": "a", "amount": 10}, {"id": "b", "amount": 20}]
NEW = [{"id": "a", "total": 15}, {"id": "c", "total": 25}]


def stripe(rows, more=False):
    return dict(object="list", data=rows, has_more=more)


def invoices():
    return StripeConnector(connection_id="offline", meta={"objects": "invoices", "secret_key": "fixture"})


@pytest.fixture
def pages(tmp_path, monkeypatch):
    monkeypatch.setattr(base_sync, "_STATE_ROOT", tmp_path)
    monkeypatch.setattr(base_sync, "_SYNC_ROOT", tmp_path / "api_sync")
    queue = []

    def request(self, method, url, **kwargs):
        assert queue, "unexpected provider call"
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        result = requests.Response()
        result.status_code = 200
        result._content = json.dumps(item).encode()
        return result

    monkeypatch.setattr(requests.Session, "request", request)
    yield queue
    assert not queue


def current(db):
    return db.sync_status()["last_sync_per_object"]["invoices"]


def original(pages):
    pages.append(stripe(OLD))
    with closing(invoices()) as db:
        assert db.sync_all() == {"invoices": 2}
        return current(db)


@pytest.mark.parametrize("cut", ["second_page", "before_commit"])
def test_hard_stop_then_schema_replacement_and_replay(tmp_path, pages, cut):
    before = original(pages)
    # Exit without closing DuckDB or running a single Python cleanup handler.
    child = """
import os, sys
from pramanyx.connectors.api.stripe import StripeConnector
db = StripeConnector(connection_id="offline", meta={"objects":"invoices", "secret_key":"fixture"})
def fetch(obj, after, since):
    if after is None:
        return [{"id":"a","total":15}], "a"
    if sys.argv[1] == "second_page":
        os._exit(51)
    return [{"id":"c","total":25}], None
save = db._save_state
def checkpoint(state):
    save(state)
    if not state["invoices"].get("pending_since"):
        assert db._duckdb.execute("SELECT sum(total::int) FROM invoices").fetchone() == (40,)
        os._exit(52)
db._fetch_page = fetch
db._save_state = checkpoint
db.sync_object("invoices")
"""
    env = dict(PATH=os.environ["PATH"], PYTHONPATH=str(Path(base_sync.__file__).resolve().parents[3]),
               HOME=str(tmp_path), TMPDIR=str(tmp_path), PRAMANYX_STATE_DIR=str(tmp_path),
               PRAMANYX_SKIP_DOTENV="1", PYTHONDONTWRITEBYTECODE="1")
    process = subprocess.run([sys.executable, "-c", child, cut], cwd=tmp_path, env=env, timeout=45)
    assert process.returncode == (51 if cut == "second_page" else 52)
    with closing(invoices()) as db:
        assert db._duckdb.execute("SELECT sum(amount::int) FROM invoices").fetchone() == (30,)
        prior = current(db)
        assert prior["pending_since"] and prior["source_window"] == before["source_window"]
        assert prior["last_complete"] == before["last_complete"]
        assert fabric_mirrors.checkpoint(db, "invoices") is None
        for attempt in range(2):
            pages.extend([stripe(NEW[:1], True), stripe(NEW[1:])])
            assert db.sync_all() == {"invoices": 2}
            assert db._duckdb.execute("SELECT id, total FROM invoices ORDER BY id").fetchall() == [
                ("a", "15"), ("c", "25")]
            state = current(db)
            assert state["schema_change"] == dict(added=1-attempt, removed=1-attempt, changed=0)
            assert state["source_window"]["pages"] == 2
            assert state["rows"] == 2 and "pending_since" not in state
            assert fabric_mirrors.checkpoint(db, "invoices").isoformat() == state["last_sync"]


def test_fabric_timeout_and_mapping_loss_keep_prior_snapshot(pages, monkeypatch):
    before = original(pages)
    source = dict(provider="stripe", conn_id="offline", scope="synthetic", table="main.invoices",
                  key="id", measure="amount")
    monkeypatch.setattr(fabric_mirrors, "open_connection_for", lambda _: invoices())
    monkeypatch.setattr(fabric_mirrors, "get_meta", lambda _: {"objects": "invoices", "secret_key": "fixture"})
    for candidate, error, reason in (
        ([stripe(NEW[:1], True), TimeoutError("sensitive response")], TimeoutError, "refresh"),
        ([stripe(NEW)], base_sync.MirrorSchemaError, "schema"),
    ):
        pages.extend(candidate)
        with pytest.raises(error), fabric_mirrors.refreshed(source, lambda: None):
            pytest.fail("published incomplete evidence")
        with closing(invoices()) as db:
            assert db.sync_status()["failed_objects"] == ["invoices"]
            assert current(db)["failure"] == reason
            assert "sensitive" not in str(db.sync_status())
            assert current(db)["last_complete"] == before["last_complete"]
            assert db._duckdb.execute("SELECT sum(amount::int) FROM invoices").fetchone() == (30,)
            assert not fabric_mirrors.checkpoint(db, "invoices")
    pages.extend([stripe([dict(id="a", amount=20, label="new")], True), stripe(OLD[1:])])
    with fabric_mirrors.refreshed(source, lambda: None) as stamp, closing(invoices()) as db:
        assert stamp == fabric_mirrors.checkpoint(db, "invoices")
        assert not db.sync_status()["failed_objects"]
        assert db._duckdb.execute("SELECT sum(amount::int) FROM invoices").fetchone() == (40,)
        assert current(db)["schema_change"]["added"] == 1
    with fabric_mirrors.refreshed(source, lambda: None) as reused:
        assert reused == stamp


def test_checkpoint_failure_rolls_back_and_retries(pages):
    before = original(pages)
    with closing(invoices()) as db:
        save = db._save_state

        def fail(state):
            save(state)
            if state["invoices"].get("last_complete") != before["last_complete"]:
                raise OSError("sensitive storage details")

        db._save_state = fail
        pages.append(stripe(NEW))
        assert db.sync_all() == {"invoices": -1}
    with closing(invoices()) as db:
        assert db._table_columns("invoices") == ["amount", "id"]
        assert current(db)["last_complete"] == before["last_complete"]
        assert "sensitive" not in str(db.sync_status())
        pages.append(stripe(NEW))
        assert db.sync_object("invoices") == 2
        assert db._duckdb.execute("SELECT sum(total::int) FROM invoices").fetchone() == (40,)


def test_catalog_reports_dated_window_even_after_failed_manual_sync(pages, monkeypatch):
    from pramanyx.kernel import concurrency
    from pramanyx.routers import actions

    tasks = []
    monkeypatch.setattr(actions, "open_connection_for", lambda _: invoices())
    monkeypatch.setattr(concurrency, "spawn", lambda task, **kw: tasks.append(task))
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)

    class Clock(datetime):
        now_at = start

        @classmethod
        def now(cls, tz=None):
            return cls.now_at

    monkeypatch.setattr(base_sync, "datetime", Clock)
    fetch = StripeConnector._fetch_page

    def read(*args, **kwargs):
        Clock.now_at += timedelta(seconds=7)
        return fetch(*args, **kwargs)

    monkeypatch.setattr(StripeConnector, "_fetch_page", read)

    async def sync():
        await actions.trigger_sync("offline")
        await tasks.pop()
        return await actions.get_sync_status("offline")

    pages.extend([stripe(OLD), stripe(NEW[:1], True), TimeoutError("sensitive"), stripe([])])
    first = asyncio.run(sync())
    Clock.now_at = start + timedelta(days=1)
    failed = asyncio.run(sync())
    assert failed["last_sync"] == first["last_sync"] == start.isoformat()
    assert failed["last_complete"] == first["last_complete"] == (start + timedelta(seconds=7)).isoformat()
    data = failed["last_sync_per_object"]["invoices"]
    assert data["age_seconds"] == 86414
    assert data["source_window"] == dict(mode="full", since=None, started_at=start.isoformat(),
                                          finished_at=first["last_complete"], pages=1)
    assert data["rows"] == 2 and data["failed_at"] and "sensitive" not in str(failed)
    empty = asyncio.run(sync())
    assert not empty["failed_objects"] and empty["last_complete"] > failed["last_complete"]
    assert empty["last_sync_per_object"]["invoices"]["rows"] == 0
    with closing(invoices()) as db:
        assert db._duckdb.execute("SELECT * FROM invoices").fetchall() == []


def test_delta_keeps_lower_bound_through_failure_and_replays_by_id(pages):
    def crm():
        return closing(HubSpotConnector(connection_id="crm", meta={"objects": "deals", "access_token": "fixture"}))

    def page(value, more=False):
        result = dict(results=[dict(id="a", properties=value)])
        if more:
            result["paging"] = {"next": {"after": "private-cursor"}}
        return result

    pages.extend([page({"amount": 10}), page({"amount": 20}, True), TimeoutError("secret")])
    with crm() as db:
        assert db.sync_all() == {"deals": 1}
        before = db.sync_status()["last_sync"]
        assert db.sync_all() == {"deals": -1}
        assert "private-cursor" not in str(db.sync_status())
    with crm() as db:
        pages.append(page({"amount": 20, "currency": "USD"}))
        assert db.sync_all() == {"deals": 1}
        entry = db.sync_status()["last_sync_per_object"]["deals"]
        assert entry["source_window"]["since"] == before
        assert entry["source_window"]["mode"] == "incremental"
        assert entry["schema_change"]["added"] == 1
        assert db._duckdb.execute("SELECT amount, currency FROM deals").fetchall() == [("20", "USD")]


def test_legacy_checkpoint_without_an_observed_window_and_selection_change(pages):
    old = "2026-01-01T00:00:00+00:00"
    with closing(invoices()) as db:
        db._duckdb.execute("CREATE TABLE invoices AS SELECT 'a' AS id")
        db._duckdb.execute("CREATE TABLE customers AS SELECT 'c' AS id")
        db._state_path.write_text(json.dumps({"invoices": {"last_sync": old, "rows": 1},
                                              "customers": {"last_sync": old, "rows": 1}}))
        assert db.sync_status()["last_complete"] is None
        assert current(db)["last_sync"] == old and "source_window" not in current(db)
        assert "customers" not in str(db.sync_status())
        pages.append(stripe(OLD))
        assert db.sync_all() == {"invoices": 2}
    with closing(invoices()) as db:
        assert current(db)["last_complete"] and current(db)["last_sync"] != old
        assert db.sync_status()["synced_objects"] == ["invoices"]
        assert "_pramanyx_mirror" not in db.get_schema()


@pytest.mark.parametrize("replacement", [[], NEW])
def test_revoked_after_staging_cannot_commit_empty_or_changed_table(pages, replacement):
    before = original(pages)
    pages.append(stripe(replacement))
    with closing(invoices()) as db:
        def guard():
            # Only the writer can see the candidate before the transaction commits.
            if "pending_since" not in current(db):
                with closing(invoices()) as reader:
                    assert reader._duckdb.execute("SELECT sum(amount::int) FROM invoices").fetchone() == (30,)
                    assert current(reader)["last_complete"] == before["last_complete"]
                raise PermissionError

        with pytest.raises(PermissionError):
            fabric_mirrors._sync(db, "invoices", guard)
    with closing(invoices()) as db:
        assert current(db)["last_sync"] == before["last_sync"]
        assert db.sync_status()["failed_objects"] == ["invoices"]
        assert db._duckdb.execute("SELECT sum(amount::int) FROM invoices").fetchone() == (30,)


def test_valid_empty_first_snapshot_and_ambiguous_columns(pages):
    pages.extend([stripe([]), stripe([dict(id="a", amount=20, Amount=30)])])
    with closing(invoices()) as db:
        assert db.sync_all() == {"invoices": 0}
        first = current(db)
        assert first["rows"] == 0 and first["last_complete"]
        assert db.sync_all() == {"invoices": -1}
        assert db._table_columns("invoices") == ["id"]
        assert current(db)["failure"] == "schema"
        assert current(db)["last_complete"] == first["last_complete"]
        assert db._duckdb.execute("SELECT * FROM invoices").fetchall() == []


def test_success_in_one_collection_does_not_redate_another(pages):
    with closing(StripeConnector(connection_id="two", meta={
        "objects": "invoices,customers", "secret_key": "fixture",
    })) as db:
        pages.extend([stripe(OLD), stripe([{"id": "x"}]), TimeoutError(), stripe([{"id": "y"}])])
        assert db.sync_all() == {"invoices": 2, "customers": 1}
        first = current(db)
        assert db.sync_all() == {"invoices": -1, "customers": 1}
        status = db.sync_status()
        assert status["last_complete"] == first["last_complete"]
        assert status["last_sync_per_object"]["customers"]["last_complete"] > first["last_complete"]
        assert status["last_sync_per_object"]["invoices"]["source_window"] == first["source_window"]
        assert status["failed_objects"] == ["invoices"]


@pytest.fixture
def mirror_id(pages):
    from pramanyx.db import registry
    from pramanyx.db.connection import open_connection_for

    cid = registry.add_connection("Invoice lab", "stripe", "stripe://",
                                  meta={"objects": "invoices", "secret_key": "fixture"})
    try:
        pages.append(stripe(OLD))
        with closing(open_connection_for(cid)) as db:
            assert db.sync_all() == {"invoices": 2}
        yield cid
    finally:
        registry.delete_connection(cid)


def test_mirror_catalog_and_schema_scope_after_reopen(mirror_id):
    from pramanyx.routers._shared import canonical_schema, schemas_of_connection
    from pramanyx.routers.datasets import kept_schemas

    schemas = kept_schemas(mirror_id, "stripe")
    assert [(s["name"], t["name"]) for s in schemas for t in s["tables"]] == [("main", "invoices")]
    assert schemas_of_connection(mirror_id, fresh=True) == ["main"]
    assert canonical_schema(mirror_id, "main") is None


def test_discovery_reads_only_provider_profiles_after_reopen(mirror_id):
    from types import SimpleNamespace

    from pramanyx.db.connection import open_connection_for
    from pramanyx.explorer.agent import SchemaExplorer
    from pramanyx.semantic.metric_coverage import tables_of

    with closing(open_connection_for(mirror_id)) as db:
        explorer = SimpleNamespace(_conn=db, connection_id=mirror_id, tables_filter=None)
        SchemaExplorer._load_profiler_data(explorer)
    assert [fact.name for fact in tables_of(mirror_id)] == ["invoices"]


def test_mirror_profiler_and_catalog_preserve_unrelated_names(mirror_id):
    from types import SimpleNamespace

    from pramanyx.db.connection import open_connection_for
    from pramanyx.explorer.agent import SchemaExplorer
    from pramanyx.routers._shared import schemas_of_connection
    from pramanyx.routers.catalog import quick_schemas

    expected = {"main.invoices", "main.checkpoint", "_pramanyx_mirror_archive.checkpoint"}
    with closing(open_connection_for(mirror_id)) as db:
        db._duckdb.execute("CREATE TABLE main.checkpoint AS SELECT 1 AS value")
        db._duckdb.execute("CREATE SCHEMA _pramanyx_mirror_archive")
        db._duckdb.execute("CREATE TABLE _pramanyx_mirror_archive.checkpoint AS SELECT 2 AS value")
        explorer = SimpleNamespace(_conn=db, connection_id=mirror_id, tables_filter=None)
        profiles, _, _ = SchemaExplorer._load_profiler_data(explorer)
        assert set(profiles) == expected
        assert current(db)["rows"] == 2
    schemas = quick_schemas(mirror_id, "stripe")
    assert {s["name"] + "." + t["name"] for s in schemas for t in s["tables"]} == expected
    assert set(schemas_of_connection(mirror_id, fresh=True)) == {"main", "_pramanyx_mirror_archive"}


def test_checkpoint_names_are_ordinary_data_outside_api_mirrors(tmp_path):
    import duckdb

    from pramanyx.db import registry
    from pramanyx.routers._shared import schemas_of_connection
    from pramanyx.routers.catalog import quick_schemas

    path = str(tmp_path / "user.duckdb")
    with duckdb.connect(path) as db:
        db.execute("CREATE SCHEMA _pramanyx_mirror")
        db.execute("CREATE TABLE _pramanyx_mirror.checkpoint AS SELECT 3 AS value")
    cid = registry.add_connection("Ordinary data", "duckdb", path)
    try:
        assert schemas_of_connection(cid, fresh=True) == ["_pramanyx_mirror"]
        assert quick_schemas(cid, "duckdb")[0]["tables"][0]["name"] == "checkpoint"
    finally:
        registry.delete_connection(cid)
