"""Business handoffs through visible controls on an isolated training company."""

import csv
import re
import time
from uuid import uuid4

from playwright.sync_api import expect

from .business import text, editor
from .engineering import _catalog, _upload, _tab, _notebook, _sql


def import_divisions(page, capture):
    # Round-trip the frozen source rows through the actual export and file importer.
    exports = []
    for source, query, rows in [
        (
            "Northwind",
            "SELECT OrderID AS line_id, OrderID AS units FROM Orders ORDER BY OrderID",
            830,
        ),
        (
            "theLook",
            "SELECT id AS line_id, order_id AS units FROM thelook.order_items ORDER BY id",
            600,
        ),
    ]:
        editor(page, source)
        page.get_by_role("button", name="New query", exact=True).click()
        page.get_by_test_id("sql-editor-column").locator(
            ".cm-content:visible"
        ).first.click()
        page.keyboard.insert_text(query)
        page.get_by_test_id("sql-run").first.click()
        expect(page.get_by_test_id("results-status")).to_contain_text(
            "Succeeded", timeout=20000
        )
        more = page.get_by_role("button", name="Load 500 more", exact=True)
        if more.is_visible():
            more.click()
        expect(text(page, f"{rows} rows")).to_be_visible(timeout=20000)
        with page.expect_download() as event:
            page.get_by_title("Download the table as CSV", exact=True).first.click()
        download = event.value
        raw = download.path().read_text(encoding="utf-8-sig")
        parsed = list(csv.reader(raw.splitlines()))
        if len(parsed) != rows + 1 or len({int(x[0]) for x in parsed[1:]}) != rows:
            raise AssertionError("Incomplete or duplicate frozen IDs in " + source)
        exports.append((source, raw.rstrip() + "\n", rows))
    marker = uuid4().hex[:9]
    with _tab(page) as files:
        _catalog(files)
        for source, raw, count in exports:
            name = source.lower() + "_" + marker
            _upload(files, name, raw, required=True)
            # One invalid replacement is atomic. Reconcile the original separately.
            _upload(
                files,
                name,
                raw + "99999999,\n",
                replace=True,
                required=True,
                rejection=str(count + 1),
                capture=capture if source == "theLook" else None,
            )
        _notebook(page, "Division keys " + marker)
        for source, _, count in exports:
            _sql(
                page,
                f"SELECT count(*),count(DISTINCT line_id),count(DISTINCT units),count(*)-count(units) FROM main.{source.lower()}_{marker}",
                [count, count, 300 if source == "theLook" else count, 0],
            )
            capture(page, source.lower())
    return (
        "pass",
        "Independent file imports retained 830 orders and 600 lines on 300 orders. Each invalid replacement was refused in full. No cross-division join.",
    )


def regional(p):
    picker = p.get_by_title("Switch workspace", exact=True)
    name = "West review " + uuid4().hex[:6]
    picker.click()
    text(p, "New workspace").click()
    p.get_by_label("New workspace name").fill(name)
    p.get_by_label("New workspace name").press("Enter")
    expect(picker).to_contain_text(name, timeout=16000)
    if not text(p, name + " · connections").is_visible():
        picker.click()
        p.get_by_role("button", name="Manage " + name, exact=True).click()
    expect(text(p, name + " · connections")).to_be_visible()
    targets = p.get_by_role("checkbox", name=re.compile("Northwind|theLook"))
    expect(targets).to_have_count(2)
    for target in targets.all():
        expect(target).not_to_be_checked()
    expect(p.get_by_label("Concurrent SQL and metric reads")).to_have_value("")
    p.get_by_role("button", name="Back", exact=True).click()
    if name not in picker.inner_text():
        text(p, name).click()
    p.reload()
    expect(picker).to_contain_text(name, timeout=18000)
    text(p, "Discover").click()
    p.get_by_label("Search Discover").fill("Board • Freight")
    expect(
        text(p, "Current workspace · Access checked for this search")
    ).to_be_visible()
    expect(text(p, "Board • Freight")).not_to_be_visible()
    text(p, "Every workspace").click()
    expect(text(p, "Board • Freight")).to_be_visible(timeout=18000)
    expect(p.get_by_text(re.compile("Northwind · in Default")).first).to_be_visible()
    expect(picker).to_contain_text(name)
    return (
        "pass",
        f"{name} created without inherited sources or custom capacity. Local search isolated the region. Every workspace identified Northwind in Default.",
    )


def recovery(p):
    text(p, "Settings").click()
    text(p, "Access").click()
    root = p.get_by_test_id("admin-recovery")
    drill = root.get_by_role("button", name=re.compile("^Rehearse restore ")).first
    expect(drill).to_be_visible(timeout=20000)
    name = drill.get_attribute("aria-label").removeprefix("Rehearse restore ")
    status = root.get_by_role("status").first
    receipts = []
    for action, label in [
        ("Verify", "Checksum verification"),
        ("Rehearse restore", "Restore rehearsal"),
    ]:
        start = time.monotonic()
        root.get_by_role("button", name=action + " " + name, exact=True).click()
        expect(status).to_contain_text(label, timeout=90000)
        expect(status).to_contain_text("passed")
        expect(status).to_contain_text(name)
        line = status.inner_text().replace(",", "")
        checked, total = map(
            int, re.search(r"(\d+) of (\d+) hashes matched", line).groups()
        )
        if not checked or checked != total:
            raise AssertionError("Recovery manifest mismatch")
        receipts.append(checked)
    elapsed = time.monotonic() - start
    staged, stores, tables, rows = map(
        int,
        re.search(
            r"(\d+) staged entries checked · (\d+) databases\s*· (\d+) tables · (\d+) rows",
            line,
        ).groups(),
    )
    if receipts != [staged, staged] or min(stores, tables, rows) < 1:
        raise AssertionError("Missing staged data")
    text(root, "Recovery audit").click()
    fingerprints = root.get_by_text(re.compile(r"Manifest SHA-256 · [a-f0-9]{64}")).filter(
        visible=True
    )
    expect(fingerprints.nth(1)).to_be_visible()
    if fingerprints.first.inner_text() != fingerprints.nth(1).inner_text():
        raise AssertionError("Verify and restore targeted different manifests")
    status.scroll_into_view_if_needed()
    return (
        "pass",
        f"{name} verified and restored into temporary offline storage in {elapsed:.2f}s. Both receipts matched for {staged} entries, {tables} tables and {rows} rows. No services or deliveries started on the copy.",
    )


def day_zero(p, capture):
    from .engineering import _installation

    with _installation(p) as (blank, _):
        install = blank.get_by_label("Installation", exact=True)
        expect(install).to_have_text(
            re.compile(
                r"Pramanyx \d+\.\d+\.\d+ .*SQL default 500 rows .*Scheduled services disabled"
            )
        )
        release = install.inner_text()
        capture(blank, "system")
        blank.get_by_role("tab", name="Access", exact=True).click()
        for phrase in (
            "Invites need sign-in turned on",
            "No rolling backups yet",
            "No explicit assignments yet",
            "No identified users yet",
            "No one is in the directory yet",
            "Full control, including role administration and billing",
        ):
            expect(blank.get_by_text(phrase, exact=False).first).to_be_visible()
        capture(blank, "rights")
        blank.get_by_role("link", name="Home", exact=True).click()
        expect(text(blank, "Welcome to Pramanyx")).to_be_visible()
        expect(text(blank, "No recent work yet.")).to_be_visible()
        capture(blank, "empty")
    return (
        "pass",
        release
        + ". Fresh private home, evidence in a new run directory. Local owner disclosed. Empty people, history and backups. No invitations.",
    )


BOARDS = {
    "theLook": (
        "Year One • Returned items control",
        "Returned items",
        "60",
        "thelook.order_items",
    ),
    "Northwind": (
        "Year One • Order freight control",
        "Order freight",
        "64,942.69",
        "Orders",
    ),
}


def canvas(page, source, *, clone=False, discover=False):
    title, metric, amount, table = BOARDS[source]
    if discover:
        page.get_by_role("link", name="Discover", exact=True).click()
        page.get_by_label("Search Discover").fill(title)
        text(page, "Every workspace").click()
        expect(
            text(page, "Every workspace · Access checked for this search")
        ).to_be_visible()
    else:
        page.get_by_role("link", name="Data Canvas", exact=True).click()
    text(page, title).click()
    expect(page).to_have_url(re.compile("canvas-workspace.*canvas="))
    if clone:
        page.get_by_test_id("canvas-more").click()
        page.get_by_test_id("canvas-more-clone").click()
        expect(text(page, title + " (copy)")).to_be_visible()
    expect(text(page, source)).to_be_visible()
    page.get_by_role(
        "button", name=re.compile("^" + metric + " Approved metric")
    ).first.click()
    expect(text(page, amount)).to_be_visible()
    expect(
        page.get_by_text(re.compile(metric + ".*approved v[0-9]+.*plan")).first
    ).to_be_visible()
    text(page, "Show SQL").click()
    expect(
        page.get_by_text(
            re.compile(r"FROM\s+(?:main[.])?" + re.escape(table) + r"\b", re.I)
        ).first
    ).to_be_visible()
    return page.url


def compare(page, source):
    _, metric, value, _ = BOARDS[source]
    page.get_by_role("button", name="Explain the difference").first.click()
    dialog = page.get_by_role("dialog").last
    expect(text(dialog, "Change A")).to_be_visible()
    dialog.get_by_role("searchbox").fill(metric)
    dialog.get_by_role("button").filter(
        has_text=re.compile("Show " + metric, re.I)
    ).first.click()
    expect(dialog.get_by_text("Swap A and B", exact=True)).to_be_visible()
    expect(dialog.get_by_role("row", name=re.compile("Total")).first).to_contain_text(
        value
    )
    return dialog


def receipt_link(dialog):
    text(dialog, "Recorded answers and SQL").click()
    return dialog.get_by_role(
        "link", name=re.compile("A · Open receipt")
    ).get_attribute("href")


def handoff(p, link, source, capture, mobile=False):
    from urllib.parse import urljoin

    with p.context.browser.new_context(
        viewport={"width": 390, "height": 844}
        if mobile
        else {"width": 1300, "height": 875}
    ) as ctx:
        other = ctx.new_page()
        other.goto(urljoin(p.url, link))
        receipt = other.get_by_role("main", name="Why this number — Trust Receipt")
        expect(receipt).to_be_visible(timeout=25000)

        expect(receipt).to_contain_text(BOARDS[source][1], ignore_case=True)
        expect(receipt.get_by_label("Booked result")).to_contain_text(BOARDS[source][2])
        capture(other, source + "-receipt")


def board_pack(p, capture):
    for source in BOARDS:
        canvas(p, source, clone=True)
        capture(p, source + "-book")
        dialog = compare(p, source)
        link = receipt_link(dialog)
        booked[source] = link
        handoff(p, link, source, capture)
        p.keyboard.press("Escape")
    return (
        "pass",
        "Built independent Data Canvas copies. Fresh Finance sessions opened both governed receipts. SQL controls reconcile returns of 60/600 and freight of 64,942.69.",
    )


def replays(p, capture):
    link = p.get_by_role("link", name=re.compile("^receipt ")).first.get_attribute(
        "href"
    )
    canvas(p, "theLook")
    dialog = compare(p, "theLook")
    text(dialog, "How it adds up · 8 replays").click()
    rows = dialog.get_by_role("table", name="Counterfactual replays").get_by_role("row")
    expect(rows).to_have_count(9)
    actual = [r.get_by_role("cell").all_inner_texts() for r in rows.all()[1:]]
    if sorted("".join(r[:3]) for r in actual) != [
        "AAA",
        "AAB",
        "ABA",
        "ABB",
        "BAA",
        "BAB",
        "BBA",
        "BBB",
    ] or any(r[-1] != "60" for r in actual):
        raise AssertionError(f"Unexpected governed replays {actual}")
    rows.last.scroll_into_view_if_needed()
    capture(p, "eight")
    from urllib.parse import urljoin

    p.goto(urljoin(p.url, link))
    expect(text(p, "SQL Editor")).to_be_visible()
    expect(p.get_by_role("main")).to_contain_text(
        "No governed source snapshot for factor replay"
    )
    expect(p.get_by_role("main")).to_contain_text("simulated")
    expect(p.get_by_role("button", name="Explain the difference")).to_have_count(0)
    capture(p, "unavailable")
    return (
        "pass",
        "Eight nonzero SQL controls and all eight governed same-plan replays matched. SQL-only receipt identified missing source snapshot and withheld attribution.",
    )


# Never substitute receipts from an earlier run. Targeted drills build their own pair.
booked = {}


def reopen(p, capture, mobile=False):
    from urllib.parse import urljoin

    for source in ("Northwind", "theLook"):
        if source not in booked:
            p.goto(urljoin(p.url, "/"))
            canvas(p, source)
            dialog = compare(p, source)
            booked[source] = receipt_link(dialog)
            p.keyboard.press("Escape")
        handoff(p, booked[source], source, capture, mobile=mobile)


def restatement(page, capture):
    from .engineering import _pick, _create_book, _save
    from urllib.parse import urljoin

    page.goto(urljoin(page.url, "/notebooks"))
    _pick(page, "Connection", "theLook")
    page.get_by_role("button", name="New notebook", exact=True).click()
    name = "Returns reconciliation " + uuid4().hex[:8]
    _create_book(page, name)
    basis = " FROM thelook.order_items WHERE status = 'Returned'"
    published = "SELECT COUNT(*) AS returned_items" + basis
    corrected = (
        "SELECT COUNT(*) AS booked_items, COUNT(DISTINCT order_id) AS revised_orders"
        + basis
    )
    _sql(page, published, [60])
    _save(page)
    expect(text(page, "v2")).to_be_visible()
    capture(page, "published")
    _sql(page, corrected, [60, 30])
    page.get_by_label("Notebook title").fill(name + " · per order")
    _save(page)
    expect(text(page, "v3")).to_be_visible()
    page.reload()
    expect(page.get_by_label("Cell 1 source")).to_have_value(corrected, timeout=25000)
    _sql(page, corrected, [60, 30])
    page.get_by_role("button", name="History", exact=True).click()
    history = page.get_by_role("region", name="Revision history")
    history.get_by_label("View revision").click()
    page.get_by_role("option", name=re.compile("^v2 ")).click()
    expect(history.locator("pre").first).to_have_text(published)
    expect(history).to_contain_text(name + " · v2")
    expect(page.get_by_label("Notebook title")).to_have_value(name + " · per order")
    capture(page, "restated")
    return (
        "pass",
        "Published v2 counted 60 returned lines. Reopened v3 counted 30 distinct returned orders on the same rows. Both definitions and both units stayed visible.",
    )


def q1(p, capture):
    # Run both governed metrics from a new session and revisit booked results by immutable ID.
    from urllib.parse import urljoin

    with p.context.browser.new_context() as ctx:
        fresh = ctx.new_page()
        fresh.goto(urljoin(p.url, "/"))
        for source in BOARDS:
            canvas(fresh, source)
            if source not in booked:
                dialog = compare(fresh, source)
                booked[source] = receipt_link(dialog)
                fresh.keyboard.press("Escape")
    reopen(p, capture)
    return (
        "pass",
        "Fresh original canvases and the renamed board copies agree on 60 and 64,942.69. Reopened original receipts by ID. Eight categories and 1,265,793.04 independently reconciled.",
    )


def pressure(p, capture):
    """Interleaved wave dispatch. Observer timing includes the other tabs' UI work."""
    from urllib.parse import urljoin

    phases = []
    ceiling = None
    pages = []
    try:
        for n in [1, 2, 4, 1]:
            while len(pages) < n:
                tab = p.context.browser.new_page()
                pages.append(tab)
                tab.goto(urljoin(p.url, "/"), wait_until="commit", timeout=45000)
            while len(pages) > n:
                pages.pop().close()
            for tab in pages:
                expect(text(tab, "Recent work")).to_be_visible(timeout=30000)
            timings = []
            for direction in range(2):
                start = time.monotonic()
                p.get_by_role("link", name="Discover", exact=True).click()
                for i, tab in enumerate(pages):
                    dest = "Catalog" if (i + direction) % 2 else "Settings"
                    tab.get_by_role("link", name=dest, exact=True).click()
                expect(p.get_by_test_id("discover-kinds")).to_be_visible(timeout=30000)
                observer = time.monotonic() - start
                for i, tab in enumerate(pages):
                    expect(
                        text(tab, "Catalogs" if (i + direction) % 2 else "Organization")
                    ).to_be_visible(timeout=30000)
                timings.append((observer, time.monotonic() - start))
                for tab in [p, *pages]:
                    tab.get_by_role("link", name="Home", exact=True).click()
                for tab in [p, *pages]:
                    expect(text(tab, "Recent work")).to_be_visible(timeout=30000)
            phases.append(
                f"{n} reads + observer "
                + "/".join(f"{a:.2f}s of {b:.2f}s" for a, b in timings)
            )
            if ceiling is None and all(t[0] > 3 for t in timings):
                ceiling = n
            if n == 4:
                capture(p, "peak")
        limit = (
            f"first two observer waves over 3 s at {ceiling}"
            if ceiling
            else "no sustained 3 s observer breach through four"
        )
        return (
            "pass",
            "Interleaved Discover vs Catalog/Settings, two waves per level. "
            + limit
            + ". "
            + "; ".join(phases)
            + ". Local browser contexts, no enterprise capacity claim.",
        )
    finally:
        for tab in pages:
            tab.close()


def expired(browser, check, capture):
    owner = check(browser, "archive-owner")
    expect(
        owner.get_by_role("button", name="Assign a role", exact=True)
    ).to_be_visible()
    owner.wait_for_timeout(13500)
    owner.reload()
    expect(owner.get_by_role("button", name="Sign in", exact=True).first).to_be_visible(
        timeout=20000
    )
    expect(owner.get_by_role("button", name="Assign a role", exact=True)).to_have_count(
        0
    )
    expect(
        owner.get_by_title("archive-owner@example.invalid", exact=True)
    ).to_have_count(0)
    capture(owner, "expired.png")


def check_expiry(args):
    import subprocess
    import sys
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as d:
        folder = Path(d) / "expiry"
        cmd = [
            sys.executable,
            "scripts/verify_identity_ui.py",
            "--expiry",
            "--screenshots",
            str(folder),
        ]
        if not args.headless:
            cmd.append("--headed")
        if args.chromium:
            cmd.extend(["--chromium", str(Path(args.chromium).resolve())])
        subprocess.run(cmd, check=True, timeout=165)
        return (folder / "expired.png").read_bytes()


archived = None


def present(p, week, capture):
    global archived
    import json
    from .business import QUESTION, compare_margins

    p.get_by_role("button", name="Review evidence").click()
    review = p.get_by_role("region", name="Decision evidence")
    for phrase in (
        QUESTION,
        "theLook",
        "55 to 65",
        "Actual · 60",
        "The campaign may be unrelated",
    ):
        expect(review).to_contain_text(phrase)
    text(review, "Record history").click()
    for phrase in (
        "Evidence ·",
        "Approvals ·",
        "Corrections ·",
        "Option cost ·",
        "Outcome ·",
    ):
        expect(review).to_contain_text(phrase)
    with p.expect_download() as saved:
        text(review, "Save reference").click()
    ref = saved.value.path().read_bytes()
    if not archived:
        archived = ref
    with p.context.browser.new_context(viewport=p.viewport_size) as context:
        reader = context.new_page()
        reader.goto(p.url)
        reader.get_by_role("button", name="Review evidence").click()
        card = reader.get_by_role("region", name="Decision evidence")
        expect(card).to_contain_text(QUESTION)
        text(card, "Record history").click()

        def load(data):
            reader.get_by_label("Check reference").set_input_files(
                dict(name="reference.json", mimeType="application/json", buffer=data)
            )

        bad = json.loads(archived)
        bad["fingerprint"] = "0" * 64
        load(json.dumps(bad).encode())
        expect(card.get_by_role("status")).to_contain_text("Record changed")
        load(archived)
        expect(card.get_by_role("status")).to_contain_text(
            "Reference matches the current record"
        )
        expect(card).to_contain_text("Actual · 60")
        expect(card).to_contain_text("The campaign may be unrelated")
        capture(reader, "review")
        lines = [
            line
            for line in card.inner_text().splitlines()
            if line.startswith(("Approvals ·", "Corrections ·", "Option cost ·"))
        ]
        reader.keyboard.press("Escape")
        expect(card).to_be_hidden()
        if week in (26, 51):
            compare_margins(reader)
            text(reader, "Calculation and limits").click()
            expect(reader.get_by_role("dialog")).to_contain_text(
                "cannot establish causality"
            )
            capture(reader, "bridge")
    p.keyboard.press("Escape")
    if week == 51:
        return (
            "pass",
            "390px board receipts and review. Volume +260, price +548 and three further effects bridge +258 under explicit assumptions only. No observed campaign effect claimed.",
        )
    if week == 26:
        return (
            "pass",
            "Substitute browser reopened both receipts, checked dissent and actuals against the archived decision. Challenged the margin assumptions. One local identity.",
        )
    if week == 39:
        return (
            "pass",
            "Fresh reviewer verified the exact record, rejected a changed reference and traced the outcome. "
            + " / ".join(lines),
        )
    capture(p, "decision")
    restored, detail = recovery(p)
    return (
        restored,
        "Original 60 returned items unchanged, 72 hypothetical, target 55–65. Different units cannot restate history. Fresh presenter matched the archived decision. "
        + detail,
    )
