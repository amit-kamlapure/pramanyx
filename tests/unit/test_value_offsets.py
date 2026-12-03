"""A day read from a canvas value, moved some days (2026-12-03: a review week ends seven days after the Sunday it begins,
and its eight weeks begin 49 days before) — the server moves it as the web does (`web/lib/dashboards/argRefs.ts`)."""
from pramanyx.dashboards import canvas_queries as CQ


def test_a_period_read_from_a_day_value_moved_some_days():
    args = {"metric": "revenue", "start": {"value_from": "week", "offset_days": -49}, "end": {"value_from": "week", "offset_days": 7}}
    out = CQ.with_cell(args, lambda n: "2026-11-22")
    assert out["start"] == "2026-10-04" and out["end"] == "2026-11-29"
    # no offset: the day as held; not a day: the value as it is
    assert CQ.with_cell({"start": {"value_from": "week"}}, lambda n: "2026-11-22")["start"] == "2026-11-22"
    assert CQ.with_cell({"by": {"value_from": "split", "offset_days": 3}}, lambda n: "brand")["by"] == "brand"
    assert CQ.with_cell(args, lambda n: None) is None
