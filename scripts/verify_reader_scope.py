"""Signed-in Chrome check on a disposable local installation, with one API restart."""

import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
from playwright.sync_api import expect, sync_playwright
from verify_incremental_ui import ORIGIN, local_signing_keys, service

PORT = 18381
SEED = """
import duckdb
from pathlib import Path
from reader_scope import NORTH, SOUTH, policy_graph, ORDERS
from pramanyx.org.context import set_org_id
from pramanyx.rbac import groups
from pramanyx.rbac.store import assign_role
from pramanyx.agent.bootstrap import register_agent_plugins
from pramanyx.db.registry import add_connection
from pramanyx.workspace.store import ensure_default_workspace
from pramanyx.ontology.store import save_ontology
register_agent_plugins()
set_org_id("default")
ensure_default_workspace()
path=Path("regional.duckdb").resolve()
with duckdb.connect(str(path)) as db:
    db.execute("create table orders(order_id integer, region varchar, amount integer, private_cost integer)")
    db.executemany("insert into orders values (?,?,?,?)", ORDERS)
for who,group in [(NORTH,"north"),(SOUTH,"south")]:
    groups.upsert_group("default",group,group.title())
    groups.add_member("default",group,"user:"+who)
    assign_role("default",who,"analyst")
cid=add_connection("Regional","duckdb",str(path))
save_ontology(cid,"main","regional",policy_graph(cid))
print(cid)
"""


def journey(page, cid, region, total, out):
    page.goto(
        f"{ORIGIN}/?tab=catalog&conn={cid}&schema=main&table=orders", timeout=55000
    )
    expect(page.get_by_test_id("fig-table-rows")).to_contain_text(
        "not counted", timeout=22000
    )
    page.get_by_text("Preview", exact=True).first.click()
    expect(page.get_by_test_id("sample-caveats")).to_contain_text("Restricted columns")
    expect(page.get_by_text(region, exact=True).first).to_be_visible()
    expect(
        page.get_by_text("South" if region == "North" else "North", exact=True)
    ).to_have_count(0)
    expect(page.get_by_text("private_cost", exact=True)).to_have_count(0)
    page.screenshot(path=out / (region + "-preview.png"))
    print(region, "preview passed", flush=True)
    page.goto(f"{ORIGIN}/?tab=query&conn={cid}", timeout=55000)
    page.get_by_text("New SQL query", exact=True).first.or_(
        page.locator(".cm-content:visible").first
    ).first.wait_for()
    if not page.locator(".cm-content:visible").count():
        page.get_by_text("New SQL query", exact=True).first.click()
    col = page.get_by_test_id("sql-editor-column")

    def query(sql):
        editor = col.locator(".cm-content:visible").first
        editor.click()
        page.keyboard.press("ControlOrMeta+a")
        page.keyboard.insert_text(sql)
        page.keyboard.press("Escape")
        page.keyboard.press("ControlOrMeta+Enter")

    query("SELECT sum(amount) AS revenue FROM orders")
    expect(col.get_by_text(str(total), exact=True).first).to_be_visible(timeout=20000)
    page.screenshot(path=out / (region + "-revenue.png"))
    csv = col.get_by_role("button", name="CSV")
    with page.expect_download() as event:
        csv.click()
    rows = event.value.path().read_text(encoding="utf-8-sig").strip().splitlines()
    assert rows == ["revenue", str(total)], rows
    print(region, rows, flush=True)
    query("SELECT sum(amount-private_cost) AS contribution FROM orders")
    expect(col).to_contain_text("masked", timeout=16000)
    expect(csv).not_to_be_visible()
    page.screenshot(path=out / (region + "-denied.png"))


def verify_signed(output, fixture, seed, people, check, *, fixture_app=None, external_writer=False,
                  after_restart=None, fixture_control=None):
    output.mkdir(parents=True, exist_ok=True)
    with (
        tempfile.TemporaryDirectory(prefix="reader-scope-") as temp,
        sync_playwright() as p,
    ):
        root = Path(temp)
        shutil.copytree(
            "pramanyx",
            root / "pramanyx",
            ignore=shutil.ignore_patterns("__pycache__", "*.db*", "*.duckdb*"),
        )
        shutil.copy(fixture, root)
        if fixture_app:
            shutil.copy(fixture_app, root / "fixture_app.py")
        (root / "data").mkdir()
        env = dict(
            PATH=os.environ["PATH"],
            HOME=str(root),
            PRAMANYX_SKIP_DOTENV="1",
            PRAMANYX_STATE_DIR=str(root / "data"),
            PRAMANYX_REQUIRE_IDENTITY="1",
            PRAMANYX_DEPLOYMENT_ORG="default",
            PRAMANYX_SCIM_REQUIRED="1",
        )
        cid = (
            subprocess.check_output(
                [sys.executable, "-c", seed], cwd=root, env=env, text=True
            )
            .strip()
            .splitlines()[-1]
        )
        # The signed Chrome journeys run in an isolated workspace. Give only the
        # named synthetic readers access to its catalogs before the first boot.
        subprocess.run(
            [sys.executable, "-c", """
from pramanyx.metastore.store import add_grant
import sys
for who in sys.argv[1:]:
    add_grant("user:" + who, "workspace:default", privilege="catalog_read",
              source="explicit", org_id="default")
""", *(region.lower() + "@example.invalid" for region in people)],
            cwd=root, env=env, check=True,
        )
        key = secrets.token_urlsafe(40)
        with local_signing_keys(root) as (issuer, credential):
            browser = p.chromium.launch(channel="chrome", headless=True)
            pages = {}
            directory_ids = {}
            for cycle in ["initial", "restart"]:
                out = output / cycle
                out.mkdir(exist_ok=True)
                with service(root, PORT, issuer=issuer, scim_token=key,
                             disable_pool=external_writer and cycle == "initial",
                             app="fixture_app:app" if fixture_app else "pramanyx.api:app"):
                    if after_restart and cycle == "initial":
                        httpx.post(
                            f"http://127.0.0.1:{PORT}/scim/v2/Users", trust_env=False,
                            headers={"Authorization": "Bearer " + key},
                            json={"userName": "admin@example.invalid", "active": True},
                        ).raise_for_status()
                    for region, total in people.items():
                        who = region.lower() + "@example.invalid"
                        if cycle == "initial":
                            provisioned = httpx.post(
                                f"http://127.0.0.1:{PORT}/scim/v2/Users",
                                trust_env=False,
                                headers={"Authorization": "Bearer " + key},
                                json={"userName": who, "active": True},
                            ).raise_for_status()
                            if fixture_control:
                                directory_ids[who] = provisioned.json()["id"]
                            time.sleep(1.1)
                            # One isolated identity may need both an app and its linked sheet open.
                            context = browser.new_context(viewport={"width": 1460, "height": 970})
                            context.add_init_script(
                                f"localStorage.setItem('pramanyx.apiBase', 'http://localhost:{PORT}')"
                            )
                            page = pages[region] = context.new_page()
                            page.set_default_timeout(14000)
                            page.goto(ORIGIN + "/?tab=home", timeout=55000)
                            page.get_by_role(
                                "button", name="Sign in", exact=True
                            ).first.click(timeout=25000)
                            page.get_by_label("ID token").fill(credential(who))
                            page.get_by_role(
                                "button", name="Continue", exact=True
                            ).click()
                            expect(page.get_by_title(who, exact=True)).to_be_visible(
                                timeout=20000
                            )
                        page = pages[region]
                        try:
                            if fixture_control:
                                fixture_control(root, who, directory_ids[who], credential, key)
                            check(page, cid, region, total, out)
                            if cycle == "restart" and after_restart:
                                with httpx.Client(
                                    base_url=f"http://127.0.0.1:{PORT}", trust_env=False,
                                    headers={"Authorization": "Bearer " + credential("admin@example.invalid"),
                                             "X-Pramanyx-Workspace": "default"},
                                ) as admin:
                                    after_restart(page, region, out, admin)
                        except Exception:
                            if not page.get_by_label("ID token").count():
                                print(
                                    page.locator("body").inner_text()[-1150:],
                                    flush=True,
                                )
                                page.screenshot(path=out / "failed.png")
                            raise
                print("PASS", cycle, flush=True)
            browser.close()


if __name__ == "__main__":
    verify_signed(
        Path(sys.argv[1]),
        "tests/fixtures/reader_scope.py",
        SEED,
        {"North": 113, "South": 459},
        journey,
    )
