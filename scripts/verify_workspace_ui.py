"""Walk the full navigation on the isolated, full-access retail demo.

Use a fresh browser profile. Only visible controls are exercised. Screenshots
are optional because some settings pages show account information. The CSV
records navigation labels and outcomes, never page contents.
"""
import argparse
import csv
from pathlib import Path
import re
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright


def walkthrough(page, origin, report, screenshots=None):
    page.goto(origin + "/?tab=chat&conn=fixture")
    nav = page.locator("nav.aug-sidebar")
    nav.get_by_text("Settings", exact=True).wait_for(timeout=20000)
    pages = nav.locator(".aug-nav-label").all_inner_texts()
    assert len(pages) >= 30, "Use full navigation with all demo pages enabled."
    report.writerow(("Page", "View", "Result"))
    if screenshots:
        screenshots.mkdir(parents=True, exist_ok=True)
    index = 0

    def check(name, view):
        nonlocal index
        index += 1
        page.mouse.move(210, 60)
        # Let the lazy panels and their first paint settle before capturing.
        page.wait_for_timeout(650)
        expect(page.get_by_text("Application error", exact=False)).to_have_count(0)
        expect(nav).to_be_visible()
        assert page.locator("body").evaluate("b => b.scrollWidth <= innerWidth + 1"), name
        if screenshots:
            page.screenshot(path=screenshots / f"{index:03d}.png")
        report.writerow((name, " ".join(view.split()), "Opened"))
        print(index, name, " ".join(view.split()), flush=True)

    def open_page(name):
        nav.get_by_text(name, exact=True).first.click()
        page.wait_for_timeout(400)

    for name in pages:
        open_page(name)
        check(name, "Landing")
        tabs = page.locator("[role=tab]:visible")
        for pos in range(tabs.count()):
            tab = tabs.nth(pos)
            if tab.get_attribute("aria-selected") == "true":
                continue
            label = tab.inner_text()
            assert tab.is_enabled(), (name, label)
            tab.click()
            expect(tab).to_have_attribute("aria-selected", "true")
            check(name, label)
        if name == "Settings":
            page.get_by_role("tab", name="Integrations", exact=True).click()
            for title in ("Providers", "Slack bots", "MCP servers"):
                sub = page.get_by_role("tab", name=title, exact=True)
                sub.click()
                expect(sub).to_have_attribute("aria-selected", "true")
                check(name, "Integrations / " + title)

    for name, controls in {
        "Agent runs": ["Deep analyses", "Conversations", "Didn't finish"],
        "Security & Audit": ["Passed", "Flagged", "Blocked", "Activity", "Approvals", "Gate map", "Policies"],
        "Catalog": ["Favorites", "Recent"],
        "Decision log": ["Open", "Waiting", "Closed"],
        "SQL Editor": ["Saved"],
        "Ontology": ["Relationships", "Connection", "Relationships"],
        "Agent Ops": ["1h", "6h", "7d", "30d", "Tokens by model", "Failed or stopped", "Succeeded", "All"],
    }.items():
        open_page(name)
        if name == "Decision log":
            page.get_by_role("tab", name="Inquiries", exact=True).click()
        if name == "Agent Ops":
            page.get_by_role("tab", name="Overview", exact=True).click()
        for pos, label in enumerate(controls):
            option = page.locator("[data-slot=segmented]:visible").get_by_role(
                "radio", name=re.compile("^" + re.escape(label) + r"(?:\s|$)")
            )
            option.click(timeout=5500)
            expect(option).to_have_attribute("aria-checked", "true")
            title = "Connection / Relationships" if name == "Ontology" and pos == 2 else label
            check(name, title)

    for layer, title in (("hub", "Automation map"), ("departures", "Outbound deliveries"),
                         ("duties", "Weekly usage"), ("action-centre", "Actions"), ("developer", "Developer")):
        page.goto(origin + "/?tab=agentic-ops&conn=fixture&layer=" + layer)
        expect(page.get_by_role("tab", name=title, exact=True)).to_be_visible()
        check("Agent Ops", title)
    print(f"{len(pages)} pages and {index - len(pages)} additional views")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin")
    parser.add_argument("--chromium")
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--csv", type=Path, required=True)
    args = parser.parse_args()
    url = urlsplit(args.origin)
    if (url.hostname not in ("localhost", "127.0.0.1") or url.scheme != "http"
            or url.username is not None or url.path not in ("", "/") or url.query or url.fragment):
        parser.error("Use an isolated local HTTP origin.")
    with sync_playwright() as pw, args.csv.open("w", newline="", encoding="utf-8") as output:
        browser = pw.chromium.launch(executable_path=args.chromium)
        try:
            tab = browser.new_page(viewport={"width": 1366, "height": 820}, color_scheme="dark")
            walkthrough(tab, args.origin.rstrip("/"), csv.writer(output), args.screenshots)
        finally:
            browser.close()
