"""F15–F20 against the disposable local training clone, through the UI only.

Run with .venv/bin/python scripts/verify_reliability_ui.py [output-directory].
Leaves All tools selected. Restores the training setting if this run enabled it.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
from pathlib import Path

from playwright.sync_api import Page, expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "tests" / "fixtures" / "reliability"
BASE = "http://127.0.0.1:3000/"
TRAINING = "Train local models in AI Factory"


def northwind_negative():
    rows = list(csv.DictReader((SAMPLES / "northwind.csv").read_text().splitlines()))
    rows[0]["known"] = rows[0]["label_at"]
    rows[1]["label"] = ""
    rows[2]["known"] = "2015-01-01"
    for row in rows:
        if row["split"] == "test":
            row["label"] = "0"
        row["proxy"] = row["label"] or "0"
        row["proxy_at"] = row["predict"]
    rows.append({**rows[-1], "id": rows[0]["id"]})
    text = io.StringIO()
    writer = csv.DictWriter(text, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return text.getvalue()


def setting(page: Page, base=BASE):
    page.goto(base + "?tab=settings", wait_until="domcontentloaded")
    page.get_by_role("tab", name="Organization", exact=True).click()
    control = page.get_by_role("combobox", name=TRAINING)
    expect(control).to_be_visible()
    return control


def setup(page: Page, base=BASE):
    page.goto(base + "?tab=catalog", wait_until="domcontentloaded")
    profile = page.get_by_role("combobox", name="Navigation profile")
    expect(profile).to_be_visible()
    if profile.inner_text().strip() != "All tools":
        profile.click()
        page.get_by_role("option", name="All tools", exact=True).click()
    expect(profile).to_have_text("All tools")
    control = setting(page, base)
    expect(profile).to_have_text("All tools")
    return control.inner_text().strip()


def restore(page: Page, original: str, base=BASE):
    control = setting(page, base)
    if control.inner_text().strip() == "On":
        control.click()
        option = re.compile("^Default") if original.startswith("Default") else original
        page.get_by_role("option", name=option).click()
        page.get_by_test_id("org-save").get_by_role("button", name="Save", exact=True).click()
        expect(page.get_by_test_id("org-save")).to_contain_text("Saved")
        expect(setting(page, base)).to_have_text(original)
    expect(page.get_by_role("combobox", name="Navigation profile")).to_have_text("All tools")
    print("Restored training setting", original, "· All tools selected", flush=True)


def exercise(page: Page, out: Path):
    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def see(value):
        expect(panel.get_by_text(value, exact=False).first).to_be_visible()

    def field(name):
        return panel.get_by_label(name, exact=True)

    def shot(name, target):
        target.scroll_into_view_if_needed()
        page.screenshot(path=out / f"evaluation-{name}.png", animations="disabled")
        print("Verified", name, flush=True)

    page.get_by_role("link", name="AI Factory", exact=True).click()
    page.get_by_role("tab", name="Reliability", exact=True).click()
    panel = page.get_by_test_id("ai-factory-page")
    expect(panel).to_be_visible()
    off = page.get_by_test_id("ai-factory-off")
    for name, days, score, expected in [
        ("thelook", 2, "0", [("2", "0", "0%", "0%", "20.00"),
                             ("2", "1", "50%", "50%", "10.00"),
                             ("2", "0", "0%", "0%", "20.00")]),
        ("northwind", 6, "1", [("4", "2", "100%", "50%", "20.00")] * 3),
    ]:
        bad = (SAMPLES / "thelook-blocked.csv").read_text() if name == "thelook" else northwind_negative()
        field("Cohort CSV").fill(bad)
        field("Cohort CSV").press("Control+Home")
        field("Evidence through").fill("2026-02-01")
        field("Max input age (days)").fill("7")
        button("Check cohort").click()
        for message in ("Blocked", "Label proxy in proxy", "duplicates Row 2", "uses future field",
                        "missing or invalid label", "uses stale",
                        "underrepresents rare" if name == "thelook" else "rare or insufficient"):
            see(message)
        start = button("Record choice and run")
        expect(start).to_have_count(0)
        shot(name + "-blocked", panel.get_by_role("alert").first)

        with page.expect_file_chooser() as chooser:
            button("Choose CSV").click()
        chooser.value.set_files(SAMPLES / f"{name}.csv")
        expect(field("Cohort CSV")).to_have_value((SAMPLES / f"{name}.csv").read_text())
        button("Check cohort").click()
        see("Ready for review")
        for split in ("train", "tune", "test"):
            panel.locator("summary").filter(has_text=re.compile("^" + split)).click()
        panel.locator("summary").filter(has_text="excluded rows").click()
        if name == "thelook":
            see("105 · train label incomplete")
            see("thelook:5 linked to 5")
            see("16 customers · 2 positive")
        else:
            see("HANAR linked to HANAR")
            see("5 customers · 2 positive")
        groups = panel.get_by_text(re.compile("^Customer groups")).all_inner_texts()
        customers = [x for line in groups for x in line.split(" · ")[-1].split(", ")]
        assert len(groups) == 3 and len(set(customers)) == len(customers)
        shot(name + "-splits", panel.get_by_role("region", name="Customer and time splits"))
        panel.locator("summary").filter(has_text="excluded rows").click()
        field("Approved purpose and outcome window").fill(
            f"Review {name} orders unshipped after {days} days")
        field("Weekly reviews").fill("2")
        field("Cost per false alarm").fill("10")
        field("Total false alarm budget").fill("100")
        field("Batch scoring limit (ms)").fill("100")
        field("Minimum gain (0–1)").fill("0.05")
        field("Minimum segment recall (0–1)").fill("0.1")
        expect(field("Recall")).to_be_checked()
        expect(start).to_be_disabled()
        panel.get_by_role("checkbox", name=re.compile("I approve")).click()
        if off.is_visible():
            # Checks must be available before opt-in. Approval alone must never enable fitting.
            expect(start).to_be_disabled()
            off.get_by_role("button", name="Allow it").click()
            expect(off).not_to_be_visible()
            expect(page.get_by_text("The AI Factory is allowed", exact=True)).not_to_be_visible()
        expect(start).to_be_enabled()
        shot(name + "-terms", panel.get_by_role("region", name="Verify a reported result"))
        start.click()
        see("Registered by")
        run_id = field("Run ID")
        reported = field("Reported score (0–1)")
        expect(reported).to_have_value(score)
        expect(run_id).to_have_value(re.compile("^rel-"))
        verify = button("Verify evidence")
        verify.click()
        see("Evidence verified")
        see("Keep current approach")
        see("Gain over current is uncertain")
        see("Gain over simple is uncertain")
        area = panel.get_by_role("region", name="Verify a reported result")
        table = area.get_by_role("table")
        expect(table.get_by_role("row")).to_have_count(4)
        for i, method in enumerate(("current", "simple", "candidate"), 1):
            cells = table.get_by_role("row").nth(i).get_by_role("cell").all_inner_texts()
            assert cells[:6] == [method, *expected[i-1]], cells
        if name == "thelook":
            see("recall is unmeasurable or below the limit")
        shot(name + "-comparison", area)
        panel.get_by_text("Execution receipt and predictions", exact=True).click()
        expect(panel.locator("pre")).to_contain_text("prediction_hash")
        expect(panel.locator("pre")).to_contain_text("nearest centroid")
        proof = json.loads(panel.locator("pre").inner_text())
        assert proof["run_id"] == run_id.input_value()
        assert proof["receipt"]["plan"]["capacity"] == 2
        assert proof["receipt"]["plan"]["metric"] == "recall"
        rows = proof["predictions"]
        assert len(rows) == len({r["id"] for r in rows}) == (16 if name == "thelook" else 5)
        assert sum(r["label"] for r in rows) == 2
        for method in ("current", "simple", "candidate"):
            queued = []
            for week in {r["week"] for r in rows}:
                weekly = [r for r in rows if r["week"] == week]
                queued.extend(sorted(weekly, key=lambda r: (-r[method], r["id"]))[:2])
            hits = sum(r["label"] for r in queued)
            result = proof["results"][method]
            assert result["recall"] == hits / 2 and result["precision"] == hits / len(queued)
            assert result["cost"] == (len(queued) - hits) * 10
        panel.get_by_text("Execution receipt and predictions", exact=True).click()

        reported.fill("0.25")
        verify.click()
        see("Reported score differs")
        see("Verification failed")
        shot(name + "-altered", area)
        run_id.fill("rel-missing")
        verify.click()
        see("Run or pinned registration missing")
        expect(table).to_have_count(0)
        shot(name + "-missing", panel.get_by_text("Run or pinned registration missing", exact=False))
        button("Restore report").click()
        verify.click()
        see("Evidence verified")
        saved = run_id.input_value()
        button("Check cohort").click()
        expect(start).to_be_visible()
        field("Approved purpose and outcome window").fill(f"Review {name} orders unshipped after {days} days")
        approval = panel.get_by_role("checkbox", name=re.compile("I approve"))
        approval.click()
        field("Weekly reviews").fill("3")
        expect(approval).not_to_be_checked()
        expect(start).to_be_disabled()
        approval.click()
        start.click()
        see("This final cohort was reserved")
        expect(run_id).to_have_value("")
        shot(name + "-locked", panel.get_by_text("This final cohort was reserved", exact=False))
        # Reopen through the UI to ensure verification survives navigation.
        page.get_by_role("tab", name="Overview", exact=True).click()
        page.get_by_role("tab", name="Reliability", exact=True).click()
        field("Run ID").fill(saved)
        field("Reported score (0–1)").fill(score)
        verify.click()
        see("Evidence verified")
        expect(page.get_by_role("combobox", name="Navigation profile")).to_have_text("All tools")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", nargs="?", type=Path, default=ROOT.parent / "Business-Fabric")
    out = parser.parse_args().out
    out.mkdir(exist_ok=True, parents=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"), headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 1060})
        page = context.new_page()
        page.set_default_timeout(15000)
        page.set_default_navigation_timeout(60000)
        expect.set_options(timeout=15000)
        try:
            initial = setup(page)
            try:
                exercise(page, out)
            except Exception:
                print(page.locator("body").inner_text()[-1600:])
                raise
            finally:
                if initial not in ("On", "Default (on)"):
                    restore(page, initial)
        finally:
            context.close()
            browser.close()


if __name__ == "__main__":
    main()
