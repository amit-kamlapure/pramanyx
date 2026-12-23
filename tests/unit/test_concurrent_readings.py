"""Concurrency and invalidation at the shared read boundary."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from pramanyx.kernel import write_generation
from pramanyx.kernel.kept_reading import KeptReading


def test_concurrent_callers_get_independent_copies_and_unrelated_keys_do_not_wait():
    views = KeptReading("views", 30)
    start = Barrier(5)
    release = Event()
    began = Event()
    calls = []

    def build():
        calls.append(1)
        began.set()
        assert release.wait(5)
        return {"rows": [1]}

    def read():
        start.wait(timeout=5)
        return views.read("ana", build)[0]

    with ThreadPoolExecutor(5) as pool:
        jobs = [pool.submit(read) for _ in range(5)]
        assert began.wait(5)
        assert views.read("ben", lambda: "other")[0] == "other"
        release.set()
        results = [job.result(timeout=5) for job in jobs]
    assert len(calls) == 1
    results[0]["rows"].clear()
    assert all(result["rows"] == [1] for result in results[1:])


@pytest.mark.parametrize("invalidate", ["write", "forget"])
def test_old_reader_cannot_overwrite_new_generation(invalidate):
    views = KeptReading("views", 30, include_visits=False)
    began, release = Event(), Event()

    def slow():
        began.set()
        assert release.wait(5)
        return "old"

    with ThreadPoolExecutor(1) as pool:
        old = pool.submit(views.read, "key", slow)
        assert began.wait(5)
        if invalidate == "write":
            write_generation.bump()
        else:
            views.forget()
        assert views.read("key", lambda: "new")[0] == "new"
        release.set()
        assert old.result(timeout=5)[0] == "old"
    assert views.read("key", lambda: "wrong")[0] == "new"


def test_failure_and_unkeyed_reads_are_never_reused():
    views = KeptReading("views", 30)
    with pytest.raises(ValueError):
        views.read("key", lambda: int("bad"))
    assert views.read("key", lambda: 1)[0] == 1
    assert views.read(None, lambda: 2)[0] == 2
    assert views.read(None, lambda: 3)[0] == 3


def test_only_committed_visible_profile_visits_preserve_content(monkeypatch):
    from unittest.mock import Mock

    from pramanyx.api import _WriteGenerationMiddleware
    from pramanyx.routers import profiles

    db = Mock()
    monkeypatch.setattr(profiles, "database", lambda: db)
    monkeypatch.setattr(profiles, "_identity", lambda request: ("org", "ana", None))
    monkeypatch.setattr(profiles, "_workspace", lambda key: "w1")
    monkeypatch.setattr(profiles, "_resolve", lambda *args: {
        "base": SimpleNamespace(id="reader"), "profile": SimpleNamespace(visible=lambda: {"home"})})
    app = FastAPI()
    app.add_middleware(_WriteGenerationMiddleware)
    app.include_router(profiles.router)
    client = TestClient(app, raise_server_exceptions=False)
    counted = write_generation.current()
    content = write_generation.current(include_visits=False)
    path = "/profiles/preferences"
    visit = {"key": "reader", "action": "visit", "tool": "home"}
    assert client.post(path, json=visit).status_code == 200
    db.commit.assert_called_once()
    assert write_generation.current() == counted + 1
    assert write_generation.current(include_visits=False) == content
    assert client.post(path, json={**visit, "tool": "hidden"}).status_code == 403
    assert client.post(path, json={**visit, "action": "choose"}).status_code == 200
    db.commit.side_effect = RuntimeError("failed")
    assert client.post(path, json=visit).status_code == 500
    assert write_generation.current(include_visits=False) == content + 3


def test_inbox_key_separates_organizations_workspaces_and_access(monkeypatch):
    from pramanyx.discover.items import Scope, reading_key
    from pramanyx.org.context import using_org

    scope = Scope(None, "ana", {"c": "shop"}, workspace_id="one")
    scope.tools = frozenset({"home"})
    with using_org("a"):
        key = reading_key(scope)
    with using_org("b"):
        assert reading_key(scope) != key
    with using_org("a"):
        scope.workspace_id = "two"
        assert reading_key(scope) != key
        scope.workspace_id = "one"
        scope.profile_workspace = "two"
        assert reading_key(scope) != key
        scope.profile_workspace = "one"
        scope.tools = frozenset()
        assert reading_key(scope) != key
        scope.tools = frozenset({"home"})
        monkeypatch.setattr("pramanyx.govern.retrieval_trim.caller_clearances", lambda: ["restricted"])
        assert reading_key(scope) != key
