"""Browser-only regression check for the isolated retail demos.

Run against a local web server configured with the demo backend. Requires Playwright
with Chromium and existing scheduled receipts for both approved demo metrics.
Only runs read queries and records answer receipts. Does not publish or dispatch.
"""
import argparse
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright


def verify(page, url, screenshots):
    page.goto(url.rstrip("/") + "/intelligence")
    page.get_by_role("button", name="Metrics", exact=True).click()
    for name, metric, total, slug in (
        ("Fixture DB (demo)", "Returned item count", "60", "thelook"),
        ("Northwind Retail", "Northwind order freight", "64,942.69", "northwind"),
    ):
        page.get_by_label("Connection", exact=True).click()
        page.get_by_role("option", name=name, exact=True).click()
        page.get_by_role("button", name=metric).first.click()
        page.get_by_role("button", name="Run verified answer").click()
        expect(page.get_by_text("Verified execution", exact=False)).to_be_visible(timeout=30000)
        page.get_by_role("button", name="Inspect receipt").click()
        evidence = page.locator("article:visible")
        expect(evidence.get_by_role("heading", name=metric, exact=True)).to_be_visible()
        expect(evidence.get_by_text("Matches approved version")).to_be_visible()
        expect(evidence.get_by_text(total, exact=True).first).to_be_visible()
        expect(evidence.get_by_text("Snapshot ", exact=False).first).to_be_visible()
        schedules = evidence.get_by_role("button", name="Compare Schedule")
        expect(schedules).to_be_visible()
        if screenshots:
            page.screenshot(path=screenshots / f"{slug}-receipt.png")
        schedules.click()
        dialog = page.get_by_role("dialog")
        expect(dialog.get_by_text("Total", exact=True).first).to_be_visible()
        expect(dialog.get_by_role("row").filter(has_text="Total").first.get_by_role("cell").last).to_have_text("0")
        dialog.get_by_role("button", name="Close").click()
        page.get_by_role("button", name="Review wording").click()
        page.get_by_label("Term", exact=True).fill(metric)
        page.get_by_label("Proposed", exact=True).fill(f"{metric} for review only.")
        submit = page.get_by_role("button", name="Save draft").or_(
            page.get_by_role("button", name="Submit suggestion"))
        expect(submit).to_be_disabled()
        page.get_by_role("button", name="Simulate impact").click()
        expect(page.get_by_text("Retrieval rank", exact=False)).to_be_visible()
        expect(submit).to_be_enabled()
        page.get_by_label("Proposed", exact=True).fill("Changed after preview")
        expect(submit).to_be_disabled()
        page.get_by_role("button", name="Metrics", exact=True).click()
        print(f"{name} — verified receipt, schedule comparison and stale preview guard")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("web_origin")
    parser.add_argument("--chromium")
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    parsed = urlsplit(args.web_origin)
    if parsed.hostname not in ("localhost", "127.0.0.1") or parsed.scheme != "http":
        parser.error("Use an isolated local demo.")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=args.chromium)
        try:
            verify(browser.new_page(viewport={"width": 1440, "height": 950}), args.web_origin, args.screenshots)
        finally:
            browser.close()
