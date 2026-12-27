"""#29. Opt in with PRAMANYX_PG_SOCKET_BIN pointing at PostgreSQL with pg_stat_statements."""
from contextlib import closing

from pramanyx.db import pool, registry
from pramanyx.db.connection import PostgresConnection
from pramanyx.db.signing import is_signed
from pramanyx.workspace import store as spaces
from tests.unit.test_phase0_postgres import lab as lab


def _prepare_source(lab):
    # Only the disposable cluster needs this independent observation channel.
    lab.stop()
    with (lab.data / "postgresql.auto.conf").open("a") as config:
        config.write("\nshared_preload_libraries = 'pg_stat_statements'\ncompute_query_id = on\n")
    lab.start()
    with closing(lab.admin()) as admin, admin, admin.cursor() as cur:
        cur.execute("CREATE EXTENSION pg_stat_statements")
        cur.execute("INSERT INTO lab.orders VALUES (2, 12.00)")
        # A real source-side delay for one row. Keep the editor query ordinary SQL.
        cur.execute("""
            CREATE VIEW lab.profile_orders AS
            SELECT o.* FROM lab.orders o
            CROSS JOIN LATERAL pg_sleep(CASE WHEN o.id = 1 THEN 1.2 ELSE 0 END)
        """)
        cur.execute("GRANT SELECT ON lab.profile_orders TO reader")


def _source_stats(lab):
    with closing(lab.admin()) as admin, admin.cursor() as cur:
        cur.execute("""
            SELECT queryid, calls, total_exec_time, query
            FROM pg_stat_statements
            WHERE userid = 'reader'::regrole AND dbid = (SELECT oid FROM pg_database
                WHERE datname = current_database()) AND toplevel AND query ILIKE '%slow_total%'
        """)
        (row,) = cur.fetchall()
        return row


def test_slow_saved_query_profile_and_statement_fingerprint(lab, client, tmp_path, monkeypatch):
    _prepare_source(lab)
    monkeypatch.setattr(registry, "REGISTRY_DB", tmp_path / "registry.db")
    monkeypatch.setattr(spaces, "_DB_PATH", tmp_path / "workspaces.db")
    ws = spaces.create_workspace("Profile lab").id
    cid = registry.add_connection("Orders", "postgres", lab.dsn, {"schema_name": "lab"}, workspace_id=ws)
    history = f"/query/history/{cid}"

    def request(method, path, **kwargs):
        response = client.request(method, path, headers={"X-Pramanyx-Workspace": ws}, **kwargs)
        assert response.is_success, response.text
        if path == history:
            assert response.headers["cache-control"] == "private, no-store"
        return response.json()

    def execute(sql):
        return request("POST", "/query/run", json={
            "conn_id": cid, "schema_name": "lab", "sql": sql, "limit": 50,
            "format": "typed", "source": "query_workbench",
        })

    def run(sql, expected):
        result = execute(sql)
        assert not result["error"] and not result["cached"], result
        assert result["rows"] == [[expected]] and result["run_id"]
        return result["run_id"]

    def detail(key):
        (item,) = request("GET", history, params={"run_id": key})["items"]
        assert item["id"] == key and item["source"] == "query_workbench"
        assert item["available"] and item["status"] == "Finished"
        profile = item["profile"]
        assert profile["engine"] == "PostgreSQL" and profile["nodes"] == []
        assert all(profile.get(k) is None for k in ("native_id", "latency", "cpu", "scanned"))
        assert profile["driver"] > 0 and profile["fetch"] >= 0
        assert profile["driver"] + profile["fetch"] <= item["ms"] + 1
        return item

    try:
        sql = "SELECT SUM(amount) AS slow_total FROM lab.profile_orders WHERE id = 1"
        created = request("POST", "/saved-queries", json={
            "name": "Delayed order", "connection_id": cid, "schema_name": "lab", "sql": sql,
        })
        path = "/saved-queries/" + created["id"]
        saved = request("GET", path)
        assert saved["connection_id"] == cid and saved["sql"] == sql
        key = run(saved["sql"], 30)
        slow = detail(key)
        assert slow["written"] == sql and slow["schema_name"] == "lab"
        assert "LIMIT 51" in slow["sql"].upper() and slow["profile"]["driver"] >= 1000
        fingerprint, calls, source_ms, normalized = _source_stats(lab)
        assert calls == 1 and fingerprint and source_ms >= 1000
        assert "profile_orders" in normalized and "$1" in normalized and "LIMIT $2" in normalized

        # Distinct SQL and result, same native aggregate. Never relabel it as a run ID.
        control_sql = sql.replace("id = 1", "id = 2")
        other = run(control_sql, 12)
        assert other != key and detail(other)["written"] == control_sql
        assert _source_stats(lab)[:2] == (fingerprint, 2)
        with closing(PostgresConnection(lab.dsn, "lab")) as reader:
            native = reader.query_history()
        assert native.supported and not native.error and "aggregate" in native.note
        assert [(r.user, r.calls) for r in native.rows if r.sql == normalized] == [("reader", 2)]

        failed = execute("SELECT missing_column FROM lab.orders")
        assert failed["error"] and failed["run_id"] not in (None, key, other)
        (failure,) = request("GET", history, params={"run_id": failed["run_id"]})["items"]
        assert failure["status"] == "Failed" and not failure["available"] and failure["profile"] is None

        pool.evict_conn(cid)
        lab.stop()
        assert detail(key) == slow
        assert request("GET", path)["sql"] == sql
        page = request("POST", history, json={"slow": True, "search": "slow_total"})
        assert [item["id"] for item in page["items"]] == [key, other]
        assert all(item["profile"] is None for item in page["items"])
        filtered = request("POST", history, json={"minimum": 1000, "search": "slow_total"})
        assert [item["id"] for item in filtered["items"]] == [key]
        assert not request("POST", history, json={"search": str(fingerprint)})["items"]
        print(f"queryid={fingerprint} calls=1->2 source_first_ms={source_ms:.3f} "
              f"run={key} statement_ms={slow['ms']:.3f} control_ms={page['items'][1]['ms']:.3f} "
              f"profile={slow['profile']} source_kept_prefix={is_signed(normalized)} "
              f"in_mining_inputs={normalized in native.statements}")
    finally:
        pool.evict_conn(cid)
