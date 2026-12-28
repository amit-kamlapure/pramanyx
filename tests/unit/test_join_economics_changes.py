"""Same-size changes under skew. The only writers are private DuckDB fixtures."""
from collections import Counter
from datetime import datetime, timezone
from time import perf_counter

import pytest
from fastapi import HTTPException

from pramanyx.agent import combine as guided
from pramanyx.agent import federated_planner as planner
from pramanyx.connectors.remote_join import JoinBudget, SourceTime, batched_foreach_join, cross_source_join
from pramanyx.control_plane.contracts.execution import QueryResult
from pramanyx.db import connection
from pramanyx.rbac import row_policy
from tests.unit.test_combine_sources import selection as selection
from tests.unit.test_join_economics import driver, sources as sources


@pytest.mark.parametrize("stage", ["check", "sum"])
@pytest.mark.parametrize("side", ["facts", "lookup"])
def test_guided_same_size_edit_withholds_total_and_clean_retry_recomputes(selection, monkeypatch, side, stage):
    body, _ = selection
    body.stage = stage
    cid = getattr(body, side).connection_id
    original = guided._read
    changed = False

    def read(source, sql, limit):
        nonlocal changed
        rows = original(source, sql, limit)
        if source == cid and not changed:
            changed = True
            db = connection.open_connection_for(cid)
            try:
                # Two East facts and one West fact. Keep both counts,
                # distinct keys, label set and grand total unchanged.
                if side == "lookup":
                    db._conn.execute("""CREATE TEMP TABLE areas AS SELECT id,
                        CASE id WHEN 1 THEN 'West' ELSE 'East' END AS region FROM main.areas""")
                else:
                    db._conn.execute("""CREATE TEMP TABLE sales AS SELECT region_id,
                        CASE amount WHEN 0.10 THEN 44.70 WHEN 44.70 THEN 0.10 ELSE amount END AS amount
                        FROM main.sales""")
            finally:
                db.close()
        return rows

    monkeypatch.setattr(guided, "_read", read)
    with pytest.raises(HTTPException, match="changed") as exc:
        guided.combine(body)
    assert exc.value.status_code == 409 and changed
    body.stage = "sum"
    retry = guided.combine(body)
    expected = [["East", "44.70"], ["West", "0.30"]] if side == "lookup" else [
        ["East", "44.90"], ["West", "0.10"]]
    assert retry["groups"] == expected and retry["actual_transfer_rows"] == 5


def test_edits_outside_visible_rows_do_not_affect_comparison(selection, monkeypatch):
    body, _ = selection
    body.stage = "sum"
    body.max_rows = 3
    monkeypatch.setattr(connection, "_row_policy_principal", lambda: ("synthetic", "synthetic", []))
    monkeypatch.setattr(row_policy, "resolve_row_filters", lambda *_: {"sales": "region_id = 1", "areas": "id = 1"})
    original = guided._read

    def read(cid, sql, limit):
        rows = original(cid, sql, limit)
        if cid == body.lookup.connection_id and sql.startswith("SELECT count(*)"):
            db = connection.open_connection_for(cid)
            try:
                db._conn.execute("""CREATE TEMP TABLE areas AS SELECT id,
                    CASE id WHEN 2 THEN 'Hidden' ELSE region END AS region FROM main.areas""")
            finally:
                db.close()
        return rows

    monkeypatch.setattr(guided, "_read", read)
    result = guided.combine(body)
    assert result["groups"] == [["East", "0.30"]] and result["actual_transfer_rows"] == 3
    assert result["rows"] == [2, 1] and "Hidden" not in str(result)


@pytest.mark.parametrize("grow", [False, True])
def test_guided_empty_source_needs_positive_confirmation(selection, monkeypatch, grow):
    body, _ = selection
    body.stage = "sum"
    cid = body.facts.connection_id
    db = connection.open_connection_for(cid)
    try:
        db._conn.execute("CREATE TEMP TABLE sales AS SELECT * FROM main.sales LIMIT 0")
    finally:
        db.close()
    if not grow:
        report = guided.combine(body)
        assert report["actual_transfer_rows"] == 2 and not report["allowed"] and not report["groups"]
        return
    original = guided._read

    def read(source, sql, limit):
        rows = original(source, sql, limit)
        if source == cid and sql.startswith("SELECT count(*)"):
            db = connection.open_connection_for(cid)
            try:
                db._conn.execute("INSERT INTO sales VALUES (1, 2.00)")
            finally:
                db.close()
        return rows

    monkeypatch.setattr(guided, "_read", read)
    with pytest.raises(HTTPException, match="changed"):
        guided.combine(body)


@pytest.mark.parametrize("change_after_probe", [1, 2])
def test_three_step_plan_does_not_replace_a_changed_estimate(selection, monkeypatch, change_after_probe):
    body, third = selection
    ids = [body.facts.connection_id, body.lookup.connection_id, third]
    plan = planner.FederatedPlan(steps=[
        planner.FederatedStep(source=0, sql=body.facts.sql(), join_key="region_id"),
        planner.FederatedStep(source=1, sql=body.lookup.sql(), join_key="id", left_key="region_id"),
        planner.FederatedStep(source=2, sql="SELECT id, region AS label FROM areas", join_key="id", left_key="id"),
    ])
    monkeypatch.setattr(planner, "plan_federated", lambda *_: plan)
    execute = connection.DuckDBConnection.execute_bounded
    probes = 0

    def read(db, label, *args, **kwargs):
        nonlocal probes
        result = execute(db, label, *args, **kwargs)
        if db._connection_id == third and label == "__remote_join_count__":
            probes += 1
            if probes == change_after_probe:
                db._conn.execute("""CREATE TEMP TABLE areas AS SELECT id,
                    CASE region WHEN 'West' THEN 'East' WHEN 'East' THEN 'West' ELSE region END AS region
                    FROM main.areas""")
        return result

    monkeypatch.setattr(connection.DuckDBConnection, "execute_bounded", read)
    held = planner.answer_federated("synthetic", ids, budget=JoinBudget(8))
    assert held.result.error and not held.result.rows and probes == 2
    report = held.economics
    assert report["consistency"] == "changed" and report["changed_source"] == third
    assert report["blocked_step"] == 2 and report["transfer_rows"] == 5
    assert report["keys_sent"] == 2 * change_after_probe and report["sources"][third]["transfer_rows"] == 0
    retry = planner.answer_federated("synthetic", ids, budget=JoinBudget(8))
    assert not retry.result.error and Counter(r[-1] for r in retry.result.rows) == {"West": 2, "North": 2}


def test_same_named_scalar_does_not_shadow_the_whole_row(sources):
    result = cross_source_join("one", "SELECT k, 1 AS __estimate FROM orders", "k", "two", "k",
                               right_sql="SELECT k, amount AS __estimate FROM labels", budget=JoinBudget(6))
    assert not result.error and result.economics["transfer_rows"] == 6
    assert Counter(row[-1] for row in result.rows) == {"10": 2, "15": 2, "9": 1}


@pytest.mark.parametrize("budget", [None, JoinBudget(12)])
def test_overlapping_source_predicates_preserve_exact_key_multiplicity(sources, budget):
    _, lookup = sources
    lookup._conn.execute("""CREATE TEMP TABLE prices(k VARCHAR COLLATE NOCASE, amount INTEGER);
                            INSERT INTO prices VALUES ('A', 10), ('A', 10), ('a', 7)""")
    left = driver("A", "A", "a")

    def join(chunk, cap):
        return batched_foreach_join(left, "k", lookup, "k", right_table="prices", right_cols=["amount"],
                                    key_chunk=chunk, budget=cap)

    single, split = join(2, budget), join(1, budget)
    assert not single.error and not split.error
    # Real duplicate prices and repeated facts both count. Fetching the same
    # prices again under a broader source collation adds only physical cost.
    assert Counter(map(tuple, single.rows)) == Counter(map(tuple, split.rows)) == {
        ("A", "10"): 4, ("a", "7"): 1}
    assert single.economics["right_rows"] == 3 and split.economics["right_rows"] == 6
    assert split.economics["transfer_rows"] == 9 and split.economics["batches"] == 2
    if budget:
        held = join(1, JoinBudget(8))
        assert held.error and not held.rows and held.economics["transfer_rows"] == 6


def test_numeric_source_coercion_across_default_batches_cannot_repeat_a_match(sources):
    _, lookup = sources
    left = driver("01", *(str(k) for k in range(2, 1001)), "1")
    result = batched_foreach_join(left, "k", lookup, "k", right_sql="SELECT 1 AS k, 9 AS amount",
                                  right_cols=["amount"], budget=JoinBudget(1003))
    assert not result.error and result.rows == [["1", "9"]]
    assert result.economics["keys_sent"] == 1001 and result.economics["right_rows"] == 2


@pytest.mark.parametrize("budget", [None, JoinBudget(4)])
def test_projected_column_named_like_internal_join_key_cannot_redirect_a_match(sources, budget):
    _, lookup = sources
    result = batched_foreach_join(driver("A", "B"), "k", lookup, "k",
                                  right_sql="SELECT * FROM (VALUES ('A', 'B'), ('B', 'B')) t(k, __jk)",
                                  right_cols=["__jk"], budget=budget)
    assert not result.error and result.columns == ["k", "__jk"]
    assert result.rows == [["A", "B"], ["B", "B"]]


def test_reordering_identical_rows_is_safe(sources, monkeypatch):
    _, lookup = sources
    execute = lookup.execute_bounded

    def reorder(label, *args, **kwargs):
        result = execute(label, *args, **kwargs)
        if label == "__remote_join_count__":
            lookup._conn.execute("CREATE TEMP TABLE labels AS SELECT * FROM main.labels ORDER BY k DESC, amount DESC")
        return result

    monkeypatch.setattr(lookup, "execute_bounded", reorder)
    result = batched_foreach_join(driver("A", "B"), "k", lookup, "k", right_table="labels",
                                  right_cols=["amount"], budget=JoinBudget(5))
    assert not result.error and sorted(result.rows) == [["A", "10"], ["A", "15"], ["B", "9"]]


def test_missing_comparison_never_loads_payload(sources, monkeypatch):
    _, lookup = sources
    execute = lookup.execute_bounded

    def corrupt(label, *args, **kwargs):
        result = execute(label, *args, **kwargs)
        if label == "__remote_join_count__":
            result.rows[0][-1] = "missing"
        return result

    monkeypatch.setattr(lookup, "execute_bounded", corrupt)
    result = batched_foreach_join(driver("A"), "k", lookup, "k", right_table="labels", budget=JoinBudget(4))
    assert result.error and not result.rows and result.economics["keys_sent"] == 0
    assert len(lookup.calls) == 1


def test_empty_first_batch_still_binds_reconciliation_to_its_source(sources, monkeypatch):
    _, lookup = sources
    execute = lookup.execute_bounded

    def change(label, *args, **kwargs):
        result = execute(label, *args, **kwargs)
        if label == "__remote_join__":
            lookup._conn.execute("CREATE TEMP TABLE labels AS SELECT k, amount + 1 AS amount FROM main.labels")
        return result

    monkeypatch.setattr(lookup, "execute_bounded", change)
    result = batched_foreach_join(driver("book_11"), "k", lookup, "k",
                                  right_sql="SELECT 'code_' || amount AS k FROM labels",
                                  right_rows=0, reconcile=True, budget=JoinBudget(4))
    assert result.error and result.economics["consistency"] == "changed" and not result.rows
    assert result.economics["batches"] == 1 and result.economics["right_rows"] == 0


def test_empty_driver_does_not_export_internal_comparison(sources):
    left, right = sources
    sql = "SELECT k FROM orders WHERE FALSE"
    result = cross_source_join("one", sql, "k", "two", "k", right_table="labels", budget=JoinBudget(0))
    assert not result.error and not result.rows and not right.calls
    assert left.calls[0][2][0][-1] not in str(result.model_dump())


@pytest.mark.parametrize("side", ["left", "right"])
def test_same_count_and_keys_block_changed_payload_at_source(sources, side, monkeypatch):
    left, right = sources
    db = left if side == "left" else right
    execute = db.execute_bounded
    changed = False

    def read(label, *args, **kwargs):
        nonlocal changed
        result = execute(label, *args, **kwargs)
        if not changed and label == "__remote_join_count__":
            changed = True
            if side == "left":
                db._conn.execute("CREATE TEMP TABLE orders AS SELECT * FROM (VALUES ('A'), ('B'), ('B')) t(k)")
            else:
                db._conn.execute("CREATE TEMP TABLE labels AS SELECT * FROM (VALUES ('A', 10), ('A', 9), ('B', 15)) t(k, amount)")
        return result

    monkeypatch.setattr(db, "execute_bounded", read)
    stamp = SourceTime(applied_cutoff=datetime.now(timezone.utc))
    result = cross_source_join("one", "SELECT k FROM orders", "k", "two", "k",
                               right_table="labels", right_cols=["amount"], budget=JoinBudget(6),
                               left_time=stamp, right_time=stamp)
    assert changed and result.error and not result.rows
    assert result.economics["transfer_rows"] == (0 if side == "left" else 3)
    assert result.economics["common_cutoff"] is None
    assert result.economics["consistency"] == "changed"
    assert len(db.calls[-1][2]) == 1 and db.calls[-1][2][0][0] == "NULL"


@pytest.mark.parametrize("size", [10, 10_000, 1_000_000])
def test_edit_between_batches_never_joins_two_versions(sources, size, monkeypatch):
    _, lookup = sources
    hot = min(10_000, size)
    lookup._conn.execute("SET threads = 1")
    rows = [["A"] for _ in range(hot + 1)] + [[str(i)] for i in range(size - 2)] + [["B"]]
    left = QueryResult.model_construct(hypothesis_id="driver", sql="", columns=["k"],
                                       rows=rows, row_count=len(rows))
    execute = lookup.execute_bounded
    first = True

    def read(label, *args, **kwargs):
        nonlocal first
        result = execute(label, *args, **kwargs)
        if first and label == "__remote_join__":
            first = False
            lookup._conn.execute("""CREATE TEMP TABLE labels AS SELECT * FROM
                (VALUES ('A', 9), ('A', 15), ('B', 10)) t(k, amount)""")
        return result

    monkeypatch.setattr(lookup, "execute_bounded", read)
    clock = SourceTime(applied_cutoff=datetime.now(timezone.utc))
    chunk = min(1000, size // 2)

    def run(limit):
        return batched_foreach_join(left, "k", lookup, "k", right_table="labels", right_cols=["amount"],
                                    key_chunk=chunk, right_rows=3, budget=JoinBudget(limit),
                                    left_time=clock, right_time=clock)

    assert run(left.row_count + 2).error and not lookup.calls
    start = perf_counter()
    refused = run(left.row_count + 3)
    held = perf_counter()
    assert refused.error and not refused.rows and refused.economics["consistency"] == "changed"
    assert refused.economics["common_cutoff"] is None and refused.economics["batches"] == 2
    assert refused.economics["right_rows"] == 2 and refused.economics["keys_sent"] == 2 * chunk
    retry = run(left.row_count + 3)
    done = perf_counter()
    assert not retry.error and retry.economics["right_rows"] == 3
    assert Counter(map(tuple, retry.rows)) == {("A", "9"): hot + 1, ("A", "15"): hot + 1, ("B", "10"): 1}
    print(size, "distinct keys", refused.economics["keys_sent"], "keys before hold",
          retry.economics["batches"], "retry batches", retry.row_count, "retry rows",
          f"refused in {held-start:.3f}s, retried in {done-held:.3f}s")


@pytest.mark.parametrize("side", ["facts", "lookup"])
def test_total_requires_the_same_visible_projection_as_the_match_check(selection, monkeypatch, side):
    body, _ = selection
    body.stage = "check"
    checked = guided.combine(body)
    assert checked["matched"] == 3
    version = checked["checked_version"]
    body.stage = "sum"
    assert guided.combine(body, if_match=version)["groups"] == [["East", "0.30"], ["West", "44.70"]]
    db = connection.open_connection_for(getattr(body, side).connection_id)
    try:
        if side == "lookup":
            db._conn.execute("""CREATE TEMP TABLE areas AS SELECT id,
                CASE id WHEN 1 THEN 'West' ELSE 'East' END AS region FROM main.areas""")
        else:
            db._conn.execute("""CREATE TEMP TABLE sales AS SELECT region_id,
                CASE amount WHEN 0.10 THEN 44.70 WHEN 44.70 THEN 0.10 ELSE amount END AS amount
                FROM main.sales""")
    finally:
        db.close()
    original = guided._read
    reads = []

    def observe(cid, sql, limit):
        reads.append(sql)
        return original(cid, sql, limit)

    monkeypatch.setattr(guided, "_read", observe)
    with pytest.raises(HTTPException, match="changed") as exc:
        guided.combine(body, if_match=version)
    assert exc.value.status_code == 412
    assert len(reads) == 2 and all(sql.startswith("SELECT count(*)") for sql in reads)
    body.stage = "check"
    fresh = guided.combine(body)["checked_version"]
    assert fresh != version
    body.stage = "sum"
    expected = [["East", "44.70"], ["West", "0.30"]] if side == "lookup" else [
        ["East", "44.90"], ["West", "0.10"]]
    assert guided.combine(body, if_match=fresh)["groups"] == expected
