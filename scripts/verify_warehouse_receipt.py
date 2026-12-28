"""Private item 02 replay. Run in a fresh scratch checkout only, as described in 02.md."""
from __future__ import annotations

import json
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from urllib.parse import urlencode

import httpx
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
SCRATCH = ROOT.parent
STATE = SCRATCH / "state"
AUTHOR = "analyst@example.invalid"
READER = "viewer@example.invalid"
DESKTOP = {"width": 1440, "height": 930}
NARROW = {"width": 390, "height": 844}


def isolated():
    if (not __debug__ or not SCRATCH.is_relative_to("/private/tmp") or not SCRATCH.name.startswith("px-02.")
            or ROOT != Path.cwd() or (ROOT / ".git").exists() or os.environ.get("PYTHONPATH") != str(ROOT)
            or os.environ.get("PRAMANYX_SKIP_DOTENV") != "1"
            or any(Path(os.environ[k]).resolve() != SCRATCH / p for k, p in (
                ("HOME", "home"), ("TMPDIR", "tmp"), ("PRAMANYX_STATE_DIR", "state")))
            or any(p.is_symlink() or any(p.glob(".env*")) for p in (ROOT, WEB, WEB / "node_modules", ROOT / "pramanyx"))):
        raise RuntimeError("Use a fresh private checkout, isolated environment and copied web dependencies")
    os.umask(0o077)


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
               NODE_OPTIONS=f"--require={offline} --max-old-space-size=4096", RAYON_NUM_THREADS="2",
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


def serve(fd):
    """Run the real API with only the synthetic cursor behind the registered adapter."""
    def offline(event, args):
        if event in ("socket.connect", "socket.getaddrinfo") and (
                event == "socket.getaddrinfo" or args[0].family != socket.AF_UNIX):
            raise PermissionError("No outbound network in the fixture API")

    sys.addaudithook(offline)
    import uvicorn
    from tests.unit.test_warehouse_receipt import _ADAPTER, _Cursor, _ENGINE, _FIRST, _SECOND, _SQL
    from pramanyx.api import app
    from pramanyx.db.registry import add_connection
    from pramanyx.metastore.models import user_principal, workspace_principal
    from pramanyx.metastore.store import add_grant
    from pramanyx.rbac.store import assign_role
    from pramanyx.workspace.store import ensure_default_workspace, list_workspaces

    scope = STATE / "scope.json"
    if not scope.exists():
        ensure_default_workspace()
        workspace = next(w.id for w in list_workspaces() if w.is_default)
        assign_role("default", AUTHOR, "analyst")
        assign_role("default", READER, "viewer")
        for uid in (AUTHOR, READER):
            add_grant(principal=user_principal(uid), securable=workspace_principal(workspace),
                      privilege="catalog_read", source="explicit", org_id="default")
        conn = add_connection("Synthetic warehouse", _ENGINE.type, "", workspace_id=workspace)
        scope.write_text(json.dumps([conn, workspace]))
    conn, _ = json.loads(scope.read_text())

    class Cursor(_Cursor):
        def execute(self, sql):
            if _SQL in sql:
                log = STATE / "reads"
                count = len(log.read_text().splitlines()) if log.exists() else 0
                self.value = {0: _FIRST, 2: _SECOND}.get(count)
                with log.open("a") as out:
                    print("read", file=out)
            elif "INFORMATION_SCHEMA" not in sql.upper() and "CURRENT_VERSION" not in sql.upper():
                raise ValueError("Only the synthetic SELECT is supported")
            super().execute(sql)

        def fetchall(self):
            return []

        def fetchone(self):
            return ("synthetic",)

    def connect(self, dsn="", schema_name=None, connection_id="", meta=None):
        from types import SimpleNamespace
        assert connection_id == conn
        self._connection_id, self._schema_name = conn, "default"
        self._conn = SimpleNamespace(cursor=lambda: Cursor(None), close=lambda: None)

    _ADAPTER.__init__ = connect
    sock = socket.socket(fileno=fd)
    assert sock.getsockname()[0] == "127.0.0.1" and sock.getsockname()[1] >= 20000
    config = uvicorn.Config(app, host="127.0.0.1", port=sock.getsockname()[1], access_log=False)
    uvicorn.Server(config).run(sockets=[sock])


@contextmanager
def backend(listener, env, cycle):
    log = STATE / f"backend-{cycle}.log"
    with log.open("w") as output:
        proc = subprocess.Popen([sys.executable, "-u", __file__, "--serve", str(listener.fileno())],
                                pass_fds=(listener.fileno(),), env=env, stdout=output, stderr=output)
        try:
            for _ in range(900):
                if proc.poll() is not None:
                    raise RuntimeError(log.read_text()[-1200:])
                if "Application startup complete" in log.read_text():
                    break
                time.sleep(.1)
            else:
                raise TimeoutError("Private API startup")
            yield json.loads((STATE / "scope.json").read_text())
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                    raise
    assert "Application shutdown complete" in log.read_text()


def headers(person, workspace):
    # Match Playwright's lowercase keys so there is exactly one workspace header.
    return {"x-pramanyx-user": person, "x-pramanyx-org": "default",
            "x-pramanyx-workspace": workspace, "x-api-key": os.environ["PRAMANYX_API_KEY"]}


def check_receipt(page, web, api, workspace, ref, kind, *, dismiss=None, fresh=False):
    from pramanyx.trust.receipt import verify
    from tests.unit.test_warehouse_receipt import _FIRST, _SECOND, _SQL, _ENGINE

    path = "/receipt/" + ref
    trigger = page.get_by_role("button", name="Why this number — open the Trust Receipt")
    with page.expect_response(lambda res: res.url == api + path and res.request.method == "GET") as received:
        if dismiss == "click":
            trigger.click()
        elif dismiss:
            expect(trigger).to_be_focused()
            page.keyboard.press("Enter")
        else:
            page.goto(web + path, wait_until="domcontentloaded")
    response = received.value
    assert response.ok and response.request.header_value("X-Pramanyx-Workspace") == workspace
    signed = response.json()
    assert verify(signed) and signed["id"] == ref and signed["mode"] == "builder"
    assert [row["sql"] for row in signed["executed_sql"]] == [_SQL]
    assert "history_id" not in signed and "history_id" not in signed.get("warehouse_execution", {})
    if kind != "cached":
        assert "no-store" in response.headers["cache-control"]
    fixture = SCRATCH / "fixtures" / (kind + ".json")
    if fixture.exists() and not fresh:
        original = json.loads(fixture.read_text())
        assert original["executed_sql"] == signed["executed_sql"]
        assert original.get("warehouse_execution") == signed.get("warehouse_execution")
    panel = page.get_by_role("dialog" if dismiss else "main", name="Why this number — Trust Receipt")
    expect(panel.get_by_text("server-signed", exact=True)).to_be_visible()
    expect(panel.get_by_text(_SQL, exact=True)).to_be_visible()
    expect(panel.get_by_text("Receipt " + ref, exact=False)).to_be_visible()
    label = panel.get_by_text("Warehouse execution", exact=True)
    if kind in ("allowed", "unknown"):
        expected = (_SECOND if fresh else _FIRST) if kind == "allowed" else None
        w = signed["warehouse_execution"]
        assert w["statement_id"] == expected and w["dialect"] == _ENGINE.dialect
        assert w["effective_principal"] is None and w["identity_status"] == "unverified"
        assert w["charged_usage"] == dict(status="unknown", amount=None, currency=None, source=None)
        expect(label).to_be_visible()
        facts = panel.locator("dl").filter(has_text="Statement ID")
        expect(facts.get_by_text(_ENGINE.label, exact=True)).to_be_visible()
        expect(facts.get_by_text("Unverified", exact=True)).to_be_visible()
        expect(facts.get_by_text("Unknown", exact=True)).to_have_count(1 if expected else 2)
        if expected:
            expect(facts.get_by_text("Reported by the SQL driver")).to_be_visible()
            code = facts.get_by_text(expected, exact=True)
            expect(code).to_be_visible()
            assert facts.evaluate("(el) => el.scrollWidth <= el.clientWidth + 1")
            assert code.evaluate("(el) => el.getBoundingClientRect().right <= innerWidth")
    else:
        assert "warehouse_execution" not in signed
        expect(label).to_have_count(0)
    if kind != "allowed":
        for private in (_FIRST, _SECOND):
            assert private not in json.dumps(signed) and private not in page.content()
    if dismiss:
        close = panel.get_by_role("button", name="Close", exact=True)
        expect(close).to_be_focused()
        assert close.evaluate("""el => {
            const r = el.getBoundingClientRect()
            return el.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2))
        }"""), "Drawer Close button centre obscured"
        if dismiss == "click":
            close.click()
        else:
            page.keyboard.press(dismiss)
        expect(panel).to_have_count(0)
        expect(trigger).to_be_focused()
    print("drawer" if dismiss else "page", page.viewport_size["width"], kind, ref,
          "HMAC verified", dismiss or "", flush=True)


def run_builder(page, web, api, workspace, conn, query, *, fresh=False):
    from tests.unit.test_warehouse_receipt import _FIRST, _SECOND, _SQL

    page.goto(web + "/?" + urlencode(dict(tab="query", mode="visual", conn=conn, query=query)),
              wait_until="domcontentloaded")
    run = page.get_by_role("button", name="Run", exact=True)
    expect(run).to_be_enabled(timeout=45000)
    ids = {}
    for kind in (("allowed",) if fresh else ("allowed", "cached", "unknown")):
        if not fresh and kind != "cached":
            page.get_by_text("Cache", exact=True).click()
        with page.expect_response(lambda r: r.url == api + "/query/run" and r.request.method == "POST") as pending:
            run.click()
        res = pending.value
        assert res.ok and res.request.post_data_json["conn_id"] == conn
        body = res.json()
        assert body["sql"] == _SQL and body["rows"] == [["17"]] and body["cached"] == (kind == "cached")
        assert _FIRST not in res.text() and _SECOND not in res.text()
        ids[kind] = body["receipt_id"]
        for size in ((DESKTOP, NARROW) if kind == "allowed" else (DESKTOP,)):
            page.set_viewport_size(size)
            for dismiss in (("click", "Enter", "Escape") if kind == "allowed" else ("click",)):
                check_receipt(page, web, api, workspace, ids[kind], kind, dismiss=dismiss, fresh=fresh)
        page.set_viewport_size(DESKTOP)
    assert len(set(ids.values())) == (1 if fresh else 3)
    return ids


def browser(cycle, web, api, conn, workspace, query, saved):
    with sync_playwright() as pw, tempfile.TemporaryDirectory(dir=SCRATCH / "tmp") as profile:
        ctx = pw.chromium.launch_persistent_context(
            profile, channel="chrome", headless=True, service_workers="block",
            viewport=DESKTOP, args=[
                "--disable-background-networking", "--disable-component-update", "--disable-sync",
                "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1", "--no-proxy-server"])
        try:
            def route(r):
                if r.request.url.startswith(web + "/"):
                    return r.continue_()
                if r.request.url.startswith(api + "/"):
                    return r.continue_(headers={**r.request.headers, **headers(person, workspace)})
                return r.abort()

            person = AUTHOR
            ctx.route("**/*", route)
            page = ctx.pages[0]
            page.set_default_timeout(45000)
            page.set_default_navigation_timeout(115000)
            print("Chrome", ctx.browser.version, "cycle", cycle, flush=True)
            runs = run_builder(page, web, api, workspace, conn, query, fresh=bool(saved))
            if saved:
                assert runs["allowed"] not in saved.values()
            else:
                saved = runs
            page.set_viewport_size(NARROW)
            for kind, ref in saved.items():
                check_receipt(page, web, api, workspace, ref, kind)
            page.close()
            person = READER
            page = ctx.new_page()
            check_receipt(page, web, api, workspace, saved["allowed"], "restricted")
            return saved
        except Exception:
            print("Page:", page.locator("body").inner_text(timeout=4000)[:850], flush=True)
            raise
        finally:
            ctx.close()


def main():
    from tests.unit.test_warehouse_receipt import _SQL
    assert not (STATE / "scope.json").exists(), "Use a fresh state directory"
    expect.set_options(timeout=15000)
    os.environ.update(PRAMANYX_API_KEY=secrets.token_hex(32), PRAMANYX_RECEIPT_SECRET=secrets.token_hex(32))
    with socket.socket() as listener:
        api = reserve(listener)
        with socket.socket() as second:
            web = reserve(second)
        env = dict(os.environ, PRAMANYX_DISABLE_SCHEDULERS="1", PRAMANYX_IDENTITY_FROM_PROXY="1",
                   PRAMANYX_REQUIRE_IDENTITY="1",
                   PRAMANYX_API_URL=api, PRAMANYX_PORT=api.rsplit(":", 1)[1], PRAMANYX_CORS_ORIGINS=web)
        saved = query = None
        print("Private endpoints", web, api, flush=True)
        for cycle in (1, 2):
            run = STATE / f"cycle-{cycle}"
            run.mkdir()
            with backend(listener, env, cycle) as (conn, workspace), frontend(run, web, api):
                with httpx.Client(base_url=api, timeout=20, trust_env=False,
                                  headers=headers(AUTHOR, workspace)) as client:
                    if not query:
                        query = client.post("/saved-queries", json={
                            "connection_id": conn, "name": "Private total", "sql": _SQL,
                            "spec": {"limit": 1000}}).raise_for_status().json()["id"]
                    saved = browser(cycle, web, api, conn, workspace, query, saved)
                    assert (STATE / "reads").read_text().splitlines() == ["read"] * (cycle + 1)
    for origin in (web, api):
        with socket.socket() as check:
            check.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            check.bind(("127.0.0.1", int(origin.rsplit(":", 1)[1])))
    print("Verified restart, exactly three synthetic reads and both ports released.")


if __name__ == "__main__":
    isolated()
    if len(sys.argv) == 3 and sys.argv[1] == "--serve":
        serve(int(sys.argv[2]))
    else:
        main()
