"""UI-only regression in the disposable localhost training clone. No API calls or profile changes.

Run once with --tag NAME, and repeat with --tag NAME --reopen after restarting the API.
Requires the All tools profile and a Catalog renewal review with a saved rule.
"""

import argparse
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


def exercise(page, out, tag, sections, reopen, retail=False, port=3000):
    page.set_default_timeout(9000)

    def go(tab):
        page.goto(f"http://127.0.0.1:{port}/?tab=" + tab, timeout=60000)

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def click(name):
        button(name).click()

    def fill(name, value):
        page.get_by_label(name, exact=True).fill(value)

    def see(text):
        expect(page.get_by_text(text, exact=False).first).to_be_visible(timeout=12000)

    def shot(name):
        page.screenshot(path=out / ("mission-" + name + ".png"), animations="disabled")
        print("Verified", name, tag, flush=True)

    if "memory" in sections:
        go("memory")
        yours = page.get_by_test_id("memory-yours")
        code = "currency" + tag
        first = f"Use EUR for theLook {code}"
        last = f"Use USD for Northwind {code}"

        def action(text, name):
            yours.get_by_text(text, exact=True).first.locator("../..").get_by_role(
                "button", name=name
            ).click()

        def search(query):
            fill("Search active memories", query)
            click("Rebuild index and search")
            return yours.get_by_text("Top active matches", exact=False)

        if not reopen:
            fill("Personal preference", first)
            click("Remember")
            action(first, "Correct")
            fill("Personal preference", last)
            click("Save correction")
            active = search(code)
            expect(active).to_contain_text(last)
            expect(active).not_to_contain_text(first)
            action(last, "Expire")
            page.get_by_test_id("memory-confirm-go").click()
            see("Expired. Kept in history.")
        expect(search(code)).to_contain_text("No active matches")
        page.get_by_test_id("yours-show-withdrawn").click()
        for text in [first, last]:
            expect(
                yours.get_by_test_id("yours-withdrawn-row").filter(has_text=text).first
            ).to_be_visible()
        yours.scroll_into_view_if_needed()
        shot("memory")

    if "agents" in sections:
        for connection in ("theLook", "Northwind"):
            label = "Returns count" if connection == "theLook" else "Freight total"
            expected = "60" if connection == "theLook" else "64,942.69"
            if retail and not reopen:
                from year_one import governance as g

                go("catalog")
                g._metrics(page, connection)
                metric = "steward_orders_" + uuid4().hex[:8]
                query = (
                    f"SELECT COUNT(*) AS {metric} FROM thelook.order_items WHERE status = 'Returned'"
                    if connection == "theLook"
                    else f"SELECT SUM(Freight) AS {metric} FROM Orders"
                )
                click("Add metric")
                g._create(
                    page,
                    page.get_by_role("dialog", name="New metric"),
                    metric,
                    label + " " + tag,
                    "",
                    statement=query,
                )
                g._approve(page, metric)
            go("agents")
            name = f"{connection} review {tag}"
            note = f"Internal review only {tag} {connection}"
            if not reopen:
                button("+ Create agent").last.click()
                click("Skip — start from a pack instead")
                click("Start from scratch")
                dialog = page.get_by_role("dialog")
                dialog.get_by_label("Name", exact=True).fill(name)
                dialog.get_by_role("combobox").first.click()
                page.get_by_role("option", name=connection, exact=True).click()
                click("Continue")
                fill("Instructions", "Review approved metrics and report their units.")
                click("Continue")
                click("Create agent")
                click("Skip — the agent is already created")
            else:
                page.get_by_text(name, exact=True).first.click()
            page.get_by_role("tab", name="Runs", exact=True).click()
            instance = f"{connection} monthly {tag}"
            if not reopen:
                expect(button("Pin new instance")).to_be_disabled()
                fill("Instance name", instance)
                click("Pin new instance")
                if retail:
                    page.get_by_role("combobox", name="Session task").click()
                    page.get_by_role(
                        "option", name=re.compile("^" + label + " " + tag)
                    ).click()
                fill("Operator note", note)
                click("Run session")
                click("Operator transcript")
                see(note)
                click("Hide transcript")
                click("Publish result")
            see(instance)
            if retail:
                expect(
                    page.get_by_text(
                        re.compile(r"steward_orders_[0-9a-f]+ · " + re.escape(expected))
                    )
                ).to_have_count(2)
            else:
                expect(
                    page.get_by_text("available approved metrics", exact=False)
                ).to_have_count(2)
            expect(page.get_by_text(note, exact=False)).to_have_count(0)
            session = page.get_by_text(
                re.compile(r"Session [a-f0-9]{12} · Revision")
            ).first.inner_text()
            revision = session.split("Revision ")[-1]
            expect(
                page.get_by_role("combobox", name="Instance", exact=True)
            ).to_contain_text(revision)
            print(connection, session, flush=True)
            if reopen:
                click("Operator transcript")
                see(note)
                click("Hide transcript")
            shot(("reopened-" if reopen else "sessions-") + connection)
            if not reopen:
                # Test only the agent just created by this run. Change its governing
                # instructions, then restore the original for the restart check.
                def change_instructions(instructions):
                    page.get_by_role("tab", name="Setup", exact=True).click()
                    page.get_by_placeholder(re.compile("Standing guidance")).fill(
                        instructions
                    )
                    click("Save changes")
                    expect(button("Save changes")).to_be_enabled()
                    page.get_by_role("tab", name="Runs", exact=True).click()

                change_instructions("Check only approved measures with explicit units.")
                see("Definition changed. Pin a new instance")
                expect(button("Run session")).to_have_count(0)
                expect(button("Publish result")).to_have_count(0)
                expect(button("Operator transcript")).to_have_count(0)
                see("Result withheld")
                see("No results visible")
                shot("withheld-" + connection)
                change_instructions("Review approved metrics and report their units.")
                expect(button("Publish result")).to_be_visible()

    if "history" in sections:
        go("missions")
        name = f"Review Acme renewal {tag}"
        if reopen:
            page.get_by_text(name, exact=True).first.click()
        else:
            click("Write a mission")
            page.locator("#mi-name").fill(name)
            page.locator("#mi-metric").fill("Retention")
            page.locator("#mi-name").click()
            click("Write it")
            click("Link work")
            expect(button("Run review and link inquiry")).to_be_disabled()
            picker = page.get_by_role("combobox", name="Catalog review")
            for conn in ("theLook", "Northwind"):
                picker.click()
                option = page.get_by_role("option", name=re.compile("^" + conn + " · "))
                if option.count():
                    option.first.click()
                    click("Run review and link inquiry")
                    # A configured review can still be outside the mission.
                    # Both refusals must leave the history unlinked.
                    expect(page.get_by_role("alert").filter(has_text=re.compile(
                        r"^(Set a review rule in Catalog first|Review uses connections outside this mission\.)"
                    ))).to_be_visible(timeout=12000)
                    expect(
                        page.get_by_text("· run review-", exact=False)
                    ).to_have_count(0)
                else:
                    page.keyboard.press("Escape")
            picker.click()
            page.get_by_role(
                "option", name=re.compile("Acme.*Renewal", re.I)
            ).first.click()
            click("Run review and link inquiry")
            see("· run review-")
            page.get_by_role("combobox", name="Decision source").click()
            page.get_by_role("option", name=re.compile("Cite run review-")).click()
            fill("Decision taken", "Keep renewal under internal review")
            fill("Review on", datetime.now(timezone.utc).date().isoformat())
            click("Record decision")
            click("Open decision")
            click("Open full page")
            page.locator("#out-why").fill("No settled renewal result yet")
            click("Book the outcome")
            expect(page.locator("#out-why")).to_have_count(0)
            see("No settled renewal result yet")
            go("missions")
            page.get_by_text(name, exact=True).first.click()
        see("measured against version")
        rows = page.locator(".aug-item.aug-fs-sm")
        kinds = ("mission", "inquiry", "run", "decision", "outcome")
        trace = {kind: rows.filter(has_text=f"· {kind} ").first for kind in kinds}
        ids = {kind: row.locator("strong").inner_text() for kind, row in trace.items()}
        assert len(set(ids.values())) == len(kinds), ids
        for source, target in zip(kinds[1:-1], kinds[2:]):
            expect(trace[target]).to_contain_text("linked to " + ids[source])
        expect(trace["run"]).to_contain_text("Acme")
        print("Mission trace", ids, flush=True)
        see("· run review-")
        see("Keep renewal under internal review")
        shot("history")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path, nargs="?", default=Path("../Business-Fabric"))
    parser.add_argument("--port", type=int, choices=(3000, 3230), default=3000)
    parser.add_argument("--tag", default=uuid4().hex[:6])
    parser.add_argument("--only", choices=("history", "agents", "memory"))
    parser.add_argument(
        "--retail-metrics",
        action="store_true",
        help="Create and approve two one-statement fixtures in the disposable year-one clone",
    )
    parser.add_argument("--reopen", action="store_true")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    print("Training run", args.tag, flush=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
        )
        context = browser.new_context(viewport={"width": 1440, "height": 970})
        page = context.new_page()
        try:
            exercise(
                page,
                args.out,
                args.tag,
                [args.only] if args.only else ["history", "agents", "memory"],
                args.reopen,
                args.retail_metrics,
                args.port,
            )
        except Exception:
            print(page.locator("body").inner_text()[:1700])
            page.screenshot(path="/tmp/mission-ui-error.png")
            raise
        finally:
            context.close()
            browser.close()
