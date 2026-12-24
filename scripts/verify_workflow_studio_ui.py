"""Exercise A06–A08 on disposable local training data, exclusively through the product UI."""
import argparse
import os
import re
from pathlib import Path
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from verify_worker_sessions_ui import LOCAL, METRICS, UNPRICED, button, choose


def saved_inputs(page, connection, port):
    """Only write to a fresh, unpriced job selected by the queue receipt."""
    page.goto(f"http://127.0.0.1:{port}/?tab=workers", wait_until="domcontentloaded", timeout=60000)
    choose(page, "Connection", connection)
    form = page.get_by_role("region", name="New job")
    board = page.get_by_role("region", name="My jobs")
    studio = page.get_by_role("region", name="Workflow studio")
    metric, value = METRICS[connection]
    label = metric.split(" · ")[0]
    expect(form).to_contain_text(UNPRICED)
    expect(page.locator("body")).to_contain_text("Local SQLite queue")
    expect(board).to_be_visible()
    approved = page.get_by_role("combobox", name="Approved metric", exact=True)
    plan = re.compile(r"^" + re.escape(metric) + r" · v[1-9]\d*$")
    if not plan.fullmatch(approved.inner_text().strip()):
        approved.click()
        page.get_by_role("option", name=plan).first.click()
    expect(approved).to_have_text(plan)
    start = button(page, "Start local workers")
    if start.is_visible():
        expect(page.locator("body")).to_contain_text("0 workers online · Local SQLite queue", timeout=25000)
        expect(page.locator("body")).to_contain_text("Development only · Start two workers")
        start.click()
        expect(page.locator("body")).to_contain_text(LOCAL)
        expect(page.locator("body")).to_contain_text("2 workers online", timeout=30000)
    else:
        # A local installation with schedulers enabled already runs a queue consumer.
        expect(page.get_by_text(re.compile(r"^[1-9]\d* workers? online$"))).to_be_visible(timeout=30000)
    expect(page.get_by_role("combobox", name="Approved metric")).to_contain_text(metric)
    expect(form).to_contain_text(UNPRICED)
    choose(page, "Samples", "2")
    choose(page, "Automatic retries", "Off")
    selected = board.locator('button[aria-pressed="true"]')
    existing = set(board.get_by_role("button").all_inner_texts())
    button(form, "Queue job").click()
    expect(selected).to_have_text(re.compile("^" + re.escape(label) + r" · [a-f0-9]{6}$"))
    if existing:
        expect(selected).not_to_have_text(re.compile("^(?:" + "|".join(map(re.escape, existing)) + ")$"))
    title = selected.inner_text()
    if title in existing:
        raise RuntimeError("New job was not selected. Refusing to change an existing workflow.")
    print(connection, "queued", title, flush=True)
    row = board.get_by_role("row").filter(has=button(page, title))
    expect(row).to_contain_text("Succeeded", timeout=60000)
    expect(row).to_contain_text("2 / 2")
    expect(selected).to_have_text(title)
    button(studio, "Open workflow studio").click()
    expect(studio).to_contain_text("No active revision")
    expect(studio.get_by_role("table")).to_have_count(0)
    return title, value


def exercise(page, out, connection, live_model=None, port=3000, workflow_only=False):
    title, value = saved_inputs(page, connection, port)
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

    def revision(n):
        return scope.get_by_role("row").filter(has=button(page, f"Test v{n}"))

    see(f" · {value} · {value}")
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
    for n, goal, outcome in [(1, "Flag any above 50", "Needs review"), (2, "Flag average above 10", "Needs review")]:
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
        expect(revision(n)).to_contain_text("Untested")
        expect(button(scope, f"Activate v{n}")).to_be_disabled()
        click(f"Test v{n}")
        expect(revision(n)).to_contain_text(f"{value} · {outcome}")
        expect(button(scope, f"Activate v{n}")).to_be_enabled()
        shot(f"A06-tested-v{n}")
        click(f"Activate v{n}")
        see(f"Active revision {n}")
    if live_model:
        click("Improve v1")
        fill("Workflow goal", "Keep the maximum comparison but set the threshold to above 100000")
        click("Propose and test")
        expect(button(scope, "Evaluate v3")).to_be_disabled(timeout=90000)
        expect(button(scope, "Activate v3")).to_have_count(0)
        for sample in (1, 2):
            choose(page, f"Expected verdict after sample {sample} for v3", "Within rule")
        click("Evaluate v3")
        expect(button(scope, "Approve and activate v3")).to_be_enabled()
        see("Matched 0/2 → 2/2")
        expect(revision(3)).to_contain_text("Based on v1")
        expect(revision(3)).to_contain_text("maximum → above 100000 → verdict")
        expect(revision(3)).to_contain_text(live_model)
        expect(revision(3)).to_contain_text(f"{value} · Within rule")
        expect(revision(1)).to_contain_text(f"{value} · Needs review")
        see("Active revision 2")
        shot("A06-improvement")
    click("Run to checkpoint")
    see("Pinned v2 · Checkpoint saved")
    if live_model:
        click("Approve and activate v3")
        see("Active revision 3")
        expect(revision(3)).to_contain_text("v3 · Active")
        see("Pinned v2 · Checkpoint saved")
        shot("A06-improvement-approved")
    click("Roll back to v1")
    see("Active revision 1")
    see("Pinned v2 · Checkpoint saved")
    reopen()
    see("Active revision 1")
    see("Pinned v2 · Checkpoint saved")
    if live_model:
        expect(button(scope, "Roll back to v3")).to_be_enabled()
        expect(revision(3)).to_contain_text(f"{value} · Within rule")
    shot("A06-pinned-rollback")
    scope.get_by_text("Workflow history", exact=True).click()
    history = scope.locator("details").filter(has_text="Workflow history")
    if live_model:
        expect(history).to_contain_text("improve v3")
        expect(history).to_contain_text("evaluate v3")
        expect(history).to_contain_text("promote v3")
    expect(history).to_contain_text("rollback v1")
    shot("A06-history")
    scope.get_by_text("Workflow history", exact=True).click()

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
    see("Pinned v2 · Needs review")
    see("Restored and completed")
    shot("A07-isolated-restore")

    if workflow_only:
        return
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
    parser.add_argument("--port", type=int, default=3000)
    parser.add_argument("--workflow-only", action="store_true", help="Skip private app releases")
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
                exercise(page, args.out, name, args.live_model, args.port, args.workflow_only)
        except Exception:
            print(page.locator("body").inner_text()[-1200:])
            page.screenshot(path=args.out / "A06-studio-error.png")
            raise
        finally:
            context.close()
            browser.close()
