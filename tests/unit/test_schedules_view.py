"""Schedules & alerts (audit R9; `automations/schedules_view.py`): every monitor, automation (the coworker's among them),
Briefing schedule, app subscription and Delivery trigger in view, each with its state in words, when it runs with its
clock named, its next run, where it goes and where it is edited — and the Briefing's schedule through a Slack bot said as
NOT a Delivery trigger (the audit's contradiction: "pushed to a Delivery trigger" while Delivery showed 0 triggers)."""
from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from pramanyx.automations import schedules_view as V
from pramanyx.automations.models import Automation, Condition, Effect
from pramanyx.briefing.models import BriefSubscription
from pramanyx.monitors.models import Monitor
from pramanyx.notifications.models import ActionTrigger

SCOPE = NS(connections={"c1": "theLook"}, workspace_id=None)


@pytest.fixture
def stores(monkeypatch):
    monitors = [
        Monitor(id="m1", conn_id="c1", name="Daily orders floor", check_cron="0 9 * * *", notification_channel="t1"),
        Monitor(id="m2", conn_id="c1", name="GMV floor", enabled=False, paused_reason="its source stopped on 30 Nov"),
        Monitor(id="m9", conn_id="c9", name="Out of view"),
    ]
    autos = [
        Automation(id="a1", conn_id="c1", name="Top sellers", timezone="Asia/Kolkata", last_status="failed",
                   conditions=[Condition(kind="schedule", config={"cron": "0 9 * * 1"})],
                   effects=[Effect(kind="slack_post", config={"bot_id": "sb_1", "channel": "#sales"})]),
        Automation(id="a2", conn_id="c1", name="Revenue every Monday",
                   description="Emails revenue. Set up from a conversation, in the person's words.",
                   conditions=[Condition(kind="schedule", config={"cron": "0 9 * * 1"})],
                   effects=[Effect(kind="investigate", config={"question": "revenue"})]),
    ]
    subs = [
        BriefSubscription(id="s1", conn_id="c1", name="theLook — Day Briefing", period="day", content="briefing",
                          bot_id="sb_1", channel="#ask", enabled=False),
        BriefSubscription(id="s2", conn_id="c1", name="Sales · every monday", period="week", send_cron="30 3 * * 1",
                          content="dashboard", dashboard="sales", email_to="a@example.com", last_status="error"),
    ]
    triggers = [ActionTrigger(id="t1", name="Ops webhook", type="webhook", url="https://example.invalid/hook")]
    logs = [{"trigger_id": "t1", "status": "failed", "error": "refused", "fired_at": "2026-12-08T09:00:00Z"}]
    monkeypatch.setattr("pramanyx.monitors.store.list_monitors", lambda conn_id=None: monitors)
    monkeypatch.setattr("pramanyx.automations.store.list_automations", lambda conn_id=None, enabled_only=False: autos)
    monkeypatch.setattr("pramanyx.metastore.scoped_to_workspace", lambda rows, key, workspace_id: rows)
    monkeypatch.setattr("pramanyx.briefing.store.list_subscriptions", lambda conn_id=None: subs)
    monkeypatch.setattr("pramanyx.notifications.store.list_triggers", lambda: triggers)
    monkeypatch.setattr("pramanyx.notifications.store.list_logs", lambda limit=100, trigger_id=None: logs)


def test_every_kind_is_listed_with_its_state_its_clock_and_where_it_is_edited(stores):
    out = V.everything_scheduled(SCOPE)
    assert out["counts"] == {"monitor": 2, "automation": 2, "briefing": 1, "app_subscription": 1, "delivery_trigger": 1}
    assert out["not_read"] == [] and out["failed"] == 3
    by = {r["id"]: r for r in out["items"]}
    assert "m9" not in by, "a connection out of view is not listed"
    m1 = by["m1"]
    assert (m1["state"], m1["said"], m1["goes_to"]) == ("on", "Every day at 09:00 UTC", "Delivery trigger “Ops webhook”")
    assert m1["next_run"].endswith("T09:00:00Z") and m1["edit"] == "?tab=monitors&conn=c1&monitor=m1"
    assert by["m2"]["state_words"] == "Paused by the platform: its source stopped on 30 Nov" and by["m2"]["next_run"] == ""
    a1 = by["a1"]
    assert (a1["state"], a1["timezone"]) == ("failed", "Asia/Kolkata") and "Asia/Kolkata" in a1["said"]
    assert a1["edit"] == "?tab=agentic-ops&layer=automations&conn=c1&automation=a1"
    assert by["a2"]["origin"] == "Made in a conversation with the coworker"
    s1 = by["s1"]
    assert s1["kind"] == "briefing" and s1["state"] == "paused"
    assert s1["goes_to"] == "Slack bot to #ask — not a Delivery trigger"
    assert s1["edit"] == "?tab=intelligence&conn=c1&schedule=1"
    s2 = by["s2"]
    assert (s2["kind"], s2["state"], s2["goes_to"]) == ("app_subscription", "failed", "Email to a@example.com")
    assert s2["said"] == "Every Mon at 03:30 UTC"
    t1 = by["t1"]
    assert (t1["kind"], t1["state"], t1["last_error"]) == ("delivery_trigger", "failed", "refused")


def test_a_store_that_cannot_be_read_is_named_and_the_rest_still_listed(stores, monkeypatch):
    def broken(conn_id=None):
        raise OSError("locked")
    monkeypatch.setattr("pramanyx.monitors.store.list_monitors", broken)
    out = V.everything_scheduled(SCOPE)
    assert out["not_read"] == ["monitor"] and out["counts"]["automation"] == 2


def test_the_door_answers_with_the_view(stores, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from pramanyx.routers import schedules as R
    monkeypatch.setattr("pramanyx.routers.discover.scope_of", lambda request, workspace_id, connection_id: SCOPE)
    app = FastAPI()
    app.include_router(R.router)
    got = TestClient(app).get("/schedules?workspace_id=w1")
    assert got.status_code == 200 and got.json()["counts"]["delivery_trigger"] == 1
