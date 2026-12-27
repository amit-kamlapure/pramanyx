"""Scheduled outward effects, local state and in-memory HTTP receivers only."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
from cryptography.fernet import Fernet

from pramanyx.actions import grants
from pramanyx.automations import engine, store as chains
from pramanyx.automations.models import Automation, Condition, Effect
from pramanyx.briefing import delivery, store
from pramanyx.briefing.models import BriefSubscription
from pramanyx.dashboards import delivery_access as dashboards, subscribe
from pramanyx.govern import departure, departure_store, outbound
from pramanyx.kernel.ledger import Ledger
from pramanyx.monitors import alert_summary, notify, store as monitors
from pramanyx.monitors.models import Monitor, MonitorAlert
from pramanyx.notifications import store as targets
from pramanyx.notifications.models import ActionTrigger
from pramanyx.obs import agent_alert_runner as agents, agent_alert_store as rules
from pramanyx.obs.agent_alerts import AgentAlertEvent, AgentAlertRule
from pramanyx.org.context import current_org_id
from pramanyx.slackbots import store as bots
from pramanyx.slackbots.models import SlackBot
from pramanyx.util.time import now_iso_z


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.setenv("PRAMANYX_SECRET_KEY", Fernet.generate_key().decode())
    return _receiver(tmp_path, monkeypatch, initial=True)


def _receiver(tmp_path, monkeypatch, *, initial):
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "0")
    monkeypatch.setenv("PRAMANYX_LOCAL_USER", "operator")
    monkeypatch.setenv("PRAMANYX_DEPARTURES_DB", str(tmp_path / "departures.db"))
    monkeypatch.setattr(store, "_PATH", tmp_path / "subscriptions.json")
    ledger = Ledger(tmp_path / "ledger.db")
    monkeypatch.setattr(Ledger, "default", staticmethod(lambda: ledger))
    monkeypatch.setattr(grants, "_DB_PATH", tmp_path / "grants.db")
    for module, name in [(chains, "chains"), (monitors, "monitors"), (rules, "rules")]:
        monkeypatch.setattr(module, "_DB_PATH", tmp_path / f"{name}.db")
        module._init_schema()
    url = "https://receiver.invalid/synthetic"
    if initial:
        targets.save_trigger(ActionTrigger("hook", "Receiver", "webhook", url))
        bots.save_bot(SlackBot(id="bot", name="Fixture", team_id="East", bot_token="synthetic"))
    target = targets.get_trigger("hook")
    state = SimpleNamespace(target=target, attempts=[], calls=[], revoke=None, interrupt="", version=4)

    def receive(where, **kwargs):
        assert where == url and kwargs["allow_redirects"] is False
        state.attempts.append(kwargs["json"])
        if state.revoke:
            change, state.revoke = state.revoke, None
            change()
            return SimpleNamespace(status_code=429, text="busy", headers={"Retry-After": "0.01"}, ok=False)
        return SimpleNamespace(status_code=200, text="accepted", ok=True)

    def slack(req, **kwargs):
        state.calls.append(req.full_url.rsplit("/", 1)[-1])
        if state.calls[-1] == "files.getUploadURLExternal":
            return BytesIO(b'{"ok":true,"file_id":"F","upload_url":"https://receiver.invalid/bytes"}')
        return BytesIO(b'{"ok":true,"channel":"C1","ts":"1"}')

    original = outbound.external_call

    @contextmanager
    def after_claim(service, operation, **kwargs):
        with original(service, operation, **kwargs) as span:
            if operation == state.interrupt:
                change, state.revoke = state.revoke, None
                change()
            yield span

    monkeypatch.setattr(notify, "_open_inquiry_for_alert", lambda *_: None)
    monkeypatch.setattr(outbound, "external_call", after_claim)
    monkeypatch.setattr("pramanyx.util.url_guard.is_safe_webhook_url", lambda where: where == url)
    monkeypatch.setattr(requests, "post", receive)
    monkeypatch.setattr("urllib.request.urlopen", slack)
    monkeypatch.setattr(alert_summary, "build_alert_summary", lambda **kw:
                        alert_summary.AlertSummary(**kw, generated_at=now_iso_z()))

    def capture(sub, *, preview=False):
        return dashboards.Access(current_org_id(), "owner", "operator", "operator", sub.channel or sub.trigger_id,
                                 sub.conn_id, "", state.version, False, ()), {}

    monkeypatch.setattr(dashboards, "capture", capture)
    monkeypatch.setattr(subscribe, "build_departure", lambda sub: dict(
        access=capture(sub)[0], summary="Orders", markdown="Daily orders report", held_lines=[],
        file=(b"synthetic", "orders.pdf", "application/pdf"), measurement=departure.Measurement("fixture")))
    return state


def schedule(content="dashboard", *, bot=False):
    destination = {"bot_id": "bot", "channel": "C1"} if bot else {"trigger_id": "hook"}
    return store.save_subscription(BriefSubscription(
        conn_id="fixture", name="Orders", content=content,
        dashboard="orders" if content == "dashboard" else "", **destination))


def held_receipt():
    row, = departure_store.list_departures()
    assert row["state"] == "held" and row["delivery"] == "not_delivered", row
    assert row["reasons"] and not row["text_preview"] and "receiver.invalid" not in str(row)


def test_signed_summary_honors_workspace_withdrawal_on_retry(lab, monkeypatch, tmp_path):
    from pramanyx.db import registry
    from pramanyx.metastore import store as catalog
    from pramanyx.workspace import store as spaces
    from pramanyx.workspace.context import workspace_scope

    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    monkeypatch.setattr(registry, "REGISTRY_DB", tmp_path / "registry.db")
    monkeypatch.setattr(spaces, "_DB_PATH", tmp_path / "workspaces.db")
    monkeypatch.setattr(catalog, "_DB_PATH", tmp_path / "metastore.db")
    conn = registry.add_connection("Fixture", "duckdb", str(tmp_path / "source.duckdb"))
    who = "user:summary@example.invalid"
    catalog.add_grant(who, "workspace:default", "catalog_read")
    with workspace_scope("default"):
        sub = store.save_subscription(BriefSubscription(
            conn_id=conn, name="Summary", reader=who, content="alert_summary", trigger_id="hook"))
    assert sub.workspace_id == "default"
    lab.revoke = lambda: catalog.revoke_grant(who, "workspace:default", "catalog_read")
    result = delivery.deliver_subscription(sub, delivery_key="summary")
    assert result["status"] == "held" and "workspace" in result["error"], result
    assert len(lab.attempts) == 1 and result["markdown"] is None
    held_receipt()


@pytest.mark.parametrize("content", ["dashboard", "alert_summary"])
@pytest.mark.parametrize("change", ["pause", "delete", "retarget", "job"])
def test_trigger_retry_after_withdrawal(lab, monkeypatch, content, change):
    sub = schedule(content)

    def withdraw():
        if change == "pause":
            store.save_subscription(sub.model_copy(update={"enabled": False}))
        elif change == "delete":
            store.delete_subscription(sub.id)
        elif change == "retarget":
            lab.target.url = "https://different.invalid/secret"
            targets.save_trigger(lab.target)
        else:
            monkeypatch.setattr(departure, "_authority", lambda _: SimpleNamespace(outcome=departure.HOLDS))

    lab.revoke = withdraw
    result = delivery.deliver_subscription(sub, delivery_key="weekly")
    assert len(lab.attempts) == 1 and result["status"] == "held", result
    assert result["markdown"] is None and "send" not in result.get("access", {})
    held_receipt()
    saved = store.get_subscription(sub.id)
    if change == "delete":
        assert saved is None
    elif change == "pause":
        assert not saved.enabled
        saved.enabled = True
        retry = delivery.deliver_subscription(store.save_subscription(saved), delivery_key="weekly")
        assert retry["status"] == "ok" and len(lab.attempts) == 2
        assert store.get_subscription(sub.id).delivered == 1


@pytest.mark.parametrize(("operation", "completed"), [
    ("chat.postMessage", []),
    ("files.getUploadURLExternal", ["chat.postMessage"]),
    ("files.upload.bytes", ["chat.postMessage", "files.getUploadURLExternal"]),
    ("files.completeUploadExternal", ["chat.postMessage", "files.getUploadURLExternal", "bytes"]),
])
def test_dashboard_slack_rechecks_before_each_hop(lab, operation, completed):
    sub = schedule(bot=True)
    lab.interrupt = operation
    lab.revoke = lambda: setattr(lab, "version", 5)
    result = delivery.deliver_subscription(sub, delivery_key="file")
    assert lab.calls == completed and lab.revoke is None, result
    if not completed:
        assert result["status"] == "held" and "send" not in result["access"]
        held_receipt()
    else:
        assert result["status"] == "timeout" and result["partial"]
        assert departure_store.get_departure(result["departure_id"])["delivery"] == "uncertain"
        retry = delivery.deliver_subscription(store.get_subscription(sub.id), delivery_key="file")
        assert retry["duplicate"] and retry["status"] == "timeout" and lab.calls == completed


def test_dashboard_slack_posts_the_message_and_file_once(lab):
    sub = schedule(bot=True)
    first = delivery.deliver_subscription(sub, delivery_key="file")
    replay = delivery.deliver_subscription(store.get_subscription(sub.id), delivery_key="file")
    assert first["status"] == replay["status"] == "ok" and replay["duplicate"], first
    assert lab.calls == ["chat.postMessage", "files.getUploadURLExternal", "bytes", "files.completeUploadExternal"]
    saved = store.get_subscription(sub.id)
    assert saved.delivered == 1 and saved.last_delivery["send"]["published_version"] == 4


@pytest.mark.parametrize("change", ["disabled", "rebound", "unavailable"])
def test_bot_must_still_be_current_after_claim(lab, monkeypatch, change):
    sub = schedule(bot=True)
    lab.interrupt = "chat.postMessage"

    def change_bot():
        if change == "unavailable":
            cached = bots.get_bot_decrypted("bot")
            monkeypatch.setattr(bots, "get_bot_decrypted", lambda _: cached)

            def unavailable():
                raise RuntimeError("unavailable")

            monkeypatch.setattr(bots._STORE, "_ledger", unavailable)
        else:
            bot = bots.get_bot_decrypted("bot")
            bots.save_bot(bot.model_copy(update={"enabled": False} if change == "disabled" else {"team_id": "West"}))

    lab.revoke = change_bot
    result = delivery.deliver_subscription(sub, delivery_key="file")
    assert result["status"] == "held" and not lab.calls and lab.revoke is None
    held_receipt()


@pytest.mark.parametrize("change", ["trigger_unavailable", "schedule_unavailable", "source_removed"])
def test_summary_cannot_retry_from_stale_records(lab, monkeypatch, change):
    sub = schedule("alert_summary")

    def unavailable(*args):
        raise RuntimeError("unavailable")

    def withdraw():
        if change == "trigger_unavailable":
            monkeypatch.setattr(targets, "get_trigger", lambda _: lab.target)
            monkeypatch.setattr(targets._triggers, "_ledger", unavailable)
        elif change == "schedule_unavailable":
            monkeypatch.setattr(store, "_store", lambda: SimpleNamespace(_ledger=unavailable))
        else:
            monkeypatch.setattr("pramanyx.metastore.sync.visible_ids", lambda: set())

    lab.revoke = withdraw
    result = delivery.deliver_subscription(sub, delivery_key="summary")
    assert result["status"] == "held" and len(lab.attempts) == 1, result
    held_receipt()


def test_monitor_pause_after_slack_webhook_preserves_the_alert(lab):
    lab.target.type = "slack"
    targets.save_trigger(lab.target)
    monitor = monitors.upsert_monitor(Monitor(conn_id="fixture", name="Orders", custom_sql="SELECT 1",
                                             notification_channel="hook"))
    alert = MonitorAlert(monitor_id=monitor.id, monitor_name=monitor.name, conn_id=monitor.conn_id,
                         current_value=12, threshold=10, message="Limit crossed", triggered_at=now_iso_z())
    lab.revoke = lambda: monitors.set_monitor_enabled(monitor.id, False)
    monitors.append_alert(alert, monitor=monitor)
    assert len(lab.attempts) == 1 and "attachments" in lab.attempts[0]
    assert monitors.get_alerts()[0].id == alert.id
    held_receipt()


def test_paused_monitor_keeps_its_manual_drill_but_blocks_a_scheduled_send(lab, tmp_path, monkeypatch):
    from datetime import date
    from pramanyx.monitors import drill

    monkeypatch.setattr(drill, "_path", lambda: tmp_path / "drills.json")
    monitor = monitors.upsert_monitor(Monitor(
        conn_id="fixture", name="Orders anomaly", alert_on="anomaly", enabled=False, sigma_threshold=3,
        custom_sql="SELECT day, n FROM daily_orders", notification_channel="hook"))
    result = drill.drill_monitor(monitor, deliver=True, today=date(2026, 9, 23), settle_days=1)
    assert result.delivered and len(lab.attempts) == 1, result
    assert drill.DRILL_PREFIX in lab.attempts[0]["context"]["message"]
    alert = MonitorAlert(monitor_id=monitor.id, monitor_name=monitor.name, conn_id=monitor.conn_id,
                         current_value=12, threshold=10, message="Limit crossed", triggered_at=now_iso_z())
    monitors.append_alert(alert, monitor=monitor)
    assert len(lab.attempts) == 1 and len(departure_store.list_departures(state="held")) == 1


def test_agent_rule_rechecked_after_debounce_and_before_retry(lab):
    rule = rules.upsert_rule(AgentAlertRule(name="Failures", metric="failed_runs", threshold=3, channel="hook"))
    event = rules.append_event(AgentAlertEvent(rule_id=rule.id, metric=rule.metric, fired_at=now_iso_z(),
                                               value=4, threshold=3, population=12, reason="Limit crossed"))
    rules.mark_notified(rule.id, event.fired_at)
    lab.revoke = lambda: rules.set_rule_enabled(rule.id, False)
    ok, detail = agents.deliver(event, rule)
    assert not ok and "held" in detail and len(lab.attempts) == 1, detail
    assert rules.list_events()[0].id == event.id
    held_receipt()


def test_signed_alert_job_loses_export_permission_during_backoff(lab, monkeypatch, tmp_path):
    from pramanyx.kernel.jobs import JobKernel
    from pramanyx.org import context
    from pramanyx.rbac import store as roles

    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    monkeypatch.setenv("PRAMANYX_RBAC_AUTO_BOOTSTRAP", "0")
    monkeypatch.setattr(roles, "_DB_PATH", tmp_path / "roles.db")
    org, operator = "alerts-fixture", "sender@example.invalid"
    roles.assign_role(org, operator, "analyst")
    rule = rules.upsert_rule(AgentAlertRule(name="Failures", metric="failed_runs", threshold=3, channel="hook"),
                             org_id=org)
    event = rules.append_event(AgentAlertEvent(rule_id=rule.id, org_id=org, metric=rule.metric,
                                               fired_at=now_iso_z(), value=4, threshold=3, population=12,
                                               reason="Limit crossed"))
    lab.revoke = lambda: roles.revoke_role(org, operator, "analyst")

    async def run():
        kernel = JobKernel(Ledger.default())
        results = []

        async def send():
            results.append(agents.deliver(event, rule))

        token = context.set_user_id(operator)
        try:
            with context.using_org(org):
                job = await kernel.submit("automation", send)
                await asyncio.wait_for(kernel._tasks[job], timeout=10)
        finally:
            context.reset_user_id(token)
        return results[0]

    ok, detail = asyncio.run(run())
    assert not ok and "job" in detail and len(lab.attempts) == 1, detail
    assert not departure_store.list_departures()
    with context.using_org(org):
        held_receipt()


def scheduled_step(kind="notify", **config):
    action = Effect(kind=kind, config=dict(message="Report ready", **config))
    auto = chains.upsert_automation(Automation(name="Scheduled", conn_id="fixture", effects=[action],
                                               conditions=[Condition(kind="schedule", config={"cron": "0 8 * * *"})]))
    return auto, action.model_copy(update={"config": {**action.config, engine.DELIVERY_KEY_KEY: "one"}})


@pytest.mark.parametrize("kind", ["notify", "slack_post"])
def test_current_standing_grant_is_required(lab, kind):
    slack = kind == "slack_post"
    dest = dict(bot_id="bot", channel="C1") if slack else dict(trigger_id="hook")
    auto, effect = scheduled_step(kind, require_approval=True, **dest)
    grant = (grants.mint_send_grant if slack else grants.mint_notify_grant)(
        auto.id, "C1" if slack else "hook", connection_id=auto.conn_id, created_by="fixture")
    if slack:
        lab.interrupt = "chat.postMessage"
    lab.revoke = lambda: grants.revoke_grant(grant.id)
    outcome = engine.default_dispatch(effect, auto)
    assert outcome.status == "held" and lab.revoke is None, outcome
    assert not lab.calls and len(lab.attempts) == (0 if slack else 1)
    held_receipt()
    assert engine.default_dispatch(effect, auto).status == "approval_required"


def test_final_grant_use_allows_retry_without_spending_another_use(lab):
    auto, effect = scheduled_step(require_approval=True, trigger_id="hook")
    grant = grants.mint_grant(grants.StandingGrant(
        connection_id=auto.conn_id, action_id=grants.notify_grant_action_id(auto.id),
        target_arg="trigger_id", target_value="hook", max_uses=1, created_by="fixture"))
    lab.revoke = lambda: None  # receiver is busy once, no access change
    outcome = engine.default_dispatch(effect, auto)
    assert outcome.status == "executed" and len(lab.attempts) == 2, outcome
    assert grants.get_grant(grant.id).use_count == 1
    assert engine.default_dispatch(effect, auto).status == "approval_required"
    assert len(lab.attempts) == 2


@pytest.mark.parametrize("kind", ["notify", "slack_post"])
def test_rejected_attempt_and_replay_cannot_spend_a_standing_grant(lab, kind):
    slack = kind == "slack_post"
    dest = dict(bot_id="bot", channel="C1") if slack else dict(trigger_id="hook")
    auto, effect = scheduled_step(kind, require_approval=True, **dest)
    grant = (grants.mint_send_grant if slack else grants.mint_notify_grant)(
        auto.id, "C1" if slack else "hook", connection_id=auto.conn_id, created_by="fixture")
    chains.upsert_automation(auto.model_copy(update={"enabled": False}))
    assert engine.default_dispatch(effect, auto).status == "held"
    assert grants.get_grant(grant.id).use_count == 0 and not lab.calls and not lab.attempts
    chains.upsert_automation(auto)
    assert engine.default_dispatch(effect, auto).status == "executed"
    assert grants.get_grant(grant.id).use_count == 1
    # Same text is held by the repeat rule. New words for the same occurrence
    # reach transport deduplication. Neither is a second send or grant use.
    assert engine.default_dispatch(effect, auto).status == "held"
    changed = effect.model_copy(update={"config": {**effect.config, "message": "A different assessment"}})
    assert engine.default_dispatch(changed, auto).status == "executed"
    assert grants.get_grant(grant.id).use_count == 1
    assert len(lab.calls) + len(lab.attempts) == 1
    landed = departure_store.list_departures(state="departed")
    assert sorted(row["delivery"] for row in landed) == ["delivered", "not_delivered"]


@pytest.mark.parametrize("kind", ["monitor", "agent"])
def test_replayed_alert_is_only_heard_once(lab, kind):
    if kind == "monitor":
        monitor = monitors.upsert_monitor(Monitor(conn_id="fixture", name="Orders", custom_sql="SELECT 1",
                                                 notification_channel="hook"))
        alert = MonitorAlert(monitor_id=monitor.id, monitor_name=monitor.name, conn_id=monitor.conn_id,
                             current_value=12, threshold=10, message="Limit crossed", triggered_at=now_iso_z())
        monitors.append_alert(alert, monitor=monitor)
        assert notify.dispatch_alert(alert, monitor, scheduled=True).not_sent_again
    else:
        rule = rules.upsert_rule(AgentAlertRule(name="Failures", metric="failed_runs", threshold=3, channel="hook"))
        event = rules.append_event(AgentAlertEvent(rule_id=rule.id, metric=rule.metric, fired_at=now_iso_z(),
                                                   value=4, threshold=3, population=12, reason="Limit crossed"))
        assert agents.deliver(event, rule)[0]
        assert agents.deliver(event, rule)[0]
    assert len(lab.attempts) == 1
    assert departure_store.count_departed_to("hook", since="") == 1
    rows = departure_store.list_departures(state="departed")
    assert sorted(row["delivery"] for row in rows) == ["delivered", "not_delivered"]


@pytest.mark.parametrize("change", ["schedule", "principal", "replacement_grant"])
def test_automation_rechecks_dispatch_authority_after_backoff(lab, monkeypatch, change):
    if change == "principal":
        auto, effect = scheduled_step(route_about="metric:orders")
        route = SimpleNamespace(principal="subscribers", channel_trigger_id="hook")
        monkeypatch.setattr(engine, "route_destinations", lambda *_: [route])
        lab.revoke = lambda: setattr(route, "principal", "others")
    elif change == "replacement_grant":
        auto, effect = scheduled_step(trigger_id="hook", require_approval=True)
        grant = grants.mint_notify_grant(auto.id, "hook", connection_id=auto.conn_id, created_by="fixture")

        def replace():
            grants.revoke_grant(grant.id)
            grants.mint_notify_grant(auto.id, "hook", connection_id=auto.conn_id, created_by="fixture")

        lab.revoke = replace
    else:
        auto, effect = scheduled_step(trigger_id="hook")
        lab.revoke = lambda: chains.upsert_automation(auto.model_copy(update={"enabled": False}))
    outcome = engine.default_dispatch(effect, auto)
    assert outcome.status == "held" and len(lab.attempts) == 1, outcome
    held_receipt()


@pytest.mark.parametrize("change", ["none", "deleted", "rebound"])
def test_scheduled_step_retry_cannot_move_the_message_to_a_different_bot(lab, monkeypatch, change):
    auto, _ = scheduled_step("slack_post", bot_id="bot", channel="C1")
    teams = []

    def slack(req, **kwargs):
        teams.append(bots.get_bot("bot").team_id)
        if len(teams) == 1:
            return BytesIO(b'{"ok":false,"error":"busy"}')
        return BytesIO(b'{"ok":true,"channel":"C1","ts":"1"}')

    def between_attempts(_):
        if change == "deleted":
            chains.delete_automation(auto.id)
        elif change == "rebound":
            bots.save_bot(bots.get_bot_decrypted("bot").model_copy(update={"team_id": "West"}))

    monkeypatch.setattr("urllib.request.urlopen", slack)
    run = engine.run_automation(auto, sleeper=between_attempts)
    assert len(run.effects) == 1 and run.effects[0].attempts == 2, run
    if change == "none":
        assert run.effects[0].status == "executed" and teams == ["East", "East"], run
    else:
        assert run.effects[0].status == "held" and teams == ["East"], run


def test_full_step_retry_cannot_retarget_a_webhook(lab, monkeypatch):
    auto, _ = scheduled_step(trigger_id="hook")
    urls = []
    original = lab.target.url
    changed = "https://receiver.invalid/other"

    def reject(where, **kwargs):
        urls.append(where)
        return SimpleNamespace(status_code=400, text="refused", ok=False)

    def retarget(_):
        lab.target.url = changed
        targets.save_trigger(lab.target)

    monkeypatch.setattr("pramanyx.util.url_guard.is_safe_webhook_url", lambda url: url in (original, changed))
    monkeypatch.setattr(requests, "post", reject)
    run = engine.run_automation(auto, sleeper=retarget)
    assert len(run.effects) == 1 and run.effects[0].attempts == 2, run
    assert run.effects[0].status == "held" and urls == [original], run


def _cold_dispatch(mode):
    from pramanyx.automations.adopt import subscription_as_automation

    with pytest.MonkeyPatch.context() as patch:
        state = _receiver(Path.cwd(), patch, initial=mode == "pause")
        if mode == "pause":
            schedule(bot=True)
            schedule("alert_summary")
        results = {}
        for sub in store.list_subscriptions():
            if mode == "pause":
                state.interrupt = "chat.postMessage"
                state.revoke = lambda: store.save_subscription(sub.model_copy(update={"enabled": False}))
            elif mode == "restore":
                assert not sub.enabled
                sub = store.save_subscription(sub.model_copy(update={"enabled": True}))
            auto = subscription_as_automation(sub)
            step, = auto.effects
            step.config[engine.DELIVERY_KEY_KEY] = "same-occurrence-" + sub.id
            outcome = engine.default_dispatch(step, auto)
            results[sub.content] = [outcome.status, store.get_subscription(sub.id).delivered]
        rows = departure_store.list_departures()
        print(json.dumps(dict(results=results, posts=len(state.attempts), slack=state.calls,
                              held=sorted(r["id"] for r in rows if r["state"] == "held" and r["reasons"]),
                              delivered=sorted(r["id"] for r in rows if r["delivery"] == "delivered"))))


def test_dashboard_and_summary_retry_one_occurrence_across_cold_workers(tmp_path):
    home = tmp_path / "home"
    state = home / "state"
    state.mkdir(parents=True)
    (home / ".pramanyx-home").touch()
    env = dict(PATH=os.environ["PATH"], HOME=str(home), TMPDIR=str(tmp_path),
               PYTHONPATH=str(Path(__file__).resolve().parents[2]), PYTHONDONTWRITEBYTECODE="1",
               PRAMANYX_HOME=str(home), PRAMANYX_STATE_DIR=str(state), PRAMANYX_SKIP_DOTENV="1",
               PRAMANYX_ACTIONS_DIR=str(state), PRAMANYX_SLACKBOTS_DIR=str(state),
               PRAMANYX_SECRET_KEY=Fernet.generate_key().decode(), PRAMANYX_REQUIRE_IDENTITY="0",
               PRAMANYX_DISABLE_SCHEDULERS="1", PRAMANYX_EMBED_BACKEND="disabled", PRAMANYX_LLM_MODEL_FETCH="0")
    script = """
import runpy, sys
def offline(event, args):
    if event in {"socket.getaddrinfo", "socket.connect", "socket.sendto"}:
        raise AssertionError("network forbidden")
sys.addaudithook(offline)
runpy.run_path(sys.argv[1])["_cold_dispatch"](sys.argv[2])
"""

    def worker(mode):
        result = subprocess.run([sys.executable, "-c", script, str(Path(__file__).resolve()), mode],
                                cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
        assert result.returncode == 0, result.stdout + result.stderr
        return json.loads(result.stdout.splitlines()[-1])

    held = worker("pause")
    assert held["results"] == {"dashboard": ["held", 0], "alert_summary": ["held", 0]}, held
    assert held["posts"] == 1 and not held["slack"] and len(held["held"]) == 2 and not held["delivered"]
    sent = worker("restore")
    assert sent["results"] == {"dashboard": ["executed", 1], "alert_summary": ["executed", 1]}, sent
    assert sent["posts"] == 1 and sent["slack"] == [
        "chat.postMessage", "files.getUploadURLExternal", "bytes", "files.completeUploadExternal"]
    assert sent["held"] == held["held"] and len(sent["delivered"]) == 2
    assert worker("replay") == {**sent, "posts": 0, "slack": []}
