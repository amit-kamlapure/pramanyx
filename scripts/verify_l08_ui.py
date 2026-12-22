"""Local UI regression. Generate, test, approve and move two private review packages."""

import argparse
import json
import os
from pathlib import Path
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from verify_marketplace_ui import CASES, click, fill, marketplace, pick, see


def switcher(page):
    return page.get_by_role("button", name="Switch workspace", exact=True)


def create(page, workspace):
    click(page, "Switch workspace")
    click(page, "New workspace")
    fill(page, "New workspace name", workspace)
    click(page, "Create")
    expect(switcher(page)).to_contain_text(workspace)
    marketplace(page)
    click(page, "Switch workspace")
    click(page, "Manage " + workspace)
    see(page, workspace + " · connections")
    for conn, *_ in CASES:
        page.locator("label").filter(has_text=conn).get_by_text(
            conn, exact=True
        ).click()
    click(page, "Save")
    expect(page.get_by_text(workspace + " · connections")).to_have_count(0)
    marketplace(page)
    expect(switcher(page)).to_contain_text(workspace)
    see(page, "No connectors installed here.")


def cleanup(page, workspace, names):
    marketplace(page)
    click(page, "Switch workspace")
    manage = page.get_by_role("button", name="Manage " + workspace, exact=True)
    if not manage.count():
        click(page, "Switch workspace")
        return
    page.get_by_text(workspace, exact=True).first.click()
    expect(switcher(page)).to_contain_text(workspace)
    marketplace(page)
    expect(switcher(page)).to_contain_text(workspace)
    for name in names:
        row = page.get_by_role("region", name=name, exact=True)
        if row.count():
            click(row, "Revoke access")
            click(row, "Confirm revocation")
            see(page, "Access revoked.")
            expect(row).to_have_count(0)
    click(page, "Switch workspace")
    manage.click()
    see(page, workspace + " · connections")
    page.get_by_title("Delete this workspace (its connections stay in the org)").click()
    see(page, "Delete workspace “" + workspace + "”?")
    click(page, "Delete")
    expect(switcher(page)).not_to_contain_text(workspace)
    expect(manage).to_have_count(0)
    print("Removed", workspace, flush=True)


def shot(page, out, code, dataset, description):
    path = out / f"{code}-{dataset}-{description}.png"
    page.mouse.move(80, 100)
    page.screenshot(path=path, animations="disabled")
    print("Verified", path.name, flush=True)


def exercise(page, out):
    tag = uuid4().hex[:6]
    source, target = "Author " + tag, "Review " + tag
    files, names = {}, []
    print("Run", source, target, flush=True)
    marketplace(page)
    try:
        create(page, source)
        for conn, _, table, record, country, *_ in CASES:
            name = conn + " mapping " + tag
            names.append(name)
            click(page, "Generate connector")
            pick(page, "Connection", conn)
            pick(page, "Source table", table)
            fill(page, "Business field", "Country")
            click(page, "Inspect schema and generate")
            see(page, "visible columns")
            see(page, "Customer · Country")
            see(page, table)
            fill(page, "Record ID", "missing-record")
            fill(page, "Review name", name)
            click(page, "Test in isolation")
            see(page, "No access granted.")
            expect(
                page.get_by_role("button", name="Approve and install connector")
            ).to_have_count(0)
            fill(page, "Record ID", record)
            click(page, "Test in isolation")
            see(page, "Stable record and signature")
            page.get_by_text("Connector manifest", exact=True).click()
            see(page, '"act": "none"')
            shot(page, out, "L09", conn, "isolated-mapping")
            click(page, "Approve and install connector")
            see(page, "Approved and installed · " + name)
            row = page.get_by_role("region", name=name, exact=True)
            see(row, "Administrator approved")
            shot(page, out, "L09", conn, "approved-connector")
            click(row, "Build package")
            fill(page, "Review when equal to", country)
            fill(page, "Clear test value", "Canada")
            fill(page, "App title", conn + " country review")
            fill(
                page,
                "Reviewer guidance",
                "Verify the customer’s country against the source before approval.",
            )
            if conn == "Northwind":
                pick(page, "App layout", "Evidence first")
            click(page, "Build and evaluate")
            see(page, "Conditions not met")
            see(page, "Review required")
            shot(page, out, "L08", conn, "portable-package")
            with page.expect_download() as receipt:
                click(page, "Download package")
            files[conn] = receipt.value.path()
            definition = json.loads(files[conn].read_text())
            assert set(definition) == {
                "format",
                "app",
                "equals",
                "evaluation",
                "workflow",
                "connector",
            }
            assert definition["connector"]["table"] == table
            assert "external_id" not in definition["connector"]
            click(page, "Back to marketplace")
        create(page, target)
        for conn, _, table, record, country, *_ in CASES:
            name = conn + " review " + tag
            names.append(name)
            click(page, "Import package")
            with page.expect_file_chooser() as choose:
                click(page, "Choose package file")
            choose.value.set_files(files[conn])
            click(page, "Inspect package")
            see(page, "Fresh grant required")
            see(page, table)
            expect(page.get_by_label("Record ID", exact=True)).to_have_value("")
            expect(
                page.get_by_role("combobox", name="Connection", exact=True)
            ).to_have_text("Choose connection")
            expect(
                page.get_by_role("button", name="Test in isolation")
            ).to_be_disabled()
            pick(page, "Connection", conn)
            fill(page, "Record ID", record)
            fill(page, "Review name", name)
            click(page, "Test in isolation")
            see(page, "Stable record and signature")
            shot(page, out, "L08", conn, "fresh-grant")
            click(page, "Confirm link, grant and install package")
            see(page, "Approved and installed · " + name)
            marketplace(page)
            expect(switcher(page)).to_contain_text(target)
            row = page.get_by_role("region", name=name, exact=True)
            click(row, "Open review app")
            see(page, "Country · " + country)
            click(page, "Run workflow")
            see(page, "Last workflow run · revision 4")
            see(page, "Review required")
            see(page, "Conditions not met")
            shot(page, out, "L08", conn, "live-workflow")
            inbox = page.context.new_page()
            try:
                inbox.goto(
                    "http://127.0.0.1:3000/?tab=inbox&lane=decide", timeout=60000
                )
                inbox.get_by_role("link", name=name, exact=False).first.click(
                    timeout=16000
                )
                see(inbox, "Confirm the match · #4")
                expect(inbox.get_by_test_id("needs-open")).to_contain_text(country)
                shot(inbox, out, "L08", conn, "inbox-routing")
            finally:
                inbox.close()
            click(page, "Approve review")
            see(page, "Approved at revision 5")
            marketplace(page)
            click(row, "Open review app")
            see(page, "Approved at revision 5")
            shot(page, out, "L08", conn, "app-decision")
            click(page, "Back to marketplace")
    except Exception:
        print(page.locator("body").inner_text()[-1600:], flush=True)
        raise
    finally:
        for workspace in (target, source):
            cleanup(page, workspace, names)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
        )
        page = browser.new_context(viewport={"width": 1440, "height": 1050}).new_page()
        page.set_default_timeout(16000)
        try:
            exercise(page, args.out)
        finally:
            browser.close()
