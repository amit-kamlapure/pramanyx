"""Repeatable UI checks for an isolated training workspace. Never calls the API."""

import argparse
import os
import re
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


def exercise(page, out, conversation=False):
    page.set_default_timeout(25000)
    page.goto("http://127.0.0.1:3000/?tab=catalog", timeout=60000)

    def click(name):
        page.get_by_role("button", name=name, exact=True).click()

    def fill(name, value):
        page.get_by_label(name, exact=True).fill(value)

    def choose(name, value):
        page.get_by_role("combobox", name=name, exact=True).click()
        page.get_by_role("option", name=value, exact=True).click()

    def see(text):
        expect(page.get_by_text(text, exact=False).first).to_be_visible(timeout=25000)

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
    if conversation:
        for conn, name, table, key, record, column, total in [
            (
                "Northwind",
                "Order freight",
                "main.Orders",
                "OrderID",
                "10248",
                "Freight",
                "64,942.69",
            ),
            (
                "theLook",
                "Returned items",
                "thelook.order_items",
                "id",
                "1",
                "status",
                "60",
            ),
        ]:
            create(name)
            click("Connect field")
            choose("Connection", conn)
            choose("Table", table)
            choose("Record key", key)
            fill("Record ID", record)
            choose("Source field", column)
            fill("Business field", column)
            click("Grant read and verify")
            see("Revision 2 · Observed")
            link()
            see("Only linked source")
            chat = page.context.new_page()
            chat.set_default_timeout(18000)
            chat.goto("http://127.0.0.1:3000/coworker", timeout=60000)
            box = chat.get_by_role("combobox", name="Connection", exact=True)
            expect(box).to_be_enabled()
            if box.inner_text().strip() != conn:
                box.click()
                chat.get_by_role("option", name=conn, exact=True).click()
            expect(box).to_have_text(conn)
            chat.get_by_label("Your question", exact=True).fill("Show " + name.lower())
            chat.get_by_role("button", name="Send", exact=True).click()
            try:
                # Governed shortcuts show a compact figure. The fallback narrator
                # states the same measurement in a full sentence.
                answer = re.compile(
                    rf"^(?:{re.escape(name)} (?:·|came to|was|is|totaled) {re.escape(total)}"
                    rf"|There (?:are|were) {re.escape(total)} {re.escape(name)})\.?$", re.I,
                )
                expect(chat.get_by_role("button", name="Stop", exact=True)).to_have_count(0, timeout=60000)
                expect(chat.get_by_text(answer).first).to_be_visible(timeout=20000)
                related = chat.get_by_role("button", name=name, exact=True).first
                expect(related).to_be_visible()
                chat.screenshot(path=out / (conn + "-context.png"))
                related.click()
                dialog = chat.get_by_role("dialog")
                expect(dialog.get_by_text(table, exact=False).first).to_be_visible()
                expect(dialog.get_by_role("button", name="Review link")).to_have_count(
                    0
                )
                chat.screenshot(path=out / (conn + "-evidence.png"))
                print("Verified", name, total, flush=True)
            except Exception:
                print(chat.locator("body").inner_text()[-1100:])
                chat.screenshot(path=out / "context-failed.png")
                raise
            finally:
                chat.close()
                click("Withdraw access")
                click("Confirm withdrawal")
                see("Review access withdrawn")
        return
    tag = uuid4().hex[:5]
    for conn, table, key, record, column, expected in [
        ("Northwind", "main.Customers", "CustomerID", "ALFKI", "Country", "Germany"),
        ("theLook", "thelook.users", "id", "1", "country", "United States"),
    ]:
        name = conn + " · " + record + " · " + tag
        create(name)
        click("Connect field")
        choose("Connection", conn)
        choose("Table", table)
        choose("Record key", key)
        fill("Record ID", record)
        choose("Source field", column)
        fill("Business field", "Country")
        see("No write access")
        click("Grant read and verify")
        see("Country · " + expected)
        link()
        click("Compare relationships")
        page.get_by_label("Effective at · local time").fill(
            (datetime.now() - timedelta(days=8)).strftime("%Y-%m-%dT12:00")
        )
        click("Compare links")
        see("No link recorded")
        see("Same object · #3")
        shot(conn + "-relationships")
        click("Close comparison")
        click("Review rule")
        fill("Country equals", expected)
        click("Save rule")
        see("Review required")
        inbox = page.context.new_page()
        inbox.set_default_timeout(18000)
        address = "http://127.0.0.1:3000/?tab=inbox&lane=decide"

        def open_review(number):
            inbox.goto(address, timeout=60000)
            inbox.get_by_role("link", name=name, exact=False).first.click()
            expect(
                inbox.get_by_text("Confirm the match · #" + str(number))
            ).to_be_visible()
            expect(inbox.get_by_test_id("needs-open")).to_contain_text(expected)

        open_review(4)
        click("Verify again")
        see("Repeated #2")
        inbox.get_by_role("button", name="Approve #4", exact=True).click()
        expect(inbox.get_by_text("This review changed.", exact=False)).to_be_visible()
        inbox.screenshot(path=out / (conn + "-stale.png"))
        open_review(5)
        inbox.get_by_label("Reason for rejection").fill("Check the customer register")
        inbox.screenshot(path=out / (conn + "-inbox.png"))
        inbox.get_by_role("button", name="Reject #5", exact=True).click()
        expect(inbox.get_by_text("Review rejected", exact=False).first).to_be_visible()
        click("Reload")
        see("Rejected #6")
        link(0, "Undo link")
        see("Unverified")
        link()
        see("Review required")
        open_review(8)
        inbox.get_by_role("button", name="Approve #8", exact=True).click()
        expect(inbox.get_by_text("Review approved", exact=False).first).to_be_visible()
        click("Reload")
        see("Approved #9")
        shot(conn + "-approved")
        link(0, "Separate")
        see("Approval expired")
        see("Unverified")
        inbox.goto(address)
        expect(inbox.get_by_test_id("needs-card-decide")).to_be_visible()
        expect(inbox.get_by_role("link", name=name)).to_have_count(0)
        inbox.close()
        shot(conn + "-corrected")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--conversation", action="store_true")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
        )
        page = browser.new_context(viewport={"width": 1440, "height": 970}).new_page()
        try:
            exercise(page, args.out, args.conversation)
        except Exception:
            print(page.locator("body").inner_text()[-800:])
            page.screenshot(path=args.out / "review-failure.png")
            raise
        finally:
            browser.close()
