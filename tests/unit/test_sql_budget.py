"""Offline pricing and budget concurrency, including optional real socket restart."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from pydantic import ValidationError

from pramanyx.db.store_pool import evict_all
from pramanyx.govern import cap_store, sql_budget as budget
from pramanyx.govern.run_cost import Activity, Attempt, PriceCard, Plan, price
from pramanyx.org.context import using_org
from tests.unit.test_phase0_postgres import lab as lab
from tests.unit.test_query_cache_variant import conn as conn
from tests.unit.test_query_cancellation import db as db

MIB = 1024**2


@pytest.fixture(autouse=True)
def private(tmp_path, monkeypatch):
    monkeypatch.setattr(cap_store, "_DB_PATH", tmp_path / "caps.db")
    monkeypatch.setattr(cap_store, "_audit", lambda *a: None)


def card(**changes):
    values = dict(
        source="Synthetic",
        effective="2020-01-01",
        platform="0.10",
        statement="0.50",
        egress_per_mib="0.20",
        included_bytes=MIB,
        tokens_per_thousand="0.01",
        idle_per_minute="0.06",
    )
    return PriceCard(**(values | changes))


def configure(**changes):
    plan = Plan(
        **(
            dict(card=card(), expected_bytes=MIB, org_daily="1.00", mode="enforced")
            | changes
        )
    )
    return budget.configure(plan, author="test")


def test_components_round_once_and_include_cache_overhead():
    assert price(card(), ())["usd"] == "0.00"
    assert price(card(statement=None), (Attempt(outcome="cached"),))["usd"] == "0.10"
    events = (
        Activity(statements=1, result_bytes=MIB, tokens=500),
        Activity(statements=1, result_bytes=MIB, idle_seconds=30),
    )
    assert price(card(), events)["usd"] == "1.34"
    assert price(card(), events)["billable_bytes"] == MIB
    assert price(card(tokens_per_thousand=None), events)["usd"] is None
    assert (
        price(card(platform="0.004", statement="0.004"), (Activity(statements=1),))[
            "usd"
        ]
        == "0.01"
    )
    for v in ["-1", "1e5", "NaN", "0.1234567", 1.0]:
        with pytest.raises(ValidationError):
            card(platform=v)
    with pytest.raises(ValidationError):
        Attempt(outcome="cached", statements=1)
    with pytest.raises(ValidationError):
        configure(org_daily=None)


def race():
    configure()
    barrier = Barrier(2)

    def start(user):
        barrier.wait(timeout=5)
        try:
            budget.quote_run(user, ticket=user)
            return user
        except budget.Declined:
            return None
        finally:
            evict_all()

    with ThreadPoolExecutor(2) as pool:
        admitted = list(filter(bool, pool.map(start, ["red", "blue"])))
    assert len(admitted) == 1
    return admitted[0]


def replay(user):
    assert budget.detail(user, "ticket", user)["reserved_usd"] == "0.60"
    with pytest.raises(budget.Declined):
        budget.quote_run("third", ticket="q")
    with pytest.raises(budget.Conflict):
        budget.quote_run(user, ticket=user)
    legs = (Attempt(statements=1, outcome="success", query_id="query"),)

    def finish(_):
        try:
            return budget.settle(user, user, legs, history_id="h", receipt_id="r")
        finally:
            evict_all()

    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(finish, range(2))
    assert (
        a
        == b
        == budget.detail(user, "history_id", "h")
        == budget.detail(user, "receipt_id", "r")
    )
    assert a["reserved_usd"] == "0.00" and a["resolution"]["measured"]["usd"] == "0.60"
    with pytest.raises(budget.Conflict):
        budget.settle(user, user, ())
    assert (
        budget.quote_run("other", cached=True, ticket="hit")["reserved_usd"] == "0.10"
    )
    with pytest.raises(LookupError):
        budget.detail("other", "ticket", user)
    with using_org("other"):
        assert budget.quote_run(user, ticket=user) is None
        with pytest.raises(LookupError):
            budget.detail(user, "ticket", user)


def test_concurrent_sqlite():
    replay(race())


def test_postgres_database_restart(lab, monkeypatch):
    monkeypatch.setenv("PRAMANYX_DB_URL", lab.dsn.replace("reader@", "bootstrap@"))
    monkeypatch.setenv("PGPASSWORD", lab.secret)
    try:
        user = race()
        evict_all()
        lab.stop()
        lab.start()
        replay(user)
    finally:
        evict_all()


def test_price_revision_retries_and_overrun():
    v = configure(org_daily="3.00")
    estimate = budget.quote_run("u", ticket="run", attempts=2)
    assert estimate["reserved_usd"] == "1.30"
    configure(card=card(platform="0.30"), org_daily="3.00")
    with pytest.raises(budget.Declined, match="changed"):
        budget.quote_run("u", ticket="other", accepted_revision=v)
    actual = budget.settle(
        "u",
        "run",
        (
            Attempt(statements=1, outcome="failed"),
            Attempt(statements=1, result_bytes=4 * MIB, outcome="success"),
        ),
    )
    assert actual["resolution"]["overrun_usd"] == "0.40"
    assert actual["resolution"]["measured"]["usd"] == "1.70"
    assert actual["revision"] == v
    assert not budget.quote_run("u", attempts=2)["allowed"]


def test_unpriced_and_advisory():
    configure(card=card(statement=None))
    with pytest.raises(budget.Declined, match="Missing"):
        budget.quote_run("a", ticket="held")
    assert budget.quote_run("a", cached=True)["allowed"]
    configure(card=card(statement=None), mode="advisory")
    assert budget.quote_run("a", ticket="held")["warnings"]
    budget.settle("a", "held", (Attempt(statements=1, outcome="cancelled"),))
    configure()
    with pytest.raises(budget.Declined, match="unresolved"):
        budget.quote_run("b", ticket="hold2")


def test_person_limit_cancellation_and_midnight(monkeypatch):
    monkeypatch.setattr(budget, "now_iso", lambda: "2026-01-01T23:59:59+00:00")
    configure(person_daily="0.60", org_daily="1.20")
    budget.quote_run("a", ticket="1")
    with pytest.raises(budget.Declined, match="your daily"):
        budget.quote_run("a", ticket="2")
    budget.quote_run("b", ticket="2")
    assert budget.settle("b", "2", ())["resolution"]["measured"]["usd"] == "0.00"
    monkeypatch.setattr(budget, "now_iso", lambda: "2026-01-02T00:00:01+00:00")
    assert not budget.quote_run("a")["allowed"]
    budget.settle("a", "1", (Attempt(statements=1, outcome="success"),))
    assert not budget.quote_run("a")["allowed"]
    monkeypatch.setattr(budget, "now_iso", lambda: "2026-01-03T00:00:01+00:00")
    assert budget.quote_run("a")["allowed"]


def test_api_quotes_actual_read_cache_price_and_over_budget(client, conn):
    from tests.unit.test_query_cache_variant import SQL

    p = Plan(card=card(), expected_bytes=MIB, mode="enforced", org_daily="0.70")
    payload = dict(revision=0, plan=p.model_dump(mode="json"))
    put = client.put("/usage/sql/plan", json=payload)
    assert put.status_code == 200, put.text
    assert client.put("/usage/sql/plan", json=payload).status_code == 409
    estimate = client.get("/usage/sql/estimate").json()
    assert estimate["estimate"]["high_usd"] == "0.60"
    run = dict(
        sql=SQL,
        conn_id=conn,
        limit=5,
        use_cache=True,
        format="typed",
        price_revision=estimate["revision"],
    )
    assert (
        client.post("/query/run", json=dict(run, price_revision=0)).status_code == 409
    )
    one = client.post("/query/run", json=run).json()
    measured = one["run_cost"]["resolution"]["measured"]
    assert (
        measured["usd"] == "0.60"
        and measured["usage"]["statements"] == 1
        and measured["usage"]["result_bytes"] > 0
    )
    assert one["run_id"] and one["receipt_id"]
    two = client.post("/query/run", json=run).json()
    assert two["cached"] and two["run_cost"]["resolution"]["measured"]["usd"] == "0.10"
    assert client.post("/query/run", json=run).status_code == 409
    assert len(client.get("/usage/sql").json()["runs"]) == 2
    assert (
        client.post("/query/count", json=dict(conn_id=conn, sql=SQL)).status_code == 409
    )


def test_invoice_idempotence_partial_overlap_and_discrepancy(client, monkeypatch):
    from pramanyx.security import audit
    from pramanyx.govern.sql_meter import actor
    from pramanyx.org.context import current_org_id

    monkeypatch.setattr(
        audit, "safe_statement_traces", lambda *_: [dict(id="history-1", trace_id=None)]
    )
    configure()
    budget.quote_run(actor(), ticket="ticket")
    budget.settle(
        actor(),
        "ticket",
        (Attempt(outcome="success", statements=1),),
        history_id="history-1",
    )
    line = dict(
        day="2026-01-03",
        line="vendor/invoice/1",
        service="warehouse",
        usd="1.20",
        run="history-1",
    )
    extra = dict(day="2026-01-03", line="vendor/invoice/2", service="other", usd="0.05")
    data = dict(
        org=current_org_id(),
        start="2026-01-01",
        total_usd="1.25",
        charges=[line, extra],
    )
    post = "/usage/sql/bills"
    assert client.post(post, json=dict(data, total_usd="1.24")).status_code == 409
    assert client.post(post, json=dict(data, org="foreign")).status_code == 403
    assert client.post(post, json=dict(data, charges=[line, line])).status_code == 422
    assert client.post("/usage/reconcile", json=data).status_code == 200
    assert not budget.spending(actor())["bills"]
    assert client.post(post, json=data).json() == dict(
        recorded=True, unallocated_usd="0.05"
    )
    assert (
        client.post(post, json=dict(data, charges=[extra, line])).json()["recorded"]
        is False
    )
    new = dict(extra, line="vendor/invoice/3")
    assert client.post(post, json=dict(data, charges=[new, line])).status_code == 409
    assert (
        client.post(post, json=dict(data, charges=[new], total_usd="0.05")).status_code
        == 200
    )
    costs = budget.detail(actor(), "ticket", "ticket")
    assert costs["invoiced_usd"] == "1.20" and costs["billed_lines"] == 1
    assert costs["resolution"]["measured"]["usd"] == "0.60"
    assert budget.quote_run(actor(), cached=True)["allowed"]
    assert len(budget.spending(actor())["bills"]) == 2


def test_real_duckdb_retry_gets_another_hold(client, conn):
    sql = "SELECT JULIANDAY(DATE '2024-01-02') - JULIANDAY(DATE '2024-01-01') AS days FROM t LIMIT 1"
    req = dict(conn_id=conn, sql=sql, format="typed", source="query_workbench")
    configure(org_daily="1.00")
    denied = client.post("/query/run", json=req)
    assert denied.status_code == 409 and "retry withheld" in denied.text, denied.text
    failed = client.get("/usage/sql").json()["runs"][0]
    assert failed["resolution"]["measured"]["usd"] == "0.60"
    configure(org_daily="3.00")
    response = client.post("/query/run", json=req)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["rows"] == [[1]], result
    charged = result["run_cost"]
    assert charged["estimate"]["original_high_usd"] == "0.60"
    assert charged["estimate"]["high_usd"] == "1.30"
    assert charged["resolution"]["measured"]["usd"] == "1.10"
    assert [a["outcome"] for a in charged["resolution"]["attempts"]] == [
        "failed",
        "success",
    ]


def test_inflight_cancellation_charges_one_dispatch(db):
    import asyncio
    from pramanyx.govern.sql_meter import actor, metered_read
    from pramanyx.routers.query import QueryAborted, _run_watched
    from tests.unit.test_query_cancellation import _Request, _work_for

    configure()

    async def cancel():
        async with metered_read() as meter:
            await meter.admit()
            meter.dispatched = True
            try:
                await _run_watched(
                    db,
                    _work_for(db),
                    request=_Request(disconnect_after=0.8),
                    limit_ms=5000,
                )
            except QueryAborted as exc:
                assert exc.reason == "cancelled"
                raise asyncio.CancelledError() from exc

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(cancel())
    (cost,) = budget.spending(actor())["runs"]
    assert cost["resolution"]["outcome"] == "cancelled"
    assert cost["resolution"]["measured"]["usd"] == "0.60"
    assert cost["reserved_usd"] == "0.00"


def test_missing_transfer_price_with_zero_estimate_still_held():
    configure(card=card(egress_per_mib=None), expected_bytes=0)
    with pytest.raises(budget.Declined, match="Missing rates"):
        budget.quote_run("u", ticket="a")


def test_count_and_page_reconcile_distinct_history_records(client, conn):
    from tests.unit.test_query_cache_variant import SQL

    configure(org_daily="1.50")
    ids = []
    for path, extra in [("count", {}), ("more", dict(offset=5, limit=5))]:
        response = client.post(
            f"/query/{path}", json=dict(conn_id=conn, sql=SQL, **extra)
        )
        assert response.status_code == 200, response.text
        result = response.json()
        assert not result["error"]
        if path == "count":
            assert result["total"] == 50
        else:
            assert len(result["rows"]) == 5
        assert (
            result.get("run_id")
            and result["run_id"] == result["run_cost"]["history_id"]
        )
        run_id = result["run_id"]
        ids.append(run_id)
        history = client.get(f"/query/history/{conn}", params=dict(run_id=run_id))
        assert history.status_code == 200, history.text
        item = history.json()["items"][0]
        assert item["id"] == run_id
        assert item["run_cost"]["ticket"] == result["run_cost"]["ticket"]
    assert len(set(ids)) == 2
