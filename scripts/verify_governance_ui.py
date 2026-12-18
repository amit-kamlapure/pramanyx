"""Browser-only policy checks against a disposable signed installation on port 18189.

Run from the source directory with a copy of the retail DuckDB fixture (thelook,
600 order items, 60 returned), --chromium if needed, and the UI on localhost:3001.
The temporary installation ships fixed policy declarations, no roles or memberships.
Build and exercise them from the UI. No publishing, approval or shared state edits.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from playwright.sync_api import expect, sync_playwright

WEB = "http://localhost:3001"
PORT = "18189"
BACKEND = "http://localhost:" + PORT
GROUP = "return-review"
READER = "reader@example.invalid"
EDITOR = "editor@example.invalid"


@contextmanager
def installation(fixture):
    with tempfile.TemporaryDirectory(prefix="pr74-governance-") as tmp:
        root = Path(tmp)
        shutil.copytree(
            Path(__file__).resolve().parents[1] / "pramanyx",
            root / "pramanyx",
            ignore=shutil.ignore_patterns(
                "__pycache__", "*.db*", "*.sqlite*", "*.duckdb*", ".env*"
            ),
        )
        state = root / "data"
        state.mkdir()
        shutil.copyfile(fixture, state / "pramanyx.duckdb")
        # Static installation inputs. Only the UI can create groups, assign membership or build the graph.
        seed = root / "policies"
        entities = seed / "fixture" / "thelook" / "entity"
        entities.mkdir(parents=True)
        for entity, fields in {
            "OrderItem": {
                "row_policies": [
                    {
                        "group": GROUP,
                        "conditions": [
                            {"path": "status", "op": "=", "value": "Returned"}
                        ],
                    }
                ],
                "sensitive": {
                    "sale_price": {"level": "confidential", "visible_to": [GROUP]}
                },
            },
            "Order": {
                "sensitive": {
                    "status": {"level": "confidential", "visible_to": [GROUP]}
                }
            },
        }.items():
            (entities / (entity + ".yaml")).write_text(
                json.dumps(
                    {
                        "target_kind": "entity",
                        "target_id": entity,
                        "fields": fields,
                        "source": "human",
                    }
                )
            )

        # Publish just the ephemeral signing key's public half and OIDC discovery document.
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
        jwk.update(kid="governance", alg="RS256", use="sig")
        public = root / "public"
        (public / ".well-known").mkdir(parents=True)
        (public / "keys").write_text(json.dumps({"keys": [jwk]}))
        handler = partial(SimpleHTTPRequestHandler, directory=str(public))
        with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
            issuer = f"http://127.0.0.1:{server.server_port}"
            (public / ".well-known/openid-configuration").write_text(
                json.dumps({"jwks_uri": issuer + "/keys"})
            )
            threading.Thread(target=server.serve_forever, daemon=True).start()

            def ticket(name):
                now = int(time.time())
                return jwt.encode(
                    {
                        "iss": issuer,
                        "sub": name,
                        "tenant": "default",
                        "email": name,
                        "aud": "governance-ui",
                        "iat": now,
                        "exp": now + 900,
                    },
                    key,
                    algorithm="RS256",
                    headers={"kid": "governance"},
                )

            env = dict(
                PATH=os.environ["PATH"],
                HOME=tmp,
                PRAMANYX_SKIP_DOTENV="1",
                PRAMANYX_REQUIRE_IDENTITY="1",
                PRAMANYX_OIDC_ISSUER=issuer,
                PRAMANYX_OIDC_ORG_CLAIM="tenant",
                PRAMANYX_OIDC_AUDIENCE="governance-ui",
                PRAMANYX_DISABLE_SCHEDULERS="1",
                PRAMANYX_STATE_DIR=str(state),
                PRAMANYX_ONTOLOGY_OVERRIDES_SEED_DIR=str(seed),
                PRAMANYX_CORS_ORIGINS=WEB,
            )
            log = root / "startup.log"
            with log.open("w") as output:
                proc = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "uvicorn",
                        "pramanyx.api:app",
                        "--port",
                        PORT,
                        "--host",
                        "127.0.0.1",
                    ],
                    env=env,
                    cwd=root,
                    stdout=output,
                    stderr=output,
                )
                try:
                    for _ in range(300):
                        if proc.poll() is not None:
                            raise RuntimeError(
                                "Disposable backend failed to start. Check port " + PORT
                            )
                        if (
                            "Uvicorn running on http://127.0.0.1:" + PORT
                            in log.read_text(errors="replace")
                        ):
                            break
                        time.sleep(0.2)
                    else:
                        raise TimeoutError("Backend startup timed out")
                    yield ticket
                finally:
                    if proc.poll() is None:
                        proc.terminate()
                        proc.wait(timeout=20)
                    server.shutdown()


def capture(page, name):
    page.screenshot(path=f"/private/tmp/pr74-governance-{name}.png")


def button(page, label):
    return page.get_by_role("button", name=label, exact=True)


def choose(page, label, value):
    page.get_by_label(label, exact=True).first.click()
    page.get_by_role("option", name=value, exact=True).click()


def sign_in(browser, ticket, name):
    context = browser.new_context(
        viewport={"width": 1550, "height": 1100}, color_scheme="dark"
    )
    page = context.new_page()
    page.set_default_timeout(12000)
    page.goto(WEB + "/?tab=settings&layer=system&conn=fixture")
    page.get_by_role("tab", name="System").click()
    base = page.get_by_label("Backend URL")
    base.fill(BACKEND)
    base.press("Enter")
    expect(page.get_by_text(BACKEND, exact=True).first).to_be_visible()
    page.reload()
    expect(base).to_have_value(BACKEND)
    button(page, "Sign in").first.click()
    page.get_by_label("ID token").fill(ticket(name))
    button(page, "Continue").click()
    expect(page.get_by_title(name, exact=True)).to_be_visible(timeout=18000)
    page.get_by_role("tab", name="Access").click()
    expect(page.get_by_text(name + " · org default", exact=False).first).to_be_visible()
    print("Signed in", name, flush=True)
    return page


def assign(owner, email, role):
    button(owner, "Assign a role").click()
    dialog = owner.get_by_role("dialog")
    dialog.get_by_label("User id", exact=True).fill(email)
    selector = dialog.get_by_role("combobox", name="Role", exact=True)
    if selector.inner_text() != role:
        selector.click()
        owner.get_by_role("option", name=role, exact=True).click()
    expect(selector).to_have_text(role)
    button(dialog, "Assign").click()
    expect(owner.get_by_text(email, exact=True).first).to_be_visible()


def group(owner):
    button(owner, "Create group").click()
    owner.get_by_label("Group id").fill(GROUP)
    button(owner.get_by_role("dialog"), "Create group").click()
    expect(owner.get_by_text("group:" + GROUP, exact=True)).to_be_visible()
    owner.get_by_title("Members and grants", exact=True).click()
    expect(button(owner, "Add member")).to_be_visible()


def member(owner, email, grant):
    principal = "user:" + email
    remove = button(owner, "Remove " + principal)
    if grant:
        button(owner, "Add member").click()
        dialog = owner.get_by_role("dialog")
        dialog.get_by_role("textbox").fill(principal)
        button(dialog, "Add member").click()
        expect(remove).to_be_visible()
    else:
        remove.click()
        expect(remove).to_have_count(0)
    print("Added" if grant else "Revoked", principal, flush=True)


def build(owner):
    page = owner.context.new_page()
    page.goto(WEB + "/?tab=ontology&conn=fixture")
    page.get_by_label("Which ontology", exact=True).get_by_text(
        "Connection", exact=True
    ).first.click()
    scope = page.get_by_test_id("ontology-schema-scope")
    expect(scope).to_be_visible(timeout=30000)
    if scope.inner_text().strip() != "thelook":
        choose(page, "Schema scope", "thelook")
    expect(scope).to_have_text("thelook")
    button(page, "Build the ontology for thelook").click()
    button(page, "Rebuild ontology now").click()
    expect(page.get_by_test_id("ontology-new")).to_be_visible(timeout=90000)
    expect(page.get_by_text("OrderItem", exact=False).first).to_be_visible()
    print("Built thelook in the disposable installation", flush=True)
    page.close()


def query(page, sql, expected, *, cached=False, denied=False):
    field = page.get_by_placeholder("SELECT *", exact=False)
    if field.input_value() != sql:
        field.fill(sql)
        field.press("Escape")
    expect(field).to_have_value(sql)
    button(page, "Run").click()
    result = page.locator("main:visible").last
    expect(result).to_contain_text(expected, use_inner_text=True, timeout=20000)
    if cached:
        expect(result).to_contain_text("cached")
    else:
        expect(result).not_to_contain_text("cached")
    if denied:
        expect(result).to_contain_text("Query failed")
        expect(result).not_to_contain_text("CSV")
        if "analysis.run" not in expected:
            expect(result).to_contain_text("[OBJECT POLICY] refused")
            expect(result).to_contain_text("masked for user:" + EDITOR)
    else:
        expect(result).to_contain_text("CSV")
    print("Verified", expected, "cached" if cached else "uncached", flush=True)


def overview(page, table, label, total=None):
    page.goto(WEB + "/?tab=catalog&conn=fixture&schema=thelook&table=" + table)
    rows = page.get_by_test_id("fig-table-rows")
    about = page.get_by_test_id("catalog-table-about")
    expect(rows).to_be_visible(timeout=20000)
    if total is None:
        expect(page.get_by_test_id("catalog-table-head")).to_contain_text("OrderItem")
        expect(rows).to_contain_text("—")
        expect(rows).to_contain_text("not counted")
        expect(about).to_contain_text("Not counted")
        expect(page.get_by_test_id("catalog-table-overview")).not_to_contain_text("600")
    else:
        expect(rows).to_contain_text(f"{total} in all")
        expect(about).to_contain_text(f"{total} rows")
    capture(page, "overview-" + label)
    print("Verified Overview", table, label, total if total is not None else "withheld", flush=True)


def preview_denied(reader):
    expect(button(reader, "Retry").first).to_be_visible()
    body = reader.locator("body")
    expect(body).to_contain_text("Could not read the sample — [OBJECT POLICY] refused")
    expect(body).to_contain_text(
        "OrderItem.sale_price is confidential — masked for user:" + READER
    )
    expect(button(reader, "Read again")).to_have_count(0)
    expect(reader.get_by_test_id("sample-caveats")).to_have_count(0)
    expect(body).not_to_contain_text("60 rows · 10 columns")
    expect(reader.get_by_text("Returned", exact=True).first).not_to_be_visible()


def verify(browser, ticket):
    owner = sign_in(browser, ticket, "owner@example.invalid")
    assign(owner, READER, "Viewer")
    assign(owner, EDITOR, "Editor")
    group(owner)
    editor = sign_in(browser, ticket, EDITOR)
    editor.goto(WEB + "/?tab=builder&conn=fixture")
    editor.get_by_text("Cache", exact=True).click()
    # Open the manual SQL pane from the default catalog.
    editor.get_by_test_id("rail-table").get_by_text("customers", exact=True).click()
    button(editor, "SQL").click()
    statuses = "SELECT status FROM thelook.orders LIMIT 7"
    items = "SELECT count(*) AS items FROM thelook.order_items"
    users = "SELECT count(*) AS users FROM thelook.users"
    all_items = re.compile(r"^600$", re.MULTILINE)
    no_items = re.compile(r"^0$", re.MULTILINE)
    for sql, expected in ((statuses, "7 rows"), (items, all_items)):
        query(editor, sql, expected)
        query(editor, sql, expected, cached=True)
    capture(editor, "cache-warm")
    reader = sign_in(browser, ticket, READER)
    overview(reader, "order_items", "before", 600)

    # No new session or cache reset between warming and activating the policies.
    build(owner)
    query(editor, items, no_items)
    capture(editor, "filtered-zero")
    query(editor, statuses, "Order.status is confidential", denied=True)
    capture(editor, "cache-denied")
    query(
        editor,
        "SELECT sale_price AS price FROM thelook.order_items LIMIT 5",
        "OrderItem.sale_price is confidential",
        denied=True,
    )
    query(
        editor,
        "SELECT i FROM thelook.order_items AS i LIMIT 1",
        "a whole row could include that property",
        denied=True,
    )
    query(
        editor,
        "SELECT i.* FROM thelook.order_items AS i LIMIT 1",
        "`SELECT *` over order_items would read it",
        denied=True,
    )

    member(owner, EDITOR, True)
    query(editor, items, re.compile(r"^60$", re.MULTILINE))
    query(editor, statuses, "7 rows")
    query(editor, statuses, "7 rows", cached=True)
    capture(editor, "cache-granted")
    member(owner, EDITOR, False)
    query(editor, statuses, "Order.status is confidential", denied=True)
    capture(editor, "cache-revoked")
    query(editor, items, no_items)

    overview(reader, "users", "unrestricted", 100)
    overview(reader, "order_items", "denied")
    reader.get_by_text("Preview", exact=True).first.click()
    preview_denied(reader)
    capture(reader, "reader-denied")
    member(owner, READER, True)
    button(reader, "Retry").first.click()
    expect(reader.locator("body")).to_contain_text("60 rows · 10 columns")
    expect(reader.get_by_test_id("sample-caveats")).to_contain_text(
        "only the OrderItem objects user:" + READER + " may see are shown"
    )
    expect(reader.get_by_text("Returned", exact=True).first).to_be_visible()
    capture(reader, "reader-granted")
    # Keep the preview open for the same-page revocation check.
    other = reader.context.new_page()
    overview(other, "order_items", "filtered")
    other.close()
    member(owner, READER, False)
    button(reader, "Read again").click()
    preview_denied(reader)
    capture(reader, "reader-revoked")
    overview(reader, "order_items", "revoked")

    # Exercise role revocation separately from group membership on an unrestricted table.
    query(editor, users, re.compile(r"^100$", re.MULTILINE))
    query(editor, users, re.compile(r"^100$", re.MULTILINE), cached=True)
    revoke = button(owner.get_by_text(EDITOR, exact=True).first.locator(".."), "Revoke")
    revoke.click()
    expect(revoke).to_have_count(0)
    query(editor, users, "your role does not grant 'analysis.run'", denied=True)
    capture(editor, "role-revoked")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("--chromium")
    args = parser.parse_args()
    with installation(args.fixture) as ticket, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=args.chromium)
        try:
            verify(browser, ticket)
        finally:
            browser.close()
    print("Governance UI checks passed")
