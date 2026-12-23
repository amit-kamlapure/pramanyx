"""Year One analytics. Create only local test fixtures and pause new monitors."""

from __future__ import annotations

import re
from uuid import uuid4
from urllib.parse import urlsplit, parse_qs

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page, TimeoutError as PlaywrightTimeout, expect

SHEET = "W07 returns control"
BOARD = "Board • Returned items and rate"
CRITICAL = "W08 Return rate • critical"
DUPLICATE = "W22 Return rate • duplicate"
AUTHORITATIVE = "W22 Returns • Authoritative"
EMBARGO = "W37 Embargo • independent review"
PLAN = [("2025-03", 100, 8, 7), ("2025-04", 200, 12, 7), ("2025-05", 300, 28, 7)]
WAIT = 35_000


class _Missing(Exception):
    """The layout or an existing fixture needed for this replay is unavailable."""


def _button(page, name):
    return page.get_by_role("button", name=name, exact=True)


def _text(page, text):
    return page.get_by_text(text, exact=True)


def _fixture(locator, name):
    try:
        locator.first.wait_for(state="visible", timeout=WAIT)
    except PlaywrightTimeout as exc:
        raise _Missing(f"{name} unavailable in this workspace or layout.") from exc
    expect(locator).to_have_count(1)
    return locator


def _open(page, name):
    rail = page.get_by_role("navigation")
    link = rail.get_by_role("link", name=re.compile(rf"^{re.escape(name)}(?:,|$)"))
    _fixture(link, name).click()
    # Leave the navigation tooltip so it cannot cover the next page's controls.
    page.mouse.move(1, 1)


def _connection(page, name):
    picker = page.get_by_role("combobox", name="Connection", exact=True)
    expect(picker).to_be_enabled(timeout=WAIT)
    if picker.inner_text().strip() != name:
        picker.click()
        _fixture(page.get_by_role("option", name=name, exact=True), name).click()
    expect(picker).to_have_text(name, timeout=WAIT)


def _plan_rows(table, cell_role):
    cells = table.get_by_role(cell_role)
    expect(cells).to_have_count(12, timeout=WAIT)
    expected = [str(value) for row in PLAN for value in row]
    expect(cells).to_have_text(expected)
    values = cells.all_inner_texts()
    return sum(map(int, values[2::4])), sum(map(int, values[1::4]))


def _sheet(page):
    _open(page, "Spreadsheets")
    # A failed sheet request is a runtime error, not a missing business fixture.
    problem = page.get_by_text(re.compile(r"^Could not read the sheets"))
    sheet = _text(page, SHEET)
    _fixture(sheet.or_(problem), SHEET)
    if problem.is_visible():
        raise AssertionError(problem.inner_text())
    _fixture(sheet, SHEET).click()
    grid = page.get_by_role("grid", name=SHEET)
    returned, lines = _plan_rows(grid, "gridcell")
    expect(grid.get_by_role("row", name=re.compile("^total"))).to_contain_text(
        re.compile(r"sum 600\b.*sum 48\b", re.S)
    )
    return returned, lines


def _run_query(page, count):
    page.get_by_test_id("sql-run").click()
    expect(_button(page, f"Results {count}")).to_be_visible(timeout=WAIT)
    expect(page.get_by_role("link", name=re.compile("^receipt "))).to_be_visible(
        timeout=WAIT
    )


def _report(page):
    _open(page, "SQL Editor")
    _connection(page, "theLook")
    page.get_by_role("radio", name=re.compile("^Saved")).click()
    board = page.get_by_role("region", name="Saved queries").get_by_role(
        "button", name=re.compile("^" + re.escape(BOARD) + r"\s")
    )
    _fixture(board, BOARD).click()
    editor = page.locator(".cm-content:visible")
    expect(editor).to_contain_text("FROM thelook.order_items", timeout=WAIT)
    # Do not execute a changed or multi-statement saved query in the shared demo.
    expected = (
        "SELECT COUNT(*) AS items, SUM(CASE WHEN status = 'Returned' THEN 1 ELSE 0 END) AS returned, "
        "ROUND(100.0 * SUM(CASE WHEN status = 'Returned' THEN 1 ELSE 0 END) / COUNT(*),2) AS return_pct "
        "FROM thelook.order_items"
    )
    assert " ".join(editor.inner_text().split()).rstrip(";") == expected, (
        "Saved board SQL changed. Review before running."
    )
    _run_query(page, 1)
    expect(page.locator("body")).to_contain_text(
        re.compile(r"items\s+returned\s+return_pct\s+1\s+600\s+60\s+10\b"),
        use_inner_text=True,
    )
    expect(_button(page, "Share")).to_be_enabled()
    # Share a newly authored statement without overwriting the board.
    title = "W07 line returns " + uuid4().hex[:8]
    _button(page, "New query").click()
    editor.click()
    page.keyboard.insert_text(expected)
    _run_query(page, 1)
    expect(page.get_by_test_id("saved-save")).to_have_attribute(
        "title", "Save the current query"
    )
    _button(page, "Save query").click()
    page.get_by_label("Save query as").fill(title)
    _button(page, "Save").click()
    _button(page, "Share").click()
    query_link = _shared_link(page, "query")
    actual = _sheet(page)
    assert actual == (48, 600), f"Planning sheet totals changed: {actual}"
    _button(page, "Share · Workspace").click()
    expect(
        _text(page, "Everyone in Workspace can read and edit this sheet.")
    ).to_be_visible()
    expect(_text(page, "Shared view")).to_be_visible()
    _button(page, "Done").click()
    _button(page, "Back to Spreadsheets").click()
    page.get_by_role("button", name=re.compile("^From a query or an answer")).click()
    dialog = page.get_by_role("dialog", name="New sheet")
    dialog.get_by_label("Name of the sheet").fill(title)
    dialog.get_by_label("The connection the query runs on").click()
    page.get_by_role("option", name="theLook", exact=True).click()
    dialog.get_by_label("The query", exact=True).fill(expected)
    _button(dialog, "Create sheet").click()
    _board_grid(page, title)
    _button(page, "Share · Workspace").click()
    expect(
        _text(page, "Everyone in Workspace can read and edit this sheet.")
    ).to_be_visible()
    _button(page, "Copy link").click()
    sheet_link = _shared_link(page, "sheet")
    # A cold colleague session has neither the author's editor nor connection state.
    # Local demo sessions share an operator. This checks reproducibility, not ACLs.
    context = page.context.browser.new_context(viewport={"width": 1440, "height": 910})
    try:
        reader = context.new_page()
        reader.goto(query_link)
        received = reader.locator(".cm-content:visible")
        expect(received).to_have_text(expected, timeout=WAIT)
        expect(
            reader.get_by_role("combobox", name="Connection", exact=True)
        ).to_have_text("theLook")
        _run_query(reader, 1)
        expect(reader.locator("body")).to_contain_text(
            re.compile(r"items\s+returned\s+return_pct\s+1\s+600\s+60\s+10\b"),
            use_inner_text=True,
        )
        reader.goto(sheet_link)
        _board_grid(reader, title)
        expect(_text(reader, "Shared view")).to_be_visible()
    finally:
        context.close()
    return (
        "pass",
        "Fresh browser reopened both shared links and reproduced 60/600 (10%) from theLook. Planning control 48/600. Same local operator.",
    )


def _shared_link(page, key):
    link = page.get_by_text(
        re.compile(r"^http://(?:localhost|127\.0\.0\.1):\d+/\?[^ ]*" + key + "=")
    ).inner_text(timeout=WAIT)
    url = urlsplit(link)
    assert url.netloc == urlsplit(page.url).netloc and parse_qs(url.query)[key]
    return link


def _board_grid(page, title):
    grid = page.get_by_role("grid", name=title, exact=True)
    expect(grid.get_by_role("gridcell")).to_have_text(["600", "60", "10"], timeout=WAIT)


def _schedules(page):
    _open(page, "Schedules & alerts")
    region = page.get_by_role("region", name="What runs by itself")
    for name in (CRITICAL, DUPLICATE):
        row = _fixture(
            region.get_by_role("link", name=re.compile("^" + re.escape(name))), name
        )
        expect(row).to_contain_text("Every Mon at 09:00 UTC")
        expect(row).to_contain_text("In the app")
        expect(row).to_contain_text(re.compile(r"Off\s*$"))


def _monitors(page):
    _button(page, "Open monitors").click()
    table = page.get_by_role("table", name="Monitors", exact=True)
    for name, threshold in ((CRITICAL, "7.50"), (DUPLICATE, "10")):
        row = table.get_by_role("row").filter(has_text=name)
        expect(row).to_contain_text(
            f"above 7, critical above {threshold}", timeout=WAIT
        )
        expect(row.get_by_role("switch")).not_to_be_checked()


def _alert_history(page):
    page.get_by_role("tab", name=re.compile("^Alerts")).click()
    history = page.get_by_role("region", name="Alerts", exact=True)
    for name, level, threshold in (
        (CRITICAL, "critical", "7.5"),
        (DUPLICATE, "warning", "7"),
    ):
        row = history.get_by_test_id("alert-row").filter(has_text=name)
        older = _button(history, "Load older alerts")
        expect(row.first.or_(older).first).to_be_visible(timeout=WAIT)
        while row.count() == 0 and older.is_visible():
            before = history.get_attribute("data-loaded")
            assert before and before != "all"
            older.click()
            expect(history).not_to_have_attribute("data-loaded", before, timeout=WAIT)
        expect(row).to_have_count(1, timeout=WAIT)
        expect(row).to_contain_text(f"8 above {level} threshold {threshold}")
        assert row.inner_text().count(name) == 1, f"Repeated alert title for {name}"
        expect(row).to_contain_text("acknowledged")
        expect(_button(row, f"Undo the acknowledgement of {name}")).to_be_visible()
        expect(row.get_by_role("button", name=re.compile("^×"))).to_have_count(0)


def _targets(page):
    returned, lines = _sheet(page)
    rate = 100 * returned / lines
    _open(page, "Briefing")
    _connection(page, "Workspace")
    proposal = f"Why is {CRITICAL} at 8 vs threshold 7.5?"
    # Briefing shows four pending proposals. Check the retained question in
    # the ledger when it has rolled off, then require the fresh one on Briefing.
    overflow = page.get_by_text(re.compile("more on the desk, not shown here"))
    expect(_text(page, proposal).or_(overflow).first).to_be_visible(timeout=90000)
    if not _text(page, proposal).is_visible():
        _open(page, "Decision log")
        page.get_by_role("tab", name="Inquiries", exact=True).click()
        old = page.get_by_test_id("needs-inq-norun").filter(
            has=page.get_by_title(proposal, exact=True)
        )
        _button(old, "Open").click()
        expect(
            _text(page, "The next run: a deep analysis of this question.")
        ).to_be_visible(timeout=WAIT)
        _open(page, "Briefing")
        _connection(page, "Workspace")
    _text(page, "Full Scorecard").click()
    _scorecard(page)
    _schedules(page)
    _monitors(page)
    _button(page, "Edit " + CRITICAL).click()
    dialog = page.get_by_role("dialog", name="Edit monitor")
    sql = dialog.get_by_role("textbox", name="Custom SQL").input_value()
    assert "100.0*sum(returned)/sum(lines)" in re.sub(r"\s+", "", sql.lower()), (
        "Wrong planning denominator"
    )
    pairs = [(int(a), int(b)) for a, b in re.findall(r"\((\d+),\s*(\d+)\)", sql)]
    assert pairs == [(returns, total) for _, total, returns, _ in PLAN], (
        "Monitor inputs differ from planning rows"
    )
    limit = float(dialog.get_by_label("Critical threshold").input_value())
    assert rate == 8 and rate > limit == 7.5, (
        f"Unexpected rate or critical limit: {rate}, {limit}"
    )
    expect(dialog.get_by_role("radio", name="Weekly")).to_be_checked()
    expect(
        dialog.get_by_role("radio", name=re.compile("Alert when above"))
    ).to_be_checked()
    _button(dialog, "Cancel").click()
    _alert_history(page)
    page.get_by_role("tab", name=re.compile("^Overview")).click()
    name = "W08 weekly plan " + uuid4().hex[:8]
    _fire(page, name, True, replay=True)
    _open(page, "Briefing")
    _connection(page, "Workspace")
    expect(_text(page, f"Why is {name} at 8 vs threshold 7.5?")).to_be_visible(
        timeout=90000
    )
    # The Briefing action opens the proposed inquiry without spending a model run.
    _button(page.get_by_role("row").filter(has_text=name), "Run it").click()
    expect(page.locator("body")).to_contain_text(name, timeout=WAIT)
    _assign(page, "Returns manager")
    _schedules(page)
    _monitors(page)
    _alert_history(page)
    alert = page.get_by_test_id("alert-row").filter(has_text=name)
    expect(alert).to_have_count(1)
    expect(alert).to_contain_text("8 above critical threshold 7.5")
    expect(alert.get_by_role("button", name=re.compile("^×"))).to_have_count(0)
    _button(alert, "Acknowledge").click()
    expect(_button(alert, "Undo the acknowledgement of " + name)).to_be_visible(
        timeout=WAIT
    )
    return (
        "pass",
        "Weekly scorecard 8% vs 7% target, 48/600. In-app 7.5% critical rule raised once across two Run now checks. Assigned Briefing inquiry.",
    )


RATE_SQL = "SELECT 100.0 * SUM(returned) / SUM(lines) AS return_pct FROM (VALUES (8,100),(12,200),(28,300)) AS plan(returned,lines)"


def _scorecard(page):
    title = "W08 weekly plan returns"
    expect(
        page.get_by_test_id("health-empty").or_(page.get_by_test_id("health-row")).first
    ).to_be_visible(timeout=WAIT)
    row = page.get_by_test_id("health-row").filter(has_text=title)
    if not row.count():
        _button(page, "Set a target").or_(_button(page, "Edit targets")).first.click()
        _connection(page, "Workspace")
        _button(page, "Add metric").click()
        dialog = page.get_by_role("dialog", name="New metric")
        dialog.get_by_label("Name", exact=True).fill("w08_weekly_plan_returns")
        dialog.get_by_label("Label", exact=True).fill(title)
        dialog.get_by_role("radio", name="One statement").click()
        dialog.get_by_label("SQL statement").fill(RATE_SQL.replace("100.0 *", "1.0 *"))
        unit = dialog.get_by_label("Unit", exact=True)
        if not unit.is_visible():
            dialog.locator("details").filter(
                has=page.get_by_label("Unit", exact=True)
            ).locator("summary").click()
        unit.fill("%")
        _text(dialog, "Targets and thresholds").click()
        for label, value in (
            ("Target value", "0.07"),
            ("Warning threshold", "0.001"),
            ("Critical threshold", "0.005"),
            ("Target period", "weekly"),
        ):
            dialog.get_by_label(label, exact=True).fill(value)
        dialog.get_by_label("Better when").click()
        page.get_by_role("option", name=re.compile("^Lower")).click()
        _button(dialog, "Create").click()
        expect(dialog).to_have_count(0, timeout=WAIT)
        _open(page, "Briefing")
        _connection(page, "Workspace")
        _text(page, "Full Scorecard").click()
    for text in ("8.0%", "aim ≤ 7.0%", "off target", "lower is better", "weekly"):
        expect(row).to_contain_text(text, timeout=WAIT)


def _fire(page, name, critical, replay=False):
    _button(page, "New monitor").click()
    dialog = page.get_by_role("dialog", name="New monitor")
    dialog.get_by_label("Name", exact=True).fill(name)
    dialog.get_by_role("radio", name="Custom SQL").click()
    dialog.get_by_role("textbox", name="Custom SQL").fill(RATE_SQL)
    dialog.get_by_label("Warning threshold").fill("7")
    dialog.get_by_label("Critical threshold").fill("7.5" if critical else "10")
    dialog.get_by_role("radio", name=re.compile("Alert when above")).click()
    dialog.get_by_role("radio", name="Weekly").click()
    expect(dialog.get_by_label("Notification")).to_have_text("In-app")
    _button(dialog, "Create monitor").click()
    row = page.get_by_test_id("monitor-row").filter(has_text=name)
    switch = row.get_by_role("switch")
    expect(switch).to_be_checked(timeout=WAIT)
    try:
        run = _button(row, f"Run {name} now")
        run.click()
        result = row.get_by_test_id("monitor-run-result")
        expect(result).to_contain_text(
            "Raised: " + ("critical" if critical else "warning"), timeout=WAIT
        )
        expect(row).to_contain_text("1 open")
        if replay:
            run.click()
            expect(result).to_contain_text(
                re.compile("not raised again", re.I), timeout=WAIT
            )
            expect(row).to_contain_text("1 open")
    finally:
        if switch.is_checked():
            switch.click()
        expect(switch).not_to_be_checked(timeout=WAIT)


def _lane(page, title):
    tab = page.get_by_role("tab", name=re.compile("^" + title))
    expect(tab).to_be_visible(timeout=95000)
    tab.click()
    return page.get_by_role("region", name=title, exact=True)


def _inquiry(page, name):
    queue = _lane(page, "To look after")
    summary = queue.get_by_role(
        "link", name=re.compile(r"open inquiries have no run yet")
    )
    individual = queue.get_by_role("link").filter(has_text=name)
    summary.or_(individual).click()
    grouped = summary.is_visible()
    page.get_by_test_id("needs-open-page").click()
    if grouped:
        row = page.get_by_test_id("needs-inq-norun").filter(has_text=name)
        expect(row).to_have_count(1, timeout=WAIT)
        _button(row, "Open").click()
    expect(page.locator("body")).to_contain_text(name, timeout=WAIT)


def _assign(page, person):
    page.get_by_label("Hand to", exact=True).fill(person)
    _button(page, "Hand over").click()
    expect(_button(page, f"Take {person} off")).to_be_visible(timeout=WAIT)


def _app(page, title, favorite=False):
    _open(page, "Apps")
    _connection(page, "Sheets")
    if favorite:
        _button(page, "Favorited").click()
        expect(_button(page, "Favorited")).to_have_attribute("aria-pressed", "true")
    _fixture(_button(page, title), title).click()
    expect(page.get_by_role("heading", name=title, exact=True)).to_be_visible(
        timeout=WAIT
    )
    table = page.get_by_role("table").filter(has_text="return_target_pct")
    actual = _plan_rows(table, "cell")
    assert actual == (48, 600), f"App totals changed: {actual}"


def _overlap(page):
    _schedules(page)
    search = page.get_by_role("searchbox", name="Search schedules")
    search.fill("W22 Return rate")
    expect(page.get_by_role("link", name=re.compile("^W08 Return rate"))).to_have_count(
        0
    )
    expect(
        page.get_by_role("link", name=re.compile("^W22 Return rate"))
    ).to_be_visible()
    search.clear()
    _monitors(page)
    _alert_history(page)
    suffix = uuid4().hex[:8]
    page.get_by_role("tab", name=re.compile("^Overview")).click()
    name = "W22 extra returns " + suffix
    _fire(page, name, False)
    _alert_history(page)
    extra = page.get_by_test_id("alert-row").filter(has_text=name)
    expect(extra).to_contain_text("8 above warning threshold 7")
    _button(extra, "Acknowledge").click()
    expect(extra).to_contain_text("acknowledged")
    _open(page, "Apps")
    _connection(page, "Sheets")
    title = "W22 Returns working copy " + suffix
    page.get_by_test_id("dashboard-new-open").click()
    page.get_by_test_id("dashboard-new-sql").click()
    page.get_by_label("The dashboard's name").fill(title)
    page.get_by_label("The dataset's name").fill("Planning return rate")
    page.get_by_test_id("add-data-sql").locator(".cm-content").click()
    page.keyboard.insert_text(RATE_SQL)
    page.get_by_test_id("add-data-check").click()
    expect(_text(page, title).first).to_be_visible(timeout=WAIT)
    _open(page, "Discover")
    page.get_by_role("group", name="Discover", exact=True).get_by_role("button", name="Browse", exact=True).click()
    field = page.get_by_label("Search Discover")
    results = page.get_by_test_id("discover-results")
    saved = page.get_by_test_id("discover-saved-searches")
    broad = "W22 all " + suffix
    narrow = "W22 duplicate " + suffix
    for query, label in (("W22 Returns", broad), (suffix, narrow)):
        field.fill(query)
        expect(_text(results, title).first).to_be_visible(timeout=WAIT)
        if label == broad:
            expect(_text(results, SHEET).first).to_be_visible(timeout=WAIT)
        else:
            expect(_text(results, SHEET)).to_have_count(0, timeout=WAIT)
        _button(saved, "Save this search").click()
        assert saved.get_by_title("Forget this search").count() < 20, "Search list full"
        saved.get_by_label("Name this search").fill(label)
        _button(saved, "Keep").click()
        expect(saved).to_contain_text(f"Kept as “{label}”")
    page.reload(wait_until="domcontentloaded")
    page.get_by_role("group", name="Discover", exact=True).get_by_role("button", name="Browse", exact=True).click()
    for label, query in ((broad, "W22 Returns"), (narrow, suffix)):
        _button(saved, label).click()
        expect(field).to_have_value(query)
        expect(_text(results, title).first).to_be_visible(timeout=WAIT)
        if label == broad:
            expect(_text(results, SHEET).first).to_be_visible(timeout=WAIT)
        else:
            expect(_text(results, SHEET)).to_have_count(0, timeout=WAIT)
    for label in (broad, narrow):
        _button(saved, "Forget " + label).click()
        expect(saved).to_contain_text(f"Forgot “{label}”")
    _app(page, AUTHORITATIVE, favorite=True)
    expect(_button(page, title)).to_have_count(0)
    expect(_button(page, f"Take {AUTHORITATIVE} off your favorites")).to_be_visible()
    return (
        "pass",
        "Silenced and acknowledged an overlapping weekly alert. Reopened two saved searches, isolated the authoritative favorite from the working dashboard and confirmed 48/600.",
    )


def _embargo(page, capture=None):
    _app(page, EMBARGO)
    page.reload(wait_until="domcontentloaded", timeout=30_000)
    expect(page.get_by_role("heading", name=EMBARGO, exact=True)).to_be_visible(
        timeout=WAIT
    )
    expect(page.get_by_role("contentinfo")).to_contain_text("App draft", timeout=WAIT)
    expect(_button(page, "Publish…")).to_be_visible(timeout=WAIT)
    expect(_button(page, "View published")).to_have_count(0)
    _button(page, "More for this app").click()
    expect(page.get_by_role("menuitem", name=re.compile("^Subscribe"))).to_be_disabled()
    page.get_by_role("menuitem", name="History", exact=True).click()
    history = page.get_by_role("complementary", name="History")
    versions = history.get_by_role("listitem")
    expect(versions.first).to_contain_text(re.compile(r"unpublished\s*current"))
    expect(versions.nth(1)).to_contain_text("published to Owner")
    # Publish only an isolated test app. Never republish the retained embargo.
    _open(page, "Home")
    _open(page, "Apps")
    page.get_by_test_id("dashboard-new-open").click()
    page.get_by_test_id("dashboard-new-empty").click()
    title = "W37 owner review " + uuid4().hex[:8]
    page.get_by_label("The dashboard's name").fill(title)
    page.get_by_label("What this dashboard is for — its first note").fill(
        "Planning control · 48 returns on 600 lines · 8%"
    )
    page.get_by_test_id("dashboard-start-empty").click()
    expect(_text(page, title).first).to_be_visible(timeout=WAIT)
    _button(page, "Publish…").click()
    panel = page.get_by_test_id("dashboard-publish")
    owner = panel.get_by_role("checkbox", name="Publish to Owner", exact=True)
    owner.click()
    expect(owner).to_be_checked()
    expect(panel.get_by_role("checkbox", checked=True)).to_have_count(1)
    panel.get_by_test_id("dashboard-publish-go").click()
    published = _button(page, "Published…")
    expect(published).to_be_visible(timeout=WAIT)
    published.click()
    expect(owner).to_be_checked(timeout=WAIT)
    expect(panel.get_by_role("checkbox", checked=True)).to_have_count(1)
    _button(panel, "Unpublish the App").click()
    expect(_button(page, "Publish…")).to_be_visible(timeout=WAIT)
    page.reload(wait_until="domcontentloaded")
    expect(_text(page, title).first).to_be_visible(timeout=WAIT)
    expect(_button(page, "Publish…")).to_be_visible(timeout=WAIT)
    expect(_button(page, "View published")).to_have_count(0)
    _button(page, "More for this app").click()
    expect(page.get_by_role("menuitem", name=re.compile("^Subscribe"))).to_be_disabled()
    if urlsplit(page.url).netloc != "127.0.0.1:3211":
        return (
            "partial",
            "Owner-only app withdrawn. Signed recipient drill requires the isolated frontend at 127.0.0.1:3211.",
        )
    from scripts.verify_identity_ui import main as signed_drill

    signed_drill(
        ["--embargo"], embargo_browser=page.context.browser, embargo_capture=capture
    )
    page.bring_to_front()
    return (
        "pass",
        "Owner-only withdrawal and signed group removal verified. Finance lost cached and reloaded figures. Existing preview and new subscription refused. Schedulers off, no email sent.",
    )


def _triage(page):
    _open(page, "Inbox")
    lane = page.get_by_role("tab", name=re.compile("^To look after"))
    # The inbox aggregates multiple queues, including the full knowledge review.
    expect(lane).to_be_visible(timeout=95_000)
    if lane.get_attribute("aria-selected") != "true":
        lane.click()
    queue = page.get_by_role("region", name="To look after")
    summary = queue.get_by_role(
        "link", name=re.compile("open inquiries have no run yet")
    )
    if summary.is_visible():
        summary.click()
        page.get_by_test_id("needs-open-page").click()
        for name in (CRITICAL, DUPLICATE):
            _fixture(page.get_by_test_id("needs-inq-norun").filter(has_text=name), name)
        _open(page, "Inbox")
        _lane(page, "To look after")
    else:
        for name in (CRITICAL, DUPLICATE):
            _fixture(
                queue.get_by_role(
                    "link", name=re.compile("^Why is " + re.escape(name))
                ),
                name + " inquiry",
            )
    page.get_by_role("tab", name=re.compile("^Alerts")).click()
    alerts = page.get_by_role("region", name="Alerts", exact=True)
    expect(alerts).to_be_visible()
    expect(alerts).not_to_contain_text(CRITICAL)
    expect(alerts).not_to_contain_text(DUPLICATE)
    _schedules(page)
    _monitors(page)
    _alert_history(page)
    page.get_by_role("tab", name=re.compile("^Overview")).click()
    batch = "W41 " + uuid4().hex[:8] + " "
    names = [batch + str(i) for i in range(9)]
    case = names[4]
    for name in names:
        _fire(page, name, name == case, replay=name == case)
    _open(page, "Inbox")
    alerts = _lane(page, "Alerts")
    rows = alerts.get_by_test_id("needs-row").filter(has_text=batch)
    expect(rows).to_have_count(len(names), timeout=WAIT)
    critical = rows.filter(has_text="critical")
    expect(critical).to_have_count(1)
    expect(critical).to_contain_text(case)
    expect(rows.filter(has_text="warning")).to_have_count(8)
    critical.get_by_role("link").click()
    expect(page.get_by_test_id("needs-open")).to_contain_text("7.5")
    _inquiry(page, case)
    _assign(page, "Returns manager")
    _button(page, "Close this inquiry").click()
    page.get_by_label("Believed at the start").fill("The plan was within 7.5%.")
    lesson = "48 returns on 600 lines exceeded 7.5%."
    page.get_by_label("Turned out").fill(lesson)
    _button(page, "Close it").click()
    expect(_text(page, lesson)).to_be_visible(timeout=WAIT)
    expect(_button(page, "Close this inquiry")).to_have_count(0)
    page.reload(wait_until="domcontentloaded")
    expect(_text(page, lesson)).to_be_visible(timeout=WAIT)
    expect(page.locator("body")).to_contain_text("Returns manager")
    expect(page.locator("body")).to_contain_text("answered")
    _open(page, "Inbox")
    _lane(page, "Alerts")
    for name in [case] + [n for n in names if n != case]:
        row = rows.filter(has_text=name)
        row.get_by_role("link").click()
        info = page.get_by_test_id("needs-open")
        expect(info).to_contain_text(name)
        _button(info, "Acknowledge").click()
        expect(row).to_have_count(0, timeout=WAIT)
    _schedules(page)
    _monitors(page)
    _alert_history(page)
    event = page.get_by_test_id("alert-row").filter(has_text=case)
    expect(event).to_have_count(1)
    expect(event).to_contain_text("acknowledged")
    expect(_button(event, "Undo the acknowledgement of " + case)).to_be_visible()
    expect(event.get_by_role("button", name=re.compile("^×"))).to_have_count(0)
    return (
        "pass",
        "Located one critical among eight warnings, assigned its inquiry to Returns manager, closed as answered once and verified the acknowledgement after reload.",
    )


def _chart(page):
    # Reproduce the original three-row visual challenge as a local SQL result.
    # No table writes, model, connection IDs or chart state injected into the page.
    data = (
        " FROM (VALUES ('2025-03', 8101, 98), ('2025-04', 8302, 102), "
        "('2025-05 (5 days)', 9903, 19)) AS control(period,order_id,units)"
    )
    _open(page, "SQL Editor")
    _connection(page, "Workspace")
    _button(page, "New query").click()
    editor = page.locator(".cm-content:visible")
    editor.click()
    page.keyboard.insert_text("SELECT *" + data)
    _run_query(page, 3)
    body = page.locator("body")
    expect(body).to_contain_text(
        re.compile(r"2025-05 \(5 days\)\s+9903\s+19\b"), use_inner_text=True
    )
    _button(page, "Chart").click()
    _button(page, "Edit visualization").click()
    remove = _button(page, "Take Order ID off Color")
    if remove.is_visible():
        remove.click()
    _button(page, "Y axis: Units").click()
    fields = page.get_by_role("listbox", name="Y axis: choose the field")
    expect(fields.get_by_role("option", name="Units", exact=True)).to_be_visible()
    expect(fields.get_by_role("option", name="Order ID", exact=True)).to_have_count(0)
    page.keyboard.press("Escape")
    _button(page, "Y axis: properties").click()

    def axis(low, high):
        page.get_by_label("Lowest on the value axis", exact=True).fill(str(low))
        page.get_by_label("Highest on the value axis", exact=True).fill(str(high))
        page.keyboard.press("Tab")

    axis(97, 103)
    expect(body).to_contain_text(
        re.compile(r"97\s+98\s+99\s+100\s+101\s+102\s+103"), use_inner_text=True
    )
    axis(0, 110)
    expect(body).to_contain_text(
        re.compile(r"\b0\s+20\s+40\s+60\s+80\s+100"), use_inner_text=True
    )
    _button(page, "Close Edit visualization").click()
    _button(page, "New query").click()
    editor.click()
    page.keyboard.insert_text(
        "SELECT period, units"
        + data
        + " WHERE period IN ('2025-03','2025-04') ORDER BY period"
    )
    _run_query(page, 2)
    expect(body).to_contain_text(
        re.compile(r"period\s+units\s+1\s+2025-03\s+98\s+2\s+2025-04\s+102"),
        use_inner_text=True,
    )
    _button(page, "Chart").click()
    expect(body).to_contain_text(
        re.compile(
            r"Mar 2025\s+Apr 2025\s+Period\s+0\s+20\s+40\s+60\s+80\s+100\s+Units"
        ),
        use_inner_text=True,
    )
    return (
        "pass",
        "Rejected the ID as measure, reversed 97–103 truncation and excluded five-day May. March 98 vs April 102 units.",
    )


def run(page: Page, week: int, *, capture=None) -> tuple[str, str]:
    """Start from the provided Home tab. Leave the last inspected evidence visible."""
    checks = {
        7: _report,
        8: _targets,
        12: _chart,
        22: _overlap,
        37: lambda tab: _embargo(tab, capture),
        41: _triage,
    }
    if week not in checks:
        raise ValueError(f"Unsupported analytics week {week}")
    try:
        return checks[week](page)
    except _Missing as exc:
        return "blocked", str(exc)
    except PlaywrightTimeout as exc:
        raise AssertionError(f"W{week:02} UI action timed out: {exc}") from exc
    except PlaywrightError as exc:
        raise AssertionError(f"W{week:02} UI failed: {exc}") from exc


EMBARGO_IMAGES = (
    "audience",
    "permitted",
    "scheduled",
    "revoked",
    "cached",
    "reload",
    "held",
    "refused",
)


def embargo_receipt(folder):
    import hashlib
    import json
    from datetime import datetime, timezone

    report = {
        "drill": "W37",
        "status": "pass",
        "finished": datetime.now(timezone.utc).isoformat(),
        "scope": "Signed local group removal. Cached app, reload, existing delivery preview and new subscription refused. Schedulers off. No email sent.",
        "images": {
            key: hashlib.sha256((folder / (key + ".png")).read_bytes()).hexdigest()
            for key in EMBARGO_IMAGES
        },
    }
    (folder / "receipt.json").write_text(json.dumps(report, indent=2) + "\n")
    print(report["scope"], flush=True)


def signed_embargo(browser, check, capture):
    """A fresh organization, two actual signed users, no scheduler or outbound send."""
    from .identity import assign

    owner = check(browser, "owner")
    expect(owner.get_by_test_id("fig-you")).to_contain_text("Owner")
    assign(owner, "Finance")
    reader = check(browser, "finance")
    expect(reader.get_by_test_id("fig-you")).to_contain_text("Editor")
    try:
        _signed_app(owner, reader, capture)
    except Exception:
        capture(owner, "owner-failure.png")
        capture(reader, "reader-failure.png")
        raise


def _signed_app(owner, reader, capture):
    address = "finance@example.invalid"
    member = "user:" + address
    groups = owner.locator("#access-groups")
    _button(groups, "Create group").click()
    dialog = owner.get_by_role("dialog")
    dialog.get_by_label("Group id").fill("embargo")
    _button(dialog, "Create group").click()
    _button(groups, "Open").click()
    for principal in ("user:owner@example.invalid", member):
        _button(groups, "Add member").click()
        dialog.get_by_role("textbox").fill(principal)
        _button(dialog, "Add member").click()
        expect(_button(groups, "Remove " + principal)).to_be_visible()
    capture(owner, "audience.png")
    _open(owner, "Apps")
    _connection(owner, "Workspace")
    owner.get_by_test_id("dashboard-new-open").click()
    owner.get_by_test_id("dashboard-new-empty").click()
    title = "W37 restricted finance"
    secret = "Embargoed returns 48 of 600 lines"
    owner.get_by_label("The dashboard's name").fill(title)
    owner.get_by_label("What this dashboard is for — its first note").fill(secret)
    owner.get_by_test_id("dashboard-start-empty").click()
    expect(_text(owner, title).first).to_be_visible(timeout=WAIT)
    _button(owner, "Publish…").click()
    panel = owner.get_by_test_id("dashboard-publish")
    audience = panel.get_by_role(
        "checkbox", name=re.compile("^Publish to embargo$", re.I)
    )
    audience.click()
    expect(panel.get_by_role("checkbox", checked=True)).to_have_count(1)
    panel.get_by_test_id("dashboard-publish-go").click()
    expect(_button(owner, "Published…")).to_be_visible(timeout=WAIT)
    _open(reader, "Apps")
    _connection(reader, "Workspace")
    _button(reader, title).click(timeout=WAIT)
    shared = reader.get_by_test_id("dashboard-shared")
    expect(shared).to_contain_text(secret, timeout=WAIT)
    expect(shared.get_by_test_id("dashboard-shared-by")).to_contain_text(
        re.compile("embargo.*read-only", re.I)
    )
    capture(reader, "permitted.png")
    print("Signed finance reader saw the published figures", flush=True)

    def subscription():
        _button(owner, "More for this app").click()
        owner.get_by_test_id("dashboard-subscribe-open").click()
        expect(dialog.get_by_label("Also send a first copy now")).not_to_be_checked()
        expect(dialog.get_by_test_id("dashboard-subscribe-when")).to_contain_text(
            "Nothing is sent now"
        )

    subscription()
    email = dialog.get_by_label("Email address")
    save = dialog.get_by_test_id("dashboard-subscribe-save")
    email.fill(address)
    save.click()
    held = dialog.get_by_test_id("dashboard-subscription").filter(has_text=address)
    expect(held).to_have_count(1)
    capture(owner, "scheduled.png")
    owner.keyboard.press("Escape")
    _open(owner, "Settings")
    owner.get_by_role("tab", name="Access", exact=True).click()
    _button(groups, "Open").click()
    _button(groups, "Remove " + member).click()
    expect(_button(groups, "Remove " + member)).to_have_count(0)
    expect(_button(groups, "Remove user:owner@example.invalid")).to_be_visible()
    expect(groups).to_contain_text("1 member")
    capture(owner, "revoked.png")
    print("Removed only Finance from the publishing group", flush=True)
    reader.bring_to_front()

    def refused():
        expect(_text(reader, "This app is no longer published to you.")).to_be_visible(
            timeout=35000
        )
        expect(shared).to_have_count(0)
        expect(reader.locator("body")).not_to_contain_text(secret)
        expect(_button(reader, "Start my dashboard from this")).to_have_count(0)

    refused()
    capture(reader, "cached.png")
    reader.reload(wait_until="domcontentloaded")
    refused()
    capture(reader, "reload.png")
    _open(owner, "Apps")
    _connection(owner, "Workspace")
    _button(owner, title).click(timeout=WAIT)
    expect(_button(owner, "Published…")).to_be_visible(timeout=WAIT)
    expect(owner.locator("body")).to_contain_text(secret)
    subscription()
    _button(held, "Preview").click()
    denial = "This app is not shared with that recipient."
    expect(dialog.get_by_test_id("dashboard-subscribe-preview")).to_have_text(
        denial, timeout=WAIT
    )
    capture(owner, "held.png")
    email.fill(address)
    save.click()
    expect(dialog.get_by_test_id("dashboard-subscribe-problem")).to_contain_text(denial)
    expect(held).to_have_count(1)
    capture(owner, "refused.png")
