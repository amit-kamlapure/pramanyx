"""Disposable, signed local identities. Used by scripts/verify_identity_ui.py --year-one."""

from pathlib import Path
import json
import re
from urllib.parse import urljoin
from playwright.sync_api import expect

ROLES = {
    "Owner": "Owner",
    "Admin": "Owner",
    "Profile admin": "Profile administrator",
    "Finance": "Editor",
    "Steward": "Editor",
    "Analyst": "Editor",
    "Engineer": "Editor",
    "Junior": "Editor",
    "Intern": "Viewer",
    "Manager": "Editor",
    "Leader": "Viewer",
    "Agent owner": "Editor",
    "Approver": "Viewer",
    "Operator": "Editor",
    "Auditor": "Viewer",
}


ARRIVAL = "hire-home"


def slug(role):
    return role.lower().replace(" ", "-")


def restricted(page, capture):
    page.goto(urljoin(page.url, "/?tab=builder"), wait_until="domcontentloaded")
    expect(page).to_have_url(re.compile(r"[?&]tab=home(?:&|$)"), timeout=15000)
    expect(page.get_by_role("region", name="Needs you")).to_be_visible(timeout=15000)
    expect(page.get_by_role("link", name="SQL Editor")).to_have_count(0)
    page.keyboard.press("Control+k")
    search = page.get_by_role("textbox", name="Search", exact=True)
    for term in ["SQL Editor", "query builder", "Spend", "Security & Audit"]:
        search.fill(term)
        expect(
            page.get_by_text("No results in this profile.", exact=True)
        ).to_be_visible()
        search.press("Enter")
        expect(search).to_be_focused()
    capture(page, "intern-search.png")
    page.keyboard.press("Escape")
    page.get_by_title("intern@example.invalid", exact=True).click()
    page.get_by_role("button", name="Sign out", exact=True).click()
    signin = page.get_by_role("button", name="Sign in", exact=True)
    expect(signin).to_be_visible(timeout=15000)
    page.reload()
    expect(signin).to_be_visible(timeout=15000)
    expect(page.get_by_title("intern@example.invalid", exact=True)).to_have_count(0)
    capture(page, "intern-signout.png")


def assign(owner, name, label=None):
    label = label or ROLES[name]
    launch = owner.get_by_role("button", name="Assign a role", exact=True)
    email = slug(name) + "@example.invalid"
    launch.click()
    dialog = owner.get_by_role("dialog")
    dialog.get_by_label("User id", exact=True).fill(email)
    if label != "Viewer":
        dialog.get_by_role("combobox", name="Role", exact=True).click()
        owner.get_by_role("option", name=label, exact=True).click()
    dialog.get_by_role("button", name="Assign", exact=True).click()
    expect(dialog).not_to_be_visible()
    expect(owner.get_by_text(email, exact=True).first).to_be_visible()
    print("Assigned", name, label, flush=True)


def exercise(browser, check, capture):
    calendar = json.loads(Path(__file__).with_name("calendar.json").read_text())
    if {v["role"] for v in calendar.values()} != ROLES.keys():
        raise ValueError("Role matrix out of date")
    owner = check(browser, "owner")
    expect(owner.get_by_test_id("fig-you")).to_contain_text("Owner")
    launch = owner.get_by_role("button", name="Assign a role", exact=True)
    expect(launch).to_be_visible()
    print("Owner verified", flush=True)
    for name in ROLES:
        if name != "Owner":
            assign(owner, name)
    capture(owner, "identity-directory.png")
    for name, label in ROLES.items():
        if name == "Owner":
            continue
        page = check(browser, slug(name))
        try:
            expect(page.get_by_test_id("fig-you")).to_contain_text(label)
            grant = page.get_by_role("button", name="Assign a role", exact=True)
            if label == "Owner":
                expect(grant).to_be_visible()
            else:
                expect(grant).to_have_count(0)
            page.get_by_role("tab", name="Profiles", exact=True).click()
            manage = page.get_by_role("tab", name="Manage", exact=True)
            if label in ("Owner", "Profile administrator"):
                expect(manage).to_be_visible(timeout=15000)
            else:
                expect(
                    page.get_by_role("button", name="Save my shortcuts")
                ).to_be_visible(timeout=15000)
                expect(manage).to_have_count(0)
            capture(page, "permissions-" + slug(name) + ".png")
            if name == "Intern":
                restricted(page, capture)
            print("Verified", name, label, flush=True)
        except Exception:
            capture(page, "permission-mismatch.png")
            raise
        finally:
            page.context.close()
    neighbor = check(browser, "neighbor")
    expect(neighbor.get_by_test_id("fig-you")).to_contain_text("Owner")
    expect(
        neighbor.get_by_role("button", name="Assign a role", exact=True)
    ).to_be_visible()
    for name in ROLES:
        expect(
            neighbor.get_by_text(slug(name) + "@example.invalid", exact=True)
        ).to_have_count(0)
    expect(neighbor.get_by_test_id("fig-assignments")).not_to_have_text(
        owner.get_by_test_id("fig-assignments").inner_text()
    )
    capture(neighbor, "second-org.png")
    print("Independent tenant directory verified", flush=True)


def onboard(owner, login, capture):
    """Configure the empty signed tenant, then redeem local one-use invitations."""
    from .administration import _organization, _role, _tab

    _tab(owner, "Organization")
    expect(_role(owner, "Company name", "textbox")).to_have_value("", timeout=15000)
    _role(owner, "All workspaces").click()
    for key, value in [
        ("Company name", "Harbour Retail"),
        ("HQ location", "Mumbai"),
        ("Industry", "Retail"),
    ]:
        _role(owner, key, "textbox").fill(value)
    for key, value in [
        ("Reporting currency", "USD"),
        ("Timezone", "Asia/Kolkata"),
        ("Fiscal year starts", "April"),
        ("Date format", "YYYY-MM-DD"),
    ]:
        _role(owner, key, "combobox").click()
        _role(owner, value, "option").click()
    save = owner.get_by_test_id("org-save")
    _role(save, "Save").click()
    expect(save).to_contain_text("Saved ✓")
    _organization(owner)
    capture(owner, "company.png")
    _tab(owner, "Access")
    card = owner.get_by_test_id("invite-colleague")
    expect(card).to_contain_text("nothing is emailed")
    for name in ("Intern", "Manager"):
        email = slug(name) + "@example.invalid"
        role = ROLES[name]
        if role != "Viewer":
            _role(card, "Role", "combobox").click()
            owner.get_by_role("option", name=re.compile("^" + role + " —")).click()
        _role(card, "Who it is for", "textbox").fill(email)
        _role(card, "Create the invite").click()
        row = card.get_by_test_id("invite-row").filter(has_text=email)
        expect(row).to_contain_text("open")
        link = _role(card, "Invite link", "textbox").input_value()
        assert link.startswith("http://127.0.0.1:3211/?invite=")
        newcomer = login(name)
        newcomer.goto(link, wait_until="domcontentloaded")
        expect(newcomer.get_by_text("You joined as " + role, exact=True)).to_be_visible(timeout=15000)
        expect(newcomer).not_to_have_url(re.compile("invite="))
        newcomer.reload()
        expect(_role(newcomer, "Needs you", "region")).to_be_visible(timeout=15000)
        expect(newcomer.get_by_role("link", name=re.compile("^Inbox"))).to_be_visible()
        if name == "Intern":
            expect(_role(newcomer, "SQL Editor", "link")).to_have_count(0)
            capture(newcomer, ARRIVAL + ".png")
        _role(newcomer, "Settings", "link").click()
        _tab(newcomer, "Access")
        expect(newcomer.get_by_test_id("fig-you")).to_contain_text(role)
        expect(_role(newcomer, "Assign a role")).to_have_count(0)
        owner.reload()
        expect(row).to_contain_text(re.compile("used by (user:)?" + re.escape(email)), timeout=15000)
        expect(_role(row, "Withdraw")).to_have_count(0)
    capture(owner, "invites.png")
    print("Company, invites and signed arrival verified", flush=True)
