"""Signed Chrome regression for a private copy of the application. See item 16 evidence for setup."""
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import httpx
from playwright.sync_api import expect, sync_playwright
from verify_incremental_ui import local_signing_keys

PRODUCTION = "--production" in sys.argv
WEB_PORT, API_PORT = (3001, 18381) if PRODUCTION else (3003, 18393)
WEB = f"http://localhost:{WEB_PORT}"
API = f"http://localhost:{API_PORT}"
ADMIN = "admin@example.invalid"
EDITOR = "orders@example.invalid"
PEER = "finance@example.invalid"
VIEWER = "reader@example.invalid"
PEOPLE = {EDITOR: "analyst", PEER: "analyst", VIEWER: "viewer", ADMIN: "owner"}
EXPECTED = {
    "Verified": ["Revenue", "Trend", "Snapshot", "Saved total", "Totals", "Alias", "Filter", "Monday briefing"],
    "Inferred": ["Unqualified"],
    "Unknown": ["Wildcard"],
}


def csv(field):
    return f"id,{field},other,placed\n1,12,4,2026-01-01\n2,15,3,2026-01-02\n"


def seed():
    """Only called by the disposable installation, before the API holds its store."""
    from pramanyx.agent.bootstrap import register_agent_plugins
    from pramanyx.briefing import guide
    from pramanyx.briefing.models import BriefSubscription
    from pramanyx.briefing.store import save_subscription
    from pramanyx.cards.models import StoredCard
    from pramanyx.cards.store import upsert_card
    from pramanyx.connectors.file.local_upload import LocalUploadConnection
    from pramanyx.control_plane.vending import migrate_uploads_to_org_layout
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.metastore.store import add_grant
    from pramanyx.notifications.models import ActionTrigger
    from pramanyx.notifications.store import save_trigger
    from pramanyx.org.context import set_actor, set_org_id, set_user_id
    from pramanyx.rbac.store import assign_role
    from pramanyx.savedquery.store import create_saved_query
    from pramanyx.semantic.answer_comparison import attribution
    from pramanyx.trust.lineage_edges import column_edges
    from pramanyx.workspace.context import set_workspace_id
    from pramanyx.workspace.store import DEFAULT_WORKSPACE_ID, ensure_default_workspace

    register_agent_plugins()
    set_org_id("default")
    # Run the API's first-boot migration before placing an org-scoped file.
    migrate_uploads_to_org_layout()
    ensure_default_workspace()
    set_workspace_id(DEFAULT_WORKSPACE_ID)
    for who, role in PEOPLE.items():
        assign_role("default", who, role)
        add_grant("user:" + who, "workspace:default", privilege="catalog_read",
                  source="explicit", org_id="default")
    set_user_id(EDITOR)
    set_actor(EDITOR)
    path = Path("orders.csv")
    path.write_text(csv("amount"))
    conn = "workspace"
    upload = LocalUploadConnection(connection_id=conn)
    try:
        upload.ingest_file(path)
    finally:
        upload.close()
    statement = "SELECT o.amount FROM main.orders AS o"
    for title, sql in [
        ("Totals", "SELECT SUM(amount) FROM main.orders"),
        ("Alias", statement),
        ("Filter", "SELECT id FROM main.orders WHERE amount > 5"),
        ("Unqualified", "SELECT amount FROM orders"),
        ("Wildcard", "SELECT * FROM main.orders"),
        ("Unrelated", "SELECT other FROM main.orders /* amount */"),
    ]:
        create_saved_query(conn, title, sql, owner=PEER if title == "Alias" else EDITOR)
    for title, scope, ref in [("Revenue", "user", EDITOR), ("Trend", "connection", conn)]:
        upsert_card(StoredCard(connection_id=conn, scope=scope, scope_ref=ref,
                               title=title, kind="chart", sql=statement))
    Ledger.default().artifact_write(
        "chat_answer", "private-orders", {"question": "Saved total", **attribution(None, None, "")},
        conn_id=conn, lineage=column_edges([statement], dialect="duckdb"),
    )
    check = guide.Check(id="total", label="Total", sql="SUM(amount)", tables=["main.orders"],
                        time_column="main.orders.placed")
    guide.save(conn, "main", guide.BriefingGuide(checks=[check]), by=EDITOR, publish=True)
    save_trigger(ActionTrigger("East", "East review group", "webhook", "https://fixture.invalid/private-East", {}))
    save_subscription(BriefSubscription(conn_id=conn, name="Monday briefing", content="briefing",
                                        period="week", schema_name="main", enabled=True,
                                        trigger_id="East", workspace_id="default"), created_by=ADMIN)


def offline_fonts(root):
    """Use only the copied local Next font faces, without contacting the font provider."""
    fonts = Path("fonts").resolve()
    faces = {}
    for family in ["Inter", "JetBrains Mono", "Source Sans 3"]:
        css = next(fonts.glob("*google_" + family.lower().replace(" ", "_") + "_*single.css")).read_text()
        blocks = []
        for face in re.findall(r"@font-face\s*\{[^}]+\}", css):
            url = re.search(r'url\("\.\./media/([\w.-]+\.woff2)"\)', face)
            if url and ".p." in url[1]:
                file = fonts / url[1]
                assert file.is_file()
                blocks.append("/* latin */\n" + face.replace(url[0], f"url({file})"))
        assert blocks, family
        faces[family] = "\n".join(blocks)
    module = root / "fonts.cjs"
    module.write_text("const css = " + json.dumps(faces) + ";\n" +
                      "module.exports = new Proxy({}, { get(_, url) { return css[new URL(url).searchParams.get('family').split(':')[0]] } });")
    return str(module)


@contextmanager
def server(root, name, command, cwd, env, ready):
    log = root / (name + ".log")
    with log.open("w") as stream:
        proc = subprocess.Popen(command, cwd=cwd, env=env, stdout=stream, stderr=stream)
        try:
            deadline = time.monotonic() + 100
            while ready not in log.read_text():
                if proc.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError(log.read_text()[-1400:])
                time.sleep(.2)
            print("Started", name, proc.pid, flush=True)
            yield
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            print("Stopped", name, proc.pid, flush=True)


def button(page, name):
    return page.get_by_role("button", name=name, exact=True)


def sign_in(browser, person, credential):
    page = browser.new_page(viewport={"width": 1440, "height": 1300}, service_workers="block")
    page.set_default_timeout(45000)
    page.set_default_navigation_timeout(180000)
    page.context.route("**/*", lambda route: route.continue_()
                       if route.request.url.startswith((WEB + "/", API + "/")) else route.abort())
    page.goto(WEB + "/pipelines?conn=workspace", timeout=300000, wait_until="domcontentloaded")
    button(page, "Sign in").first.click(timeout=45000)
    page.get_by_label("ID token").fill(credential(person))
    with page.expect_response(API + "/auth/session") as session:
        button(page, "Continue").click()
    assert session.value.ok, session.value.status
    identity = page.get_by_title(person, exact=True)
    if person == VIEWER:
        identity = identity.or_(page.get_by_text("This page isn’t available in your profile.", exact=True))
    expect(identity).to_be_visible(timeout=90000)
    print("Signed in", PEOPLE[person], person, flush=True)
    return page


def open_review(page, create=False):
    page.goto(WEB + "/pipelines?conn=workspace", wait_until="domcontentloaded")
    summary = page.get_by_text("Review schema changes", exact=True)
    if create:
        expect(page.get_by_label("Table", exact=True)).to_contain_text("main.orders")
        expect(page.get_by_label("Value to sum", exact=True)).to_contain_text("amount")
        page.get_by_label("Pipeline name").fill("Snapshot")
        button(page, "Create pipeline").click()
    if create:
        button(page, "New pipeline").click()
    else:
        button(page, "New pipeline").or_(summary).first.wait_for()
        if button(page, "New pipeline").is_visible():
            button(page, "New pipeline").click()
    summary.click()
    page.get_by_label("Previous field", exact=True).fill("amount")
    page.get_by_label("New field (optional)", exact=True).fill("net_amount")
    return act(page, "Preview rename", "preview")


def act(page, label, action):
    endpoint = API + "/pipelines/workspace/schema-impact/" + action
    with page.expect_response(lambda r: r.url == endpoint and r.request.method == "POST") as event:
        button(page, label).click()
    response = event.value
    assert response.ok, (action, response.status)
    expect(button(page, "Preview rename")).to_be_enabled()
    return response.json()


def region(page):
    return page.get_by_role("region", name="Schema impact", exact=True)


def verify(page, report, acknowledged, path):
    panel = region(page)
    expect(panel).to_contain_text("Owner acknowledgements are optional")
    expect(panel).to_contain_text("The change can still proceed")
    expect(panel).to_contain_text("amount present in main.orders")
    expect(panel).not_to_contain_text("Unrelated")
    expect(panel.locator("li strong")).to_have_count(10)
    expect(panel.get_by_text("id · None", exact=True)).to_be_visible()
    for level, names in EXPECTED.items():
        group = panel.get_by_role("heading", name=f"{level} ({len(names)})", exact=True).locator("..")
        assert sorted(group.locator("li strong").all_inner_texts()) == sorted(names), group.inner_text()
    assert report["present"] and not report["collision"] and not report["warnings"] and not report["acknowledged"]
    assert {row["name"] for row in report["consumers"] if row["acknowledged_at"]} == set(acknowledged)
    for row in report["consumers"]:
        item = panel.get_by_role("listitem").filter(has=page.get_by_text(row["name"], exact=True))
        expect(item).to_contain_text(row["kind"])
        if row["name"] in acknowledged:
            expect(item).to_contain_text("Owner acknowledged.")
        else:
            expect(item).not_to_contain_text("Owner acknowledged.")
    for name in ("Alias", "Wildcard", "Monday briefing", "Trend", *acknowledged):
        expect(button(panel, "Acknowledge " + name)).to_have_count(0)
    panel.screenshot(path=path)
    print(path.name, "8 verified / 1 inferred / 1 unknown. Acknowledged", sorted(acknowledged), flush=True)


def replace(page, field):
    page.goto(WEB + "/?tab=catalog&conn=workspace", wait_until="domcontentloaded")
    button(page, "Add").first.click()
    page.get_by_text("Create or modify table", exact=True).click()
    page.get_by_text(re.compile(r"^Tables in Workspace\b")).wait_for()
    drop = page.get_by_text("Drop files here or click to browse", exact=True)
    with page.expect_file_chooser() as event:
        drop.click()
    event.value.set_files({"name": "orders.csv", "mimeType": "text/csv", "buffer": csv(field).encode()})
    expect(page.get_by_placeholder("orders", exact=True)).to_have_value("orders")
    button(page, "Replace table").click()
    expect(drop).to_be_visible(timeout=35000)
    print("Replaced synthetic orders CSV with", field, flush=True)


def checkpoint(report):
    return {
        "revision": report["revision"],
        "impacts": {row["name"]: row["level"] for row in report["consumers"]},
        "acknowledgements": {row["name"]: row["acknowledged_at"]
                             for row in report["consumers"] if row["acknowledged_at"]},
    }


def journey(pages, cycle, out, record):
    editor, peer, viewer, admin = [pages[who] for who in PEOPLE]
    viewer.goto(WEB + "/pipelines?conn=workspace", wait_until="domcontentloaded")
    expect(viewer.get_by_text(re.compile("Your role cannot access pipelines|This page isn’t available in your profile"))).to_be_visible()
    denial = viewer.request.post(API + "/pipelines/workspace/schema-impact/preview",
                                 headers={"X-Pramanyx-Workspace": "default"},
                                 data={"table": "main.orders", "field": "amount", "replacement": "net_amount"})
    assert denial.status == 403, denial.status
    expect(viewer.get_by_text("Review schema changes", exact=True)).to_have_count(0)
    viewer.screenshot(path=out / f"{cycle}-viewer.png")
    print("Viewer denied", cycle, flush=True)
    report = open_review(editor, create=cycle == "initial")
    if cycle == "initial":
        verify(editor, report, [], out / "initial.png")
        report = act(editor, "Acknowledge Totals", "acknowledge")
        verify(editor, report, ["Totals"], out / "owner.png")
    else:
        verify(editor, report, ["Totals", "Alias", "Monday briefing"] if cycle == "restart" else [], out / f"{cycle}.png")
        record[cycle] = checkpoint(report)
        prior = "initial" if cycle == "restart" else "rollback"
        assert record[cycle] == record[prior], f"Unexpected review change after {prior}"
    peer_report = open_review(peer)
    expect(region(peer)).to_contain_text("Verified (5)")
    for private in ("Revenue", "Saved total", "Snapshot"):
        expect(region(peer).get_by_text(private, exact=True)).to_have_count(0)
    expect(button(peer, "Acknowledge Totals")).to_have_count(0)
    if cycle == "initial":
        expect(region(peer)).to_contain_text("Owner acknowledged.")
        schedule = WEB + "/?tab=intelligence&schedule=1&conn=workspace"
        admin.goto(schedule)
        button(admin, "Review approval").click()
        admin.get_by_label("Publication owner").fill(PEER)
        button(admin, "Assign owner").click()
        expect(admin.get_by_text("Awaiting approval · " + PEER, exact=True)).to_be_visible()
        pending = act(peer, "Preview rename", "preview")
        item = next(r for r in pending["consumers"] if r["name"] == "Monday briefing")
        assert item["owner"] == "you" and not item["can_acknowledge"]
        expect(region(peer)).to_contain_text("Approve the current schedule")
        peer.goto(schedule)
        button(peer, "Review approval").click()
        button(peer, "Approve schedule").click()
        expect(peer.get_by_role("region", name="Schedule approval")).to_contain_text("Approved for this scope")
        open_review(peer)
        act(peer, "Acknowledge Monday briefing", "acknowledge")
        peer_report = act(peer, "Acknowledge Alias", "acknowledge")
    expected = set() if cycle == "regenerated" else {"Totals", "Alias", "Monday briefing"}
    assert {r["name"] for r in peer_report["consumers"] if r["acknowledged_at"]} == expected
    expect(region(peer).get_by_text("Owner acknowledged.", exact=False)).to_have_count(len(expected))
    region(peer).screenshot(path=out / f"{cycle}-peer.png")
    if cycle == "initial":
        both = act(editor, "Preview rename", "preview")
        verify(editor, both, expected, out / "both.png")
        record[cycle] = checkpoint(both)
    expect(button(editor,"Record exception")).to_have_count(0)
    admin_report = open_review(admin)
    assert admin_report["unresolved"]
    if cycle == "initial":
        refused = editor.request.post(API + "/pipelines/workspace/schema-impact/exception",
                                    headers={"X-Pramanyx-Workspace":"default"},
                                    data={"table":"main.orders","field":"amount","replacement":"net_amount",
                                          "revision":report["revision"]})
        assert refused.status == 403, refused.status
        noted = act(admin, "Record exception", "exception")
        assert noted["exception_at"] and not noted["acknowledged"]
        assert noted["consumers"] == admin_report["consumers"]
        record["exception_at"] = noted["exception_at"]
        expect(region(admin)).to_contain_text("Exception recorded")
        region(admin).screenshot(path=out / "advisory.png")
    elif cycle == "restart":
        assert admin_report["exception_at"] == record["exception_at"]
        expect(region(admin)).to_contain_text("Exception recorded")
    else:
        assert not admin_report["exception_at"]
        expect(button(admin,"Record exception")).to_be_visible()
    if cycle == "restart":
        replace(editor, "net_amount")
        missing = open_review(editor)
        assert not missing["present"] and missing["collision"]
        expect(region(editor)).to_contain_text("amount missing from main.orders")
        expect(region(editor).get_by_role("button")).to_have_count(0)
        region(editor).screenshot(path=out / "renamed.png")
        replace(editor, "amount")
        restored = open_review(editor)
        expect(region(editor)).to_contain_text("amount present in main.orders")
        assert restored["revision"] != record["initial"]["revision"]
        assert not any(row["acknowledged_at"] for row in restored["consumers"])
        fresh = act(editor, "Regenerate after rollback", "regenerate")
        assert fresh["revision"] != restored["revision"]
        expect(region(editor)).to_contain_text("Impact regenerated")
        verify(editor, fresh, [], out / "rollback.png")
        record["rollback"] = checkpoint(fresh)
        assert fresh["revision"] != record["initial"]["revision"]
    for page in pages.values():
        page.goto("about:blank")
    print("PASS", cycle, flush=True)


def run(out):
    expect.set_options(timeout=30000)
    checkout = Path.cwd().resolve()
    if not checkout.is_relative_to("/private/tmp") or (checkout / "web/node_modules").is_symlink():
        raise RuntimeError("Run only in an isolated /private/tmp checkout with its own web copy.")
    for port in (WEB_PORT, API_PORT):
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", port))
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="signed-", dir=checkout) as temp:
        root = Path(temp)
        # The application probes model services even with schedulers off.
        # Apply the same network boundary to the seeder and every API start.
        (root / "sitecustomize.py").write_text("""
import os, sys
from urllib.parse import urlsplit
issuer = urlsplit(os.getenv("PRAMANYX_OIDC_ISSUER", ""))
def local_only(event, args):
    if event == "socket.getaddrinfo" and args[0] not in ("127.0.0.1", "::1", "localhost", None):
        raise PermissionError("External lookup blocked")
    if event == "socket.connect" and args[1] != ("127.0.0.1", issuer.port):
        raise PermissionError("Only the disposable signing provider is reachable")
sys.addaudithook(local_only)
sys.schema_impact_isolated = True
""")
        shutil.copytree("pramanyx", root / "pramanyx", ignore=shutil.ignore_patterns(
            "__pycache__", "*.db*", "*.sqlite*", "*.duckdb*", ".env*"))
        (root / "data").mkdir()
        env = dict(PATH=os.environ["PATH"], HOME=str(checkout / "home"), TMPDIR=temp, PYTHONPATH=temp,
                   PRAMANYX_STATE_DIR=str(root / "data"), PRAMANYX_SKIP_DOTENV="1",
                   PRAMANYX_DISABLE_SCHEDULERS="1", PRAMANYX_REQUIRE_IDENTITY="1",
                   PRAMANYX_EMBED_BACKEND="disabled", OLLAMA_BASE_URL="http://127.0.0.1:1/v1",
                   PRAMANYX_DEPLOYMENT_ORG="default", PRAMANYX_SCIM_REQUIRED="1",
                   PRAMANYX_PORT=str(API_PORT), PRAMANYX_CORS_ORIGINS=WEB,
                   NO_PROXY="localhost,127.0.0.1", HTTPS_PROXY="http://127.0.0.1:1", HTTP_PROXY="http://127.0.0.1:1")
        web_env = dict(env, NEXT_PUBLIC_API_URL=API, NEXT_PUBLIC_SITE_URL=WEB, NEXT_TELEMETRY_DISABLED="1",
                       npm_config_offline="true", NODE_USE_ENV_PROXY="1")
        if not PRODUCTION:
            web_env["NEXT_FONT_GOOGLE_MOCKED_RESPONSES"] = offline_fonts(root)
        guard = "import sys; assert sys.schema_impact_isolated; "
        seed_code = guard + "sys.path.append(sys.argv[1]); from verify_schema_impact import seed; seed()"
        subprocess.run([sys.executable, "-c", seed_code, str(checkout / "scripts")], cwd=root, env=env, check=True)
        mode = ["start"] if PRODUCTION else ["dev", "--webpack"]
        web = ["node", "node_modules/next/dist/bin/next", *mode, "--hostname", "127.0.0.1", "--port", str(WEB_PORT)]
        api = [sys.executable, "-c", guard + "import uvicorn; uvicorn.main()", "pramanyx.api:app",
               "--host", "127.0.0.1", "--port", str(API_PORT),
               "--timeout-graceful-shutdown", "4"]
        with (server(root, "web", web, checkout / "web", web_env, "Ready in"),
              local_signing_keys(root) as (issuer, credential), sync_playwright() as p):
            key = secrets.token_urlsafe(40)
            env.update(PRAMANYX_OIDC_ISSUER=issuer, PRAMANYX_OIDC_AUDIENCE="pipeline-ui",
                       PRAMANYX_OIDC_ORG_CLAIM="tenant", PRAMANYX_SCIM_TOKEN=key,
                       SSL_CERT_FILE=str(root / "issuer.pem"), REQUESTS_CA_BUNDLE=str(root / "issuer.pem"))
            browser = p.chromium.launch(channel="chrome", headless=True, args=[
                "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1"])
            print("Chrome", browser.version, flush=True)
            record = {"chrome": browser.version}
            pages = {}
            try:
                for cycle in ("initial", "restart", "regenerated"):
                    with server(root, cycle, api, root, env, "Uvicorn running on"):
                        if not pages:
                            for who in PEOPLE:
                                httpx.post(API + "/scim/v2/Users", trust_env=False,
                                           headers={"Authorization": "Bearer " + key},
                                           json={"userName": who, "active": True}).raise_for_status()
                            time.sleep(1.1)
                            for who in PEOPLE:
                                pages[who] = sign_in(browser, who, credential)
                        journey(pages, cycle, out, record)
                (out / "reviews.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
            except Exception:
                for who, page in pages.items():
                    if not page.get_by_label("ID token").count():
                        print(who, page.locator("body").inner_text()[-1250:], flush=True)
                raise
            finally:
                browser.close()


if __name__ == "__main__":
    run(Path(sys.argv[1]))
