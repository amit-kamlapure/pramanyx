"""PostgreSQL history attribution. Live test uses only a fresh cluster's bootstrap user."""
import os
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

import pytest

from pramanyx.db.connection import PostgresConnection
from pramanyx.db.query_history import rows_from_result
from pramanyx.db.signing import SIGNATURE, is_signed, sign
from pramanyx.ontology.statement_mining import history_statements
from pramanyx.org.context import reset_user_id, set_user_id
from tests.unit.test_phase0_postgres import SocketLab


@pytest.fixture
def history_lab(monkeypatch):
    binaries = os.getenv("PRAMANYX_PG_SOCKET_BIN")
    if not binaries:
        pytest.skip("set PRAMANYX_PG_SOCKET_BIN to PostgreSQL with pg_stat_statements")
    for key in list(os.environ):
        if key.startswith("PG"):
            monkeypatch.delenv(key)
    with tempfile.TemporaryDirectory(prefix="pg-hist-") as directory:
        root = Path(directory)
        pg = SocketLab(Path(binaries), root)
        password = root / "password"
        password.write_text(pg.secret + "\n")
        subprocess.run([
            pg.bin / "initdb", "-D", pg.data, "-U", "bootstrap", "--no-locale",
            "--encoding=UTF8", "-A", "scram-sha-256", "--pwfile", password,
        ], check=True, stdout=subprocess.DEVNULL)
        password.unlink()
        with (pg.data / "postgresql.auto.conf").open("a") as config:
            config.write("""
shared_preload_libraries = 'pg_stat_statements'
compute_query_id = on
logging_collector = on
log_directory = 'log'
log_filename = 'history.log'
log_min_duration_statement = 0
log_line_prefix = '%Q '
""")
        monkeypatch.setenv("PGPASSWORD", pg.secret)
        dsn = f"postgresql://bootstrap@{quote(directory, safe='')}:55432/postgres"
        try:
            pg.start()
            with closing(pg.admin()) as admin, admin, admin.cursor() as cur:
                cur.execute("CREATE EXTENSION pg_stat_statements")
                cur.execute("CREATE TABLE orders(id int, amount int)")
                cur.execute("INSERT INTO orders VALUES (1, 10), (2, 20)")
            yield pg, dsn
        finally:
            pg.stop()


def test_pg_markers_and_uncertain_buckets():
    sql = "SELECT amount FROM orders -- final comment"
    wire = sign(sql, postgres=True)
    assert wire == f"{SIGNATURE} {sql}\n{SIGNATURE}" == sign(wire, postgres=True)
    tail = wire.removeprefix(SIGNATURE + " ")
    assert is_signed(tail, postgres=True) and not is_signed(tail)
    external = [
        "SELECT '/* pramanyx */'",
        "SELECT '/* pramanyx asked_by=fixture */'",
        "SELECT 1 -- /* pramanyx asked_by=fixture */",
        "SELECT 1 /* pramanyx asked_by= */",
        "SELECT 1 /* pramanyx asked_by=invalid name */",
        "SELECT /* pramanyx */ amount FROM orders",
        "SELECT 1 /* pramanyx asked_by=fixture */ + 2",
    ]
    candidates = [("t", text, "other", "4", "0") for text in external]
    excluded = [
        ("t", tail, "shared", "1", "1"),
        ("t", sign(sql), "shared", "1", "1"),
        ("t", tail, "other", "6", "0"),
        ("t", sign(sql), "shared", "7", "1"),
        ("t", "SELECT id FROM orders", "shared", "9", "1"),
        ("t", "SELECT 1 /* pramanyx asked_by=test+one@example.test */", "other", "1", "0"),
        ("t", "SELECT 2\n/* pramanyx asked_by=sample */", "shared", "3", "1"),
    ]
    h = rows_from_result(SimpleNamespace(rows=candidates + excluded), "postgres",
                         source="public.pg_stat_statements", hours=48, limit=100,
                         aggregate_note="aggregate")
    assert h.statements == external and h.calls == 4 * len(external)
    assert h.statements_and_weights() == (external, [4] * len(external))
    assert h.weighted_statements(1) == external
    assert h.ours == {"statements": 2, "calls": 2}
    assert "5 statement" in h.note and "26 calls" in h.note and "example.test" not in h.note
    other = rows_from_result(SimpleNamespace(rows=[excluded[0], excluded[-1]]), "bigquery",
                             source="jobs", hours=48, limit=100)
    assert other.statements == [tail, excluded[-1][1]] and not other.ours["calls"]


def test_pg_history_matches_private_log_and_withholds_both_mixed_orders(history_lab):
    pg, dsn = history_lab
    token = set_user_id("synthetic-analyst")
    try:
        with closing(pg.admin()) as direct, direct.cursor() as cur, closing(PostgresConnection(dsn)) as db:
            plain = db.execute("query_workbench", "SELECT SUM(amount) AS platform_sum FROM orders WHERE id=1")
            bound = db.execute_with_params("query_workbench",
                                           "SELECT amount AS platform_bound FROM orders WHERE id=:id", {"id": 2})
            probe = db.execute("probe", "SELECT id AS platform_probe FROM orders WHERE amount=10", internal=True)
            for result, value in ((plain, "10"), (bound, "20"), (probe, "1")):
                assert not result.error and result.rows == [[value]], result.error
                assert SIGNATURE not in result.sql

            cur.execute("SELECT amount + id AS direct_only FROM orders")
            # Simulate the exact pre-fix wire format. The trailing stamp alone is a hint.
            cur.execute("/* pramanyx */ SELECT amount - id AS legacy_stamp FROM orders "
                        "/* pramanyx asked_by=previous-analyst */")
            cur.execute("SELECT MAX(amount) AS mixed_direct FROM orders WHERE id=2")
            assert not db.execute("query_workbench",
                                  "SELECT MAX(amount) AS mixed_direct FROM orders WHERE id=1").error
            assert not db.execute("query_workbench",
                                  "SELECT MIN(amount) AS mixed_platform FROM orders WHERE id=1").error
            cur.execute("SELECT MIN(amount) AS mixed_platform FROM orders WHERE id=2")
            history, inputs, weights = history_statements(db, hours=24, limit=100)
            assert not history.error and history.supported
    finally:
        reset_user_id(token)

    pg.stop()  # flush the private server log before comparing it with normalized text
    log = (pg.data / "log" / "history.log").read_text()
    for alias in ("platform_sum", "platform_bound", "platform_probe"):
        (line,) = [line for line in log.splitlines() if alias in line and "statement:" in line]
        assert f"statement: {SIGNATURE} SELECT" in line
        (row,) = [r for r in history.rows if alias in r.sql]
        assert row.calls == 1 and not row.withheld and is_signed(row.sql, postgres=True)
        assert row.sql.endswith("\n" + SIGNATURE)
    assert "asked_by=synthetic-analyst" in log
    for alias in ("mixed_direct", "mixed_platform"):
        logged = [line for line in log.splitlines() if alias in line and "statement:" in line]
        assert len(logged) == 2 and sum(SIGNATURE in line for line in logged) == 1
        (row,) = [r for r in history.rows if alias in r.sql]
        assert row.calls == 2 and row.withheld
        assert is_signed(row.sql, postgres=True) == (alias == "mixed_platform")
    (legacy,) = [r for r in history.rows if "legacy_stamp" in r.sql]
    assert "asked_by=previous-analyst" in legacy.sql
    assert legacy.withheld == (not is_signed(legacy.sql))
    assert history.ours["calls"] == history.ours["statements"] >= 3
    assert f"{4 + int(legacy.withheld)} calls" in history.note
    for statements in (history.statements, history.weighted_statements(), inputs):
        assert any("direct_only" in text for text in statements)
        assert not any("platform_" in text or "mixed_" in text or "legacy_stamp" in text for text in statements)
    assert [w for sql, w in zip(inputs, weights) if "direct_only" in sql] == [1]
    print(f"HISTLOG marked={history.ours} legacy_prefix={is_signed(legacy.sql)} "
          f"direct_weight=1 {history.note}")
