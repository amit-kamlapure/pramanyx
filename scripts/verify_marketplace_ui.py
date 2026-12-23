"""Install, exercise, upgrade and withdraw two private connectors on local retail data."""

import argparse
import json
import os
from pathlib import Path
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


URL = "http://127.0.0.1:3000/?tab="
CASES = [
    (
        "theLook",
        "thelook-shoppers",
        "thelook.users",
        "1",
        "United States",
        "Joined",
        "2025-01-02",
    ),
    (
        "Northwind",
        "northwind-customers",
        "main.Customers",
        "ALFKI",
        "Germany",
        "City",
        "Berlin",
    ),
]


def click(page, name, index=0):
    page.get_by_role("button", name=name, exact=True).nth(index).click()


def see(page, text, timeout=15000):
    expect(page.get_by_text(text, exact=False).first).to_be_visible(timeout=timeout)


def fill(page, name, text):
    page.get_by_label(name, exact=True).fill(text)


def pick(page, name, text):
    box = page.get_by_role("combobox", name=name, exact=True)
    expect(box).to_be_visible()
    if box.inner_text().strip() != text:
        box.click()
        page.get_by_role("option", name=text, exact=True).click()


def marketplace(page):
    page.goto(URL + "integrations", timeout=60000)
    page.get_by_role("tab", name="Marketplace", exact=True).click()
    see(page, "Your installations")


def link(page, index, relation):
    click(page, "Review link", index)
    fill(
        page,
        "Review evidence",
        "Verified the training key"
        if relation == "Same object"
        else "Identifier belongs to another record",
    )
    click(page, relation)
    expect(page.get_by_label("Review evidence", exact=True)).to_have_count(0)


def report(page, version, remap=False):
    click(page, "Report event")
    for key, value in {
        "Source": "Account register",
        "Record ID": "test-1",
        "Business field": "Country",
        "Reported value": "Canada" if version == "1" else "France",
        "Event ID": "country-" + version,
        "Schema version": version,
    }.items():
        fill(page, key, value)
    if remap:
        click(page, "Confirm changed mapping")
    click(page, "Record event")
    expect(page.get_by_label("Reported value", exact=True)).to_have_count(0)


def cleanup(context, tag):
    page = context.new_page()
    marketplace(page)
    for conn, *_ in CASES:
        title = "Marketplace " + conn + " " + tag
        row = page.get_by_role("region", name=title, exact=True)
        if row.count():
            click(row, "Revoke access")
            click(row, "Confirm revocation")
            see(page, "Access revoked.")
            see(page, "Your installations")
            print("Closed test review", title, flush=True)
    page.close()


def exercise(context, out, tag, manual):
    page = context.new_page()
    print("Marketplace run", tag, flush=True)
    marketplace(page)
    for conn, package, table, record, country, field, value in CASES:
        title = "Marketplace " + conn + " " + tag
        click(page, package + " v1")
        see(page, "No writes or background delivery")
        click(page, "Edit manifest")
        editor = page.get_by_label("Connector manifest", exact=True)
        raw = editor.input_value()
        assert json.loads(raw)["table"] == table
        if conn == "Northwind":
            click(page, "Cancel")
            click(page, "Import manifest")
            editor.fill(json.dumps({**json.loads(raw), "act": "write"}))
            click(page, "Inspect manifest")
            see(page, "Input should be 'none'")
            editor.fill(raw)
        click(page, "Inspect manifest")
        pick(page, "Connection", conn)
        fill(page, "Record ID", record)
        fill(page, "Review name", title)
        shot(page, out, conn, "01-grant-manifest")
        click(page, "Grant read and install")
        see(page, "Installed and verified · " + title)
        row = page.get_by_role("region", name=title, exact=True)
        see(row, "Granted at revision 1")
        shot(page, out, conn, "02-installed")
    readers = {}
    for conn, package, table, record, country, field, value in reversed(CASES):
        title = "Marketplace " + conn + " " + tag
        reader = context.new_page()
        readers[conn] = reader
        reader.goto(URL + "catalog", timeout=60000)
        click(reader, "Business Fabric")
        pick(reader, "Business object", "Customer · " + title)
        see(reader, "Country · " + country)
        see(reader, table + " · " + record)
        link(reader, 0, "Same object")
        click(reader, "Verify again")
        see(reader, "Repeated #1")
        if not manual:
            click(reader, "Listen")

    for conn, package, table, record, country, field, value in reversed(CASES):
        title = "Marketplace " + conn + " " + tag
        reader = readers[conn]
        expect(reader.get_by_role("combobox", name="Business object")).to_have_text(
            "Customer · " + title
        )
        if not manual:
            expect(
                reader.get_by_role("button", name="#4 · Repeated", exact=True)
            ).to_be_visible(timeout=60000)
            shot(reader, out, conn, "03-v1-listener-active")
            click(reader, "Stop listening · 30s")
        click(reader, "Reload")
        see(reader, "Only linked source")
        shot(
            reader,
            out,
            conn,
            "03-manual-replay-lineage" if manual else "03-listen-replay-lineage",
        )
        report(reader, "1")
        link(reader, 1, "Same object")
        see(reader, "Conflicting sources")
        pick(reader, "Authority for Country", conn + " · " + table + " · " + record)
        see(reader, "Designated source")
        report(reader, "2")
        see(reader, "Country held")
        see(reader, "Country · Canada")
        shot(reader, out, conn, "04-authority-schema-hold")
        report(reader, "2", True)
        see(reader, "Country · France")
        link(reader, 1, "Undo link")
        link(reader, 1, "Separate")
        see(reader, "Separate")
        marketplace(page)
        row = page.get_by_role("region", name=title, exact=True)
        click(row, "Review v2 upgrade")
        see(page, "Keep previous grants")
        see(page, "Customer · " + field)
        shot(page, out, conn, "05-upgrade-scope")
        click(page, "Grant read and upgrade")
        see(page, "Upgraded and verified · " + title)
        see(row, package + " v2")
        click(row, "Review evidence")
        dialog = page.get_by_role("dialog").filter(has_text="Review evidence")
        see(dialog, field + " · " + value)
        see(dialog, "Country · " + country)
        click(dialog, "Close")
        click(reader, "Reload")
        see(reader, field + " · " + value)
        see(reader, "Country · " + country)
        shot(reader, out, conn, "06-upgraded-evidence")
        if not manual:
            click(reader, "Listen", 1)

    for conn, package, table, record, country, field, value in reversed(CASES):
        reader = readers[conn]
        title = "Marketplace " + conn + " " + tag
        if not manual:
            see(reader, "Revision 13 · Repeated #12", 60000)
            see(reader, "Stop listening · 30s")
            see(reader, field + " · " + value)
            shot(reader, out, conn, "06-v2-listener-active")
            click(reader, "Stop listening · 30s")
        pick(reader, "Evidence at", "#1 · Observed")
        see(reader, "Historical #1")
        expect(reader.get_by_text(field + " · " + value, exact=False)).to_have_count(0)
        marketplace(page)
        row = page.get_by_role("region", name=title, exact=True)
        click(row, "Revoke access")
        click(row, "Confirm revocation")
        see(page, "Access revoked.")
        see(reader, "Review access was withdrawn.")
        expect(reader.get_by_text("Country · " + country, exact=False)).to_have_count(0)
        shot(reader, out, conn, "07-history-withdrawn")
        marketplace(page)
        expect(row).to_have_count(0)
        reader.close()
    shot(page, out, "both", "08-reopened-after-revocation")


def shot(page, out, conn, stage):
    path = out / f"A11-marketplace-{conn}-{stage}.png"
    page.screenshot(path=path)
    print("Verified", path.name, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument(
        "--manual",
        action="store_true",
        help="Verify by hand without waiting for listener timers",
    )
    args = parser.parse_args()
    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
        )
        context = browser.new_context(viewport={"width": 1440, "height": 1000})
        context.set_default_timeout(15000)
        tag = uuid4().hex[:7]
        try:
            exercise(context, out, tag, args.manual)
        except Exception:
            for tab in context.pages:
                print(tab.locator("body").inner_text()[-1200:])
            for tab in context.pages:
                tab.close()
            cleanup(context, tag)
            raise
        finally:
            browser.close()
