"""Exercise A16/A17 through the local UI on the reviewed retail CSV samples."""
import argparse
import csv
import json
import os
import re
import uuid
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:3000/"


def cases(sample):
    # Only use the training partition. These demonstrate deterministic rule
    # checks on known examples, never out-of-sample performance.
    with (ROOT / "tests/fixtures/reliability" / f"{sample}.csv").open() as stream:
        rows = [r for r in csv.DictReader(stream) if r["split"] == "train"]
    parts = [["id,kind,value,expected"] for _ in range(2)]
    for row in rows:
        value = int(row["signal"])
        if sample == "northwind":
            value = -value
        exception = value == (20 if sample == "thelook" else -1)
        parts[int(exception)].append(",".join([row["id"], "exception" if exception else "case",
                                               str(value), row["label"]]))
    return ["\n".join(rows) for rows in parts]


def navigate(page):
    page.goto(BASE + "?tab=catalog", wait_until="domcontentloaded")
    profile = page.get_by_role("combobox", name="Navigation profile")
    expect(profile).to_be_visible()
    if profile.inner_text().strip() != "All tools":
        profile.click()
        page.get_by_role("option", name="All tools", exact=True).click()
    page.get_by_role("link", name="AI Factory", exact=True).click()
    page.get_by_role("tab", name="Business suites", exact=True).click()
    panel = page.get_by_test_id("business-suites")
    expect(panel.get_by_label("Business suite", exact=True)).to_be_visible()
    return panel


def reopen(page, title):
    panel = navigate(page)
    panel.get_by_label("Business suite", exact=True).click()
    page.get_by_role("option", name=re.compile(re.escape(title))).click()
    return panel


def button(panel, name):
    return panel.get_by_role("button", name=name, exact=True)


def exercise(page, out, sample, name, threshold, baseline, description):
    panel = navigate(page)
    title = f"{name} · {description} · {uuid.uuid4().hex[:6]}"

    def see(value):
        expect(panel.get_by_text(value, exact=False).first).to_be_visible()

    def shot(step):
        panel.scroll_into_view_if_needed()
        page.screenshot(path=out / f"{step}-{name}.png", animations="disabled")
        print("Verified", name, step, flush=True)

    general, exceptions = cases(sample)
    panel.get_by_label("Suite purpose").fill(title)
    panel.get_by_label("Baseline threshold").fill(str(baseline))
    for i, data in enumerate((general, exceptions)):
        if i:
            button(panel, "Add source").click()
        panel.get_by_label("Source and revision").fill(f"{name} orders · " + ("exceptions" if i else "regular cases"))
        panel.get_by_label("Case CSV").fill(data)
        save = button(panel, "Save version" if i else "Create suite")
        expect(save).to_be_disabled()
        panel.get_by_role("checkbox").click()
        save.click()
        see(f"Suite v{i+1} · Approved cases")
    summary = panel.locator("summary").last
    summary.click()
    expect(panel.get_by_role("cell", name="exception", exact=True).first).to_be_visible()
    shot("A16-reviewed-versions")
    summary.click()

    def shadow():
        panel.get_by_label("Candidate threshold").fill(str(threshold))
        button(panel, "Run in shadow").click()
        expect(button(panel, "Approve revision")).to_be_visible()
        see("Audit passed")
        see("Missed exceptions 0")

    def predict(expected):
        panel.get_by_label("Test value").fill(str(threshold))
        button(panel, "Try active rule").click()
        see(f"Prediction · {expected}")

    shadow()
    predict(0)
    shot("A17-shadow-audit")
    button(panel, "Approve revision").click()
    button(panel, "Release approved rule").click()
    see("Rule 1 active")
    predict(1)
    shot("A17-approved-release")
    button(panel, "Simulate breach").click()
    see("Baseline active")
    predict(0)
    see("Restored revision")
    shot("A17-breach-restored")
    panel.get_by_label("Candidate threshold").fill(str(baseline))
    button(panel, "Run in shadow").click()
    see("Audit veto")
    see("An exception failed.")
    expect(button(panel, "Approve revision")).to_have_count(0)
    shot("A17-exception-veto")
    shadow()
    button(panel, "Approve revision").click()
    expect(button(panel, "Release approved rule")).to_be_visible()
    other = page.context.new_page()
    try:
        held = reopen(other, title)
        release = button(held, "Release approved rule")
        expect(release).to_be_visible()
        button(panel, "Revoke source 2").click()
        button(page.get_by_role("alertdialog"), "Revoke").click()
        see("Suite v2 · Blocked")
        see("Source 2 revoked")
        expect(panel.get_by_text("Blocked · evidence withheld", exact=True)).to_have_count(3)
        expect(button(panel, "Run in shadow")).to_have_count(0)
        expect(panel.get_by_text(f"{name} orders · exceptions", exact=False)).to_have_count(0)
        shot("A16-revoked-cases-and-runs")
        release.click()
        expect(held.get_by_role("alert")).to_contain_text("Stale revision")
        other.screenshot(path=out / f"A17-stale-approval-blocked-{name}.png", animations="disabled")
        button(held, "Refresh").click()
        expect(held.get_by_text("Baseline active")).to_be_visible()
        expect(held.get_by_text("Suite v2 · Blocked")).to_be_visible()
        history = held.get_by_role("region", name="Decision history")
        events = []
        for row in history.get_by_role("row").all()[1:]:
            at, _, action, revision = row.get_by_role("cell").all_inner_texts()
            events.append(dict(at=at, action=action, revision=revision))
        assert events[0]["action"] == "Revoked source 2"
        assert sum(e["action"] == "Released" for e in events) == 1
        receipt = dict(sample=name, role="local owner", events=events, stale_release="blocked")
        (out / f"A16-A17-redacted-history-{name}.json").write_text(json.dumps(receipt, indent=2))
        print("Verified", name, "stale approval and revoked suite on reopen", flush=True)
    finally:
        other.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    out = parser.parse_args().out
    out.mkdir(exist_ok=True, parents=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, executable_path=os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"))
        context = browser.new_context(viewport={"width": 1480, "height": 1240})
        context.set_default_timeout(20000)
        expect.set_options(timeout=20000)
        page = context.new_page()
        try:
            exercise(page, out, "thelook", "theLook", 20, 24, "Unshipped at 2 days by order hour")
            exercise(page, out, "northwind", "Northwind", -1, 0, "Unshipped at 6 days by negative ISO weekday")
        except Exception:
            print(page.locator("body").inner_text()[-1500:])
            raise
        finally:
            context.close()
            browser.close()


if __name__ == "__main__":
    main()
