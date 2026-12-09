"""A canvas's Versions panel and its delete do what they say (audit 2026-12-08, R7a).

Measured on the scratch install before the fix: Configure ▸ Versions ▸ "Revert to" wrote a revision and left the canvas
as it was (`GET /canvases/{id}` unchanged); "Publish" wrote a published version nobody reads; "Freeze" pinned nothing a
reader honours; and a deleted canvas's instructions stayed readable at `GET /canvases/{id}/instructions`. Every request
below is the body the web client sends (`updateCanvas` sends a flat ``tables``; the panel's revert sends ``to_version``).
"""
from __future__ import annotations

import pytest

from pramanyx.canvas.models import CanvasScope


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("PRAMANYX_SYSTEM_DB", str(tmp_path / "system.db"))
    monkeypatch.setenv("PRAMANYX_CANVAS_INSTRUCTIONS_FILE", str(tmp_path / "canvas_instructions.json"))
    from pramanyx.kernel import jobs
    monkeypatch.setattr(jobs, "main_loop", lambda: None)
    yield tmp_path


def _client(*routers):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from pramanyx.routers import canvas as canvas_router
    from pramanyx.routers import lifecycle as lifecycle_router
    app = FastAPI()
    app.include_router(canvas_router.router)
    app.include_router(lifecycle_router.router)
    return TestClient(app)


def _made():
    from pramanyx.canvas.store import create_canvas
    return create_canvas(name="AUDIT R7", description="Orders",
                         scopes=[CanvasScope(connection_id="c1", tables=["orders", "order_items"])])


def test_revert_makes_an_earlier_version_the_canvas_again(env):
    c, canvas = _client(), _made()
    key = f"canvas:{canvas.id}"
    # A person widens it to every table (the old Clear's effect: tables [] means all).
    assert c.put(f"/canvases/{canvas.id}", json={"tables": []}).status_code == 200
    revs = c.get("/lifecycle/canvas/history", params={"natural_key": key}).json()["revisions"]
    assert [r["version"] for r in revs] == [2, 1], "the first change keeps the canvas as it was made"

    r = c.post(f"/canvases/{canvas.id}/revert", json={"to_version": 1})
    assert r.status_code == 200, r.text
    assert r.json()["scopes"][0]["tables"] == ["orders", "order_items"]
    live = c.get(f"/canvases/{canvas.id}").json()
    assert live["scopes"][0]["tables"] == ["orders", "order_items"], "the canvas a person asks in changed"
    revs = c.get("/lifecycle/canvas/history", params={"natural_key": key}).json()["revisions"]
    assert revs[0]["version"] == 3, "a revert is a NEW version — history is never rewound"


def test_a_version_that_does_not_exist_is_refused_with_a_reason(env):
    c, canvas = _client(), _made()
    r = c.post(f"/canvases/{canvas.id}/revert", json={"to_version": 9})
    assert r.status_code == 409 and "no version 9" in r.json()["detail"]


def test_the_generic_doors_refuse_a_canvas_rather_than_write_what_nobody_reads(env):
    c, canvas = _client(), _made()
    key = f"canvas:{canvas.id}"
    c.put(f"/canvases/{canvas.id}", json={"name": "renamed"})
    for path, kw in (("/lifecycle/canvas/publish", {}), ("/lifecycle/canvas/revert", {"to_version": 1})):
        r = c.post(path, params={"natural_key": key, **kw})
        assert r.status_code == 409, (path, r.text)
    r = c.post("/lifecycle/canvas/freeze", params={"natural_key": key},
               json={"connection_id": "c1", "version": 1, "tables": []})
    assert r.status_code == 409 and "cannot be frozen" in r.json()["detail"]
    assert c.get(f"/canvases/{canvas.id}").json()["name"] == "renamed", "nothing a refused door did reached the canvas"


def test_deleting_a_canvas_takes_its_instructions(env):
    c, canvas = _client(), _made()
    assert c.put(f"/canvases/{canvas.id}/instructions", json={"text": "revenue excludes Cancelled"}).status_code == 200
    assert c.get(f"/canvases/{canvas.id}/instructions").json()["text"] == "revenue excludes Cancelled"
    assert c.delete(f"/canvases/{canvas.id}").status_code == 204
    assert c.get(f"/canvases/{canvas.id}/instructions").status_code == 404
    from pramanyx.semantic.instructions import canvas_instructions
    assert canvas_instructions(canvas.id) == "", "the stored text went with the canvas, not only the door"
