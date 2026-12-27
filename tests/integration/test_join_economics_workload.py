"""Skewed, materialized drivers at three scales, run against a private DuckDB file."""
from collections import Counter
from time import perf_counter

import duckdb
import pytest

from pramanyx.connectors.remote_join import JoinBudget, batched_foreach_join, preview_join
from pramanyx.control_plane.contracts.execution import QueryResult
from pramanyx.db.connection import DuckDBConnection


@pytest.mark.parametrize("size", [10, 10_000, 1_000_000])
def test_skewed_keys_against_independent_oracle(tmp_path, size):
    # Exactly size DISTINCT keys plus repetitions of key zero. The right side
    # duplicates that same key and contains a non-matching row. Stay inside
    # the engine's normal 50k output cap even at a million distinct keys.
    extra = min(size, 10_000)
    rows = [[str(i)] for i in range(size)]
    rows.extend(["0"] for _ in range(extra))
    left = QueryResult.model_construct(hypothesis_id="driver", sql="", columns=["k"],
                                       rows=rows, row_count=len(rows))
    path = tmp_path / "right.duckdb"
    with duckdb.connect(str(path)) as db:
        db.execute("SET threads = 1")
        db.execute(f"""CREATE TABLE lookup AS
            SELECT i AS k, i + 10 AS v FROM range(0, {size}, 1000) r(i)
            UNION ALL SELECT 0, 11 UNION ALL SELECT -1, 999""")
        # Independent relational answer. Never reuse the engine's dedup, join or preview.
        oracle = db.execute(f"""WITH driver AS (
            SELECT i AS k FROM range({size}) r(i) UNION ALL SELECT 0 FROM range({extra})
        ) SELECT k, v, COUNT(*) FROM driver JOIN lookup USING (k) GROUP BY k, v""").fetchall()
    expected = Counter({(str(k), str(v)): n for k, v, n in oracle})
    batches = (size + 999) // 1000
    matches = len(expected)
    total = size + extra + matches
    budget = JoinBudget(max_rows=total, max_keys=size, max_batches=batches)
    plan = preview_join(left_rows=len(rows), distinct_keys=size, right_rows=matches, budget=budget)
    assert plan["allowed"] and plan["transfer_rows"] == total and plan["batches"] == batches

    class Measured(DuckDBConnection):
        reads = 0
        moved = 0

        def execute_bounded(self, label, sql, max_rows, **kwargs):
            assert label == "__remote_join__" and " IN (" in sql
            self.reads += 1
            res = super().execute_bounded(label, sql, max_rows, **kwargs)
            self.moved += len(res.rows)
            return res

    conn = Measured(path)
    try:
        conn._conn.execute("SET threads = 1")

        def join(limit):
            return batched_foreach_join(left, "k", conn, "k", right_table="lookup", right_cols=["v"],
                                        budget=limit, right_rows=matches)

        refused = join(JoinBudget(max_rows=total - 1))
        assert refused.error and not refused.rows and not refused.economics["allowed"]
        assert conn.reads == conn.moved == 0
        start = perf_counter()
        result = join(budget)
        elapsed = perf_counter() - start
        assert not result.error, result.error
        assert Counter(map(tuple, result.rows)) == expected
        assert conn.reads == batches and conn.moved == matches
        for field in ("transfer_rows", "distinct_keys", "batches", "keys_sent", "right_rows"):
            assert result.economics[field] == plan[field]
        print(f"{size:,} distinct, {len(rows):,} left, {conn.moved:,} right, "
              f"{conn.reads:,} batches, {result.row_count:,} output, {elapsed:.3f}s")
    finally:
        conn.close()
