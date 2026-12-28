"""Signed-in analyst combines two physical sources in an isolated Chrome profile."""
import sys
from pathlib import Path

from playwright.sync_api import expect
from verify_measures import SEED
from verify_reader_scope import ORIGIN, verify_signed

SETUP = SEED.replace("print(seed())", """
from pathlib import Path
import duckdb
from pramanyx.db.registry import add_connection
from pramanyx.orgsettings.store import load_org_settings, save_org_settings

cid = seed()
settings = load_org_settings()
settings.copy_rows_across_sources = True
save_org_settings(settings)
path = Path("regions.duckdb").resolve()
with duckdb.connect(str(path)) as db:
    db.execute("CREATE TABLE areas AS SELECT * FROM (VALUES ('East','Atlantic'), ('West','Pacific')) t(code, zone)")
    db.execute("CREATE TABLE broken AS SELECT * FROM (VALUES ('East','A'), ('East','B')) t(code, zone)")
add_connection("Region lab", "duckdb", str(path), meta={"schema_name":"main"})
print(cid)
""")


FILES = SETUP.replace(SETUP[SETUP.index('path = Path("regions.duckdb")'):SETUP.index('print(cid)')], """
from pramanyx.db.connection import open_connection_for
from pramanyx.db.registry import WORKSPACE_ID
from pramanyx.control_plane import migrate_uploads_to_org_layout
# Match API first boot before importing the workspace files.
migrate_uploads_to_org_layout()
db = open_connection_for(WORKSPACE_ID)
try:
    for name, rows in [("areas", "East,Atlantic\\nWest,Pacific"), ("broken", "East,A\\nEast,B")]:
        path = Path(name + ".csv").resolve()
        path.write_text("code,zone\\n" + rows + "\\n")
        db.ingest_file(path, name, schema="regional")
finally:
    db.close()
""")


def check(page, cid, reader, expected, out):
    source, schema = expected
    prefix = schema + "." if schema else ""
    page.goto(f"{ORIGIN}/?tab=catalog&conn={cid}", timeout=55000)
    page.get_by_title("Add data", exact=True).first.click(timeout=20000)
    page.get_by_text("Combine existing sources", exact=True).first.click()

    def choose(label, option):
        box = page.get_by_label(label, exact=True)
        if box.evaluate("el => el.tagName") == "SELECT":
            box.select_option(label=option)
        else:
            box.click()
            page.get_by_role("option", name=option, exact=True).click()

    def run(name):
        page.get_by_role("button", name=name, exact=True).click()

    for label, value in [
        ("Input source", "Retail lab"), ("Input table", "main.orders"), ("Input key", "region"),
        ("Amount", "amount"), ("Lookup source", source), ("Lookup table", prefix + "areas"),
        ("Lookup key", "code"), ("Group by", "zone"),
    ]:
        choose(label, value)
    budget = page.get_by_label("Row limit across both sources")
    budget.fill("6")
    run("Estimate rows")
    expect(page.get_by_text("Totals withheld.", exact=False)).to_be_visible()
    expect(page.get_by_role("button", name="Check matches")).to_have_count(0)
    budget.fill("7")
    run("Estimate rows")
    run("Check matches")
    expect(page.get_by_text("5 of 5 matched once", exact=False)).to_be_visible()
    run("Calculate totals")
    for name, value in (("Atlantic", "70"), ("Pacific", "160")):
        expect(page.get_by_role("row").filter(has_text=name)).to_contain_text(value)
    page.screenshot(path=out / "totals.png")
    choose("Lookup table", prefix + "broken")
    choose("Lookup key", "code")
    choose("Group by", "zone")
    run("Estimate rows")
    run("Check matches")
    expect(page.get_by_text("2 unmatched", exact=False)).to_be_visible()
    expect(page.get_by_text("1 duplicate lookup key", exact=False)).to_be_visible()
    expect(page.get_by_role("button", name="Calculate totals")).to_have_count(0)
    expect(page.get_by_text("Atlantic", exact=True)).to_have_count(0)
    page.screenshot(path=out / "held.png")
    print(reader, source, "7 rows. Budget 6 held. Atlantic 70, Pacific 160. Duplicate and missing blocked.", flush=True)


if __name__ == "__main__":
    files = "--files" in sys.argv[2:]
    target = ("Workspace", "regional") if files else ("Region lab", "main")
    verify_signed(Path(sys.argv[1]), "tests/fixtures/measure_scope.py", FILES if files else SETUP,
                  {"Finance": target}, check)
