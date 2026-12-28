"""Reopen a clarification after restarting the isolated signed-in Chrome test API."""

import re
import sys
from pathlib import Path

from playwright.sync_api import expect
from verify_reader_scope import ORIGIN, verify_signed
from verify_roadmap_35 import CHOICE, PROMPT, SUBJECT, april, parts

SEED_CONNECTIONS = """
from verify_roadmap_35 import seed
from pramanyx.org.context import set_org_id
from pramanyx.agent.bootstrap import register_agent_plugins
from pramanyx.rbac.store import assign_role
from pramanyx.workspace.store import ensure_default_workspace
from pramanyx.db.registry import list_connections
register_agent_plugins()
set_org_id("default")
ensure_default_workspace()
assign_role("default","analyst@example.invalid","analyst")
seed("Orchid",800)
seed("Cobalt",20)
"""
SEED = (
    SEED_CONNECTIONS
    + """
print(next(c["id"] for c in list_connections() if c["name"]=="Orchid"))
"""
)


def check(page, cid, reader, expected, out):
    account = page.get_by_role("button", name=re.compile("^Account and workspace,"))
    if out.name == "initial":
        page.goto(f"{ORIGIN}/coworker?workspace_id=default&conn={cid}", timeout=48000)
        expect(page.get_by_text("Scope · Orchid", exact=True)).to_be_visible(
            timeout=20000
        )
        account.click()
        page.get_by_role("combobox", name="Connection", exact=True).click()
        page.get_by_role("option", name="Cobalt", exact=True).click()
        expect(page.get_by_text("Scope · Cobalt", exact=True)).to_be_visible()
        box = page.get_by_placeholder("Ask a question", exact=False).first
        box.fill(SUBJECT)
        box.press("Enter")
    else:
        page.reload(timeout=48000)
        expect(account).to_have_attribute("aria-label", re.compile("Cobalt"))
        page.get_by_title(re.compile("Show receipts")).first.click()
    expect(page.get_by_text(PROMPT, exact=False).last).to_be_visible(timeout=22000)
    expect(page.locator("body")).not_to_contain_text("195763")
    page.screenshot(path=out / "pending.png")
    if out.name == "restart":
        detail = page.get_by_label("Add the detail")
        detail.fill(CHOICE)
        detail.press("Enter")
        expect(page.get_by_text("East", exact=True).last).to_be_visible(timeout=20000)
        expect(page.get_by_text("West", exact=True).last).to_be_visible()
        expect(page.locator("body")).not_to_contain_text("195763")
        page.reload(timeout=48000)
        with page.expect_response(
            lambda r: (
                "/chat-sessions/" in r.url
                and "/messages" in r.url
                and r.request.method == "GET"
            )
        ) as persisted:
            page.get_by_title(re.compile("Show receipts")).first.click()
        messages = persisted.value.json()
        result = parts(messages, "envelope")[-1]["envelope"]
        assert april(result["grid"]["rows"]), result["grid"]
        assert "195763" not in str(messages)
        expect(page.get_by_text("East", exact=True).last).to_be_visible(timeout=20000)
        expect(page.get_by_text("West", exact=True).last).to_be_visible()
        print("Reopened Cobalt, April", result["grid"]["rows"], flush=True)
        page.screenshot(path=out / "answer.png")


if __name__ == "__main__":
    verify_signed(
        Path(sys.argv[1]),
        "scripts/verify_roadmap_35.py",
        SEED,
        {"Analyst": None},
        check,
    )
