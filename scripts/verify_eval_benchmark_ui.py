"""Browser-only benchmark history check on the local retail demo.

Creates two private benchmark reports and the normal execution traces. Requires
the Northwind sales analyst with the certified freight question in Default.
Use --other-workspace for an existing second workspace. No setup or edits.
"""
import argparse
import re
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def verify(page, url, other_workspace, screenshots):
    page.set_default_timeout(20000)

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def choose(field, name):
        page.get_by_label(field, exact=True).click()
        page.get_by_role("option", name=name).first.click()

    def capture(name):
        if screenshots:
            page.screenshot(path=str(screenshots / f"pr74-eval-{name}.png"))

    def switch(name):
        button("Switch workspace").click()
        page.get_by_text(name, exact=True).first.click()
        expect(button("Switch workspace")).to_contain_text(name)

    history = page.get_by_role("region", name="Benchmark history")
    reports = page.get_by_label("Saved benchmark", exact=True)
    earlier = page.get_by_label("Earlier benchmark", exact=True)
    current = page.get_by_role("region", name="Benchmark results").first

    def run(total):
        button("Run benchmark").click()
        expect(current.get_by_role("status")).to_have_text(f"Complete · {total} of {total} answers", timeout=90000)
        run_id = re.search(r"\b[a-f0-9]{32}\b", current.inner_text()).group()
        expect(reports).to_contain_text(run_id[:8], timeout=15000)
        return run_id

    page.goto(url.rstrip("/") + "/?tab=evals&layer=suites&conn=fixture", wait_until="domcontentloaded")
    expect(button("Switch workspace")).to_contain_text("Default", timeout=30000)
    choose("Benchmark connection", "Northwind Retail")
    choose("Benchmark agent", "Northwind sales analyst")
    choose("Benchmark question", "What is total freight across all orders?")
    first = run(2)
    expect(current).to_contain_text("2 passed")

    # A deliberate change in meaning is a mismatch against the same reference.
    page.get_by_label("Alternate question").fill("What is average freight across all orders?")
    second = run(3)
    expect(current).to_contain_text("1 failed")
    expect(earlier).to_contain_text(first[:8])
    page.reload(wait_until="domcontentloaded")
    expect(reports).to_contain_text(second[:8], timeout=30000)
    expect(earlier).to_contain_text(first[:8])
    expect(page.get_by_text("Reference SQL", exact=True)).to_have_count(0)
    button("Open report").click()
    expect(current).to_contain_text(second)
    current.get_by_text("Only issues", exact=True).click()
    current.locator("summary").filter(has_text="Alternate").click()
    expect(current).to_contain_text("64942.69")
    expect(current).to_contain_text("78.24")
    expect(current).to_contain_text("AVG(")
    capture("saved-evidence")
    with page.expect_download() as download:
        button("Download evidence").click()
    assert download.value.suggested_filename == f"benchmark-{second}.json"
    assert download.value.failure() is None

    button("Compare runs").click()
    comparison = page.get_by_role("region", name="Run comparison")
    expect(comparison).to_contain_text("2 matched attempts")
    expect(comparison).to_contain_text("1 added · 0 removed")
    expect(comparison).to_contain_text("0 regressed")
    expect(comparison).to_contain_text("100.0% → 100.0%")
    page.get_by_text("Earlier report and evidence", exact=True).click()
    expect(page.get_by_role("region", name="Benchmark results").last).to_contain_text(first)
    capture("comparison")
    choose("Saved benchmark", first[:8])
    button("Open report").click()
    expect(current).to_contain_text(first)
    expect(current).not_to_contain_text(second)
    print("Reopened, exported and compared", first, second)

    if other_workspace:
        switch(other_workspace)
        expect(history).to_be_visible()
        expect(history.get_by_text("Reading history…")).to_have_count(0)
        expect(history.get_by_role("alert")).to_have_count(0)
        expect(current).not_to_be_visible()
        if reports.is_visible():
            reports.click()
            for key in (first, second):
                expect(page.get_by_role("option", name=re.compile(key[:8]))).to_have_count(0)
            page.keyboard.press("Escape")
        else:
            expect(history).to_contain_text("No saved benchmarks")
        capture("other-workspace")
        switch("Default")
        expect(reports).to_contain_text(second[:8])
        print("Reports absent in", other_workspace, "and restored in Default")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:3001")
    parser.add_argument("--chromium")
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--other-workspace")
    args = parser.parse_args()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=args.chromium)
        page = browser.new_context(viewport={"width": 1440, "height": 1100}).new_page()
        try:
            verify(page, args.url, args.other_workspace, args.screenshots)
        except Exception:
            if args.screenshots:
                page.screenshot(path=str(args.screenshots / "pr74-eval-check-failed.png"))
            raise
        finally:
            browser.close()


if __name__ == "__main__":
    main()
