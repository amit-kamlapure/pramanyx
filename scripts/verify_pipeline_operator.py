"""Private signed Chrome check of the pipeline operator view and local materialization."""
import asyncio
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
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from playwright.sync_api import expect, sync_playwright
from verify_incremental_ui import local_signing_keys
from verify_schema_impact import API, EDITOR, VIEWER, WEB, button, offline_fonts, server, sign_in

PIPELINES = API + "/pipelines/workspace"


def child(mode):
    # Install before importing any product code. Only the signed API needs the
    # temporary local issuer. No network access for source changes or workers.
    issuer = urlsplit(os.environ["PRAMANYX_OIDC_ISSUER"])
    if Path.cwd() != Path(os.environ["PRAMANYX_STATE_DIR"]).parent or issuer.hostname != "127.0.0.1":
        raise RuntimeError("Missing disposable installation")

    def guard(event, args):
        if event == "socket.getaddrinfo" and args[0] not in (None, "127.0.0.1", "::1", "localhost"):
            raise PermissionError("External lookup blocked")
        if event in {"socket.connect", "socket.sendto"}:
            if mode != "api" or args[1] != ("127.0.0.1", issuer.port):
                raise PermissionError("Outbound connection blocked")

    sys.addaudithook(guard)
    from pramanyx.agent.bootstrap import register_agent_plugins
    from pramanyx.pipeline import runner

    register_agent_plugins()
    if mode == "api":
        import uvicorn
        # Let the pipeline lifespan register the job without starting unrelated
        # clocks. Only our separate disposable worker advances a tick.
        runner._scheduler().start(paused=True)
        uvicorn.run("pramanyx.api:app", host="127.0.0.1", port=urlsplit(API).port, timeout_graceful_shutdown=4)
    elif mode in ("seed", "correct"):
        from pramanyx.connectors.file.local_upload import LocalUploadConnection
        from pramanyx.control_plane.vending import migrate_uploads_to_org_layout
        from pramanyx.rbac.store import assign_role
        from pramanyx.workspace.store import ensure_default_workspace

        if mode == "seed":
            migrate_uploads_to_org_layout()
            ensure_default_workspace()
            assign_role("default", EDITOR, "analyst")
            assign_role("default", VIEWER, "viewer")
        source = Path("orders.csv")
        source.write_text("id,amount\n7," + ("25" if mode == "seed" else "40") + "\n")
        upload = LocalUploadConnection(connection_id="workspace")
        try:
            upload.ingest_file(source)
        finally:
            upload.close()
    else:
        asyncio.run(worker(mode))


async def worker(mode):
    from pramanyx.pipeline import incremental, runner

    scheduler = runner._scheduler()
    scheduler.start(paused=True)
    try:
        async with runner.lifespan(None):
            if mode == "interrupt":
                original = incremental._page

                def barrier(*args):
                    rows = original(*args)
                    assert [(key, entity, str(amount)) for key, entity, amount in rows] == [("7", "7", "25")]
                    Path("observed").touch()
                    sys.stdin.buffer.read(1)
                    raise SystemExit("The barrier must end with worker termination")

                incremental._page = barrier
            tick = scheduler.get_job(runner._JOB).func
            tick()
            tick()
    finally:
        scheduler.shutdown()


def interrupt(command, root, env):
    with subprocess.Popen([*command, "interrupt"], cwd=root, env=env, stdin=subprocess.PIPE) as proc:
        try:
            deadline = time.monotonic() + 90
            while not (root / "observed").exists():
                if proc.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError("Worker did not reach the read barrier")
                time.sleep(.05)
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=15)
        assert proc.returncode == -signal.SIGKILL
    print("Stopped worker after reading the synthetic change, before commit")


def action(page, label, endpoint):
    with page.expect_response(lambda r: r.url == endpoint and r.request.method == "POST") as reply:
        button(page, label).click()
    assert reply.value.ok, (label, reply.value.status)
    return reply.value.json()


def inspect(page, endpoint):
    with page.expect_response(lambda r: r.url == endpoint and r.request.method == "GET") as reply:
        button(page, "Refresh").click()
    assert reply.value.ok
    return reply.value.json()


def verify_output(page, state, generation, revision, attempt):
    latest = state["automation"]["last_output"]
    assert latest["automatic"] and latest["generation"] == generation
    assert latest["revision"] == revision and latest["attempt"] == attempt and latest["cursor"] == "7"
    receipt, = [item for item in state["history"] if item["revision"] == revision]
    assert all(receipt[k] == v for k, v in latest.items())
    group = page.get_by_role("group", name="Last output")
    for label in (f"Generation {generation}", f"Revision {revision}", f"Attempt {attempt}", "Last key 7"):
        expect(group.get_by_text(label, exact=True)).to_be_visible()
    expect(group.locator("time")).to_have_attribute("datetime", latest["updated"])
    expect(page.locator("time").filter(has_text="Last check")).to_have_attribute("datetime", state["automation"]["checked"])
    expect(group).to_contain_text("unverified")
    return latest


def read_back(page, endpoint, state, amount, operation, out, name):
    revision = state["revision"]
    output = state["automation"]["last_output"]
    assert not state["automation"]["enabled"] and state["total"] == amount
    with page.expect_response(endpoint + "/output/" + str(output["revision"])) as saved:
        button(page, "View rows").first.click()
    assert saved.value.json() == [["7", amount, amount, "7", operation]]
    expect(page.get_by_role("heading", name=f"Saved output · Revision {output['revision']}")).to_be_visible()
    with page.expect_response(lambda r: r.url.startswith(endpoint + f"/values?revision={revision}&")) as values:
        button(page, "View materialized values").click()
    assert values.value.json() == [["7", amount]]
    expect(page.get_by_text(f"Materialized values at revision {revision}", exact=False)).to_be_visible()
    expect(page.get_by_role("row", name=f"7 {amount}", exact=True)).to_be_visible()
    expect(page.get_by_role("row", name=f"7 {operation} {amount} {amount}", exact=True)).to_be_visible()
    page.screenshot(path=out / (name + ".png"))
    print(name, "revision", revision, "output", output, "materialized", amount)
    return dict(revision=revision, checked=state["automation"]["checked"], output=output,
                rows=saved.value.json(), materialized=values.value.json(), status=state["status"])


def journey(browser, credential, command, root, env, out):
    record = {"chrome": browser.version}

    def run(mode):
        subprocess.run([*command, mode], env=env, cwd=root, check=True, timeout=90)

    def api(name):
        return server(root, name, [*command, "api"], root, env, "Uvicorn running on")

    run("seed")
    with api("first"):
        for person in (EDITOR, VIEWER):
            httpx.post(API + "/scim/v2/Users", trust_env=False,
                       headers={"Authorization": "Bearer " + env["PRAMANYX_SCIM_TOKEN"]},
                       json={"userName": person, "active": True}).raise_for_status()
        time.sleep(1.1)
        page = sign_in(browser, EDITOR, credential)
        page.set_viewport_size({"width": 1440, "height": 1620})
        expect(page.get_by_label("Table", exact=True)).to_contain_text("main.orders")
        page.get_by_label("Pipeline name").fill("Orders recovery")
        created = action(page, "Create pipeline", PIPELINES)
        endpoint = PIPELINES + "/" + created["id"]
        url = WEB + "/pipelines?conn=workspace&pipeline=" + created["id"]
        assert created["mode"] == "snapshot" and created["measure"] == "amount"
        expect(page.get_by_text("No rows saved yet")).to_be_visible()
        viewer = sign_in(browser, VIEWER, credential)

        def denied():
            expect(viewer.get_by_text("Your role cannot access pipelines", exact=False)).to_be_visible()
            expect(viewer.get_by_role("group", name="Last output")).to_have_count(0)
            for path in ("", "/values?revision=1", "/output/1"):
                assert viewer.request.get(endpoint + path, headers={"X-Pramanyx-Workspace": "default"}).status == 403
            print("Viewer denied detail, output and materialized values")

        denied()
        action(page, "Start automation", endpoint + "/start")
        page.goto("about:blank")
        viewer.goto("about:blank")

    # Never open the local SQLite WAL in two product processes at once.
    # Keep the signed browser contexts, but let each server release the store.
    interrupt(command, root, env)
    with api("interrupted"):
        page.goto(url, wait_until="domcontentloaded")
        expect(button(page, "Pause automation")).to_be_enabled()
        lost = inspect(page, endpoint)
        assert not lost["history"] and lost["cursor"] is None and lost["revision"] == 0
        assert lost["automation"]["tries"] == 1 and lost["automation"]["last_output"] is None
        expect(page.get_by_text("No rows saved yet")).to_be_visible()
        record["interrupted"] = dict(revision=0, attempt=1, cursor=None, receipts=0)
        page.goto("about:blank")
    time.sleep(max(0, lost["automation"]["due"] - time.time()))
    run("tick")
    with api("recovered"):
        page.goto(url, wait_until="domcontentloaded")
        recovered = action(page, "Pause automation", endpoint + "/pause")
        assert recovered["batches"] == len(recovered["history"]) == 1
        first = verify_output(page, recovered, 1, 1, 2)
        record["recovered"] = read_back(page, endpoint, recovered, "25", "Insert", out, "recovered")
        action(page, "Resume automation", endpoint + "/start")
        page.goto("about:blank")
    run("tick")
    with api("idle"):
        page.goto(url, wait_until="domcontentloaded")
        idle = action(page, "Pause automation", endpoint + "/pause")
        assert len(idle["history"]) == 1 and verify_output(page, idle, 1, 1, 2) == first
        assert idle["automation"]["checked"] > first["updated"]
        expect(page.get_by_text("Idle checks update", exact=False)).to_be_visible()
        record["idle"] = read_back(page, endpoint, idle, "25", "Insert", out, "idle")
        page.goto("about:blank")
        viewer.goto("about:blank")

    # Change only the upstream CSV while the API is down. All pipeline writes
    # go through the real signed controls and the scheduler's own registered tick.
    run("correct")
    with api("corrected"):
        page.goto(url, wait_until="domcontentloaded")
        viewer.goto(url, wait_until="domcontentloaded")
        denied()
        expect(button(page, "Resume automation")).to_be_enabled()
        prior = inspect(page, endpoint)
        assert verify_output(page, prior, 1, 1, 2) == first
        page.get_by_label("Maximum absolute value").fill("30")
        action(page, "Resume automation", endpoint + "/start")
        page.goto("about:blank")
        viewer.goto("about:blank")
    run("tick")
    with api("held"):
        page.goto(url, wait_until="domcontentloaded")
        expect(button(page, "Resume automation")).to_be_enabled()
        held = inspect(page, endpoint)
        assert held["status"] == "Blocked" and held["revision"] == 2
        assert held["history"][0]["generation"] == 5 and held["history"][0]["count"] == 0
        assert verify_output(page, held, 1, 1, 2) == first
        expect(page.get_by_text("Refresh blocked.", exact=False)).to_be_visible()
        record["held"] = read_back(page, endpoint, held, "25", "Insert", out, "held")
        page.get_by_label("Maximum absolute value").fill("")
        action(page, "Resume automation", endpoint + "/start")
        page.goto("about:blank")
    run("tick")
    with api("published"):
        page.goto(url, wait_until="domcontentloaded")
        corrected = action(page, "Pause automation", endpoint + "/pause")
        latest = verify_output(page, corrected, 6, 3, 1)
        assert latest["updated"] > held["automation"]["checked"]
        record["corrected"] = read_back(page, endpoint, corrected, "40", "Update", out, "corrected")
        page.goto("about:blank")
        viewer.goto("about:blank")

    with api("restarted"):
        page.goto(url, wait_until="domcontentloaded")
        expect(button(page, "Resume automation")).to_be_enabled()
        final = inspect(page, endpoint)
        assert verify_output(page, final, 6, 3, 1) == latest
        record["restart"] = read_back(page, endpoint, final, "40", "Update", out, "restart")
        assert record["restart"] == record["corrected"]
        page.goto("about:blank")
    (out / "operator.json").write_text(json.dumps(record, indent=2) + "\n")


def verify(out):
    checkout = Path.cwd().resolve()
    if not checkout.is_relative_to("/private/tmp") or not (checkout / "web/node_modules").resolve().is_relative_to(checkout):
        raise RuntimeError("Use a private checkout and private web copy")
    for address in (WEB, API):
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", urlsplit(address).port))
    expect.set_options(timeout=45000)
    out.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(prefix="operator-", dir=checkout) as temp:
        root = Path(temp)
        shutil.copytree("pramanyx", root / "pramanyx", ignore=shutil.ignore_patterns(
            "__pycache__", "*.db*", "*.sqlite*", "*.duckdb*", ".env*"))
        (root / "data").mkdir()
        common = dict(PATH=os.environ["PATH"], HOME=str(checkout / "home"), TMPDIR=temp,
                      NO_PROXY="localhost,127.0.0.1", HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1")
        web_env = dict(common, NEXT_PUBLIC_API_URL=API, NEXT_PUBLIC_SITE_URL=WEB, NEXT_TELEMETRY_DISABLED="1",
                       NEXT_FONT_GOOGLE_MOCKED_RESPONSES=offline_fonts(root), NODE_USE_ENV_PROXY="1", npm_config_offline="true")
        web = ["node", "node_modules/next/dist/bin/next", "dev", "--webpack", "--hostname", "127.0.0.1",
               "--port", str(urlsplit(WEB).port)]
        with (server(root, "web", web, checkout / "web", web_env, "Ready in"),
              local_signing_keys(root) as (issuer, credential), sync_playwright() as p):
            env = dict(common, PYTHONPATH=temp, PRAMANYX_STATE_DIR=str(root / "data"), PRAMANYX_SKIP_DOTENV="1",
                       PRAMANYX_DISABLE_SCHEDULERS="1", PRAMANYX_REQUIRE_IDENTITY="1", PRAMANYX_EMBED_BACKEND="disabled",
                       OLLAMA_BASE_URL="http://127.0.0.1:1/v1", PRAMANYX_SCIM_REQUIRED="1", PRAMANYX_DEPLOYMENT_ORG="default",
                       PRAMANYX_PORT=str(urlsplit(API).port), PRAMANYX_CORS_ORIGINS=WEB,
                       PRAMANYX_OIDC_ISSUER=issuer, PRAMANYX_OIDC_AUDIENCE="pipeline-ui",
                       PRAMANYX_OIDC_ORG_CLAIM="tenant", PRAMANYX_SCIM_TOKEN=secrets.token_urlsafe(40),
                       SSL_CERT_FILE=str(root / "issuer.pem"), REQUESTS_CA_BUNDLE=str(root / "issuer.pem"))
            browser = p.chromium.launch(channel="chrome", headless=True, args=[
                "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1"])
            try:
                journey(browser, credential, [sys.executable, str(Path(__file__).resolve())], root, env, out)
            finally:
                browser.close()
    print("PASS signed operator recovery and local materialization")


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] in ("seed", "correct", "api", "interrupt", "tick"):
        child(sys.argv[1])
    else:
        verify(Path("operator-captures"))
