"""Opt-in #04 smoke and skew tests. Always initialize a new socket-only cluster."""
import os
import subprocess
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from urllib.parse import quote

import duckdb
import psycopg2
import pytest
from fastapi import HTTPException

from pramanyx.agent import combine as guided
from pramanyx.connectors.remote_join import JoinBudget, SourceTime, batched_foreach_join, cross_source_join
from pramanyx.control_plane.contracts.execution import QueryResult
from pramanyx.db import connection, pool, registry


@pytest.fixture(scope="module")
def cluster():
    binaries = Path("/Library/PostgreSQL/18/bin")
    if os.getenv("PRAMANYX_PG_SOCKET_BIN") != str(binaries):
        pytest.skip("opt in with PRAMANYX_PG_SOCKET_BIN=/Library/PostgreSQL/18/bin")
    from tests.unit.test_phase0_postgres import SocketLab

    with TemporaryDirectory(prefix="pg04-", dir="/private/tmp") as directory, pytest.MonkeyPatch.context() as env:
        for key in list(os.environ):
            if key.startswith("PG"):
                env.delenv(key)
        root = Path(directory)
        pg = SocketLab(binaries, root)
        password = root / "password"
        password.write_text(pg.secret + "\n")
        subprocess.run([binaries / "initdb", "-D", pg.data, "-U", "bootstrap", "--no-locale",
                        "--encoding=UTF8", "-A", "scram-sha-256", "--pwfile", password],
                       check=True, stdout=subprocess.DEVNULL)
        password.unlink()
        try:
            pg.start()  # checks the new data directory and empty listen_addresses
            with closing(pg.admin()) as admin, admin.cursor() as cur:
                admin.autocommit = True
                cur.execute("SELECT inet_server_addr(), current_setting('unix_socket_directories'), version()")
                address, socket, version = cur.fetchone()
                assert address is None and socket == directory
                print(version.split(" on ")[0], "private socket")
                cur.execute("CREATE DATABASE lookup04")
            env.setenv("PGPASSWORD", pg.secret)
            yield tuple(f"postgresql://bootstrap@{quote(directory, safe='')}:55432/{name}"
                        for name in ("postgres", "lookup04"))
        finally:
            pg.stop()


@pytest.fixture
def pair(cluster, tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "REGISTRY_DB", tmp_path / "registry.db")
    monkeypatch.setattr("pramanyx.orgsettings.allows.allows", lambda key: key == "copy_rows_across_sources")
    ids = [registry.add_connection(name, "postgres", dsn) for name, dsn in zip(("facts", "lookup"), cluster)]
    try:
        for cid, dbname in zip(ids, ("postgres", "lookup04")):
            with closing(connection.open_connection_for(cid)) as db, db._conn.cursor() as cur:
                assert isinstance(db, connection.PostgresConnection)
                cur.execute("SELECT current_database(), inet_server_addr(), current_setting('transaction_read_only')")
                assert cur.fetchone() == (dbname, None, "on")
        with closing(psycopg2.connect(cluster[0])) as facts, closing(psycopg2.connect(cluster[1])) as lookup:
            facts.autocommit = lookup.autocommit = True
            with facts.cursor() as left, lookup.cursor() as right:
                left.execute("""DROP TABLE IF EXISTS sales;
                    CREATE TABLE sales (k int, amount numeric(10,2));
                    INSERT INTO sales VALUES (1, 0.10), (1, 0.20), (2, 44.70)""")
                right.execute("""DROP TABLE IF EXISTS areas;
                    CREATE TABLE areas (k int, region text);
                    INSERT INTO areas VALUES (1,'East'), (2,'West')""")
                yield ids, left, right
    finally:
        for cid in ids:
            pool.evict_conn(cid)


def test_preflight_and_exact_cap(pair, monkeypatch):
    (a, b), _, _ = pair
    execute = connection.PostgresConnection.execute_bounded
    calls = []

    def observe(db, label, *args, **kwargs):
        result = execute(db, label, *args, **kwargs)
        assert not result.error, result.error
        calls.append((label, result.row_count))
        return result

    monkeypatch.setattr(connection.PostgresConnection, "execute_bounded", observe)

    def run(limit):
        return cross_source_join(a, "SELECT k, amount FROM sales", "k", b, "k",
                                 right_table="areas", right_cols=["region"], budget=JoinBudget(limit, 2, 1))

    refused = run(4)
    assert refused.error and not refused.rows and refused.economics["transfer_rows"] == 0
    assert calls == [("__remote_join_count__", 1)] * 2
    result = run(5)
    assert not result.error, result.error
    assert sorted(result.rows) == [["1", "0.10", "East"], ["1", "0.20", "East"], ["2", "44.70", "West"]]
    assert calls[-2:] == [("__remote_join_left__", 3), ("__remote_join__", 2)]
    assert result.economics["transfer_rows"] == 5 and result.economics["keys_sent"] == 2


def test_internal_aliases_do_not_hide_selected_columns(pair, tmp_path):
    (a, b), _, right = pair
    right.execute("ALTER TABLE areas RENAME COLUMN region TO selected_rows")
    result = cross_source_join(a, "SELECT k, amount AS __estimate FROM sales", "k", b, "k",
                               right_table="areas", right_cols=["selected_rows"], budget=JoinBudget(5))
    assert not result.error, result.error
    assert sorted(result.rows) == [["1", "0.10", "East"], ["1", "0.20", "East"], ["2", "44.70", "West"]]
    body = guided.Combine(facts=dict(connection_id=a, table="sales", key="k", field="amount"),
                          lookup=dict(connection_id=b, table="areas", key="k", field="selected_rows"),
                          stage="sum", max_rows=5)
    assert guided.combine(body)["groups"] == [["East", "0.30"], ["West", "44.70"]]
    # The guided check must render each leg in its own engine's dialect.
    path = tmp_path / "facts.duckdb"
    with duckdb.connect(str(path)) as db:
        db.execute("CREATE TABLE sales AS SELECT 1 AS k, 3.25 AS selected_rows")
    local = registry.add_connection("local", "duckdb", str(path))
    try:
        body.facts = guided.Source(connection_id=local, table="sales", key="k", field="selected_rows")
        assert guided.combine(body)["groups"] == [["East", "3.25"]]
    finally:
        pool.evict_conn(local)


@pytest.mark.parametrize("edit", ["amount", "label", "growth"])
def test_changed_projection_stays_at_source(pair, monkeypatch, edit):
    (a, b), left, right = pair
    execute = connection.PostgresConnection.execute_bounded
    seen = []

    def read(db, label, *args, **kwargs):
        result = execute(db, label, *args, **kwargs)
        if label == "__remote_join_count__" and db._connection_id == b:
            if edit == "amount":
                left.execute("UPDATE sales SET amount = 44.80 - amount WHERE amount IN (0.10, 44.70)")
            elif edit == "label":
                right.execute("UPDATE areas SET region = CASE k WHEN 1 THEN 'West' ELSE 'East' END")
            else:
                right.execute("INSERT INTO areas VALUES (1, 'North')")
        if label != "__remote_join_count__":
            seen.append(result.rows)
        return result

    monkeypatch.setattr(connection.PostgresConnection, "execute_bounded", read)
    result = cross_source_join(a, "SELECT k, amount AS __estimate FROM sales", "k", b, "k",
                               right_sql="SELECT k, region FROM areas", budget=JoinBudget(5))
    assert result.error and not result.rows
    assert result.economics["transfer_rows"] == (0 if edit == "amount" else 3)
    assert result.economics["keys_sent"] == (0 if edit == "amount" else 2)
    assert len(seen[-1]) == 1 and seen[-1][0][:2] == ["NULL", "NULL"]
    if edit == "growth":
        assert seen[-1][0][-1] == "3" and "exceeded" in result.error
    else:
        assert seen[-1][0][-1] == "-2" and result.economics["consistency"] == "changed"


@pytest.mark.parametrize("side", ["facts", "lookup"])
def test_guided_edit_between_count_and_sum(pair, monkeypatch, side):
    (a, b), left, right = pair
    body = guided.Combine(facts=dict(connection_id=a, table="sales", key="k", field="amount"),
                          lookup=dict(connection_id=b, table="areas", key="k", field="region"),
                          stage="sum", max_rows=5)
    assert guided.combine(body)["groups"] == [["East", "0.30"], ["West", "44.70"]]
    original = guided._read
    changed = False

    def read(cid, sql, limit):
        nonlocal changed
        rows = original(cid, sql, limit)
        if not changed and cid == getattr(body, side).connection_id:
            assert sql.startswith("SELECT count(*)")
            if side == "facts":
                left.execute("UPDATE sales SET amount = 44.80 - amount WHERE amount IN (0.10, 44.70)")
            else:
                right.execute("UPDATE areas SET region = CASE k WHEN 1 THEN 'West' ELSE 'East' END")
            changed = True
        return rows

    monkeypatch.setattr(guided, "_read", read)
    with pytest.raises(HTTPException, match="changed") as held:
        guided.combine(body)
    assert changed and held.value.status_code == 409
    retried = guided.combine(body)
    expected = [["East", "44.90"], ["West", "0.10"]] if side == "facts" else [
        ["East", "44.70"], ["West", "0.30"]]
    assert retried["groups"] == expected and retried["actual_transfer_rows"] == 5


def test_both_postgres_legs_preflight_skew_before_moving_rows(pair):
    (a, b), left, right = pair
    left.execute("""CREATE TABLE driver04 AS SELECT generate_series(1, 10000) AS k
                    UNION ALL SELECT 1 FROM generate_series(1, 10000)""")
    right.execute("INSERT INTO areas VALUES (1, 'North')")

    def run(rows):
        return cross_source_join(a, "SELECT k FROM driver04", "k", b, "k",
                                 right_table="areas", right_cols=["region"], budget=JoinBudget(rows, 10000, 10))

    short = run(20002)
    assert short.error and not short.rows and short.economics["estimated_transfer_rows"] == 20003
    assert short.economics["count_probes"] == 2
    assert short.economics["transfer_rows"] == short.economics["keys_sent"] == short.economics["batches"] == 0
    exact = run(20003)
    assert not exact.error, exact.error
    assert exact.economics["transfer_rows"] == 20003 and exact.economics["batches"] == 10
    assert exact.economics["keys_sent"] == 10000 and exact.economics["consistency"] == "best_effort"
    # The result policy still caps the response independently of movement.
    assert exact.row_count == exact.economics["output_rows"] == 20003
    assert len(exact.rows) == 10000
    assert Counter(map(tuple, exact.rows)) <= Counter({("1", "East"): 10001, ("1", "North"): 10001, ("2", "West"): 1})


@pytest.mark.parametrize("size", [10, 10_000, 1_000_000])
def test_skewed_postgres_batches_never_mix_committed_versions(pair, monkeypatch, size):
    (_, cid), _, writer = pair
    extra = min(size, 10_000)
    rows = [[str(i)] for i in range(size)]
    rows.extend(["0"] for _ in range(extra))
    driver = QueryResult.model_construct(hypothesis_id="driver", sql="", columns=["k"],
                                         rows=rows, row_count=len(rows))
    # Two matches for the hot key. Swap one with the very last key after
    # batch one. Preserve the number of rows, distinct keys and total amount.
    writer.execute("""DROP TABLE IF EXISTS prices;
        CREATE TABLE prices AS SELECT i AS k, i + 10 AS amount FROM generate_series(0, %s, 1000) s(i)
        UNION ALL SELECT 0, 15 UNION ALL SELECT %s, 9""", (size - 2, size - 1))
    writer.execute("SELECT count(*) FROM prices")
    matches, = writer.fetchone()
    chunk = min(1000, size // 2)
    batches = size // chunk
    limit = len(rows) + matches
    observed = []
    with closing(connection.open_connection_for(cid)) as lookup:
        execute = lookup.execute_bounded

        def read(label, *args, **kwargs):
            result = execute(label, *args, **kwargs)
            assert label == "__remote_join__" and not result.error, result.error
            observed.append(result.rows)
            if len(observed) == 1:
                writer.execute("UPDATE prices SET amount = 19 - amount WHERE amount IN (9, 10)")
                assert writer.rowcount == 2
            return result

        monkeypatch.setattr(lookup, "execute_bounded", read)

        def run(cap, clock=SourceTime()):
            return batched_foreach_join(driver, "k", lookup, "k", right_table="prices", right_cols=["amount"],
                                        key_chunk=chunk, right_rows=matches, budget=JoinBudget(cap, size, batches),
                                        left_time=clock, right_time=clock)

        short = run(limit - 1)
        assert short.error and not short.rows and short.economics["keys_sent"] == 0 and not observed
        start = perf_counter()
        # Even a synthetic matching cutoff must be cleared on observed drift.
        held = run(limit, SourceTime(applied_cutoff=datetime.now(timezone.utc)))
        seconds = perf_counter() - start
        report = held.economics
        assert held.error and not held.rows and report["consistency"] == "changed"
        assert report["common_cutoff"] is None and report["changed_source"] == "right"
        assert report["batches"] == 2 and report["keys_sent"] == chunk * 2
        assert report["transfer_rows"] == len(rows) + 2 and report["right_rows"] == 2
        assert len(observed) == 2 and len(observed[0]) == 2 and observed[1] == [["NULL", "NULL", "-2"]]
        start = perf_counter()
        retry = run(limit)
        elapsed = perf_counter() - start
        assert not retry.error, retry.error
        assert retry.economics["consistency"] == "best_effort" and retry.economics["common_cutoff"] is None
        assert retry.economics["transfer_rows"] == limit and retry.economics["right_rows"] == matches
        assert retry.economics["keys_sent"] == size and retry.economics["batches"] == batches
        assert len(observed) == batches + 2 and sum(map(len, observed[2:])) == matches

    # Independent relational oracle over the committed values, including fan-out.
    writer.execute("""WITH driver AS (SELECT generate_series(0, %s) AS k
                        UNION ALL SELECT 0 FROM generate_series(1, %s))
                      SELECT k, amount, count(*) FROM driver JOIN prices USING (k) GROUP BY k, amount""",
                   (size - 1, extra))
    expected = {(str(k), str(amount)): n for k, amount, n in writer.fetchall()}
    assert Counter(map(tuple, retry.rows)) == expected
    print(f"{size:,} distinct, {len(rows):,} left, {matches:,} right, {batches:,} batches, "
          f"{retry.row_count:,} output, held {seconds:.3f}s, retry {elapsed:.3f}s")
