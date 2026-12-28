"""Chrome on disposable signed accounts, a real DuckDB query and invented USD rates."""

from functools import partial
import json
from pathlib import Path
import sys

from playwright.sync_api import expect
from verify_reader_scope import ORIGIN, verify_signed
from benchmark_retail import DDL, LOCK, inputs, query, sha

SEED = """
import duckdb
from pathlib import Path
from pramanyx.org.context import set_org_id
from pramanyx.rbac.store import assign_role
from pramanyx.agent.bootstrap import register_agent_plugins
from pramanyx.db.registry import add_connection
from pramanyx.workspace.store import ensure_default_workspace
register_agent_plugins()
set_org_id("default")
ensure_default_workspace()
assign_role("default","finance@example.invalid","owner")
assign_role("default","reader@example.invalid","viewer")
path=Path("orders.duckdb").resolve()
with duckdb.connect(str(path)) as db:
    db.execute("CREATE TABLE orders "+DDL)
    db.execute("copy orders from 'orders.csv' (header, delimiter ',')")
    assert db.execute("SELECT COUNT(*) FROM orders").fetchone()==(239,)
print(add_connection("Retail","duckdb",str(path)))
"""


def btn(scope, name):
    return scope.get_by_role("button", name=name, exact=True)


def save_card(page, out, maximum="1.00"):
    btn(page, "SQL costs").click()
    btn(page, "Edit SQL price card").click()
    panel = page.get_by_role("dialog", name="SQL price card")
    for label, value in [
        ("Rate source", "Synthetic"),
        ("Effective date", "2020-01-01"),
        ("Platform per run", "0.10"),
        ("Per SQL dispatch", "0.50"),
        ("Per MiB returned", "0.03"),
        ("Expected bytes per dispatch", "1048576"),
        ("Organization per UTC day", maximum),
    ]:
        panel.get_by_label(label, exact=True).fill(value)
    panel.get_by_role("checkbox").check()
    with page.expect_response(
        lambda r: r.request.method == "PUT" and r.url.endswith("/usage/sql/plan")
    ) as response:
        btn(panel, "Save price card").click()
    assert response.value.status == 200, response.value.text()
    expect(page.get_by_role("dialog", name="SQL costs")).to_contain_text("enforced")
    page.screenshot(path=out / "plan.png")


def editor(page, cid, statement):
    page.goto(f"{ORIGIN}/?tab=query&conn={cid}")
    page.get_by_text("New SQL query", exact=True).first.or_(
        page.locator(".cm-content:visible").first
    ).first.wait_for()
    if not page.locator(".cm-content:visible").count():
        page.get_by_text("New SQL query", exact=True).first.click()
    col = page.get_by_test_id("sql-editor-column")
    col.locator(".cm-content:visible").first.click()
    page.keyboard.press("ControlOrMeta+a")
    page.keyboard.insert_text(statement)
    page.keyboard.press("Escape")
    btn(col, "Estimate").click()
    box = page.get_by_role("dialog", name="SQL cost estimate")
    expect(box).to_contain_text("$0.60 – $0.63")
    return box


def record(page, bill, out):
    btn(page, "Compare weekly bill").click()
    panel = page.get_by_role("dialog", name="Compare weekly bill")

    def compare(data):
        panel.get_by_label("Weekly bill", exact=True).set_input_files(
            dict(
                name="bill.json",
                mimeType="application/json",
                buffer=json.dumps(data).encode(),
            )
        )
        btn(panel, "Compare").click()

    compare(dict(bill, total_usd="1.50"))
    expect(panel).to_contain_text("Line total differs")
    expect(btn(panel, "Record balanced bill")).to_have_count(0)
    page.screenshot(path=out / "discrepancy.png")
    compare(bill)
    expect(panel).to_contain_text("Line total matches bill")
    expect(panel).to_contain_text("1 unmatched")
    btn(panel, "Record balanced bill").click()
    expect(panel).to_contain_text(
        "Bill recorded." if out.name == "initial" else "Already recorded."
    )
    page.screenshot(path=out / "bill.png")


def check(page, cid, role, _, out, *, reference, case):
    if role == "Reader":
        for path in [
            "/usage/sql",
            "/receipt/"
            + json.loads((out.parent / "initial/run.json").read_text())["receipt_id"]
            + "/run-cost",
        ]:
            status = page.evaluate(
                """async path=>(await fetch("http://localhost:18381"+path)).status""",
                path,
            )
            assert status in (403, 404) or (
                path.startswith("/receipt/")
                and status == 200
                and page.evaluate(
                    """async path=>(await (await fetch("http://localhost:18381"+path)).json())===null""",
                    path,
                )
            ), status
        print("Second reader denied spend and private run cost", flush=True)
        return
    statement = query(case)
    path = out.parent / "initial/run.json"
    if out.name == "initial":
        page.goto(ORIGIN + "/?tab=spend")
        save_card(page, out)
        box = editor(page, cid, statement)
        page.screenshot(path=out / "estimate.png")
        with page.expect_response(
            lambda r: r.request.method == "POST" and r.url.endswith("/query/run")
        ) as response:
            btn(box, "Run at reviewed rates").click()
        result = response.value.json()
        answers = reference / "private/expected.json"
        assert (
            sha(answers)
            == json.loads((reference / "LOCK.json").read_text())["sha256"][
                "private/expected.json"
            ]
        )
        expected = next(
            item for item in json.loads(answers.read_text()) if item["id"] == case["id"]
        )
        assert result["rows"] == [
            [expected["outcome"], expected["value"], case["id"]]
        ], result
        assert result["sql"].strip() == statement.strip() and not result["cached"]
        assert result["run_cost"]["mode"] == "enforced"
        assert result["run_cost"]["resolution"]["measured"]["usd"] == "0.60"
        path.write_text(json.dumps(result, indent=2))
        print(
            "Matched",
            case["id"],
            expected["value"],
            "cents, quote 0.60–0.63, measured 0.60",
            LOCK,
            flush=True,
        )
    result = json.loads(path.read_text())
    box = editor(page, cid, statement)
    expect(box).to_contain_text("would exceed")
    expect(btn(box, "Run at reviewed rates")).to_be_disabled()
    page.screenshot(path=out / "declined.png")
    page.goto(ORIGIN + "/?tab=spend")
    day = result["run_cost"]["opened"][:10]
    invoice = dict(
        org="default",
        start=day,
        total_usd="0.85",
        charges=[
            dict(
                line="lab/invoice/1",
                day=day,
                service="warehouse",
                run=result["run_id"],
                usd="0.65",
            ),
            dict(line="lab/invoice/2", day=day, service="other", usd="0.20"),
        ],
    )
    record(page, invoice, out)
    for name, url in [
        ("spend", "/?tab=spend"),
        ("history", f"/?tab=query-history&conn={cid}&run=" + result["run_id"]),
        ("receipt", "/receipt/" + result["receipt_id"]),
    ]:
        page.goto(ORIGIN + url)
        if name == "spend":
            btn(page, "SQL costs").click()
            expect(page.get_by_role("dialog", name="SQL costs")).to_contain_text(
                "$0.20 unallocated"
            )
        cost = page.get_by_role("region", name="SQL run cost")
        expect(cost).to_have_count(1)
        for word in [
            result["run_cost"]["ticket"],
            "$0.63",
            "$0.60",
            "$0.65",
            "Linked charges minus card cost · $0.05",
            "$0.00",
            "Synthetic",
            "enforced",
        ]:
            expect(cost).to_contain_text(word)
        cost.scroll_into_view_if_needed()
        page.screenshot(path=out / (name + ".png"))
        print(name, "matched ticket, measured usage and recorded line", flush=True)


def check_pages(page, cid, role, _, out):
    path = out.parent / "initial/pages.json"
    if role == "Reader":
        for item in json.loads(path.read_text()):
            status = page.evaluate(
                """async path=>{
                const resp=await fetch("http://localhost:18381"+path);
                return resp.status===200 ? (await resp.json()).items.some(row=>row.run_cost) : resp.status
            }""",
                f"/query/history/{cid}?run_id={item['run_id']}",
            )
            assert status is False or status in (403, 404), status
        print("Reader cannot see finance costs", flush=True)
        return
    if out.name == "initial":
        page.goto(ORIGIN + "/?tab=spend")
        save_card(page, out, maximum="5.00")
        statement = "SELECT i AS item_no FROM range(50001) AS t(i) ORDER BY i"
        box = editor(page, cid, statement)
        records = []
        for route, button in [
            ("run", btn(box, "Run at reviewed rates")),
            ("count", page.get_by_test_id("count-all")),
            ("more", page.get_by_test_id("load-more")),
        ]:
            with page.expect_response(
                lambda r: (
                    r.request.method == "POST" and r.url.endswith("/query/" + route)
                )
            ) as response:
                button.click(timeout=10000)
            result = response.value.json()
            assert (
                result.get("run_id")
                and result["run_id"] == result["run_cost"]["history_id"]
            ), list(result)
            if route == "count":
                assert result["total"] == 50001
            else:
                assert result["rows"]
            records.append(
                dict(
                    run_id=result["run_id"],
                    ticket=result["run_cost"]["ticket"],
                    route=route,
                    day=result["run_cost"]["opened"][:10],
                )
            )
        assert (
            len({r["run_id"] for r in records})
            == len({r["ticket"] for r in records})
            == 3
        )
        page.screenshot(path=out / "pages.png")
        path.write_text(json.dumps(records, indent=2))
    records = json.loads(path.read_text())
    day = records[0]["day"]
    bill = dict(
        org="default",
        start=day,
        total_usd="2.15",
        charges=[
            dict(
                line="lab/" + r["route"],
                day=r["day"],
                service="warehouse",
                run=r["run_id"],
                usd="0.65",
            )
            for r in records
        ]
        + [dict(line="lab/other", day=day, service="other", usd="0.20")],
    )
    page.goto(ORIGIN + "/?tab=spend")
    record(page, bill, out)
    for item in records:
        page.goto(ORIGIN + f"/?tab=query-history&conn={cid}&run=" + item["run_id"])
        cost = page.get_by_role("region", name="SQL run cost")
        expect(cost).to_contain_text(item["ticket"])
        expect(cost).to_contain_text("$0.65")
        cost.scroll_into_view_if_needed()
        page.screenshot(path=out / (item["route"] + ".png"))
        print(item["route"], "linked to distinct ticket and matched bill", flush=True)


if __name__ == "__main__":
    reference = Path(sys.argv[2])
    case = next(x for x in inputs(reference) if x["id"] == "C05")
    verify_signed(
        Path(sys.argv[1]),
        reference / "orders.csv",
        f"DDL={DDL!r}\n" + SEED,
        {"Finance": None, "Reader": None},
        check_pages
        if "--pages" in sys.argv[3:]
        else partial(check, reference=reference, case=case),
        fixture_app="scripts/weekly_spend_offline.py",
    )
