"""Signed Chrome check for release ownership across a disposable API restart.

From the repo root with the web UI on localhost:3001 and port 18381 free:
    .venv/bin/python scripts/verify_ontology_owner.py /private/tmp/ontology-owner
"""

import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect
from verify_reader_scope import ORIGIN, verify_signed

ANALYST = "analyst@example.invalid"
FIXTURE = "tests/fixtures/measure_scope.py"
SEED = """
import os
os.environ["PRAMANYX_DISABLE_SCHEDULERS"] = "1"

from measure_scope import seed
from pramanyx.agent.bootstrap import register_agent_plugins
from pramanyx.ontology import release
from pramanyx.org.context import set_org_id
from pramanyx.rbac.store import assign_role

register_agent_plugins()
set_org_id("default")
assign_role("default", "analyst@example.invalid", "analyst")
assign_role("default", "admin@example.invalid", "owner")
cid = seed()
release.ensure_first_release(cid, "main")
assert release.current_id_for_connection(cid) == release.release_id(cid, "main", 1)
print(cid)
"""


def open_release(page, cid):
    page.goto(f"{ORIGIN}/?tab=ontology&conn={cid}&schema=main", timeout=55000)
    page.get_by_label("Which ontology", exact=True).get_by_text(
        "Connection", exact=True
    ).first.click(timeout=25000)
    expect(page.get_by_test_id("ontology-schema-scope")).to_have_text("main", timeout=20000)
    order = page.get_by_test_id("ontology-type-row").filter(has_text="orders")
    expect(order.get_by_text("Order", exact=True)).to_be_visible(timeout=20000)
    expect(order).to_contain_text("order_id")

    chip = page.get_by_test_id("release-chip")
    expect(chip).to_contain_text(re.compile(r"^Release 1\b"), timeout=15000)
    chip.click()
    strip = page.get_by_test_id("release-strip")
    expect(strip).to_be_visible()
    ownership = strip.get_by_test_id("release-ownership")
    expect(ownership).to_be_visible()
    return ownership


def check(page, cid, account, is_admin, out):
    ownership = open_release(page, cid)
    assign = ownership.get_by_role("button", name="Assign owner", exact=True)
    change = ownership.get_by_role("button", name="Change owner", exact=True)
    if out.name == "initial":
        expect(ownership).to_contain_text("Current owner · Unassigned")
        expect(change).to_have_count(0)
        if is_admin:
            assign.click()
            ownership.get_by_label("New owner account", exact=True).fill(ANALYST)
            with page.expect_response(
                lambda r: r.request.method == "POST"
                and urlsplit(r.url).path == "/ontology/release/owner"
            ) as saved:
                ownership.get_by_role("button", name="Confirm assignment", exact=True).click()
            assert saved.value.ok, saved.value.status
            result = saved.value.json()
            assert result["release_id"] == f"{cid}/main@1"
            assert result["current_owner"] == ANALYST

    if is_admin or out.name == "restart":
        expect(ownership).to_contain_text(
            re.compile(r"Current owner\s*·\s*" + re.escape(ANALYST)), timeout=15000
        )
    expect(assign).to_have_count(0)
    if is_admin:
        expect(change).to_be_visible()
    else:
        expect(change).to_have_count(0)
    ownership.screenshot(path=out / f"{account}.png")
    print(out.name, account, ownership.inner_text(), flush=True)


if __name__ == "__main__":
    # Managed targets must have completed their own sign-in before appointment.
    verify_signed(Path(sys.argv[1]), FIXTURE, SEED, {"Analyst": False, "Admin": True}, check)
