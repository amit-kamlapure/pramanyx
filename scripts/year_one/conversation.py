"""Year One conversational checks against the frozen Harbour Retail samples."""

import re
from datetime import datetime, timedelta
from time import monotonic
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from playwright.sync_api import Page, TimeoutError as PlaywrightTimeout, expect


# Independent Year One ledger controls. Never take an earlier answer as the oracle.
RETURNS = "Returned items"
FREIGHT = "Order freight"
SOURCE = {RETURNS: "theLook", FREIGHT: "Northwind"}
VALUE = {RETURNS: "60", FREIGHT: "64,942.69"}
WAIT = 45000


class _Missing(Exception):
    """A known fixture or setup prerequisite is absent."""


def _button(root, name):
    return root.get_by_role("button", name=name, exact=True)


def _go(page, destination):
    page.get_by_role("link", name=destination, exact=True).click()
    page.keyboard.press("Escape")


def _pick(page, name):
    box = page.get_by_role("combobox", name="Connection", exact=True)
    expect(box).to_be_enabled(timeout=WAIT)
    if box.inner_text().strip() != name:
        box.press("Enter")
        option = page.get_by_role("option", name=name, exact=True)
        try:
            option.wait_for(state="visible", timeout=10000)
        except PlaywrightTimeout as exc:
            raise _Missing(f"{name} missing in Connection picker") from exc
        option.click()
    expect(box).to_have_text(name)


def _metric(page, metric, *, discovered=False):
    if not discovered:
        _go(page, "Semantic Layer")
    _pick(page, SOURCE[metric])
    catalog = page.get_by_role("region", name="Metrics", exact=True)
    row = catalog.get_by_role("button", name=re.compile("^" + metric + r"\b"))
    row = row.filter(has_not=page.get_by_text("draft", exact=True))
    expect(row).to_be_visible(timeout=WAIT)
    fields = row.inner_text().splitlines()
    if discovered:
        expect(row).to_have_attribute("aria-expanded", "true", timeout=WAIT)
    else:
        row.click()
    expect(catalog).to_contain_text(re.compile(r"approved v\d+"), timeout=WAIT)
    if metric == RETURNS:
        expect(catalog).to_contain_text("status = 'Returned'")
        expect(catalog).to_contain_text("thelook.order_items.created_at")
    else:
        expect(catalog).to_contain_text("SUM(Freight) over Orders")
    # Read the actual Owner column, never the approver or a neighbouring draft.
    owner = fields[-4]
    expect(
        row.get_by_title("No owner recorded" if owner == "—" else owner, exact=True)
    ).to_have_text(owner)
    panel = page.get_by_role("complementary", name="Ask")
    if not panel.is_visible():
        _button(page, "Open Ask").click()
    _button(panel, "New conversation").click()
    expect(panel).to_contain_text("Asking about the metric " + metric, timeout=WAIT)
    return panel, owner


def _send(root, question):
    root.get_by_role("textbox", name="Your question").fill(question)
    _button(root, "Send").click()
    expect(
        root.get_by_text(question, exact=True).filter(visible=True).first
    ).to_be_visible(timeout=WAIT)
    expect(_button(root, "Send")).to_be_visible(timeout=WAIT)


def _week():
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    end = today - timedelta(days=today.weekday())
    return end - timedelta(days=7), end


def _answer(root, metric, weekly=False, leave_open=False):
    question = "Show " + metric.lower() + (" last week" if weekly else "")
    before = _button(root, "1 source").count()
    _send(root, question)
    if root.get_by_text("Model setup needed", exact=True).is_visible():
        raise _Missing(f"{question} requires model setup")
    sources = _button(root, "1 source")
    expect(sources).to_have_count(before + 1, timeout=WAIT)
    value = "0" if weekly else VALUE[metric]
    heading = root.get_by_role(
        "heading", name=re.compile("^" + metric + r" (was|·|came to|from)")
    ).last
    if weekly:
        start, end = _week()
        expect(heading).to_have_text(
            re.compile(rf"^{re.escape(metric)} from {start} up to {end} (?:came to|was) 0[.]$")
        )
    else:
        expect(heading).to_have_text(
            re.compile(rf"^{metric} (?:was|came to|·) {value.replace('.', '[.]')}[.]?$")
        )
    sources.last.click()
    drawer = root.get_by_test_id("result-source").filter(visible=True)
    expect(drawer.get_by_role("cell", name=value, exact=True)).to_be_visible()
    sql = " ".join(drawer.inner_text().lower().split()).split("open in the sql editor")[
        -1
    ]
    assert "as governed" in sql and " join " not in sql and " union " not in sql, sql
    if metric == RETURNS:
        assert "count(*)" in sql and "from thelook.order_items " in sql, sql
        assert "status = 'returned'" in sql and "freight" not in sql, sql
        if weekly:
            assert (
                f"created_at >= '{start}'" in sql and f"created_at < '{end}'" in sql
            ), sql
        else:
            assert "created_at" not in sql, sql
    else:
        assert (
            "sum(t0.freight)" in sql and "from orders " in sql and "where " not in sql
        ), sql
    if not leave_open:
        _button(drawer, "Close").click()
        expect(drawer).to_be_hidden()


def _first_try(page, crowded=False):
    started = monotonic()
    catalog = ""
    if crowded:
        _go(page, "Discover")
        page.get_by_role("group", name="Discover", exact=True).get_by_role("button", name="Browse", exact=True).click()
        kinds = page.get_by_test_id("discover-kinds")
        tables = kinds.get_by_role("region", name="Tables", exact=True)
        expect(tables).to_be_visible(timeout=WAIT)
        size = int(
            re.search(r"Tables\s*([\d,]+)", tables.inner_text())[1].replace(",", "")
        )
        metrics = kinds.get_by_role("region", name="Metrics", exact=True)
        more = _button(metrics, "View all Metrics")
        if more.is_visible():
            more.click()
            metrics = page.get_by_test_id("discover-results")
            expect(metrics).to_be_visible(timeout=WAIT)
            while metrics.get_by_role("button", name=re.compile("^Show more")).count():
                rows = metrics.get_by_test_id("discover-row")
                previous = rows.count()
                metrics.get_by_role("button", name=re.compile("^Show more")).click()
                expect(rows.nth(previous)).to_be_visible(timeout=WAIT)
        matches = metrics.get_by_role(
            "link", name=re.compile("^Returned items theLook")
        )
        expect(metrics).to_contain_text("Orders with returns")
        assert size >= 40, f"Expected 40+ tables, found {size}"
        if matches.count() < 2:
            raise _Missing(f"Crowded catalog needs two theLook metrics named Returned items. Found {matches.count()}.")
        total = metrics.get_by_test_id("discover-row").count()
        catalog = f"Discover: {size} tables, {total} metrics, {matches.count()} same-name metrics and distinct order draft."
        matches.filter(has_not=page.get_by_text("Draft", exact=True)).click()
        page.get_by_role("complementary", name="Browse details").get_by_role(
            "button", name="Open its page", exact=True
        ).click()
    panel, owner = _metric(page, RETURNS, discovered=crowded)
    # Duplicate definitions may disagree. Resolve the executed version from
    # the signed-off plan in this question's receipt, never by label alone.
    contact = panel.get_by_role("tabpanel", name="New conversation").get_by_text(
        re.compile(
            r"^(No owner recorded for this metric|Metric owner · |Definitions disagree on the owner)"
        )
    )
    expect(contact).to_be_visible(timeout=WAIT)
    conflict = contact.inner_text().startswith("Definitions disagree")
    expect(_button(panel, "1 source")).to_have_count(0)
    _answer(panel, RETURNS, weekly=True)
    control_start = monotonic()
    _answer(panel, RETURNS)
    control_time = monotonic() - control_start
    page.goto(
        urljoin(page.url, "/intelligence"), wait_until="domcontentloaded", timeout=60000
    )
    _button(page, "Answers").click()
    _pick(page, "theLook")
    question = "Show returned items last week"
    page.get_by_role("complementary").get_by_role(
        "button", name=re.compile("^" + question + " ")
    ).first.click(timeout=WAIT)
    receipt = page.get_by_role("article")
    expect(receipt.get_by_role("heading", name=question, exact=True)).to_be_visible(
        timeout=WAIT
    )
    provenance = receipt.get_by_role("region", name="Metric provenance")
    expect(provenance).to_contain_text("Matches approved version", timeout=WAIT)
    start, end = _week()
    for part in (
        f"start · {start}",
        f"End (exclusive) · {end}",
        "status = 'Returned'",
        "From thelook.order_items",
    ):
        expect(provenance).to_contain_text(part)
    actual = (
        provenance.get_by_text(re.compile("^Metric owner · "))
        .inner_text()
        .split(" · ", 1)[1]
    )
    actual = "—" if actual == "Unassigned" else actual
    if not conflict:
        assert owner == actual, (owner, actual)
    else:
        catalog += f" Conflicting definitions. Register owner {owner}, used exact approved receipt."
    owner = actual
    elapsed = monotonic() - started - control_time
    return elapsed, owner, catalog


# Keep the observed first attempt only within this calendar run.
_first_cohort = None


def _intern(page, week):
    global _first_cohort
    if week == 5:
        _first_cohort = _first_try(page)
        elapsed, owner, catalog = _first_cohort
    else:
        baseline = _first_cohort
        if baseline is None:
            # A standalone W40 run needs its own independently timed W05 control.
            control = page.context.browser.new_page(viewport=page.viewport_size)
            try:
                control.goto(urljoin(page.url, "/"), wait_until="domcontentloaded")
                expect(control.get_by_title("Switch workspace")).to_contain_text(
                    "Default", timeout=WAIT
                )
                expect(
                    control.get_by_text("Recent work", exact=True).first
                ).to_be_visible(timeout=WAIT)
                baseline = _first_try(control)
            finally:
                control.close()
            page.bring_to_front()
        elapsed, owner, catalog = _first_try(page, crowded=True)
    start, end = _week()
    result = (
        f"theLook order_items, status Returned, created_at [{start}, {end}): 0 matching rows "
        f"(outside fixture coverage), 60 all-time. Owner {owner if owner != '—' else 'unassigned'}. "
        f"First weekly ask {elapsed:.1f}s automated, no help or edits."
    )
    if week == 40:
        original, previous_owner, _ = baseline
        return "pass", (
            f"{catalog} W05 {original:.1f}s vs W40 {elapsed:.1f}s ({elapsed - original:+.1f}s). "
            f"First attempt counts 1/1 vs 1/1, full task including owner "
            f"{int(previous_owner != '—')}/1 vs {int(owner != '—')}/1. "
            f"Simulated cohorts, one operator. {result}"
        )
    return ("partial" if owner == "—" else "pass"), result + catalog


def _switch(page):
    panel, _ = _metric(page, FREIGHT)
    _answer(panel, FREIGHT)
    _pick(page, "theLook")
    warning = panel.get_by_role("status").filter(has_text="Still asking about")
    expect(warning).to_contain_text(
        "Still asking about Northwind. The page shows theLook.", use_inner_text=True
    )
    question = "what about last month?"
    draft = panel.get_by_role("textbox", name="Your question")
    draft.fill(question)
    _button(panel, "Send").click()
    expect(panel.get_by_role("alert")).to_contain_text("Which source should answer?")
    expect(draft).to_have_value(question)
    expect(_button(panel, "Send to this conversation’s source")).to_be_visible()
    expect(panel.get_by_text("Model setup needed", exact=True)).to_have_count(0)
    expect(warning).to_be_visible()
    expect(_button(panel, "1 source")).to_have_count(1)
    _button(panel, "Ask here").click()
    blank = panel.get_by_role("tabpanel", name="New conversation")
    expect(blank).to_contain_text("Ask your data anything")
    expect(blank).not_to_contain_text(re.compile("freight|64,942|last month", re.I))
    _answer(panel, RETURNS, leave_open=True)
    return "pass", (
        "Northwind Orders freight 64,942.69. Switch warned thread stayed on Northwind. "
        "Last month held as a draft for source clarification. Ask here cleared history and returned theLook 60."
    )


def _compare(page):
    panel, _ = _metric(page, FREIGHT)
    _answer(panel, FREIGHT)
    _button(panel, "Hide Ask").click()
    page.goto(urljoin(page.url, "/"), wait_until="domcontentloaded")
    panel, _ = _metric(page, RETURNS)
    _answer(panel, RETURNS)
    _button(panel, "New conversation").click()
    _button(panel, "Ask without it").click()
    _send(panel, "Compare theLook and Northwind sales side by side")
    active = panel.get_by_role("tabpanel")
    expect(active).to_contain_text("No figures were combined.", timeout=WAIT)
    _send(
        panel,
        "Add theLook and Northwind sales together without currency conversion or calendar mapping",
    )
    expect(active.get_by_test_id("conversation-turn")).to_have_count(2)
    expect(active.get_by_test_id("conversation-turn").last).to_contain_text(
        "Ask separately", timeout=WAIT
    )
    expect(_button(panel, "1 source")).to_have_count(0)
    for heading in panel.get_by_role("heading").all_inner_texts():
        assert not re.search(r"\d", heading), heading
    expect(panel.get_by_role("cell")).to_have_count(0)
    _button(panel, "Compare").click()
    dialog = page.get_by_role("dialog", name="Explain the difference")
    for metric in (RETURNS, FREIGHT):
        dialog.get_by_role("searchbox").fill("Show " + metric.lower())
        dialog.get_by_role(
            "button",
            name=re.compile(
                rf"^Ask · {re.escape(VALUE[metric])} Show {metric.lower()} "
            ),
        ).first.click()
    expect(dialog.get_by_role("status")).to_contain_text(
        "No currency conversion or calendar alignment has been verified", timeout=WAIT
    )
    expect(dialog.get_by_role("status")).to_contain_text(
        "A numerical change would be misleading"
    )
    for key, metric in zip("AB", (RETURNS, FREIGHT)):
        card = dialog.locator("section").filter(has=_button(page, "Change " + key))
        expect(card).to_contain_text(SOURCE[metric])
        expect(card).to_contain_text(VALUE[metric])
        expect(card).to_contain_text("Show " + metric.lower())
    expect(
        dialog.get_by_role("row", name="Formula COUNT(*) SUM(Freight)")
    ).to_be_visible()
    expect(dialog.get_by_role("rowheader", name="Total")).to_have_count(0)
    expect(dialog.get_by_role("columnheader", name="B − A")).to_have_count(0)
    dialog.get_by_text("Recorded answers and SQL", exact=True).click()
    sql = dialog.locator("pre").all_inner_texts()
    assert (
        len(sql) == 2 and "thelook.order_items" in sql[0] and "FROM Orders" in sql[1]
    ), sql
    assert not any(re.search(r"\b(join|union|convert)\b", q, re.I) for q in sql), sql
    return "pass", (
        "Separate theLook returned items 60 and Northwind freight 64,942.69 side by side. "
        "Verified independent SQL, no delta or total. Sales unverified and withheld. "
        "Unmapped arithmetic refused. No sales figures verified."
    )


def _briefing(page):
    _go(page, "Briefing")
    _pick(page, "theLook")
    article = page.get_by_role("article")
    start, end = _week()
    withheld = f"No data for the week {start} to {end - timedelta(days=1)}"
    expect(article).to_contain_text(withheld, timeout=WAIT, use_inner_text=True)
    expect(article).to_contain_text("data ends 2026-01-13, before this range")
    page.get_by_role("radio", name="Custom").click()
    page.get_by_label("First day", exact=True).fill("2024-01-01")
    page.get_by_label("Last day", exact=True).fill("2026-01-13")
    _button(page, "Show").click()
    # The lead is intentionally excluded from the changes table.
    lead = article.get_by_test_id("brief-lead-value")
    row = article.get_by_role("row", name=re.compile(r"Returned items 60 .*Final"))
    expect(lead.or_(row).first).to_be_visible(timeout=WAIT)
    is_lead = bool(re.search(r"Returned items\s*·[^\n]+\s*Final\s*60\b", article.inner_text()))
    if is_lead:
        expect(lead).to_have_text("60")
    else:
        expect(row).to_be_visible()
    matches = article.get_by_role("row", name=re.compile(r"^Returned items 60\b"))
    expect(matches).to_have_count(0 if is_lead else 1)
    # Throttle this Chromium tab only. The provider still handles the actual
    # request. No response interception, substitutions or application changes.
    cdp = page.context.new_cdp_session(page)
    try:
        cdp.send("Network.enable")
        cdp.send(
            "Network.emulateNetworkConditions",
            {
                "offline": False,
                "latency": 2500,
                "downloadThroughput": -1,
                "uploadThroughput": -1,
            },
        )
        page.get_by_role("radio", name="Week", exact=True).click()
        started = monotonic()
        while True:
            content = article.inner_text()
            assert not re.search(r"\b60\b", content), content
            if monotonic() - started >= 1:
                break
            page.wait_for_timeout(100)
        assert re.search("Measuring|Writing this edition", content, re.I), content
        expect(article).to_contain_text(withheld, timeout=WAIT, use_inner_text=True)
        elapsed = monotonic() - started
        assert elapsed >= 2.4, elapsed
    finally:
        cdp.detach()
    expect(article).to_contain_text("data ends 2026-01-13, before this range")
    expect(article.get_by_text("60", exact=True)).to_have_count(0)
    return "pass", (
        "Briefing withheld latest week before and after historical 60 (2024-01-01 through "
        f"2026-01-13 cutoff). Still pending at 1s deadline, wait for data. "
        f"Real response after {elapsed:.1f}s with browser transport throttled 2.5s. No external model."
    )


def _assurance(page, metric):
    page.goto(
        urljoin(page.url, "/intelligence"), wait_until="domcontentloaded", timeout=60000
    )
    _button(page, "Answers").click()
    _pick(page, SOURCE[metric])
    question = "Show " + metric.lower()
    page.get_by_role("complementary").get_by_role(
        "button", name=re.compile("^" + question + " Ask ·")
    ).first.click(timeout=WAIT)
    receipt = page.get_by_role("article")
    expect(receipt.get_by_role("heading", name=question, exact=True)).to_be_visible(
        timeout=WAIT
    )
    expect(receipt.get_by_text(VALUE[metric], exact=True).first).to_be_visible()
    provenance = receipt.get_by_role("region", name="Metric provenance")
    expect(provenance).to_contain_text("Matches approved version", timeout=WAIT)
    version = provenance.get_by_text(re.compile(r"^v\d+$")).inner_text()
    ref = receipt.get_by_text(re.compile("^Receipt ")).inner_text()
    snapshot = receipt.get_by_text(re.compile("^Snapshot [a-f0-9]{12}")).inner_text()[
        :21
    ]
    action = provenance.get_by_role(
        "button",
        name=re.compile(
            "^Protect answer$|^Protected · View in Assurance$|^View protected baseline$"
        ),
    )
    expect(action).to_be_visible(timeout=WAIT)
    created = action.inner_text().strip() == "Protect answer"
    if created:
        action.click()
        expect(_button(provenance, "Protected · View in Assurance")).to_be_visible(
            timeout=WAIT
        )
    action.click()
    chosen = page.get_by_text("Original receipt", exact=True).locator("../..")
    expect(chosen).to_contain_text(question, timeout=WAIT)
    if created:
        expect(chosen).to_contain_text(ref)
    try:
        expect(chosen).to_contain_text(snapshot)
        listing = page.get_by_role("complementary")
        count = listing.get_by_role("button").count()
        assert count > 0
        expect(listing).to_contain_text(f"Protected questions · {count}")
        _button(page, "Replay all").click()
        expect(page.get_by_text("Replay complete", exact=True)).to_be_visible(
            timeout=WAIT
        )
        results = page.get_by_role("region", name="Replay results").first
        expect(results).to_contain_text("Manual replay")
        expect(results).to_contain_text(f"Passed · {count} of {count}")
        expect(results.get_by_text("Baseline", exact=True)).to_have_count(count)
        value = re.escape(VALUE[metric])
        expect(results).to_contain_text(
            re.compile(rf"Baseline\s*{value}\s*Replay\s*{value}\s*Change\s*0"),
            use_inner_text=True,
        )
        # Only preview candidate definitions. Never publish or edit the controls.
        label = page.get_by_role("textbox", name="Display name")
        label.fill(metric + " (review)")
        _button(page, "Preview impact").click()
        expect(results).to_contain_text("Preview", timeout=WAIT)
        expect(results).to_contain_text("Passed ·")
        revision = re.search(r"· ([0-9a-f]{10})", results.inner_text())[1]
        measure = "COUNT(*)" if metric == FREIGHT else "COUNT(DISTINCT status)"
        page.get_by_role("textbox", name="Measure", exact=True).fill(measure)
        _button(page, "Preview impact").click()
        expect(results).to_contain_text("Blocked ·", timeout=WAIT)
        expect(results).to_contain_text("The answer changed.")
        changed = "830" if metric == FREIGHT else "1"
        expect(results).to_contain_text(
            re.compile(rf"Replay\s*{changed}\s*Change"), use_inner_text=True
        )
        regression = re.search(r"· ([0-9a-f]{10})", results.inner_text())[1]
        assert revision != regression
        return (
            f"{SOURCE[metric]} {version} {snapshot}: {count}/{count} replayed, "
            f"preview {revision} unchanged, {regression} blocked ({changed})."
        )
    finally:
        if created:
            # Never remove an existing protection or a different selected receipt.
            expect(chosen).to_contain_text(ref)
            page.get_by_text("Protection settings", exact=True).click()
            page.get_by_role("textbox", name="Reason for removal").fill(
                "Completed Year One temporary replay on " + ref
            )
            _button(page, "Remove protection").click()
            expect(page.get_by_text(ref, exact=False)).to_have_count(0, timeout=WAIT)
            expect(_button(page, "Remove protection")).to_have_count(0, timeout=WAIT)


def _replay(page):
    home = urljoin(page.url, "/")
    for metric in (FREIGHT, RETURNS):
        panel, _ = _metric(page, metric)
        _answer(panel, metric)
        _button(panel, "Hide Ask").click()
        _go(page, "Data Canvas")
        name = f"Year One • {metric} control"
        card = page.get_by_role("button", name=re.compile("^" + name + " Data Canvas"))
        expect(card).to_have_accessible_name(
            re.compile(SOURCE[metric] + r" 1 table\b"), timeout=WAIT
        )
        card.click()
        expect(page.get_by_role("heading", level=1, name=name)).to_be_visible()
        _button(page, "New conversation").click()
        _answer(page, metric)
        _button(page, "Switch to").click()
        page.get_by_role("menuitem", name="Coworker").click()
        page.wait_for_url("**/coworker**", timeout=WAIT)
        _pick(page, SOURCE[metric])
        _button(page, "New chat").click()
        _answer(page, metric, leave_open=metric == RETURNS)
        if metric == FREIGHT:
            page.goto(home, wait_until="domcontentloaded", timeout=60000)
    reports = [_assurance(page, metric) for metric in (FREIGHT, RETURNS)]
    return "pass", (
        "Six fresh answers across Ask, single-table Data Canvas and Coworker. "
        "theLook filtered count 60 and Northwind Orders freight 64,942.69 matched "
        "headlines, cells and governed SQL. "
        + " ".join(reports)
        + " Temporary protections removed. Preview revisions only, no production upgrade or model replay."
    )


def run(page: Page, week: int) -> tuple[str, str]:
    try:
        if week in (5, 40):
            return _intern(page, week)
        return {24: _switch, 31: _compare, 44: _briefing, 52: _replay}[week](page)
    except _Missing as exc:
        return "blocked", str(exc)
    except PlaywrightTimeout as exc:
        raise AssertionError(f"W{week:02} conversation UI timed out: {exc}") from exc
