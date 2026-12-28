"""Exercise retention, current access and mixed input boundaries separately."""
from types import SimpleNamespace

import pytest

from pramanyx.db import snapshot
from pramanyx.explorer.dossier import receipt_key
from pramanyx.explorer.grounding import numeric_cells_block
from pramanyx.explorer.revalidate import revalidate_finding
from pramanyx.explorer.store import FINDINGS
from pramanyx.semantic.definition_report import population_of


@pytest.fixture()
def lake(tmp_path, duckdb_extension):
    duckdb_extension("ducklake")
    from pramanyx.db.ducklake import DuckLakeConnection
    db = DuckLakeConnection(str(tmp_path / "catalog.ducklake"), connection_id="dl")
    db._conn.execute("create table orders as select 30 as amt")
    try:
        yield db
    finally:
        db.close()


def receipt(token, sql="select sum(amt) from orders"):
    return dict(data_version=token, sql=sql, finding="Total 30",
                result_cells=numeric_cells_block([[30]]))


def test_mixed_inputs_and_legacy_pins(lake):
    db = lake._conn
    db.execute("create table memory.main.rates as select 1 as multiplier")
    sql = "select sum(amt*multiplier) from orders cross join memory.main.rates"
    tables = ["orders", "memory.main.rates"]
    token = snapshot.data_version(lake, tables)
    assert token.startswith("mixed:")
    assert not population_of(lake, tables).reproducible
    legacy = snapshot.data_version(lake, ["orders"])
    for original in [token, legacy]:
        out = revalidate_finding(receipt(original, sql), lake)
        assert out["evidence"] == "mixed" and out["reproduced"] is None
    assert snapshot.execute_as_of(lake, sql, snapshot.native_version_id(legacy)) is None


def test_snapshot_removed_after_real_commit(lake):
    token = snapshot.data_version(lake, ["orders"])
    version = snapshot.native_version_id(token)
    lake._conn.execute("insert into orders values (30)")
    sql = "with facts as (select amt from orders) select sum(amt) from facts"
    report = revalidate_finding(receipt(token, sql), lake)
    assert report["evidence"] == "pinned" and report["reproduced"] is True
    assert report["cells_changed"] and report["status"] == "drifted"
    lake._conn.execute(f"call ducklake_expire_snapshots('lake', versions => [{version}])")
    out = revalidate_finding(receipt(token, sql), lake)
    assert out["evidence"] == "expired" and out["reproduced"] is None
    assert "expired" in out["interpretation"]


def test_unknown_or_wrong_catalog_is_never_confirmed(lake):
    assert snapshot.native_version_id("dl:42") is None
    out = revalidate_finding(receipt("dl:other:1"), lake)
    assert out["evidence"] == "unavailable" and out["reproduced"] is None


@pytest.mark.parametrize("denial", [PermissionError("private"), "[OBJECT POLICY] refused — amount"])
def test_policy_refusal_withholds_historical_cells(denial):
    def execute(*args):
        if isinstance(denial, Exception):
            raise denial
        return SimpleNamespace(error=denial)
    out = revalidate_finding(receipt("dl:lake:1"), SimpleNamespace(execute=execute))
    assert out["evidence"] == "withheld" and out["reproduced"] is None
    assert "stored_cells" not in out and "private" not in str(out)


def test_reader_change_blocks_stored_evidence_before_replay(monkeypatch):
    from fastapi import HTTPException
    from pramanyx.db import connection
    from pramanyx.routers.exploration import _require_receipt_access
    from pramanyx.explorer.dossier import build_dossier
    monkeypatch.setattr(connection, "result_cache_tenancy", lambda: "sales")
    dossier = build_dossier(question="Revenue?", sql="select sum(amt) from orders",
                            finding="30", rationale="", rows=[[30]], grounding=None,
                            tables=["orders"], state={}, generated_at="today")
    assert dossier["policy_scope"] == "sales"
    rec = {"artifact": {"payload": {"dossier": dossier}}}
    _require_receipt_access("retail", rec)
    monkeypatch.setattr(connection, "result_cache_tenancy", lambda: "restricted")
    with pytest.raises(HTTPException) as denied:
        _require_receipt_access("retail", rec)
    assert denied.value.status_code == 403
    assert "30" not in denied.value.detail


def test_freeze_rechecks_retention_on_registered_local_catalog(tmp_path, monkeypatch, duckdb_extension):
    import duckdb
    from pramanyx.db import pool, registry
    from pramanyx.db.connection import open_connection, open_connection_for
    from pramanyx.db.ducklake import DuckLakeConnection
    from pramanyx.kernel import freeze as fz
    from pramanyx.util.json_store import KeyedJsonStore
    from pramanyx.workspace import store

    duckdb_extension("ducklake")
    monkeypatch.setattr(registry, "REGISTRY_DB", tmp_path / "connections.db")
    monkeypatch.setattr(store, "_DB_PATH", tmp_path / "work.db")
    monkeypatch.setattr(fz, "_store", KeyedJsonStore(tmp_path / "freezes.json", max_entries=50))
    catalog = str(tmp_path / "operator's.ducklake")
    source = DuckLakeConnection(catalog)
    source._conn.execute("create table orders as select 30 as amt")
    source.close()
    with pytest.raises(PermissionError):
        open_connection("ducklake", catalog)
    cid = registry.add_connection("Pilot", "ducklake", catalog)
    with pytest.raises(PermissionError):
        open_connection("ducklake", catalog + ".other", connection_id=cid)
    key = ("savedquery", "savedquery:retention")
    try:
        reader = open_connection_for(cid)
        try:
            assert reader.engine_read_only
            with pytest.raises(duckdb.Error, match="(?i)read.only"):
                reader.raw_execute("insert into orders values (999)")
        finally:
            reader.close()
        pin = fz.freeze(*key, version=1, connection_id=cid, tables=["orders"])
        assert pin.is_reproducible and fz.verify(*key)[0] == "ok"
        pool.evict_conn(cid)
        source = DuckLakeConnection(catalog)
        try:
            source._conn.execute("insert into orders values (30)")
            vid = snapshot.native_version_id(pin.data_version)
            source._conn.execute(f"call ducklake_expire_snapshots('lake', versions => [{vid}])")
        finally:
            source.close()
        status, reason = fz.verify(*key)
        assert status == "gone" and "expired" in reason
    finally:
        pool.evict_conn(cid)


def test_same_numeric_set_different_recipients_is_drift(lake):
    from pramanyx.explorer.dossier import row_digest
    lake._conn.execute("create table sales as select * from (values ('a',30),('b',60)) t(region,amt)")
    token = snapshot.data_version(lake, ["sales"])
    sql = "select region, amt from sales order by region"
    original = lake.execute("before", sql).rows
    dossier = dict(sql=sql, data_version=token, finding="Regional comparison",
                   result_cells=numeric_cells_block(original), row_digest=row_digest(original))
    lake._conn.execute("update sales set amt = 90-amt")
    result = revalidate_finding(dossier, lake)
    assert result["fresh_cells"] == result["stored_cells"]
    assert result["status"] == "drifted"
    assert result["reproduced"] is True


def test_scope_change_filters_both_finding_lists_and_pattern_cache(monkeypatch, tmp_path):
    from pramanyx.db import connection
    from pramanyx.knowledge import patterns, period_brief
    from pramanyx.routers import exploration as api
    from pramanyx.routers import _shared
    from pramanyx.util.json_store import KeyedJsonStore
    item = dict(id="one", finding="Restricted total", policy_scope="sales", sql="select sum(amt) from orders")
    monkeypatch.setattr(connection, "result_cache_tenancy", lambda: "restricted")
    monkeypatch.setattr(_shared, "canonical_schema", lambda *_: None)
    monkeypatch.setattr(api, "_load_state", lambda *_: {FINDINGS: [item]})
    monkeypatch.setattr(period_brief, "findings_for", lambda *_: ({"Sales": [item]}, []))
    store = KeyedJsonStore(tmp_path / "patterns.json", max_entries=50)
    monkeypatch.setattr(patterns, "_store", lambda: store)
    monkeypatch.setattr(patterns, "extract_patterns", lambda groups, cid: groups.get("Sales", []))
    assert patterns.get_patterns("private", {"Sales": [item]}) == [item]
    result = api.get_exploration_findings("private")
    assert result["findings"] == result["insights"] == []
    assert result["withheld"]["withheld"] == 1
    assert api.get_domain_insights("private") == {}
    assert api.get_connection_patterns("private")["patterns"] == []


def test_explorer_pins_execution_even_when_commit_precedes_interpretation(lake, monkeypatch):
    import asyncio
    from contextvars import ContextVar
    from pramanyx.explorer.agent import SchemaExplorer
    from pramanyx.sql import executor

    reader = ContextVar("request-reader")
    reader.set("finance")
    agent = SchemaExplorer("dl", lake)
    sql = "select sum(amt) as total from orders"
    guarded = executor.execute_guarded
    observed = []

    def query(*args, **kwargs):
        observed.append(reader.get(None))
        return guarded(*args, **kwargs)

    monkeypatch.setattr(executor, "execute_guarded", query)
    rows, ran, stamp = asyncio.run(agent._run_finding(sql, "Total?", schema="TABLE: orders (amt INTEGER)"))
    assert observed == ["finance"]
    assert rows == [["30"]] and stamp.version == snapshot.data_version(lake, ["orders"])
    lake._conn.execute("insert into orders values (30)")
    info = dict(sql=ran, finding="Total 30", generated_at="today")
    dossier = agent._finding_dossier(insight=info, rows=rows, stamp=stamp, question="Total?", portable=True)
    assert dossier["data_version"] == stamp.version
    report = revalidate_finding(dossier, lake)
    assert report["reproduced"] and report["cells_changed"]


def test_explorer_withholds_exact_pin_for_commit_during_read(lake, monkeypatch):
    import asyncio
    from pramanyx.explorer.agent import SchemaExplorer
    from pramanyx.sql import executor

    guarded = executor.execute_guarded

    def query(*args, **kwargs):
        result = guarded(*args, **kwargs)
        lake._conn.execute("insert into orders values (30)")
        return result

    monkeypatch.setattr(executor, "execute_guarded", query)
    agent = SchemaExplorer("dl", lake)
    rows, ran, stamp = asyncio.run(agent._run_finding(
        "select sum(amt) as total from orders", "Total?", schema="TABLE: orders (amt INTEGER)"))
    assert rows == [["30"]] and stamp.version is None
    info = dict(sql=ran, finding="Total 30", generated_at="today")
    dossier = agent._finding_dossier(insight=info, rows=rows, stamp=stamp, question="Total?", portable=True)
    assert not dossier.get("data_version")


def test_pinned_question_cannot_reuse_another_readers_result_or_old_snapshot(lake, monkeypatch):
    from pramanyx.db import connection
    from pramanyx.explorer.agent import SchemaExplorer
    from pramanyx.kernel.ledger import Ledger

    agent = SchemaExplorer("dl", lake)
    key = receipt_key("dl", agent._finding_id("pinned__0"))
    item = receipt(snapshot.data_version(lake, ["orders"]))
    Ledger.default().artifact_write("finding", key, {**item, "dossier": dict(item, policy_scope="west")}, conn_id="dl")
    monkeypatch.setattr(connection, "result_replay_allowed", lambda *args: True)
    monkeypatch.setattr(connection, "result_cache_tenancy", lambda: "east")
    assert agent._read_prior_pinned(0) is None
    monkeypatch.setattr(connection, "result_cache_tenancy", lambda: "west")
    assert agent._read_prior_pinned(0)["finding"] == "Total 30"
    lake._conn.execute("update orders set amt=80")
    assert agent._read_prior_pinned(0) is None


def test_access_change_during_interpretation_drops_pinned_finding(lake, monkeypatch):
    import asyncio
    from pramanyx.db import connection
    from pramanyx.explorer.agent import SchemaExplorer
    from pramanyx.llm import provider
    from pramanyx.kernel.ledger import Ledger

    from uuid import uuid4
    scope = ["west"]
    monkeypatch.setattr(connection, "result_cache_tenancy", lambda: scope[0])
    agent = SchemaExplorer(uuid4().hex, lake)
    key = receipt_key(agent.connection_id, agent._finding_id("pinned__0"))
    assert not Ledger.default().receipt(key)
    profile = SimpleNamespace(key_questions=["What was total revenue?"],
                              key_question_sql=["select sum(amt) as total from orders"])
    writer = SimpleNamespace(schema="TABLE: orders (amt INTEGER)", table_cols={"orders": ["amt"]})

    def interpret(*, system, user, response_model):
        assert "30" in user
        scope[0] = "east"
        return response_model(finding="Revenue totaled $30.", novelty=4)

    monkeypatch.setattr(provider, "get_provider", lambda *_: SimpleNamespace(complete=interpret))
    assert asyncio.run(agent._pass_pinned_questions(profile, writer, "")) == 0
    assert scope == ["east"] and not agent._state.get(FINDINGS)
    assert not Ledger.default().receipt(key)
