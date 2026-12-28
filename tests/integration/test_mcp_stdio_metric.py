"""Roadmap 43. Two cold starts of the API and real MCP stdio, using only temporary stores."""
import asyncio
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


@contextmanager
def serving(root, listener, env, cycle):
    # The parent reserves one loopback port across both processes. No probing other servers.
    run = """import socket, sys, uvicorn
sock = socket.socket(fileno=int(sys.argv[1]))
config = uvicorn.Config('pramanyx.api:app', host='127.0.0.1', port=sock.getsockname()[1], access_log=False)
uvicorn.Server(config).run(sockets=[sock])
"""
    log = root / f"api-{cycle}.log"
    with log.open("w") as output:
        proc = subprocess.Popen([sys.executable, "-c", run, str(listener.fileno())], cwd=root,
                                env=env, pass_fds=(listener.fileno(),), stdout=output, stderr=output)
        try:
            for _ in range(600):
                if proc.poll() is not None:
                    raise RuntimeError(log.read_text()[-1800:])
                if "Application startup complete" in log.read_text():
                    break
                time.sleep(0.1)
            else:
                raise TimeoutError("Loopback API did not start")
            yield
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


async def exercise(root, env, conn, workspace, previous):
    api_key = {"X-Api-Key": env["PRAMANYX_API_KEY"]}
    ui = {**api_key, "X-Pramanyx-Workspace": workspace, "X-Pramanyx-Org": "default",
          "X-Pramanyx-User": "reader@example.invalid"}
    path = Path(env["PRAMANYX_DELEGATION_FILE"])
    filters = [{"path": "region", "op": "=", "value": "east"}]
    async with httpx.AsyncClient(base_url=env["PRAMANYX_API_URL"], timeout=25, trust_env=False) as api:
        async def issue():
            issued = (await api.post("/auth/delegation", headers=ui)).raise_for_status().json()
            assert issued["user_id"] == "reader@example.invalid"
            path.write_text(issued["token"])
            return issued

        if not previous:
            await issue()
        metrics = (await api.get("/metrics", headers=ui, params={"connection_id": conn})).raise_for_status().json()
        selected = next(m for m in metrics if m["name"] == "revenue")
        body = {"metric": "revenue", "connection_id": conn, "schema_name": "sales",
                "coworker_digest": selected["definition_digest"], "filters": filters}
        answer = (await api.post("/metrics/query", headers=ui, json=body)).raise_for_status().json()
        if not previous:
            service = (await api.post("/ledger/v1/principals/service", headers=ui, json={
                "name": "fixture-reader", "connections": [conn], "areas": ["catalog:read"], "entities": ["Order"]
            })).raise_for_status().json()
            key = service["key"]
        else:
            key = previous["key"]
        scoped = {**api_key, "X-Pramanyx-Workspace": workspace, "X-Pramanyx-Service": "fixture-reader",
                  "X-Pramanyx-Service-Key": key, "X-Pramanyx-Tool": "get_metric"}
        read = (await api.post("/metrics/query", headers=scoped, json=body)).raise_for_status().json()
        assert read["rows"] == answer["rows"] and read["receipt_id"]
        denied = await api.post("/metrics/query", headers=scoped, params={"conn_id": conn},
                                json={**body, "connection_id": "ungranted"})
        assert denied.status_code == 403 and denied.json()["detail"]["code"] == "AGENT_GRANT_CONNECTION_DENIED"
        params = StdioServerParameters(command=sys.executable, cwd=root, env=env, args=[
            "-m", "pramanyx.mcp", "--no-automations", "--no-agents", "--no-spotlight"])
        async with stdio_client(params) as streams, ClientSession(*streams) as session:
            await session.initialize()
            tools = {t.name: t for t in (await session.list_tools()).tools}
            assert tools["get_metric"].annotations.readOnlyHint
            result = await session.call_tool("get_metric", {"connection": conn, "name": "revenue",
                                                            "schema": "sales", "filters": filters})
            assert not result.isError, result.content
            metric = result.structuredContent or json.loads(result.content[0].text)
            assert metric["scope"]["workspace_id"] == workspace and metric["caller"] == "delegated"
            assert metric["semantic_plan"] == answer["semantic_plan"] and metric["sql"] == answer["sql"]
            assert metric["rows"] == answer["rows"] and int(metric["value"]) == 17
            assert metric["receipt_id"] != answer["receipt_id"]
            for left in [answer["receipt_id"]] + ([previous["id"]] if previous else []):
                diff = (await api.get("/answer-comparisons/difference", headers=ui,
                                      params={"left": left, "right": metric["receipt_id"]})).raise_for_status().json()
                assert diff["same_plan"] and diff["left"]["plan_verified"] and diff["right"]["plan_verified"]
                assert [row["delta"] for row in diff["rows"]] == ["0"]
            if previous:
                short = await issue()
                first = await session.call_tool("remember_for_me", {"text": "Synthetic preference"})
                assert not first.isError, first.content
                await asyncio.sleep(max(0, short["expires_at"] - time.time() + 0.1))
                second = await session.call_tool("remember_for_me", {"text": "Expired"})
                assert second.isError and "delegation" in second.content[0].text.lower()
                expired = await api.post("/me/memories", headers={**api_key,
                    "X-Pramanyx-Delegation": short["token"]}, json={"text": "Expired"})
                assert expired.status_code == 401
                for headers, expected in [(ui, ["Synthetic preference"]), (api_key, [])]:
                    memories = (await api.get("/me/memories", headers=headers)).raise_for_status().json()["memories"]
                    assert [row["text"] for row in memories] == expected
                print("After restart: previous receipt verified, expired action refused over stdio and HTTP")
            print("Verified 17 USD, equal plans, zero delta, service scope enforced")
            return {"key": key, "id": metric["receipt_id"]}


def test_stdio_read_and_expired_action_across_api_restart(tmp_path):
    root = tmp_path / "app"
    source = Path(__file__).resolve().parents[2]
    for tree in ("pramanyx", "tests"):
        shutil.copytree(source / tree, root / tree, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for folder in ("home", "state", "tmp"):
        (root / folder).mkdir()
    metrics = root / "state" / "metrics.json"
    metrics.write_text("[]")
    env = {"PATH": os.defpath, "HOME": str(root / "home"), "TMPDIR": str(root / "tmp"),
           "PYTHONPATH": str(root), "PRAMANYX_STATE_DIR": str(root / "state"), "PRAMANYX_SKIP_DOTENV": "1",
           "PRAMANYX_LOCAL_USER": "operator@example.invalid", "PRAMANYX_METRICS_PATH": str(metrics),
           "PRAMANYX_DISABLE_SCHEDULERS": "1", "PRAMANYX_API_KEY": secrets.token_urlsafe(32),
           "PRAMANYX_DELEGATION_FILE": str(root / "state" / "person"), "PRAMANYX_REQUIRE_IDENTITY": "0"}
    # Only the seed process opens the stores directly, before the first API starts.
    seed = """from pathlib import Path
import json
from tests.unit.test_mcp_metric_delegation import seed_orders
from pramanyx.metastore.store import add_grant
conn, ws = seed_orders(Path.cwd())
add_grant("service:fixture-reader", "workspace:" + ws, privilege="catalog_read", source="explicit")
Path('scope.json').write_text(json.dumps([conn, ws]))
"""
    subprocess.run([sys.executable, "-c", seed], env=env, cwd=root, check=True, timeout=60)
    conn, workspace = json.loads((root / "scope.json").read_text())
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        assert port not in {3000, 3001, 8000, *range(18380, 18386)}
        print(f"Private API on 127.0.0.1:{port}")
        env.update(PRAMANYX_API_URL=f"http://127.0.0.1:{port}", PRAMANYX_PORT=str(port))
        previous = None
        for cycle, ttl in enumerate(("300", "5")):
            env["PRAMANYX_DELEGATION_TTL_S"] = ttl
            with serving(root, listener, env, cycle):
                previous = asyncio.run(exercise(root, env, conn, workspace, previous))
