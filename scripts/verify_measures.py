"""Compare signed-in metric totals and their calculation records on a disposable source."""

import re
import sys
from pathlib import Path

from playwright.sync_api import expect
from verify_reader_scope import ORIGIN, verify_signed

SEED = """
from pramanyx.org.context import set_org_id
from pramanyx.agent.bootstrap import register_agent_plugins
from pramanyx.rbac.store import assign_role
from measure_scope import seed
register_agent_plugins()
set_org_id("default")
assign_role("default","finance@example.invalid","analyst")
print(seed())
"""


def check(page, cid, reader, expected, out):
    page.goto(
        f"{ORIGIN}/?tab=semantic&semtab=metrics&conn={cid}&metric=gross_revenue&schema=main",
        timeout=48000,
    )
    gross = page.get_by_test_id("metric-row").filter(has_text="Gross Revenue").first
    gross.wait_for(timeout=22000)
    if not gross.get_by_test_id("metric-detail").count():
        gross.get_by_text("Gross Revenue", exact=True).first.click()
    gross.get_by_role("tab", name="Compare", exact=True).click()
    pane = page.get_by_test_id("metric-comparison")

    def select(label, option):
        pane.get_by_label(label, exact=True).click()
        expect(page.get_by_role("option", name="Pending Definition")).to_have_count(0)
        page.get_by_role("option", name=re.compile(option, re.I)).first.click()

    for name, whole, east, west in [
        ("Net Revenue", "160", "70", "90"),
        ("Net Order Value", "40", "23.33", "90"),
    ]:
        select("Compare with", name)
        select("Comparison breakdown", "region")
        pane.get_by_role("button", name="Compare results").click()
        table = pane.get_by_role("table")
        expect(table).to_contain_text(name, timeout=17000)
        expect(pane).to_contain_text("Both metrics and any breakdown use one DuckDB snapshot.")
        for label, amount, net in [
            ("Overall", "230", whole),
            ("East", "70", east),
            ("West", "160", west),
        ]:
            cells = table.get_by_role("row").filter(has_text=label).get_by_role("cell")
            expect(cells.nth(0)).to_contain_text(amount)
            expect(cells.nth(1)).to_contain_text(net)
        pane.get_by_text("Definitions and exclusions").click()
        expect(pane).to_contain_text("status <> 'Cancelled'")
        expect(pane).to_contain_text("Whole selection")
        expect(pane).to_contain_text("2026")
        print(reader, table.inner_text(), flush=True)
        pane.screenshot(path=out / (name.replace(" ", "-") + ".png"))


if __name__ == "__main__":
    verify_signed(
        Path(sys.argv[1]),
        "tests/fixtures/measure_scope.py",
        SEED,
        {"Finance": None},
        check,
    )
