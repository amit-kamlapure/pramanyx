"""Signed browser checks on two disposable organizations. Run from the repo root.

Requires the local web demo on localhost:3001, Playwright, PyJWT and a copy of
the retail demo DuckDB fixture with 60 returned items. No live identity provider,
persistent grants or external delivery. Browser profiles are discarded on exit.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from playwright.sync_api import expect, sync_playwright


def approve_fixture_metric(owner):
    owner.locator("nav.aug-sidebar").get_by_text("Semantic Layer", exact=True).click()
    owner.get_by_role("button", name="Add metric", exact=True).click()
    form = owner.get_by_role("dialog")
    form.get_by_label("Name", exact=True).fill("returned_count")
    form.get_by_label("Label", exact=True).fill("Returned items")
    form.get_by_role("radio", name="One statement").click()
    form.get_by_label("SQL statement", exact=True).fill(
        "SELECT COUNT(*) AS returned_count FROM thelook.order_items WHERE status = 'Returned'"
    )
    form.get_by_text("Tables, units and dimensions", exact=True).click()
    form.get_by_label("Tables", exact=True).fill("thelook.order_items")
    form.get_by_role("button", name="Create", exact=True).click()
    owner.wait_for_timeout(1500)
    expect(owner.get_by_test_id("metric-detail")).to_be_visible()
    owner.get_by_role("tab", name="Approval").click()
    owner.get_by_test_id("metric-propose").click()
    if not owner.get_by_test_id("metric-approve").count():
        owner.wait_for_timeout(850)
        owner.get_by_role("tab", name="Approval").click()
    owner.get_by_test_id("metric-approve").click()
    owner.get_by_role("button", name="Approve for this scope", exact=True).click()
    owner.wait_for_timeout(1500)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("--chromium", default=None)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()

    def capture(p, filename):
        if args.screenshots:
            args.screenshots.mkdir(exist_ok=True, parents=True)
            p.screenshot(path=args.screenshots / filename)

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    jwk.update(kid="isolated", alg="RS256", use="sig")

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            data = json.dumps(
                {"keys": [jwk]} if self.path == "/keys" else {"jwks_uri": issuer + "/keys"}
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    issuer = "http://127.0.0.1:" + str(server.server_port)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def ticket(name):
        now = int(time.time())
        return jwt.encode(
            {
                "tenant": "second" if name == "neighbor" else "default",
                "sub": name,
                "email": name + "@example.invalid",
                "iat": now,
                "iss": issuer,
                "exp": now + 180,
                "aud": "ui-demo",
            },
            key,
            algorithm="RS256",
            headers={"kid": "isolated"},
        )

    def check(browser, name):
        p = browser.new_page(viewport={"width": 1370, "height": 850}, color_scheme="dark")
        p.set_default_timeout(9500)
        p.goto("http://localhost:3001/?tab=settings&layer=system&conn=fixture")
        p.get_by_role("tab", name="System").click()
        p.get_by_label("Backend URL").fill("http://localhost:18174")
        p.get_by_role("button", name="Save", exact=True).first.click()
        p.wait_for_timeout(850)
        p.reload()
        expect(p.get_by_label("Backend URL")).to_have_value("http://localhost:18174")
        try:
            p.get_by_role("button", name="Sign in", exact=True).first.click(timeout=16000)
        except Exception:
            capture(p, "signin-failed.png")
            raise
        p.get_by_label("ID token").fill(ticket(name))
        p.get_by_role("button", name="Continue", exact=True).click()
        expect(p.get_by_title(name + "@example.invalid", exact=True)).to_be_visible(timeout=15000)
        p.get_by_role("tab", name="Access").click()
        expect(
            p.get_by_text(
                name + "@example.invalid · org " + ("second" if name == "neighbor" else "default"),
                exact=False,
            ).first
        ).to_be_visible()
        if name == "reader":
            expect(p.get_by_role("button", name="Assign a role")).not_to_be_visible()
        capture(p, "identity-" + name + ".png")
        return p

    def setup_roles(b):
        owner = check(b, "owner")
        owner.get_by_role("button", name="Assign a role", exact=True).click()
        owner.wait_for_timeout(650)
        owner.get_by_placeholder("user id (e.g. alice@acme.com)").fill("reader@example.invalid")
        owner.get_by_role("button", name="Assign", exact=True).click()
        expect(owner.get_by_text("reader@example.invalid", exact=True).first).to_be_visible()
        owner.get_by_role("button", name="Assign a role", exact=True).click()
        owner.get_by_label("User id", exact=True).fill("editor@example.invalid")
        owner.get_by_role("combobox", name="Role", exact=True).click()
        owner.get_by_role("option", name="Editor", exact=True).click()
        owner.get_by_role("button", name="Assign", exact=True).click()
        expect(owner.get_by_text("editor@example.invalid", exact=True).first).to_be_visible()
        reader = check(b, "reader")
        editor = check(b, "editor")
        return owner, reader, editor

    def check_metric(reader, editor, owner):
        for n, page in [
            ("reader", reader),
            ("editor", editor),
            ("owner", owner),
        ]:
            page.goto("http://localhost:3001/intelligence?conn=fixture")
            page.wait_for_timeout(1300)
            page.get_by_role("button", name="Metrics", exact=True).click()
            page.wait_for_timeout(1200)
            expect(page.get_by_role("button", name="Returned items")).to_be_visible()
            page.get_by_role("button", name="Returned items").first.click()
            if n != "reader":
                page.get_by_role("button", name="Run verified answer").click()
                page.wait_for_timeout(1800)
            if n == "reader":
                expect(page.get_by_text("Read only. An editor can run this metric.")).to_be_visible()
                expect(page.get_by_role("button", name="Run verified answer")).not_to_be_visible()
            else:
                expect(page.get_by_text("60", exact=True)).to_be_visible()
            capture(page, "role-" + n + ".png")

    def check_controls(reader, editor, owner):
        for n, p in [
            ("reader", reader),
            ("editor", editor),
            ("owner", owner),
        ]:
            p.goto("http://localhost:3001/?tab=settings&layer=integrations&conn=fixture")
            p.get_by_role("tab", name="Integrations").click()
            p.wait_for_timeout(900)
            if p.get_by_role("tab", name="MCP servers").count():
                p.get_by_role("tab", name="MCP servers").click()
            p.wait_for_timeout(480)

            assert p.get_by_role("button", name="Custom MCP").count() == int(n == "owner")
            capture(p, "admin-" + n + ".png")
            for area in [
                "SQL Editor",
                "Schedules & alerts",
                "Delivery",
                "Agent Ops",
            ]:
                p.locator("nav.aug-sidebar").get_by_text(area, exact=True).first.click()
                p.wait_for_timeout(880)

                for label in {
                    "Schedules & alerts": ["Set up an automation"],
                    "Delivery": ["New trigger"],
                    "Agent Ops": ["+ Create agent"],
                }.get(area, []):
                    assert p.get_by_role("button", name=label, exact=True).count() == int(n != "reader"), (
                        n,
                        label,
                    )

    def check_membership(reader, editor, owner):
        owner.get_by_label("Switch workspace", exact=True).click()
        owner.get_by_role("button", name="New workspace", exact=True).click()
        owner.get_by_label("New workspace name").fill("Retail audit")
        owner.get_by_label("New workspace name").press("Enter")
        owner.locator(".aug-topbar").get_by_text("Fixture DB (demo)", exact=True).locator(
            "xpath=ancestor::label"
        ).click()
        limit = owner.get_by_label("Concurrent SQL and metric reads", exact=True)
        save = owner.locator(".aug-topbar").get_by_role("button", name="Save", exact=True)
        limit.fill("0")
        save.click()
        expect(owner.get_by_text("Choose between 1 and 256 reads.")).to_be_visible()
        limit.fill("1")
        capture(owner, "workspace-limit.png")
        save.click()
        expect(owner.get_by_role("button", name="Manage Retail audit", exact=True)).to_be_visible()
        for n, p in [
            ("owner", owner),
            ("reader", reader),
            ("editor", editor),
        ]:
            p.goto("http://localhost:3001/?tab=home")
            p.wait_for_timeout(1050)
            p.get_by_label("Switch workspace", exact=True).click()
            sw = p.get_by_role("button", name="New workspace", exact=True)
            exp = int(n == "owner")
            expect(sw).to_have_count(exp)
            expect(p.get_by_role("button", name="Manage Retail audit", exact=True)).to_have_count(exp)
            capture(p, "workspace-" + n + ".png")
            p.get_by_role("button", name="Retail audit 1 connection", exact=False).first.click()
            expect(p.get_by_label("Switch workspace", exact=True)).to_contain_text("Retail audit")
            p.reload()
            expect(p.get_by_label("Switch workspace", exact=True)).to_contain_text("Retail audit")
            p.locator("nav.aug-sidebar").get_by_text("Delivery", exact=True).first.click()
            p.wait_for_timeout(800)
            expect(p.get_by_role("button", name="New trigger", exact=True)).to_have_count(int(n != "reader"))
            print(n, "workspace switched, persisted and checked", flush=True)

        from verify_capacity_ui import select_metric, verify_reads
        select_metric(owner, "http://localhost:3001", "Fixture DB (demo)", "Returned items")
        verify_reads(owner, "60", args.screenshots or root, "limited")
        expect(owner.get_by_text("Peak workspace use · 1 of 1 slot", exact=False)).to_be_visible()
        owner.goto("http://localhost:3001/?tab=home")

    def check_other_tenant(b, owner):
        other = check(b, "neighbor")
        other.get_by_label("Switch workspace", exact=True).click()
        expect(other.get_by_role("button", name="Manage Default", exact=True)).to_be_visible()
        expect(other.get_by_text("Retail audit", exact=True)).to_have_count(0)
        capture(other, "second-org.png")
        other.get_by_role("button", name="New workspace", exact=True).click()
        other.get_by_label("New workspace name").fill("Second tenant operations")
        other.get_by_label("New workspace name").press("Enter")
        expect(other.get_by_text("Second tenant operations · connections", exact=True)).to_be_visible()
        other.get_by_label("Switch workspace", exact=True).click()
        other.get_by_role("tab", name="Integrations", exact=True).click()
        other.wait_for_timeout(1200)
        expect(other.get_by_role("tab", name="MCP servers", exact=True)).to_have_count(0)
        expect(other.get_by_role("button", name="Set up", exact=True)).to_have_count(0)
        owner.reload()
        owner.get_by_label("Switch workspace", exact=True).click()
        expect(owner.get_by_role("button", name="Manage Retail audit", exact=True)).to_be_visible()
        expect(owner.get_by_text("Second tenant operations", exact=True)).to_have_count(0)
        print("Tenant separation checked", flush=True)

    def check_signout(reader):
        reader.goto("http://localhost:3001/?tab=home")
        reader.get_by_title("reader@example.invalid", exact=True).click()
        reader.get_by_role("button", name="Sign out", exact=True).click()
        expect(reader.get_by_role("button", name="Sign in", exact=True)).to_be_visible()
        reader.reload()
        expect(reader.get_by_role("button", name="Sign in", exact=True)).to_be_visible()
        print("Signed out", flush=True)

    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        shutil.copytree(
            "pramanyx",
            root / "pramanyx",
            ignore=shutil.ignore_patterns("__pycache__", "*.db*", "*.sqlite*", "*.duckdb*", ".env*"),
        )
        (root / "data").mkdir()
        shutil.copyfile(args.fixture, root / "data" / "pramanyx.duckdb")
        env = dict(
            PATH=os.environ["PATH"],
            HOME=d,
            PRAMANYX_SKIP_DOTENV="1",
            PRAMANYX_REQUIRE_IDENTITY="1",
            PRAMANYX_OIDC_ISSUER=issuer,
            PRAMANYX_OIDC_ORG_CLAIM="tenant",
            PRAMANYX_OIDC_AUDIENCE="ui-demo",
            PRAMANYX_DISABLE_SCHEDULERS="1",
            PRAMANYX_CORS_ORIGINS="http://localhost:3001",
            PRAMANYX_STATE_DIR=str(root / "data"),
        )
        with open(root / "startup.log", "w") as f:
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "pramanyx.api:app",
                    "--port",
                    "18174",
                    "--host",
                    "127.0.0.1",
                ],
                env=env,
                cwd=root,
                stdout=f,
                stderr=f,
            )
            try:
                with sync_playwright() as pw:
                    b = pw.chromium.launch(executable_path=args.chromium)
                    for _ in range(100):
                        if "Application startup complete" in (root / "startup.log").read_text():
                            break
                        time.sleep(0.3)
                    assert proc.poll() is None
                    owner, reader, editor = setup_roles(b)
                    approve_fixture_metric(owner)
                    capture(owner, "identity-metric.png")
                    check_metric(reader, editor, owner)
                    check_controls(reader, editor, owner)
                    check_membership(reader, editor, owner)
                    check_other_tenant(b, owner)
                    check_signout(reader)
                    b.close()
            finally:
                proc.terminate()
                proc.wait(timeout=12)
    server.shutdown()
    server.server_close()


if __name__ == "__main__":
    main()
