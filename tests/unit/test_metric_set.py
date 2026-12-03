"""Governed metrics side by side, against another period and the whole (2026-12-03, the Weekly Merchandising Review
rebuilt as a canvas by hand): revenue and return rate by category, the review week against the week before and
against the store; a weekly trend against the same weeks a year earlier."""
from __future__ import annotations

import pytest

from pramanyx.apps import metric_set as MS

# revenue by category, return rate by category — and each over the whole — for two weeks; a weekly series for a year
REVENUE = {("2026-11-22", "2026-11-29"): [["Jeans", "200"], ["Swim", "100"]],
           ("2026-11-15", "2026-11-22"): [["Jeans", "160"], ["Swim", "100"], ["Shorts", "40"]]}
RATE = {("2026-11-22", "2026-11-29"): [["Jeans", "0.12"], ["Swim", "0.09"]],
        ("2026-11-15", "2026-11-22"): [["Jeans", "0.10"], ["Swim", "0.10"]]}
RATE_ALL = {("2026-11-22", "2026-11-29"): [["0.10"]]}
WEEKLY = {("2026-11-15", "2026-11-29"): [["2026-11-15 00:00:00+00:00", "90"], ["2026-11-22 00:00:00+00:00", "150"]],
          ("2025-11-16", "2025-11-30"): [["2025-11-16 00:00:00+00:00", "60"], ["2025-11-23 00:00:00+00:00", "50"]]}
asked: list[tuple] = []


def read_one(metric, by, grain, start, end):
    asked.append((metric, tuple(by), grain, start, end))
    if metric == "revenue":
        if not by and not grain:
            return {"columns": ["revenue"], "rows": [[str(sum(float(r[1]) for r in REVENUE[(start, end)]))]], "unit": "$"}
        if grain:
            return {"columns": ["period", "revenue"], "rows": WEEKLY[(start, end)], "unit": "$", "label": "Revenue"}
        return {"columns": ["category", "revenue"], "rows": REVENUE[(start, end)], "unit": "$", "label": "Revenue"}
    if not by:
        return {"columns": ["return_rate"], "rows": RATE_ALL[(start, end)], "unit": "ratio", "label": "Return rate"}
    return {"columns": ["category", "return_rate"], "rows": RATE[(start, end)], "unit": "ratio", "label": "Return rate"}


def translate(metric, by):
    return [f"{metric}_path.category" for _ in by]


def test_metrics_side_by_side_against_the_week_before_and_the_store():
    asked.clear()
    out = MS.read({"metrics": ["revenue", "return_rate"], "by": ["product.category"], "start": "2026-11-22",
                   "end": "2026-11-29", "compare": "prior", "with_whole": True}, read_one, translate)
    rows = {r[0]: dict(zip(out["columns"], r)) for r in out["rows"]}
    jeans = rows["Jeans"]
    assert jeans["revenue"] == 200 and jeans["revenue_prior"] == 160 and jeans["revenue_change"] == pytest.approx(0.25)
    # a rate moves in points, and sits against the store's in points
    assert jeans["return_rate_change_pts"] == pytest.approx(2.0) and jeans["return_rate_vs_all_pts"] == pytest.approx(2.0)
    assert rows["Swim"]["return_rate_vs_all_pts"] == pytest.approx(-1.0)
    # an amount against the whole is its share of it
    assert jeans["revenue_share"] == pytest.approx(200 / 300)
    # a group of the week before only is not a row of this week's
    assert "Shorts" not in rows
    assert out["units"]["revenue"] == "currency:USD" and out["units"]["return_rate"] == "percent"
    assert out["units"]["return_rate_change_pts"] == "pp" and out["units"]["revenue_change"] == "percent"
    # each other metric reads the category through its own links; the whole is read without a split
    assert ("return_rate", ("return_rate_path.category",), None, "2026-11-22", "2026-11-29") in asked
    assert ("return_rate", (), None, "2026-11-22", "2026-11-29") in asked


def test_a_weekly_series_against_the_same_weeks_a_year_earlier():
    asked.clear()
    out = MS.read({"metric": "revenue", "grain": "week", "start": "2026-11-15", "end": "2026-11-29", "compare": "year"},
                  read_one, translate)
    assert out["columns"] == ["period", "revenue", "revenue_last_year", "revenue_change"]
    assert out["rows"][0][:3] == ["2026-11-15", 90.0, 60.0]       # aligned 52 weeks back: a Sunday on a Sunday
    assert out["rows"][1][3] == pytest.approx(2.0)


def test_a_comparison_needs_its_period_and_says_so():
    with pytest.raises(MS.SetRefused, match="start and end"):
        MS.read({"metric": "revenue", "compare": "prior"}, read_one, translate)
    with pytest.raises(MS.SetRefused, match="compare is one of"):
        MS.read({"metric": "revenue", "compare": "month", "start": "2026-11-01", "end": "2026-11-08"}, read_one, translate)
