"""Build a private migrated report on the actual Apps canvas in a C5 lab."""

from pathlib import Path
from contextlib import contextmanager
import os
import sys

import pytest
from playwright.sync_api import expect
from benchmark_retail import DDL, SEED, inputs, prepare_pg
from verify_portable import SETUP, button
from verify_reader_scope import verify_signed, ORIGIN
from verify_report_move import install


def create(page, cid, folder):
    tid = page.get_by_test_id
    page.goto(f"{ORIGIN}/?tab=intelligence&layer=dashboards&conn={cid}")
    tid("dashboard-new-open").click()
    button(page, "Start empty").click()
    page.get_by_label("The dashboard's name").fill("C5 net sales")
    page.get_by_label("What this dashboard is for").fill(
        "Monthly revenue after refunds"
    )
    tid("dashboard-start-empty").click()
    tid("builder-done").or_(tid("dashboard-edit")).first.wait_for()
    if tid("dashboard-edit").is_visible():
        tid("dashboard-edit").click()
    if tid("builder-open-layout").is_visible():
        tid("builder-open-layout").click()
    page.get_by_text("Modules", exact=True).first.click()
    page.locator('[data-piece="ReportView"]').click()
    grid = tid("place-layer").last
    box = grid.bounding_box()
    assert box
    print("canvas", box, flush=True)
    grid.click(position={"x": box["width"] * 0.42, "y": box["height"] * 0.32})
    if tid("piece-picker-place").is_visible():
        tid("piece-picker-place").click()
    choose = button(page, "Choose portable metric")
    if not choose.is_visible() and tid("dashboard-report-view").count():
        tid("dashboard-report-view").first.click()
    choose.click(timeout=5000)
    page.get_by_role("button", name="Monthly revenue · Net sales", exact=False).click()
    button(page, "Apply to app").click()
    expect(tid("portable-metric")).to_be_visible()
    page.screenshot(path=folder / "configuration.png")
    tid("builder-done").click()
    expect(tid("dashboard-edit")).to_be_visible(timeout=10000)
    return page.url


def trial(pg, ref, out):
    inputs(ref)
    prepare_pg(pg, ref)
    dsn = pg.dsn.replace("reader@", "reader:" + os.environ["PGPASSWORD"] + "@")
    seed = f"DDL={DDL!r}\nLOCAL_DSN={dsn!r}\n" + SEED + SETUP
    saved = []

    def check(page, ids, role, _, folder):
        cid = ids.split(",")[0]
        page.source_conn = cid
        first = folder.name == "initial"
        if role == "owner":
            if first:
                panel = install(page, cid, folder)
                button(panel, "Confirm report import").click()
                expect(panel).to_contain_text("Report installed")
            return
        try:
            if first:
                saved.append(create(page, cid, folder))
            else:
                page.goto(saved[0])
            view = page.get_by_test_id("portable-metric")
            button(view, "Run metric").click()
            expect(view.get_by_test_id("metric-value")).to_have_text("$8,939.69")
            view.locator("input").first.fill("2024-02-15")
            expect(view.get_by_test_id("metric-value")).to_have_count(0)
            button(view, "Run metric").click()
            expect(view.get_by_test_id("metric-value")).to_have_text("$4,334.11")
            print(folder.name, "full 893969 filtered 433411 cents", flush=True)
            page.screenshot(path=folder / "filtered.png")
        except Exception:
            print(page.locator("body").inner_text()[-1050:], flush=True)
            page.screenshot(path=folder / "canvas.png")
            raise

    verify_signed(
        out, ref / "orders.csv", seed, dict.fromkeys(["owner", "finance"]), check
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
