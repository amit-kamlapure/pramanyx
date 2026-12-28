"""Private page replay and hard restart for the mirror's deletion evidence."""
import asyncio
import os
import subprocess
import sys
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from pramanyx.connectors.api import base_sync
from tests.unit.test_api_mirror_connectors import hubspot, replay as replay


def page(*pairs, more=False):
    data = {"results": [hubspot(key, amount=str(value)) for key, value in pairs]}
    if more:
        data["paging"] = {"next": {"after": "synthetic-cursor"}}
    return data


ORIGINAL = page(("1", 10), ("2", 20), ("3", 30))
EDIT = page(("1", 15))
FULL = page(("1", 15), ("3", 30))


def amounts(db):
    return db._duckdb.execute("SELECT hs_object_id, amount::INT FROM deals ORDER BY 1").fetchall()


def test_catalog_delta_never_redates_full_refresh_and_full_sync_is_explicit(replay, monkeypatch):
    from pramanyx.kernel import concurrency
    from pramanyx.routers import actions

    connect, pages, calls = replay
    tasks = []
    monkeypatch.setattr(actions, "open_connection_for", lambda _: connect("hubspot", "deals"))
    monkeypatch.setattr(concurrency, "spawn", lambda task, **kwargs: tasks.append(task))

    class Clock(datetime):
        stamp = datetime(2026, 1, 1, tzinfo=timezone.utc)

        @classmethod
        def now(cls, tz=None):
            return cls.stamp

    monkeypatch.setattr(base_sync, "datetime", Clock)

    async def run(**options):
        await actions.trigger_sync("hubspot", **options)
        await tasks.pop()
        reads = len(calls)
        status = await actions.get_sync_status("hubspot")
        assert len(calls) == reads
        entry = status["last_sync_per_object"]["deals"]
        assert status["last_complete"] == entry.get("last_complete")
        assert status["deletions_reconciled"] == entry["deletions_reconciled"]
        return entry

    pages.append(ORIGINAL)
    initial = asyncio.run(run())
    assert initial["deletions_reconciled"] and initial["last_complete"] == Clock.stamp.isoformat()
    for hours, delta in ((1, EDIT), (2, page())):
        Clock.stamp += timedelta(hours=1)
        pages.append(delta)
        entry = asyncio.run(run())
        assert entry["source_window"]["mode"] == "incremental"
        assert entry["source_window"]["since"] == (Clock.stamp - timedelta(hours=1)).isoformat()
        assert entry["last_sync"] == Clock.stamp.isoformat()
        assert entry["last_complete"] == initial["last_complete"] and not entry["deletions_reconciled"]
        assert entry["age_seconds"] == hours * 3600
        with closing(connect("hubspot", "deals")) as db:
            assert amounts(db) == [("1", 15), ("2", 20), ("3", 30)]
    assert [method for method, *_ in calls] == ["GET", "POST", "POST"]
    Clock.stamp += timedelta(hours=1)
    pages.extend([page(("1", 15), more=True), page(("3", 30))])
    replaced = asyncio.run(run(incremental=False))
    assert replaced["last_complete"] == Clock.stamp.isoformat() and replaced["deletions_reconciled"]
    assert replaced["source_window"]["pages"] == 2 and replaced["age_seconds"] == 0
    with closing(connect("hubspot", "deals")) as db:
        assert amounts(db) == [("1", 15), ("3", 30)]
    assert [method for method, *_ in calls] == ["GET", "POST", "POST", "GET", "GET"]


def test_interrupted_full_replacement_preserves_unreconciled_delta_on_restart(replay, tmp_path):
    connect, pages, calls = replay
    pages.extend([ORIGINAL, EDIT])
    with closing(connect("hubspot", "deals")) as db:
        assert db.sync_all() == {"deals": 3}
        original = db.sync_status()["last_complete"]
        assert db.sync_all() == {"deals": 1}
        delta = db.sync_status()["last_sync"]

    # Exit after the replacement and its checkpoint were both staged, before COMMIT.
    child = """
import os, sys
def offline(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto", "socket.bind"}:
        raise PermissionError("offline")
sys.addaudithook(offline)
from pramanyx.connectors.api.hubspot import HubSpotConnector
db = HubSpotConnector(connection_id="hubspot", meta={"access_token":"fixture", "objects":"deals"})
def fetch(obj, after, since):
    assert since is None
    return [{"hs_object_id":"1","amount":"15"},{"hs_object_id":"3","amount":"30"}], None
def interrupt(columns):
    assert db._duckdb.execute("SELECT sum(amount::INT) FROM deals").fetchone() == (45,)
    assert db._load_state()["deals"]["source_window"]["mode"] == "full"
    os._exit(73)
db._fetch_page = fetch
db.sync_object("deals", since=None, before_commit=interrupt)
"""
    env = dict(PATH=os.environ["PATH"], PYTHONPATH=str(Path(base_sync.__file__).resolve().parents[3]),
               HOME=str(tmp_path), TMPDIR=str(tmp_path), PRAMANYX_STATE_DIR=str(tmp_path),
               PRAMANYX_SKIP_DOTENV="1", PRAMANYX_DISABLE_SCHEDULERS="1", PRAMANYX_EMBED_BACKEND="disabled")
    result = subprocess.run([sys.executable, "-B", "-c", child], cwd=tmp_path, env=env, timeout=45)
    assert result.returncode == 73
    with closing(connect("hubspot", "deals")) as db:
        entry = db.sync_status()["last_sync_per_object"]["deals"]
        assert entry["pending_since"] and entry["last_sync"] == delta
        assert entry["last_complete"] == original and not entry["deletions_reconciled"]
        assert amounts(db) == [("1", 15), ("2", 20), ("3", 30)]
        pages.extend([page(("1", 15), more=True), 503])
        assert db.sync_all(incremental=False) == {"deals": -1}
        status = db.sync_status()
        assert status["failed_objects"] == ["deals"] and status["last_complete"] == original
        assert not status["deletions_reconciled"] and status["last_sync"] == delta
        assert amounts(db) == [("1", 15), ("2", 20), ("3", 30)]
    for _ in range(2):
        with closing(connect("hubspot", "deals")) as db:
            pages.append(FULL)
            assert db.sync_all(incremental=False) == {"deals": 2}
            assert db.sync_status()["deletions_reconciled"] and db.sync_status()["last_complete"] > original
            assert amounts(db) == [("1", 15), ("3", 30)]
    assert len(calls) == 6


@pytest.mark.parametrize("mode", ["full", "incremental", "unknown"])
def test_old_checkpoint_needs_evidence_of_full_read_before_carrying_its_date(replay, mode):
    connect, pages, _ = replay
    old = "2025-01-01T00:00:00+00:00"
    with closing(connect("hubspot", "deals")) as db:
        db._duckdb.execute("CREATE TABLE deals AS SELECT '1' AS hs_object_id, '10' AS amount")
        entry = dict(last_sync=old, last_complete=old, rows=1)
        if mode != "unknown":
            entry["source_window"] = dict(mode=mode, pages=1, started_at=old, finished_at=old,
                                          since=None if mode == "full" else "2024-12-01T00:00:00+00:00")
        db._save_state({"deals": entry})
        expected = old if mode == "full" else None
        assert db.sync_status()["last_complete"] == expected
        assert db.sync_status()["deletions_reconciled"] is (mode == "full")
        pages.append(EDIT)
        db.sync_all()
        assert db.sync_status()["last_complete"] == expected
        assert not db.sync_status()["deletions_reconciled"]
        assert db.sync_status()["last_sync"] > old


def test_one_delta_or_failed_full_read_prevents_collection_wide_claim(replay):
    connect, pages, _ = replay
    with closing(connect("hubspot", "deals,tickets")) as db:
        pages.extend([ORIGINAL, page(("t", 5))])
        db.sync_all()
        assert db.sync_status()["deletions_reconciled"]
        pages.extend([EDIT, page(("t", 6))])
        assert db.sync_object("deals", since=datetime(2025, 1, 1, tzinfo=timezone.utc)) == 1
        db.sync_object("tickets")
        status = db.sync_status()
        assert not status["deletions_reconciled"]
        assert status["last_sync_per_object"]["tickets"]["deletions_reconciled"]
        pages.extend([FULL, 503])
        assert db.sync_all(incremental=False) == {"deals": 2, "tickets": -1}
        assert not db.sync_status()["deletions_reconciled"]
        pages.extend([page(), page()])
        assert db.sync_all(incremental=False) == {"deals": 0, "tickets": 0}
        assert db.sync_status()["deletions_reconciled"] and amounts(db) == []
        db._duckdb.execute("DROP TABLE deals")
        assert not db.sync_status()["deletions_reconciled"] and db.sync_status()["last_complete"] is None


@pytest.mark.parametrize("mode,since", [("incremental", None), ("partial", None), ("full", "2025-01-01")])
def test_inconsistent_window_cannot_render_as_full_collection(replay, mode, since):
    connect, pages, calls = replay
    with closing(connect("hubspot", "deals")) as db:
        pages.append(ORIGINAL)
        db.sync_all()
        state = db._load_state()
        state["deals"]["source_window"].update(mode=mode, since=since)
        db._save_state(state)
        status = db.sync_status()
        entry = status["last_sync_per_object"]["deals"]
        assert "source_window" not in entry and entry["age_seconds"] is None
        assert status["last_complete"] is None and not status["deletions_reconciled"]
        assert len(calls) == 1 and db._load_state() == state


def test_guard_withdrawn_at_commit_rolls_back_rows_and_checkpoint(replay, monkeypatch):
    connect, pages, calls = replay
    db = connect("hubspot", "deals")
    pages.extend([ORIGINAL, FULL])
    assert db.sync_all(incremental=False) == {"deals": 3}
    previous = db._load_state()["deals"]
    save = db._save_state
    withdrawn = False

    def stage(state):
        nonlocal withdrawn
        save(state)
        if state["deals"].get("rows") == 2:
            assert amounts(db) == [("1", 15), ("3", 30)]
            withdrawn = True

    def check():
        if withdrawn:
            raise PermissionError("private reason")

    monkeypatch.setattr(db, "_save_state", stage)
    assert db.sync_all(incremental=False, guard=check) == {"deals": -1}
    assert withdrawn and len(calls) == 2
    db.close()
    with closing(connect("hubspot", "deals")) as reopened:
        assert amounts(reopened) == [("1", 10), ("2", 20), ("3", 30)]
        current = reopened._load_state()["deals"]
        assert current.pop("failed_at")
        assert current.pop("failure") == "refresh"
        assert current == previous
