"""Read-only monitored changes, human approval and durable follow-ups."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException, Request, Response
from pydantic import ValidationError

from pramanyx.custom_agents import context, store
from pramanyx.kernel.ledger import Ledger
from pramanyx.org.context import reset_actor, set_actor, using_org
from pramanyx.pipeline import fabric, fabric_refresh
from pramanyx.record import collab_agents as agents
from pramanyx.record import collab_watch as watch
from pramanyx.record.mission_review import TeamChannels
from pramanyx.routers import fabric as api
from pramanyx.routers import record
from pramanyx.slackbots import trading
from pramanyx.workspace.context import workspace_scope

RULE = dict(metric="revenue", direction="rise", percent=10)


@pytest.fixture
def ctx(monkeypatch, tmp_path):
    monkeypatch.setenv("PRAMANYX_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(Ledger, "default", staticmethod(lambda: Ledger(tmp_path / "messages.db")))
    monkeypatch.setenv("PRAMANYX_SECRET_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("PRAMANYX_LOCAL_USER", "reviewer")
    monkeypatch.delenv("PRAMANYX_REQUIRE_IDENTITY", raising=False)
    monkeypatch.setattr(fabric_refresh, "available", lambda: True)
    monkeypatch.setattr(api, "allowed_tools", lambda *_: {"catalog"})
    monkeypatch.setattr(api, "result_cache_tenancy", lambda: "policy")
    agent = dict(id="agent", name="Analyst", bound=True, revision=1)
    monkeypatch.setattr(agents, "directory", lambda conn: [agent])
    obj = SimpleNamespace(enabled=True, connection_id="c", schema_scope="s", config_rev=1)
    monkeypatch.setattr(store, "get_agent", lambda _: obj)
    monkeypatch.setattr(context, "activate_agent", lambda a: a)
    monkeypatch.setattr(context, "release_agent", lambda _: None)
    metric = dict(version=1, digest="abc")
    monkeypatch.setattr(trading, "definitions", lambda *_: {"revenue": metric})
    state = SimpleNamespace(reads=[], value=120, now=datetime(2026, 12, 21, 12, tzinfo=timezone.utc),
                            agent=agent, metric=metric, person="reviewer")
    monkeypatch.setattr(watch, "datetime", SimpleNamespace(now=lambda _: state.now))

    def read(conn, schema, name, window, filters, group, daily):
        assert (conn, schema, name, filters, group, daily) == ("c", "s", "revenue", {"country":"UK"}, [], True)
        state.reads.append(window)
        rows = [[window[1] - watch.DAY, state.value]]
        if window[1] - window[0] == 2 * watch.DAY:
            rows.insert(0, [window[0], 100])
        return dict(rows=rows, notes=[])

    monkeypatch.setattr(trading, "read", read)
    actor = set_actor("reviewer")
    try:
        with using_org("business"), workspace_scope("team"):
            def team():
                return TeamChannels("c", ("business", "team", "local:" + state.person, "policy"), lambda _: True)

            monkeypatch.setattr(record, "channel_session", lambda *args: (None, None, team()))
            room = agents.AgentChat(team(), agent)
            state.room = room
            state.team = team
            root = room._write("mission_post", uuid4().hex, dict(sender=room.who, channel="General",
                               text="Weekly", slack_root=True, ask_connection="c"), room.subject)
            meta = dict(source="Slack briefing", connection="c", schema="s", filters={"country":"UK"},
                        versions={"Revenue":1}, revenue_digest="abc", agent="agent")
            state.meta = meta
            source = room._write("mission_post", uuid4().hex, dict(sender="agent:Analyst", agent="agent",
                                 channel="General", text="Revenue", reply_to=root, answer_to=root, origin=meta),
                                 room.subject)
            state.thread = dict(agent="agent", source=source, audience=room.audience)
            request = Request({"type":"http", "headers":[]})

            def send(action="open", **kw):
                revision = kw.pop("revision", 0 if action == "open" else send()["revision"])
                body = watch.WatchChange(**{**state.thread, **kw}, action=action, revision=revision)
                return watch.operate("c", body, request, Response())

            def start(rule=RULE):
                preview = send("preview", rule=rule)
                return send("start", rule=rule, preview=preview["preview"])

            def tick():
                with fabric.journal() as db:
                    db.execute("UPDATE fabric_refresh SET due=0 WHERE token=? AND due IS NOT NULL", (watch.TOKEN,))
                fabric_refresh.tick()

            state.send, state.start, state.tick = send, start, tick
            state.alerts = lambda: [p for p in room.discussion()["posts"] if p.get("watch_event")]
            yield state
    finally:
        reset_actor(actor)


def propose(ctx):
    return ctx.send("propose", proposal=dict(decision="Review spend", due="2026-12-21", goal="at least", target=130))


def test_restart_replay_and_due_outcome(ctx):
    assert ctx.start()["revision"] == 1
    ctx.tick()
    assert ctx.send()["status"]["enabled"]
    assert len(ctx.alerts()) == 1 and "+20.00%" in ctx.alerts()[0]["text"]
    ctx.send("check")
    ctx.tick()
    assert len(ctx.alerts()) == 1
    assert propose(ctx)["stage"] == "Proposed"
    with pytest.raises(HTTPException):
        ctx.send("review")
    assert ctx.send("approve")["stage"] == "Approved"
    with pytest.raises(HTTPException):
        ctx.send("approve")
    assert ctx.send("review")["timeline"][-1]["met"] is None
    ctx.now += timedelta(days=1)
    ctx.value = 129
    ctx.tick()
    state = ctx.send()
    assert state["stage"] == "Measured" and state["timeline"][-1]["met"] is False
    assert state["timeline"][-1]["reading"]["days"] == ["2026-12-21"]
    ctx.tick()
    assert len(ctx.alerts()) == 3
    assert not ctx.send("stop")["status"]["enabled"]
    ctx.tick()
    assert len(ctx.alerts()) == 3 and not ctx.team().discussion()["posts"]


def test_quiet_hours_revalidation_and_revocation(ctx):
    ctx.start({**RULE, "quiet_from": 11, "quiet_until": 13})
    ctx.tick()
    assert not ctx.alerts()
    ctx.now += timedelta(hours=1)
    ctx.tick()
    assert len(ctx.alerts()) == 1
    ctx.agent["revision"] += 1
    ctx.tick()
    assert not ctx.send()["status"]["enabled"]
    assert len(ctx.reads) == 2


def test_preview_rechecked_and_authority_scoped(ctx):
    preview = ctx.send("preview", rule=RULE)
    ctx.value = 222
    with pytest.raises(HTTPException):
        ctx.send("start", rule=RULE, preview=preview["preview"])
    assert ctx.send()["timeline"] == []
    ctx.start()
    with pytest.raises(HTTPException):
        ctx.send("stop", revision=0)
    with pytest.raises(HTTPException):
        ctx.send("open", team=True)
    ctx.person = "other"
    with pytest.raises(HTTPException):
        ctx.send()
    ctx.person = "reviewer"
    ctx.metric["digest"] = "revised"
    with pytest.raises(HTTPException):
        ctx.send("check")


def test_team_watch_explicit_and_only_owner_can_approve(ctx):
    team = ctx.team()
    source = team._write("mission_post", uuid4().hex, dict(sender=team.who, channel="General", text="Review",
                         shared=dict(snapshot=dict(monitor=ctx.meta))), team.subject)
    ctx.thread.update(team=True, source=source, audience=team.audience)
    ctx.start()
    ctx.tick()
    assert not ctx.alerts()
    assert team.discussion()["posts"][-1]["reply_to"] == source
    propose(ctx)
    ctx.person = "reader"
    ctx.thread.update(audience=ctx.team().audience)
    assert not ctx.send()["mine"]
    with pytest.raises(HTTPException) as exc:
        ctx.send("approve")
    assert exc.value.status_code == 403


def test_overnight_zero_baseline_and_threshold():
    rule = watch.Rule(**{**RULE, "direction":"fall"}, quiet_from=22, quiet_until=6)
    for hour in (22, 23, 0, 5, 6, 7):
        now = datetime(2026, 12, 21, hour, tzinfo=timezone.utc)
        assert watch.resume_at(rule, now) == now + timedelta(hours=(6-hour)%24 if hour != 7 else 0)
    assert not watch.evaluate(rule, dict(values=["0", "9"]))["crossed"]
    assert watch.evaluate(rule, dict(values=["100", "90"]))["crossed"]
    with pytest.raises(ValidationError):
        watch.Rule(**RULE, quiet_from=22, quiet_until=22)



def test_manual_followup_and_close_without_claiming_success(ctx):
    ctx.start()
    propose(ctx)
    ctx.send("approve")
    assert ctx.send("review")["stage"] == "Approved"
    ctx.send("stop")
    assert ctx.send("close")["stage"] == "Closed"
    with pytest.raises(HTTPException):
        ctx.send("review")
    assert not ctx.alerts()
    assert ctx.start()["status"]["enabled"]


def test_committed_reading_survives_interrupted_delivery(ctx, monkeypatch):
    ctx.start()
    ctx.tick()
    ctx.now += watch.DAY
    original = watch.deliver

    def interrupted(room, root, events):
        if len(events) > 1:
            raise TimeoutError
        original(room, root, events)

    monkeypatch.setattr(watch, "deliver", interrupted)
    ctx.tick()
    assert len(ctx.alerts()) == 1
    assert ctx.send()["status"]["attempts"] == 1
    monkeypatch.setattr(watch, "deliver", original)
    ctx.tick()
    ctx.tick()
    assert len(ctx.alerts()) == 2 and len(ctx.reads) == 3


def test_changed_scope_or_definition_blocks_new_read(ctx):
    ctx.start()
    ctx.person = "someone-else"
    ctx.tick()
    ctx.person = "reviewer"
    assert not ctx.send()["status"]["enabled"] and not ctx.alerts()


def test_no_invented_value_on_an_incomplete_day(ctx, monkeypatch):
    monkeypatch.setattr(trading, "read", lambda *_: dict(rows=[["2026-12-20", 88]], notes=[]))
    with pytest.raises(HTTPException, match="Missing a complete daily reading"):
        ctx.start()
    assert not ctx.send()["timeline"]

