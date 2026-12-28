"""Offline #32 rehearsal. Run only in the disposable copy described in phase-4/32.md."""

import asyncio
import logging
import os
import sys
import time
from contextlib import AsyncExitStack
from pathlib import Path

ORG = "bi32"
ISSUER = "https://issuer.invalid"
AUDIENCE = "bi-readers"
METRIC = "net_revenue"
REPORT = """
SELECT business_day, SUM(amount) AS net_revenue, MAX(loaded_utc) AS watermark
FROM orders WHERE status <> 'Cancelled'
GROUP BY business_day ORDER BY business_day
"""


def isolate():
    root = Path(__file__).resolve().parents[1]
    if not (
        root.parent == Path("/private/tmp")
        and root.name.startswith("px-bi-32.")
        and root == Path.cwd()
        and sys.flags.isolated and sys.flags.dont_write_bytecode and not sys.flags.optimize
        and (root / ".venv").is_symlink()
        and Path(sys.prefix) == root / ".venv"
        and all(
            os.getenv(var) == str(path) and path.resolve() == path and path.is_dir() and not any(path.iterdir())
            for var, path in (("HOME", root / "home"), ("TMPDIR", root / "tmp"), ("PRAMANYX_STATE_DIR", root / "data"))
        )
    ):
        raise SystemExit("Use the isolated /private/tmp recipe in phase-4/32.md")

    def offline(event, args):
        if event in {"socket.bind", "socket.connect", "socket.getaddrinfo", "socket.sendto", "socket.sendmsg"}:
            raise RuntimeError("Network access disabled during BI rehearsal")

    sys.addaudithook(offline)
    logging.basicConfig(level=logging.WARNING)
    # Some stores resolve data/ relative to the package. Keep all stores in this one-use copy.
    os.environ.clear()
    os.environ.update(
        PATH="/usr/bin:/bin", HOME=str(root / "home"), TMPDIR=str(root / "tmp"), PRAMANYX_LOCAL_USER="private-bi",
        PRAMANYX_HOME=str(root / "home"), PRAMANYX_STATE_DIR=str(root / "data"),
        PRAMANYX_SKIP_DOTENV="1", PRAMANYX_DISABLE_SCHEDULERS="1",
        PRAMANYX_EMBED_BACKEND="disabled", PRAMANYX_LLM_MODEL_FETCH="0",
        PRAMANYX_REQUIRE_IDENTITY="1", PRAMANYX_OIDC_ISSUER=ISSUER,
        PRAMANYX_OIDC_AUDIENCE=AUDIENCE, PRAMANYX_OIDC_ORG_CLAIM="org",
        PRAMANYX_RBAC_AUTO_BOOTSTRAP="0",
    )
    sys.path.insert(0, str(root))
    import pramanyx
    assert Path(pramanyx.__file__).resolve().parent == root / "pramanyx"


def seed(path):
    import duckdb
    from pramanyx.db.registry import add_connection
    from pramanyx.metastore import store
    from pramanyx.ontology.models import EntityProperty
    from pramanyx.ontology.store import save_ontology
    from pramanyx.rbac import groups
    from pramanyx.rbac.store import assign_role
    from pramanyx.semantic.execution_plan import definition_digest
    from pramanyx.semantic.metric_structure import compose
    from pramanyx.semantic.metrics import MetricDefinition, save_metric
    from pramanyx.workspace import store as spaces
    from tests.fixtures.reader_scope import NORTH, SOUTH, policy_graph

    with duckdb.connect(str(path)) as db:
        db.execute("""
            CREATE TABLE events(order_id INTEGER, region VARCHAR, amount INTEGER,
                private_cost INTEGER, status VARCHAR, event_utc TIMESTAMP, loaded_utc TIMESTAMP);
            INSERT INTO events VALUES
              (1,'North',61,81413,'Complete','2026-12-01 18:29:59','2026-12-02 01:00'),
              (2,'South',89,81994,'Complete','2026-12-01 18:29:59','2026-12-02 02:00'),
              (3,'North',52,81777,'Complete','2026-12-01 18:30:00','2026-12-02 03:00'),
              (4,'South',23,81012,'Complete','2026-12-01 18:30:00','2026-12-02 04:00'),
              (5,'North',600,81013,'Cancelled','2026-12-01 19:00','2026-12-02 09:00'),
              (6,'South',700,81014,'Cancelled','2026-12-01 19:00','2026-12-02 10:00');
            CREATE VIEW orders AS SELECT order_id, region, amount, private_cost, status,
                CAST(event_utc + INTERVAL '330 minutes' AS DATE) AS business_day, loaded_utc FROM events
        """)
    cid = add_connection("BI scratch", "duckdb", str(path), meta={"schema_name": "main"})
    graph = policy_graph(cid)
    for name, kind in [("status", "VARCHAR"), ("business_day", "DATE"), ("loaded_utc", "TIMESTAMP")]:
        graph.entities["Order"].properties[name] = EntityProperty(name=name, data_type=kind)
    save_ontology(cid, "main", "regional", graph)
    ws = spaces.create_workspace("BI test", connection_ids=[cid]).id
    for user, group in [(NORTH, "north"), (SOUTH, "south")]:
        assign_role(ORG, user, "analyst")
        groups.upsert_group(ORG, group, group.title())
        groups.add_member(ORG, group, "user:" + user)
        store.add_grant("user:" + user, "workspace:" + ws, "catalog_read", source="explicit")
    filters = ["status <> 'Cancelled'"]
    metric = MetricDefinition(
        name=METRIC, label="Net revenue", connection=cid, schema_name="main", tables=["orders"],
        source="orders", measure="SUM(amount)", filters=filters,
        sql=compose(METRIC, "orders", "SUM(amount)", filters), unit="USD",
        dimensions=["business_day"], time_column="business_day", owner="Finance",
        status="approved", version=2, approved_at="2026-12-01T00:00:00Z",
        approved_by="finance@example.invalid",
        freshness_check_sql="SELECT MAX(loaded_utc) FROM orders WHERE status <> 'Cancelled'",
    )
    save_metric(metric)
    return cid, ws, definition_digest(metric)


def check_powerbi_import():
    from pramanyx.intake.bi_models import map_powerbi_model

    dax = "SUM(orders[amount])"
    table = {"name": "orders", "measures": [{"name": "Gross revenue", "expression": dax}]}
    sections, notes = map_powerbi_model({"model": {"tables": [table]}})
    assert set(sections) == {"definitions"} and dax in sections["definitions"][0]["body"]
    assert notes
    print("Power BI metadata mapped to a text definition")


async def login(client, bearer, key, user, ws):
    import jwt
    from pramanyx.security import sessions

    now = int(time.time())
    claims = dict(iss=ISSUER, aud=AUDIENCE, sub=user, email=user, org=ORG, iat=now, exp=now + 600)
    token = jwt.encode(claims, key, algorithm="RS256")
    bearer.headers["Authorization"] = "Bearer " + token
    response = await client.post("/auth/session", headers={"Authorization": bearer.headers["Authorization"]})
    response.raise_for_status()
    assert client.cookies.get(sessions.COOKIE)
    for reader in (client, bearer):
        me = (await reader.get("/rbac/me")).raise_for_status().json()
        assert (me["org_id"], me["user_id"]) == (ORG, user)
        reader.headers["X-Pramanyx-Workspace"] = ws
    assert sessions.COOKIE not in bearer.cookies and "Authorization" not in client.headers


async def read(client, cid, cached=False):
    params = {"conn_id": cid}
    metric = dict(connection_id=cid, schema_name="main", metric=METRIC)
    return {
        "sql": await client.post("/query/run", json=dict(params, format="typed", sql=REPORT, use_cache=cached)),
        "grouped": await client.post("/metrics/query", json=dict(metric, by=["business_day"])),
        "total": await client.post("/metrics/query", json=metric),
        "value": await client.get(f"/metrics/{METRIC}/value", params=dict(params, schema="main")),
        "freshness": await client.get(f"/metrics/{METRIC}/freshness", params=params),
        "sample": await client.get(f"/connections/{cid}/tables/orders/sample", params={"schema": "main"}),
        "yaml": await client.get(f"/metrics/metric-view/{cid}"),
    }


def check_view(text):
    import yaml
    from pramanyx.intake.metric_view import map_metric_view

    view = yaml.safe_load(text)
    assert view["version"] == "1.1" and view["source"] == "orders"
    assert view["filter"] == "(status <> 'Cancelled')"
    assert view["fields"] == [{"name": "business_day", "expr": "business_day"}]
    assert [(m["name"], m["expr"]) for m in view["measures"]] == [(METRIC, "SUM(amount)")]
    sections, _, _ = map_metric_view(view, dialect="duckdb")
    metric, = sections["metrics"]
    assert metric["name"] == METRIC and metric["source"] == "orders"
    assert metric["measure"] == "SUM(amount)" and metric["dimensions"] == ["business_day"]
    assert metric["filters"] == ["status <> 'Cancelled'"], metric["filters"]


def check_workbook(cid, sql):
    """Render only the verified synthetic rows. No stored investigation or office client."""
    from io import BytesIO

    from openpyxl import load_workbook
    from pramanyx.export import export_report

    report = dict(headline="Net revenue", columns=sql["columns"], rows=sql["rows"], sql=REPORT.strip())
    inv = dict(id="bi32", kind="chat", question="Net revenue by day?", connection_id=cid, report=report)
    content, _, _ = export_report(inv, "xlsx", narrate=False)
    book = load_workbook(BytesIO(content), read_only=True, keep_links=False)
    try:
        assert list(book["Data"].values) == [tuple(sql["columns"]), *map(tuple, sql["rows"])]
        assert [row[0] for row in book["Query"].values] == REPORT.strip().splitlines()
    finally:
        book.close()


async def verify(client, cid, definition_hash, region, expected, gaps, cached=False):
    results = await read(client, cid, cached)
    data = {k: r.raise_for_status().json() for k, r in results.items() if k != "value"}
    sql = data["sql"]
    assert sql["format"] == "typed" and not sql["truncated"] and not sql["error"]
    assert sql["columns"] == ["business_day", METRIC, "watermark"]
    assert [(str(d), int(v), str(w).replace("T", " ")) for d, v, w in sql["rows"]] == expected
    grouped = data["grouped"]
    assert grouped["columns"] == ["business_day", METRIC]
    assert sorted((str(d), int(v)) for d, v in grouped["rows"]) == [(d, v) for d, v, _ in expected]
    total = sum(v for _, v, _ in expected)
    assert data["total"]["columns"] == [METRIC]
    assert [[int(v) for v in row] for row in data["total"]["rows"]] == [[total]]
    for name in ("grouped", "total"):
        plan = data[name]["semantic_plan"]
        assert plan["definition_digest"] == definition_hash and plan["version"] == 2
        assert plan["time_column"] == "business_day" and plan["unit"] == "USD"
        assert plan["filter_scope"]["mandatory"] == ["status <> 'Cancelled'"]
    check_view(data["yaml"]["yaml"])
    preview = data["sample"]
    assert preview["columns"] == ["order_id", "region", "amount", "status", "business_day", "loaded_utc"]
    assert {row[1] for row in preview["rows"]} == {region}
    masked = await client.post("/query/run", json=dict(
        conn_id=cid, format="typed", sql="SELECT SUM(private_cost) FROM orders"))
    assert "masked" in masked.text and not masked.json().get("rows")
    value = results["value"]
    actual = data["freshness"]["latest_data_at"]
    if value.status_code == 200:
        assert int(value.json()["value"]) == total
        assert value.json()["semantic_plan"]["definition_digest"] == definition_hash
    else:
        gaps.add(f"Scalar value HTTP {value.status_code} {value.json().get('detail')}")
    watermark = expected[-1][-1]
    if not data["freshness"]["ok"] or actual != watermark:
        gaps.add(f"{region} freshness {actual} expected {watermark}")
    auth = "bearer" if "Authorization" in client.headers else "session"
    if auth == "bearer":
        check_workbook(cid, sql)
    print(auth, region, [row[1] for row in expected], "total", total, "cached", sql["cached"],
          "value HTTP", value.status_code, "watermark", watermark, "freshness", actual)


async def verify_revoked(client, cid, gaps):
    responses = await read(client, cid, cached=True)
    for key, path in {
        "audit": f"/metrics/{METRIC}/audit?connection_id={cid}",
        "versions": f"/metrics/{METRIC}/versions?connection_id={cid}",
        "report": f"/metrics/{METRIC}/definition-report?conn_id={cid}",
        "catalogue": f"/metrics/catalogue/{cid}",
        "coverage": f"/metrics/coverage/{cid}",
        "scorecard": f"/connections/{cid}/health-scorecard",
    }.items():
        responses[key] = await client.get(path)
    responses["validate"] = await client.post(f"/metrics/{METRIC}/validate?conn_id={cid}")
    auth = "bearer" if "Authorization" in client.headers else "session"
    print("Grant removed", auth, {k: r.status_code for k, r in responses.items()})
    for name, response in responses.items():
        if response.status_code in (403, 404):
            assert not ({"rows", "value", "latest_data_at", "yaml"} & response.json().keys())
            continue
        detail = ""
        if name == "freshness" and response.is_success:
            detail = f" with timestamp {response.json().get('latest_data_at')}"
        if name == "yaml" and response.is_success:
            check_view(response.json()["yaml"])
            detail = " with metric definition"
        gaps.add(f"After grant removal {auth} {name} HTTP {response.status_code}{detail}")


async def main():
    import duckdb
    import httpx
    from cryptography.hazmat.primitives.asymmetric import rsa
    from pramanyx.agent.bootstrap import register_agent_plugins
    from pramanyx.api import app
    from pramanyx.db import pool
    from pramanyx.metastore import store
    from pramanyx.org.context import using_org
    from pramanyx.security import oidc, sessions
    from tests.fixtures.reader_scope import NORTH, SOUTH

    register_agent_plugins()
    check_powerbi_import()
    gaps = set()
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    # Supply only discovery's public key locally. Token and session verification remain real.
    oidc._signing_key = lambda token: key.public_key()
    path = Path.cwd() / "data" / "bi.duckdb"
    with using_org(ORG):
        cid, ws, definition_hash = seed(path)
    north = [("2026-12-01", 61, "2026-12-02 01:00:00"), ("2026-12-02", 52, "2026-12-02 03:00:00")]
    south = [("2026-12-01", 89, "2026-12-02 02:00:00"), ("2026-12-02", 23, "2026-12-02 04:00:00")]
    async with AsyncExitStack() as stack:
        async def new_client():
            return await stack.enter_async_context(httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="https://local.invalid", trust_env=False))

        a, b = await new_client(), await new_client()
        direct_a, direct_b = await new_client(), await new_client()
        await login(a, direct_a, key, NORTH, ws)
        await login(b, direct_b, key, SOUTH, ws)
        assert a.cookies[sessions.COOKIE] != b.cookies[sessions.COOKIE]
        for first, second, cached in [(direct_a, direct_b, False), (a, b, True), (a, b, True)]:
            await verify(first, cid, definition_hash, "North", north, gaps, cached)
            await verify(second, cid, definition_hash, "South", south, gaps, cached)
        with using_org(ORG):
            pool.evict_conn(cid)
            with duckdb.connect(str(path)) as db:
                db.execute("""INSERT INTO events VALUES
                    (7,'North',17,81015,'Complete','2026-12-02 01:00','2026-12-02 05:00')""")
        north[1] = ("2026-12-02", 69, "2026-12-02 05:00:00")
        for first, second in [(direct_a, direct_b), (a, b)]:
            await verify(first, cid, definition_hash, "North", north, gaps)
            await verify(second, cid, definition_hash, "South", south, gaps)
        print("Matched approved v2, reader fields, YAML round-trip and four in-memory XLSX snapshots")
        assert sessions.COOKIE not in direct_a.cookies and sessions.COOKIE not in direct_b.cookies
        with using_org(ORG):
            store.revoke_grant("user:" + NORTH, "workspace:" + ws, "catalog_read")
        await verify_revoked(a, cid, gaps)
        await verify_revoked(direct_a, cid, gaps)
        await verify(b, cid, definition_hash, "South", south, gaps)
        cookie = b.cookies[sessions.COOKIE]
        (await b.delete("/auth/session")).raise_for_status()
        b.cookies.clear()
        b.cookies.set(sessions.COOKIE, cookie)
        replay = await read(b, cid)
        print("Signed out", {k: r.status_code for k, r in replay.items()})
        assert all(r.status_code == 401 for r in replay.values())
    for gap in sorted(gaps):
        print("GAP", gap)
    return 1 if gaps else 0


if __name__ == "__main__":
    isolate()
    sys.exit(asyncio.run(main()))
