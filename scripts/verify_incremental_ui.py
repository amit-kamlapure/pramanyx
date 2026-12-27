"""Exercise automatic pipelines solely through visible controls on a disposable installation.

Run from the repo with a copy of the 600-row retail demo DuckDB as the positional
argument. Requires a web dev server on localhost:3001. The backend is started
from an isolated copy of the package. No inherited credentials or delivery setup.
"""
import argparse
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ORIGIN = "http://localhost:3001"


@contextmanager
def service(root, port, *, issuer=None, scim_token=None, app='pramanyx.api:app', disable_pool=False):
    env = dict(PATH=os.environ["PATH"], HOME=str(root), PRAMANYX_SKIP_DOTENV="1",
               PRAMANYX_DISABLE_SCHEDULERS="1", PRAMANYX_EMBED_BACKEND="disabled",
               OLLAMA_BASE_URL="http://127.0.0.1:1/v1",
               PRAMANYX_CORS_ORIGINS=ORIGIN, PRAMANYX_PORT=str(port),
               PRAMANYX_STATE_DIR=str(root / "data"), PYTHONUNBUFFERED="1")
    if disable_pool:
        env["PRAMANYX_POOL_DISABLED"] = "1"
    if issuer:
        env.update(PRAMANYX_REQUIRE_IDENTITY="1", PRAMANYX_OIDC_ISSUER=issuer,
                   PRAMANYX_OIDC_AUDIENCE="pipeline-ui", PRAMANYX_OIDC_ORG_CLAIM="tenant",
                   SSL_CERT_FILE=str(root / "issuer.pem"), REQUESTS_CA_BUNDLE=str(root / "issuer.pem"))
    if scim_token:
        assert issuer and issuer.startswith("https://127.0.0.1:")
        env.update(PRAMANYX_DEPLOYMENT_ORG="default", PRAMANYX_SCIM_TOKEN=scim_token)
    log = root / f"startup-{port}.log"
    with log.open("w") as stream:
        proc = subprocess.Popen([sys.executable, "-m", "uvicorn", app,
                                 "--host", "127.0.0.1", "--port", str(port),
                                 "--timeout-graceful-shutdown", "4"],
                                cwd=root, env=env, stdout=stream, stderr=stream)
        try:
            # Only process readiness comes from Uvicorn. All functional
            # assertions, including restart progress, come from visible UI.
            deadline = time.monotonic() + 55
            while "Uvicorn running on" not in log.read_text():
                if proc.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError(log.read_text()[-1300:])
                time.sleep(0.25)
            yield proc
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=6)
            print("Stopped disposable server", proc.pid, flush=True)


def verify(page, root, port, capture):
    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def label(name):
        return page.get_by_label(name, exact=True)

    def visible(text, timeout=16000):
        expect(page.get_by_text(text, exact=True).first).to_be_visible(timeout=timeout)

    def select(name, option):
        label(name).click()
        page.get_by_role("option", name=option, exact=True).click()

    def enter():
        page.goto(ORIGIN + "/automations?conn=fixture")
        page.get_by_role("link", name="Incremental pipelines").click()
        expect(label("Connection")).to_contain_text("Fixture DB (demo)")
        expect(button("Refresh")).to_be_enabled()

    endpoint = f"http://localhost:{port}"
    with service(root, port):
        page.goto(ORIGIN + "/?tab=settings&layer=system&conn=fixture")
        page.get_by_role("tab", name="System").click()
        label("Backend URL").fill(endpoint)
        button("Save").first.click()
        page.wait_for_timeout(900)
        page.reload()
        expect(label("Backend URL")).to_have_value(endpoint)
        enter()
        # A fresh installation must have no pre-existing pipelines.
        expect(label("Pipeline name")).to_be_visible()
        expect(label("Saved pipeline")).to_have_count(0)
        select("Table", "thelook.order_items")
        select("Ingestion mode", "No · Append only")
        label("Existing rows are never edited or removed").check()
        select("Incremental key", "id")
        select("Value to sum", "sale_price")
        label("Pipeline name").fill("Item sales · restart check")
        button("Create pipeline").click()
        label("Rows per batch").fill("50")
        label("Maximum absolute value").fill("0")
        label("Check for new rows (minutes)").fill("1")
        button("Start automation").click()
        visible("Automation paused")
        visible("Batch held · Checkpoint unchanged")
        visible("Before first row")
        expect(page.get_by_role("region", name="Progress").locator("dd").first).to_have_text("0")
        capture("auto-held")
        page.reload()
        visible("Automation paused")
        label("Maximum absolute value").fill("")
        button("Resume automation").click()
        visible("Automation on")
        visible("50 / 600")
        capture("auto-progress")
        page.goto("about:blank")
        print("Failed check held zero rows. Resumed for 50 rows.", flush=True)

    with service(root, port):
        # Leave the UI closed while the restarted server processes more pages.
        time.sleep(5)
        enter()
        visible("Automation on")
        button("Pause automation").click()
        visible("Automation paused")
        saved = page.get_by_role("region", name="Progress").locator("dd")
        before = saved.all_text_contents()
        rows = int(before[0].split(" / ")[0])
        assert 50 < rows < 600 and rows % 50 == 0, before
        assert int(before[3]) * 50 == rows, before
        capture("auto-paused")
        page.goto("about:blank")
        print("Server recovered while the page was closed. Paused at", before, flush=True)

    # Two independent scheduler processes compete for the same disposable
    # queue. Port zero asks the OS for an ephemeral port for the second one.
    with service(root, port), service(root, 0) as peer:
        time.sleep(3)
        enter()
        visible("Automation paused")
        assert saved.all_text_contents() == before
        # A second open tab has no authority to start another copy.
        stale = page.context.new_page()
        stale.goto(page.url)
        expect(stale.get_by_role("button", name="Resume automation")).to_be_enabled()
        label("Rows per batch").fill("200")
        button("Resume automation").click()
        visible("Automation on")
        stale.get_by_role("button", name="Resume automation").click()
        expect(stale.get_by_role("alert").first).to_be_visible()
        stale.close()
        visible("600 / 600", 30000)
        visible("21300.00")
        visible("Caught up")
        capture("auto-complete")
        button("Pause automation").click()
        visible("Automation paused")
        button("Check for new rows").click()
        visible("No new rows")
        visible("21300.00")
        page.reload()
        visible("Automation paused")
        visible("600 / 600")
        visible("21300.00")
        assert peer.poll() is None
        capture("auto-final")
        button("New pipeline").click()
        select("Table", "thelook.order_items")
        select("Ingestion mode", "No · Append only")
        label("Existing rows are never edited or removed").check()
        select("Incremental key", "user_id")
        select("Value to sum", "sale_price")
        label("Pipeline name").fill("Reject duplicate users")
        button("Create pipeline").click()
        button("Start automation").click()
        visible("Automation paused")
        visible("Before first row")
        expect(page.get_by_role("alert").first).to_contain_text("duplicates")
        capture("auto-duplicates")
        print("Duplicate user keys blocked before the first commit. Both schedulers paused.", flush=True)
        print("Pause survived restart, stale start refused, 600 rows, total 21300.00, no duplicate rows.", flush=True)


@contextmanager
def local_signing_keys(root):
    """Publish only this installation's temporary public key and issuer metadata."""
    import json
    from functools import partial
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa

    public = root / "public"
    (public / ".well-known").mkdir(parents=True)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    jwk.update(kid="pipeline", alg="RS256", use="sig")
    (public / "keys.json").write_text(json.dumps({"keys": [jwk]}))
    handler = partial(SimpleHTTPRequestHandler, directory=str(public))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        issuer = f"https://127.0.0.1:{server.server_port}"
        (public / ".well-known" / "openid-configuration").write_text(json.dumps({
            "issuer": issuer, "jwks_uri": issuer + "/keys.json",
        }))

        def credential(person):
            now = int(time.time())
            return jwt.encode(dict(sub=person, email=person, email_verified=True, tenant="default", iss=issuer, aud="pipeline-ui",
                                   iat=now, exp=now + 240), key, algorithm="RS256", headers={"kid": "pipeline"})

        from verify_identity_ui import secure_provider
        secure_provider(server, root)
        try:
            yield issuer, credential
        finally:
            server.shutdown()


def verify_roles(page, root, port, capture):
    """Sign in via the app. Only the owner UI changes roles, in this throwaway state."""
    editor = "operator@example.invalid"
    with local_signing_keys(root) as (issuer, credential), service(root, port, issuer=issuer):
        def login(p, person):
            p.goto(ORIGIN + "/?tab=settings&layer=system&conn=fixture")
            p.get_by_role("tab", name="System").click()
            address = f"http://localhost:{port}"
            p.get_by_label("Backend URL").fill(address)
            p.get_by_role("button", name="Save", exact=True).first.click()
            p.wait_for_timeout(900)
            p.reload()
            p.get_by_role("button", name="Sign in", exact=True).first.click()
            # With required identity, settings are hidden until sign-in.
            expect(p.get_by_role("dialog")).to_contain_text(address)
            expect(p.get_by_role("dialog")).to_contain_text(issuer)
            p.get_by_label("ID token").fill(credential(person))
            p.get_by_role("button", name="Continue", exact=True).click()
            expect(p.get_by_title(person, exact=True)).to_be_visible(timeout=16000)

        def grant():
            owner.get_by_role("button", name="Assign a role", exact=True).click()
            owner.get_by_label("User id", exact=True).fill(editor)
            owner.get_by_role("combobox", name="Role", exact=True).click()
            owner.get_by_role("option", name="Editor", exact=True).click()
            owner.get_by_role("button", name="Assign", exact=True).click()
            expect(assignment).to_be_visible()

        owner = page.context.browser.new_page()
        login(owner, "owner@example.invalid")
        owner.get_by_role("tab", name="Access").click()
        assignment = owner.get_by_text(editor, exact=True).locator("..").get_by_role("button", name="Revoke")
        expect(owner.get_by_role("button", name="Assign a role")).to_be_visible()
        login(page, editor)
        page.goto(ORIGIN + "/pipelines?conn=fixture")
        denial = "Your role cannot access pipelines"
        expect(page.get_by_role("alert").first).to_contain_text(denial)
        expect(page.get_by_label("Pipeline name")).to_have_count(0)
        capture("viewer-denied")
        print("Viewer denied access to pipeline data.", flush=True)

        grant()
        page.reload()
        for field, value in [("Table", "thelook.order_items"), ("Ingestion mode", "No · Append only"),
                             ("Incremental key", "id"),
                             ("Value to sum", "sale_price")]:
            page.get_by_label(field, exact=True).click()
            page.get_by_role("option", name=value, exact=True).click()
        page.get_by_label("Existing rows are never edited or removed").check()
        page.get_by_label("Pipeline name").fill("Role check")
        page.get_by_role("button", name="Create pipeline").click()
        page.get_by_label("Rows per batch").fill("10")
        page.get_by_role("button", name="Run next batch").click()
        page.get_by_role("button", name="View rows").first.click()
        expect(page.get_by_role("button", name="Close output")).to_be_visible()
        stale = page.context.new_page()
        stale.goto(page.url)
        manual = stale.get_by_role("button", name="Run next batch")
        expect(manual).to_be_enabled()
        page.get_by_role("button", name="Start automation").click()
        expect(page.get_by_text("20 / 600", exact=True)).to_be_visible(timeout=15000)
        assignment.click()
        owner.get_by_role("button", name="Revoke role", exact=True).click()
        expect(assignment).to_have_count(0)
        manual.click()
        expect(stale.get_by_role("alert").first).to_contain_text(denial)
        expect(page.get_by_role("alert").first).to_contain_text(denial)
        expect(page.get_by_role("region", name="Progress")).to_have_count(0)
        capture("editor-revoked")
        stale.close()
        page.wait_for_timeout(4500)
        grant()
        page.reload()
        expect(page.get_by_text("Automation paused", exact=True)).to_be_visible(timeout=12000)
        expect(page.get_by_text("20 / 600", exact=True)).to_be_visible()
        capture("access-restored")
        owner.close()
        print("Editor access verified. Revocation denied a stale write and paused work at 20 rows.", flush=True)


def verify_corrections(page, root, port, capture):
    """Only the disposable source changes outside the UI, while its API is stopped."""
    import duckdb

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def select(label, option):
        page.get_by_label(label, exact=True).click()
        page.get_by_role("option", name=option, exact=True).click()

    def total(value):
        expect(page.get_by_role("region", name="Progress").locator("dd")
               .filter(has_text=value).first).to_have_text(value)

    fixture = root / "data" / "pramanyx.duckdb"
    with duckdb.connect(str(fixture)) as db:
        db.execute("CREATE SCHEMA IF NOT EXISTS thelook")
        db.execute("CREATE TABLE thelook.editable AS SELECT * FROM (VALUES (1,10),(2,20)) t(id,amount)")
    endpoint = f"http://localhost:{port}"
    with service(root, port):
        page.goto(ORIGIN + "/?tab=settings&layer=system&conn=fixture")
        page.get_by_role("tab", name="System").click()
        page.get_by_label("Backend URL", exact=True).fill(endpoint)
        button("Save").first.click()
        page.wait_for_timeout(900)
        page.goto(ORIGIN + "/pipelines?conn=fixture")
        for mode in ("Mutable", "Immutable"):
            if mode == "Immutable":
                button("New pipeline").click()
            select("Table", "thelook.editable")
            page.get_by_label("Pipeline name").fill(mode)
            if mode == "Immutable":
                select("Ingestion mode", "No · Append only")
                expect(button("Create pipeline")).to_be_disabled()
                page.get_by_label("Existing rows are never edited or removed").check()
            select("Row key" if mode == "Mutable" else "Incremental key", "id")
            select("Value to sum", "amount")
            button("Create pipeline").click()
            button("Run next batch").click()
            total("30")
            capture("before-" + mode)
        page.goto("about:blank")
    with duckdb.connect(str(fixture)) as db:
        db.execute("UPDATE thelook.editable SET amount=25 WHERE id=2")
        db.execute("INSERT INTO thelook.editable VALUES (3,5)")
    with service(root, port):
        page.goto(ORIGIN + "/pipelines?conn=fixture")
        select("Saved pipeline", "Immutable")
        button("Check for new rows").click()
        expect(page.get_by_text("Previously read rows changed", exact=False).first).to_be_visible()
        total("30")
        capture("held")
        select("Saved pipeline", "Mutable")
        button("Check for changes").click()
        total("40")
        capture("corrected")
        page.goto("about:blank")
    with service(root, port):
        page.goto(ORIGIN + "/pipelines?conn=fixture")
        select("Saved pipeline", "Mutable")
        button("Check for changes").click()
        expect(page.get_by_text("Caught up", exact=True).first).to_be_visible()
        total("40")
        capture("recovered")
        print("Mutable total 30 → 40 after correction, 40 after restart. Append held at 30.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("--chromium")
    parser.add_argument("--corrections", action="store_true")
    parser.add_argument("--roles", action="store_true", help="Check signed Viewer and Editor access and revocation")
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="pr74-pipeline-") as tmp, sync_playwright() as pw:
        root = Path(tmp)
        shutil.copytree(Path(__file__).resolve().parents[1] / "pramanyx", root / "pramanyx",
                        ignore=shutil.ignore_patterns("__pycache__", "*.db*", "*.sqlite*", "*.duckdb*", ".env*"))
        (root / "data").mkdir()
        shutil.copyfile(args.fixture, root / "data" / "pramanyx.duckdb")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        browser = pw.chromium.launch(executable_path=args.chromium)
        context = browser.new_context(viewport={"width": 1400, "height": 1100})
        page = context.new_page()
        page.set_default_timeout(15000)

        def capture(name):
            if args.screenshots:
                page.screenshot(path=args.screenshots / f"pr74-pipeline-{name}.png")

        try:
            (verify_corrections if args.corrections else verify_roles if args.roles else verify)(page, root, port, capture)
        except Exception:
            print(page.locator("body").inner_text()[:1300], flush=True)
            capture("auto-error")
            raise
        finally:
            context.close()
            browser.close()


if __name__ == "__main__":
    main()
