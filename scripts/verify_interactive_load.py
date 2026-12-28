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


def summarize_queues(records, backfills):
    """A later submission finishing before this start is a full overtake.

    Do not infer FIFO from request order. A workspace may admit a group of
    tickets together. Worker dispatch includes thread scheduling time.
    """
    for span in [*backfills, *(r["server"] for r in records)]:
        assert span["arrived"] <= span["submitted"] <= span["started"] <= span["finished"], span
    for row in records:
        span = row["server"]
        assert span["surface"] == row["surface"]
        if span["surface"] == "sql":
            assert span["active"] + span["ahead"] <= span["limit"]
        row["queue_ms"] = round((span["started"] - span["submitted"]) / 1e6, 3)
        row["server_overlap"] = any(
            b["started"] < span["finished"] and b["finished"] > span["started"]
            for b in backfills
        )
        row["overtakes"] = sum(
            other["server"]["submitted"] > span["submitted"]
            and other["server"]["finished"] < span["started"]
            for other in records if other["surface"] == row["surface"]
        )


async def run(ids, tokens, out, sizes, revision, root):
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

        cold = []
        for cid, table in zip(ids, ("main.orders", "lab.load_orders")):
            before = clock()
            response, head, end = await call(0, "/query/run", dict(
                conn_id=cid, source="query_workbench", format="typed",
                sql=f"SELECT SUM(amount) AS cold_total FROM {table}",
            ))
            assert not response.json().get("cached")
            assert int(response.json()["rows"][0][0]) == 800
            cold.append(dict(table=table, server=json.loads(response.headers["x-lab-span"]),
                             stages=response.headers["server-timing"],
                             total_ms=1000 * (end - before), body_ms=1000 * (end - head)))
        prefix = f"/pipelines/{ids[0]}/data-products/load"
        raw = (await call(-1, prefix + "/capture", DEFINITION))[0].json()["raw_id"]
        busy = []
        backfills = []

        async def rebuild():
            nonlocal revision
            start = clock()
            r, _, end = await call(
                -1, prefix + "/rebuild", dict(raw_id=raw, expected_revision=revision)
            )
            revision += 1
            assert r.json()["revision"] == revision, r.json().keys()
            busy.append((start, end))
            backfills.append(json.loads(r.headers["x-lab-span"]))

        await rebuild()
        print("First backfill published", revision, flush=True)
        records = []
        runs = {}

        async def read(source, surface, n, i, mixed=0):
            cid = ids[source]
            start = clock()
            if surface == "sql":
                table = ["main.orders", "lab.load_orders"][source]
                alias = f"mixed_{mixed}" if mixed else "reader"
                r, head, end = await call(
                    i,
                    "/query/run",
                    dict(
                        conn_id=cid,
                        source="query_workbench",
                        sql=f"SELECT SUM(amount) AS total, {i} AS {alias} FROM {table}",
                        format="typed",
                    ),
                )
                data = r.json()
                assert not data.get("cached") and not data.get("error"), data.get(
                    "error"
                )
                runs[source, -mixed if mixed else n, i] = data["run_id"]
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
                    mixed=mixed,
                    server=json.loads(r.headers["x-lab-span"]),
                    start=start,
                    end=end,
                    total=round((end - start) * 1000, 2),
                    body=round((end - head) * 1000, 2),
                    **timings,
                )
            )

        async def burst(plan):
            # Wait for an actual rebuild handler. Previously the publisher
            # could still be waiting for a worker when all readers finished.
            marker = root / "backfill.started"
            marker.unlink(missing_ok=True)
            first = asyncio.create_task(rebuild())
            try:
                async with asyncio.timeout(30):
                    while not marker.exists():
                        if first.done():
                            await first
                            raise AssertionError("missing publisher start marker")
                        await asyncio.sleep(0.002)
                pending = asyncio.gather(*(read(*item) for item in plan))
                try:
                    await first
                    while not pending.done():
                        await rebuild()
                    await pending
                finally:
                    if not pending.done():
                        pending.cancel()
            finally:
                if not first.done():
                    first.cancel()
                    await asyncio.gather(first, return_exceptions=True)

        surfaces = ("sql", "history", "coworker")
        for source in range(2):
            for n in sizes:
                for surface in surfaces:
                    await burst([(source, surface, n, i) for i in range(n)])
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
        # Rotate concurrent readers across all three surfaces. Each history
        # request still checks the reader's own earlier SQL statement.
        n = max(sizes)
        for turn in range(1, 4):
            await burst([((i + turn) % 2, surfaces[(i + turn) % 3], n, i, turn)
                         for i in range(n)])
        for r in records:
            r["overlap"] = any(a < r["end"] and b > r["start"] for a, b in busy)
            r["offset"] = round(1000 * (r.pop("start") - busy[0][0]), 2)
            del r["end"]
        assert all(r["overlap"] for r in records)
        assert all(
            "connector" in r and "admission" in r
            for r in records
            if r["surface"] == "sql" and not r["mixed"]
        )
        summarize_queues(records, backfills)
        for source in ("duckdb", "postgres"):
            for surface in surfaces:
                for n in sizes:
                    group = [r for r in records if not r["mixed"] and r["source"] == source
                             and r["surface"] == surface and r["n"] == n]
                    assert sorted(r["reader"] for r in group) == list(range(n))
                    assert any(r["server_overlap"] for r in group), (source, surface, n)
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
                    cold=cold,
                    during_api=completed,
                    backfill_spans=backfills,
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
        page.add_init_script(f"localStorage.setItem('pramanyx.apiBase', 'http://localhost:{PORT}')")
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
        shutil.copy("tests/fixtures/interactive_timing.py", root / "fixture_app.py")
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
                with service(root, PORT, issuer=issuer, scim_token=key, app="fixture_app:app"):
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
                            root,
                        )
                    )

                # Close the service first. FastAPI releases dependencies after the
                # response, so these observations cannot travel in that response.
                released = dict(json.loads(line) for line in (root / "released.jsonl").read_text().splitlines())
                path = out / (cycle + ".json")
                data = json.loads(path.read_text())
                for row in data["results"] + data["cold"]:
                    span = row["server"]
                    if span["surface"] == "sql":
                        span["released"] = released[span["arrived"]]
                        assert span["released"] >= span["finished"]
                path.write_text(json.dumps(data, indent=2))


if __name__ == "__main__":
    main(
        Path(sys.argv[1]),
        [1, 10, 50] if len(sys.argv) == 2 else list(map(int, sys.argv[2:])),
    )
