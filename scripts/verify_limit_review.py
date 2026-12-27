"""Confirm a synthetic zero-slot hold with a signed administrator. No sender runs."""

import sys
from pathlib import Path

from playwright.sync_api import expect
from verify_measures import SEED
from verify_reader_scope import ORIGIN, verify_signed

SETUP = SEED.replace(
    "print(seed())",
    """
from pramanyx.govern import attention, departure_store
from pramanyx.kernel.ledger import Ledger
assign_role("default","admin@example.invalid","owner")
cid = seed()
Ledger.default().kv_put(attention.KV_STORE, "inbox", 0)
departure_store.record_departure(id="synthetic23",org_id="default",kind="notify",state="held_budget",
    origin="unattended",target="inbox",addressed_to="inbox",automation_id="private",
    investigation_id="example",receipt="{}",checks="{}")
print(cid)
""",
)


def check(page, cid, role, _, out):
    page.goto(f"{ORIGIN}/?tab=schedules&conn={cid}", timeout=55000)
    page.get_by_text("Review held deliveries and weekly limits", exact=True).click(
        timeout=22000
    )
    limit = page.get_by_test_id("now-place")
    expect(limit).to_have_count(1)
    if out.name == "initial":
        expect(limit).to_contain_text("On hold")
        review = limit.get_by_role("button", name="Review limit")
        if role == "Finance":
            expect(review).to_have_count(0)
            limit.screenshot(path=out / "reader.png")
            return
        review.click()
        slots = limit.get_by_label("Slots a week for inbox")
        expect(slots).to_have_value("")
        slots.fill("0")
        limit.screenshot(path=out / "review.png")
        with page.expect_response(
            lambda r: r.request.method == "POST" and r.url.endswith("/attention/slots")
        ) as result:
            limit.get_by_role("button", name="Confirm limit").click()
        assert result.value.status == 200
    expect(limit).to_contain_text("0 of 0")
    expect(limit.get_by_role("button", name="Review limit")).to_have_count(0)
    limit.screenshot(path=out / f"{role}.png")
    print(role, out.name, "zero limit confirmed")


if __name__ == "__main__":
    verify_signed(
        Path(sys.argv[1]),
        "tests/fixtures/measure_scope.py",
        SETUP,
        {"Finance": None, "Admin": None},
        check,
    )
