"""W15. Follow personal workbook pins across workspaces and browser history."""

import re
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import Page, expect

WAIT = 35_000
BOOKS = {
    "theLook": ("Year One • Returned items control", "Returned items", "60"),
    "Northwind": ("Year One • Order freight control", "Order freight", "64,942.69"),
}


def _role(root, role, name):
    return root.get_by_role(role, name=name, exact=True)


def _click(page, role, name):
    _role(page, role, name).click(timeout=WAIT)


def _scope(page, workspace):
    expect(page.get_by_title("Switch workspace", exact=True)).to_contain_text(
        workspace, timeout=WAIT
    )
    expect(_role(page, "combobox", "Navigation profile")).to_have_text(
        "Analyst", timeout=WAIT
    )


def _switch(page, workspace):
    picker = page.get_by_title("Switch workspace", exact=True)
    if workspace not in picker.inner_text():
        picker.click()
        page.get_by_text(workspace, exact=True).filter(visible=True).last.click()
    _scope(page, workspace)


def _shortcuts(page):
    _scope(page, "Default")
    _click(page, "link", "Settings")
    for name in ("Profiles", "My shortcuts", "Pins"):
        _click(page, "tab", name)
    expect(_role(page, "textbox", "Find resource")).to_be_visible(timeout=WAIT)


def _save(page):
    _click(page, "button", "Save my shortcuts")
    expect(page.get_by_text("Shortcuts saved", exact=True).first).to_be_visible(
        timeout=WAIT
    )


def _address(url):
    params = parse_qs(urlsplit(url).query)
    assert params.get("tab") == ["canvas-workspace"], url
    for key in ("conn", "canvas"):
        assert len(params.get(key, [])) == 1, url
    return params["conn"][0], params["canvas"][0]


def _pins(page, added):
    _shortcuts(page)
    for title, _, _ in BOOKS.values():
        pin = _role(page, "button", "Pin " + title)
        expect(pin).to_be_visible(timeout=WAIT)
        if pin.is_enabled():
            pin.click()
            added.append(title)
        expect(pin).to_have_text("Pinned")
        expect(_role(page, "button", "Unpin " + title)).to_be_visible()
    if added:
        _save(page)
    _click(page, "link", "Home")
    return _home_links(page)


def _home_links(page):
    _scope(page, "Default")
    pins = _role(page, "region", "Pinned")
    targets = {}
    for source, (title, _, _) in BOOKS.items():
        link = _role(pins, "link", f"{title} · Data Canvas · {source}")
        expect(link).to_be_visible(timeout=WAIT)
        targets[source] = _address(link.get_attribute("href"))
    assert len({conn for conn, _ in targets.values()}) == 2
    assert len({canvas for _, canvas in targets.values()}) == 2
    return targets


def _restore(page, added):
    _switch(page, "Default")
    _shortcuts(page)
    for title in added:
        _click(page, "button", "Unpin " + title)
        expect(_role(page, "button", "Pin " + title)).to_be_enabled()
    _save(page)


def _canvas(page, source, target):
    title, _, _ = BOOKS[source]
    expect(page.get_by_role("heading", level=1, name=title, exact=True)).to_be_visible(
        timeout=WAIT
    )
    _scope(page, "Default")
    expect(page.get_by_test_id("canvas-connection")).to_have_text(source, timeout=WAIT)
    expect(_role(page, "contentinfo", "Status")).to_contain_text(source, timeout=WAIT)
    assert _address(page.url) == target, page.url


def _thread(page, source, target, chat=None):
    _canvas(page, source, target)
    _, metric, amount = BOOKS[source]
    expect(
        page.get_by_text("Show " + metric.lower(), exact=True).filter(visible=True)
    ).to_be_visible(timeout=WAIT)
    expect(
        page.get_by_role(
            "heading",
            name=re.compile(rf"^{re.escape(metric)} (?:was|came to|·) {re.escape(amount)}\.?$"),
        )
    ).to_be_visible(timeout=WAIT)
    expect(_role(page, "button", "1 source")).to_be_visible(timeout=WAIT)
    expect(page).to_have_url(re.compile(r"[?&]chat=[^&]+"), timeout=WAIT)
    actual = parse_qs(urlsplit(page.url).query)["chat"]
    assert len(actual) == 1 and (chat is None or actual == [chat]), (chat, actual)
    for other, (_, wrong, _) in BOOKS.items():
        if other != source:
            expect(
                page.get_by_text("Show " + wrong.lower(), exact=True).filter(
                    visible=True
                )
            ).to_have_count(0)
    return actual[0]


def _open(page, source, target):
    title, metric, _ = BOOKS[source]
    _click(page, "link", "Discover")
    _switch(page, "Harbour West")
    page.get_by_role("group", name="Discover", exact=True).get_by_role("button", name="Browse", exact=True).click()
    results = page.get_by_test_id("discover-results")
    _role(page, "searchbox", "Search Discover").fill(title)
    expect(
        page.get_by_text(
            "Current workspace · Access checked for this search", exact=True
        )
    ).to_be_visible(timeout=WAIT)
    expect(results.get_by_text(title, exact=True)).to_have_count(0)
    _click(page, "button", "Every workspace")
    expect(
        page.get_by_text("Every workspace · Access checked for this search", exact=True)
    ).to_be_visible(timeout=WAIT)
    link = results.get_by_role("link").filter(has=page.get_by_text(title, exact=True))
    expect(link).to_be_visible(timeout=WAIT)
    expect(link).to_contain_text(f"Data Canvas · {source} · in Default")
    assert _address(link.get_attribute("href")) == target
    _scope(page, "Harbour West")
    link.click()
    inspector = page.get_by_role("complementary", name="Browse details")
    expect(inspector).to_contain_text(title)
    inspector.get_by_role("button", name="Open its page", exact=True).click()
    _canvas(page, source, target)
    assert "chat" not in parse_qs(urlsplit(page.url).query)
    _click(page, "button", "History")
    history = _role(page, "region", "History")
    expect(history).to_contain_text("this canvas · finished runs")
    history.get_by_role(
        "button", name=re.compile(r"^Show " + re.escape(metric.lower()) + r" Chat\b")
    ).click(timeout=WAIT)
    chat = _thread(page, source, target)
    page.reload(wait_until="domcontentloaded", timeout=60000)
    _thread(page, source, target, chat)
    return chat


def run(page: Page) -> tuple[str, str]:
    if urlsplit(page.url).hostname not in ("127.0.0.1", "localhost", "::1"):
        return "blocked", "W15 requires the isolated local training installation."
    added = []
    try:
        targets = _pins(page, added)
        _switch(page, "Harbour West")
        page.reload(wait_until="domcontentloaded", timeout=60000)
        _scope(page, "Harbour West")
        page.keyboard.press("ControlOrMeta+k")
        field = (
            page.get_by_placeholder(re.compile("Search", re.I))
            .filter(visible=True)
            .last
        )
        field.fill("Freight")
        expect(field).to_have_value("Freight")
        expect(page.get_by_text("Search everything", exact=True).first).to_be_visible()
        page.wait_for_timeout(850)
        expect(
            page.get_by_text("Board • Freight", exact=True).filter(visible=True)
        ).to_have_count(0)
        page.keyboard.press("Escape")

        first, second = BOOKS
        chats = {
            source: _open(page, source, target) for source, target in targets.items()
        }
        assert chats[first] != chats[second]
        # Exercise real browser history. No reconstructed deep links or reselecting a chat.
        _click(page, "link", "Home")
        assert _home_links(page) == targets, (
            "Personal workbook pins changed after reload"
        )
        page.go_back(wait_until="domcontentloaded", timeout=60000)
        _thread(page, second, targets[second], chats[second])
        page.go_back(wait_until="domcontentloaded", timeout=60000)
        page.get_by_role("group", name="Discover", exact=True).get_by_role("button", name="Browse", exact=True).click()
        expect(_role(page, "searchbox", "Search Discover")).to_be_visible(timeout=WAIT)
        page.go_back(wait_until="domcontentloaded", timeout=60000)
        _thread(page, first, targets[first], chats[first])
    finally:
        if added:
            _restore(page, added)
    if added:
        page.go_back(wait_until="domcontentloaded", timeout=60000)
        _thread(page, first, targets[first], chats[first])
    return "pass", (
        "Local Analyst profile. Harbour West → Every workspace → Default. Both Home pin destinations, "
        "connection chips and saved threads matched after reload and browser Back. "
        f"theLook 60 ({chats[first]}), Northwind 64,942.69 ({chats[second]})."
    )
