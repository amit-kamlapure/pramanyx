"""Signed, disposable profile publication, assignment and transfer drills."""

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import urljoin

from playwright.sync_api import expect

from .administration import _required, _review, _role, _tab
from .identity import ARRIVAL, assign, onboard, slug


EVIDENCE = {
    "handover-review": "Departing editor and work in scope",
    "handover-record": "Suspension and transferred responsibilities after reload",
    "handover-sheet": "New owner can manage sharing",
    "handover-inbox": "Pending approval in successor Inbox",
    "handover-denied": "Former editor refused on a saved link",
    "before-restore": "Profile before rollback",
    "model-restore": "Restored local model binding",
    "policy-restore": "Restored effective MCP policy",
    "profile-restore": "Previous layout republished",
    "revoked": "Viewer permissions after grant withdrawal",
    "intern-editor": "Temporary editor privilege",
    "intern-search": "Restricted keyboard search",
    "intern-embed": "Embed requires its own key",
    "intern-withheld": "Sheet request addressed to the maker",
    "sheet-refused": "Saved sheet link refused without CSV export",
    "request-owner": "Maker received the access request",
    "company": "Saved organization defaults",
    ARRIVAL: "Viewer arrival",
    "invites": "Used invitations",
    "old-preference": "Saved preference",
    "directory": "Draft and published assignments",
    "fallback": "Organization fallback",
    "direct": "Direct assignment",
    "junior-search": "Restricted search",
    "active-sql": "Open editor before transfer",
    "stale-edit": "Concurrent edit",
    "reloaded": "Latest assignment",
    "transfer-out": "Junior after promotion",
    "transfer-in": "Analyst after transfer",
    "analyst-search": "Restricted search after transfer",
}


CHECKS = {
    28: ("handover-review", "handover-record", "handover-sheet", "handover-inbox", "handover-denied"),
    47: ("before-restore", "profile-restore", "model-restore", "policy-restore"),
    16: (
        "intern-editor", "revoked", "intern-search", "intern-embed",
        "sheet-refused", "intern-withheld", "request-owner",
    ),
    49: ("intern-editor", "revoked", "intern-search", "invites"),
    1: ("company", ARRIVAL, "invites"),
    6: ("directory", "direct", "junior-search"),
    17: ("old-preference", "fallback", "direct"),
    27: (
        "active-sql",
        "stale-edit",
        "reloaded",
        "transfer-out",
        "transfer-in",
        "analyst-search",
    ),
}


def verify_receipt(folder):
    result = json.loads((folder / "receipt.json").read_text())
    if result.get("drill") != "profile-lifecycle" or not result.get("finished"):
        raise ValueError("Incomplete profile lifecycle")
    images = result["images"]
    if set(images) != EVIDENCE.keys():
        raise ValueError("Incomplete profile screenshots")
    for key, expected in images.items():
        path = folder / (key + ".png")
        if (
            path.is_symlink()
            or hashlib.sha256(path.read_bytes()).hexdigest() != expected
        ):
            raise ValueError("Missing or changed profile screenshot " + key)
    return result


def signed_run(args):
    folder = args.out.resolve() / "lifecycle"
    root = Path(__file__).resolve().parents[2]
    command = [
        sys.executable,
        "scripts/verify_identity_ui.py",
        "--profile-lifecycle",
        "--screenshots",
        str(folder),
    ]
    if args.chromium:
        command += ["--chromium", str(Path(args.chromium).resolve())]
    if not args.headless:
        command.append("--headed")
    subprocess.run(command, cwd=root, check=True)
    return verify_receipt(folder)


def receipt(folder):
    """Write only after the last browser assertion succeeds."""
    images = {
        key: hashlib.sha256((folder / (key + ".png")).read_bytes()).hexdigest()
        for key in EVIDENCE
    }
    report = dict(
        drill="profile-lifecycle",
        finished=datetime.now(timezone.utc).isoformat(),
        images=images,
    )
    (folder / "receipt.json").write_text(json.dumps(report, indent=2) + "\n")


def create(page, name, starter=None, description=None):
    _role(page, "New profile").click()
    dialog = page.get_by_role("dialog")
    picker = _role(dialog, "Start with", "combobox")
    expect(picker).to_have_text("Blank profile")
    if starter:
        picker.click()
        _role(page, starter, "option").click()
    if description:
        dialog.get_by_role("textbox").fill(description)
    _role(dialog, "Draft from description" if description else "Continue").click()
    _required(page)
    _role(page, "Profile name", "textbox").fill(name)
    _tab(page, "Assignment")


def recipient(page, name):
    users = _role(page, "Users", "combobox")
    email = slug(name) + "@example.invalid"
    users.fill(email)
    expect(users).to_have_attribute("aria-busy", "false")
    users.press("Enter")
    expect(page.get_by_test_id("people-chip")).to_have_count(1)
    expect(page.get_by_test_id("people-chip")).to_contain_text(email)


def publish(page):
    dialog = _review(page)
    _role(dialog, "Publish").click()
    expect(_role(page, "New profile")).to_be_visible(timeout=15000)


def edit(page, name):
    page.get_by_role("button", name=re.compile("^" + re.escape(name) + r"\s")).click()
    expect(_role(page, "Profile name", "textbox")).to_have_value(name)
    _required(page)


def verify(page, name, sql):
    page.bring_to_front()
    expect(page.get_by_text(name, exact=True).first).to_be_visible(timeout=38000)
    expect(_role(page, "Save my shortcuts")).to_be_visible()
    for link in ("Home", "Inbox"):
        expect(
            page.get_by_role("link", name=re.compile(f"^{link}(,|$)"))
        ).to_be_visible()
    expect(_role(page, "SQL Editor", "link")).to_have_count(int(sql))
    expect(_role(page, "Navigation profile", "combobox")).to_have_count(0)


def denied(page, capture, name):
    for target in ("query", "builder"):
        page.goto(urljoin(page.url, "/?tab=" + target), wait_until="domcontentloaded")
        expect(page).to_have_url(re.compile(r"[?&]tab=home(?:&|$)"), timeout=15000)
        expect(_role(page, "Needs you", "region")).to_be_visible(timeout=15000)
        expect(_role(page, "SQL Editor", "heading")).to_have_count(0)
    page.keyboard.press("Control+k")
    search = page.get_by_role("textbox", name=re.compile("^Search"))
    terms = ["SQL Editor", "query builder"]
    if name == "intern":
        terms.extend(["saved queries", "SQL", "builder"])
    for term in terms:
        search.fill(term)
        expect(
            page.get_by_text("No results in this profile.", exact=True)
        ).to_be_visible()
        search.press("Enter")
        expect(search).to_be_focused()
    capture(page, name + "-search.png")
    page.keyboard.press("Escape")
    _role(page, "Settings", "link").click()
    _tab(page, "Profiles")


def exercise(browser, check, capture):
    people = {}

    def login(name):
        page = check(browser, slug(name))
        people[name] = page
        return page

    try:
        owner = login("Owner")
        onboard(owner, login, capture)
        restores(owner, capture)
        access_change(owner, people["Intern"], people["Manager"], capture)
        handover(owner, people["Manager"], capture)
        people["Manager"].context.close()
        assign(owner, "Junior")
        for name in ("Analyst", "Profile admin"):
            assign(owner, name)
        junior = login("Junior")
        _tab(junior, "Profiles")
        picker = _role(junior, "Navigation profile", "combobox")
        picker.click()
        _role(junior, "AI operations", "option").click()
        expect(picker).to_have_text("AI operations")
        junior.reload()
        expect(picker).to_have_text("AI operations", timeout=15000)
        expect(_role(junior, "SQL Editor", "link")).to_be_visible()
        capture(junior, "old-preference.png")
        admin = login("Profile admin")
        _tab(admin, "Profiles")
        create(admin, "Private draft")
        recipient(admin, "Junior")
        _role(admin, "Save draft").click()
        expect(admin.get_by_text("Saved draft", exact=True)).to_be_visible()
        _role(admin, "Profiles").click()
        create(admin, "Retail editors", starter="Analyst")
        _role(admin, "Editor", "checkbox").click()
        publish(admin)
        edit(admin, "Retail editors")
        _role(admin, "Tools").click()
        _role(admin, "Duplicate without assignments", "menuitem").press("Enter")
        expect(_role(admin, "Profile name", "textbox")).to_have_value(
            "Retail editors copy"
        )
        _tab(admin, "Assignment")
        expect(admin.get_by_test_id("people-chip")).to_have_count(0)
        expect(admin.get_by_role("checkbox", checked=True)).to_have_count(0)
        _role(admin, "Profiles").click()
        create(admin, "General sales", starter="Business")
        _role(admin, "Default for the organization", "checkbox").click()
        publish(admin)
        expect(admin.get_by_text("Private draft", exact=True)).to_be_visible()
        capture(admin, "directory.png")
        verify(junior, "Retail editors", True)
        analyst = login("Analyst")
        _tab(analyst, "Profiles")
        verify(analyst, "Retail editors", True)
        intern = people["Intern"]
        _tab(intern, "Profiles")
        verify(intern, "General sales", False)
        capture(intern, "fallback.png")
        print("Organization fallback and editor group verified", flush=True)
        admin.bring_to_front()
        create(
            admin,
            "Regional sales",
            description="Regional sales. Start on dashboards. Track returns and revenue. Without SQL.",
        )
        recipient(admin, "Junior")
        publish(admin)
        verify(junior, "Regional sales", False)
        capture(junior, "direct.png")
        denied(junior, capture, "junior")
        verify(junior, "Regional sales", False)
        verify(analyst, "Retail editors", True)
        verify(intern, "General sales", False)
        print("Direct assignment and draft isolation verified", flush=True)
        # Keep an editor open during the transfer, so navigation must also
        # withdraw a tool someone is already using.
        analyst.bring_to_front()
        _role(analyst, "SQL Editor", "link").click()
        expect(analyst).to_have_url(re.compile(r"[?&]tab=query(?:&|$)"))
        expect(_role(analyst, "SQL Editor", "heading")).to_be_visible(timeout=15000)
        capture(analyst, "active-sql.png")
        second = owner
        second.bring_to_front()
        _tab(second, "Profiles")
        edit(second, "Regional sales")
        _role(second, "Profile name", "textbox").fill("Stale revision")
        admin.bring_to_front()
        edit(admin, "Regional sales")
        _tab(admin, "Assignment")
        _role(admin, "Users", "combobox").press("Backspace")
        expect(admin.get_by_test_id("people-chip")).to_have_count(0)
        recipient(admin, "Analyst")
        publish(admin)
        second.bring_to_front()
        _role(second, "Save draft").click()
        expect(
            second.get_by_role("alert").filter(has_text="Another editor changed")
        ).to_be_visible()
        expect(_role(second, "Save draft")).to_be_disabled()
        expect(_role(second, "Review & publish")).to_be_disabled()
        capture(second, "stale-edit.png")
        _role(second, "Reload latest").click()
        _role(second.get_by_role("alertdialog"), "Cancel").click()
        expect(_role(second, "Profile name", "textbox")).to_have_value("Stale revision")
        _role(second, "Reload latest").click()
        _role(second.get_by_role("alertdialog"), "Discard and reload").click()
        expect(_role(second, "Profile name", "textbox")).to_have_value("Regional sales")
        expect(second.get_by_text("Version 2", exact=True)).to_be_visible()
        _tab(second, "Assignment")
        expect(second.get_by_test_id("people-chip")).to_have_count(1)
        expect(second.get_by_test_id("people-chip")).to_contain_text(
            "analyst@example.invalid"
        )
        capture(second, "reloaded.png")
        verify(junior, "Retail editors", True)
        capture(junior, "transfer-out.png")
        analyst.bring_to_front()
        expect(analyst).to_have_url(re.compile(r"[?&]tab=home(?:&|$)"), timeout=38000)
        expect(_role(analyst, "SQL Editor", "link")).to_have_count(0)
        _role(analyst, "Settings", "link").click()
        _tab(analyst, "Profiles")
        verify(analyst, "Regional sales", False)
        capture(analyst, "transfer-in.png")
        denied(analyst, capture, "analyst")
        verify(analyst, "Regional sales", False)
        verify(intern, "General sales", False)
        print("Transfer, stale write rejection and live sessions verified", flush=True)
    except Exception:
        for name, page in people.items():
            if not page.is_closed():
                capture(page, slug(name) + "-mismatch.png")
        raise


def access_change(owner, intern, maker, capture):
    """Withdraw a sheet share and a temporary Editor grant on the signed intern."""
    assign(owner, "Intern", "Editor")
    email = "intern@example.invalid"
    grant = owner.get_by_text(email, exact=True).locator("..").filter(
        has=_role(owner, "Revoke"), has_text="Editor"
    )
    expect(grant).to_have_count(1)
    intern.reload()
    expect(intern.get_by_test_id("fig-you")).to_contain_text("Editor", timeout=15000)
    _role(intern, "SQL Editor", "link").click()
    expect(_role(intern, "SQL Editor", "heading")).to_be_visible(timeout=15000)
    capture(intern, "intern-editor.png")
    _role(maker, "Spreadsheets", "link").click()
    maker.get_by_role("button", name=re.compile("^Blank")).click(timeout=20000)
    name = "Quarterly margins"
    _role(maker, "Name of the sheet", "textbox").fill(name)
    _role(maker, "Column 1", "textbox").fill("Restricted margin")
    _role(maker, "Create sheet").click()
    _role(maker, "Share · Workspace").click(timeout=15000)
    _role(intern, "Spreadsheets", "link").click()
    intern.get_by_text(name, exact=True).click(timeout=15000)
    expect(_role(intern, "CSV")).to_be_enabled()
    expect(intern.get_by_text("Restricted margin", exact=True).first).to_be_visible()
    expect(intern).to_have_url(re.compile(r"[?&]sheet=[^&]+"))
    sheet_link = intern.url
    dialog = maker.get_by_role("dialog")
    _role(dialog, "Only people chosen", "radio").click()
    dialog.get_by_label("Add a person or a group").fill("owner@example.invalid")
    _role(dialog, "Add").click()
    _role(dialog, "Save").click()
    expect(dialog).to_contain_text("Shared with the people and groups chosen")
    _role(dialog, "Done").click()
    # The list has no CSV action even for readers. Reopen the original export
    # surface and require an explicit refusal before checking the missing tools.
    intern.goto(sheet_link, wait_until="domcontentloaded")
    expect(intern.get_by_text(re.compile("Quarterly margins.*was not shared with you"))).to_be_visible(timeout=15000)
    expect(_role(intern, "CSV")).to_have_count(0)
    expect(_role(intern, "Copy")).to_have_count(0)
    expect(intern.get_by_text("Restricted margin", exact=True)).to_have_count(0)
    capture(intern, "sheet-refused.png")
    _role(intern, "Back to Spreadsheets").click()
    row = intern.get_by_role("row").filter(has_text=name)
    expect(row).to_contain_text("Not shared with you", timeout=15000)
    expect(_role(intern, "CSV")).to_have_count(0)
    expect(intern.get_by_text("Restricted margin", exact=True)).to_have_count(0)
    _role(row, "Ask for access").click()
    _role(row, "Why you need it", "textbox").fill("Reconcile the regional margin")
    _role(row, "Send").click()
    expect(row).to_contain_text("manager@example.invalid")
    capture(intern, "intern-withheld.png")
    maker.get_by_role("link", name=re.compile("^Inbox")).click()
    request = maker.get_by_text(re.compile("intern@example.invalid asks to open.*Quarterly margins"))
    expect(request.first).to_be_visible(timeout=15000)
    expect(request.first).to_contain_text("Reconcile the regional margin")
    capture(maker, "request-owner.png")
    _role(maker, "Settings", "link").click()
    _role(grant, "Revoke").click()
    expect(grant).to_have_count(0)
    intern.reload()
    expect(_role(intern, "Needs you", "region")).to_be_visible(timeout=15000)
    denied(intern, capture, "intern")
    _tab(intern, "Access")
    expect(intern.get_by_test_id("fig-you")).to_contain_text("Viewer")
    expect(intern.get_by_test_id("fig-you")).not_to_contain_text("Editor")
    intern.get_by_test_id("your-permissions").click()
    permissions = intern.get_by_test_id("your-permissions").locator("+ div")
    expect(permissions).to_contain_text("resource.read")
    expect(permissions).not_to_contain_text("resource.export")
    expect(permissions).not_to_contain_text("analysis.run")
    capture(intern, "revoked.png")
    access = intern.url
    embed = intern
    try:
        embed.goto(urljoin(intern.url, "/embed/agent/analyst"), wait_until="domcontentloaded")
        expect(embed.get_by_label("Agent key")).to_be_visible(timeout=20000)
        expect(_role(embed, "Use this key")).to_be_disabled()
        expect(_role(embed, "Question", "textbox")).to_have_count(0)
        expect(embed.get_by_role("table")).to_have_count(0)
        capture(embed, "intern-embed.png")
    finally:
        intern.goto(access, wait_until="domcontentloaded")
        expect(intern.get_by_test_id("fig-you")).to_contain_text("Viewer", timeout=15000)
    print("Grant withdrawal and owned request verified", flush=True)


def restores(owner, capture):
    """Each change has two controls in the other scopes and a fresh grants read."""
    title = "Incident responders"
    first, second = "llama3.2:1b", "llama3.2:3b"
    _tab(owner, "Profiles")
    create(owner, title, starter="Analyst")
    recipient(owner, "Owner")
    publish(owner)
    expect(_role(owner, "SQL Editor", "link")).to_be_visible(timeout=15000)
    edit(owner, title)
    _role(owner, "Options for SQL Editor").click()
    _role(owner, "Remove tool", "menuitem").click()
    publish(owner)
    expect(_role(owner, "SQL Editor", "link")).to_have_count(0, timeout=15000)
    model = owner.locator("#llm-model-coder")
    policy = owner.get_by_test_id("agent-policy-effective")

    def bind(value):
        _tab(owner, "Models")
        expect(_role(owner, "Provider", "combobox")).to_have_text("Ollama (local)", timeout=15000)
        model.fill(value)
        _role(owner.get_by_test_id("models-panel"), "Save").click()
        expect(owner.get_by_text("✓ Saved", exact=True)).to_be_visible(timeout=15000)

    def limit(level):
        _tab(owner, "Organization")
        expect(policy).to_be_visible(timeout=15000)
        owner.get_by_role("radio", name=re.compile("^" + level + " ")).click()
        _role(owner, "Save agent policy").click()
        expect(policy).to_contain_text(level.lower() + " · set by")

    def check_scopes(version, binding, level, evidence):
        owner.reload(wait_until="domcontentloaded")
        _tab(owner, "Access")
        expect(owner.get_by_test_id("fig-you")).to_contain_text("Owner")
        owner.get_by_test_id("your-permissions").click()
        grants = owner.get_by_test_id("your-permissions").locator("+ div")
        expect(grants).to_contain_text("admin.manage_roles")
        expect(grants).to_contain_text("resource.export")
        _tab(owner, "Models")
        expect(model).to_have_value(binding, timeout=15000)
        if evidence == "model-restore":
            model.scroll_into_view_if_needed()
            capture(owner, evidence + ".png")
        _tab(owner, "Organization")
        expect(policy).to_contain_text(level + " · set by", timeout=15000)
        if evidence == "policy-restore":
            policy.scroll_into_view_if_needed()
            capture(owner, evidence + ".png")
        _tab(owner, "Profiles")
        edit(owner, title)
        expect(owner.get_by_text(f"Version {version}", exact=True)).to_be_visible()
        expect(_role(owner, "SQL Editor", "link")).to_have_count(int(version == 3))
        _role(owner, "History").click()
        if version == 3:
            expect(owner.get_by_text(re.compile("^Rolled back ·"))).to_be_visible()
        if evidence in ("before-restore", "profile-restore"):
            capture(owner, evidence + ".png")

    bind(first)
    limit("Read")
    bind(second)
    limit("Run")
    check_scopes(2, second, "run", "before-restore")
    _role(owner, "Roll back to v1").click()
    _role(owner.get_by_role("dialog"), "Roll back to v1").click()
    expect(_role(owner, "New profile")).to_be_visible()
    check_scopes(3, second, "run", "profile-restore")
    bind(first)
    check_scopes(3, first, "run", "model-restore")
    limit("Read")
    check_scopes(3, first, "read", "policy-restore")
    _tab(owner, "Access")
    print("Profile, local model binding, policy and grants verified", flush=True)


def handover(owner, maker, capture):
    """The manager's sheet and the intern's real pending request come from W16."""
    email = "manager@example.invalid"
    _tab(maker, "Access")
    _role(maker, "Work ownership").click()
    maker.get_by_text("Schedule a review of Quarterly margins", exact=True).click()
    maker.get_by_label("Review question").fill("Which regional margins changed this week?")
    _role(maker, "Save disabled automation").click()

    def inventory(page):
        current = _role(page, "Current responsibilities", "region")
        for line in (
            "Workbook · Quarterly margins",
            "Automation · Weekly review · Quarterly margins · Disabled",
            "Access approval · Quarterly margins · intern@example.invalid · Pending",
        ):
            expect(current).to_contain_text(line, timeout=15000)

    inventory(maker)
    _role(maker.get_by_role("dialog"), "Done").click()
    _role(maker, "Spreadsheets", "link").click()
    maker.get_by_text("Quarterly margins", exact=True).click()
    expect(_role(maker, "CSV")).to_be_enabled()
    expect(maker).to_have_url(re.compile(r"[?&]sheet=[^&]+"))
    link = maker.url
    _role(owner, "Work ownership").click()
    dialog = owner.get_by_role("dialog")
    dialog.get_by_label("Review work for").select_option(email)
    inventory(owner)
    action = _role(dialog, "Transfer to me and disable")
    expect(action).to_be_disabled()
    capture(owner, "handover-review.png")
    dialog.get_by_role("checkbox").check()
    action.click()
    history = dialog.get_by_text("Disabled manager@example.invalid · transferred to owner@example.invalid", exact=True)
    expect(history).to_be_visible(timeout=15000)
    owner.reload(wait_until="domcontentloaded")
    _role(owner, "Work ownership").click(timeout=20000)
    inventory(owner)
    history.click()
    capture(owner, "handover-record.png")
    _role(dialog, "Done").click()
    maker.goto(link, wait_until="domcontentloaded")
    expect(_role(maker, "Sign in")).to_be_visible(timeout=20000)
    expect(_role(maker, "CSV")).to_have_count(0)
    expect(_role(maker, "SQL Editor", "link")).to_have_count(0)
    expect(maker.get_by_text("Restricted margin", exact=True)).to_have_count(0)
    capture(maker, "handover-denied.png")
    owner.goto(link, wait_until="domcontentloaded")
    owner.get_by_role("button", name=re.compile("^Share ·")).click(timeout=20000)
    expect(_role(dialog, "Only people chosen", "radio")).to_be_checked()
    expect(dialog.get_by_label("Add a person or a group")).to_be_enabled()
    capture(owner, "handover-sheet.png")
    _role(dialog, "Done").click()
    owner.get_by_role("link", name=re.compile("^Inbox")).click()
    request = owner.get_by_text(re.compile("intern@example.invalid asks to open.*Quarterly margins"))
    expect(request.first).to_contain_text("Reconcile the regional margin", timeout=15000)
    request.first.click()
    expect(owner.get_by_text("Asked by", exact=True).first).to_be_visible()
    capture(owner, "handover-inbox.png")
    _role(owner, "Settings", "link").click()
    _tab(owner, "Access")
    print("Work and pending access approval transferred, former session denied", flush=True)
