"""The two query routes share the real query engine, policy doors and row budget.

Only the plan provider is synthetic. Never send a schema to a model service.
"""
from types import SimpleNamespace
from uuid import uuid4

import duckdb
import pytest

from pramanyx.agent.federated_planner import FederatedPlan, FederatedStep
from pramanyx.db import connection, registry
from pramanyx.llm import provider
from pramanyx.metastore import store as metastore
from pramanyx.org import context
from pramanyx.rbac import row_policy, store
from pramanyx.security import sandbox
from pramanyx.workspace import store as workspaces
from pramanyx.workspace.context import current_workspace_id

DIRECT = "/query/cross-source-join"
PLANNED = "/query/federated-answer"
EDITOR = "editor@example.invalid"
VIEWER = "viewer@example.invalid"


@pytest.fixture
def pair(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "REGISTRY_DB", tmp_path / "registry.db")
    monkeypatch.setattr(registry, "_SETTINGS_PATH", tmp_path / "settings.json")
    monkeypatch.setattr(workspaces, "_DB_PATH", tmp_path / "workspaces.db")
    monkeypatch.setattr(store, "_DB_PATH", tmp_path / "roles.db")
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    monkeypatch.setenv("PRAMANYX_IDENTITY_FROM_PROXY", "1")
    monkeypatch.setenv("PRAMANYX_RBAC_AUTO_BOOTSTRAP", "0")
    org = "private" + uuid4().hex[:8]
    store.assign_role(org, EDITOR, "analyst")
    store.assign_role(org, VIEWER, "viewer")
    monkeypatch.setitem(row_policy.ROW_POLICIES, "analyst", {
        "facts": "reader = '{user_id}'", "regions": "reader = '{user_id}'",
    })
    with context.using_org(org):
        space = workspaces.create_workspace("Private").id
        ids = []
        for name, sql in [
            ("facts", f"""CREATE TABLE facts AS SELECT * FROM (VALUES
                (1, 12, '{EDITOR}'), (1, 5, '{EDITOR}'), (2, 400, '{VIEWER}')) t(region_id, amount, reader)"""),
            ("regions", f"""CREATE TABLE regions AS SELECT * FROM (VALUES
                (1, 'East', 'test@example.invalid', '{EDITOR}'),
                (1, 'Hidden', 'secret@example.invalid', '{VIEWER}')) t(code, area, email, reader)"""),
        ]:
            path = tmp_path / f"{name}.duckdb"
            with duckdb.connect(str(path)) as db:
                db.execute(sql)
            ids.append(registry.add_connection(name, "duckdb", str(path), workspace_id=space))
        restricted = workspaces.create_workspace("Driver only", connection_ids=[ids[0]]).id

        # Grant the workspace independently of role so the viewer refusal
        # and missing-connection tests reach their respective guards.
        for person in (EDITOR, VIEWER):
            metastore.add_grant("user:" + person, "workspace:" + space, "catalog_read", source="explicit")
        metastore.add_grant("user:" + EDITOR, "workspace:" + restricted, "catalog_read", source="explicit")

    # The plan reverses the input order. The actual link column differs from
    # the driver's declared output key. Neither index may be assumed.
    steps = [
        FederatedStep(source=1, sql="SELECT amount, region_id FROM facts", join_key="amount"),
        FederatedStep(source=0, sql="SELECT code, area, email FROM regions", join_key="code", left_key="region_id"),
    ]
    plan = FederatedPlan(steps=steps)
    calls = []

    class LocalPlan:
        def complete(self, *, system, user, response_model):
            assert response_model is FederatedPlan
            calls.append("plan")
            return plan

    monkeypatch.setattr(provider, "get_provider", lambda *args, **kwargs: LocalPlan())
    opened = []
    original = connection.open_connection_for

    def observe(cid):
        opened.append((cid, context.current_org_id(), context.current_user_id(), current_workspace_id()))
        return original(cid)

    monkeypatch.setattr(connection, "open_connection_for", observe)
    headers = {"X-Pramanyx-User": EDITOR, "X-Pramanyx-Org": org, "X-Pramanyx-Workspace": space}
    payloads = {
        DIRECT: dict(left_conn_id=ids[0], right_conn_id=ids[1], left_sql=steps[0].sql, left_key="region_id",
                     right_table="regions", right_key="code", right_cols=["code", "area", "email"]),
        PLANNED: dict(question="Amounts by region", conn_ids=ids[::-1]),
    }
    return SimpleNamespace(ids=ids, org=org, space=space, restricted=restricted, headers=headers, payloads=payloads,
                           plan=plan, calls=calls, opened=opened)


@pytest.mark.parametrize("route", [DIRECT, PLANNED])
def test_editor_scope_reaches_both_legs_and_budget_does_not_relax_result_policy(client, pair, route, monkeypatch):
    body = pair.payloads[route]
    monkeypatch.setitem(sandbox._REGISTRY, pair.ids[1], sandbox.QueryBudget(max_rows=1))
    for params in ({}, {"transfer_budget": {"max_rows": 3, "max_keys": 1, "max_batches": 1}}):
        response = client.post(route, headers=pair.headers, json={**body, **params})
        assert response.status_code == 200, response.text
        assert "no-store" in response.headers["cache-control"]
        data = response.json()
        assert not data["error"], data
        assert data["row_count"] == 2 and len(data["rows"]) == 1
        assert data["rows"][0][1:] == ["1", "1", "East", "[REDACTED]"]
        assert "Hidden" not in response.text and "secret@example.invalid" not in response.text
        report = data["economics"]
        assert report["allowed"] and report["transfer_rows"] == 3 and report["distinct_keys"] == 1
        assert report["consistency"] == "best_effort" and report["batches"] == 1
        assert report["count_probes"] == (2 if params else 0)
        assert [report["sources"][side]["connection_id"] for side in ("left", "right")] == pair.ids
        assert all(leg["read_at"] and leg["as_of"] is None for leg in report["sources"].values())
        if route == PLANNED:
            assert not data["issues"] and data["plan"] == pair.plan.model_dump()
    assert {cid for cid, *_ in pair.opened} == set(pair.ids)
    assert all((org, user, ws) == (pair.org, EDITOR, pair.space) for _, org, user, ws in pair.opened)


@pytest.mark.parametrize("route", [DIRECT, PLANNED])
def test_over_budget_never_loads_either_side(client, pair, route, monkeypatch):
    labels = []
    real = connection.DuckDBConnection.execute_bounded

    def observe(self, label, *args, **kwargs):
        labels.append(label)
        return real(self, label, *args, **kwargs)

    monkeypatch.setattr(connection.DuckDBConnection, "execute_bounded", observe)
    for limit in ({"max_rows": 2}, {"max_rows": 3, "max_keys": 0}, {"max_rows": 3, "max_batches": 0}):
        payload = dict(pair.payloads[route], transfer_budget=limit)
        response = client.post(route, headers=pair.headers, json=payload)
        assert response.status_code == 200
        data = response.json()
        assert "transfer budget" in data["error"] and not data["rows"] and data["row_count"] == 0
        assert not data["economics"]["allowed"] and data["economics"]["transfer_rows"] == 0
        assert data["economics"]["budget"]["max_rows"] == limit["max_rows"]
        if route == PLANNED:
            assert data["issues"]
    assert labels == ["__remote_join_count__"] * 4


@pytest.mark.parametrize("route", [DIRECT, PLANNED])
def test_auth_workspace_and_tier_precede_source_reads(client, pair, route):
    body = dict(pair.payloads[route], transfer_budget={"max_rows": 3})
    headers = pair.headers
    assert client.post(route, json=body).status_code == 401
    assert client.post(route, headers={**headers, "X-Pramanyx-User": VIEWER}, json=body).status_code == 403
    assert client.post(route, headers={**headers, "X-Pramanyx-Workspace": pair.restricted}, json=body).status_code == 404
    store.assign_role("other", EDITOR, "analyst")
    assert client.post(route, headers={**headers, "X-Pramanyx-Org": "other"}, json=body).status_code == 403
    for idx, cid in enumerate(pair.ids):
        registry.update_connection_settings(cid, {"tier": "free"})
        denied = client.post(route, params={"connection_id": pair.ids[1 - idx]}, headers=headers, json=body)
        assert denied.status_code == 402 and denied.json()["detail"]["capability"] == "federation"
        registry.update_connection_settings(cid, {"tier": "enterprise"})
    assert not pair.opened and not pair.calls


@pytest.mark.parametrize("route", [DIRECT, PLANNED])
def test_untrusted_bounds_times_and_invalid_limits_are_rejected(client, pair, route):
    for invalid in ({"max_rows": True}, {"max_rows": -1}, {"max_rows": "3"}, {},
                    {"max_rows": 2, "right_rows": 0}, {"max_rows": 3, "max_batches": -1}):
        body = dict(pair.payloads[route], transfer_budget=invalid)
        assert client.post(route, json=body, headers=pair.headers).status_code == 422
    for extra in ({"right_rows": 0}, {"left_time": {}}, {"budget": {"max_rows": 0}}):
        assert client.post(route, json={**pair.payloads[route], **extra}, headers=pair.headers).status_code == 422
    assert not pair.calls and not pair.opened


def test_unsupported_budgeted_plans_never_fold_or_fetch(client, pair):
    payload = dict(pair.payloads[PLANNED], transfer_budget={"max_rows": 200})
    empty = dict(payload, conn_ids=[pair.ids[0], " "])
    assert client.post(PLANNED, json=empty, headers=pair.headers).status_code == 400
    for ids in (pair.ids + [pair.ids[0]], [pair.ids[0], pair.ids[0]]):
        response = client.post(PLANNED, json={**payload, "conn_ids": ids}, headers=pair.headers)
        assert response.status_code == 200 and not response.json()["economics"]["allowed"]
    assert not pair.opened and not pair.calls
    first, second = pair.plan.steps
    for steps in ([first], [first, first], [first, second, first]):
        pair.plan.steps = steps
        response = client.post(PLANNED, json=payload, headers=pair.headers)
        data = response.json()
        assert response.status_code == 200 and not data["rows"] and data["issues"]
        assert not data["economics"]["allowed"] and "two different connections" in data["error"]
    assert len(pair.opened) == 6  # two schema reads per plan, no driver, validation or join


def test_unbudgeted_chain_does_not_report_only_the_last_step_as_total(client, pair):
    pair.plan.steps.append(pair.plan.steps[1])
    response = client.post(PLANNED, json=pair.payloads[PLANNED], headers=pair.headers)
    data = response.json()
    assert response.status_code == 200 and not data["error"] and data["row_count"] == 2
    assert data["economics"] is None and len(data["plan"]["steps"]) == 3


@pytest.mark.parametrize("route", [DIRECT, PLANNED])
def test_raw_sql_still_gated_before_any_payload(client, pair, route):
    body = dict(pair.payloads[route], transfer_budget={"max_rows": 20})
    if route == DIRECT:
        body["left_sql"] = "DELETE FROM facts"
    else:
        pair.plan.steps[1].sql = "DELETE FROM regions"
    response = client.post(route, json=body, headers=pair.headers)
    assert response.status_code == 200
    assert response.json()["error"] and response.json()["rows"] == []
    assert len(pair.opened) == (2 if route == PLANNED else 0)


@pytest.fixture
def chain(pair, tmp_path, monkeypatch):
    """Reordered three-step plan with a renamed link and fan-out at the last source."""
    with context.using_org(pair.org):
        pair.two_only = workspaces.create_workspace("First two", connection_ids=pair.ids).id
        metastore.add_grant("user:" + EDITOR, "workspace:" + pair.two_only, "catalog_read", source="explicit")
        path = tmp_path / "directory.duckdb"
        with duckdb.connect(str(path)) as db:
            db.execute(f"""CREATE TABLE directory AS SELECT * FROM (VALUES
                ('East', 'First', '{EDITOR}'), ('East', 'Second', '{EDITOR}'),
                ('East', 'Hidden', '{VIEWER}')) t(area, team, reader)""")
        last = registry.add_connection("directory", "duckdb", str(path), workspace_id=pair.space)
    monkeypatch.setitem(row_policy.ROW_POLICIES["analyst"], "directory", "reader = '{user_id}'")
    pair.ids.append(last)
    pair.plan.steps[0].sql = "SELECT amount, region_id, 'unrelated' AS area FROM facts"
    pair.plan.steps.append(FederatedStep(source=2, sql="SELECT area, team FROM directory",
                                         join_key="area", left_key="area_2"))
    pair.payloads[PLANNED]["conn_ids"].append(last)
    pair.payloads[PLANNED]["transfer_budget"] = {"max_rows": 5, "max_keys": 2, "max_batches": 2}
    pair.reads = []
    execute = connection.DuckDBConnection.execute_bounded

    def observe(self, label, sql, *args, **kwargs):
        pair.reads.append((self._connection_id, label))
        return execute(self, label, sql, *args, **kwargs)

    monkeypatch.setattr(connection.DuckDBConnection, "execute_bounded", observe)
    return pair


def _chain_response(client, chain, **limits):
    body = chain.payloads[PLANNED]
    body["transfer_budget"].update(limits)
    response = client.post(PLANNED, headers=chain.headers, json=body)
    assert response.status_code == 200, response.text
    return response.json()


def test_whole_chain_exact_budget_counts_only_crossing_rows(client, chain):
    data = _chain_response(client, chain)
    assert not data["error"] and not data["issues"], data
    assert sorted((r[0], r[-1]) for r in data["rows"]) == [
        ("12", "First"), ("12", "Second"), ("5", "First"), ("5", "Second")]
    assert all(row[data["columns"].index("email")] == "[REDACTED]" for row in data["rows"])
    report = data["economics"]
    assert report["allowed"] and report["blocked_step"] is None
    assert report["estimated_transfer_rows"] == report["transfer_rows"] == 5
    assert report["output_rows"] == 4 and report["consistency"] == "best_effort"
    assert report["keys_sent"] == report["estimated_keys"] == report["batches"] == 2
    assert report["count_probes"] == 5
    assert [report["sources"][cid]["transfer_rows"] for cid in chain.ids] == [2, 1, 2]
    assert all(s["read_at"] and s["as_of"] is None for s in report["sources"].values())
    assert [cid for cid, label in chain.reads[:3] if label == "__remote_join_count__"] == chain.ids
    assert all((org, user, ws) == (chain.org, EDITOR, chain.space) for _, org, user, ws in chain.opened)


@pytest.mark.parametrize("limit", [{"max_rows": 4}, {"max_keys": 1}, {"max_batches": 1}])
def test_last_step_overage_blocks_before_driver_payload(client, chain, limit):
    data = _chain_response(client, chain, **limit)
    report = data["economics"]
    assert not report["allowed"] and report["blocked_step"] == 2
    assert data["issues"] and "transfer budget" in data["error"] and not data["rows"]
    assert report["transfer_rows"] == report["keys_sent"] == report["batches"] == 0
    assert report["estimated_transfer_rows"] == 5
    assert chain.reads == [(cid, "__remote_join_count__") for cid in chain.ids]


@pytest.mark.parametrize("when", ["before_keys", "after_count"])
def test_growth_blocks_at_later_step_without_partial_result(client, chain, monkeypatch, when):
    # Exercise a real change in the projection after plan preflight. The second
    # variant changes it between the final probe and the source-side payload guard.
    last = chain.ids[-1]
    execute = connection.DuckDBConnection.execute_bounded
    probes = 0
    received = []

    def grow(self, label, sql, *args, **kwargs):
        nonlocal probes
        if self._connection_id == last:
            if label == "__remote_join_count__":
                probes += 1
            if (when == "before_keys" and probes == 2 and label == "__remote_join_count__") or (
                    when == "after_count" and label == "__remote_join__"):
                self._conn.execute(f"""CREATE TEMP TABLE directory AS SELECT * FROM main.directory
                    UNION ALL SELECT 'East', 'Third', '{EDITOR}'""")
        result = execute(self, label, sql, *args, **kwargs)
        if self._connection_id == last and label == "__remote_join__":
            received.extend(result.rows)
        return result

    monkeypatch.setattr(connection.DuckDBConnection, "execute_bounded", grow)
    data = _chain_response(client, chain)
    report = data["economics"]
    assert data["error"] and not data["rows"] and data["row_count"] == 0
    assert probes == 2 and report["blocked_step"] == 2 and not report["allowed"]
    assert report["transfer_rows"] == 3 and report["sources"][last]["transfer_rows"] == 0
    if when == "before_keys":
        assert report["keys_sent"] == 1 and (last, "__remote_join__") not in chain.reads
    else:
        assert report["keys_sent"] == 2 and received == [["NULL", "NULL", "NULL", "3"]]


def test_reconciliation_reserves_the_last_legs_requests(client, chain):
    chain.plan.steps[1].sql = "SELECT 'id_' || code AS code, area, email FROM regions"
    denied = _chain_response(client, chain)
    assert denied["economics"]["blocked_step"] == 1 and not denied["rows"]
    assert denied["economics"]["batches"] == 1
    assert (chain.ids[-1], "__remote_join__") not in chain.reads
    data = _chain_response(client, chain, max_batches=3, max_keys=3)
    assert not data["error"] and data["row_count"] == 4
    report = data["economics"]
    assert report["transfer_rows"] == 5 and report["batches"] == report["keys_sent"] == 3
    assert report["sources"][chain.ids[1]]["batches"] == 2


def test_third_step_can_link_to_driver_and_honors_the_final_result_cap(client, chain, monkeypatch):
    chain.plan.steps[2].left_key = "amount"
    chain.plan.steps[2].join_key = "price"
    chain.plan.steps[2].sql = "SELECT CASE team WHEN 'First' THEN 12 ELSE 5 END AS price, team FROM directory"
    monkeypatch.setitem(sandbox._REGISTRY, chain.ids[-1], sandbox.QueryBudget(max_rows=1))
    denied = _chain_response(client, chain)
    assert denied["economics"]["estimated_keys"] == 3 and not denied["economics"]["transfer_rows"]
    data = _chain_response(client, chain, max_keys=3)
    assert not data["error"] and len(data["rows"]) == 1 and data["row_count"] == 2
    assert data["economics"]["keys_sent"] == 3 and data["economics"]["output_rows"] == 2


def test_last_source_must_be_visible_licensed_and_gated(client, chain):
    body = chain.payloads[PLANNED]
    restricted = {**chain.headers, "X-Pramanyx-Workspace": chain.two_only}
    assert client.post(PLANNED, headers=restricted, json=body).status_code == 404
    registry.update_connection_settings(chain.ids[-1], {"tier": "free"})
    assert client.post(PLANNED, headers=chain.headers, json=body).status_code == 402
    assert not chain.calls and not chain.opened
    registry.update_connection_settings(chain.ids[-1], {"tier": "enterprise"})
    chain.plan.steps[-1].sql = "DELETE FROM directory"
    data = _chain_response(client, chain)
    assert "blocked" in data["error"] and not chain.reads


def test_fourth_step_reserves_each_batch_and_uses_actual_movement(client, chain, tmp_path):
    # The directory generates four local rows, yet this source needs only
    # two key values and returns one matching row. The other rows stay remote.
    path = tmp_path / "groups.duckdb"
    with duckdb.connect(str(path)) as db:
        db.execute("CREATE TABLE teams AS SELECT * FROM (VALUES ('First', 7), ('Unused', 8)) t(team, score)")
    with context.using_org(chain.org):
        last = registry.add_connection("groups", "duckdb", str(path), workspace_id=chain.space)
    chain.payloads[PLANNED]["conn_ids"].append(last)
    chain.plan.steps.append(FederatedStep(source=3, sql="SELECT team, score FROM teams",
                                          join_key="team", left_key="team", how="left"))
    denied = _chain_response(client, chain, max_rows=7, max_keys=4, max_batches=2)
    assert denied["economics"]["blocked_step"] == 3 and not denied["rows"]
    assert all(label == "__remote_join_count__" for _, label in chain.reads)
    data = _chain_response(client, chain, max_batches=3)
    assert not data["error"] and data["row_count"] == 4
    assert sum(row[-1] == "7" for row in data["rows"]) == 2
    assert sum(row[-1] is None for row in data["rows"]) == 2
    report = data["economics"]
    assert report["estimated_transfer_rows"] == 7 and report["transfer_rows"] == 6
    assert report["sources"][last]["transfer_rows"] == 1 and report["keys_sent"] == 4


def test_final_projection_with_unavailable_count_blocks_all_reads(client, chain, monkeypatch):
    execute = connection.DuckDBConnection.execute_bounded

    def fail_count(self, label, *args, **kwargs):
        if self._connection_id == chain.ids[-1] and label == "__remote_join_count__":
            raise RuntimeError("private connector detail")
        return execute(self, label, *args, **kwargs)

    monkeypatch.setattr(connection.DuckDBConnection, "execute_bounded", fail_count)
    data = _chain_response(client, chain)
    report = data["economics"]
    assert report["blocked_step"] == 2 and report["estimated_transfer_rows"] is None
    assert not data["rows"] and "private connector detail" not in str(data)
    assert all(label == "__remote_join_count__" for _, label in chain.reads)


GUIDED = "/query/combine"


@pytest.fixture
def guided_pair(pair, monkeypatch):
    monkeypatch.setattr("pramanyx.orgsettings.allows.allows", lambda key: key == "copy_rows_across_sources")
    pair.payloads[GUIDED] = dict(
        facts=dict(connection_id=pair.ids[0], table="facts", key="region_id", field="amount"),
        lookup=dict(connection_id=pair.ids[1], table="regions", key="code", field="area"),
        stage="sum", max_rows=3,
    )
    return pair


@pytest.mark.parametrize("route", [DIRECT, PLANNED, GUIDED])
def test_workspace_reader_revocation_precedes_probes(client, guided_pair, route):
    p = guided_pair
    body = p.payloads[route]
    if route != GUIDED:
        body["transfer_budget"] = {"max_rows": 3}
    assert metastore.revoke_grant("user:" + EDITOR, "workspace:" + p.space, "catalog_read", org_id=p.org)
    assert client.post(route, headers=p.headers, json=body).status_code == 403
    assert not p.opened and not p.calls


def test_guided_checks_both_selected_licenses_and_role_before_estimates(client, guided_pair):
    p = guided_pair
    for stage in ("estimate", "check", "sum"):
        body = dict(p.payloads[GUIDED], stage=stage)
        assert client.post(GUIDED, json=body).status_code == 401
        assert client.post(GUIDED, headers={**p.headers, "X-Pramanyx-User": VIEWER}, json=body).status_code == 403
        limited = {**p.headers, "X-Pramanyx-Workspace": p.restricted}
        assert client.post(GUIDED, headers=limited, json=body).status_code == 404
        for i, cid in enumerate(p.ids):
            registry.update_connection_settings(cid, {"tier": "free"})
            denied = client.post(GUIDED, params={"connection_id": p.ids[1 - i]}, headers=p.headers, json=body)
            assert denied.status_code == 402 and denied.json()["detail"]["capability"] == "federation"
            registry.update_connection_settings(cid, {"tier": "enterprise"})
    assert not p.opened


def test_guided_estimate_and_actual_transfers_are_separate_and_scoped(client, guided_pair):
    p = guided_pair
    for stage, cap, transferred in (("estimate", 3, 0), ("sum", 2, 0), ("check", 3, 3), ("sum", 3, 3)):
        reply = client.post(GUIDED, headers=p.headers, json=dict(p.payloads[GUIDED], stage=stage, max_rows=cap))
        assert reply.status_code == 200, reply.text
        data = reply.json()
        assert data["allowed"] == (cap == 3) and "no-store" in reply.headers["cache-control"]
        assert data["transfer_rows"] == data["estimated_transfer_rows"] == 3
        assert data["rows"] == [2, 1] and data["actual_transfer_rows"] == transferred
        assert data["count_probes"] == 2 and data["budget"]["max_rows"] == cap
        assert data["consistency"] == "best_effort" and data["common_cutoff"] is None
        assert data["groups"] == ([["East", "17"]] if stage == "sum" and transferred else [])
        assert "Hidden" not in reply.text and "secret@example.invalid" not in reply.text
        if transferred:
            assert [s["connection_id"] for s in data["sources"]] == p.ids
            assert [s["transfer_rows"] for s in data["sources"]] == [2, 1]
            assert all(s["read_at"] and s["freshness"] == "unknown" for s in data["sources"])
        else:
            assert data["sources"] == []
    for extra in ({"applied_cutoff": "2030-01-01"}, {"right_rows": 0}, {"max_rows": True}):
        assert client.post(GUIDED, headers=p.headers, json={**p.payloads[GUIDED], **extra}).status_code == 422


def test_budgeted_same_connection_refused_before_probes_or_planning(client, guided_pair):
    p = guided_pair
    same = p.ids[0]
    direct = dict(p.payloads[DIRECT], right_conn_id=same, right_table="facts", right_key="region_id",
                  right_cols=["amount"])
    for route, body in ((DIRECT, direct), (PLANNED, dict(p.payloads[PLANNED], conn_ids=[same, same]))):
        result = client.post(route, headers=p.headers, json=dict(body, transfer_budget={"max_rows": 10}))
        assert result.status_code == 200
        data = result.json()
        assert not data["rows"] and data["error"] and not data["economics"]["allowed"]
        assert data["economics"]["transfer_rows"] == data["economics"]["count_probes"] == 0
    guided = p.payloads[GUIDED]
    guided["lookup"]["connection_id"] = same
    assert client.post(GUIDED, headers=p.headers, json=guided).status_code == 422
    assert not p.opened and not p.calls


def test_repeated_lookup_and_omitted_source_cannot_share_a_reservation(client, chain):
    # Three valid steps, but the third reuses source 0 and omits source 2.
    chain.plan.steps[2] = chain.plan.steps[1].model_copy()
    data = _chain_response(client, chain, max_rows=50, max_keys=50, max_batches=50)
    assert data["issues"] and not data["rows"] and not chain.reads
    assert not data["economics"]["allowed"] and data["economics"]["transfer_rows"] == 0


def test_guided_revocation_after_estimates_blocks_projection(client, guided_pair, monkeypatch):
    from pramanyx.agent import combine as guided

    p = guided_pair
    original = guided._read
    calls = []

    def revoke(cid, sql, limit):
        calls.append(sql)
        result = original(cid, sql, limit)
        if len(calls) == 2:
            assert metastore.revoke_grant("user:" + EDITOR, "workspace:" + p.space, "catalog_read", org_id=p.org)
        return result

    monkeypatch.setattr(guided, "_read", revoke)
    response = client.post(GUIDED, headers=p.headers, json=p.payloads[GUIDED])
    assert response.status_code == 404
    assert len(calls) == 2 and all(sql.startswith("SELECT count(*)") for sql in calls)


@pytest.mark.parametrize("route", [DIRECT, PLANNED])
def test_budgeted_revocation_after_preflight_blocks_driver(client, pair, route, monkeypatch):
    calls = []
    original = connection.DuckDBConnection.execute_bounded

    def revoke(self, label, *args, **kwargs):
        calls.append(label)
        result = original(self, label, *args, **kwargs)
        if len(calls) == 2:
            assert metastore.revoke_grant("user:" + EDITOR, "workspace:" + pair.space, "catalog_read", org_id=pair.org)
        return result

    monkeypatch.setattr(connection.DuckDBConnection, "execute_bounded", revoke)
    body = dict(pair.payloads[route], transfer_budget={"max_rows": 3})
    response = client.post(route, headers=pair.headers, json=body)
    assert response.status_code == 404
    assert calls == ["__remote_join_count__"] * 2


def test_chain_revocation_after_preflight_blocks_driver(client, chain, monkeypatch):
    original = connection.DuckDBConnection.execute_bounded

    def revoke(self, label, *args, **kwargs):
        result = original(self, label, *args, **kwargs)
        if len(chain.reads) == 3:
            assert metastore.revoke_grant("user:" + EDITOR, "workspace:" + chain.space, "catalog_read", org_id=chain.org)
        return result

    monkeypatch.setattr(connection.DuckDBConnection, "execute_bounded", revoke)
    response = client.post(PLANNED, headers=chain.headers, json=chain.payloads[PLANNED])
    assert response.status_code == 404
    assert chain.reads == [(cid, "__remote_join_count__") for cid in chain.ids]


def test_checked_selection_is_conditional_and_cannot_replace_access(client, guided_pair):
    p = guided_pair
    body = p.payloads[GUIDED]
    reply = client.post(GUIDED, headers=p.headers, json=dict(body, stage="check"))
    assert reply.status_code == 200
    tag = reply.json()["checked_version"]
    assert tag.startswith('"') and tag.endswith('"') and len(tag) == 66
    headers = {**p.headers, "If-Match": tag}
    assert client.post(GUIDED, headers=headers, json=body).json()["groups"] == [["East", "17"]]
    for stale in ('"old"', "", "*"):
        held = client.post(GUIDED, headers={**headers, "If-Match": stale}, json=body)
        assert held.status_code == 412 and "groups" not in held.json()
    limited = {**headers, "X-Pramanyx-Workspace": p.restricted}
    assert client.post(GUIDED, headers=limited, json=body).status_code == 404
    assert client.post(GUIDED, headers={**headers, "X-Pramanyx-User": VIEWER}, json=body).status_code == 403
