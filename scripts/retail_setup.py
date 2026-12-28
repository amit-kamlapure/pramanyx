"""Drive the retail template in a signed, disposable C5/C6 workspace."""

import re

from playwright.sync_api import Locator, Page, expect

from verify_portable import button, open_reports


def setup_retail(page: Page, cid: str, mapping: dict, *, confirm: bool = False) -> Locator:
    """Fill a complete C5 destination binding by hand and return the open dialog.

    Pass schema_name, tables.orders.{table, columns} and groups. The columns
    map logical fields to physical names, even when the two names match.
    Only use fixtures that meet the six retail rules. By default the caller
    can inspect the review before clicking Confirm report import.
    """
    orders = mapping["tables"]["orders"]
    columns = orders["columns"]
    groups = mapping["groups"]
    if set(columns) != {
        "order_id",
        "order_date",
        "region",
        "status",
        "order_cents",
        "refund_date",
        "refund_cents",
    } or set(groups) != {"steward", "unrestricted", "western"}:
        raise ValueError("Supply all seven retail fields and the three report roles.")

    panel = open_reports(page, cid)
    button(panel, "Move report").click()
    button(panel, "Retail template").click()
    form = panel.get_by_test_id("retail-setup")
    form.get_by_label("Retail schema", exact=True).fill(mapping["schema_name"])
    form.get_by_label("Retail table", exact=True).fill(orders["table"])
    for field, physical in columns.items():
        form.get_by_label(f"Column {field}", exact=True).fill(physical)
    for role, group in groups.items():
        form.get_by_label(f"Group {role}", exact=True).fill(group)

    review = button(panel, "Review destination")
    expect(review).to_be_disabled()
    for rule in ("grain", "status", "refund timing", "currency", "timezone", "owner"):
        form.get_by_role("checkbox", name=f"Confirm {rule}", exact=True).check()
    review.click()
    plan = panel.get_by_test_id("migration-plan")
    expect(plan).to_contain_text(
        re.compile(r"Destination · (new|identical)"), timeout=15000
    )
    apply = button(panel, "Confirm report import")
    expect(apply).to_be_enabled()
    if confirm:
        apply.click()
        expect(panel).to_contain_text(
            re.compile(r"Report installed|Already installed"), timeout=15000
        )
        # The status appears before the Reports list has refreshed.
        expect(button(panel, "Back to inventory")).to_be_enabled(timeout=15000)
    return panel
