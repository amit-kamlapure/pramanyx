"""Durable clock, receipt and recovery checks. All connections are local and disposable."""
import json
from contextlib import contextmanager

import pytest
from cryptography.fernet import Fernet

from pramanyx.pipeline import fabric, fabric_refresh, incremental, runner
from scripts.verify_pipeline_recovery import verify


@pytest.fixture(scope="module")
def recovery():
    return verify()


def test_worker_death_before_commit(recovery):
    result = recovery
    assert result["page_reads"] == 2
    assert result["before_cursor"] is None
    assert (result["cursor"], result["batches"], result["total"]) == ("7", 1, "25")
    receipt, = result["receipts"]
    assert receipt["attempt"] == 2 and receipt["revision"] == 1
    assert result["checked"] == receipt["updated"]
    clock = incremental.PipelineClock(available=True, enabled=True, minutes=5,
                                      generation=result["generation"], last_output=result["last_output"])
    attempt = incremental.PipelineAttempt.model_validate(receipt)
    assert clock.last_output.generation == attempt.generation == clock.generation == 1
    assert clock.last_output.attempt == attempt.attempt == 2


def test_overdue_live_worker_and_two_successors(recovery):
    peer, successor = (recovery["workers"][name] for name in ("peer", "successor"))
    assert peer["pid"] != successor["pid"]
    assert peer["locks"][0] is False  # The original worker is still alive after its retry deadline.
    assert peer["selected_due"] == successor["selected_due"]
    assert sorted([peer["locks"][1], successor["locks"][0]]) == [False, True]
    assert sorted([peer["reads"], successor["reads"]]) == [0, 1]
    assert recovery["output"] == [["7", "25", "25"]]
    assert len(recovery["receipts"]) == 1


def test_downstream_output_keeps_its_age_until_a_new_commit(recovery):
    consumer = recovery["downstream"]
    assert consumer["recovered"] == recovery["last_output"]
    first, idle, held, paused, fresh = (consumer[k] for k in ("initial", "idle", "held", "paused", "fresh"))
    assert first["checked"] < idle["checked"] < consumer["newer"]["updated"] < held["checked"]
    assert first["output"] == idle["output"] == held["output"] == paused["output"]
    assert first["values"] == idle["values"] == held["values"] == paused["values"] == [["7", "25"]]
    assert held["revision"] == paused["revision"] == 2 and paused["output"]["revision"] == 1
    assert [s["schedule"] for s in (idle, held, paused, fresh)] == ["on", "failed", "paused", "on"]
    assert fresh["values"] == [["7", "25"], ["8", "40"]]
    assert fresh["output"]["generation"] == fresh["generation"] == 4
    assert fresh["output"]["revision"] == fresh["revision"] == 3
    assert fresh["checked"] == fresh["output"]["updated"] > paused["checked"]


def test_state_lock_is_per_pipeline_and_released_on_exception(tmp_path, monkeypatch):
    from pramanyx.automations import store

    monkeypatch.setenv("PRAMANYX_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(store, "_DB_PATH", tmp_path / "first" / "automations.db")
    with pytest.raises(RuntimeError, match="interrupted"):
        with runner.exclusive("owner", "weekly") as first:
            assert first
            monkeypatch.setattr(store, "_DB_PATH", tmp_path / "second" / "automations.db")
            with runner.exclusive("owner", "weekly") as second:
                assert not second
            with runner.exclusive("owner", "monthly") as other_pipeline:
                assert other_pipeline
            with runner.exclusive("other", "weekly") as other_owner:
                assert other_owner
            raise RuntimeError("interrupted")
    with runner.exclusive("owner", "weekly") as retry:
        assert retry


def test_legacy_generation_stays_unknown_after_restart():
    receipt = dict(revision=4, updated="2026-12-01T00:00:00Z", cursor="7", upper="7", automatic=True,
                   size=10, count=1, first="7", ceiling=None, error="")
    old = incremental.PipelineAttempt.model_validate(receipt)
    clock = incremental.PipelineClock(available=True, enabled=True, minutes=5, generation=9, last_output=receipt)
    assert old.generation is None and clock.last_output.generation is None
    assert clock.last_output.revision == old.revision == 4


@pytest.fixture
def clock(tmp_path, monkeypatch):
    monkeypatch.setenv("PRAMANYX_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("PRAMANYX_SECRET_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(runner, "available", lambda: True)
    monkeypatch.setattr(fabric_refresh, "available", lambda: True)
    settings = dict(auth={"conn_id": "orders"}, minutes=5, size=10, ceiling=None)
    with runner.store() as db:
        db.execute("INSERT INTO incremental_clock VALUES (?,?,1,0,0,?,NULL,'')",
                   ("owner", "daily", json.dumps(settings)))
    return ("owner", "daily")


@pytest.mark.parametrize("is_field", [False, True])
def test_old_tick_cannot_claim_another_due_slot(clock, monkeypatch, is_field):
    # A previous job delayed this tick past another worker's rescheduled due time.
    # The old selection has the same generation but no longer names this slot.
    module = fabric_refresh if is_field else runner
    table = "fabric_refresh" if is_field else "incremental_clock"
    if is_field:
        with fabric.journal() as db:
            db.execute("INSERT INTO fabric_refresh(owner,object_id,token,generation,due,config) "
                       "VALUES (?,?, 'field',1,0,'')", clock)

    def reschedule():
        with runner.store() as db:
            db.execute(f"UPDATE {table} SET due=1")
        return True

    monkeypatch.setattr(module, "available", reschedule)
    module.tick()
    with runner.store() as db:
        assert db.execute(f"SELECT due,tries,error FROM {table}").fetchone() == (1, 0, "")


def test_pause_during_authorization_stops_before_source_read(clock, monkeypatch):
    @contextmanager
    def pause(_):
        with runner.store() as db:
            db.execute("UPDATE incremental_clock SET generation=2,due=NULL,tries=0")
        yield None

    monkeypatch.setattr(runner, "_acting", pause)
    monkeypatch.setattr(incremental, "pipeline_scope", lambda *_: clock[0])
    monkeypatch.setattr(incremental, "load_pipeline", lambda *_: {"revision": 0})
    monkeypatch.setattr(incremental, "execute_batch", lambda *a, **kw: pytest.fail("read after pause"))
    runner.tick()
    with runner.store() as db:
        assert db.execute("SELECT generation,due,tries,error FROM incremental_clock").fetchone() == (2, None, 0, "")


def test_failed_check_cannot_redate_or_replace_last_output(clock):
    with runner.store() as db:
        for owner, revision, error in [("owner", 1, ""), ("owner", 2, "held"), ("other", 3, "")]:
            receipt = dict(revision=revision, error=error, cursor=str(revision), updated=f"2026-12-0{revision}T00:00:00Z",
                           automatic=True, attempt=2, count=0 if error else 1)
            db.execute("INSERT INTO incremental_attempts VALUES (?,?,?,?,?)",
                       (owner, "daily", revision, json.dumps(receipt), "[]" if error else '[[1,2,2]]'))
        db.execute("UPDATE incremental_clock SET checked='2026-12-02T00:00:00Z',tries=1,error='held'")
        status = runner.status(db, *clock)
    assert status["last_output"] == dict(revision=1, cursor="1", updated="2026-12-01T00:00:00Z",
                                         attempt=2, automatic=True, generation=None)
    assert status["checked"] == "2026-12-02T00:00:00Z"
    assert status["tries"] == 1 and status["error"] == "held"


def test_idle_check_and_replacement_preserve_original_receipt(clock):
    receipt = dict(revision=1, count=1, cursor="7", updated="2026-12-01T00:00:00Z", automatic=True,
                   generation=1, attempt=2, size=10, error="")
    with runner.store() as db:
        db.execute("INSERT INTO incremental_attempts VALUES (?,?,1,?,?)",
                   (*clock, json.dumps(receipt), '[["7","25","25"]]'))
        db.execute("UPDATE incremental_clock SET generation=3,checked='2026-12-03T00:00:00Z'")
        status = runner.status(db, *clock)
    assert status["generation"] == 3
    assert status["last_output"]["generation"] == 1
    assert status["last_output"]["updated"] == receipt["updated"]
    assert status["last_output"]["attempt"] == 2


def test_recovered_field_has_one_receipt_and_keeps_attempt(clock):
    event = fabric.observation([], {"record": "7", "conn_id": "orders"}, "Amount", "25", "integer", "", "")
    key = (*clock, event["token"], 4)
    with fabric.journal() as db:
        db.execute("INSERT INTO fabric_refresh(owner,object_id,token,generation,due,config) "
                   "VALUES (?,?,?,?,0,'')", key)
    lost, _ = fabric_refresh._claim(key)
    with fabric.journal() as db:
        db.execute("UPDATE fabric_refresh SET due=0")
    retry, _ = fabric_refresh._claim(key)
    for claim in (lost, retry, lost, retry):
        fabric_refresh._publish(claim, "operator", [], event, 30)
    receipt, = fabric.history(*clock)
    status = fabric_refresh.status(*clock)[event["token"]]
    assert receipt["automatic"] and receipt["attempt"] == 2
    assert receipt["generation"] == status["generation"] == 4
    assert status["attempts"] == 0 and status["succeeded"]


def test_exhaustion_never_advances_a_cursor(clock):
    with runner.store() as db:
        db.execute("UPDATE incremental_clock SET tries=?", (runner.DEFAULT_RETRIES + 1,))
    runner.tick()
    runner.tick()
    with runner.store() as db:
        control = runner.status(db, *clock)
        assert not control["enabled"] and "Recovery limit" in control["error"]
        assert db.execute("SELECT COUNT(*) FROM incremental_attempts").fetchone()[0] == 0
