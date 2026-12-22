"""UI-only L06/L11 in the disposable local year-one clone after retail metric sessions.

Use the existing review agents and definitions. Create a reusable, real exclusion
reviewer through Agent Ops on each connection if one has not been saved yet.
"""
import argparse
import os
import re
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def exercise(page, out, name, rule, omit, corrections, tag):
    target = f"{name} review {tag}"
    peer = name + " measure reviewer"

    def go():
        page.goto("http://127.0.0.1:3000/?tab=agents", wait_until="domcontentloaded")
        expect(page.get_by_text(target, exact=True).first).to_be_visible()

    def button(label):
        return page.get_by_role("button", name=label, exact=True)

    def tab(label):
        page.get_by_role("tab", name=label, exact=True).click()

    def shot(case, description):
        page.screenshot(path=out / f"{case}-{name}-{description}.png", animations="disabled")
        print("Verified", name, description, flush=True)

    go()
    if not page.get_by_text(peer, exact=True).count():
        button("+ Create agent").last.click()
        button("Skip — start from a pack instead").click()
        button("Start from scratch").click()
        dialog = page.get_by_role("dialog")
        dialog.get_by_label("Name", exact=True).fill(peer)
        dialog.get_by_role("combobox").first.click()
        page.get_by_role("option", name=name, exact=True).click()
        button("Continue").click()
        page.get_by_label("Instructions", exact=True).fill(
            f"Review approved measures for {name}. Prefer established definitions over duplicate totals. {rule}"
        )
        button("Continue").click()
        button("Create agent").click()
        button("Skip — the agent is already created").click()
        go()

    def open_target():
        page.get_by_text(target, exact=True).first.click()
        tab("Runs")
        panel = page.get_by_role("region", name="Metric instances")
        expect(panel.get_by_role("combobox", name="Instance", exact=True)).to_be_visible()
        revision = re.search(r"Current revision ([a-f0-9]+)", panel.inner_text()).group(1)
        sessions = re.findall(r"Session ([a-f0-9]+) · Revision", panel.inner_text())
        assert sessions
        tab("Peer review")
        expect(page.get_by_text(f"{target} · Active revision {revision}", exact=True)).to_be_visible()
        return revision, sessions

    initial = open_target()
    proposed = page.get_by_role("region", name="Peer proposal")
    learning = page.get_by_role("region", name="Learning opportunities")
    if button("New proposal").count():
        button("New proposal").click()
    if not button("Reject proposal").count():
        chooser = page.get_by_role("combobox", name="Proposing agent")
        expect(chooser).to_be_visible()
        if peer not in chooser.inner_text():
            chooser.click()
            page.get_by_role("option", name=re.compile("^" + peer)).click()
        expect(proposed).to_contain_text(rule)
        cases = proposed.get_by_role("checkbox")
        total = cases.count()
        assert total >= 2
        proposed.get_by_role("checkbox", name="Include " + omit, exact=True).uncheck()
        button("Save proposal and freeze cases").click()
        expect(proposed).to_contain_text(f"{total} frozen cases")
    expect(button("Reject proposal")).to_be_enabled()
    expect(proposed).to_contain_text(peer)
    expect(proposed).to_contain_text(rule)
    total = int(re.search(r"(\d+) frozen cases", proposed.inner_text()).group(1))
    # Repeated training runs leave multiple definitions with the same prefix.
    # The broad peer rule must flag regressions on every extra matching definition.
    prefix = omit.removesuffix(" " + tag)
    affected = proposed.get_by_role("row").filter(has_text=re.compile("^" + re.escape(prefix) + " "))
    regressions = affected.count() - 1
    assert 0 <= regressions < total
    expected = f"Candidate {total-regressions}/{total} correct"
    if button("Compare versions").count():
        expect(button("Compare versions")).to_be_enabled()
        # Reopen the frozen input on a second screen. A decision there cannot
        # reject evidence that was measured after that screen was opened.
        frozen = re.search(r"frozen cases · [a-f0-9]+", proposed.inner_text()).group()
        other = page.context.new_page()
        try:
            other.goto("http://127.0.0.1:3000/?tab=agents", wait_until="domcontentloaded")
            other.get_by_text(target, exact=True).first.click()
            other.get_by_role("tab", name="Peer review", exact=True).click()
            held = other.get_by_role("region", name="Peer proposal")
            expect(held).to_contain_text(frozen)
            expect(held.get_by_role("button", name="Compare versions")).to_be_visible()
            button("Compare versions").click()
            expect(proposed).to_contain_text(expected)
            held.get_by_role("button", name="Reject proposal").click()
            expect(other.get_by_text("Review changed or evidence unavailable.", exact=False)).to_be_visible()
            expect(held).to_contain_text(expected)
            expect(held).to_contain_text(frozen)
            print("Verified", name, "stale rejection blocked", flush=True)
        finally:
            other.close()
    expect(proposed).to_contain_text(expected)
    expect(proposed).to_contain_text(f"Active {total-1}/{total} correct")
    expect(proposed).to_contain_text(f"{regressions} regression" + ("" if regressions == 1 else "s"))
    proposed.get_by_text("Active instructions", exact=True).click()
    shot("L06", "frozen-comparison")
    button("Reject proposal").click()
    expect(proposed).to_contain_text("Active revision unchanged")
    expect(button("Reject proposal")).to_have_count(0)
    shot("L06", "rejected")

    for i, (label, unit, minutes) in enumerate(corrections):
        if learning.get_by_text("Learning proposal", exact=True).is_visible():
            break
        if i == 0 and learning.get_by_text("First correction", exact=True).is_visible():
            continue
        chooser = learning.get_by_role("combobox", name="Missing unit")
        chooser.click()
        page.get_by_role("option", name=re.compile("^" + re.escape(label) + " ")).first.click()
        learning.get_by_label("Suggested unit", exact=True).fill(unit)
        learning.get_by_label("Minutes saved per review").fill(str(minutes))
        button("Record correction").click()
        expect(learning).to_contain_text("First correction" if i == 0 else "Learning proposal")
    expect(learning).to_contain_text("2 corrections")
    expect(learning).to_contain_text("Estimated saving of 8 min")
    for label, unit, _ in corrections:
        expect(learning).to_contain_text(label)
        expect(learning).to_contain_text(unit)
    learning.scroll_into_view_if_needed()
    shot("L11", "grouped-corrections")
    button("Dismiss opportunity").click()
    expect(learning).to_contain_text("No run started")
    go()
    assert initial == open_target()
    expect(proposed).to_contain_text("Active revision unchanged")
    expect(proposed).to_contain_text(expected)
    expect(learning).to_contain_text("No run started")
    expect(button("Dismiss opportunity")).to_have_count(0)
    learning.scroll_into_view_if_needed()
    shot("L11", "dismissed-on-reopen")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--tag", default="retail1", help="Tag passed to verify_mission_sessions_ui.py")
    args = parser.parse_args()
    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, executable_path=os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"))
        context = browser.new_context(viewport={"width": 1490, "height": 1150})
        context.set_default_timeout(15000)
        expect.set_options(timeout=15000)
        page = context.new_page()
        try:
            for name, measure, unit, other, other_unit in [
                ("theLook", "Returns count", "returned order items", "Returned purchases", "distinct orders"),
                ("Northwind", "Freight total", "freight in source currency", "Order freight", "source currency"),
            ]:
                omit = f"{measure} {args.tag}"
                exercise(page, out, name, f"Exclude {measure.lower()}.", omit,
                         [(omit, unit, 3), (other, other_unit, 5)], args.tag)
        except Exception:
            print(page.locator("body").inner_text()[-2300:])
            raise
        finally:
            context.close()
            browser.close()
