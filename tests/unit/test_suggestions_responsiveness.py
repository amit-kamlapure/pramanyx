"""A cold connector must not stop workspace navigation while suggestions load."""
import asyncio
from contextvars import ContextVar
from threading import Event, get_ident

import pytest
from fastapi import HTTPException

from pramanyx.routers.system import get_suggestions


def test_workspace_can_progress_while_suggestions_open_a_connection(monkeypatch):
    scope = ContextVar("request_scope", default=None)
    opened, released = Event(), Event()
    calls = []

    class SlowConnection:
        def __init__(self, connection_id):
            calls.append((connection_id, get_ident(), scope.get()))
            opened.set()
            # Safety cap for a regression that blocks the loop itself.
            assert released.wait(1), "connector blocked the API event loop"

        def get_schema(self):
            calls.append(("schema", get_ident(), scope.get()))
            return "TABLE: orders"

        def close(self):
            calls.append(("close", get_ident(), scope.get()))

    monkeypatch.setattr("pramanyx.db.connection.open_connection_for", SlowConnection)
    monkeypatch.setattr("pramanyx.starters.starter_payload", lambda *_: [])
    monkeypatch.setattr("pramanyx.starters.package_suggestions", lambda *_: [])
    monkeypatch.setattr("pramanyx.semantic.suggestions_cache.get_cached", lambda *_: [{"text": "Orders?"}])

    async def exercise():
        scope.set("workspace")
        task = asyncio.create_task(get_suggestions("sheets"))
        try:
            assert await asyncio.to_thread(opened.wait, 2)
        finally:
            released.set()
        assert (await task)["cached"]

    asyncio.run(exercise())
    worker = calls[0][1]
    assert worker != get_ident()
    assert calls == [(action, worker, "workspace") for action in ("sheets", "schema", "close")]


def test_failed_schema_read_releases_connection(monkeypatch):
    closed = Event()

    class BrokenConnection:
        def get_schema(self):
            raise RuntimeError("schema unavailable")

        def close(self):
            closed.set()

    monkeypatch.setattr("pramanyx.db.connection.open_connection_for", lambda _: BrokenConnection())
    with pytest.raises(HTTPException) as exc:
        asyncio.run(get_suggestions("sheets"))
    assert exc.value.status_code == 500
    assert closed.is_set()


@pytest.mark.parametrize("refresh", [False, True])
@pytest.mark.parametrize("broken", [False, True])
def test_schema_checkout_does_not_block_and_always_closes(monkeypatch, refresh, broken):
    from pramanyx.routers import connections

    opened, released = Event(), Event()
    scope = ContextVar("reader")
    events = []

    class Connection:
        def __init__(self, key):
            events.append(("open", get_ident(), scope.get()))
            opened.set()
            assert released.wait(3)

        def close(self):
            events.append(("close", get_ident(), scope.get()))

    def read(key, db):
        events.append(("read", get_ident(), scope.get()))
        if broken:
            raise RuntimeError("read failed")
        return "TABLE: orders"

    monkeypatch.setattr(connections, "open_connection_for", Connection)
    monkeypatch.setattr(connections, "_get_schema_cached", read)
    monkeypatch.setattr(connections, "_invalidate_schema_cache", lambda _: None)

    async def run():
        scope.set("reader")
        call = connections.refresh_schema_cache("test", True) if refresh else connections.connection_schema("test")
        task = asyncio.create_task(call)
        try:
            assert await asyncio.to_thread(opened.wait, 2)
        finally:
            released.set()
        if broken:
            with pytest.raises(HTTPException) as exc:
                await task
            assert exc.value.status_code == 500
        else:
            result = await task
            assert result["schema"] == "TABLE: orders"
            assert ("timings" in result) == refresh

    asyncio.run(run())
    worker = events[0][1]
    assert worker != get_ident()
    assert events == [(step, worker, "reader") for step in ("open", "read", "close")]
