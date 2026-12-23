"""L10 uses actual child processes and the private worker queue in a temporary state home."""
import pytest
from fastapi import HTTPException

from pramanyx.cloud_workers import queue, scale, workload

AUTH = dict(person="alice", org="org", workspace="sales", connection="retail", purpose="cloud_metric")
TOOLS = {"agentic-ops"}


@pytest.fixture
def receipt(tmp_path, monkeypatch):
    monkeypatch.delenv("PRAMANYX_DB_URL", raising=False)
    monkeypatch.setenv("PRAMANYX_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(workload, "require_plan", lambda auth, plan: None)
    spec = dict(plan="a" * 64, request_id=tmp_path.name, samples=2, retries=1, seconds=45)
    identifier = queue.submit(workload.owner(AUTH), AUTH, spec, unit_micros=500)
    job = queue.claim("original")
    for index, value in enumerate(["9", "10.00000000000001"]):
        assert queue.reserve_read(job, index, 500)
        assert queue.checkpoint(job, index, value)
    return identifier


def test_real_processes_and_saved_cost(receipt):
    assert scale.trial(AUTH, receipt, TOOLS)["report"] is None
    result = scale.trial(AUTH, receipt, TOOLS, run=True)["report"]
    assert result == scale.trial(AUTH, receipt, TOOLS)["report"]
    assert result["reads"] == 2 and result["spent_micros"] == 1000
    assert 0 <= result["claim_s"] <= result["finish_s"]
    assert [row["identities"] for row in result["rows"]] == [256, 2048, 16384, 1_000_000]
    for row, count in zip(result["rows"], [32, 256, 2048, 2000], strict=True):
        assert row["state_bytes"] == row["identities"] == row["dormant"] + count
        assert row["broker_ms"] > 0
        assert len(set(row["processes"])) == 2
        assert 0 < row["p50_ms"] <= row["p95_ms"] <= row["wall_ms"]
        assert row["cpu_ms"] > 0 and row["peak"] == "10.00000000000001"
        assert row["wakes"] == row["blocked"] == row["suppressed"] == row["actions"] == count
        assert row["duplicates"] == 0
    assert queue.dashboard(workload.owner(AUTH), AUTH)["used"] == 2


def test_channel_isolation_and_duplicate_conflict():
    broker = scale._Broker(8, ["60"])
    broker.registry[0][0] = broker.registry[1][0] = 1
    assert broker.read(0, (1, 0)) is None
    assert broker.read(0, (0, 1)) is None
    assert not broker.publish(0, (1, 0), "60")
    assert not broker.publish(0, (0, 1), "60")
    assert broker.publish(0, (0, 0), "60")
    assert broker.publish(1, (1, 0), "60")
    assert not broker.publish(1, (1, 0), "60")
    with pytest.raises(ValueError):
        broker.publish(1, (1, 0), "61")
    assert len(broker.actions) == 2 and broker.replays == 1


def test_hidden_and_changed_receipts(receipt, monkeypatch):
    for key in ("person", "org", "connection", "workspace", "tenancy"):
        with pytest.raises(HTTPException):
            scale.trial({**AUTH, key: "other"}, receipt, TOOLS)
    with pytest.raises(HTTPException):
        scale.trial(AUTH, receipt, set(), run=True)

    def revoke(*args):
        with queue._transaction() as (db, _):
            job = queue._find(db, receipt)
            job["grant"]["revoked"] = True
            queue._save(db, job)

    monkeypatch.setattr(scale, "_measure", revoke)
    with pytest.raises(HTTPException):
        scale.trial(AUTH, receipt, TOOLS, run=True)
    with queue._transaction() as (db, _):
        assert "scale_trial" not in queue._find(db, receipt)


def test_incomplete_run_preserves_last_report(receipt, monkeypatch):
    monkeypatch.setattr(scale, "TIERS", {32: 8})
    prior = scale.trial(AUTH, receipt, TOOLS, run=True)

    def fail(*args):
        raise TimeoutError

    monkeypatch.setattr(scale, "_measure", fail)
    with pytest.raises(HTTPException) as error:
        scale.trial(AUTH, receipt, TOOLS, run=True)
    assert error.value.status_code == 409
    assert scale.trial(AUTH, receipt, TOOLS) == prior
    assert scale._slot.acquire(blocking=False)
    try:
        with pytest.raises(HTTPException) as busy:
            scale.trial(AUTH, receipt, TOOLS, run=True)
        assert busy.value.status_code == 429
    finally:
        scale._slot.release()


def test_plan_rechecked_for_reopened_report(receipt, monkeypatch):
    monkeypatch.setattr(scale, "TIERS", {32: 8})
    scale.trial(AUTH, receipt, TOOLS, run=True)

    def removed(*args):
        raise HTTPException(409, "No longer approved")

    monkeypatch.setattr(workload, "require_plan", removed)
    with pytest.raises(HTTPException) as error:
        scale.trial(AUTH, receipt, TOOLS)
    assert error.value.status_code == 409


@pytest.mark.parametrize("local,development", [(True, False), (False, True)])
def test_requires_local_owner_and_disabled_schedulers(monkeypatch, local, development):
    from pramanyx.routers import cloud_workers as api

    monkeypatch.setattr(api.runner, "local_development", lambda: development)
    with pytest.raises(HTTPException) as error:
        api._scale_scope(None, dict(local=local, auth=AUTH, tools=TOOLS))
    assert error.value.status_code == 403
