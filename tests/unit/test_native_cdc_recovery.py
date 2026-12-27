"""Regression tests for SQL Server CDC with a synthetic feed and real pipeline journal."""

import json
import os
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Request
from pydantic import ValidationError

from pramanyx.org.context import reset_actor, set_actor
from pramanyx.pipeline import incremental as inc, runner
from tests.unit.test_native_cdc_handover import Capture, baseline, lsn, pipeline as pipeline


def _values(args, result):
    return dict(inc.values(**args, revision=result["revision"]))


def _start(args, revision, generation=0):
    return inc.start(**args, body=inc.PipelineStart(revision=revision, generation=generation,
                                                   minutes=5, size=3, retries=2))


def _interrupted_worker():
    """Subprocess only. Die with the new values still inside the uncommitted transaction."""
    from pramanyx.agent.bootstrap import register_agent_plugins

    register_agent_plugins()
    args, catalog, changes, revision = json.loads(sys.argv[1])
    source = Capture()
    source.high, source.changes = 14, changes
    inc.open_source = lambda *_: nullcontext(source)
    inc.source_visible = lambda *_: True
    inc.source_catalog = lambda *_: catalog
    inc.pipeline_scope = lambda *_: args["owner"]
    apply = inc.cdc.apply

    def interrupted(db, *params):
        apply(db, *params)
        assert dict(db.execute("SELECT entity,amount FROM incremental_values").fetchall()) == {"1": "10", "2": "30"}
        os._exit(73)

    inc.cdc.apply = interrupted
    inc.step(Request({"type": "http", "headers": []}), **args, body=inc.PipelineBatch(revision=revision, size=2))


def test_rewind_of_unconsumed_tail_survives_restart(pipeline, monkeypatch, tmp_path):
    source, step, inspect, args = pipeline
    saved = baseline(source, step)
    for name in ("home", "tmp"):
        (tmp_path / name).mkdir(exist_ok=True)
    env = dict(PATH=os.environ["PATH"], HOME=str(tmp_path / "home"), TMPDIR=str(tmp_path / "tmp"),
               PYTHONPATH=str(Path(__file__).resolve().parents[2]), PRAMANYX_STATE_DIR=str(tmp_path),
               PRAMANYX_AUTOMATIONS_DB=str(tmp_path / "automations.db"), PRAMANYX_LOCAL_USER="operator",
               PRAMANYX_SKIP_DOTENV="1", PRAMANYX_DISABLE_SCHEDULERS="1", PRAMANYX_EMBED_BACKEND="disabled",
               PYTHONDONTWRITEBYTECODE="1")
    worker = """
import sys
def offline(event, args):
    if event in {"socket.getaddrinfo", "socket.connect", "socket.sendto"}:
        raise PermissionError("offline")
sys.addaudithook(offline)
from tests.unit.test_native_cdc_recovery import _interrupted_worker
_interrupted_worker()
"""
    fixture = json.dumps([args, inc.source_catalog(), source.changes, saved["revision"]])
    child = subprocess.run([sys.executable, "-c", worker, fixture], cwd=tmp_path, env=env, timeout=60)
    assert child.returncode == 73
    recovered = inspect()
    assert recovered["revision"] == saved["revision"] and recovered["cursor"] == lsn(12)
    assert recovered["history"][0]["revision"] == saved["revision"]
    assert _values(args, recovered) == {"1": "10", "2": "20"}
    partial = step(2)
    assert (partial["cursor"], partial["upper"]) == (lsn(13), lsn(14))
    assert partial["status"] == "In progress"
    source.high = 13
    held = step(2)
    assert held["status"] == "Blocked" and held["reconciliation_required"]
    assert (held["cursor"], held["upper"], held["total"]) == (lsn(13), lsn(14), "40")
    assert inspect()["handover"] == "gap"
    assert _values(args, held) == {"1": "10", "2": "30"}
    assert inc.output(**args, revision=held["revision"]) == []
    source.high = 14
    source.changes = [(14, 1, 2, 9, 1)]
    monkeypatch.setattr(runner, "available", lambda: True)
    for action in (step, lambda: _start(args, held["revision"])):
        with pytest.raises(HTTPException) as error:
            action()
        assert error.value.status_code == 409
    assert inspect()["revision"] == held["revision"]
    # A new observation after acknowledgement can have a lower high LSN.
    source.high = 8
    source.table = [(6, 12)]
    assert step(resync=True)["handover"] == "waiting"
    source.high = 9
    restored = step()
    assert restored["status"] == "Caught up" and restored["cursor"] == lsn(9)
    assert _values(args, restored) == {"6": "12"}


def test_overflow_of_pinned_replay_requires_new_owner_snapshot(pipeline):
    source, step, inspect, args = pipeline
    baseline(source, step)
    source.floor = source.high = 21
    assert step()["reconciliation_required"]
    source.table = [(i, 1) for i in range(1, 10000)]
    step(resync=True)
    source.high = 23
    source.changes = [(22, 1, 2, 10000, 1), (23, 1, 2, 10001, 1)]
    assert step(1)["handover"] == "replaying"
    assert inspect()["_snapshot"]["through"] == lsn(23)
    held = step(1)
    assert held["reconciliation_required"] and "10,000" in held["error"]
    assert "_snapshot" not in inspect() and held["cursor"] == lsn(12)
    assert _values(args, held) == {"1": "10", "2": "20"}
    source.high = 24
    source.changes.append((24, 1, 1, 10001, 1))
    source.table = [(i, 1) for i in range(1, 10001)]
    with pytest.raises(HTTPException) as error:
        step(500)
    assert error.value.status_code == 409
    assert step(resync=True)["snapshot_anchor"] == lsn(24)
    source.high = 25
    result = step()
    assert result["live"] == 10000 and result["total"] == "10000"
    assert result["cursor"] == lsn(25) and result["handover"] == "complete"


def test_capture_replacement_needs_review_of_exact_identity(pipeline, monkeypatch):
    source, step, inspect, args = pipeline
    saved = baseline(source, step)
    catalog = inc.source_catalog()[0]
    catalog["capture_id"] = ["2", "second"]
    held = step()
    assert held["reconciliation_required"] and held["snapshot_owner"] == "operator"
    assert inspect()["types"][0] == ["1", "created"]
    assert "_replacement" not in held
    with pytest.raises(ValidationError):
        inc.PipelineReconciliation(revision=held["revision"], size=3, acknowledge_gap=False)
    with pytest.raises(HTTPException) as stale:
        step(resync=True, revision=saved["revision"])
    assert stale.value.status_code == 409
    with pytest.raises(HTTPException) as other:
        inc.reconcile(Request({"type": "http", "headers": []}), **dict(args, owner="other"),
                      body=inc.PipelineReconciliation(revision=held["revision"], size=3, acknowledge_gap=True))
    assert other.value.status_code == 404
    monkeypatch.setattr(runner, "available", lambda: True)
    with pytest.raises(HTTPException) as resume:
        _start(args, held["revision"])
    assert resume.value.status_code == 409

    catalog["capture_id"] = ["3", "third"]
    changed = step(resync=True)
    assert changed["reconciliation_required"] and changed["handover"] == "gap"
    assert "_snapshot" not in inspect()
    source.table = [(5, 44)]
    staged = step(resync=True)
    assert staged["handover"] == "waiting" and staged["snapshot_owner"] == "operator"
    assert inspect()["types"][0] == ["3", "third"] and "_replacement" not in inspect()
    assert _values(args, staged) == {"1": "10", "2": "20"}
    source.high += 1
    result = step()
    assert result["status"] == "Caught up" and _values(args, result) == {"5": "44"}


def test_replacement_discovered_after_retention_gap_requires_fresh_review(pipeline):
    source, step, inspect, args = pipeline
    baseline(source, step)
    source.floor = source.high = 21
    gap = step()
    assert gap["reconciliation_required"]
    inc.source_catalog()[0]["capture_id"] = ["2", "second"]
    review = step(resync=True)
    assert review["reconciliation_required"] and "replaced" in review["error"]
    assert _values(args, review) == {"1": "10", "2": "20"}
    assert "_snapshot" not in inspect()
    staged = step(resync=True)
    assert staged["handover"] == "waiting" and staged["snapshot_anchor"] == lsn(21)
    source.high = 22
    assert step()["total"] == "38"


@pytest.mark.parametrize("change", [
    {"capture": "other"}, {"keys": ["different"]}, {"table": "dbo.other"},
    {"types": {"id": "int", "amount": "float"}}, {"capture_id": ["", ""]},
])
def test_acknowledgement_cannot_change_source_or_column_contract(pipeline, change):
    source, step, inspect, args = pipeline
    baseline(source, step)
    catalog = inc.source_catalog()[0]
    catalog["capture_id"] = ["2", "second"]
    assert step()["reconciliation_required"]
    catalog.update(change)
    rejected = step(resync=True)
    assert rejected["status"] == "Blocked" and rejected["reconciliation_required"]
    assert "_snapshot" not in inspect() and inspect()["types"][0] == ["1", "created"]
    assert _values(args, rejected) == {"1": "10", "2": "20"}


def test_replacement_or_permission_loss_during_read_cannot_commit(pipeline, monkeypatch):
    source, step, inspect, args = pipeline
    baseline(source, step)
    catalog = inc.source_catalog()[0]
    original = inc.read_source

    def replace(*a, **kw):
        rows = original(*a, **kw)
        catalog["capture_id"] = ["2", "second"]
        return rows

    with monkeypatch.context() as patch:
        patch.setattr(inc, "read_source", replace)
        held = step()
    assert held["reconciliation_required"] and held["total"] == "30"
    assert held["receipt"]["count"] == 0 and inspect()["types"][0] == ["1", "created"]

    def revoke(*a, **kw):
        rows = original(*a, **kw)
        patch.setattr(inc, "source_visible", lambda *_: False)
        return rows

    with monkeypatch.context() as patch:
        patch.setattr(inc, "read_source", revoke)
        with pytest.raises(HTTPException) as denied:
            step(resync=True)
        assert denied.value.status_code == 403
    assert inspect()["revision"] == held["revision"] and "_snapshot" not in inspect()
    assert _values(args, held) == {"1": "10", "2": "20"}


@pytest.mark.parametrize("kind", [inc.CONNECTION, inc.TIMEOUT, "permission"])
def test_bounds_errors_use_only_the_configured_transient_retries(pipeline, monkeypatch, kind):
    source, _, inspect, args = pipeline
    monkeypatch.setattr(runner, "available", lambda: True)
    original = source.execute_bounded
    token = set_actor("operator")
    try:
        _start(args, 0)

        def fail(label, sql, limit, *, internal=False):
            assert internal and "fn_cdc_map_lsn_to_time" in sql
            return SimpleNamespace(error="private diagnostic", error_kind=kind)

        monkeypatch.setattr(source, "execute_bounded", fail)
        runner.tick()
        failed = inspect()
        assert failed["status"] == "Blocked" and failed["cursor"] is None
        assert "private diagnostic" not in json.dumps(failed)
        receipt, = failed["history"]
        if kind == "permission":
            assert not failed["automation"]["enabled"] and receipt["retry_in"] is None
            return
        assert failed["automation"]["tries"] == 1 and failed["automation"]["enabled"]
        assert receipt["retry_in"] == runner.retry_delay(1)
        monkeypatch.setattr(source, "execute_bounded", original)
        with runner.store() as db:
            db.execute("UPDATE incremental_clock SET due=0 WHERE owner=? AND id=?",
                       (args["owner"], args["identifier"]))
        runner.tick()
        retry = inspect()
        assert retry["handover"] == "waiting" and retry["history"][0]["attempt"] == 2
        assert retry["automation"]["tries"] == 0 and retry["cursor"] is None
    finally:
        reset_actor(token)


def test_list_and_detail_agree_before_legacy_pipeline_runs(pipeline):
    _, _, inspect, args = pipeline
    state = inspect()
    state.pop("automation")
    state.pop("history")
    state.update(cursor=lsn(8), status="Caught up")
    with runner.store() as db:
        db.execute("UPDATE incremental_state SET state=? WHERE owner=? AND id=?",
                   (json.dumps(state), args["owner"], args["identifier"]))
    listed, = inc.pipelines(args["conn_id"], args["owner"])
    assert inc.PipelineState.model_validate(listed) == inc.PipelineState.model_validate(inspect())
    assert listed["status"] == "Blocked" and listed["reconciliation_required"]


def test_current_anchor_and_replay_progress_survive_reopening(pipeline):
    source, step, inspect, args = pipeline
    first = baseline(source, step)
    assert first["snapshot_anchor"] == lsn(10) and first["replayed"] == 2
    source.high = source.floor = 21
    assert step()["reconciliation_required"]
    source.table = [(5, 20)]
    staged = step(resync=True)
    assert staged["receipt"]["snapshot_anchor"] == lsn(21)
    assert staged["receipt"]["replayed"] == 0 and staged["snapshot_lsn"] is None
    source.high = 23
    source.changes = [(22, 1, 2, 6, 5), (23, 1, 1, 5, 20)]
    partial = step(1)
    assert partial["receipt"]["replayed"] == 1 and partial["receipt"]["snapshot_anchor"] == lsn(21)
    # A pre-fix process saved the previous anchor in the public fields.
    old = inspect()
    old.pop("history")
    old.pop("automation")
    old.update(snapshot_anchor=lsn(10), snapshot_lsn=lsn(12), replayed=2)
    with runner.store() as db:
        db.execute("UPDATE incremental_state SET state=? WHERE owner=? AND id=?",
                   (json.dumps(old), args["owner"], args["identifier"]))
    assert inspect()["snapshot_anchor"] == lsn(21) and inspect()["snapshot_lsn"] is None
    assert inspect()["replayed"] == 1 and _values(args, partial) == {"1": "10", "2": "20"}
    final = step(1)
    assert final["receipt"]["replayed"] == 2 and final["snapshot_lsn"] == lsn(23)
    assert _values(args, final) == {"6": "5"}


@pytest.mark.parametrize("tail", [
    (13, 2, 2, 10, 31), (14, 1, 2, 10, 31), (15, 1, 2, 10, 31),
    (14, 2, 4, 10, 31), (14, 2, 9, 10, 31),
])
def test_bad_lookahead_cannot_discard_a_transaction(pipeline, tail, monkeypatch):
    source, step, inspect, args = pipeline
    first = baseline(source, step)
    original = inc.read_source

    def malformed(*a, **kw):
        return [(lsn(n), lsn(seq), str(op), str(k), str(v))
                for n, seq, op, k, v in [(13, 1, 2, 8, 11), (14, 1, 2, 9, 20), tail]]

    monkeypatch.setattr(inc, "read_source", malformed)
    held = step(2)
    assert held["status"] == "Blocked" and held["cursor"] == first["cursor"]
    assert held["receipt"]["count"] == 0 and _values(args, held) == {"1": "10", "2": "20"}
    monkeypatch.setattr(inc, "read_source", original)
    assert step(2)["cursor"] == lsn(13)
    assert step(2)["total"] == "34"
