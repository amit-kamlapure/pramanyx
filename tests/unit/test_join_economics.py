"""Independent budget, consistency and no-partial-result checks for batched joins."""
import re
from datetime import datetime, timedelta, timezone

import duckdb
import pytest

from pramanyx.connectors.remote_join import (
    JoinBudget, SourceTime, batched_foreach_join, cross_source_join, preview_join,
)
from pramanyx.control_plane.contracts.execution import QueryResult
from pramanyx.db import connection
from pramanyx.db.pool import ConnectionPool


def driver(*keys):
    return QueryResult(hypothesis_id="left", sql="", columns=["k"], rows=[[k] for k in keys], row_count=len(keys))


class Observed(connection.DuckDBConnection):
    """Observe the data returned by the source, before join processing."""

    def __init__(self, path, setup):
        with duckdb.connect(str(path)) as db:
            db.execute(setup)
        super().__init__(path, connection_id=path.stem)
        self.calls = []

    def execute_bounded(self, label, sql, max_rows, **kwargs):
        result = super().execute_bounded(label, sql, max_rows, **kwargs)
        self.calls.append((label, sql, result.rows))
        return result


@pytest.fixture
def sources(tmp_path, monkeypatch):
    left = Observed(tmp_path / "one.duckdb", "CREATE TABLE orders AS SELECT * FROM (VALUES "
                    "('A'), ('A'), ('B')) t(k)")
    right = Observed(tmp_path / "two.duckdb", "CREATE TABLE labels AS SELECT * FROM (VALUES "
                     "('A', 10), ('A', 15), ('B', 9)) t(k, amount)")
    # Keep the observed databases alive between calls, like the production pool.
    pool = ConnectionPool()
    monkeypatch.setattr(connection, "open_connection_for",
                        lambda cid: pool.acquire(cid, lambda: {"one": left, "two": right}[cid]))
    try:
        yield left, right
    finally:
        pool.clear()
        left.close()
        right.close()


def run(budget, **kwargs):
    return cross_source_join("one", "SELECT k FROM orders;", "k", "two", "k",
                             right_sql="SELECT k, amount FROM labels;", budget=budget, **kwargs)


def test_two_source_preflight_only_requests_scalar_metadata(sources):
    left, right = sources
    result = run(JoinBudget(5))
    assert result.error and "transfer budget" in result.error and not result.rows
    assert result.economics["estimated_transfer_rows"] == 6
    assert result.economics["transfer_rows"] == result.economics["keys_sent"] == 0
    probes = [rows for _, _, rows in left.calls + right.calls]
    assert [rows[0][:-1] for rows in probes] == [["3", "2"], ["3"]]
    assert all(len(rows) == 1 and re.fullmatch("[0-9a-f]{32}", rows[0][-1])
               and rows[0][-1] not in str(result.economics) for rows in probes)
    assert all(label == "__remote_join_count__" and " IN (" not in sql for label, sql, _ in left.calls + right.calls)


def test_over_driver_or_key_limit_never_touches_right_source(sources):
    left, right = sources
    for limit in (JoinBudget(2), JoinBudget(50, max_keys=1), JoinBudget(50, max_batches=0)):
        result = run(limit)
        assert result.error and not result.economics["allowed"]
    assert len(left.calls) == 3 and not right.calls
    assert all(label == "__remote_join_count__" for label, *_ in left.calls)


def test_exact_budget_counts_payload_once_and_records_both_reads(sources):
    result = run(JoinBudget(6, 2, 1))
    assert not result.error and sorted(result.rows) == sorted([["A", "A", "10"], ["A", "A", "15"]] * 2 +
                                                             [["B", "B", "9"]])
    report = result.model_dump()["economics"]
    assert report["allowed"] and report["consistency"] == "best_effort"
    assert report["transfer_rows"] == report["estimated_transfer_rows"] == 6
    assert report["count_probes"] == 2 and report["keys_sent"] == 2 and report["output_rows"] == 5
    times = [datetime.fromisoformat(report["sources"][side]["read_at"]) for side in ("left", "right")]
    assert times[0] <= times[1] and all(t.tzinfo for t in times)
    assert [report["sources"][side]["connection_id"] for side in ("left", "right")] == ["one", "two"]
    assert all(s["as_of"] is None and s["freshness"] == "unknown" for s in report["sources"].values())


def test_source_guard_handles_obsolete_matching_row_bound(sources):
    _, right = sources
    result = run(JoinBudget(5), right_rows=2)
    assert result.error and not result.rows and result.economics["right_rows"] == 0
    # The driver fit. No row from the enlarged lookup crossed the door, even though
    # DuckDB's bounded reader normally fetches all rows before slicing.
    assert len(right.calls) == 1 and right.calls[0][2] == [["NULL", "NULL", "NULL", "3"]]


def test_driver_growth_cannot_spend_the_lookup_reservation(sources, monkeypatch):
    left, right = sources
    execute = left.execute_bounded

    def growing(label, sql, *args, **kwargs):
        if label == "__remote_join_left__":
            left._conn.execute("CREATE TEMP TABLE orders AS SELECT * FROM main.orders UNION ALL SELECT 'C'")
        return execute(label, sql, *args, **kwargs)

    monkeypatch.setattr(left, "execute_bounded", growing)
    result = run(JoinBudget(6))
    assert result.error and not result.rows and result.economics["transfer_rows"] == 0
    assert left.calls[-1][2] == [["NULL", "1", "4"]]  # masked row, NULL marker, count
    assert [label for label, *_ in right.calls] == ["__remote_join_count__"]


def test_unknown_driver_clock_is_preserved_and_no_key_means_no_probe(sources):
    _, right = sources
    result = batched_foreach_join(driver(None, ""), "k", right, "k", right_table="labels", budget=JoinBudget(2))
    assert not result.rows and not result.error and not right.calls
    assert result.economics["transfer_rows"] == 2 and result.economics["batches"] == 0
    assert all(source["read_at"] is None for source in result.economics["sources"].values())


def test_canonical_keys_and_estimated_overrun_make_no_right_request(sources):
    _, right = sources
    result = batched_foreach_join(driver("1.0", "1", "2", "2"), "k", right, "k",
                                  right_table="labels", budget=JoinBudget(6), right_rows=3)
    assert result.error and not right.calls
    assert result.economics["distinct_keys"] == 2 and result.economics["estimated_transfer_rows"] == 7
    assert result.economics["transfer_rows"] == 4 and result.economics["keys_sent"] == 0


def test_missing_count_does_not_fall_back_to_unbounded_read(sources):
    _, right = sources
    result = batched_foreach_join(driver("A"), "k", right, "k", right_table="unknown", budget=JoinBudget(6))
    assert result.error and not result.rows and not result.economics["allowed"]
    assert len(right.calls) == 1 and right.calls[0][0] == "__remote_join_count__"


def test_later_chunk_cannot_be_skipped_at_exact_cap(sources):
    _, right = sources
    result = batched_foreach_join(driver("A", "B"), "k", right, "k", right_table="labels",
                                  key_chunk=1, max_right_rows=2)
    assert result.error and result.rows == [] and len(right.calls) == 2
    fits = batched_foreach_join(driver("A", "absent"), "k", right, "k", right_table="labels",
                                key_chunk=1, max_right_rows=2, budget=JoinBudget(4), right_rows=2)
    assert not fits.error and fits.row_count == 2 and fits.economics["batches"] == 2


def test_reconciliation_cannot_reset_transfer_or_request_limits(sources):
    _, right = sources
    kwargs = dict(right_sql="SELECT 'right_' || amount AS k FROM labels", reconcile=True)
    for budget in [JoinBudget(3), JoinBudget(20, max_keys=1), JoinBudget(20, max_batches=1)]:
        failed = batched_foreach_join(driver("book_10"), "k", right, "k", **kwargs, budget=budget, right_rows=0)
        assert failed.error and "transfer budget" in failed.error
        assert failed.economics["batches"] == failed.economics["keys_sent"] == 1
    healed = batched_foreach_join(driver("book_10"), "k", right, "k", **kwargs, budget=JoinBudget(4))
    assert not healed.error and healed.rows == [["book_10", "right_10"]]
    assert healed.economics["keys_sent"] == healed.economics["batches"] == 2
    assert healed.economics["right_rows"] == 1 and healed.economics["transfer_rows"] == 2


def test_read_clock_is_not_a_snapshot_and_a_stale_leg_changes_the_answer_label(sources):
    stamp = datetime.now(timezone.utc)
    common = SourceTime(as_of=stamp, applied_cutoff=stamp)
    same = run(JoinBudget(6), left_time=common, right_time=common, max_age_seconds=300)
    assert not same.error and same.economics["consistency"] == "common_cutoff"
    assert same.economics["common_cutoff"] == stamp.isoformat()
    stale = SourceTime(as_of=stamp - timedelta(hours=1))
    older = run(JoinBudget(6), left_time=common, right_time=stale, max_age_seconds=300)
    assert older.rows == same.rows and older.economics["consistency"] == "stale"
    assert older.economics["stale_sources"] == ["right"] and "right" in older.caveats[-1]
    assert older.economics["sources"]["right"]["as_of"] == stale.as_of.isoformat()
    assert older.economics["common_cutoff"] is None


def test_preview_distinguishes_time_evidence_and_unknown_counts():
    stamp = datetime(2026, 1, 1, tzinfo=timezone.utc)
    args = dict(left_rows=5, distinct_keys=3, key_chunk=2, budget=JoinBudget(8), now=stamp)
    seen = SourceTime(read_at=stamp, as_of=stamp)
    plan = preview_join(**args, right_rows=3, left_time=seen, right_time=seen)
    assert plan["allowed"] and plan["batches"] == 2 and plan["consistency"] == "best_effort"
    assert not preview_join(**args, right_rows=None)["allowed"]
    assert not preview_join(**args, right_rows=4)["allowed"]
    assert preview_join(**args, right_rows=3, left_time=SourceTime(applied_cutoff=stamp),
                        right_time=SourceTime(applied_cutoff=stamp - timedelta(seconds=1)))["consistency"] == "best_effort"
    with pytest.raises(ValueError):
        SourceTime(as_of=stamp.replace(tzinfo=None))


@pytest.mark.parametrize("value", [-1, 1.2, True, "10"])
def test_invalid_limits_never_pass(value):
    with pytest.raises(ValueError):
        JoinBudget(value)
    with pytest.raises(ValueError):
        preview_join(left_rows=1, distinct_keys=1, right_rows=value, budget=JoinBudget(4))


def test_unread_sources_do_not_claim_freshness_or_a_common_cutoff(sources):
    stamp = datetime.now(timezone.utc)
    clock = SourceTime(as_of=stamp, applied_cutoff=stamp)
    refused = run(JoinBudget(0), left_time=clock, right_time=clock)
    report = refused.economics
    assert refused.error and report["transfer_rows"] == 0 and report["common_cutoff"] is None
    assert all(s["read_at"] is s["as_of"] is s["applied_cutoff"] is None for s in report["sources"].values())
    skipped = batched_foreach_join(driver(None), "k", sources[1], "k", right_table="labels",
                                   left_time=clock, right_time=clock, budget=JoinBudget(1))
    assert skipped.economics["consistency"] == "best_effort"
    assert skipped.economics["sources"]["right"]["applied_cutoff"] is None
    assert skipped.economics["sources"]["left"]["as_of"] == stamp.isoformat()


def test_same_size_driver_key_growth_stays_at_source(sources, monkeypatch):
    left, right = sources
    execute = left.execute_bounded

    def change_keys(label, sql, *args, **kwargs):
        if label == "__remote_join_left__":
            left._conn.execute("CREATE TEMP TABLE orders AS SELECT * FROM (VALUES ('A'), ('B'), ('C')) t(k)")
        return execute(label, sql, *args, **kwargs)

    monkeypatch.setattr(left, "execute_bounded", change_keys)
    result = run(JoinBudget(6, max_keys=2))
    assert result.error and "key reservation" in result.error and not result.rows
    assert result.economics["transfer_rows"] == 0
    assert all(row[0] == "NULL" for row in left.calls[-1][2])
    assert [label for label, *_ in right.calls] == ["__remote_join_count__"]


def test_preflight_missing_link_does_not_return_driver_as_success(sources):
    left = driver("A")
    result = batched_foreach_join(left, "missing", sources[1], "k", right_table="labels", budget=JoinBudget(4))
    assert result.error and not result.rows and not sources[1].calls


def test_budgeted_null_key_does_not_send_or_match_the_literal_null(sources):
    _, right = sources
    for sql, keys, expected in [
        ("SELECT NULL::VARCHAR AS k", 0, []),
        ("SELECT NULL::VARCHAR AS k UNION ALL SELECT 'NULL'", 1, [["NULL", "NULL"]]),
    ]:
        data = cross_source_join("one", sql, "k", "two", "k", right_sql="SELECT 'NULL' AS k",
                                 budget=JoinBudget(3, max_keys=keys, max_batches=keys))
        assert not data.error and data.rows == expected
        assert data.economics["keys_sent"] == data.economics["batches"] == keys
        if not keys:
            assert not right.calls


def test_native_budget_wrapper_translates_only_its_own_identifiers():
    from types import SimpleNamespace

    from pramanyx.connectors.join_economics import JoinMeter
    from pramanyx.connectors.remote_join import _read

    statements = []

    def observe(label, sql, limit, **kwargs):
        statements.append(sql)
        return QueryResult(hypothesis_id=label, sql=sql, columns=[], rows=[], row_count=0, error="stop")

    warehouse = SimpleNamespace(writes_native_sql=True, dialect="bigquery", execute_bounded=observe)
    native = "SELECT DATE_TRUNC(d, MONTH) AS region FROM `local.synthetic`"
    meter = JoinMeter(JoinBudget(5), SourceTime(), SourceTime(), None, key_bounds={"region": 2})
    _read(warehouse, "__fed_driver__", native, 5, meter, "left")
    assert len(statements) == 1 and statements[0].count(native) == 1
    assert 'COUNT(DISTINCT `region`)' in statements[0]


def test_repeated_chain_cannot_overwrite_transfer_evidence():
    from pramanyx.connectors.join_economics import ChainBudget, TransferRefused

    with pytest.raises(TransferRefused, match="one step per connection"):
        ChainBudget(JoinBudget(10), ["a", "b", "a"])


def test_inconsistent_key_probe_holds_driver(sources, monkeypatch):
    left, right = sources

    def bad_probe(label, sql, *args, **kwargs):
        assert label == "__remote_join_count__"
        return QueryResult(hypothesis_id=label, sql=sql, columns=["rows", "keys", "__px_stamp"],
                           rows=[[1, 2, "a" * 32]], row_count=1)

    monkeypatch.setattr(left, "execute_bounded", bad_probe)
    rejected = run(JoinBudget(20))
    assert "distinct key count" in rejected.error and not rejected.rows and not right.calls
    assert rejected.economics["transfer_rows"] == 0


def test_by_id_releases_both_sources_on_refusal_and_success(sources, monkeypatch):
    closed = []
    release = ConnectionPool.release

    def observe(self, db):
        closed.append(db._connection_id)
        release(self, db)

    monkeypatch.setattr(ConnectionPool, "release", observe)
    assert run(JoinBudget(1)).error
    assert closed == ["two", "one"]
    closed.clear()
    assert not run(JoinBudget(6)).error
    assert closed == ["two", "one"]
