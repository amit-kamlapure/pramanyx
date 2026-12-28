"""Test process only. Serve deterministic SQL Server responses, never open a warehouse."""
from contextlib import nullcontext
from pathlib import Path

from pramanyx.api import app as app
from pramanyx.pipeline import incremental as inc
from test_native_cdc_handover import Capture

# The private test creates this marker while provisioning the synthetic source.
marker = Path("capture-fixture")
if not marker.is_file():
    raise RuntimeError("Missing disposable fixture")
restarted = marker.read_text() == "restart"
marker.write_text("restart")


class StagedCapture(Capture):
    def execute_bounded(self, label, sql, limit, *, internal=False):
        if sql == inc.native_cdc.CATALOG:
            from types import SimpleNamespace
            rows = [("dbo", "orders", "dbo_orders", "12", "2026", col, "int", "10", "0", pk)
                    for col, pk in (("id", "1"), ("amount", "0"))]
            return SimpleNamespace(rows=rows, error="", row_count=len(rows))
        reply = super().execute_bounded(label, sql, limit, internal=internal)
        if "HOLDLOCK" in sql:
            self.high += 1
            self.captured = "2026-01-01 00:00:09.000"
        if "fn_cdc_get_all_changes" in sql:
            self.floor = self.high = 22
            self.table = [(1, 50)]
        return reply


feed = StagedCapture()
if restarted:
    feed.floor = feed.high = 22
    feed.table = [(1, 50)]
inc.open_source = lambda conn: nullcontext(feed)
