"""Warehouse receipts through the registered HTTP-path adapter. No warehouse or account."""
from __future__ import annotations

import json
from uuid import UUID

import pytest

from pramanyx.connectors.declarations import ENGINES
from pramanyx.connectors.registry import REGISTRY
from pramanyx.kernel.ledger import Ledger
from pramanyx.trust.receipt import build_public_receipt, verify
from pramanyx.trust.warehouse_receipt import warehouse_payload

_ENGINE, = (engine for engine in ENGINES if any(field.key == "http_path" for field in engine.fields))
_ADAPTER = REGISTRY.get_class(_ENGINE.type)
_FIRST = "01ef0000-0000-1000-8000-000000000001"
_SECOND = "01ef0000-0000-1000-8000-000000000002"
_SQL = "SELECT 17 AS total"
_CONN = "synthetic-warehouse"


class _Cursor:
    description = [("total", "INT")]

    def __init__(self, value, *, fail=False):
        self.value, self.fail = value, fail
        self.executions = []
        self.closed = False
        self.id_reads = 0

    def execute(self, sql):
        self.executions.append(sql)
        if self.fail:
            raise ValueError("synthetic failure")

    def fetchmany(self, limit):
        return [(17,)]

    @property
    def query_id(self):
        self.id_reads += 1
        if isinstance(self.value, Exception):
            raise self.value
        return None if self.closed else self.value

    def close(self):
        self.closed = True


def _adapter(*cursors, conn_id=_CONN):
    from types import SimpleNamespace
    db = _ADAPTER.__new__(_ADAPTER)
    db._connection_id = conn_id
    db._schema_name = "default"
    db._conn = SimpleNamespace(cursor=iter(cursors).__next__, close=lambda: None)
    return db


def _write(result):
    payload = {"sql": _SQL, **warehouse_payload(result, _CONN)}
    return Ledger.default().artifact_write("builder", "builder:synthetic:total", payload,
                                           conn_id=_CONN, lineage=[("source_sql", "sql", _SQL)])


def test_builder_receipts_keep_each_execution_id_and_omit_it_on_cache_hits(client, monkeypatch, request):
    from pramanyx.db.registry import add_connection, delete_connection

    conn_id = add_connection("Synthetic SQL", _ENGINE.type, "")
    request.addfinalizer(lambda: delete_connection(conn_id))
    cursors = [_Cursor(_FIRST), _Cursor(_SECOND)]
    connections = [_adapter(cur, conn_id=conn_id) for cur in cursors]
    monkeypatch.setattr("pramanyx.db.connection.open_connection_for", lambda cid: connections.pop(0))

    receipts = {}
    for fmt, query_id in (("legacy", _FIRST), ("typed", _SECOND), ("typed", None)):
        response = client.post("/query/run", json={
            "conn_id": conn_id, "sql": _SQL, "format": fmt, "use_cache": True,
        })
        assert response.status_code == 200, response.text
        body = response.json()
        assert not body.get("error") and body["receipt_id"]
        assert body["cached"] is (query_id is None)
        assert body["rows"] == ([[17]] if fmt == "typed" else [["17"]])
        assert _FIRST not in response.text and _SECOND not in response.text
        receipts[body["receipt_id"]] = query_id

    # Resolve all versions after the cache hit to catch a lookup of the latest run.
    assert len(receipts) == 3
    assert all(cur.closed and len(cur.executions) == 1 for cur in cursors)
    for rid, query_id in receipts.items():
        response = client.get(f"/receipt/{rid}")
        assert response.status_code == 200, response.text
        receipt = response.json()
        assert verify(receipt) and receipt["executed_sql"][0]["sql"] == _SQL
        if query_id is None:
            assert "warehouse_execution" not in receipt
        else:
            assert "no-store" in response.headers["cache-control"]
            evidence = receipt["warehouse_execution"]
            assert evidence["statement_id"] == query_id and evidence["dialect"] == _ENGINE.dialect
            assert evidence["identity_status"] == "unverified" and evidence["charged_usage"]["status"] == "unknown"


def test_private_statement_requires_access_to_the_exact_history_row(client, monkeypatch, request):
    from pramanyx.db.registry import add_connection, delete_connection

    conn_id = add_connection("Synthetic SQL", _ENGINE.type, "")
    request.addfinalizer(lambda: delete_connection(conn_id))
    cur = _Cursor(_FIRST)
    monkeypatch.setattr("pramanyx.db.connection.open_connection_for", lambda cid: _adapter(cur, conn_id=cid))
    run = client.post("/query/run", json={"conn_id": conn_id, "sql": _SQL}).json()
    path = "/receipt/" + run["receipt_id"]
    permitted = client.get(path)
    assert run["run_id"] and permitted.json()["warehouse_execution"]["statement_id"] == _FIRST
    assert run["run_id"] not in permitted.text
    history = f"/query/history/{conn_id}"
    detail = client.get(history, params={"run_id": run["run_id"]})
    assert detail.status_code == 200 and "no-store" in detail.headers["cache-control"]
    assert detail.json()["items"][0]["profile"] == {
        "engine": _ENGINE.label, "nodes": [], "native_id": _FIRST,
    }
    found = client.post(history, json={"search": _FIRST})
    assert [r["id"] for r in found.json()["items"]] == [run["run_id"]]
    assert _FIRST not in found.text
    assert not client.post(history, json={"search": _FIRST[:-2]}).json()["items"]
    assert len(cur.executions) == 1 and cur.id_reads == 1
    assert _FIRST not in client.get(path + "/trace").text
    assert _FIRST not in client.get(path + "/sources").text

    def withheld():
        response = client.get(path)
        assert response.status_code == 200 and verify(response.json())
        assert "no-store" in response.headers["cache-control"]
        assert "warehouse_execution" not in response.json()
        assert _FIRST not in response.text and run["run_id"] not in response.text

    for attr, replacement in (
        ("pramanyx.routers.profiles.allowed_tools", lambda *args: set()),
        ("pramanyx.rbac.resolver.has_permission", lambda *args: False),
        ("pramanyx.org.context.current_actor", lambda: "other@example.invalid"),
        ("pramanyx.workspace.store.workspace_connection_ids", lambda workspace: set()),
        ("pramanyx.db.connection.result_replay_allowed", lambda *args: False),
    ):
        with monkeypatch.context() as denied:
            denied.setattr(attr, replacement)
            withheld()
            assert client.get(history, params={"run_id": run["run_id"]}).status_code in (403, 404), attr
            result = client.post(history, json={"search": _FIRST})
            assert result.status_code == 403 or not result.json()["items"]
    assert _FIRST in client.get(path).text
    assert len(cur.executions) == 1

    # A legacy receipt without an exact audit link cannot inherit this reader's run.
    payload = Ledger.default().artifact_by_id(run["receipt_id"])["payload"]
    payload["warehouse_statement"].pop("history_id")
    legacy = Ledger.default().artifact_write("builder", "builder:synthetic:legacy", payload, conn_id=conn_id)
    response = client.get("/receipt/" + legacy)
    assert verify(response.json()) and _FIRST not in response.text


def test_live_result_only_survives_cursor_close_and_versions_by_execution(client, monkeypatch):
    first, second = _Cursor(_FIRST), _Cursor(_SECOND)
    db = _adapter(first, second)
    a, typed = db.execute_typed("query_builder", _SQL, max_rows=4)
    b = db.execute("query_builder", _SQL)
    db.close()
    assert not a.error and not b.error
    assert a.rows == b.rows == [["17"]] and typed["rows"] == [[17]]
    assert first.closed and second.closed and first.id_reads == second.id_reads == 1
    assert len(first.executions) == len(second.executions) == 1
    assert _FIRST not in a.model_dump_json() and _FIRST not in json.dumps(typed)
    assert warehouse_payload(a, "other-connection") == {}
    assert warehouse_payload(type(a).model_validate_json(a.model_dump_json()), _CONN) == {}
    # Write out of order, using the same natural key and the same SQL.
    later_id, earlier_id = _write(b), _write(a)
    assert later_id != earlier_id
    for rid, query_id in ((earlier_id, _FIRST), (later_id, _SECOND)):
        receipt = build_public_receipt(Ledger.default().receipt_by_id(rid))
        assert verify(receipt)
        assert receipt["warehouse_execution"] == {
            "dialect": _ENGINE.dialect,
            "statement_id": query_id, "statement_id_source": "cursor.query_id",
            "statement_id_status": "driver_reported",
            "effective_principal": None, "identity_status": "unverified",
            "charged_usage": {"status": "unknown", "amount": None, "currency": None, "source": None},
        }
        receipt["warehouse_execution"]["statement_id"] = None
        assert not verify(receipt)
    monkeypatch.setattr("pramanyx.security.authz.org_visible_conn_ids", lambda: {"elsewhere"})
    assert client.get(f"/receipt/{earlier_id}").status_code == 404


@pytest.mark.parametrize("value", [None, "", 123, str(UUID(int=0)), _FIRST + "|private",
                                   {"query_id": _FIRST}, RuntimeError("private")])
def test_unsupported_id_is_unknown_and_never_falls_back_to_the_audit_or_prior_run(value, caplog):
    cur = _Cursor(value)
    db = _adapter(_Cursor(_FIRST), cur)
    db.execute("query_builder", _SQL)
    result = db.execute("query_builder", _SQL)
    assert not result.error and cur.closed
    result._history_id = _SECOND
    raw = Ledger.default().receipt_by_id(_write(result))
    assert "private" not in json.dumps(raw) and "private" not in caplog.text
    evidence = build_public_receipt(raw)["warehouse_execution"]
    assert evidence["statement_id"] is evidence["statement_id_source"] is None
    assert evidence["statement_id_status"] == "unknown"


def test_blocked_failed_and_internal_reads_leave_no_evidence():
    failed, internal, success = _Cursor(_FIRST, fail=True), _Cursor(_FIRST), _Cursor(_SECOND)
    db = _adapter(failed, internal, success)
    blocked = db.execute("query_builder", "DELETE FROM synthetic_table")
    assert blocked.error and not failed.executions and warehouse_payload(blocked, _CONN) == {}
    result = db.execute("query_builder", _SQL)
    assert result.error and failed.closed and warehouse_payload(result, _CONN) == {}
    probe = db.execute_bounded("__query_history__", _SQL, 1, internal=True)
    assert not probe.error and internal.closed and internal.id_reads == 0
    assert warehouse_payload(probe, _CONN) == {}
    assert warehouse_payload(db.execute("query_builder", _SQL), _CONN)["warehouse_statement"]["query_id"] == _SECOND


def test_projection_excludes_unrelated_or_ambiguous_evidence_and_separates_cost():
    raw = Ledger.default().receipt_by_id(_write(_adapter(_Cursor(_FIRST)).execute("query_builder", _SQL)))
    stored = raw["artifact"]["payload"]["warehouse_statement"]
    stored.update(effective_principal="private", executed_by="private", charged_usage={"source": "private"})
    raw["cost"] = {"input_tokens": 30}
    public = build_public_receipt(raw)
    assert "private" not in json.dumps(public) and public["cost"] == raw["cost"]
    assert public["warehouse_execution"]["charged_usage"]["status"] == "unknown"
    assert public["warehouse_execution"]["effective_principal"] is None
    stored["connection_id"] = "other"
    assert "warehouse_execution" not in build_public_receipt(raw)
    stored["connection_id"] = _CONN
    raw["lineage"].append({"relation": "source_sql", "detail": "SELECT 1"})
    assert "warehouse_execution" not in build_public_receipt(raw)
    assert "warehouse_execution" not in build_public_receipt(Ledger.default().receipt_by_id(_write(None)))


def test_nested_execution_cannot_overwrite_the_outer_statement():
    outer, inner = _Cursor(_FIRST), _Cursor(_SECOND)
    db = _adapter(outer, inner)
    nested = []

    def fetchmany(limit):
        nested.append(db.execute("query_builder", _SQL))
        return [(17,)]

    outer.fetchmany = fetchmany
    result = db.execute("query_builder", _SQL)
    assert warehouse_payload(result, _CONN)["warehouse_statement"]["query_id"] == _FIRST
    assert warehouse_payload(nested[0], _CONN)["warehouse_statement"]["query_id"] == _SECOND


@pytest.mark.parametrize("backend", ["thrift", "statement_api"])
def test_installed_driver_cursor_exposes_only_command_guid_before_close(monkeypatch, backend):
    """Use the optional driver's real property and close implementation offline."""
    sql = pytest.importorskip(_ENGINE.drivers[0])
    driver = pytest.importorskip(_ENGINE.drivers[0] + ".client")
    types = pytest.importorskip(_ENGINE.drivers[0] + ".backend.types")
    cur = driver.Cursor.__new__(driver.Cursor)
    cur.active_result_set = None
    if backend == "thrift":
        cur.active_command_id = types.CommandId(types.BackendType.THRIFT, UUID(_FIRST).bytes, secret=UUID(_SECOND).bytes)
    else:
        cur.active_command_id = types.CommandId.from_sea_statement_id(_FIRST)
    cur.execute = lambda sql: None
    assert cur.query_id == _FIRST
    monkeypatch.setattr(sql, "connect", lambda **kwargs: _adapter(cur)._conn)
    db = _ADAPTER(connection_id=_CONN)
    result = db.execute("query_builder", _SQL)
    assert not result.error and cur.query_id is None
    stored = warehouse_payload(result, _CONN)
    assert stored["warehouse_statement"]["query_id"] == _FIRST and _SECOND not in json.dumps(stored)


@pytest.mark.parametrize(("engine", "identifier"), [
    ("trino", "20261227_115501_00001_z4abc"),
    ("snowflake", _FIRST),
    ("athena", _SECOND),
])
@pytest.mark.parametrize("valid", [True, False])
def test_driver_id_without_physical_plan(monkeypatch, engine, identifier, valid):
    """Capture the statement before close, without another warehouse call."""
    from types import SimpleNamespace

    seen = []

    def record(cid, hypothesis, sql, result, elapsed, *, profile):
        seen.append(profile)
        return result

    monkeypatch.setattr("pramanyx.db.connection.security_post", record)
    value = identifier if valid else "redact me / " + identifier
    cursor = _Cursor(value)
    if engine == "snowflake":
        cursor.sfqid = value
    cls = REGISTRY.get_class(engine)
    db = cls.__new__(cls)
    db._connection_id = _CONN
    db._conn = SimpleNamespace(cursor=lambda: cursor)
    result = db.execute("builder", _SQL)
    assert result.rows == [["17"]] and len(cursor.executions) == 1
    profile, = seen
    if valid:
        assert json.loads(profile) == {"engine": engine.title(), "native_id": identifier, "nodes": []}
    else:
        assert profile is None
