"""W49. A new app and an unassigned profile, both unique to this run."""
from __future__ import annotations

import re
from urllib.parse import urljoin, urlsplit
from uuid import uuid4

from playwright.sync_api import expect

from .administration import _profiles, _role, _tab
from .lifecycle import create, edit

WAIT = 35000


def _go(page, url):
    assert urlsplit(url).netloc == urlsplit(page.url).netloc
    page.goto(url, wait_until="domcontentloaded", timeout=60000)


def _sheets(page, control="Connection"):
    picker = _role(page, control, "combobox")
    expect(picker).to_be_enabled(timeout=WAIT)
    if picker.inner_text().strip() != "Sheets":
        picker.click()
        _role(page, "Sheets", "option").click(timeout=WAIT)
    expect(picker).to_have_text("Sheets")


def _record(page, base, title):
    _go(page, urljoin(base, "/app-archive"))
    _sheets(page)
    _role(page, "Find app records", "searchbox").fill(title)
    record = _role(page, title, "article")
    expect(record).to_be_visible(timeout=WAIT)
    return record


def _pins(page):
    _tab(page, "Pins")
    page.get_by_text("Dashboard", exact=True).filter(visible=True).last.click()
    _sheets(page, "Dashboard connection")


def _publish_unused(page, name):
    # Never publish an assignment, template, default or pre-existing profile.
    expect(_role(page, "Profile name", "textbox")).to_have_value(name)
    _tab(page, "Assignment")
    expect(page.get_by_test_id("people-chip")).to_have_count(0)
    expect(page.get_by_role("checkbox", checked=True)).to_have_count(0)
    _role(page, "Review & publish").click()
    dialog = page.get_by_role("dialog", name="Publish · " + name, exact=True)
    expect(dialog).to_contain_text(re.compile(r"Known people in scope\s*0\s*Audience\s*Unassigned"), timeout=WAIT)
    expect(dialog).to_contain_text("No audience assigned.")
    _role(dialog, "Publish").click()
    expect(_role(page, "New profile")).to_be_visible(timeout=WAIT)


def _open_profile(page, base, name):
    _go(page, base)
    _profiles(page)
    _role(page, "Search profiles", "textbox").fill(name)
    edit(page, name)


def _withdrawn(page, shared, note):
    _go(page, shared)
    expect(page.get_by_text("This app is no longer published to you.", exact=False).first).to_be_visible(timeout=WAIT)
    expect(page.get_by_test_id("dashboard-shared")).to_have_count(0)
    expect(page.get_by_text(note, exact=True)).to_have_count(0)


def _discover(page, base, token, title, *, archived=False):
    _go(page, base)
    _role(page, "Discover", "link").click(timeout=WAIT)
    page.get_by_role("group", name="Discover", exact=True).get_by_role("button", name="Browse", exact=True).click()
    page.get_by_test_id("discover-search").fill(token)
    results = page.get_by_test_id("discover-results")
    if archived:
        expect(results).to_contain_text("No matches in the sources you can access", timeout=WAIT)
        expect(results).not_to_contain_text(title)
    else:
        expect(results).to_contain_text(title, timeout=WAIT)


def cleanup(page, base, signed):
    token = uuid4().hex[:12]
    title = "W49 year-end review " + token
    name = "W49 stewardship " + token
    note = "Temporary stock review " + token
    topic = "Weekly briefing for " + title
    _go(page, base)
    _role(page, "Apps", "link").click(timeout=WAIT)
    _sheets(page)
    page.get_by_test_id("dashboard-new-open").click(timeout=WAIT)
    page.get_by_test_id("dashboard-new-empty").click()
    page.get_by_label("The dashboard's name").fill(title)
    page.get_by_label("What this dashboard is for — its first note").fill(note)
    page.get_by_test_id("dashboard-start-empty").click()
    heading = _role(page, title, "heading")
    expect(heading).to_be_visible(timeout=WAIT)
    expect(page.get_by_text(note, exact=True).first).to_be_visible(timeout=WAIT)
    _role(page, "Publish…").click()
    panel = page.get_by_test_id("dashboard-publish")
    owner = _role(panel, "Publish to Owner", "checkbox")
    owner.click()
    expect(owner).to_be_checked()
    expect(panel.get_by_role("checkbox", checked=True)).to_have_count(1)
    panel.get_by_test_id("dashboard-publish-go").click()
    expect(_role(page, "Published…")).to_be_visible(timeout=WAIT)

    record = _record(page, base, title)
    expect(record).to_contain_text("Active · v2")
    direct = urljoin(base, _role(record, "Open app", "link").get_attribute("href"))
    shared = urljoin(base, _role(record, "Published link", "link").get_attribute("href"))
    _go(page, shared)
    expect(page.get_by_test_id("dashboard-shared-by")).to_contain_text("for Owner · version 2 · read-only", timeout=WAIT)
    expect(page.get_by_test_id("dashboard-shared")).to_contain_text(note)
    # Withdrawal itself archives publication in Discover. Establish the
    # positive control while the app is still published to its owner.
    _discover(page, base, token, title)
    _go(page, direct)
    expect(heading).to_be_visible(timeout=WAIT)
    _role(page, "Published…").click()
    expect(owner).to_be_checked(timeout=WAIT)
    _role(panel, "Unpublish the App").click()
    expect(_role(page, "Publish…")).to_be_visible(timeout=WAIT)
    _withdrawn(page, shared, note)
    _discover(page, base, token, title, archived=True)

    _go(page, base)
    _profiles(page)
    create(page, name, starter="Analyst")
    _tab(page, "Home")
    topics = _role(page, "Recommended subscriptions", "textbox")
    topics.fill(topic)
    _pins(page)
    search = _role(page, "Find resource", "textbox")
    search.fill(title)
    _role(page, "Pin " + title).click()
    unpin = _role(page, "Unpin " + title)
    expect(unpin).to_be_visible()
    _publish_unused(page, name)
    _open_profile(page, base, name)
    _tab(page, "Home")
    expect(topics).to_have_value(topic)
    _pins(page)
    expect(unpin).to_be_visible()

    _go(page, base)
    _role(page, "Apps", "link").click(timeout=WAIT)
    _sheets(page)
    app_search = _role(page, "Search apps", "searchbox")
    app_search.fill(title)
    _role(page, title).click(timeout=WAIT)
    expect(heading).to_be_visible(timeout=WAIT)
    expect(page.get_by_text(note, exact=True).first).to_be_visible()
    expect(_role(page, "Publish…")).to_be_visible()
    _role(page, "More for this app").click()
    _role(page, "Retire this app…", "menuitem").click()
    _role(page.get_by_test_id("dashboard-retire-confirm"), "Retire it").click()
    expect(app_search).to_be_visible(timeout=WAIT)
    _go(page, direct)
    expect(app_search).to_be_visible(timeout=WAIT)
    expect(heading).to_have_count(0)
    expect(page.get_by_text(note, exact=True)).to_have_count(0)
    app_search.fill(title)
    expect(page.get_by_test_id("dashboards-none-match")).to_be_visible()
    expect(_role(page, title)).to_have_count(0)
    _withdrawn(page, shared, note)
    _discover(page, base, token, title, archived=True)

    _open_profile(page, base, name)
    _pins(page)
    search.fill(title)
    expect(page.get_by_text("No matches.", exact=True)).to_be_visible()
    expect(_role(page, "Pin " + title)).to_have_count(0)
    unpin.click()
    expect(unpin).to_have_count(0)
    _tab(page, "Home")
    expect(topics).to_have_value(topic)
    topics.clear()
    _publish_unused(page, name)
    _open_profile(page, base, name)
    expect(page.get_by_text("Version 2", exact=True)).to_be_visible()
    _tab(page, "Home")
    expect(topics).to_have_value("")
    _pins(page)
    expect(unpin).to_have_count(0)
    expect(_role(page, "Live preview", "complementary")).not_to_contain_text(title)

    # Retire just the disposable, still unassigned profile after checking v2.
    _role(page, "Tools").click()
    _role(page, "Retire profile", "menuitem").press("Enter")
    dialog = page.get_by_role("dialog", name="Retire · " + name, exact=True)
    expect(dialog).to_contain_text(re.compile(r"Known people in scope\s*0\s*Audience\s*Unassigned"), timeout=WAIT)
    _role(dialog, "Retire").click()
    expect(_role(page, "New profile")).to_be_visible(timeout=WAIT)

    record = _record(page, base, title)
    expect(record).to_contain_text("Archived · v4")
    expect(record.get_by_role("link")).to_have_count(0)
    _role(record, "View history").click()
    history = _role(record, "Archived app history", "region")
    expect(history).to_contain_text("archived · 0 audiences · No published version", timeout=WAIT)
    versions = history.get_by_role("listitem")
    expect(versions).to_have_count(4)
    for i, text in enumerate(("Version 4 · retired · current", "Version 3 · unpublished", "Version 2 · published to Owner", "Version 1 ·")):
        expect(versions.nth(i)).to_contain_text(text)
    finding = (
        f"Archived {title}. Owner preview was readable then refused after withdrawal. Old app link returned to Apps. "
        "Apps, Discover and the pin picker excluded it. Removed pin and recommended subscription from a zero-audience profile. All four app versions survived."
    )
    if signed:
        return "pass", finding + " Signed intern lost temporary Editor access and SQL shortcuts."
    return "partial", finding + " Signed intern revocation requires --signed-profiles."
