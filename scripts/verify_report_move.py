"""Two disposable, separately signed installations. Reopen an exported report on each."""

from contextlib import closing, contextmanager, ExitStack
from pathlib import Path
import csv
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time

import httpx
import psycopg2
import pytest
from playwright.sync_api import expect, sync_playwright
from benchmark_retail import DDL, SEED, inputs, prepare_pg, sha
from verify_catalog_paths import sign_in, read
from verify_incremental_ui import ORIGIN, service, local_signing_keys
from verify_portable import open_reports, button, GROUPS, SETUP
from verify_reader_scope import PORT

API = f"http://localhost:{PORT}"
PEOPLE = ["owner", "finance", "regional", "unauthorized"]
TARGET = {"steward": "reviewers", "unrestricted": "all_sales", "western": "west_sales"}
SETUP_GROUPS = """
from pramanyx.metastore.store import add_grant
for user in ['owner','finance','regional','unauthorized']:
    add_grant('user:'+user+'@example.invalid','workspace:default',privilege='catalog_read',source='explicit',org_id='default')
for member,g in [('finance','all_sales'),('regional','west_sales'),('owner','reviewers')]:
    groups.upsert_group('default',g,g)
    groups.add_member('default',g,'user:'+member+'@example.invalid')
print(','.join(ids))
"""


def seed(root, ref, dsn):
    shutil.copytree(
        "pramanyx",
        root / "pramanyx",
        ignore=shutil.ignore_patterns("__pycache__", "*.db*", "*.duckdb*"),
    )
    shutil.copy(ref / "orders.csv", root)
    (root / "data").mkdir()
    env = dict(
        PATH=os.environ["PATH"],
        HOME=str(root),
        PRAMANYX_SKIP_DOTENV="1",
        PRAMANYX_DISABLE_SCHEDULERS="1",
        PRAMANYX_STATE_DIR=str(root / "data"),
        PRAMANYX_REQUIRE_IDENTITY="1",
        PRAMANYX_DEPLOYMENT_ORG="default",
    )
    # Add a real, restricted field outside the migrated definition.
    fixture = SEED.replace(
        "    props=",
        """    db.execute("ALTER TABLE orders ADD COLUMN private_note varchar DEFAULT 'do-not-copy'")
    props=""",
    ).replace(
        "sensitive={'order_id':",
        "sensitive={'private_note':Sensitivity(level='confidential',visible_to=['restricted']), 'order_id':",
    )
    code = f"DDL={DDL!r}\nLOCAL_DSN={dsn!r}\n" + fixture + SETUP + SETUP_GROUPS
    return (
        subprocess.check_output(
            [sys.executable, "-c", code], text=True, cwd=root, env=env
        )
        .splitlines()[-1]
        .split(",")
    )


def expect_amount(data, role, start):
    rows = [
        r
        for r in data
        if r["status"] == "completed" and (role == "finance" or r["region"] == "West")
    ]
    return sum(
        int(r["order_cents"]) for r in rows if start <= r["order_date"] <= "2024-02-29"
    ) - sum(
        int(r["refund_cents"])
        for r in rows
        if start <= r["refund_date"] <= "2024-02-29"
    )


def install(page, cid, folder, src=None, repeat=False):
    panel = open_reports(page, cid)
    button(panel, "Move report").click()
    field = panel.get_by_label("Report inventory or package")
    plan = panel.get_by_test_id("migration-plan")
    if src is None:
        button(panel, "Load example inventory").click()
        raw = field.input_value()
        invalid = json.loads(raw)
        invalid["query"]["query_text"] = (
            "SELECT proprietary_udf(price) FROM missing_table"
        )
        invalid["dashboard"]["dataset_query_id"] = "orphan"
        invalid["principals"].append("unknown_person")
        invalid["unsupported"] = ["schedule", "notebook"]
        field.fill(json.dumps(invalid))
        button(panel, "Inspect inventory").click()
        for asset in ["query", "dashboard", "principals", "notebook", "schedule"]:
            expect(plan).to_contain_text(asset + " · blocked")
        expect(button(panel, "Confirm report import")).to_have_count(0)
        page.screenshot(path=folder / "unsupported.png")
        field.fill(raw)
    else:
        if not repeat:
            altered = json.loads(src.read_text())
            altered["files"]["queries/western.sql"] = "SELECT 7"
            field.fill(json.dumps(altered))
            button(panel, "Inspect inventory").click()
            expect(panel).to_contain_text("Invalid or altered report")
            expect(button(panel, "Confirm report import")).to_have_count(0)
        panel.get_by_label("Open report file").set_input_files(src)
        expect(field).to_have_value(src.read_text())
    button(panel, "Inspect inventory").click()
    mapping = panel.get_by_label("Report destination mapping")
    doc = json.loads(mapping.input_value())
    if cid == page.source_conn:
        doc.update(groups=GROUPS)
    else:
        doc.update(groups=TARGET, schema_name="lab")
    mapping.fill(json.dumps(doc))
    button(panel, "Review destination").click()
    expect(plan).to_contain_text(
        "Destination · " + ("identical" if repeat else "new"), timeout=15000
    )
    expect(button(panel, "Confirm report import")).to_be_enabled()
    return panel


def export(page, panel, output):
    button(panel, "Reports").click()
    expect(button(panel, "Export report")).to_have_count(1)
    with page.expect_download() as download:
        button(panel, "Export report").click()
    download.value.save_as(output)
    for needle in [
        "postgres:",
        "@example.invalid",
        "retail.duckdb",
        "curators",
        "reviewers",
        "all_sales",
        "west_sales",
        "lab.orders",
        "S0001",
        "private_note",
        "do-not-copy",
        os.environ["PGPASSWORD"],
    ]:
        assert needle not in output.read_text()
    return json.loads(output.read_text())


def check_mask(page, cid, role):
    page.goto(f"{ORIGIN}/?tab=query&conn={cid}", timeout=55000)
    new = page.get_by_text("New SQL query", exact=True).first
    editor = page.locator(".cm-content:visible").first
    new.or_(editor).first.wait_for()
    if not editor.count():
        new.click()
    editor.click()
    page.keyboard.press("ControlOrMeta+a")
    page.keyboard.insert_text("SELECT private_note FROM orders LIMIT 1")
    page.keyboard.press("Escape")
    with page.expect_response(
        lambda r: r.url.endswith("/query/run") and r.request.method == "POST"
    ) as event:
        page.keyboard.press("ControlOrMeta+Enter")
    response = event.value.json()
    assert not response.get("rows") and "masked" in str(response).lower(), str(
        response
    )[:300]
    assert "do-not-copy" not in str(response)
    print("restricted field withheld", role, flush=True)


def trial(pg, ref, out):
    inputs(ref)
    out.mkdir(mode=0o700)
    rows = list(csv.DictReader((ref / "orders.csv").read_text().splitlines()))
    prepare_pg(pg, ref)
    with closing(pg.admin()) as db, db, db.cursor() as cur:
        cur.execute(
            "ALTER TABLE lab.orders ADD COLUMN private_note varchar DEFAULT 'do-not-copy'"
        )
        cur.execute("CREATE SCHEMA main")
        cur.execute("CREATE VIEW main.orders AS SELECT * FROM lab.orders")
        cur.execute("GRANT USAGE ON SCHEMA main TO reader")
        cur.execute("GRANT SELECT ON main.orders TO reader")
    dsn = pg.dsn.replace("reader@", "reader:" + os.environ["PGPASSWORD"] + "@")
    original = out / "origin.report.json"
    returned = out / "return.report.json"
    results = []
    with ExitStack() as stack:
        p = stack.enter_context(sync_playwright())
        browser = p.chromium.launch(channel="chrome", headless=True)
        stack.callback(browser.close)
        sites = {}
        for i, name in enumerate(["origin", "target"]):
            root = Path(
                stack.enter_context(tempfile.TemporaryDirectory(prefix="move-" + name))
            )
            cid = seed(root, ref, dsn)[i]
            issuer, credential = stack.enter_context(local_signing_keys(root))
            sites[name] = (root, cid, issuer, credential, secrets.token_urlsafe(32), {})
        assert sites["origin"][2] != sites["target"][2]
        for name, cycle in [
            ("origin", "install"),
            ("target", "interrupt"),
            ("target", "install"),
            ("target", "restart"),
            ("origin", "return"),
        ]:
            print(name, cycle, flush=True)
            root, cid, issuer, credential, key, pages = sites[name]
            folder = out / (name + "-" + cycle)
            folder.mkdir()
            if cycle == "restart":
                pg.stop()
                pg.start()
            with service(root, PORT, issuer=issuer, scim_token=key) as api:
                for role in PEOPLE:
                    print(role, flush=True)
                    if role not in pages:
                        who = role + "@example.invalid"
                        httpx.post(
                            f"http://127.0.0.1:{PORT}/scim/v2/Users",
                            trust_env=False,
                            headers={"Authorization": "Bearer " + key},
                            json={"userName": who, "active": True},
                        ).raise_for_status()
                        time.sleep(1.1)
                        pages[role] = sign_in(
                            browser,
                            ORIGIN,
                            API,
                            credential,
                            who,
                            [ORIGIN + "/", API + "/"],
                        )
                    page = pages[role]
                    page.source_conn = sites["origin"][1]
                    try:
                        if role == "owner":

                            def inventory():
                                return read(page, API, "/intake/portable/" + cid)[
                                    "items"
                                ]

                            repeat = cycle in {"restart", "return"}
                            assert len(inventory()) == int(repeat)
                            panel = install(
                                page,
                                cid,
                                folder,
                                returned
                                if cycle == "return"
                                else original
                                if name == "target"
                                else None,
                                repeat,
                            )
                            if cycle == "interrupt":
                                assert not inventory()
                                page.screenshot(path=folder / "dry-run.png")
                                api.terminate()
                                api.wait(timeout=15)
                                break
                            button(panel, "Confirm report import").click()
                            expect(panel).to_contain_text(
                                "Already installed" if repeat else "Report installed",
                                timeout=15000,
                            )
                            assert len(inventory()) == 1
                            archive = export(page, panel, folder / "report.json")
                            if name == "origin" and not repeat:
                                shutil.copy(folder / "report.json", original)
                            if name == "target" and repeat:
                                shutil.copy(folder / "report.json", returned)
                            assert archive == json.loads(original.read_text())
                            continue
                        if role in {"finance", "regional"}:
                            check_mask(page, cid, role)
                        panel = open_reports(page, cid)
                        expect(button(panel, "Move report")).to_have_count(0)
                        expect(button(panel, "Export report")).to_have_count(0)
                        read(
                            page,
                            API,
                            "/intake/portable/" + cid + "/migration/order_book",
                            403,
                        )
                        if role == "unauthorized":
                            expect(panel).to_contain_text("No definitions available")
                            expect(button(panel, "Run metric")).to_have_count(0)
                            continue
                        metric = panel.get_by_test_id("portable-metric")
                        button(metric, "Show saved SQL").click()
                        expect(metric.locator("pre")).to_contain_text("net_sales")
                        sql = metric.locator("pre").inner_text()
                        assert ("West" in sql) == (role == "regional")
                        assert ("lab" in sql) == (name == "target")
                        for start in ["2024-02-01", "2024-02-15"]:
                            metric.locator("input").first.fill(start)
                            expected = expect_amount(rows, role, start)
                            with page.expect_response(
                                lambda r: (
                                    r.url.endswith("/query/portable/" + cid)
                                    and r.request.method == "POST"
                                )
                            ) as call:
                                button(metric, "Run metric").click()
                            data = call.value.json()
                            assert (
                                int(data["rows"][0][data["columns"].index("net_sales")])
                                == expected
                            )
                            expect(metric.get_by_test_id("metric-value")).to_have_text(
                                f"${expected / 100:,.2f}"
                            )
                            results.append(
                                dict(
                                    site=name,
                                    cycle=cycle,
                                    role=role,
                                    start=start,
                                    cents=expected,
                                    receipt=data["receipt_id"],
                                )
                            )
                        page.screenshot(path=folder / (role + ".png"))
                    except Exception:
                        print(page.locator("body").inner_text()[-710:])
                        page.screenshot(path=folder / "failure.png")
                        raise
    assert len(results) == 16
    assert sha(original) == sha(returned)
    (out / "results.json").write_text(json.dumps(results, indent=2))
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "scripts/inspect_report_package.py",
            str(returned),
            "--extract",
            str(out / "offline"),
        ],
        check=True,
    )
    with closing(psycopg2.connect(dsn)) as db, db.cursor() as cur:
        db.set_session(readonly=True)
        for role, scope in [("finance", "unrestricted"), ("regional", "western")]:
            sql = (out / "offline" / "queries" / (scope + ".sql")).read_text()
            cur.execute(sql)
            record = cur.fetchone()
            assert record[0] and record[3] == expect_amount(rows, role, "2024-02-01")
            print("independent", scope, record[3])
    print("Signed Chrome report move and return passed", flush=True)


if __name__ == "__main__":
    ref, out = map(Path, sys.argv[1:])
    if (
        not __debug__
        or out.exists()
        or os.environ.get("PRAMANYX_DISABLE_SCHEDULERS") != "1"
        or os.environ.get("PRAMANYX_SKIP_DOTENV") != "1"
    ):
        raise SystemExit(
            "Use a fresh isolated checkout with assertions enabled and schedulers and dotenv disabled."
        )
    if not all(
        p.resolve().is_relative_to(Path("/private/tmp"))
        for p in [Path.cwd(), Path.home(), out]
    ):
        raise SystemExit("Use private scratch directories only.")
    sys.path.insert(0, str(Path("tests/unit").resolve()))
    from test_phase0_postgres import lab

    with pytest.MonkeyPatch.context() as mp, contextmanager(lab.__wrapped__)(mp) as pg:
        trial(pg, ref, out)
