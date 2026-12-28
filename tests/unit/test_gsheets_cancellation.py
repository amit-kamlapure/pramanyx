"""Cold query checkout and snapshot ownership, using only private fake CSV streams."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import gzip
from http.client import HTTPResponse
from io import BytesIO
import os
from threading import Event
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import HTTPException

from pramanyx.connectors.api import gsheets
from pramanyx.db import pool, registry
from pramanyx.kernel import cancellation
from pramanyx.routers import query
from pramanyx.security import sandbox
from tests.unit.test_gsheets_connector import Export, isolated as isolated


def _open():
    return gsheets.GoogleSheetsConnector("gsheet://cold", meta={"sheets": "first,second,third"})


def _tab(request):
    return parse_qs(urlsplit(request.full_url).query)["sheet"][0]


@pytest.mark.parametrize("compressed", [False, True])
def test_stop_during_second_tab_preserves_previous_snapshot_and_retries(monkeypatch, compressed):
    old = b"n\n1\n"
    monkeypatch.setattr(gsheets.urllib.request, "urlopen", lambda *a, **kw: Export(old))
    with closing(_open()) as previous:
        path = previous._cache_path
        expired = time.time() - gsheets._SHEET_TTL_SECONDS - 10
        os.utime(path, (expired, expired))
        original = path.stat().st_mtime_ns, path.read_bytes()
        calls = []

        class Partial(Export):
            def read(self, size=-1):
                assert not cancellation.current().reason, "another transport read after stop"
                data = super().read(min(size, 32))
                if self.tell() >= 32:
                    cancellation.current().stop("second tab")
                return data

            read1 = read

        stream = Partial(b"n\n" + b"".join(b"%d\n" % i for i in range(5000)), compressed)

        def fetch(request, timeout):
            tab = _tab(request)
            calls.append(tab)
            return stream if tab == "second" and not stream.closed else Export(b"n\n2\n", compressed)

        monkeypatch.setattr(gsheets.urllib.request, "urlopen", fetch)
        with cancellation.scope(), pytest.raises(cancellation.RunStopped, match="second tab"):
            _open()
        assert stream.closed and calls == ["first", "second"]
        assert (path.stat().st_mtime_ns, path.read_bytes()) == original
        assert list(path.parent.iterdir()) == [path]
        assert previous.raw_execute("select * from second")[1] == [(1,)]
        with closing(_open()) as retry:
            assert retry.is_healthy()
            assert retry.raw_execute("select * from second")[1] == [(2,)]
        with closing(_open()) as cached:
            assert cached.is_healthy()
        assert calls == ["first", "second", "first", "second", "third"]


def test_cancel_waiter_without_stopping_publisher_or_refetching(monkeypatch):
    started, waiting, release = Event(), Event(), Event()
    calls = []
    lock_for = gsheets._lock_for

    def lock(path):
        result = lock_for(path)
        if result.locked():
            waiting.set()
        return result

    def fetch(request, timeout):
        calls.append(request)
        started.set()
        assert release.wait(4)
        return Export(b"n\n7\n")

    def read(stop=None):
        with cancellation.scope(stop), closing(gsheets.GoogleSheetsConnector("gsheet://cold")) as db:
            return db.raw_execute("select * from sheet1")[1]

    monkeypatch.setattr(gsheets, "_lock_for", lock)
    monkeypatch.setattr(gsheets.urllib.request, "urlopen", fetch)
    stop = cancellation.StopScope()
    with ThreadPoolExecutor(2) as workers:
        owner = workers.submit(read)
        try:
            assert started.wait(2)
            waiter = workers.submit(read, stop)
            assert waiting.wait(2)
            stop.stop("abandoned waiter")
            with pytest.raises(cancellation.RunStopped, match="abandoned waiter"):
                waiter.result(timeout=1)
            assert not owner.done()
        finally:
            release.set()
        assert owner.result(timeout=2) == read() == [(7,)]
        assert len(calls) == 1


@pytest.mark.parametrize("compressed", [False, True])
def test_http_short_reads_do_not_require_a_full_buffer(monkeypatch, compressed):
    # Exercise HTTPResponse.read1 and its length accounting without a socket.
    csv = b"n\n1\n2\n"
    data = gzip.compress(csv) if compressed else csv
    headers = b"Content-Encoding: gzip\r\n" if compressed else b""

    class Fragments(BytesIO):
        def read1(self, size):
            return super().read(min(3, size))

    wire = Fragments(b"HTTP/1.1 200 OK\r\nContent-Type: text/csv\r\n" + headers
                     + b"Content-Length: %d\r\n\r\n" % len(data) + data)
    response = HTTPResponse(SimpleNamespace(makefile=lambda *args: wire))
    response.begin()
    monkeypatch.setattr(gsheets.urllib.request, "urlopen", lambda *args, **kw: response)
    with closing(gsheets.GoogleSheetsConnector("gsheet://cold")) as db:
        assert db.is_healthy() and db.raw_execute("select * from sheet1")[1] == [(1,), (2,)]
    assert response.closed and wire.closed and response.length == 0


def test_stop_immediately_before_publication_keeps_previous_data(monkeypatch):
    monkeypatch.setattr(gsheets.urllib.request, "urlopen", lambda *args, **kw: Export(b"n\n1\n"))
    with closing(_open()) as original:
        path = original._cache_path
    expired = time.time() - gsheets._SHEET_TTL_SECONDS - 10
    os.utime(path, (expired, expired))
    before = path.stat().st_mtime_ns, path.read_bytes()
    utime = os.utime

    def stamp(name, *args, **kw):
        utime(name, *args, **kw)
        if getattr(name, "name", "") == "snapshot.duckdb":
            cancellation.current().stop("before publish")

    monkeypatch.setattr(gsheets.urllib.request, "urlopen", lambda *args, **kw: Export(b"n\n2\n"))
    with monkeypatch.context() as patch:
        patch.setattr(gsheets.os, "utime", stamp)
        with cancellation.scope(), pytest.raises(cancellation.RunStopped, match="before publish"):
            _open()
    assert list(path.parent.iterdir()) == [path]
    assert (path.stat().st_mtime_ns, path.read_bytes()) == before
    with closing(_open()) as retry:
        assert retry.is_healthy() and retry.raw_execute("select * from third")[1] == [(2,)]


@pytest.fixture
def cold(monkeypatch):
    local = pool.ConnectionPool()
    monkeypatch.setattr(pool, "_POOL", local)
    monkeypatch.setattr(registry, "get_dsn", lambda cid: ("gsheets", "gsheet://cold"))
    monkeypatch.setattr(registry, "get_meta", lambda cid: {"sheets": "first,second,third"})
    monkeypatch.setattr(query, "_check_conn_org", lambda *args: None)
    monkeypatch.setattr(query, "_WATCH_INTERVAL_S", .01)
    yield local
    local.clear()


def test_already_disconnected_does_not_start_checkout(cold, monkeypatch):
    async def disconnected():
        return True

    monkeypatch.setattr(registry, "get_dsn", lambda cid: pytest.fail("checkout after disconnect"))
    body = query._QueryRunRequest(conn_id="synthetic", sql="SELECT 1")
    with pytest.raises(HTTPException) as stopped:
        asyncio.run(query._query_run(body, SimpleNamespace(is_disconnected=disconnected)))
    assert stopped.value.status_code == 499
    assert not gsheets._CACHE_DIR.exists()


def test_cancel_during_pool_health_check_returns_handle_without_sql(cold, monkeypatch):
    from pramanyx.db.connection import open_connection_for

    entered = Event()
    monkeypatch.setattr(gsheets.urllib.request, "urlopen", lambda *args, **kw: Export(b"n\n9\n"))
    with closing(open_connection_for("synthetic")) as original:
        assert original.is_healthy()

    def health():
        entered.set()
        limit = time.monotonic() + 2
        while not cancellation.current().reason and time.monotonic() < limit:
            time.sleep(.002)
        return True

    async def disconnected():
        return entered.is_set()

    body = query._QueryRunRequest(conn_id="synthetic", sql="SELECT * FROM first")
    with monkeypatch.context() as patch:
        patch.setattr(original, "is_healthy", health)
        patch.setattr(original, "execute", lambda *args: pytest.fail("SQL after cancelled checkout"))
        patch.setattr(original, "interrupt", lambda: pytest.fail("cannot interrupt a pool health check"))
        with pytest.raises(HTTPException) as stopped:
            asyncio.run(query._query_run(body, SimpleNamespace(is_disconnected=disconnected)))
        assert stopped.value.status_code == 499
    assert entered.is_set() and cold.stats()["idle_total"] == 1
    with closing(open_connection_for("synthetic")) as retry:
        assert retry is original and retry.raw_execute("select * from first")[1] == [(9,)]


@pytest.mark.parametrize("route", ["run", "count", "more", "related"])
@pytest.mark.parametrize("timeout", [False, True])
def test_watcher_reaches_cold_checkout_before_sql(monkeypatch, cold, route, timeout):
    entered = Event()
    calls = []

    class Slow(Export):
        def read(self, size=-1):
            entered.set()
            deadline = time.monotonic() + .6
            while time.monotonic() < deadline:
                scope = cancellation.current()
                if scope and scope.reason:
                    break
                time.sleep(.002)
            return super().read(size)

        read1 = read

    response = Slow(b"n\n1\n")

    def fetch(request, timeout):
        calls.append(_tab(request))
        return response if len(calls) == 1 else Export(b"n\n2\n")

    async def disconnected():
        return entered.is_set() and not timeout

    monkeypatch.setattr(gsheets.urllib.request, "urlopen", fetch)
    monkeypatch.setattr(sandbox, "get_budget", lambda _: SimpleNamespace(max_time_ms=150 if timeout else 0))
    monkeypatch.setattr(gsheets.GoogleSheetsConnector, "execute", lambda *args: pytest.fail("SQL after cancel"))
    request = SimpleNamespace(is_disconnected=disconnected)
    args = dict(conn_id="synthetic", source="query_workbench", sql="SELECT * FROM first")
    if route == "related":
        body = query._RelatedRowsRequest(conn_id="synthetic", table="first", column="n", value=1,
                                         other_table="second", other_column="n")
        run = query.query_related
    else:
        run, model = {"run": (query._query_run, query._QueryRunRequest),
                      "count": (query.query_count, query._QueryCountRequest),
                      "more": (query.query_more, query._QueryMoreRequest)}[route]
        body = model(**args)
    with pytest.raises(HTTPException) as stopped:
        asyncio.run(run(body, request))
    assert stopped.value.status_code == (504 if timeout else 499)
    assert entered.is_set() and response.closed and calls == ["first"]
    assert cold.stats()["idle_total"] == 0
    assert not list(gsheets._CACHE_DIR.iterdir())


def test_task_cancellation_drains_pending_open_then_pooled_retry(monkeypatch, cold):
    entered, release = Event(), Event()
    calls = []
    pending = Export(b"n\n1\n")

    def fetch(request, timeout):
        calls.append(_tab(request))
        if len(calls) == 1:
            entered.set()
            assert release.wait(3)
            return pending
        return Export(b"n\n42\n", compressed=True)

    async def connected():
        return False

    monkeypatch.setattr(gsheets.urllib.request, "urlopen", fetch)
    request = SimpleNamespace(is_disconnected=connected)
    body = query._QueryRunRequest(conn_id="synthetic", sql="SELECT * FROM third", format="typed")

    async def run():
        task = asyncio.create_task(query._query_run(body, request))
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            task.cancel()
            await asyncio.sleep(.02)
            assert not task.done(), "returned before the blocked open finished"
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert pending.closed and calls == ["first"]
        assert cold.stats()["idle_total"] == 0
        assert not list(gsheets._CACHE_DIR.iterdir())
        for _ in range(2):
            result = await query._query_run(body, request)
            assert not result["error"] and result["rows"] == [[42]]
            assert result["sheet_snapshot_at"]
        assert cold.stats()["idle_total"] == 1
        assert calls == ["first", "first", "second", "third"]

    asyncio.run(run())
