"""Profile assignments filter the fixed sidebar. Personal preferences only affect pins."""
import sqlite3
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Request

from pramanyx.rbac.permissions import Permission
from pramanyx.rbac.profiles import PIN, TOOLS, Pin, Profile, Section, TEMPLATES, _schema, template
from pramanyx.routers import profiles


def test_legacy_layout_and_pins_respect_reader_permissions():
    draft = TEMPLATES["all"].model_copy(deep=True)
    draft.sections = [Section(label="Mine", items=["security", "builder", "inbox", "home", "dashboards"])]
    draft.labels = {"builder": "Query"}
    reader = draft.for_reader(TOOLS - {"security"})
    assert reader.sections == [Section(label="", items=["home", "inbox"]),
                               Section(label="Data & SQL", items=["builder"]),
                               Section(label="Analytics", items=["dashboards"])]
    assert reader.labels == {}
    draft.validate_layout()
    assert draft.labels == {} and draft.sections[-1].label == "Admin"
    assert reader.visible() == {"home", "inbox", "builder", PIN["dashboard"]}


@pytest.fixture
def assigned(monkeypatch, tmp_path):
    def connect():
        db = sqlite3.connect(tmp_path / "navigation.db")
        db.row_factory = sqlite3.Row
        return db

    monkeypatch.setattr(profiles, "database", connect)
    monkeypatch.setattr(profiles, "_identity", lambda _: ("org", "ana", None))
    monkeypatch.setattr(profiles, "_workspace", lambda _: "team")
    monkeypatch.setattr(profiles.groups, "groups_of", lambda *_: [])
    with connect() as db:
        _schema(db)
        old = TEMPLATES["all"].model_copy(deep=True)
        old.sections.reverse()
        old.labels = {"home": "Old start"}
        old.hidden = ["builder"]
        old.pins = [Pin(kind="dashboard", id="demo", label="Pinned")]
        db.executemany("INSERT INTO navigation_preferences VALUES ('org','team','ana',?,?)",
                       [("", "business"), ("all", old.model_dump_json())])
    return connect


def test_saved_choice_and_layout_cannot_override_fixed_navigation(assigned):
    request = Request({"type": "http", "method": "POST", "path": "/profiles/preferences",
                       "headers": [], "query_string": b""})
    with assigned() as db:
        state = profiles._resolve(request, "team", db)
    assert state["profile"].sections == TEMPLATES["all"].sections
    assert not state["profile"].hidden and not state["profile"].labels
    assert state["profile"].pins[0].id == "demo"
    with pytest.raises(HTTPException) as denied:
        profiles.preferences(profiles.Preference(action="choose", key="business"), request)
    assert denied.value.status_code == 403
    edited = state["profile"].model_copy(deep=True)
    edited.sections.reverse()
    with pytest.raises(HTTPException) as rejected:
        profiles.preferences(profiles.Preference(action="customize", value=edited), request)
    assert rejected.value.status_code == 422
    edited.sections.reverse()
    edited.pins = []
    profiles.preferences(profiles.Preference(action="customize", value=edited), request)
    with assigned() as db:
        assert profiles._resolve(request, "team", db)["profile"].pins == []


def test_specific_assignment_wins_over_role_and_workspace_defaults():
    direct = template("direct", "Direct", {"home", "inbox"})
    direct.users = ["ana"]
    default = TEMPLATES["all"].model_copy(update={"is_default": True, "workspace": "team"})
    rows = {p.id: dict(published=p, retired=False) for p in [default, direct]}
    assert profiles._eligible(rows, "ana", set(), "team", SimpleNamespace(), {Permission.ADMIN_MANAGE_ORG}) == "direct"


def test_legacy_worker_profile_preserves_destinations_without_duplicate_rows():
    old = Profile(name="Legacy", landing="workers", required=["workers"],
                  sections=[{"label": "Old", "items": ["home", "inbox", "schedules", "workers"]}])
    old.validate_layout()
    assert old.landing == "schedules"
    assert old.items() == {"home", "inbox", "schedules", "agentic-ops"}
    assert "workers" not in TOOLS
