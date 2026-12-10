"""The dashboards study's R20 — a question asked about a dashboard or one of its cards: told the cards as the asker may read the
dashboard, and held to the period on screen. Nothing here calls a model."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from pramanyx.agent import ask_subject as S
from pramanyx.routers.investigations import AskFocus

SPEC = {"root": "r", "elements": {
    "r": {"props": {"title": "Sales"}, "children": ["c1", "c2"]},
    "c1": {"type": "Card", "props": {"card": "rev", "title": "Revenue here"}, "children": []},
    "c2": {"type": "Card", "props": {"card": "ord"}, "children": []},
}}
CARDS = {"rev": SimpleNamespace(title="Revenue", sql="SELECT SUM(x) FROM o"), "ord": SimpleNamespace(title="Orders", sql="SELECT COUNT(*) FROM o")}


@pytest.fixture
def board(monkeypatch):
    import pramanyx.cards.store as store
    monkeypatch.setattr(S, "dashboard_spec", lambda *_a: (SPEC, ""))
    monkeypatch.setattr(S, "kept_version", lambda *_a: ({"kind": "dashboard", "spec": SPEC}, ""))
    monkeypatch.setattr(store, "get_card", CARDS.get)


def _ask(**kw):
    return S.resolve(AskFocus(kind="dashboard", dashboard="sales", **kw), "c", person="me")


def test_a_dashboard_is_told_with_every_card_and_held_to_the_period_on_screen(board):
    got = _ask(period="2026-10-01..2026-10-31")
    assert got.words() == "About the dashboard “Sales” · 2 cards · 2026-10-01 to 2026-10-31"
    prose = got.prose()
    assert "Answer for 2026-10-01 to 2026-10-31, from 2026-10-01 to 2026-10-31 inclusive" in prose
    assert "ask before leaving this one" in prose
    body = json.loads(prose.split("```json\n")[1].split("\n```")[0])
    assert [c["title"] for c in body["cards"]] == ["Revenue here", "Orders"]              # as this dashboard calls it
    assert body["cards"][1]["sql"] == "SELECT COUNT(*) FROM o"


def test_one_card_is_told_alone_and_a_card_not_on_the_dashboard_is_refused(board):
    one = _ask(id="ord", period="2026-10-01..2026-10-31")
    assert one.words() == "About “Orders” on “Sales” · 2026-10-01 to 2026-10-31"
    assert [c["id"] for c in one.board["cards"]] == ["ord"]
    assert "not on the dashboard" in _ask(id="elsewhere").refused


def test_a_dashboard_with_no_period_says_each_figure_s_own(board):
    got = _ask()
    assert got.words().endswith("· as written")
    assert "say the period of every figure" in got.prose()


def test_a_dashboard_the_asker_may_not_read_is_said_and_nothing_of_it_is_told(monkeypatch):
    monkeypatch.setattr(S, "dashboard_spec", lambda *_a: (None, "This dashboard is not shared with you."))
    got = _ask()
    assert got.refused == "This dashboard is not shared with you." and "SELECT" not in got.prose()


@pytest.mark.parametrize("said", ["", "2026-10-01", "soon..later", "2026-11-01..2026-10-01", "2026-02-30..2026-03-01"])
def test_a_period_that_is_not_two_real_days_in_order_holds_nothing(said):
    assert S.held_period(said) is None


def test_a_dashboard_subject_names_its_dashboard():
    with pytest.raises(ValidationError):
        AskFocus(kind="dashboard")


# ── a custom app (Arc CA): one page a model wrote, with no cards ──
# 2026-12-10, through the UI: "summarise this app" asked in the Ask panel beside the person's own custom app was told "The
# subject could not be read: this dashboard is not one you can read, or it was retired", and answered about the platform.

APP = {"kind": "custom_app", "retired": False, "spec": None, "app": {
    "title": "November Returns What-If", "description": "Estimate the revenue kept if fewer November items were returned.",
    "prompt": "a what-if on November returns",
    "test": {"status": "passed", "queries": [
        {"name": "cohort", "op": "query", "status": "done", "rows": 1},
        {"name": "rate", "op": "metric", "status": "done", "rows": 1, "governed": True}]}}}


def _ask_app(monkeypatch, kept):
    monkeypatch.setattr(S, "kept_version", lambda *_a: (kept, ""))
    # the focus as the web app sends it for an app on screen (`focusOf` in web/lib/askSubject.ts)
    return S.resolve(AskFocus(kind="dashboard", dashboard="november-returns-what-if-50b4d0",
                              label="November Returns What-If", period=""), "c", person="me")


def test_a_custom_app_is_told_by_its_title_purpose_and_queries(monkeypatch):
    got = _ask_app(monkeypatch, APP)
    assert not got.refused
    assert got.words() == "About the app “November Returns What-If” · 2 queries on its page · as written"
    prose = got.prose()
    assert "an app they have open" in prose and "say the period of every figure" in prose
    body = json.loads(prose.split("```json\n")[1].split("\n```")[0])
    assert body["description"].startswith("Estimate the revenue kept")
    assert [q["name"] for q in body["queries"]] == ["cohort", "rate"] and body["queries"][1]["governed"] is True


def test_a_retired_custom_app_is_refused_as_a_dashboard_is(monkeypatch):
    got = _ask_app(monkeypatch, {**APP, "retired": True})
    assert got.refused == "this dashboard is not one you can read, or it was retired"


def test_a_custom_app_another_person_did_not_share_is_refused(monkeypatch):
    monkeypatch.setattr(S, "kept_version", lambda *_a: (None, "This app is not shared with you."))
    got = S.resolve(AskFocus(kind="dashboard", dashboard="their-app", owner="bo"), "c", person="me")
    assert got.refused == "This app is not shared with you." and "queries" not in got.prose()

