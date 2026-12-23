"""Local Business suites regression. Run only on the disposable local installation."""
import argparse
import csv
import os
import uuid
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
HEADER = "id,entity,cohort,predict,label_at,value,expected,reviewed"
BASE = "http://127.0.0.1:3000/"
SAMPLES = {
    "theLook": ("reliability/thelook.csv", "Unshipped at two days by item count", 85, 1, 2),
    "Northwind": ("studies/northwind-60.csv", "No repeat in 60 days by ISO weekday", 75, 6, 1),
}


def examples(sample):
    """Chronological windows with unchanged observed labels and canonical customer IDs."""
    with (FIXTURES / SAMPLES[sample][0]).open() as stream:
        rows = list(csv.DictReader(stream))
    if sample == "theLook":
        groups = [[r for r in rows if r["split"] == split and not r["linked"]]
                  for split in ("train", "tune", "test")]
        dates = ("2026-01-04", "2026-01-09", "2026-01-14")
    else:
        groups = [[r for r in rows if r["split"] == "train"],
                  [r for r in rows if r["split"] == "test" and r["predict"] < "2017-05-01"],
                  [r for r in rows if r["split"] == "test" and r["predict"] >= "2017-07-01"]]
        dates = ("2016-10-01", "2017-06-30", "2018-03-30")
    batches = []
    for part, group in enumerate(groups):
        lines = [HEADER]
        for i, r in enumerate(group):
            # Withhold review on one actual record. Later labels miss the training cutoff.
            reviewed = "0" if part == i == 0 else "1"
            x = r["current"] if sample == "theLook" else r["signal"]
            cohort = r["segment"] if sample == "theLook" else ("weekend" if int(x) >= 6 else "weekday")
            lines.append(",".join([r["id"], r["entity"], cohort, r["predict"], r["label_at"],
                                   x, r["label"], reviewed]))
        batches.append((dates[part], "\n".join(lines)))
    return batches


def button(panel, name):
    return panel.get_by_role("button", name=name, exact=True)


def fill_batch(panel, batch, source, action):
    through, text = batch
    panel.get_by_label("Source revision").fill(source)
    panel.get_by_label("Evidence through").fill(through)
    panel.get_by_label("Outcome CSV").fill(text)
    expect(button(panel, action)).to_be_disabled()
    panel.get_by_role("checkbox").click()
    button(panel, action).click()


def navigate(page, base=BASE):
    if page.url == "about:blank" or page.get_by_test_id("task-portfolio").count():
        page.goto(base + "?tab=catalog", wait_until="domcontentloaded")
    page.get_by_role("link", name="AI Factory", exact=True).click()
    page.get_by_role("tab", name="Business suites", exact=True).click()
    root = page.get_by_test_id("business-suites")
    button(root, "Model portfolio").click()
    return page.get_by_test_id("task-portfolio")


def create_release(page, sample, name):
    """From an authorized app page create, evaluate and release a private task, leaving it open."""
    return _release(page, sample, name, lambda *_: None)


def _release(page, sample, name, shot, base=BASE):
    train, test, _ = examples(sample)
    panel = navigate(page, base)
    button(panel, "New task").click()
    panel.get_by_label("Task purpose").fill(name)
    panel.get_by_label("Minimum accuracy (%)").fill(str(SAMPLES[sample][2]))
    fill_batch(panel, train, sample + " training", "Create task")
    expect(panel.locator("summary")).to_contain_text("1 unreviewed")
    expect(panel.locator("summary")).not_to_contain_text("· 0 immature")
    button(panel, "Replay outcomes").click()
    button(page.get_by_role("alertdialog"), "Authorize replay").click()
    expect(panel.get_by_text("Awaiting evaluation", exact=True)).to_be_visible()
    expect(button(panel, "Release model")).to_have_count(0)
    shot("L12", "reviewed-training", panel)
    button(panel, "Add held-out cases").click()
    fill_batch(panel, test, sample + " evaluation", "Evaluate candidate")
    expect(panel.get_by_text("fewer reads", exact=False)).to_be_visible()
    expect(button(panel, "Release model")).to_have_count(0)
    shot("L13", "held-out-cost", panel)
    button(panel, "Approve model").click()
    button(panel, "Release model").click()
    expect(panel.get_by_text("Compact v1 active", exact=True)).to_be_visible()
    return panel


def exercise(page, sample, out, base=BASE):
    def shot(case, step, panel):
        panel.get_by_role("region").first.scroll_into_view_if_needed()
        page.screenshot(path=out / f"{case}-{sample}-{step}.png", animations="disabled")
        print("Verified", case, sample, step, flush=True)

    _, purpose, _, easy, hard = SAMPLES[sample]
    name = f"{sample} · {purpose} · {uuid.uuid4().hex[:6]}"
    panel = _release(page, sample, name, shot, base)

    def predict(value, route):
        panel.get_by_label("Input value").fill(str(value))
        button(panel, "Run prediction").click()
        expect(panel.get_by_role("status")).to_contain_text(route + " · Prediction")

    predict(easy, "Compact")
    shot("L12", "approved-release", panel)
    predict(hard, "Fallback")
    shot("L13", "difficult-input-fallback", panel)
    button(panel, "All tasks").click()
    row = panel.get_by_role("row").filter(has_text=name)
    expect(row).to_contain_text("Compact v1 active")
    shot("L15", "portfolio", panel)
    button(panel, name).click()
    button(panel, "Monitor outcomes").click()
    fill_batch(panel, examples(sample)[2], sample + " monitoring", "Check drift")
    expect(panel.get_by_text("Compact routing stopped", exact=True)).to_be_visible()
    expect(panel.get_by_text("Below limit", exact=True).first).to_be_visible()
    predict(easy, "Reference")
    shot("L14", "cohort-stop", panel)
    button(panel, "Retire v1").click()
    button(page.get_by_role("alertdialog"), "Retire version").click()
    expect(panel.get_by_text("Retired", exact=True)).to_be_visible()
    button(panel, "All tasks").click()
    button(panel, name).click()
    expect(panel.get_by_text("Retired", exact=True)).to_be_visible()
    predict(easy, "Reference")
    shot("L15", "retired-reference", panel)
    button(panel, "Revoke grant 1").click()
    button(page.get_by_role("alertdialog"), "Revoke").click()
    expect(panel.get_by_text("Routing stopped", exact=True)).to_be_visible()
    expect(panel.get_by_text("Evidence withheld", exact=True)).to_be_visible()
    expect(button(panel, "Run prediction")).to_have_count(0)
    expect(button(panel, "Replay outcomes")).to_have_count(0)
    expect(panel.get_by_text(sample + " training", exact=False)).to_have_count(0)
    shot("L12", "revoked-training-blocked", panel)


def main():
    from verify_reliability_ui import TRAINING, restore, setup

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--port", type=int, choices=(3000, 3230), default=3000)
    args = parser.parse_args()
    out = args.out
    base = f"http://127.0.0.1:{args.port}/"
    out.mkdir(exist_ok=True, parents=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, executable_path=os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"))
        page = browser.new_page(viewport={"width": 1500, "height": 1350})
        page.set_default_timeout(20000)
        expect.set_options(timeout=15000)
        original = setup(page, base)
        try:
            if original != "On":
                page.get_by_role("combobox", name=TRAINING).click()
                page.get_by_role("option", name="On", exact=True).click()
                save = page.get_by_test_id("org-save")
                button(save, "Save").click()
                expect(save).to_contain_text("Saved")
            for sample in SAMPLES:
                exercise(page, sample, out, base)
        except Exception:
            print(page.locator("body").inner_text()[-1500:])
            raise
        finally:
            try:
                if original != "On":
                    restore(page, original, base)
            finally:
                browser.close()


if __name__ == "__main__":
    main()
