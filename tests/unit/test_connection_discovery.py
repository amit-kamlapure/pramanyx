"""Fresh, unclassified datasets can be understood without enrolling them in recurring analysis."""
import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from pramanyx.explorer.onboarding import discover, eligible


@pytest.fixture
def policy(monkeypatch):
    config = dict(disabled="", layer=None, tables={}, excluded=None, spent=False)
    monkeypatch.setattr("pramanyx.workspace.store.workspace_for_connection", lambda c: "ws")
    monkeypatch.setattr("pramanyx.kernel.agents.is_enabled", lambda agent, ws: config["disabled"] != agent)
    monkeypatch.setattr("pramanyx.ontology.dataset_layers.load_declared",
                        lambda c, s: {"schema": config["layer"], "tables": config["tables"]})
    monkeypatch.setattr("pramanyx.ontology.visibility.excluded", lambda c, s: config["excluded"])
    monkeypatch.setattr("pramanyx.explorer.budget.standing", lambda c: {"spent_out": config["spent"], "remaining": None})
    return config


@pytest.mark.parametrize("block", [
    {"disabled": "curator"}, {"disabled": "scout"}, {"spent": True}, {"excluded": True},
    {"layer": {"layer": "raw"}}, {"tables": {"orders": {"layer": "system"}}},
])
def test_does_not_override_governance(policy, block):
    policy.update(block)
    assert not eligible("c", "main", {"orders": []})


def test_empty_and_technical_sources(policy):
    assert not eligible("c", "main", {})
    assert not eligible("c", "audit", {"events": []})
    assert not eligible("c", "staging", {"orders": []})


def test_sqlite_main_resolves_only_its_own_default_profile(monkeypatch):
    from pramanyx.business_profile import store
    payload = {"connection_id": "shop", "profile": {"industry": "Wholesale"}}
    monkeypatch.setattr(store, "_read", lambda key: payload if key == "shop" else None)
    monkeypatch.setattr("pramanyx.db.registry.get_conn_type", lambda conn: "sqlite")
    assert store.load_raw("shop", "main") == payload
    assert store.load_raw("shop", "other") is None
    assert store.load_raw("other", "main") is None
    monkeypatch.setattr("pramanyx.db.registry.get_conn_type", lambda conn: "duckdb")
    assert store.load_raw("shop", "main") is None


@pytest.mark.parametrize("schema", ["analytics", None])
@pytest.mark.parametrize("model", ["", "signed-model"])
def test_profile_is_scoped_and_never_approved(monkeypatch, policy, schema, model):
    events = []
    ex = SimpleNamespace(connection_id="c", schema_name=schema, _journal=Mock(),
                         _conn=SimpleNamespace(build_intelligence=lambda: events.append("ontology")))
    monkeypatch.setattr("pramanyx.routers._shared.layer_scope", lambda c, s: s or "main")
    monkeypatch.setattr("pramanyx.db.registry.get_meta", lambda c: {})
    monkeypatch.setattr("pramanyx.llm.provider.resolve_binding", lambda role: ("backend", model, ""))
    monkeypatch.setattr("pramanyx.business_profile.infer.get_or_infer",
                        lambda c, s: events.append((c, s)) or object())
    note = asyncio.run(discover(ex, {"orders": 1}, {}, "waiting"))
    assert events == (["ontology", ("c", schema)] if model else ["ontology"])
    assert ("Review" if model else "Settings") in note


def test_native_dbapi_catalog_never_requires_information_schema():
    from pramanyx.connectors.warehouse.dbapi import DbApiWarehouse

    cursor = Mock()
    cursor.fetchall.return_value = [("sales", "id", "int"), ("sales", "price", "real")]
    db = Mock(_schema_name="department")
    db._conn.cursor.return_value = cursor
    db._columns_sql.return_value = "native metadata"
    assert DbApiWarehouse.catalog_table_names(db) == [("department", "sales")]
    cursor.execute.assert_called_once_with("native metadata")
    db._close_cursor.assert_called_once_with(cursor)


def test_bigquery_lists_only_the_connected_dataset():
    from pramanyx.connectors.warehouse.bigquery import BigQueryConnection

    db = Mock(_project="project", _dataset="retail")
    db._client.list_tables.return_value = [SimpleNamespace(table_id="orders")]
    assert BigQueryConnection.catalog_table_names(db) == [("retail", "orders")]
    db._client.list_tables.assert_called_once_with("project.retail")
    db.datasets.assert_not_called()


def test_connect_starts_once_per_eligible_schema(monkeypatch, policy):
    from pramanyx.routers import _shared

    started = {}

    async def collect(conn_id, **kw):
        started[kw["schema_name"]] = kw["onboarding"]

    monkeypatch.setattr(_shared, "spawn_explorer", collect)
    monkeypatch.setattr(_shared, "explorer_refusal", lambda conn: "")
    monkeypatch.setattr(_shared, "schemas_of_connection", lambda conn, fresh: ["shop", "other", "audit"])
    monkeypatch.setattr("pramanyx.ontology.dataset_layers.layer_of",
                        lambda conn, schema: {"other": "raw", "audit": "system"}.get(schema, ""))

    async def connect():
        assert _shared.kickoff_exploration("new", auto=True)
        await asyncio.sleep(0)

    asyncio.run(connect())
    assert started == {"shop": True, "other": False}
