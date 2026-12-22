"""Exercise A12–A15 through Coworker and AI Factory on the disposable year-one install."""
import argparse
import json
import os
import re
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from verify_reliability_ui import BASE, ROOT, SAMPLES, restore, setup

FIXTURES = ROOT / "tests/fixtures/studies"


def button(panel, name):
    return panel.get_by_role("button", name=name, exact=True)


def fill(panel, label, value):
    panel.get_by_label(label, exact=True).fill(str(value))


def approve(panel, name):
    submit = button(panel, name)
    expect(submit).to_be_disabled()
    panel.get_by_role("checkbox", name=re.compile("I approve")).click()
    submit.click()
    result = panel.get_by_role("region", name="Study decision")
    expect(result).to_be_visible()
    return result


def factory(page):
    page.goto(BASE + "?tab=ai-factory", wait_until="domcontentloaded")
    page.get_by_role("tab", name="Experiments", exact=True).click()
    return page.get_by_test_id("ai-factory-page")


def exercise(page, out):
    def shot(target, name):
        target.scroll_into_view_if_needed()
        page.screenshot(path=out / (name + ".png"), animations="disabled")
        print("Verified", name, flush=True)

    for source in ("theLook", "Northwind"):
        page.goto(BASE + "coworker", wait_until="domcontentloaded")
        box = page.locator('textarea[aria-label="Your question"]:visible').first
        question = f"Which {source} customers are likely to leave in the next 60 days?"
        box.fill(question)
        button(page, "Propose forecast").click()
        dialog = page.get_by_role("dialog", name="Review a forecast with Coworker")
        expect(dialog.get_by_label("Forecast question")).to_have_value(question)
        expect(dialog.get_by_label("Outcome window (days)")).to_have_value("60")
        fill(dialog, "Approved source and revision", source + " orders · year one")
        fill(dialog, "Positive outcome", "No repeat order within 60 days")
        fill(dialog, "Evidence through", "2026-02-01")
        if source == "theLook":
            fill(dialog, "Study CSV", (SAMPLES / "thelook.csv").read_text())
        result = approve(dialog, "Assess forecast")
        expect(result).to_contain_text("Training skipped")
        expect(result).to_contain_text("60-day")
        shot(result, "A12-Coworker-skip-" + source)
        button(dialog, "Close").click()
        expect(box).to_have_value(question)

    panel = factory(page)
    off = page.get_by_test_id("ai-factory-off")
    if off.is_visible():
        button(off, "Allow it").click()
        expect(off).not_to_be_visible()
        expect(page.get_by_text("The AI Factory is allowed", exact=True)).not_to_be_visible()

    # Run a fully labeled 60-day study from the same unsent Coworker draft.
    page.goto(BASE + "coworker", wait_until="domcontentloaded")
    box = page.locator('textarea[aria-label="Your question"]:visible').first
    box.fill("Which Northwind customers are likely to leave in the next 60 days?")
    button(page, "Propose forecast").click()
    dialog = page.get_by_role("dialog", name="Review a forecast with Coworker")
    fill(dialog, "Approved source and revision", "Northwind orders · year one")
    fill(dialog, "Positive outcome", "No repeat order within 60 days")
    fill(dialog, "Evidence through", "2018-05-06")
    fill(dialog, "Study CSV", (FIXTURES / "northwind-60.csv").read_text())
    fill(dialog, "Shared credit limit", 40)
    result = approve(dialog, "Assess forecast")
    expect(result).to_contain_text("Nearest centroid · Revision")
    expect(result.get_by_role("row")).to_have_count(5)
    shot(result, "A12-Coworker-candidate-Northwind")
    button(dialog, "Close").click()

    for source, horizon, csv_path, cases, term, other in [
        ("Northwind", 60, FIXTURES/"northwind-60.csv", 10, "bottles", "jars"),
        ("theLook", 2, SAMPLES/"thelook.csv", 16, "jeans", "tops"),
    ]:
        panel = factory(page)
        fill(panel, "Forecast question", f"Forecast {source} churn over 60 days" if horizon == 60
             else "Predict orders still unshipped after two days")
        fill(panel, "Approved source and revision", source + " orders · year one")
        fill(panel, "Positive outcome", "No repeat order within 60 days" if horizon == 60 else "Unshipped after 2 days")
        fill(panel, "Outcome window (days)", horizon)
        fill(panel, "Evidence through", "2018-05-06" if horizon == 60 else "2026-02-01")
        fill(panel, "Shared credit limit", cases * 3)
        with page.expect_file_chooser() as picker:
            button(panel, "Choose study CSV").click()
        picker.value.set_files(csv_path)
        expect(panel.get_by_label("Study CSV", exact=True)).to_have_value(csv_path.read_text())
        result = approve(panel, "Assess forecast")
        expect(result).to_contain_text("Budget stop")
        expect(result).to_contain_text("Stopped before Signal rule")
        expect(result.get_by_role("row")).to_have_count(4)
        result.get_by_text("Worker access checks", exact=True).click()
        expect(result.get_by_text("denied files and network", exact=False)).to_have_count(3)
        result.get_by_text("Study receipt and model parameters", exact=True).click()
        report = json.loads(result.locator("pre").inner_text())
        assert report["spent"] == cases*3 and len({r["pid"] for r in report["results"]}) == 3
        assert len(report["validation"]) == cases
        assert report["results"][1]["model"]["weights"]
        result.get_by_text("Study receipt and model parameters", exact=True).click()
        shot(result, "A14-A15-parallel-limit-" + source)
        button(panel, "Study history").click()
        button_row = panel.get_by_role("button", name=re.compile(report["id"][-8:]+"$"))
        button_row.click()
        expect(result).to_contain_text(report["revision"][:12])
        shot(result, "A12-candidate-history-" + source)

        button(panel, "Prompt comparison").click()
        fill(panel, "Approved source and revision", source + " products · year one")
        fill(panel, "Positive outcome", "Route " + term + " for review")
        fill(panel, "Approved rule keywords", term)
        fill(panel, "Original prompt", f"1|{term}\n0|{other}")
        fill(panel, "Revised prompt", f"1|{other}\n0|{term}")
        fill(panel, "Study CSV", (FIXTURES/(source.lower()+"-cases.csv")).read_text())
        fill(panel, "Shared credit limit", 1)
        result = approve(panel, "Compare prompts")
        expect(result).to_contain_text("Budget too low")
        expect(result).to_contain_text("0 of 1 credits")
        shot(result, "A13-no-overspend-" + source)
        fill(panel, "Shared credit limit", 500)
        result = approve(panel, "Compare prompts")
        expect(result).to_contain_text("Keep the original. The revision regressed")
        expect(result.get_by_role("row")).to_have_count(4)
        shot(result, "A13-prompt-regression-" + source)

        fill(panel, "Approved rule keywords", other)
        fill(panel, "Original prompt", f"1|{other}\n0|{term}")
        fill(panel, "Revised prompt", f"1|{term}\n0|{other}")
        result = approve(panel, "Compare prompts")
        expect(result).to_contain_text("Revised prompt · Revision")
        expect(result).to_contain_text("without losing any previously correct case")
        shot(result, "A13-prompt-improvement-" + source)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    out = parser.parse_args().out
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"), headless=True)
        context = browser.new_context(viewport={"width": 1500, "height": 1100})
        page = context.new_page()
        page.set_default_timeout(12000)
        page.set_default_navigation_timeout(60000)
        expect.set_options(timeout=12000)
        try:
            original = setup(page)
            try:
                exercise(page, out)
            except Exception:
                print(page.locator("body").inner_text()[-1500:])
                raise
            finally:
                if original not in ("On", "Default (on)"):
                    restore(page, original)
        finally:
            context.close()
            browser.close()


if __name__ == "__main__":
    main()
