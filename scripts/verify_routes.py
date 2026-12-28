"""Manual route qualification in isolated signed Google Chrome sessions."""

from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import sys

import pytest
from playwright.sync_api import expect
from benchmark_retail import DDL, SEED, inputs, prepare_pg
from verify_portable import GROUPS, SETUP, button, open_reports, review, save
from verify_reader_scope import verify_signed, PORT
from verify_catalog_paths import read


def install(panel, schema):
    button(panel, "Map a definition").click()
    button(panel, "Load retail example").click()

    def read(name):
        return json.loads(panel.get_by_label(name, exact=True).input_value())

    doc = read("Portable definition")
    mapping = read("Local mapping")
    mapping.update(schema_name=schema, groups=GROUPS)
    review(panel, doc, mapping)
    assert save(panel) == doc
    button(panel, "Reports").click()


def registration(peer, rate):
    now = datetime.now(timezone.utc)
    return dict(
        id="order_book",
        revision=1,
        peer_connection_id=peer,
        snapshot="retail_1",
        captured_at=(now - timedelta(hours=1)).isoformat(),
        expires_at=(now + timedelta(hours=2)).isoformat(),
        allow_summary=True,
        expected_bytes=2048,
        card=dict(
            source="Illustration",
            effective="2024-03-15",
            platform="0",
            statement=rate,
            egress_per_mib="0",
        ),
    )


def register(panel, profile):
    panel.get_by_label("Route registration").fill(json.dumps(profile))
    button(panel, "Save registration").click()
    expect(
        panel.get_by_role("status").filter(has_text="Registration saved.")
    ).to_be_visible()
    expect(button(panel, "Save registration")).to_be_enabled()


def trial(pg, ref, out):
    inputs(ref)
    prepare_pg(pg, ref)
    dsn = pg.dsn.replace("reader@", "reader:" + os.environ["PGPASSWORD"] + "@")
    seed = (
        f"DDL={DDL!r}\nLOCAL_DSN={dsn!r}\n"
        + SEED
        + SETUP
        + """
for role in ['finance','regional']:
    groups.add_member('default','curators','user:'+role+'@example.invalid')
"""
    )
    owners = {}
    history = {}
    audit = []
    answers = {
        r["id"]: r["value"]
        for r in json.loads((ref / "private/expected.json").read_text())
    }

    def sql(query):
        with closing(pg.admin()) as db, db, db.cursor() as cur:
            cur.execute(query)

    def check(page, ids, role, _, folder):
        first = folder.name == "initial"
        duck, postgres = ids.split(",")
        print(folder.name, role, flush=True)
        if role == "owner":
            if not first:
                pg.stop()
                pg.start()
            for cid, peer, schema, rate in [
                (duck, postgres, "main", "0.04"),
                (postgres, duck, "lab", "0.01"),
            ]:
                admin = open_reports(page, cid)
                if first:
                    install(admin, schema)
                button(admin, "Execution routes").click()
                if first:
                    register(admin, registration(peer, rate))
                else:
                    expect(admin.get_by_label("Route registration")).to_have_value(
                        json.dumps(
                            json.loads(
                                admin.get_by_label("Route registration").input_value()
                            ),
                            indent=2,
                        )
                    )
                    assert (
                        json.loads(
                            admin.get_by_label("Route registration").input_value()
                        )["peer_connection_id"]
                        == peer
                    )
                owners[cid] = admin
            return
        api = f"http://localhost:{PORT}"
        for person, old in history.items():
            rid = old["receipt"]
            item = read(page, api, "/receipt/" + rid, 200 if person == role else 404)
            if person == role:
                assert item["path"] == old["route"] and item["signature"]
            else:
                assert "path" not in item
                read(page, api, "/receipt/" + rid + "/trace", 404)
        panel = open_reports(page, duck)
        if role == "unauthorized":
            expect(panel).to_contain_text("No definitions available")
            expect(button(panel, "Execution routes")).to_have_count(0)
            return
        dates = panel.locator('input[type="date"]')
        for i, d in enumerate(["2024-02-01", "2024-02-29", "2024-03-15"]):
            dates.nth(i).fill(d)
        button(panel, "Execution routes").click()
        expect(button(panel, "Compare routes")).to_be_visible()
        expect(button(panel, "Save registration")).to_have_count(0)
        receipts = panel.get_by_test_id("route-history")
        expect(receipts).to_have_count(0 if first else 1)
        if not first:
            expect(receipts.first).to_contain_text(history[role]["receipt"])
            expect(receipts.first).to_contain_text(history[role]["route"]["selected"])
            expect(receipts.first).to_contain_text("$0.01")

        def click(name, status=200):
            with page.expect_response(
                lambda r: (
                    r.url.split("?")[0].endswith("/query/routes/" + duck)
                    and r.request.method == "POST"
                ),
                timeout=35000,
            ) as info:
                button(panel, name).click()
            res = info.value
            print(name, res.status, res.text()[:215], flush=True)
            assert res.status == status
            expect(button(panel, "Compare routes")).to_be_enabled(timeout=15000)
            return res.json()

        def compare(reason="", unknown=False):
            result = click("Compare routes")
            a, b = result["candidates"]
            assert a["current"] and a["eligible"] and a["connection"] == duck
            assert b["eligible"] == (not reason), b
            if reason:
                assert reason in b["reason"] and b["rank"] is None, b
                expect(button(panel, "Use alternative")).to_have_count(0)
            elif unknown:
                assert b["rank"] is None and b["high_usd"] is None and a["rank"] == 1
                expect(panel.get_by_test_id("route-review")).to_contain_text(
                    "Unknown price"
                )
            else:
                assert [a["rank"], b["rank"]] == [2, 1], [a, b]
            audit.append(
                dict(cycle=folder.name, role=role, comparison=result["candidates"])
            )
            return b

        def withheld(reason=None):
            result = click("Use alternative", 409)
            assert "receipt" not in result
            expect(panel.get_by_test_id("portable-results")).to_have_count(0)
            expect(receipts).to_have_count(0)
            if reason:
                assert reason in result["detail"], result
                expect(panel).to_contain_text(reason)
            audit.append(dict(held=result["detail"]))

        admin = owners[postgres]
        profile = registration(duck, "0.01")
        if role == "finance" and first:
            compare()
            register(admin, registration(duck, "0.02"))
            withheld()
            register(
                admin,
                profile
                | dict(
                    expires_at=(
                        datetime.now(timezone.utc) - timedelta(minutes=5)
                    ).isoformat()
                ),
            )
            compare("stale")
            register(admin, profile | dict(allow_summary=False))
            compare("movement")
            register(admin, profile | dict(snapshot="other"))
            compare("versions differ")
            register(admin, profile | dict(card=None))
            compare(unknown=True)
            register(admin, profile)
            sql("REVOKE SELECT ON lab.orders FROM reader")
            try:
                compare("unavailable")
            finally:
                sql("GRANT SELECT ON lab.orders TO reader")
            with closing(pg.admin()) as db, db.cursor() as cur:
                cur.execute("UPDATE lab.orders SET order_cents=order_cents+1")
                compare()
                db.commit()
            withheld("input rows differ")
            compare("input rows differ")
            sql("UPDATE lab.orders SET order_cents=order_cents-1")
            compare()
            pg.stop()
            try:
                withheld("unavailable")
            finally:
                pg.start()
        if role == "finance" and not first:
            register(admin, registration(duck, "0.02"))
        alt = compare()
        assert Decimal(alt["high_usd"]) == Decimal("0.01" if first else "0.02")
        panel.get_by_test_id("route-review").scroll_into_view_if_needed()
        page.screenshot(path=folder / f"{role}-review.png")
        alternative = (role == "finance") == first
        run = click("Use alternative" if alternative else "Use current")
        assert run["route"]["selected"] == (postgres if alternative else duck)
        assert "row_proof" not in run["columns"]
        values = list(map(lambda x: Decimal(str(x)), run["rows"][0][1:]))
        start = 1 if role == "finance" else 2
        assert values[:5] == [answers[f"C{i:02}"] for i in range(start, 11, 2)], values
        assert abs(values[5] - values[0] / values[3]) < Decimal("0.0000001")
        expect(panel.get_by_test_id("portable-results")).to_be_visible()
        expect(receipts).to_have_count(1 if first else 2)
        expect(receipts.first).to_contain_text(run["receipt"])
        signed = read(page, api, "/receipt/" + run["receipt"])
        assert signed["path"] == run["route"] and signed["signature"]
        if first:
            history[role] = run
        audit.append(dict(cycle=folder.name, role=role, run=run))
        receipts.first.scroll_into_view_if_needed()
        page.screenshot(path=folder / f"{role}-receipt.png")

    verify_signed(
        out,
        ref / "orders.csv",
        seed,
        dict.fromkeys(["owner", "finance", "regional", "unauthorized"]),
        check,
    )
    assert len([x for x in audit if "run" in x]) == 4
    (out / "routes.json").write_text(json.dumps(audit, indent=2))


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
