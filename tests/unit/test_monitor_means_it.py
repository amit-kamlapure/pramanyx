"""Monitors and automations that mean it — the 2026-12-08 audit's R6.

What these hold, each with the defect it was found as:

  1. The same reading of the same period is not raised again. "Monthly GMV floor: 145 for September 2018" was raised
     40 times — the 4-hour grace period suppresses nothing on a daily schedule. A changed value, a new period, an
     escalation and anything after a recovery ARE raised; an alert raised before periods were kept is matched by the
     period its message names.
  2. Acknowledging one alert quiets ITS repeats (a changed value in the same period); an acknowledgement can be
     taken back.
  3. A monitor whose source stopped says so ONCE and is paused with the reason; a person turning it back on resumes
     it, and it is not paused again over the same edge.
  4. A chain waiting on a monitor that is off reads paused, and says which monitor.
  5. A run that posted nothing says "nothing to post: the query returned no rows".
  6. Run now on a monitor that is on runs its scheduled check: twice gives one alert, not two.

Driven through the monitor effect the heartbeat runs and the routes the Monitors page calls, over a stand-in
warehouse — the stores are the conftest's temp ones.
"""
from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from pramanyx.automations.models import Automation, Condition, Effect, EffectOutcome
from pramanyx.monitors import runner
from pramanyx.monitors.models import Monitor, MonitorAlert
from pramanyx.monitors.store import append_alert, get_alerts, get_monitor, upsert_monitor

from tests.unit.test_monitor_recovery import _Warehouse


def _watch(**over) -> Monitor:
    base = dict(id="r6-" + uuid.uuid4().hex[:8], conn_id="r6-conn-" + uuid.uuid4().hex[:6], name="GMV floor",
                alert_on="threshold_cross", custom_sql="SELECT SUM(price) FROM orders", warning_threshold=900.0,
                critical_threshold=800.0, threshold_direction="below", check_cron="0 9 * * *",
                grace_period_hours=0.0)        # no grace at all: what holds a repeat back is the repeat rule
    base.update(over)
    return Monitor(**base)


@pytest.fixture
def daily(monkeypatch):
    """``tick(value)`` runs the monitor effect the heartbeat runs, once, over a warehouse reading ``value``."""
    from pramanyx.automations.adopt import monitor_as_automation
    from pramanyx.automations.engine import _dispatch_monitor

    watch = _watch()
    upsert_monitor(watch)
    wh = _Warehouse(0)
    monkeypatch.setattr("pramanyx.db.connection.open_connection_for", lambda cid: wh)

    def tick(value):
        wh.set(value)
        m = get_monitor(watch.id)
        out = _dispatch_monitor(Effect(kind="monitor", config={"monitor_id": m.id}), monitor_as_automation(m))
        return out

    tick.watch = watch
    return tick


def _fired(monitor_id: str) -> list[MonitorAlert]:
    return [a for a in reversed(get_alerts(monitor_id=monitor_id, limit=200)) if a.alert_on == "threshold_cross"]


# ── 1 · no re-alert on an unchanged value ────────────────────────────────────────────────────────────────────────────

def test_seven_daily_checks_of_one_unchanged_reading_raise_one_critical(daily):
    said = [daily(145).message for _ in range(7)]
    assert len(_fired(daily.watch.id)) == 1, "a daily check re-raised the same reading"
    assert said[0].startswith("critical: GMV floor: 145 below critical threshold 800")
    assert all(s.startswith("not raised again: the same critical reading (145) as the alert of ") for s in said[1:])
    assert "still open" in said[1]


def test_a_changed_value_is_raised_and_an_escalation_too(daily):
    daily(850)                                 # warning
    daily(850)                                 # repeat
    daily(860)                                 # a changed value: raised
    daily(700)                                 # an escalation: raised
    assert [(a.severity, a.current_value) for a in _fired(daily.watch.id)] == [
        ("warning", 850.0), ("warning", 860.0), ("critical", 700.0)]


def test_after_a_recovery_the_same_value_is_a_new_alert(daily):
    daily(145)
    daily(1000)                                # back within its limit: a recovery closes it
    daily(145)
    assert len(_fired(daily.watch.id)) == 2


def test_a_new_period_is_a_new_alert_and_an_old_alert_is_matched_by_the_period_its_message_names():
    m = _watch()
    upsert_monitor(m)
    legacy = MonitorAlert(monitor_id=m.id, monitor_name=m.name, triggered_at="2026-11-01T09:00:00+00:00",
                          alert_on="threshold_cross", severity="critical", current_value=145.0, threshold=800.0,
                          message="GMV floor: 145 for September 2018 below critical threshold 800")
    append_alert(legacy)                       # raised before periods were kept: its period is "" on the row
    again = legacy.model_copy(update={"id": "new", "period": "September 2018"})
    assert runner.repeat_of(m, again) is not None
    later = legacy.model_copy(update={"id": "next", "period": "October 2018"})
    assert runner.repeat_of(m, later) is None


# ── 2 · acknowledge one, quiet its repeats, take it back ─────────────────────────────────────────────────────────────

def test_acknowledging_one_alert_quiets_its_repeats_and_can_be_taken_back(daily):
    from pramanyx.api import app
    client = TestClient(app)
    daily(850)
    daily(850)
    first = _fired(daily.watch.id)
    assert len(first) == 1
    # one alert, acknowledged alone — the body the page sends is none
    r = client.post(f"/alerts/{first[0].id}/acknowledge")
    assert r.status_code == 200 and r.json()["acknowledged"] is True
    said = daily(860).message                  # a changed value, same period, same severity: quiet once acknowledged
    assert said.startswith("not raised again: the same warning reading (860)") and "acknowledged" in said
    assert len(_fired(daily.watch.id)) == 1
    assert daily(700).message.startswith("critical:"), "an escalation is never quieted by an acknowledgement"
    back = client.post(f"/alerts/{first[0].id}/unacknowledge")
    assert back.status_code == 200
    assert back.json()["acknowledged"] is False and back.json()["acknowledged_at"] is None
    assert client.post("/alerts/no-such-alert/unacknowledge").status_code == 404


# ── 3 · a source that stopped says so once and pauses ────────────────────────────────────────────────────────────────

@pytest.fixture
def olist(monkeypatch):
    """A monitor over a dated metric whose data ends on 2018-10-17 (Olist's last order), read today."""
    from types import SimpleNamespace

    from pramanyx.briefing import ranges as R
    from tests.unit.test_monitor_reads_its_period import _gmv

    state = {"through": date(2018, 10, 17)}

    def resolve_for(conn_id, preset=None, *, today=None, schema=None, **kw):
        spec, why = R.resolve_range(preset, today=date(2018, 10, 18), lag_days=1, lag_source="test", **kw)
        return replace(spec, data_through=state["through"]), why

    monkeypatch.setattr(R, "resolve_for", resolve_for)
    monkeypatch.setattr(runner, "_metric_of", lambda monitor: _gmv())
    monkeypatch.setattr(runner, "_guard_caveats", lambda m, db: None)
    wh = SimpleNamespace(dialect="duckdb", close=lambda: None,
                         scalar=lambda sql, **kw: 145.0, get_schema=lambda: "")
    monkeypatch.setattr("pramanyx.db.connection.open_connection_for", lambda cid: wh)
    return state


def _floor() -> Monitor:
    m = Monitor(id="r6-floor-" + uuid.uuid4().hex[:6], conn_id="workspace", name="Monthly GMV floor",
                metric_name="gross_merchandise_value_item_price", alert_on="threshold_cross",
                threshold_direction="below", warning_threshold=900000.0, critical_threshold=800000.0,
                check_cron="0 9 * * *")
    upsert_monitor(m)
    return m


def _effect(m: Monitor) -> EffectOutcome:
    from pramanyx.automations.adopt import monitor_as_automation
    from pramanyx.automations.engine import _dispatch_monitor
    m = get_monitor(m.id)
    return _dispatch_monitor(Effect(kind="monitor", config={"monitor_id": m.id}), monitor_as_automation(m))


def test_a_monitor_whose_source_stopped_says_so_once_and_is_paused(olist):
    m = _floor()
    out = _effect(m)
    assert out.status == "executed" and out.data.get("paused") is True
    assert out.message.startswith("its source stopped at 2018-10-17: the newest data is ")
    alerts = get_alerts(monitor_id=m.id)
    assert [a.alert_on for a in alerts] == ["source_stopped"], "one notice, and no reading judged"
    assert alerts[0].message.startswith("Monthly GMV floor: its source stopped at 2018-10-17")
    after = get_monitor(m.id)
    assert after.enabled is False
    assert after.paused_reason == "its source stopped at 2018-10-17" and after.source_stopped_at == "2018-10-17"
    assert _effect(m).status == "skipped"      # paused: the heartbeat's next tick does nothing
    assert len(get_alerts(monitor_id=m.id)) == 1


def test_turned_back_on_it_resumes_and_is_not_paused_again_over_the_same_edge(olist):
    from pramanyx.api import app
    client = TestClient(app)
    m = _floor()
    _effect(m)
    r = client.put(f"/monitors/{m.id}", json={"enabled": True})       # the page's switch sends exactly this
    assert r.status_code == 200 and r.json()["enabled"] is True and r.json()["paused_reason"] == ""
    out = _effect(m)
    assert out.message.startswith("critical: Monthly GMV floor: 145"), out.message
    assert get_monitor(m.id).enabled is True
    assert _effect(m).message.startswith("not raised again")
    kinds = [a.alert_on for a in get_alerts(monitor_id=m.id)]
    assert kinds.count("source_stopped") == 1 and kinds.count("threshold_cross") == 1


def test_a_source_within_its_lag_and_two_periods_has_not_stopped(olist):
    from pramanyx.briefing import ranges as R
    spec, _ = R.resolve_range("last_month", today=date.today(), lag_days=1, lag_source="test")
    recent = replace(spec, data_through=datetime.now(timezone.utc).date() - timedelta(days=40))
    assert runner.source_stopped(_watch(), recent, "month") is None
    old = replace(spec, data_through=datetime.now(timezone.utc).date() - timedelta(days=70))
    assert runner.source_stopped(_watch(), old, "month") is not None
    # a daily metric checked daily: its lag and two days
    assert runner.source_stopped(_watch(), replace(spec, lag_days=1, data_through=date.today() - timedelta(days=3)),
                                 "day") is None
    assert runner.source_stopped(_watch(), replace(spec, lag_days=1, data_through=date.today() - timedelta(days=5)),
                                 "day") is not None


# ── 4 · a chain waiting on a monitor that is off reads paused ────────────────────────────────────────────────────────

def test_a_chain_on_a_monitor_that_is_off_is_paused_and_says_which():
    from pramanyx.api import app
    from pramanyx.automations.engine import run_automation
    from pramanyx.automations.store import upsert_automation
    client = TestClient(app)
    m = _watch(name="Units Sold anomaly watch", enabled=False)
    upsert_monitor(m)
    a = upsert_automation(Automation(
        conn_id=m.conn_id, name="Units Sold anomaly watch",
        conditions=[Condition(kind="metric", config={"monitor_id": m.id}),
                    Condition(kind="schedule", config={"cron": "0 9 * * *"})],
        effects=[Effect(kind="notify", config={"trigger_id": "t1"})]))
    run = run_automation(a, manual=True, dispatch=lambda e, au: EffectOutcome(kind=e.kind, status="executed"))
    assert run.outcome == "gated"
    assert run.reason == ("paused: its monitor “Units Sold anomaly watch” is off (turned off) — turn the monitor on to "
                          "resume")
    listed = {x["id"]: x for x in client.get("/automations", params={"conn_id": m.conn_id}).json()["automations"]}
    assert listed[a.id]["paused_by"].startswith("paused: its monitor “Units Sold anomaly watch” is off")
    client.put(f"/monitors/{m.id}", json={"enabled": True})
    listed = {x["id"]: x for x in client.get("/automations", params={"conn_id": m.conn_id}).json()["automations"]}
    assert listed[a.id]["paused_by"] == ""


# ── 5 · a run that posted nothing says so ────────────────────────────────────────────────────────────────────────────

def test_a_run_whose_query_returned_no_rows_says_nothing_to_post():
    from pramanyx.automations.engine import nothing_sent
    steps = [EffectOutcome(kind="trusted_query", status="executed", data={"rows": [], "columns": [], "count": 0}),
             EffectOutcome(kind="synthesize", status="skipped", message="nothing to synthesise"),
             EffectOutcome(kind="slack_post", status="skipped", message="upstream data unavailable")]
    assert nothing_sent(steps) == "nothing to post: the query returned no rows"
    assert nothing_sent([*steps[:2], steps[2].model_copy(update={"status": "executed"})]) == ""
    assert nothing_sent([EffectOutcome(kind="slack_post", status="skipped", message="condition not met: x < 3")]) == \
        "nothing to post: condition not met: x < 3"
    assert nothing_sent([EffectOutcome(kind="investigate", status="executed")]) == ""   # sends nothing by design


def test_a_fired_run_that_posted_nothing_reads_so_in_its_reason():
    from pramanyx.automations.engine import run_automation
    a = Automation(conn_id="r6-quiet", name="Top sellers",
                   conditions=[Condition(kind="schedule", config={"cron": "0 8 * * *"})],
                   effects=[Effect(kind="notify", config={"trigger_id": "t1"})])

    def dispatch(effect, automation):
        return EffectOutcome(kind=effect.kind, status="skipped", message="upstream data unavailable")
    run = run_automation(a, manual=True, dispatch=dispatch, persist=False,
                         probe=lambda c, au: (True, "schedule"))
    assert run.outcome == "fired"
    assert run.reason.startswith("nothing to post: upstream data unavailable · ")


# ── 6 · Run now on a monitor that is on: twice, one alert ────────────────────────────────────────────────────────────

def test_run_now_twice_on_a_monitor_that_is_on_files_one_alert(monkeypatch):
    from pramanyx.api import app
    from pramanyx.automations.store import get_runs
    client = TestClient(app)
    m = _watch()
    upsert_monitor(m)
    monkeypatch.setattr("pramanyx.db.connection.open_connection_for", lambda cid: _Warehouse(145))
    one = client.post(f"/monitors/{m.id}/trigger").json()
    two = client.post(f"/monitors/{m.id}/trigger").json()
    assert one["fired"] is True and one["severity"] == "critical" and one["run_id"]
    assert two["fired"] is False and two["said"].startswith("not raised again: the same critical reading (145)")
    assert len(_fired(m.id)) == 1
    runs = get_runs(automation_id=f"monitor:{m.id}")
    assert len(runs) == 2 and all("by hand" in r.reason for r in runs), "each Run now is a run a person asked for"
    # a monitor that is off is checked and shown only — nothing filed
    client.put(f"/monitors/{m.id}", json={"enabled": False})
    off = client.post(f"/monitors/{m.id}/trigger").json()
    assert off["shown_only"] is True and len(_fired(m.id)) == 1


# ── 4b · the flood already written: marked, not deleted, and read by nothing ─────────────────────────────────────────

def test_the_ticks_already_written_are_marked_and_the_last_one_is_the_last_check(tmp_path):
    """An install upgraded from v9: its per-minute ticks stay on disk (supersede, do not delete) but no history reads
    them; a Run now that did not fire stays a run; and its summary reads its last real run."""
    import json
    import sqlite3

    from pramanyx.automations import store as S
    from pramanyx.db.migrations import run_migrations

    db = sqlite3.connect(tmp_path / "automations.db")
    db.row_factory = sqlite3.Row
    db.executescript(S._DDL)
    run_migrations(db, [m for m in S._MIGRATIONS if m.version <= 9], store="r6-test")
    db.execute("INSERT INTO automations (id, conn_id, name, last_status, last_run_at) VALUES ('a1', 'c', 'A', "
               "'not_fired', '2026-12-08T10:03:00Z')")
    rows = [("r-fired", "fired", "2026-12-08T09:00:00Z", "schedule(0 9 * * *): due since …", None),
            ("r-t1", "not_fired", "2026-12-08T10:02:00Z", "schedule(0 9 * * *): next due …", "tick"),
            ("r-t2", "not_fired", "2026-12-08T10:03:00Z", "schedule(0 9 * * *): next due …", None),
            ("r-hand", "not_fired", "2026-12-08T09:30:00Z", "metric(x): no alert; schedule(0 9 * * *): run now, by hand",
             "hand"),
            ("r-gated", "gated", "2026-12-08T09:45:00Z", "disabled", "hand"),
            # from before stamps were kept: a Run now is told by its reason
            ("r-old-hand", "not_fired", "2026-12-01T09:30:00Z", "schedule(0 9 * * *): run now, by hand", None)]
    for rid, outcome, at, reason, via in rows:
        db.execute("INSERT INTO automation_runs (id, automation_id, started_at, outcome, reason) VALUES (?, 'a1', ?, ?, ?)",
                   (rid, at, outcome, reason))
        if via:
            db.execute("INSERT INTO automation_run_stamps (run_id, automation_id, trigger) VALUES (?, 'a1', ?)",
                       (rid, json.dumps({"at": at, "via": via})))
    db.commit()
    run_migrations(db, S._MIGRATIONS, store="r6-test")
    marked = {r["id"]: r["tick"] for r in db.execute("SELECT id, tick FROM automation_runs")}
    assert marked == {"r-fired": 0, "r-t1": 1, "r-t2": 1, "r-hand": 0, "r-gated": 0, "r-old-hand": 0}
    assert db.execute("SELECT COUNT(*) FROM automation_runs").fetchone()[0] == 6, "marked, never deleted"
    summary = dict(db.execute("SELECT last_status, last_run_at FROM automations WHERE id = 'a1'").fetchone())
    assert summary == {"last_status": "gated", "last_run_at": "2026-12-08T09:45:00Z"}
    db.close()


def test_run_now_on_a_monitor_its_source_paused_says_so_and_checks_nothing(olist):
    from pramanyx.api import app
    client = TestClient(app)
    m = _floor()
    first = client.post(f"/monitors/{m.id}/trigger").json()
    assert first["fired"] is False and first["said"].startswith("its source stopped at 2018-10-17")
    assert first["paused_reason"] == "its source stopped at 2018-10-17"
    second = client.post(f"/monitors/{m.id}/trigger").json()
    assert second["said"].startswith("paused — its source stopped at 2018-10-17; nothing was checked")
    assert [a.alert_on for a in get_alerts(monitor_id=m.id)] == ["source_stopped"], "twice: one notice, not two"


def test_until_its_first_new_check_an_automations_newest_marked_tick_is_its_last_check():
    """So a schedule upgraded mid-day reads "since last time" as it did before the upgrade."""
    from pramanyx.automations.models import AutomationRun
    from pramanyx.automations.store import _connect, append_run, get_runs, last_check, record_check
    aid = "r6-upgraded-" + uuid.uuid4().hex[:6]
    for rid, at in (("t-a", "2026-12-08T10:02:00Z"), ("t-b", "2026-12-08T10:03:00Z")):
        append_run(AutomationRun(id=f"{aid}-{rid}", automation_id=aid, started_at=at, outcome="not_fired",
                                 reason="schedule(0 9 * * *): next due …"))
    conn = _connect()
    conn.execute("UPDATE automation_runs SET tick = 1 WHERE automation_id = ?", (aid,))
    conn.commit()
    conn.close()
    assert get_runs(automation_id=aid) == []
    assert last_check(aid)["checked_at"] == "2026-12-08T10:03:00Z"
    record_check(aid, "2026-12-09T10:00:00Z", "gated", "disabled")
    assert last_check(aid) == {"checked_at": "2026-12-09T10:00:00Z", "outcome": "gated", "reason": "disabled"}
