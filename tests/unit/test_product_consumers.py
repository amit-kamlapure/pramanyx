"""Independent readers and interrupted publication of personal daily releases."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from contextvars import copy_context
import json
import multiprocessing
import os
import sqlite3
from threading import Barrier, Event

import duckdb
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from pramanyx.db import registry
from pramanyx.org import context
from pramanyx.pipeline import data_product as dp, incremental, runner
from pramanyx.quality import product_release, results
from pramanyx.routers.data_products import create_router
from pramanyx.secretvault import encrypt_secret
from tests.unit.test_phase2_product_release import GATE, SPEC, checks, mart as mart, release


def consumer():
    app = FastAPI()
    app.include_router(create_router(gate=GATE))
    return TestClient(app)


def url(key):
    return f"/pipelines/{key[0]}/data-products/{key[2]}"


def test_legacy_capture_rebuild_and_pinned_replay(mart):
    key, change = mart
    # Encode the previous sealed format, which predates file and collation evidence.
    meta = dp.capture(*key, SPEC)
    raw = dict(facts=[["1", "2026-01-01", "10", "private-person"], ["2", "2026-01-01", "20", "NULL"]],
               dimensions=["NULL", "private-person"], types=meta["source_types"])
    meta["digest"] = dp._digest(raw)
    sealed = encrypt_secret(json.dumps(dict(scope=key[1], metadata=meta, raw=raw)))
    with runner.store() as db:
        db.execute("UPDATE product_raw SET metadata=?, sealed=? WHERE raw_id=?",
                   (json.dumps(meta), sealed, meta["raw_id"]))
    original = release(key, meta)
    assert original["status"] == "published"
    old = dp.current(*key)
    change("UPDATE orders SET paid=99")
    assert release(key, dp.capture(*key, SPEC), 1)["revision"] == 2
    assert checks(release(key, meta, 2))["quality_raw_version"]["status"] == "stale"
    assert dp.current(*key, release_id=original["release_id"]) == old
    replay = dp.rollback(*key, original["release_id"], expected_revision=2, gate=GATE)
    assert replay["revision"] == 3 and replay["manifest_digest"] == old["manifest_digest"]
    assert dp.current(*key)["partitions"] == old["partitions"]


def test_pinned_reader_after_refresh_hold_and_rollback(mart, monkeypatch):
    key, change = mart
    first = release(key, dp.capture(*key, SPEC))
    path = url(key)
    pinned = path + "?release_id=" + first["release_id"]
    with consumer() as reader:
        old = reader.get(path).json()
        change("UPDATE orders SET paid=25 WHERE id=2")
        fresh = release(key, dp.capture(*key, SPEC), 1)
        latest = reader.get(path).json()
        assert latest["release_id"] == fresh["release_id"]
        assert old["partitions"][0]["revenue"] == "30"
        assert latest["partitions"][0]["revenue"] == "35"
        assert reader.get(pinned).json() == old
    change("INSERT INTO buyers VALUES ('NULL')")
    bad = dp.capture(*key, SPEC)
    hold = release(key, bad, 2)
    assert hold["status"] == "held"
    with consumer() as reopened:
        assert reopened.get(pinned).json() == old
        assert reopened.get(path).json() == latest
        for invalid in ("", "0" * 32, hold["release_id"]):
            assert reopened.get(path, params={"release_id": invalid}).status_code == 404
        assert dp.history(*key) == [hold, fresh, first]
        restored = dp.rollback(*key, first["release_id"], expected_revision=2, gate=GATE)
        assert restored["revision"] == 3 and restored["status"] == "published"
        assert reopened.get(path).json()["partitions"] == old["partitions"]
        assert reopened.get(pinned).json() == old
        with monkeypatch.context() as patch:
            patch.setattr(dp, "result_replay_allowed", lambda *_: False)
            assert reopened.get(pinned).status_code == 403
        monkeypatch.setenv("PRAMANYX_LOCAL_USER", "other-operator")
        actor = context.set_actor("other-operator")
        try:
            assert reopened.get(pinned).status_code == 404
        finally:
            context.reset_actor(actor)


def test_readers_keep_dated_value_after_null_and_loss_of_check(mart):
    key, change = mart
    original = release(key, dp.capture(*key, SPEC))
    pin = {"release_id": original["release_id"]}
    with consumer() as reader, consumer() as writer:
        before = reader.get(url(key)).json()
        change("UPDATE orders SET id=NULL, paid=500 WHERE id=2")
        bad = writer.post(url(key) + "/capture", json=SPEC.model_dump()).json()
        body = {"expected_revision": 1, "raw_id": bad["raw_id"]}
        failed = writer.post(url(key) + "/rebuild", json=body).json()
        assert checks(failed)["quality_fact_key"]["status"] == "fail"
        assert reader.get(url(key)).json() == before
        change("DROP TABLE buyers")
        unavailable = writer.post(url(key) + "/rebuild", json=body).json()
        assert checks(unavailable)["quality_access"]["status"] == "unavailable"
        assert failed["status"] == unavailable["status"] == "held"
        assert reader.get(url(key)).json() == reader.get(url(key), params=pin).json() == before
        assert reader.get(url(key) + "/history").json() == [unavailable, failed, original]


def test_replacement_with_duplicate_does_not_reuse_pooled_projection(mart, tmp_path):
    key, _ = mart
    raw = dp.capture(*key, SPEC)
    first = release(key, raw)
    before = dp.current(*key)
    replacement = tmp_path / "replacement.duckdb"
    with duckdb.connect(str(replacement)) as db:
        db.execute("""CREATE TABLE buyers(id VARCHAR);
            INSERT INTO buyers VALUES ('private-person'), ('NULL'), ('NULL');
            CREATE TABLE orders(id INTEGER, placed DATE, paid INTEGER, buyer VARCHAR);
            INSERT INTO orders VALUES (1,'2026-01-01',10,'private-person'), (2,'2026-01-01',20,'NULL')""")
    # Keep a real reader on the old file until the first live recheck completes.
    with incremental.open_source(key[0]) as previous:
        replacement.replace(tmp_path / "orders.duckdb")
        stale = release(key, raw, 1)
        assert stale["status"] == "held" and checks(stale)["quality_raw_version"]["status"] == "stale"
        if getattr(previous, "_pool_key", None):
            with pytest.raises(HTTPException) as busy:
                dp.capture(*key, SPEC)
            assert busy.value.status_code == 409
            assert dp.snapshots(*key) == [raw]
    recaptured = dp.capture(*key, SPEC)
    assert recaptured["dimension_count"] == 3
    held = release(key, recaptured, 1)
    assert held["status"] == "held"
    assert any(c["name"] == "duplicate_dimension_key" and c["violations"] == 1 for c in held["checks"])
    assert dp.current(*key) == dp.current(*key, release_id=first["release_id"]) == before


def test_duplicate_committed_while_quality_proofs_are_written(mart, monkeypatch):
    key, change = mart
    raw = dp.capture(*key, SPEC)
    release(key, raw)
    before = dp.current(*key)
    recording, resume = Event(), Event()
    record = product_release._record

    def pause(*args):
        measured = record(*args)
        recording.set()
        assert resume.wait(15)
        return measured

    monkeypatch.setattr(product_release, "_record", pause)
    with ThreadPoolExecutor(1) as workers:
        attempt = workers.submit(copy_context().run, release, key, raw, 1)
        try:
            assert recording.wait(15)
            change("INSERT INTO buyers VALUES ('NULL')")
        finally:
            resume.set()
        held = attempt.result()
    assert held["status"] == "held" and held["revision"] == 1
    assert dict(name="source_file", status="stale") in held["checks"]
    assert dp.current(*key) == before


@pytest.mark.parametrize("collated", ["orders", "buyers"])
def test_sql_equivalent_duplicate_blocks_full_and_partial(mart, tmp_path, collated):
    key, change = mart
    column = "buyer" if collated == "orders" else "id"
    change(f"ALTER TABLE {collated} ALTER COLUMN {column} TYPE VARCHAR COLLATE NOCASE")
    assert release(key, dp.capture(*key, SPEC))["status"] == "published"
    old = dp.current(*key)
    change("INSERT INTO buyers VALUES ('PRIVATE-PERSON')")
    with duckdb.connect(str(tmp_path / "orders.duckdb")) as db:
        assert db.execute("SELECT sum(paid) FROM orders JOIN buyers ON buyer=buyers.id").fetchone() == (40,)
    raw = dp.capture(*key, SPEC)
    for days in (None, ["2026-01-01"]):
        held = release(key, raw, 1, days=days)
        assert held["status"] == "held"
        assert next(c for c in held["checks"] if c["name"] == "duplicate_dimension_key") == dict(
            name="duplicate_dimension_key", violations=1, status="fail")
        assert dp.current(*key) == old


def test_repair_rechecks_untouched_days_original_evidence(mart):
    key, change = mart
    change("INSERT INTO orders VALUES (3, '2026-01-02', 7, 'NULL')")
    first = release(key, dp.capture(*key, SPEC))
    before = dp.current(*key)
    change("UPDATE orders SET paid=25 WHERE id=2")
    raw = dp.capture(*key, SPEC)
    with closing(sqlite3.connect(results._DB_PATH)) as db, db:
        proof = checks(first)["quality_dimension_key"]["check_id"]
        assert db.execute("DELETE FROM quality_results WHERE id=?", (proof,)).rowcount == 1
    held = release(key, raw, 1, days=["2026-01-01"])
    assert held["status"] == "held"
    assert checks(held)["quality_historical_evidence"]["status"] == "unavailable"
    assert dp.current(*key) == before
    assert release(key, raw, 1)["status"] == "published"


def test_read_never_substitutes_another_receipt(mart):
    key, change = mart
    first = release(key, dp.capture(*key, SPEC))
    before = dp.current(*key)
    change("UPDATE orders SET paid=25 WHERE id=2")
    second = release(key, dp.capture(*key, SPEC), 1)
    with runner.store() as db:
        db.execute("""UPDATE product_releases SET receipt=(
            SELECT receipt FROM product_releases WHERE release_id=?) WHERE release_id=?""",
                   (first["release_id"], second["release_id"]))
    with consumer() as reader:
        assert reader.get(url(key)).status_code == 503
        assert reader.get(url(key) + "/history").status_code == 503
        assert reader.get(url(key), params={"release_id": first["release_id"]}).json() == before


@pytest.mark.parametrize("abort", [True, False])
def test_independent_clients_read_during_uncommitted_refresh(mart, monkeypatch, abort):
    key, change = mart
    change("INSERT INTO orders VALUES (3, '2026-01-02', 7, 'NULL')")
    first = release(key, dp.capture(*key, SPEC))
    before = dp.current(*key)
    change("UPDATE orders SET paid=paid*2")
    new = dp.capture(*key, SPEC)
    inside, resume = Event(), Event()

    def pause():
        inside.set()
        if not resume.wait(15):
            raise TimeoutError
        return int(abort)

    connect = runner._connect

    def instrument(**kwargs):
        db = connect(**kwargs)
        db.create_function("pause_refresh", 0, pause)
        return db

    monkeypatch.setattr(runner, "_connect", instrument)
    with runner.store() as db:
        db.execute("""CREATE TRIGGER pause_receipt BEFORE INSERT ON product_releases
            WHEN NEW.published_revision=2 AND pause_refresh()
            BEGIN SELECT RAISE(ABORT, 'forced abort'); END""")
    with consumer() as a, consumer() as b, ThreadPoolExecutor(1) as workers:
        writer = workers.submit(copy_context().run, release, key, new, 1)
        try:
            assert inside.wait(15)
            assert a.get(url(key)).json() == b.get(url(key)).json() == before
            assert b.get(url(key) + "/history").json() == [first]
        finally:
            resume.set()
        if abort:
            with pytest.raises(sqlite3.IntegrityError, match="forced abort"):
                writer.result()
            assert a.get(url(key)).json() == before
            with runner.store() as db:
                assert db.execute("SELECT COUNT(*) FROM product_days").fetchone() == (2,)
                db.execute("DROP TRIGGER pause_receipt")
            result = release(key, new, 1)
        else:
            result = writer.result()
        assert result["revision"] == 2
        after = a.get(url(key)).json()
        assert [p["revenue"] for p in after["partitions"]] == ["60", "14"]
        assert b.get(url(key), params={"release_id": first["release_id"]}).json() == before


def test_two_real_checked_refreshes_have_one_winner(mart):
    key, change = mart
    first = release(key, dp.capture(*key, SPEC))
    change("UPDATE orders SET paid=paid*2")
    raw = dp.capture(*key, SPEC)
    ready = Barrier(2, timeout=15)

    def together(candidate):
        checked = GATE(candidate)
        ready.wait()
        return checked

    def write():
        try:
            return dp.rebuild(*key, raw["raw_id"], expected_revision=1, gate=together)["status"]
        except HTTPException as exc:
            assert exc.status_code == 409
            return "conflict"

    with ThreadPoolExecutor(2) as workers:
        jobs = [workers.submit(copy_context().run, write) for _ in range(2)]
        assert sorted(job.result() for job in jobs) == ["conflict", "published"]
    head = dp.current(*key)
    assert head["previous_release_id"] == first["release_id"]
    assert head["revision"] == 2 and len(dp.history(*key)) == 2


def _interrupt_publisher(key, raw, registry_path, quality_path):
    # Fresh interpreter. Exit from SQLite before the receipt can commit.
    from pramanyx.agent.bootstrap import register_agent_plugins

    register_agent_plugins()
    context.set_actor("release-operator")
    registry.REGISTRY_DB = registry_path
    results._DB_PATH = quality_path
    connect = runner._connect

    def instrument(**kwargs):
        db = connect(**kwargs)
        db.create_function("exit_writer", 0, lambda: os._exit(72))
        db.execute("""CREATE TEMP TRIGGER interrupt BEFORE INSERT ON product_releases
            WHEN NEW.published_revision=2 BEGIN SELECT exit_writer(); END""")
        return db

    runner._connect = instrument
    release(key, raw, 1)


def test_process_exit_after_days_before_receipt_leaves_retryable_head(mart):
    key, change = mart
    original = release(key, dp.capture(*key, SPEC))
    old = dp.current(*key)
    change("UPDATE orders SET paid=paid*3")
    new = dp.capture(*key, SPEC)
    child = multiprocessing.get_context("spawn").Process(
        target=_interrupt_publisher, args=(key, new, registry.REGISTRY_DB, results._DB_PATH))
    child.start()
    try:
        child.join(30)
        assert child.exitcode == 72
    finally:
        if child.is_alive():
            child.terminate()
            child.join()
        child.close()
    with consumer() as reader:
        assert reader.get(url(key)).json() == old
        assert reader.get(url(key) + "/history").json() == [original]
        with runner.store() as db:
            assert db.execute("SELECT COUNT(*) FROM product_days").fetchone() == (1,)
        assert release(key, new, 1)["revision"] == 2
        assert reader.get(url(key)).json()["partitions"][0]["revenue"] == "90"
