"""Arc AP-7 — your own query on the dashboard (ROADMAP §3.57).

A card that reads a person's own SQL says how it is shown, and is drawn so: the platform sums the statement's rows by
what runs along the bottom — a date put in buckets — and by what splits it, the top few values and the rest as Other,
folded exactly (an average from its sums and counts, never an average of averages), with what cannot be folded said.
The person's statement is embedded word for word. Every number here is checked against the rows themselves, summed in
Python — never against the statement that summed them.
"""
from __future__ import annotations

import datetime as dt
import threading
import uuid
from collections import defaultdict

import duckdb
import pytest
from fastapi.testclient import TestClient

from pramanyx.dashboards import queries as Q
from pramanyx.db.connection import open_connection
from pramanyx.demo.setup import _seed_ecommerce

CONN = "queries-t"
SALES = ("SELECT o.order_date, c.country, o.total_amount, o.customer_id, o.status FROM ecommerce.orders o "
         "JOIN ecommerce.customers c ON c.customer_id = o.customer_id")


class _Borrowed:
    """The module's database, lent to a door that closes what it opens."""

    def __init__(self, db):
        self._db = db

    def __getattr__(self, name):
        return getattr(self._db, name)

    def close(self):
        pass


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    path = tmp_path_factory.mktemp("queries") / "sales.duckdb"
    con = duckdb.connect(str(path))
    _seed_ecommerce(con)
    con.close()
    conn = open_connection("duckdb", str(path), schema_name="ecommerce", connection_id=CONN)
    yield conn
    conn.close()


@pytest.fixture(scope="module")
def rows(db):
    """Every row the statement returns, as Python reads them: the oracle every figure here is checked against."""
    out = Q.execute(db, SALES, max_rows=10_000, seconds=60)
    assert out["error"] is None and len(out["rows"]) == 5000
    names = [c["name"] for c in out["columns"]]
    return [dict(zip(names, r)) for r in out["rows"]]


def _columns(db, sql=SALES):
    return Q.probe(db, sql, seconds=60)["columns"]


def _monday(day: str) -> str:
    d = dt.date.fromisoformat(str(day)[:10])
    return (d - dt.timedelta(days=d.weekday())).isoformat()


def _by(points, key="s"):
    out = defaultdict(dict)
    for p in points:
        out[str(p["x"])[:10]][p[key]] = p["v"]
    return out


# ── summed by the platform, folded exactly ────────────────────────────────────────────────────────────────────────────

def test_a_chart_sums_the_query_s_rows_by_week_and_folds_the_rest_into_other(db, rows):
    shown = Q.Shown.model_validate({"as": "bar", "x": "order_date", "bucket": "week", "split": "country", "top": 3,
                                    "series": [{"column": "total_amount", "agg": "sum"}]})
    ran = Q.run(db, SALES, shown, _columns(db), seconds=60)
    assert ran["error"] is None
    out = ran["shown"]
    totals = defaultdict(float)
    for r in rows:
        totals[r["country"]] += float(r["total_amount"])
    top = sorted(totals, key=lambda k: (-totals[k], k))[:3]
    assert out["series"] == [*top, "Other"] and out["other"] is True
    expected = defaultdict(lambda: defaultdict(float))
    for r in rows:
        expected[_monday(r["order_date"])][r["country"] if r["country"] in top else "Other"] += float(r["total_amount"])
    got = _by(out["points"])
    assert set(got) == set(expected)
    for week, by in expected.items():
        for s, v in by.items():
            assert got[week][s] == pytest.approx(v), (week, s)
    assert out["x"] == {"name": "order_date", "kind": "date", "bucket": "week"}


def test_an_average_folds_from_its_sums_and_counts_never_an_average_of_averages(db, rows):
    shown = Q.Shown.model_validate({"as": "bar", "x": "order_date", "bucket": "year", "split": "country", "top": 2,
                                    "series": [{"column": "total_amount", "agg": "avg"}]})
    out = Q.run(db, SALES, shown, _columns(db), seconds=60)["shown"]
    top = out["series"][:2]
    for year in ("2023", "2024"):
        rest = [float(r["total_amount"]) for r in rows if str(r["order_date"]).startswith(year) and r["country"] not in top]
        assert _by(out["points"])[f"{year}-01-01"]["Other"] == pytest.approx(sum(rest) / len(rest))


def test_a_count_of_different_values_draws_its_top_values_and_says_the_rest_cannot_be_added_up(db):
    shown = Q.Shown.model_validate({"as": "bar", "x": "order_date", "bucket": "year", "split": "country", "top": 3,
                                    "series": [{"column": "customer_id", "agg": "count_distinct"}]})
    out = Q.run(db, SALES, shown, _columns(db), seconds=60)["shown"]
    assert out["other"] is False and "Other" not in {p["s"] for p in out["points"]}
    assert out["said"] == ["The 7 other values of country are not drawn: a count of different values cannot be added up "
                           "into Other."]


def test_a_running_total_ends_on_the_whole(db):
    shown = Q.Shown.model_validate({"as": "line", "x": "order_date", "bucket": "month", "running": True,
                                    "series": [{"agg": "count"}]})
    out = Q.run(db, SALES, shown, _columns(db), seconds=60)["shown"]
    assert out["points"][-1]["v"] == 5000 and len(out["points"]) == 24
    assert [p["v"] for p in out["points"]] == sorted(p["v"] for p in out["points"])


def test_two_series_are_their_own_split_named_by_what_each_sums(db, rows):
    shown = Q.Shown.model_validate({"as": "bar", "x": "status", "series": [{"agg": "count"},
                                                                         {"column": "total_amount", "agg": "max"}]})
    out = Q.run(db, SALES, shown, _columns(db), seconds=60)["shown"]
    assert out["series"] == ["Count", "Most of total_amount"]
    delivered = [float(r["total_amount"]) for r in rows if r["status"] == "delivered"]
    got = {(p["x"], p["s"]): p["v"] for p in out["points"]}
    assert got[("delivered", "Count")] == len(delivered) and got[("delivered", "Most of total_amount")] == max(delivered)


def test_numbers_along_the_bottom_run_in_their_own_order(db):
    sql = "SELECT CAST(EXTRACT(month FROM order_date) AS INTEGER) AS month, total_amount FROM ecommerce.orders"
    shown = Q.Shown.model_validate({"as": "bar", "x": "month", "series": [{"agg": "count"}]})
    out = Q.run(db, sql, shown, _columns(db, sql), seconds=60)["shown"]
    assert [p["x"] for p in out["points"]] == list(range(1, 13))              # 2 before 10, never "1, 10, 11, 12, 2"


def test_a_figure_sums_the_rows_and_a_table_shows_its_columns_sorted_and_says_there_is_more(db, rows):
    fig = Q.run(db, SALES, Q.Shown.model_validate({"as": "figure", "series": [{"column": "total_amount", "agg": "sum"}]}),
                _columns(db), seconds=60)["shown"]
    assert fig["value"] == pytest.approx(sum(float(r["total_amount"]) for r in rows))
    assert fig["label"] == "Sum of total_amount"
    table = Q.run(db, SALES, Q.Shown.model_validate({"as": "table", "columns": ["country", "total_amount"],
                                                     "sort": "total_amount"}), _columns(db), seconds=60)["shown"]
    assert [c["name"] for c in table["columns"]] == ["country", "total_amount"]
    assert len(table["rows"]) == Q.TABLE_ROWS and table["more"] is True
    assert table["rows"][0][1] == max(float(r["total_amount"]) for r in rows)
    assert table["said"] == [f"The first {Q.TABLE_ROWS} rows; the query returns more."]


def test_a_chart_drawn_as_the_query_returns_it_never_adds_up_the_query_s_own_numbers(db):
    sql = ("SELECT c.country, o.status, AVG(o.total_amount) AS avg_amount FROM ecommerce.orders o "
           "JOIN ecommerce.customers c ON c.customer_id = o.customer_id GROUP BY 1, 2")
    shown = Q.Shown.model_validate({"as": "bar", "summed": False, "x": "country", "split": "status", "top": 2,
                                    "series": [{"column": "avg_amount"}]})
    out = Q.run(db, sql, shown, _columns(db, sql), seconds=60)["shown"]
    assert out["other"] is False and len(out["series"]) == 2
    assert out["said"][0].endswith("the query's own numbers are not added up into Other.")


# ── the statement around a person's own ───────────────────────────────────────────────────────────────────────────────

def test_the_person_s_statement_is_embedded_word_for_word():
    inner = "SELECT DATE(created_at) AS day, country, sale_price FROM thelook.orders -- theirs"
    cols = [{"name": "day", "type": "DATE"}, {"name": "country", "type": "VARCHAR"}, {"name": "sale_price", "type": "DOUBLE"}]
    shown = Q.Shown.model_validate({"as": "bar", "x": "day", "bucket": "week", "split": "country",
                                    "series": [{"column": "sale_price", "agg": "sum"}]})
    sql, cap = Q.statement(inner + " ;\n", shown, cols, "bigquery")
    assert sql.count(inner) == 1 and cap == Q.MAX_GROUPS + 1
    assert "DATE_TRUNC(`q`.`day`, WEEK(MONDAY)) AS x" in sql and sql.endswith(f"GROUP BY 1, 2 ORDER BY 1 LIMIT {Q.MAX_GROUPS + 1}")
    timed = [{"name": "at", "type": "TIMESTAMP"}, {"name": "n", "type": "BIGINT"}]
    month = Q.Shown.model_validate({"as": "line", "x": "at", "bucket": "month", "series": [{"column": "n", "agg": "sum"}]})
    assert "TIMESTAMP_TRUNC(CAST(`q`.`at` AS TIMESTAMP), MONTH) AS x" in Q.statement("SELECT at, n FROM t", month, timed, "bigquery")[0]
    assert "DATE_TRUNC('MONTH', \"q\".\"at\") AS x" in Q.statement("SELECT at, n FROM t", month, timed, "postgres")[0]
    plain = Q.Shown.model_validate({"as": "table"})
    assert Q.statement(inner, plain, cols, "bigquery") == (inner, Q.TABLE_ROWS + 1)


# ── what a setup asks that a query cannot give ────────────────────────────────────────────────────────────────────────

def test_each_thing_a_setup_asks_that_the_query_cannot_give_is_said():
    cols = [{"name": "day", "type": "DATE"}, {"name": "country", "type": "VARCHAR"}, {"name": "amount", "type": "DECIMAL(18,2)"}]

    def said(**setup):
        return Q.check(Q.normalized(Q.Shown.model_validate(setup), cols), cols)
    assert said(**{"as": "bar", "x": "day", "series": [{"column": "amount", "agg": "sum"}]}) == []
    assert said(**{"as": "bar", "x": "when", "series": [{"column": "amount"}]}) == [
        "Along the bottom names “when”, which this query does not return (it returns day, country, amount)."]
    assert said(**{"as": "bar", "x": "day", "series": [{"column": "country", "agg": "sum"}]}) == [
        "Sum reads a number, and “country” is text."]
    assert said(**{"as": "bar", "x": "country", "bucket": "week", "series": [{"agg": "count"}]}) == [
        "Only a date or a time is put in buckets, and “country” is text."]
    assert said(**{"as": "bar", "x": "day", "split": "day", "series": [{"agg": "count"}]}) == [
        "A chart is not split by what runs along the bottom."]
    assert said(**{"as": "bar", "x": "day", "split": "country", "series": [{"agg": "count"}, {"column": "amount"}]}) == [
        "A chart of more than one series is split by its series: take off the split or a series."]
    assert said(**{"as": "line", "x": "day", "segments": "shares", "series": [{"agg": "count"}]}) == [
        "Shares are drawn as bars or an area."]
    assert said(**{"as": "figure", "series": []}) == ["A figure shows one value and a scatter one height."]
    assert said(**{"as": "pie"}) == ["A card is shown as a table, a figure, a bar, a line, an area or a scatter — not “pie”."]
    assert Q.normalized(Q.Shown.model_validate({"as": "bar", "x": "day", "series": [{"agg": "count"}]}), cols).bucket == "day"
    assert Q.normalized(Q.Shown.model_validate({"as": "scatter", "x": "day", "series": [{"column": "amount"}]}), cols).summed is False


# ── the tables a query reads, and a row policy on them ────────────────────────────────────────────────────────────────

def test_the_tables_a_query_reads_are_its_own_names_its_ctes_left_out():
    sql = ("WITH recent AS (SELECT * FROM `bigquery-public-data.thelook_ecommerce.orders`) "
           "SELECT * FROM recent JOIN thelook.users u ON u.id = recent.user_id")
    assert Q.tables_of(sql, "bigquery") == ["orders", "users"]


def test_a_query_over_a_table_a_row_policy_narrows_is_refused_while_policies_hold():
    from pramanyx.ontology.models import Backing, OntologyEntity, OntologyGraph, RowPolicy
    order = OntologyEntity(id="Order", display_name="Order", source_tables=["ecommerce.orders"], identity_key="id",
                           grain_verified=True,
                           row_policies=[RowPolicy(group="support", conditions=[{"path": "status", "op": "=", "value": "x"}])])
    user = OntologyEntity(id="User", display_name="User", source_tables=[], identity_key="id", grain_verified=True,
                          backing=Backing(table="users", primary_key="id"))
    graph = OntologyGraph(connection_id=CONN, schema_name="ecommerce", schema_fingerprint="fp")
    graph.entities = {"Order": order, "User": user}
    assert Q.policy_refusal(graph, ["users", "orders"]) == (
        "This query reads orders straight from its table, and Order has a row policy: a query cannot be narrowed to "
        "each reader. Read Order through a set instead.")
    assert Q.policy_refusal(graph, ["users"]) is None
    # an entity read through a keyed query still names the tables it is made of
    keyed = OntologyEntity(id="Line", display_name="Line", source_tables=["order_items"], identity_key="id", grain_verified=True,
                           backing=Backing(kind="query", sql="SELECT * FROM order_items", primary_key="id"),
                           row_policies=[RowPolicy(group="support", conditions=[])])
    graph.entities = {"Line": keyed}
    assert "Line has a row policy" in (Q.policy_refusal(graph, ["order_items"]) or "")


# ── stopped after the time limit ──────────────────────────────────────────────────────────────────────────────────────

def test_a_query_that_runs_past_its_time_is_stopped_and_says_so():
    class Slow:
        """An engine that runs until it is asked to stop, and then returns its interrupt as an error."""
        dialect = "duckdb"

        def __init__(self):
            self.asked = threading.Event()

        def interrupt(self):
            self.asked.set()
            return True

        def execute_typed(self, *_a, **_k):
            assert self.asked.wait(5), "the engine was never asked to stop"
            return type("R", (), {"error": "INTERRUPT Error: Interrupted!", "caveats": []})(), None
    slow = Slow()
    out = Q.execute(slow, "SELECT 1", max_rows=2, seconds=0.2)
    assert slow.asked.is_set() and out["error"] == "The query was stopped after 0.2 s."
    quick = Slow()
    quick.execute_typed = lambda *_a, **_k: (type("R", (), {"error": "boom", "caveats": []})(), None)
    assert Q.execute(quick, "SELECT 1", max_rows=2, seconds=5)["error"] == "boom" and not quick.asked.is_set()


# ── over HTTP: preview, keep, run ─────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def client(db, monkeypatch):
    from pramanyx.api import app
    monkeypatch.setattr("pramanyx.db.connection.open_connection_for", lambda conn, *a, **k: _Borrowed(db))
    monkeypatch.setattr("pramanyx.dashboards.pieces.served_graph", lambda conn: None)
    return TestClient(app)


def test_a_preview_says_the_columns_the_first_rows_and_the_card_as_shown(client):
    conn = f"q{uuid.uuid4().hex[:6]}"
    r = client.post("/dashboards/queries/preview", params={"connection_id": conn}, json={
        "sql": SALES, "shown": {"as": "bar", "x": "order_date", "split": "country", "series": [{"column": "total_amount"}]}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["refused"] == [] and [c["name"] for c in body["columns"]][:3] == ["order_date", "country", "total_amount"]
    assert {c["name"]: c["type"] for c in body["columns"]}["order_date"] == "DATE"
    assert len(body["rows"]) == Q.PREVIEW_ROWS and body["more"] is True
    assert body["setup"]["bucket"] == "day" and body["shown"]["as"] == "bar" and body["shown"]["other"] is True
    assert body["tables"] == ["orders", "customers"]


def test_what_cannot_run_or_be_shown_is_refused_in_words_and_nothing_is_kept(client):
    from pramanyx.cards.store import list_cards
    conn = f"q{uuid.uuid4().hex[:6]}"
    r = client.post("/dashboards/queries", params={"connection_id": conn}, json={"sql": "DELETE FROM ecommerce.orders"})
    assert r.status_code == 422 and r.json()["detail"]["refused"]
    r = client.post("/dashboards/queries", params={"connection_id": conn}, json={
        "sql": SALES, "shown": {"as": "bar", "x": "nowhere", "series": [{"agg": "count"}]}})
    assert r.status_code == 422
    assert r.json()["detail"]["refused"][0].startswith("Along the bottom names “nowhere”")
    assert list_cards(connection_id=conn) == []


def test_a_kept_query_is_a_card_of_the_person_s_own_and_a_change_supersedes_it(client):
    from pramanyx.cards.store import get_card
    conn = f"q{uuid.uuid4().hex[:6]}"
    shown = {"as": "bar", "x": "order_date", "bucket": "month", "series": [{"column": "total_amount", "agg": "sum"}]}
    r = client.post("/dashboards/queries", params={"connection_id": conn}, json={"sql": SALES, "shown": shown,
                                                                               "title": "Sales by month"})
    assert r.status_code == 201, r.text
    first = r.json()["card"]
    assert (first["scope"], first["own"], first["source"], first["kind"]) == ("user", True, "authored", "chart")
    assert first["render"]["shown"]["bucket"] == "month" and first["render"]["columns"][0]["name"] == "order_date"
    r = client.post("/dashboards/queries", params={"connection_id": conn}, json={
        "sql": SALES, "shown": {**shown, "segments": "side_by_side"}, "replaces": first["id"]})
    assert r.status_code == 201, r.text
    second = r.json()["card"]
    assert second["id"] != first["id"] and second["title"] == "Sales by month"
    assert get_card(first["id"]).provenance.superseded_by == second["id"]
    # the run draws it as it is shown
    run = client.post(f"/cards/{second['id']}/run").json()
    assert run["error"] is None and run["shown"]["as"] == "bar" and len(run["shown"]["points"]) == 24


def test_a_card_changed_keeps_how_its_chart_is_dressed(client):
    """A dataset's statement changed re-keeps every chart built on it (2026-11-19): each keeps its number format and
    reference lines, which the chart editor kept beside the setup."""
    from pramanyx.cards.store import get_card, upsert_card
    conn = f"q{uuid.uuid4().hex[:6]}"
    shown = {"as": "line", "x": "order_date", "bucket": "month", "series": [{"column": "total_amount", "agg": "sum"}]}
    first = client.post("/dashboards/queries", params={"connection_id": conn},
                        json={"sql": SALES, "shown": shown, "title": "Sales"}).json()["card"]
    viz = {"numberFormat": "currency", "refLines": [{"value": 100, "label": "Target", "kind": "target"}]}
    held = get_card(first["id"])
    upsert_card(held.model_copy(update={"render": {**held.render, "viz": viz}}))
    r = client.post("/dashboards/queries", params={"connection_id": conn},
                    json={"sql": SALES + " WHERE total_amount > 0", "shown": shown, "replaces": first["id"]})
    assert r.status_code == 201, r.text
    assert r.json()["card"]["render"]["viz"] == viz


def test_a_change_to_a_card_that_is_not_the_person_s_own_is_refused(client):
    from pramanyx.cards.models import StoredCard
    from pramanyx.cards.store import upsert_card
    conn = f"q{uuid.uuid4().hex[:6]}"
    theirs = upsert_card(StoredCard(connection_id=conn, scope="connection", scope_ref=conn, title="Pinned", sql="SELECT 1"))
    r = client.post("/dashboards/queries", params={"connection_id": conn}, json={"sql": SALES, "replaces": theirs.id})
    assert r.status_code == 422 and "Only a card of your own" in r.text


def test_writing_sql_on_a_cockpit_follows_the_sql_editor_s_rule():
    from pramanyx.rbac.permissions import Permission as P
    from pramanyx.rbac.policy import required_permission
    assert required_permission("POST", "/query/run") == P.ANALYSIS_RUN
    for path in ("/dashboards/queries", "/dashboards/queries/preview"):
        assert required_permission("POST", path) == P.ANALYSIS_RUN


@pytest.mark.parametrize("missing", ["analysis.run", "resource.write"])
def test_start_saved_chart_requires_both_original_permissions(monkeypatch, missing):
    from fastapi import Depends, FastAPI
    from pramanyx.rbac import resolver
    from pramanyx.rbac.deps import enforce_rbac
    from pramanyx.routers import dashboards
    from pramanyx.security import authz

    principal = authz.Principal(user_id="private-reader", org_id="private-org")

    monkeypatch.setattr(authz, "require_identity_enabled", lambda: True)
    monkeypatch.setattr(authz, "get_principal", lambda _: principal)
    monkeypatch.setattr(authz, "resolve_principal", lambda _: principal)
    monkeypatch.setattr(resolver, "maybe_bootstrap_owner", lambda _: None)
    monkeypatch.setattr(resolver, "has_permission", lambda _, perm: perm.value != missing)
    api = FastAPI(dependencies=[Depends(enforce_rbac)])
    api.dependency_overrides[authz.connection_owner_guard] = lambda: None
    api.include_router(dashboards.router)
    response = TestClient(api).post("/dashboards/queries/start?connection_id=test", json={"sql": "SELECT 1"})
    assert response.status_code == 403 and response.json()["detail"]["permission"] == missing


def _policed():
    from pramanyx.ontology.models import OntologyEntity, OntologyGraph, RowPolicy
    graph = OntologyGraph(connection_id=CONN, schema_name="ecommerce", schema_fingerprint="fp")
    graph.entities = {"Order": OntologyEntity(id="Order", display_name="Order", source_tables=["orders"], identity_key="order_id",
                                              grain_verified=True, row_policies=[RowPolicy(group="support", conditions=[])])}
    return graph


def test_the_door_keeps_no_query_over_a_table_a_row_policy_narrows_and_a_kept_one_stops_running_once_one_does(client, monkeypatch):
    conn = f"q{uuid.uuid4().hex[:6]}"
    shown = {"as": "figure", "series": [{"column": "total_amount", "agg": "sum"}]}
    kept = client.post("/dashboards/queries", params={"connection_id": conn}, json={"sql": SALES, "shown": shown}).json()["card"]
    monkeypatch.setattr("pramanyx.dashboards.pieces.served_graph", lambda c: _policed())
    r = client.post("/dashboards/queries", params={"connection_id": conn}, json={"sql": SALES, "shown": shown})
    assert r.status_code == 422 and "Order has a row policy" in r.json()["detail"]["refused"][0]
    run = client.post(f"/cards/{kept['id']}/run").json()
    assert run["shown"] is None and "Order has a row policy" in run["error"]


def test_saved_chart_binds_only_sql_slots_and_never_rewrites_data():
    from pramanyx.sql.params import dashboard_sql
    sql = "SELECT ':country', x::int FROM t WHERE x IN :xs AND y=:country OR z=:country -- :note"
    values = {"xs": {"kind": "list", "value": [3, 7]}, "country": {"kind": "text", "value": "O'Neil"}}
    moved = dashboard_sql(sql, values)
    assert moved == "SELECT ':country', x::int FROM t WHERE x IN ({{xs}}) AND y={{country}} OR z={{country}} -- :note"
    statement, args = Q.bind(moved, values)
    assert "O'Neil" not in statement and args == {"v_xs_0": 3, "v_xs_1": 7, "v_country": "O'Neil"}
    assert statement.count(":v_country") == 2


@pytest.mark.parametrize("sql,values", [
    ("SELECT :region", {}), ("SELECT :Region", {"Region": {}}),
    ("SELECT {{region}}", {}), ("SELECT 1", {"unused": {}}),
    ("SELECT :xs_0 WHERE x IN :xs", {"xs": {"kind": "list"}, "xs_0": {"kind": "text"}}),
])
def test_bad_handoffs_are_rejected_instead_of_losing_filters(sql, values):
    from pramanyx.sql.params import dashboard_sql
    with pytest.raises(ValueError):
        dashboard_sql(sql, values)


def test_saved_chart_snapshot_and_reader_boundary(client):
    from pramanyx.cards.store import get_card
    from pramanyx.dashboards.cards import for_reader
    from pramanyx.security.authz import local_operator
    from pramanyx.savedquery.store import create_saved_query

    conn = f"q{uuid.uuid4().hex[:6]}"
    sql = "SELECT 'North' AS region, 113 AS revenue WHERE 'North' = :region"
    ref = create_saved_query(conn, "Regional sales", sql, owner=local_operator())
    other = create_saved_query(conn, "Another person", sql, owner="other@example.invalid")
    inputs = {"region": {"kind": "text", "value": "North"}}
    request = {"sql": sql, "query_ref": ref.id, "values": inputs, "shown": {"as": "bar",
               "summed": False, "x": "region", "series": [{"column": "revenue"}]}}

    def keep(cid=conn, **change):
        return client.post("/dashboards/queries", params={"connection_id": cid}, json={**request, **change})

    assert keep(query_ref=other.id).status_code == 404
    assert keep(cid=conn + "x").status_code == 404
    assert keep(sql=sql + " LIMIT 1").status_code == 409
    assert keep(values={}).status_code == 422
    got = keep(viz={"yTitle": "Revenue", "sql": "not presentation"})
    assert got.status_code == 201, got.text
    card = get_card(got.json()["card"]["id"])
    assert card.query_ref == ref.id and card.sql == sql.replace(":region", "{{region}}")
    assert card.render["viz"] == {"yTitle": "Revenue"}
    assert for_reader(card).query_ref is None
    assert got.json()["preview"]["rows"] == [["North", 113]]
    restyled = keep(sql=card.sql, query_ref="", replaces=card.id, shown={"as": "table"})
    assert restyled.json()["card"]["query_ref"] == ref.id
    revised = keep(sql="SELECT 123 AS new_total", query_ref="", replaces=restyled.json()["card"]["id"],
                   shown={"as": "table"}, values={})
    assert revised.json()["card"]["query_ref"] is None


@pytest.fixture
def saved_chart(client):
    from pramanyx.savedquery.store import create_saved_query
    from pramanyx.security.authz import local_operator

    conn = f"q{uuid.uuid4().hex[:6]}"
    sql = "SELECT 'North' AS region, 113 AS revenue WHERE 'North' = :region"
    saved = create_saved_query(conn, "Regional sales", sql, owner=local_operator())
    body = {"title": saved.name, "query_ref": saved.id, "sql": sql,
            "values": {"region": {"label": "Region", "kind": "text", "value": "North", "from": {"by": "reader"}}},
            "shown": {"as": "bar", "summed": False, "x": "region", "series": [{"column": "revenue"}]}}

    def start(**change):
        return client.post("/dashboards/queries/start", params={"connection_id": conn}, json={**body, **change})

    return conn, body, start


def test_start_saved_chart_refusal_retry_and_private_history(client, saved_chart, monkeypatch):
    from pramanyx.cards.store import list_cards
    from pramanyx.dashboards import home, validate, versions
    from pramanyx.savedquery.store import get_saved_query

    conn, body, start = saved_chart
    original = get_saved_query(body["query_ref"])
    # A pre-existing private card can have exactly the same SQL and reference.
    first = client.post("/dashboards/queries", params={"connection_id": conn}, json=body)
    assert first.status_code == 201, first.text
    prior = list_cards(connection_id=conn)
    assert len(prior) == 1
    assert start(replaces=prior[0].id).status_code == 409
    assert start(query_ref="").status_code == 422
    assert start(sql="SELECT 1").status_code == 409
    bad = start(values={"region": {**body["values"]["region"], "label": ""}})
    assert bad.status_code == 422 and "label" in bad.text
    with monkeypatch.context() as patch:
        patch.setattr(validate, "_node_bin", lambda: None)
        assert start().status_code == 503
    assert list_cards(connection_id=conn) == prior
    assert versions.of_person(conn, prior[0].scope_ref) == []

    retry = start()
    assert retry.status_code == 201, retry.text
    result = retry.json()
    board = home.Home(conn, prior[0].scope_ref, result["cockpit_id"])
    draft = versions.latest(board)
    assert result["kept"] and result["version"] == draft["version"] == 1
    assert not draft["published_to"] and draft["spec"]["values"] == body["values"]
    current = list_cards(connection_id=conn)
    assert len(current) == 2 and prior[0] in current
    card, = [c for c in current if c.id != prior[0].id]
    assert (card.scope, card.scope_ref, card.query_ref) == ("user", board.owner, original.id)
    assert result["card"]["id"] == card.id and result["preview"]["rows"] == [["North", 113]]
    assert draft["spec"]["elements"][f"card-{card.id}"]["props"] == {"card": card.id, "size": "full"}
    # Even a repeated draft ID after an uncertain response may not append or replace.
    monkeypatch.setattr(home, "new_id", lambda _: board.cockpit_id)
    assert start().status_code == 422
    # Simulate a competing create after validation's initial existence check.
    with monkeypatch.context() as patch:
        patch.setattr(versions, "_latest_row", lambda _: None)
        assert start().status_code == 422
    assert versions.latest(board) == draft and list_cards(connection_id=conn) == current
    assert get_saved_query(original.id) == original


def test_start_saved_chart_lost_confirmation_keeps_the_committed_pair(saved_chart, monkeypatch):
    from fastapi import HTTPException
    from pramanyx.cards.store import list_cards
    from pramanyx.dashboards import home, versions
    from pramanyx.routers import dashboards

    conn, _, start = saved_chart
    confirmed = []

    def lose_response(kept, **details):
        assert kept.kept
        confirmed.append(details["cockpit_id"])
        raise HTTPException(503, "Synthetic failure after commit")

    monkeypatch.setattr(dashboards, "_answer", lose_response)
    assert start().status_code == 503
    card, = list_cards(connection_id=conn)
    board = home.Home(conn, card.scope_ref, confirmed[0])
    assert versions.latest(board)["cards"] == [card.id]


@pytest.mark.parametrize("failure", ["ABORT, 'synthetic write failure'", "IGNORE"])
def test_start_saved_chart_rolls_back_insert_on_ledger_failure(saved_chart, monkeypatch, failure):
    from pramanyx.cards import store
    from pramanyx.dashboards import home, versions
    from pramanyx.db.backend import is_postgres

    if is_postgres():
        pytest.skip("SQLite trigger injects a failure after the real card insert")
    conn, _, start = saved_chart
    insert = store.insert_with_dashboard
    staged = []

    def interrupt(db, card):
        insert(db, card)
        assert db.execute("SELECT id FROM dashboard_cards WHERE id=?", (card.id,)).fetchone()
        db.execute(f"""CREATE TEMP TRIGGER reject_draft BEFORE INSERT ON main.artifacts
                       BEGIN SELECT RAISE({failure}); END""")
        staged.append(card)

    with monkeypatch.context() as patch:
        patch.setattr(store, "insert_with_dashboard", interrupt)
        response = start()
    assert response.status_code == 500 and len(staged) == 1
    assert "synthetic write failure" not in response.text
    assert store.list_cards(connection_id=conn) == []
    assert versions.of_person(conn, staged[0].scope_ref) == []
    ok = start()
    assert ok.status_code == 201, ok.text
    committed, = store.list_cards(connection_id=conn)
    board = home.Home(conn, committed.scope_ref, ok.json()["cockpit_id"])
    draft = versions.latest(board)
    # An ID collision cannot upsert even a different title onto the committed row.
    prepare = store.new_private_card
    monkeypatch.setattr(store, "new_private_card", lambda card, owner:
                        prepare(card, owner).model_copy(update={"id": committed.id}))
    assert start(title="Unrelated change").status_code == 500
    assert store.list_cards(connection_id=conn) == [committed]
    assert len(versions.of_person(conn, committed.scope_ref)) == 1 and versions.latest(board) == draft


def test_saved_multiselect_publication_preserves_text_and_withdraws_during_a_read(client, monkeypatch):
    from pramanyx.cards.store import get_card
    from pramanyx.dashboards import cards, home, sharing, versions
    from pramanyx.routers import cards as runs
    from pramanyx.savedquery.store import create_saved_query, update_saved_query
    from pramanyx.security.authz import local_operator

    conn = f"q{uuid.uuid4().hex[:6]}"
    sql = ("SELECT region, SUM(amount) AS revenue FROM (VALUES "
           "('001', 100), ('1', 9901), ('North, East', 13), ('North', 800), ('East', 900), ('West', 7)"
           ") AS sales(region, amount) WHERE region IN :regions GROUP BY region ORDER BY region")
    saved = create_saved_query(conn, "Regional sales", sql, owner=local_operator())
    default = {"regions": {"kind": "list", "value": ["001", "North, East"]}}
    shown = {"as": "bar", "summed": False, "x": "region", "series": [{"column": "revenue"}]}
    values = {"regions": {**default["regions"], "label": "Regions", "from": {"by": "reader"}}}
    kept = client.post("/dashboards/queries/start", params={"connection_id": conn},
                       json={"sql": sql, "title": saved.name, "query_ref": saved.id, "values": values, "shown": shown})
    assert kept.status_code == 201, kept.text
    assert kept.json()["preview"]["rows"] == [["001", 100], ["North, East", 13]]
    card = get_card(kept.json()["card"]["id"])
    assert card.sql == sql.replace(":regions", "({{regions}})")
    board = home.Home(conn, card.scope_ref, kept.json()["cockpit_id"])
    spec = versions.latest(board)["spec"]
    assert spec["values"] == values
    owner = "user:" + local_operator()
    audience = [{"kind": "group", "id": "regional", "name": "Regional"}]
    monkeypatch.setattr(sharing, "audience_of", lambda _: {"groups": audience, "roles": []})
    monkeypatch.setattr(home, "person_of", lambda _: "regional-reader")
    params = dict(connection_id=conn, owner=board.owner, dashboard_id=board.cockpit_id, version=2)

    def run(values):
        return client.post(f"/cards/{card.id}/published", params=params, json={"values": values})

    for version in (2, 4):
        assert versions.publish(board, audience, approved_by=owner).version == version
        params["version"] = version
        public = sharing.read_shared(conn, board.owner, board.cockpit_id, reader="regional-reader")["cockpit"]
        assert public["spec"]["values"] == spec["values"]
        assert get_card(card.id).query_ref == saved.id
        assert cards.published_cards(board, public["spec"])[0].query_ref is None
        for selection, total in [
            (["001", "North, East"], 113),
            (["001", "North, East", "West"], 120),
            (["1", "West"], 9908),
            (["001", "North, East"], 113),
        ]:
            values = {"regions": {"kind": "list", "value": selection}}
            response = run(values)
            assert response.status_code == 200, response.text
            assert response.json()["shown"]["as"] == "bar"
            assert sorted(row[0] for row in response.json()["rows"]) == sorted(selection)
            assert sum(row[1] for row in response.json()["rows"]) == total
        if version == 2:
            update_saved_query(saved.id, sql="SELECT 123 AS private_change")
            spec["elements"][spec["root"]]["props"]["title"] = "Changed draft"
            assert versions.keep(board, spec, approved_by=owner, source="rename", written_by_model=False).version == 3
            still_public = sharing.read_shared(conn, board.owner, board.cockpit_id, reader="regional-reader")["cockpit"]
            assert still_public["artifact_id"] == public["artifact_id"]
            assert still_public["spec"] == public["spec"]
            assert run(default).json()["rows"] == [["001", 100], ["North, East", 13]]
    calculate = runs._run_card

    def withdraw(*args, **kwargs):
        result = calculate(*args, **kwargs)
        assert result["rows"]
        audience.clear()
        return result

    monkeypatch.setattr(runs, "_run_card", withdraw)
    blocked = run(default)
    assert blocked.status_code == 404 and "rows" not in blocked.json() and saved.id not in blocked.text
