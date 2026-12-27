"""Roadmap 26. Disposable signed readers, live API, local DuckDB + socket PostgreSQL."""

import asyncio
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import closing, contextmanager
from pathlib import Path

import httpx
import pytest
from verify_reader_scope import PORT, service, local_signing_keys

sys.path.insert(0, str(Path("tests/unit").resolve()))
from test_phase0_postgres import lab

SEED = """
from pathlib import Path
import duckdb,sys
from pramanyx.org.context import set_org_id, set_user_id
from pramanyx.rbac.store import assign_role
from pramanyx.agent.bootstrap import register_agent_plugins
from pramanyx.db.registry import add_connection
from pramanyx.workspace.store import ensure_default_workspace,update_workspace
from pramanyx.db.history import save_chat_turn, claim_thread
from pramanyx.metastore.store import add_grant
register_agent_plugins()
set_org_id('default')
ensure_default_workspace()
update_workspace('default',settings_override={'compute':{'max_concurrency':8}})
path = str(Path.cwd() / "lab.duckdb")
with duckdb.connect(path) as db:
    db.execute("CREATE TABLE customers AS SELECT 1 AS id")
    db.execute("CREATE TABLE orders AS SELECT i AS id, DATE '2026-01-01' + (i%30)::integer sale_day, 1 customer_id, 2 AS amount FROM range(400) t(i)")
ids=[add_connection('Daily lab','duckdb',path,meta={'schema_name':'main'}),
     add_connection('Postgres lab','postgres',LOCAL_DSN,{'schema_name':'lab'})]
for i,who in enumerate(sys.argv[1:]):
    assign_role("default",who,"analyst")
    add_grant('user:'+who, 'workspace:default', privilege='catalog_read',source='explicit',org_id='default')
    set_user_id(who)
    for cid in ids:
        sid = f"review-{i}-{cid}"
        save_chat_turn('Review '+sid,cid,'Total 800','',session_id=sid)
        claim_thread(sid,who)
print(','.join(ids))
"""
DEFINITION = dict(
    fact_table="main.orders",
    fact_key="id",
    day_column="sale_day",
    amount_column="amount",
    foreign_key="customer_id",
    dimension_table="main.customers",
    dimension_key="id",
    metric="Daily total",
)
BASE = f"http://127.0.0.1:{PORT}"
clock = time.perf_counter


async def run(ids, tokens, out, sizes, revision):
    headers = [
        {"Authorization": "Bearer " + token, "X-Pramanyx-Workspace": "default"}
        for token in tokens
    ]
    async with httpx.AsyncClient(base_url=BASE, trust_env=False, timeout=75) as client:

        async def call(i, path, body=None):
            async with client.stream(
                "POST" if body is not None else "GET",
                path,
                headers=headers[i],
                json=body,
            ) as r:
                head = clock()
                await r.aread()
                end = clock()
                if r.status_code != 200:
                    raise RuntimeError(path, r.status_code, r.text[:140])
                return r, head, end

        prefix = f"/pipelines/{ids[0]}/data-products/load"
        raw = (await call(-1, prefix + "/capture", DEFINITION))[0].json()["raw_id"]
        busy = []

        async def rebuild():
            nonlocal revision
            start = clock()
            r, _, end = await call(
                -1, prefix + "/rebuild", dict(raw_id=raw, expected_revision=revision)
            )
            revision += 1
            assert r.json()["revision"] == revision, r.json().keys()
            busy.append((start, end))

        await rebuild()
        print("First backfill published", revision, flush=True)
        records = []
        runs = {}

        async def read(source, surface, n, i):
            cid = ids[source]
            start = clock()
            if surface == "sql":
                table = ["main.orders", "lab.load_orders"][source]
                r, head, end = await call(
                    i,
                    "/query/run",
                    dict(
                        conn_id=cid,
                        source="query_workbench",
                        sql=f"SELECT SUM(amount) AS total, {i} AS reader FROM {table}",
                        format="typed",
                    ),
                )
                data = r.json()
                assert not data.get("cached") and not data.get("error"), data.get(
                    "error"
                )
                runs[source, n, i] = data["run_id"]
                assert list(map(int, data["rows"][0])) == [800, i], data["rows"][0]
            elif surface == "history":
                r, head, end = await call(i, f"/query/history/{cid}")
                run = next(
                    row for row in r.json()["items"] if row["id"] == runs[source, n, i]
                )
                assert run["status"] == "Finished"
                assert not any(
                    row["id"] in {key for (s, k, j), key in runs.items() if j != i}
                    for row in r.json()["items"]
                )
                next(
                    row
                    for row in records
                    if row["source"] == ["duckdb", "postgres"][source]
                    and row["surface"] == "sql"
                    and row["reader"] == i
                    and row["n"] == n
                )["connector"] = run["ms"]
            else:
                sid = f"review-{i}-{cid}"
                r, head, end = await call(i, f"/chat-sessions/{sid}/messages")
                assert sid in r.text and "800" in r.text
            timings = {
                k: float(v)
                for k, v in (
                    s.split(";dur=")
                    for s in r.headers.get("server-timing", "").split(", ")
                    if s
                )
            }
            records.append(
                dict(
                    source=["duckdb", "postgres"][source],
                    surface=surface,
                    n=n,
                    reader=i,
                    start=start,
                    end=end,
                    total=round((end - start) * 1000, 2),
                    body=round((end - head) * 1000, 2),
                    **timings,
                )
            )

        for source in range(2):
            for n in sizes:
                for surface in ("sql", "history", "coworker"):
                    pending = asyncio.gather(
                        *(read(source, surface, n, i) for i in range(n))
                    )
                    try:
                        while not pending.done():
                            await rebuild()
                        await pending
                    finally:
                        if not pending.done():
                            pending.cancel()
                    rows = records[-n:]
                    print(
                        source,
                        n,
                        surface,
                        "max ms",
                        max(r["total"] for r in rows),
                        "backfills",
                        revision,
                        flush=True,
                    )
        for r in records:
            r["overlap"] = any(a < r["end"] and b > r["start"] for a, b in busy)
            r["offset"] = round(1000 * (r.pop("start") - busy[0][0]), 2)
            del r["end"]
        assert all(r["overlap"] for r in records)
        assert all(
            "connector" in r and "admission" in r
            for r in records
            if r["surface"] == "sql"
        )
        failures = []
        for cid, table in zip(ids, ("main.orders", "lab.load_orders")):
            # Bad conversion is a read-only engine error, not a validation error.
            started = clock()
            (response, _, ended), _ = await asyncio.gather(
                call(
                    0,
                    "/query/run",
                    dict(
                        conn_id=cid,
                        source="query_workbench",
                        format="typed",
                        sql=f"SELECT CAST('bad' AS INTEGER) AS total FROM {table}",
                    ),
                ),
                rebuild(),
            )
            failed = response.json()
            assert failed.get("error") and failed.get("run_id"), failed.keys()
            assert not failed.get("rows")
            assert started < busy[-1][1] and ended > busy[-1][0]
            history, _, _ = await call(0, f"/query/history/{cid}")
            row = next(
                x for x in history.json()["items"] if x["id"] == failed["run_id"]
            )
            assert row["status"] == "Failed", row["status"]
            failures.append(
                dict(
                    table=table,
                    status=row["status"],
                    revision=revision,
                    ms=round((ended - started) * 1000, 2),
                )
            )
        completed = len(busy)
        journey = asyncio.create_task(
            asyncio.to_thread(chrome, ids, tokens[0], out.with_suffix(""))
        )
        while not journey.done():
            await rebuild()
        await journey
        out.write_text(
            json.dumps(
                dict(
                    results=records,
                    during_api=completed,
                    failures=failures,
                    backfill_ms=[round((b - a) * 1000, 2) for a, b in busy],
                ),
                indent=2,
            )
        )
        return revision


def chrome(ids, token, out):
    from playwright.sync_api import expect, sync_playwright
    from verify_reader_scope import ORIGIN

    out.mkdir(exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 950})
        page.set_default_timeout(18000)
        page.goto(ORIGIN + "/?tab=home")
        page.get_by_role("button", name="Sign in", exact=True).first.click()
        page.get_by_label("ID token").fill(token)
        page.get_by_role("button", name="Continue", exact=True).click()
        expect(page.get_by_title("reader0@example.invalid", exact=True)).to_be_visible()
        timings = []

        def paint(source, surface, fragment, marker):
            # Resource Timing reports response end even for cross-origin requests.
            # Wait for the visible result and give Chrome one full frame to paint it.
            ms = page.evaluate(
                """async ([part,marker])=>{
                const limit=performance.now()+18000;
                const frame=()=>new Promise(requestAnimationFrame);
                while(performance.now()<limit){
                    const r=performance.getEntriesByType('resource').filter(r=>r.name.includes(part)).at(-1);
                    if (r && document.body.innerText.includes(marker)){
                        await frame(); await frame();
                        return performance.now()-r.responseEnd;
                    }
                    await frame();
                }
                throw Error('Missing response or result for '+part)
            }""",
                [fragment, marker],
            )
            timings.append(
                dict(source=source, surface=surface, visible_ms=round(ms, 1))
            )
            print("Chrome", timings[-1], flush=True)
            page.screenshot(path=out / f"{source}-{surface}.png")

        try:
            for cid, src, table in zip(
                ids, ("duckdb", "postgres"), ("main.orders", "lab.load_orders")
            ):
                page.goto(
                    f"{ORIGIN}/?tab=query&conn={cid}", wait_until="domcontentloaded"
                )
                expect(page.get_by_test_id("rail-scope")).to_have_attribute(
                    "data-value", cid
                )
                panel = page.get_by_test_id("sql-editor-column")
                editor = panel.locator(".cm-content:visible").first
                if not editor.is_visible():
                    page.get_by_test_id("query-start-new").click()
                editor.click()
                page.keyboard.press("ControlOrMeta+a")
                page.keyboard.insert_text(
                    f"SELECT SUM(amount) AS gross_{src} FROM {table}"
                )
                with page.expect_response(
                    lambda r: (
                        r.url.endswith("/query/run") and r.request.method == "POST"
                    )
                ) as call:
                    page.keyboard.press("ControlOrMeta+Enter")
                assert call.value.ok and int(call.value.json()["rows"][0][0]) == 800
                paint(src, "sql", "/query/run", "800")
                page.goto(
                    f"{ORIGIN}/?tab=query-history&conn={cid}",
                    wait_until="domcontentloaded",
                )
                paint(src, "history", "/query/history/" + cid, "gross_" + src)
                page.goto(
                    f"{ORIGIN}/coworker?workspace_id=default&conn={cid}",
                    wait_until="domcontentloaded",
                )
                sid = "review-0-" + cid
                page.get_by_text("Review " + sid, exact=True).first.click()
                paint(src, "coworker", sid + "/messages", "Total 800")
        except Exception:
            page.screenshot(path=out / "failure.png")
            print(page.locator("body").inner_text()[:660], flush=True)
            raise
        finally:
            browser.close()
        (out / "paint.json").write_text(json.dumps(timings, indent=2))


def main(out, sizes):
    out.mkdir(exist_ok=True, parents=True)
    with (
        pytest.MonkeyPatch.context() as mp,
        contextmanager(lab.__wrapped__)(mp) as pg,
        tempfile.TemporaryDirectory() as temp,
    ):
        with closing(pg.admin()) as db, db, db.cursor() as cur:
            cur.execute(
                "CREATE TABLE lab.load_orders AS SELECT 2 AS amount FROM generate_series(1,400)"
            )
            cur.execute("GRANT SELECT ON lab.load_orders TO reader")
        dsn = pg.dsn.replace("reader@", "reader:" + os.environ["PGPASSWORD"] + "@")
        root = Path(temp)
        shutil.copytree(
            "pramanyx",
            root / "pramanyx",
            ignore=shutil.ignore_patterns("__pycache__", "*.db*", "*.duckdb*"),
        )
        (root / "data").mkdir()
        people = [f"reader{i}@example.invalid" for i in range(max(sizes))] + [
            "publisher@example.invalid"
        ]
        env = dict(
            PATH=os.environ["PATH"],
            HOME=temp,
            PRAMANYX_SKIP_DOTENV="1",
            PRAMANYX_STATE_DIR=str(root / "data"),
            PRAMANYX_REQUIRE_IDENTITY="1",
            PRAMANYX_DEPLOYMENT_ORG="default",
            PRAMANYX_SCIM_REQUIRED="1",
        )
        ids = (
            subprocess.check_output(
                [sys.executable, "-c", SEED.replace("LOCAL_DSN", repr(dsn)), *people],
                cwd=root,
                env=env,
                text=True,
            )
            .strip()
            .splitlines()[-1]
            .split(",")
        )
        key = secrets.token_urlsafe(40)
        revision = 0
        with local_signing_keys(root) as (issuer, credential):
            for cycle in ["initial", "restart"]:
                with service(root, PORT, issuer=issuer, scim_token=key):
                    if not revision:
                        with httpx.Client(
                            base_url=BASE, trust_env=False, timeout=30
                        ) as c:
                            for who in people:
                                c.post(
                                    "/scim/v2/Users",
                                    headers={"Authorization": "Bearer " + key},
                                    json={"userName": who, "active": True},
                                ).raise_for_status()
                        time.sleep(1.1)  # Issue tokens after the SCIM activation fence.
                    revision = asyncio.run(
                        run(
                            ids,
                            [credential(who) for who in people],
                            out / (cycle + ".json"),
                            sizes,
                            revision,
                        )
                    )


if __name__ == "__main__":
    main(
        Path(sys.argv[1]),
        [1, 10, 50] if len(sys.argv) == 2 else list(map(int, sys.argv[2:])),
    )
