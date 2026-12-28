"""The backfill limiter is additional to, never a substitute for, the read quota."""

import asyncio
import time
from contextlib import aclosing
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.responses import Response

from pramanyx.db import admission
from pramanyx.routers import query


async def connected():
    return False


@pytest.fixture
def local(monkeypatch, tmp_path):
    monkeypatch.setattr(admission, "_PATH", tmp_path / "admission.db")
    monkeypatch.setattr(admission, "_scope", lambda cid: ("a" * 64, 2))
    return SimpleNamespace(path_params={"conn_id": "lab"}, is_disconnected=connected)


@pytest.mark.anyio
async def test_backfill_reserves_room_and_preserves_read_limits(local):
    async with (
        aclosing(admission.reserve_backfill(local)) as first,
        aclosing(admission.reserve_backfill(local)) as second,
    ):
        await anext(first)
        pending = asyncio.create_task(anext(second))
        async with asyncio.timeout(3):
            while not admission._waiters:
                await asyncio.sleep(0.005)
            # The first job uses one ordinary read. A second job must wait while
            # an interactive reader can still take the other slot.
            async with admission._admit(local, "a" * 64, 2, time.monotonic()):
                async with admission._admit(
                    local, "a" * 64, 2, time.monotonic()
                ) as ticket:
                    assert ticket.simultaneous == 2
                    assert not pending.done()
            await first.aclose()
            await pending
    assert not admission._waiters
    with admission.policy_store() as db:
        assert not db.execute("SELECT ticket FROM read_slots").fetchall()


@pytest.mark.anyio
async def test_queue_fifo_on_cancel_and_release(local):
    lane = "b" * 64
    entries = []

    async def reader(i):
        async with admission._admit(local, lane, 1, time.monotonic()):
            entries.append(i)

    tasks = []
    async with asyncio.timeout(4):
        async with admission._admit(local, lane, 1, time.monotonic()):
            for i in range(6):
                tasks.append(asyncio.create_task(reader(i)))
                while (
                    len(admission._waiters.get((asyncio.get_running_loop(), lane), {}))
                    < i + 1
                ):
                    await asyncio.sleep(0.001)
            tasks[1].cancel()
            with pytest.raises(asyncio.CancelledError):
                await tasks.pop(1)
        await asyncio.gather(*tasks)
    assert entries == [0, 2, 3, 4, 5]
    assert not admission._waiters


@pytest.mark.anyio
async def test_history_exceptions_release_slot_and_preserve_context(monkeypatch):
    from pramanyx.org.context import set_user_id, current_user_id, reset_user_id

    def read(conn_id, req, resp, **filters):
        if not filters:
            raise HTTPException(403)
        return current_user_id()

    monkeypatch.setattr(query, "_read_history", read)

    async def check(i):
        token = set_user_id(str(i))
        try:
            with pytest.raises(HTTPException):
                await query._history_page("lab", None, Response())
            response = Response()
            assert await query._history_page("lab", None, response, run_id="id") == str(
                i
            )
            assert "history;dur=" in response.headers["Server-Timing"]
        finally:
            reset_user_id(token)

    await asyncio.wait_for(asyncio.gather(*(check(i) for i in range(12))), timeout=4)


@pytest.fixture
def anyio_backend():
    return "asyncio"


def test_worker_slot_expires_with_job_but_fifo_position_survives(local, monkeypatch):
    from pramanyx.cloud_workers.queue import LEASE

    now = [1000]
    monkeypatch.setattr(admission, "time", SimpleNamespace(time=lambda: now[0]))
    lane = "c" * 64
    running = admission.Ticket(lane, 1, "running", active_lease=LEASE)
    waiting = admission.Ticket(lane, 1, "waiting", active_lease=LEASE)
    assert running.acquire(True)
    assert not waiting.acquire(True)
    now[0] += LEASE - 1
    assert running.renew()
    now[0] += 1
    assert not waiting.acquire(False)
    now[0] += LEASE - 1
    assert waiting.acquire(False)
    assert not running.renew()
    waiting.release()


def test_read_timing_does_not_duplicate_sql_or_claim_cache_execution():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from pramanyx.db import registry
    import duckdb
    import re
    import tempfile
    from pathlib import Path

    app = FastAPI()
    app.include_router(query.router)
    with tempfile.TemporaryDirectory() as tmp:
        path = str(Path(tmp) / "time.duckdb")
        with duckdb.connect(path) as db:
            db.execute("CREATE TABLE sample AS SELECT 12 AS amount")
        cid = registry.add_connection("latency test", "duckdb", path)
        try:
            with TestClient(app) as client:
                body = {
                    "conn_id": cid,
                    "sql": "SELECT amount FROM sample",
                    "use_cache": True,
                    "format": "typed",
                }
                first = client.post("/query/run", json=body)
                assert first.status_code == 200 and first.json()["rows"] == [[12]]
                assert re.fullmatch(
                    r"admission;dur=[0-9.]+, checkout;dur=[0-9.]+, executor;dur=[0-9.]+",
                    first.headers["server-timing"],
                )
                second = client.post("/query/run", json=body)
                assert (
                    second.json()["cached"]
                    and second.json()["rows"] == first.json()["rows"]
                )
                assert re.fullmatch(
                    r"admission;dur=[0-9.]+", second.headers["server-timing"]
                )
        finally:
            registry.delete_connection(cid)


@pytest.mark.anyio
async def test_sqlite_waits_in_submission_order_without_consuming_workers(monkeypatch):
    """A later write cannot seize the SQLite writer while the first is busy."""
    import threading

    monkeypatch.setattr(admission, "is_postgres", lambda: False)
    entered = threading.Event()
    resume = threading.Event()
    writes = []

    def write(i):
        if i == 0:
            entered.set()
            assert resume.wait(5)
        writes.append(i)

    first = asyncio.create_task(admission._ticket_write(write, 0))
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        pending = [asyncio.create_task(admission._ticket_write(write, i)) for i in range(1, 8)]
        await asyncio.sleep(0)
        pending[2].cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending.pop(2)
        assert not writes
    finally:
        resume.set()
    await asyncio.wait_for(asyncio.gather(first, *pending), 5)
    assert writes == [0, 1, 2, 4, 5, 6, 7]


@pytest.mark.anyio
async def test_cancel_during_sqlite_insert_cannot_leave_orphan(local, monkeypatch):
    import threading

    monkeypatch.setattr(admission, "is_postgres", lambda: False)
    entered = threading.Event()
    resume = threading.Event()
    acquire = admission.Ticket.acquire
    events = []
    release = admission.Ticket.release

    def insert(ticket, first):
        entered.set()
        assert resume.wait(5)
        result = acquire(ticket, first)
        events.append("inserted")
        return result

    def remove(ticket):
        release(ticket)
        events.append("released")

    monkeypatch.setattr(admission.Ticket, "acquire", insert)
    monkeypatch.setattr(admission.Ticket, "release", remove)

    async def read():
        async with admission._admit(local, "d" * 64, 1, time.monotonic()):
            pytest.fail("cancelled reader ran")

    task = asyncio.create_task(read())
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        task.cancel()
        await asyncio.sleep(0)
    finally:
        resume.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 3)
    assert events == ["inserted", "released"]
    with admission.policy_store() as db:
        assert not db.execute("SELECT ticket FROM read_slots").fetchall()


@pytest.mark.anyio
async def test_postgres_independent_writes_still_run_concurrently(monkeypatch):
    import threading

    monkeypatch.setattr(admission, "is_postgres", lambda: True)
    writers = threading.Barrier(2, timeout=3)
    results = await asyncio.gather(
        admission._ticket_write(writers.wait), admission._ticket_write(writers.wait)
    )
    assert sorted(results) == [0, 1]
