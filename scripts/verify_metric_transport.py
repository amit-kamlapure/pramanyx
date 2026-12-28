"""Private Chrome ↔ FastMCP replay. Run only in an isolated copy (see item 43 evidence)."""
import asyncio
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlencode

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from playwright.sync_api import expect, sync_playwright

from tests.integration.test_mcp_stdio_metric import serving

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
PERSON = "reader@example.invalid"
FILTERS = [{"path": "region", "op": "=", "value": "east"}]


def reserve(sock):
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    if port < 20000:
        raise RuntimeError("Expected a private ephemeral port")
    return f"http://127.0.0.1:{port}"


@contextmanager
def frontend(run, origin, api):
    # No network for font downloads, telemetry or package registry checks.
    offline = run / "offline.cjs"
    offline.write_text("""
const net = require('node:net');
const connect = net.Socket.prototype.connect;
net.Socket.prototype.connect = function(...args) {
  const [o] = net._normalizeArgs(args);
  if (!o.path && !['127.0.0.1', 'localhost', '::1'].includes(o.host || 'localhost')) {
    process.nextTick(() => this.destroy(new Error('Offline verification')));
    return this;
  }
  return connect.apply(this, args);
};
module.exports = new Proxy({}, {get: (_, url) => {
  const family = new URL(url).searchParams.get('family').split(':')[0];
  return "@font-face {font-family: '" + family + "'; src: local('Arial');}";
}});
""")
    env = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR")}
    env.update(NEXT_PUBLIC_API_URL=api, NEXT_PUBLIC_SITE_URL=origin, NEXT_TELEMETRY_DISABLED="1",
               NEXT_FONT_GOOGLE_MOCKED_RESPONSES=str(offline), npm_config_offline="true",
               NODE_OPTIONS=f"--require={offline} --max-old-space-size=2048", RAYON_NUM_THREADS="2",
               UV_THREADPOOL_SIZE="2")
    log = run / "next.log"
    with log.open("w") as out:
        proc = subprocess.Popen(
            ["nice", "-n", "10", "node", "node_modules/next/dist/bin/next", "dev", "--webpack",
             "--hostname", "127.0.0.1", "--port", origin.rsplit(":", 1)[1]],
            cwd=WEB, env=env, start_new_session=True, stdout=out, stderr=out)
        try:
            for _ in range(600):
                if proc.poll() is not None:
                    raise RuntimeError(log.read_text()[-1500:])
                if "Ready in" in log.read_text():
                    break
                time.sleep(.1)
            else:
                raise TimeoutError(log.read_text()[-1500:])
            yield
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGTERM)
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()


def check_receipt(page, receipt, plan):
    article = page.locator("article").filter(has=page.get_by_text(f"Receipt {receipt}", exact=True))
    expect(article.get_by_text("17 USD", exact=True)).to_be_visible()
    expect(article.get_by_text("Matches approved version", exact=True)).to_be_visible()
    expect(article.get_by_text('Filter · region = "east"', exact=True)).to_be_visible()
    expect(article.get_by_text(f"Receipt {receipt}", exact=True)).to_be_visible()
    expect(article.get_by_text(f"Plan {plan['id']}", exact=True)).to_be_visible()
    expect(article.locator("details pre")).to_have_text(plan["sql"])


def browser_read(run, cycle, web, api, conn, workspace, prior):
    with sync_playwright() as pw:
        context = pw.chromium.launch_persistent_context(
            run / f"profile-{cycle}", channel="chrome", headless=True, service_workers="block",
            args=["--disable-background-networking", "--disable-component-update", "--disable-sync",
                  "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1", "--no-proxy-server"])
        try:
            context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(
                (web + "/", api + "/")) else r.abort())
            page = context.pages[0]
            page.set_default_timeout(15000)
            url = web + "/intelligence?" + urlencode({"conn": conn})
            if prior:
                assert page.goto(url + "&" + urlencode({"receipt": prior["receipt_id"]}), timeout=90000).ok
                check_receipt(page, prior["receipt_id"], prior["semantic_plan"])
            else:
                assert page.goto(url, timeout=120000).ok
                expect(page.get_by_text("Read scope", exact=True).first).to_be_visible(timeout=30000)
            nav = page.get_by_role("navigation", name="Intelligence")
            nav.get_by_role("button", name="Metrics", exact=True).click()
            expect(page.get_by_role("combobox", name="Connection", exact=True)).to_have_text("Orders")
            page.get_by_role("button", name="Revenue").filter(has_text="sales · v3").click()
            page.get_by_role("combobox", name="Filter field").click()
            page.get_by_role("option", name="region", exact=True).click()
            expect(page.get_by_role("combobox", name="Condition")).to_have_text("=")
            page.get_by_label("Filter value").fill("east")
            with page.expect_response(lambda r: r.url == api + "/metrics/query" and
                                      r.request.method == "POST") as pending:
                page.get_by_role("button", name="Run filtered metric").click()
            response = pending.value
            assert response.ok, response.status
            assert response.request.header_value("X-Pramanyx-Workspace") == workspace
            answer = response.json()
            plan = answer["semantic_plan"]
            assert response.request.post_data_json == {
                "metric": "revenue", "connection_id": conn, "schema_name": "sales",
                "filters": FILTERS, "coworker_digest": plan["definition_digest"]}
            for label in ("Verified execution · v3", "region = east", "17 USD"):
                expect(page.get_by_text(label, exact=True)).to_be_visible()
            page.get_by_role("button", name="Inspect receipt").click()
            expect(nav.get_by_role("button", name="Answers")).to_have_attribute("aria-pressed", "true")
            check_receipt(page, answer["receipt_id"], plan)
            return answer
        finally:
            context.close()


async def delegated_read(run, env, conn):
    params = StdioServerParameters(
        command=sys.executable, cwd=run, env=env,
        args=["-m", "pramanyx.mcp", "--no-automations", "--no-agents", "--no-spotlight"])
    async with stdio_client(params) as streams, ClientSession(*streams) as session:
        await session.initialize()
        result = await session.call_tool("get_metric", {
            "connection": conn, "name": "revenue", "schema": "sales", "filters": FILTERS})
        assert not result.isError, result.content
        return result.structuredContent or json.loads(result.content[0].text)


def compare(api, answer, metric, conn, workspace, saved):
    assert metric["caller"] == "delegated"
    assert metric["scope"] == {"workspace_id": workspace, "connection_id": conn,
                               "schema": "sales", "dataset": "sales"}
    plan = answer["semantic_plan"]
    assert metric["semantic_plan"] == plan and plan["cut"]["filters"] == FILTERS
    assert plan["connection_id"] == conn and plan["definition_digest"]
    assert [f.casefold() for f in plan["filters"]] == ["paid = true"]
    assert metric["sql"] == answer["sql"] == plan["sql"]
    assert metric["rows"] == answer["rows"] and float(metric["value"]) == 17 and metric["unit"] == "USD"
    left, right = answer["receipt_id"], metric["receipt_id"]
    assert left and right and left != right and not saved.intersection({left, right})
    for ref in [left, *saved]:
        diff = api.get("/answer-comparisons/difference", params={
            "left": ref, "right": right}).raise_for_status().json()
        assert diff["same_plan"] and [row["delta"] for row in diff["rows"]] == ["0"]
        for receipt, expected in ((diff["left"], ref), (diff["right"], right)):
            assert receipt["id"] == expected and receipt["plan_verified"]
            assert receipt["connection"] == conn and receipt["metric"] == "revenue" and receipt["version"] == 3
            assert float(receipt["value"]) == 17 and receipt["unit"] == "USD"
            assert receipt["plan_id"] == plan["id"] and receipt["definition_digest"] == plan["definition_digest"]
            assert receipt["cut"]["filters"] == FILTERS and receipt["schema"] == "sales"
    saved.update((left, right))
    print(f"Answers {left}, delegated MCP {right}, plan {plan['id']}, 17 USD, delta 0", flush=True)


def main():
    scratch = ROOT.parent
    if (not __debug__ or not scratch.is_relative_to("/private/tmp") or ROOT != Path.cwd()
            or Path(os.environ["HOME"]).resolve() != scratch / "home"
            or Path(os.environ["PRAMANYX_STATE_DIR"]).resolve() != scratch / "state"
            or os.environ.get("PRAMANYX_SKIP_DOTENV") != "1" or (ROOT / ".git").exists()
            or WEB.is_symlink() or (WEB / "node_modules").is_symlink() or any(WEB.glob(".env*"))):
        raise RuntimeError("Use the isolated checkout and environment in 43.md")
    os.umask(0o077)
    expect.set_options(timeout=15000)
    with tempfile.TemporaryDirectory(dir=scratch / "state") as tmp, socket.socket() as listener:
        run = Path(tmp)
        api = reserve(listener)
        metrics = run / "metrics.json"
        metrics.write_text("[]")
        # Some stores still live relative to the installed package. Keep them fresh on every replay.
        for tree in ("pramanyx", "tests"):
            shutil.copytree(ROOT / tree, run / tree, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        env = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR", "PRAMANYX_SKIP_DOTENV")}
        env.update(PYTHONPATH=str(run), PYTHONDONTWRITEBYTECODE="1")
        env.update(PRAMANYX_LOCAL_USER=PERSON, PRAMANYX_STATE_DIR=str(run), PRAMANYX_METRICS_PATH=str(metrics),
                   PRAMANYX_DELEGATION_FILE=str(run / "person"), PRAMANYX_DISABLE_SCHEDULERS="1",
                   PRAMANYX_REQUIRE_IDENTITY="0", PRAMANYX_API_URL=api,
                   PRAMANYX_PORT=str(listener.getsockname()[1]))
        seed = """from pathlib import Path
import json
from tests.unit.test_mcp_metric_delegation import seed_orders
Path('scope.json').write_text(json.dumps(seed_orders(Path.cwd())))
"""
        subprocess.run([sys.executable, "-c", seed], cwd=run, env=env, check=True, timeout=60)
        conn, workspace = json.loads((run / "scope.json").read_text())
        saved, prior = set(), None
        with socket.socket() as second:
            web = reserve(second)
        env["PRAMANYX_CORS_ORIGINS"] = web
        print(f"Private API {api}, Chrome {web}, workspace {workspace}, connection {conn}", flush=True)
        with frontend(run, web, api):
            for cycle in (1, 2):
                with serving(run, listener, env, cycle), httpx.Client(
                    base_url=api, headers={"X-Pramanyx-Workspace": workspace}, timeout=25, trust_env=False
                ) as client:
                    answer = browser_read(run, cycle, web, api, conn, workspace, prior)
                    person = client.post("/auth/delegation").raise_for_status().json()
                    assert person["user_id"] == PERSON
                    (run / "person").write_text(person["token"])
                    prior = asyncio.run(delegated_read(run, env, conn))
                    compare(client, answer, prior, conn, workspace, saved)
    print("Restart verified. Temporary profiles removed and servers stopped.")


if __name__ == "__main__":
    main()
