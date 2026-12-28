import duckdb

from pramanyx.db.connection import DuckDBConnection
from pramanyx.org.context import reset_actor, set_actor, using_org
from pramanyx.security.audit import AuditLogger
from pramanyx.workspace.context import workspace_scope


def test_profile_is_run_once_and_scoped(tmp_path, monkeypatch):
    path = tmp_path / "queries.db"
    with duckdb.connect(str(path)) as db:
        db.execute("create table orders as select i, i%5 k from range(100) t(i)")
    engine = DuckDBConnection(path, connection_id="test-profile")
    try:
        with workspace_scope("personal"):
            result = engine.execute("query_workbench", "select k,sum(i) from orders group by k")
            assert not result.error
            history = AuditLogger.query_history("test-profile")["items"]
            assert len(history) == 1 and history[0]["profile"] is None
            run_id = history[0]["id"]
            read = AuditLogger.query_history
            item = read("test-profile", run_id=run_id)["items"][0]
            assert item["rows"] == 5 and item["status"] == "Finished"
            plan = item["profile"]
            assert plan and plan["scanned"] == 100
            assert any(n["name"].endswith("GROUP_BY") for n in plan["nodes"])
            assert sum(n["scanned"] for n in plan["nodes"]) == 100
            assert all(n["parent"] is None or n["parent"] < n["id"] for n in plan["nodes"])
            assert engine._conn.execute("select current_setting('enable_profiling')").fetchone()[0] is None
            engine.execute("query_workbench", "select nope from orders")
            failed = read("test-profile")["items"][0]
            assert failed["status"] == "Failed" and not failed["available"]
            with using_org("someone-else"):
                assert not read("test-profile")["items"]
            token = set_actor("another")
            try:
                assert not read("test-profile", run_id=run_id)["items"]
            finally:
                reset_actor(token)
            with workspace_scope("different"):
                assert not read("test-profile")["items"]
            monkeypatch.setattr("pramanyx.db.connection.result_cache_tenancy", lambda: "new-policy")
            assert not read("test-profile")["items"]
    finally:
        engine.close()


def test_no_previous_plan_on_mismatch_or_block():
    from pramanyx.db.query_profile import physical
    assert physical({"query_name": "other", "children": [{}]}, "select 2") is None
    key = AuditLogger.log(connection_id="q-test", sql="select 'private'", verdict="blocked", profile="{}")
    row = AuditLogger.query_history("q-test", run_id=key)["items"][0]
    assert not row["sql"] and not row["available"]


def test_partial_access_and_failed_capture_never_expose_sql(monkeypatch):
    for kwargs in ({"single_source": False}, {"pii_redacted": 2}):
        key = AuditLogger.log(connection_id="sensitive", sql="select 1", verdict="safe", **kwargs)
        assert not AuditLogger.query_history("sensitive", run_id=key)["items"]

    def unavailable():
        raise RuntimeError("policy lookup failed")

    with monkeypatch.context() as patch:
        patch.setattr("pramanyx.db.connection.result_cache_tenancy", unavailable)
        key = AuditLogger.log(connection_id="sensitive", sql="select 2", verdict="safe")
    assert not AuditLogger.query_history("sensitive", run_id=key)["items"]
    assert any(r["id"] == key for r in AuditLogger.recent(connection_id="sensitive"))


def test_search_and_sort_authorized_history_before_paging(monkeypatch):
    from pramanyx.security.audit import as_written

    read = AuditLogger.query_history
    with as_written("select 1", schema_name="retail", engine="DuckDBConnection"):
        keys = [AuditLogger.log(connection_id="paged", sql="select 1", verdict="safe",
                                hypothesis_id="query_workbench", duration_ms=999 if i == 0 else 1)
                for i in range(250)]
    AuditLogger.log(connection_id="paged", sql="select secret", verdict="safe", duration_ms=2000)
    monkeypatch.setattr("pramanyx.db.connection.result_replay_allowed", lambda _, sql, __: "secret" not in sql)
    assert read("paged", minimum=900, slow=True)["items"][0]["id"] == keys[0]
    assert not read("paged", search="secret")["items"]
    assert read("paged", run_id=keys[0])["items"][0]["schema_name"] == "retail"
    seen = []
    cursor = ""
    while True:
        page = read("paged", after=cursor, status="Finished", slow=True, source="query_workbench")
        seen.extend(r["id"] for r in page["items"])
        if not page["more"]:
            break
        cursor = page["after"]
    assert seen == [keys[0], *reversed(keys[1:])]
    assert not read("paged", start="2999-01-01T00:00:00Z")["items"]


def test_retained_stage_counters_only():
    import json
    from datetime import datetime, timedelta
    from types import SimpleNamespace

    from pramanyx.db.query_profile import bigquery

    t = datetime.now()
    stages = [SimpleNamespace(entry_id=i, input_stages=inputs, start=t, end=t+timedelta(milliseconds=2),
                              records_read=8, records_written=4, slot_ms=3, steps=["secret"])
              for i, inputs in enumerate([[], [0], [0], [1, 2]])]
    p = bigquery(SimpleNamespace(query_plan=stages, cache_hit=False), 0.5)
    assert "secret" not in p
    node = json.loads(p)["nodes"][0]
    assert node["parents"] == [1, 2] and node["ms"] == 2 and node["peak"] is None


def test_calculation_records_only_version_and_manual_scope(monkeypatch):
    import json
    from types import SimpleNamespace

    from pramanyx.semantic.query_profile import calculation
    from pramanyx.security.audit import as_written

    metric = SimpleNamespace(name="sales", sql="select sum(amount) from orders where paid = true",
                             connection="sales", schema_name="us", version=5, status="approved")
    monkeypatch.setattr("pramanyx.semantic.metrics.list_metrics", lambda **kw: [metric])
    sql = "select country,sum(amount) from orders where shipped = true group by country"
    facts = calculation(sql, "sales", "us", "duckdb")
    assert json.loads(facts)["metrics"][0]["version"] == 5
    assert "paid" not in facts
    assert not json.loads(calculation(sql, "sales", "eu", "duckdb"))["metrics"]
    with as_written(sql, schema_name="us", facts=facts):
        key = AuditLogger.log(connection_id="sales", sql=sql, verdict="safe", hypothesis_id="query_workbench")
    metric.version = 6
    read = AuditLogger.query_history
    assert read("sales", run_id=key)["items"][0]["calculation"] == json.loads(facts)
    assert read("sales", recent=True)["items"][0]["written"] == sql
    monkeypatch.setattr("pramanyx.db.connection.result_replay_allowed", lambda *_: False)
    assert not read("sales", recent=True)["items"]
    assert not read("sales", run_id=key)["items"]

def test_bigquery_sdk_stage_references_and_partial_plans():
    import json
    from types import SimpleNamespace

    import pytest

    from pramanyx.db.query_profile import bigquery

    entry = pytest.importorskip("google.cloud.bigquery.job.query").QueryPlanEntry.from_api_repr
    scan = entry({"id": "0", "recordsWritten": "8"})
    group = entry({"id": "1", "inputStages": ["0"], "recordsRead": "8"})
    job = SimpleNamespace(query_plan=[group, scan], total_bytes_processed=1024)
    nodes = json.loads(bigquery(job, 0.5))["nodes"]
    assert nodes[0]["id"] == 1 and nodes[0]["scanned"] == 8
    assert nodes[1]["id"] == 0 and nodes[1]["parents"] == [1]
    job.query_plan = [group]
    summary = json.loads(bigquery(job, 0.5))
    assert summary["nodes"] == [] and summary["processed"] == 1024



def test_outside_stage_time_uses_union_of_intervals():
    from datetime import datetime, timedelta
    from types import SimpleNamespace as NS
    from pramanyx.db.query_profile import _outside_stages

    start = datetime(2026, 1, 1)
    job = NS(started=start, ended=start + timedelta(seconds=10))
    spans = [NS(start=start+timedelta(seconds=a), end=start+timedelta(seconds=b))
             for a, b in [(4, 6), (1, 5), (8, 12)]]
    assert _outside_stages(job, spans) == 3000
    spans[1].end = None
    assert _outside_stages(job, spans) is None


def test_history_reuses_only_declarations_for_one_page(monkeypatch):
    from pramanyx.ontology import security_sql

    reads, checks = [], []
    monkeypatch.setattr(security_sql, "_graphs", lambda key: reads.append(key) or [])
    monkeypatch.setattr(security_sql, "rules_for", lambda key, who, graphs: checks.append(key) or [])
    with security_sql.history_snapshot("c"):
        for i in range(100):
            security_sql.apply("c", f"select {i}")
        security_sql.apply("other", "select 1")
    assert reads == ["c", "other"]
    assert checks == ["c"] * 100 + ["other"]
    with security_sql.history_snapshot("c"):
        security_sql.apply("c", "select 1")
    assert reads == ["c", "other", "c"]


def test_native_job_lookup_keeps_ids_out_of_lists_and_checks_scope():
    import json
    from types import SimpleNamespace
    from pramanyx.db.query_profile import bigquery

    job = SimpleNamespace(job_id="job_123-trial", query_plan=[], cache_hit=True)
    with using_org("lookup"), workspace_scope("one"):
        payload = bigquery(job, 3)
        assert json.loads(payload)["native_id"] == job.job_id
        key = AuditLogger.log(connection_id="native-lookup", sql="select 1", verdict="safe", profile=payload)
        read = AuditLogger.query_history
        matches = read("native-lookup", search=job.job_id)
        assert [item["id"] for item in matches["items"]] == [key]
        assert job.job_id not in json.dumps(matches)
        assert not read("native-lookup", search="jobA123-trial")["items"]
        assert not read("native-lookup", search="job_123")["items"]
        assert read("native-lookup", run_id=key)["items"][0]["profile"]["native_id"] == job.job_id
        with workspace_scope("two"):
            assert not read("native-lookup", search=job.job_id)["items"]
            assert not read("native-lookup", run_id=key)["items"]
    for invalid in ("secret/operation", "name with spaces", "a" * 1025, 45, None):
        job.job_id = invalid
        assert json.loads(bigquery(job, 0))["native_id"] is None
