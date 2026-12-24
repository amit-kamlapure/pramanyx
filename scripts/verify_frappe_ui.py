"""UI checks for the isolated Harbor Retail Frappe v15 training site."""

import argparse
import os
import re
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import expect, sync_playwright

from verify_marketplace_ui import URL, click, fill, marketplace, pick, see

SITE = "http://127.0.0.1:18085"
ACCOUNT = "Harbor Retail"
FIRST = "Northwind Distribution"


def shot(page, name):
    page.screenshot(path=args.out / (name + ".png"))
    print("Verified", name)


def login(page):
    page.goto(SITE + "/login")
    page.locator("#login_email").fill("Administrator")
    page.locator("#login_password").fill(args.admin_file.read_text().strip())
    page.locator(".for-login .btn-login").click()
    page.wait_for_url(re.compile(r"/(apps?|crm|desk)(/|$)"), timeout=30000)


def sources(page):
    login(page)
    for route, text, name in [
        ("/crm/deals", FIRST, "deals"),
        ("/app/sales-invoice/view/list", FIRST, "invoices"),
        ("/app/issue/" + args.issue, "Missing freight breakdown", "issues"),
    ]:
        page.goto(SITE + route)
        if name == "deals":
            skip = page.get_by_text("Skip setup", exact=True)
            expect(skip.or_(page.get_by_text(FIRST).first).first).to_be_visible()
            if skip.is_visible():
                page.get_by_role("checkbox", name="Share usage data").uncheck()
                skip.click()
                page.get_by_role("dialog").get_by_role(
                    "button", name="Skip setup"
                ).click()
                page.wait_for_url(re.compile(r"/crm/(?!setup)"))
                page.wait_for_timeout(1400)
                page.goto(SITE + route)
        see(page, text)
        page.wait_for_timeout(500)
        shot(page, name)


def connect(page):
    page.goto(URL + "catalog")
    see(page, "Northwind")
    row = page.get_by_text(ACCOUNT, exact=True).first
    if not row.is_visible():
        page.get_by_title("Add data", exact=True).first.click()
        label = "Frappe CRM & ERPNext"
        page.get_by_text(label, exact=True).first.click()
        page.get_by_placeholder(label, exact=True).fill(ACCOUNT)
        fill(page, "Site URL", SITE)
        key = args.reader_file.read_text().strip()
        for field, part in [("API key", key[:15]), ("API secret", key[15:])]:
            expect(page.get_by_label(field, exact=True)).to_have_attribute(
                "type", "password"
            )
            fill(page, field, part)
        click(page, "Create connection")
        expect(page.get_by_label("API secret", exact=True)).to_have_count(0)
    row.click()
    page.get_by_role("tab", name="Settings", exact=True).click()
    click(page, "Sync now")
    see(page, "Sync started")
    for _ in range(20):
        page.wait_for_timeout(1000)
        click(page, "Refresh status")
        if page.get_by_text("Last sync:", exact=False).first.is_visible():
            break
        if page.get_by_text("Sync failed", exact=False).first.is_visible():
            raise AssertionError("Frappe sync failed")
    see(page, "Last sync:")
    shot(page, "sync")
    print("Selected", page.url)
    return parse_qs(urlparse(page.url).query)["conn"][0]


def query(page, conn):
    page.goto(URL + "query&conn=" + conn)
    click(page, "New SQL query")
    column = page.get_by_test_id("sql-editor-column")
    editor = column.locator(".cm-content:visible").first
    editor.click()
    page.keyboard.press("ControlOrMeta+a")
    page.keyboard.insert_text("""SELECT c.name AS account, d.status AS deal, d.deal_value,
       i.name AS invoice, i.outstanding_amount AS due_usd,
       s.name AS ticket, s.status AS support,
       SUM(i.outstanding_amount) OVER () AS total_usd,
       (SELECT COUNT(*) FROM main.leads) AS leads
FROM main.customers c
JOIN main.deals d ON d.organization = c.name
JOIN main.invoices i ON i.customer = c.name
JOIN main.issues s ON s.customer = c.name
WHERE i.docstatus = 1 AND i.currency = 'USD'
ORDER BY due_usd DESC""")
    page.get_by_test_id("sql-run").click()
    expect(page.get_by_test_id("results-status")).to_contain_text("Succeeded")
    for account in [FIRST, "theLook Retail", "Cedar Supply"]:
        expect(column.get_by_text(account, exact=True).first).to_be_visible()
    row = column.locator('[data-index="0"]').filter(
        has=page.get_by_test_id("grid-rownum")
    )
    expect(row).to_contain_text(re.compile(r"7,?500"))
    shot(page, "reconciliation")


def install(page, table, record, title, field=""):
    marketplace(page)
    row = page.get_by_role("region", name=title, exact=True)
    if not row.count():
        click(page, "frappe-" + table + " v1")
        if field:
            box = page.get_by_role("combobox", name="Frappe field")
            box.click()
            page.get_by_role("option").filter(has_text=field).click()
            see(page, "Map outstanding_amount")
        pick(page, "Connection", ACCOUNT)
        fill(page, "Record ID", record)
        fill(page, "Review name", title)
        click(page, "Grant read and install")
        see(page, "Installed and verified · " + title)
    see(row, "Granted at revision 1")
    return row


def confirm(page, kind, title, field):
    page.goto(URL + "catalog")
    click(page, "Business Fabric")
    pick(page, "Business object", kind + " · " + title)
    see(page, field + " · ")
    review = page.get_by_role("button", name="Review link", exact=True)
    if review.count() and not page.get_by_text("Same object", exact=True).count():
        review.first.click()
        fill(
            page,
            "Review evidence",
            "Matched the training document name and customer in Harbor Retail.",
        )
        click(page, "Same object")
        expect(page.get_by_label("Review evidence", exact=True)).to_have_count(0)
    shot(page, kind.lower().replace(" ", "-"))


def update_issue(page, record):
    login(page)
    page.goto(SITE + "/app/issue/" + record)
    see(page, "Missing freight breakdown")
    status = page.locator("select[data-fieldname=status]:visible").first
    expect(status).to_be_visible()
    target = "Replied" if status.input_value() == "Open" else "Open"
    status.select_option(label=target)
    page.get_by_role("button", name="Save", exact=True).last.click()
    expect(page.get_by_text("Not Saved", exact=True).first).not_to_be_visible()
    page.reload()
    expect(status).to_have_value(target)
    shot(page, "source-change")
    return target


def refresh(page):
    record, title = args.issue, "Harbor · Freight support"
    install(page, "issues", record, title)
    confirm(page, "Issue", title, "Issue status")
    row = install(page, "issues", record, title)
    click(row, "Review evidence")
    start = page.get_by_role("button", name="Start Frappe sync", exact=True)
    stop = page.get_by_role("button", name="Stop background refresh", exact=True)
    expect(start.or_(stop)).to_be_visible()
    if stop.is_visible():
        # A previously configured schedule belongs to its operator. Leave it running.
        see(page, "Last verified", timeout=60000)
        shot(page, "existing-issue-schedule")
        print("Existing refresh retained. Skipped changing the training ticket.")
        return
    expect(start).to_be_enabled()
    site = page.context.browser.new_page(viewport={"width": 1500, "height": 960})
    target = update_issue(site, record)
    page.bring_to_front()
    start.click()
    try:
        see(page, "Background refresh on")
        see(page, "Last verified", timeout=60000)
        see(page, "Issue status · " + target)
        stop.scroll_into_view_if_needed()
        shot(page, "background")
    finally:
        if stop.is_visible():
            stop.click()
            see(page, "Background refresh off")


def schedule(page):
    """Opt in to ongoing ingestion from this local site only."""
    for table, kind, field, record, title, choice in [
        ("deals", "CRM Deal", "Deal status", args.deal, "Harbor · Sales pipeline", ""),
        (
            "invoices",
            "Sales Invoice",
            "Outstanding amount",
            args.invoice,
            "Harbor · Receivables",
            "Outstanding amount",
        ),
        ("issues", "Issue", "Issue status", args.issue, "Harbor · Freight support", ""),
    ]:
        install(page, table, record, title, choice)
        confirm(page, kind, title, field)
        row = install(page, table, record, title, choice)
        click(row, "Review evidence")
        see(page, field + " · ")
        start = page.get_by_role("button", name="Start Frappe sync", exact=True)
        if start.is_visible():
            start.click()
        see(page, "Background refresh on")
        see(page, "Last verified", timeout=60000)
        page.get_by_role(
            "button", name="Stop background refresh"
        ).scroll_into_view_if_needed()
        shot(page, "scheduled-" + table)


def team(page, conn):
    page.goto(URL.split("/?")[0] + "/coworker?view=channels&conn=" + conn)
    pane = page.get_by_test_id("coworker-channels")
    channel = "Receivables"
    see(pane, "# General")
    existing = pane.get_by_role("button").filter(has_text="# " + channel)
    if not existing.count():
        click(pane, "New channel")
        click(pane, "New team channel")
        fill(pane, "Channel name", channel)
        click(pane, "Create channel")
    else:
        existing.first.click()
    box = pane.get_by_label("Team message", exact=True)
    expect(box).to_be_visible()
    expect(pane.get_by_role("button", name="Approvals")).to_have_count(0)
    expect(pane.locator("iframe")).to_have_count(0)
    note = f"Northwind Distribution has $4,800 outstanding on {args.invoice}. Is the freight breakdown ready?"
    reply = f"Support is tracking {args.issue}. Check the ticket before following up on payment."
    root = pane.get_by_test_id("channel-thread").filter(has_text=note)
    if not root.count():
        box.fill(note)
        box.press("Enter")
    expect(root).to_contain_text(note)
    if reply not in root.inner_text():
        click(root, "Reply")
        box.fill(reply)
        click(pane, "Post reply")
    expect(root).to_contain_text(reply)
    page.reload()
    expect(root).to_contain_text(reply)
    expect(pane.get_by_role("link", name="Open mission")).to_have_count(0)
    print("Team channel", page.url)
    shot(page, "team")
    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_timeout(400)
    expect(root).to_contain_text(reply)
    shot(page, "mobile")
    for area in (
        page.locator("main").first,
        page.locator("main > div > header").first,
        pane,
    ):
        assert area.evaluate("(el) => el.scrollWidth <= el.clientWidth + 1"), (
            "Channel layout overflow"
        )
    assert page.locator("main > div > header").first.bounding_box()["height"] <= 60
    page.set_viewport_size({"width": 1440, "height": 940})
    click(pane, "All channels")
    see(pane, "# Receivables")
    shot(page, "channels")


def main():
    args.out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
        )
        page = browser.new_page(viewport={"width": 1880, "height": 990})
        page.set_default_timeout(15000)
        expect.set_options(timeout=15000)
        try:
            if args.step in ("sources", "all"):
                sources(page)
            if args.step in ("sync", "team", "all"):
                conn = connect(page)
                query(page, conn)
                if args.step != "sync":
                    team(page, conn)
            if args.step in ("invoice", "all"):
                title = "Harbor · Receivables"
                install(page, "invoices", args.invoice, title, "Outstanding amount")
                confirm(page, "Sales Invoice", title, "Outstanding amount")
                see(page, "4800")
            if args.step in ("refresh", "all"):
                refresh(page)
            if args.step == "schedule":
                schedule(page)
        except Exception:
            if not page.locator("input[type=password]:visible").count():
                shot(page, "failure-" + args.step)
                print(page.locator("body").inner_text()[:900])
            raise
        finally:
            browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--reader-file", type=Path, required=True)
    parser.add_argument("--admin-file", type=Path, required=True)
    parser.add_argument(
        "--step",
        default="all",
        choices=["all", "sources", "sync", "team", "invoice", "refresh", "schedule"],
    )
    parser.add_argument("--deal", default="CRM-DEAL-2026-00001")
    parser.add_argument("--issue", default="ISS-2026-00001")
    parser.add_argument("--invoice", default="ACC-SINV-2026-00001")
    args = parser.parse_args()
    main()
