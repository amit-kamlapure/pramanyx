"""Exercise A06–A08 on disposable local training data, exclusively through the product UI."""
import argparse
import os
import re
from pathlib import Path
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from verify_worker_sessions_ui import LOCAL, METRICS, UNPRICED, URL, button, choose


def saved_inputs(page, connection):
    """Prefer existing sample series. Only create a new one on an unpriced local pair."""
    page.goto(URL, wait_until="domcontentloaded", timeout=60000)
    choose(page, "Connection", connection)
    form = page.get_by_role("region", name="New job")
    board = page.get_by_role("region", name="My jobs")
    studio = page.get_by_role("region", name="Workflow studio")
    metric, value = METRICS[connection]
    label = metric.split(" · ")[0]
    expect(form).to_contain_text(UNPRICED)
    expect(page.locator("main")).to_contain_text("Local SQLite queue")
    expect(board).to_be_visible()
    rows = board.get_by_role("row").filter(has_text="Succeeded").filter(has_text=label)
    for row in rows.all():
        if "Withheld" in row.inner_text():
            continue
        title = row.get_by_role("button").inner_text()
        button(board, title).click()
        if button(studio, "Open workflow studio").is_visible():
            button(studio, "Open workflow studio").click()
            expect(button(studio, "Generate workflow")).to_be_visible()
            if "No active revision" in studio.inner_text() and not studio.get_by_role("table").count():
                return title, value
    start = button(page, "Start local workers")
    if start.is_visible():
        expect(page.locator("main")).to_contain_text("0 workers online · Local SQLite queue", timeout=25000)
        expect(page.locator("main")).to_contain_text("Development only · Start two workers")
        start.click()
    expect(page.locator("main")).to_contain_text(LOCAL)
    expect(page.locator("main")).to_contain_text("2 workers online", timeout=30000)
    expect(page.get_by_role("combobox", name="Approved metric")).to_contain_text(metric)
    expect(form).to_contain_text(UNPRICED)
    choose(page, "Samples", "2")
    old = board.locator('button[aria-pressed="true"]')
    previous = old.inner_text() if old.count() else ""
    button(form, "Queue job").click()
    if previous:
        expect(old).not_to_have_text(previous)
    expect(button(studio, "Open workflow studio")).to_be_visible(timeout=40000)
    button(studio, "Open workflow studio").click()
    return old.inner_text(), value


def exercise(page, out, connection, live_model=None):
    title, value = saved_inputs(page, connection)
    scope = page.get_by_role("region", name="Workflow studio")
    print(connection, title, "saved input", value, flush=True)

    def click(name):
        button(scope, name).click()

    def fill(name, text):
        scope.get_by_label(name, exact=True).fill(text)

    def see(text):
        expect(scope).to_contain_text(text)

    def shot(label):
        scope.scroll_into_view_if_needed()
        page.screenshot(path=out / f"{label}-{connection.lower()}.png")
        print(connection, label, flush=True)

    def reopen():
        page.reload(wait_until="domcontentloaded", timeout=60000)
        button(page.get_by_role("region", name="My jobs"), title).click()
        click("Open workflow studio")

    see(str(value))
    # A model call requires an explicit opt-in and the expected binding.
    choose(page, "Workflow author", "Coworker")
    fill("Workflow goal", "Warn if the highest observation exceeds 50")
    expect(button(scope, "Ask agent to draft")).to_be_visible()
    expect(scope).to_contain_text(re.compile("Usage may incur charges|No governed model available"))
    shot("A06-agent-authoring")
    choose(page, "Workflow author", "Local rule planner")
    fill("Workflow goal", "Send a message")
    click("Generate workflow")
    see("Choose any, every, latest or average")
    for n, goal, outcome in [(1, "Flag any above 50", "Needs review"), (2, "Flag average below 10", "Within rule")]:
        if n == 1 and live_model:
            choose(page, "Workflow author", "Coworker")
            expect(scope).to_contain_text(f"One request to {live_model} sends")
            fill("Workflow goal", "Flag if the maximum observed value is above 50")
            click("Ask agent to draft")
            expect(button(scope, "Test v1")).to_be_visible(timeout=75000)
            expect(scope).to_contain_text(live_model)
            shot("A06-live-draft")
            choose(page, "Workflow author", "Local rule planner")
        else:
            fill("Workflow goal", goal)
            click("Generate workflow")
        expect(button(scope, f"Activate v{n}")).to_be_disabled()
        click(f"Test v{n}")
        see(f"{value} · {outcome}")
        click(f"Activate v{n}")
        see(f"Active revision {n}")
    click("Run to checkpoint")
    see("Pinned v2 · Checkpoint saved")
    click("Roll back to v1")
    see("Active revision 1")
    see("Pinned v2 · Checkpoint saved")
    shot("A06-pinned-rollback")

    click("Authorize for 60 seconds")
    click("Expire access")
    see("Access expired")
    click("Restore checkpoint")
    see("Restore denied")
    shot("A07-expired-access")
    reopen()
    see("Pinned v2 · Checkpoint saved")
    click("Restore checkpoint")
    see("Restore denied")
    click("Authorize for 60 seconds")
    expect(button(scope, "Expire access")).to_be_visible()
    click("Restore checkpoint")
    see("Pinned v2 · Within rule")
    see("Restored and completed")
    shot("A07-isolated-restore")

    click("App generator")
    click("Generate app")
    name = connection + " review " + uuid4().hex[:6]
    note = "Reconcile against the approved " + connection + " metric."
    fill("App title", name)
    fill("Canvas note", note)
    click("Review app changes")
    expect(button(scope, "Release to my Apps")).to_be_enabled()
    fill("App title", name + " changed")
    expect(button(scope, "Release to my Apps")).to_have_count(0)
    fill("App title", name)
    click("Release to my Apps")
    see("Private release 1 · " + name)
    fill("App title", name + " detail")
    choose(page, "Metric display", "Table")
    fill("Canvas note", "Check the latest measurement before sharing.")
    click("Review app changes")
    see("figure → table")
    shot("A08-review-diff")
    click("Release to my Apps")
    see("Private release 2 · " + name + " detail")
    shot("A08-private-release")
    click("Roll back app to 1")
    see("Private release 3 · " + name)
    see("Restored from release 1")
    reopen()
    click("App generator")
    see("Restored from release 1")
    expect(scope.get_by_label("App title", exact=True)).to_have_value(name)
    expect(scope.get_by_label("Canvas note", exact=True)).to_have_value(note)
    shot("A08-rollback")
    with page.expect_popup(timeout=30000) as popup:
        scope.get_by_role("link", name="Open in Apps").click()
    app = popup.value
    try:
        expect(app.get_by_text(note, exact=False).first).to_be_visible(timeout=60000)
        expect(app.get_by_test_id("shaped-figure")).to_contain_text(f"{value:,.0f}")
        expect(app.get_by_test_id("query-view-said")).to_contain_text("Saved sample · " + title.split(" · ")[-1])
        print(connection, "opened native canvas", name, flush=True)
        app.screenshot(path=out / f"A08-native-canvas-{connection.lower()}.png")
    except Exception:
        print(app.locator("body").inner_text()[-1400:])
        app.screenshot(path=out / "A08-native-error.png")
        raise
    finally:
        app.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--live-model", help="Use this exact provider/model for the first draft on each sample")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"))
        context = browser.new_context(viewport={"width": 1440, "height": 1080})
        page = context.new_page()
        page.set_default_timeout(12000)
        expect.set_options(timeout=12000)
        try:
            for name in METRICS:
                exercise(page, args.out, name, args.live_model)
        except Exception:
            print(page.locator("body").inner_text()[-1200:])
            page.screenshot(path=args.out / "A06-studio-error.png")
            raise
        finally:
            context.close()
            browser.close()
