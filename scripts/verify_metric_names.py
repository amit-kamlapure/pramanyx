"""Private signed-in Coworker check across a local API restart."""

import sys
from pathlib import Path

from playwright.sync_api import expect
from verify_measures import SEED
from verify_reader_scope import ORIGIN, verify_signed

WITH_CONFLICT = SEED.replace(
    "print(seed())",
    """
from pramanyx.ontology.vocabulary import add_synonym
cid = seed()
for metric, term in [("gross_revenue","Net Revenue"),("gross_revenue","receipts"),("net_revenue","receipts")]:
    add_synonym(cid, "metric", metric, term, source="mined", note="Private example 195763")
print(cid)
""",
)


def check(page, cid, reader, expected, out):
    for word, answer in [
        ("Net Revenue", "160 USD"),
        ("receipts", "Which approved metric do you mean? Use its full name."),
    ]:
        page.goto(f"{ORIGIN}/coworker?conn={cid}", timeout=48000)
        box = page.get_by_placeholder("Ask a question", exact=False).first
        box.fill(f"What is {word}?", timeout=25000)
        box.press("Enter")
        expect(page.get_by_text(answer, exact=False).last).to_be_visible(timeout=22000)
        expect(page.locator("body")).not_to_contain_text("195763")
        page.screenshot(path=out / (word.replace(" ", "-") + ".png"))
        print(reader, word, answer, flush=True)
        if word == "receipts":
            expect(page.get_by_text("Answer anyway", exact=False)).to_have_count(0)
            detail = page.get_by_label("Add the detail")
            detail.fill("Gross Revenue")
            detail.press("Enter")
            expect(page.get_by_text("230 USD", exact=False).last).to_be_visible(
                timeout=20000
            )
            print(reader, "clarified to Gross Revenue 230 USD", flush=True)
            page.screenshot(path=out / "clarified.png")


if __name__ == "__main__":
    verify_signed(
        Path(sys.argv[1]),
        "tests/fixtures/measure_scope.py",
        WITH_CONFLICT,
        {"Finance": None},
        check,
    )
