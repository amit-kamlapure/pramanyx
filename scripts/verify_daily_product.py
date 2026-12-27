"""Signed Chrome, private daily product, disposable physical DuckDB and API restart."""
import sys
import tempfile
from pathlib import Path

import duckdb
from playwright.sync_api import expect
from verify_reader_scope import ORIGIN, verify_signed

SEED = """
from pramanyx.org.context import set_org_id
from pramanyx.agent.bootstrap import register_agent_plugins
from pramanyx.rbac.store import assign_role
from pramanyx.db.registry import add_connection
from pramanyx.workspace.store import ensure_default_workspace
register_agent_plugins()
set_org_id("default")
ensure_default_workspace()
assign_role("default","operator@example.invalid","analyst")
print(add_connection("Daily lab", "duckdb", DUCKFILE, meta={"schema_name":"main"}))
"""


def journey(page, cid, reader, path, out):
    def click(name):
        page.get_by_role("button", name=name, exact=True).click(timeout=20000)

    page.goto(f"{ORIGIN}/?tab=schedules&conn={cid}", timeout=48000)
    click("Pipelines")
    expect(page.get_by_label("Connection", exact=True)).to_contain_text("Daily lab")
    click("Daily revenue products")

    def capture():
        with page.expect_response(lambda r: r.url.endswith("/capture")) as response:
            click("Capture snapshot")
        assert response.value.ok, response.value.status
        expect(page.get_by_label("Source snapshot", exact=True)).to_contain_text(
            response.value.json()["raw_id"][:8]
        )

    def publish():
        click("Check and publish")

    def totals(revision, values):
        table = page.get_by_role("region", name="Published totals")
        expect(table).to_contain_text(f"Revision {revision}", timeout=16000)
        rows = table.get_by_role("row")
        expect(rows).to_have_count(5)
        for i, value in enumerate(values, 1):
            cells = rows.nth(i).get_by_role("cell")
            expect(cells.nth(0)).to_have_text(f"2026-12-0{i}")
            expect(cells.nth(1)).to_have_text(f"{value}.00")
        print("Verified", revision, values, flush=True)
        return [rows.nth(i).get_by_role("cell").last.get_attribute("title") for i in range(1, 5)]

    original = [10, 20, 30, 40]
    corrected = [11, 21, 31, 40]
    if out.name == "restart":
        before = totals(2, corrected)
        page.get_by_text("Revision 1 · rebuild", exact=False).first.click()
        click("Restore revision")
        click("Confirm restore")
        restored = totals(3, original)
        assert restored[-1] == before[-1] and all(a != b for a, b in zip(before[:3], restored[:3]))
        page.screenshot(path=out / "restored.png", full_page=True)
        return

    page.get_by_label("Product identifier", exact=True).fill("daily_revenue")
    page.get_by_label("Metric name", exact=True).fill("Order revenue")
    for label, option in (
        ("Fact table", "main.orders"), ("Unique row key", "id"), ("Day", "sale_day"),
        ("Revenue column", "amount"), ("Foreign key", "customer_id"),
        ("Dimension table", "main.customers"), ("Dimension key", "id"),
    ):
        page.get_by_label(label, exact=True).click()
        page.get_by_role("option", name=option, exact=True).click()
    capture()
    publish()
    versions = totals(1, original)
    assert len(set(versions)) == 4 and all(versions)

    for sql, reason in [
        ("INSERT INTO customers VALUES (1)", "duplicate dimension key"),
        ("DELETE FROM customers WHERE id=1; INSERT INTO customers VALUES (1); "
         "UPDATE orders SET customer_id=NULL WHERE id=2", "null foreign key"),
    ]:
        with duckdb.connect(path) as db:
            db.execute(sql)
        capture()
        publish()
        expect(page.get_by_role("status").filter(has_text="Publication held")).to_contain_text(reason)
        assert totals(1, original) == versions
        page.screenshot(path=out / (reason.replace(" ", "-") + ".png"), full_page=True)

    with duckdb.connect(path) as db:
        db.execute("ALTER TABLE orders RENAME TO offline_orders")
    publish()
    held = page.get_by_role("status").filter(has_text="Publication held")
    expect(held).to_contain_text("quality access · unavailable")
    assert totals(1, original) == versions
    held.screenshot(path=out / "unavailable.png")
    with duckdb.connect(path) as db:
        db.execute("ALTER TABLE offline_orders RENAME TO orders")
        db.execute("UPDATE orders SET amount=amount+1, customer_id=1 WHERE id<=3")
    capture()
    dates = page.get_by_label("Days to repair", exact=False)
    dates.fill("2026-12-01, 2026-12-02, 2026-12-03")
    click("Preview repair")
    preview = page.get_by_role("region", name="Repair review")
    expect(preview).to_contain_text("Rebuild 3 days and keep 1 unchanged.")
    expect(preview).to_contain_text("Alerts and deliveries are suppressed")
    preview.screenshot(path=out / "repair.png")
    click("Confirm repair")
    changed = totals(2, corrected)
    assert changed[-1] == versions[-1] and all(a != b for a, b in zip(changed[:3], versions[:3]))
    click("All schedules")
    page.get_by_role("link", name="Back to daily revenue products").click()
    assert totals(2, corrected) == changed


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="daily-source-") as directory:
        path = str(Path(directory) / "daily.duckdb")
        with duckdb.connect(path) as db:
            db.execute("CREATE TABLE orders(id integer, sale_day DATE, amount DECIMAL(10,2), customer_id integer)")
            db.execute("INSERT INTO orders SELECT i, DATE '2026-12-01' + i::int - 1, i*10, 1 FROM range(1,5) t(i)")
            db.execute("CREATE TABLE customers(id integer)")
            db.execute("INSERT INTO customers VALUES (1)")
        verify_signed(Path(sys.argv[1]), __file__, SEED.replace("DUCKFILE", repr(path)), {"Operator": path}, journey,
                      external_writer=True)
