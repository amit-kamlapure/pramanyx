"""Exercise the real signed UI and local API with a synthetic CDC feed, including an API restart."""
import sys
from pathlib import Path

from playwright.sync_api import expect
from verify_reader_scope import ORIGIN, verify_signed

SEED = """
from pathlib import Path
from pramanyx.org.context import set_org_id
from pramanyx.agent.bootstrap import register_agent_plugins
from pramanyx.db.registry import add_connection
from pramanyx.rbac.store import assign_role
from pramanyx.workspace.store import ensure_default_workspace
register_agent_plugins()
set_org_id("default")
ensure_default_workspace()
assign_role("default", "operator@example.invalid", "analyst")
Path("capture-fixture").write_text("first")
print(add_connection("Synthetic capture", "mssql", "", meta={"host":"127.0.0.1", "port":1,"schema_name":"dbo"}))
"""


def check(page, cid, role, _, out):
    page.goto(ORIGIN + "/pipelines?conn=" + cid, timeout=45000)

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def total(number):
        expect(page.get_by_text("Running total", exact=True).locator("..")).to_contain_text(str(number))

    if out.name == "initial":
        page.get_by_label("Pipeline name").fill("Daily orders")
        button("Create pipeline").click()
        button("Run next batch").click()
        expect(page.get_by_text("Snapshot saved privately.", exact=False)).to_be_visible()
        button("Run next batch").click()
        total(38)
        button("Check for changes").click()
    prompt = button("Reconcile from snapshot")
    expect(prompt).to_be_disabled()
    expect(page.get_by_text("Last checkpoint · refresh blocked").locator("..")).to_contain_text("38")
    expect(button("Start automation")).to_have_count(0)
    expect(button("Retry batch")).to_have_count(0)
    page.screenshot(path=out / "held.png")
    if out.name == "restart":
        page.get_by_label("I accept the gap in history").check()
        prompt.click()
        expect(page.get_by_text("Snapshot saved privately.", exact=False)).to_be_visible()
        expect(page.get_by_text("Last saved total").locator("..")).to_contain_text("38")
        button("Run next batch").click()
        total(50)
        expect(button("Check for changes")).to_be_visible()
        page.screenshot(path=out / "reconciled.png")
        print("Reconciled 38 to 50 after explicit owner acknowledgement", flush=True)


if __name__ == "__main__":
    verify_signed(Path(sys.argv[1]), "tests/unit/test_native_cdc_handover.py", SEED,
                  {"Operator": None}, check, fixture_app="tests/fixtures/native_cdc_server.py")
