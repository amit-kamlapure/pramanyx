"""Roadmap 17/18. Exercise real stores with synthetic credentials and a local source."""
import asyncio

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from pramanyx.db import registry
from pramanyx.metastore import authority, store
from pramanyx.metastore.models import catalog_securable
from pramanyx.metastore.sync import accessible_catalog_ids, ensure_catalogs_for_connections
from pramanyx.routers import metastore as api, query, volumes
from pramanyx.security.authz import Principal
from pramanyx.workspace import store as work
from pramanyx.workspace.context import workspace_scope


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    import duckdb
    from pramanyx.files import store as files
    from pramanyx.savedquery import store as saved
    for module in (store, work, files, saved):
        monkeypatch.setattr(module, "_DB_PATH", tmp_path / (module.__name__ + ".db"))
    monkeypatch.setattr(registry, "REGISTRY_DB", tmp_path / "connections.db")
    db = tmp_path / "orders.duckdb"
    with duckdb.connect(str(db)) as conn:
        conn.execute("create table orders as select 42 as amount")
    work.ensure_default_workspace()
    cid = registry.add_connection("Sales", "duckdb", str(db))
    ensure_catalogs_for_connections()
    with workspace_scope("default"):
        yield cid


def test_rename_does_not_rekey_query_table_or_lineage(catalog, tmp_path):
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.savedquery.store import create_saved_query, get_saved_query
    cid = catalog
    sql = "select sum(amount) as revenue from main.orders"
    q = create_saved_query(cid, "Revenue", sql)
    before = query._column_lineage(cid, sql)
    assert before and "amount" in str(before)
    ledger_path = tmp_path / "history.db"
    key = f"insight:{cid}:test"
    Ledger(ledger_path).artifact_write("finding", key, {"sql": sql}, conn_id=cid, lineage=before)
    prior = Ledger(ledger_path).receipt(key)
    assert prior["lineage"] and "amount" in str(prior["lineage"])
    name = f"{cid}.main.orders"
    table = asyncio.run(api.uc_get_table(name))
    api.change_label(cid, api.RenameCatalog(label="Retail", expected="Sales"))
    ensure_catalogs_for_connections()
    assert api.uc_get_catalog(cid)["comment"] == "Retail"
    assert asyncio.run(api.uc_get_table(name)) == table
    saved = get_saved_query(q.id)
    assert (saved.sql, saved.connection_id) == (sql, cid)
    assert query._column_lineage(saved.connection_id, saved.sql) == before
    assert Ledger(ledger_path).receipt(key)["lineage"] == prior["lineage"]
    with pytest.raises(HTTPException) as err:
        api.change_label(cid, api.RenameCatalog(label="Stale", expected="Sales"))
    assert err.value.status_code == 409
    assert registry.get_dsn(cid)[1].endswith("orders.duckdb")


def test_independent_paths_and_removal_survive_repair(catalog):
    from pramanyx.savedquery.store import create_saved_query
    cid = catalog
    volume = volumes.create_volume(cid, volumes.CreateVolumeRequest(name="Reports"))
    saved = create_saved_query(cid, "Revenue", "select 1")
    api.grant_workspace_catalog("default", api.GrantRequest(catalog_id=cid))

    def result():
        return next(row for row in authority.explain(cid, None)["paths"] if row["current"])

    assert result()["member"] and result()["granted"]
    api.revoke_workspace_catalog("default", cid)
    assert result()["visible"] and result()["member"] and not result()["granted"]
    api.grant_workspace_catalog("default", api.GrantRequest(catalog_id=cid))
    work.update_workspace("default", connection_ids=[])
    assert not result()["member"] and result()["granted"] and result()["visible"]
    assert api.uc_get_catalog(cid)["id"] == cid
    api.revoke_workspace_catalog("default", cid)
    work.ensure_default_workspace()
    ensure_catalogs_for_connections()
    assert result()["visible"] is False
    assert cid not in accessible_catalog_ids("default")
    assert cid not in {row["name"] for row in api.uc_list_catalogs()["catalogs"]}
    assert not query.saved_queries_list(cid)
    req = Request({"type": "http", "path_params": {"query_id": saved.id}})
    for attempt in (
        lambda: api.uc_get_catalog(cid),
        lambda: asyncio.run(api.uc_list_schemas(cid)),
        lambda: asyncio.run(api.uc_get_schema(cid + ".main")),
        lambda: asyncio.run(api.uc_list_tables(cid, "main")),
        lambda: asyncio.run(api.uc_get_table(cid + ".main.orders")),
        lambda: query._query_owner_guard(req),
        lambda: query._check_conn_org(req, cid),
        lambda: volumes.list_objects(volume["id"]),
    ):
        with pytest.raises(HTTPException) as err:
            attempt()
        assert err.value.status_code == 404
    other = registry.add_connection("Additional", "duckdb", ":memory:")
    assert other in accessible_catalog_ids("default")
    work.update_workspace("default", connection_ids=[cid])
    assert api.uc_get_catalog(cid)["id"] == cid


def test_actor_groups_and_indeterminate_grants(catalog, monkeypatch):
    from pramanyx.rbac import groups
    user = Principal(user_id="reader", org_id="default")
    groups.upsert_group("default", "retail", "Retail")
    groups.add_member("default", "retail", "user:reader")
    store.add_grant("group:retail", catalog_securable(catalog), privilege="view")
    work.create_workspace("Other", workspace_id="other")
    answer = authority.explain(catalog, user)
    assert not answer["manage"] and not answer["rename"]
    assert [p["id"] for p in answer["paths"]] == ["default"]
    assert "group:retail" in str(answer["holdings"])
    assert "orders.duckdb" not in str(answer)

    def offline(*args, **kwargs):
        raise RuntimeError("secret policy error")

    monkeypatch.setattr(groups, "groups_of", offline)
    assert "groups" in authority.explain(catalog, user)["unavailable"]
    monkeypatch.setattr(store, "grants_for_workspace", offline)
    paths = authority.explain(catalog, None)["paths"]
    assert all(row["granted"] is None for row in paths)
    assert next(p for p in paths if p["id"] == "other")["visible"] is None
    with pytest.raises(HTTPException) as err:
        api.uc_get_catalog(catalog)
    assert err.value.status_code == 503 and "secret" not in str(err.value)


def test_missing_source_does_not_reappear_from_metastore(catalog):
    registry.delete_connection(catalog)
    assert catalog not in authority.namespace(scoped=False)
