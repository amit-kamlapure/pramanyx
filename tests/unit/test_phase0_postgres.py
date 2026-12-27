"""Opt-in live checks. Only installed binaries, a new private socket and synthetic data."""
import asyncio
import os
import secrets
import signal
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

import psycopg2
import pytest

from pramanyx.db import pool, registry
from pramanyx.db.connection import PostgresConnection, open_connection_for
from pramanyx.routers.query import QueryAborted, _run_watched


class SocketLab:
    def __init__(self, binaries, root):
        self.bin = binaries
        self.root = root
        self.data = root / "data"
        self.server = None
        self.secret = secrets.token_hex(20)
        # A percent-encoded socket directory is libpq's URI hostname. No TCP fallback.
        self.dsn = f"postgresql://reader@{quote(str(root), safe='')}:55432/postgres"

    def admin(self):
        return psycopg2.connect(host=str(self.root), port=55432, dbname="postgres",
                                user="bootstrap", password=self.secret, connect_timeout=2)

    def start(self):
        assert self.server is None
        self.server = subprocess.Popen([
            self.bin / "postgres", "-D", self.data, "-h", "", "-k", self.root,
            "-p", "55432", "-c", "unix_socket_permissions=0700",
        ], stdout=subprocess.DEVNULL)
        for _ in range(150):
            assert self.server.poll() is None
            try:
                with closing(self.admin()) as admin, admin.cursor() as cur:
                    cur.execute("SELECT current_setting('listen_addresses'), current_setting('data_directory')")
                    assert cur.fetchone() == ("", str(self.data))
                    return
            except psycopg2.OperationalError:
                time.sleep(0.05)
        pytest.fail("Private PostgreSQL failed to start")

    def stop(self):
        if self.server is not None and self.server.poll() is None:
            self.server.send_signal(signal.SIGINT)  # PostgreSQL fast shutdown
            try:
                self.server.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.server.send_signal(signal.SIGQUIT)
                self.server.wait(timeout=10)
                raise
        self.server = None


@pytest.fixture
def lab(monkeypatch):
    binaries = os.getenv("PRAMANYX_PG_SOCKET_BIN")
    if not binaries:
        pytest.skip("set PRAMANYX_PG_SOCKET_BIN to installed PostgreSQL binaries")
    for name in list(os.environ):
        if name.startswith("PG"):
            monkeypatch.delenv(name)
    with tempfile.TemporaryDirectory(prefix="pg-") as directory:
        root = Path(directory)
        pg = SocketLab(Path(binaries), root)
        password_file = root / "password"
        password_file.write_text(pg.secret + "\n")
        subprocess.run([
            pg.bin / "initdb", "-D", pg.data, "-U", "bootstrap", "--no-locale",
            "--encoding=UTF8", "-A", "scram-sha-256", "--pwfile", password_file,
        ], check=True, stdout=subprocess.DEVNULL)
        password_file.unlink()
        try:
            pg.start()
            password = secrets.token_hex(20)
            with closing(pg.admin()) as admin, admin, admin.cursor() as cur:
                cur.execute("CREATE ROLE reader LOGIN NOSUPERUSER PASSWORD %s", (password,))
                cur.execute("ALTER ROLE reader SET statement_timeout = '12s'")
                cur.execute("CREATE SCHEMA lab")
                cur.execute("CREATE TABLE lab.orders (id integer, amount numeric(8,2))")
                cur.execute("INSERT INTO lab.orders VALUES (1, 30.00)")
                cur.execute("GRANT USAGE ON SCHEMA lab TO reader")
                # UPDATE is deliberate. The session itself must enforce read-only.
                cur.execute("GRANT SELECT, UPDATE ON lab.orders TO reader")
            monkeypatch.setenv("PGPASSWORD", password)
            yield pg
        finally:
            pg.stop()


def _assert_read_only(conn):
    with conn._conn.cursor() as cur:
        cur.execute("SELECT current_setting('transaction_read_only'), current_schema()")
        assert cur.fetchone() == ("on", "lab")
        with pytest.raises(psycopg2.errors.ReadOnlySqlTransaction):
            cur.execute("UPDATE orders SET amount = 0")


def test_session_and_parallel_reader_are_read_only(lab):
    with closing(PostgresConnection(lab.dsn, "lab")) as db, closing(db.make_reader()) as reader:
        for conn in (db, reader):
            _assert_read_only(conn)
            assert conn.execute("probe", "SELECT amount FROM orders").rows == [["30.00"]]
        pid = db._conn.get_backend_pid()
        assert db.execute("bad-column", "SELECT absent FROM orders").error_kind == "sql"
        assert db._conn.get_backend_pid() == pid
        assert db.readiness_check()[0]
        history = db.query_history()
        assert not history.supported and "pg_stat_statements" in history.note


def test_socket_login_refusal_is_distinct_from_outage(lab, monkeypatch):
    monkeypatch.setenv("PGPASSWORD", secrets.token_hex(20))
    with pytest.raises(psycopg2.OperationalError, match="password authentication failed"):
        PostgresConnection(lab.dsn, "lab")


def test_metadata_probe_reports_rows_and_types(lab):
    with closing(PostgresConnection(lab.dsn, "lab")) as db:
        columns, rows, types = db.raw_execute("SELECT id, amount FROM orders")
        assert columns == ["id", "amount"] and types == ["INTEGER", "NUMERIC"]
        assert rows == [(1, 30)]


def test_readiness_requires_a_readable_column(lab):
    with closing(lab.admin()) as admin, admin.cursor() as cur, closing(PostgresConnection(lab.dsn, "lab")) as db:
        admin.autocommit = True
        cur.execute("REVOKE SELECT ON lab.orders FROM reader")
        # UPDATE still exposes the column metadata, and SELECT 1 still works.
        assert db.test()[0]
        assert not db.readiness_check()[0]
        cur.execute("GRANT SELECT (amount) ON lab.orders TO reader")
        assert db.readiness_check()[0]
        assert db.execute("projected", "SELECT amount FROM orders").rows == [["30.00"]]


def test_exact_schema_and_unavailable_count(lab):
    with closing(lab.admin()) as admin, admin, admin.cursor() as cur:
        cur.execute('CREATE SCHEMA "Line Items"')
        cur.execute('CREATE TABLE "Line Items".orders (units integer)')
        cur.execute('GRANT USAGE ON SCHEMA "Line Items" TO reader')
        cur.execute('GRANT SELECT ON "Line Items".orders TO reader')
        cur.execute('CREATE TABLE "Line Items".restricted (id integer)')
        cur.execute('GRANT REFERENCES ON "Line Items".restricted TO reader')
    with closing(PostgresConnection(lab.dsn, "Line Items")) as db:
        assert db.execute("count", "SELECT count(*) FROM orders").rows == [["0"]]
        schema = db.get_schema()
        assert "TABLE: restricted  (? rows)" in schema
        assert "TABLE: orders  (0 rows)" in schema


def test_schema_discovery_with_quoted_table(lab):
    with closing(lab.admin()) as admin, admin, admin.cursor() as cur:
        cur.execute('CREATE TABLE lab."Order Lines" (units integer)')
        cur.execute('GRANT SELECT ON lab."Order Lines" TO reader')
    with closing(PostgresConnection(lab.dsn, "lab")) as db:
        schema = db.get_schema()
        assert "TABLE: Order Lines  (0 rows)" in schema
        assert "TABLE: orders  (1 rows)" in schema


def _waiting(cur, pid):
    cur.execute("SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s", (pid,))
    return cur.fetchone() == ("Lock",)


@pytest.mark.parametrize("reason", ["cancelled", "timeout"])
def test_watchdog_stops_blocked_read_without_replacing_session(lab, reason):
    with closing(lab.admin()) as blocker, blocker.cursor() as lock, closing(lab.admin()) as monitor:
        monitor.autocommit = True
        lock.execute("LOCK TABLE lab.orders IN ACCESS EXCLUSIVE MODE")
        with closing(PostgresConnection(lab.dsn, "lab")) as db, monitor.cursor() as cur:
            pid = db._conn.get_backend_pid()
            seen = []

            class Request:
                async def is_disconnected(self):
                    return reason == "cancelled" and _waiting(cur, pid)

            def read():
                seen.append(db.execute("preview", "SELECT amount FROM orders"))

            with pytest.raises(QueryAborted) as abort:
                limit = 6000 if reason == "cancelled" else 1000
                asyncio.run(_run_watched(db, read, request=Request(), limit_ms=limit))
            assert abort.value.reason == reason
            assert seen[0].error_kind == "cancelled" and not seen[0].rows
            blocker.rollback()
            assert db.execute("retry", "SELECT amount FROM orders").rows == [["30.00"]]
            assert db._conn.get_backend_pid() == pid


def test_backend_loss_while_reading(lab):
    with closing(lab.admin()) as blocker, blocker.cursor() as lock, closing(lab.admin()) as monitor:
        monitor.autocommit = True
        lock.execute("LOCK TABLE lab.orders IN ACCESS EXCLUSIVE MODE")
        with closing(PostgresConnection(lab.dsn, "lab")) as db, monitor.cursor() as cur:
            pid = db._conn.get_backend_pid()
            with ThreadPoolExecutor(max_workers=1) as workers:
                read = workers.submit(db.execute, "preview", "SELECT amount FROM orders")
                try:
                    deadline = time.monotonic() + 5
                    while not _waiting(cur, pid):
                        assert time.monotonic() < deadline
                        time.sleep(0.02)
                    cur.execute("SELECT pg_terminate_backend(%s)", (pid,))
                    assert cur.fetchone() == (True,)
                    result = read.result(timeout=5)
                    assert result.error_kind == "connection" and not result.rows
                finally:
                    blocker.rollback()
            assert db._conn.get_backend_pid() != pid
            assert db.execute("again", "SELECT amount FROM orders").rows == [["30.00"]]
            _assert_read_only(db)


def test_catalog_checks_and_preview_across_outage(lab, client, monkeypatch, tmp_path):
    from pramanyx.workspace import store as spaces

    monkeypatch.setattr(registry, "REGISTRY_DB", tmp_path / "registry.db")
    monkeypatch.setattr(spaces, "_DB_PATH", tmp_path / "workspaces.db")
    ws = spaces.create_workspace("Local").id
    cid = registry.add_connection("Socket", "postgres", lab.dsn, {"schema_name": "lab"}, workspace_id=ws)
    base = "/connections/" + cid
    headers = {"X-Pramanyx-Workspace": ws}

    def last_check():
        response = client.get("/connections?include_checks=true", headers=headers)
        assert response.status_code == 200
        return next(c["last_check"] for c in response.json() if c["id"] == cid)

    def freshness():
        return client.get(base + "/freshness", headers=headers).json()

    def preview(amount, timestamp):
        response = client.get(base + "/tables/orders/sample?schema=lab", headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        assert not body.get("error") and body["columns"] == ["id", "amount", "updated_at"]
        assert body["rows"] == [["1", amount, timestamp]]
        assert freshness() == {"source": "orders.updated_at", "freshness": timestamp}

    def update(amount, timestamp):
        with closing(lab.admin()) as admin, admin, admin.cursor() as cur:
            cur.execute("UPDATE lab.orders SET amount = %s, updated_at = %s", (amount, timestamp))

    try:
        assert last_check() is None
        check = client.post(base + "/test", headers=headers).json()
        assert check["ok"] and "SQL read verified" in check["message"]
        first = last_check()
        assert first
        columns = client.get(base + "/tables/orders/columns?schema=lab", headers=headers).json()["columns"]
        assert [(c["name"], c["type"]) for c in columns] == [("id", "INTEGER"), ("amount", "NUMERIC")]
        assert freshness() == {"source": None, "freshness": None}
        with closing(lab.admin()) as admin, admin, admin.cursor() as cur:
            cur.execute("ALTER TABLE lab.orders ADD COLUMN updated_at timestamp DEFAULT '2025-01-01 09:00:00'")
        preview("30.00", "2025-01-01 09:00:00")
        update(40, "2025-01-01 10:00:00")
        preview("40.00", "2025-01-01 10:00:00")
        with closing(lab.admin()) as admin, admin, admin.cursor() as cur:
            cur.execute("REVOKE USAGE ON SCHEMA lab FROM reader")
        assert not client.post(base + "/test", headers=headers).json()["ok"]
        assert last_check() == first
        with closing(lab.admin()) as admin, admin, admin.cursor() as cur:
            cur.execute("GRANT USAGE ON SCHEMA lab TO reader")
        with closing(open_connection_for(cid)) as old:
            old_pid = old._conn.get_backend_pid()
        lab.stop()
        assert not client.post(base + "/test", headers=headers).json()["ok"]
        assert last_check() == first
        failed = client.get(base + "/tables/orders/sample?schema=lab", headers=headers)
        assert failed.status_code == 503, failed.text
        assert failed.json()["error"] == "connection_unreachable"
        assert failed.json()["connection_id"] == cid
        assert not failed.json().get("rows") and "40.00" not in failed.text
        assert str(lab.root) not in failed.text and quote(str(lab.root), safe="") not in failed.text
        assert freshness()["error"] == "connection_unreachable"
        lab.start()
        preview("40.00", "2025-01-01 10:00:00")
        update(50, "2025-01-01 11:00:00")
        preview("50.00", "2025-01-01 11:00:00")
        # A correction need not change either the row count or the source timestamp.
        update(51, "2025-01-01 11:00:00")
        preview("51.00", "2025-01-01 11:00:00")
        with closing(open_connection_for(cid)) as fresh:
            assert fresh._conn.get_backend_pid() != old_pid
            _assert_read_only(fresh)
        assert last_check() == first
        assert client.post(base + "/test", headers=headers).json()["ok"]
        assert last_check() > first
    finally:
        pool.evict_conn(cid)
