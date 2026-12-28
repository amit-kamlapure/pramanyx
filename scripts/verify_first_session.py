"""Automated first-session journeys. Anonymous synthetic accounts, no human study data.

Run only with the disposable Next build described by verify_reader_scope.
The setup preloads three profiled queries outside the measured tasks.
"""

import argparse
import csv
import json
import re
import time
from pathlib import Path

from playwright.sync_api import Error as BrowserError
from playwright.sync_api import expect
from verify_reader_scope import ORIGIN, verify_signed

PRACTICE = [
    "SELECT COUNT(*) AS practice_count FROM orders",
    "SELECT MAX(amount) AS practice_max FROM orders",
    "SELECT COUNT(DISTINCT buyer) AS practice_buyers FROM visits",
]
SEED = """
import duckdb
from pathlib import Path
from pramanyx.org.context import set_org_id
from pramanyx.agent.bootstrap import register_agent_plugins
from pramanyx.rbac.store import assign_role
from pramanyx.workspace.store import ensure_default_workspace
from pramanyx.db.registry import add_connection
from pramanyx.savedquery.store import create_saved_query
register_agent_plugins()
set_org_id("default")
ensure_default_workspace()
path = Path("practice.duckdb").resolve()
with duckdb.connect(str(path)) as db:
    db.execute("CREATE TABLE orders(id INTEGER, region VARCHAR, amount INTEGER)")
    db.executemany("INSERT INTO orders VALUES (?,?,?)", ORDERS)
    db.execute("CREATE TABLE visits AS SELECT i AS buyer FROM range(1250000) t(i)")
cid = add_connection("Study orders", "duckdb", str(path))
for name in PEOPLE:
    who = name.lower()+"@example.invalid"
    assign_role("default", who, "analyst")
create_saved_query(cid, "Regional totals", QUERY, owner=who, schema_name="main")
print(cid)
"""


def nav(page, name):
    page.get_by_role("link", name=name, exact=True).first.click()


def button(area, name):
    return area.get_by_role("button", name=name, exact=True).first


def run(page, sql, keyboard=True):
    editor = (
        page.get_by_test_id("sql-editor-column").locator(".cm-content:visible").first
    )
    new = button(page, "New SQL query")
    expect(editor.or_(new).first).to_be_visible()
    if new.is_visible():
        new.click()
    editor.click()
    page.keyboard.press("ControlOrMeta+a")
    page.keyboard.insert_text(sql)
    page.keyboard.press("Escape")
    expect(editor).to_have_text(sql)
    with page.expect_response(
        lambda r: r.url.endswith("/query/run") and r.request.method == "POST"
    ) as run:
        if keyboard:
            page.keyboard.press("ControlOrMeta+Enter")
        else:
            page.get_by_test_id("sql-run").click()
    result = run.value.json()
    assert result.get("run_id") and not result.get("error"), result.get("error")
    return result


def find(page, use_search):
    nav(page, "Catalog")
    if use_search:
        page.get_by_label("Search catalog", exact=True).fill("orders")
    for label in ("Study orders", "main", "orders"):
        row = (
            page.locator('div[tabindex="0"]')
            .filter(has=page.get_by_text(label, exact=True))
            .first
        )
        row.get_by_text(label, exact=True).first.click()
    page.get_by_text(re.compile(r"^Columns · 3$")).first.click()
    column = (
        page.get_by_test_id("catalog-columns-list")
        .get_by_text("amount", exact=True)
        .first
    )
    expect(column).to_be_visible()
    data = column.locator("../..")
    expect(data.get_by_text(re.compile(r"^INT(EGER)?$", re.IGNORECASE))).to_be_visible()
    return {"type": data.inner_text()[:100]}


def query(page, sql, keyboard):
    nav(page, "SQL Editor")
    result = run(page, sql, keyboard)
    amounts = {k: int(v) for k, v in result["rows"]}
    assert len(result["rows"]) == 2 and amounts == {"East": 17, "West": 22}
    for region in amounts:
        expect(page.get_by_text(region, exact=True).first).to_be_visible()
    return amounts


def chart(page):
    page.get_by_test_id("results-view-chart").click()
    # Vega replaces its SVG during layout. Wait for two drawn bars, reading
    # both labels and rectangles in the same frame. Check correctness below.
    chart_marks = page.wait_for_function(
        """() => {
            const svg = [...document.querySelectorAll('svg')].find(node =>
                node.checkVisibility() && node.querySelector('.mark-rect.role-mark'));
            if (!svg) return false;
            const marks = [...svg.querySelectorAll('.mark-rect.role-mark path')];
            if (marks.length !== 2) return false;
            const rows = marks.map(m => [m.getAttribute('aria-label') || '',
                                         m.getBoundingClientRect().toJSON()]);
            return rows.every(([, b]) => b.width > 0 && b.height > 0) && rows;
        }""",
        timeout=5000,
    ).json_value()
    boxes = {}
    for label, box in chart_marks:
        for key, value in (("East", 17), ("West", 22)):
            if key in label and str(value) in label:
                boxes[key] = box
    assert set(boxes) == {"East", "West"}, chart_marks
    a, b = boxes["East"], boxes["West"]
    axis = "height" if abs(a["x"] - b["x"]) > abs(a["y"] - b["y"]) else "width"
    assert abs(a[axis] / b[axis] - 17 / 22) < 0.015, boxes
    return {"axis": axis, "lengths": {k: round(v[axis], 1) for k, v in boxes.items()}}


def investigate(page, ids):
    nav(page, "Query History")
    history = page.get_by_role("region", name="Query History")
    search = history.get_by_label("Search all runs")
    search.fill("practice_")
    expect(history.locator("tbody tr")).to_have_count(3)
    with page.expect_response(
        lambda r: "/query/history/" in r.url and r.request.method != "OPTIONS"
    ) as listing:
        button(history, "Duration").click()
    runs = listing.value.json()["items"]
    assert len(runs) == 3 and {r["id"] for r in runs} == set(ids)
    slow, second, *_ = sorted(runs, key=lambda r: r["ms"], reverse=True)
    assert slow["ms"] > second["ms"]
    first = history.locator("tbody tr").first
    expect(first).to_contain_text(slow["sql"])
    with page.expect_response(
        lambda r: "run_id=" + slow["id"] in r.url and r.request.method == "GET"
    ) as detail:
        first.get_by_role("button").click()
    profile = detail.value.json()["items"][0]["profile"]
    highest = max(profile["nodes"], key=lambda r: r["ms"])
    button(history, "Longest operations").click()
    expect(history.get_by_label("Rank operators by")).to_be_visible()
    top = history.get_by_role("button", name=re.compile(r"^#\d+ ")).first
    expect(top).to_contain_text(highest["name"])
    return {
        "slowest": ids.index(slow["id"]) + 1,
        "ms": slow["ms"],
        "operation": highest["name"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--orders", required=True, type=Path)
    parser.add_argument("--limit", type=int, default=12, choices=range(1, 13))
    args = parser.parse_args()
    output = args.output.resolve()
    assert (
        __debug__
        and not output.exists()
        and all(
            Path("/private/tmp") in d.parents for d in (Path.cwd(), Path.home(), output)
        )
    )
    with args.orders.open() as f:
        orders = [
            (int(r["id"]), r["region"], int(r["amount"])) for r in csv.DictReader(f)
        ]
    assert orders == [(1, "East", 12), (2, "West", 14), (3, "East", 5), (4, "West", 8)]
    people = {
        f"{p}{i + 1}": width
        for i, width in enumerate([1440, 1280, 1126, 1024, 1366, 1536])
        for p in ["sql", "guided"]
    }
    people = dict(list(people.items())[: args.limit])
    sql = "SELECT region, SUM(amount) AS total FROM orders GROUP BY region ORDER BY region"
    seed = (
        SEED.replace("ORDERS", repr(orders))
        .replace("PEOPLE", repr(list(people)))
        .replace("QUERY", repr(sql))
    )
    ids = {}
    records = []

    def check(page, cid, name, width, folder):
        page.set_viewport_size({"width": width, "height": 860})
        page.set_default_timeout(12000)
        initial = folder.name == "initial"
        if initial:
            page.goto(f"{ORIGIN}/?tab=query&conn={cid}")
            button(page, "New SQL query").click()
            ids[name] = [run(page, q)["run_id"] for q in PRACTICE]
        page.goto(f"{ORIGIN}/?tab=home&conn={cid}")
        expect(
            page.get_by_role("link", name="Catalog", exact=True).first
        ).to_be_visible()
        keyboard = name.startswith("sql")
        statement = (
            sql
            if keyboard
            else "SELECT region, sum(amount) AS total FROM orders GROUP BY region"
        )
        steps = []
        page.on(
            "requestfailed",
            lambda req: (
                steps.append(req.failure)
                if req.failure and "ABORTED" not in req.failure
                else None
            ),
        )
        for task, action in [
            ("find", lambda: find(page, not keyboard)),
            ("sql", lambda: query(page, statement, keyboard)),
            ("chart", lambda: chart(page)),
            ("profile", lambda: investigate(page, ids[name])),
        ]:
            steps.clear()
            before = time.monotonic()
            record = {"case": name, "width": width, "stage": folder.name, "task": task}
            try:
                record["result"] = action()
                record["elapsed"] = round(time.monotonic() - before, 3)
                assert record["elapsed"] < 300
                print("PASS", record, flush=True)
            except (BrowserError, AssertionError) as exc:
                record["elapsed"] = round(time.monotonic() - before, 3)
                record["failure"] = str(exc)[:420]
                print("FAIL", record, flush=True)
                print(page.locator("body").inner_text()[-580:], flush=True)
            record["transport_errors"] = list(steps)
            records.append(record)
            (output / "automated.json").write_text(json.dumps(records, indent=2))
            if "failure" in record or name.endswith("1"):
                page.screenshot(path=folder / f"{name}-{task}.png")
        page.goto("about:blank")

    verify_signed(output, __file__, seed, people, check)
    assert len(records) == 8 * len(people) and all(
        "result" in r and "failure" not in r for r in records
    )


if __name__ == "__main__":
    main()
