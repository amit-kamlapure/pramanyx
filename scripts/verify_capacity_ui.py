"""Browser-only capacity check for an isolated retail installation."""
import argparse
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def select_metric(p, origin, connection, metric):
    p.goto(origin + "/intelligence")
    p.get_by_role("button", name="Metrics", exact=True).click()
    p.get_by_label("Connection", exact=True).click()
    p.get_by_role("option", name=connection, exact=True).click()
    p.get_by_role("button", name=metric).first.click()
    p.get_by_text("Check concurrent reads", exact=True).click()


def verify_reads(p, expected, shots, slug, count=6):
    panel = p.get_by_role("region", name="Concurrent reads")
    if count != 6:
        panel.get_by_label("Requests").click()
        p.get_by_role("option", name=f"{count} reads", exact=True).click()
    panel.get_by_role("button", name="Run capacity check").click()
    expect(panel.get_by_role("status")).to_contain_text(f"All {count} reads matched · {expected}", timeout=60000)
    panel.get_by_text("Read timings", exact=True).click()
    expect(panel.locator("tbody tr")).to_have_count(count)
    panel.scroll_into_view_if_needed()
    print(slug, panel.inner_text().split("Read timings")[0], flush=True)
    p.screenshot(path=shots / f"{slug}.png")
    panel.get_by_text("Read timings", exact=True).click()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--origin", default="http://localhost:3001")
    parser.add_argument("--chromium")
    parser.add_argument("--shots", type=Path, required=True)
    args = parser.parse_args()
    args.shots.mkdir(exist_ok=True, parents=True)
    with sync_playwright() as pw:
        b = pw.chromium.launch(executable_path=args.chromium)
        page = b.new_page(viewport={"width": 1440, "height": 960})
        page.set_default_timeout(12000)
        try:
            for label, metric, expected, slug in [
                ("Fixture DB (demo)", "Returned item count", "60", "thelook"),
                ("Northwind Retail", "Northwind order freight", "64,942.69", "northwind"),
            ]:
                select_metric(page, args.origin, label, metric)
                verify_reads(page, expected, args.shots, slug)
                verify_reads(page, expected, args.shots, slug + "-burst", count=24)
                page.get_by_role("button", name="Run verified answer").click()
                expect(page.get_by_text("Verified execution", exact=False)).to_be_visible(timeout=30000)
        except Exception:
            page.screenshot(path=args.shots / "error.png")
            print(page.locator("body").inner_text()[-800:], flush=True)
            raise
        finally:
            b.close()


if __name__ == "__main__":
    main()
