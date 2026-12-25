"""Run and reopen L10 reports on the disposable training installation in Settings."""
import argparse
import os
import re
from decimal import Decimal
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from verify_worker_sessions_ui import LOCAL, METRICS, UNPRICED, URL, button, choose


def select_job(page, connection):
    page.goto(URL.replace("tab=schedules&layer=checks", "tab=settings&layer=processing"), wait_until="domcontentloaded", timeout=60000)
    choose(page, "Connection", connection)
    form = page.get_by_role("region", name="New job")
    board = page.get_by_role("region", name="My jobs")
    expect(form).to_contain_text(UNPRICED)
    expect(page.locator("body")).to_contain_text("Local SQLite queue")
    metric, expected = METRICS[connection]
    label = metric.split(" · ")[0]
    panel = page.get_by_role("region", name="Local scale trial")
    for row in board.get_by_role("row").filter(has_text="Succeeded").filter(has_text=label).all():
        if "Withheld" in row.inner_text():
            continue
        row.get_by_role("button").click()
        if panel.is_visible():
            break
    else:
        # Only when the training board lacks a reusable receipt, request one
        # approved local sample. No scripts or API calls seed the board.
        start = button(page, "Start local workers")
        if start.is_visible():
            expect(page.locator("body")).to_contain_text("Development only · Start two workers")
            start.click()
        expect(page.locator("body")).to_contain_text(LOCAL)
        expect(page.locator("body")).to_contain_text("2 workers online", timeout=30000)
        page.goto(URL, wait_until="domcontentloaded", timeout=60000)
        choose(page, "Connection", connection)
        field = form.get_by_role("combobox", name="Approved metric")
        approved = re.compile("^" + re.escape(metric) + r" · v[1-9]\d*$")
        if not approved.fullmatch(field.inner_text().strip()):
            field.click()
            page.get_by_role("option", name=approved).first.click()
        expect(field).to_have_text(approved)
        choose(page, "Automatic retries", "Off")
        button(form, "Queue job").click()
        expect(page.get_by_role("region", name="Job details").get_by_role("status").first).to_have_text(
            "Succeeded", timeout=45000)
        button(page, "Background processing").click()
        expect(panel).to_contain_text(connection + " · " + label, timeout=45000)
    title = board.locator('button[aria-pressed="true"]').inner_text()
    expect(panel).to_contain_text(connection + " · " + title)
    details = page.get_by_role("region", name="Job details")
    values = details.get_by_role("table").locator("tbody tr").all()
    assert max(Decimal(row.get_by_role("cell").last.inner_text()) for row in values) == expected
    return title, panel, expected


def exercise(page, connection, out):
    title, panel, expected = select_job(page, connection)
    button(panel, "Run scale trial").click()
    expect(panel).to_contain_text("All checks passed", timeout=120000)
    expect(panel).to_contain_text("Unpriced")
    timing = panel.get_by_role("region", name="Wake latency")
    checks = panel.get_by_role("region", name="Retry and isolation checks")
    cost = panel.get_by_role("region", name="Local resource cost")
    expect(panel).to_contain_text("Single-host test")
    for table in (timing, checks, cost):
        expect(table.locator("tbody tr")).to_have_count(4)
    for i, size in enumerate((256, 2048, 16384, 1_000_000)):
        cells = timing.locator("tbody tr").nth(i).get_by_role("cell").all_inner_texts()
        wakes = 2000 if size == 1_000_000 else size // 8
        count = f"{wakes:,}"
        assert cells[:3] == [f"{size:,}", count, f"{size - wakes:,}"]
        p50, p95, elapsed = (float(v.replace(",", "")) for v in cells[3:])
        assert 0 < p50 <= p95 <= elapsed
        usage = cost.locator("tbody tr").nth(i).get_by_role("cell").all_inner_texts()
        assert usage[:2] == [cells[0], cells[0]]
        assert len(set(map(int, usage[2].split(" / ")))) == 2
        assert all(float(v.replace(",", "")) > 0 for v in usage[3:])
        actions = checks.locator("tbody tr").nth(i).get_by_role("cell").all_inner_texts()
        assert actions[0] == cells[0] and Decimal(actions[1]) == expected
        assert actions[2:] == [count, count, "0", f"{count} / {count}"]
    saved = panel.inner_text()
    print(saved, flush=True)
    page.reload(wait_until="domcontentloaded", timeout=60000)
    button(page.get_by_role("region", name="My jobs"), title).click()
    expect(panel).to_contain_text(connection + " · " + title)
    button(panel, "View last trial").click()
    expect(panel).to_contain_text("All checks passed")
    assert panel.inner_text() == saved
    page.mouse.move(2, 2)
    panel.screenshot(path=out / f"L10-{connection}-saved-scale-trial.png", animations="disabled")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    out = parser.parse_args().out
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"))
        page = browser.new_page(viewport={"width": 1440, "height": 1440}, device_scale_factor=1.5)
        page.set_default_timeout(20000)
        expect.set_options(timeout=20000)
        try:
            for name in METRICS:
                exercise(page, name, out)
        except Exception:
            print(page.locator("body").inner_text()[-1800:])
            raise
        finally:
            browser.close()
