"""Signed private conversations. Run verify_identity_ui.py --channels --screenshots DIR."""
from urllib.parse import parse_qs, urljoin, urlsplit

from playwright.sync_api import expect

from year_one.identity import assign

EDITORS = ("Ana", "Sam", "Lee")
DIRECT = "Private forecast"
GROUP = "Secret launch"
UPDATE = "For launch"
FOLLOW_UP = "Check handling time"
REPLY = "Confirmed"


def button(scope, label):
    return scope.get_by_role("button", name=label, exact=True)


def directory(owner, names, expected):
    card = owner.get_by_test_id("access-people")
    button(card, "Import a CSV").click()
    form = owner.get_by_test_id("directory-import")
    csv = "email,name\n" + "\n".join(f"{n.lower()}@example.invalid,{n}" for n in names)
    form.get_by_label("The CSV").fill(csv)
    button(form, "Show what changes").click()
    expect(form.get_by_test_id("directory-plan")).to_contain_text(expected)
    button(form, "Apply").click()
    expect(form).to_be_hidden()
    expect(card).to_contain_text("Imported · " + expected)


def channels(page):
    page.goto(urljoin(page.url, "/coworker"))
    button(page.get_by_role("navigation", name="Coworker"), "Collab").click()
    inbox = pane(page)
    expect(button(inbox, "New message")).to_be_enabled(timeout=15000)
    expect(inbox.locator("iframe")).to_have_count(0)
    return inbox


def pane(page):
    return page.get_by_test_id("coworker-channels")


def thread(page):
    return pane(page).get_by_test_id("mission-thread")


def open_chat(page, names, capture):
    button(pane(page), "New message").click()
    picker = page.get_by_role("dialog", name="New message")
    expect(button(picker, "Open direct message")).to_be_disabled()
    expect(picker.get_by_role("checkbox")).to_have_count(2)
    for name in names:
        search = picker.get_by_label("Search people")
        search.fill(name.lower() + "@example.invalid")
        expect(picker.get_by_role("checkbox", name=name, exact=True)).to_be_visible()
        search.press("Enter")
        expect(button(picker, "Remove " + name)).to_be_visible()
    if len(names) > 1:
        picker.get_by_label("Group name (optional)").fill(GROUP)
        capture(page, "group-picker.png")
        button(picker, "Open group chat").click()
    else:
        button(picker, "Open direct message").click()
    expect(thread(page).get_by_label("Private message")).to_be_enabled(timeout=10000)
    return parse_qs(urlsplit(page.url).query)["missionChannel"][0]


def post(page, text, *, reply=False):
    field = thread(page).get_by_label("Private message")
    field.fill(text)
    button(thread(page), "Post reply" if reply else "Post message").click()
    expect(thread(page).get_by_test_id("channel-thread").filter(has_text=text)).to_be_visible()
    expect(field).to_have_value("")


def unavailable(page, reason):
    view = pane(page)
    expect(view.get_by_role("alert")).to_contain_text(reason, timeout=10000)
    expect(thread(page)).to_have_count(0)
    for text in (DIRECT, GROUP, UPDATE, FOLLOW_UP, REPLY, "review.txt"):
        expect(page.get_by_role("main")).not_to_contain_text(text)


def direct_messages(ana, sam, lee, capture):
    channels(ana)
    direct_id = open_chat(ana, ["Sam"], capture)
    expect(thread(ana)).not_to_contain_text("lee@example.invalid")
    with ana.expect_file_chooser() as chooser:
        button(thread(ana), "Attach file").click()
    content = b"hello"
    chooser.value.set_files({"name": "review.txt", "mimeType": "text/plain", "buffer": content})
    expect(button(thread(ana), "Remove attachment")).to_be_visible()
    post(ana, DIRECT)
    capture(ana, "direct-sent.png")

    inbox = channels(lee)
    button(inbox, "Private").click()
    # Coworker is available to every signed user, even with no human DMs.
    expect(inbox.get_by_role("button", name="Agent Coworker")).to_be_visible()
    expect(inbox).not_to_contain_text(DIRECT)
    expect(inbox).not_to_contain_text("Ana")
    expect(inbox).not_to_contain_text("Sam")
    lee.goto(ana.url)
    unavailable(lee, "This channel is unavailable")
    capture(lee, "direct-denied.png")

    inbox = channels(sam)
    row = inbox.get_by_role("button").filter(has_text=DIRECT)
    expect(row).to_contain_text("Ana")
    expect(row).to_contain_text("Unread")
    capture(sam, "direct-unread.png")
    # Composing from the other side must reuse the same conversation.
    reopened_id = open_chat(sam, ["Ana"], capture)
    assert reopened_id == direct_id, "Starting from Sam created a duplicate DM"
    root = thread(sam).get_by_test_id("channel-thread").filter(has_text=DIRECT)
    with sam.expect_download() as download:
        button(root, "Download review.txt").click()
    assert download.value.suggested_filename == "review.txt"
    assert download.value.path().read_bytes() == content
    button(root, "Add reaction").click()
    button(sam, "👍").click()
    expect(button(root, "👍 1")).to_have_attribute("aria-pressed", "true")
    button(root, "Reply").click()
    post(sam, REPLY, reply=True)
    expect(root).to_contain_text(REPLY)
    ana.bring_to_front()
    expect(thread(ana)).to_contain_text(REPLY, timeout=25000)
    expect(button(thread(ana), "👍 1")).to_have_attribute("aria-pressed", "false")
    capture(ana, "direct-reply.png")
    button(ana, "View Threads").click()
    item = ana.get_by_role("article").filter(has_text=DIRECT)
    expect(item).to_contain_text(REPLY)
    capture(ana, "direct-threads.png")
    button(item, "Open thread · 1").click()
    expect(thread(ana)).to_contain_text(REPLY)
    print("Verified DM privacy, reuse, attachment, reaction and incoming reply", flush=True)


def group_messages(ana, sam, lee, capture):
    button(pane(ana), "All channels").click()
    open_chat(ana, ["Sam", "Lee"], capture)
    expect(thread(ana)).to_contain_text("No messages yet.")
    post(ana, UPDATE)
    for page in (lee, sam):
        button(pane(page), "All channels").click()
        row = pane(page).get_by_role("button").filter(has_text=GROUP)
        expect(row).to_contain_text(UPDATE)
        expect(row).to_contain_text("Unread")
        if page == lee:
            expect(pane(page)).not_to_contain_text(REPLY)
            capture(page, "group-inbox.png")
        row.click()
        expect(thread(page)).to_contain_text(UPDATE)
        expect(thread(page)).not_to_contain_text(DIRECT)
    draft = thread(sam).get_by_label("Private message")
    draft.fill("Checking the packing list")
    post(lee, FOLLOW_UP)
    sam.bring_to_front()
    expect(thread(sam)).to_contain_text(FOLLOW_UP, timeout=25000)
    expect(draft).to_have_value("Checking the packing list")
    draft.fill("")
    capture(sam, "group.png")
    print("Verified three-person group and incoming message", flush=True)


def revoke(owner, ana, sam, lee, capture):
    directory(owner, EDITORS[:2], "1 person deactivated")
    capture(owner, "deactivated.png")
    # Leave Sam in the existing room to exercise authorization on refresh.
    sam.bring_to_front()
    expect(pane(sam).get_by_role("alert")).to_contain_text("Private conversation unavailable", timeout=25000)
    expect(thread(sam)).to_have_count(0)
    expect(pane(sam)).not_to_contain_text(FOLLOW_UP)
    expect(pane(sam)).not_to_contain_text(GROUP)
    capture(sam, "group-open-revoked.png")
    lee.reload()
    unavailable(lee, "Sign in as an active coworker")
    capture(lee, "group-revoked.png")
    ana.reload()
    unavailable(ana, "This channel is unavailable")
    button(pane(ana), "All channels").click()
    row = pane(ana).get_by_role("button").filter(has_text=REPLY)
    expect(row).to_have_count(1)
    expect(pane(ana)).not_to_contain_text(GROUP)
    button(pane(ana), "New message").click()
    picker = ana.get_by_role("dialog", name="New message")
    expect(picker.get_by_role("checkbox")).to_have_count(1)
    expect(picker.get_by_role("checkbox", name="Sam")).to_be_visible()
    capture(ana, "picker-after-revocation.png")
    button(picker, "Cancel").click()
    row.click()
    expect(thread(ana)).to_contain_text(DIRECT)
    expect(thread(ana)).to_contain_text(REPLY)
    print("Verified group revocation and surviving DM", flush=True)

    # The sidebar reconciles independently. Check the room again once its
    # entry has disappeared, without navigating Sam away from the denial.
    sam.bring_to_front()
    expect(button(sam, "Switch to " + GROUP)).to_have_count(0, timeout=22000)
    capture(sam, "group-after-refresh.png")
    expect(pane(sam)).not_to_contain_text(GROUP)


def exercise(browser, check, capture):
    owner = check(browser, "owner")
    pages = {"owner": owner}
    try:
        directory(owner, EDITORS, "3 people added")
        for name in EDITORS:
            assign(owner, name, "Editor")
        capture(owner, "directory.png")
        for name in EDITORS:
            page = pages[name] = check(browser, name.lower())
            expect(page.get_by_test_id("fig-you")).to_contain_text("Editor")
        ana, sam, lee = (pages[name] for name in EDITORS)
        direct_messages(ana, sam, lee, capture)
        group_messages(ana, sam, lee, capture)
        revoke(owner, ana, sam, lee, capture)
    except Exception:
        for name, page in pages.items():
            capture(page, f"failure-{name}.png")
        raise
