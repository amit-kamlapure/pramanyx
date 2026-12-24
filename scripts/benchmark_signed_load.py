"""Bounded, offline API load and worker recovery drill. See docs/SIGNED_LOAD.md."""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter, defaultdict
from contextlib import AsyncExitStack, closing
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

ISSUER = "https://issuer.example.test"
AUDIENCE = "signed-load"
ORGS = ("default", "east")
EDITOR = "editor@example.test"
READERS = [f"reader{i}@example.test" for i in range(4)]
READ = "/metrics/capacity"
ROLES = "/rbac/assignments"


def run(seconds=32):
    if not 32 <= seconds <= 300:
        raise ValueError("Choose 32 through 300 seconds")
    # Several stores are relative to __file__, others to cwd. Give both a blank
    # installation. Never forward a developer's DB URL, store overrides or dotenv.
    with tempfile.TemporaryDirectory(prefix="signed-load-") as tmp:
        root = Path(tmp).resolve()
        script = Path(__file__).resolve()
        # Keep unrelated files, symlinks and local state out of the test installation.
        def ignore(folder, names):
            return [name for name in names if name == "__pycache__" or (Path(folder) / name).is_symlink()
                    or not ((Path(folder) / name).is_dir() or name.endswith(".py"))]

        shutil.copytree(script.parents[1] / "pramanyx", root / "pramanyx",
                        ignore=ignore)
        shutil.copyfile(script, root / "drill.py")
        (root / "data").mkdir()
        env = dict(HOME=str(root), TMPDIR=str(root), PRAMANYX_HOME=str(root / "home"),
                   PRAMANYX_STATE_DIR=str(root / "data"), PRAMANYX_SKIP_DOTENV="1",
                   PRAMANYX_DISABLE_SCHEDULERS="1", PRAMANYX_REQUIRE_IDENTITY="1",
                   PRAMANYX_OIDC_ISSUER=ISSUER, PRAMANYX_OIDC_AUDIENCE=AUDIENCE,
                   PRAMANYX_OIDC_ORG_CLAIM="org", PRAMANYX_RBAC_AUTO_BOOTSTRAP="0")
        cmd = [sys.executable, "-IB", "-c", "import sys; sys.path.insert(0, '.'); import drill; drill.exercise(int(sys.argv[1]))",
               str(seconds)]
        return subprocess.run(cmd, env=env, cwd=root, timeout=seconds + 68).returncode


def seed(org, total):
    from pramanyx.db.registry import add_connection
    from pramanyx.org.context import using_org
    from pramanyx.rbac.store import assign_role
    from pramanyx.semantic.execution_plan import definition_digest
    from pramanyx.semantic.metrics import MetricDefinition, save_metric

    with using_org(org):
        path = Path.cwd() / f"{org}.sqlite"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE orders(amount INTEGER)")
            db.executemany("INSERT INTO orders VALUES (?)", [(10,), (total - 10,)])
        conn = add_connection("Orders", "sqlite", str(path))
        metric = MetricDefinition(name="freight", connection=conn, schema_name="main",
                                  label="Freight", tables=["orders"], approved_by="owner@example.test",
                                  sql="SELECT SUM(amount) AS freight FROM orders")
        save_metric(metric)
        assign_role(org, "owner@example.test", "owner")
        assign_role(org, EDITOR, "analyst")
        for user in READERS:
            assign_role(org, user, "analyst")
        return dict(connection_id=conn, metric=metric.name, schema_name="main",
                    coworker_digest=definition_digest(metric))


def exercise(seconds):
    root = Path.cwd()
    if (Path(__file__).resolve() != root / "drill.py" or os.getenv("PRAMANYX_STATE_DIR") != str(root / "data")
            or os.getenv("PRAMANYX_HOME") != str(root / "home") or any((root / "data").iterdir())):
        raise RuntimeError("Use the isolated launcher")

    def offline(event, args):
        if event in {"socket.connect", "socket.bind", "socket.getaddrinfo"}:
            raise RuntimeError("Network access disabled during benchmark")

    sys.addaudithook(offline)
    logging.basicConfig(level=logging.WARNING)
    from cryptography.hazmat.primitives.asymmetric import rsa
    from pramanyx.security import oidc

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    # Same seam as tests/integration/test_oidc_identity.py. No discovery or JWKS server.
    oidc._signing_key = lambda token: key.public_key()
    asyncio.run(main(key, seconds))


async def main(key, seconds):
    import httpx
    import jwt
    from pramanyx.agent.bootstrap import register_agent_plugins
    from pramanyx.api import app
    from pramanyx.cloud_workers import runner

    register_agent_plugins()

    async with AsyncExitStack() as stack:
        async def login(org, user):
            client = await stack.enter_async_context(httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="https://app.example.test", trust_env=False))
            claims = dict(iss=ISSUER, aud=AUDIENCE, sub=f"{org}:{user}", email=user, org=org,
                          exp=int(time.time()) + seconds + 90)
            token = jwt.encode(claims, key, algorithm="RS256")
            response = await client.post("/auth/session", headers={"Authorization": "Bearer " + token})
            response.raise_for_status()
            me = (await client.get("/rbac/me")).raise_for_status().json()
            assert (me["org_id"], me["user_id"]) == (org, user)
            return client

        tenants = []
        for org, total in zip(ORGS, (30, 73), strict=True):
            query = seed(org, total)
            editor = await login(org, EDITOR)
            card = await editor.post("/cards", json=dict(
                scope="connection", scope_ref=query["connection_id"], connection_id=query["connection_id"],
                title=f"{org} orders", kind="note", body=f"{org} freight"))
            tenants.append(Tenant(org, total, query, card.raise_for_status().json()["id"], editor,
                                  [await login(org, user) for user in READERS]))
        owner = await login(ORGS[0], "owner@example.test")
        stop = threading.Event()
        workers = [threading.Thread(target=runner.serve, args=(stop,), daemon=True) for _ in range(2)]
        for worker in workers:
            worker.start()
        try:
            await measure(tenants, owner, seconds)
        finally:
            stop.set()
            for worker in workers:
                worker.join(timeout=3)
                assert not worker.is_alive(), "queue consumer did not stop"


@dataclass
class Tenant:
    org: str
    total: int
    query: dict
    card: str
    editor: object
    readers: list

    @property
    def board(self):
        return "/cloud-workers/" + self.query["connection_id"]

    async def job(self, identifier, ready):
        for _ in range(120):
            board = (await self.editor.get(self.board)).raise_for_status().json()
            assert [j["id"] for j in board["jobs"]] == [identifier], "unexpected job on personal board"
            job = board["jobs"][0]
            if ready(job):
                return job
            assert job["due"] is not None, job["events"][-1]["message"]
            await asyncio.sleep(.2)
        raise TimeoutError(f"{self.org} job did not reach expected state")


def distribution(values):
    ordered = sorted(values)
    return dict(count=len(values), **{
        f"p{p}_ms": round(ordered[math.ceil(len(values) * p / 100) - 1], 2) for p in (50, 95, 99)
    })


async def measure(tenants, owner, seconds):
    samples = defaultdict(list)
    counts = Counter()
    report = {"passed": False, "requested_s": seconds}
    started = time.monotonic()

    async def request(client, kind, method, path, expected=(200,), **kwargs):
        before = time.monotonic()
        try:
            async with asyncio.timeout(8):
                response = await client.request(method, path, **kwargs)
        except Exception as exc:
            counts[f"{kind}:{type(exc).__name__}"] += 1
            raise
        counts[f"{kind}:{response.status_code}"] += 1
        assert response.status_code in expected, f"{kind}: unexpected {response.status_code}"
        samples[kind].append((time.monotonic() - before) * 1000)
        return response.json()

    async def traffic(t, client, offset):
        for i in range(25 * seconds + 1):
            if time.monotonic() - started >= seconds:
                return
            op = (i + offset) % 5
            if op < 3:
                read = await request(client, "read", "POST", READ, json=t.query)
                assert Decimal(str(read["value"])) == t.total, f"{t.org}: wrong approved result"
                samples["admission"].append(read["wait_ms"])
                counts[t.org + "_reads"] += 1
            elif op == 3:
                cards = await request(client, "dashboard", "GET", "/cards",
                                      params={"connection_id": t.query["connection_id"]})
                assert [c["id"] for c in cards] == [t.card], f"{t.org}: wrong dashboard"
            else:
                board = await request(client, "board", "GET", t.board)
                assert not board["jobs"] and len(board["plans"]) == 1, "wrong personal board"
            await asyncio.sleep(.04)

    async def submit(t):
        board = (await t.editor.get(t.board)).raise_for_status().json()
        plan, = board["plans"]
        spec = dict(request_id="1" * 32, plan=plan["id"], samples=2, retries=1, seconds=45)
        receipt = await request(t.editor, "submit", "POST", t.board + "/jobs", json=spec)
        return receipt["id"]

    async def controls(a, b):
        await asyncio.sleep(1)
        ids = await asyncio.gather(submit(a), submit(b))
        assert ids[0] != ids[1]
        first = await asyncio.gather(*(t.job(jid, lambda j: bool(j["samples"]))
                                       for t, jid in zip(tenants, ids, strict=True)))
        for t, job in zip(tenants, first, strict=True):
            assert len(job["samples"]) == 1 and Decimal(job["samples"][0]["value"]) == t.total
        worker = first[1]["worker"]
        before = time.monotonic()
        at_drain = [counts[t.org + "_reads"] for t in tenants]
        await request(owner, "drain", "POST", f"{a.board}/workers/{worker}/drain")
        grant = dict(user_id=EDITOR, role="analyst")
        revoked = await request(owner, "revoke", "DELETE", ROLES, params=grant)
        assert revoked["removed"]
        for t, other in ((a, b), (b, a)):
            await request(t.readers[0], "foreign_read", "POST", READ, (403, 404), json=other.query)
            await request(t.readers[0], "foreign_board", "GET", other.board, (403, 404))
            foreign = "/cards/" + other.card
            own = await request(t.readers[0], "own_card", "GET", "/cards/" + t.card)
            assert own["id"] == t.card
            for method, kwargs in (("GET", {}), ("PUT", {"json": own}), ("DELETE", {})):
                await request(t.readers[0], "foreign_card_" + method, method, foreign, (403, 404), **kwargs)
        for _ in range(4):
            await request(a.editor, "revoked_read", "POST", READ, (403,), json=a.query)
            await request(a.editor, "revoked_board", "GET", a.board, (403,))
            live = await request(b.editor, "unaffected", "POST", READ, json=b.query)
            assert Decimal(str(live["value"])) == b.total
            await asyncio.sleep(1)
        recovered = await b.job(ids[1], lambda j: j["status"] == "Succeeded")
        report["drain_to_success_s"] = round(time.monotonic() - before, 3)
        check_recovery(first[1], recovered, b.total)
        report["reads_during_recovery"] = {t.org: counts[t.org + "_reads"] - n
                                           for t, n in zip(tenants, at_drain, strict=True)}
        assert all(report["reads_during_recovery"].values()), "recovery did not overlap traffic in both orgs"
        await request(owner, "restore", "POST", ROLES, (201,), json=grant)
        refused = await a.job(ids[0], lambda j: j["status"] == "Failed")
        assert refused["samples"] == first[0]["samples"] and refused["grant"]["reads"] == 1
        assert "permissions" in refused["events"][-1]["message"]
        report["revoked_samples"] = len(refused["samples"])
        report["recovered_attempts"] = [s["attempt"] for s in recovered["samples"]]
        # Model a second tab retaining the cookie issued before sign-out.
        prior = a.editor.cookies.get("pramanyx_session")
        assert prior
        assert (await request(a.editor, "logout", "DELETE", "/auth/session"))["ended"]
        await request(a.editor, "signed_out", "GET", a.board, (401,),
                      headers={"Cookie": "pramanyx_session=" + prior})

    try:
        async with asyncio.TaskGroup() as group:
            for t in tenants:
                for i, client in enumerate(t.readers):
                    group.create_task(traffic(t, client, i))
            group.create_task(controls(*tenants))
        assert all(counts[t.org + "_reads"] for t in tenants)
        report["audit"] = audit_counts(tenants, counts)
        report["foreign_cards"] = {}
        for t in tenants:
            cards = await request(t.readers[0], "card_list", "GET", "/cards")
            report["foreign_cards"][t.org] = sum(c["connection_id"] != t.query["connection_id"] for c in cards)
            assert any(c["id"] == t.card for c in cards), "own card missing from list"
        report["passed"] = not any(report["foreign_cards"].values()) and all(
            row["expected"] == row["observed"] for row in report["audit"].values())
        if not report["passed"]:
            raise SystemExit("Check dashboard isolation and audit reconciliation in the report")
    finally:
        elapsed = time.monotonic() - started
        n = sum(len(samples[k]) for k in ("read", "dashboard", "board"))
        report.update(elapsed_s=round(elapsed, 3), traffic_per_min=round(60 * n / elapsed),
                      counts=counts, timings={k: distribution(v) for k, v in samples.items() if v})
        print(json.dumps(report, sort_keys=True), flush=True)


def audit_counts(tenants, counts):
    # Each approved call and committed worker sample executes one statement here.
    with closing(sqlite3.connect("file:data/audit.db?mode=ro", uri=True)) as db:
        return {
            t.org: dict(
                expected=counts[t.org + "_reads"] + (1 if i == 0 else 2 + counts["unaffected:200"]),
                observed=db.execute(
                    "SELECT count(*) FROM audit_log WHERE org_id=? AND connection_id=? "
                    "AND verdict='safe' AND row_count=1 AND error IS NULL",
                    (t.org, t.query["connection_id"])).fetchone()[0],
            )
            for i, t in enumerate(tenants)
        }


def check_recovery(initial, final, expected):
    assert final["worker"] != initial["worker"] and final["attempt"] == 2
    assert [s["attempt"] for s in final["samples"]] == [1, 2]
    assert final["samples"][0] == initial["samples"][0]
    assert all(Decimal(s["value"]) == expected for s in final["samples"])
    assert final["charged"] == 3 and final["grant"]["reads"] == 2
    assert {"Draining", "Retrying"} <= {e["status"] for e in final["events"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=32, help="traffic duration, 32–300 seconds (default 32)")
    args = parser.parse_args()
    if not 32 <= args.seconds <= 300:
        parser.error("--seconds must be between 32 and 300")
    raise SystemExit(run(args.seconds))
