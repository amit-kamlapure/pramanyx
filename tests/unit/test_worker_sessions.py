"""Worker sessions use the real queue, rate lock and board serialization on isolated files."""

from __future__ import annotations

import json
import threading
from contextlib import nullcontext
from copy import deepcopy
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Response
from pydantic import ValidationError

from pramanyx.cloud import releases
from pramanyx.cloud_workers import queue, runner, workload
from pramanyx.db import admission
from pramanyx.routers import cloud_workers as api

AUTH = dict(person="alice", org="org", workspace="sales", connection="crm",
            purpose="cloud_metric", verified_by="sign-in off")
OWNER = workload.owner(AUTH)
SPEC = dict(plan="a" * 64, request_id="b" * 32, samples=3, retries=1, seconds=45)


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.delenv("PRAMANYX_DB_URL", raising=False)
    monkeypatch.setenv("PRAMANYX_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(admission, "_PATH", tmp_path / "admission.db")
    monkeypatch.setattr(queue, "time", SimpleNamespace(time=lambda: 100))


def saved():
    return queue.dashboard(OWNER, AUTH)["jobs"][0]


def command(name, **kwargs):
    job = saved()
    body = api.WorkerCommand(command=name, revision=kwargs.get("revision", len(job["events"])))
    api.control(job["id"], body, kwargs.get("auth", AUTH))


def sample(worker, index, value):
    assert queue.reserve_read(worker, index, 0)
    assert queue.checkpoint(worker, index, value)


def test_resume_only_unsaved_steps_and_fence_late_events():
    identifier = queue.submit(OWNER, AUTH, SPEC)
    old = queue.claim("first")
    sample(old, 0, "10")
    assert queue.reserve_read(old, 1, 0)
    command("pause")
    assert queue.claim("second") is None
    assert not queue.renew(old)
    command("handoff")
    assert queue.claim("first") is None
    new = queue.claim("second")
    assert [s["value"] for s in new["samples"]] == ["10"]
    assert not queue.checkpoint(old, 1, "late")
    sample(new, 1, "20")
    queue.fail(old, "stale", retry=True)
    assert queue.reserve_read(new, 2, 0)
    command("stop")
    assert not queue.checkpoint(new, 2, "late")
    queue.fail(new, "late", retry=True)
    assert queue.claim("third") is None
    assert queue.submit(OWNER, AUTH, SPEC) == identifier
    assert saved()["status"] == "Stopped"
    assert [s["value"] for s in saved()["samples"]] == ["10", "20"]
    with pytest.raises(HTTPException) as exc:
        command("resume")
    assert exc.value.status_code == 409


def test_expired_attempt_cannot_publish_or_recover_consumed_budget(monkeypatch):
    queue.submit(OWNER, AUTH, dict(SPEC, read_limit=2))
    old = queue.claim("first")
    sample(old, 0, "10")
    assert queue.reserve_read(old, 1, 0)
    monkeypatch.setattr(queue.time, "time", lambda: 116)
    assert not queue.checkpoint(old, 1, "late")
    assert queue.claim("second") is None
    monkeypatch.setattr(queue.time, "time", lambda: 119)
    new = queue.claim("second")
    assert len(new["samples"]) == 1
    assert not queue.reserve_read(new, 1, 0)
    assert saved()["status"] == "Blocked"
    assert saved()["grant"]["reads"] == 2


def test_takeover_requires_owner_fresh_revision_and_explicit_steps():
    queue.submit(OWNER, AUTH, SPEC)
    for field in ("org", "workspace", "person", "connection"):
        with pytest.raises(HTTPException) as exc:
            command("takeover", auth={**AUTH, field: "other"})
        assert exc.value.status_code == 404
    command("takeover")
    with pytest.raises(HTTPException) as exc:
        command("resume", revision=1)
    assert exc.value.status_code == 409
    with pytest.raises(HTTPException):
        command("step", auth=dict(AUTH, roles=["changed"]))
    command("step")
    worker = queue.claim("A")
    sample(worker, 0, "1")
    assert saved()["status"] == "Manual"
    assert not queue.reserve_read(worker, 1, 0)
    assert queue.claim("B") is None
    command("resume")
    worker = queue.claim("B")
    sample(worker, 1, "2")
    sample(worker, 2, "3")
    assert saved()["status"] == "Succeeded"
    assert saved()["events"][1]["actor"] == "alice"


@pytest.mark.parametrize("key", ["action", "recipient", "evidence"])
def test_exact_binding_and_revocation(key):
    queue.submit(OWNER, AUTH, SPEC)
    worker = queue.claim("A")
    changed = deepcopy(worker)
    changed["grant"][key] = "other"
    assert not queue.reserve_read(changed, 0, 0)
    assert not queue.checkpoint(worker, 0, "unreserved")
    assert queue.reserve_read(worker, 0, 0)
    assert not queue.reserve_read(worker, 0, 0)
    assert not queue.checkpoint(changed, 0, "wrong")
    command("revoke")
    assert not queue.may_read(worker)
    assert not queue.checkpoint(worker, 0, "late")
    assert saved()["grant"]["revoked"]
    assert saved()["status"] == "Revoked"


def test_admission_uses_live_rate_and_denies_second_dispatch(monkeypatch):
    # Use the same rate store, admission decorator, lease, dispatch and publish path as the worker.
    with releases._lock() as (db, org, *_):
        db.execute("INSERT INTO cloud_policy (org,payload) VALUES (?,?)",
                   (org, json.dumps({"production": {"policy": {"unit_micros": 7}}})))
    plan = SimpleNamespace(sql="SELECT COUNT(*) FROM orders", matches=lambda result: True,
                           explain=lambda: {"id": SPEC["plan"]})
    monkeypatch.setattr(workload, "_acting", lambda auth: nullcontext(None))
    monkeypatch.setattr(workload, "authority", lambda *args: AUTH)
    monkeypatch.setattr(workload, "require_plan", lambda *args: plan)
    monkeypatch.setattr(workload, "_source", lambda *args: nullcontext(object()))
    monkeypatch.setattr(admission, "_scope", lambda connection: ("a" * 64, 1))
    monkeypatch.setattr(admission, "_personal", lambda *args: None)
    monkeypatch.setattr(queue, "SAMPLE_INTERVAL", 0)
    calls = []

    def read(*args, **kwargs):
        calls.append(1)
        return SimpleNamespace(error=None, caveats=[], row_count=1, rows=[[42]])

    monkeypatch.setattr(workload, "execute_guarded", read)
    api.submit(api.WorkerRequest(**SPEC, limit_micros=13), AUTH)
    runner._execute(queue.claim("A"), threading.Event())
    assert calls == [1]
    assert releases.status()["reads"] == 1
    assert saved()["grant"]["spent_micros"] == 7
    assert saved()["status"] == "Blocked"
    assert "spending limit" in saved()["events"][-1]["message"]
    assert len(saved()["samples"]) == 1


def test_unpriced_fails_closed_and_board_withholds_changed_plan(monkeypatch):
    with pytest.raises(ValidationError):
        api.WorkerRequest(**SPEC, limit_micros=-1)
    queue.submit(OWNER, AUTH, dict(SPEC, limit_micros=100))
    assert not queue.reserve_read(queue.claim("A"), 0, 0)
    assert saved()["status"] == "Blocked"
    assert "No price" in saved()["events"][-1]["message"]
    queue.submit(OWNER, AUTH, dict(SPEC, request_id="c" * 32))
    sample(queue.claim("B"), 0, "secret")
    monkeypatch.setattr(workload, "plans", lambda auth: {})

    def not_admin(*args):
        raise HTTPException(403)

    monkeypatch.setattr(api, "require_deployment_admin", not_admin)
    board = api.WorkerBoard.model_validate(api.board(None, Response(), AUTH))
    assert len(board.jobs) == 2
    assert all(j.withheld and not j.samples and j.revision == len(j.events) for j in board.jobs)


def test_live_evidence_mismatch_cannot_open_source(monkeypatch):
    queue.submit(OWNER, AUTH, SPEC)
    claim = queue.claim("A")
    lease = runner.Lease(claim, threading.Event())
    monkeypatch.setattr(workload, "authority", lambda *args: AUTH)
    monkeypatch.setattr(workload, "require_plan", lambda *args: SimpleNamespace(explain=lambda: {"id": "revised"}))
    monkeypatch.setattr(workload, "_source", lambda *args: pytest.fail("opened a changed source"))
    with pytest.raises(PermissionError):
        workload._read.__wrapped__("crm", claim, lease, None)


def test_same_worker_new_attempt_and_spend_limit_survive_pause():
    queue.submit(OWNER, AUTH, dict(SPEC, limit_micros=10))
    first = queue.claim("worker")
    assert queue.reserve_read(first, 0, 5)
    command("pause")
    command("resume")
    second = queue.claim("worker")
    assert not queue.renew(first)
    assert queue.reserve_read(second, 0, 5)
    assert not queue.checkpoint(first, 0, "late")
    assert queue.checkpoint(second, 0, "10")
    assert not queue.reserve_read(second, 1, 1)
    assert saved()["grant"]["spent_micros"] == 10
    assert saved()["status"] == "Blocked"


def test_alerts_recheck_the_owner_and_disappear_on_retry(monkeypatch):
    from pramanyx.org import context
    from pramanyx.routers import profiles
    from pramanyx.workspace import context as workspace

    monkeypatch.setattr(context, "current_org_id", lambda: "org")
    monkeypatch.setattr(context, "current_actor", lambda: "alice")
    monkeypatch.setattr(workspace, "current_workspace_id", lambda: "sales")
    monkeypatch.setattr(profiles, "allowed_tools", lambda *_: {"schedules"})
    monkeypatch.setattr(api, "_identity", lambda *_: AUTH)
    scope = SimpleNamespace(workspace_id="sales", connections={"crm": "CRM"})
    identifier = queue.submit(OWNER, AUTH, SPEC)
    claim = queue.claim("first")
    sample(claim, 0, "123.456")
    queue.fail(claim, "Private diagnostic")
    alert, = api.waiting_checks(None, scope)
    assert alert["resolve"]["href"] == f"?tab=schedules&layer=checks&conn=crm&id={identifier}"
    assert "Private diagnostic" not in str(alert) and "123.456" not in str(alert)
    for key in ("org", "workspace", "connection", "person"):
        monkeypatch.setattr(api, "_identity", lambda *_, field=key: {**AUTH, field: "other"})
        assert not api.waiting_checks(None, scope)
    monkeypatch.setattr(api, "_identity", lambda *_: AUTH)
    queue.submit(OWNER, AUTH, {**SPEC, "request_id": identifier[:32], "samples": 2})
    assert not api.waiting_checks(None, scope)
