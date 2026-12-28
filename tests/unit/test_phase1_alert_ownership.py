"""Private alert summary attribution through the real gate and an in-memory receiver."""
import json
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
import requests
from cryptography.fernet import Fernet
from fastapi import Request

from pramanyx.automations import adopt, engine
from pramanyx.briefing import deliveries, delivery, store
from pramanyx.db import registry
from pramanyx.db.purge import sweep_residue
from pramanyx.govern import departure_store
from pramanyx.kernel.ledger import Ledger
from pramanyx.metastore import store as catalog
from pramanyx.notifications import store as actions
from pramanyx.notifications.models import ActionTrigger
from pramanyx.org import context
from pramanyx.routers import briefs
from pramanyx.security.authz import Principal
from pramanyx.workspace import store as spaces
from pramanyx.workspace.context import workspace_scope

CREATOR = "scheduler@example.invalid"
RUNNER = "sender@example.invalid"
URL = "https://receiver.invalid/summary"


@pytest.fixture
def receiver(tmp_path, monkeypatch):
    receipts = tmp_path / "receipts"
    receipts.mkdir()
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    monkeypatch.setenv("PRAMANYX_SECRET_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("PRAMANYX_DEPARTURES_DB", str(receipts / "departures.db"))
    monkeypatch.setattr(store, "_PATH", tmp_path / "subscriptions.json")
    monkeypatch.setattr(registry, "REGISTRY_DB", tmp_path / "registry.db")
    ledger = Ledger(tmp_path / "ledger.db")
    monkeypatch.setattr(Ledger, "default", staticmethod(lambda: ledger))
    monkeypatch.setattr("pramanyx.util.url_guard.is_safe_webhook_url", lambda url: url == URL)
    state = SimpleNamespace(posts=[], respond=None, receipts=receipts)

    def receive(url, **kwargs):
        assert url == URL and kwargs["allow_redirects"] is False
        state.posts.append(kwargs["json"])
        if state.respond:
            return state.respond()
        return SimpleNamespace(ok=True, status_code=200, text="accepted")

    monkeypatch.setattr(requests, "post", receive)
    with context.using_org("private-" + uuid4().hex):
        actions.save_trigger(ActionTrigger("hook", "Fixture", "webhook", URL))
        state.conn = registry.add_connection("Fixture", "duckdb", str(tmp_path / "fixture.duckdb"))
        state.ws = next(w.id for w in spaces.list_workspaces() if w.is_default)
        catalog.add_grant("user:" + RUNNER, "workspace:" + state.ws, "catalog_read")
        token = context.set_actor(RUNNER)
        user = context.set_user_id(RUNNER)
        try:
            with workspace_scope(state.ws):
                yield state
        finally:
            context.reset_user_id(user)
            context.reset_actor(token)


def create(receiver, creator=CREATOR):
    request = Request({"type": "http"})
    request.state.principal = Principal(user_id=creator, org_id=context.current_org_id())
    body = briefs._SubscriptionBody(name="Alerts", conn_id=receiver.conn, trigger_id="hook",
                                    content="alert_summary", scheduled_by="forged", publication_owner="forged")
    saved = briefs.create_briefing_subscription(body, request)
    return store.get_subscription(saved["id"])


def proofs():
    with closing(departure_store._connect()) as db:
        return [dict(r) for r in db.execute("SELECT * FROM alert_summary_deliveries ORDER BY departure_id")]


def after_restart(tmp_path, sub_id):
    """Reopen both stores in a new interpreter with no request, caches or inherited settings."""
    home = tmp_path / "home"
    home.mkdir()
    env = dict(HOME=str(home), TMPDIR=str(tmp_path), PYTHONDONTWRITEBYTECODE="1",
               PYTHONPATH=str(Path(__file__).resolve().parents[2]), PRAMANYX_SKIP_DOTENV="1",
               PRAMANYX_STATE_DIR=str(home / "state"), PRAMANYX_REQUIRE_IDENTITY="1",
               PRAMANYX_SYSTEM_DB=str(tmp_path / "ledger.db"), PRAMANYX_BRIEFS_FILE=str(store._PATH),
               PRAMANYX_DEPARTURES_DB=str(departure_store._db_path()))
    script = """
import json, sys
from pramanyx.briefing import store
from pramanyx.govern import departure_store
from pramanyx.kernel.ledger import Ledger
from pramanyx.org.context import using_org
with using_org(sys.argv[1]):
    events = Ledger.default().events(kind="brief.delivered")
    assert [e["payload"]["subscription_id"] for e in events] == [sys.argv[2]] * 2
    assert store.review_row(sys.argv[2]) is None
    db = departure_store._connect()
    rows = [dict(r) for r in db.execute("SELECT * FROM alert_summary_deliveries ORDER BY departure_id")]
    db.close()
    assert all(departure_store.get_departure(r["departure_id"])["source_id"] == sys.argv[2] for r in rows)
    print(json.dumps(rows))
"""
    out = subprocess.check_output([sys.executable, "-c", script, context.current_org_id(), sub_id],
                                  cwd=tmp_path, env=env, text=True, timeout=30)
    return json.loads(out.splitlines()[-1])


@pytest.mark.parametrize("creator", [CREATOR, "service:fixture"])
def test_scheduled_and_manual_alerts_keep_only_private_creator(receiver, creator, tmp_path):
    sub = create(receiver, creator)
    auto = adopt.subscription_as_automation(sub)
    step, = auto.effects
    step.config[engine.DELIVERY_KEY_KEY] = "same-occurrence"
    assert engine.default_dispatch(step, auto).status == "executed"
    assert engine.default_dispatch(step, auto).status == "executed"
    assert len(receiver.posts) == 1
    result = briefs.test_briefing_subscription(sub.id)
    assert result["status"] == "ok" and len(receiver.posts) == 2, result
    briefs.delete_briefing_subscription(sub.id)
    assert store.get_subscription(sub.id) is None

    ids = {p["context"]["receipt"]["departure_id"] for p in receiver.posts}
    rows = departure_store.list_departures()
    assert {r["id"] for r in rows if r["delivery"] == "delivered"} == ids
    logs = actions.list_logs()
    events = Ledger.default().events(kind="brief.delivered", conn_id=sub.conn_id)
    assert len(events) == 2 and not Ledger.default().artifacts_of_kind(deliveries.KIND, conn_id=sub.conn_id)
    for shared in (result, receiver.posts, rows, logs, [e["payload"] for e in events]):
        assert creator not in str(shared) and RUNNER not in str(shared) and "forged" not in str(shared)
    private = after_restart(tmp_path, sub.id)
    assert proofs() == private
    assert len(private) == 2 and {r["departure_id"] for r in private} == ids
    assert {r["action_log_id"] for r in private} == {log["id"] for log in logs if log["status"] == "ok"}
    for row in private:
        assert row == dict(departure_id=row["departure_id"], action_log_id=row["action_log_id"],
                           scheduled_by=creator, conn_id=sub.conn_id, workspace=sub.workspace_id)
        parent = departure_store.get_departure(row["departure_id"])
        assert parent["source_id"] == sub.id and parent["actor"] == "briefing:" + sub.id
    sweep_residue(sub.conn_id, root=receiver.receipts)
    assert not proofs() and not departure_store.list_departures()


@pytest.mark.parametrize("kind", ["webhook", "slack", "jira"])
def test_delete_during_successful_post_preserves_the_reviewed_creator(receiver, kind):
    actions.save_trigger(ActionTrigger("hook", "Fixture", kind, URL))
    sub = create(receiver)

    def accepted():
        briefs.delete_briefing_subscription(sub.id)
        return SimpleNamespace(ok=True, status_code=200, text="accepted")

    receiver.respond = accepted
    result = delivery.deliver_subscription(sub)
    assert result["status"] == "ok" and store.get_subscription(sub.id) is None
    assert len(receiver.posts) == 1 and CREATOR not in str(receiver.posts)
    proof, = proofs()
    assert proof["departure_id"] == result["departure_id"] and proof["scheduled_by"] == CREATOR


@pytest.mark.parametrize("case", ["legacy", "forged", "failed", "timeout", "withdrawn"])
def test_no_creator_claim_for_unknown_or_unsent_alert(receiver, case):
    sub = create(receiver)
    if case == "legacy":
        row = sub.storage_row()
        row.pop("scheduled_by")
        store._save([row])
        sub = store.get_subscription(sub.id)
    if case == "forged":
        sub.scheduled_by = RUNNER

    def respond():
        if case == "timeout":
            raise requests.ReadTimeout()
        if case == "withdrawn":
            briefs.delete_briefing_subscription(sub.id)
            return SimpleNamespace(ok=False, status_code=429, headers={"Retry-After": "0.01"}, text="busy")
        return SimpleNamespace(ok=case == "legacy", status_code=200 if case == "legacy" else 400, text="")

    receiver.respond = respond
    result = delivery.deliver_subscription(sub, delivery_key="attempt")
    assert result["status"] == {"legacy": "ok", "forged": "held", "failed": "failed",
                                "timeout": "timeout", "withdrawn": "held"}[case], result
    assert len(receiver.posts) == (0 if case == "forged" else 1)
    assert not proofs()


def test_creator_link_requires_the_exact_delivered_departure_and_cannot_be_replaced(receiver):
    sub = create(receiver)
    rid = departure_store.record_departure(
        id=uuid4().hex, org_id=context.current_org_id(), conn_id=sub.conn_id, target=sub.trigger_id,
        kind="briefing", source_kind="briefing", source_id=sub.id, actor="briefing:" + sub.id, state="departed")
    args = dict(departure_id=rid, action_log_id=uuid4().hex, subscription_id=sub.id, conn_id=sub.conn_id,
                trigger_id=sub.trigger_id, workspace=sub.workspace_id, scheduled_by=sub.scheduled_by)
    retain = departure_store.retain_alert_summary_creator
    retain(**args)
    assert not proofs()
    departure_store.record_delivery(rid, "delivered")
    with context.using_org("other"):
        retain(**args)
    for key in ("subscription_id", "conn_id", "trigger_id"):
        retain(**{**args, key: "other"})
    assert not proofs()
    retain(**args)
    retain(**{**args, "scheduled_by": RUNNER, "action_log_id": uuid4().hex})
    row, = proofs()
    assert row["scheduled_by"] == CREATOR and row["action_log_id"] == args["action_log_id"]
    sweep_residue(sub.conn_id, root=receiver.receipts)
    retain(**args)
    assert not proofs()


def test_private_write_failure_does_not_retry_a_successful_send(receiver):
    sub = create(receiver)
    with closing(departure_store._connect()) as db:
        db.execute("""CREATE TRIGGER refuse_link BEFORE INSERT ON alert_summary_deliveries
                      BEGIN SELECT RAISE(ABORT, 'fixture write failure'); END""")
        db.commit()
    result = delivery.deliver_subscription(sub, delivery_key="once")
    assert result["status"] == "ok" and not proofs()
    assert departure_store.get_departure(result["departure_id"])["delivery"] == "delivered"
    assert delivery.deliver_subscription(sub, delivery_key="once")["duplicate"]
    assert len(receiver.posts) == 1
