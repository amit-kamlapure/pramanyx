"""Funnels and cohorts worked out where the rows live (`semantic/journeys.py`; the user, 2026-12-02: "Build the funnel and
cohort primitives").

Each answer is checked against the same question answered a second, independent way: in plain Python over every raw row
of the sample store, with the rules the module states. A statement that only runs proves nothing; one that agrees with
the rows, on every cell, does.
"""
from __future__ import annotations

import copy
import json
import random
import shutil
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

import duckdb
import pytest

from pramanyx.db.connection import open_connection
from pramanyx.demo.setup import _seed_ecommerce
from pramanyx.semantic import journeys as J
from pramanyx.semantic.object_query import ObjectQueryRefused
from pramanyx.ontology.models import OntologyGraph

CONN = "journeys-t"
GRAPH = Path(__file__).resolve().parents[2] / "evals" / "ablation_samples_ecommerce_ontology_measured.json"
STEPS = ["home", "product", "cart", "purchase"]
SOURCES = ["Search", "Email", "Organic"]


def _events() -> list[tuple]:
    """Sessions through a store, in an order a funnel must read with care: most go home → product → cart → purchase and
    stop somewhere, some reach the cart BEFORE the product, some repeat a step, a few have two rows at the same moment."""
    rnd = random.Random(7)
    out, eid = [], 0
    start = datetime(2026, 9, 1)
    for s in range(600):
        t = start + timedelta(minutes=rnd.randrange(0, 60 * 24 * 60))
        source = SOURCES[s % 3]
        path = ["home"]
        for step in STEPS[1:]:
            if rnd.random() < 0.62:
                path.append(step)
            else:
                break
        if rnd.random() < 0.08 and len(path) >= 3:
            path[1], path[2] = path[2], path[1]                       # the cart before the product
        if rnd.random() < 0.1:
            path.insert(1, "product")                                 # a step seen twice
        for i, step in enumerate(path):
            if not (i and rnd.random() < 0.03):                      # now and then, two rows at one moment
                t = t + timedelta(seconds=rnd.randrange(5, 3600))
            eid += 1
            out.append((eid, f"S{s:04d}", step, t, source))
    return out


@pytest.fixture(scope="module")
def raw(tmp_path_factory):
    """The sample store with web events added, and every order and event in it — read straight from the file."""
    path = tmp_path_factory.mktemp("journeys") / "samples.duckdb"
    con = duckdb.connect(str(path))
    _seed_ecommerce(con)
    con.execute("CREATE TABLE ecommerce.events (event_id BIGINT, session_id VARCHAR, event_type VARCHAR, "
                "created_at TIMESTAMP, traffic_source VARCHAR)")
    events = _events()
    con.executemany("INSERT INTO ecommerce.events VALUES (?, ?, ?, ?, ?)", events)
    orders = con.execute("SELECT customer_id, status, order_date, total_amount FROM ecommerce.orders").fetchall()
    con.close()
    return path, orders, events


def _prop(name, data_type, semantic_type, key=False):
    return {"name": name, "display_name": name, "data_type": data_type, "semantic_type": semantic_type,
            "description": name, "is_primary_key": key, "is_foreign_key": False, "is_nullable": False}


@pytest.fixture(scope="module")
def graph():
    """The sample graph, with the web events declared as an entity of their own."""
    doc = json.loads(GRAPH.read_text())
    event = copy.deepcopy(doc["entities"]["Review"])
    event.update({"id": "Event", "display_name": "Event", "description": "A visitor's step on the store's site.",
                  "source_tables": ["events"], "identity_key": "event_id", "created_at_col": "created_at",
                  "segments": {}, "properties": {
                      "event_id": _prop("event_id", "BIGINT", "key", key=True),
                      "session_id": _prop("session_id", "VARCHAR", "key"),
                      "event_type": _prop("event_type", "VARCHAR", "dimension"),
                      "created_at": _prop("created_at", "TIMESTAMP", "timestamp"),
                      "traffic_source": _prop("traffic_source", "VARCHAR", "dimension")}})
    for k in ("relationships", "links", "metrics"):
        if isinstance(event.get(k), list):
            event[k] = []
    doc["entities"]["Event"] = event
    return OntologyGraph.model_validate(doc)


@pytest.fixture(scope="module")
def db(raw):
    conn = open_connection("duckdb", str(raw[0]), schema_name="ecommerce", connection_id=CONN)
    yield conn
    conn.close()


def _run(db, sql):
    result = db.execute("journeys-test", sql)
    assert not result.error, result.error
    assert int(result.row_count or 0) <= len(result.rows), "the read was cut"
    return list(result.columns), list(result.rows)


def _moment(v):
    return v if isinstance(v, datetime) else datetime.combine(v, datetime.min.time())


def _funnel_by_hand(events, steps, start, end, within_hours=None, by=None):
    """Journeys = sessions; each enters at its first steps[0] in [start, end); reaches step k at the first steps[k]
    strictly after it reached step k-1 (within the window of entering, else before end). Split by the entering row."""
    lo, hi = datetime.fromisoformat(start), datetime.fromisoformat(end)
    reach_hi = hi + timedelta(hours=within_hours) if within_hours else hi
    sessions = defaultdict(list)
    for _, sid, step, t, source in events:
        if lo <= t < reach_hi and step in steps:
            sessions[sid].append((t, step, source))
    counts: dict = defaultdict(lambda: [0] * len(steps))
    for rows in sessions.values():
        firsts = [r for r in rows if r[1] == steps[0] and r[0] < hi]
        if not firsts:
            continue
        t1 = min(r[0] for r in firsts)
        label = min(r[2] for r in firsts if r[0] == t1) if by else None
        prev = t1
        counts[label][0] += 1
        for k in range(1, len(steps)):
            later = [r[0] for r in rows if r[1] == steps[k] and r[0] > prev
                     and (not within_hours or (r[0] - t1).total_seconds() <= within_hours * 3600)]
            if not later:
                break
            prev = min(later)
            counts[label][k] += 1
    return dict(counts) if by else counts[None]


def _span(orders):
    moments = sorted(_moment(t) for _, _, t, _ in orders)
    return moments[0], moments[-1]


def _range(events):
    moments = sorted(e[3] for e in events)
    return moments[0].date().isoformat(), (moments[-1].date() + timedelta(days=1)).isoformat()


def test_a_funnel_counts_each_step_reached_in_order_exactly_as_the_rows_say(graph, db, raw):
    events = raw[2]
    start, end = _range(events)
    compiled = J.compile_funnel({"object_type": "Event", "journey": "session_id", "step": "event_type", "steps": STEPS,
                                 "start": start, "end": end}, graph)
    columns, rows = _run(db, compiled.sql)
    _, timing = _run(db, compiled.timing_sql)
    shaped = J.shape_funnel(compiled, columns, rows, timing)
    expected = _funnel_by_hand(events, STEPS, start, end)
    assert [r[2] for r in shaped["rows"]] == expected, (shaped["rows"], expected)
    assert expected[0] > expected[1] > expected[2] > expected[3] > 0, "the sample must drop at every step"
    f = shaped["funnel"]
    assert f["entered"] == expected[0] and f["converted"] == expected[-1]
    assert f["conversion"] == round(expected[-1] / expected[0], 6)
    assert f["biggest_drop"]["from"] in STEPS and f["median_minutes_to_convert"] is not None
    assert shaped["rows"][1][3] == round(expected[1] / expected[0], 6) and shaped["rows"][2][4] == round(expected[2] / expected[1], 6)
    # in order is not "ever": counting each step anywhere in the session gives more — the cart reached before the product
    anywhere = len({e[1] for e in events if e[2] == "cart"})
    assert expected[2] < anywhere


def test_a_funnel_range_counts_journeys_that_entered_in_it(graph, db, raw):
    events = raw[2]
    compiled = J.compile_funnel({"object_type": "Event", "journey": "session_id", "step": "event_type", "steps": STEPS,
                                 "start": "2026-09-15", "end": "2026-10-15"}, graph)
    shaped = J.shape_funnel(compiled, *_run(db, compiled.sql))
    assert [r[2] for r in shaped["rows"]] == _funnel_by_hand(events, STEPS, "2026-09-15", "2026-10-15")


def test_a_funnel_split_adds_back_to_the_whole_and_a_window_only_ever_narrows_it(graph, db, raw):
    events = raw[2]
    start, end = _range(events)
    base = {"object_type": "Event", "journey": "session_id", "step": "event_type", "steps": STEPS, "start": start, "end": end}
    whole_c = J.compile_funnel(base, graph)
    whole = J.shape_funnel(whole_c, *_run(db, whole_c.sql))
    split_c = J.compile_funnel({**base, "by": "traffic_source"}, graph)
    split = J.shape_funnel(split_c, *_run(db, split_c.sql))
    assert split["columns"][0] == "traffic_source"
    by_hand = _funnel_by_hand(events, STEPS, start, end, by="traffic_source")
    for source, counts in by_hand.items():
        assert [r[3] for r in split["rows"] if r[0] == source] == counts, source
    for i, step in enumerate(STEPS):
        assert sum(r[3] for r in split["rows"] if r[2] == step) == whole["funnel"]["by_step"][i]["journeys"]
    windowed_c = J.compile_funnel({**base, "within_hours": 1}, graph)
    windowed = J.shape_funnel(windowed_c, *_run(db, windowed_c.sql))
    assert [r[2] for r in windowed["rows"]] == _funnel_by_hand(events, STEPS, start, end, within_hours=1)
    assert all(w[2] <= a[2] for w, a in zip(windowed["rows"], whole["rows"]))
    assert windowed["rows"][-1][2] < whole["rows"][-1][2], "an hour must cut some journeys the sample spreads over hours"


def test_a_funnel_refuses_what_it_cannot_answer_in_words(graph):
    with pytest.raises(ObjectQueryRefused, match="start .* and end"):
        J.compile_funnel({"object_type": "Event", "journey": "session_id", "step": "event_type", "steps": ["a", "b"]}, graph)
    with pytest.raises(ObjectQueryRefused, match="named once"):
        J.compile_funnel({"object_type": "Event", "journey": "session_id", "step": "event_type", "steps": ["a", "a"],
                          "start": "2025-01-01", "end": "2025-02-01"}, graph)
    with pytest.raises(ObjectQueryRefused):
        J.compile_funnel({"object_type": "Event", "journey": "session_id", "step": "no_such_property", "steps": ["a", "b"],
                          "start": "2025-01-01", "end": "2025-02-01"}, graph)


def _month(d):
    return date(d.year, d.month, 1)


def _months(a, b):
    return (b.year - a.year) * 12 + b.month - a.month


def test_a_cohort_follows_each_customer_from_their_first_month_exactly_as_the_rows_say(graph, db, raw):
    orders = raw[1]
    first, last = _span(orders)
    end = (_month(first.date()) + timedelta(days=200)).replace(day=1).isoformat()   # the first six months' cohorts
    cohorts, periods = 6, 5
    compiled = J.compile_cohort({"object_type": "Order", "key": "customer_id", "time": "order_date", "grain": "month",
                                 "cohorts": cohorts, "periods": periods, "end": end,
                                 "measures": [{"agg": "count", "name": "orders"},
                                              {"agg": "sum", "path": "total_amount", "name": "spend"}]}, graph)
    shaped = J.shape_cohort(compiled, *_run(db, compiled.sql))
    # by hand: each customer's first month over ALL their orders; then who ordered, how often and how much, month by month
    firsts = {}
    for c, _, t, _ in orders:
        m = _month(_moment(t).date())
        firsts[c] = min(firsts.get(c, m), m)
    cell_members, cell_orders, cell_spend = defaultdict(set), defaultdict(int), defaultdict(float)
    for c, _, t, amount in orders:
        idx = _months(firsts[c], _month(_moment(t).date()))
        cell_members[(firsts[c], idx)].add(c)
        cell_orders[(firsts[c], idx)] += 1
        cell_spend[(firsts[c], idx)] += float(amount or 0)
    col = {name: i for i, name in enumerate(shaped["columns"])}
    checked = 0
    for r in shaped["rows"]:
        key = (date.fromisoformat(r[col["cohort"]]), r[col["period_index"]])
        if r[col["young"]]:
            assert r[col["members"]] is None and r[col["share"]] is None, "a young cell says so, with no value"
            continue
        assert r[col["members"]] == len(cell_members.get(key, ())), (r, key)
        assert r[col["orders"]] == cell_orders.get(key, 0)
        assert abs(r[col["spend"]] - cell_spend.get(key, 0.0)) < 1e-6
        size = len(cell_members.get((key[0], 0), ()))
        assert r[col["cohort_members"]] == size
        if size:
            assert r[col["share"]] == round(len(cell_members.get(key, ())) / size, 6)
        checked += 1
    assert checked >= cohorts, "the sample must reach real cells"
    assert len({r[col["cohort"]] for r in shaped["rows"]}) == cohorts
    assert all(r[col["period_index"]] <= periods for r in shaped["rows"])
    # month 0 is every member of its cohort
    assert all(r[col["share"]] == 1.0 for r in shaped["rows"] if r[col["period_index"]] == 0 and r[col["cohort_members"]])
    assert shaped["cohort"]["data_ends"] == last.date().isoformat()
    # cohorts after the customers began have no members — and still an end to the data: their cells are not "young"
    late = J.compile_cohort({"object_type": "Order", "key": "customer_id", "time": "order_date", "cohorts": 3,
                             "periods": 2, "end": "2024-10-01"}, graph)
    later = J.shape_cohort(late, *_run(db, late.sql))
    assert later["cohort"]["data_ends"] == last.date().isoformat()
    assert all(r[3] == 0 for r in later["rows"])
    # and a cell after the data's last month IS young, with no value — never zero
    edge = J.compile_cohort({"object_type": "Order", "key": "customer_id", "time": "order_date", "cohorts": 2,
                             "periods": 3, "end": (last.date() + timedelta(days=1)).isoformat()}, graph)
    edged = J.shape_cohort(edge, *_run(db, edge.sql))
    young = [r for r in edged["rows"] if r[-1]]
    assert young and all(date.fromisoformat(r[2]) > _month(last.date()) or not edged["cohort"]["last_period_finished"]
                         for r in young) and all(r[4] is None for r in young)


def test_a_cohort_running_value_per_member_is_the_sum_of_the_months_so_far(graph, db, raw):
    first, last = _span(raw[1])
    compiled = J.compile_cohort({"object_type": "Order", "key": "customer_id", "time": "order_date", "cohorts": 3,
                                 "periods": 4, "end": (last.date() + timedelta(days=1)).isoformat(),
                                 "measures": [{"agg": "sum", "path": "total_amount", "name": "spend"}]}, graph)
    shaped = J.shape_cohort(compiled, *_run(db, compiled.sql))
    col = {name: i for i, name in enumerate(shaped["columns"])}
    by_cohort = defaultdict(list)
    for r in shaped["rows"]:
        if not r[col["young"]]:
            by_cohort[r[col["cohort"]]].append(r)
    for rows in by_cohort.values():
        running = 0.0
        for r in rows:
            running += r[col["spend_per_member"]] or 0
            assert abs((r[col["spend_per_member_to_date"]] or 0) - running) < 1e-4


def test_a_cohort_refuses_what_it_cannot_add_up(graph):
    with pytest.raises(ObjectQueryRefused, match="count or a sum"):
        J.compile_cohort({"object_type": "Order", "key": "customer_id", "time": "order_date",
                          "measures": [{"agg": "avg", "path": "total_amount", "name": "aov"}]}, graph)
    with pytest.raises(ObjectQueryRefused, match="at most 480"):
        J.compile_cohort({"object_type": "Order", "key": "customer_id", "time": "order_date", "cohorts": 36,
                          "periods": 36}, graph)


def test_seconds_between_is_each_declared_engines_own_or_said_missing():
    from pramanyx.connectors.declarations import by_dialect
    declared = by_dialect()
    written = [d for d, e in declared.items() if e.seconds_between]
    assert {"duckdb", "bigquery", "postgres", "snowflake"} <= set(written)
    for d in written:
        assert "{a}" not in J.seconds_between("x", "y", d) and "x" in J.seconds_between("x", "y", d), d
    missing = [d for d, e in declared.items() if not e.seconds_between]
    assert all(J.seconds_between("x", "y", d) is None for d in missing)


def test_a_page_a_canvas_and_a_view_ask_for_a_funnel_and_a_cohort_through_the_one_door(graph, db, raw, monkeypatch):
    """`apps/calls.dispatch` — the door a custom app's page, a canvas's query and a query view all go through."""
    from pramanyx.apps import calls
    monkeypatch.setattr("pramanyx.routers.objects._served_graph", lambda conn, schema: graph)
    monkeypatch.setattr("pramanyx.routers.objects._open_scoped", lambda conn, schema, g: _Kept(db))
    monkeypatch.setattr("pramanyx.routers.objects._accepted_edits", lambda conn: [])
    monkeypatch.setattr("pramanyx.semantic.object_query.keyed_metrics_for", lambda conn, schema=None: [])
    events = raw[2]
    start, end = _range(events)
    out = calls.dispatch(CONN, "funnel", {"object_type": "Event", "journey": "session_id", "step": "event_type",
                                          "steps": STEPS, "start": start, "end": end})
    assert out["ok"], out
    r = out["result"]
    assert r["columns"][:3] == ["step_index", "step", "journeys"] and "WITH base AS" in r["sql"]
    assert [row[2] for row in r["rows"]] == _funnel_by_hand(events, STEPS, start, end)
    assert r["funnel"]["entered"] == r["rows"][0][2]
    out = calls.dispatch(CONN, "cohort", {"object_type": "Order", "key": "customer_id", "time": "order_date",
                                          "cohorts": 3, "periods": 3, "end": "2023-04-01"})
    assert out["ok"], out
    assert out["result"]["cohort"]["grain"] == "month" and out["result"]["rows"]
    refused = calls.dispatch(CONN, "cohort", {"object_type": "Order", "key": "customer_id", "time": "order_date",
                                              "measures": [{"agg": "avg", "path": "total_amount", "name": "aov"}]})
    assert not refused["ok"] and "count or a sum" in refused["error"]


class _Kept:
    """The test's connection, lent to the door without the door closing it."""
    def __init__(self, db):
        self._db = db

    def __getattr__(self, name):
        return getattr(self._db, name)

    def close(self):
        pass


def test_an_argument_a_funnel_or_a_cohort_does_not_know_is_refused_by_name(graph):
    with pytest.raises(ObjectQueryRefused, match="limit"):
        J.compile_funnel({"object_type": "Event", "journey": "session_id", "step": "event_type", "steps": STEPS,
                          "start": "2026-09-01", "end": "2026-10-01", "limit": 1000}, graph)
    with pytest.raises(ObjectQueryRefused, match="periodz"):
        J.compile_cohort({"object_type": "Order", "key": "customer_id", "periodz": 3}, graph)


def test_a_cohort_says_why_its_empty_cells_are_empty(graph, db, raw):
    _, last = _span(raw[1])
    edge = J.compile_cohort({"object_type": "Order", "key": "customer_id", "time": "order_date", "cohorts": 2,
                             "periods": 3, "end": (last.date() + timedelta(days=1)).isoformat()}, graph)
    shaped = J.shape_cohort(edge, *_run(db, edge.sql))
    young = sum(1 for r in shaped["rows"] if r[-1])
    assert young and shaped["said"] and f"{young} cell" in shaped["said"][0] and "left empty" in shaped["said"][0]


def test_shares_are_written_as_shares_and_a_summed_measure_in_its_own_unit(graph, db, raw):
    events = raw[2]
    start, end = _range(events)
    f = J.compile_funnel({"object_type": "Event", "journey": "session_id", "step": "event_type", "steps": STEPS,
                          "start": start, "end": end}, graph)
    assert J.shape_funnel(f, *_run(db, f.sql))["units"] == {"of_entered": "ratio", "of_previous": "ratio",
                                                            "lost_from_previous": "ratio"}
    c = J.compile_cohort({"object_type": "Order", "key": "customer_id", "time": "order_date", "cohorts": 2, "periods": 2,
                          "end": "2023-03-01", "measures": [{"agg": "sum", "path": "total_amount", "name": "spend"},
                                                            {"agg": "count", "name": "orders"}]}, graph)
    units = J.shape_cohort(c, *_run(db, c.sql))["units"]
    assert units["share"] == "ratio" and "orders" not in units


def test_who_is_in_one_cell_is_exactly_the_customers_the_rows_say(graph, db, raw):
    """2026-12-02: a page paged a month's every order to find who came back; the cohort says it itself."""
    orders = raw[1]
    firsts, spend = {}, defaultdict(float)
    for c, _, t, _ in orders:
        m = _month(_moment(t).date())
        firsts[c] = min(firsts.get(c, m), m)
    cohort = sorted(set(firsts.values()))[0]
    idx = 3
    at = _month(date(cohort.year + (cohort.month - 1 + idx) // 12, (cohort.month - 1 + idx) % 12 + 1, 1))
    by_hand = set()
    for c, _, t, amount in orders:
        if firsts[c] == cohort and _month(_moment(t).date()) == at:
            by_hand.add(c)
            spend[c] += float(amount or 0)
    assert by_hand, "the sample must reach the cell"
    compiled = J.compile_cohort({"object_type": "Order", "key": "customer_id", "time": "order_date",
                                 "measures": [{"agg": "sum", "path": "total_amount", "name": "spend"}],
                                 "members": {"cohort": cohort.isoformat(), "period_index": idx}}, graph)
    shaped = J.shape_members(compiled, *_run(db, compiled.sql))
    assert shaped["columns"] == ["customer_id", "spend", "last_seen"]
    assert {r[0] for r in shaped["rows"]} == by_hand
    for r in shaped["rows"]:
        assert abs(r[1] - spend[r[0]]) < 1e-6
    spends = [r[1] for r in shaped["rows"]]
    assert spends == sorted(spends, reverse=True), "the largest first"
    assert shaped["cohort"]["members_of"] == {"cohort": cohort.isoformat(), "period_index": idx, "period": at.isoformat(),
                                              "grain": "month"}
    # the table's own cell says the same count
    table = J.compile_cohort({"object_type": "Order", "key": "customer_id", "time": "order_date", "cohorts": 1,
                              "periods": idx, "end": (cohort + timedelta(days=40)).replace(day=1).isoformat()}, graph)
    cells = J.shape_cohort(table, *_run(db, table.sql))
    cell = next(r for r in cells["rows"] if r[0] == cohort.isoformat() and r[1] == idx)
    assert cell[4] == len(by_hand)


def test_a_cell_read_from_the_canvas_values_is_asked_with_them_and_waits_while_one_holds_nothing():
    from pramanyx.dashboards import canvas_queries as CQ
    from pramanyx.dashboards.pieces import queries_not_resolved
    from pramanyx.dashboards.variables import unread
    args = {"object_type": "Order", "key": "user_id",
            "members": {"cohort": {"value_from": "cohort"}, "period_index": {"value_from": "month"}}}
    assert CQ.cell_refs(args) == ["cohort", "month"]
    held = {"cohort": "2026-03-01", "month": "2"}
    assert CQ.with_cell(args, held.get)["members"] == {"cohort": "2026-03-01", "period_index": 2}
    # a value that holds nothing: the cell is not asked as some other cell
    assert CQ.with_cell(args, {"cohort": "2026-03-01"}.get) is None
    fixed = {"object_type": "Order", "key": "user_id", "members": {"cohort": "2026-03-01", "period_index": 1}}
    assert CQ.with_cell(fixed, lambda _: None) == fixed and CQ.cell_refs(fixed) == []
    spec = {"values": {"cohort": {"label": "Cohort", "from": {"by": "reader"}},
                       "month": {"label": "Month", "from": {"by": "reader"}}},
            "queries": {"who": {"label": "Who", "op": "cohort", "args": args}}}
    # while the values hold nothing a draft is checked as the table, never as a cell it did not pick
    assert "members" not in CQ.asked(spec, spec["queries"]["who"])
    spec["values"]["cohort"]["value"], spec["values"]["month"]["value"] = "2026-03-01", 2
    assert CQ.asked(spec, spec["queries"]["who"])["members"] == {"cohort": "2026-03-01", "period_index": 2}
    # the two values are read, and the query is whole as written
    assert unread(spec, ()) == []
    assert queries_not_resolved(spec) == []
    del spec["queries"]["who"]
    assert len(unread(spec, ())) == 2


def test_a_funnel_by_the_week_journeys_entered_adds_back_to_the_whole_each_week_as_the_rows_say(graph, db, raw):
    events = raw[2]
    start, end = _range(events)
    base = {"object_type": "Event", "journey": "session_id", "step": "event_type", "steps": STEPS, "start": start, "end": end}
    whole_c = J.compile_funnel(base, graph)
    whole = J.shape_funnel(whole_c, *_run(db, whole_c.sql))
    weekly_c = J.compile_funnel({**base, "grain": "week"}, graph)
    weekly = J.shape_funnel(weekly_c, *_run(db, weekly_c.sql))
    assert weekly["columns"][:2] == ["week", "step_index"]
    # by hand: each session in the Monday-week of its first entering row
    lo, hi = datetime.fromisoformat(start), datetime.fromisoformat(end)
    weeks = defaultdict(list)
    for e in events:
        if lo <= e[3] < hi and e[2] == STEPS[0]:
            weeks[e[1]].append(e[3])
    entered_by_week = defaultdict(int)
    for times in weeks.values():
        first = min(times).date()
        entered_by_week[(first - timedelta(days=first.weekday())).isoformat()] += 1
    seen = {str(r[0])[:10]: r[3] for r in weekly["rows"] if r[1] == 1}
    assert seen == dict(entered_by_week), (seen, dict(entered_by_week))
    for i in range(len(STEPS)):
        assert sum(r[3] for r in weekly["rows"] if r[1] == i + 1) == whole["funnel"]["by_step"][i]["journeys"]
    periods = [str(r[0]) for r in weekly["rows"] if r[1] == 1]
    assert periods == sorted(periods), "weeks in their own order"


def test_a_funnel_over_the_last_days_is_the_range_an_in_last_condition_keeps(graph, monkeypatch):
    from pramanyx.semantic import object_query as OQ
    monkeypatch.setattr(OQ, "_today_utc", lambda: date(2026, 12, 3))
    base = {"object_type": "Event", "journey": "session_id", "step": "event_type", "steps": STEPS}
    last = J.compile_funnel({**base, "in_last": 30}, graph)
    fixed = J.compile_funnel({**base, "start": "2026-11-04", "end": "2026-12-04"}, graph)
    assert last.sql == fixed.sql
    with pytest.raises(ObjectQueryRefused, match="not both"):
        J.compile_funnel({**base, "in_last": 30, "start": "2026-11-01"}, graph)
    with pytest.raises(ObjectQueryRefused, match="one thing"):
        J.compile_funnel({**base, "in_last": 30, "grain": "week", "by": "traffic_source"}, graph)


def test_the_final_steps_row_says_the_median_minutes_to_convert(graph, db, raw):
    start, end = _range(raw[2])
    c = J.compile_funnel({"object_type": "Event", "journey": "session_id", "step": "event_type", "steps": STEPS,
                          "start": start, "end": end}, graph)
    _, timing = _run(db, c.timing_sql)
    shaped = J.shape_funnel(c, *_run(db, c.sql), timing)
    at = shaped["columns"].index("median_minutes_to_convert")
    assert [r[at] for r in shaped["rows"]][:-1] == [None] * (len(STEPS) - 1)
    assert shaped["rows"][-1][at] == round(shaped["funnel"]["median_minutes_to_convert"], 2)


def test_a_funnels_rows_say_the_final_step_the_share_lost_and_a_group_against_the_whole(graph, db, raw):
    start, end = _range(raw[2])
    base = {"object_type": "Event", "journey": "session_id", "step": "event_type", "steps": STEPS, "start": start, "end": end}
    whole_c = J.compile_funnel(base, graph)
    whole = J.shape_funnel(whole_c, *_run(db, whole_c.sql))
    col = {c: i for i, c in enumerate(whole["columns"])}
    assert [r[col["final"]] for r in whole["rows"]] == [False] * (len(STEPS) - 1) + [True]
    assert {r[col["entered"]] for r in whole["rows"]} == {whole["funnel"]["entered"]}
    assert whole["rows"][0][col["lost_from_previous"]] is None
    for prev, now in zip(whole["rows"], whole["rows"][1:]):
        assert now[col["lost_from_previous"]] == pytest.approx(1 - now[col["journeys"]] / prev[col["journeys"]], abs=1e-6)
    # the largest share lost is the one the funnel names as its biggest drop
    assert max(r[col["lost_from_previous"]] or 0 for r in whole["rows"]) == pytest.approx(whole["funnel"]["biggest_drop"]["share_lost"])
    split_c = J.compile_funnel({**base, "by": "traffic_source"}, graph)
    split = J.shape_funnel(split_c, *_run(db, split_c.sql))
    sc = {c: i for i, c in enumerate(split["columns"])}
    by_step = {s["step"]: s["journeys"] for s in whole["funnel"]["by_step"]}
    entered = whole["funnel"]["entered"]
    for step in STEPS:
        rows = [r for r in split["rows"] if r[sc["step"]] == step]
        assert sum(r[sc["share_of_step"]] for r in rows) == pytest.approx(1, abs=1e-4)
        for r in rows:
            if r[sc["step_index"]] == 1:
                assert r[sc["vs_all"]] is None and r[sc["standing"]] is None
                continue
            vs = r[sc["of_entered"]] - by_step[step] / entered
            assert r[sc["vs_all"]] == pytest.approx(vs, abs=1e-5)
            assert r[sc["standing"]] == ("above" if r[sc["vs_all"]] > 0 else "below" if r[sc["vs_all"]] < -0.02 else "typical")
    assert split["units"]["vs_all"] == "ratio" and "median_minutes_to_convert" not in split["columns"]


def test_any_argument_reads_a_canvas_value_as_the_web_does_and_a_draft_is_checked_with_stand_ins():
    from pramanyx.dashboards import canvas_queries as CQ
    from pramanyx.dashboards.pieces import queries_not_resolved
    from pramanyx.dashboards.variables import unread
    args = {"object_type": "Event", "journey": "session_id", "step": "event_type",
            "steps": {"value_from": "steps"}, "in_last": {"value_from": "days"}}
    assert CQ.cell_refs(args) == ["steps", "days"]
    held = {"steps": ["department", "product", "cart"], "days": "14"}
    assert CQ.with_cell(args, held.get) == {**args, "steps": ["department", "product", "cart"], "in_last": 14}
    assert CQ.with_cell(args, {"steps": "home, cart", "days": 7}.get)["steps"] == ["home", "cart"]
    assert CQ.with_cell(args, {"steps": ["a", "b"]}.get) is None
    spec = {"values": {"steps": {"label": "Steps", "from": {"by": "reader"}}, "days": {"label": "Days", "from": {"by": "reader"}}},
            "queries": {"f": {"label": "F", "op": "funnel", "args": args}}}
    assert "steps" not in CQ.asked(spec, spec["queries"]["f"]) and "in_last" not in CQ.asked(spec, spec["queries"]["f"])
    assert unread(spec, ()) == [] and queries_not_resolved(spec) == []


def test_a_fit_adds_up_where_the_rows_live_exactly_as_the_rows_read_one_by_one_say(graph, db, raw, monkeypatch, tmp_path):
    """2026-12-03, Pricing What-if on a canvas — how one measure moves with another within each group (`semantic/fits.py`),
    worked out in one statement over every row: the same slope and R² as the rows read here and fitted point by point
    (`apps/fit.py`), and "no usable fit" where there is no variation to read."""
    from pramanyx.apps import calls
    from pramanyx.apps import fit as F
    monkeypatch.setattr("pramanyx.routers.objects._served_graph", lambda conn, schema: graph)
    monkeypatch.setattr("pramanyx.routers.objects._open_scoped", lambda conn, schema, g: _Kept(db))
    monkeypatch.setattr("pramanyx.routers.objects._accepted_edits", lambda conn: [])
    monkeypatch.setattr("pramanyx.semantic.object_query.keyed_metrics_for", lambda conn, schema=None: [])
    query = {"object_type": "Order", "by": ["customer_id"], "time": "order_date", "grain": "month",
             "measures": [{"agg": "count", "name": "orders"}, {"agg": "sum", "path": "total_amount", "name": "spent"}]}
    out = calls.dispatch(CONN, "query", {**query, "fit": {"y": "orders", "x": "spent"}})
    assert out["ok"], out
    r = out["result"]
    assert r["columns"] == ["slope", "r2", "groups", "points", "fit"] and "WITH pts AS" in r["sql"]
    slope, r2, groups, points, words = r["rows"][0]
    # the same rows read here, every customer's months, straight from a copy of the file — through the connection they
    # stop at its row budget (500 of 5,000), which is why a fit is added up where the rows live
    copy_ = tmp_path / "fit.duckdb"
    shutil.copy(raw[0], copy_)
    con = duckdb.connect(str(copy_), read_only=True)
    con.execute("SET schema = 'ecommerce'")
    cur = con.execute(_inner_sql(graph, query))
    columns, rows = [d[0] for d in cur.description], cur.fetchall()
    con.close()
    assert len(rows) > 500
    by_hand = F.fit(F.points(columns, rows, within="customer_id", y="orders", x="spent"),
                    x_name="spent", y_name="orders", within_name="customer_id")
    assert groups == by_hand["groups"] > 0 and points == by_hand["points"]
    assert slope == pytest.approx(by_hand["slope"]) and r2 == pytest.approx(by_hand["r2"])
    assert words == by_hand["fit"]
    # a share short of itself never varies: said, and a slope of zero
    out = calls.dispatch(CONN, "query", {**query, "fit": {"y": "orders", "x": "spent", "per": "spent"}})
    assert out["ok"], out
    assert out["result"]["rows"][0][:2] == [0.0, None]
    assert out["result"]["rows"][0][4].startswith("No usable fit (R² unavailable): too little variation in share of spent off spent")
    refused = calls.dispatch(CONN, "query", {**{k: v for k, v in query.items() if k != "grain"}, "fit": {"y": "orders", "x": "spent"}})
    assert not refused["ok"] and "over time" in refused["error"]


def _inner_sql(graph, query):
    from pramanyx.semantic.object_query import ObjectQuery, compile_object_query
    return compile_object_query(ObjectQuery.model_validate(query), graph, dialect="duckdb").sql


def test_a_canvas_query_written_as_sql_runs_through_the_door_with_its_values_bound(graph, db, monkeypatch):
    """2026-12-03, the user: a query "must be editable with AI feature of NL2SQL just like in the editor" — a canvas query
    may be a statement of one's own (`apps/calls._own_sql`): run as a person's own query is, each canvas value it names as
    {{name}} bound by the engine, and a value it names that holds nothing refused in words, never pasted in."""
    from pramanyx.apps import calls
    monkeypatch.setattr("pramanyx.db.connection.open_connection_for", lambda conn: _Kept(db))
    monkeypatch.setattr("pramanyx.dashboards.pieces.served_graph", lambda conn: graph)
    sql = "SELECT status, COUNT(*) AS n FROM orders WHERE status = {{status}} GROUP BY status"
    out = calls.dispatch(CONN, "sql", {"sql": sql, "values": {"status": {"kind": "text", "value": "delivered"}}})
    assert out["ok"], out
    r = out["result"]
    assert r["columns"] == ["status", "n"] and r["sql"] == sql and r["dialect"] == "duckdb"
    assert [row[0] for row in r["rows"]] == ["delivered"] and int(r["rows"][0][1]) > 0
    refused = calls.dispatch(CONN, "sql", {"sql": sql, "values": {}})
    assert not refused["ok"] and "{{status}}" in refused["error"]
    # a value holding nothing (a reader's selection with nothing picked) is NULL: the SQL says what nothing means
    every = "SELECT COUNT(*) AS n FROM orders WHERE ({{status}} IS NULL OR status = {{status}})"
    nothing = calls.dispatch(CONN, "sql", {"sql": every, "values": {"status": {"kind": "text", "value": ""}}})
    picked = calls.dispatch(CONN, "sql", {"sql": every, "values": {"status": {"kind": "text", "value": "delivered"}}})
    assert nothing["ok"] and picked["ok"], (nothing, picked)
    assert int(nothing["result"]["rows"][0][0]) > int(picked["result"]["rows"][0][0]) > 0
    # a NULL of the value's own type, in the connection's dialect: BigQuery refuses `name = NULL` (2026-12-03)
    assert calls.typed_null("text", "bigquery") == "CAST(NULL AS STRING)" and calls.typed_null("text", "duckdb") == "CAST(NULL AS VARCHAR)"
    assert calls.typed_null("date", "bigquery") == "CAST(NULL AS DATE)" and calls.typed_null("number", "postgres") == "CAST(NULL AS DOUBLE PRECISION)"
    assert calls.typed_null("", "bigquery") == "NULL"
    quoted = calls.dispatch(CONN, "sql", {"sql": "SELECT '{{status}}' AS s", "values": {"status": {"kind": "text", "value": ""}}})
    assert not quoted["ok"] and "inside quotes" in quoted["error"]
    assert not calls.dispatch(CONN, "sql", {"sql": "  "})["ok"]
