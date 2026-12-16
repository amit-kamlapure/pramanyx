"""Browser-only regression check for the isolated retail demos.

Run against a local web server configured with the demo backend. Requires Playwright
with Chromium and existing scheduled receipts for both approved demo metrics.
The optional --assurance check attempts rejected metric edits. Use disposable demos only.
"""
import argparse
from pathlib import Path
from urllib.parse import urlencode, urlsplit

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


def verify_filters(page, screenshots):
    for name, metric, question, field, op, value, total in (
        ("Fixture DB (demo)", "Returned item count", "Returned item count above 50", "sale_price", ">", "50", "12"),
        ("Northwind Retail", "Northwind order freight", "Order freight for Canada", "ShipCountry", "=", "Canada", "2,198.09"),
    ):
        page.get_by_role("button", name="Metrics", exact=True).click()
        page.get_by_label("Connection", exact=True).click()
        page.get_by_role("option", name=name, exact=True).click()
        page.get_by_role("button", name="Find an answer").click()
        dialog = page.get_by_role("dialog")
        search = dialog.get_by_label("Your question")
        search.fill("unmatched123xyz")
        expect(dialog.get_by_text("No matching terms.", exact=False)).to_be_visible()
        search.fill(question)
        dialog.get_by_role("button", name=metric).filter(has_text="Approved metric").click()
        expect(page.get_by_role("button", name="Run saved metric only")).to_be_visible()
        page.get_by_label("Filter field", exact=True).click()
        page.get_by_role("option", name=field, exact=True).click()
        page.get_by_label("Condition", exact=True).click()
        page.get_by_role("option", name=op, exact=True).click()
        run = page.get_by_role("button", name="Run filtered metric")
        expect(run).to_be_disabled()
        entry = page.get_by_label("Filter value")
        inspect = page.get_by_role("button", name="Inspect receipt")
        if field == "ShipCountry":
            entry.fill("USA")
            run.click()
            expect(inspect).to_be_visible(timeout=30000)
        entry.fill(value)
        run.click()
        inspect.click(timeout=30000)
        evidence = page.locator("article:visible")
        expect(evidence.get_by_text(total, exact=True).first).to_be_visible()
        expect(evidence.get_by_text(f'Filter · {field} {op} "{value}"')).to_be_visible()
        expect(evidence.get_by_text("Same definition · different filters").first).to_be_visible()
        if screenshots:
            page.screenshot(path=screenshots / f"{field}-filter.png")
        evidence.get_by_role("button", name="Compare Schedule").click()
        if field == "ShipCountry":
            expect(dialog).to_contain_text("Snapshot A lacks shipcountry")
            expect(dialog.get_by_text("Reconciled change")).to_have_count(0)
            dialog.get_by_role("button", name="Change A").click()
            dialog.get_by_role("searchbox").fill("USA")
            dialog.get_by_role("button").filter(has_text='ShipCountry = "USA"').first.click()
            delta = "-11,573.2"
        else:
            delta = "-48"
        effect = dialog.get_by_role("row").filter(has_text="Reconciled change")
        expect(effect.get_by_role("cell").last).to_have_text(delta)
        expect(dialog.get_by_role("row").filter(has_text="Filters").first.get_by_role("cell").last).to_have_text(delta)
        dialog.get_by_text("How it adds up", exact=False).click()
        runs = dialog.get_by_role("table", name="Counterfactual replays")
        expect(runs.locator("tbody tr")).to_have_count(8)
        dialog.get_by_role("button", name="Swap A and B").click()
        expect(effect.get_by_role("cell").last).to_have_text(delta.replace("-", "+"))
        dialog.get_by_role("button", name="Close").click()
        evidence.get_by_role("button", name="Draft brief").click()
        with page.expect_download() as download:
            page.get_by_role("button", name="Download text").click()
        assert f'Filter · {field} {op} "{value}"' in download.value.path().read_text()
        page.get_by_role("button", name="Metrics", exact=True).click()
        entry.fill("")
        expect(inspect).to_have_count(0)
        print(f"{name} — verified question search, filtered receipt, brief and invalidation")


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


def verify_assurance(page, screenshots):
    """Requires two theLook and three Northwind protections in an isolated demo."""
    def button(text):
        return page.get_by_role("button", name=text, exact=True)

    button("Assurance").click()
    for connection, original, candidate, count, before, after in [
        ("Fixture DB (demo)", "COUNT(*)", "COUNT(DISTINCT user_id)", 2, "60", "10"),
        ("Northwind Retail", "SUM(Freight)", "SUM(Freight * 2)", 3, "64,942.69", "129,885.38"),
    ]:
        page.get_by_label("Connection", exact=True).click()
        page.get_by_role("option", name=connection, exact=True).click()
        measure = page.get_by_label("Measure", exact=True)
        expect(measure).to_have_value(original)
        button("Replay all").click()
        expect(page.get_by_text("Replay complete", exact=True)).to_be_visible()
        results = page.get_by_role("region", name="Replay results").filter(visible=True)
        expect(results).to_contain_text(f"Passed · {count} of {count}")
        expect(results).to_contain_text("Manual replay")
        expect(results.get_by_text(before, exact=True)).to_have_count(2)
        measure.fill(candidate)
        button("Preview impact").click()
        expect(results).to_contain_text(f"Blocked · {count} of {count}")
        expect(results.get_by_text(after, exact=True)).to_be_visible()
        # Submit the unsafe edit through the ordinary save path. Only run this
        # opt-in check on disposable data, after a verified blocking preview.
        button("Check and save").click()
        expect(page.get_by_role("alert").filter(has_text="Release blocked")).to_be_visible()
        expect(results).to_contain_text("Metric save")
        expect(results).to_contain_text(f"Blocked · {count} of {count}")
        if screenshots:
            page.screenshot(path=screenshots / f"blocked-{count}.png")
        button("Answers").click()
        button("Assurance").click()
        expect(measure).to_have_value(original)
        expect(results.get_by_text(after, exact=True)).to_be_visible()
        measure.fill("SUM(missing_column)")
        button("Preview impact").click()
        expect(results).to_contain_text(f"Blocked · {count} of {count}")
        expect(results.get_by_text(after, exact=True)).to_have_count(0)
        print(f"{connection} — replayed, blocked unsafe save, preserved approval and refused missing inputs")


def verify_mobile(page, screenshots):
    """Check the isolated Inventory area at phone width, then restore desktop."""
    desktop = page.viewport_size
    page.set_viewport_size({"width": 393, "height": 851})
    page.get_by_role("button", name="Areas", exact=True).click()
    atlas = page.get_by_test_id("area-map")
    bubble = atlas.locator('[data-testid^="atlas-bubble-"]').filter(has_text="Inventory")
    expect(bubble).to_be_in_viewport(ratio=1)
    if screenshots:
        page.screenshot(path=screenshots / "areas-mobile.png")
    bubble.click()
    expect(atlas.get_by_test_id("atlas-open-panel")).to_be_visible()
    atlas.locator("button:visible").filter(has_text="Map").first.click()
    expect(atlas.get_by_test_id("atlas-fan-centre")).to_be_in_viewport(ratio=1)
    atlas.locator("button:visible").filter(has_text="Relationships").first.click()
    expect(atlas.get_by_text("Product belongs to Supplier", exact=False)).to_be_visible(timeout=30000)
    expect(atlas.get_by_text("Supplier belongs to Product", exact=False)).to_have_count(0)
    if screenshots:
        page.screenshot(path=screenshots / "relationships-mobile.png")
    atlas.get_by_role("button", name="All areas").click()
    page.set_viewport_size(desktop)
    expect(atlas.get_by_label("The Areas at a glance")).to_be_visible()
    print("Inventory — verified mobile navigation and incoming relationship direction")


def verify_scope(page, url, screenshots, connection):
    """Use the refresh demo name to check both parts of the shared-prefix refusal."""
    page.goto(url.rstrip("/") + "/?" + urlencode({"tab": "chat", "conn": connection}))
    expect(page.get_by_text("Northwind Retail", exact=True).first).to_be_visible()
    question = page.get_by_label("Your question", exact=True)
    question.fill("Compare orders for Northwind Retail vs Northwind · Refresh demo.")
    question.press("Enter")
    refusal = page.get_by_text("Northwind · Refresh demo can't be reached from here.", exact=False)
    expect(refusal.first).to_be_visible()
    expect(page.get_by_text("Northwind and Northwind", exact=False)).to_have_count(0)
    if screenshots:
        page.screenshot(path=screenshots / "northwind-scope.png")
    print("Northwind — verified the distinct second source was refused")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("web_origin")
    parser.add_argument("--chromium")
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--assurance", action="store_true", help=verify_assurance.__doc__)
    parser.add_argument("--mobile", action="store_true", help=verify_mobile.__doc__)
    parser.add_argument("--refresh-demo", action="store_true", help=verify_refresh.__doc__)
    parser.add_argument("--northwind-id", help="Also ask about the separate refresh demo in Chat from this retail connection")
    args = parser.parse_args()
    parsed = urlsplit(args.web_origin)
    if parsed.hostname not in ("localhost", "127.0.0.1") or parsed.scheme != "http":
        parser.error("Use an isolated local demo.")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=args.chromium)
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 950})
            verify(page, args.web_origin, args.screenshots)
            verify_filters(page, args.screenshots)
            if args.assurance:
                verify_assurance(page, args.screenshots)
            if args.mobile:
                verify_mobile(page, args.screenshots)
            if args.refresh_demo:
                verify_refresh(page, args.screenshots)
                if args.northwind_id:
                    verify_scope(page, args.web_origin, args.screenshots, args.northwind_id)
        finally:
            browser.close()
