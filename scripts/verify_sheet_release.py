"""Custom app release rehearsal on a disposable two-person workspace. No installed sheets."""

import sys
import tempfile
from pathlib import Path

import verify_incremental_ui as ui
import verify_reader_scope as lab
from playwright.sync_api import expect

from pramanyx.apps.test import browser_path
from tests.integration.app_sheet_release_journey import exercise

ORIGIN = "http://localhost:3003"
TITLE = "Regional sales app"
HTML = """<!doctype html><html><head><title>Orders</title></head><body>
<div data-pramanyx-block="regions" data-pramanyx-label="Regional orders" data-pramanyx-query="orders" id="orders"></div>
<script>
const q = Pramanyx.query('orders',{object_type:'Order',measures:[{agg:'count',name:'orders'}],by:['region']});
q.on(r => { document.getElementById('orders').textContent =
 r.records.map(x => x.region + ' orders ' + x.orders).join(', '); });
q.run();
</script></body></html>"""


def main(out, *, withdraw=False):
    exe = browser_path()
    assert exe and Path(exe).is_file()
    lab.ORIGIN = ui.ORIGIN = ORIGIN
    run_id = "check041"
    seed = (
        lab.SEED.replace("print(cid)", "")
        + f"""
from pramanyx.apps import edits,test
from pramanyx.dashboards import versions
from pramanyx.dashboards.home import Home
from pramanyx.sheets import service
from pramanyx.org.context import set_actor
assert Path.cwd().name.startswith('reader-scope-')
set_actor(NORTH)
actor='user:'+NORTH
for name in ('stable','trial','replacement'):
    sheet=service.create_blank(name='41 '+name+' {run_id}', by=actor)
    service.add_row(sheet,{{"c1":"Record "+name}},by=actor)
    if name=='stable':
        stable=sheet
groups.upsert_group('default','sales','Sales')
for user in (NORTH,SOUTH):
    groups.add_member('default','sales','user:'+user)
home=Home(cid,NORTH,'salesdemo')
html=edits.with_edits({HTML!r},{{'binding':{{'sheet':stable.id,'fields':['c1'],'settings':{{}},'action':''}}}})
verdict=test.run(cid,html,browser={exe!r})
assert verdict["status"]=='passed',verdict['findings']
kept=versions.keep_app(home,{{'title':{TITLE!r},'html':html,'test':verdict}},approved_by=actor,source='Private release rehearsal')
assert kept.version==1,kept
pub=versions.publish(home,[{{'kind':'group','id':'sales','name':'Sales'}}],approved_by=actor)
assert pub.version==2,pub
print(cid)
"""
    )

    readers = {}

    def check(page, cid, region, _, folder, moment=""):
        if region == "South":
            readers["South"] = page
        shared = region == "South"
        address = ("shared:north@example.invalid/" if shared else "") + "salesdemo"
        page.goto(
            ORIGIN
            + f"/?tab=intelligence&layer=dashboards&dashboard={address}&conn={cid}"
        )
        records = page.get_by_role("region", name="Linked records")
        repaired = withdraw and (folder.name == "restart" or moment == "repaired")
        name = "replacement" if repaired else "stable"
        expect(records).to_contain_text(f"41 {name} " + run_id, timeout=24000)
        if not shared:
            expect(records.get_by_role("textbox", name="Name")).to_have_value(
                "Record " + name
            )
        if shared:
            expect(records).to_contain_text("Record " + name)
            expect(page.get_by_test_id("dashboard-shared-by")).to_contain_text(
                "version 7" if repaired else "version 2"
            )
            expect(records).to_contain_text("Preview only")
            expect(page.get_by_test_id("custom-app-edit-open")).to_have_count(0)
            expect(
                page.frame_locator('[data-testid="custom-app-frame"]').locator(
                    "#orders"
                )
            ).to_contain_text("South orders 1")
        elif folder.name == "initial":
            sheets = page.context.new_page()
            sheets.goto(ORIGIN + f"/?tab=spreadsheets&conn={cid}")
            page.set_default_timeout(24000)

            def recheck(moment):
                check(readers["South"], cid, "South", None, folder, moment)
                page.bring_to_front()

            exercise(
                page,
                sheets,
                run_id=run_id,
                title=TITLE,
                published=2,
                check_reader=recheck,
            )
            recheck("restored")
            if withdraw:
                # A separate local fixture only, after the guarded exercise has
                # checked both tabs, the test port and the disposable sheet ID.
                page.reload()
                expect(records.get_by_role("textbox", name="Name")).to_have_value(
                    "Record stable", timeout=24000
                )
                page.get_by_test_id("custom-app-edit-open").click()
                page.get_by_role("combobox", name="Source sheet").click()
                page.get_by_role(
                    "option", name="41 replacement " + run_id, exact=True
                ).click()
                page.get_by_test_id("custom-app-edit-keep-button").click()
                expect(
                    page.get_by_test_id("custom-app-edit-keep-button")
                ).to_have_count(0, timeout=120000)
                recheck("previous")
                sheets.bring_to_front()
                stable = "41 stable " + run_id
                sheets.get_by_role(
                    "button", name="Remove " + stable, exact=True
                ).click()
                warning = sheets.get_by_role(
                    "group", name="Remove " + stable, exact=True
                )
                expect(warning).to_contain_text(TITLE)
                expect(warning).to_contain_text("published")
                sheets.screenshot(path=folder / "warning.png")
                warning.get_by_role(
                    "button", name="Remove the sheet", exact=True
                ).click()
                expect(
                    sheets.get_by_text(stable + " was removed.", exact=True)
                ).to_be_visible()
                reader = readers["South"]
                reader.bring_to_front()
                expect(
                    reader.get_by_role("region", name="Linked records")
                ).to_have_count(0, timeout=28000)
                expect(reader.get_by_test_id("custom-app-frame")).to_have_count(
                    0, timeout=28000
                )
                reader.screenshot(path=folder / "withdrawn.png")
                page.bring_to_front()
                page.get_by_test_id("dashboard-publish-view").locator(
                    "visible=true"
                ).first.click()
                with page.expect_response(
                    lambda r: "/publish?" in r.url and r.request.method == "POST"
                ) as sent:
                    page.get_by_test_id("dashboard-publish-go").click()
                assert sent.value.status == 200, sent.value.status
                recheck("repaired")
            sheets.close()
        else:
            page.get_by_test_id("custom-app-inspect-open").click()
            review = page.get_by_role("region", name="Release check")
            expect(review).to_contain_text(
                "Saved version 7" if repaired else "Saved version 5"
            )
            if not repaired:
                expect(review).to_contain_text("Readers see version 2.")
        page.screenshot(path=folder / (region + moment + ".png"))
        print(region, folder.name, moment, name, "sheet", flush=True)

    with tempfile.TemporaryDirectory() as td:
        boot = Path(td) / "fixture_app.py"
        boot.write_text(
            f"import os\nos.environ['PRAMANYX_APP_TEST_BROWSER']={exe!r}\nfrom pramanyx.api import app\n"
        )
        lab.verify_signed(
            out,
            "tests/fixtures/reader_scope.py",
            seed,
            {"South": None, "North": None},
            check,
            fixture_app=boot,
        )


if __name__ == "__main__":
    main(Path(sys.argv[1]), withdraw="--withdraw" in sys.argv[2:])
