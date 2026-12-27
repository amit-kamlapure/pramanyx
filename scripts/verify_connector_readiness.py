"""Test the signed Add data UI on synthetic local registry and ledger entries only."""
import sys
from pathlib import Path

from playwright.sync_api import expect
from verify_measures import SEED
from verify_reader_scope import ORIGIN, verify_signed

SETUP = SEED.replace("print(seed())", """
from pramanyx.db.registry import add_connection
from pramanyx.kernel.ledger import Ledger
assign_role("default","admin@example.invalid","owner")
cid = seed()
for kind in ("postgres", "bigquery", "gsheets"):
    key = add_connection("Example " + kind, kind, "", workspace_id="default")
    if kind != "bigquery":
        Ledger.default().emit("connection.checked", {"ok": True}, conn_id=key)
    Ledger.default().emit("connection.checked", {"ok": False}, conn_id=key)
print(cid)
""")


def check(page, cid, role, _, out):
    page.goto(f"{ORIGIN}/?tab=catalog&conn={cid}", timeout=55000)
    page.get_by_title("Add data", exact=True).first.click(timeout=24000)
    for kind, label, detail in (
        ("postgres", "PostgreSQL", "pg_stat_statements"),
        ("bigquery", "BigQuery", "bigquery.jobs.list"),
        ("gsheets", "Google Sheets", "snapshot"),
    ):
        page.get_by_placeholder("Search data sources…").fill(label)
        page.get_by_text(label, exact=True).first.click()
        panel = page.get_by_role("region", name=label + " readiness")
        expected = "No successful check recorded" if kind == "bigquery" else "Last successful check"
        expect(panel).to_contain_text(f"Example {kind} · {expected}")
        expect(panel).to_contain_text(detail)
        expect(panel).to_contain_text("unsupported")
        expect(panel.locator("p").filter(has_text="Example ")).to_have_count(1)
        panel.locator("summary").click()
        expect(panel.locator("details")).to_have_attribute("open", "")
        panel.screenshot(path=out / (kind + ".png"))
        print(out.name, label, expected, flush=True)
        page.get_by_text("All sources", exact=True).first.click()


if __name__ == "__main__":
    verify_signed(Path(sys.argv[1]), "tests/fixtures/measure_scope.py", SETUP, {"Admin": None}, check)
