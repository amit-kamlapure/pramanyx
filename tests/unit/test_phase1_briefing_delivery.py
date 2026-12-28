"""One synthetic scheduled edition across cold workers. No provider, DNS or HTTP."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from cryptography.fernet import Fernet


@pytest.fixture
def worker(tmp_path):
    home = tmp_path / "home"
    state = home / "state"
    state.mkdir(parents=True)
    (home / ".pramanyx-home").touch()
    env = dict(PATH=os.environ["PATH"], HOME=str(home), TMPDIR=str(tmp_path),
               PYTHONPATH=str(Path(__file__).resolve().parents[2]), PYTHONDONTWRITEBYTECODE="1",
               PRAMANYX_SKIP_DOTENV="1", PRAMANYX_HOME=str(home), PRAMANYX_STATE_DIR=str(state),
               PRAMANYX_SYSTEM_DB=str(state / "ledger.db"), PRAMANYX_BRIEFS_FILE=str(state / "briefs.json"),
               PRAMANYX_ACTIONS_DIR=str(state), PRAMANYX_REGISTRY_DB=str(state / "registry.db"),
               PRAMANYX_METASTORE_DB=str(state / "catalog.db"), PRAMANYX_WORKSPACES_DB=str(state / "spaces.db"),
               PRAMANYX_RBAC_DB=str(state / "roles.db"), PRAMANYX_DEPARTURES_DB=str(state / "departures.db"),
               PRAMANYX_SECRET_KEY=Fernet.generate_key().decode(), PRAMANYX_REQUIRE_IDENTITY="1",
               PRAMANYX_IDENTITY_FROM_PROXY="1", PRAMANYX_RBAC_AUTO_BOOTSTRAP="0",
               PRAMANYX_DISABLE_SCHEDULERS="1", PRAMANYX_LLM_MODEL_FETCH="0", PRAMANYX_EMBED_BACKEND="disabled")

    def run(mode):
        process = subprocess.run(
            [sys.executable, "-c", "import runpy,sys; runpy.run_path(sys.argv[1])['_worker'](sys.argv[2])",
             str(Path(__file__).resolve()), mode],
            cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
        assert process.returncode == 0, process.stdout + process.stderr
        return json.loads(process.stdout.splitlines()[-1])

    return run


def _worker(mode):
    def offline(event, args):
        if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
            raise AssertionError("This receiver runs entirely in memory")

    sys.addaudithook(offline)
    import duckdb
    import requests

    from pramanyx.automations import engine
    from pramanyx.automations.adopt import subscription_as_automation
    from pramanyx.briefing import approval, deliveries, delivery, store, versions
    from pramanyx.briefing.models import BriefSubscription
    from pramanyx.db import registry
    from pramanyx.govern import departure, departure_store, outbound
    from pramanyx.kernel.jobs import JobKernel
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.metastore import store as catalog
    from pramanyx.notifications import sent_once
    from pramanyx.notifications import store as triggers
    from pramanyx.notifications.models import ActionTrigger
    from pramanyx.org import context
    from pramanyx.rbac import groups
    from pramanyx.rbac.store import assign_role, revoke_role
    from pramanyx.security.authz import Principal
    from pramanyx.slackbots import store as bots
    from pramanyx.slackbots.models import SlackBot
    from pramanyx.workspace.context import current_workspace_id, reset_workspace_id, set_workspace_id

    org = context.current_org_id()
    ledger = Ledger.default()
    admin, owner, editor = [Principal(name + "@example.invalid", org) for name in ("admin", "owner", "editor")]
    member = "user:reader@example.invalid"
    endpoint = "https://receiver.invalid/private"
    source = str(Path.cwd() / "fixture.duckdb")
    received, calculated = [], []
    grants = {"workspace-job": "user:" + editor.user_id, "workspace-team": "group:east",
              "workspace-bot": "user:" + owner.user_id}
    initial = mode in grants or mode in {"withdraw", "withdraw-job", "disable", "timeout", "prior", "rate-limit",
                                        "pause-bot"}
    selected = set_workspace_id("default")
    bot = SlackBot(id="east", name="East", team_id="fixture", bot_token="synthetic")
    via_bot = mode.endswith("-bot")
    if initial:
        for actor in (admin, owner, editor):
            assign_role(org, actor.user_id, "owner" if actor == admin else "analyst")
        groups.upsert_group(org, "east", "East")
        groups.add_member(org, "east", member)
        with duckdb.connect(source) as db:
            db.execute("CREATE TABLE orders AS SELECT 811 AS amount")
        conn = registry.add_connection("Fixture", "duckdb", source)
        for who in grants.values():
            catalog.add_grant(who, "workspace:default", "catalog_read")
        if via_bot:
            bots.save_bot(bot)
            destination = dict(bot_id=bot.id, channel="reports")
        else:
            target = triggers.save_trigger(ActionTrigger("hook", "East", "webhook", endpoint))
            destination = dict(trigger_id=target.id)
        sub = store.save_subscription(BriefSubscription(
            conn_id=conn, content="briefing", name="Report", reader="group:east", **destination),
            created_by=editor.user_id)
        sub = approval.assign_owner(sub.id, owner.user_id, principal=admin)
    else:
        sub, = store.list_subscriptions()
    assert sub.workspace_id == "default"
    if mode.removeprefix("restore-") in grants and mode.startswith("restore-"):
        catalog.add_grant(grants[mode.removeprefix("restore-")], "workspace:default", "catalog_read")
        assert approval.approval_status(sub)["state"] == "approved"
    if mode == "restore":
        groups.add_member(org, "east", member)
        assert approval.approval_status(sub)["state"] == "reapproval_required"
    if mode == "restore-job":
        assign_role(org, editor.user_id, "analyst")
    if mode == "restore-bot":
        assert not sub.enabled
        sub.enabled = True
        sub = store.save_subscription(sub)
    if mode.startswith("restore"):
        with duckdb.connect(source) as db:
            db.execute("UPDATE orders SET amount=113")
    if initial or mode == "restore":
        sub = approval.approve_schedule(sub.id, principal=owner, expected_scope=approval.approval_status(sub)["scope"])
    reset_workspace_id(selected)
    assert current_workspace_id() is None

    def build(schedule):
        assert current_workspace_id() == "default"
        with duckdb.connect(source, read_only=True) as db:
            amount = db.execute("SELECT sum(amount) FROM orders").fetchone()[0]
        calculated.append(amount)
        brief = {"period": {"period": "week", "label": "Orders", "covers": "this week",
                            "measured": [{"name": "Orders", "current": amount}]}}
        brief["version"] = versions.record(schedule.conn_id, brief, scope_key=schedule.conn_id,
                                           range_key="this week", recipe="week")
        return delivery._checked_departure(schedule, brief, [("measured", [f"Orders were {amount}."])],
                                           departure.Measurement("orders", values=[amount], rendered=True))

    gate = departure.gate_departure

    def withdraw(**kwargs):
        verdict = gate(**kwargs)
        assert not verdict.held and calculated == [811]
        if mode == "workspace-job":
            assert catalog.revoke_grant(grants[mode], "workspace:default", "catalog_read")
        elif mode == "withdraw-job":
            assert revoke_role(org, editor.user_id, "analyst")
        elif mode == "disable":
            target.enabled = False
            triggers.save_trigger(target)
        else:
            assert groups.remove_member(org, "east", member)
        return verdict

    def receive(url, **kwargs):
        assert url == endpoint
        assert kwargs["allow_redirects"] is False
        received.append(kwargs["json"]["headline"])
        if mode in {"rate-limit", "workspace-team"} and len(received) == 1:
            if mode == "workspace-team":
                assert catalog.revoke_grant(grants[mode], "workspace:default", "catalog_read")
                assert member in groups.list_members(org, "east")
            else:
                assert groups.remove_member(org, "east", member)
            return SimpleNamespace(ok=False, status_code=429, headers={"Retry-After": "0.01"}, text="limited")
        if mode == "timeout":
            raise requests.ReadTimeout()
        return SimpleNamespace(ok=True, status_code=200, text="accepted")

    external = outbound.external_call

    @contextmanager
    def after_claim(service, operation, **kwargs):
        with external(service, operation, **kwargs) as span:
            if mode == "workspace-bot" and operation == "chat.postMessage":
                assert catalog.revoke_grant(grants[mode], "workspace:default", "catalog_read")
            if mode == "pause-bot" and operation == "chat.postMessage":
                live = store.get_subscription(sub.id)
                live.enabled = False
                store.save_subscription(live)
            yield span

    def receive_bot(request, **kwargs):
        received.append(json.loads(request.data)["text"])
        return BytesIO(b'{"ok":true,"ts":"1","channel":"reports"}')

    automation = subscription_as_automation(sub)
    effect, = automation.effects
    key = engine.delivery_key(automation, mode, "brief", manual=False, now=datetime(2026, 12, 21, 12, tzinfo=timezone.utc))
    effect.config[engine.DELIVERY_KEY_KEY] = key
    if mode == "prior":
        # Before the schedule reserved occurrences, only the transport remembered its success.
        assert sent_once.claim("trigger:hook", key, required=True) is None
        sent_once.settle("trigger:hook", key, sent_once.DELIVERED)

    async def dispatch():
        kernel, results = JobKernel(ledger), []

        async def work():
            results.append(engine.default_dispatch(effect, automation))

        token = context.set_user_id(editor.user_id if mode.endswith("-job") else "")
        try:
            job = await kernel.submit("automation", work)
            while job in kernel._tasks:
                await asyncio.sleep(0.01)
            assert results, ledger.job_get(job)
            return results[0]
        finally:
            context.reset_user_id(token)

    with (patch.object(delivery, "build_period_departure", build),
          patch.object(delivery, "_paused_on_ended_data", return_value=""),
          patch.object(delivery, "_turned_off", return_value=""),
          patch.object(departure, "gate_departure",
                       withdraw if mode in {"withdraw", "withdraw-job", "workspace-job", "disable"} else gate),
          patch("pramanyx.util.url_guard.is_safe_webhook_url", lambda url: url == endpoint),
          patch.object(outbound, "external_call", after_claim),
          patch("urllib.request.urlopen", receive_bot),
          patch.object(requests, "post", receive)):
        outcome = asyncio.run(dispatch())
    saved = store.get_subscription(sub.id)
    rows = [departure_store.decode_row(row) for row in departure_store.list_departures(kind="briefing")]
    books = [a["payload"] for a in ledger.artifacts_of_kind(deliveries.KIND, conn_id=sub.conn_id)]
    for book in books:
        assert book["scheduled_by"] == editor.user_id and book["delivery_actor"] == "briefing:" + sub.id
        assert book["schedule_owner"] == book["schedule_approved_by"] == owner.user_id
        assert book["scope_key"] == sub.conn_id and book["to"] == ("reports as East" if via_bot else "East")
        assert book["schedule_scope"] == approval.approval_status(saved)["scope"]
    print(json.dumps(dict(status=outcome.status, message=outcome.message, key=key, received=received,
                          calculated=calculated, delivered=saved.delivered, last=saved.last_status,
                          records=[(r["id"], r["state"], r["delivery"], r["reasons"]) for r in rows],
                          books=[(b["departure_id"], b["version"]) for b in books])))


@pytest.mark.parametrize("mode", ["workspace-job", "workspace-team", "workspace-bot"])
def test_default_workspace_grant_withdrawal_and_recovery_across_workers(worker, mode):
    held = worker(mode)
    assert held["status"] == "held" and "workspace" in held["message"].lower(), held
    assert held["calculated"] == [811] and not held["books"] and not held["delivered"]
    assert len(held["received"]) == int(mode == "workspace-team")  # only the initial 429
    receipt, = held["records"]
    assert receipt[1:3] == ["held", "not_delivered"] and held["message"] in receipt[3]
    blocked = worker("blocked-" + mode)
    assert blocked["status"] == "held" and not blocked["calculated"] and not blocked["received"], blocked
    assert blocked["records"] == held["records"]
    sent = worker("restore-" + mode)
    assert sent["status"] == "executed" and sent["calculated"] == [113], sent
    message, = sent["received"]
    assert "113" in message and "811" not in message
    assert sent["books"] == [[sent["records"][0][0], 2]]
    replay = worker("replay-" + mode)
    assert replay["key"] == sent["key"] == blocked["key"] == held["key"]
    assert not replay["received"] and not replay["calculated"]
    assert replay["records"] == sent["records"] and replay["books"] == sent["books"]


@pytest.mark.parametrize("suffix", ["", "-job"], ids=["clock-audience", "job-export"])
def test_revocation_reapproval_and_one_recalculated_delivery_across_restarts(worker, suffix):
    held = worker("withdraw" + suffix)
    assert held["status"] == "held" and held["calculated"] == [811], held
    assert not held["received"] and not held["books"] and not held["delivered"]
    receipt, = held["records"]
    assert receipt[1:3] == ["held", "not_delivered"] and held["message"] in receipt[3]
    if not suffix:
        again = worker("still-revoked")
        assert again["status"] == "held" and not again["calculated"] and not again["received"]
        assert again["records"] == held["records"]
    sent = worker("restore" + suffix)
    assert sent["status"] == "executed" and sent["calculated"] == [113], sent
    message, = sent["received"]
    assert "113" in message and "811" not in message
    success, old = sent["records"]
    assert old == receipt and success[1:3] == ["departed", "delivered"]
    assert sent["books"] == [[success[0], 2]]
    replay = worker("replay" + suffix)
    assert replay["key"] == sent["key"] == held["key"]
    assert replay["status"] == "executed" and "not sent again" in replay["message"]
    assert not replay["calculated"] and not replay["received"]
    assert replay["books"] == sent["books"] and replay["records"] == sent["records"]
    assert replay["delivered"] == sent["delivered"] == 1


def test_unconfirmed_transport_is_not_retried_by_a_fresh_worker(worker):
    uncertain = worker("timeout")
    assert uncertain["status"] == "uncertain" and len(uncertain["received"]) == 1, uncertain
    retry = worker("replay")
    assert retry["status"] == "uncertain" and not retry["received"] and not retry["calculated"]
    assert retry["records"] == uncertain["records"] and not retry["books"] and not retry["delivered"]


def test_disabling_destination_after_calculation_blocks_cached_trigger(worker):
    held = worker("disable")
    assert held["status"] == "held" and "disabled" in held["message"], held
    assert held["calculated"] == [811] and not held["received"] and not held["books"]
    receipt, = held["records"]
    assert receipt[1:3] == ["held", "not_delivered"]


def test_older_transport_receipt_cannot_count_as_a_new_delivery(worker):
    replay = worker("prior")
    assert replay["status"] == "executed" and "not sent again" in replay["message"], replay
    assert not replay["received"] and not replay["books"] and not replay["delivered"]
    assert replay["last"] is None and replay["records"][0][2] == "not_delivered"


@pytest.mark.parametrize(("mode", "restore", "reason"), [
    ("rate-limit", "restore", "audience changed"),
    ("pause-bot", "restore-bot", "paused"),
])
def test_transport_rechecks_and_releases_both_claims_on_hold(worker, mode, restore, reason):
    held = worker(mode)
    assert held["status"] == held["last"] == "held" and reason in held["message"], held
    assert not held["books"] and not held["delivered"]
    receipt, = held["records"]
    assert receipt[1:3] == ["held", "not_delivered"] and held["message"] in receipt[3]
    if mode == "rate-limit":
        first, = held["received"]
        assert "811" in first  # The original authorized request reached the rate-limited receiver.
    else:
        assert not held["received"]
    sent = worker(restore)
    assert sent["key"] == held["key"] and sent["status"] == "executed", sent
    message, = sent["received"]
    assert "113" in message and "811" not in message
    success, old = sent["records"]
    assert old == receipt and success[1:3] == ["departed", "delivered"]
    assert sent["delivered"] == 1 and sent["books"] == [[success[0], 2]]


@pytest.mark.parametrize("first", [429, 502, "connect-timeout"])
def test_retry_checks_after_backoff_before_each_request(first, monkeypatch):
    import requests

    from pramanyx.notifications import executor

    events = []

    def post(url, **kwargs):
        events.append("post")
        if events.count("post") == 1:
            if first == "connect-timeout":
                raise requests.ConnectTimeout()
            return SimpleNamespace(ok=False, status_code=first, text="retry", headers={})
        return SimpleNamespace(ok=True, status_code=200, text="accepted")

    monkeypatch.setattr(executor, "time", SimpleNamespace(sleep=lambda seconds: events.append("wait")))
    response = executor.post_attempts("https://receiver.invalid", {}, {}, session=SimpleNamespace(post=post),
                                      before_send=lambda: events.append("check"))
    assert response == (200, "", False, "accepted")
    assert events == ["check", "post", "wait", "check", "post"]


def test_first_webhook_attempt_can_be_held_after_claim_without_poisoning_the_key(tmp_path, monkeypatch):
    import requests

    from pramanyx.briefing.approval import Held
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.notifications import executor
    from pramanyx.notifications.models import ActionPayload, ActionTrigger

    ledger = Ledger(tmp_path / "claims.db")
    monkeypatch.setattr(Ledger, "default", staticmethod(lambda: ledger))
    trigger = ActionTrigger("hook", "Fixture", "webhook", "https://receiver.invalid")
    payload = ActionPayload(investigation_id="fixture", rec_index=0, recommendation="Report", metric_name="N",
                            headline="Synthetic", trigger_id=trigger.id, triggered_at="2026-12-21T12:00:00Z",
                            delivery_key="fixture-claim")
    monkeypatch.setattr("pramanyx.util.url_guard.is_safe_webhook_url", lambda url: url == trigger.url)

    def deny():
        raise Held("paused")

    with patch.object(requests, "post", return_value=SimpleNamespace(ok=True, status_code=200, text="")) as send:
        with pytest.raises(Held, match="paused"):
            executor.fire_action(trigger, payload, before_send=deny)
        send.assert_not_called()
        assert executor.fire_action(trigger, payload).status == "ok"
        send.assert_called_once()
        assert "allow_redirects" not in send.call_args.kwargs
