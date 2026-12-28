"""#47. Exercise the actual Fabric clock, sealed watch history and private Collab sink.

Only the upstream briefing, daily data, personal session and clock are synthetic.
No scheduler thread, HTTP listener, team delivery or external credentials.
"""
from datetime import datetime, timedelta
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from pramanyx.pipeline import fabric_refresh, runner
from pramanyx.record import collab_agents, collab_watch as watch
from pramanyx.slackbots import trading
from tests.unit.test_collab_watch import RULE, ctx as ctx, propose


@pytest.fixture
def clock(ctx, monkeypatch):
    # Advance the clock, never rewrite a due time or dispatch a claim by hand.
    timer = SimpleNamespace(time=lambda: ctx.now.timestamp())
    monkeypatch.setattr(runner, "time", timer)
    monkeypatch.setattr(fabric_refresh, "time", timer)
    dispatch = watch.dispatch
    ctx.attempts = []

    def observe(claim, config):
        ctx.attempts.append(claim[-2])
        return dispatch(claim, config)

    monkeypatch.setattr(watch, "dispatch", observe)
    return ctx


def _daily_series(c, monkeypatch, *, timeout=False):
    calls = []
    days = [100, 120, 144, 145, 145]
    start = c.now.date() - 2 * watch.DAY

    def read(conn, schema, name, window, filters, group, daily):
        day = (window[0] - start).days
        calls.append(day)
        if timeout and calls == [0, 0, 1]:
            raise TimeoutError("synthetic source")
        return dict(rows=[[window[0] + i * watch.DAY, days[day + i]] for i in range(2)], notes=[])

    monkeypatch.setattr(trading, "read", read)
    return calls


def _assert_one_incident(c, final):
    changes = [e["incident"] for e in final["timeline"] if e.get("incident")]
    assert [e["transition"] for e in changes] == ["opened", "continued", "recovered"]
    assert len({e["id"] for e in changes}) == 1
    assert {e["opened_revision"] for e in changes} == {1}
    assert final["incident"] == dict(id=changes[0]["id"], opened_revision=1,
                                     last_breach_revision=final["revision"] - 2,
                                     recovered_revision=final["revision"] - 1)
    assert len(c.alerts()) == 2 and not c.team().discussion()["posts"]
    assert {p["watch_incident"] for p in c.alerts()} == {changes[0]["id"]}
    assert {p["watch_event"] for p in c.alerts()} == {
        e["revision"] for e in final["timeline"] if e.get("reading", {}).get("crossed")
    }
    assert final["stage"] == "" and final["owner"] == c.room.who


def _resume_in_fresh_process():
    """Re-open only the test's synthetic briefing. No new start or forced due time."""
    from pramanyx.record.mission_review import TeamChannels
    from pramanyx.routers import fabric as api, record

    now = datetime.fromisoformat(sys.argv[1])
    if sys.argv[2] == "crash":
        from pramanyx.kernel import ledger

        ledger.datetime = SimpleNamespace(now=lambda _: now)
    timer = SimpleNamespace(time=now.timestamp)
    runner.time = fabric_refresh.time = timer
    watch.datetime = SimpleNamespace(now=lambda _: now)
    fabric_refresh.available = lambda: True
    api.allowed_tools = lambda *_: {"catalog"}
    api.result_cache_tenancy = lambda: "policy"
    collab_agents.directory = lambda _: [dict(id="agent", name="Analyst", bound=True, revision=1)]
    record.channel_session = lambda *_: (None, None, TeamChannels(
        "c", ("business", "team", "local:reviewer", "policy"), lambda _: True))

    dispatch = fabric_refresh._dispatch
    write = collab_agents.AgentChat._write
    outcomes, writes = [], []

    def observe(*args):
        result = dispatch(*args)
        outcomes.append(result)
        return result

    def unexpected(*args, **kwargs):
        raise AssertionError("Replay attempted another read")

    def private_write(room, kind, key, *args, **kwargs):
        writes.append(key)
        assert kind == "mission_post" and key.startswith("watch-") and len(writes) <= int(sys.argv[3])
        if sys.argv[2] == "crash":
            # Only this disposable child exits. Leave the real committed lease
            # behind without running the delivery or scheduler finally blocks.
            assert room.ledger.claim_active(kwargs["claim"][0])
            os._exit(73)
        return write(room, kind, key, *args, **kwargs)

    watch.read_days = unexpected
    collab_agents.AgentChat._write = private_write
    fabric_refresh._dispatch = observe
    fabric_refresh.tick()
    assert outcomes == {"busy": [False], "idle": [], "run": [True]}[sys.argv[2]], outcomes
    assert len(writes) == int(sys.argv[3])


def _worker(tmp_path, now, *, expected="run", writes=0):
    # The ctx fixture generated the disposable key and the two local stores.
    # The child inherits no parent environment or scheduler.
    env = dict(HOME=str(tmp_path), TMPDIR=str(tmp_path), PYTHONNOUSERSITE="1",
               PYTHONPATH=str(Path(__file__).resolve().parents[2]), PRAMANYX_LOCAL_USER="reviewer",
               PRAMANYX_SKIP_DOTENV="1", PRAMANYX_DISABLE_SCHEDULERS="1", PRAMANYX_EMBED_BACKEND="disabled",
               PRAMANYX_STATE_DIR=str(tmp_path), PRAMANYX_SYSTEM_DB=str(tmp_path / "messages.db"),
               PRAMANYX_AUTOMATIONS_DB=str(tmp_path / "automation.db"),
               PRAMANYX_SECRET_KEY=os.environ["PRAMANYX_SECRET_KEY"])
    child = subprocess.run([sys.executable, "-B", "-c", """
import sys
def offline(event, args):
    if event in ("socket.connect", "socket.getaddrinfo", "socket.sendto", "socket.bind", "subprocess.Popen"):
        raise PermissionError("Isolated watch replay")
sys.addaudithook(offline)
from tests.unit.test_collab_watch_47 import _resume_in_fresh_process
_resume_in_fresh_process()
""", now.isoformat(), expected, str(writes)], cwd=tmp_path, env=env, timeout=30)
    assert child.returncode == (73 if expected == "crash" else 0)


def test_after_commit_timeout_retry_in_new_process(clock, monkeypatch, tmp_path):
    c = clock
    calls = _daily_series(c, monkeypatch)
    c.start()
    write = collab_agents.AgentChat._write
    sends = []

    def accepted_then_timeout(room, kind, key, *args, **kwargs):
        sends.append(key)
        write(room, kind, key, *args, **kwargs)
        raise TimeoutError("synthetic acknowledgement lost")

    monkeypatch.setattr(collab_agents.AgentChat, "_write", accepted_then_timeout)
    fabric_refresh.tick()
    failed = c.send()["status"]
    assert failed["attempts"] == 1 and failed["due"] == c.now.timestamp() + 5
    assert "delayed_day" not in failed
    assert len(c.alerts()) == len(sends) == 1
    c.now += timedelta(seconds=4)
    fabric_refresh.tick()
    assert c.attempts == [1]
    c.now += timedelta(seconds=1)
    _worker(tmp_path, c.now)
    after = c.send()
    assert after["status"]["enabled"] and after["status"]["attempts"] == 0
    assert after["status"]["succeeded"] == c.now.isoformat()
    key = c.room._prefix("mission_post") + sends[0]
    assert len(c.room.ledger.artifact_versions(key)) == len(c.alerts()) == 1
    assert not c.team().discussion()["posts"]
    assert after["timeline"][-1]["kind"] == "Retry completed"
    assert after["timeline"][-1]["attempt"] == 2
    monkeypatch.setattr(collab_agents.AgentChat, "_write", write)
    for _ in range(3):
        c.now += watch.DAY
        fabric_refresh.tick()
    assert calls == [0, 0, 1, 2, 3]
    _assert_one_incident(c, c.send())


def test_same_measurement_decimal_format_does_not_notify_twice(clock):
    c = clock
    c.start()
    fabric_refresh.tick()
    c.value = "120.00"
    c.send("check")
    fabric_refresh.tick()
    assert len(c.alerts()) == 1
    c.value = "120.01"
    c.send("check")
    fabric_refresh.tick()
    assert len(c.alerts()) == 2  # Changed evidence is still delivered.


def test_stop_and_start_keep_old_receipts_but_reset_incident(clock):
    c = clock
    first = c.start()["timeline"][-1]["incident"]
    fabric_refresh.tick()
    c.send("stop")
    c.value = "120.00"
    second = c.start()["timeline"][-1]["incident"]
    fabric_refresh.tick()
    assert len(c.alerts()) == 1
    assert second["id"] != first["id"] and second["transition"] == "opened"
    assert c.alerts()[0]["watch_incident"] == first["id"]
    c.value = 125
    c.send("check")
    fabric_refresh.tick()
    assert {p["watch_incident"] for p in c.alerts()} == {first["id"], second["id"]}


def test_start_does_not_flush_a_stopped_watch(clock):
    c = clock
    c.start()
    c.send("stop")
    c.value = 101
    second = c.start()
    fabric_refresh.tick()
    assert not c.alerts() and "incident" not in second["timeline"][-1]
    assert second["incident"] is None
    c.value = "120.00"
    latest = c.send("check")["timeline"][-1]
    fabric_refresh.tick()
    assert [post["watch_event"] for post in c.alerts()] == [latest["revision"]]


def test_delayed_check_then_repeated_breach_and_one_recovery(clock, monkeypatch):
    c = clock
    calls = _daily_series(c, monkeypatch, timeout=True)
    c.start()
    fabric_refresh.tick()
    c.now += watch.DAY
    fabric_refresh.tick()
    delayed = c.send()
    assert delayed["status"]["attempts"] == 1 and delayed["status"]["error"]
    assert delayed["status"]["delayed_day"] == "2026-12-21"
    assert delayed["revision"] == 1 and len(c.alerts()) == 1
    assert delayed["incident"] == dict(id=delayed["timeline"][0]["incident"]["id"], opened_revision=1,
                                        last_breach_revision=1, recovered_revision=None)
    c.now += timedelta(seconds=5)
    fabric_refresh.tick()
    repeated = c.send()
    assert "delayed_day" not in repeated["status"]
    assert repeated["incident"] == {**delayed["incident"], "last_breach_revision": 2}
    for _ in range(2):
        c.now += watch.DAY
        fabric_refresh.tick()
    final = c.send()
    assert calls == [0, 0, 1, 1, 2, 3]  # Preview, start, timeout, retry, recovery, healthy.
    assert c.attempts == [1, 1, 2, 1, 1]
    assert final["status"]["attempts"] == 0 and not final["status"]["error"]
    assert "delayed_day" not in final["status"]
    assert [e.get("attempt") for e in final["timeline"]] == [None, 2, 1, 1]
    _assert_one_incident(c, final)


def test_retry_exhaustion_stops_without_recovery(clock, monkeypatch):
    c = clock
    c.start()
    fabric_refresh.tick()
    c.now += watch.DAY
    reads = []

    def timeout(*args):
        reads.append(c.now)
        raise TimeoutError("synthetic source")

    monkeypatch.setattr(trading, "read", timeout)
    start = c.now
    for seconds in (0, 4, 5, 14, 15, 60):
        c.now = start + timedelta(seconds=seconds)
        fabric_refresh.tick()
    assert reads == [start + timedelta(seconds=s) for s in (0, 5, 15)]
    assert c.attempts == [1, 1, 2, 3]
    state = c.send()
    assert not state["status"]["enabled"] and state["status"]["due"] is None
    assert state["status"]["attempts"] == 3 and state["status"]["error"]
    assert state["revision"] == len(c.alerts()) == 1
    assert state["timeline"][0]["incident"]["transition"] == "opened"
    assert state["incident"]["recovered_revision"] is None
    assert "delayed_day" not in state["status"]


def test_read_only_team_evidence_stays_in_its_original_thread(clock, monkeypatch):
    c = clock
    _daily_series(c, monkeypatch, timeout=True)
    team = c.team()
    source = team._write("mission_post", "synthetic47", dict(
        sender=team.who, channel="General", text="Review", shared=dict(snapshot=dict(monitor=c.meta))),
        team.subject)
    c.thread.update(team=True, source=source, audience=team.audience)
    c.start()
    fabric_refresh.tick()
    c.now += watch.DAY
    fabric_refresh.tick()
    owner = c.send()
    assert owner["status"]["delayed_day"] == "2026-12-21"
    c.person = "reader"
    c.thread.update(audience=c.team().audience)
    reader = c.send()
    assert not reader["mine"] and owner["mine"]
    assert reader["owner"] == owner["owner"]
    assert reader["incident"] == owner["incident"] and reader["status"] == owner["status"]
    assert reader["timeline"] == owner["timeline"]
    with pytest.raises(HTTPException) as denied:
        c.send("check")
    assert denied.value.status_code == 403
    with pytest.raises(HTTPException):
        c.send(team=False)
    assert c.send()["revision"] == 1
    assert not c.alerts()


def test_unknown_change_and_human_decision_do_not_close_incident(clock, monkeypatch):
    c = clock
    opened = c.start()["timeline"][0]["incident"]
    propose(c)
    c.send("approve")
    with monkeypatch.context() as patch:
        def zero_base(conn, schema, name, window, filters, group, daily):
            return dict(rows=[[window[0], 0], [window[0] + watch.DAY, 100]], notes=[])

        patch.setattr(trading, "read", zero_base)
        unknown = c.send("check")["timeline"][-1]
        assert unknown["reading"]["change"] is None and "incident" not in unknown
        assert c.send()["incident"]["last_breach_revision"] == 1
    c.value = 101
    recovery = c.send("check")
    assert recovery["timeline"][-1]["incident"] == {**opened, "transition": "recovered"}
    assert recovery["stage"] == "Approved"
    assert recovery["incident"]["recovered_revision"] == recovery["revision"]
    assert "incident" not in c.send("check")["timeline"][-1]
    c.value = 130
    reopened = c.send("check")["timeline"][-1]["incident"]
    assert reopened["transition"] == "opened" and reopened["id"] != opened["id"]
    assert c.send()["incident"] == dict(id=reopened["id"], opened_revision=reopened["opened_revision"],
                                         last_breach_revision=reopened["opened_revision"], recovered_revision=None)
    assert c.send("close")["stage"] == "Closed"
    assert c.send("check")["timeline"][-1]["incident"] == {**reopened, "transition": "continued"}


def test_quiet_retry_does_not_report_success_or_lose_backoff(clock, monkeypatch):
    c = clock
    c.now = c.now.replace(hour=11, minute=59, second=58)
    c.start({**RULE, "quiet_from": 12, "quiet_until": 13})
    write = collab_agents.AgentChat._write
    sends = []

    def timeout_once(room, kind, key, *args, **kwargs):
        sends.append(key)
        if len(sends) == 1:
            raise TimeoutError("synthetic pre-commit failure")
        return write(room, kind, key, *args, **kwargs)

    monkeypatch.setattr(collab_agents.AgentChat, "_write", timeout_once)
    fabric_refresh.tick()
    c.now += timedelta(seconds=5)
    fabric_refresh.tick()
    quiet = c.send()["status"]
    assert len(sends) == 1
    assert not c.alerts() and quiet["due"] == c.now.replace(hour=13, second=0).timestamp()
    assert quiet["succeeded"] is None and quiet["attempts"] == 1 and quiet["error"]
    c.now = c.now.replace(hour=13, second=0)
    fabric_refresh.tick()
    assert len(sends) == 2 and sends[0] == sends[1]
    assert c.send()["timeline"][-1]["attempt"] == 2
    assert len(c.alerts()) == 1 and c.send()["status"]["attempts"] == 0


def test_overlapping_worker_and_overnight_retry_after_restart(clock, monkeypatch, tmp_path):
    c = clock
    c.now = c.now.replace(hour=21, minute=59, second=58)
    c.start({**RULE, "quiet_from": 22, "quiet_until": 6})
    writes = []

    def interrupted(room, kind, key, *args, **kwargs):
        # The reservation is due again, but the first process still owns the watch.
        _worker(tmp_path, c.now + timedelta(seconds=5), expected="busy")
        writes.append(key)
        raise TimeoutError("synthetic pre-commit failure")

    monkeypatch.setattr(collab_agents.AgentChat, "_write", interrupted)
    fabric_refresh.tick()
    failed = c.send()["status"]
    assert len(writes) == 1 and failed["attempts"] == 1 and failed["error"]
    c.now += timedelta(seconds=5)
    _worker(tmp_path, c.now)
    end = (c.now + watch.DAY).replace(hour=6, second=0)
    assert c.send()["status"] == {**failed, "due": end.timestamp()}
    c.now = end - timedelta(seconds=1)
    c.send("check")  # Manual evidence is allowed during quiet hours.
    fabric_refresh.tick()
    assert not c.alerts() and c.send()["status"]["due"] == end.timestamp()
    c.now = end
    _worker(tmp_path, c.now, writes=2)
    _worker(tmp_path, c.now, expected="idle")
    done = c.send()
    assert done["status"]["succeeded"] == end.isoformat() and done["status"]["attempts"] == 0
    assert done["timeline"][-1]["kind"] == "Retry completed" and done["timeline"][-1]["attempt"] == 2
    assert sorted(p["watch_event"] for p in c.alerts()) == [1, 2]
    assert len(c.room.ledger.artifact_versions(c.room._prefix("mission_post") + writes[0])) == 1
    assert len(c.reads) == 3 and not c.team().discussion()["posts"]


@pytest.mark.parametrize("quiet", [False, True])
def test_dead_worker_lease_cannot_exhaust_retry_budget(clock, monkeypatch, tmp_path, quiet):
    from pramanyx.kernel import ledger

    c = clock
    c.now = c.now.replace(hour=11, minute=59, second=40)
    c.start({**RULE, "quiet_from": 12, "quiet_until": 13} if quiet else RULE)
    monkeypatch.setattr(ledger, "datetime", SimpleNamespace(now=lambda _: c.now))
    _worker(tmp_path, c.now, expected="crash", writes=1)
    failed = c.send()["status"]
    assert failed["attempts"] == 1 and failed["due"] == c.now.timestamp() + 5
    for seconds in (5, 10):
        c.now += timedelta(seconds=seconds)
        fabric_refresh.tick()
    waiting = c.send()["status"]
    assert waiting["enabled"] and not c.alerts() and waiting["succeeded"] is None
    expected = c.now.replace(hour=13, minute=0, second=0) if quiet else c.now + timedelta(seconds=21)
    assert waiting["attempts"] == 1 and waiting["due"] == expected.timestamp()
    c.now = expected - timedelta(seconds=1)
    fabric_refresh.tick()
    assert not c.alerts() and c.send()["status"] == waiting
    c.now = datetime.fromtimestamp(waiting["due"], tz=watch.UTC)
    fabric_refresh.tick()
    done = c.send()
    assert done["status"]["succeeded"] == c.now.isoformat() and done["status"]["attempts"] == 0
    assert done["timeline"][-1]["kind"] == "Retry completed" and done["timeline"][-1]["attempt"] == 2
    assert len(c.alerts()) == 1 and len(c.reads) == 2
    assert not c.team().discussion()["posts"]


def test_quiet_starts_between_outbox_items(clock, monkeypatch):
    c = clock
    c.now = c.now.replace(hour=11, minute=59, second=59)
    c.start({**RULE, "quiet_from": 12, "quiet_until": 13})
    c.value = 130
    c.send("check")
    write = collab_agents.AgentChat._write
    sent = []

    def crossing(*args, **kwargs):
        sent.append(c.now.hour)
        result = write(*args, **kwargs)
        c.now += timedelta(seconds=1)
        return result

    monkeypatch.setattr(collab_agents.AgentChat, "_write", crossing)
    fabric_refresh.tick()
    assert sent == [11]
    quiet = c.send()["status"]
    assert quiet["attempts"] == 0 and quiet["succeeded"] is None
    c.now = c.now.replace(hour=13)
    assert quiet["due"] == c.now.timestamp()
    fabric_refresh.tick()
    assert sent == [11, 13] and sorted(p["watch_event"] for p in c.alerts()) == [1, 2]


def test_retry_read_finishes_in_quiet_hours_before_restart(clock, monkeypatch, tmp_path):
    c = clock
    c.now = c.now.replace(hour=11, minute=59, second=54)
    c.start({**RULE, "quiet_from": 12, "quiet_until": 13})
    fabric_refresh.tick()
    c.now += watch.DAY
    read = trading.read
    reads = []

    def crossing(*args, **kwargs):
        reads.append(c.now)
        if len(reads) == 1:
            raise TimeoutError("synthetic source")
        c.now += timedelta(seconds=1)
        return read(*args, **kwargs)

    monkeypatch.setattr(trading, "read", crossing)
    fabric_refresh.tick()
    failed = c.send()["status"]
    assert failed["attempts"] == 1 and failed["delayed_day"] == "2026-12-21"
    c.now += timedelta(seconds=5)
    fabric_refresh.tick()
    quiet = c.send()
    assert len(reads) == 2 and len(c.alerts()) == 1
    assert quiet["timeline"][-1]["kind"] == "Checked" and quiet["timeline"][-1]["attempt"] == 2
    assert quiet["status"]["succeeded"] == failed["succeeded"]
    assert quiet["status"]["attempts"] == 1 and quiet["status"]["error"] == failed["error"]
    assert "delayed_day" not in quiet["status"]
    c.now = c.now.replace(hour=13)
    assert quiet["status"]["due"] == c.now.timestamp()
    _worker(tmp_path, c.now, writes=1)
    done = c.send()
    assert done["status"]["succeeded"] == c.now.isoformat() and not done["status"]["error"]
    assert done["timeline"][-1]["kind"] == "Retry completed" and done["timeline"][-1]["attempt"] == 2
    assert sorted(p["watch_event"] for p in c.alerts()) == [1, 2]


def test_quiet_starts_between_delivery_daily_read_and_due_review(clock, monkeypatch):
    c = clock
    c.now = c.now.replace(hour=11, minute=59, second=59)
    c.start({**RULE, "quiet_from": 12, "quiet_until": 13})
    propose(c)
    c.send("approve")
    c.now += watch.DAY  # The original notification and both checks are due.
    write = collab_agents.AgentChat._write

    def slow_delivery(*args, **kwargs):
        result = write(*args, **kwargs)
        c.now += timedelta(seconds=1)
        return result

    monkeypatch.setattr(collab_agents.AgentChat, "_write", slow_delivery)
    fabric_refresh.tick()
    assert len(c.alerts()) == 1 and len(c.reads) == 2
    assert c.send()["status"]["due"] == c.now.replace(hour=13).timestamp()
    monkeypatch.setattr(collab_agents.AgentChat, "_write", write)
    c.now = (c.now + watch.DAY).replace(hour=11, minute=59, second=59)
    read = trading.read

    def slow_read(*args, **kwargs):
        c.now += timedelta(seconds=1)
        return read(*args, **kwargs)

    monkeypatch.setattr(trading, "read", slow_read)
    fabric_refresh.tick()
    assert len(c.alerts()) == 1 and len(c.reads) == 3
    assert c.send()["timeline"][-1]["kind"] == "Checked"
    assert c.send()["stage"] == "Approved"
    c.now = c.now.replace(hour=13)
    fabric_refresh.tick()
    assert len(c.reads) == 4 and len(c.alerts()) == 3
    assert [e["kind"] for e in c.send()["timeline"]][-2:] == ["Checked", "Measured"]
    assert not c.team().discussion()["posts"]
