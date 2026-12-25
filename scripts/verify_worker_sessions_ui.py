"""Exercise the disposable training installation's private worker board through the UI only.

Run with .venv/bin/python scripts/verify_worker_sessions_ui.py ../Business-Fabric
Requires local development mode, schedulers off, unpriced metrics and two worker slots.
"""

import argparse
import os
import re
from decimal import Decimal
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

URL = "http://127.0.0.1:3000/?tab=schedules&layer=checks"
LOCAL = "Two local worker threads started · Schedulers off"
UNPRICED = "No read price configured."
METRICS = {
    "theLook": ("Returned items · thelook", Decimal("60")),
    "Northwind": ("Order freight · Default dataset", Decimal("64942.69")),
}


def button(scope, name):
    return scope.get_by_role("button", name=name, exact=True)


def choose(page, name, value):
    field = page.get_by_role("combobox", name=name, exact=True)
    if field.inner_text().strip() != value:
        field.click()
        page.get_by_role("option", name=value, exact=True).click()
    expect(field).to_have_text(value)


def ensure_processing(page, connection, *, disposable=False):
    """Use the deployment admin panel to inspect capacity or start the local test pair."""
    choose(page, "Connection", connection)
    button(page, "Background processing").click()
    expect(page.get_by_role("region", name="Background processing panel")).to_be_visible()
    expect(page.locator("body")).to_contain_text("Local SQLite queue")
    start = button(page, "Start local workers")
    if start.is_visible():
        expect(page.locator("body")).to_contain_text("0 workers online · Local SQLite queue", timeout=25000)
        expect(page.locator("body")).to_contain_text("Development only · Start two workers")
        start.click()
    if disposable:
        expect(page.locator("body")).to_contain_text(LOCAL)
        expect(page.locator("body")).to_contain_text("2 workers online", timeout=30000)
    else:
        expect(page.get_by_text(re.compile(r"^[1-9]\d* workers? online$"))).to_be_visible(timeout=30000)
    page.go_back()
    expect(page.get_by_role("combobox", name="Connection", exact=True)).to_have_text(connection)
    expect(page.get_by_role("button", name="Queue job", exact=True)).to_be_visible()


def reject_late_resume(page, stopped, out, connection):
    details = page.get_by_role("region", name="Job details")
    status = details.get_by_role("status").first
    # Race two real tabs deterministically. Only delay transport of the UI's own
    # Resume click. No API client, request edits, response stubs or synthetic jobs.
    late = page.context.new_page()
    try:
        late.goto(page.url, wait_until="domcontentloaded", timeout=60000)
        button(late.get_by_role("region", name="My jobs"), stopped).click()
        stale = late.get_by_role("region", name="Job details")
        expect(stale.get_by_role("status").first).to_have_text("Manual")
        expect(stale).to_contain_text("Saved samples · 2 / 4")
        expect(late.get_by_role("region", name="New job")).to_contain_text(UNPRICED)
        delayed = []
        late.route("**/cloud-workers/*/jobs/*/control", lambda route: delayed.append(route), times=1)
        button(stale, "Resume").click()
        expect(button(stale, "Resume")).to_be_disabled()
        button(details, "Stop session").click()
        expect(status).to_have_text("Stopped")
        expect(details.get_by_role("button")).to_have_count(0)
        assert len(delayed) == 1
        delayed[0].continue_()
        refusal = late.get_by_text("Session changed or finished. Refresh before retrying.", exact=True)
        expect(refusal).to_be_visible()
        expect(stale.get_by_role("status").first).to_have_text("Stopped")
        expect(stale.get_by_role("button")).to_have_count(0)
        late.screenshot(path=out / f"worker-{connection.lower()}-stale.png")
        print(connection, stopped, "late Resume rejected", flush=True)
    finally:
        late.close()


def exercise(page, out, connection):
    page.goto(URL, wait_until="domcontentloaded", timeout=60000)
    source = page.get_by_role("combobox", name="Connection", exact=True)
    retry = button(page, "Retry connection")
    expect(source.or_(retry)).to_be_visible(timeout=30000)
    if retry.is_visible():
        retry.click()
    expect(source).to_be_visible(timeout=30000)
    ensure_processing(page, connection, disposable=True)
    form = page.get_by_role("region", name="New job")
    board = page.get_by_role("region", name="My jobs")
    details = page.get_by_role("region", name="Job details")
    selected = board.locator('button[aria-pressed="true"]')
    status = details.get_by_role("status").first
    metric = page.get_by_role("combobox", name="Approved metric")
    label, expected_value = METRICS[connection]
    approved = re.compile(r"^" + re.escape(label) + r" · v[1-9]\d*$")
    expect(metric).to_be_visible()
    if not approved.fullmatch(metric.inner_text().strip()):
        metric.click()
        page.get_by_role("option", name=approved).first.click()
    expect(metric).to_have_text(approved)
    expect(form).to_contain_text(UNPRICED)
    # 1 unpriced + (3 + 2) handoff + (4 + 1) takeover + 3 revoked + 2 limited.
    budget = re.search(r"(\d+) / (\d+) organisation reads reserved", page.locator("body").inner_text())
    if not budget or int(budget[2]) - int(budget[1]) < 16:
        raise RuntimeError("The connection needs 16 available hourly reservations to run this test.")
    print(connection, metric.inner_text(), LOCAL, flush=True)

    def shot(label):
        details.scroll_into_view_if_needed()
        page.screenshot(path=out / f"worker-{connection.lower()}-{label}.png")
        print(connection, selected.inner_text(), label, status.inner_text(), flush=True)

    def queue(samples, *, limit="", spend=""):
        previous = selected.inner_text() if selected.count() else None
        choose(page, "Samples", str(samples))
        form.get_by_label("Read limit", exact=True).fill(limit)
        form.get_by_label("Spend limit (USD)", exact=True).fill(spend)
        if spend:
            expect(form).to_contain_text("A dollar limit blocks all reads here.")
        expect(form).to_contain_text(UNPRICED)
        expect(metric).to_have_text(approved)
        button(form, "Queue job").click()
        if previous:
            expect(selected).not_to_have_text(previous)
        expect(selected).to_have_text(re.compile(r" · [a-f0-9]{6}$"))
        title = selected.inner_text()
        expect(details).to_contain_text("Session " + title.split(" · ")[-1])
        expect(details).to_contain_text("Read approved metric · Recipient")
        expect(details).to_contain_text("(private board) · Evidence v")
        return title

    def saved(n, total):
        expect(details).to_contain_text(f"Saved samples · {n} / {total}", timeout=30000)
        rows = details.locator("tbody tr")
        expect(rows).to_have_count(n)
        return [row.get_by_role("cell").all_inner_texts() for row in rows.all()]

    def reopen(title, expected):
        page.reload(wait_until="domcontentloaded", timeout=60000)
        expect(page.get_by_role("combobox", name="Connection")).to_have_text(connection)
        button(board, title).click()
        expect(selected).to_have_text(title)
        expect(status).to_have_text(expected)

    # Fail closed on unknown prices. An invalid amount cannot be submitted at all.
    form.get_by_label("Spend limit (USD)", exact=True).fill("0.0000001")
    expect(button(form, "Queue job")).to_be_disabled()
    queue(1, spend="0.01")
    expect(status).to_have_text("Blocked", timeout=30000)
    expect(details).to_contain_text("No price available to enforce the spending limit.")
    expect(details).to_contain_text("0 / 3 reads used")
    saved(0, 1)
    shot("unpriced")

    # Pause at a durable checkpoint. Reopen before handing off to the other worker.
    title = queue(3)
    first = saved(1, 3)[0]
    button(details, "Pause").click()
    expect(status).to_have_text("Paused")
    reopen(title, "Paused")
    assert saved(1, 3) == [first]
    button(details, "Resume on another worker").click()
    expect(status).to_have_text("Succeeded", timeout=35000)
    rows = saved(3, 3)
    assert rows[0] == first
    assert [row[0] for row in rows] == ["1", "2", "3"]
    attempts = [" · ".join(row[2:-1]).split(" · ") for row in rows]
    assert [a[0] for a in attempts] == ["1", "2", "2"]
    assert attempts[0][1] != attempts[1][1] == attempts[2][1]
    assert all(Decimal(row[-1]) == expected_value for row in rows), rows
    expect(details).to_contain_text("3 / 9 reads used")
    print(connection, "checkpoints", rows, flush=True)
    shot("handoff")

    # Single-step takeover must return to manual control, even across refresh.
    stopped = queue(4)
    saved(1, 4)
    button(details, "Take over").click()
    expect(status).to_have_text("Manual")
    button(details, "Run one step").click()
    manual = saved(2, 4)
    expect(status).to_have_text("Manual")
    expect(details).to_contain_text("Waiting for your next step.")
    shot("takeover")
    reject_late_resume(page, stopped, out, connection)

    revoked = queue(3)
    original = saved(1, 3)
    button(details, "Revoke grant").click()
    expect(status).to_have_text("Revoked")
    expect(details).to_contain_text("Delegated authority · Revoked")
    expect(details.get_by_role("button")).to_have_count(0)
    shot("revoked")

    queue(2, limit="1")
    expect(status).to_have_text("Blocked", timeout=30000)
    expect(details).to_contain_text("Delegated read limit reached.")
    expect(details).to_contain_text("1 / 1 reads used")
    assert saved(1, 2)[0][-1] == first[-1]
    shot("limited")

    # More than one sampling interval has elapsed. Reopen the original sessions by ID.
    reopen(revoked, "Revoked")
    assert saved(1, 3) == original
    reopen(stopped, "Stopped")
    assert saved(2, 4) == manual
    expect(details.get_by_role("button")).to_have_count(0)
    shot("stopped")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"))
        context = browser.new_context(viewport={"width": 1440, "height": 1170})
        page = context.new_page()
        page.set_default_timeout(10000)
        expect.set_options(timeout=10000)
        try:
            for name in METRICS:
                exercise(page, args.out, name)
        except Exception:
            print(page.locator("body").inner_text()[-2000:])
            page.screenshot(path=args.out / "worker-failure.png")
            raise
        finally:
            context.close()
            browser.close()
