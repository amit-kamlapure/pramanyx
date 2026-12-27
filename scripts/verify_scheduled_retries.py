"""Private #23 exercise. Run from a disposable px-XX checkout, never an installation."""
from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from socketserver import TCPServer
from tempfile import TemporaryDirectory
from threading import Thread

ROOT = Path(__file__).resolve().parents[1]
OPERATOR = "sender@example.invalid"
SIGNED_ORG = "private-tenant"
HOST = "127.0.0.1"
TICK = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)


def exercise():
    from cryptography.fernet import Fernet

    with TemporaryDirectory(dir=ROOT / "tmp") as tmp, socket.socket() as listener:
        listener.bind((HOST, 0))
        listener.listen()
        assert listener.getsockname()[1] not in {18381, 3001}
        for identity in ("local", "signed"):
            home = Path(tmp) / identity
            state = home / "state"
            state.mkdir(parents=True)
            (home / ".pramanyx-home").touch()
            env = dict(PATH=os.environ["PATH"], HOME=str(home), TMPDIR=tmp, PYTHONPATH=str(ROOT),
                       PRAMANYX_HOME=str(home), PRAMANYX_STATE_DIR=str(state), PRAMANYX_SKIP_DOTENV="1",
                       PRAMANYX_SECRET_KEY=Fernet.generate_key().decode(), PRAMANYX_LOCAL_USER=OPERATOR,
                       PRAMANYX_REQUIRE_IDENTITY=str(int(identity == "signed")), PRAMANYX_IDENTITY_FROM_PROXY="1",
                       PRAMANYX_RBAC_AUTO_BOOTSTRAP="0", PRAMANYX_DISABLE_SCHEDULERS="1",
                       PRAMANYX_EMBED_BACKEND="disabled", PRAMANYX_LLM_MODEL_FETCH="0",
                       PRAMANYX_ACTIONS_DIR=str(state), PRAMANYX_SLACKBOTS_DIR=str(state),
                       PRAMANYX_BRIEFS_FILE=str(state / "subscriptions.json"), NO_PROXY=HOST)
            for name in ("SYSTEM", "REGISTRY", "RBAC", "AUTOMATIONS", "MONITORS", "AGENT_ALERTS",
                         "DEPARTURES", "KINETIC_GRANTS"):
                env[f"PRAMANYX_{name}_DB"] = str(state / f"{name}.db")
            for stage in ("first", "withdrawn", "restore", "replay"):
                subprocess.run([sys.executable, "-B", __file__, stage, str(listener.fileno())],
                               pass_fds=(listener.fileno(),), cwd=home, env=env, check=True, timeout=120)


@contextmanager
def receiver(listener, respond):
    """Receive actual bytes. Apply a withdrawal before returning the refusal."""
    errors = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            try:
                assert self.client_address[0] == HOST
                code, result = respond(self.path, self.rfile.read(int(self.headers["Content-Length"])))
            except Exception as exc:
                errors.append(exc)
                code, result = 400, {}
            body = json.dumps(result).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Retry-After", "0.01")
            self.end_headers()
            self.wfile.write(body)

    with TCPServer(listener.getsockname(), Handler, bind_and_activate=False) as server:
        server.socket.close()
        server.socket = listener
        thread = Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        try:
            yield
        finally:
            server.shutdown()
            thread.join()
        if errors:
            raise errors[0]


def worker(stage, fd):
    listener = socket.socket(fileno=fd)
    addr = listener.getsockname()
    assert addr[0] == HOST and addr[1] not in {18381, 3001}
    base = f"http://{HOST}:{addr[1]}"

    def restrict(event, args):
        if event == "socket.getaddrinfo" and args[:2] == addr:
            return
        if event == "socket.connect" and args[1] == addr:
            return
        if event in {"socket.getaddrinfo", "socket.connect", "socket.sendto", "socket.bind", "socket.gethostbyname"}:
            raise PermissionError("only the inherited fixture receiver is allowed")

    sys.addaudithook(restrict)
    from pramanyx.agent.bootstrap import register_agent_plugins
    from pramanyx.govern import departure_store
    from pramanyx.org import context
    from pramanyx.slackbots import post
    from pramanyx.util import url_guard

    register_agent_plugins()
    # Production deliberately rejects private webhook destinations. The fixture
    # allows only this process's listener. No HTTP client or send is stubbed.
    url_guard.is_safe_webhook_url = lambda url: url.startswith(base + "/")
    post._POST_URL = base + "/chat"
    post._GET_UPLOAD_URL = base + "/ticket"
    post._COMPLETE_UPLOAD_URL = base + "/complete"
    signed = os.environ["PRAMANYX_REQUIRE_IDENTITY"] == "1"
    calls = []
    outcomes = {}
    mutations = {}

    def respond(path, body):
        first = not any(p == path for p, _ in calls)
        calls.append((path, body))
        if first and stage == "first" and path in mutations:
            return mutations[path]()
        if path == "/ticket":
            if not first:
                mutations["partial"]()
            return 200, {"ok": True, "upload_url": base + "/bytes", "file_id": "fixture"}
        if path == "/chat":
            return 200, {"ok": True, "channel": json.loads(body)["channel"], "ts": "1"}
        return 200, {"ok": True}

    with receiver(listener, respond):
        if signed:
            signed_alert(stage, base, outcomes, mutations)
        else:
            local_schedules(stage, base, outcomes, mutations)
    with context.using_org(SIGNED_ORG if signed else context.DEFAULT_ORG_ID):
        rows = departure_store.list_departures(limit=100)
    held = [r for r in rows if r["state"] == "held" and r["delivery"] == "not_delivered"]
    # A replay can also be refused earlier by the existing content repeat rule.
    other = [r for r in rows if r["state"] == "held" and r not in held]
    assert all("already departed" in r["reasons"] or "resource.export" in r["reasons"] for r in other), [
        r["reasons"] for r in other]
    print(json.dumps(dict(pid=os.getpid(), signed=signed, stage=stage, outcomes=outcomes,
                          paths=[p for p, _ in calls], held=[r["id"] for r in held],
                          earlier_gate_holds=len(other),
                          delivered=[r["id"] for r in rows if r["delivery"] == "delivered"])), flush=True)
    assert all(r["reasons"] and not r["text_preview"] and r["delivery"] == "not_delivered" for r in held)
    assert len(held) == (1 if signed else 5)
    verify(stage, signed, calls, outcomes, rows)


def signed_alert(stage, base, outcomes, mutations):
    from pramanyx.kernel.jobs import JobKernel
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.notifications import store
    from pramanyx.notifications.models import ActionTrigger
    from pramanyx.obs import agent_alert_runner, agent_alert_store as rules
    from pramanyx.obs.agent_alerts import AgentAlertRule, AgentAlertEvent
    from pramanyx.org import context
    from pramanyx.rbac.store import assign_role, revoke_role
    from pramanyx.util.time import now_iso_z

    org = SIGNED_ORG
    if stage in ("first", "restore"):
        assign_role(org, OPERATOR, "analyst")
    if stage == "first":
        store.save_trigger(ActionTrigger("job", "Job", "webhook", base + "/job"))
        rule = rules.upsert_rule(AgentAlertRule(name="Failures", metric="failed_runs", threshold=3,
                                                channel="job"), org_id=org)
        event = rules.append_event(AgentAlertEvent(rule_id=rule.id, org_id=org, metric=rule.metric,
                                                   fired_at=now_iso_z(), value=4, threshold=3, population=10,
                                                   reason="Limit crossed"))
        rules.mark_notified(rule.id, event.fired_at)
    else:
        rule, = rules.list_rules(org_id=org)
        event, = rules.list_events(rule_id=rule.id)

    def withdraw():
        assert revoke_role(org, OPERATOR, "analyst")
        return 429, {}

    mutations["/job"] = withdraw

    async def run():
        kernel = JobKernel(Ledger.default())

        async def deliver():
            ok, detail = agent_alert_runner.deliver(event, rule)
            outcomes["job"] = "executed" if ok else detail

        with context.using_org(org):
            token = context.set_user_id(OPERATOR)
            try:
                job = await kernel.submit("automation", deliver)
                await asyncio.wait_for(kernel._tasks[job], timeout=20)
            finally:
                context.reset_user_id(token)

    asyncio.run(run())



def local_schedules(stage, base, outcomes, mutations):
    import duckdb
    from pramanyx.actions import grants
    from pramanyx.automations import adopt, engine, store as chains
    from pramanyx.automations.models import Automation, Condition, Effect
    from pramanyx.briefing import store
    from pramanyx.briefing.models import BriefSubscription
    from pramanyx.cards.models import StoredCard
    from pramanyx.dashboards import cards, versions
    from pramanyx.dashboards.home import Home
    from pramanyx.db import registry
    from pramanyx.monitors import store as monitors
    from pramanyx.monitors.models import Monitor
    from pramanyx.notifications import store as targets
    from pramanyx.notifications.models import ActionTrigger
    from pramanyx.slackbots import store as bots
    from pramanyx.slackbots.models import SlackBot

    def trigger(key):
        kind = "slack" if key == "monitor" else "webhook"
        targets.save_trigger(ActionTrigger(key, key, kind, base + "/" + key))

    source = str(Path.cwd() / "orders.duckdb")
    if stage == "first":
        with duckdb.connect(source) as db:
            db.execute("CREATE TABLE orders AS SELECT 811 AS amount")
        conn = registry.add_connection("Orders", "duckdb", source)
        for key in ("grant", "unchanged", "monitor", "report", "summary"):
            trigger(key)
        for name in ("grant", "unchanged", "step"):
            destination = dict(bot_id="step", channel="CSTEP") if name == "step" else dict(trigger_id=name)
            effect = Effect(kind="slack_post" if name == "step" else "notify",
                            config=dict(message=f"Review {name}", require_approval=True, **destination))
            auto = chains.upsert_automation(Automation(
                name=name, conn_id=conn, effects=[effect], retry_backoff_seconds=0.01,
                conditions=[Condition(kind="schedule", config={"cron": "0 8 * * *"})]))
            if name == "step":
                grants.mint_send_grant(auto.id, "CSTEP", connection_id=conn, created_by=OPERATOR)
            else:
                grants.mint_notify_grant(auto.id, name, connection_id=conn, created_by=OPERATOR)
        for name in ("step", "file"):
            bots.save_bot(SlackBot(id=name, name=name, team_id="East", bot_token="synthetic"))
        home = Home(conn, OPERATOR, "report")
        spec = json.loads((ROOT / "web/lib/dashboards/premise.fixture.json").read_text())
        for key, title, sql in (("c7f3a001", "Amount", "sum(amount)"), ("c91b2002", "Orders", "count(*)")):
            cards.place(home, StoredCard(id=key, kind="kpi", title=title, sql=f"SELECT {sql} FROM orders"))
        assert versions.keep(home, spec, approved_by="user:" + OPERATOR, source="author", written_by_model=False).kept
        assert versions.publish(home, [{"kind": "group", "id": "east", "name": "East"}],
                                approved_by="user:" + OPERATOR).kept
        for name in ("report", "file", "partial", "summary"):
            fields = (dict(bot_id="file", channel="C" + name.upper()) if name in {"file", "partial"}
                      else dict(trigger_id=name))
            if name != "summary":
                fields.update(content="dashboard", dashboard="report", dashboard_owner=OPERATOR)
            store.save_subscription(BriefSubscription(name=name, conn_id=conn, **fields))
        monitors.upsert_monitor(Monitor(conn_id=conn, name="Orders", custom_sql="SELECT sum(amount) FROM orders",
                                       notification_channel="monitor", critical_threshold=10, threshold_direction="above"))
    elif stage == "restore":
        with duckdb.connect(source) as db:
            db.execute("UPDATE orders SET amount=113")
        trigger("report")
        bot = bots.get_bot_decrypted("step")
        assert bot.team_id == "West"
        bots.save_bot(bot.model_copy(update={"team_id": "East"}))
        for sub in store.list_subscriptions():
            if not sub.enabled:
                store.save_subscription(sub.model_copy(update={"enabled": True}))

    autos = {a.name: a for a in chains.list_automations()}
    subs = {s.name: s for s in store.list_subscriptions()}
    grant = autos["grant"]
    if stage == "restore":
        grants.mint_notify_grant(grant.id, "grant", connection_id=grant.conn_id, created_by=OPERATOR)

    def revoke():
        original = grants.matching_notify_grant(grant.id, "grant", connection_id=grant.conn_id)
        grants.revoke_grant(original.id)
        return 429, {}

    def rebind():
        bot = bots.get_bot_decrypted("step")
        bots.save_bot(bot.model_copy(update={"team_id": "West"}))
        return 200, {"ok": False, "error": "busy"}

    def retarget():
        target = targets.get_trigger("report")
        target.url = base + "/other"
        targets.save_trigger(target)
        return 429, {}

    def pause(name):
        store.save_subscription(subs[name].model_copy(update={"enabled": False}))
        return 429, {}

    def stop_monitor():
        monitors.set_monitor_enabled(monitor.id, False)
        return 429, {}

    monitor, = monitors.list_monitors()
    mutations.update({"/grant": revoke, "/chat": rebind, "/report": retarget, "/monitor": stop_monitor,
                      "/unchanged": lambda: (429, {}), "/summary": lambda: pause("summary"),
                      "partial": lambda: pause("partial")})
    if stage == "first":
        run = engine.run_automation(adopt.monitor_as_automation(monitor), now=TICK)
        assert len(monitors.get_alerts()) == 1, run
    if stage == "withdrawn":
        assert targets.get_trigger("report").url == base + "/other"
        assert bots.get_bot("step").team_id == "West"
        assert not monitor.enabled and not subs["summary"].enabled and not subs["partial"].enabled
    for name in ("grant", "unchanged", "step", "report", "summary", "file", "partial"):
        auto = autos[name] if name in autos else adopt.subscription_as_automation(subs[name])
        if stage == "withdrawn":
            # A second heartbeat still sees the original clock claim across processes.
            run = engine.run_automation(auto, now=TICK)
            assert run.outcome in {"gated", "not_fired"} and not run.effects, run
            if name != "grant":
                outcomes[name] = run.outcome
                continue
        if stage == "first":
            run = engine.run_automation(auto, now=TICK)
            assert len(run.effects) == 1, run
            outcome = run.effects[0]
        else:
            step, = auto.effects
            key = engine.delivery_key(auto, stage, engine.alias_for(step, 0), manual=False, now=TICK)
            bound = step.model_copy(update={"config": {**step.config, engine.DELIVERY_KEY_KEY: key}})
            outcome = engine.default_dispatch(bound, auto)
        outcomes[name] = outcome.status
        if outcome.status in {"failed", "dispatch_error"}:
            print(name, outcome.message)
    outcomes["counts"] = {s.name: s.delivered for s in store.list_subscriptions()}
    outcomes["uses"] = {g.target_value: g.use_count for g in grants.list_grants()}


def verify(stage, signed, calls, outcomes, rows):
    paths = [p for p, _ in calls]
    assert all(r["delivery"] for r in rows if r["state"] == "departed"), "missing transport disposition"
    if signed:
        assert paths == (["/job"] if stage in ("first", "restore") else [])
        if stage == "first":
            assert "job no longer" in outcomes["job"]
        elif stage == "withdrawn":
            assert "resource.export" in outcomes["job"], outcomes
        else:
            assert outcomes["job"] == "executed"
        assert sum(r["delivery"] == "delivered" for r in rows) == int(stage in ("restore", "replay"))
        return
    assert sum(r["delivery"] == "uncertain" for r in rows) == 1
    if stage == "first":
        assert paths == ["/monitor", "/grant", "/unchanged", "/unchanged", "/chat", "/report", "/summary",
                         "/chat", "/ticket", "/bytes", "/complete", "/chat", "/ticket"], paths
        assert all(outcomes[name] == "held" for name in ("grant", "step", "report", "summary"))
        assert outcomes["unchanged"] == outcomes["file"] == "executed"
        assert b"%PDF" in dict(calls)["/bytes"]
        assert json.loads(dict(calls)["/complete"])["channel_id"] == "CFILE"
        fields = json.loads(dict(calls)["/monitor"])["attachments"][0]["fields"]
        assert any(f["title"] == "Observed" and f["value"].startswith("811 ") for f in fields), fields
        report = json.loads(dict(calls)["/report"])["headline"]
        messages = [json.loads(body) for path, body in calls if path == "/chat"]
        assert [m["channel"] for m in messages] == ["CSTEP", "CFILE", "CPARTIAL"]
        assert "Amount: 811 (" in report and all("Amount: 811 (" in m["text"] for m in messages[1:])
    elif stage == "withdrawn":
        assert not paths and outcomes["grant"] == "approval_required"
    elif stage == "restore":
        assert paths == ["/grant", "/chat", "/report", "/summary"], paths
        report = json.loads(dict(calls)["/report"])["headline"]
        assert "Amount: 113 (" in report and "Amount: 811 (" not in report
    else:
        assert not paths
    restored = int(stage in ("restore", "replay"))
    assert sum(r["delivery"] == "delivered" for r in rows) == 2 + 4 * restored
    assert outcomes["counts"] == {"report": restored, "summary": restored, "file": 1, "partial": 0}
    if stage != "withdrawn":
        assert outcomes["partial"] == "uncertain"
    assert outcomes["uses"]["unchanged"] == 1
    assert outcomes["uses"]["CSTEP"] == 1 + restored


if __name__ == "__main__":
    if (ROOT.parent != Path("/private/tmp") or not ROOT.name.startswith("px-XX.")
            or not Path(os.environ["HOME"]).resolve().is_relative_to(ROOT)
            or os.environ.get("PRAMANYX_SKIP_DOTENV") != "1" or not __debug__):
        raise SystemExit("Use an isolated px-XX scratch checkout and private HOME with dotenv disabled.")
    if len(sys.argv) == 1:
        exercise()
    else:
        worker(sys.argv[1], int(sys.argv[2]))
