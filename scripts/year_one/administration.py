"""Retained training checks. All signed writes run separately in lifecycle.py."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from playwright.sync_api import Page, TimeoutError as PlaywrightTimeout, expect

_INTERN = "sales.intern@example.invalid"
_ANALYST = "staff006@example.invalid"
_OWNER = "staff007@example.invalid"


class _Missing(Exception):
    """A known missing prerequisite in an otherwise working demo."""


def _role(page, name, role="button"):
    return page.get_by_role(role, name=name, exact=True)


def _tab(page, name):
    _role(page, name, "tab").click(timeout=30000)


def _settings(page, name):
    _role(page, "Settings", "link").click(timeout=30000)
    _tab(page, name)


def _profiles(page):
    _settings(page, "Profiles")
    controls = _role(page, "Manage", "tab").or_(_role(page, "Save my pins"))
    expect(controls.first).to_be_visible(timeout=30000)
    if not _role(page, "Manage", "tab").count():
        raise _Missing("Profile administration requires a profile administrator.")
    expect(_role(page, "New profile")).to_be_visible(timeout=30000)


def _sales(page):
    _profiles(page)
    search = _role(page, "Search profiles", "textbox")
    search.fill(_INTERN)
    row = page.get_by_role("button", name=re.compile("^Harbour sales "))
    if page.get_by_text("No matching profiles", exact=True).is_visible():
        raise _Missing("The year-one Harbour sales assignment is missing.")
    expect(row).to_contain_text("7 tools")
    row.press("Enter")
    expect(_role(page, "Profile name", "textbox")).to_have_value("Harbour sales")
    expect(_role(page, "Start page", "combobox")).to_have_text("Apps")
    expect(page.get_by_text("Version 4", exact=True)).to_be_visible()
    _required(page)


def _required(page):
    for name in ("Home", "Inbox"):
        control = _role(page, name, "checkbox")
        expect(control).to_be_checked()
        expect(control).to_be_disabled()


def _preview(page, words, result=None):
    preview = _role(page, "Live preview", "complementary")
    search = _role(preview, "Preview navigation search", "textbox")
    search.fill(words)
    status = preview.get_by_role("status")
    if result:
        expect(status.get_by_text(result, exact=True)).to_be_visible()
    else:
        expect(status).to_have_text("No visible shortcuts")
    search.clear()


def _duplicate(page):
    _role(page, "Tools").click()
    _role(page, "Duplicate without assignments", "menuitem").press("Enter")
    expect(_role(page, "Profile name", "textbox")).to_have_value("Harbour sales copy")
    _tab(page, "Assignment")
    expect(page.get_by_test_id("people-chip")).to_have_count(0)
    expect(page.get_by_role("checkbox", checked=True)).to_have_count(0)


def _review(page):
    # This opens the impact preview only. Never click its Publish action.
    _role(page, "Review & publish").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("Known people in scope", timeout=30000)
    return dialog


def _access(page):
    _settings(page, "Access")
    people = _role(page, "People", "region")
    expect(people).to_be_visible(timeout=30000)
    if people.get_by_text(
        re.compile("visible to role administrators|No one is in")
    ).is_visible():
        raise _Missing(
            "Requires the imported Harbour directory and role administration."
        )
    expect(people).to_contain_text("248 people", timeout=30000)
    expect(people.get_by_text(re.compile(r"^Harbour \d{3}$"))).to_have_count(248)
    return people


def _members(page, team):
    groups = _role(page, "Groups", "region")
    row = groups.get_by_text(team, exact=True).locator("../..")
    expect(row).to_contain_text(re.compile(r"\d+ members"))
    total = int(re.search(r"(\d+) members", row.inner_text()).group(1))
    _role(row, "Open").click()
    names = groups.get_by_role("button", name=re.compile("^Remove user:"))
    expect(names).to_have_count(total, timeout=25000)
    members = set(re.findall(r"user:([\w.]+@example\.invalid)", groups.inner_text()))
    assert len(members) == total, (
        f"{team} shows {total} members but {len(members)} unique emails"
    )
    _role(groups, "Close").click()
    return members


def _organization(page):
    _settings(page, "Organization")
    for attempt in range(2):
        if attempt:
            page.reload(wait_until="domcontentloaded", timeout=30000)
        expect(_role(page, "Company name", "textbox")).to_have_value(
            "Harbour Retail", timeout=30000
        )
        expect(_role(page, "All workspaces")).to_have_attribute("aria-pressed", "true")
        for key, value in [("HQ location", "Mumbai"), ("Industry", "Retail")]:
            expect(_role(page, key, "textbox")).to_have_value(value)
        for key, value in [
            ("Reporting currency", "USD"),
            ("Timezone", "Asia/Kolkata"),
            ("Fiscal year starts", "April"),
            ("Date format", "YYYY-MM-DD"),
        ]:
            expect(_role(page, key, "combobox")).to_have_text(value)
    return "Harbour Retail retained USD, Mumbai, Kolkata time, ISO dates and April start. No invitations or onboarding session."


def _layouts(page):
    _sales(page)
    _preview(page, "Apps", "Apps")
    _preview(page, "SQL")
    _duplicate(page)
    expect(_review(page)).to_contain_text("No audience assigned")
    _role(page, "Cancel").click()
    _role(page, "Profiles").click()
    for starter, prompt in [
        (None, ""),
        ("Business", ""),
        (
            None,
            "Regional sales. Start on dashboards. Track returns and revenue. Without SQL.",
        ),
    ]:
        _role(page, "New profile").click()
        dialog = page.get_by_role("dialog")
        picker = _role(dialog, "Start with", "combobox")
        expect(picker).to_have_text("Blank profile")
        if starter:
            picker.click()
            _role(page, starter, "option").click()
        if prompt:
            dialog.get_by_role("textbox").fill(prompt)
        _role(dialog, "Draft from description" if prompt else "Continue").click()
        _required(page)
        _preview(page, "SQL Editor")
        if starter:
            expect(_role(page, "Profile name", "textbox")).to_have_value(
                "Business copy"
            )
            _preview(page, "Apps", "Apps")
        elif prompt:
            expect(_role(page, "Start page", "combobox")).to_have_text("Apps")
            _tab(page, "Home")
            expect(_role(page, "Focus metrics", "textbox")).to_have_value(
                "returns\nrevenue"
            )
            expect(_role(page, "Needs you", "checkbox")).to_be_disabled()
        else:
            expect(
                page.get_by_role("checkbox", checked=True)
            ).to_have_count(2)
        if not prompt:
            _role(page, "Profiles").click()
    return "Blank, starter, copy and described layouts kept Home/Inbox. Copy lost its audience. No saves, publication or recipient login."


def _restricted(page, origin):
    # The shared Analyst may use SQL. Check SQL in Business preview, and real
    # blocked destinations in Analyst without changing anyone's saved profile.
    _profiles(page)
    page.get_by_role("button", name=re.compile("^Business Editable pins")).click()
    _preview(page, "Apps", "Apps")
    for term in ("SQL Editor", "query builder", "builder", "saved queries"):
        _preview(page, term)
    if _role(page, "Spend", "link").count():
        raise _Missing("Use an assigned Analyst profile to verify restricted destinations.")
    for tab in ("spend", "activity"):
        page.goto(f"{origin}/?tab={tab}", wait_until="domcontentloaded", timeout=30000)
        expect(_role(page, "Needs you", "region")).to_be_visible(timeout=30000)
        expect(page).to_have_url(re.compile(r"[?&]tab=home(?:&|$)"))
        expect(
            page.get_by_role("link", name=re.compile("^(Spend|Security & Audit)$"))
        ).to_have_count(0)
    page.keyboard.press("Control+k")
    box = _role(page, "Search, or ask anything", "textbox")
    expect(box).to_be_focused()
    box.fill("SQL Editor")
    expect(
        page.get_by_role("button", name=re.compile("^SQL Editor Analytics"))
    ).to_be_visible()
    for term in ("Spend", "Security & Audit", "activity"):
        box.fill(term)
        expect(
            page.get_by_text("No results in this profile.", exact=True)
        ).to_be_visible()
        box.press("Enter")
        expect(box).to_be_focused()
        expect(page).to_have_url(re.compile(r"[?&]tab=home(?:&|$)"))
    return "Business preview hid SQL aliases. Analyst blocked Spend and Activity links and keyboard search. No grant, embed, export or request-owner proof."


def _teams(page):
    _access(page)
    finance = _members(page, "Finance")
    sales = _members(page, "Sales")
    assert _ANALYST in finance - sales and "staff009@example.invalid" in sales - finance
    _sales(page)
    _duplicate(page)
    _role(page, "Finance", "checkbox").click()
    users = _role(page, "Users", "combobox")
    users.fill("staff006")
    expect(page.get_by_role("option", name=re.compile("Harbour 006"))).to_be_visible()
    # Replacing a search and pressing Enter must not assign the previous result.
    users.fill("staff009")
    users.press("Enter")
    expect(_role(page, f"Remove {_ANALYST}")).to_have_count(0)
    if users.input_value():
        expect(
            page.get_by_role("option", name=re.compile("Harbour 009"))
        ).to_be_visible()
        users.press("Enter")
    expect(_role(page, "Remove staff009@example.invalid")).to_be_visible()
    users.fill("staff006")
    expect(page.get_by_role("option", name=re.compile("Harbour 006"))).to_be_visible()
    users.press("Enter")
    dialog = _review(page)
    expect(dialog.get_by_text(str(len(finance) + 1), exact=True)).to_be_visible()
    expect(dialog).to_contain_text("Finance")
    _role(dialog, "Cancel").click()
    _role(page, "Default for the organization", "checkbox").click()
    expect(_review(page)).to_contain_text("Applies to unassigned members")
    return f"Preview deduplicated {len(finance)} Finance members plus one outsider and warned about fallback. No separate logins to prove precedence."


def _promotion(page, origin):
    people = _access(page)
    expect(people.get_by_title(_ANALYST, exact=True)).to_have_text("Harbour 006")
    assert _ANALYST in _members(page, "Finance") and _ANALYST not in _members(
        page, "Sales"
    )
    _sales(page)
    peer = page.context.new_page()
    try:
        peer.goto(origin + "/", wait_until="domcontentloaded", timeout=30000)
        _sales(peer)
        _role(peer, "Profile name", "textbox").fill("Unpublished transfer preview")
        _role(peer, "History").click()
        expect(_role(peer, "Roll back to v2")).to_be_disabled()
        expect(_role(page, "Profile name", "textbox")).to_have_value("Harbour sales")
        _role(page, "History").click()
        expect(_role(page, "Roll back to v2")).to_be_enabled()
    finally:
        peer.close()
    return "006 moved from Sales to Finance. Two v4 editors isolated unsaved edits and blocked dirty rollback. No stale write or login test."


def _departed(page, email, name):
    people = _access(page)
    expect(people.get_by_title(email, exact=True)).to_have_count(0)
    expect(people.get_by_text(name, exact=True)).to_have_count(0)
    _role(people, "Review departures").click()
    dialog = _role(page, "Review departures", "dialog")
    expect(dialog).to_contain_text("Directory deactivation leaves sign-in and ownership unchanged")
    inactive = dialog.get_by_text(f"{name} · {email}", exact=True)
    expect(inactive).to_be_visible(timeout=15000)
    expect(inactive.locator("..")).to_contain_text("No explicit role")
    _role(dialog, "Done").click()
    groups = [_members(page, team) for team in ("Finance", "Sales", "Operations")]
    active = set.union(*groups)
    assert len(active) == 248 and email not in active and _ANALYST in active
    _sales(page)
    _duplicate(page)
    users = _role(page, "Users", "combobox")
    users.fill(_ANALYST)
    expect(page.get_by_role("option", name=re.compile("Harbour 006"))).to_be_visible()
    users.fill(email)
    expect(page.get_by_text(re.compile("Nobody by that name yet"))).to_be_visible(
        timeout=15000
    )
    expect(page.get_by_role("option")).to_have_count(0)


def _rollback(page):
    _settings(page, "Models")
    provider = _role(page, "Provider", "combobox")
    expect(provider).to_have_text("Ollama (local)", timeout=30000)
    _tab(page, "Organization")
    policy = _role(page, "Agent level", "radiogroup").get_by_role("radio", checked=True)
    expect(policy).to_have_count(1, timeout=30000)
    _sales(page)
    _role(page, "History").click()
    expect(page.get_by_text(re.compile("^Rolled back ·"))).to_be_visible()
    expect(page.get_by_text(re.compile("^Draft saved ·"))).to_be_visible()
    expect(_role(page, "Roll back to v1")).to_have_count(0)
    for version in (3, 2):
        _role(page, f"Roll back to v{version}").click()
        dialog = page.get_by_role("dialog")
        expect(dialog).to_contain_text(_INTERN)
        expect(dialog).to_contain_text("Personal pins reset")
        if version == 3:
            expect(dialog).to_contain_text("Harbour sales → Harbour sales managers")
        else:
            expect(dialog).not_to_contain_text("Harbour sales managers")
        _role(dialog, "Cancel").click()
    expect(_role(page, "Roll back to v3")).to_be_enabled()
    return "v4 rollback history retained v2/v3 previews, excluded draft v1. Model and policy visible. No live rollback or permission retest."


def run(page: Page, week: int, *, signed: bool = False) -> tuple[str, str]:
    """Run from Home. A shared operator cannot establish full multi-user acceptance."""
    origin = urlsplit(page.url)._replace(path="", query="", fragment="").geturl()
    try:
        expect(_role(page, "Settings", "link")).to_be_visible(timeout=30000)
        expect(_role(page, "Navigation profile", "combobox")).to_have_count(0)
        if week == 1:
            finding = _organization(page)
            if signed:
                return "pass", (
                    "Saved all-workspace Harbour defaults in a blank signed organization. "
                    "Viewer and Editor redeemed invitations. Viewer found Home and Inbox without SQL or role controls."
                )
        elif week == 6:
            finding = _layouts(page)
            if signed:
                return (
                    "pass",
                    "Four creation paths checked in training. In a disposable signed organization, a profile administrator saved a draft and published to recipients. Home and Inbox remained.",
                )
        elif week == 16:
            finding = _restricted(page, origin)
            if signed:
                return "pass", (
                    "Local signed drill revoked temporary Editor and sheet access. Old SQL links and search aliases were blocked. "
                    "The saved sheet link refused access without CSV. Viewer lacked export. Keyless embed showed only its key prompt. "
                    "The maker received the request and reason in Inbox. No issued embed key or downloaded file was tested."
                )
        elif week == 17:
            finding = _teams(page)
            if signed:
                return (
                    "pass",
                    "Training audience deduplicated. Signed recipients in a separate organization verified direct, editor group and fallback assignments with fixed navigation.",
                )
        elif week == 27:
            finding = _promotion(page, origin)
            if signed:
                return (
                    "pass",
                    "Two training editors isolated drafts. In a separate signed organization a stale save failed, the junior gained SQL and the analyst lost the open editor, search and old link.",
                )
        elif week == 28:
            _departed(page, _OWNER, "Harbour 007")
            finding = (
                "Harbour 007 inactive with no explicit role, absent from 248 active people, three teams "
                "and the picker. Identity disablement and transfers of workbooks, automation and approvals remain open."
            )
            if signed:
                return "pass", (
                    "Harbour 007 inactive. Separately, a signed local Owner took an Editor's workbook, "
                    "disabled weekly automation and pending access approval. Verified sharing, Inbox, "
                    "persisted ownership and loss of access on the former session. No external IdP change or job execution."
                )
        elif week == 47:
            finding = _rollback(page)
            if signed:
                return "pass", (
                    "Training history previews verified. In an isolated signed organization, restored profile v1, "
                    "the local coder model binding and the MCP policy separately. Reloaded and rechecked "
                    "the other scopes, SQL navigation and owner permissions after each restore."
                )
        elif week == 49:
            _departed(page, _INTERN, "Harbour 005")
            _role(page, "Profiles").click()
            _role(page, "Search profiles", "textbox").fill(_INTERN)
            expect(
                page.get_by_role("button", name=re.compile("^Harbour sales "))
            ).to_be_visible()
            item = page.get_by_role("button", name=re.compile("^Harbour sales "))
            expect(item).to_contain_text("Review users")
            item.click()
            remove = _role(page, "Remove from draft · " + _INTERN)
            expect(remove).to_be_visible()
            expect(_review(page)).to_contain_text("Check direct assignments outside")
            _role(page, "Cancel").click()
            remove.click()
            expect(remove).to_have_count(0)
            expect(_review(page)).not_to_contain_text(
                "Check direct assignments outside"
            )
            _role(page, "Cancel").click()
            page.reload()
            _sales(page)
            expect(remove).to_be_visible()
            from .archival import cleanup

            return cleanup(page, origin, signed)
        else:
            raise ValueError(f"Unsupported administration week: {week}")
        return "partial", finding
    except _Missing as error:
        return "blocked", str(error)
    except PlaywrightTimeout as error:
        raise AssertionError(
            f"W{week:02} administration UI timed out: {error}"
        ) from error
