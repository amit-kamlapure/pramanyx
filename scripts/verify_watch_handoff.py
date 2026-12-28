"""#47 signed Collab journey. Run only in a fresh code-only /private/tmp copy.

Use a disposable Next build on localhost:3047 pointing to the fixture API on
18447, or pass --web-port and --api-port to match the private build. Run from
the scratch source directory with isolated HOME, TMPDIR and PRAMANYX_STATE_DIR:

    .venv/bin/python -B scripts/verify_watch_handoff.py /private/tmp/<scratch>/captures \
        --web-port 3001 --api-port 18381

verify_signed provides the temporary issuer, SCIM readers and one API restart.
The only pre-existing message is a synthetic shared snapshot. Scheduler
availability is simulated for opt-in. No job runs or delivers a notification.
"""
import argparse
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

PEOPLE = ("starter47", "recipient47", "reader47")
STARTER, RECIPIENT, READER = ("user:" + name + "@example.invalid" for name in PEOPLE)
TITLE = "Review the daily revenue change"
NOTE = "The attribution label was corrected. The recorded revenue is unchanged."


def private_root():
    root = Path.cwd()
    if (not root.is_relative_to("/private/tmp") or not root.name.startswith("reader-scope-")
            or Path.home().resolve() != root or Path(os.environ["PRAMANYX_STATE_DIR"]).resolve() != root / "data"
            or os.getenv("PRAMANYX_SKIP_DOTENV") != "1" or os.getenv("PRAMANYX_REQUIRE_IDENTITY") != "1"
            or os.getenv("PRAMANYX_DEPLOYMENT_ORG") != "default" or sys.flags.optimize):
        raise RuntimeError("Requires a disposable signed reader fixture")
    os.environ.update(PRAMANYX_DISABLE_SCHEDULERS="1", PRAMANYX_EMBED_BACKEND="disabled",
                      PRAMANYX_LLM_MODEL_FETCH="0", PRAMANYX_RBAC_AUTO_BOOTSTRAP="0", TMPDIR=str(root))
    return root


def seed():
    root = private_root()
    import duckdb
    from fastapi import Request, Response
    from pramanyx.agent.bootstrap import register_agent_plugins
    from pramanyx.custom_agents.store import create_agent
    from pramanyx.db.registry import add_connection
    from pramanyx.evals.schedule_access import acting
    from pramanyx.ontology.models import OntologyGraph
    from pramanyx.ontology.store import save_ontology
    from pramanyx.rbac.store import assign_role
    from pramanyx.routers.record import channel_session
    from pramanyx.security.authz import Principal
    from pramanyx.semantic.metric_structure import compose
    from pramanyx.semantic.metrics import MetricDefinition, save_metric
    from pramanyx.slackbots import trading
    from pramanyx.workspace.store import ensure_default_workspace

    register_agent_plugins()
    for name in PEOPLE:
        assign_role("default", name + "@example.invalid", "analyst")
    with acting(("default", "default", STARTER, "")):
        ensure_default_workspace()
        path = root / "orders.duckdb"
        now = datetime.now(timezone.utc)
        with duckdb.connect(str(path)) as db:
            db.execute("CREATE TABLE orders(id INTEGER, ordered DATE, amount INTEGER, margin DOUBLE, converted DOUBLE)")
            db.executemany("INSERT INTO orders VALUES (?, ?, ?, 25, 1)",
                           [(i, now.date() - timedelta(days=i), amount) for i, amount in [(2, 100), (1, 120)]])
        cid = add_connection("Watch rehearsal", "duckdb", str(path), meta={"schema_name": "main"})
        columns = dict(id="INTEGER", ordered="DATE", amount="INTEGER", margin="DOUBLE", converted="DOUBLE")
        order = dict(id="Order", display_name="Order", source_tables=["orders"], identity_key="id",
                     grain_verified=True, properties={k: dict(name=k, data_type=v) for k, v in columns.items()})
        graph = OntologyGraph(connection_id=cid, schema_name="main", schema_fingerprint="orders",
                              entities={"Order": order})
        save_ontology(cid, "main", "orders", graph)
        for name, measure, unit in [(trading.REVENUE, "SUM(amount)", "USD"),
                                    (trading.MARGIN, "AVG(margin)", "Percent 0-100"),
                                    (trading.CONVERSION_METRIC, "AVG(converted)", "Ratio")]:
            save_metric(MetricDefinition(
                name=name, label=trading.LABELS[name], connection=cid, schema_name="main", tables=["orders"],
                source="orders", measure=measure, sql=compose(name, "orders", measure, []), unit=unit,
                time_column="orders.ordered", status="approved", version=1, approved_at=now.isoformat(),
                approved_by=STARTER.removeprefix("user:")))
        analyst = create_agent("Daily revenue", connection_id=cid, schema_scope="main", owner="default")
        revenue = trading.definitions(cid, "main")[trading.REVENUE]
        monitor = dict(connection=cid, schema="main", agent=analyst.id, filters={},
                       versions={"Revenue": revenue["version"]}, revenue_digest=revenue[trading.DEFINITION_HASH_KEY])
        snapshot = dict(at=now.isoformat(), scope="Daily revenue in USD", warnings=[], columns=[], rows=[],
                        figures=[dict(label="Revenue", value="$120", note="Latest completed UTC day")],
                        monitor=monitor)
        # Use the product's channel key. Never force the readers into one policy partition.
        principal = Principal(org_id="default", user_id=STARTER.removeprefix("user:"))
        request = Request({"type": "http", "headers": [], "state": {"principal": principal}})
        team = channel_session(cid, request, Response())[2]
        post = team._write("mission_post", "briefing47", dict(sender=team.who, channel="General",
                           text=TITLE, shared=dict(snapshot=snapshot)), team.subject)
        channel = team._channel_id("General")
        print(urlencode(dict(view="channels", workspace_id="default", conn=cid, missionChannel=channel,
                             missionMessage=f"{channel}.{post}")))


def disable_delivery():
    from pramanyx.pipeline import fabric_refresh
    from pramanyx.record import collab_watch

    def blocked(*args, **kwargs):
        raise AssertionError("Automatic work is forbidden in the handoff fixture")

    fabric_refresh.tick = collab_watch.dispatch = collab_watch.deliver = blocked
    fabric_refresh.available = lambda: True


if __name__ == "fixture_app":
    private_root()
    if urlsplit(os.environ["PRAMANYX_OIDC_ISSUER"]).hostname != "127.0.0.1":
        raise RuntimeError("Requires the disposable local issuer")
    disable_delivery()
    from pramanyx.api import app as app


def button(scope, name):
    return scope.get_by_role("button", name=name, exact=True)


def click_watch(page, scope, label, action, out):
    """Inspect only the response to this UI action. Never submit a watch request directly."""
    def matches(response):
        request = response.request
        path = urlsplit(response.url).path
        return (request.method == "POST" and "/catalog/fabric/collab/" in path and path.endswith("/watch")
                and request.post_data_json.get("action") == action)

    with page.expect_response(matches, timeout=30000) as received:
        button(scope, label).click(timeout=22000)
    response = received.value
    if not response.ok:
        alert = page.get_by_role("dialog", name="Watch & decide").get_by_role("alert").first
        alert.wait_for()
        page.screenshot(path=out / f"{action}-refused.png")
        raise AssertionError(f"{action} refused ({response.status}): {alert.inner_text()}")
    data = response.json()
    if data.get("status"):
        status = data["status"]
        assert status["attempts"] == 0 and status["checked"] is None and status["succeeded"] is None
        assert not any(row.get("automatic") for row in data["timeline"])
    return data


def open_watch(page, link, who, out):
    from playwright.sync_api import expect

    query = parse_qs(urlsplit(link).query)
    cid = query["conn"][0]
    source = query["missionMessage"][0].split(".", 1)[1]
    with page.expect_response(lambda r: r.request.method == "GET" and
                              urlsplit(r.url).path.endswith("/record/team-channels/" + cid), timeout=30000) as event:
        page.goto(link, timeout=55000)
    assert event.value.ok, f"{who} could not reopen the original team channel"
    room = event.value.json()
    assert room["by"] == who and not room["limited"]
    assert [p["id"] for p in room["posts"]] == [source], "Expected only the original shared briefing"
    thread = page.get_by_test_id("mission-thread").get_by_test_id("channel-thread").filter(has_text=TITLE)
    expect(thread).to_be_visible(timeout=20000)
    data = click_watch(page, thread, "Watch & decide", "open", out)
    panel = page.get_by_role("dialog", name="Watch & decide")
    expect(panel).to_contain_text("visible to this channel")
    expect(button(panel, "Refresh")).to_be_enabled()
    return panel, data


def incident(panel, actor, revision, note):
    from playwright.sync_api import expect

    card = panel.get_by_role("region", name="Incident evidence")
    expect(card).to_contain_text("Incident #1 · Open")
    expect(card).to_contain_text(f"Acknowledged by {STARTER} · #2")
    expect(card).to_contain_text(f"Correction by {actor} · #{revision}")
    expect(card).to_contain_text(note)
    expect(button(card, "Acknowledge")).to_have_count(0)
    expect(panel).to_contain_text("+20.00% · Alert threshold reached")


def correct(page, panel, actor, revision, note, out):
    from playwright.sync_api import expect

    button(panel, "Add correction").click()
    field = panel.get_by_label("Correction to breach #1")
    field.fill("   ")
    expect(button(panel, "Save correction")).to_be_disabled()
    field.fill(" " + note + " ")
    data = click_watch(page, panel, "Save correction", "correct", out)
    event = data["timeline"][-1]
    assert (event["actor"], event["revision"], event["correction"]) == (actor, revision, note)
    assert event["breach_revision"] == 1 and event["incident_id"] == data["incident"]["id"]
    assert data["incident"]["recovered_revision"] is None
    incident(panel, actor, revision, note)
    return data


def start(page, link, out):
    from playwright.sync_api import expect

    panel, empty = open_watch(page, link, STARTER, out)
    assert empty["timeline"] == [] and empty["mine"]
    preview = click_watch(page, panel, "Preview latest days", "preview", out)
    assert preview["reading"]["crossed"] and float(preview["reading"]["change"]) == 20
    expect(panel).to_contain_text("+20.00% · Alert threshold reached")
    started = click_watch(page, panel, "Start channel watch", "start", out)
    assert started["owner"] == STARTER and started["status"]["enabled"]
    assert started["timeline"][0]["reading"] == preview["reading"]
    expect(panel).to_contain_text("Owner · You")
    expect(button(panel, "Hand off watch")).to_be_enabled()
    click_watch(page, panel, "Acknowledge", "acknowledge", out)
    expect(panel).to_contain_text(f"Acknowledged by {STARTER} · #2")
    saved = correct(page, panel, STARTER, 3, NOTE, out)
    assert saved["status"] == started["status"]
    page.screenshot(path=out / "starter-correction.png")
    print("Starter acknowledged and corrected the open incident. No automatic checks.", flush=True)
    return saved


def offer(page, panel, out):
    from playwright.sync_api import expect

    button(panel, "Hand off watch").click()
    field = panel.get_by_label("Channel member’s sign-in ID")
    field.fill(STARTER.removeprefix("user:"))
    expect(button(panel, "Review handoff")).to_be_disabled()
    field.fill(RECIPIENT.removeprefix("user:"))
    button(panel, "Review handoff").click()
    expect(panel).to_contain_text(f"Offer control of this watch and its decisions to {RECIPIENT}?")
    page.screenshot(path=out / "offer-confirmation.png")
    result = click_watch(page, panel, "Confirm offer", "offer_handoff", out)
    assert result["mine"] and result["owner"] == STARTER and not result["handoff"]["can_accept"]
    expect(panel).to_contain_text(f"Handoff pending · {STARTER} → {RECIPIENT}")
    expect(button(panel, "Check now")).to_be_enabled()
    return result


def read_only(panel, owner):
    from playwright.sync_api import expect

    expect(panel).to_contain_text("Owner · " + owner)
    for label in ("Check now", "Stop watch", "Propose decision", "Acknowledge", "Add correction",
                  "Hand off watch", "Confirm takeover", "Cancel handoff"):
        expect(button(panel, label)).to_have_count(0)


def handoff(pages, link, saved, out):
    from playwright.sync_api import expect

    starter, recipient, reader = (pages[name] for name in PEOPLE)
    panel, reopened = open_watch(starter, link, STARTER, out)
    assert reopened["timeline"] == saved["timeline"] and reopened["status"] == saved["status"]
    incident(panel, STARTER, 3, NOTE)
    starter.screenshot(path=out / "reopened.png")
    print("Starter correction and original breach survived API restart.", flush=True)
    first = offer(starter, panel, out)
    cancelled = click_watch(starter, panel, "Cancel handoff", "cancel_handoff", out)
    assert cancelled["timeline"][-1]["offer_revision"] == first["revision"]
    pending = offer(starter, panel, out)
    assert pending["revision"] == 6 and pending["status"] == saved["status"]
    starter.screenshot(path=out / "pending.png")

    other, waiting = open_watch(reader, link, READER, out)
    assert waiting["timeline"] == pending["timeline"] and not waiting["handoff"]["can_accept"]
    read_only(other, STARTER)
    expect(button(other, "Review handoff")).to_have_count(0)
    reader.screenshot(path=out / "other-reader.png")
    control, offered = open_watch(recipient, link, RECIPIENT, out)
    assert offered["handoff"]["can_accept"] and offered["handoff"]["offer_revision"] == 6
    read_only(control, STARTER)
    button(control, "Review handoff").click()
    expect(control).to_contain_text("Future checks will use your current access.")
    recipient.screenshot(path=out / "takeover-confirmation.png")
    accepted = click_watch(recipient, control, "Confirm takeover", "accept_handoff", out)
    assert accepted["mine"] and accepted["owner"] == RECIPIENT
    assert accepted["status"] == {**saved["status"], "generation": 7}
    assert accepted["timeline"][-1]["from_owner"] == STARTER
    expect(control).to_contain_text("Owner · You")
    expect(button(control, "Check now")).to_be_enabled()
    note = "Confirmed the attribution change with the reporting team."
    corrected = correct(recipient, control, RECIPIENT, 8, note, out)
    assert corrected["timeline"][:3] == saved["timeline"]
    recipient.screenshot(path=out / "recipient-correction.png")
    refreshed = click_watch(starter, panel, "Refresh", "open", out)
    assert not refreshed["mine"] and refreshed["timeline"] == corrected["timeline"]
    read_only(panel, RECIPIENT)
    expect(button(panel, "Review handoff")).to_have_count(0)
    incident(panel, RECIPIENT, 8, note)
    starter.screenshot(path=out / "former-owner.png")
    other, current = open_watch(reader, link, READER, out)
    assert current["timeline"] == corrected["timeline"]
    read_only(other, RECIPIENT)
    incident(other, RECIPIENT, 8, note)
    other.get_by_text("Business Fabric history · 8", exact=True).click()
    for revision, text in [(3, NOTE), (7, f"{STARTER} → {RECIPIENT}"), (8, note)]:
        receipt = other.locator(f'details[data-revision="{revision}"]')
        receipt.locator("summary").click()
        expect(receipt.get_by_text(text, exact=True)).to_be_visible()
    reader.screenshot(path=out / "history.png")
    button(control, "Stop watch").click()
    stopped = click_watch(recipient, control, "Confirm stop", "stop", out)
    assert not stopped["status"]["enabled"] and stopped["incident"]["recovered_revision"] is None
    expect(control).to_contain_text("No recovery recorded")
    recipient.screenshot(path=out / "stopped.png")
    print("Confirmed cancellation, takeover, preserved corrections and stop. Only the source post remained.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--web-port", type=int, default=3047)
    parser.add_argument("--api-port", type=int, default=18447)
    args = parser.parse_args()
    ports = args.web_port, args.api_port
    if (not 1024 <= ports[0] <= 65535 or not 1024 <= ports[1] <= 65535 or ports[0] == ports[1]
            or ({3000, 3001, 8000, 18381}.intersection(ports) and ports != (3001, 18381))):
        parser.error("Use separate disposable ports or the private build pair 3001 and 18381")
    paths = [Path.cwd(), args.output.resolve(), *(Path(os.getenv(k, "/")).resolve()
             for k in ("HOME", "TMPDIR", "PRAMANYX_STATE_DIR"))]
    if (sys.flags.optimize or not all(Path("/private/tmp") in path.parents for path in paths)
            or Path(__file__).resolve().parents[1] != Path.cwd() or not Path(".venv").is_symlink()
            or args.output.exists() and any(args.output.iterdir())):
        parser.error("Use a fresh private scratch copy, isolated environment and empty capture directory")
    import verify_incremental_ui as ui
    import verify_reader_scope as lab

    lab.ORIGIN = ui.ORIGIN = f"http://localhost:{args.web_port}"
    lab.PORT = args.api_port
    pages = {}
    saved = None

    def check(page, query, name, unused, out):
        nonlocal saved
        pages[name] = page
        link = f"{lab.ORIGIN}/coworker?{query}"
        # SCIM provisioning and sign-in happen sequentially in verify_signed.
        if name == PEOPLE[-1]:
            if out.name == "initial":
                saved = start(pages[PEOPLE[0]], link, out)
            else:
                handoff(pages, link, saved, out)

    lab.verify_signed(args.output, __file__, "from verify_watch_handoff import seed; seed()",
                      dict.fromkeys(PEOPLE), check, fixture_app=__file__)


if __name__ == "__main__":
    main()
