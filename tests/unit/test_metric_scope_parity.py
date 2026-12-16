"""A shared metric name must not change the dataset an answer uses."""
import asyncio
from types import SimpleNamespace
from uuid import uuid4

import duckdb
import httpx
import pytest
from fastapi import FastAPI, HTTPException

from pramanyx.semantic.metrics import MetricDefinition, save_metric


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    path = tmp_path / "metrics.json"
    path.write_text("[]")
    monkeypatch.setenv("PRAMANYX_METRICS_PATH", str(path))
    conn = "c" + uuid4().hex
    for dataset, column in [("staging", "gross"), ("finance", "net")]:
        save_metric(MetricDefinition(name="revenue", label="Revenue", connection=conn,
                                     schema_name=dataset, status="approved", tables=[f"{dataset}.orders"],
                                     sql=f"SELECT SUM({column}) AS revenue FROM {dataset}.orders"))
    save_metric(MetricDefinition(name="foreign_total", label="Foreign total", connection=conn + "other",
                                 status="approved", sql="SELECT SUM(net) FROM finance.orders"))
    return conn


@pytest.mark.parametrize("dataset,expected", [("finance", 90), ("staging", 120)])
def test_run_scoped_answer(catalog, dataset, expected):
    from pramanyx.agent.structured_reading import read
    with duckdb.connect() as db:
        db.execute("CREATE SCHEMA staging; CREATE TABLE staging.orders AS SELECT 120 AS gross")
        db.execute("CREATE SCHEMA finance; CREATE TABLE finance.orders AS SELECT 90 AS net")
        answer = read("What is Revenue?", catalog, schema_scope=dataset, clock="UTC")
        assert db.execute(answer.sql).fetchone() == (expected,)


def test_answer_lineage_is_local(catalog):
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.routers.investigations import _write_answer_receipt
    out = _write_answer_receipt(kind="chat_answer", natural_key=f"chat:{catalog}:1", question="Revenue",
                                sqls=["SELECT SUM(net) FROM finance.orders"], headline="Revenue", schema="",
                                connection_id=catalog, schema_name="finance")
    edges = Ledger.default().receipt_by_id(out["receipt_id"])["lineage"]
    assert {r["ref"] for r in edges if r["relation"] == "metric_available"} == {"metric:revenue"}


def test_prompt_uses_approved_sql_even_when_a_different_formula_ran(catalog, monkeypatch):
    from pramanyx.semantic.canonical import unified_metric_grounding
    scopes = []

    def load(conn, schema=None):
        scopes.append(schema)
        metric = SimpleNamespace(id="revenue", display_name="Revenue", verified=True, formula_sql="SUM(other)")
        return SimpleNamespace(validated=True, metrics={"revenue": metric})

    monkeypatch.setattr("pramanyx.ontology.store.load_latest_ontology", load)
    prompt = unified_metric_grounding(catalog, "finance", schema_text="", question="Revenue?")
    assert "SUM(net)" in prompt and "SUM(gross)" not in prompt and "SUM(other)" not in prompt
    assert scopes and set(scopes) == {"finance"}


def test_no_dataset_is_not_a_tie_breaker(catalog):
    from pramanyx.agent.metric_tools import query_metric
    from pramanyx.routers.investigations import AskRequest, build_ask_stream
    from pramanyx.routers.metrics import get_metric_value
    with pytest.raises(HTTPException) as error:
        build_ask_stream(AskRequest(question="Revenue?", connection_id=catalog), None)
    assert error.value.status_code == 409 and "dataset" in error.value.detail
    with pytest.raises(HTTPException) as error:
        asyncio.run(get_metric_value("revenue", catalog))
    assert error.value.status_code == 409
    assert "dataset" in query_metric(catalog, {"metric": "revenue"})["refused"]


def test_canvas_scope_before_routing(catalog, monkeypatch):
    from pramanyx.routers import investigations as inv
    canvas = SimpleNamespace(primary_connection_id=catalog, name="Finance",
                             scopes=[SimpleNamespace(connection_id=catalog, schema_name=None, tables=["finance.orders"])])
    monkeypatch.setattr("pramanyx.canvas.store.get_canvas", lambda _: canvas)
    seen = []

    def capture(req, request, conn_id):
        seen.append((conn_id, req.schema_name))
        return None

    monkeypatch.setattr(inv, "_stream_ask", capture)
    req = inv.AskRequest(question="Revenue?", canvas_id="board", schema_name="staging")
    inv.build_ask_stream(req, None)
    assert seen == [(catalog, "finance")]
    agent = SimpleNamespace(connection_id=catalog, schema_scope="staging", name="staging")
    monkeypatch.setattr(inv, "_resolve_ask_agent", lambda _: agent)
    with pytest.raises(HTTPException) as error:
        inv.build_ask_stream(req, None)
    assert error.value.status_code == 409
    assert len(seen) == 1


def test_legacy_card_requires_a_dataset_when_names_collide(catalog, monkeypatch):
    from pramanyx.cards.models import CardProvenance, StoredCard
    from pramanyx.routers.cards import _governed_metric_of
    card = StoredCard(connection_id=catalog, provenance=CardProvenance(metric="revenue"))
    with pytest.raises(HTTPException) as error:
        _governed_metric_of(card)
    assert error.value.status_code == 409
    canvas = SimpleNamespace(primary_connection_id=catalog, name="Finance", scopes=[SimpleNamespace(schema_name="finance", tables=[])])
    monkeypatch.setattr("pramanyx.canvas.store.get_canvas", lambda _: canvas)
    card.scope_ref = "board"
    assert "SUM(net)" in _governed_metric_of(card).sql


def test_agent_rejects_draft_and_scopes_dependencies(catalog):
    from pramanyx.agent.metric_tools import query_metric
    from pramanyx.semantic.metrics import approved_dependency
    save_metric(MetricDefinition(name="future", label="Future", connection=catalog,
                                 schema_name="finance", sql="SELECT 1", status="draft"))
    assert "not approved" in query_metric(catalog, {"metric": "future"}, schema_scope="finance")["refused"]
    assert approved_dependency("future", catalog, "finance") is None
    assert approved_dependency("revenue", catalog, None) is None
    assert "SUM(net)" in approved_dependency("revenue", catalog, "finance").sql


def test_coworker_reads_definition_and_value_over_http(catalog, tmp_path, monkeypatch):
    from pramanyx.db.connection import DuckDBConnection
    from pramanyx.mcp.client import PramanyxClient, PramanyxError
    from pramanyx.routers.metrics import router
    path = tmp_path / "warehouse.duckdb"
    with duckdb.connect(str(path)) as db:
        db.execute("CREATE SCHEMA staging; CREATE TABLE staging.orders AS SELECT 120 AS gross")
        db.execute("CREATE SCHEMA finance; CREATE TABLE finance.orders AS SELECT 90 AS net")
    monkeypatch.setattr("pramanyx.db.connection.open_connection_for_with_schema",
                        lambda c, s: DuckDBConnection(path, schema_name=s, connection_id=c))
    app = FastAPI()
    app.include_router(router)
    client = PramanyxClient(base_url="http://test", transport=httpx.ASGITransport(app=app))
    with pytest.raises(PramanyxError, match="select a dataset"):
        asyncio.run(client.get_metric(connection=catalog, name="revenue"))
    save_metric(MetricDefinition(name="future", label="Future", connection=catalog,
                                 schema_name="finance", sql="SELECT 1", status="draft"))
    with pytest.raises(PramanyxError, match="not approved"):
        asyncio.run(client.get_metric(connection=catalog, schema="finance", name="future"))
    for scope, value in [("finance", 90), ("staging", 120)]:
        got = asyncio.run(client.get_metric(connection=catalog, schema=scope, name="revenue"))
        assert got["definition"]["home_schema"] == scope
        assert got["value"] == value
        assert got["sql"] == got["definition"]["sql"]


def test_daily_quality_cache_separates_datasets_and_revisions(catalog, monkeypatch):
    from pramanyx.agent.governed_metric import quality_said
    calls = []

    def open_db(conn, schema):
        calls.append(schema)
        return SimpleNamespace(close=lambda: None)

    monkeypatch.setattr("pramanyx.db.connection.open_connection_for_with_schema", open_db)
    monkeypatch.setattr("pramanyx.semantic.metrics.validate_metric", lambda m, db: SimpleNamespace(results=[]))
    m = SimpleNamespace(name="revenue", sql="SELECT SUM(x) FROM orders", quality_tests=["SELECT true"])
    for schema in ("finance", "finance", "staging"):
        assert quality_said(m, catalog, schema) == []
    m.sql = "SELECT SUM(y) FROM orders"
    quality_said(m, catalog, "finance")
    m.quality_tests = ["SELECT COUNT(*) > 0 FROM orders"]
    quality_said(m, catalog, "finance")
    assert calls == ["finance", "staging", "finance", "finance"]


def test_identical_period_sql_has_separate_cached_results(catalog, monkeypatch):
    from pramanyx.knowledge.period_brief import connection_runner
    cache, executions = {}, []

    def open_db(conn, schema):
        def execute(label, sql):
            executions.append(schema)
            return SimpleNamespace(columns=["value"], rows=[[90 if schema == "finance" else 120]])
        return SimpleNamespace(execute=execute, close=lambda: None)

    monkeypatch.setattr("pramanyx.db.connection.open_connection_for_with_schema", open_db)
    monkeypatch.setattr("pramanyx.db.matcache.get_cached",
                        lambda c, sql, **kw: cache.get((c, sql, kw.get("variant"))))
    monkeypatch.setattr("pramanyx.db.matcache.put_cache",
                        lambda c, sql, result, **kw: cache.setdefault((c, sql, kw.get("variant")), result))
    for schema, value in [("finance", 90), ("staging", 120), ("finance", 90)]:
        with connection_runner(catalog, schema_name=schema) as (run, _):
            assert run("SELECT SUM(amount) FROM orders")[1] == [[value]]
    assert executions == ["finance", "staging"]
