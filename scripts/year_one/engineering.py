"""Year One engineering checks. Only newly created test assets are written."""

from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from contextlib import contextmanager
from datetime import datetime
from urllib.parse import urljoin
from uuid import uuid4

from playwright.sync_api import (
    Error as PlaywrightError,
    Page,
    TimeoutError as PlaywrightTimeout,
    expect,
)


class _Missing(Exception):
    """A known missing demo prerequisite, distinct from an unexpected UI failure."""


def _button(page, name):
    return page.get_by_role("button", name=name, exact=True)


def _label(page, name):
    return page.get_by_label(name, exact=True)


def _text(page, value):
    return page.get_by_text(value, exact=True)


def _pick(page, label, choice):
    control = _label(page, label)
    expect(control).to_be_enabled(timeout=15000)
    if control.inner_text().strip() != choice:
        control.click()
        option = page.get_by_role("option", name=choice, exact=True)
        try:
            option.wait_for(timeout=4000)
        except PlaywrightTimeout as exc:
            page.keyboard.press("Escape")
            raise _Missing(f"{choice} unavailable under {label}.") from exc
        option.click()
    expect(control).to_have_text(choice)


@contextmanager
def _tab(page):
    # A browser.new_page() persona cannot create sibling pages programmatically.
    # Open a real rail link in a second tab, retaining the operator and workspace.
    link = page.get_by_role("navigation").get_by_role(
        "link", name=re.compile(r"^Catalog\b")
    )
    with page.context.expect_page(timeout=12000) as popup:
        link.click(button="middle")
    other = popup.value
    try:
        other.bring_to_front()
        yield other
    finally:
        other.close()
        page.bring_to_front()


def _evidence(page, name, step):
    """Optional supplemental screenshots from the short-lived private browser."""
    folder = os.environ.get("YEAR_ONE_ENGINEERING_SCREENSHOTS")
    if folder:
        path = Path(folder) / (name.replace(" ", "-") + "-" + step + ".png")
        page.screenshot(path=path, animations="disabled", mask=[page.locator("input[type=password]:visible")])


def _port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


@contextmanager
def _installation(page, *, clock=False):
    """Fresh local operator, package and stores. Never start a shared clock."""
    origin = urljoin(page.url, "/").rstrip("/")
    port = _port()
    endpoint = f"http://127.0.0.1:{port}"
    source = Path(__file__).resolve().parents[2]
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        shutil.copytree(
            source / "pramanyx", root / "pramanyx",
            ignore=shutil.ignore_patterns("__pycache__", "*.db*", "*.sqlite*", "*.duckdb*", ".env*"),
        )
        (root / "data").mkdir()
        if clock:
            sample = source.parent / ".local-business/year-one/inputs/retail.duckdb"
            if not sample.is_file():
                raise _Missing("Frozen retail input needed for a private scheduler.")
            shutil.copyfile(sample, root / "data/pramanyx.duckdb")
        env = dict(
            PATH=os.environ["PATH"], HOME=directory, PRAMANYX_SKIP_DOTENV="1",
            PRAMANYX_CORS_ORIGINS=origin, PRAMANYX_PORT=str(port),
            PRAMANYX_STATE_DIR=str(root / "data"),
            PRAMANYX_DISABLE_SCHEDULERS="0" if clock else "1",
        )
        log = root / "startup.log"
        with log.open("w") as stream:
            proc = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "pramanyx.api:app",
                 "--host", "127.0.0.1", "--port", str(port), "--timeout-graceful-shutdown", "3"],
                cwd=root, env=env, stdout=stream, stderr=stream,
            )
            try:
                deadline = time.monotonic() + 55
                while "Uvicorn running on" not in log.read_text():
                    if proc.poll() is not None or time.monotonic() > deadline:
                        raise RuntimeError("Disposable instance did not start.")
                    time.sleep(0.25)
                with page.context.browser.new_context(viewport={"width":1440,"height":910}) as context:
                    private = context.new_page()
                    private.set_default_timeout(25000)
                    private.set_default_navigation_timeout(60000)
                    private.goto(origin + "/?tab=settings&layer=system", wait_until="domcontentloaded")
                    expect(private.get_by_role("tab", name="System", exact=True)).to_have_attribute(
                        "aria-selected", "true", timeout=60000
                    )
                    _label(private, "Backend URL").fill(endpoint)
                    _button(private, "Save").first.click()
                    active = private.get_by_text("In force: " + endpoint, exact=False)
                    expect(active).to_be_visible()
                    private.reload(wait_until="domcontentloaded")
                    expect(active).to_be_visible(timeout=45000)
                    yield private, root
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=12)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=6)
                page.bring_to_front()


def _pipeline(page, name, *, create=True, connection="theLook"):
    page.bring_to_front()
    page.goto(urljoin(page.url, "/pipelines"), wait_until="domcontentloaded")
    _pick(page, "Connection", connection)
    expect(_button(page, "Refresh")).to_be_enabled(timeout=15000)
    if create:
        if _button(page, "New pipeline").is_visible():
            _button(page, "New pipeline").click()
        _pick(page, "Table", "thelook.order_items")
        _pick(page, "Incremental key", "id")
        # Sum identifiers as a deterministic replay checksum, never as revenue.
        _pick(page, "Value to sum", "order_id")
        _label(page, "Pipeline name").fill(name)
        _button(page, "Create pipeline").click()
    else:
        _pick(page, "Saved pipeline", name)
    expect(_label(page, "Saved pipeline")).to_have_text(name, timeout=15000)
    expect(_text(page, "thelook.order_items · order_id by id")).to_be_visible()
    expect(_button(page, "Refresh")).to_be_enabled()
    if create:
        expect(_text(page, "Before first row")).to_be_visible()
        expect(_text(page, "Manual")).to_be_visible()


def _metric(page, key):
    return page.locator("dl > div").filter(has=_text(page, key)).locator("dd")


def _progress(page, rows, cursor, batches):
    expected = {
        "Rows saved": f"{rows} / 600",
        "Checkpoint": str(cursor),
        "Batches saved": str(batches),
        "Upper key": "898",
    }
    if rows == 600:
        expected["Running total"] = "90200"
    for key, value in expected.items():
        expect(_metric(page, key)).to_have_text(value, timeout=20000)


def _notebook(page, name):
    page.bring_to_front()
    page.goto(urljoin(page.url, "/notebooks"), wait_until="domcontentloaded")
    _pick(page, "Connection", "Workspace")
    expect(_button(page, "New notebook")).to_be_enabled(timeout=15000)
    _button(page, "New notebook").click()
    _create_book(page, name)


def _create_book(page, name):
    _label(page, "Notebook name").fill(name)
    _button(page, "Create").click()
    expect(_label(page, "Notebook title")).to_have_value(name, timeout=15000)
    expect(_text(page, "v1")).to_be_visible()


def _sql(page, query, expected):
    page.bring_to_front()
    cell = page.get_by_role("region", name="SQL cell 1")
    if _button(page, "Clear outputs").is_enabled():
        _button(page, "Clear outputs").click()
    _label(page, "Cell 1 source").fill(query)
    _button(cell, "Run").click()
    result = cell.get_by_role("table")
    expect(result.or_(cell.get_by_role("alert"))).to_be_visible(timeout=20000)
    if cell.get_by_role("alert").is_visible():
        raise AssertionError(cell.get_by_role("alert").inner_text())
    expect(result.get_by_role("cell")).to_have_text([str(x) for x in expected])


def _save(page):
    _button(page, "Save revision").click()
    expect(_text(page, "Saved")).to_be_visible(timeout=15000)


def _time_boundary(page, name):
    _notebook(page, name)
    # Compare local business cutoffs with a real UTC leap-day boundary. The two
    # repeated hours are separate instants, independent of the browser's locale.
    _sql(
        page,
        """WITH events(t, units) AS (VALUES
      (TIMESTAMPTZ '2024-02-28 12:00:00+00', 7),
      (TIMESTAMPTZ '2024-02-29 23:59:59+00', 11),
      (TIMESTAMPTZ '2024-03-01 00:00:00+00', 23)),
    ticks(t) AS (VALUES (TIMESTAMPTZ '2024-11-03 05:30:00+00'),
                        (TIMESTAMPTZ '2024-11-03 06:30:00+00'))
    SELECT SUM(units) FILTER (WHERE t < TIMESTAMPTZ '2024-03-01 00:00:00+00') AS feb_utc,
           SUM(units) FILTER (WHERE t < TIMESTAMPTZ '2024-03-01 00:00:00+05:30') AS feb_india,
           (SELECT COUNT(DISTINCT t) FROM ticks) AS instants,
           (SELECT COUNT(DISTINCT (t AT TIME ZONE 'America/New_York')) FROM ticks) AS ny_hours
    FROM events""",
        [18, 7, 2, 1],
    )
    _save(page)
    with _installation(page, clock=True) as (private, _):
        return _scheduled(private, name)


def _missed_delivery(page, name, revision):
    action = _button(page, "Rehearse missed delivery")
    if not action.is_visible():
        _text(page, "Delivery recovery").click()
    action.click()
    result = page.locator("details").filter(has=action).get_by_role("status")
    alert = page.get_by_role("main").get_by_role("alert").filter(has_not_text="Batch held · Checkpoint unchanged").first
    expect(result.or_(alert).first).to_be_visible(timeout=20000)
    _evidence(page, name, f"notification-{revision}")
    assert not alert.is_visible(), alert.inner_text()
    expect(result).to_have_text(
        f"Attempt {revision} · Send failed · Retry 1 failed · Retry 2 failed · No delivery"
    )


def _scheduled(page, name):
    _pipeline(page, name, connection="Fixture DB (demo)")
    expect(_button(page, "Start automation")).to_be_enabled()
    # Hold the first batch, then retry the same checkpoint under
    # automation. A validation hold must not enter the transient retry loop.
    limit = _label(page, "Maximum absolute value")
    limit.fill("0")
    _label(page, "Rows per batch").fill("500")
    _label(page, "Check for new rows (minutes)").fill("1")
    _button(page, "Start automation").click()
    expect(_text(page, "Automation paused")).to_be_visible(timeout=25000)
    expect(_text(page, "Batch held · Checkpoint unchanged")).to_be_visible()
    expect(_text(page, "Before first row")).to_be_visible()
    attempts = page.get_by_role("table").last.locator("tbody tr")
    expect(attempts).to_have_count(1)
    expect(attempts.first).to_contain_text("At key 1")
    expect(attempts.first).to_contain_text("0 / 500")
    _missed_delivery(page, name, 1)
    limit.fill("")
    _label(page, "Rows per batch").fill("500")
    _label(page, "Check for new rows (minutes)").fill("1")
    expect(_label(page, "Saved pipeline")).to_have_text(name)
    pause = _button(page, "Pause automation")
    try:
        _button(page, "Resume automation").click()
        expect(pause).to_be_visible(timeout=15000)
        due = page.locator("time").filter(has_text="Next check at")
        last = page.locator("time").filter(has_text="Last check")
        expect(due).to_be_visible(timeout=35000)
        _progress(page, 600, 898, 2)
        _evidence(page, name, "due")
        scheduled = due.inner_text()
        due_at = datetime.fromisoformat(due.get_attribute("datetime"))
        expect(
            page.get_by_text("Idle checks update the clock", exact=False)
        ).to_be_visible(timeout=85000)
        expect(due).not_to_have_text(scheduled)
        actual = datetime.fromisoformat(
            last.get_attribute("datetime").replace("Z", "+00:00")
        )
        delay = (actual - due_at).total_seconds()
        assert -1 <= delay < 60, f"Expected one due check, observed {delay:.1f}s drift"
        checked = last.inner_text()
        _progress(page, 600, 898, 2)
    finally:
        # Never pause the job selected by default on entry or a different tab.
        expect(_label(page, "Saved pipeline")).to_have_text(name)
        if not pause.is_visible() and not _text(page, "Automation paused").is_visible():
            _pipeline(page, name, create=False, connection="Fixture DB (demo)")
        if pause.is_visible():
            pause.click()
        expect(_text(page, "Automation paused")).to_be_visible(timeout=15000)
    expect(attempts).to_have_count(3)
    for i, count in enumerate([100, 500, 0]):
        cells = attempts.nth(i).get_by_role("cell")
        expect(cells.nth(0)).to_have_text(f"{3-i} · Auto")
        expect(cells.nth(2)).to_have_text(f"{count} / 500")
    expect(attempts.last).to_contain_text("At key 1")
    expect(page.get_by_text("No new rows", exact=False).first).to_be_visible()
    _missed_delivery(page, name, 3)
    _progress(page, 600, 898, 2)
    expect(attempts).to_have_count(3)
    _evidence(page, name, "offline")
    return "pass", (
        f"Private scheduler, frozen retail copy. {scheduled}, {checked} ({delay:.1f}s late). Scheduled batch held at key 1, "
        "resumed 500 + 100 through 898, idle check skipped output, paused. Offline local notification and both retries failed. "
        "February 18 UTC vs 7 India, NY repeated hour verified."
    )


def _recheck(page, batches):
    history = page.get_by_role("table").last
    empty = history.get_by_text("No new rows", exact=True)
    before = empty.count()
    _button(page, "Check for new rows").click()
    expect(empty).to_have_count(before + 1, timeout=15000)
    _progress(page, 600, 898, batches)


@contextmanager
def _postgres(root, port, password):
    """An empty loopback fixture. Only the product opens a database connection."""
    binary = shutil.which("initdb")
    if not binary:
        candidates = sorted(Path("/Library/PostgreSQL").glob("*/bin/initdb"))
        if not candidates:
            raise _Missing("PostgreSQL fixture tools unavailable.")
        binary = candidates[-1]
    env = dict(PATH=os.environ["PATH"], HOME=str(root), LC_ALL="C")
    data = root / uuid4().hex
    secret = root / "bootstrap"
    secret.write_text(password + "\n")
    try:
        subprocess.run(
            [binary, "-D", data, "-U", "reader", "--auth=scram-sha-256", "--pwfile", secret,
             "--encoding=UTF8", "--no-locale"], env=env, check=True, stdout=subprocess.DEVNULL,
        )
    finally:
        secret.unlink()
    ctl = [Path(binary).with_name("pg_ctl"), "-D", data, "-w"]
    subprocess.run(
        [*ctl, "-l", root / "postgres.log", "-o", f"-h 127.0.0.1 -p {port} -k ''", "start"],
        check=True, env=env,
    )
    try:
        yield
    finally:
        subprocess.run([*ctl, "-m", "fast", "stop"], check=True, env=env)


def _rotate(page, root, name):
    old, new, wrong = (uuid4().hex for _ in range(3))
    port = _port()
    def redacted():
        visible = page.locator("body").inner_text() + page.url
        if any(value in visible for value in (old, new, wrong, "postgresql://reader:")):
            raise AssertionError("Credential exposed in connection UI")

    with _postgres(root, port, old):
        page.get_by_role("navigation").get_by_role("link", name=re.compile(r"^Catalog\b")).click()
        _button(page, "Add").click()
        _text(page, "PostgreSQL").first.click()
        page.get_by_placeholder("PostgreSQL", exact=True).fill(name)
        _label(page, "Source owner").fill("Harbour outgoing")
        dsn = page.get_by_placeholder("postgresql://user:pass@host:5432/db", exact=True)
        expect(dsn).to_have_attribute("type", "password")
        dsn.fill(f"postgresql://reader:{old}@127.0.0.1:{port}/postgres")
        _button(page, "Create connection").click()
        expect(_button(page, "Create connection")).to_be_hidden(timeout=25000)
        redacted()
        page.goto(urljoin(page.url, "/pipelines"), wait_until="domcontentloaded")
        _pick(page, "Connection", name)
        _text(page, "Source owner · Harbour outgoing").click()
        test = _button(page, "Test saved connection")
        test.click()
        expect(_text(page, "Saved connection verified.")).to_be_visible()
        redacted()

    # Reprovision the private endpoint with the replacement credential.
    # The expired password must now fail on a fresh connection.
    with _postgres(root, port, new):
        test.click()
        expect(_text(page, "Saved connection failed.")).to_be_visible()
        redacted()
        _label(page, "Next source owner").fill("Harbour incoming")
        password = _label(page, "New database password")
        expect(password).to_have_attribute("type", "password")
        for value, result in (
            (wrong, "Replacement refused. Password and owner unchanged."),
            (new, "Password verified and owner updated. Reload to review pipelines."),
        ):
            password.fill(value)
            _button(page, "Rotate password").click()
            expect(_text(page, result)).to_be_visible()
            expect(password).to_have_value("")
            redacted()
            if value == wrong:
                expect(_text(page, "Source owner · Harbour outgoing")).to_be_visible()
        page.reload(wait_until="domcontentloaded")
        _pick(page, "Connection", name)
        _text(page, "Source owner · Harbour incoming").click()
        test.click()
        expect(_text(page, "Saved connection verified.")).to_be_visible()
        redacted()
        _evidence(page, name, "handoff")


def _interruption(page, name):
    with _installation(page) as (private, root):
        _rotate(private, root, name)
    _pipeline(page, name)
    # Exercise a safe failure before interrupting the manual multi-batch loop.
    _label(page, "Rows per batch").fill("20")
    limit = _label(page, "Maximum absolute value")
    limit.fill("0")
    _button(page, "Run next batch").click()
    expect(_text(page, "Batch held · Checkpoint unchanged")).to_be_visible(
        timeout=15000
    )
    expect(_text(page, "Before first row")).to_be_visible()
    reason = page.get_by_role("main").get_by_role("alert").inner_text()
    assert "At key 1" in reason and "limit of 0" in reason, reason
    assert not re.search(r"(?i)password|bearer |://[^ /]+:[^ /]+@", reason), (
        "Secret in rejection"
    )
    limit.fill("")
    _button(page, "Run up to 10 batches").click()
    _button(page, "Stop after batch").click(timeout=5000)
    expect(_button(page, "Run next batch")).to_be_enabled(timeout=15000)
    batches = int(_metric(page, "Batches saved").inner_text())
    assert 1 <= batches < 10, (
        f"Stop did not interrupt the ten-batch loop ({batches} batches)"
    )
    cursor = int(_metric(page, "Checkpoint").inner_text())
    _progress(page, 20 * batches, cursor, batches)
    _button(page, "Refresh").click()
    expect(_label(page, "Saved pipeline")).to_have_text(name)
    expect(_button(page, "Refresh")).to_be_enabled()
    _progress(page, 20 * batches, cursor, batches)
    _label(page, "Rows per batch").fill("500")
    _button(page, "Run next batch").click()
    expect(_metric(page, "Batches saved")).to_have_text(str(batches + 1), timeout=15000)
    latest = page.get_by_role("table").last.locator("tbody tr").first
    start = int(latest.get_by_role("cell").nth(3).inner_text().split("–")[0])
    assert start > cursor, f"Restart at {start} overlaps committed key {cursor}"
    if 20 * batches + 500 < 600:
        _button(page, "Run next batch").click()
        batches += 1
    _progress(page, 600, 898, batches + 1)
    return "pass", (
        f"Separate theLook refresh. Key 1 rejected safely. Stopped at key {cursor}, resumed at {start}, "
        "finished 600/600 through 898. Private PostgreSQL endpoint reprovisioned, expired and invalid passwords refused. Replacement and owner contact verified after reload. No visible secrets."
    )


def _conflict(page, name):
    first = "SELECT 11 AS units UNION ALL SELECT 23"
    second = "SELECT 41 AS units"
    with _tab(page) as peer:
        _notebook(page, name)
        peer.bring_to_front()
        peer.goto(page.url, wait_until="domcontentloaded")
        expect(_label(peer, "Notebook title")).to_have_value(name, timeout=35000)
        expect(_text(peer, "v1")).to_be_visible()
        _label(peer, "Cell 1 source").fill(second)
        page.bring_to_front()
        _sql(page, first, [11, 23])
        _label(page, "Cell 2 source").fill("print(sum(row[0] for row in rows))")
        python = page.get_by_role("region", name="Python cell 2")
        _button(python, "Run").click()
        expect(python.locator("pre")).to_have_text("34", timeout=30000)
        _save(page)
        expect(_text(page, "v2")).to_be_visible()
        # Library polling may signal the conflict before the second save.
        peer.bring_to_front()
        save = _button(peer, "Save revision")
        copy = _button(peer, "Save private copy")
        if save.is_enabled():
            save.click()
        expect(copy).to_be_visible(timeout=15000)
        expect(_label(peer, "Cell 1 source")).to_have_value(second)
        copy.click()
        _create_book(peer, name + " B")
        for tab, title, source in [(page, name, first), (peer, name + " B", second)]:
            tab.bring_to_front()
            tab.reload(wait_until="domcontentloaded")
            expect(_label(tab, "Notebook title")).to_have_value(title, timeout=15000)
            expect(_label(tab, "Cell 1 source")).to_have_value(source)

        _pipeline(page, name)
        peer.bring_to_front()
        peer.goto(page.url, wait_until="domcontentloaded")
        expect(_button(peer, "Refresh")).to_be_enabled(timeout=15000)
        _pick(peer, "Saved pipeline", name)
        expect(_text(peer, "Before first row")).to_be_visible()
        _label(page, "Rows per batch").fill("25")
        _label(page, "Maximum absolute value").fill("888")
        _label(peer, "Rows per batch").fill("300")
        _button(peer, "Run up to 10 batches").click()
        _progress(peer, 600, 898, 2)
        page.bring_to_front()
        _button(page, "Run next batch").click()
        expect(page.get_by_role("main").get_by_role("alert")).to_contain_text(
            "changed this pipeline", timeout=15000
        )
        _button(page, "Refresh").click()
        _progress(page, 600, 898, 2)
        _button(page, "Restore my inputs").click()
        expect(_label(page, "Rows per batch")).to_have_value("25")
        expect(_label(page, "Maximum absolute value")).to_have_value("888")
        _recheck(page, 2)
        _recheck(page, 2)
    return "pass", (
        "Two tabs, one operator. Reopened v2 and private draft B, Python total 34. "
        "Stale run refused, inputs restored, two rechecks added zero rows to 600 at key 898."
    )


def _catalog(page):
    _button(page, "Add").click()
    _text(page, "Create or modify table").click()
    # A missing upload destination would implicitly create a connection.
    target = page.get_by_text(re.compile(r"^Tables in Workspace\b"))
    try:
        target.wait_for(timeout=10000)
    except PlaywrightTimeout as exc:
        raise _Missing("No existing Workspace file destination in Catalog.") from exc


def _upload(
    page,
    table,
    csv,
    *,
    replace=False,
    preview_only=False,
    required=False,
    rejection=None,
    capture=None,
    cast_units=False,
):
    page.bring_to_front()
    drop = _text(page, "Drop files here or click to browse")
    with page.expect_file_chooser() as choice:
        drop.click()
    choice.value.set_files(
        {"name": table + ".csv", "mimeType": "text/csv", "buffer": csv.encode()}
    )
    expect(_text(page, "Configure import")).to_be_visible(timeout=15000)
    expect(page.get_by_placeholder(table, exact=True)).to_have_value(table)
    if replace:
        expect(_text(page, "main." + table)).to_be_visible()
        expect(_button(page, "Replace table")).to_be_visible()
    if ",," in csv:
        if len(csv.splitlines()) <= 21:
            expect(_text(page, "NULL")).to_be_visible()
        else:
            expect(_text(page, "NULL")).to_have_count(0)
    if cast_units:
        _pick(page, "Type of units", "BIGINT")
    if required:
        control = page.get_by_role("checkbox", name="Require units", exact=True)
        expect(control).not_to_be_checked()
        control.click()
        expect(control).to_be_checked()
    if rejection:
        _button(page, "Replace table").click()
        alert = page.get_by_role("alert").filter(has_text="Import cancelled")
        expect(alert).to_contain_text(rejection, timeout=15000)
        expect(alert).to_contain_text("No changes saved.")
        if capture:
            alert.scroll_into_view_if_needed()
            capture(page, "rejection")
        _button(page, "Cancel").click()
    elif preview_only:
        _button(page, "Cancel").click()
    else:
        _button(page, "Replace table" if replace else "Add table").click()
    expect(drop).to_be_visible(timeout=20000)
    expect(_text(page, table)).to_be_visible(timeout=10000)


def _workspace_pipeline(page, table, name):
    page.bring_to_front()
    page.goto(urljoin(page.url, "/pipelines"), wait_until="domcontentloaded")
    _pick(page, "Connection", "Workspace")
    expect(_button(page, "Refresh")).to_be_enabled(timeout=15000)
    if _button(page, "New pipeline").is_visible():
        _button(page, "New pipeline").click()
    expect(_label(page, "Ingestion mode")).to_have_text("Snapshot CDC")
    expect(_label(page, "Ingestion mode")).to_be_disabled()
    _pick(page, "Table", "main." + table)
    _pick(page, "Row key", "event_id")
    _pick(page, "Value to sum", "units")
    _label(page, "Pipeline name").fill(name)
    _button(page, "Create pipeline").click()
    expect(_label(page, "Saved pipeline")).to_have_text(name, timeout=15000)
    expect(_metric(page, "Checkpoint")).to_have_text("Batch 0")


def _observe(page, batch, total, keys, updates=0, deletes=0, *, replay=False):
    page.bring_to_front()
    unchanged = page.get_by_role("table").last.get_by_text("No changes", exact=True)
    before = unchanged.count()
    _button(
        page, "Run next batch" if batch == 1 and not replay else "Check for changes"
    ).click()
    if replay:
        expect(unchanged).to_have_count(before + 1, timeout=15000)
    for label, value in [
        ("Checkpoint", f"Batch {batch}"),
        ("Running total", total),
        ("Live keys", keys),
        ("Updates", updates),
        ("Deletes", deletes),
    ]:
        expect(_metric(page, label)).to_have_text(str(value), timeout=15000)


def _refresh(page, name, capture=None):
    table = name.lower().replace(" ", "_")
    base = (
        "event_id,units,event_at\n10,11,2024-02-29T23:59:59Z\n"
        "20,23,2024-03-01T00:00:00Z\n"
    )
    late = "30,7,2024-02-28T12:00:00Z\n"
    totals = (
        f"SELECT COUNT(*) AS events, COUNT(DISTINCT event_id) AS unique_ids, "
        f"SUM(units) AS units, COUNT(*)-COUNT(units) AS missing FROM main.{table}"
    )
    with _tab(page) as files, _tab(page) as pipeline:
        _catalog(files)
        _upload(files, table, base)
        _notebook(page, name)
        _sql(page, totals, [2, 2, 34, 0])
        _upload(
            files,
            table,
            base.splitlines()[0] + "\n" + late,
            replace=True,
            preview_only=True,
        )
        _workspace_pipeline(pipeline, table, name + " files")
        _observe(pipeline, 1, 34, 2)
        _upload(files, table, base + late, replace=True, required=True)
        _observe(pipeline, 2, 41, 3)
        _upload(files, table, base + late, replace=True, required=True)
        _observe(pipeline, 2, 41, 3, replay=True)
        _sql(page, totals, [3, 3, 41, 0])
        _upload(
            files,
            table,
            base + late + "40,,2024-03-02T08:00:00Z\n",
            replace=True,
            required=True,
            rejection="1 row missing required values. Data row 4.",
            capture=capture,
        )
        # A second invalid value is outside the preview. Neither file may
        # advance the pipeline or partially replace the current table.
        extra = "".join(f"{i},1,2024-03-02T08:00:00Z\n" for i in range(40, 60))
        _upload(
            files,
            table,
            base + late + extra + "60,,2024-03-03T08:00:00Z\n",
            replace=True,
            required=True,
            rejection="1 row missing required values. Data row 24.",
        )
        _upload(
            files,
            table,
            base + late + "40,bad,2024-03-02T08:00:00Z\n",
            replace=True,
            cast_units=True,
            required=True,
            rejection="1 row missing required values. Data row 4.",
        )
        _observe(pipeline, 2, 41, 3, replay=True)
        _sql(page, totals, [3, 3, 41, 0])
        _save(page)
        # Same keys but a low-key correction, then a removal.
        _upload(
            files,
            table,
            base.replace("10,11,", "10,12,") + late,
            replace=True,
            required=True,
        )
        _observe(pipeline, 3, 42, 3, 1)
        _upload(
            files,
            table,
            base.replace("10,11,", "10,12,"),
            replace=True,
            required=True,
        )
        _observe(pipeline, 4, 35, 2, 1, 1)
        if capture:
            capture(pipeline, "checkpoint")
    _pipeline(page, name)
    _label(page, "Rows per batch").fill("300")
    _label(page, "Maximum absolute value").fill("0")
    _button(page, "Run next batch").click()
    expect(_text(page, "Batch held · Checkpoint unchanged")).to_be_visible(
        timeout=15000
    )
    expect(_text(page, "Before first row")).to_be_visible()
    expect(page.get_by_role("table").last).to_contain_text("At key 1")
    _label(page, "Maximum absolute value").fill("")
    _button(page, "Retry batch").click()
    expect(_metric(page, "Rows saved")).to_have_text("300 / 600", timeout=15000)
    assert int(_metric(page, "Checkpoint").inner_text()) < 898
    _button(page, "Run next batch").click()
    _progress(page, 600, 898, 2)
    _recheck(page, 2)
    return "pass", (
        "Late arrival advanced once to 41 units. Replay and three rejected files held batch 2. "
        "Correction and deletion ended at 35 units. theLook rejected key 1, recovered and replayed zero of 600."
    )


def _review(page, table, name, *, repaired=False, origin=None):
    page.goto(urljoin(origin or page.url, "/pipelines"), wait_until="domcontentloaded")
    _pick(page, "Connection", "Workspace")
    expect(_button(page, "Refresh")).to_be_enabled(timeout=15000)
    expect(_button(page, "New pipeline").or_(_label(page, "Table"))).to_be_visible(timeout=20000)
    if _button(page, "New pipeline").is_visible():
        _button(page, "New pipeline").click()
    _pick(page, "Table", "main." + table)
    _text(page, "Review schema changes").click()
    _label(page, "Previous field").fill("customer_id")
    _button(page, "Check impact").click()
    review = page.get_by_role("region", name="Schema impact")
    expect(review).to_be_visible(timeout=45000)
    expect(review).to_contain_text("customer_id missing from main." + table)
    expected = [name + " totals · v2 · cell 1"]
    if not repaired:
        expected.append(name + " · v2 · cell 1")
    assert sorted(review.get_by_role("list").first.get_by_role("listitem").all_inner_texts()) == sorted(expected)
    for col in ("buyer_id", "bill_to_id"):
        assert _text(review, col + " · None").is_visible(), review.inner_text()
    review.scroll_into_view_if_needed()
    _evidence(page, name, "repaired" if repaired else "impact")


def _schema(page, name):
    table = name.lower().replace(" ", "_")
    customers = table + "_people"
    old = f"SELECT customer_id, units FROM main.{table} ORDER BY event_id"
    with _tab(page) as files:
        _catalog(files)
        _upload(
            files, table, "event_id,units,customer_id\n10,11,50\n20,23,51\n30,7,50\n"
        )
        _upload(files, customers, "id,label\n50,A\n51,B\n52,C\n")
        _notebook(page, name)
        _sql(page, old, [50, 11, 51, 23, 50, 7])
        _save(page)
        _notebook(page, name + " totals")
        _sql(page, f"SELECT count(distinct customer_id) FROM main.{table}", [2])
        _save(page)
        _notebook(page, name + " unaffected")
        _sql(page, f"SELECT sum(units) FROM main.{table}", [41])
        _save(page)
        page.get_by_role("navigation", name="Notebook list").get_by_role(
            "button", name=re.compile("^" + re.escape(name) + r"\s*owner")
        ).click()
        expect(_label(page, "Cell 1 source")).to_have_value(old)
        _sql(page, old, [50, 11, 51, 23, 50, 7])
        _upload(
            files,
            table,
            "event_id,units,buyer_id,bill_to_id\n10,11,50,51\n"
            "20,23,51,50\n30,7,50,52\n",
            replace=True,
        )
        page.bring_to_front()
        _button(page, "Clear outputs").click()
        cell = page.get_by_role("region", name="SQL cell 1")
        _button(cell, "Run").click()
        expect(cell.get_by_role("alert")).to_contain_text(
            re.compile("customer_id.*not found", re.I), timeout=15000
        )
        with page.context.new_page() as impact:
            _review(impact, table, name, origin=page.url)
        _sql(
            page,
            f"""WITH customers AS (SELECT id FROM main.{customers})
        SELECT COUNT(*) AS matched, SUM(units) AS units,
               SUM(CASE WHEN b.id <> t.id THEN 1 ELSE 0 END) AS different_customers
        FROM main.{table} e
        JOIN customers b ON b.id=e.buyer_id JOIN customers t ON t.id=e.bill_to_id""",
            [3, 41, 3],
        )
        _save(page)
    _review(page, table, name, repaired=True)
    return "pass", (
        "Private Workspace. Two saved notebook questions listed, one after repair. Saved customer_id question broke after rename. Buyer and billing joins both "
        "match 41 units but disagree on 3/3 events. Neither ID has a declared or openable join."
    )


def run(page: Page, week: int, *, capture=None) -> tuple[str, str]:
    """Start on Home, leave the final evidence visible for the runner."""
    name = f"Year One W{week:02} {uuid4().hex[:10]}"
    try:
        expect(_text(page, "Catalog").first).to_be_visible(timeout=20000)
        if week == 19:
            # Other imports may share column names and even matching values.
            # Use an empty catalog so every proposed join can be accounted for.
            with _installation(page) as (private, _):
                return _schema(private, name)
        if week == 9:
            return _refresh(page, name, capture)
        return {
            18: _interruption,
            36: _conflict,
            46: _time_boundary,
        }[week](page, name)
    except _Missing as exc:
        return "blocked", str(exc)
    except PlaywrightError as exc:
        raise AssertionError(f"W{week:02} UI did not complete: {exc}") from exc
