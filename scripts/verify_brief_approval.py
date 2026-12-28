"""Verify separate appointment and approval in an isolated Chrome profile. No deliveries."""
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from playwright.sync_api import expect
from verify_measures import SEED
from verify_reader_scope import ORIGIN, PORT, verify_signed

SETUP = SEED.replace("print(seed())", """
from pramanyx.briefing.models import BriefSubscription
from pramanyx.briefing.store import save_subscription
from pramanyx.notifications.models import ActionTrigger
from pramanyx.notifications.store import save_trigger
assign_role("default","admin@example.invalid","owner")
cid = seed()
for key in ("East", "West"):
    save_trigger(ActionTrigger(key, key+" review group", "webhook",
                               "https://fixture.invalid/private-"+key, {"X-Fixture":"redact-this"}))
save_subscription(BriefSubscription(id="", conn_id=cid, name="Retail weekly",
    content="briefing", period="week", trigger_id="East", workspace_id="default"), created_by="admin@example.invalid")
print(cid)
""")
OWNER = "finance@example.invalid"


def call(page, method, path, payload=None):
    return page.evaluate("""async ([url,method,data])=>{
      const r=await fetch(url,{method,headers:{"Content-Type":"application/json","X-Pramanyx-Workspace":"default"},
        body:data?JSON.stringify(data):undefined});
      return [r.status,await r.json()];
    }""", [f"http://localhost:{PORT}/briefing/subscriptions" + path, method, payload])


def open_review(page, cid):
    page.goto(f"{ORIGIN}/?tab=intelligence&schedule=1&conn={cid}", timeout=55000)
    page.get_by_role("button", name="Review approval", exact=True).click(timeout=22000)
    panel = page.get_by_role("region", name="Schedule approval")
    expect(panel).to_contain_text("Retail lab")
    return panel


def main(output):
    accounts = {}
    roots = {}

    def bind_root(root, *_):
        roots["lab"] = root

    def check_preview(page, route):
        db = roots["lab"] / "data" / "system.db"
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as con:
            def snapshot():
                cache = con.execute("SELECT store,key,seq FROM kv WHERE store LIKE '%briefing_cache%' ORDER BY seq")
                versions = con.execute("SELECT id FROM artifacts WHERE kind IN ('briefing','briefing_delivery') ORDER BY id")
                return cache.fetchall(), versions.fetchall()

            before = snapshot()
            code, result = call(page, "POST", route + "/test?dry_run=true")
            assert code == 200 and result["status"] == "preview" and not result["sent"], (code, result)
            assert result["summary"] and snapshot() == before
            print("PASS signed preview left briefing cache, versions and delivery records unchanged", flush=True)

    def check(page, cid, role, _, out):
        accounts[role] = page
        panel = open_review(page, cid)
        code, data = call(page, "GET", "?conn_id=" + cid)
        assert code == 200, code
        row, = data["subscriptions"]
        route = "/" + row["id"]
        if role == "Admin":
            check_preview(page, route)
        endpoint = route + "/approval"
        code, details = call(page, "GET", endpoint)
        assert code == 200 and "private-" not in str(details) and "redact-this" not in str(details)
        approve = page.get_by_role("button", name="Approve schedule")
        appoint = page.get_by_label("Publication owner")
        if out.name == "restart":
            assert row["approval"]["state"] == "approved" and details["owner"] == OWNER
            expect(panel).to_contain_text("West review group")
            expect(panel).to_contain_text("Approved for this scope")
            expect(approve).to_have_count(0)
            page.screenshot(path=out / (role + ".png"))
            return
        expect(panel).to_contain_text("East review group")
        expect(page.get_by_text("Send a test", exact=True)).to_be_disabled()
        if role == "Finance":
            expect(appoint).to_have_count(0)
            status, _ = call(page, "POST", endpoint, {"action": "assign", "owner": OWNER, "revision": details["revision"]})
            assert status == 403, status
            return
        appoint.fill(OWNER)
        page.get_by_text("Assign owner", exact=True).click()
        expect(page.get_by_text("Awaiting approval · " + OWNER, exact=True)).to_be_visible()
        code, details = call(page, "GET", endpoint)
        assert code == 200 and not details["can_approve"]
        status, _ = call(page, "POST", endpoint, {"action": "approve", "revision": details["revision"]})
        assert status == 403, status
        finance = accounts["Finance"]
        review = open_review(finance, cid)
        consent = finance.get_by_role("button", name="Approve schedule")
        consent.click()
        expect(review).to_contain_text("Approved for this scope")
        expect(finance.get_by_text("Send a test", exact=True)).to_be_enabled()
        # A changed destination invalidates the first grant. Change it again while review is open.
        def retarget(target):
            code, updated = call(page, "PUT", route, dict(conn_id=cid, name=row["name"], content="briefing",
                                                         trigger_id=target, period="week"))
            assert code == 200 and updated["approval"]["state"] == "reapproval_required", code

        retarget("West")
        review = open_review(finance, cid)
        expect(review).to_contain_text("West review group")
        expect(finance.get_by_text("Send a test", exact=True)).to_be_disabled()
        retarget("East")
        consent.click()
        expect(finance.get_by_text("Review the schedule again.", exact=False)).to_be_visible()
        expect(consent).to_have_count(0)
        retarget("West")
        review = open_review(finance, cid)
        expect(review).to_contain_text("West review group")
        consent.click()
        expect(review).to_contain_text("Approved for this scope")
        finance.screenshot(path=out / "approved.png")
        print("PASS admin appointment, owner approval, changed audience, stale review, reapproval", flush=True)

    verify_signed(output, "tests/fixtures/measure_scope.py", SETUP, {"Finance": None, "Admin": None}, check,
                  fixture_control=bind_root)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
