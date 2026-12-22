"""Load 52 cumulative, synthetic weekly snapshots through Catalog and reconcile in SQL Editor."""

import argparse
import hashlib
import json
import os
from datetime import date, timedelta
from pathlib import Path
from uuid import uuid4

from playwright.sync_api import sync_playwright

from .__main__ import home
from .business import run
from .engineering import _catalog, _query_editor, _save, _sql, _tab, _upload
from .report import write

HEADER = "event_id,booked_on,received_week,kind,cents\n"


def snapshots():
    # The control ledger books events once, before the transport duplicates them.
    events = []
    total = refunds = delayed = duplicates = 0
    for week in range(1, 53):
        start = date(2024, 1, 1) + timedelta(weeks=week - 1)
        batch = [
            ("sale", start + timedelta(days=i % 7), 1200 + 11 * week + i * 3)
            for i in range(8 + week // 4 + (40 if week in (44, 45) else 0))
        ]
        if week >= 3:
            amount = 1200 + 11 * (week - 2)
            batch.append(("refund", start - timedelta(days=14), -amount))
            refunds += amount
            delayed += 1
        if week == 45:
            batch.extend([("adjustment", start, 1235), ("reversal", start, -1235)])
        for kind, day, amount in batch:
            total += amount
            events.append(f"{len(events) + 1},{day},{week},{kind},{amount}\n")
        if week % 4 == 0:
            events.append(events[-1])
            duplicates += 1
        yield (
            HEADER + "".join(events),
            [week, len(events), duplicates, delayed, refunds, total],
        )


def exercise(page, out, receipts):
    table = "rolling_" + uuid4().hex[:12]
    home(page, "http://127.0.0.1:3211/")
    run(page, 0)
    query = f"""WITH received AS (SELECT * FROM main.{table} WHERE received_week <= {{week}}),
ledger AS (SELECT DISTINCT * FROM received)
SELECT MAX(received_week) AS week, (SELECT COUNT(*) FROM received) AS imported,
  (SELECT COUNT(*) FROM received) - COUNT(*) AS duplicates,
  COUNT(*) FILTER (WHERE weekofyear(booked_on) < received_week) AS late,
  -SUM(CASE WHEN kind = 'refund' THEN cents ELSE 0 END) AS refunds_cents,
  SUM(cents) AS net_cents FROM ledger"""
    with _tab(page) as files:
        _catalog(files)
        for csv, expected in snapshots():
            week = expected[0]
            _upload(files, table, csv, replace=week > 1)
            if week == 1:
                _query_editor(page)
            _sql(page, query.format(week=week), [f"{amount:,}" for amount in expected])
            if week % 13 == 0:
                _save(page, "Weekly close " + table)
            file = out / f"W{week:02}.png"
            page.screenshot(path=file, animations="disabled")
            receipts.append(
                dict(
                    week=week,
                    table=table,
                    values=expected,
                    sha256=hashlib.sha256(file.read_bytes()).hexdigest(),
                    input_sha256=hashlib.sha256(csv.encode()).hexdigest(),
                )
            )
            write(out / "weekly.json", json.dumps(receipts, indent=2))
            print("Reconciled", *expected, flush=True)
        # Reconstruct each prior close after all late entries are present.
        for week in (13, 26, 39, 52):
            controls = receipts[week - 1]["values"]
            _sql(page, query.format(week=week), [f"{amount:,}" for amount in controls])
            page.screenshot(path=out / f"Q{week // 13}.png", animations="disabled")
            print("Reconstructed quarter", week // 13, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--isolated-demo", action="store_true", required=True)
    parser.add_argument("--chromium", default=os.getenv("YEAR_ONE_CHROMIUM"))
    parser.add_argument("--headless", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    args.out.mkdir(parents=True, exist_ok=False)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=args.headless, executable_path=args.chromium
        )
        page = browser.new_context().new_page()
        receipts = []
        try:
            exercise(page, args.out, receipts)
            if len(receipts) != 52:
                raise RuntimeError("Incomplete ledger")
        except Exception:
            page.screenshot(path=args.out / "failure.png")
            raise
        finally:
            browser.close()


if __name__ == "__main__":
    main()
