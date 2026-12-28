"""Signed Chrome checks of publication visibility across long histories and restart."""

import sys
from pathlib import Path

from playwright.sync_api import expect
from verify_dashboard_delivery import COMMON, SEED
from verify_reader_scope import ORIGIN, verify_signed

SETUP = (
    COMMON
    + SEED
    + """
from pramanyx.briefing import guide
from pramanyx.kernel.ledger import Ledger
ledger = Ledger.default()
payload = ledger.artifact_latest(home.key)["payload"]
for _ in range(1000):
    ledger.artifact_write(versions.KIND, home.key, payload, conn_id=cid)
guide.save(cid, None, guide.BriefingGuide(business="Published retail guide"), by="user:"+owner, publish=True)
for i in range(105):
    guide.save(cid, None, guide.BriefingGuide(business=f"Draft {i}"), by="user:"+analyst)
print(cid)
"""
)


reviewer = {}


def check(page, cid, role, _, out):
    url = f"{ORIGIN}/?tab=intelligence&conn={cid}"
    if role == "Reader":
        page.goto(
            url + "&layer=dashboards&dashboard=shared:owner@example.invalid/reports"
        )
        shared = page.get_by_test_id("dashboard-shared")
        expect(shared).to_contain_text(
            "Reading as reader@example.invalid", timeout=25000
        )
        expect(shared).to_contain_text(
            "Live data · reader@example.invalid · v2", timeout=25000
        )
        expect(shared).not_to_contain_text("Unpublished forecast")
        page.screenshot(path=out / "published.png")
        print("PASS shared dashboard still reads v2 after 1001 drafts", flush=True)
    elif role == "Owner" or out.name == "initial":
        page.goto(url + "&layer=briefing")
        page.get_by_role("button", name="Sources & guide", exact=True).click(
            timeout=25000
        )
        panel = page.get_by_test_id("briefing-guide")
        tab = page.get_by_role("radio", name="Guide", exact=True)
        if tab.is_visible():
            tab.click()
        if out.name == "restart":
            expect(panel).to_contain_text("v108 · published", timeout=15000)
            expect(panel).to_contain_text("Draft 104")
            expect(panel).not_to_contain_text("Unreviewed draft")
            expect(panel.get_by_test_id("guide-editions-read")).to_contain_text(
                "version 108, published by user:owner@example.invalid."
            )
            page.screenshot(path=out / "guide.png")
            print("PASS reviewed text and publisher retained after restart", flush=True)
            return
        expect(panel).to_contain_text("v106 · draft", timeout=15000)
        expect(panel.get_by_test_id("guide-editions-read")).to_contain_text(
            "Editions read version 1, published by user:owner@example.invalid."
        )
        if role == "Owner":
            reviewer["page"] = page
            page.screenshot(path=out / "guide.png")
            print(
                "PASS guide names v1 and its publisher alongside v106 draft", flush=True
            )
            return
        panel.get_by_role("button", name="Edit", exact=True).click()
        panel.get_by_label("The business", exact=True).fill("Unreviewed draft")
        with page.expect_response(
            lambda r: r.request.method == "PUT" and "/briefing/guide" in r.url
        ) as saved:
            panel.get_by_role("button", name="Save as a draft").click()
        assert saved.value.ok and saved.value.json()["version"]["version"] == 107
        owner = reviewer.pop("page")
        with owner.expect_response(
            lambda r: r.request.method == "POST" and "/briefing/guide/publish" in r.url
        ) as sent:
            owner.get_by_role("button", name="Publish this version", exact=True).click()
        assert sent.value.ok, sent.value.status
        result = sent.value.json()
        assert result["guide"]["business"] == "Draft 104", result["guide"]["business"]
        assert result["version"]["version"] == 108
        print(
            "PASS owner published reviewed draft 106 despite concurrent edit 107",
            flush=True,
        )


if __name__ == "__main__":
    verify_signed(
        Path(sys.argv[1]),
        "web/lib/dashboards/premise.fixture.json",
        SETUP.replace('Path("fixture.json")', 'Path("premise.fixture.json")'),
        {"Reader": None, "Owner": None, "Analyst": None},
        check,
    )
