"""Harbour Retail. Read only the rendered app. SQL is typed into the normal editor."""

import json
import re
from decimal import Decimal
from pathlib import Path

from playwright.sync_api import expect

LEDGER = json.loads(Path(__file__).with_name("ledger.json").read_text())
QUESTION = "Should we pause the campaign over returns?"


def text(p, label):
    return p.get_by_text(label, exact=True).filter(visible=True).first


def editor(p, source):
    text(p, "SQL Editor").click()
    picker = p.get_by_title("The connection the editor queries", exact=False).first
    expect(picker).to_be_visible()
    if picker.inner_text().strip() != source:
        picker.click()
        text(p, source).click()
    expect(picker).to_have_text(source)
    expect(text(p, "Orders" if source == "Northwind" else "order_items")).to_be_visible(
        timeout=15000
    )


def sql(p, query, values):
    # A new tab prevents a prior successful result from satisfying this check.
    p.get_by_role("button", name="New query", exact=True).click()
    col = p.get_by_test_id("sql-editor-column")
    col.locator(".cm-content:visible").first.click()
    p.keyboard.press("ControlOrMeta+a")
    p.keyboard.insert_text(query)
    p.get_by_test_id("sql-run").first.click()
    expect(p.get_by_test_id("results-status")).to_contain_text(
        "Succeeded", timeout=15000
    )
    rows = col.locator("[data-index]").filter(has=p.get_by_test_id("grid-rownum"))
    expect(rows).to_have_count(len(values))
    for i, expected in enumerate(values):
        got = rows.nth(i).inner_text().splitlines()[1:]
        if len(got) != len(expected):
            raise AssertionError(
                f"Row {i + 1} has {len(got)} columns, expected {len(expected)}"
            )
        for actual, want in zip(got, expected):
            if isinstance(want, str):
                match = actual == want
            else:
                match = Decimal(actual.replace(",", "")) == Decimal(str(want))
            if not match:
                raise AssertionError(f"Row {i + 1} expected {want}, saw {actual}")


def compare_margins(p):
    p.get_by_role("button", name="Compare margins", exact=True).click()
    dialog = p.get_by_role("dialog", name="Compare margins")
    fields = (
        "Units shipped",
        "Units returned",
        "Unit price",
        "Cost per kept unit",
        "Shipping per unit",
        "Handling per return",
        "Campaign spend",
    )

    def enter(column, index, value):
        dialog.get_by_label(column + " " + fields[index], exact=True).fill(value)

    for i, value in enumerate(["600", "60", "25", "10", "2", "3", "100"]):
        enter("Baseline", i, value)
    dialog.get_by_role("button", name="Copy baseline").click()
    expect(text(dialog, "Change · 0.00")).to_be_visible()
    enter("Proposal", 1, "601")
    expect(dialog.get_by_role("alert")).to_contain_text("cannot exceed")
    expect(dialog.get_by_label("Margin comparison")).to_have_count(0)
    enter("Proposal", 1, "72")
    enter("Proposal", 2, "12.345")
    expect(dialog.get_by_role("alert")).to_contain_text("two decimals")
    for i, value in enumerate(["620", "72", "26", "10.50", "2", "3", "160"]):
        enter("Proposal", i, value)
    comparison = dialog.get_by_label("Margin comparison")
    expect(comparison).to_contain_text("6,620.00 → 6,878.00")
    expect(comparison).to_contain_text("Change · 258.00")
    expect(comparison.locator("dd")).to_have_text(
        ["260.00", "-216.00", "548.00", "-274.00", "-60.00"]
    )
    comparison.scroll_into_view_if_needed()


def decision(p, week, capture):
    from .retail import present

    editor(p, "theLook")
    text(p, "Decision log").click()
    expect(text(p, "Inquiries")).to_be_visible()
    p.get_by_text("Decisions", exact=True).filter(visible=True).last.click()
    p.get_by_role("button", name=QUESTION, exact=True).click()
    expect(text(p, "Revise this decision")).to_be_visible()
    if week == 51:
        p.set_viewport_size(dict(width=390, height=844))
        heading = text(p, QUESTION)
        expect(heading).to_be_in_viewport()
        box = heading.bounding_box()
        if not box or box["x"] < 0 or box["x"] + box["width"] > 391:
            raise AssertionError("Decision title outside phone viewport")
    target = {
        21: "60 actual items",
        26: "The campaign may be unrelated",
        39: "The expectation booked",
        51: "72 in the proposed scenario",
        365: "What became of it",
    }[week]
    for label in [
        target,
        "60 actual items",
        "72 in the proposed scenario",
        "55 to 65 items",
        "actual 60",
        "No campaign effect established",
        "The campaign may be unrelated",
    ]:
        expect(p.get_by_text(label, exact=False).first).to_be_visible()
    p.get_by_text(target, exact=False).first.scroll_into_view_if_needed()
    if week != 21:
        return present(p, week, capture)


def run(p, week, *, capture=None):
    from . import retail

    if week in (21, 26, 39, 51, 365):
        if week == 21:
            decision(p, week, capture)
            return retail.restatement(p, capture)
        if week in (26, 39, 51, 365):
            retail.reopen(p, capture, mobile=week == 51)
        return decision(p, week, capture)
    if week == 0:
        text(p, "Settings").click()
        text(p, "System").click()
        expect(text(p, "System Stats")).to_be_visible(timeout=45000)
        expect(
            p.get_by_text(re.compile(r"In force: http://(localhost|127\.0\.0\.1):"))
        ).to_be_visible()
        if capture:
            return retail.day_zero(p, capture)
        return "partial", "Checked the local operator destination only."
    if week == 2:
        editor(p, "Northwind")
        expect(text(p, "13 tables")).to_be_visible()
        sql(
            p,
            "SELECT COUNT(*) orders, COUNT(DISTINCT OrderID) unique_ids FROM Orders",
            [(830, 830)],
        )
        editor(p, "theLook")
        sql(
            p,
            """SELECT COUNT(*) AS lines, COUNT(DISTINCT id) AS line_ids,
            COUNT(DISTINCT order_id) AS orders FROM thelook.order_items""",
            [(600, 600, 300)],
        )
        return retail.import_divisions(p, capture)
    if week == 4:
        editor(p, "theLook")
        sql(
            p,
            """SELECT COUNT(*) AS lines, COUNT(*) FILTER (WHERE status='Returned') AS returned,
            100 * COUNT(*) FILTER (WHERE status='Returned') / COUNT(*) AS rate FROM thelook.order_items""",
            [(LEDGER["rows"], dict(LEDGER["statuses"])["Returned"], 10)],
        )
        editor(p, "Northwind")
        sql(
            p,
            """SELECT COUNT(*) AS orders, ROUND(SUM(Freight), 2) AS freight,
            (SELECT ROUND(SUM(UnitPrice * Quantity * (1-Discount)), 2) FROM "Order Details") AS sales FROM Orders""",
            [
                (
                    LEDGER["orders"],
                    Decimal(LEDGER["freight"]),
                    round(Decimal(LEDGER["sales"]), 2),
                )
            ],
        )
        return retail.board_pack(p, capture)
    if week == 11:
        editor(p, "theLook")
        sql(
            p,
            """SELECT status, COUNT(*) AS lines, COUNT(DISTINCT order_id) AS orders
            FROM thelook.order_items GROUP BY status ORDER BY status""",
            [("Cancelled", 60, 30), ("Complete", 480, 240), ("Returned", 60, 30)],
        )
        return (
            "pass",
            "300 orders placed, 240 completed. Returns represent 60 items on 30 orders.",
        )
    if week == 13:
        editor(p, "Northwind")
        sql(
            p,
            """WITH categories_sales AS (
            SELECT c.CategoryName, SUM(d.Quantity*d.UnitPrice*(1-d.Discount)) AS net
            FROM "Order Details" d JOIN Products p ON d.ProductID=p.ProductID
            JOIN Categories c ON c.CategoryID=p.CategoryID GROUP BY c.CategoryName)
            SELECT COUNT(*) AS categories, ROUND(SUM(net),2) AS total,
            ROUND(MAX(CASE WHEN CategoryName='Beverages' THEN net END),2) AS beverages FROM categories_sales""",
            [(8, 1265793.04, 267868.18)],
        )
        return retail.q1(p, capture)
    if week == 14:
        return retail.regional(p)
    if week == 15:
        from . import regional

        return regional.run(p)
    if week == 20:
        editor(p, "theLook")
        sql(
            p,
            """WITH controls AS (SELECT i AS mask FROM range(8) s(i)),
        simulated AS (SELECT id,0 AS factor FROM thelook.order_items WHERE status='Returned'
          UNION ALL SELECT 1000000+i, CASE WHEN i<3 THEN 1 WHEN i<7 THEN 2 ELSE 4 END FROM range(12) s(i))
        SELECT mask,COUNT(*) AS qualifying FROM controls CROSS JOIN simulated
          WHERE factor=0 OR mask & factor > 0 GROUP BY mask ORDER BY mask""",
            list(enumerate([60, 63, 64, 67, 65, 68, 69, 72])),
        )
        return retail.replays(p, capture)
    if week == 42:
        return retail.pressure(p, capture)
    if week == 45:
        editor(p, "theLook")
        sql(
            p,
            """WITH refunds(id,amount) AS (VALUES (1,12.345::DECIMAL(10,3)),(1,12.345),(2,-12.345),(3,NULL)),
        unique_events AS (SELECT DISTINCT id,amount FROM refunds)
        SELECT (SELECT COUNT(*) FROM refunds) AS raw_rows, COUNT(*) AS events,
        COUNT(*)-COUNT(amount) AS missing, SUM(ROUND(amount,2)) AS net,ROUND(MAX(amount),2) AS largest,
        CASE WHEN SUM(amount)/NULLIF(COUNT(*)-3,0) IS NULL THEN 'undefined' ELSE 'invalid' END AS rate FROM unique_events""",
            [(4, 3, 1, 0, 12.35, "undefined")],
        )
        return (
            "pass",
            "Duplicate removed, reversal net 0.00, one missing value, 12.345 rounded to 12.35 and zero denominator undefined.",
        )
    if week == 48:
        return retail.recovery(p)
    raise ValueError(week)
