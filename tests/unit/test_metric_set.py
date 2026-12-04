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
    assert out["units"]["revenue"] == "currency:USD" and out["units"]["return_rate"] == "ratio"
    assert out["units"]["return_rate_change_pts"] == "pp" and out["units"]["revenue_change"] == "ratio"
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


def test_an_object_query_beside_the_period_before():
    """Fulfilment Ops Command on a canvas (2026-12-03): orders placed in November against October, by centre."""
    from datetime import timedelta
    shift = MS.shift_of("prior", "2026-11-02", "2026-12-02")
    assert shift == timedelta(days=30) and MS.back_period("2026-11-02", "2026-12-02", shift) == ("2026-10-03", "2026-11-02")
    now = {"columns": ["centre", "orders"], "rows": [["Memphis", "120"], ["Chicago", "80"]]}
    back = {"columns": ["centre", "orders"], "rows": [["Memphis", "100"], ["Houston", "40"]]}
    out = MS.compared(now, back, 1, False, "prior", shift)
    assert out["columns"] == ["centre", "orders", "orders_prior", "orders_change"]
    rows = {r[0]: r for r in out["rows"]}
    assert rows["Memphis"][2:] == [100.0, pytest.approx(0.2)]
    assert rows["Chicago"][2:] == [None, None]                  # no October row: nothing to move from
    assert "Houston" not in rows and out["units"]["orders_change"] == "ratio"
    # one row, no groups: the headline figure
    one = MS.compared({"columns": ["orders"], "rows": [["30"]]}, {"columns": ["orders"], "rows": [["24"]]}, 0, False, "prior", shift)
    assert one["rows"] == [["30", 24.0, 0.25]]
    with pytest.raises(MS.SetRefused, match="start and end"):
        MS.shift_of("prior", "", "2026-12-02")


def test_a_metric_its_groups_reach_only_across_many_is_read_group_by_group():
    """A centre's on-time rate (2026-12-03): an order reaches its centres through its lines, so it is never grouped by
    the centre — each order would count once per line. It is read once per centre, kept to the orders it shipped."""
    seen: list = []

    def read(metric, by, grain, start, end, filters=None):
        seen.append((metric, tuple(by), tuple((f["path"], f["value"]) for f in filters or [])))
        if metric == "return_rate":
            return {"columns": ["name", "return_rate"], "rows": [["Memphis", "0.1"], ["Chicago", "0.2"]], "unit": "ratio"}
        centre = (filters or [{}])[0].get("value")
        return {"columns": ["dispatch_on_time_rate"], "rows": [[{"Memphis": "0.9", "Chicago": "0.8"}[centre]]], "unit": "ratio"}

    def translate(metric, by):
        return {"each": ["order_to_order_item.order_item_to_inventory_item.stored_at.name"]}

    out = MS.read({"metrics": ["return_rate", "dispatch_on_time_rate"], "by": ["order_item_to_inventory_item.stored_at.name"]},
                  read, translate)
    rows = {r[0]: dict(zip(out["columns"], r)) for r in out["rows"]}
    assert rows["Memphis"]["dispatch_on_time_rate"] == 0.9 and rows["Chicago"]["dispatch_on_time_rate"] == 0.8
    assert ("dispatch_on_time_rate", (), (("order_to_order_item.order_item_to_inventory_item.stored_at.name", "Chicago"),)) in seen


def test_a_metric_read_group_by_group_starts_as_the_first_metric_answers_never_after_the_rest():
    """2026-12-03, the user: the Fulfilment ops map took ~32 s — ten centres' two order rates read in waves, only after
    the set's other reads had all answered. They start the moment the first metric answers, beside a slower read still on
    its way, and every centre's read goes out at once."""
    import threading
    import time
    slow_done = threading.Event()
    started: dict = {}

    def read(metric, by, grain, start, end, filters=None):
        started[(metric, (filters or [{}])[0].get("value"))] = time.monotonic()
        if metric == "units_sold":
            return {"columns": ["name", "units_sold"], "rows": [[f"C{i}", "1"] for i in range(10)]}
        if metric == "return_rate":                     # slow: the per-centre reads must not wait for it
            time.sleep(0.6)
            slow_done.set()
            return {"columns": ["name", "return_rate"], "rows": [[f"C{i}", "0.1"] for i in range(10)], "unit": "ratio"}
        assert not slow_done.is_set(), "a per-centre read waited for the set's slow read"
        time.sleep(0.2)
        return {"columns": ["dispatch_on_time_rate"], "rows": [["0.9"]], "unit": "ratio"}

    def translate(metric, by):
        return by if metric == "return_rate" else {"each": ["order_to_order_item.order_item_to_inventory_item.stored_at.name"]}

    t0 = time.monotonic()
    out = MS.read({"metrics": ["units_sold", "return_rate", "dispatch_on_time_rate"], "by": ["stored_at.name"]}, read, translate)
    assert len(out["rows"]) == 10 and time.monotonic() - t0 < 1.0     # 0.6 s slow read beside one 0.2 s wave, not after it
    per_centre = [t for (m, c), t in started.items() if m == "dispatch_on_time_rate"]
    assert len(per_centre) == 10 and max(per_centre) - min(per_centre) < 0.15   # all ten in one wave


def test_a_percent_kept_of_100_is_read_as_the_fraction_every_rate_is():
    """2026-12-03, Metrics rebuilt as a canvas: a gross margin kept as 51.9 (``percent 0-100``) was written 5,186% and its
    move of 0.05 points against the month before as 5.37 points."""
    margin = {("2026-11-01", "2026-12-01"): "51.86", ("2026-10-02", "2026-11-01"): "51.91"}

    def one(metric, by, grain, start, end):
        return {"columns": [metric], "rows": [[margin[(start, end)]]], "unit": "percent 0-100", "label": "Gross margin"}
    out = MS.read({"metrics": ["gross_margin"], "start": "2026-11-01", "end": "2026-12-01", "compare": "prior"}, one, translate)
    row = dict(zip(out["columns"], out["rows"][0]))
    assert row["gross_margin"] == pytest.approx(0.5186) and row["gross_margin_prior"] == pytest.approx(0.5191)
    assert row["gross_margin_change_pts"] == pytest.approx(-0.05)
    assert out["units"]["gross_margin"] == "ratio" and out["units"]["gross_margin_change_pts"] == "pp"
    assert MS.as_fraction("0.25", "ratio 0..1") == 0.25 and MS.as_fraction("12", "percent 0-100") == pytest.approx(0.12)


def test_a_set_says_every_statement_it_ran_each_under_what_it_reads():
    """2026-12-03: a canvas's metric query showed no SQL in the Data tab — the set ran a statement a metric and said none."""
    def one(metric, by, grain, start, end):
        return {"columns": [metric], "rows": [["1"]], "unit": "$", "label": metric.title(), "dialect": "bigquery",
                "sql": f"SELECT SUM(x) AS {metric} FROM t WHERE d >= '{start}'"}
    out = MS.read({"metrics": ["revenue", "units"], "start": "2026-11-01", "end": "2026-12-01", "compare": "prior"}, one, translate)
    assert out["dialect"] == "bigquery"
    assert out["sql"].count("SELECT") == 4 and out["sql"].endswith(";")
    assert "-- Revenue, the period\nSELECT SUM(x) AS revenue FROM t WHERE d >= '2026-11-01'" in out["sql"]
    assert "-- Units, the period before\nSELECT SUM(x) AS units FROM t WHERE d >= '2026-10-02'" in out["sql"]
    assert "sql" not in MS.read({"metrics": ["revenue"]}, lambda *a: {"columns": ["revenue"], "rows": [["1"]], "unit": ""}, translate)


def test_the_join_guard_measures_a_pair_once_and_keeps_only_a_measurement():
    """2026-12-03, app speed: the join guard probed both directions of every join of every statement with nothing kept —
    a canvas's Centres read ran ~250 BigQuery probe jobs per open. A measured overlap is kept a few minutes per
    connection; a probe that failed runs again."""
    from pramanyx.sql import join_guard as JG

    class Conn:
        _connection_id = "c1"
    calls: list[int] = []
    probe = lambda: calls.append(1) or 0.97  # noqa: E731
    assert JG._OVERLAPS.read(Conn(), ("stored", "a", "x", "b", "y"), probe) == 0.97
    assert JG._OVERLAPS.read(Conn(), ("stored", "a", "x", "b", "y"), probe) == 0.97 and len(calls) == 1
    other = type("Other", (), {"_connection_id": "c2"})()
    JG._OVERLAPS.read(other, ("stored", "a", "x", "b", "y"), probe)
    assert len(calls) == 2, "another connection measures its own"
    failing: list[int] = []
    JG._OVERLAPS.read(Conn(), ("stored", "p", "q", "r", "s"), lambda: failing.append(1) or None)
    JG._OVERLAPS.read(Conn(), ("stored", "p", "q", "r", "s"), lambda: failing.append(1) or None)
    assert len(failing) == 2, "a failed probe is not kept"


@pytest.mark.parametrize("names, kept", [(["Memphis", "Chicago"], 1), (["Memphis", "Memphis"], 3)])
def test_a_group_its_name_alone_names_is_kept_to_its_name(names, kept):
    """2026-12-03, app speed: a map's centres are grouped by name, latitude and longitude; each centre's read was kept to
    all three — three joins, and a float matched exactly. Where every name is its own centre's, the name alone keeps it;
    where two share a name, all three still do."""
    seen: list = []
    lat = {0: "35.1", 1: "41.8"}

    def read(metric, by, grain, start, end, filters=None):
        seen.append(len(filters or []))
        if metric == "return_rate":
            return {"columns": ["name", "latitude", "longitude", "return_rate"],
                    "rows": [[n, lat[i], "-90.0", "0.1"] for i, n in enumerate(names)], "unit": "ratio"}
        return {"columns": ["dispatch_on_time_rate"], "rows": [["0.9"]], "unit": "ratio"}

    def translate(metric, by):
        return {"each": [f"c.{p}" for p in ("name", "latitude", "longitude")]}

    MS.read({"metrics": ["return_rate", "dispatch_on_time_rate"], "by": ["c.name", "c.latitude", "c.longitude"]}, read, translate)
    assert seen[1:] and set(seen[1:]) == {kept}
