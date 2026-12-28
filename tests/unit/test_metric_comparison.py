"""Signed readers and synthetic commits while a comparison is running."""

import os
import time
import uuid
from contextlib import closing

import duckdb
import jwt
import pytest

from pramanyx.db import pool, registry
from pramanyx.metastore import store
from pramanyx.ontology.store import load_latest_ontology, save_ontology
from pramanyx.org import context
from pramanyx.rbac.store import assign_role
from pramanyx.semantic.execution_plan import definition_digest
from pramanyx.semantic.metrics import save_metric
from pramanyx.workspace import store as spaces
from tests.fixtures.measure_scope import ORDERS, metrics, seed
from tests.unit.test_auth_session_cookie import AUDIENCE, ISSUER, _PRIVATE, idp  # noqa: F401
from tests.unit.test_phase0_postgres import lab  # noqa: F401

GROSS, NET, RATIO = "gross_revenue", "net_revenue", "net_order_value"
USER = "finance@example.invalid"


def _sign_in(client, user):
    client.cookies.clear()
    token = jwt.encode(
        {
            "sub": user.split("@")[0],
            "email": user,
            "iss": ISSUER,
            "aud": AUDIENCE,
            "exp": int(time.time()) + 600,
        },
        _PRIVATE,
        algorithm="RS256",
    )
    login = client.post("/auth/session", headers={"Authorization": "Bearer " + token})
    assert login.status_code == 200 and login.json()["user_id"] == user


@pytest.fixture
def signed(client, idp, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PRAMANYX_METRICS_PATH", str(tmp_path / "metrics.json"))
    monkeypatch.setattr(registry, "REGISTRY_DB", tmp_path / "registry.db")
    monkeypatch.setattr(spaces, "_DB_PATH", tmp_path / "spaces.db")
    monkeypatch.setattr(store, "_DB_PATH", tmp_path / "catalog.db")
    org = "retail" + uuid.uuid4().hex[:8]
    monkeypatch.setenv("PRAMANYX_OIDC_DEFAULT_ORG", org)
    with context.using_org(org):
        assign_role(org, USER, "analyst")
        _sign_in(client, USER)
        try:
            yield client
        finally:
            client.cookies.clear()


@pytest.fixture(params=["duckdb", "postgres"])
def source(signed, request, tmp_path):
    cid = seed()
    if request.param == "postgres":
        pg = request.getfixturevalue("lab")
        with closing(pg.admin()) as admin, admin, admin.cursor() as cur:
            cur.execute("CREATE SCHEMA main")
            cur.execute(
                "CREATE TABLE main.orders(order_id integer, region text, status text, amount integer)"
            )
            cur.executemany("INSERT INTO main.orders VALUES (%s,%s,%s,%s)", ORDERS)
            cur.execute("GRANT USAGE ON SCHEMA main TO reader")
            cur.execute("GRANT SELECT ON main.orders TO reader")
        graph = load_latest_ontology(cid, "main")
        cid = registry.add_connection("Retail", "postgres", pg.dsn, {"schema_name": "main"})
        graph.connection_id = cid
        save_ontology(cid, "main", "orders", graph)
        for metric in metrics(cid):
            save_metric(metric)
    ws = spaces.create_workspace("Retail", connection_ids=[cid]).id
    store.add_grant("user:" + USER, "workspace:" + ws, "catalog_read", source="explicit")
    headers = {"X-Pramanyx-Workspace": ws}

    def change():
        sql = "UPDATE orders SET amount=amount+40 WHERE order_id=1"
        if request.param == "postgres":
            with closing(pg.admin()) as admin, admin, admin.cursor() as cur:
                cur.execute("SET search_path = main")
                cur.execute(sql)
        else:
            path = tmp_path / "revenue.duckdb"
            replacement = tmp_path / "next.duckdb"
            with duckdb.connect(str(replacement)) as db:
                db.execute(
                    "CREATE TABLE orders(order_id integer, region varchar, status varchar, amount integer)"
                )
                db.executemany("INSERT INTO orders VALUES (?,?,?,?)", ORDERS)
                db.execute(sql)
            os.replace(replacement, path)

    try:
        yield cid, headers, change
    finally:
        pool.evict_conn(cid)


def _body(cid, right=NET, by="region"):
    pair = [
        dict(name=m.name, definition_digest=definition_digest(m))
        for m in metrics(cid)
        if m.name in (GROSS, right)
    ]
    return dict(conn_id=cid, schema_name="main", metrics=pair, dimension=by)


def _compare(client, source, right=NET, by="region"):
    cid, headers, _ = source
    return client.post("/metrics/compare", headers=headers, json=_body(cid, right, by))


def _figures(response):
    assert response.status_code == 200, response.text
    assert "no-store" in response.headers["cache-control"]
    body = response.json()
    return [
        (float(r["total"]["rows"][0][0]), {k: float(v) for k, v in r["groups"]["rows"]})
        for r in body["reads"]
    ]


def _between_reads(monkeypatch, change):
    from pramanyx.sql import executor

    original = executor.execute_guarded
    calls = []

    def observe(db, sql, **kwargs):
        result = original(db, sql, **kwargs)
        if kwargs.get("query_id") == "metrics.query":
            calls.append(db._conn)
            if len(calls) == 1:
                change()
        return result

    monkeypatch.setattr(executor, "execute_guarded", observe)
    return calls


@pytest.mark.parametrize("right", [NET, RATIO])
def test_change_after_first_read(signed, source, monkeypatch, right):
    cid, _, change = source
    engine = registry.get_conn_type(cid)
    calls = _between_reads(monkeypatch, change)
    result = _compare(signed, source, right)
    assert len(calls) == 4 and all(c is calls[0] for c in calls), result.text
    if engine == "postgres":
        assert _figures(result) == [
            (230, {"East": 70, "West": 160}),
            (160 if right == NET else 40, {"East": 70 if right == NET else 70 / 3, "West": 90}),
        ]
        assert result.json()["consistency"] == "postgres_repeatable_read"
    else:
        assert result.status_code == 409 and "reads" not in result.json(), result.text

    retry = _compare(signed, source, right)
    assert _figures(retry) == [
        (270, {"East": 70, "West": 200}),
        (200 if right == NET else 50, {"East": 70 if right == NET else 70 / 3, "West": 130}),
    ]
    assert retry.json()["consistency"] == (
        "duckdb_transaction" if engine == "duckdb" else "postgres_repeatable_read"
    )


def test_access_loss_discards_every_figure(signed, source, monkeypatch):
    _, headers, _ = source
    ws = headers["X-Pramanyx-Workspace"]

    def revoke():
        assert store.revoke_grant("user:" + USER, "workspace:" + ws, "catalog_read")

    _between_reads(monkeypatch, revoke)
    res = _compare(signed, source)
    assert res.status_code in (403, 404, 409) and "reads" not in res.json(), res.text
    assert _compare(signed, source).status_code in (403, 404)


def test_interrupted_transaction_is_not_reused(signed, source, monkeypatch):
    def interrupt():
        handle = calls[0]
        if isinstance(handle, duckdb.DuckDBPyConnection):
            handle.rollback()
        else:
            with handle.cursor() as cur:
                cur.execute("ROLLBACK")

    calls = _between_reads(monkeypatch, interrupt)
    res = _compare(signed, source)
    assert res.status_code == 409 and "reads" not in res.json(), res.text
    assert _figures(_compare(signed, source))[0][0] == 230


def test_signed_region_readers(signed, source):
    from pramanyx.ontology.models import RowPolicy
    from pramanyx.rbac import groups

    cid, headers, _ = source
    org = context.current_org_id()
    graph = load_latest_ontology(cid, "main")
    graph.entities["Order"].row_policies = [
        RowPolicy(group=r.lower(), conditions=[{"path": "region", "op": "=", "value": r}])
        for r in ("East", "West")
    ]
    save_ontology(cid, "main", "orders", graph)
    for region, gross, net, rate in (("East", 70, 70, 70 / 3), ("West", 160, 90, 90)):
        user = region.lower() + "@example.invalid"
        assign_role(org, user, "analyst")
        groups.upsert_group(org, region.lower(), region)
        groups.add_member(org, region.lower(), "user:" + user)
        store.add_grant("user:" + user, "workspace:" + headers["X-Pramanyx-Workspace"], "catalog_read")
        _sign_in(signed, user)
        for right, expected in ((NET, net), (RATIO, rate)):
            assert _figures(_compare(signed, source, right)) == [
                (gross, {region: gross}),
                (expected, {region: expected}),
            ]


def test_read_with_unknown_source_coverage(signed, tmp_path):
    cid = seed()
    with duckdb.connect(str(tmp_path / "revenue.duckdb")) as db:
        db.execute("ALTER TABLE orders RENAME TO underlying_orders")
        db.execute("CREATE VIEW orders AS SELECT * FROM underlying_orders")
    ws = spaces.create_workspace("Retail", connection_ids=[cid]).id
    store.add_grant("user:" + USER, "workspace:" + ws, "catalog_read")
    try:
        response = _compare(signed, (cid, {"X-Pramanyx-Workspace": ws}, None), by=None)
        assert response.status_code == 200, response.text
        assert response.json()["consistency"] == "unverified"
        assert [r["total"]["rows"] for r in response.json()["reads"]] == [[["230"]], [["160"]]]
    finally:
        pool.evict_conn(cid)


def test_only_current_approved_pair_and_shared_fields(signed, source):
    cid, headers, _ = source
    assert _compare(signed, source, "pending_definition").status_code == 409
    assert _compare(signed, source, NET, "missing").status_code == 422
    body = _body(cid)
    body["metrics"][0]["definition_digest"] = "obsolete"
    assert signed.post("/metrics/compare", headers=headers, json=body).status_code == 409
    assert signed.post("/metrics/compare", json=_body(cid)).status_code in (403, 404)
    result = _compare(signed, source, RATIO, None)
    assert result.status_code == 200, result.text
    left, right = result.json()["reads"]
    assert all("groups" not in read for read in (left, right))
    assert left["total"]["semantic_plan"]["filters"] == []
    plan = right["total"]["semantic_plan"]
    assert plan["filters"] == ["status <> 'Cancelled'"] and plan["aggregation_grain"] == "Whole selection"
    assert plan["effective_from"] == "2026-12-01T00:00:00Z"
    assert float(right["total"]["rows"][0][0]) == 40


def test_reapproval_mid_read_withholds_the_pair(signed, source, monkeypatch):
    cid, _, _ = source

    def revise():
        changed = next(m for m in metrics(cid) if m.name == NET)
        changed.version += 1
        save_metric(changed)

    _between_reads(monkeypatch, revise)
    res = _compare(signed, source)
    assert res.status_code == 409 and "reads" not in res.json(), res.text


def test_hidden_version_switch(signed, source, monkeypatch):
    cid, _, change = source
    if registry.get_conn_type(cid) == "postgres":
        # An open transaction on the right session can still be a different snapshot.
        def replace_transaction():
            change()
            with calls[0].cursor() as cur:
                cur.execute("ROLLBACK")
                cur.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")

        calls = _between_reads(monkeypatch, replace_transaction)
    else:
        # A pooled local DuckDB handle remains bound to the old inode.
        assert _figures(_compare(signed, source))[0][0] == 230
        change()
    result = _compare(signed, source)
    assert result.status_code == 409 and "reads" not in result.json()
    assert _figures(_compare(signed, source))[0][0] == 270
