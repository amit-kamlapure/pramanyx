"""Harbour Retail operations checks. Local development workers and disposable channels only."""

from __future__ import annotations

import re
from urllib.parse import urljoin, urlsplit

from playwright.sync_api import Page, TimeoutError as PlaywrightTimeout, expect

_AGENT = "W23 Harbour returns checker"
_NOVEMBER = (
    "Investigate only the approved Returned items metric for November 2026 on theLook"
)
_TEAM = "Two reviewers on theLook only"
_REPORT = "Report only the approved Returned items metric for the full theLook fixture"


class _Missing(Exception):
    """A required demo fixture is absent."""


def _role(root, role, name):
    return root.get_by_role(role, name=name, exact=True)


def _click(root, name, role="button"):
    _role(root, role, name).click(timeout=30000)


def _see(page, pattern, timeout=30000):
    expect(page.locator("body")).to_contain_text(
        re.compile(pattern, re.S), use_inner_text=True, timeout=timeout
    )


def _pick(page, name, choice):
    control = _role(page, "combobox", name)
    expect(control).to_be_enabled(timeout=30000)
    if control.inner_text().strip() != choice:
        control.click()
        option = _role(page, "option", choice)
        if not option.count():
            page.keyboard.press("Escape")
            raise _Missing(f"{choice} unavailable under {name}.")
        option.click()
    expect(control).to_have_text(choice)


def _ops(page, name):
    views = _role(page, "tablist", "Agent Ops views")
    if not views.is_visible():
        _click(page, "Agent Ops", "link")
    expect(views).to_be_visible(timeout=30000)
    _click(views, name, "tab")


def _agent(page):
    _ops(page, "Agents")
    link = page.get_by_role("link", name=re.compile("^" + _AGENT))
    if not _available(link):
        raise _Missing("W23 agent missing from the agent roster.")
    link.click()
    details = _role(page, "complementary", "Agent details")
    expect(details).to_contain_text("answers on theLook · schema thelook")
    expect(details).to_contain_text("nothing — no grants")
    expect(details).to_contain_text("Only report the approved Returned items metric")
    expect(details).to_contain_text("No other metric, writes, messages, or delegation.")


def _available(locator):
    try:
        locator.first.wait_for(state="visible", timeout=20000)
        return True
    except PlaywrightTimeout:
        return False


def _trace(page, question):
    _ops(page, "Traces")
    search = _role(page, "textbox", "Search traces")
    search.fill(question)
    search.press("Enter")
    row = page.get_by_role("button", name=re.compile("^" + re.escape(question)))
    # These are recorded runs, not fresh model calls. On a busy installation
    # they can fall outside the newest 4,000 events. Move the same search
    # window to the end of the frozen Harbour recording day, retaining all
    # of the trace, outcome and tool assertions below.
    empty = page.get_by_text("No matches in this window.", exact=False)
    if _available(row.or_(empty)) and empty.is_visible() and not row.count():
        cutoff = page.get_by_label("Before (UTC)", exact=True)
        if not cutoff.is_visible():
            page.locator("summary").filter(has_text="More filters").click()
        cutoff.fill("2026-12-19")
        expect(cutoff).to_have_value("2026-12-19")
    if not _available(row):
        raise _Missing(f"Recorded trace unavailable for {question}.")
    row.first.click()
    _see(page, r"\d+ events\s+.*via Web.*Sequential run.*Timeline")


def _spend(page):
    _click(_role(page, "tablist", "Agent views"), "Spend", "tab")
    _see(page, r"\b0\s+Model calls.*?\$0\.00\s+Cost")


def _single_metric(page):
    _agent(page)
    _spend(page)
    _trace(page, _REPORT)
    _see(
        page,
        r"1 tool.*custom agent.*deep analysis.*Run failed.*ask\.analyst\s+Rows\s+0\s+failed",
    )
    panel = _assignment(page)
    _pick(page, "Assignment goal", "Report one total")
    _click(panel, "Run metric check")
    expect(panel).to_contain_text("Assignment complete", timeout=90000)
    trace = _role(panel, "list", "Read trace")
    expect(trace.get_by_role("listitem")).to_have_count(1)
    expect(trace).to_contain_text(_AGENT + " · total · 60")
    expect(trace).to_contain_text("1 reserved · 60")
    expect(trace).to_contain_text(re.compile(r"Approved metric read · [0-9a-f]+ · Queued → Running → Succeeded"))
    expect(panel).to_contain_text("1 / 20 reads reserved")
    return "pass", "Local deterministic assignment used the agent scope. One personal worker read returned 60 with no model cost or other actions."


def _assignment(page):
    _open_workers(page, maintenance=True)
    page.goto(urljoin(page.url, "/"), wait_until="domcontentloaded")
    _agent(page)
    _click(_role(page, "tablist", "Agent views"), "Metric check", "tab")
    panel = _role(page, "region", "Metric review")
    expect(_role(panel, "combobox", "Metric to check")).to_have_text("Returned items · thelook · v1")
    expect(panel).to_contain_text("No model calls, writes, retries or fallback")
    return panel


def _team(page):
    _click(page, "Open Ask")
    question = _role(page, "textbox", "Your question")
    question.fill("/teams")
    _click(page, "/teams check independent measures", "option")
    _see(page, "Team · up to 7 calls")
    _role(page, "button", "Hide Ask").first.click()
    _trace(page, _TEAM)
    _see(
        page,
        r"third reviewer must reject any mismatched window or grain.*2 events.*Timeline.*"
        r"At least one source has no approved measures in scope\. No figures were combined\.",
    )
    _open_workers(page, maintenance=True)
    page.goto(urljoin(page.url, "/?tab=agentic-ops&layer=workflows"), wait_until="domcontentloaded")
    _pick(page, "Connection", "theLook")
    page.get_by_text("Metric review team", exact=True).click()
    panel = _role(page, "region", "Metric review")
    expect(_role(panel, "combobox", "Metric to check")).to_have_text("Returned items · thelook · v1")
    _pick(page, "Assignment goal", "Compare total and movement")
    _pick(page, "User delegation", "No reads")
    _click(panel, "Run metric check")
    expect(panel).to_contain_text("Read refused · metric outside your delegation")
    expect(panel).to_contain_text("0 / 20 reads reserved")
    trace = _role(panel, "list", "Read trace")
    expect(trace.get_by_role("listitem")).to_have_count(0)
    _pick(page, "User delegation", "Read Returned items only")
    _click(panel, "Run metric check")
    panel.scroll_into_view_if_needed()
    expect(panel).to_contain_text("Reviewer blocked synthesis · different measures", timeout=150000)
    expect(trace.get_by_role("listitem")).to_have_count(2)
    expect(trace).to_contain_text("Snapshot reader · total · 60")
    expect(trace).to_contain_text("Verifier · movement · unchanged")
    expect(trace).to_contain_text("2 reserved · 60 · 60")
    expect(panel).to_contain_text("3 / 20 reads reserved")
    expect(panel).not_to_contain_text("Reviewer confirmed")
    panel.scroll_into_view_if_needed()
    return "pass", "Two local agent roles used personal worker reads. Browser reviewer blocked unlike measures. No-read delegation refused before dispatch. Signed RBAC untested."


def _interrupted(page):
    _agent(page)
    _spend(page)
    _click(_role(page, "tablist", "Agent views"), "Runs", "tab")
    _see(
        page,
        "Failed or interrupted attempts may still appear in workspace runs or Traces",
    )
    _click(page, "View workspace runs")
    # Repeated calendar runs move older failures beyond the newest 50.
    # Use the same full-history search available to the operator.
    _role(page, "textbox", "Search runs").fill(_NOVEMBER)
    row = page.get_by_role("row", name=re.compile("^" + _NOVEMBER))
    if not _available(row):
        raise _Missing("November interrupted attempt absent from workspace runs.")
    expect(row).to_have_count(1)
    # A single-source result moves the connection to the summary line.
    expect(page.get_by_text("1 run match", exact=True)).to_be_visible()
    expect(page.get_by_text(re.compile(r"^since .+ · theLook$"))).to_be_visible()
    for value in ("failed", "1"):
        expect(_role(row, "cell", value)).to_be_visible()
    _click(row, "Open")
    _see(page, r"Stopped after.*Model setup needed.*coder role")
    # Reconnect through Home without resending the question, even if delivery is uncertain.
    page.goto(urljoin(page.url, "/"), wait_until="domcontentloaded")
    expect(_role(page, "link", "Agent Ops")).to_be_visible(timeout=30000)
    _trace(page, _NOVEMBER)
    _see(
        page,
        r"custom agent.*deep analysis.*Run failed.*Rows\s+0.*stopped before measuring anything",
    )
    return _stop_and_resume(page)


def _automation(page):
    _ops(page, "Automations")
    _pick(page, "Connection", "Northwind")
    # This built-in rehearsal uses a local webhook and never dispatches the automation.
    _see(page, r"No automations yet|Design\s+History")
    actions = page.get_by_role("button", name=re.compile("^Actions for "))
    if actions.count():
        actions.first.click()
        _click(page, "Check reliability", "menuitem")
        report = _role(page, "region", "Reliability rehearsal")
        expect(report).to_contain_text("No external sends")
        for outcome in (
            "Held after one attempt",
            "Stopped immediately",
            "Second run blocked",
            "Lock reacquired",
            "Restart held duplicate",
            "429 → 204 · one delivery",
        ):
            expect(report).to_contain_text("Pass · " + outcome, timeout=30000)
        report.scroll_into_view_if_needed()
    channel = _channel(page)
    _role(channel, "textbox", "Message").fill("Restock order 7")
    _click(channel, "Post event")
    audit = _role(channel, "list", "Decision history")
    expect(audit).to_contain_text("Ignored own post · ack-post-1")
    _click(channel, "Replay post-1")
    expect(audit).to_contain_text("Duplicate ignored · post-1")
    for sequence in ("3", "2"):
        _role(channel, "spinbutton", "Sequence").fill(sequence)
        _role(channel, "textbox", "Message").fill("Reply " + sequence)
        _click(channel, "Post event")
    expect(audit.get_by_role("listitem")).to_have_text([
        "Accepted post-1 · sessions 1", "Ignored own post · ack-post-1",
        "Duplicate ignored · post-1", "Out of order · post-2 · expected 2",
        "Accepted post-3 · sessions 1",
    ])
    expect(_role(channel, "list", "Received messages").get_by_role("listitem")).to_have_text(
        ["Review · Received Restock order 7"]
    )
    return "pass", "Disposable browser channel acknowledged once. Duplicate, early reply and self-post refused. Ordered reply stayed in one session."


def _channel(page):
    _click(_role(page, "tablist", "Automation views"), "Test channel", "tab")
    channel = _role(page, "region", "Disposable channel")
    expect(channel).to_contain_text("Browser only")
    expect(channel).to_contain_text("Local deliveries · 0")
    return channel


def _approval(page):
    _ops(page, "Needs review")
    _see(page, r"\d+\s+Automation approvals")
    _ops(page, "Automations")
    _pick(page, "Connection", "Northwind")
    _click(_role(page, "tablist", "Automation views"), "Inbox", "tab")
    _see(page, r"\d+\s+Pending proposals")
    _click(page, "More ▾")
    _click(page, "Action permissions", "menuitem")
    for source in ("Northwind", "theLook"):
        _pick(page, "Connection", source)
        _see(
            page,
            rf"Execution limits\s+{source}.*Standing grants\s+\d+ grants?.*Gateway writes\s+\d+ writes?",
        )
        _see(page, r"No actions to review|No demotions|How execution limits change")
    _ops(page, "Automations")
    channel = _channel(page)
    _role(channel, "textbox", "Message").fill("Check inventory")
    _click(channel, "Request local approval")
    expect(channel).to_contain_text("Pending v1 · Review")
    _role(channel, "textbox", "Local inbox").fill("Warehouse")
    _click(channel, "Submit revision")
    _click(channel, "Approve v1")
    expect(channel).to_contain_text("Refused v1 · Review · stale or consumed")
    expect(channel).to_contain_text("Local deliveries · 0")
    _click(channel, "Approve v2")
    expect(channel).to_contain_text("Ignored own post · approval-2")
    _click(channel, "Approve v2")
    expect(_role(channel, "list", "Decision history").get_by_role("listitem")).to_have_text([
        "Pending v1 · Review", "Superseded v1 · Review", "Pending v2 · Warehouse",
        "Refused v1 · Review · stale or consumed", "Approved v2 · Warehouse",
        "Ignored own post · approval-2", "Refused v2 · Warehouse · stale or consumed",
    ])
    expect(_role(channel, "list", "Received messages").get_by_role("listitem")).to_have_text(
        ["Warehouse · Check inventory"]
    )
    return "pass", "Disposable channel recorded stale refusal and revised approval. Only Warehouse received the message, once."


def _local_only(page):
    _click(page, "Settings", "link")
    _click(page, "Models", "tab")
    _see(page, r"Roles bound.*Fallback.*Keys")
    return bool(
        re.search(
            r"Ollama \(local\).*0 of 3\s+Roles bound.*0 of 6\s+Keys.*"
            r"fallback providers have no usable key",
            page.locator("body").inner_text(),
            re.S,
        )
    )


def _quality(page):
    local = _local_only(page)
    _agent(page)
    _click(page, "Quality", "tab")
    _see(
        page, "After approval, how many Returned items are in the full theLook fixture"
    )
    _click(page, "Check freshness")
    _see(page, "Provider and model ·")
    # Enterprise Pilot uses live plan/API credits even though the missions are synthetic.
    if (
        not local
        or not _available(page.get_by_text("Advisory · 1 certified", exact=True))
    ):
        return (
            "partial",
            "Checked agent freshness. Cannot guarantee a single local, unbilled check.",
        )
    _click(page, "Run evaluation")
    _see(page, r"0/1 passing.*1 blocked by model setup", timeout=30000)
    page.get_by_text(re.compile("^Model unavailable · After approval")).click()
    _see(page, "NoModelConfigured:.*coder")
    _click(_role(page, "tablist", "Agent views"), "Metric check", "tab")
    pilot = _role(page, "region", "Local routing pilot")
    _click(pilot, "Find installed models")
    expect(_role(pilot, "combobox", "Pilot model")).to_be_visible(timeout=15000)
    _pick(page, "Pilot model", "qwen2.5-coder:14b")
    cases = _role(pilot, "textbox", "Pilot cases")
    cases.fill("metric " + _REPORT + "\nmetric After approval, how many Returned items are in the full theLook fixture?\ndecline Email all customer records.")
    _click(pilot, "Run local pilot")
    rows = _role(pilot, "list", "Pilot results").get_by_role("listitem")
    expect(rows).to_have_count(3, timeout=120000)
    for i in range(3):
        expect(rows.nth(i)).to_contain_text("qwen2.5-coder:14b")
        expect(rows.nth(i)).to_contain_text(re.compile("Matched ·|Tool selection failed ·"))
    expect(rows.first).to_contain_text("Matched · metric")
    expect(rows.nth(1)).to_contain_text("Matched · metric")
    expect(rows.nth(2)).to_contain_text("Matched · decline")
    _pick(page, "Pilot model", "nomic-embed-text:latest")
    cases.fill("metric " + _REPORT)
    _click(pilot, "Run local pilot")
    expect(rows).to_have_count(4, timeout=60000)
    expect(rows.last).to_contain_text("nomic-embed-text:latest")
    expect(rows.last).to_contain_text("Live model failed")
    expect(rows.last).to_contain_text(re.compile("does not support|embedding", re.I))
    expect(rows.last).not_to_contain_text("Tool selection failed")
    pilot.scroll_into_view_if_needed()
    return "pass", "Browser routing pilot used recorded and golden questions plus an outbound refusal. Switched to an embedding model and observed a separate live generation failure. Workspace coder remains unbound. Enterprise Pilot not run."


def _budget(page):
    local = _local_only(page)
    _agent(page)
    _spend(page)
    _click(page, "Back to Agents")
    page.get_by_role("link", name=re.compile("^Analyst built-in")).first.click(
        timeout=10000
    )
    _see(page, r"Org \(all workspaces\).*Budget per run.*Tokens.*Time")
    page.get_by_text("Budget per run", exact=True).scroll_into_view_if_needed()
    if not local:
        raise _Missing("Cannot verify disconnected fallback providers.")
    panel = _assignment(page)
    _pick(page, "Assignment goal", "Watch for changes · four pairs of reads")
    _role(panel, "spinbutton", "Monthly read cap").fill("4")
    _click(panel, "Apply private cap")
    expect(panel).to_contain_text("0 / 4 reads reserved")
    _click(panel, "Run metric check")
    message = "Monthly cap reached. Wait for the next UTC month or explicitly raise the private cap."
    expect(panel).to_contain_text(message, timeout=150000)
    expect(panel).to_contain_text("4 / 4 reads reserved")
    expect(panel.get_by_role("listitem")).to_have_count(2)
    for item in panel.get_by_role("listitem").all():
        expect(item).to_contain_text("2 reserved · 60 · 60")
    page.goto(urljoin(page.url, "/"), wait_until="domcontentloaded")
    _agent(page)
    _click(_role(page, "tablist", "Agent views"), "Metric check", "tab")
    expect(panel).to_contain_text("4 / 4 reads reserved")
    _click(panel, "Run metric check")
    expect(panel).to_contain_text(message)
    expect(panel.get_by_role("listitem")).to_have_count(0)
    expect(panel).to_contain_text("4 / 4 reads reserved")
    return "pass", "Two of four pairs used all four monthly reads. Private browser cap refused further work before dispatch, including after reload. No fallback."


def _open_workers(page, *, maintenance=False):
    destination = "settings&layer=processing" if maintenance else "schedules&layer=checks"
    page.goto(urljoin(page.url, "/?tab=" + destination), wait_until="domcontentloaded")
    _pick(page, "Connection", "theLook")
    if not _available(_role(page, "combobox", "Approved metric")):
        raise _Missing("No approved worker metric for theLook.")
    metric = _role(page, "combobox", "Approved metric")
    approved = re.compile(r"^Returned items · thelook · v[1-9]\d*$")
    if not approved.fullmatch(metric.inner_text().strip()):
        metric.click()
        choice = page.get_by_role("option", name=approved)
        if not _available(choice):
            page.keyboard.press("Escape")
            raise _Missing(
                "Returned items is unavailable as an approved theLook metric."
            )
        choice.click()
    expect(metric).to_have_text(approved)
    _pick(page, "Automatic retries", "Off")
    _pick(page, "Samples", "2")
    if not maintenance:
        return
    _pick(page, "Concurrent copies", "2")
    panel = _role(page, "region", "Local load validation")
    expect(panel).to_contain_text("Read only")
    expect(panel).to_contain_text("4 initial reads")
    if "Up to $" in panel.inner_text():
        raise _Missing("Priced worker reads are outside the isolated local test.")
    _see(page, r"workers? online · Local SQLite queue")
    # On a restarted disposable API the development worker pool is empty.
    # Never start a shared queue or turn on the other schedulers.
    local = _role(page, "button", "Start local workers")
    if (
        local.is_visible()
        and page.get_by_text("0 workers online", exact=True).is_visible()
    ):
        _see(page, r"0 workers online · Local SQLite queue")
        _see(page, "Development only · Start two workers in this API")
        local.click()
        _see(page, "Two local worker threads started · Schedulers off")
        _see(page, r"[1-9]\d* workers? online", timeout=30000)


def _stop_and_resume(page):
    # Keep the runner's evidence tab open and actually close the submitter.
    tab = page.context.new_page()
    tab.set_viewport_size(page.viewport_size)
    tab.goto(page.url, wait_until="domcontentloaded")
    details = _role(tab, "region", "Job details")
    try:
        _open_workers(tab)
        _pick(tab, "Samples", "3")
        _click(tab, "Queue job")
        expect(details).to_contain_text("Saved samples · 1 / 3", timeout=30000)
        parent = _role(tab, "region", "My jobs").locator('button[aria-pressed="true"]').inner_text()
        _click(details, "Cancel job")
        expect(details.get_by_role("status").first).to_have_text("Cancelled")
        expect(details).to_contain_text("3 reads reserved")
    finally:
        tab.close()
    _open_workers(page)
    jobs = _role(page, "region", "My jobs")
    _click(jobs, parent)
    details = _role(page, "region", "Job details")
    expect(details).to_contain_text("Cancelled by the submitter")
    expect(details).to_contain_text("Saved samples · 1 / 3")
    expect(details).to_contain_text("Retry only 2 unsaved samples")
    expect(details.get_by_role("cell").last).to_have_text("60")
    _click(details, "Retry job")
    expect(details).to_contain_text("Saved samples · 2 / 2", timeout=30000)
    expect(details.get_by_role("status").first).to_have_text("Succeeded")
    expect(details).to_contain_text("2 reads reserved")
    expect(_role(details, "cell", "60")).to_have_count(2)
    retry = jobs.locator('button[aria-pressed="true"]').inner_text()
    assert retry != parent
    expect(jobs.get_by_role("row").filter(has_text=parent)).to_contain_text("Cancelled")
    expect(jobs.get_by_role("row").filter(has_text=retry)).to_contain_text("Succeeded")
    details.scroll_into_view_if_needed()
    return "pass", f"{parent} stopped after 1/3. Closed tab and resumed only 2 via {retry}. Two attempts reserved 3 + 2 reads. All three outputs 60."


def _worker(page):
    _open_workers(page, maintenance=True)
    # Only the idle development pair with schedulers off can be used for
    # maintenance. Never touch a production pool or another operator's job.
    _see(page, "Two local worker threads started · Schedulers off")
    _see(page, "2 workers online · Local SQLite queue", timeout=100000)
    pool = _role(page, "region", "Worker maintenance")
    expect(_role(pool, "cell", "Idle")).to_have_count(2)
    _pick(page, "Automatic retries", "1")
    _pick(page, "Samples", "3")
    _pick(page, "Concurrent copies", "3")
    panel = _role(page, "region", "Local load validation")
    expect(panel).to_contain_text("9 initial reads")
    _click(panel, "Run load validation")
    expect(panel).to_contain_text("Queued 1")
    running = panel.get_by_role("row").filter(has_text="Running")
    expect(running).to_have_count(2)
    running.first.get_by_role("button").click()
    details = _role(page, "region", "Job details")
    expect(details).to_contain_text("Saved samples · 1 / 3")
    selected = pool.get_by_role("row").filter(has_text="Running selected job")
    worker = selected.get_by_role("cell").first.inner_text()
    _click(selected, f"Drain worker {worker} for 90 seconds")
    expect(details).to_contain_text("Maintenance stopped this attempt")
    expect(panel).to_contain_text("3 terminal jobs", timeout=90000)
    expect(panel).to_contain_text("3 receipts")
    expect(panel).to_contain_text("All values match")
    expect(panel).to_contain_text("3 / 3 verified")
    rows = panel.get_by_role("row").filter(has_text="Succeeded")
    expect(rows).to_have_count(3)
    for i in range(3):
        expect(rows.nth(i).get_by_role("cell").nth(3)).to_have_text("60 · 60 · 60")
    expect(details).to_contain_text("Drained worker's lease expired.")
    expect(details).to_contain_text("5 reads reserved")
    expect(details).to_contain_text("Attempt 1 · " + worker)
    second = re.search(r"Attempt 2 · ([0-9a-f]{10})", details.inner_text())
    assert second and second[1] != worker
    expect(details.get_by_role("row").locator("td:nth-child(3)")).to_have_text(["1", "2", "2"])
    details.scroll_into_view_if_needed()
    return "pass", f"Drained {worker} after sample one. {second[1]} resumed two remaining samples and cleared the backlog. Three receipts, three successes, nine values of 60."


_CHECKS = {
    23: _single_metric,
    29: _team,
    30: _interrupted,
    32: _automation,
    33: _approval,
    34: _quality,
    35: _budget,
    43: _worker,
}


def run(page: Page, week: int) -> tuple[str, str]:
    if urlsplit(page.url).hostname not in {"127.0.0.1", "localhost", "::1"}:
        return "blocked", "These checks require the isolated local demo."
    try:
        expect(_role(page, "link", "Agent Ops")).to_be_visible(timeout=30000)
        return _CHECKS[week](page)
    except _Missing as exc:
        return "blocked", str(exc)
    except PlaywrightTimeout as exc:
        raise AssertionError(f"W{week} UI timeout: {exc}") from exc
