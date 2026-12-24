"""Repeatable UI checks for an isolated training workspace. Never calls the API."""

import argparse
import os
from pathlib import Path
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


def exercise(page, out, *, background=False):
    page.set_default_timeout(20000)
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
        fill(
            "Review evidence",
            "Verified against the training account register"
            if choice == "Same object"
            else "Names alone do not establish identity",
        )
        click(choice)
        expect(page.get_by_label("Review evidence", exact=True)).to_have_count(0)

    def report(name, record, field, value, event, version="1", remap=False):
        click("Report event")
        for k, v in zip(
            [
                "Source",
                "Record ID",
                "Business field",
                "Reported value",
                "Event ID",
                "Schema version",
            ],
            [name, record, field, value, event, version],
        ):
            fill(k, v)
        fill("Effective time (optional)", "2026-12-01T09:00:00Z")
        if remap:
            click("Confirm changed mapping")
        click("Record event")
        expect(page.get_by_label("Reported value", exact=True)).to_have_count(0)

    see("Northwind")
    click("Business Fabric")
    expect(page.get_by_role("button", name="Reload", exact=True)).to_be_enabled(timeout=30000)
    tag = uuid4().hex[:5]
    for conn, table, key, record, column, expected in [
        ("Northwind", "main.Customers", "CustomerID", "ALFKI", "Country", "Germany"),
        ("theLook", "thelook.users", "id", "1", "country", "United States"),
    ]:
        create(conn + " · " + record + " · " + tag)
        click("Connect field")
        choose("Connection", conn)
        choose("Table", table)
        choose("Record key", key)
        fill("Record ID", record)
        choose("Source field", column)
        fill("Business field", "Country")
        see("No write access")
        if conn == "Northwind":
            shot("contract")
        click("Grant read and verify")
        see("Country · " + expected)
        link()
        if background:
            click("Start background refresh")
            see("Background refresh on")
            try:
                # Leave the view before the next tick. Reopening must read a durable receipt.
                page.reload()
                click("Business Fabric")
                choose("Business object", "Customer · " + conn + " · " + record + " · " + tag)
                receipt = page.get_by_role("status").filter(has_text="Background refresh on")
                expect(receipt).to_contain_text("Last verified", timeout=45000)
                expect(receipt).to_contain_text("Unchanged checks 2", timeout=50000)
                see("Country · " + expected)
                receipt.scroll_into_view_if_needed()
                shot(conn + "-background")
            finally:
                stop = page.get_by_role("button", name="Stop background refresh", exact=True)
                if stop.is_visible():
                    stop.click()
                    see("Background refresh off")
                    shot(conn + "-stopped")
            continue
        click("Verify again")
        see("Repeated #2")
        click("Reload")
        see("Only linked source")
        if conn == "Northwind":
            click("Listen")
            expect(
                page.get_by_text("Revision 5 · Repeated #2", exact=False)
            ).to_be_visible(timeout=40000)
            click("Stop listening · 30s")
            page.reload()
            click("Business Fabric")
            choose(
                "Business object", "Customer · " + conn + " · " + record + " · " + tag
            )
            see("Revision 5 · Repeated #2")
        shot(conn)
    if background:
        return
    create("Acme · Renewal · " + tag)
    report("CRM", "ACC-123", "Renewal", "Postponed", "crm-1")
    link()
    report("Billing", "cus_789", "Payment", "Failed", "pay-1")
    link(1)
    report("Support", "ORG-456", "Renewal", "On time", "case-1")
    link(2)
    see("Conflicting sources")
    choose("Authority for Renewal", "Reported · CRM · ACC-123")
    see("Designated source")
    shot("authority")
    link(2, "Undo link")
    link(2, "Separate")
    click("Review rule")
    fill("Renewal equals", "Postponed")
    fill("Payment equals", "Failed")
    click("Save rule")
    see("Review required")
    click("Approve review")
    see("Approved #12")
    report("Billing", "cus_789", "Payment", "Failed", "pay-1")
    see("Repeated #4")
    see("Approved #12")
    shot("original")
    report("Billing", "cus_789", "Payment", "Retracted", "pay-2", "2")
    see("Payment held")
    see("Approval expired")
    shot("held")
    report("Billing", "cus_789", "Payment", "Retracted", "pay-2", "2", True)
    see("Conditions not met")
    shot("corrected")
    choose("Evidence at", "#12 · Approved")
    see("Approved #12")
    shot("historical")
    click("Return to current")
    see("Conditions not met")

    print("Tag", tag, flush=True)
    inspect(page, out, tag)


def inspect(page, out, tag):
    base = "http://127.0.0.1:3000/"

    def review(origin):
        box = page.locator('textarea[aria-label="Your question"]:visible').first
        expect(box).to_be_enabled(timeout=20000)
        box.fill("/review")
        page.get_by_test_id("composer-offer").filter(has_text="/review").first.click()
        dialog = page.get_by_role("dialog").filter(has_text="Review evidence")
        expect(dialog).to_be_visible()
        for name, value in [
            ("Northwind · ALFKI", "Germany"),
            ("theLook · 1", "United States"),
        ]:
            dialog.get_by_role("combobox", name="Business object").click()
            page.get_by_role(
                "option", name="Customer · " + name + " · " + tag, exact=True
            ).click()
            expect(
                dialog.get_by_text("Country · " + value, exact=False).first
            ).to_be_visible()
            expect(dialog.get_by_role("button", name="Review link")).to_have_count(0)
        dialog.get_by_role("combobox", name="Business object").click()
        page.get_by_role(
            "option", name="Customer · Acme · Renewal · " + tag, exact=True
        ).click()
        expect(dialog.get_by_text("Conditions not met")).to_be_visible()
        dialog.get_by_role("combobox", name="Evidence at").click()
        page.get_by_role("option", name="#12 · Approved", exact=True).click()
        expect(dialog.get_by_text("Approved #12", exact=False)).to_be_visible()
        page.screenshot(path=out / (origin + ".png"))
        dialog.get_by_role("button", name="Close", exact=True).click()
        expect(box).to_have_value("")
        print("Verified", origin, flush=True)

    page.goto(base + "coworker", timeout=60000)
    review("Coworker")
    page.goto(base + "?tab=catalog", timeout=60000)
    page.get_by_test_id("ask-panel-toggle").click()
    review("Ask")
    page.get_by_test_id("ask-panel-toggle").click()
    page.get_by_role("link", name="Data Canvas", exact=True).click()
    page.get_by_text("Year One • Returned items control", exact=True).first.click()
    review("Canvas")
    page.goto(base + "?tab=catalog", timeout=60000)
    page.get_by_role("button", name="Business Fabric").click()
    page.get_by_role("button", name="New object", exact=True).click()
    name = "Withdrawn · " + uuid4().hex[:10]
    page.get_by_label("Object name", exact=True).fill(name)
    page.get_by_role("button", name="Create object").click()
    expect(page.get_by_text("Revision 1 · Created", exact=False)).to_be_visible()
    page.get_by_role("button", name="Report event").click()
    for label, value in [
        ("Source", "Billing"),
        ("Record ID", "payer-" + tag),
        ("Business field", "Invoice"),
        ("Reported value", "Internal-" + tag),
        ("Event ID", "invoice-1"),
    ]:
        page.get_by_label(label, exact=True).fill(value)
    page.get_by_role("button", name="Record event").click()
    page.get_by_role("button", name="Review link").click()
    page.get_by_label("Review evidence", exact=True).fill(
        "Billing contract names a separate payer."
    )
    page.get_by_role("button", name="Related payer").click()
    expect(page.get_by_text("Related payer", exact=True).first).to_be_visible()
    expect(page.get_by_text("Resolved fields", exact=True)).to_have_count(0)
    page.screenshot(path=out / "payer.png")
    reader = page.context.new_page()
    reader.goto(base + "?tab=catalog", timeout=60000)
    reader.get_by_role("button", name="Business Fabric").click()
    expect(reader.get_by_text("Internal-" + tag, exact=False).first).to_be_visible()
    page.get_by_role("button", name="Withdraw access").click()
    page.get_by_role("button", name="Confirm withdrawal").click()
    expect(
        page.get_by_text("Review access withdrawn", exact=False).first
    ).to_be_visible()
    expect(
        reader.get_by_text("Review access was withdrawn.", exact=True)
    ).to_be_visible()
    expect(reader.get_by_text("Internal-" + tag, exact=False)).to_have_count(0)
    reader.screenshot(path=out / "withdrawn.png")
    reader.close()
    page.get_by_role("button", name="Reload", exact=True).click()
    page.get_by_role("combobox", name="Business object").click()
    expect(page.get_by_role("option", name="Customer · " + name)).to_have_count(0)
    page.keyboard.press("Escape")

    print("Verified withdrawal", flush=True)


def restricted(page, out):
    base = "http://127.0.0.1:3000/"
    page.set_default_timeout(10000)

    # Use a workspace assigned a profile without Catalog. A personal override
    # can no longer simulate a restricted assignment.
    page.goto(base + "?tab=catalog", timeout=60000)
    expect(page.get_by_role("link", name="Home", exact=True)).to_be_visible()
    expect(page.get_by_role("combobox", name="Navigation profile")).to_have_count(0)
    expect(page.get_by_test_id("ask-panel-toggle")).to_be_visible()
    expect(page.get_by_role("link", name="Catalog", exact=True)).to_have_count(0)
    expect(
        page.get_by_role("button", name="Business Fabric", exact=True)
    ).to_have_count(0)
    page.get_by_role("button", name="Search, ask, or run a command", exact=True).click()
    page.get_by_label("Search, or ask anything", exact=True).fill("Catalog")
    expect(
        page.get_by_text("No results in this profile.", exact=True)
    ).to_be_visible()
    page.screenshot(path=out / "profile-search.png")
    page.keyboard.press("Escape")
    page.get_by_test_id("ask-panel-toggle").click()
    box = page.locator('textarea[aria-label="Your question"]:visible').first
    box.fill("/quick")
    expect(page.get_by_test_id("composer-offer").first).to_be_visible()
    box.fill("/review")
    expect(page.get_by_test_id("composer-offer")).to_have_count(0)
    print(
        "Verified hidden catalog, navigation, search and review command", flush=True
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--inspect")
    parser.add_argument("--background", action="store_true", help="Exercise durable scheduled refresh only")
    parser.add_argument("--restricted", action="store_true")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
        )
        page = browser.new_context(viewport={"width": 1440, "height": 970}).new_page()
        try:
            if args.restricted:
                restricted(page, args.out)
            elif args.inspect:
                inspect(page, args.out, args.inspect)
            else:
                exercise(page, args.out, background=args.background)
        except Exception:
            print(page.locator("body").inner_text()[-800:])
            page.screenshot(path=args.out / "failure.png")
            raise
        finally:
            browser.close()
