"""Verify the local retail demos through the SQL editor in fresh Chromium contexts.

Run with Python and Playwright, optionally passing --chromium /path/to/chromium.
Use --fresh-runs 5 to repeat the first-click check on both connections before
the full walkthrough. --screenshots saves /private/tmp/pr74-sql-*.png.
Only read-only statements are entered. One missing column intentionally fails.
"""
import argparse
from dataclasses import dataclass
from pathlib import Path
import re
from urllib.parse import urlsplit

from playwright.sync_api import Page, expect, sync_playwright


@dataclass(frozen=True)
class Dataset:
    slug: str
    connection: str
    prefix: str
    table: str
    total_sql: str
    total: str
    rows: str


THELOOK = Dataset(
    "thelook", "Fixture DB (demo)", "thelook.order_ite", "thelook.order_items",
    "SELECT COUNT(*) AS total FROM thelook.order_items WHERE status = 'Returned'", "60", "600",
)
NORTHWIND = Dataset(
    "northwind", "Northwind Retail", "Ord", "Orders",
    "SELECT SUM(Freight) AS total FROM Orders", "64,942.69", "830",
)


class Editor:
    def __init__(self, page: Page, data: Dataset, screenshots: bool):
        self.page = page
        self.data = data
        self.screenshots = screenshots
        self.column = page.get_by_test_id("sql-editor-column")
        self.editor = self.column.locator(".cm-content:visible").first
        self.run = page.get_by_test_id("sql-run")
        self.press = page.keyboard.press
        self.count = f"SELECT COUNT(*) AS records FROM {data.table}"
        self.invalid = f"SELECT pr74_missing FROM {data.table}"

    def button(self, name):
        return self.page.get_by_role("button", name=name, exact=True)

    def shot(self, name):
        if self.screenshots:
            self.page.screenshot(path=Path("/private/tmp") / f"pr74-sql-{self.data.slug}-{name}.png")

    def write(self, text):
        self.editor.click()
        self.press("ControlOrMeta+a")
        self.page.keyboard.insert_text(text)

    def result(self, value):
        expect(self.page.get_by_test_id("results-status")).to_contain_text("Succeeded")
        row = self.column.locator('[data-index="0"]').filter(has=self.page.get_by_test_id("grid-rownum"))
        expect(row.get_by_text(value, exact=True)).to_be_visible()

    def fresh_completion(self, origin):
        self.page.goto(origin + "/?tab=query&conn=fixture", wait_until="domcontentloaded")
        if self.data != THELOOK:
            self.page.get_by_title("The connection the editor queries", exact=False).click()
            self.page.get_by_text(self.data.connection, exact=True).first.click()
        self.button("New SQL query").click()
        # Exercise a single immediate request. No warm-up, caret movement or second click.
        self.write("SELECT * FROM " + self.data.prefix)
        self.button("Complete SQL").click()
        menu = self.page.get_by_role("listbox", name="Completions")
        name = self.data.table.split(".")[-1]
        option = menu.get_by_role("option").filter(has_text=re.compile(f"^{re.escape(name)}$"))
        expect(option).to_be_visible()
        option.click()
        # CodeMirror quotes mixed-case identifiers in SQLite.
        table = f"`{self.data.table}`" if self.data == NORTHWIND else self.data.table
        expect(self.editor).to_have_text("SELECT * FROM " + table)
        expect(menu).not_to_be_visible()
        expect(self.page.get_by_test_id("sql-runs-on")).to_contain_text(self.data.connection)
        self.shot("completed")

    def check_diagnostics(self):
        self.write("SELECT * FROM")
        self.button("Open SQL diagnostics").click()
        message = self.page.get_by_text("Add a table or subquery after FROM.", exact=False)
        expect(message.first).to_be_visible()
        self.press("Escape")
        self.write(self.data.total_sql)
        expect(message).not_to_be_visible()

    def check_recovery(self):
        last = "SELECT 'a;b' AS sample; -- done"
        script = f"-- Check; totals\n{self.data.total_sql};\n/* another; */ {self.invalid};\n{last}"
        self.write(script)
        self.button("Run all 3").click()
        error = self.page.get_by_test_id("run-error")
        expect(error).to_contain_text("statement 2 of 3")
        expect(error).to_contain_text("pr74_missing")
        expect(self.column.get_by_text("1 skipped", exact=True)).to_be_visible()
        self.shot("error")
        self.button("1 · 1 row").click()
        self.result(self.data.total)
        self.shot("recovered")
        self.button("2 · Failed").click()
        self.button("Select SQL · Ln 3").click()
        expect(self.run).to_contain_text("Run selection")
        self.page.keyboard.insert_text(self.count)
        expect(self.column.get_by_text("SQL edited since run")).to_be_visible()
        expect(self.button("Quick fix")).not_to_be_visible()
        expect(self.editor.locator(".cm-line")).to_have_text(script.replace(self.invalid, self.count).splitlines())
        self.button("Run all 3").click()
        expect(self.button("3 · 1 row")).to_have_attribute("aria-pressed", "true")
        self.result("a;b")
        self.shot("batch")
        self.button("2 · 1 row").click()
        self.result(self.data.rows)
        self.button("1 · 1 row").click()
        self.result(self.data.total)

    def check_selection(self):
        self.write(f"{self.invalid};\n{self.data.total_sql};\n{self.count};")
        self.press("ControlOrMeta+a")
        self.press("ArrowLeft")
        self.press("ArrowDown")
        self.press("Shift+ArrowDown")
        self.press("Shift+End")
        expect(self.column.get_by_text("2 statements selected")).to_be_visible()
        expect(self.button("Explain plan")).to_be_disabled()
        # This preference belongs only to the disposable query tab.
        self.button("Run settings").click()
        toggle = self.button("Run all statements")
        toggle.click()
        expect(toggle).to_have_attribute("aria-pressed", "true")
        # Click the menu backdrop outside the popover.
        foot = self.page.get_by_test_id("sql-editor-foot").bounding_box()
        self.page.mouse.click(foot["x"] + foot["width"] - 8, foot["y"] + 5)
        expect(toggle).not_to_be_visible()
        expect(self.run).to_contain_text("Run selection")
        self.run.click()
        expect(self.button("2 · 1 row")).to_have_attribute("aria-pressed", "true")
        self.result(self.data.rows)
        expect(self.button("3 · 1 row")).not_to_be_visible()
        self.button("1 · 1 row").click()
        self.result(self.data.total)
        self.shot("selection")

        self.write(f"{self.invalid};\n{self.data.total_sql};")
        self.press("ControlOrMeta+Shift+Enter")
        expect(self.page.get_by_role("group", name="Statement results")).not_to_be_visible()
        self.result(self.data.total)
        self.button("Select SQL · Ln 2").click()
        self.button("Explain plan").click()
        plan = self.page.locator("summary").filter(has_text="Plan guide")
        expect(plan).to_contain_text("Scan")
        self.button("Select SQL · Ln 2").click()
        self.press("ControlOrMeta+Enter")
        expect(plan).not_to_be_visible()
        self.result(self.data.total)

        self.write(f"{self.data.total_sql};\n-- just a comment;")
        self.press("Shift+Home")
        expect(self.run).to_be_disabled()
        self.press("ControlOrMeta+Enter")
        expect(self.run).to_contain_text("No SQL selected")
        expect(self.column.get_by_text("SQL edited since run")).to_be_visible()

        self.write(f"{self.data.total_sql};\n{self.invalid};")
        self.press("ControlOrMeta+a")
        self.press("ArrowLeft")
        self.press("End")
        self.press("ControlOrMeta+Shift+Enter")
        expect(self.button("Select SQL · Ln 1")).to_be_visible()
        self.result(self.data.total)

    def check_tabs(self):
        self.write(f"{self.data.total_sql};\n{self.count};\n{self.invalid};")
        self.press("ControlOrMeta+Enter")
        self.button("New query").click()
        expect(self.page.get_by_test_id("sql-output-rest")).to_be_visible()
        self.write(self.count)
        self.press("ControlOrMeta+Enter")
        self.result(self.data.rows)
        tabs = self.page.get_by_role("tablist", name="Open queries").get_by_role("tab")
        tabs.first.click()
        expect(self.button("3 · Failed")).to_be_visible()
        self.button("1 · 1 row").click()
        self.result(self.data.total)
        tabs.nth(1).click()
        self.result(self.data.rows)
        expect(self.page.get_by_role("group", name="Statement results")).not_to_be_visible()

    def check_parameters(self):
        self.write("SELECT :first_value AS sample;\nSELECT :second_value AS sample;")
        for field, value in (("first_value", "apples"), ("second_value", "oranges")):
            self.page.get_by_role("textbox", name=field, exact=True).fill(value)
        self.button("Run all 2").click()
        self.result("oranges")
        self.button("1 · 1 row").click()
        self.result("apples")
        self.button("Execution").click()
        execution = self.page.get_by_test_id("results-execution")
        expect(execution).to_contain_text("first_value = apples")
        expect(execution).not_to_contain_text("second_value")
        self.shot("params")

    def check_cancel(self):
        self.write("\n".join(f"SELECT {i} AS n;" for i in range(12)))
        self.button("Run all 12").click()
        self.button("1 · 1 row").wait_for()
        self.page.get_by_test_id("sql-cancel").click()
        expect(self.page.get_by_test_id("run-error-message")).to_contain_text(
            re.compile(r"Cancelled after ([1-9]|1[01]) of 12 statements")
        )
        self.shot("cancel")
        self.button("1 · 1 row").click()
        self.result("0")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", default="http://localhost:3001")
    parser.add_argument("--chromium", help="Path to a Chromium executable")
    parser.add_argument("--fresh-runs", type=int, default=1, help="Fresh contexts per dataset")
    parser.add_argument("--screenshots", action="store_true")
    args = parser.parse_args()
    url = urlsplit(args.origin)
    if url.scheme != "http" or url.hostname not in {"localhost", "127.0.0.1", "::1"}:
        parser.error("Use a local demo origin.")
    if args.fresh_runs < 1:
        parser.error("--fresh-runs must be positive")
    expect.set_options(timeout=15000)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=args.chromium)
        try:
            for attempt in range(1, args.fresh_runs + 1):
                for data in (THELOOK, NORTHWIND):
                    context = browser.new_context(viewport={"width": 1440, "height": 950})
                    page = context.new_page()
                    page.set_default_timeout(20000)
                    ui = Editor(page, data, args.screenshots)
                    try:
                        ui.fresh_completion(args.origin.rstrip("/"))
                        print(data.slug, "fresh autocomplete", attempt, "passed", flush=True)
                        if attempt == args.fresh_runs:
                            ui.check_diagnostics()
                            ui.check_recovery()
                            ui.check_selection()
                            ui.check_tabs()
                            ui.check_parameters()
                            ui.check_cancel()
                            print(data.slug, "workflow passed", data.total, data.rows, flush=True)
                    except Exception:
                        ui.shot("failure")
                        raise
                    finally:
                        context.close()
        finally:
            browser.close()


if __name__ == "__main__":
    main()
