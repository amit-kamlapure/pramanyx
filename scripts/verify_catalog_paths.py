"""C2 saved SQL receipts. Run from a built, isolated clone with a fresh output directory.

    python scripts/verify_catalog_paths.py /path/to/new-evidence

The owner changes Default's catalog membership and explicit grant in Chrome.
The analyst keeps the same session, workspace read permission, editor and receipt URL.
Only the API restarts. All application state and signing material are disposable.
"""

import argparse
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet
from playwright.sync_api import expect, sync_playwright
from verify_catalog_namespace import CHECK, GUARD, SQL
from verify_incremental_ui import local_signing_keys
from verify_schema_impact import button, server

ROOT = Path(__file__).resolve().parents[1]
LABEL = "C2 orders"
OWNER = "owner@example.invalid"
ANALYST = "analyst@example.invalid"
GRANTS = "/metastore/workspaces/default/grants"
DENIED = "Catalog unavailable in this workspace."
MISSING = "No receipt is available for this answer."

# Run product code only in the guarded copy. Do not put this catalog in another
# workspace, which could mask Default incorrectly reclaiming it on restart.
SEED = """
import duckdb
from pathlib import Path
from pramanyx.agent.bootstrap import register_agent_plugins
from pramanyx.db.registry import add_connection
from pramanyx.identity import provisioning
from pramanyx.metastore.store import add_grant
from pramanyx.org.context import set_org_id
from pramanyx.rbac.store import assign_role
from pramanyx.workspace.store import ensure_default_workspace

owner, analyst, label = sys.argv[1:]
register_agent_plugins()
set_org_id("default")
ensure_default_workspace()
for who, role in [(owner, "owner"), (analyst, "analyst")]:
    assign_role("default", who, role)
    provisioning.save("default", {"email": who, "active": True})
add_grant("user:" + analyst, "workspace:default", privilege="catalog_read",
          source="explicit", org_id="default")
path = Path("orders.duckdb").resolve()
with duckdb.connect(str(path)) as db:
    db.execute("CREATE TABLE orders AS SELECT * FROM (VALUES (1, 13), (2, 29)) AS t(id, amount)")
print(add_connection(label, "duckdb", str(path), workspace_id="default"))
"""

# A deleted artifact would give the same 404. Check the exact historical version
# offline after both API processes have stopped, without granting access back.
RETAINED = """
from pramanyx.kernel.ledger import Ledger
from pramanyx.org.context import set_org_id
set_org_id("default")
cid, rid, sql = sys.argv[1:]
row = Ledger.default().artifact_by_id(rid)
assert row and row["kind"] == "builder" and row["conn_id"] == cid
assert row["payload"]["sql"] == sql
"""


def response_for(scope, url, method="GET"):
    # Include popups, exclude CORS preflights and similarly named subresources.
    return scope.expect_event(
        "response", predicate=lambda r: r.url == url and r.request.method == method
    )


def sign_in(browser, web, api, credential, who, allowed):
    context = browser.new_context(viewport={"width": 1550, "height": 1100}, service_workers="block")
    context.set_default_timeout(30000)
    context.route("**/*", lambda route: route.continue_()
                  if route.request.url.startswith(tuple(allowed)) else route.abort())
    context.add_init_script(f"localStorage.setItem('pramanyx.apiBase', '{api}')")
    page = context.new_page()
    page.goto(web + "/?tab=home")
    button(page, "Sign in").first.click()
    page.get_by_label("ID token").fill(credential(who))
    with response_for(page, api + "/auth/session", "POST") as session:
        button(page, "Continue").click()
    # Successful login reloads the page. Verify the resulting cookie session
    # instead of racing the navigation to read the old document's response body.
    assert session.value.status == 200
    expect(page.get_by_title(who, exact=True)).to_be_visible()
    me = read(page, api, "/rbac/me")
    assert me["signed_in"] and me["user_id"] == who
    return page


def read(page, api, path, expected=200):
    """Use the page's installed fetch, including its own workspace and session."""
    status, body = page.evaluate(
        """async url => {
            const r = await fetch(url, {cache: "no-store"});
            return [r.status, await r.json()];
        }""", api + path,
    )
    assert status == expected, (path, status, expected)
    return body


def check_paths(owner, analyst, api, cid, member, granted):
    me = read(analyst, api, "/rbac/me")
    assert me["signed_in"] and me["user_id"] == ANALYST and "analyst" in me["roles"]
    assert "admin.manage_org" not in me["permissions"]
    ws = read(analyst, api, "/workspaces/default")
    assert (cid in ws["connection_ids"]) == member
    assert (cid in read(owner, api, GRANTS)["catalogs"]) == granted
    assert (cid in ws["accessible_connection_ids"]) == (member or granted)
    connections = read(analyst, api, "/connections")
    assert any(c["id"] == cid for c in connections) == (member or granted)


def permissions(owner, web, cid):
    owner.goto(f"{web}/?tab=catalog&conn={cid}")
    owner.get_by_label("Search catalog", exact=True).fill(LABEL)
    owner.locator('div[tabindex="0"]').get_by_text(LABEL, exact=True).first.click()
    owner.get_by_test_id("catalog-tools").click()
    owner.get_by_role("menuitem", name="Permissions", exact=True).click()
    panel = owner.get_by_role("region", name="Catalog permissions")
    expect(panel).to_contain_text(cid)
    return panel


def change_grant(owner, panel, api, cid, *, grant):
    button(panel, "Grant access to Default" if grant else "Revoke grant for Default").click()
    confirm = owner.get_by_test_id("confirm-dialog")
    expect(confirm).to_contain_text("Default to " + LABEL)
    if not grant:
        expect(confirm).to_contain_text("This removes the last workspace access path.")
    path = GRANTS if grant else GRANTS + "/" + cid
    with response_for(owner, api + path, "POST" if grant else "DELETE") as changed:
        button(confirm, "Grant" if grant else "Revoke").click()
    assert changed.value.status == 200
    assert (cid in changed.value.json()["catalogs"]) == grant


def remove_membership(owner, api, cid):
    button(owner, "Switch workspace").click()
    button(owner, "Manage Default").click()
    item = owner.locator("label").filter(has_text=LABEL)
    expect(item.get_by_role("checkbox")).to_be_checked()
    item.get_by_text(LABEL, exact=True).click()
    expect(item.get_by_role("checkbox")).not_to_be_checked()
    with response_for(owner, api + "/workspaces/default", "PUT") as saved:
        button(owner, "Save").click()
    assert saved.value.status == 200 and cid not in saved.value.json()["connection_ids"]
    expect(owner.get_by_text("Default · connections", exact=True)).to_have_count(0)


def open_editor(page, web, cid):
    page.goto(f"{web}/?tab=query&conn={cid}")
    new = page.get_by_text("New SQL query", exact=True).first
    editor = page.get_by_test_id("sql-editor-column").locator(".cm-content:visible").first
    new.or_(editor).first.wait_for()
    if not editor.count():
        new.click()
    editor.click()
    page.keyboard.press("ControlOrMeta+a")
    page.keyboard.insert_text(SQL)
    page.keyboard.press("Escape")
    expect(editor).to_have_text(SQL)


def run_sql(page, api, cid, out, visible):
    col = page.get_by_test_id("sql-editor-column")
    with response_for(page, api + "/query/run", "POST") as run:
        col.get_by_test_id("sql-run").click()
    response = run.value
    request = response.request.post_data_json
    assert request["conn_id"] == cid and request["sql"] == SQL and not request["use_cache"]
    assert response.request.headers.get("x-pramanyx-workspace") == "default"
    assert response.status == (200 if visible else 404), response.status
    result = response.json()
    if visible:
        assert not result.get("error") and not result["cached"] and result["rows"] == [[42]]
        assert result["sql"] == SQL and result["receipt_id"] and result["run_id"]
        expect(col.get_by_test_id("results-status")).to_contain_text("Succeeded")
        expect(col.get_by_text("42", exact=True).first).to_be_visible()
        expect(col.get_by_title("The signed provenance record for this run")).to_have_attribute(
            "href", "/receipt/" + result["receipt_id"]
        )
    else:
        assert result == {"detail": DENIED}
        expect(col.get_by_test_id("run-error-message")).to_have_text(DENIED)
        expect(col.get_by_test_id("results-status")).to_have_count(0)
        expect(col.get_by_role("button", name="CSV")).to_have_count(0)
        expect(col.get_by_title("The signed provenance record for this run")).to_have_count(0)
    page.screenshot(path=out / "sql.png")
    fields = ("run_id", "receipt_id", "rows", "cached", "detail")
    return {"status": response.status, **{key: result[key] for key in fields if key in result}}


def receipt(analyst, web, api, rid, cid, out, visible, previous):
    path = "/receipt/" + rid
    context = analyst.context
    with response_for(context, api + path) as opened, response_for(context, api + path + "/trace") as trace:
        if previous is None:
            with context.expect_page() as popup:
                analyst.get_by_title("The signed provenance record for this run").click()
            page = popup.value
        else:
            page = previous
            page.reload()
    expect(page).to_have_url(web + path)
    panel = page.get_by_role("main", name="Why this number — Trust Receipt")
    status = 200 if visible else 404
    for response in (opened.value, trace.value):
        assert response.request.headers.get("x-pramanyx-workspace") == "default"
        assert response.status == status, (response.url, response.status)
    sources = read(page, api, path + "/sources", status)
    record = opened.value.json()
    if visible:
        assert record["id"] == rid and record["connection"]["id"] == cid
        assert record["mode"] == "builder" and [q["sql"] for q in record["executed_sql"]] == [SQL]
        assert any(c["table"] == "main.orders" and c["column"] == "amount"
                   for c in record["columns"]["columns"])
        assert trace.value.json()["receipt_id"] == sources["receipt_id"] == rid
        assert sources["connection_id"] == cid
        expect(panel.get_by_text("server-signed", exact=True)).to_be_visible()
        expect(panel.locator("pre").filter(has_text=SQL)).to_be_visible()
    else:
        assert record == trace.value.json() == sources == {"detail": "No such receipt"}
        expect(panel.get_by_text(MISSING, exact=True)).to_be_visible()
        expect(panel).not_to_contain_text("main.orders")
        expect(panel.locator("pre")).to_have_count(0)
        expect(panel.get_by_test_id("receipt-columns")).to_have_count(0)
    page.screenshot(path=out / "receipt.png", full_page=True)
    return page, {"id": rid, "status": opened.value.status, "trace_status": trace.value.status,
                  "sources_status": status, "detail": record.get("detail")}


def exercise(browser, credential, web, api, boot, output, cid):
    allowed = {web + "/"}
    stages = []
    original = history = None

    def check(stage, member, granted):
        nonlocal original, history
        out = output / stage
        out.mkdir()
        check_paths(owner, analyst, api, cid, member, granted)
        visible = member or granted
        result = run_sql(analyst, api, cid, out, visible)
        if original is None:
            original = result["receipt_id"]
        elif visible:
            assert result["receipt_id"] != original
        history, evidence = receipt(analyst, web, api, original, cid, out, visible, history)
        stages.append(dict(stage=stage, member=member, granted=granted, query=result,
                           historical_receipt=evidence))
        print("PASS", stage, "SQL", result.get("rows", result.get("detail")),
              "original receipt", original, evidence["status"], flush=True)

    with boot("initial"):
        allowed.add(api + "/")
        owner = sign_in(browser, web, api, credential, OWNER, allowed)
        analyst = sign_in(browser, web, api, credential, ANALYST, allowed)
        panel = permissions(owner, web, cid)
        expect(panel).to_contain_text("Visible through membership")
        change_grant(owner, panel, api, cid, grant=True)
        expect(panel).to_contain_text("Member and explicit grant")
        owner.screenshot(path=output / "both-paths.png")
        open_editor(analyst, web, cid)
        check("both", True, True)

        remove_membership(owner, api, cid)
        panel = permissions(owner, web, cid)
        expect(panel).to_contain_text("Visible through an explicit grant")
        owner.screenshot(path=output / "grant-only.png")
        check("grant-only", False, True)

        change_grant(owner, panel, api, cid, grant=False)
        check("revoked", False, False)
        allowed.remove(api + "/")

    with boot("restart"):
        allowed.add(api + "/")
        check("restart", False, False)
        allowed.remove(api + "/")
    return original, stages


def run(output):
    if not __debug__:
        raise SystemExit("Run with Python assertions enabled.")
    build = (ROOT / "web/.next/BUILD_ID").read_text().strip()
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise SystemExit("Use a fresh output directory.")
    expect.set_options(timeout=25000)
    with tempfile.TemporaryDirectory(prefix="c2-catalog-") as tmp:
        root = Path(tmp).resolve()
        shutil.copytree(ROOT / "pramanyx", root / "pramanyx", ignore=shutil.ignore_patterns(
            "__pycache__", ".env*", "*.db*", "*.sqlite*", "*.duckdb*"))
        (root / "data").mkdir()
        (root / "sitecustomize.py").write_text(GUARD)
        # Serve the clone's production build without loading its dotenv files or
        # sharing a Next cache. Both servers must announce their own startup.
        site = root / "web"
        shutil.copytree(ROOT / "web/.next", site / ".next",
                        ignore=shutil.ignore_patterns("cache", "dev", ".env*"))
        shutil.copy(ROOT / "web/package.json", site)
        for name in ("node_modules", "public"):
            (site / name).symlink_to(ROOT / "web" / name, target_is_directory=True)
        with socket.socket() as front, socket.socket() as back:
            front.bind(("127.0.0.1", 0))
            back.bind(("127.0.0.1", 0))
            web_port, api_port = str(front.getsockname()[1]), str(back.getsockname()[1])
        web = "http://127.0.0.1:" + web_port
        api = "http://127.0.0.1:" + api_port
        base = dict(PATH=os.environ["PATH"], HOME=str(root), TMPDIR=str(root))
        web_env = dict(base, NEXT_TELEMETRY_DISABLED="1", NEXT_PUBLIC_API_URL=api, PRAMANYX_API_URL=api)
        web_cmd = ["node", "node_modules/next/dist/bin/next", "start", "--hostname", "127.0.0.1",
                   "--port", web_port]
        with (local_signing_keys(root) as (issuer, credential),
              server(root, "web", web_cmd, site, web_env, "Ready in"), sync_playwright() as p):
            env = dict(base, PYTHONPATH=str(root), PRAMANYX_SKIP_DOTENV="1",
                       PRAMANYX_STATE_DIR=str(root / "data"), PRAMANYX_PORT=api_port,
                       PRAMANYX_CORS_ORIGINS=web, PRAMANYX_DISABLE_SCHEDULERS="1",
                       PRAMANYX_EMBED_BACKEND="disabled", PRAMANYX_REQUIRE_IDENTITY="1",
                       PRAMANYX_DEPLOYMENT_ORG="default", PRAMANYX_SCIM_TOKEN=secrets.token_urlsafe(40),
                       PRAMANYX_SECRET_KEY=Fernet.generate_key().decode(), PRAMANYX_OIDC_ISSUER=issuer,
                       PRAMANYX_OIDC_AUDIENCE="pipeline-ui", PRAMANYX_OIDC_ORG_CLAIM="tenant",
                       SSL_CERT_FILE=str(root / "issuer.pem"), REQUESTS_CA_BUNDLE=str(root / "issuer.pem"))
            cid = subprocess.check_output(
                [sys.executable, "-c", CHECK + SEED, OWNER, ANALYST, LABEL],
                cwd=root, env=env, text=True,
            ).strip().splitlines()[-1]

            def boot(cycle):
                command = [sys.executable, "-c", CHECK + "import uvicorn; uvicorn.main()",
                           "pramanyx.api:app", "--host", "127.0.0.1", "--port", api_port,
                           "--no-access-log", "--timeout-graceful-shutdown", "5"]
                return server(root, cycle, command, root, env, "Uvicorn running on")

            browser = p.chromium.launch(channel="chrome", headless=True, env=base, args=[
                "--disable-background-networking", "--no-proxy-server",
                "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])
            try:
                rid, stages = exercise(browser, credential, web, api, boot, output, cid)
                version = browser.version
            finally:
                browser.close()
            subprocess.run([sys.executable, "-c", CHECK + RETAINED, cid, rid, SQL],
                           cwd=root, env=env, check=True)
    report = dict(chrome=version, build=build, analyst=ANALYST, workspace="default", connection=cid, sql=SQL,
                  retained_receipt=rid, stages=stages)
    (output / "catalog-paths.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    run(parser.parse_args().output)
