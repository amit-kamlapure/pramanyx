"""Transaction and restart checks with a deterministic SQL Server result stream.

Uses the real pipeline journal, request models, change parser and publication
transaction. No SQL Server or production connection is accessed.
"""
import json
import re
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException, Request

from pramanyx.pipeline import incremental as inc, runner


def lsn(n):
    return f"{n:020X}"


class Capture:
    floor = 1
    high = 10
    now = "2026-01-01 00:00:05.000"
    captured = "2026-01-01 00:00:00.000"
    table = [(1, 10), (2, 20), (3, 8)]
    changes = ()

    def execute_bounded(self, label, sql, limit, *, internal=False):
        from pramanyx.db.connection import _validate
        allowed, reason = _validate(sql, "tsql", allow_metadata=internal)
        assert allowed, reason
        if internal:
            assert label == "__metadata__" and "fn_cdc_map_lsn_to_time" in sql
            resume = re.search("increment_lsn[(]CONVERT[(]binary[(]10[)],'([0-9A-F]+)'", sql)
            low = int(resume[1], 16) + 1 if resume else self.floor
            rows = [(lsn(self.floor), lsn(self.high), lsn(low), self.now, self.captured)]
        elif "HOLDLOCK" in sql:
            assert "[dbo].[orders]" in sql and "COUNT(*) OVER" in sql
            rows = [(str(k), str(v), str(len(self.table))) for k, v in self.table]
        else:
            assert "fn_cdc_get_all_changes_dbo_orders" in sql and "all update old" in sql
            lower, upper = [int(v, 16) for v in re.findall("'([0-9A-F]{20})'", sql)]
            rows = [(lsn(n), lsn(seq), str(op), str(k), str(v))
                    for n, seq, op, k, v in self.changes if lower <= n <= upper]
        return SimpleNamespace(error="", caveats=[], rows=rows[:limit], row_count=min(len(rows), limit))


@pytest.fixture
def pipeline(tmp_path, monkeypatch):
    monkeypatch.setenv("PRAMANYX_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("PRAMANYX_SECRET_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("PRAMANYX_LOCAL_USER", "operator")
    source = Capture()
    catalog = [dict(table="dbo.orders", keys=["id"], measures=["amount"], capture="dbo_orders",
                    capture_id=["1", "created"], types={"id": "int", "amount": "decimal"})]
    monkeypatch.setattr(inc, "source_visible", lambda *args: True)
    monkeypatch.setattr(inc, "source_catalog", lambda *args: catalog)
    monkeypatch.setattr(inc, "open_source", lambda conn: nullcontext(source))
    monkeypatch.setattr(inc, "get_conn_type", lambda cid: "mssql")
    monkeypatch.setattr(inc, "pipeline_scope", lambda *args: "owner")
    req = Request({"type": "http", "headers": []})
    args = dict(conn_id="private", owner="owner")
    created = inc.create(body=inc.PipelineDefinition(name="Orders", table="dbo.orders", mode="sqlserver",
                         capture="dbo_orders", key="id", measure="amount"), **args)
    args["identifier"] = created["id"]

    def inspect():
        return inc.inspect(**args)

    def step(size=3, *, resync=False, revision=None, ceiling=None):
        if revision is None:
            revision = inspect()["revision"]
        body = dict(revision=revision, size=size, ceiling=ceiling)
        if resync:
            result = inc.reconcile(req, body=inc.PipelineReconciliation(**body, acknowledge_gap=True), **args)
        else:
            result = inc.step(req, body=inc.PipelineBatch(**body), **args)
        model = inc.PipelineStepResult.model_validate(result).model_dump()
        assert "_snapshot" not in model
        return model

    return source, step, inspect, args


def baseline(source, step):
    staged = step()
    assert staged["handover"] == "waiting" and staged["cursor"] is None, staged["error"]
    assert staged["total"] == "0" and staged["status"] == "In progress"
    assert step()["handover"] == "waiting"
    source.high = 12
    source.captured = "2026-01-01 00:00:06.000"
    source.changes = [(11, 1, 3, 1, 5), (11, 1, 4, 1, 10), (12, 1, 1, 3, 8)]
    assert step(2)["handover"] == "replaying"
    # Changes arriving after the pinned fence must wait for the next batch.
    source.high = 14
    source.changes.extend([(13, 1, 3, 2, 20), (13, 1, 4, 2, 30),
                           (14, 1, 1, 1, 10), (14, 2, 2, 5, 4)])
    result = step(2)
    assert result["cursor"] == lsn(12) and result["total"] == "30"
    assert result["live"] == 2 and result["receipt"]["replayed"] == 2
    return result


def test_handover_and_transaction_boundary_across_process_loss(pipeline, monkeypatch):
    source, step, inspect, args = pipeline
    saved = baseline(source, step)
    original = inc.cdc.apply

    def crash(*args):
        original(*args)
        raise InterruptedError("worker lost before commit")

    with monkeypatch.context() as m:
        m.setattr(inc.cdc, "apply", crash)
        with pytest.raises(InterruptedError):
            step()
    assert inspect()["revision"] == saved["revision"]
    assert dict(inc.values(**args, revision=saved["revision"])) == {"1": "10", "2": "20"}
    first = step()
    assert first["cursor"] == lsn(13) and first["total"] == "40" and first["status"] == "In progress"
    last = step()
    assert last["cursor"] == lsn(14) and last["total"] == "34" and last["status"] == "Caught up"
    assert dict(inc.values(**args, revision=last["revision"])) == {"2": "30", "5": "4"}
    assert step()["receipt"]["count"] == 0


def test_missing_interval_is_sticky_and_requires_owner_snapshot(pipeline):
    source, step, inspect, args = pipeline
    saved = baseline(source, step)
    source.floor = source.high = 21
    held = step()
    assert held["reconciliation_required"] and held["snapshot_owner"] == "operator"
    assert held["cursor"] == saved["cursor"] and held["total"] == "30"
    source.floor = 1
    with pytest.raises(HTTPException) as ex:
        step()
    assert ex.value.status_code == 409
    with pytest.raises(HTTPException):
        step(resync=True, revision=saved["revision"])
    source.table = [(2, 55)]
    source.now = "2026-01-01 00:01:00.000"
    staged = step(resync=True)
    assert staged["total"] == "30" and staged["handover"] == "waiting"
    assert dict(inc.values(**args, revision=staged["revision"])) == {"1": "10", "2": "20"}
    source.high += 1
    source.captured = "2026-01-01 00:01:01.000"
    assert step(ceiling=22)["status"] == "Blocked"
    restored = step()
    assert restored["snapshot_lsn"] == lsn(22) and restored["total"] == "55"
    assert restored["reconciliation_required"] is False
    assert dict(inc.values(**args, revision=restored["revision"])) == {"2": "55"}
    assert any(r["reconciliation_required"] for r in inspect()["history"] if r.get("error") and "retention" in r["error"])


def test_refuse_oversized_transaction_and_lost_overlap(pipeline):
    source, step, inspect, args = pipeline
    baseline(source, step)
    blocked = step(1)
    assert "transaction exceeds" in blocked["error"] and blocked["total"] == "30"
    source.high = source.floor = 19
    assert step()["reconciliation_required"]
    step(resync=True)
    source.floor = source.high = 30
    assert step()["reconciliation_required"] and inspect()["total"] == "30"


def test_legacy_cursor_is_not_a_complete_baseline(pipeline):
    _, step, inspect, args = pipeline
    state = inspect()
    state.pop("automation")
    state.pop("history")
    state.update(cursor=lsn(8), status="Caught up")
    with runner.store() as db:
        db.execute("UPDATE incremental_state SET state=? WHERE owner=? AND id=?",
                   (json.dumps(state), args["owner"], args["identifier"]))
    assert inspect()["reconciliation_required"]
    with pytest.raises(HTTPException):
        step()
    assert step(resync=True)["handover"] == "waiting"


@pytest.mark.parametrize("rows", [[(1, 1), (1, 2)], [(1, "invalid")], list(enumerate(range(10001)))],
                         ids=["duplicate", "invalid", "oversize"])
def test_invalid_baseline_never_advances(pipeline, rows):
    source, step, _, _ = pipeline
    source.table = rows
    result = step()
    assert result["status"] == "Blocked" and result["cursor"] is None and not result["processed"]
