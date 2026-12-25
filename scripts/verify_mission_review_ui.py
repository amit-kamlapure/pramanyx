"""A04, A09 and A10 in the disposable localhost training installation, via the UI only."""
import argparse
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


def exercise(page, out, name, tag, only, port=3000):
    page.set_default_timeout(30000)
    expect.set_options(timeout=20000)

    def go(tab):
        page.goto(f"http://127.0.0.1:{port}/?tab=" + tab, timeout=60000)

    def button(label):
        return page.get_by_role("button", name=label, exact=True)

    def fill(label, value):
        page.get_by_label(label, exact=True).fill(value)

    def shot(area, label):
        area.evaluate('(el) => el.scrollIntoView({block: "center"})')
        page.screenshot(path=out / f"{label}-{name}.png", animations="disabled")
        print("Verified", label, name, tag, flush=True)

    retail = name == "theLook"
    if only != "memory":
        mission = f"{name} · Order service review {tag}"
        go("missions")
        button("Write a mission").click()
        page.get_by_role("combobox", name="Mission connection").click()
        page.get_by_role("option", name=re.compile(name, re.I)).first.click()
        expect(page.get_by_role("combobox", name="Mission connection")).to_contain_text(name)
        page.locator("#mi-name").fill(mission)
        page.locator("#mi-metric").fill("Orders on time")
        page.locator("#mi-name").click()
        button("Write it").click()
        thread = page.get_by_test_id("mission-thread")
        expect(thread).to_contain_text("Audience user:")
        expect(page.get_by_text(mission, exact=True).first).to_be_visible()
        expect(button("Post message")).to_be_disabled()
        message = f"Approve the {name} change? Discuss only. {tag}"
        fill("Mission message", message)
        channel = page.get_by_role("combobox", name="Mission channel")
        expect(channel).to_be_disabled()
        button("Post message").click()
        expect(thread).to_contain_text(message)
        expect(thread.locator(".aug-item").filter(has_text=message).locator("strong")).to_have_text(re.compile("^user:"))
        button("Ask agent for status").click()
        expect(thread.get_by_title("agent:mission-status", exact=True).first).to_have_text("mission-status")
        expect(thread).to_contain_text("proposed")
        expect(thread).to_contain_text("requested by user:")
        channel.click()
        page.get_by_role("option", name="New channel…").click()
        fill("Channel name", "/invalid")
        expect(thread.get_by_role("alert")).to_be_visible()
        expect(button("Ask agent for status")).to_be_disabled()
        fill("Channel name", "Operations")
        button("Create channel").click()
        expect(channel).to_contain_text("# Operations")
        expect(thread).to_contain_text("No messages yet.")
        button("Link conversation").click()
        url = "https://github.com/example/retail/issues/12"
        fill("Conversation permalink", url)
        fill("Handoff summary", "Sample retailer escalation")
        button("Save handoff").click()
        link = thread.get_by_role("link", name=re.compile("Open conversation on github.com"))
        expect(link).to_have_attribute("href", url)
        note = f"Operations review for {name} {tag}"
        fill("Mission message", note)
        button("Post message").click()
        expect(thread).to_contain_text(note)
        expect(thread).not_to_contain_text(message)
        page.reload()
        expect(thread).to_contain_text(message)
        expect(thread).not_to_contain_text(note)
        channel.click()
        page.get_by_role("option", name="# Operations").click()
        expect(thread).to_contain_text(note)
        expect(thread).not_to_contain_text(message)
        expect(thread.get_by_title("agent:mission-status", exact=True)).to_have_count(0)
        expect(link).to_have_attribute("href", url)
        shot(thread, "A04-operations-channel")
        channel.click()
        page.get_by_role("option", name="# General").click()
        # A second reader must review any intervening revision before posting.
        stale = page.context.new_page()
        try:
            stale.goto(page.url, timeout=60000)
            stale.get_by_label("Mission message").fill("Old version only")
            button("Edit").click()
            page.locator("#mi-int").fill("2")
            button("Save as a new version").click()
            expect(page.get_by_text("Saved as version 2", exact=False).first).to_be_visible()
            stale.get_by_role("button", name="Post message").click()
            expect(stale.get_by_role("alert").filter(has_text="Mission or audience changed")).to_be_visible()
            stale.get_by_test_id("mission-thread").scroll_into_view_if_needed()
            stale.screenshot(path=out / f"A04-stale-post-blocked-{name}.png", animations="disabled")
            stale.get_by_role("button", name="Refresh thread").click()
            review = stale.get_by_role("button", name="Reload mission and discard drafts")
            expect(review).to_be_visible()
            expect(stale.get_by_text("Unsent draft · Old version only")).to_be_visible()
            expect(stale.get_by_role("button", name="Post message")).to_have_count(0)
            review.scroll_into_view_if_needed()
            stale.screenshot(path=out / f"A04-stale-refresh-blocked-{name}.png", animations="disabled")
            review.click()
            expect(stale.get_by_label("Mission message")).to_have_value("")
            expect(stale.get_by_test_id("mission-thread")).to_contain_text(message)
            expect(stale.get_by_test_id("mission-thread")).not_to_contain_text("Old version only")
        finally:
            stale.close()
        thread.get_by_role("link", name="Mission v1").first.click()
        expect(thread).not_to_contain_text("Old version only")
        expect(thread).to_contain_text(message)
        expect(thread).to_contain_text("Messages cannot approve actions")
        shot(thread, "A04-mission-thread")
        if only == "channels":
            return
        button("Link work").click()
        fill("Decision taken", f"Review {name} order processing")
        fill("Review on", datetime.now(timezone.utc).date().isoformat())
        button("Record decision").click()
        row = page.get_by_test_id("mission-comparison")
        expect(row).to_contain_text("Result unknown")
        fill("Comparison baseline", "80")
        fill("Cost limit (USD)", "-1")
        fill("Service limit (seconds)", "30")
        expect(button("Record limits")).to_be_disabled()
        fill("Cost limit (USD)", "10")
        button("Record limits").click()
        expect(row).to_contain_text("Limits set by")
        expect(row).to_contain_text("Result unknown")
        shot(row, "A10-unknown-before-measurement")
        button("Open decision").click()
        button("Open full page").click()
        page.locator("#out-actual").fill("90")
        fill("Baseline", "80")
        reason = f"{name} training sample {tag}"
        page.locator("#out-why").fill(reason)
        button("Book the outcome").click()
        expect(page.locator("#out-why")).to_have_count(0)
        expect(page.get_by_text(reason, exact=False).first).to_be_visible()
        go("missions")
        page.get_by_text(mission, exact=True).first.click()
        expect(row).to_contain_text("Change 10")
        expect(row).to_contain_text("Result unknown")
        fill("Cost (USD)", "10" if retail else "12")
        fill("Service (seconds)", "30" if retail else "45")
        expect(button("Record usage")).to_be_disabled()
        fill("Evidence", reason)
        button("Record usage").click()
        expect(row).to_contain_text("Reported by")
        page.reload()
        expect(row).to_contain_text(reason)
        expect(row).to_contain_text("Result met" if retail else "Result missed")
        expect(row).to_contain_text("10 / 10 · met" if retail else "12 / 10 · exceeded")
        expect(row).to_contain_text("30 / 30 · met" if retail else "45 / 30 · exceeded")
        expect(thread).to_contain_text(message)
        shot(row, "A10-outcome-comparison")
    if only != "mission":
        go("memory")
        topic = f"{name} currency {tag}"
        first, last = topic + " = EUR", topic + " = USD"
        yours = page.get_by_test_id("memory-yours")
        for text in (first, last):
            fill("Personal preference", text)
            button("Remember").click()
            expect(yours.get_by_text(text, exact=True).first).to_be_visible()
        button("Review preference summary").click()
        summary = page.get_by_test_id("preference-summary")
        group = summary.locator(".aug-item").filter(has_text=topic)
        expect(group).to_contain_text("Conflicting evidence")
        expect(group.get_by_text("Source ", exact=False)).to_have_count(2)
        shot(group, "A09-conflicting-preferences")
        group.get_by_text(last, exact=True).locator("..").get_by_role("button").click()
        expect(group).not_to_contain_text(first)
        expect(group).to_contain_text(last)
        expect(group).not_to_contain_text("Conflicting evidence")
        fill("Search active memories", tag)
        button("Rebuild index and search").click()
        matches = yours.get_by_text("Top active matches", exact=False)
        expect(matches).to_contain_text(last)
        expect(matches).not_to_contain_text(first)
        shot(group, "A09-resolved-preference")
        button("Close summary").click()
        yours.get_by_text(last, exact=True).first.locator("../..").get_by_role("button", name="Expire").click()
        page.get_by_test_id("memory-confirm-go").click()
        expect(yours).to_contain_text("Expired. Kept in history.")
        button("Review preference summary").click()
        expect(summary).to_contain_text("Suggested summary")
        expect(summary).not_to_contain_text(topic)
        page.get_by_test_id("yours-show-withdrawn").click()
        for text in (first, last):
            expect(yours.get_by_test_id("yours-withdrawn-row").filter(has_text=text).first).to_be_visible()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path, nargs="?", default=Path("../Business-Fabric-P1"))
    parser.add_argument("--only", choices=["mission", "memory", "channels"])
    parser.add_argument("--port", type=int, default=3000)
    parser.add_argument("--connection", choices=["theLook", "Northwind"])
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"))
        context = browser.new_context(viewport={"width": 1440, "height": 970})
        page = context.new_page()
        try:
            for conn in ([args.connection] if args.connection else ["theLook", "Northwind"]):
                exercise(page, args.out, conn, uuid4().hex[:7], args.only, args.port)
        except Exception:
            print(page.locator("body").inner_text()[:2500], flush=True)
            page.screenshot(path=args.out / "review-a04-failure.png")
            raise
        finally:
            context.close()
            browser.close()
