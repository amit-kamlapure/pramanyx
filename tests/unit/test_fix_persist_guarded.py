"""Activity repairs with synthetic DuckDB/DuckLake data and scripted model completions."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import duckdb
import pytest

from pramanyx.canvas import store as canvases
from pramanyx.canvas.models import CanvasScope, CanvasShare
from pramanyx.db import connection, registry, snapshot
from pramanyx.db.connection import result_cache_tenancy
from pramanyx.db.doors import held
from pramanyx.explorer import episodes, fix_persist as fixes, store
from pramanyx.explorer.dossier import receipt_key, row_digest
from pramanyx.kernel.ledger import Ledger
from pramanyx.org.context import using_org
from pramanyx.sql import executor, writer
from pramanyx.workspace import store as workspaces
from pramanyx.workspace.context import workspace_scope

QUESTION = "What is revenue?"
THINK = "[retry 1] Domain Sales | angle=total | " + QUESTION
DRAFT = "SELECT SUM(sale_price) AS total FROM orders"
BROKEN = "SELECT SUM(bad_price) AS total FROM orders"


@pytest.fixture
def case(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "REGISTRY_DB", tmp_path / "registry.db")
    monkeypatch.setattr(workspaces, "_DB_PATH", tmp_path / "workspaces.db")
    monkeypatch.setattr(canvases, "_DB_PATH", tmp_path / "canvas.db")
    monkeypatch.setattr(store, "_DATA_DIR", tmp_path)
    monkeypatch.setattr(episodes, "_DATA_DIR", tmp_path)
    monkeypatch.setenv("PRAMANYX_SYSTEM_DB", str(tmp_path / "ledger.db"))
    monkeypatch.setenv("PRAMANYX_LOCAL_USER", "reader@example.invalid")
    monkeypatch.delenv("PRAMANYX_REQUIRE_IDENTITY", raising=False)
    path = str(tmp_path / "orders.duckdb")
    with duckdb.connect(path) as db:
        db.execute("CREATE TABLE orders AS SELECT * FROM (VALUES (3000, 'Paid'), (6000, 'Cancelled')) t(sale_price, status)")
        db.execute("CREATE TABLE private_items AS SELECT 999 AS sale_price")
    cid = registry.add_connection("Private orders", "duckdb", path)
    state = SimpleNamespace(cid=cid, proposal=DRAFT, text="Sales totaled $9000.", token="west",
                            prompt=[], interpretation=[], closes=[], executions=[], folder=tmp_path)

    def complete(*, response_model, user, **kwargs):
        if response_model is fixes._Interp:
            state.interpretation.append(user)
            return response_model(finding=state.text, novelty=4)
        state.prompt.append(user)
        return response_model(corrected_sql=state.proposal, explanation="Use the sale price.")

    def open_db(_cid, schema_name=None):
        assert _cid == cid
        db = connection.DuckDBConnection(path, connection_id=cid, schema_name=schema_name)
        db.close = Mock(wraps=db.close)
        state.closes.append(db.close)
        return db

    guarded = executor.execute_guarded

    def run(db, sql, **kwargs):
        state.executions.append((sql, kwargs, held()))
        return guarded(db, sql, **kwargs)

    for mod in (writer, fixes):
        monkeypatch.setattr(mod, "get_provider", lambda *_: SimpleNamespace(complete=complete))
    monkeypatch.setattr(connection, "open_connection_for", open_db)
    monkeypatch.setattr(connection, "open_connection_for_with_schema", open_db)
    monkeypatch.setattr(connection, "result_cache_tenancy", lambda: state.token)
    monkeypatch.setattr("pramanyx.semantic.metrics.list_metrics", lambda *a, **kw: [])
    monkeypatch.setattr(executor, "execute_guarded", run)
    yield state
    for close in state.closes:
        close.assert_called_once_with()
    assert held() is None


def repair(case, **changes):
    args = dict(original_sql=BROKEN, error="Unknown field", think=THINK)
    return fixes.persist_fixed_finding(case.cid, **{**args, **changes})


def receipt(case, result):
    assert result["ok"] and result["stored"], result
    key = receipt_key(case.cid, result["insight"]["id"])
    [artifact] = Ledger.default().artifact_versions(key)
    assert artifact["kind"] == "finding" and artifact["id"] == result["receipt_id"]
    return Ledger.default().receipt(key)


def test_guarded_metric_supplies_the_only_sql_in_preview_episode_finding_and_receipt(case, monkeypatch):
    from pramanyx.routers.exploration import get_finding_receipt

    metric = SimpleNamespace(name="revenue", label="Revenue", status="approved", tables=["orders"], filters=[],
                             sql="SELECT SUM(sale_price) AS revenue FROM orders WHERE status <> 'Cancelled'")
    monkeypatch.setattr("pramanyx.semantic.metrics.list_metrics", lambda *a, **kw: [metric])
    case.text = "Revenue was $3000."
    result = repair(case)
    raw = receipt(case, result)
    [(proposal, kwargs, hold)] = case.executions
    assert proposal == DRAFT and hold is None
    assert set(kwargs) == {"query_id", "schema", "metric_rules"}
    assert kwargs["query_id"] == "__fix_save__" and "sale_price" in kwargs["schema"]
    assert kwargs["metric_rules"][0]["metric"] == "revenue"
    actual = result["corrected_sql"]
    assert "Cancelled" in actual and result["rows"] == [["3000"]]
    [episode] = (case.folder / f"episodes_{case.cid}.jsonl").read_text().splitlines()
    [item] = store.load(case.cid)[store.FINDINGS]
    assert actual == json.loads(episode)["sql"] == item["sql"]
    assert len(case.interpretation) == 1 and actual in case.interpretation[0]
    assert "dossier" not in item and item["signature"]["tables"] == ["orders"]
    assert not item["unverified"] and item["measures"], item
    payload = raw["artifact"]["payload"]
    proof = payload["dossier"]
    assert proof["question"] == QUESTION and proof["sql"] == payload["sql"] == actual
    assert proof["row_digest"] == row_digest(result["rows"]) and proof["data_version"].startswith("fp:")
    assert proof["policy_scope"] == item["policy_scope"] == payload["policy_scope"] == "west"
    assert proof["grounding"] == {"checked": 1, "grounded": True, "ungrounded": []}
    edges = {(e["relation"], e["ref"]): e["detail"] for e in raw["lineage"]}
    assert edges["source_sql", "sql"] == actual and ("input", "table:orders") in edges
    assert ("derivation", "dossier") in edges and ("validated_by", "guard:numeric_grounding") in edges
    assert any("sale_price" in col for col in payload["columns"])
    assert get_finding_receipt(case.cid, item["id"])["artifact"]["id"] == result["receipt_id"]
    case.token = "east"
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as blocked:
        get_finding_receipt(case.cid, item["id"])
    assert blocked.value.status_code == 403


@pytest.mark.parametrize("text", ["Revenue was $9999.", "Business is good.", "Sales totaled $90."])
def test_no_unearned_grounding(case, text):
    case.text = text
    raw = receipt(case, repair(case))
    payload = raw["artifact"]["payload"]
    assert payload["unverified"] and payload["novelty"] == 1 and payload["verification_note"]
    assert not payload["dossier"]["grounding"]["grounded"]
    assert all(e["relation"] != "validated_by" for e in raw["lineage"])


def test_row_filter_applies_to_answer_and_receipt(case, monkeypatch):
    monkeypatch.setattr(connection, "result_cache_tenancy", result_cache_tenancy)
    monkeypatch.setattr(connection, "_row_policy_principal", lambda: ("default", "reader", ["analyst"]))
    monkeypatch.setattr("pramanyx.rbac.row_policy.resolve_row_filters",
                        lambda *_: {"orders": "status = 'Paid'"})
    case.text = "Sales totaled $3000."
    result = repair(case)
    payload = receipt(case, result)["artifact"]["payload"]
    assert result["rows"] == [["3000"]] and "Paid" in result["corrected_sql"]
    assert result["corrected_sql"] == payload["sql"] == payload["dossier"]["sql"]
    assert payload["policy_scope"] == payload["dossier"]["policy_scope"] == result_cache_tenancy()
    assert payload["policy_scope"].startswith("rp:")
    assert "9000" not in case.interpretation[0]


def test_executor_caveat_prevents_validation_even_when_the_number_matches(case, monkeypatch):
    run = executor.execute_guarded

    def caution(*args, **kwargs):
        result = run(*args, **kwargs)
        result.caveats = ["A guard could not run."]
        return result

    monkeypatch.setattr(executor, "execute_guarded", caution)
    raw = receipt(case, repair(case))
    payload = raw["artifact"]["payload"]
    assert payload["unverified"] and "A guard could not run." in payload["verification_note"]
    assert payload["dossier"]["grounding"]["checked"] == 1
    assert all(e["relation"] != "validated_by" for e in raw["lineage"])


@pytest.mark.parametrize("stage", ["repair", "read", "interpret"])
def test_changed_scope_discards_even_preview_and_activity(case, monkeypatch, stage):
    target, name = {"repair": (writer.SqlWriter, "fix"), "read": (executor, "execute_guarded"),
                    "interpret": (fixes, "_interpret")}[stage]
    fn = getattr(target, name)

    def change(*args, **kwargs):
        value = fn(*args, **kwargs)
        case.token = "east"
        return value

    monkeypatch.setattr(target, name, change)
    write = Mock(side_effect=AssertionError("no receipt"))
    monkeypatch.setattr(Ledger, "artifact_write", write)
    result = repair(case)
    assert not result["ok"] and not result["stored"] and "rows" not in result and "insight" not in result
    assert bool(case.executions) == (stage != "repair")
    assert bool(case.interpretation) == (stage == "interpret")
    assert not store.load(case.cid)[store.FINDINGS] and not list(case.folder.glob("episodes_*"))
    write.assert_not_called()


@pytest.mark.parametrize("stage", ["bad_fix", "guard_error", "refused", "empty", "profile", "interpreter"])
def test_non_findings_do_not_create_receipts(case, monkeypatch, stage):
    def fail(*args, **kwargs):
        raise RuntimeError("sensitive details")

    if stage == "bad_fix":
        case.proposal = "SELECT missing FROM orders"
    if stage == "guard_error":
        monkeypatch.setattr(executor, "execute_guarded", fail)
    if stage == "refused":
        monkeypatch.setattr(executor, "execute_guarded", lambda *a, **k: SimpleNamespace(
            sql="SELECT 1", error="[OBJECT POLICY] refused", rows=[["sensitive details"]]))
    if stage == "empty":
        case.proposal = DRAFT + " WHERE FALSE"
    if stage == "interpreter":
        monkeypatch.setattr(fixes, "_interpret", fail)
    write = Mock()
    monkeypatch.setattr(Ledger, "artifact_write", write)
    result = repair(case, phase="structure", think="profile") if stage == "profile" else repair(case)
    assert len(case.closes) == 1
    assert not result["stored"] and "sensitive details" not in str(result)
    assert result["ok"] == (stage in ("empty", "profile", "interpreter"))
    assert not case.interpretation
    assert not store.load(case.cid)[store.FINDINGS]
    write.assert_not_called()


def test_unknown_foreign_outside_workspace_and_noneditable_targets_fail_before_open(case):
    with using_org("foreign"):
        assert not repair(case)["ok"]
    with workspace_scope(workspaces.create_workspace("Empty").id):
        assert not repair(case)["ok"]
    assert not repair(case, canvas_id="missing")["ok"]
    wrong = canvases.create_canvas("Mismatch", [CanvasScope(connection_id="other")])
    assert not repair(case, canvas_id=wrong.id)["ok"]
    private = canvases.create_canvas("Private", [CanvasScope(connection_id=case.cid)], created_by="user:owner")
    canvases.set_sharing(private.id, "chosen", [CanvasShare(kind="person", id="reader@example.invalid", level="view")])
    assert not repair(case, canvas_id=private.id)["ok"]
    assert not case.closes and not case.prompt and not case.executions


def test_signed_canvas_access_uses_authenticated_identity(case, monkeypatch):
    from pramanyx.org.context import reset_user_id, set_user_id

    canvas = canvases.create_canvas("Private", [CanvasScope(connection_id=case.cid)], created_by="user:owner")
    canvases.set_sharing(canvas.id, "chosen", [])
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    assert not repair(case, canvas_id=canvas.id)["ok"]
    for uid in ("visitor", "owner"):
        token = set_user_id(uid)
        try:
            result = repair(case, canvas_id=canvas.id)
            assert result["stored"] == (uid == "owner"), result
        finally:
            reset_user_id(token)
    assert len(case.closes) == len(case.executions) == 1


def test_canvas_edit_revoked_during_interpretation(case, monkeypatch):
    canvas = canvases.create_canvas("Owned", [CanvasScope(connection_id=case.cid)], created_by="user:owner")
    canvases.set_sharing(canvas.id, "chosen", [CanvasShare(kind="person", id="reader@example.invalid", level="edit")])
    interpret = fixes._interpret

    def revoke(*args, **kwargs):
        value = interpret(*args, **kwargs)
        canvases.set_sharing(canvas.id, "chosen", [])
        return value

    monkeypatch.setattr(fixes, "_interpret", revoke)
    write = Mock()
    monkeypatch.setattr(Ledger, "artifact_write", write)
    result = repair(case, canvas_id=canvas.id)
    assert case.interpretation and not result["ok"] and "rows" not in result
    assert not store.load_canvas(canvas.id)[store.FINDINGS] and not list(case.folder.glob("episodes_*"))
    write.assert_not_called()


def test_schema_pinned_canvas_checks_proposals_before_dry_run_and_scopes_metrics(case, monkeypatch):
    from pramanyx.semantic import enforcement

    canvas = canvases.create_canvas("Main", [CanvasScope(connection_id=case.cid, schema_name="main", tables=["orders"])])
    dry = Mock(return_value=(True, ""))
    rules = Mock(wraps=enforcement.rules_for_statement)
    monkeypatch.setattr(connection.DuckDBConnection, "dry_run", dry)
    monkeypatch.setattr(enforcement, "rules_for_statement", rules)
    case.proposal = DRAFT.replace("orders", "sibling.orders")
    assert not repair(case, canvas_id=canvas.id)["ok"]
    dry.assert_not_called()
    rules.assert_not_called()
    assert not case.executions
    case.proposal = DRAFT
    assert receipt(case, repair(case, canvas_id=canvas.id))["artifact"]["payload"]["schema_name"] == "main"
    rules.assert_called_once_with(case.cid, QUESTION, dialect="duckdb", schema_name="main")


@pytest.mark.parametrize("failure", ["ledger", "state"])
def test_incomplete_persistence_never_reports_stored_or_retries_writes(case, monkeypatch, failure):
    write = Mock(wraps=Ledger.default().artifact_write)
    save = Mock(wraps=store.save)
    if failure == "ledger":
        write.side_effect = RuntimeError("private ledger error")
    else:
        save.return_value = None  # store.save tolerates failures
    monkeypatch.setattr(Ledger, "artifact_write", write)
    monkeypatch.setattr(store, "save", save)
    result = repair(case)
    assert not result["stored"] and "insight" not in result and "private ledger error" not in str(result)
    assert not store.load(case.cid)[store.FINDINGS]
    write.assert_called_once()
    assert save.call_count == int(failure == "state")


def test_canvas_is_held_and_its_finding_and_episode_do_not_cross_to_connection(case):
    canvas = canvases.create_canvas("Only orders", [CanvasScope(connection_id=case.cid, tables=["orders"])])
    case.proposal = "SELECT SUM(sale_price) FROM private_items"
    assert not repair(case, canvas_id=canvas.id)["ok"]
    assert not case.executions and "private_items" not in case.prompt[0]
    case.proposal = DRAFT
    result = repair(case, canvas_id=canvas.id)
    assert receipt(case, result)["artifact"]["canvas_id"] == canvas.id
    assert case.executions[0][2].tables == ("orders",)
    assert (case.folder / f"episodes_canvas_{canvas.id}.jsonl").exists()
    assert not (case.folder / f"episodes_{case.cid}.jsonl").exists()
    assert not store.load(case.cid)[store.FINDINGS] and len(store.load_canvas(canvas.id)[store.FINDINGS]) == 1
    second = repair(case)
    assert result["insight"]["id"] != second["insight"]["id"]
    assert receipt(case, result)["artifact"]["version"] == 1


@pytest.mark.parametrize("commit", ["read", "interpret", "mixed", "missing_start"])
def test_local_version_belongs_to_the_read(case, monkeypatch, duckdb_extension, commit):
    from pramanyx.db.ducklake import DuckLakeConnection

    duckdb_extension("ducklake")
    lake = DuckLakeConnection(case.folder / "catalog.ducklake", connection_id=case.cid)
    lake._conn.execute("CREATE TABLE orders AS SELECT 9000 AS sale_price")
    prior = snapshot.data_version(lake, ["orders"])
    assert prior.startswith("dl:")
    if commit == "mixed":
        lake._conn.execute("CREATE TABLE memory.main.rates AS SELECT 1 AS multiplier")
        case.proposal = "SELECT SUM(sale_price * multiplier) FROM orders CROSS JOIN memory.main.rates"
    elif commit == "missing_start":
        native = snapshot._native_snapshot
        monkeypatch.setattr(snapshot, "_native_snapshot", Mock(side_effect=[None, native(lake)]))
    else:
        target, name = (executor, "execute_guarded") if commit == "read" else (fixes, "_interpret")
        original = getattr(target, name)

        def changed(*args, **kwargs):
            value = original(*args, **kwargs)
            lake._conn.execute("INSERT INTO orders VALUES (10)")
            return value

        monkeypatch.setattr(target, name, changed)
    lake.close = Mock(wraps=lake.close)
    case.closes.append(lake.close)
    monkeypatch.setattr(connection, "open_connection_for", lambda _: lake)
    result = repair(case)
    proof = receipt(case, result)["artifact"]["payload"]["dossier"]
    assert result["rows"] == [["9000"]]
    if commit == "mixed":
        assert proof["data_version"].startswith("mixed:")
    else:
        assert proof["data_version"] == (prior if commit == "interpret" else None)
