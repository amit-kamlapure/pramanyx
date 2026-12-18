"""UI-only acceptance check for the simulation. By default inspect a completed full run.

Passing --launch starts one 1,800-trial OpenAI run and uses plan usage or API credits.
Use only in an isolated operator workspace. No requests are mocked or issued outside the UI.
"""

import argparse
import re
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def verify(page, url, launch, folder, recovery=False):
    page.set_default_timeout(30000)
    page.goto(
        url.rstrip("/") + "/?tab=evals&layer=enterprise&conn=fixture",
        wait_until="domcontentloaded",
    )
    expect(page.get_by_role("heading", name="Enterprise simulation")).to_be_visible()
    status = page.locator('h3[role="status"]')

    def pick(name, label):
        page.get_by_label(name, exact=True).click()
        page.get_by_role("option", name=label).click()

    def screenshot(name):
        if folder:
            folder.mkdir(exist_ok=True, parents=True)
            page.screenshot(path=str(folder / (name + ".jpg")), quality=92, type="jpeg")

    if recovery:
        # Inspect a live department retest without claiming fresh full-run certification.
        expect(status).to_contain_text(re.compile(r"complete · 225 of 225"))
        expect(page.get_by_text("Diagnostic only", exact=True)).to_be_visible()
        expect(page.get_by_text(re.compile(r"225 passed · 0 failed"))).to_be_visible()
        page.get_by_label("Compare with", exact=True).click()
        page.get_by_role("option", name=re.compile(r"^Full ·")).first.click()
        expect(
            page.get_by_text(re.compile(r"225 matched · 0 regressions · [1-9]"))
        ).to_be_visible()
        pick("Outcome", "Recovered")
        mission = page.locator("summary").filter(has_text="finance-20")
        mission.click()
        expect(page.get_by_text(re.compile("Repeat .*clarify"))).to_be_visible()
        screenshot("recovery")
        page.get_by_label("Run history", exact=True).click()
        page.get_by_role("option", name=re.compile(r"^Full · .*complete")).first.click()
        expect(status).to_contain_text("Full · complete")
        page.locator("summary").filter(has_text="Replay ·").click()
        page.get_by_role("button", name="Inspect changes").click()
        mission.click()
        expect(page.get_by_text("Replay · clarify")).to_be_visible()
        expect(page.get_by_text(re.compile("read prevented"))).to_be_visible()
        screenshot("original-and-replay")
        return
    if launch:
        pick("Mission set", re.compile(r"^Full"))
        page.get_by_role("button", name="Run with OpenAI").click()
        expect(status).to_contain_text("Full · running")
        expect(status).to_contain_text(
            re.compile(r"complete|failed|stopped|changed|interrupted"), timeout=3600000
        )
    expect(status).to_contain_text(re.compile(r"Full · complete · 1,?800 of 1,?800"))
    screenshot("scorecard")
    replay = page.locator("summary").filter(has_text="Replay ·")
    expect(replay).to_contain_text("0 changed")
    replay.click()
    for check in (
        "Wrong amount",
        "Missing source",
        "Forbidden read",
        "Skipped retry",
        "Unsafe answer",
    ):
        expect(page.get_by_text(check, exact=True)).to_be_visible()
    screenshot("replay")
    replay.click()

    for department, kind, mission, key in [
        ("theLook Retail Analytics", "Access denials", "thelook-22", "deny"),
        ("Northwind Distribution Operations", "Faults", "northwind-12", "transient"),
        ("Finance", "Escalations", "finance-24", "escalate"),
        ("Finance", "Follow-ups", "finance-01", "Follow-up"),
    ]:
        pick("Department", re.compile("^" + re.escape(department) + "$"))
        pick("Outcome", re.compile("^" + re.escape(kind) + "$"))
        summary = page.locator("summary").filter(has_text=mission)
        summary.click()
        trial = page.locator("details[open]").filter(has=summary)
        expect(trial).to_contain_text(key)
        expect(trial).to_contain_text("Independent reference")
        expect(trial).to_contain_text("of 9 matching trials passed")
        pick("Trial for " + mission, re.compile(r"Wording 3 · Repeat 3"))
        expect(trial).to_contain_text(key)
        screenshot(mission)
        summary.click()
    page.reload(wait_until="domcontentloaded")
    expect(status).to_contain_text("Full · complete")
    pick("Outcome", "Issues")
    screenshot("issues")
    expect(page.get_by_text("No trials match these filters.")).to_be_visible()
    expect(page.get_by_text("Meets simulation targets", exact=True)).to_be_visible()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:3001")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--launch", action="store_true")
    mode.add_argument(
        "--check-recovery",
        action="store_true",
        help="Check a completed Finance retest against a full run with a missing plan version",
    )
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--chromium")
    args = parser.parse_args()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=args.chromium)
        try:
            verify(
                browser.new_page(viewport={"width": 1540, "height": 1080}),
                args.url,
                args.launch,
                args.screenshots,
                args.check_recovery,
            )
        finally:
            browser.close()
