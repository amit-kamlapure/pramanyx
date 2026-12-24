"""Replay only the two known demo prompts from verify_routing_ui on a local Luna demo.

Creates private history reports. Requires --live-inference, consumes plan usage,
and does not change routing, publish an answer or create a recurring schedule.
"""

import argparse
import os
import re
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from verify_routing_ui import CASES


def verify(page, folder, label, connection):
    question = CASES[label][0]
    page.goto(f"http://127.0.0.1:3000/?tab=evals&layer=suites&conn={connection}")
    page.get_by_role("button", name="Review chat workload").click(timeout=45000)
    expect(page.get_by_label("Production connection", exact=True)).to_contain_text(label)
    checkbox = page.locator("label").filter(has=page.get_by_text(question, exact=True)).get_by_role("checkbox")
    expect(checkbox).to_be_visible(timeout=15000)
    checkbox.click()
    page.get_by_role("checkbox", name=re.compile("I reviewed these questions for sensitive")).click()
    results = page.get_by_role("region", name="Production results")
    selected = page.get_by_label("Production run", exact=True)
    old = selected.inner_text() if selected.count() else ""
    page.get_by_role("button", name="Replay selected", exact=True).click()
    expect(selected).not_to_have_text(old, timeout=150000)
    expect(results).to_contain_text(question)
    results.scroll_into_view_if_needed()
    page.screenshot(path=folder / f"{label}-baseline.png")
    print(label, results.inner_text()[:400], flush=True)
    expect(results).to_contain_text("1 matched")
    expect(results).to_contain_text("Serving version verified")
    page.get_by_text("Regression controls · Manual trials only", exact=True).click()
    expect(page.get_by_role("button", name="Start schedule")).to_have_count(0)
    consent = page.get_by_role("checkbox", name=re.compile("I reviewed these questions and approve replay"))
    expect(consent.locator("xpath=ancestor::details[1]")).to_contain_text(question)
    consent.click()
    old = selected.inner_text()
    page.get_by_role("button", name="Check now", exact=True).click()
    expect(selected).not_to_have_text(old, timeout=150000)
    results.scroll_into_view_if_needed()
    page.screenshot(path=folder / f"{label}-check.png")
    print(label, results.inner_text()[:400], flush=True)
    expect(results).to_contain_text("Regression check · Passed")
    expect(results).to_contain_text("Serving version verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--live-inference", action="store_true", required=True)
    parser.add_argument("--northwind", required=True)
    parser.add_argument("--thelook", required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    failures = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"))
        for name, cid in [("Northwind", args.northwind), ("theLook", args.thelook)]:
            if not re.fullmatch("[a-zA-Z0-9_-]+", cid):
                parser.error("Invalid connection identifier")
            tab = browser.new_page(viewport={"width": 1440, "height": 1000})
            try:
                verify(tab, args.out, name, cid)
            except Exception as exc:
                failures.append(name)
                print(name, str(exc)[:300], flush=True)
                tab.screenshot(path=args.out / f"{name}-failure.png")
            finally:
                tab.close()
        browser.close()
    if failures:
        raise SystemExit(f"Replay checks failed for {failures}")
