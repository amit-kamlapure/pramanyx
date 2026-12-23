"""Check retail routing through real composers with a configured local installation."""
import argparse
import os
import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

BASE = "http://127.0.0.1:3000/"
CASES = {
    "Northwind": (
        "Which three shipping countries have the highest total freight across all orders? "
        "Show each country, its freight total and the order count.",
        (r"USA", "Germany", "Austria", r"13,?771\.29", r"11,?283\.28", r"7,?391\.5", r"\b122\b", r"\b40\b"),
    ),
    "theLook": (
        "How many returned items were there by product category? Rank the categories by returned item count.",
        ("Tops", "Jeans", r"\b40\b", r"\b20\b"),
    ),
    "Northwind-ask": ("Show order freight", (r"64,?942\.69",)),
    "theLook-ask": ("Show returned items", (r"\b60\b",)),
    "Northwind-canvas": ("Show order freight", (r"64,?942\.69",)),
    "theLook-canvas": ("Show returned items", (r"\b60\b",)),
    "Northwind-check": (
        "Independently verify the approved metrics Order freight and Freight total {tag}. "
        "Report both readings separately and check if they match.",
        (r"64,?942\.69", r"The reported numbers match"),
    ),
    "theLook-check": (
        "Independently verify the approved metrics Returned items and Returns count {tag}. "
        "Report both readings separately and check if they match.",
        (r"\b60\b", r"The reported numbers match"),
    ),
    "Northwind-team": (
        "Independently report Order freight for Northwind and Returned items for theLook. "
        "Show each approved metric separately for all dates.",
        (r"64,?942\.69", r"\b60\b", r"2 sources checked independently"),
    ),
    "theLook-team": (
        "Show theLook Returned items and Northwind Order freight side by side for all dates.",
        (r"64,?942\.69", r"\b60\b", r"2 sources checked independently"),
    ),
}


def run(page, case, out, tag, base=BASE):
    conn = case.split("-")[0]
    question, patterns = CASES[case]
    question = question.format(tag=tag)
    if case.endswith(("-ask", "-canvas")):
        from year_one.retail import BOARDS

        page.goto(base + "?tab=catalog", timeout=60000)
        page.get_by_role("link", name="Data Canvas", exact=True).click()
        page.get_by_text(BOARDS[conn][0], exact=True).first.click()
        expect(page).to_have_url(re.compile("canvas-workspace.*canvas="), timeout=25000)
        if case.endswith("-ask"):
            connection = parse_qs(urlsplit(page.url).query)["conn"][0]
            page.goto(base + "?tab=catalog&conn=" + connection, timeout=60000)
            page.get_by_test_id("ask-panel-toggle").click()
        box = page.locator('textarea[aria-label="Your question"]:visible').first
        box.fill(question)
        box.press("Enter")
    else:
        page.goto(base + "coworker", timeout=60000)
        choice = page.get_by_role("combobox", name="Connection", exact=True)
        expect(choice).to_be_enabled(timeout=30000)
        if choice.inner_text().strip() != conn:
            choice.click()
            page.get_by_role("option", name=conn, exact=True).click()
        # The workspace guard remounts the composer on a connection change.
        expect(choice).to_have_text(conn, timeout=30000)
        box = page.get_by_label("Your question", exact=True)
        expect(box).to_be_editable(timeout=30000)
        expect(choice).to_have_text(conn)
        box.fill(question)
        page.get_by_role("button", name="Send", exact=True).click()
    expect(page.get_by_text(question, exact=True).filter(visible=True).last).to_be_visible(timeout=30000)
    body = page.locator("body")
    # Streaming values may appear before the final answer. A setup refusal is
    # terminal too, and should be reported immediately instead of timing out.
    refusal = page.get_by_text(re.compile(
        r"^(Model setup needed$|Answer failed$|Personal inference · sign in required)"
    )).filter(visible=True)
    complete = page.get_by_role("button", name=re.compile(r"^\d+ sources?$")).filter(visible=True)
    expect(complete.or_(refusal).last).to_be_visible(timeout=125000)
    if refusal.count():
        raise AssertionError(f"{case}: {refusal.last.inner_text()}")
    expect(page.get_by_role("button", name="Stop", exact=True)).to_have_count(0, timeout=15000)
    expect(page.locator("h2.aug-text-ui:visible").last).to_be_visible(timeout=15000)
    expect(page.locator("h2.aug-text-ui .aug-caret")).to_have_count(0, timeout=15000)
    for pattern in patterns:
        expect(body).to_contain_text(re.compile(pattern), use_inner_text=True, timeout=12000)
    answer = body.inner_text().split(question)[-1]
    print(case, answer[:490], flush=True)
    for pattern in patterns:
        assert re.search(pattern, answer), (case, pattern)
    assert not re.search(r"\bfor the\s*$", answer, re.M)
    page.screenshot(path=out / (case + ".png"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("cases", nargs="*")
    parser.add_argument("--tag", help="Approved comparison metrics created by verify_mission_sessions_ui")
    parser.add_argument("--port", type=int, default=3000, metavar="PORT")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Enter a local port between 1 and 65535")
    if not args.tag and any(k.endswith("-check") for k in args.cases):
        parser.error("The comparison cases require --tag")
    args.out.mkdir(parents=True, exist_ok=True)
    failures = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"))
        for case in args.cases or [k for k in CASES if args.tag or not k.endswith("-check")]:
            page = browser.new_page(viewport={"width": 1500, "height": 1020})
            try:
                run(page, case, args.out, args.tag, f"http://127.0.0.1:{args.port}/")
            except Exception as exc:
                print(case, str(exc)[:180], page.locator("body").inner_text()[-650:], flush=True)
                page.screenshot(path=args.out / (case + "-failure.png"))
                failures.append(case)
            finally:
                page.close()
        browser.close()
    if failures:
        raise SystemExit(f"Failed checks {failures}")
