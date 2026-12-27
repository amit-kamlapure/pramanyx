"""Private Chrome source selection exercise, using a socket-only PostgreSQL cluster.
Run with PRAMANYX_PG_SOCKET_BIN set and the local web build from verify_reader_scope.
Only the Google service boundaries are fixtures. No requests go to those services.
"""

import json
import os
import re
import sys
import time
from contextlib import closing, contextmanager
from pathlib import Path

import pytest
from playwright.sync_api import expect
from verify_reader_scope import ORIGIN, verify_signed

sys.path.insert(0, str(Path("tests/unit").resolve()))
from test_phase0_postgres import lab

SEED = """
from pramanyx.org.context import set_org_id
from pramanyx.rbac.store import assign_role
from pramanyx.agent.bootstrap import register_agent_plugins
from pramanyx.db.registry import add_connection
from pramanyx.workspace.store import ensure_default_workspace
register_agent_plugins()
set_org_id("default")
ensure_default_workspace()
assign_role("default","finance@example.invalid","analyst")
ids = [
  add_connection("Sheets lab","gsheets","gsheet://privateFixture12345678901234567890",{"sheets":"sheet_orders"}),
  add_connection("Warehouse lab","bigquery","warehouse-fixture",{"dataset":"sales","schema_name":"sales"}),
  add_connection("Postgres lab","postgres",LOCAL_DSN,{"schema_name":"lab"}),
]
from pramanyx.db.history import save_chat_turn, claim_thread
for source, label in zip(ids, ("Sheets", "Warehouse", "Postgres")):
    session = "private-" + source
    save_chat_turn(label + " review question",source,"Test only","",session_id=session)
    claim_thread(session,"finance@example.invalid")
print(",".join(ids))
"""
NAMES = ("Sheets lab", "Warehouse lab", "Postgres lab")
TABLES = ("sheet_orders", "warehouse_orders", "postgres_orders")
RESULTS = ("SHEET_RESULT", "WAREHOUSE_RESULT", "POSTGRES_RESULT")


def check(page, connections, role, _, folder):
    ids = connections.split(",")
    page.goto(f"{ORIGIN}/?tab=query&conn={ids[2]}")
    picker = page.get_by_test_id("rail-scope")
    editor = (
        page.get_by_test_id("sql-editor-column").locator(".cm-content:visible").first
    )
    new = page.get_by_test_id("query-start-new")
    expect(picker).to_have_attribute("data-value", ids[2], timeout=20000)

    page.evaluate(
        """([ids, tables, results]) => {
        const stats = window.sourceAudit = {frames: 0, stale: []};
        function sample() {
            const id = document.querySelector('[data-testid=rail-scope]')?.dataset.value;
            const index = ids.indexOf(id);
            const panel = document.querySelector('[data-testid=sql-editor-column]');
            const rail = document.querySelector('[data-testid=rail-scope]')?.parentElement?.parentElement?.parentElement;
            if (index >= 0 && panel && rail) {
                stats.frames++;
                const text = rail.innerText + (panel.getClientRects().length ? panel.innerText : '');
                for (let j=0; j<ids.length; j++) {
                    if (index !== j && (text.includes(results[j]) || text.includes(tables[j]))) {
                        if (stats.stale.length < 10) stats.stale.push([index, j, stats.frames]);
                    }
                }
            }
            requestAnimationFrame(sample);
        }
        sample();
    }""",
        [ids, TABLES, RESULTS],
    )

    def select(i):
        picker.click()
        option = page.get_by_role("option", name=NAMES[i], exact=True)
        expect(option).to_be_visible()
        started = time.monotonic()
        option.click()
        expect(picker).to_have_attribute("data-value", ids[i])
        return started

    def type_sql(text):
        if not editor.is_visible():
            new.click()
        editor.click()
        page.keyboard.press("ControlOrMeta+a")
        page.keyboard.insert_text(text)
        expect(editor).to_have_text(text)

    draft = "SELECT marker FROM postgres_orders -- unsaved edit"
    type_sql(draft)
    edit = time.monotonic()
    select(0)
    print("Edit to switch ms", round((time.monotonic() - edit) * 1000), flush=True)
    select(2)
    expect(editor).to_have_text(draft, timeout=3500)
    print("Immediate draft preserved", flush=True)
    times = []
    aborted = []

    def failed(req):
        if req.method == "POST" and req.url.endswith("/query/run"):
            aborted.append(req.failure)

    page.on("requestfailed", failed)

    def submit():
        page.keyboard.press("ControlOrMeta+Enter")

    for k in range(30):
        i = k % 3
        started = select(i)
        if k < 2 and folder.name == "initial":
            new.click()
        expect(editor).to_be_visible()
        expect(page.get_by_test_id("sql-editor-column")).to_contain_text(NAMES[i])
        ready = time.monotonic()
        if k < 2 and folder.name == "initial":
            type_sql("SELECT marker FROM " + TABLES[i])
        expect(editor).to_contain_text(TABLES[i])
        editor.click()
        with page.expect_response(
            lambda r: r.url.endswith("/query/run") and r.request.method == "POST"
        ) as call:
            submit()
        response = call.value
        assert response.ok, (i, response.status, response.text()[:150])
        result = response.json()
        assert not result.get("cached") and not result.get("error"), (
            i,
            result.get("error"),
        )
        assert response.request.post_data_json["conn_id"] == ids[i]
        assert result["rows"] == [[RESULTS[i]]], (i, result["rows"])
        panel = page.get_by_test_id("sql-editor-column")
        expect(panel).to_contain_text(RESULTS[i])
        answered = time.monotonic()
        if i == 0:
            assert result["sheet_snapshot_at"]
            expect(panel).to_contain_text("Sheets snapshot ·")
            expect(panel).not_to_contain_text("Live · read")
        else:
            assert "sheet_snapshot_at" not in result
        stats = page.evaluate("window.sourceAudit")
        assert not stats["stale"], stats
        times.append(
            {
                "source": NAMES[i],
                "click_to_editor_ms": round(1000 * (ready - started)),
                "click_to_answer_ms": round(1000 * (answered - started)),
            }
        )
        print(k + 1, times[-1], flush=True)
        if k < 3:
            page.screenshot(path=folder / (TABLES[i] + ".png"))
            if i in (1, 2):
                panel.get_by_role(
                    "button", name="View query profile", exact=True
                ).first.click()
                dialog = page.get_by_role("dialog", name="Query profile")
                expect(dialog).to_contain_text("Physical stages unavailable")
                if i == 2:
                    expect(dialog).to_contain_text(
                        "PostgreSQL driver reports timings only"
                    )
                else:
                    expect(dialog).to_contain_text("Job ID")
                    expect(dialog).to_contain_text("private_")
                page.screenshot(path=folder / (TABLES[i] + "-profile.png"))
                dialog.get_by_role("button", name="Back to results").click()
        # Leave some reads in flight while switching. The previous tab's
        # completed answer is on screen for all other switches.
        if k % 2 == 0:
            editor.click()
            with page.expect_request(
                lambda r: r.url.endswith("/query/run") and r.method == "POST"
            ):
                submit()

    page.remove_listener("requestfailed", failed)
    stats = page.evaluate("window.sourceAudit")
    print("Frames", stats, "aborted POSTs", len(aborted), flush=True)
    assert (
        not stats["stale"]
        and stats["frames"] > 30
        and aborted == ["net::ERR_ABORTED"] * 15
    )
    (folder / "timings.json").write_text(
        json.dumps({"times": times, "frames": stats, "aborted": aborted}, indent=2)
    )


def coworker(page, connections, role, _, folder):
    ids = connections.split(",")
    page.goto(f"{ORIGIN}/coworker?workspace_id=default&conn={ids[2]}")
    expect(page).to_have_title("Coworker")
    titles = [name.split()[0] + " review question" for name in NAMES]
    account = page.get_by_role("button", name=re.compile("^Account and workspace,"))
    expect(page.get_by_text(titles[2], exact=True).first).to_be_visible(timeout=20000)
    page.evaluate(
        """([ids, names, titles]) => {
        const stats = window.sourceAudit = {frames: 0, stale: []};
        function sample() {
            const i = ids.indexOf(new URLSearchParams(location.search).get('conn'));
            if (i >= 0) {
                stats.frames++;
                const text = document.body.innerText;
                for (let j=0; j<ids.length; j++) {
                    if (i !== j && (text.includes(titles[j]) || text.includes('Scope · ' + names[j]))) {
                        if(stats.stale.length < 10) stats.stale.push([stats.frames,i,j]);
                    }
                }
            }
            requestAnimationFrame(sample);
        }
        sample();
    }""",
        [ids, NAMES, titles],
    )
    aborted = []

    def failed(request):
        if request.method == "GET" and "/chat-sessions?" in request.url:
            aborted.append(request.failure)

    page.on("requestfailed", failed)
    times = []
    for k in range(30):
        i = k % 3
        account.click()
        page.get_by_role("combobox", name="Connection", exact=True).click()
        option = page.get_by_role("option", name=NAMES[i], exact=True)
        expect(option).to_be_visible()
        started = time.perf_counter()
        with page.expect_request(
            lambda r, source=ids[i]: (
                r.method == "GET" and "/chat-sessions?" in r.url and source in r.url
            )
        ):
            option.click()
        expect(page.get_by_text("Scope · " + NAMES[i], exact=True)).to_be_visible()
        expect(account).to_have_attribute("aria-label", re.compile(re.escape(NAMES[i])))
        times.append(
            {
                "source": NAMES[i],
                "click_to_scope_ms": round(1000 * (time.perf_counter() - started)),
            }
        )
        if k % 2:
            expect(page.get_by_text(titles[i], exact=True).first).to_be_visible()
            if k < 6:
                page.screenshot(path=folder / ("coworker-" + TABLES[i] + ".png"))
        stats = page.evaluate("window.sourceAudit")
        assert not stats["stale"], stats
        print(k + 1, times[-1], flush=True)
    page.remove_listener("requestfailed", failed)
    print("Frames", stats, "aborted history GETs", len(aborted), flush=True)
    assert (
        stats["frames"] > 30
        and len(aborted) >= 15
        and set(aborted) == {"net::ERR_ABORTED"}
    )
    (folder / "coworker.json").write_text(
        json.dumps({"times": times, "frames": stats, "aborted": aborted}, indent=2)
    )


def main(out, journey):
    with pytest.MonkeyPatch.context() as mp, contextmanager(lab.__wrapped__)(mp) as pg:
        with closing(pg.admin()) as db, db, db.cursor() as cur:
            cur.execute(
                "CREATE TABLE lab.postgres_orders AS SELECT 'POSTGRES_RESULT'::text AS marker"
            )
            cur.execute("GRANT SELECT ON lab.postgres_orders TO reader")
        dsn = pg.dsn.replace("reader@", "reader:" + os.environ["PGPASSWORD"] + "@")
        verify_signed(
            out,
            "scripts/verify_source_switch.py",
            SEED.replace("LOCAL_DSN", repr(dsn)),
            {"Finance": None},
            journey,
            fixture_app="scripts/source_switch_fixture.py",
        )


if __name__ == "__main__":
    main(Path(sys.argv[1]), coworker if "--coworker" in sys.argv else check)
