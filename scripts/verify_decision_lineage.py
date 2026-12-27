"""Item 21. Run from a disposable /private/tmp checkout with its own web copy.

Use the installed Chrome and temporary loopback issuer. No provider, SMTP,
webhook or customer connection is needed. The second pass starts fresh API,
Next and browser processes against the first pass's disposable ledger.
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import signal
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

ROOT = Path(__file__).resolve().parents[1]
WEB = "http://127.0.0.1:3002"
API = "http://127.0.0.1:18391"
AUTHOR = "analyst@example.invalid"
PEER = "reviewer@example.invalid"
PRIVATE = "SEALED-MESSAGE-21"
QUESTION = "Extend the North promotion?"
COLUMNS = {"shop.orders.amount", "shop.orders.region", "shop.refunds.amount"}


def prepare():
    """Only called in the empty installation, before the first server start."""
    import duckdb
    from pramanyx.db.registry import add_connection
    from pramanyx.identity import provisioning
    from pramanyx.metastore.store import add_grant
    from pramanyx.rbac.store import assign_role
    from pramanyx.workspace.store import ensure_default_workspace

    ensure_default_workspace()
    people = {}
    for user in (AUTHOR, PEER):
        assign_role("default", user, "analyst")
        add_grant("user:" + user, "workspace:default", privilege="catalog_read",
                  source="explicit", org_id="default")
        people[user] = provisioning.save("default", {"email": user, "active": True})["resource_id"]
    path = Path("promotion.duckdb").resolve()
    with duckdb.connect(str(path)) as db:
        db.execute("CREATE SCHEMA shop")
        db.execute("CREATE TABLE shop.orders AS SELECT * FROM (VALUES ('North', 90),"
                   " ('South', 30), ('North', 70)) AS t(region, amount)")
        db.execute("CREATE TABLE shop.refunds AS SELECT 15 AS amount")
    return add_connection("Promotion study", "duckdb", str(path)), people[PEER]


def seed(connection, tokens):
    """Fixture receipts for two executed queries and one synthetic sealed reply."""
    import duckdb
    from fastapi import Request, Response
    from pramanyx.agent.bootstrap import register_agent_plugins
    from pramanyx.evals.schedule_access import acting
    from pramanyx.kernel.ledger import CHAT_ANSWER_KIND, Ledger
    from pramanyx.record import private_channels, writers
    from pramanyx.record.byproducts import declare_decision
    from pramanyx.security import oidc
    from pramanyx.security.authz import Principal
    from pramanyx.semantic.answer_comparison import attribution
    from pramanyx.trust.lineage_edges import column_edges
    from pramanyx.workspace.store import list_workspaces

    register_agent_plugins()
    # Managed conversations require both directory entries to have verified subjects.
    for who in (AUTHOR, PEER):
        principal = oidc.resolve_verified("Bearer " + tokens[who])
        assert principal.user_id == who and principal.org_id == "default"
    workspace = next(w.id for w in list_workspaces() if w.is_default)
    claims, receipts = [], []
    readings = [
        ("orders", "SELECT SUM(o.amount) FROM shop.orders o WHERE o.region = 'North'", 160),
        ("refunds", "SELECT SUM(amount) FROM shop.refunds", 15),
    ]
    with acting(("default", workspace, "user:" + AUTHOR, "")), duckdb.connect("promotion.duckdb", read_only=True) as db:
        for name, sql, expected in readings:
            assert db.execute(sql).fetchone() == (expected,)
            key = f"chat:{connection}:promotion-{name}"
            edges = [("source_sql", "sql", sql), *column_edges([sql], dialect="duckdb")]
            if name == "orders":
                edges.append(("metric_used", "metric:order_value", "Synthetic order total"))
            title = f"Promotion {name} · {expected}"
            rid = Ledger.default().artifact_write(
                CHAT_ANSWER_KIND, key, {**attribution(None, "", "ask_panel"), "sql": sql,
                                        "headline": title, "chart_type": "counter"},
                conn_id=connection, lineage=edges)
            receipts.append(rid)
            claims.append(writers.book_answer_observation(
                kind=CHAT_ANSWER_KIND, natural_key=key, receipt_id=rid,
                connection_id=connection, question=QUESTION, headline=title, sql=sql))
        assert all(claims)
        did = declare_decision(question=QUESTION, chosen="Extend for one week", decided_by="user:" + AUTHOR,
                               connection_id=connection, relied_on=claims, review_on="2030-01-01")
        request = Request({"type": "http", "headers": []})
        request.state.principal = Principal(org_id="default", user_id=AUTHOR)
        inbox = private_channels._inbox(connection, request, Response())
        thread = inbox.start(private_channels.StartConversation(members=["user:" + PEER], title=PRIVATE))
        room = private_channels.private_session(connection, thread, request, Response())
        parent = room._write("mission_post", "question", dict(sender=room.who, text=PRIVATE), thread)
        room._write("mission_post", "answer-question", dict(agent="synthetic", answer_to=parent,
                    text=PRIVATE, details=PRIVATE, receipt=receipts[0]), thread)
        return dict(connection=connection, decision=did, receipts=receipts, claims=claims)


@contextmanager
def server(command, cwd, env, log, ready):
    """Own a separate process group so Next's child also exits on failure."""
    with log.open("w") as stream:
        proc = subprocess.Popen(command, cwd=cwd, env=env, stdout=stream, stderr=stream, start_new_session=True)
        try:
            deadline = time.monotonic() + 100
            while ready not in log.read_text():
                if proc.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError(log.read_text()[-1400:])
                time.sleep(0.3)
            print("Started", log.stem, proc.pid, flush=True)
            yield proc.pid
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGTERM)
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait(timeout=8)
            print("Stopped", log.stem, proc.pid, flush=True)


def sign_in(browser, who, credential):
    page = browser.new_page(viewport={"width": 1460, "height": 1060}, service_workers="block")
    page.set_default_timeout(45000)
    page.route("**/*", lambda route: route.continue_() if route.request.url.startswith((WEB + "/", API + "/"))
               else route.abort())
    page.goto(WEB + "/?tab=record&layer=decisions", wait_until="commit", timeout=300000)
    page.get_by_role("button", name="Sign in", exact=True).first.click(timeout=120000)
    page.get_by_label("ID token").fill(credential(who))
    page.get_by_role("button", name="Continue", exact=True).click()
    # Sign-in reloads the shell. A cold dev compilation can outlast a normal API timeout.
    expect(page.get_by_title(who, exact=True)).to_be_visible(timeout=150000)
    print("Signed in", who, flush=True)
    return page


def review(page, fixture, out, *, restricted=False, restart=False):
    decision = fixture["decision"]
    page.goto(f"{WEB}/?tab=record&layer=decisions&conn={fixture['connection']}&id={decision}",
              wait_until="commit", timeout=150000)
    page.get_by_role("button", name="Review evidence", exact=True).click(timeout=120000)
    dialog = page.get_by_role("dialog", name="Review evidence")
    expect(dialog).to_contain_text(QUESTION)
    pane = dialog.get_by_role("region", name="Decision lineage")

    def click(name, suffix="", method="GET"):
        url = f"{API}/record/decisions/{decision}/lineage" + suffix
        with page.expect_response(lambda r: r.request.method == method and r.url.split("?")[0] == url) as response:
            pane.get_by_role("button", name=name, exact=True).click()
        reply = response.value
        assert reply.status == 200, (method, suffix, reply.status)
        assert "no-store" in reply.headers.get("cache-control", "")
        assert PRIVATE not in reply.text() and "SELECT " not in reply.text()
        expect(pane.get_by_text("Checking lineage…")).to_have_count(0)
        expect(dialog).not_to_contain_text(PRIVATE)
        body = reply.json()
        assert not body["truncated"]
        return body

    graph = click("Trace source columns")
    if restricted:
        expect(pane).to_contain_text("No source columns are available")
        assert not graph["saved"] and not any(r in str(graph) for r in fixture["receipts"])
        assert all(c not in str(graph) for c in COLUMNS)
        dialog.screenshot(path=out / "other-reader.png")
        print("Second signed-in reader cannot open the author's receipt lineage.", flush=True)
        return
    expect(pane).to_contain_text("Choose a source column")
    assert graph["root"] == "decision:" + decision and graph["saved"] == restart
    assert {e["source"][7:]: e["status"] for e in graph["edges"] if e["relation"] == "reads"} == {
        "shop.orders.amount": "verified", "shop.orders.region": "verified", "shop.refunds.amount": "inferred",
    }
    assert all(not e["target"].startswith("recipient:") for e in graph["edges"])
    assert all(ref in str(graph["edges"]) for ref in fixture["claims"] + fixture["receipts"])
    for word in ("Missing", "Inferred", "Verified", "Metric · order_value", "Chart type · counter",
                 "Input version unavailable", "SQL transformation", *COLUMNS):
        expect(pane).to_contain_text(word)
    if not restart:
        saved = click("Save lineage", method="POST")
        assert saved["saved"] and saved["edges"] == graph["edges"]
    expect(pane).to_contain_text("Lineage saved without recipients")
    dialog.screenshot(path=out / "sources.png")
    (out / "graph.json").write_text(json.dumps(graph, indent=2) + "\n")
    print("Sources", decision, sorted(COLUMNS), "already saved", graph["saved"], flush=True)

    def reverse(column, shared):
        data = click(column, "/recipients")
        expect(pane).to_contain_text("Recipients for " + column)
        recipients = [e for e in data["edges"] if e["target"].startswith("recipient:")]
        if shared:
            assert recipients == [dict(source="answer:" + fixture["receipts"][0], target="recipient:" + PEER,
                                       status="verified", relation="shared_answer")]
            expect(pane).to_contain_text(PEER)
        else:
            assert not recipients and PEER not in str(data)
            expect(pane).not_to_contain_text(PEER)
            expect(pane).to_contain_text("No eligible recipients")
        print(column, "eligible recipients", len(recipients), flush=True)

    reverse("shop.orders.amount", True)
    dialog.screenshot(path=out / "recipients.png")
    reverse("shop.refunds.amount", False)
    dialog.screenshot(path=out / "refunds.png")
    reverse("shop.orders.region", True)
    return reverse


def check_ports():
    for port in (3002, 18391):
        with socket.socket() as sock:
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                raise RuntimeError(f"Port {port} is already occupied")


def run(output):
    if not ROOT.is_relative_to(Path("/private/tmp")) or (ROOT / "web/node_modules").is_symlink():
        raise RuntimeError("Use a disposable /private/tmp checkout with its own web dependencies.")
    check_ports()
    output.mkdir(parents=True)
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        root = Path(tmp)
        shutil.copytree(ROOT / "pramanyx", root / "pramanyx",
                        ignore=shutil.ignore_patterns("__pycache__", "*.db*", "*.duckdb*", ".env*"))
        (root / "data").mkdir()
        # Backend and fixture processes may connect only to our ephemeral issuer.
        (root / "sitecustomize.py").write_text("""
import os, sys
from urllib.parse import urlsplit
issuer = urlsplit(os.environ["PRAMANYX_OIDC_ISSUER"])
def local(event, args):
    if event == "socket.getaddrinfo" and args[0] not in ("127.0.0.1", "localhost", "::1", None):
        raise PermissionError("Only loopback is permitted")
    if event == "socket.connect" and args[1] != ("127.0.0.1", issuer.port):
        raise PermissionError("Only the temporary issuer is permitted")
sys.addaudithook(local)
""")
        web = ROOT / "web"
        # Next's offline font hook reads only cached Latin files, or a system fallback.
        fonts = root / "fonts.cjs"
        fonts.write_text("""
module.exports = new Proxy({}, {get(_, url) {
  const name = new URL(url).searchParams.get("family").split(":")[0];
  const file = process.cwd() + "/../" + name.replaceAll(" ", "") + ".woff2";
  const src = require("fs").existsSync(file) ? "url(" + file + ") format('woff2')" : "local('Arial')";
  return "/* latin */\\n@font-face { font-family: '" + name + "'; font-weight: 100 900; src: " + src + "; }";
}});
""")
        common = dict(PATH=os.environ["PATH"], HOME=tmp, TMPDIR=tmp, NO_PROXY="127.0.0.1,localhost,::1",
                      HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1")
        web_env = dict(common, NEXT_PUBLIC_API_URL=API, NEXT_PUBLIC_SITE_URL=WEB, NEXT_TELEMETRY_DISABLED="1",
                       NEXT_FONT_GOOGLE_MOCKED_RESPONSES=str(fonts), NODE_USE_ENV_PROXY="1",
                       npm_config_offline="true")
        key = secrets.token_urlsafe(40)
        with local_signing_keys(root) as (issuer, credential), sync_playwright() as p:
            env = dict(common, PYTHONPATH=os.pathsep.join((tmp, str(ROOT / "scripts"))),
                       PRAMANYX_SKIP_DOTENV="1", PRAMANYX_STATE_DIR=str(root / "data"),
                       PRAMANYX_DISABLE_SCHEDULERS="1", PRAMANYX_REQUIRE_IDENTITY="1",
                       PRAMANYX_EMBED_BACKEND="disabled",
                       OLLAMA_BASE_URL="http://127.0.0.1:1/v1",
                       PRAMANYX_OIDC_ISSUER=issuer, PRAMANYX_OIDC_AUDIENCE="pipeline-ui",
                       PRAMANYX_OIDC_ORG_CLAIM="tenant", SSL_CERT_FILE=str(root / "issuer.pem"),
                       REQUESTS_CA_BUNDLE=str(root / "issuer.pem"),
                       PRAMANYX_DEPLOYMENT_ORG="default", PRAMANYX_SCIM_TOKEN=key,
                       PRAMANYX_PORT="18391", PRAMANYX_CORS_ORIGINS=WEB)

            def fixture_call(name, *args):
                code = (f"import verify_decision_lineage as v, json, sys; "
                        f"print(json.dumps(v.{name}(*json.load(sys.stdin))))")
                return json.loads(subprocess.check_output([sys.executable, "-c", code],
                                  input=json.dumps(args), cwd=root, env=env, text=True).strip().splitlines()[-1])

            # Keep all direct store access outside the server lifetime. Provisioned
            # accounts require a credential issued after the creation second.
            connection, peer_id = fixture_call("prepare")
            time.sleep(1.1)
            fixture = fixture_call("seed", connection, {who: credential(who) for who in (AUTHOR, PEER)})
            with httpx.Client(base_url=API + "/scim/v2/", trust_env=False,
                              headers={"Authorization": "Bearer " + key}) as directory:
                for cycle in ("initial", "restart"):
                    out = output / cycle
                    out.mkdir()
                    with (
                        server([sys.executable, "-m", "uvicorn", "pramanyx.api:app", "--host", "127.0.0.1",
                                "--port", "18391", "--timeout-graceful-shutdown", "4"], root, env,
                               root / f"api-{cycle}.log", "Uvicorn running on"),
                        server(["node", "node_modules/next/dist/bin/next", "dev", "--webpack",
                                "--hostname", "127.0.0.1", "--port", "3002"], web, web_env,
                               root / f"web-{cycle}.log", "Ready in"),
                    ):
                        browser = p.chromium.launch(channel="chrome", headless=True, args=[
                            "--disable-background-networking", "--disable-component-update", "--no-proxy-server",
                            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost"])
                        print(cycle, "Chrome", browser.version, flush=True)
                        try:
                            pages = {who: sign_in(browser, who, credential) for who in (AUTHOR, PEER)}
                            reverse = review(pages[AUTHOR], fixture, out, restart=cycle == "restart")
                            review(pages[PEER], fixture, out, restricted=True)
                            if cycle == "restart":
                                directory.patch("Users/" + peer_id, json={"Operations": [
                                    {"op": "replace", "path": "active", "value": False}]}).raise_for_status()
                                reverse("shop.orders.region", False)
                                pages[AUTHOR].get_by_role("dialog", name="Review evidence").screenshot(
                                    path=out / "suspended.png")
                                print("Suspension removed the reviewer on the next lookup.", flush=True)
                        except Exception:
                            for label in ("api", "web"):
                                print((root / f"{label}-{cycle}.log").read_text()[-900:], flush=True)
                            raise
                        finally:
                            browser.close()
                    print("PASS", cycle, flush=True)
        before, after = [json.loads((output / cycle / "graph.json").read_text()) for cycle in ("initial", "restart")]
        assert before["edges"] == after["edges"] and before["root"] == after["root"]
        check_ports()
        print("PASS identical graph after restart and both ports closed.", flush=True)


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve())
