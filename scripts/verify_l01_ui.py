"""Repeatable UI checks for an isolated training workspace. Never calls the API."""

import argparse
import os
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


def exercise(page, out):
    page.set_default_timeout(16000)
    page.goto("http://127.0.0.1:3000/?tab=catalog", timeout=60000)

    def click(name):
        page.get_by_role("button", name=name, exact=True).click()

    def fill(name, value):
        page.get_by_label(name, exact=True).fill(value)

    def choose(name, value):
        page.get_by_role("combobox", name=name, exact=True).click()
        page.get_by_role("option", name=value, exact=True).click()

    def see(text):
        expect(page.get_by_text(text, exact=False).first).to_be_visible(timeout=8000)

    def shot(name):
        page.screenshot(path=out / (name + ".png"))
        print("Verified", name, flush=True)

    def create(name):
        if not page.get_by_label("Object name", exact=True).is_visible():
            click("New object")
        fill("Object name", name)
        click("Create object")
        see("Revision 1 · Created")

    def link(i=0, choice="Same object"):
        page.get_by_role("button", name="Review link", exact=True).nth(i).click()
        page.get_by_label("Link effective from").fill(
            (datetime.now() - timedelta(days=9)).strftime("%Y-%m-%dT09:00")
        )
        fill(
            "Review evidence",
            "Verified against the training account register"
            if choice == "Same object"
            else "Names alone do not establish identity",
        )
        click(choice)
        expect(page.get_by_label("Review evidence", exact=True)).to_have_count(0)

    see("Northwind")
    click("Business Fabric")
    expect(page.get_by_role("button", name="Reload", exact=True)).to_be_enabled(timeout=30000)
    tag = uuid4().hex[:5]
    both = []
    for conn, table, key, record, column, expected, alternative in [
        ("Northwind", "main.Customers", "CustomerID", "ALFKI", "Country", "Germany", "Austria"),
        ("theLook", "thelook.users", "id", "1", "country", "United States", "Canada"),
    ]:
        name = f"{conn} · {record} · {tag}"
        create(name)
        click("Connect field")
        choose("Connection", conn)
        choose("Table", table)
        choose("Record key", key)
        fill("Record ID", record)
        choose("Source field", column)
        fill("Business field", "Country")
        click("Grant read and verify")
        see("Country · " + expected)
        link()
        click("Review rule")
        fill("Country equals", expected)
        click("Save rule")
        see("Review required")
        click("Entity agents")
        fill("Agent name", conn+" market monitor")
        click("Assign agent")
        see("Revision 5 · Assigned")
        click("Record dissent")
        fill("Alternative explanation", "The registered country may differ from the delivery market.")
        fill("What would disprove it?", "Compare the latest delivery address with the registered country.")
        click("Save and test without this record")
        see("Simulated result without the record cited at #2 · Unverified")
        click("Approve review")
        see("Approved #7")
        shot("L07-"+conn+"-dissent")
        click("Review rule")
        fill("Country equals", alternative)
        click("Save rule")
        see("Conditions not met")
        choose("Evidence at", "#7 · Approved")
        click("Replay policies")
        panel = page.get_by_role("region", name="Policy replay")
        expect(panel).to_contain_text("Recorded · Approved #7")
        expect(panel).to_contain_text("Introduced later")
        expect(panel).to_contain_text("Review required")
        expect(panel).to_contain_text("Conditions not met")
        shot("L03-"+conn+"-policy-replay")
        click("Return to current")
        see("Revision 8 · Rule")
        click("Verify again")
        see("Revision 9 · Repeated")
        click("Entity agents")
        see("Read only · 0 runs")
        click("Close agents")
        link(0, "Separate")
        see("Revision 10 · Relationship")
        link()
        see("Revision 11 · Relationship")
        click("Entity agents")
        panel = page.get_by_role("region",name="Entity agents")
        expect(panel).to_contain_text("2 runs")
        expect(panel).to_contain_text("Check evidence")
        expect(panel).to_contain_text("Within expectation")
        expect(panel).not_to_contain_text(("theLook" if conn=="Northwind" else "Northwind")+" market monitor")
        shot("L01-"+conn+"-monitor")
        both.append((conn, name))
    for conn, name in reversed(both):
        if conn=="Northwind":
            choose("Business object","Customer · "+name)
        choose("Evidence at", "#7 · Approved")
        click("Workspace twin")
        panel = page.get_by_role("region",name="Workspace twin")
        fill("Find object",tag)
        expect(panel).to_contain_text("Approved #7")
        expect(panel).to_contain_text(conn+" market monitor")
        if conn=="Northwind":
            expect(panel).not_to_contain_text(both[1][1])
        else:
            expect(panel).to_contain_text(both[0][1])
        shot("L02-"+conn+"-twin")
        click("Return to current")
        click("Entity agents")
        click("Stop "+conn+" market monitor")
        see("Revision 12 · Unassigned")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
        )
        page = browser.new_context(viewport={"width": 1440, "height": 970}).new_page()
        try:
            exercise(page, args.out)
        except Exception:
            print(page.locator("body").inner_text()[-800:])
            page.screenshot(path=args.out / "twin-failure.png")
            raise
        finally:
            browser.close()
