"""A picture of an app as its person last saw it (2026-12-03, the user: "I want a preview of the actual dashboards here
inside each dashboard tile.. not blank component structures..").

A picture is a person's own: taken of what they may see, shown only to them, the newest replacing the one before.
"""
from __future__ import annotations

import base64
import uuid

import pytest

from pramanyx.dashboards import previews
from tests.unit.test_dashboard_canvas import volumes  # noqa: F401 — the fixture, by name

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def _connection() -> str:
    from pramanyx.metastore import upsert_catalog
    conn = f"conn{uuid.uuid4().hex[:6]}"
    upsert_catalog(conn, name=conn, conn_id=conn)
    return conn


def test_a_picture_is_its_persons_own_and_the_newest_replaces_the_one_before(volumes):  # noqa: F811
    conn = _connection()
    previews.put(conn, "amit", "cohorts-1a2b3c", JPEG)
    assert previews.read(conn, "amit", "cohorts-1a2b3c") == (JPEG, "image/jpeg")
    # someone else has no picture of it: they are never shown what another person saw
    assert previews.read(conn, "priya", "cohorts-1a2b3c") is None
    assert previews.taken(conn, "priya") == {}
    previews.put(conn, "amit", "cohorts-1a2b3c", PNG)
    assert previews.read(conn, "amit", "cohorts-1a2b3c") == (PNG, "image/png")
    assert list(previews.taken(conn, "amit")) == ["cohorts-1a2b3c"]
    from pramanyx.files import ops
    assert len([o for o in ops.list_objects(previews._volume(conn).id) if o.name.startswith("amit|")]) == 1


def test_a_picture_is_refused_when_it_is_not_one_or_too_large(volumes):  # noqa: F811
    conn = _connection()
    with pytest.raises(previews.Refused):
        previews.put(conn, "amit", "a-1", b"<svg><script>1</script></svg>")
    with pytest.raises(previews.Refused, match="at most"):
        previews.put(conn, "amit", "a-1", JPEG + b"\x00" * previews.MAX_BYTES)
    with pytest.raises(previews.Refused, match="person"):
        previews.put(conn, "", "a-1", JPEG)


def test_an_apps_test_picture_becomes_its_keepers_preview_and_never_part_of_the_version(volumes, monkeypatch):  # noqa: F811
    from pramanyx.apps import page as _page
    from pramanyx.dashboards import versions
    from pramanyx.dashboards.home import Home
    conn = _connection()
    app_id = f"retention-{uuid.uuid4().hex[:6]}"
    home = Home(conn, "amit", app_id)
    html = "<!doctype html><html><head></head><body><div data-pramanyx-block='a'>hi</div></body></html>"
    monkeypatch.setattr(_page, "read", lambda h: type("Seen", (), {"accepted": True, "refused": (), "noted": ()})())
    test = {"hash": _page.page_hash(html), "status": "passed", "findings": [], "preview": base64.b64encode(JPEG).decode()}
    kept = versions.keep_app(home, {"html": html, "title": "Retention", "test": test}, approved_by="user:amit", source="tested")
    assert kept.status == versions.KEPT, kept.as_dict()
    assert previews.read(conn, "amit", app_id) == (JPEG, "image/jpeg")
    stored = (versions.latest(home) or {}).get("app", {}).get("test") or {}
    assert "preview" not in stored and stored.get("status") == "passed"
