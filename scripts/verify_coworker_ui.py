"""Browser-only regression check for the isolated retail demos.

Run against a local web server configured with the demo backend. Requires Playwright
with Chromium and existing scheduled receipts for both approved demo metrics.
The optional --assurance check attempts rejected metric edits. Use disposable demos only.
"""
import argparse
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from playwright.sync_api import expect, sync_playwright


def verify(page, url, screenshots, parity=False):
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
        if parity:
            peers = evidence.get_by_role("region", name="Cross-surface comparison")
            for surface in ("Ask", "Data Canvas", "Schedule"):
                button = peers.get_by_role("button", name=f"Compare {surface}", exact=True)
                expect(button).to_be_visible()
                expect(button.locator("..")).to_contain_text("Same snapshot")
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
            ordered = dialog.get_by_role("region", name="Ordered replay")
            steps = ordered.locator("tbody tr")
            expect(steps).to_have_count(3)
            expect(steps.nth(1)).to_contain_text("Source data")
            expect(steps.nth(1).locator("td").last).to_have_text("0")
            expect(steps.nth(2).locator("td").last).to_have_text("-62,744.6")
            if screenshots:
                page.screenshot(path=screenshots / "northwind-ordered.png")
            size = page.viewport_size
            page.set_viewport_size({"width": 390, "height": 844})
            expect(steps.nth(2).locator("td").last).to_be_in_viewport(ratio=0.98)
            if screenshots:
                page.screenshot(path=screenshots / "northwind-ordered-mobile.png")
            page.set_viewport_size(size)
            dialog.get_by_role("button", name="Swap A and B").click()
            expect(steps.nth(1)).to_contain_text("Filters")
            expect(steps.nth(1).locator("td").last).to_have_text("+62,744.6")
            dialog.get_by_role("button", name="Swap A and B").click()
            expect(steps.nth(1)).to_contain_text("Source data")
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


def verify_routing(page, screenshots):
    """Check exact-name routing and explicit filter confirmation on both demos."""
    for name, question, proposal, total in (
        ("Fixture DB (demo)", "What is the returned item count where sale price is above 50?", "Use sale_price > 50", "12"),
        ("Northwind Retail", "Show Northwind order freight where ship country is Canada", "Use ShipCountry = Canada", "2,198.09"),
    ):
        page.get_by_role("button", name="Metrics", exact=True).click()
        page.get_by_label("Connection", exact=True).click()
        page.get_by_role("option", name=name, exact=True).click()
        page.get_by_role("button", name="Find an answer").click()
        dialog = page.get_by_role("dialog")
        search = dialog.get_by_label("Your question")
        search.fill(question.rstrip("?") + " and status is pending")
        review = dialog.get_by_role("button", name="Review matched metric")
        expect(review).to_have_count(0)
        search.fill(question)
        expect(review).to_be_visible()
        search.press("Enter")
        expect(page.get_by_role("button", name="Run saved metric only")).to_be_disabled()
        page.get_by_role("button", name=proposal, exact=True).click()
        expect(page.get_by_text("Requested filter applied")).to_be_visible()
        page.get_by_role("button", name="Run filtered metric").click()
        page.get_by_role("button", name="Inspect receipt").click(timeout=30000)
        expect(page.locator("article:visible").get_by_text(total, exact=True).first).to_be_visible()
        print(f"{name} — verified explicit filter confirmation and exact answer")


def verify_release_rule(page, url, screenshots):
    """Temporarily enforce the rule on the isolated Northwind analyst with stale evaluation data."""
    import re
    page.goto(url.rstrip("/") + "/?tab=agentic-ops&layer=agents")
    page.get_by_text("Northwind sales analyst", exact=True).first.click()
    quality = page.get_by_text("Quality", exact=True).first
    setup = page.get_by_text("Setup", exact=True).first
    quality.click()
    rule = page.get_by_role("region", name="Release check")
    expect(rule).to_contain_text("Advisory")
    rule.get_by_role("button", name="Require passing suite").click()
    try:
        expect(rule).to_contain_text("Release on hold")
        if screenshots:
            page.screenshot(path=screenshots / "agent-rule.png")
        setup.click()
        entry = page.get_by_placeholder(re.compile("Standing guidance"))
        original = entry.input_value()
        entry.fill(original + "\nReview figures before rounding.")
        page.get_by_role("button", name="Save changes", exact=True).first.click()
        expect(page.get_by_text("Agent release blocked", exact=False).first).to_be_visible()
        if screenshots:
            page.screenshot(path=screenshots / "agent-block.png")
        quality.click()
        expect(rule).to_contain_text("Release on hold")
        setup.click()
        expect(entry).to_have_value(original)
    finally:
        quality.click()
        rule.get_by_role("button", name="Make advisory").click()
        expect(rule).to_contain_text("Advisory")
    print("Northwind — unverified edit blocked, original instructions retained, advisory rule restored")


def verify_paths(page, screenshots):
    """Check suggested retail joins, expanding rows and source-level totals."""
    def choose(label, name):
        page.get_by_label(label, exact=True).first.click()
        page.get_by_role("option", name=name, exact=True).click()

    def press(name):
        page.get_by_role("button", name=name, exact=True).click(timeout=10000)

    press("Impact")
    for name, target, total, expanded, slug in (
        ("Fixture DB (demo)", "Product", "300", "600", "theLook"),
        ("Northwind Retail", "Category", "64,942.69", "207,306.1", "Northwind"),
    ):
        choose("Connection", name)
        choose("Source entity", "Order")
        if slug == "Northwind":
            choose("Impact measure", "Northwind order freight · approved v1")
        choose("Destination entity", target)
        finder = page.get_by_role("region", name="Find a join path")
        expect(finder).to_contain_text("One source row may match several rows.")
        expect(finder).not_to_contain_text("_at =")
        expect(finder).to_contain_text("order_id = order_id" if slug == "theLook" else "CategoryID = CategoryID")
        if screenshots:
            page.screenshot(path=screenshots / f"path-{slug}.png")
        finder.get_by_role("button", name="Use path").first.click()
        press("Simulate impact")
        expect(page.get_by_text(f"{total} → {expanded}", exact=True)).to_be_visible(timeout=30000)
        if screenshots:
            page.screenshot(path=screenshots / f"impact-{slug}.png")
        press("Count each source once")
        expect(page.get_by_text(f"{total} → {total}", exact=True)).to_be_visible()
        press("Remove from step 1")
        expect(page.get_by_role("table", name="Impact by relationship")).to_have_count(0)
        expect(page.get_by_role("button", name="Simulate impact")).to_be_disabled()
        print(f"{name} — verified relationship suggestion, repeated rows, deduplication and reset")
    press("Metrics")


def verify_sql(page, url, screenshots, northwind):
    """Exercise SQL completion, unfinished clauses, explain and run through the editor."""
    for conn, slug, prefix, table, sql, value in (
        ("fixture", "thelook", "thelook.order_ite", "order_items",
         "SELECT COUNT(*) AS total FROM thelook.order_items WHERE status = 'Returned'", "60"),
        (northwind, "northwind", "Ord", "Orders", "SELECT SUM(Freight) AS total FROM Orders", "64,942.69"),
    ):
        page.goto(url.rstrip("/") + "/?" + urlencode({"tab": "query", "conn": conn}))
        page.get_by_role("button", name="New SQL query", exact=True).click()
        editor = page.locator(".cm-content:visible").first

        def write(statement):
            editor.click()
            page.keyboard.press("ControlOrMeta+a")
            page.keyboard.insert_text(statement)

        write("SELECT * FROM " + prefix)
        page.get_by_role("button", name="Complete SQL", exact=True).click()
        expect(page.locator(".cm-tooltip-autocomplete:visible")).to_contain_text(table)
        page.keyboard.press("Escape")
        write("SELECT * FROM")
        page.get_by_role("button", name="Open SQL diagnostics").click()
        expect(page.get_by_text("Add a table or subquery after FROM.", exact=False).first).to_be_visible()
        if screenshots:
            page.screenshot(path=screenshots / (slug + "-lint.png"))
        page.keyboard.press("Escape")
        write(sql)
        expect(page.get_by_text("Add a table or subquery after FROM.", exact=False)).not_to_be_visible()
        page.get_by_role("button", name="Explain plan").click()
        guide = page.locator("summary").filter(has_text="Plan guide")
        expect(guide).to_contain_text("Scan")
        guide.click()
        if screenshots:
            page.screenshot(path=screenshots / (slug + "-plan.png"))
        editor.click()
        page.keyboard.press("ControlOrMeta+Enter")
        expect(guide).not_to_be_visible()
        expect(page.get_by_text(value, exact=True).first).to_be_visible(timeout=15000)
        if screenshots:
            page.screenshot(path=screenshots / (slug + "-sql.png"))
        print(slug, "— verified SQL suggestions, diagnostics, plan and total")


def verify_warehouses(page, url, screenshots):
    """Replay the saved order path on both retail warehouse connections."""
    page.goto(url.rstrip("/") + "/intelligence")
    page.get_by_role("button", name="Impact", exact=True).click()
    for slug in ("theLook", "Northwind"):
        page.get_by_label("Connection", exact=True).click()
        page.get_by_role("option", name="Retail warehouse · " + slug, exact=True).click()
        page.get_by_label("Source entity", exact=True).click()
        page.get_by_role("option", name="Order", exact=True).click()
        page.get_by_label("Saved paths", exact=True).click()
        page.get_by_role("option").nth(1).click()
        page.get_by_role("button", name="Simulate impact", exact=True).click()
        region = page.get_by_role("region", name="Warehouse snapshots")
        region.get_by_role("button", name="Replay vs live", exact=True).click()
        expect(region.get_by_text("Snapshot matches live", exact=True)).to_be_visible(timeout=15000)
        if screenshots:
            region.scroll_into_view_if_needed()
            page.screenshot(path=screenshots / (slug + "-warehouse.png"))
        print(slug, "— verified saved warehouse path against live data")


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


def verify_source_drawer(page, screenshots, slug):
    """One entry per result. Preserve both the metric and the data behind it."""
    trigger = page.get_by_test_id("answer-foot-source")
    expect(trigger).to_have_count(1)
    expect(trigger).to_have_text("1 source")
    links = page.get_by_test_id("answer-sources")
    expect(links).to_have_count(0)
    trigger.click()
    drawer = page.get_by_test_id("result-source")
    expect(drawer).to_be_in_viewport(ratio=0.98)
    expect(drawer.get_by_title("Copy SQL")).to_be_visible()
    expect(drawer.get_by_test_id("source-how")).to_be_visible()
    expect(drawer.get_by_test_id("answer-sources")).to_be_visible(timeout=15000)
    expect(links).to_have_count(1)
    if screenshots:
        page.screenshot(path=screenshots / (slug + "-source-detail.png"))
    targets = drawer.get_by_test_id("answer-source")
    expect(targets.first).to_be_visible()
    expect(targets).to_have_count(2)
    count = targets.count()
    expect(drawer.locator('[data-kind="metric"]')).to_have_count(1)
    expect(drawer.locator('[data-kind="object"]')).to_have_count(1)
    for i in range(count):
        kind = targets.nth(i).get_attribute("data-kind")
        targets.nth(i).click()
        detail = page.get_by_test_id("source-beside")
        expect(detail).to_be_visible()
        frame = detail.frame_locator("iframe")
        if kind == "metric":
            formula = frame.locator("main code.block").first
            expect(formula).to_contain_text("freight" if slug.startswith("northwind") else "eturn", timeout=15000)
        elif kind == "object":
            expect(frame.get_by_test_id("entity-overview")).to_be_visible(timeout=15000)
        if screenshots:
            page.screenshot(path=screenshots / f"{slug}-source-{kind}.png")
        page.get_by_test_id("source-beside-close").click()
        expect(targets).to_have_count(count)
    drawer.get_by_title("Close", exact=True).click()
    expect(drawer).to_have_count(0)
    expect(links).to_have_count(0)
    expect(trigger).to_be_visible()
    print(slug, "— single source entry,", count, "links and return to results", flush=True)


def verify_scope(page, url, screenshots, connection):
    """Use the refresh demo name to check both parts of the shared-prefix refusal."""
    page.goto(url.rstrip("/") + "/?" + urlencode({"tab": "chat", "conn": connection}))
    expect(page.get_by_text("Northwind Retail", exact=True).first).to_be_visible()
    question = page.get_by_label("Your question", exact=True)
    question.fill("Compare orders for Northwind Retail vs Northwind · Refresh demo.")
    question.press("Enter")
    refusal = page.get_by_text("Northwind · Refresh demo can't be reached from here.", exact=False)
    expect(refusal.first).to_be_visible()
    expect(refusal.first).to_have_css("font-size", "14px")
    expect(refusal.first).to_have_css("font-weight", "400")
    expect(page.get_by_text("Northwind and Northwind", exact=False)).to_have_count(0)
    if screenshots:
        page.screenshot(path=screenshots / "northwind-scope.png")
    question.fill("Show Northwind order freight")
    question.press("Enter")
    reply = page.get_by_role("heading", name="Northwind order freight · 64,942.69", exact=False).last
    expect(reply).to_be_visible(timeout=30000)
    expect(reply).to_have_css("font-size", "14px")
    expect(reply).to_have_css("font-weight", "400")
    if screenshots:
        page.screenshot(path=screenshots / "northwind-conversation.png")
    verify_source_drawer(page, screenshots, "northwind")
    desktop = page.viewport_size
    try:
        page.set_viewport_size({"width": 393, "height": 852})
        nav = page.get_by_role("button", name="Expand navigation", exact=True)
        expect(nav).to_be_visible()
        expect(page.locator(".aug-sidebar")).to_be_hidden()
        nav.click()
        expect(page.get_by_role("button", name="Focus navigation", exact=True)).to_be_visible()
        page.keyboard.press("Escape")
        expect(page.locator(".aug-sidebar")).to_be_hidden()
        expect(page.get_by_role("button", name="History", exact=True).first).to_be_in_viewport(ratio=0.99)
        for message in (refusal.first, reply):
            expect(message).to_have_css("font-size", "14px")
            expect(message).to_have_css("font-weight", "400")
            message.scroll_into_view_if_needed()
            expect(message).to_be_in_viewport(ratio=0.99)
        reply.hover()
        page.mouse.wheel(0, 900)
        expect(page.get_by_role("button", name="Jump to latest")).to_be_hidden()
        prompt = page.get_by_text("Show Northwind order freight", exact=True).first
        expect(prompt).to_be_in_viewport(ratio=0.99)
        assert prompt.bounding_box()["height"] < 75, "Short question wrapped across too many lines"
        expect(question).to_be_in_viewport(ratio=0.99)
        assert reply.bounding_box()["y"] + reply.bounding_box()["height"] < question.bounding_box()["y"]
        if screenshots:
            page.screenshot(path=screenshots / "northwind-chat-mobile.png")
        verify_source_drawer(page, screenshots, "northwind-mobile")
    finally:
        page.set_viewport_size(desktop)
    print("Northwind — verified source refusal, exact metric and both reply styles on desktop and mobile")


def verify_scoped_sources(page, url, screenshots):
    """The returned items link must resolve in the receipt's dataset."""
    page.goto(url.rstrip("/") + "/?tab=chat&conn=fixture")
    question = page.get_by_label("Your question", exact=True)
    question.fill("Show Returned item count")
    question.press("Enter")
    expect(page.get_by_role("heading", name="Returned item count · 60", exact=False).last).to_be_visible(timeout=25000)
    verify_source_drawer(page, screenshots, "thelook")
    desktop = page.viewport_size
    try:
        page.set_viewport_size({"width": 393, "height": 852})
        verify_source_drawer(page, screenshots, "thelook-mobile")
    finally:
        page.set_viewport_size(desktop)


def verify_rehearsal(page, url, screenshots, northwind):
    """Exercise the schedule worker rehearsal without scheduling or delivering anything."""
    for conn, label, slug in (
        ("fixture", "theLook · Returned items", "thelook"),
        (northwind, "Northwind · Order freight", "northwind"),
    ):
        page.goto(url.rstrip("/") + "/?" + urlencode({"tab": "agentic-ops", "layer": "automations", "conn": conn}))
        page.get_by_role("button", name="Actions for " + label, exact=True).click()
        page.get_by_role("menuitem", name="Check reliability").click()
        report = page.get_by_role("region", name="Reliability rehearsal")
        for result in ("2 attempts", "Held after one attempt", "Stopped immediately", "Second run blocked",
                       "Lock reacquired", "Restart held duplicate", "429 → 204 · one delivery · disconnect held"):
            expect(report).to_contain_text("Pass · " + result, timeout=22000)
        if screenshots:
            report.scroll_into_view_if_needed()
            page.screenshot(path=screenshots / (slug + "-rehearsal.png"))
        print(label, "— checked retry, uncertain and permanent failure, exclusion and reacquisition")


def verify_agent_scope(page, url, screenshots, northwind):
    """An explicit exclusion applies inside the demo persona only."""
    page.goto(url.rstrip("/") + "/?" + urlencode({"tab": "agentic-ops", "layer": "agents", "conn": northwind}))
    page.get_by_text("Northwind sales analyst", exact=True).first.click()
    page.get_by_role("button", name="Chat", exact=True).click()
    expect(page.get_by_text("Talking to Northwind sales analyst", exact=True)).to_be_visible()
    question = page.get_by_label("Your question", exact=True)
    question.fill("Show Northwind order freight")
    question.press("Enter")
    refusal = page.get_by_role("heading", name="Northwind sales analyst excludes this measure.", exact=False)
    expect(refusal).to_be_visible()
    expect(refusal).to_have_css("font-weight", "400")
    expect(page.get_by_text("64,942.69", exact=False)).to_have_count(0)
    page.get_by_role("button", name="Stop talking to this agent").click()
    question.fill("Show Northwind order freight")
    question.press("Enter")
    expect(page.get_by_role("heading", name="Northwind order freight · 64,942.69", exact=False)).to_be_visible()
    if screenshots:
        page.screenshot(path=screenshots / "agent-scope.png")
    print("Northwind — verified agent refusal and unscoped approved answer")


def verify_composer(page, url, screenshots):
    """Use the app switcher and Coworker's real composer on the isolated retail demos."""
    page.goto(url.rstrip("/") + "/?tab=chat&conn=fixture")
    page.get_by_role("button", name="Switch to", exact=True).click()
    page.get_by_role("menuitem", name="Coworker Your own: ask, and have it worked through.").click()
    box = page.get_by_role("textbox", name="Ask anything about your data", exact=False)
    expect(box).to_be_visible(timeout=20000)
    expect(page.get_by_role("button", name="Intelligence", exact=True)).to_have_count(0)
    frame = page.frame_locator('iframe[title="Approved answer"]')
    pane = page.frame_locator('iframe[title="Answer evidence"]')

    def button(root, label):
        return root.get_by_role("button", name=label, exact=True)

    def check(q):
        box.fill(q)
        button(page, "Check approved metric").click()

    def capture(name):
        if screenshots:
            page.screenshot(path=screenshots / (name + ".png"))

    for dataset, title, total, field, filtered, entity, join, slug in (
        ("Fixture DB (demo)", "Returned item count", "60", "sale_price > 50", "12",
         "OrderItem", "Product · product_id = id", "thelook"),
        ("Northwind Retail", "Northwind order freight", "64,942.69", "ShipCountry = Canada", "2,198.09",
         "Order", "OrderDetail · OrderID = OrderID", "northwind"),
    ):
        workspace = button(page, "Choose workspace")
        if dataset not in workspace.inner_text():
            workspace.click()
            page.get_by_role("menuitem", name="Default · " + dataset, exact=True).click()
        expect(workspace).to_contain_text(dataset)
        expect(page.locator('iframe[title="Answer evidence"]')).to_have_count(0)
        check("Show " + title)
        button(frame, "Run verified answer").click()
        expect(frame.get_by_text(total, exact=True)).to_be_visible()
        button(frame, "Inspect answer").click()
        expect(pane.get_by_text("Matches approved version")).to_be_visible(timeout=15000)
        expect(pane.get_by_text("Answer history", exact=True)).to_have_count(0)
        expect(pane.get_by_role("navigation", name="Intelligence")).to_have_count(0)
        expect(pane.get_by_role("heading", name=title, exact=True)).to_be_visible()
        capture(slug + "-coworker")
        button(pane, "Review wording").click()
        expect(pane.get_by_role("textbox", name="Term", exact=True)).to_have_value(title)
        expect(pane.get_by_text("Knowledge review", exact=True)).to_have_count(0)
        button(pane, "Back to answer").click()
        button(pane, "Simulate joins").click()
        expect(pane.get_by_role("combobox", name="Source entity")).to_contain_text(entity)
        expect(pane.get_by_role("combobox", name="Impact measure")).to_contain_text(title + " · approved")
        pane.get_by_role("combobox", name="Next relationship").click()
        pane.get_by_role("option", name=join, exact=True).click()
        button(pane, "Simulate impact").click()
        after = "207,306.1" if slug == "northwind" else total
        expect(pane.get_by_text(total + " → " + after, exact=True)).to_be_visible()
        capture(slug + "-coworker-impact")
        if slug == "northwind":
            button(pane, "Count each source once").click()
            expect(pane.get_by_text(total + " → " + total, exact=True)).to_be_visible()
            capture(slug + "-coworker-once")
        button(pane, "Back to answer").click()
        button(pane, "Ask Coworker").click()
        expect(box).to_contain_text("Follow up on")
        button(page, "Close").click()
        check("Show " + title + " where " + field)
        expect(button(frame, "Run verified answer")).to_have_count(0)
        button(frame, "Use " + field).click()
        button(frame, "Run verified answer").click()
        expect(frame.get_by_text(filtered, exact=True)).to_be_visible()
        capture(slug + "-coworker-filter")
        follow = frame.get_by_role("textbox", name="Follow up on this metric")
        follow.fill("And region is West and status is pending?")
        expect(frame.get_by_text("No query ran.", exact=False)).to_be_visible()
        expect(frame.get_by_role("button", name="Run ")).to_have_count(0)
        follow.fill("What about all rows?")
        button(frame, "Run all rows").click()
        expect(frame.get_by_text(total, exact=True)).to_be_visible()
        expect(button(frame, "Previous · " + filtered)).to_be_visible()
        if slug == "thelook":
            expect(frame.get_by_text("Definition 0 · Filters 48 · Data 0")).to_be_visible()
        else:
            expect(frame.get_by_text("Ordered replay · Filters 62,744.6 → Data 0", exact=False)).to_be_visible()
        capture(slug + "-offline-follow")
        follow.fill("What about " + field + "?")
        button(frame, "Run " + field).click()
        expect(frame.get_by_text(filtered, exact=True)).to_be_visible()
        expect(button(frame, "Previous · " + total)).to_be_visible()
        follow.fill("And USA?" if slug == "northwind" else "And 75?")
        button(frame, "Run ShipCountry = USA" if slug == "northwind" else "Run sale_price > 75").click()
        expect(button(frame, "Previous · " + filtered)).to_be_visible()
        expect(frame.get_by_text("Change ", exact=False).first).to_be_visible()
        expect(frame.get_by_text(field, exact=True)).to_be_visible()
        if slug == "northwind":
            expect(frame.get_by_text("13,771.29", exact=True)).to_be_visible()
            expect(frame.get_by_text("Definition 0 · Filters 11,573.2 · Data 0")).to_be_visible()
        capture(slug + "-offline-change")
        check("Show " + title + " where " + field + " and region is West")
        expect(frame.get_by_text("No exact match.", exact=False)).to_be_visible()
        expect(button(frame, "Run verified answer")).to_have_count(0)
        expect(frame.get_by_text(filtered, exact=True)).to_have_count(0)
        box.fill("")
        print(dataset, "— verified Coworker draft, evidence, impact, follow-up, filter and refusal")


def verify_saved_chats(page, url, screenshots, names):
    """Reopen saved Canada→all freight and above-50→all returned-item chats without calling a provider."""
    import re

    page.goto(url.rstrip("/") + "/?tab=chat&conn=fixture")
    page.get_by_role("button", name="Switch to", exact=True).click()
    page.get_by_role("menuitem", name="Coworker Your own: ask, and have it worked through.").click()
    for title, slug, earlier, latest, field, proof in (
        (names[0], "northwind", "2,198.09", "64,942.69", "ShipCountry", "Cause unverified."),
        (names[1], "thelook", "12", "60", "sale_price", "Snapshot replay · Definition 0 · Filters 48 · Data 0"),
    ):
        page.get_by_role("treeitem", name=re.compile("^" + re.escape(title) + r"(?:\s|$)")).click(timeout=15000)
        comparison = page.locator("[data-verified-comparison]")
        expect(comparison).to_be_visible(timeout=12000)
        if slug == "thelook":
            comparison.locator("summary").click()
        expect(comparison.get_by_text(proof, exact=False)).to_be_visible(timeout=12000)
        for side, value in (("earlier", earlier), ("latest", latest)):
            expect(comparison.get_by_role("button", name="Inspect " + side + " answer")).to_contain_text(value)
        expect(comparison).to_contain_text("+48" if slug == "thelook" else "+62,744.6")
        close = page.locator('[data-chat-flow-kind="assistant-step"]:has(+ [data-chat-flow-kind="turn-tail"] '
                             '[data-verified-comparison])')
        expect(close).not_to_be_visible()
        pane = page.frame_locator('iframe[title="Answer evidence"]:visible')
        for side, amount in (("latest", latest), ("earlier", earlier)):
            comparison.get_by_role("button", name="Inspect " + side + " answer").click()
            expect(pane.get_by_text(amount, exact=True).first).to_be_visible(timeout=12000)
            expect(pane.get_by_text("Matches approved version")).to_be_visible()
            condition = pane.get_by_text("Filter · " + field, exact=False)
            if side == "earlier":
                expect(condition).to_be_visible()
            else:
                expect(condition).to_have_count(0)
        if screenshots:
            page.screenshot(path=screenshots / (slug + "-live-chat.png"))
        pane.get_by_role("button", name="Ask Coworker", exact=True).click()
        composer = page.get_by_role("textbox", name="Ask a follow-up", exact=False)
        expect(composer).to_contain_text(field)
        composer.fill("")
        print(slug, "— verified saved comparison, both receipts and scoped draft")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("web_origin")
    parser.add_argument("--chromium")
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--saved-chats", nargs=2, metavar=("NORTHWIND", "THELOOK"), help=verify_saved_chats.__doc__)
    parser.add_argument("--composer", action="store_true", help=verify_composer.__doc__)
    parser.add_argument("--parity", action="store_true", help="Requires matching Ask, Canvas and schedule receipts")
    parser.add_argument("--assurance", action="store_true", help=verify_assurance.__doc__)
    parser.add_argument("--release-demo", action="store_true", help=verify_release_rule.__doc__)
    parser.add_argument("--mobile", action="store_true", help=verify_mobile.__doc__)
    parser.add_argument("--refresh-demo", action="store_true", help=verify_refresh.__doc__)
    parser.add_argument("--sql", action="store_true", help=verify_sql.__doc__)
    parser.add_argument("--warehouses", action="store_true", help=verify_warehouses.__doc__)
    parser.add_argument("--northwind-id", help="Also ask about the separate refresh demo in Chat from this retail connection")
    args = parser.parse_args()
    if args.sql and not args.northwind_id:
        parser.error("--sql requires --northwind-id")
    parsed = urlsplit(args.web_origin)
    if parsed.hostname not in ("localhost", "127.0.0.1") or parsed.scheme != "http":
        parser.error("Use an isolated local demo.")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=args.chromium)
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 950})
            if args.sql:
                verify_sql(page, args.web_origin, args.screenshots, args.northwind_id)
            if args.warehouses:
                verify_warehouses(page, args.web_origin, args.screenshots)
            verify(page, args.web_origin, args.screenshots, args.parity)
            verify_paths(page, args.screenshots)
            verify_filters(page, args.screenshots)
            verify_routing(page, args.screenshots)
            if args.assurance:
                verify_assurance(page, args.screenshots)
            if args.mobile:
                verify_mobile(page, args.screenshots)
            if args.refresh_demo:
                verify_refresh(page, args.screenshots)
                verify_scoped_sources(page, args.web_origin, args.screenshots)
                if args.northwind_id:
                    verify_scope(page, args.web_origin, args.screenshots, args.northwind_id)
            if args.release_demo:
                verify_release_rule(page, args.web_origin, args.screenshots)
            if args.composer:
                if args.northwind_id:
                    verify_agent_scope(page, args.web_origin, args.screenshots, args.northwind_id)
                    verify_rehearsal(page, args.web_origin, args.screenshots, args.northwind_id)
                verify_composer(page, args.web_origin, args.screenshots)
            if args.saved_chats:
                verify_saved_chats(page, args.web_origin, args.screenshots, args.saved_chats)
        finally:
            browser.close()
