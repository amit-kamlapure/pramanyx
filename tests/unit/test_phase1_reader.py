"""Two independent audiences of the same synthetic order table and warm catalog."""

import asyncio
import json
import uuid

import duckdb
import pytest

from pramanyx.dashboards.delivery_access import reading_as
from pramanyx.db import registry
from pramanyx.db.connection import open_connection_for
from pramanyx.metastore import store as metastore
from pramanyx.metastore.models import USAGE, catalog_securable, workspace_principal
from pramanyx.ontology.store import save_ontology
from pramanyx.org import context
from pramanyx.rbac import groups
from pramanyx.rbac.store import assign_role
from pramanyx.routers import connections
from pramanyx.workspace import store as spaces
from tests.fixtures.reader_scope import FIELDS, NORTH, ORDERS, SOUTH, policy_graph


@pytest.fixture
def regional(tmp_path, monkeypatch):
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    monkeypatch.setattr(registry, "REGISTRY_DB", tmp_path / "registry.db")
    path = tmp_path / "regional.duckdb"
    with duckdb.connect(str(path)) as db:
        db.execute(
            "create table orders(order_id integer, region varchar, amount integer, private_cost integer)"
        )
        db.executemany("insert into orders values (?,?,?,?)", ORDERS)
    org = "regional" + uuid.uuid4().hex[:8]
    with context.using_org(org):
        for user, group in [(NORTH, "north"), (SOUTH, "south")]:
            groups.upsert_group(org, group, group.title())
            groups.add_member(org, group, "user:" + user)
            assign_role(org, user, "analyst")
        cid = registry.add_connection("Regional", "duckdb", str(path))
        save_ontology(cid, "main", "regional", policy_graph(cid))
        yield cid


def test_derived_totals_and_restricted_input(regional):
    _assert_reader_totals(regional)


def _assert_reader_totals(regional, workspace=""):
    for person, total in ((NORTH, 113), (SOUTH, 459)):
        with reading_as(person, workspace):
            db = open_connection_for(regional)
            try:
                result = db.execute("regional", "SELECT sum(amount) FROM orders")
                assert not result.error and int(result.rows[0][0]) == total, result
                hidden = db.execute(
                    "regional",
                    "SELECT sum(amount-private_cost) AS contribution FROM orders",
                )
                assert hidden.error and "masked" in hidden.error and not hidden.rows
            finally:
                db.close()


def test_catalog_returns_only_allowed_projection(regional):
    for person, region in ((NORTH, "North"), (SOUTH, "South")):
        with reading_as(person, ""):
            out = asyncio.run(
                connections.table_sample(regional, "orders", schema="main")
            )
            assert not out.get("error"), out
            assert out["columns"] == FIELDS[:3]
            assert sorted(tuple(map(str, row)) for row in out["rows"]) == sorted(
                tuple(map(str, row[:3])) for row in ORDERS if row[1] == region
            )
            assert "withheld" in str(out["caveats"]).lower()


def test_restrict_cached_metadata_without_corrupting_other_readers(regional):
    from pramanyx.routers import _shared

    with reading_as(NORTH, ""):
        schema = asyncio.run(connections.connection_schema(regional))
        rich = asyncio.run(connections.connection_schema_rich(regional))
        assert "81413" not in json.dumps(schema) and "81994" not in json.dumps(
            schema
        ), schema
        assert "81413" not in json.dumps(rich) and "81994" not in json.dumps(rich), rich
        table = next(t for t in rich["tables"] if t["name"].split(".")[-1] == "orders")
        assert table["row_count"] is None
        assert "withheld" in schema["schema"]
        assert _shared.peek_schema_cached(regional)


def test_preview_after_group_change(regional):
    org = context.current_org_id()
    groups.upsert_group(org, "finance", "Finance")
    groups.add_member(org, "finance", "user:" + NORTH)
    with reading_as(NORTH, ""):
        out = asyncio.run(connections.table_sample(regional, "orders"))
        assert "private_cost" in out["columns"] and len(out["rows"]) == 2
        assert "81994" not in str(out)
    groups.remove_member(org, "finance", "user:" + NORTH)
    groups.remove_member(org, "north", "user:" + NORTH)
    with reading_as(NORTH, ""):
        out = asyncio.run(connections.table_sample(regional, "orders"))
        assert out["rows"] == [] and "private_cost" not in out["columns"]
        assert "No rows are visible" in str(out), out


def test_role_alone_restricts_warm_schema(regional, monkeypatch):
    from pramanyx.rbac import row_policy

    graph = policy_graph(regional)
    graph.entities["Order"].row_policies = []
    graph.entities["Order"].sensitive = {}
    save_ontology(regional, "main", "regional", graph)
    with reading_as(NORTH, ""):

        def schema():
            return asyncio.run(connections.connection_schema(regional))["schema"]

        original = schema()
        assert "81994" in original
        monkeypatch.setitem(
            row_policy.ROW_POLICIES, "analyst", {"orders": "region = 'North'"}
        )
        filtered = schema()
        assert "81994" not in filtered and "withheld" in filtered
        monkeypatch.delitem(row_policy.ROW_POLICIES, "analyst")
        assert schema() == original


def test_cached_profile_join_and_history(regional, monkeypatch):
    from pramanyx.db import table_history
    from pramanyx.routers import catalog, exploration
    from pramanyx.tools import profile_cache
    from pramanyx.tools.profiler import ColumnProfile, TableProfile

    cached = (
        {"orders": TableProfile("orders", 3), "codes": TableProfile("codes", 22)},
        {
            "orders:private_cost": ColumnProfile(
                "orders", "private_cost", "INT", "number"
            )
        },
    )
    monkeypatch.setattr(profile_cache, "load_profiles", lambda *_: cached)
    stored = {
        "distributions": {
            "orders:amount": {"col_type": "int", "min": 61},
            "codes:id": {"col_type": "int", "min": 1},
        },
        "join_verifications": [
            {"from_table": "codes", "to_table": "main.orders", "fk_distinct": 3}
        ],
        "null_meanings": {"orders:region": {"sample": "South"}},
        "lifecycle_maps": {"orders": {"state": "South"}},
    }
    monkeypatch.setattr(exploration, "_load_state", lambda *_: stored)
    monkeypatch.setattr(
        table_history,
        "history",
        lambda *_: {
            "changes": [{"table": "main.orders", "rows": [1, 3], "added": ["region"]}]
        },
    )
    with reading_as(NORTH, ""):
        profile = asyncio.run(connections.connection_schema_profile(regional))
        assert profile["withheld"] == ["orders"] and profile["columns"] == []
        assert [t["table"] for t in profile["tables"]] == ["codes"]
        result = exploration.get_exploration_findings(regional)
        assert result["profiles_withheld"] == 4
        assert list(result["distributions"]) == ["codes:id"]
        assert (
            not result["null_meanings"]
            and not result["join_verifications"]
            and not result["lifecycle_maps"]
        )
        assert "orders:amount" in stored["distributions"]
        change = catalog.get_table_history(regional, "orders")["changes"][0]
        assert (
            change["rows_withheld"]
            and "rows" not in change
            and change["added"] == ["region"]
        )


@pytest.mark.parametrize(
    "dialect",
    "duckdb postgres bigquery snowflake mysql exasol trino sqlite tsql oracle clickhouse databricks athena".split(),
)
def test_dialect_reader_matrix(dialect):
    from pramanyx.sql.rls import EntityRule, PolicyRefused, apply_entity_rules

    rules = [
        EntityRule(
            table="orders",
            predicate="__rp.region = 'North'",
            masked=(("private_cost", "restricted"),),
        )
    ]
    sql, applied = apply_entity_rules("select sum(amount) from orders", rules, dialect)
    assert applied == rules and "North" in sql and "region" in sql
    for unsafe in ("*", "private_cost", "sum(amount-private_cost)"):
        with pytest.raises(PolicyRefused):
            apply_entity_rules(f"select {unsafe} from orders", rules, dialect)


def _create_lookups(db, schema):
    for table, second in (("areas", "South"), ("ambiguous", "North")):
        db.execute(f"CREATE TABLE {schema}.{table} (code VARCHAR, zone VARCHAR)")
        db.execute(f"INSERT INTO {schema}.{table} VALUES ('North', 'N'), ('{second}', 'S')")


def _other_live_engine(tmp_path, engine, *, lookup=False):
    """Use only temporary SQLite or a separately provisioned disposable lab."""
    import os
    import sqlite3
    from contextlib import closing
    from urllib.parse import urlsplit

    org = context.current_org_id()
    if engine == "postgres":
        dsn = os.getenv("PRAMANYX_PG_READER_LAB")
        if not dsn:
            pytest.skip("requires the disposable PostgreSQL reader lab")
        target = urlsplit(dsn)
        if target.hostname != "127.0.0.1" or target.query or not target.port:
            pytest.fail("Use a disposable loopback lab URL with an explicit port and no overrides")
        import psycopg2

        source = psycopg2.connect(dsn)
        schema = org
        marks = "%s,%s,%s,%s"
    else:
        dsn = str(tmp_path / "local.sqlite")
        source = sqlite3.connect(dsn)
        schema = "main"
        marks = "?,?,?,?"
    with closing(source), source:
        cursor = source.cursor()
        if engine == "postgres":
            cursor.execute(f"CREATE SCHEMA {schema}")
        if lookup:
            _create_lookups(cursor, schema)
        else:
            cursor.execute(
                f"CREATE TABLE {schema}.orders(order_id integer,region varchar,amount integer,private_cost integer)"
            )
            cursor.executemany(f"INSERT INTO {schema}.orders VALUES ({marks})", ORDERS)
    cid = registry.add_connection(
        "Regional " + engine, engine, dsn, meta={"schema_name": schema}
    )
    if not lookup:
        graph = policy_graph(cid)
        graph.schema_name = schema
        save_ontology(cid, schema, "regional", graph)
    return cid, schema


@pytest.fixture
def reader_api(client, monkeypatch, tmp_path):
    monkeypatch.setenv("PRAMANYX_IDENTITY_FROM_PROXY", "1")
    monkeypatch.setenv("PRAMANYX_RBAC_AUTO_BOOTSTRAP", "0")
    monkeypatch.setattr(spaces, "_DB_PATH", tmp_path / "spaces.db")
    monkeypatch.setattr(metastore, "_DB_PATH", tmp_path / "catalog.db")
    return client


def _headers(person, workspace=None):
    headers = {"X-Pramanyx-Org": context.current_org_id(), "X-Pramanyx-User": person}
    if workspace:
        headers["X-Pramanyx-Workspace"] = workspace
    return headers


def _grant_readers(workspace):
    for principal in ("group:north", "user:" + SOUTH):
        metastore.add_grant(principal, "workspace:" + workspace, "catalog_read", source="explicit")


@pytest.mark.parametrize("engine", ["sqlite", "postgres"])
def test_other_live_engines(regional, tmp_path, engine, reader_api):
    cid, schema = _other_live_engine(tmp_path, engine)
    ws = spaces.create_workspace("Regional", connection_ids=[cid]).id
    other = spaces.create_workspace("Other", connection_ids=[cid]).id

    def sample(person, workspace):
        return reader_api.get(
            f"/connections/{cid}/tables/orders/sample", params={"schema": schema},
            headers=_headers(person, workspace),
        )

    def query(person, sql="SELECT sum(amount) FROM orders"):
        return reader_api.post(
            "/query/run", headers=_headers(person, ws),
            json={"conn_id": cid, "sql": sql, "format": "typed"},
        )

    metastore.add_grant("group:north", "workspace:" + ws, "catalog_read", source="membership")
    assert sample(NORTH, ws).status_code == 403
    _grant_readers(ws)
    _assert_reader_totals(cid, ws)
    for person, region, total in ((NORTH, "North", 113), (SOUTH, "South", 459)):
        assert sample(person, None).status_code == 403
        assert sample(person, other).status_code == 403
        response = sample(person, ws)
        assert response.status_code == 200, response.text
        preview = response.json()
        assert not preview.get("error"), preview.get("error")
        assert preview["columns"] == FIELDS[:3]
        assert sorted(tuple(map(str, row)) for row in preview["rows"]) == sorted(
            tuple(map(str, row[:3])) for row in ORDERS if row[1] == region
        )
        result = query(person)
        assert result.status_code == 200, result.text
        assert int(result.json()["rows"][0][0]) == total
        refused = query(person, "SELECT sum(amount-private_cost) FROM orders")
        assert "masked" in refused.text and not refused.json().get("rows")

    groups.remove_member(context.current_org_id(), "north", "user:" + NORTH)
    assert sample(NORTH, ws).status_code == 403
    assert query(NORTH).status_code == 403
    assert sample(SOUTH, ws).status_code == 200
    owner = "owner@example.invalid"
    assign_role(context.current_org_id(), owner, "owner")

    def change_membership(person, members):
        return reader_api.put(
            "/workspaces/" + ws, headers=_headers(person, ws), json={"connection_ids": members},
        )

    assert change_membership(owner, []).status_code == 200
    assert sample(SOUTH, ws).status_code == 404
    assert change_membership(SOUTH, [cid]).status_code == 403
    assert query(SOUTH).status_code == 404
    # A workspace can independently hold USAGE even while the source is detached.
    access = (workspace_principal(ws), catalog_securable(cid), USAGE)
    metastore.add_grant(*access, source="explicit")
    assert int(query(SOUTH).json()["rows"][0][0]) == 459
    assert query(NORTH).status_code == 403
    metastore.revoke_grant(*access)
    assert query(SOUTH).status_code == 404
    assert change_membership(owner, [cid]).status_code == 200
    assert sample(SOUTH, ws).status_code == 200
    assert int(query(SOUTH).json()["rows"][0][0]) == 459


@pytest.mark.parametrize("pg_facts", [True, False], ids=["postgres-facts", "postgres-lookup"])
def test_guided_postgres_and_duckdb(regional, tmp_path, reader_api, monkeypatch, pg_facts):
    from pramanyx.orgsettings import store as settings

    pg, _ = _other_live_engine(tmp_path, "postgres", lookup=not pg_facts)
    if pg_facts:
        path = tmp_path / "areas.duckdb"
        with duckdb.connect(str(path)) as db:
            _create_lookups(db, "main")
        facts, lookup = pg, registry.add_connection("Areas", "duckdb", str(path))
    else:
        facts, lookup = regional, pg
    ws = spaces.create_workspace("Combined", connection_ids=[facts, lookup]).id
    _grant_readers(ws)
    org = context.current_org_id()
    owner, viewer = "owner@example.invalid", "viewer@example.invalid"
    for person, role in ((owner, "owner"), (viewer, "viewer")):
        assign_role(org, person, role)
        groups.add_member(org, "north", "user:" + person)

    def pick(person, cid, name, key, field):
        # Use the exact table name offered to CombineSources by getSchemaRich.
        result = reader_api.get(f"/connections/{cid}/schema/rich", headers=_headers(person, ws))
        assert result.status_code == 200, result.text
        (table,) = [t for t in result.json()["tables"] if t["name"].split(".")[-1] == name]
        assert {key, field} <= {c["name"] for c in table["columns"]}
        return dict(connection_id=cid, table=table["name"], key=key, field=field)

    def selections(person):
        return {
            "facts": pick(person, facts, "orders", "region", "amount"),
            "lookup": pick(person, lookup, "areas", "code", "zone"),
        }

    selected = selections(NORTH)

    def request(person, stage, budget=4, amount="amount", dimension=None):
        return reader_api.post("/query/combine", headers=_headers(person, ws), json={
            "facts": {**selected["facts"], "field": amount}, "lookup": dimension or selected["lookup"],
            "stage": stage, "max_rows": budget,
        })

    def report(person, stage, budget):
        result = request(person, stage, budget)
        assert result.status_code == 200, result.text
        assert "no-store" in result.headers["cache-control"]
        return result.json()

    monkeypatch.setattr(settings, "_PATH", tmp_path / "settings.json")
    assert request(NORTH, "estimate").status_code == 403
    config = settings.load_org_settings()
    config.copy_rows_across_sources = True
    settings.save_org_settings(config)
    assert reader_api.get("/workspaces/" + ws, headers=_headers(viewer, ws)).status_code == 200
    assert request(viewer, "sum").status_code == 403
    for person, n, label, total in ((NORTH, 2, "N", "113"), (SOUTH, 1, "S", "459"), (owner, 2, "N", "113")):
        assert selections(person) == selected
        estimate = report(person, "estimate", n + 2)
        assert estimate["rows"] == [n, 2] and estimate["sources"] == []
        held = report(person, "sum", n + 1)
        assert not held["allowed"] and held["groups"] == held["sources"] == []
        check = report(person, "check", n + 2)
        assert check["matched"] == n and not check["unmatched"] and not check["groups"]
        assert report(person, "sum", n + 2)["groups"] == [[label, total]]
        masked = request(person, "sum", amount="private_cost")
        assert masked.status_code == 409 and "unmasked" in masked.json()["detail"], masked.text
        assert "groups" not in masked.json()

    for person, ambiguous, unmatched in ((NORTH, 2, 0), (SOUTH, 0, 1)):
        broken = pick(person, lookup, "ambiguous", "code", "zone")
        held = request(person, "sum", dimension=broken).json()
        assert not held["allowed"] and not held["groups"]
        assert held["duplicate_keys"] == 1
        assert (held["ambiguous"], held["unmatched"]) == (ambiguous, unmatched)

    for remaining in (facts, lookup):
        spaces.update_workspace(ws, connection_ids=[remaining])
        assert request(NORTH, "sum").status_code == 404


def test_indented_federated_samples_and_unscoped_date_range(regional, monkeypatch):
    from pramanyx.db.schema_render import format_value_samples
    from pramanyx.ontology.security_sql import schema_as_read
    from pramanyx.rbac import row_policy

    monkeypatch.setitem(
        row_policy.ROW_POLICIES, "analyst", {"kpi_daily": "region = 'North'"}
    )
    raw = (
        "  TABLE: orders (3 rows)\n    private_cost"
        + format_value_samples([81994])
        + "\n    region"
        + format_value_samples(["South"])
        + "\nDate range in kpi_daily: 2001-01-01 to 2030-01-01\n"
    )
    with reading_as(NORTH, ""):
        text, withheld = schema_as_read(regional, raw)
        assert "orders" in withheld and "(3 rows)" not in text
        assert not any(value in text for value in ("81994", "South", "2030"))


def test_combination_observes_each_reader_and_sensitive_inputs(regional, tmp_path, monkeypatch):
    from fastapi import HTTPException
    from pramanyx.agent.combine import Combine, combine

    path = tmp_path / "regions.duckdb"
    with duckdb.connect(str(path)) as db:
        db.execute("CREATE TABLE areas AS SELECT * FROM (VALUES ('North','N'), ('South','S')) t(code, zone)")
    other = registry.add_connection("Areas", "duckdb", str(path))
    monkeypatch.setattr("pramanyx.orgsettings.allows.allows", lambda key: key == "copy_rows_across_sources")
    body = Combine(facts=dict(connection_id=regional, table="orders", key="region", field="amount"),
                   lookup=dict(connection_id=other, table="areas", key="code", field="zone"), stage="sum")
    for person, label, total in ((NORTH, "N", "113"), (SOUTH, "S", "459")):
        with reading_as(person, ""):
            body.facts.field = "amount"
            assert combine(body)["groups"] == [[label, total]]
            body.facts.field = "private_cost"
            with pytest.raises(HTTPException):
                combine(body)
