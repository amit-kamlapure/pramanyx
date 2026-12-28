"""C2 portable reports in signed Chrome. Use the same isolated lab and inputs as benchmark_retail."""

from contextlib import closing, contextmanager
from decimal import Decimal
import json
import os
from pathlib import Path
import sys

import pytest
from playwright.sync_api import expect

from benchmark_retail import DDL, SEED, inputs, prepare_pg
from verify_reader_scope import ORIGIN, verify_signed

GROUPS = {"steward": "curators", "unrestricted": "finance", "western": "regional"}
SETUP = """
from pramanyx.ontology.vocabulary import add_synonym
assign_role('default','owner@example.invalid','owner')
groups.upsert_group('default','curators','Curators')
groups.add_member('default','curators','user:owner@example.invalid')
add_synonym(ids[1],'metric','existing','Taken alias')
"""


def button(page, text):
    return page.get_by_role("button", name=text, exact=True)


def open_reports(page, cid):
    page.goto(f"{ORIGIN}/?tab=semantic&semtab=import&conn={cid}", timeout=55000)
    button(page, "Portable definitions").click(timeout=25000)
    return page.get_by_role("dialog").filter(has_text="Portable definitions")


def review(panel, doc, mapping):
    panel.get_by_label("Portable definition", exact=True).fill(json.dumps(doc))
    panel.get_by_label("Local mapping", exact=True).fill(json.dumps(mapping))
    button(panel, "Review mapping").click()
    plan = panel.get_by_test_id("portable-plan")
    expect(plan).to_be_visible(timeout=12000)
    print(plan.inner_text()[:500], flush=True)
    return plan


def save(panel):
    button(panel, "Confirm import").click()
    expect(panel.get_by_text("Definition imported.", exact=True)).to_be_visible()
    button(panel, "Reports").click()
    button(panel, "Review or export").click()
    return json.loads(
        panel.get_by_label("Portable definition", exact=True).input_value()
    )


def catalog_samples(panel):
    button(panel, "Catalog support").click()
    for name, body, expected in [
        (
            "Unity",
            {
                "full_name": "main.shop.sales",
                "columns": [{"name": "id", "type_name": "LONG"}],
            },
            "main.shop.sales",
        ),
        (
            "Glue",
            {
                "Table": {
                    "DatabaseName": "retail",
                    "Name": "orders",
                    "StorageDescriptor": {
                        "Columns": [{"Name": "region", "Type": "string"}]
                    },
                }
            },
            "retail.orders",
        ),
        (
            "Iceberg REST",
            {"identifiers": [{"namespace": ["shop"], "name": "returns"}]},
            "shop.returns",
        ),
    ]:
        button(panel, name).click()
        sample = panel.get_by_label("Metadata sample")
        sample.fill(json.dumps(body))
        button(panel, "Check sample").click()
        expect(panel.locator("pre")).to_contain_text(expected)
        sample.fill(json.dumps({"error": {"message": "do not echo this"}}))
        button(panel, "Check sample").click()
        expect(panel.get_by_role("alert")).to_contain_text("Check the provider")
        expect(panel.get_by_role("alert")).not_to_contain_text("do not echo this")
        expect(panel.locator("pre")).to_have_count(0)
        print(name, "sample and refusal passed", flush=True)
    button(panel, "Reports").click()


def trial(pg, ref, out):
    inputs(ref)
    prepare_pg(pg, ref)
    with closing(pg.admin()) as db, db, db.cursor() as cur:
        cur.execute("alter table lab.orders rename column refund_date to payout_day")
    dsn = pg.dsn.replace("reader@", "reader:" + os.environ["PGPASSWORD"] + "@")
    seed = f"DDL={DDL!r}\nLOCAL_DSN={dsn!r}\n" + SEED + SETUP
    saved = []
    reads = []
    fingerprints = set()

    def check(page, ids, role, _, folder):
        first = folder.name == "initial"
        if role == "owner" and not first:
            pg.stop()
            pg.start()
        for target, cid in zip(["duckdb", "postgres"], ids.split(","), strict=True):
            panel = open_reports(page, cid)
            print(folder.name, role, target, flush=True)
            if role == "owner" and target == "duckdb":
                catalog_samples(panel)
            if role == "owner" and first:
                button(panel, "Map a definition").click()
                button(panel, "Load retail example").click()
                doc = (
                    saved[0]
                    if saved
                    else json.loads(
                        panel.get_by_label(
                            "Portable definition", exact=True
                        ).input_value()
                    )
                )
                mapping = json.loads(
                    panel.get_by_label("Local mapping", exact=True).input_value()
                )
                mapping["schema_name"] = "main" if not saved else "lab"
                if not saved:
                    plan = review(panel, doc, mapping)
                    expect(plan).to_contain_text("Map western")
                    expect(button(panel, "Confirm import")).to_have_count(0)
                    button(panel, "Reports").click()
                    expect(panel).to_contain_text("No definitions available")
                    button(panel, "Map a definition").click()
                mapping["groups"] = GROUPS
                if saved:
                    assert doc == saved[0]
                    incoming = json.loads(json.dumps(doc))
                    incoming["metrics"]["net_sales"]["synonyms"].append("Taken alias")
                    plan = review(panel, incoming, mapping)
                    expect(plan).to_contain_text("Missing field orders.refund_date")
                    expect(plan).to_contain_text("already in use")
                    expect(button(panel, "Confirm import")).to_have_count(0)
                    page.screenshot(path=folder / "conflicts.png")
                    mapping["tables"]["orders"]["columns"]["refund_date"] = "payout_day"
                plan = review(panel, doc, mapping)
                expect(plan).to_contain_text("new")
                fingerprints.add(plan.locator("strong").inner_text().split()[-1])
                exported = save(panel)
                assert exported == doc
                saved.append(exported)
                if target == "postgres":
                    revised = json.loads(json.dumps(exported))
                    revised["metrics"]["net_sales"]["label"] = (
                        "Revenue after posted refunds"
                    )
                    plan = review(panel, revised, mapping)
                    expect(plan).to_contain_text("higher revision")
                    expect(button(panel, "Confirm import")).to_have_count(0)
                    revised["revision"] = 2
                    plan = review(panel, revised, mapping)
                    expect(plan).to_contain_text("metrics.net_sales.label")
                    fingerprints.add(plan.locator("strong").inner_text().split()[-1])
                    page.screenshot(path=folder / "review.png")
                    assert save(panel) == revised
                    saved.append(revised)
                    doc = revised
                plan = review(panel, doc, mapping)
                expect(plan).to_contain_text("identical")
                button(panel, "Confirm import").click()
                expect(panel).to_contain_text("Already imported")
            elif role == "owner":
                expect(button(panel, "Review or export")).to_have_count(1)
                button(panel, "Review or export").click()
                current = json.loads(
                    panel.get_by_label("Portable definition", exact=True).input_value()
                )
                assert current == saved[0 if target == "duckdb" else -1]
                if target == "duckdb":
                    mapping = json.loads(
                        panel.get_by_label("Local mapping", exact=True).input_value()
                    )
                    plan = review(panel, saved[-1], mapping)
                    expect(plan).to_contain_text("metrics.net_sales.label")
                    assert save(panel) == saved[-1]
            elif role == "unauthorized":
                expect(panel).to_contain_text("No definitions available")
                expect(button(panel, "Run report")).to_have_count(0)
            else:
                expect(button(panel, "Run report")).to_have_count(1)
                expect(button(panel, "Map a definition")).to_have_count(0)
                dates = panel.locator('input[type="date"]')
                dates.nth(0).fill("2024-02-01")
                dates.nth(1).fill("2024-02-29")
                button(panel, "Run report").click()
                results = panel.get_by_test_id("portable-results")
                expect(results).to_be_visible(timeout=15000)
                expect(
                    results.locator('[data-measure="net_sales"] strong')
                ).to_have_text("$8,939.69" if role == "finance" else "$2,734.75")
                button(results, "Show source units").click()
                expect(button(results, "Show formatted values")).to_be_visible()
                values = [
                    text.split(" ")[0]
                    for text in results.locator("strong").all_inner_texts()
                ]
                button(results, "Show formatted values").click()
                expect(button(results, "Show source units")).to_be_visible()
                assert len(values) == 6
                reads.append(
                    dict(cycle=folder.name, engine=target, role=role, values=values)
                )
                print(values, flush=True)
                page.screenshot(path=folder / f"{role}-{target}.png")

    verify_signed(
        out,
        ref / "orders.csv",
        seed,
        dict.fromkeys(["owner", "finance", "regional", "unauthorized"]),
        check,
    )
    assert len(fingerprints) == 1 and len(saved) == 3 and len(reads) == 8
    (out / "reports.json").write_text(
        json.dumps(dict(exports=saved, readings=reads), indent=2)
    )
    answers = {
        r["id"]: r["value"]
        for r in json.loads((ref / "private/expected.json").read_text())
    }
    for record in reads:
        vals = list(map(Decimal, record["values"]))
        start = 1 if record["role"] == "finance" else 2
        assert vals[:5] == [answers[f"C{i:02}"] for i in range(start, 11, 2)], record
        assert abs(vals[5] - vals[0] / vals[3]) < Decimal("0.0000001")
    print(
        "Verified both exports, restricted access, both engines and roles, both boots.",
        flush=True,
    )


if __name__ == "__main__":
    ref, out = map(Path, sys.argv[1:])
    if (
        not __debug__
        or out.exists()
        or os.environ.get("PRAMANYX_DISABLE_SCHEDULERS") != "1"
        or os.environ.get("PRAMANYX_SKIP_DOTENV") != "1"
    ):
        raise SystemExit(
            "Use a fresh isolated checkout with assertions enabled and schedulers and dotenv disabled."
        )
    if not all(
        p.resolve().is_relative_to(Path("/private/tmp"))
        for p in [Path.cwd(), Path.home(), out]
    ):
        raise SystemExit("Use private scratch directories only.")
    sys.path.insert(0, str(Path("tests/unit").resolve()))
    from test_phase0_postgres import lab

    with pytest.MonkeyPatch.context() as mp, contextmanager(lab.__wrapped__)(mp) as pg:
        trial(pg, ref, out)
