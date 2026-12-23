"""Check save, reopen, reapproval, fresh execution and removal against the isolated retail app."""

import argparse
import os
import re
from pathlib import Path
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


def verify(page, out, conn, name, goal, value, metrics, port=3230):
    def click(label):
        page.get_by_role("button", name=label, exact=True).click()

    title = name + " review " + uuid4().hex[:6]
    page.goto(f"http://127.0.0.1:{port}/team?conn=" + conn, timeout=60000)
    for metric in metrics:
        expect(page.get_by_text(metric, exact=True)).to_be_visible(timeout=30000)
    page.get_by_label("Team goal").fill(goal)
    click("Plan tasks")
    expect(page.get_by_text("Review team plan", exact=True)).to_be_visible(timeout=120000)
    tasks = page.get_by_role("article")
    expect(tasks).to_have_count(2)
    assignments = tasks.all_text_contents()
    run_id = page.get_by_text(re.compile(r"^Run · "))
    original = run_id.text_content()
    click("Save team")
    page.get_by_label("Team name").fill(title)
    click("Save plan")
    expect(page.get_by_text("Team saved", exact=True)).to_be_visible()
    page.reload()
    row = page.get_by_text(title, exact=True).locator("..")
    expect(row).to_contain_text("Private")
    page.screenshot(path=out / f"{name}-saved.png", full_page=True)
    row.get_by_role("button", name="Review plan").click()
    expect(page.get_by_text(title + " · Saved plan", exact=True)).to_be_visible()
    expect(run_id).not_to_have_text(original)
    assert tasks.all_text_contents() == assignments, "Saved assignments changed on reopen"
    expect(page.locator('article[data-state="pending"]')).to_have_count(2)
    expect(page.get_by_text("View evidence", exact=True)).to_have_count(0)
    expect(page.get_by_text(goal, exact=True)).to_be_visible()
    expect(page.get_by_role("button", name="Run team")).to_be_enabled()
    expect(page.get_by_text("Working", exact=True)).to_have_count(0)
    page.screenshot(path=out / f"{name}-review.png", full_page=True)
    click("Run team")
    status = page.get_by_text(re.compile("^(Complete|Held|Interrupted|Stopped)$")).first
    expect(status).to_be_visible(timeout=210000)
    expect(status).to_have_text("Complete")
    expect(page.get_by_text("The reported numbers match.", exact=False)).to_be_visible()
    for metric in metrics:
        task = tasks.filter(has=page.get_by_text(metric, exact=True))
        expect(task).to_have_attribute("data-state", "done")
        expect(task).to_contain_text(re.compile(value), use_inner_text=True)
        task.get_by_text("View evidence", exact=True).click()
        expect(task.get_by_text("Verified plan ·", exact=False)).to_be_visible()
    print(name, title, "fresh run", run_id.text_content(), "both verified", metrics, flush=True)
    page.screenshot(path=out / f"{name}-completed.png", full_page=True)
    click("New goal")
    row.get_by_role("button", name="Remove").click()
    row.get_by_role("button", name="Confirm removal").click()
    expect(row).to_have_count(0)
    page.reload()
    expect(page.get_by_label("Team goal")).to_be_visible()
    expect(row).to_have_count(0)
    page.screenshot(path=out / f"{name}-removed.png", full_page=True)
    print("Verified", name, title, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--live-inference", required=True, action="store_true")
    parser.add_argument("--northwind", required=True)
    parser.add_argument("--thelook", required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--port", type=int, choices=(3000, 3230), default=3230)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"))
        failures = []
        for connection, source, first, second, expected in [
            (args.northwind, "Northwind", "Order freight", "Freight total", r"64,?942\.69"),
            (args.thelook, "theLook", "Returned items", "Returns count", r"\b60\b"),
        ]:
            metrics = (first, f"{second} {args.tag}")
            tab = browser.new_page()
            try:
                verify(tab, args.out, connection, source,
                       f"Independently verify the approved metrics {first} and {metrics[1]}. "
                       "Report both readings separately and check if they match.", expected, metrics, args.port)
            except Exception as exc:
                tab.screenshot(path=args.out / f"{source}-failure.png")
                print(source, str(exc)[:180], tab.locator("body").inner_text()[:450], flush=True)
                failures.append(source)
            finally:
                tab.close()
        browser.close()
        if failures:
            raise SystemExit(f"Team checks failed for {failures}")
