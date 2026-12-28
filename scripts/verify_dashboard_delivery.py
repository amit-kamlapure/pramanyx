"""Private dashboard delivery exercise. Run from an isolated checkout with web on 3001.

A local HTTP receiver stands in for the mail provider. No Gmail credentials, real
accounts, external delivery, or installed workspace are used. The worker runs in
a new Python process for each attempt. The site uses its normal signed-in UI.
"""

import base64
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path

import httpx
from playwright.sync_api import expect, sync_playwright
from pypdf import PdfReader
from verify_incremental_ui import ORIGIN, local_signing_keys, service

OWNER, READER = "owner@example.invalid", "reader@example.invalid"
ANALYST = "analyst@example.invalid"
PORT = 18381

COMMON = """
from pathlib import Path
from pramanyx.org.context import set_org_id
from pramanyx.rbac import groups
from pramanyx.agent.bootstrap import register_agent_plugins
register_agent_plugins()
set_org_id("default")
owner, reader = "owner@example.invalid", "reader@example.invalid"
"""
SEED = """
import json, duckdb
from pramanyx.db.registry import add_connection
from pramanyx.dashboards import cards, versions
from pramanyx.dashboards.home import Home
from pramanyx.cards.models import StoredCard
from pramanyx.rbac.store import assign_role
from pramanyx.workspace.store import ensure_default_workspace
path = Path("pilot.duckdb").resolve()
with duckdb.connect(str(path)) as db:
    db.execute("create table orders as select * from (values ('North',113), ('South',998)) t(region,amount)")
ensure_default_workspace()
cid = add_connection("Private reports", "duckdb", str(path))
assign_role("default", owner, "owner")
assign_role("default", reader, "viewer")
analyst = "analyst@example.invalid"
assign_role("default", analyst, "analyst")
from pramanyx.metastore.store import add_grant
for who in (analyst, reader):
    add_grant("user:"+who, "workspace:default", privilege="catalog_read", source="explicit")
groups.upsert_group("default","sales","Sales")
for who in (owner,reader,analyst):
    groups.add_member("default","sales","user:" + who)
home = Home(cid, owner, "reports")
for key, title, col in [("c7f3a001","Amount","sum(amount)"),("c91b2002","Orders","count(*)")]:
    cards.place(home, StoredCard(id=key, kind="kpi", title=title, sql=f"SELECT {col} FROM orders"))
spec = json.loads(Path("fixture.json").read_text())
dashboard = spec["elements"][spec["root"]]
dashboard["props"]["title"] = "Regional orders"
kept = versions.keep(home, spec, approved_by="user:" + owner, source="author", written_by_model=False)
assert kept.kept, kept
assert versions.publish(home,[{"kind":"group","id":"sales","name":"Sales"}], approved_by="user:" + owner).kept
dashboard["props"]["title"] = "Unpublished forecast"
draft = versions.keep(home, spec, approved_by="user:" + owner, source="author", written_by_model=False)
assert draft.kept and draft.version == 3
print(cid)
"""
WORK = """
from pramanyx.automations import email, engine
from pramanyx.automations.adopt import subscription_as_automation
from pramanyx.briefing import store
from pramanyx.integrations import broker
from pramanyx.govern.departure_store import get_departure
from pramanyx.metastore.store import add_grant, revoke_grant
from datetime import datetime,timezone
import sys
mode, url = sys.argv[1:]
assert url.startswith("http://127.0.0.1:")
email._SEND_URL=url
email.sending_connection=lambda *_: ("loopback", "")
def test_token(*args):
    if mode=="withdraw":
        assert groups.remove_member("default","sales","user:" + reader)
    if mode=="withdraw-workspace":
        assert "user:" + reader in groups.list_members("default","sales")
        assert revoke_grant("user:"+reader, "workspace:default", privilege="catalog_read")
    return "local-fixture"
broker.fresh_access_token=test_token
if mode=="withdraw-workspace":
    groups.add_member("default","sales","user:" + reader)
if mode=="restore":
    add_grant("user:"+reader, "workspace:default", privilege="catalog_read", source="explicit")
sub, = store.list_subscriptions()
automation = subscription_as_automation(sub)
key = engine.delivery_key(automation,"private","file",manual=False,now=datetime(2026,12,27,tzinfo=timezone.utc))
effect = automation.effects[0]
effect.config[engine.DELIVERY_KEY_KEY]=key
out = engine.default_dispatch(effect, automation)
saved = store.get_subscription(sub.id)
audit = saved.last_delivery
print(mode, out.status, out.message, audit, flush=True)
assert audit["calculation"]["runner"] == reader
record = get_departure(audit["departure_id"])
if mode in ("withdraw","withdraw-workspace"):
    assert out.status=="held" and saved.delivered==0
    assert record["state"]=="held" and record["delivery"]=="not_delivered"
else:
    assert out.status=="executed" and saved.delivered==1
    assert record["delivery"]=="delivered" and audit["calculation"]==audit["send"]
print(record["id"])
"""


def verify(root, browser, output, receiver, mail):
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(root),
        "PRAMANYX_SKIP_DOTENV": "1",
        "PRAMANYX_STATE_DIR": str(root / "data"),
        "PRAMANYX_REQUIRE_IDENTITY": "1",
        "PRAMANYX_DEPLOYMENT_ORG": "default",
        "PRAMANYX_SCIM_REQUIRED": "1",
        "NO_PROXY": "127.0.0.1",
    }

    def run(code, *args):
        result = subprocess.run(
            [sys.executable, "-c", COMMON + code, *args],
            cwd=root,
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            check=False,
        )
        print(result.stdout[-1100:], flush=True)
        result.check_returncode()
        return result.stdout.strip().splitlines()[-1]

    cid = run(SEED)
    key = secrets.token_urlsafe(40)
    page = browser.new_page(viewport={"width": 1460, "height": 970})
    page.set_default_timeout(18000)
    page.on(
        "response",
        lambda r: (
            print(r.status, r.url[:112], flush=True)
            if r.status >= 400 and r.status != 401
            else None
        ),
    )
    url = ORIGIN + "/?tab=intelligence&layer=dashboards&dashboard=reports&conn=" + cid
    test = page.get_by_test_id

    def dialog():
        page.goto(url, timeout=55000)
        test("dashboard-more").click()
        test("dashboard-subscribe-open").click()
        expect(test("dashboard-subscribe")).to_contain_text(
            "Subscribe to Regional orders"
        )
        expect(test("dashboard-subscribe")).not_to_contain_text("Unpublished forecast")

    def snap(name):
        page.screenshot(path=output / (name + ".png"))

    try:
        with local_signing_keys(root) as (issuer, credential):
            env.update(
                PRAMANYX_OIDC_ISSUER=issuer, PRAMANYX_OIDC_AUDIENCE="pipeline-ui"
            )
            with service(root, PORT, issuer=issuer, scim_token=key):
                for name in (OWNER, READER, ANALYST):
                    httpx.post(
                        f"http://127.0.0.1:{PORT}/scim/v2/Users",
                        trust_env=False,
                        headers={"Authorization": "Bearer " + key},
                        json={"userName": name, "active": True},
                    ).raise_for_status()
                time.sleep(1.1)
                for who in (ANALYST, READER, OWNER):
                    p = page if who == OWNER else browser.new_page()
                    # Workspace discovery precedes sign-in in every new browser context.
                    p.context.add_init_script(
                        f"localStorage.setItem('pramanyx.apiBase', 'http://localhost:{PORT}')"
                    )
                    p.goto(ORIGIN + "/?tab=home", timeout=55000)
                    p.get_by_role("button", name="Sign in", exact=True).first.click(
                        timeout=20000
                    )
                    p.get_by_label("ID token").fill(credential(who))
                    p.get_by_role("button", name="Continue", exact=True).click()
                    expect(p.get_by_title(who, exact=True)).to_be_visible(timeout=20000)
                    if p != page:
                        viewer = p
                        viewer.on(
                            "response",
                            lambda r: (
                                print("reader", r.status, r.url[:125], flush=True)
                                if r.status >= 400
                                else None
                            ),
                        )
                        with viewer.expect_response(
                            lambda r: (
                                "/cards/c7f3a001/published?" in r.url
                                and r.request.method == "POST"
                            )
                        ) as current:
                            viewer.goto(
                                url.replace(
                                    "dashboard=reports",
                                    "dashboard=shared:" + OWNER + "/reports",
                                )
                            )
                        value = current.value.json()["value"]
                        assert value == (1111 if who == ANALYST else 113)
                        print("Published card", who, value, flush=True)
                        shared = viewer.get_by_test_id("dashboard-shared")
                        expect(shared).to_contain_text(f"Reading as {who}", timeout=14000)
                        expect(shared).to_contain_text(f"Live data · {who} · v2", timeout=14000)
                        if who == ANALYST:
                            expect(shared).to_contain_text("1.1K", timeout=14000)
                            expect(shared).to_contain_text("version 2")
                            expect(viewer.locator("body")).not_to_contain_text(
                                "Unpublished forecast"
                            )
                            viewer.screenshot(path=output / "analyst.png")
                            print(
                                "Analyst sees 1.1K on published v2. Draft v3 hidden.",
                                flush=True,
                            )
                            viewer.close()
                            continue
                        try:
                            expect(shared).to_contain_text("113", timeout=10000)
                            expect(shared).to_contain_text("version 2")
                            expect(viewer.locator("body")).not_to_contain_text(
                                "Unpublished forecast"
                            )
                            expect(viewer.locator("body")).not_to_contain_text("1,111")
                        finally:
                            print(
                                "Reader",
                                viewer.locator("body").inner_text()[-640:],
                                flush=True,
                            )
                            viewer.screenshot(path=output / "reader.png")
                dialog()
                page.get_by_label("Email address").fill(READER)
                test("dashboard-subscribe-save").click()
                expect(test("dashboard-subscription")).to_be_visible(timeout=8000)
                page.get_by_role("button", name="Preview", exact=True).click()
                expect(test("dashboard-subscribe-preview")).to_contain_text(
                    "1,111", timeout=14000
                )
                expect(test("dashboard-subscribe-preview")).to_contain_text(
                    "Regional orders"
                )
                snap("preview")
                assert not mail
            held = run(WORK, "withdraw", receiver)
            assert not mail
            with service(root, PORT, issuer=issuer, scim_token=key):
                dialog()
                expect(test("dashboard-subscription")).to_contain_text("Held")
                page.get_by_role("button", name="Receipt").click()
                expect(test("dashboard-subscription")).to_contain_text(held)
                expect(test("dashboard-subscription")).to_contain_text(f"Publication owner {OWNER}")
                snap("held")
                viewer.bring_to_front()
                expect(viewer.locator("body")).to_contain_text(
                    "no longer published", timeout=28000
                )
                expect(viewer.get_by_test_id("dashboard-shared")).to_have_count(0)
                viewer.screenshot(path=output / "withdrawn.png")
                print("The open shared app cleared after revocation.", flush=True)
                page.bring_to_front()
            workspace_hold = run(WORK, "withdraw-workspace", receiver)
            assert not mail
            with service(root, PORT, issuer=issuer, scim_token=key):
                dialog()
                expect(test("dashboard-subscription")).to_contain_text("Held")
                page.get_by_role("button", name="Receipt").click()
                expect(test("dashboard-subscription")).to_contain_text(workspace_hold)
                snap("workspace-held")
            delivered = run(WORK, "restore", receiver)
            assert delivered not in (held, workspace_hold) and len(mail) == 1
            assert run(WORK, "retry", receiver) == delivered and len(mail) == 1
            body = mail[0].get_body().get_content()
            assert "113" in body and "1,111" not in body and mail[0]["To"] == READER
            assert (
                "Regional orders" in mail[0]["Subject"]
                and "Unpublished forecast" not in body
            )
            attachment, = mail[0].iter_attachments()
            pdf = attachment.get_content()
            assert pdf.startswith(b"%PDF")
            text = " ".join(p.extract_text() for p in PdfReader(BytesIO(pdf)).pages)
            assert "Regional orders" in text and "Unpublished forecast" not in text, text
            assert re.search(r"\b113\b", text), text
            assert not re.search(r"\b(?:998|1,?111|1\.1[Kk])\b", text), text
            print("Reader PDF text includes 113, excluding South and combined amounts.", flush=True)
            with service(root, PORT, issuer=issuer, scim_token=key):
                dialog()
                page.get_by_role("button", name="Receipt").click()
                expect(test("dashboard-subscription")).to_contain_text(delivered)
                expect(test("dashboard-subscription")).to_contain_text(f"Publication owner {OWNER}")
                expect(test("dashboard-subscription")).to_contain_text("Delivered")
                snap("delivered")
            print(
                "PASS. Owner preview 1,111. One local PDF message, reader total 113.",
                flush=True,
            )
    except Exception:
        if not page.get_by_label("ID token").count():
            print(page.locator("body").inner_text()[-1050:], flush=True)
            snap("error")
        raise


def main(output):
    mail = []

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            raw = json.loads(self.rfile.read(int(self.headers["Content-Length"])))[
                "raw"
            ]
            mail.append(
                BytesParser(policy=policy.default).parsebytes(
                    base64.urlsafe_b64decode(raw)
                )
            )
            self.send_response(200)
            self.end_headers()

    output.mkdir(parents=True, exist_ok=True)
    with (
        tempfile.TemporaryDirectory(prefix="private-report-") as temp,
        sync_playwright() as p,
        ThreadingHTTPServer(("127.0.0.1", 0), Receiver) as server,
    ):
        root = Path(temp)
        shutil.copytree(
            "pramanyx",
            root / "pramanyx",
            ignore=shutil.ignore_patterns("__pycache__", "*.db*", "*.duckdb*"),
        )
        (root / "data").mkdir()
        shutil.copy("web/lib/dashboards/premise.fixture.json", root / "fixture.json")
        # Only the disposable deployment has this table and this viewer policy.
        with (root / "pramanyx/rbac/row_policy.py").open("a") as stream:
            stream.write(
                "\nROW_POLICIES['viewer'] = {'orders': \"region = 'North'\"}\n"
            )
        threading.Thread(target=server.serve_forever, daemon=True).start()
        browser = p.chromium.launch(channel="chrome", headless=True)
        try:
            print("Chrome", browser.version, flush=True)
            verify(
                root,
                browser,
                output,
                f"http://127.0.0.1:{server.server_port}/send",
                mail,
            )
        finally:
            browser.close()
            server.shutdown()


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
