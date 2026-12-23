"""Non-publishing Pages smoke test for a local workspace with existing pages."""
import argparse
import os
from pathlib import Path
from urllib.parse import urlencode

from playwright.sync_api import expect, sync_playwright


def verify(page, connection, out):
    page.goto("http://127.0.0.1:3000/?" + urlencode(dict(tab="documents", conn=connection)), timeout=60000)
    tree = page.get_by_role("complementary", name="Page tree")

    def click(name):
        page.get_by_role("button", name=name, exact=True).click()

    expect(tree).to_be_visible(timeout=30000)
    reader = page.get_by_role("article")
    items = tree.locator("div:not(:has(> button[aria-expanded])) > button[title]").filter(has_not_text="Draft")
    expect(items.first).to_be_visible()
    items.first.click()
    expect(reader.get_by_role("heading", level=1)).to_be_visible()
    click("Hide page tree")
    expect(tree).to_be_hidden()
    expect(reader).to_be_visible()
    page.screenshot(path=out / f"{connection}-reading.png", animations="disabled")
    click("Show page tree")
    expect(tree).to_be_visible()
    tree.get_by_role("button", name="New page", exact=True).click()
    body = page.get_by_label("Page body", exact=True)
    expect(body).to_be_visible()
    expect(body).to_have_text("")
    expect(page.get_by_role("button", name="Publish", exact=True)).to_be_disabled()
    expect(tree).to_be_hidden()
    expect(body.locator("[data-placeholder]:not([data-placeholder=''])")).to_have_count(0)
    page.screenshot(path=out / f"{connection}-empty.png", animations="disabled")
    click("Table")
    target = page.get_by_role("button", name="3 columns × 4 rows")
    target.hover()
    page.screenshot(path=out / f"{connection}-table.png", animations="disabled")
    target.click()
    expect(body.get_by_role("row")).to_have_count(4)
    expect(body.get_by_role("columnheader")).to_have_count(3)
    print("Verified blank page, table and reader", connection, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("connections", nargs="+")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"))
        for conn in args.connections:
            tab = browser.new_page(viewport={"width": 1440, "height": 900})
            try:
                verify(tab, conn, args.out)
            except Exception:
                tab.screenshot(path=args.out / "failure.png")
                raise
            finally:
                tab.close()
        browser.close()
