"""Year One steward checks against the retained demo, through the visible UI only.

Reference figures come from Year-One-Results.xlsx and Reference.json. Only isolated training fixtures may be approved or retired.
"""

from __future__ import annotations

import re
from urllib.parse import urljoin, urlsplit
from uuid import uuid4

from playwright.sync_api import Page, TimeoutError as PlaywrightTimeout, expect

from .business import editor, sql

_WAIT = 35_000
_ITEMS = "SELECT COUNT(*) AS returned_items FROM thelook.order_items WHERE (status = 'Returned')"
_ORDERS = "SELECT COUNT(DISTINCT order_id) AS returned_orders FROM thelook.order_items WHERE (status = 'Returned')"


class _Missing(Exception):
    """A prerequisite is absent from a loaded list."""


def _role(parent, role, name):
    return parent.get_by_role(role, name=name, exact=True)


def _click(parent, role, name):
    _role(parent, role, name).click(timeout=_WAIT)


def _pick(page, name, value):
    field = _role(page, "combobox", name)
    expect(field).to_be_enabled(timeout=_WAIT)
    if field.inner_text().strip() != value:
        field.click()
        option = _role(page, "option", value)
        if name == "Connection":
            expect(_role(page, "option", "Workspace")).to_be_visible(timeout=_WAIT)
            if not option.count():
                page.keyboard.press("Escape")
                raise _Missing(f"{value} connection unavailable in this workspace.")
        option.click(timeout=_WAIT)
    if name == "Next relationship":
        # Selecting a relationship appends a step and resets the picker.
        target = value.split(" · ")[0]
        expect(
            page.get_by_text(
                re.compile(r"^\d+ · .+ → " + re.escape(target) + r"$")
            ).first
        ).to_be_visible(timeout=_WAIT)
    else:
        expect(field).to_have_text(value, timeout=_WAIT)


def _open(page, tool, connection="theLook"):
    _click(page, "link", tool)
    expect(_role(page, "heading", tool)).to_be_attached(timeout=_WAIT)
    _pick(page, "Connection", connection)


def _ontology(page):
    _open(page, "Ontology")
    _click(page, "radio", "Connection")
    _click(page, "radio", "Register")
    entities = _role(page, "table", "Entities")
    for pattern in (
        r"^Order 300 ✓ order_id thelook\.orders ",
        r"^OrderItem 600 ✓ id thelook\.order_items ",
    ):
        expect(entities.get_by_role("row", name=re.compile(pattern))).to_be_visible(
            timeout=_WAIT
        )


def _metrics(page, connection="theLook"):
    _open(page, "Semantic Layer", connection)
    _click(page, "tab", "Metrics")
    expect(_role(page, "region", "Metrics")).to_be_visible(timeout=90000)


def _metric(page, label):
    return _role(page, "region", "Metrics").get_by_role(
        "button", name=re.compile("^" + re.escape(label) + r"\s")
    )


def _overview(page, label, sql):
    row = _metric(page, label)
    if sql == _ITEMS:
        row = row.filter(has_not=page.get_by_text("draft", exact=True))
    expect(row).to_be_visible(timeout=_WAIT)
    if row.get_attribute("aria-expanded") != "true":
        row.click()
    _click(page, "tab", "Overview")
    view = page.get_by_test_id("metric-overview")
    expect(view).to_contain_text(sql, timeout=_WAIT)
    return view


def _grouped(page, label, value):
    _click(page, "tab", "Grouped")
    panel = page.get_by_test_id("metric-grouped")
    expect(_role(panel, "combobox", "Grouped by")).to_have_text(
        "Nothing — its one figure", timeout=_WAIT
    )
    expect(_role(panel, "combobox", "By period")).to_have_text("No period")
    _click(panel, "button", "Show")
    expect(panel.get_by_role("listitem")).to_have_text(
        [f"{label} {value}"], use_inner_text=True, timeout=_WAIT
    )
    _click(panel, "button", "The statement it ran")
    return panel


def _input(form, name, value):
    _role(form, "textbox", name).fill(value)


def _clone(page):
    _click(page, "button", "Tools")
    _click(page, "menuitem", "Clone plan")
    form = _role(page, "dialog", "New metric")
    expect(form).to_be_visible()
    expect(_role(form, "textbox", "Filters")).to_have_value("")
    return form


def _create(page, form, name, label, measure, filters="", statement=""):
    _input(form, "Name", name)
    _input(form, "Label", label)
    if statement:
        _click(form, "radio", "One statement")
        _input(form, "SQL statement", statement)
    else:
        _input(form, "Measure", measure)
        _input(form, "Filters", filters)
    _click(form, "button", "Create")
    expect(form).to_be_hidden(timeout=15000)
    detail = page.get_by_test_id("metric-overview")
    expect(detail).to_contain_text(name)
    expect(detail).to_contain_text("draft")
    return detail


def _word(page, term):
    _click(page, "tab", "Words & format")
    _input(page, "Another word", term)
    page.get_by_test_id("metric-synonym-add").click()
    expect(page.get_by_test_id("metric-synonyms")).to_contain_text(term)
    expect(_role(page, "textbox", "Another word")).to_have_value("")


def _lookup(page, term, label):
    _input(page, "Look up a metric", term)
    matches = _role(page, "region", "Metric matches")
    buttons = matches.get_by_role("button")
    expect(buttons.first).to_contain_text(label)
    buttons.first.click()
    return matches


def _reload(page, connection="theLook"):
    page.reload(wait_until="domcontentloaded", timeout=60000)
    expect(_role(page, "combobox", "Connection")).to_have_text(
        connection, timeout=_WAIT
    )


def _fixture(
    page, original, formula, name, label, measure, term, filters="", statement=""
):
    _overview(page, original, formula)
    if not _metric(page, label).count():
        if statement:
            _click(page, "button", "Add metric")
            form = _role(page, "dialog", "New metric")
        else:
            form = _clone(page)
        _create(page, form, name, label, measure, filters, statement)
    _overview(page, label, statement or f"SELECT {measure} AS {name}")
    _click(page, "tab", "Words & format")
    if not _role(page, "button", f"Take “{term}” off").count():
        _word(page, term)


def _vocabulary(page):
    _ontology(page)
    _metrics(page, "Northwind")
    freight = _overview(
        page, "Order freight", "SELECT SUM(Freight) AS order_freight FROM Orders"
    )
    expect(freight).to_contain_text("approved v")
    _grouped(page, "Order freight", "64,942.69")

    _pick(page, "Connection", "theLook")
    coverage = _role(page, "region", "Coverage")
    for name in (
        r"^Orders & sales .*900 rows · 2 tables",
        r"^Returns .*600 rows · 1 table",
    ):
        expect(coverage.get_by_role("button", name=re.compile(name))).to_be_visible(
            timeout=_WAIT
        )
    rate = _metric(page, "Return rate")
    expect(rate).to_contain_text("The share of sold lines that the customer sent back.")
    expect(rate).to_contain_text("ratio")
    expect(rate).to_contain_text("not bound")
    _overview(page, "Orders with returns", _ORDERS)
    _click(page, "tab", "Approval")
    expect(page.get_by_test_id("metric-detail")).to_contain_text(
        "currently reads 30.", timeout=_WAIT
    )
    expect(_overview(page, "Returned items", _ITEMS)).to_contain_text("approved v")
    panel = _grouped(page, "Returned items", "60")
    sql = panel.get_by_test_id("metric-grouped-sql")
    expect(sql).to_contain_text("thelook.order_items")
    expect(sql).to_contain_text("status = 'Returned'")
    _pick(page, "By period", "month")
    # A new breakdown must not show the old all-time number or its SQL.
    expect(panel.get_by_role("listitem")).to_have_count(0)
    expect(sql).to_be_hidden()
    _click(panel, "button", "Show")
    expect(panel.get_by_role("listitem")).to_have_text(
        re.compile(r"^2026-01-01(?: 00:00:00)?\s+60$"),
        use_inner_text=True,
        timeout=_WAIT,
    )
    if not sql.is_visible():
        _click(panel, "button", "The statement it ran")
    expect(sql).to_contain_text("DATE_TRUNC('MONTH'")
    count = "Shop returns count"
    rate_label = "Shop returns percentage"
    ratio = "100.0 * SUM(CASE WHEN status = 'Returned' THEN 1 ELSE 0 END) / NULLIF(COUNT(*), 0)"
    _fixture(
        page,
        "Returned items",
        _ITEMS,
        "shop_returns_count",
        count,
        "COUNT(*)",
        "shop returned lines",
        "status = 'Returned'",
    )
    _fixture(
        page,
        "Returned items",
        _ITEMS,
        "shop_returns_pct",
        rate_label,
        ratio,
        "shop return rate",
    )
    _pick(page, "Connection", "Northwind")
    freight_sql = "SELECT SUM(Freight) AS order_freight FROM Orders"
    _fixture(
        page,
        "Order freight",
        freight_sql,
        "wholesale_shipping",
        "Wholesale freight",
        "SUM(Freight)",
        "wholesale carriage",
    )
    revenue = 'SELECT ROUND(SUM(UnitPrice * Quantity * (1 - Discount)), 2) AS wholesale_revenue FROM "Order Details"'
    _fixture(
        page,
        "Order freight",
        freight_sql,
        "wholesale_revenue",
        "Wholesale revenue",
        "",
        "wholesale net sales",
        statement=revenue,
    )
    # A fresh reader must find each definition from the words alone.
    _reload(page, "Northwind")
    _lookup(page, "wholesale carriage", "Wholesale freight")
    expect(page.get_by_test_id("metric-overview")).to_contain_text("SUM(Freight)")
    _lookup(page, "wholesale net sales", "Wholesale revenue")
    expect(page.get_by_test_id("metric-overview")).to_contain_text(revenue)
    _click(page, "tab", "Approval")
    expect(page.get_by_test_id("metric-detail")).to_contain_text("1,265,793.04")
    _pick(page, "Connection", "theLook")
    for term, label, formula, value in [
        (
            "shop returned lines",
            count,
            "COUNT(*) AS shop_returns_count FROM thelook.order_items WHERE (status = 'Returned')",
            "60",
        ),
        ("shop return rate", rate_label, ratio, "10"),
    ]:
        _lookup(page, term, label)
        expect(page.get_by_test_id("metric-overview")).to_contain_text(formula)
        _click(page, "tab", "Approval")
        expect(page.get_by_test_id("metric-detail")).to_contain_text(
            f"currently reads {value}."
        )
    return (
        "pass",
        "Reloaded four draft terms by synonym. 60 of 600 lines (10%) across 30 of 300 orders. Wholesale revenue 1,265,793.04 and freight 64,942.69.",
    )


def _impact_rows(page, *rows):
    table = _role(page, "table", "Impact by relationship")
    expect(table.get_by_role("row")).to_have_text(
        ["Through Dropped Extra Value", *rows], use_inner_text=True, timeout=_WAIT
    )


def _simulate(page):
    _click(page, "button", "Simulate impact")
    expect(_role(page, "button", "Count each source once")).to_be_visible(timeout=_WAIT)
    expect(
        page.get_by_text("Fanout can inflate totals.", exact=False).first
    ).to_be_visible(timeout=_WAIT)


def _joins(page):
    _ontology(page)
    _click(page, "radio", "Impact")
    _pick(page, "Source entity", "Order")
    _pick(page, "Impact measure", "Count rows")
    _pick(page, "Next relationship", "OrderItem · order_id = order_id")
    _pick(page, "Next relationship", "Product · product_id = id")
    _simulate(page)
    _impact_rows(page, "Order 0 0 300", "OrderItem 0 300 600", "Product 0 300 600")
    expect(
        page.get_by_text("Measured N:1 · 600 of 600 source rows match", exact=False)
    ).to_be_visible()
    _click(page, "button", "Count each source once")
    _impact_rows(page, "Order 0 0 300", "OrderItem 0 300 300", "Product 0 300 300")

    _pick(page, "Connection", "Northwind")
    expect(
        page.get_by_text("Read only · main · Up to 4 joins", exact=True)
    ).to_be_visible(timeout=_WAIT)
    _pick(page, "Source entity", "Order")
    _pick(page, "Next relationship", "OrderDetail · OrderID = OrderID")
    # Run the raw field and the governed definition separately on the same path.
    for measure in ("Sum of Freight", "Order freight · approved v1"):
        _pick(page, "Impact measure", measure)
        _simulate(page)
        path = page.get_by_label("Join path", exact=True)
        expect(path).to_contain_text("830 rows")
        expect(path).to_contain_text("2,155 rows")
        expect(
            page.get_by_text(
                "830 of 830 source rows matched · 693 matched more than once",
                exact=False,
            )
        ).to_be_visible()
        summary = page.get_by_label("Repeated rows", exact=True)
        expect(summary).to_contain_text("64,942.69")
        expect(summary).to_contain_text("207,306.1")
        _impact_rows(page, "Order 0 0 64,942.69", "OrderDetail 0 1,325 207,306.1")
        _click(page, "button", "Count each source once")
        _impact_rows(page, "Order 0 0 64,942.69", "OrderDetail 0 1,325 64,942.69")
        expect(
            page.get_by_text("Each matching source row contributes once.", exact=False)
        ).to_be_visible()
    editor(page, "Northwind")
    sql(
        page,
        """WITH repeated AS (
        SELECT a.OrderID, a.Freight AS first_cost, b.Freight AS second_cost
        FROM "Order Details" d JOIN Orders a ON d.OrderID=a.OrderID
        JOIN Orders b ON d.OrderID=b.OrderID)
        SELECT COUNT(*), ROUND(SUM(first_cost + second_cost),2),
        (SELECT ROUND(SUM(cost),2) FROM (SELECT OrderID, MAX(first_cost) AS cost FROM repeated GROUP BY OrderID))
        FROM repeated""",
        [(2155, 414612.20, 64942.69)],
    )
    page.goto(urljoin(page.url, "/intelligence"), wait_until="domcontentloaded")
    _click(page, "button", "Answers")
    _pick(page, "Connection", "Northwind")
    page.get_by_role("button", name=re.compile("^Show order freight")).first.click()
    ref = page.get_by_role("article").get_by_text(re.compile("^Receipt ")).inner_text()
    protect = _role(page, "button", "Protect answer")
    existing = page.get_by_role(
        "button",
        name=re.compile("View protected baseline|Protected · View in Assurance"),
    )
    expect(protect.or_(existing).first).to_be_visible()
    created = not existing.is_visible()
    if created:
        protect.click()
    existing.click()
    measure = _role(page, "textbox", "Measure")
    expect(measure).to_have_value("SUM(Freight)")
    try:
        _click(page, "button", "Replay all")
        expect(page.get_by_text("Replay complete", exact=True)).to_be_visible(
            timeout=_WAIT
        )
        result = _role(page, "region", "Replay results").first
        expect(result).to_contain_text("Passed ·")
        expect(result).to_contain_text("64,942.69")
        measure.fill("SUM(Freight + Freight)")
        _click(page, "button", "Preview impact")
        expect(result).to_contain_text("Blocked ·")
        expect(result).to_contain_text("The answer changed.")
        expect(result).to_contain_text("129,885.38")
    finally:
        if created:
            expect(
                page.get_by_text("Original receipt", exact=True).locator("../..")
            ).to_contain_text(ref)
            page.get_by_text("Protection settings", exact=True).click()
            _input(page, "Reason for removal", "End of isolated freight replay")
            _click(page, "button", "Remove protection")
            expect(measure).to_be_hidden()
    return (
        "pass",
        "Two Order joins repeated freight to 414,612.20. Grouping once per order retained 64,942.69. Protected replay passed and blocked the double charge in preview.",
    )


def _approve(page, name):
    assert re.fullmatch(r"steward_(orders|completed|retired)_[a-f0-9]{8}", name)
    expect(page.get_by_test_id("metric-overview")).to_contain_text(name)
    page.get_by_role("tab", name=re.compile("^Approval")).click()
    panel = page.get_by_test_id("metric-governance")
    if _role(panel, "button", "Propose").count():
        _click(panel, "button", "Propose")
    if _role(panel, "button", "Deprecate").is_visible():
        expect(panel).to_contain_text("approved v")
        return
    approve = _role(panel, "button", "Approve")
    expect(approve).to_be_visible()
    approve.click()
    dialog = _role(page, "dialog", "Approval required")
    done = _role(panel, "button", "Deprecate")
    expect(dialog.or_(done)).to_be_visible(timeout=_WAIT)
    if dialog.is_visible():
        expect(dialog.locator("code")).to_have_text(name)
        expect(dialog).to_contain_text("Publish a governed metric")
        _click(dialog, "button", "Approve for this scope")
        expect(dialog).to_be_hidden(timeout=_WAIT)
    try:
        expect(done).to_be_visible(timeout=_WAIT)
    except AssertionError as error:
        raise AssertionError(panel.inner_text()[-380:]) from error
    expect(panel).to_contain_text("approved v")


def _memory(page):
    _metrics(page)
    _overview(page, "Returned items", _ITEMS)
    _click(page, "tab", "Words & format")
    word = _role(page, "textbox", "Another word")
    expect(word).to_be_visible(timeout=_WAIT)
    word.fill("returned lines")
    expect(_role(page.get_by_test_id("metric-detail"), "button", "Add")).to_be_enabled()
    word.clear()
    _open(page, "Memory")
    private = _role(page, "region", "Yours")
    expect(private).to_contain_text(
        re.compile(r"\d+ corrections? · \d+ said right · \d+ memor"), timeout=_WAIT
    )
    trusted = _role(page, "region", "Queries it trusts")
    expect(trusted).to_contain_text("only approved ones reach a prompt", timeout=_WAIT)
    _click(trusted, "button", "Seed a trusted query")
    expect(_role(trusted, "combobox", "Trusted query connection")).to_have_text(
        "theLook", timeout=_WAIT
    )
    expect(_role(trusted, "button", "Seed")).to_be_disabled()
    _click(trusted, "button", "Close")
    queue = _role(page, "region", "Trusted queries to approve")
    rows = queue.locator('div[data-testid^="tq-"]').filter(
        has_text="How many orders included a return?"
    )
    proposed = rows.filter(has_text="Proposed · theLook")
    failed = rows.filter(has_text="Verification failed")
    expect(proposed).to_have_count(1, timeout=_WAIT)
    expect(failed).to_contain_text("out of every prompt. Workspace")
    expect(_role(failed, "button", "Approve")).to_have_count(0)
    expect(_role(failed, "button", "Re-verify & propose")).to_be_visible()
    _click(proposed, "button", "SQL")
    expect(proposed).to_contain_text(
        "SELECT count(DISTINCT order_id) AS returned_orders FROM thelook.order_items WHERE status='Returned'"
    )
    queue.scroll_into_view_if_needed()
    token = uuid4().hex[:8]
    term = "orders sent back " + token
    name = "steward_orders_" + token
    label = "Returned purchases " + token
    wrong = "Line tally " + token
    _metrics(page)
    _overview(page, "Returned items", _ITEMS)
    _create(
        page,
        _clone(page),
        "line_tally_" + token,
        wrong,
        "COUNT(*)",
        "status = 'Returned'",
    )
    _word(page, term)
    _lookup(page, term, wrong)
    expect(page.get_by_test_id("metric-overview")).to_contain_text("COUNT(*)")
    # Reuse only a previous drill's verified definition. Each correction
    # gets a new phrase without multiplying approved definitions on reruns.
    prior = _role(page, "region", "Metrics").get_by_role(
        "button", name=re.compile(r"^Returned purchases [a-f0-9]{8} ")
    )
    if prior.count():
        suffix = prior.first.inner_text().split()[2]
        name = "steward_orders_" + suffix
        label = "Returned purchases " + suffix
        _overview(
            page,
            label,
            f"SELECT COUNT(DISTINCT order_id) AS {name} FROM thelook.order_items WHERE (status = 'Returned')",
        )
    else:
        _create(
            page,
            _clone(page),
            name,
            label,
            "COUNT(DISTINCT order_id)",
            "status = 'Returned'",
        )
    _word(page, term)
    _click(page, "tab", "Overview")
    _approve(page, name)
    assert any("proposed → approved" in v for v in _history(page))
    _reload(page)
    matches = _lookup(page, term, label)
    expect(matches).to_contain_text("Approved match")
    expect(matches.get_by_role("button")).to_have_count(2)
    expect(page.get_by_test_id("metric-overview")).to_contain_text(
        "COUNT(DISTINCT order_id)"
    )
    _grouped(page, label, "30")
    matches.get_by_role("button").filter(has_text=wrong).click()
    _click(page, "tab", "Words & format")
    _click(page, "button", f"Take “{term}” off")
    expect(page.get_by_test_id("metric-synonyms")).not_to_contain_text(term)
    expect(matches.get_by_role("button")).to_have_count(1)
    _open(page, "Memory")
    expect(private).to_contain_text("correction")
    expect(private).not_to_contain_text(term)
    _click(page, "link", "Discover")
    page.get_by_role("group", name="Discover", exact=True).get_by_role("button", name="Browse", exact=True).click()
    search = page.get_by_test_id("discover-search")
    results = page.get_by_test_id("discover-results")
    search.fill(term)
    expect(results).to_contain_text(label)
    expect(results).not_to_contain_text(wrong)
    picker = page.get_by_title("Switch workspace", exact=True)
    picker.click()
    page.get_by_text("Harbour West", exact=True).filter(visible=True).last.click()
    page.reload(wait_until="domcontentloaded")
    expect(picker).to_contain_text("Harbour West")
    _click(page, "link", "Discover")
    page.get_by_role("group", name="Discover", exact=True).get_by_role("button", name="Browse", exact=True).click()
    search.fill(term)
    expect(results).to_contain_text("No matches in the sources you can access")
    expect(results).not_to_contain_text(label)
    return (
        "pass",
        f"Metric lookup ranked approved {name} above the line tally for {term}. Distinct orders 30. Alias withdrawn from tally, absent from Yours and Harbour West Discover.",
    )


def _history(page):
    _click(page, "tab", "Versions")
    versions = page.get_by_test_id("metric-detail").get_by_role("listitem")
    expect(versions.first).to_contain_text("current", timeout=_WAIT)
    expect(versions.last).to_contain_text("first kept", timeout=_WAIT)
    return versions.all_inner_texts()


def _cleanup(page):
    _metrics(page)
    view = _overview(page, "Returned items", _ITEMS)
    expect(view).to_contain_text("approved v")
    before = _history(page)
    assert any("proposed → approved" in v for v in before), (
        "Missing approval in metric history"
    )
    _click(page, "button", "Tools")
    expect(_role(page, "menuitem", "Remove — deprecate it first")).to_be_disabled()
    page.keyboard.press("Escape")
    _click(page, "button", "Edit")
    form = _role(page, "dialog", "Edit Returned items")
    _role(form, "textbox", "Name").fill("items_returned")
    _role(form, "textbox", "Label").fill("Items returned")
    _role(form, "textbox", "Filters").fill("status IN ('Returned', 'Cancelled')")
    expect(form.get_by_test_id("metric-parts-statement")).to_have_text(
        "SELECT COUNT(*) AS items_returned FROM thelook.order_items WHERE (status IN ('Returned', 'Cancelled'))"
    )
    _click(form, "button", "Cancel")
    expect(form).to_be_hidden()
    page.reload(wait_until="domcontentloaded", timeout=60_000)
    expect(_role(page, "combobox", "Connection")).to_have_text("theLook", timeout=_WAIT)
    expect(_overview(page, "Returned items", _ITEMS)).to_contain_text("approved v")
    expect(_metric(page, "Items returned")).to_have_count(0)
    assert _history(page) == before, "Cancelling the rename changed the version trail"
    _click(page, "tab", "Overview")
    view.scroll_into_view_if_needed()
    pending = _role(page, "region", "Metrics").get_by_role(
        "button", name=re.compile(r"^Completed purchases [a-f0-9]{8} ")
    )
    token = (
        pending.first.inner_text().split()[2] if pending.count() else uuid4().hex[:8]
    )
    name = "steward_completed_" + token
    label = "Completed purchases " + token
    new_name = "steward_retired_" + token
    new_label = "Closed purchases " + token
    if pending.count():
        _overview(
            page,
            label,
            f"SELECT COUNT(DISTINCT order_id) AS {name} FROM thelook.order_items WHERE (status = 'Complete')",
        )
    else:
        _create(
            page,
            _clone(page),
            name,
            label,
            "COUNT(DISTINCT order_id)",
            "status = 'Complete'",
        )
    _approve(page, name)
    _grouped(page, label, "240")
    semantic_url = page.url
    evidence = page
    evidence.goto(urljoin(page.url, "/intelligence"), wait_until="domcontentloaded")
    _click(evidence, "button", "Metrics")
    _pick(evidence, "Connection", "theLook")
    evidence.get_by_placeholder("Find a metric").fill(name)
    expect(_role(evidence, "heading", label)).to_be_visible()
    _click(evidence, "button", "Run verified answer")
    _click(evidence, "button", "Inspect receipt")
    receipt = evidence.get_by_role("article")
    expect(receipt.get_by_text("240", exact=True).first).to_be_visible()
    reference = receipt.get_by_text(re.compile("^Receipt ")).inner_text()
    snapshot = receipt.get_by_text(re.compile("^Snapshot ")).inner_text()[:21]
    page.goto(semantic_url, wait_until="domcontentloaded")
    _overview(page, label, name)
    _click(page, "tab", "Usage")
    usage = _role(page, "region", "Metric usage")
    expect(usage.locator("summary")).to_be_visible(timeout=_WAIT)
    if not usage.get_by_text("Ledger " + token, exact=False).count():
        _input(usage, "New dashboard or monitor name", "Ledger " + token)
        _click(usage, "button", "Pin in new dashboard")
    expect(usage).to_contain_text("Ledger " + token + " · v1")
    if not usage.get_by_text("Review " + token, exact=False).count():
        _input(usage, "New dashboard or monitor name", "Review " + token)
        _click(usage, "button", "Create paused daily monitor")
    expect(usage).to_contain_text("Review " + token + " · paused")
    _click(page, "button", "Edit")
    form = _role(page, "dialog", "Edit " + label)
    _input(form, "Name", new_name)
    _input(form, "Label", new_label)
    _click(form, "button", "Save")
    expect(form).to_be_hidden()
    moved = _overview(page, new_label, new_name)
    expect(moved).to_contain_text("proposed")
    # A move changes the registry key. Keep the new steward on the proposed
    # definition so Versions can show its review before the second approval.
    _click(page, "button", "Edit")
    form = _role(page, "dialog", "Edit " + new_label)
    form.get_by_text("Ownership and checks", exact=True).click()
    _input(form, "Owner", "Retail operations")
    _click(form, "button", "Save")
    expect(form).to_be_hidden()
    expect(_overview(page, new_label, new_name)).to_contain_text("Retail operations")
    _approve(page, new_name)
    _click(page, "tab", "Usage")
    _input(usage, "Referenced metric", name)
    _click(usage, "button", "Check usage")
    expect(usage).to_contain_text(name + " · 1 ledger pins · 1 monitors")
    _pick(page, "Replacement metric", new_label + " · " + new_name)
    _click(usage, "button", "Replace pin")
    expect(usage).to_contain_text(name + " · 0 ledger pins · 1 monitors")
    _click(usage, "button", "Replace on paused monitor")
    expect(usage).to_contain_text(name + " · 0 ledger pins · 0 monitors")
    _reload(page)
    _overview(page, new_label, new_name)
    _click(page, "tab", "Usage")
    expect(usage).to_contain_text("Ledger " + token + " · v2")
    expect(usage).to_contain_text("Review " + token + " · paused")
    _click(page, "tab", "Approval")
    _click(page, "button", "Deprecate")
    expect(page.get_by_test_id("metric-governance")).to_contain_text("deprecated")
    _reload(page)
    _lookup(page, new_name, new_label)
    versions = _history(page)
    assert any("approved → deprecated" in v for v in versions)
    assert any("proposed → approved" in v for v in versions)
    page.goto(urljoin(page.url, "/intelligence"), wait_until="domcontentloaded")
    _click(page, "button", "Answers")
    _pick(page, "Connection", "theLook")
    page.get_by_placeholder("Question, metric or receipt").fill(
        reference.removeprefix("Receipt ")
    )
    receipt = page.get_by_role("article")
    expect(receipt).to_contain_text(reference)
    expect(receipt).to_contain_text(snapshot)
    expect(receipt).to_contain_text("Historical version")
    expect(receipt.get_by_text("240", exact=True).first).to_be_visible()
    return (
        "pass",
        f"{name} renamed to {new_name}. Repaired ledger pin and paused daily schedule, retired and verified history and original {reference}, {snapshot}, 240 purchases.",
    )


def _plan(page):
    _metrics(page)
    label = "Orders with returns"
    previous = None
    for attempt in range(2):
        view = _overview(page, label, _ORDERS)
        expect(view).to_contain_text("Finance")
        expect(view).to_contain_text("draft")
        expect(_metric(page, label)).not_to_contain_text("defined twice")
        versions = _history(page)
        if attempt:
            assert versions == previous, "Plan version history changed on reload"
        previous = versions
        _click(page, "button", "Edit")
        form = _role(page, "dialog", "Edit " + label)
        expect(_role(form, "textbox", "Name")).to_have_value("returned_orders")
        expect(_role(form, "textbox", "Measure")).to_have_value(
            "COUNT(DISTINCT order_id)"
        )
        expect(_role(form, "textbox", "Filters")).to_have_value("status = 'Returned'")
        form.get_by_text("Targets and thresholds", exact=True).click()
        for field, amount in (
            ("Target value", "25"),
            ("Warning threshold", "3"),
            ("Critical threshold", "5"),
        ):
            expect(_role(form, "spinbutton", field)).to_have_value(amount)
        expect(_role(form, "combobox", "Better when")).to_have_text(
            "Lower — below the target is good"
        )
        expect(_role(form, "textbox", "Target period")).to_have_value("monthly")
        expect(_role(form, "textbox", "Benchmark source")).to_have_value("FY27 review")
        if not attempt:
            form.get_by_text("Ownership and checks", exact=True).click()
            expect(_role(form, "textbox", "Owner")).to_have_value("Finance")
            _click(form, "button", "Cancel")
            expect(form).to_be_hidden()
            page.reload(wait_until="domcontentloaded", timeout=60_000)
            expect(_role(page, "combobox", "Connection")).to_have_text(
                "theLook", timeout=_WAIT
            )
    _click(form, "button", "Cancel")
    _click(page, "tab", "Usage")
    usage = _role(page, "region", "Metric usage")
    summary = usage.locator("summary")
    expect(summary).to_be_visible()
    summary.click()
    subscriptions = usage.locator("details").inner_text()
    form = _clone(page)
    expect(_role(form, "textbox", "Measure")).to_have_value("COUNT(DISTINCT order_id)")
    form.get_by_text("Targets and thresholds", exact=True).click()
    for field, amount in (
        ("Target value", "20"),
        ("Warning threshold", "2"),
        ("Critical threshold", "4"),
    ):
        spin = _role(form, "spinbutton", field)
        expect(spin).to_have_value("")
        spin.fill(amount)
    _input(form, "Benchmark source", "FY28 review")
    name = "fy28_returns_" + uuid4().hex[:8]
    label = "FY28 plan " + name[-8:]
    dates = [
        "status = 'Returned'",
        "created_at >= '2027-04-01'",
        "created_at < '2028-04-01'",
    ]
    _create(page, form, name, label, "COUNT(DISTINCT order_id)", "\n".join(dates))
    _reload(page)
    view = _overview(page, label, "WHERE " + " AND ".join("(" + x + ")" for x in dates))
    expect(view).to_contain_text("draft")
    expect(view).not_to_contain_text("Finance")
    _click(page, "button", "Edit")
    form = _role(page, "dialog", "Edit " + label)
    expect(_role(form, "textbox", "Filters")).to_have_value("\n".join(dates))
    form.get_by_text("Targets and thresholds", exact=True).click()
    for field, amount in (
        ("Target value", "20"),
        ("Warning threshold", "2"),
        ("Critical threshold", "4"),
    ):
        expect(_role(form, "spinbutton", field)).to_have_value(amount)
    expect(_role(form, "textbox", "Benchmark source")).to_have_value("FY28 review")
    expect(_role(form, "textbox", "Target period")).to_have_value("monthly")
    _click(form, "button", "Cancel")
    _click(page, "tab", "Usage")
    expect(usage).to_contain_text(
        name + " · 0 ledger pins · 0 monitors · 0 direct grants"
    )
    summary.click()
    expect(usage.locator("details")).to_have_text(subscriptions, use_inner_text=True)
    return (
        "pass",
        f"{name} cloned from FY27. April 2027 to March 2028, monthly target 20, thresholds 2/4. No copied grants, watches or subscriptions.",
    )


def run(page: Page, week: int) -> tuple[str, str]:
    """Start on the runner's Home page and leave the final evidence in view."""
    origin = urlsplit(page.url)
    if origin.hostname not in ("127.0.0.1", "localhost", "::1"):
        return "blocked", "Requires the isolated local Year One demo."
    checks = {3: _vocabulary, 10: _joins, 25: _memory, 38: _cleanup, 50: _plan}
    if week not in checks:
        raise ValueError(f"No governance exercise for W{week:02d}")
    try:
        return checks[week](page)
    except _Missing as missing:
        return "blocked", str(missing)
    except PlaywrightTimeout as exc:
        raise AssertionError(f"W{week:02d} UI step timed out: {exc}") from exc
