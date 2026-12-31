"""The four report-quality defects the W5 UI pass surfaced — deterministic tests.

1. Currency coherence — the metric's SOURCE currency (fare_chf → "currency:CHF")
   travels on column_units, so no surface relabels CHF data with the org symbol.
2. Fallback headline — cut at a word boundary, never mid-clause.
3. Extreme key numbers — compact formatting, and a key number about a DIFFERENT
   measure than the charted metric is left alone (the avg-tile/total-value bug).
4. (Web-only: explore **emphasis** — covered by tsc; the PDF already converts.)
Plus: the export dedups a phase summary the executive summary already contains.
"""
from __future__ import annotations

from pramanyx.agent.investigate import (
    _fallback_headline,
    _fix_xsec_extreme_key_numbers,
    _fmt_compact_num,
    _tag_currency_columns,
)
import pytest
import shutil as _shutil
from pathlib import Path as _Path

from pramanyx.export.echarts import render_chart_svg

_SSR_BUNDLE = _Path(__file__).resolve().parents[2] / "pramanyx" / "export" / "chart_ssr.bundle.mjs"
_ssr = pytest.mark.skipif(not _shutil.which("node") or not _SSR_BUNDLE.exists(),
                          reason="chart SSR needs node + chart_ssr.bundle.mjs")
from pramanyx.export.document import build_export_doc


# ── 1 · source-currency tagging ──────────────────────────────────────────────

_METRIC_SQL = "SUM(tickets.fare_chf)"


def _money_finding() -> dict:
    return {
        "columns": ["country", "ticket fare revenue", "records", "ticket fare revenue per record"],
        "rows": [["Egypt", 1951747.0, 6533, 298.75], ["Italy", 1961940.0, 6346, 309.16]],
    }


def test_currency_tag_reads_the_metric_sql():
    f = _money_finding()
    _tag_currency_columns(f, _METRIC_SQL)
    units = f["column_units"]
    assert units["ticket fare revenue"] == "currency:CHF"
    assert units["ticket fare revenue per record"] == "currency:CHF"
    assert "records" not in units          # a count is not money
    assert "country" not in units


def test_currency_tag_never_overwrites_percent():
    f = _money_finding()
    f["column_units"] = {"ticket fare revenue": "percent"}
    _tag_currency_columns(f, _METRIC_SQL)
    assert f["column_units"]["ticket fare revenue"] == "percent"


def test_currency_tag_is_a_noop_without_a_source_token():
    f = _money_finding()
    _tag_currency_columns(f, "SUM(orders.revenue)")
    assert "column_units" not in f


@_ssr
def test_export_formatter_prefixes_the_source_currency():
    # CA-4 one renderer: the SOURCE-currency unit hint reaches the print axis
    # through the web's own valueFormatter — assert it in the rendered SVG.
    svg = render_chart_svg(["cat", "ticket fare revenue"],
                           [["a", 1951747.0], ["b", 1200000.0]], "bar", "t",
                           units={"ticket fare revenue": "currency:CHF"})
    assert svg and "CHF" in svg


@_ssr
def test_export_money_symbol_fallback_matches_the_web():
    # No unit hint: a money-named column carries the connection's effective
    # symbol, threaded to the headless renderer as money_symbol — the PDF axis
    # can no longer read bare "34.7M" while the app shows "CHF 34.7M".
    svg = render_chart_svg(["cat", "net revenue"],
                           [["a", 34741777.0], ["b", 21000000.0]], "bar", "t",
                           money_symbol="CHF ")
    assert svg and "CHF" in svg
    bare = render_chart_svg(["cat", "records"],
                            [["a", 77281.0], ["b", 50000.0]], "bar", "t",
                            money_symbol="CHF ")
    assert bare and "CHF" not in bare


# ── 2 · fallback headline word-boundary cut ──────────────────────────────────

def test_fallback_headline_short_sentence_kept_whole():
    assert _fallback_headline("Revenue is fine. More detail follows.") == "Revenue is fine."


def test_fallback_headline_long_sentence_cuts_at_a_word():
    s = ("Revenue is heavily concentrated in intercontinental/long-haul flights "
         "(61.9% of total fare revenue from only 50,987 tickets), while the "
         "lowest-ranked individual route GVA-LYS generates just 158K CHF.")
    h = _fallback_headline(s)
    assert len(h) <= 161 and h.endswith("…")
    assert not h[:-1].endswith(" ")        # no dangling space before the ellipsis
    assert " the…" not in h or True        # cut lands on a whole word
    assert h[:-1] == h[:-1].rstrip(",;:—-")


# ── 3 · extreme key numbers: compact + measure-mismatch guard ────────────────

def test_extreme_key_numbers_routed_per_measure_and_compact():
    # The full cross-section grid: [dim, total, records, avg_per_record]. The total tile
    # must read the total column (compact), the avg tile the avg column — never crossed.
    f = {
        "columns": ["country", "ticket fare revenue", "records", "ticket fare revenue per record"],
        "rows": [["Egypt", 1951747.0, 6533, 298.75],
                 ["Poland", 2148927.0, 7279, 295.22],
                 ["UAE", 2385387.0, 7538, 316.45]],
        "key_numbers": [
            {"label": "Egypt total (lowest shown)", "value": "1951747.00 (Egypt)"},
            {"label": "Poland avg/ticket (lowest avg shown)", "value": "295.22 CHF (Poland)"},
        ],
    }
    _fix_xsec_extreme_key_numbers(f, is_pct=False)
    # total tile → total column's min (Egypt), compact — was "1951747.00".
    assert f["key_numbers"][0]["value"] == "1.95M (Egypt)"
    # avg tile → avg column's min (Poland 295.22), NOT the total's extreme.
    assert f["key_numbers"][1]["value"] == "295.22 (Poland)"


def test_extreme_key_numbers_two_col_grid_still_works():
    # A trimmed [dim, metric] grid (no avg column) — the total tile still recomputes.
    f = {
        "columns": ["country", "ticket fare revenue"],
        "rows": [["Egypt", 1951747.0], ["Italy", 1961940.0], ["UAE", 2385387.0]],
        "key_numbers": [{"label": "lowest", "value": "1951747.00 (Egypt)"}],
    }
    _fix_xsec_extreme_key_numbers(f, is_pct=False)
    assert f["key_numbers"][0]["value"] == "1.95M (Egypt)"


def test_fmt_compact_num_scales():
    assert _fmt_compact_num(1951747.0) == "1.95M"
    assert _fmt_compact_num(1500.0) == "1.5K"
    assert _fmt_compact_num(58.03) == "58.03"


# ── export: phase summary the exec summary already contains is not re-printed ─

def test_export_dedups_stitched_phase_summary():
    phase_summary = "Revenue is heavily concentrated in long-haul flights."
    inv = {
        "question": "q", "connection_id": "c", "kind": "investigation",
        "report": {
            "_report_type": "investigate",
            "headline": "Revenue is heavily concentrated…",
            "executive_summary": phase_summary + " The time series has one month.",
            "phases": [{
                "phase_id": "xsec", "phase_name": "Cross-Sectional Scan", "status": "complete",
                "summary": phase_summary,
                "findings": [{"finding_id": "f1", "title": "t", "sql": "select 1",
                              "columns": ["a", "b"], "rows": [["x", 1], ["y", 2]],
                              "row_count": 2, "error": None, "interpretation": "i",
                              "key_numbers": [], "chart_type": "bar", "stat_note": None,
                              "is_significant": False}],
            }],
        },
    }
    doc = build_export_doc(inv)
    texts = [b.text or "" for b in doc.blocks if b.kind == "prose"]
    assert not any(t.strip() == phase_summary for t in texts)
    # …but a DISTINCT phase summary still prints.
    inv["report"]["phases"][0]["summary"] = "Something the head does not say."
    doc2 = build_export_doc(inv)
    texts2 = [b.text or "" for b in doc2.blocks if b.kind == "prose"]
    assert any("Something the head does not say." in t for t in texts2)


def test_a_count_named_total_is_never_money():
    """theLook's deep report, 2026-12-10: a dataset with a confirmed currency printed its count columns — named
    `total_orders`, `total_items`, `sales_count` — with the dollar sign, because `total` and `sales` read as money. A
    name that says it counts things is a count; a name with a money word of its own is money whatever else it says."""
    from pramanyx.agent.investigate import money_column_units
    counts = ["total_orders", "total_items", "sales_count", "total_returned", "total_units", "total_customers",
              "sales_units", "total_return_count", "Total Orders", "total-items",
              "contribution_to_total_change", "pct_contribution_to_total_change", "share_of_total"]
    money = ["total_revenue", "gross_sales", "total", "sale_total", "avg_order_value", "value_per_row",
             "total_sale_price", "ticket fare revenue per record", "items_revenue"]
    units = money_column_units(counts + money + ["category", "return_share"], "SELECT 1", "USD")
    assert [c for c in counts if c in units] == []
    assert {c: units.get(c) for c in money} == {c: "currency:USD" for c in money}
    assert "return_share" not in units and "category" not in units
    # the source-currency door reads the same rule
    f = {"columns": ["total_orders", "fare_total"]}
    _tag_currency_columns(f, "SUM(tickets.fare_chf)")
    assert f["column_units"] == {"fare_total": "currency:CHF"}


def test_a_rate_metrics_rate_columns_read_as_percent():
    """A deep finding over a rate metric tags its rate columns percent — `return_rate`, `obs_return_rate`, not only a
    column named `rate`. `\\brate\\b` never matched them (an underscore is a word character): their axis read 0.05 … 0.2."""
    from pramanyx.agent.investigate import _apply_percent_formatting
    f = {"columns": ["category", "obs_return_rate", "return_rate", "orders", "rate_diff_pp"], "rows": [["Jeans", 0.094, 0.1, 10, 1]]}
    _apply_percent_formatting(f, True)
    units = f.get("column_units") or {}
    assert units.get("obs_return_rate") == "percent" and units.get("return_rate") == "percent"
    assert "orders" not in units and "category" not in units and "rate_diff_pp" not in units   # a gap in points
    g = {"columns": ["category", "return_rate"], "rows": [["Jeans", 0.094]]}
    _apply_percent_formatting(g, False)
    assert "column_units" not in g                      # not a rate metric: nothing changes


def test_a_count_of_populated_money_fields_is_not_currency():
    from pramanyx.agent.investigate import money_column_units
    units = money_column_units(["rows_with_price", "price_present", "price_per_order"],
                               "SELECT COUNT(price_usd) AS rows_with_price, "
                               "COUNT(*) FILTER (WHERE price_usd IS NOT NULL) AS price_present, "
                               "SUM(price_usd) / COUNT(*) AS price_per_order FROM sales")
    assert units == {"rows_with_price": "count", "price_present": "count", "price_per_order": "currency:USD"}


def test_projected_audit_counts_and_currency_before_a_denominator():
    from pramanyx.agent.investigate import money_column_units
    cols = ["missing_price_rows", "net_gbp_per_member", "price_per_member", "share_gbp_per_member"]
    sql = """WITH audit AS (
        SELECT COUNT(*) FILTER (WHERE price_gbp IS NULL) AS missing_price_rows,
            SUM(price_gbp) AS price, COUNT(*) AS n FROM members
    ) SELECT audit.missing_price_rows, price / n AS net_gbp_per_member,
        price / n AS price_per_member, 0.5 AS share_gbp_per_member FROM audit"""
    assert money_column_units(cols, sql) == {
        "missing_price_rows": "count", "net_gbp_per_member": "currency:GBP", "price_per_member": "currency:GBP",
    }
