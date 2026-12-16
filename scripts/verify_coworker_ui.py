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
        page.get_by_role("button", name="Draft brief").click()
        page.get_by_label("Interpretation", exact=True).fill("Compare with schedule")
        page.get_by_label("Next step", exact=True).fill("Review filters")
        page.get_by_role("button", name="Present", exact=True).click()
        deck = page.get_by_role("dialog")
        expect(deck).to_contain_text(total)
        deck.get_by_role("button", name="Next", exact=True).click()
        expect(deck).to_contain_text("How it was measured")
        deck.get_by_role("button", name="Next", exact=True).click()
        expect(deck).to_contain_text("Schedule")
        deck.get_by_role("button", name="Edit brief").click()
        with page.expect_download() as download:
            page.get_by_role("button", name="Download text").click()
        content = download.value.path().read_text()
        for item in (total, "Compare with schedule", "Review filters", "Receipt ", "Plan ", "Schedule receipt "):
            assert item in content, item
        page.get_by_role("button", name="Close brief").click()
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
        print(f"{name} — verified receipt, brief, schedule comparison and stale preview guard")


def verify_refresh(page, screenshots):
    """Optional PostgreSQL demo with two saved snapshots spanning the freight refresh."""
    def choose(label, name):
        page.get_by_label(label, exact=True).first.click()
        page.get_by_role("option", name=name, exact=True).click()

    page.get_by_role("button", name="Impact", exact=True).click()
    choose("Connection", "Northwind · Refresh demo")
    choose("Source entity", "Order")
    choose("Saved paths", "Sum of freight · OrderDetail → Product → Category")
    page.get_by_role("button", name="Simulate impact").click()
    page.get_by_label("Compare against", exact=True).click(timeout=30000)
    page.get_by_role("option").last.click()
    page.get_by_role("button", name="Compare snapshots").click()
    expect(page.get_by_text("Source -830 · After joins -2,155")).to_be_visible(timeout=30000)
    if screenshots:
        page.screenshot(path=screenshots / "northwind-snapshots.png")
    page.get_by_role("button", name="Count each source once").click()
    expect(page.get_by_text("Source -830 · After joins -830")).to_be_visible()
    if screenshots:
        page.screenshot(path=screenshots / "northwind-deduplicated.png")
    print("Northwind — verified frozen comparison and order-level totals")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("web_origin")
    parser.add_argument("--chromium")
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--refresh-demo", action="store_true", help=verify_refresh.__doc__)
    args = parser.parse_args()
    parsed = urlsplit(args.web_origin)
    if parsed.hostname not in ("localhost", "127.0.0.1") or parsed.scheme != "http":
        parser.error("Use an isolated local demo.")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=args.chromium)
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 950})
            verify(page, args.web_origin, args.screenshots)
            if args.refresh_demo:
                verify_refresh(page, args.screenshots)
        finally:
            browser.close()
