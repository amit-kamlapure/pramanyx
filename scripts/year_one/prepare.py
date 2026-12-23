"""Check the local training copies after a restart, including their in-memory ontologies."""
import argparse
import os
import re

from playwright.sync_api import expect, sync_playwright

from .governance import _ITEMS, _clone, _create, _metric, _metrics, _overview, _pick


def prepare_crowded_catalog(page, origin):
    """Add a competing draft only in the disposable second-cohort exercise."""
    page.goto(origin, wait_until="domcontentloaded", timeout=60000)
    _metrics(page)
    rows = _metric(page, "Returned items")
    expect(rows.first).to_be_visible(timeout=30000)
    if rows.count() == 1:
        expect(_overview(page, "Returned items", _ITEMS)).to_contain_text("approved v")
        _create(page, _clone(page), "w40_returned_items_draft", "Returned items",
                "COUNT(DISTINCT order_id)", "status = 'Returned'")
    expect(rows.nth(1)).to_be_visible()


def prepare(page, origin):
    for source, schema, orders in (("theLook", "thelook", "300"), ("Northwind", "main", "830")):
        page.goto(origin + "/?tab=ontology", wait_until="domcontentloaded", timeout=60000)
        _pick(page, "Connection", source)
        page.get_by_role("radio", name="Connection", exact=True).click()
        page.get_by_role("radio", name="Register", exact=True).click()
        table = page.get_by_role("table", name="Entities")
        build = page.get_by_role("button", name="Build the ontology for " + schema, exact=True)
        expect(table.or_(build).first).to_be_visible(timeout=30000)
        if build.is_visible():
            build.click()
            page.get_by_role("button", name="Rebuild ontology now").click()
        # The model can call the entity "Sales Order" or give it a localized
        # name. Verify its source table and object count, not the display label.
        order_table = page.get_by_role("cell", name=re.compile(r"^(?:thelook\.|main\.)?orders$", re.I))
        row = table.get_by_role("row").filter(has=order_table)
        expect(row.get_by_role("cell", name=orders, exact=True)).to_be_visible(timeout=600000)
        print("Verified", source, orders, "orders", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--isolated-demo", required=True, action="store_true")
    parser.add_argument("--crowd", action="store_true", help="Prepare the W40 training catalog only")
    parser.add_argument("--port", type=int, choices=(3211, 3230), default=3211)
    args = parser.parse_args()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("YEAR_ONE_CHROMIUM"))
        try:
            setup = prepare_crowded_catalog if args.crowd else prepare
            setup(browser.new_page(), f"http://127.0.0.1:{args.port}")
        finally:
            browser.close()
