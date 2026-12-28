"""Local route comparisons use an uncached statement and advisory rates."""

from copy import deepcopy

from pramanyx.govern import route_estimates
from pramanyx.govern.route_estimates import rank_paths
from pramanyx.govern.run_cost import Plan, PriceCard

MIB = 1024**2


def _plan(statement="0", egress="0", **changes):
    rates = dict(
        source="Local trial",
        effective="2020-01-01",
        platform="0",
        statement=statement,
        egress_per_mib=egress,
    )
    return Plan(card=PriceCard(**(rates | changes)), expected_bytes=MIB)


def _path(connection, plan, elapsed_ms=None, **changes):
    return dict(
        connection=connection,
        plan=plan,
        elapsed_ms=elapsed_ms,
        current=False,
        eligible=True,
        reason="Verified",
    ) | changes


def test_quotes_one_read_without_changing_input_order_or_current_route():
    paths = [
        _path("pg", _plan("10"), current=True, snapshot="v1"),
        _path("duck", _plan("0.50", "2", platform="0.10", included_bytes=MIB // 2)),
    ]
    original = deepcopy(paths)
    pg, duck = rank_paths(paths)
    assert paths == original
    assert pg is not paths[0] and duck is not paths[1]
    assert "plan" not in pg and "plan" not in duck
    assert pg["connection"] == "pg" and pg["snapshot"] == "v1"
    assert pg["current"] and not duck["current"]
    assert (pg["high_usd"], pg["rank"]) == ("10.00", 2)
    assert (duck["low_usd"], duck["high_usd"], duck["rank"]) == ("0.60", "1.60", 1)
    assert duck["price_source"] == "Local trial"
    assert duck["effective"] == "2020-01-01"
    assert duck["missing"] == []


def test_equal_high_prices_compare_low_then_latency_then_current_then_connection():
    plan = _plan("2")
    paths = [
        _path("unknown", plan),
        _path("b", plan, 5),
        _path("a", plan, 5),
        _path("z", plan, 5, current=True),
        _path("fast", plan, 0),
        _path("lower", _plan("1", "1"), 100),
    ]
    expected = {"lower": 1, "fast": 2, "z": 3, "a": 4, "b": 5, "unknown": 6}
    for candidates in (paths, paths[::-1]):
        assert {p["connection"]: p["rank"] for p in rank_paths(candidates)} == expected


def test_only_explicit_zero_ranks_as_free():
    absent, partial, unknown, free = rank_paths(
        [
            _path("absent", None, current=True),
            _path("partial", _plan("1", None, included_bytes=MIB)),
            _path("unknown", _plan(statement=None)),
            _path("free", _plan()),
        ]
    )
    assert absent["missing"] == ["advisory_plan"]
    assert absent["price_source"] == absent["effective"] == ""
    assert partial["low_usd"] == "1.00"
    assert partial["missing"] == ["egress_per_mib"]
    assert unknown["low_usd"] is None and unknown["missing"] == ["statement"]
    for row in (absent, partial, unknown):
        assert row["high_usd"] is None and row["rank"] is None
    assert (free["low_usd"], free["high_usd"], free["rank"]) == ("0.00", "0.00", 1)


def test_rejected_and_enforced_paths_never_reach_estimator(monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError("Unexpected route estimate")

    monkeypatch.setattr(route_estimates.run_cost, "estimate", unexpected)
    enforced = Plan(card=_plan().card, expected_bytes=0, mode="enforced", org_daily="5")
    rejected, budget = rank_paths(
        [
            _path("stale", _plan(), eligible=False, reason="Snapshot changed"),
            _path("budget", enforced),
        ]
    )
    assert not rejected["eligible"] and rejected["reason"] == "Snapshot changed"
    assert rejected["missing"] == []
    assert budget["missing"] == ["advisory_plan"]
    for row in (rejected, budget):
        assert row["rank"] is row["low_usd"] is row["high_usd"] is None
        assert row["price_source"] == row["effective"] == ""


def test_future_card_becomes_available_at_utc_midnight(monkeypatch):
    path = _path("pg", _plan("1", effective="2031-01-01"))
    monkeypatch.setattr(route_estimates, "now_iso", lambda: "2030-12-31T23:59:59+00:00")
    (future,) = rank_paths([path])
    assert future["rank"] is future["low_usd"] is future["high_usd"] is None
    assert future["missing"] == ["future_price_card"]
    assert future["price_source"] == "Local trial"
    assert future["effective"] == "2031-01-01"

    monkeypatch.setattr(route_estimates, "now_iso", lambda: "2031-01-01T00:00:00+00:00")
    (active,) = rank_paths([path])
    assert active["high_usd"] == "1.00" and active["rank"] == 1
    assert active["missing"] == []
