"""UI-only check on a disposable training workspace. Creates sample work, never sends externally.

Run from source/ with .venv/bin/python scripts/verify_coworker_channels_ui.py.
Add --approvals to prepare a private Catalog review and inspect its controls without deciding it.
"""
import argparse
import os
import re
from pathlib import Path
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


def button(page, name):
    return page.get_by_role("button", name=name, exact=True)


def choose(page, label, name):
    box = page.get_by_role("combobox", name=label, exact=True)
    box.click()
    choice = re.compile(re.escape(name), re.I) if label in ("Connection", "Mission connection") else name
    page.get_by_role("option", name=choice, exact=True).first.click()
    expect(box).to_contain_text(choice)


def prepare_review(page, base, conn, title):
    """Use just the demo customer and its country, as in verify_review_inbox_ui."""
    table, key, record, field, expected = (
        ("thelook.users", "id", "1", "country", "United States") if conn == "theLook"
        else ("main.Customers", "CustomerID", "ALFKI", "Country", "Germany")
    )
    page.goto(base + "/?tab=catalog", timeout=60000)
    button(page, "Business Fabric").click()
    expect(button(page, "Reload")).to_be_enabled()
    if not page.get_by_label("Object name", exact=True).is_visible():
        button(page, "New object").click()
    page.get_by_label("Object name", exact=True).fill(title)
    button(page, "Create object").click()
    expect(page.get_by_text("Revision 1 · Created", exact=False).first).to_be_visible()
    button(page, "Connect field").click()
    choose(page, "Connection", conn)
    choose(page, "Table", table)
    choose(page, "Record key", key)
    page.get_by_label("Record ID", exact=True).fill(record)
    choose(page, "Source field", field)
    page.get_by_label("Business field", exact=True).fill("Country")
    button(page, "Grant read and verify").click()
    expect(page.get_by_text("Country · " + expected, exact=False).first).to_be_visible()
    button(page, "Review link").first.click()
    page.get_by_label("Review evidence", exact=True).fill("Verified against the sample customer record")
    button(page, "Same object").click()
    expect(page.get_by_label("Review evidence", exact=True)).to_have_count(0)
    button(page, "Review rule").click()
    page.get_by_label("Country equals", exact=True).fill(expected)
    button(page, "Save rule").click()
    expect(page.get_by_text("Review required", exact=False).first).to_be_visible()


def exercise(browser, args, conn):
    base = f"http://127.0.0.1:{args.port}"
    tag = uuid4().hex[:7]
    title = f"{conn} order follow-up {tag}"
    review = f"{conn} sample customer {tag}"
    channel = "Dispatch " + tag
    note = "Check delayed orders " + tag
    reply = "Check handling time " + tag
    # Independent browser storage lets the reader see a genuinely unread agent update.
    work = browser.new_page(viewport={"width": 1440, "height": 970})
    reader = browser.new_page(viewport={"width": 1440, "height": 970})
    try:
        if args.approvals:
            prepare_review(work, base, conn, review)
        work.goto(base + "/?tab=missions", timeout=60000)
        button(work, "Write a mission").click()
        choose(work, "Mission connection", conn)
        work.locator("#mi-name").fill(title)
        work.locator("#mi-metric").fill("Orders on time")
        work.locator("#mi-name").click()
        button(work, "Write it").click()
        mission = work.get_by_test_id("mission-thread")
        expect(mission).to_contain_text("Audience user:")
        if args.approvals:
            button(work, "Link work").click()
            choose(work, "Catalog review", review)
            button(work, "Run review and link inquiry").click()
            expect(button(work, "Approve #4")).to_be_enabled()
        button(work, "Ask agent for status").click()
        expect(mission.get_by_title("agent:mission-status", exact=True).first).to_have_text("mission-status")

        reader.goto(base + "/coworker", timeout=60000)
        box = reader.get_by_role("combobox", name="Connection", exact=True)
        expect(box).to_be_enabled()
        if box.inner_text().strip() != conn:
            choose(reader, "Connection", conn)
        nav = reader.get_by_role("navigation", name="Coworker")
        expect(button(nav, "Collab")).to_have_count(1)
        button(nav, "Collab").click()
        pane = reader.get_by_test_id("coworker-channels")
        expect(pane.locator("iframe")).to_have_count(0)
        search = pane.get_by_label("Search channels")
        search.fill(tag)
        row = pane.get_by_role("button").filter(has_text=title).filter(has_text="# General")
        expect(row).to_contain_text("Unread")
        reader.screenshot(path=args.out / f"{conn}-unread.png", animations="disabled")
        row.click()
        thread = reader.get_by_test_id("mission-thread")
        expect(thread.get_by_title("agent:mission-status", exact=True).first).to_have_text("mission-status")
        expect(button(thread, "Mark channel read")).to_have_count(0)
        expect(thread).to_contain_text("Messages cannot approve actions")
        if args.approvals:
            button(pane, "Approvals").click()
            button(pane, "Refresh approvals").click()
            button(pane, "Review " + review).click()
            expect(button(pane, "Approve #4")).to_be_enabled()
            expect(button(pane, "Reject #4")).to_be_disabled()
            pane.get_by_label("Reason for rejection").fill("Inspect the training record")
            expect(button(pane, "Reject #4")).to_be_enabled()
            reader.screenshot(path=args.out / f"{conn}-approval.png", animations="disabled")
            if getattr(args, "decide_sample", False):
                # Only the fresh training object created in prepare_review is eligible.
                approve = conn == "theLook"
                decision = "Approve #4" if approve else "Reject #4"
                button(pane, decision).click()
                expect(pane).to_contain_text("Review approved" if approve else "Review rejected")
                expect(button(pane, decision)).to_have_count(0)
                reader.screenshot(path=args.out / f"{conn}-decision.png", animations="disabled")
            button(pane, "Close approvals").click()
        button(pane, "All channels").click()
        expect(row).not_to_contain_text("Unread")
        button(pane, "New channel").click()
        # Choosing a mission opens its composer and removes the picker.
        pane.get_by_role("combobox", name="Channel mission").click()
        reader.get_by_role("option", name=title, exact=True).click()
        thread.get_by_label("Channel name").fill("/invalid")
        expect(button(thread, "Create channel")).to_be_disabled()
        thread.get_by_label("Channel name").fill(channel)
        button(thread, "Create channel").click()
        expect(thread).to_contain_text("No messages yet.")
        thread.get_by_label("Mission message").fill(note)
        button(thread, "Post message").click()
        root = thread.get_by_test_id("channel-thread").filter(has_text=note)
        button(root, "Reply").click()
        thread.get_by_label("Mission message").fill(reply)
        expect(thread.get_by_label("Mission channel")).to_be_disabled()
        button(thread, "Post reply").click()
        expect(root).to_contain_text(reply)
        button(thread, "Link conversation").click()
        url = "https://github.com/example/retail/issues/12"
        thread.get_by_label("Conversation permalink").fill(url)
        thread.get_by_label("Handoff summary").fill("Sample escalation " + tag)
        button(thread, "Save handoff").click()
        link = thread.get_by_role("link", name=re.compile("Open conversation on github.com"))
        expect(link).to_have_attribute("href", url)
        picker = thread.get_by_role("combobox", name="Mission channel", exact=True)
        expect(picker).to_contain_text("# " + channel)
        expect(reader).to_have_url(re.compile(r"[?&]missionChannel=[a-f0-9]+(?:&|$)"))
        saved_url = reader.url
        reader.reload()
        expect(picker).to_contain_text("# " + channel)
        expect(reader).to_have_url(saved_url)
        expect(root).to_contain_text(reply)
        expect(thread.get_by_title("agent:mission-status", exact=True)).to_have_count(0)

        button(work, "Refresh thread").click()
        choose(work, "Mission channel", "# " + channel)
        expect(mission.get_by_test_id("channel-thread").filter(has_text=note)).to_contain_text(reply)
        draft = "Unsent local draft " + tag
        thread.get_by_label("Mission message").fill(draft)
        update = "From the mission " + tag
        mission.get_by_label("Mission message").fill(update)
        button(mission, "Post message").click()
        expect(mission).to_contain_text(update)
        reader.bring_to_front()
        expect(thread).to_contain_text(update, timeout=30000)
        expect(thread.get_by_label("Mission message")).to_have_value(draft)
        thread.get_by_label("Mission message").fill("")
        expect(link).to_have_attribute("href", url)
        reader.screenshot(path=args.out / f"{conn}-thread.png", animations="disabled")
        thread.get_by_role("link", name="Open mission", exact=True).click()
        expect(reader.get_by_test_id("mission-thread")).to_contain_text(update)
        reader.get_by_role("link", name="Open in Coworker", exact=True).click()
        expect(root).to_contain_text(reply)
        other = "Northwind" if conn == "theLook" else "theLook"
        choose(reader, "Connection", other)
        expect(search).to_be_visible()
        search.fill(tag)
        expect(pane).not_to_contain_text(title)
        expect(pane).not_to_contain_text(update)
        print("Verified Coworker Collab", conn, tag, flush=True)
    except Exception:
        for kind, page in (("mission", work), ("channels", reader)):
            page.screenshot(path=args.out / f"{conn}-{kind}-failure.png")
        raise
    finally:
        work.close()
        reader.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path, nargs="?", default=Path("../Coworker-Channels"))
    parser.add_argument("--port", type=int, default=3000)
    parser.add_argument("--connection", choices=["theLook", "Northwind"])
    parser.add_argument("--approvals", action="store_true")
    parser.add_argument("--decide-sample", action="store_true",
                        help="Record sample decisions only in a disposable training site with --approvals")
    args = parser.parse_args()
    if args.decide_sample and not args.approvals:
        parser.error("--decide-sample requires --approvals")
    args.out.mkdir(parents=True, exist_ok=True)
    expect.set_options(timeout=20000)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"))
        try:
            for connection in ([args.connection] if args.connection else ["theLook", "Northwind"]):
                exercise(browser, args, connection)
        finally:
            browser.close()
