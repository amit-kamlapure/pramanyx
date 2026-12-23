"""Verify default MCP access in a disposable, same-machine retail installation."""

import argparse
import os
import sys
from pathlib import Path
from uuid import uuid4

from playwright.sync_api import Page, expect, sync_playwright

FIXTURE = Path(__file__).resolve().parents[1] / "tests/unit/fixtures/mcp_fixture_server.py"


def check(page: Page, out: Path, port: int):
    name = f"Retail access test {uuid4().hex}"
    page.goto(f"http://127.0.0.1:{port}/?tab=integrations")
    tab = page.get_by_role("tab", name="MCP servers", exact=True)
    tab.click()
    page.get_by_role("button", name="Custom MCP", exact=True).click()
    page.get_by_label("Server name", exact=True).fill(name)
    page.get_by_text("Local process", exact=True).click()
    page.get_by_label("Command", exact=True).fill(sys.executable)
    page.get_by_label("Arguments", exact=True).fill(str(FIXTURE))
    row = page.locator('[data-testid^="mcp-server-"]').filter(has_text=name)

    def action(label):
        return row.get_by_role("button", name=label, exact=True)

    page.get_by_test_id("mcp-servers").get_by_role("button", name="Add", exact=True).click()
    try:
        expect(row).to_be_visible()
        action("Discover").click()
        expect(row).to_contain_text("3 tools · 1 callable here", timeout=30000)
        action("Details").click()
        expect(row.get_by_text("read_the_weather", exact=True)).to_be_visible()
        expect(action("Grant")).to_have_count(2)
        for tool in ("delete_everything", "unannotated_thing"):
            entry = row.get_by_text(tool, exact=True).locator("../..")
            expect(entry.get_by_role("button", name="Grant", exact=True)).to_be_visible()
        page.screenshot(path=out / "MCP-discovery.png")
        action("Manage").click()
        action("Turn off").click()
        expect(action("Turn on")).to_be_visible()
        page.reload()
        tab.click()
        action("Manage").click()
        expect(action("Turn on")).to_be_visible()
        page.screenshot(path=out / "MCP-disabled.png")
    finally:
        if row.count() == 1:
            if not action("Remove").is_visible():
                action("Manage").click()
            action("Remove").click()
            expect(row).to_have_count(0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--port", type=int, default=3230)
    parser.add_argument("--isolated-demo", action="store_true", required=True)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or not FIXTURE.is_file():
        parser.error("Requires a valid local port and the repository's MCP fixture")
    args.out.mkdir(exist_ok=True, parents=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"))
        try:
            check(browser.new_page(viewport={"width": 1480, "height": 1020}), args.out, args.port)
        finally:
            browser.close()
    print("Verified read-only discovery, two withheld tools and persistent disablement")
