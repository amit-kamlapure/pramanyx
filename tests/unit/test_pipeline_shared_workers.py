"""Synthetic process tests. PX_TEST_PG_BIN opts in to initdb, never to an existing server."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from contextlib import ExitStack
from pathlib import Path
from threading import Event
from urllib.parse import quote

import pytest
from cryptography.fernet import Fernet

from scripts.verify_pipeline_recovery import _race, offline, wait_until

DAYS = [f"2026-11-{d:02}" for d in range(1, 6)]
CHECKOUT = Path(__file__).resolve().parents[2]


@pytest.fixture
def installation(tmp_path):
    root = tmp_path.resolve()
    for name in ("home", "tmp", "data"):
        (root / name).mkdir()
    shutil.copytree(CHECKOUT / "pramanyx", root / "pramanyx", ignore=shutil.ignore_patterns(
        "__pycache__", "*.db*", "*.sqlite*", "*.duckdb*", ".env*"))
    (root / "scripts").mkdir()
    shutil.copy(CHECKOUT / "scripts/verify_pipeline_recovery.py", root / "scripts")
    env = dict(PATH=os.environ["PATH"], HOME=str(root / "home"), TMPDIR=str(root / "tmp"),
               PYTHONPATH=str(root), PYTHONDONTWRITEBYTECODE="1", PRAMANYX_STATE_DIR=str(root / "data"),
               PRAMANYX_LOCAL_USER="private-owner", PRAMANYX_SKIP_DOTENV="1",
               PRAMANYX_DISABLE_SCHEDULERS="1", PRAMANYX_EMBED_BACKEND="disabled",
               PRAMANYX_SECRET_KEY=Fernet.generate_key().decode(), PIPELINE_RECOVERY_ROOT=str(root),
               PRAMANYX_STORE_POOL_MAX="1")
    return root, env


@pytest.fixture
def postgres(installation):
    """Only a new cluster under pytest's root, on a private, short Unix socket path."""
    directory = os.getenv("PX_TEST_PG_BIN")
    if not directory or os.name != "posix":
        pytest.skip("Set PX_TEST_PG_BIN to an offline installation's PostgreSQL bin directory")
    binary = Path(directory).resolve()
    root, env = installation
    with tempfile.TemporaryDirectory(dir=root) as cluster:
        yield from _server(binary, root, env, Path(cluster))


def _server(binary, root, env, pg):
    clean = {k: env[k] for k in ("HOME", "PATH", "TMPDIR")}
    clean["LC_ALL"] = "C"
    subprocess.run([binary / "initdb", "-D", pg, "-U", "fixture", "--locale=C", "-E", "UTF8",
                    "--auth-local=trust", "--auth-host=reject", "--no-sync"],
                   cwd=root, env=clean, check=True, timeout=60, stdout=subprocess.DEVNULL)
    with tempfile.TemporaryDirectory(prefix="px13-", dir="/tmp") as socket, (root / "postgres.log").open("w") as log:
        server = subprocess.Popen([binary / "postgres", "-D", pg, "-h", "", "-k", socket,
                                   "-p", "25413", "-c", "shared_buffers=16MB"],
                                  cwd=root, env=clean, stdout=log, stderr=log)
        try:
            pid = pg / "postmaster.pid"
            wait_until(lambda: pid.exists() and pid.read_text().rstrip().endswith("ready"),
                       "fresh socket-only PostgreSQL", children=[server])
            env["PRAMANYX_DB_URL"] = f"postgresql://fixture@{quote(socket, safe='')}:25413/postgres"
            yield root, env
            assert '"SAVEPOINT" AS' not in (root / "postgres.log").read_text()
        finally:
            if server.poll() is None:
                server.send_signal(signal.SIGINT)
                server.wait(timeout=30)


def test_postgres_worker_loss_and_overdue_contention(postgres):
    root, env = postgres
    command = [sys.executable, str(root / "scripts/verify_pipeline_recovery.py")]
    result = _race(command, root, env)
    assert result["page_reads"] == 2 and result["workers"]["peer"]["locks"][0] is False
    assert result["before_cursor"] is None and result["cursor"] == "7"
    assert result["batches"] == len(result["receipts"]) == 1
    assert result["last_output"]["attempt"] == 2 and result["total"] == "25"
    subprocess.run([*command, "downstream"], cwd=root, env=env, timeout=120, check=True)
    downstream = json.loads((root / "downstream.json").read_text())
    assert downstream["recovered"] == result["last_output"]
    assert downstream["held"]["output"] == downstream["paused"]["output"] == downstream["initial"]["output"]
    assert downstream["fresh"]["values"] == [["7", "25"], ["8", "40"]]
    print(json.dumps(dict(result, downstream=downstream)))


def _concurrent_repair(root, env):
    command = [sys.executable, str(Path(__file__).resolve())]

    def local(role):
        return dict(env, PRAMANYX_AUTOMATIONS_DB=str(root / role / "automations.db"))

    blocked = subprocess.Popen([*command, "history"], env=local("history"), cwd=root)
    try:
        wait_until((root / "checked").exists, "historical quality checks", children=[blocked])
        subprocess.run([*command, "current"], env=local("current"), cwd=root, timeout=80, check=True)
        assert blocked.poll() is None
        (root / "resume").touch()
        assert blocked.wait(timeout=60) == 0
    finally:
        if blocked.poll() is None:
            blocked.kill()
            blocked.wait(timeout=10)
    assert not (root / "delivery").exists()
    print((root / "current.json").read_text(), (root / "history.json").read_text())


def test_shared_postgres_backfill_and_current_refresh(postgres):
    _concurrent_repair(*postgres)


def test_local_backfill_and_current_refresh(installation):
    _concurrent_repair(*installation)


def _review(key, raw, days, revision):
    from pramanyx.pipeline import partition_repair as repair

    request = repair.PlanRequest(raw_id=raw, days=days, expected_revision=revision)
    preview = repair.plan(*key, request)
    assert preview["delivery_suppressed"] and preview["alerts_suppressed"]
    return repair.RepairExecution(**request.model_dump(), plan_id=preview["plan_id"])


def _prepare():
    import duckdb
    from pramanyx.db import pool, registry
    from pramanyx.pipeline import data_product as dp
    from pramanyx.pipeline import incremental, runner
    from pramanyx.quality.product_release import gate

    source = str(Path("orders.duckdb").resolve())
    with duckdb.connect(source) as db:
        db.execute("CREATE TABLE products AS SELECT 1 AS sku")
        db.execute("CREATE TABLE orders(id INTEGER, sold DATE, amount DECIMAL(12,2), sku INTEGER)")
        db.executemany("INSERT INTO orders VALUES (?,?,?,1)", [(n, d, n) for n, d in enumerate(DAYS, 1)])
    cid = registry.add_connection("Private sales", "duckdb", source)
    owner = incremental.pipeline_scope(cid, None)
    key = (cid, owner, "daily")
    spec = dp.Definition(fact_table="main.orders", fact_key="id", day_column="sold", amount_column="amount",
                         foreign_key="sku", dimension_table="main.products", dimension_key="sku", metric="Sales")
    raw = dp.capture(*key, spec)["raw_id"]
    result = dp.rebuild(*key, raw, expected_revision=0, gate=gate)
    assert result["status"] == "published", result["checks"]
    initial = dp.current(*key)["partitions"]
    pool.evict_conn(cid)
    with duckdb.connect(source) as db:
        db.execute("UPDATE orders SET amount=amount+10 WHERE id>1")
    raw = dp.capture(*key, spec)["raw_id"]
    ids = []
    for n in range(runner.PER_TICK + 1):
        definition = incremental.PipelineDefinition(name=f"Feed {n}", table="main.orders",
                                                    key="id", measure="amount", mode="append")
        identifier = incremental.create(cid, definition, owner)["id"]
        start = incremental.PipelineStart(revision=0, generation=0, minutes=5, size=10)
        incremental.start(cid, identifier, start, owner)
        ids.append(identifier)
    Path("fixture.json").write_text(json.dumps([key, raw, ids, initial]))


def _publish(history):
    from fastapi import HTTPException
    from pramanyx.db.pool import evict_conn
    from pramanyx.org.context import set_actor
    from pramanyx.pipeline import data_product as dp
    from pramanyx.pipeline import partition_repair as repair
    from pramanyx.quality.product_release import gate
    from pramanyx.security.authz import local_operator

    set_actor(local_operator())
    key, raw, _, initial = json.loads(Path("fixture.json").read_text())
    review = _review(key, raw, DAYS[1:4] if history else DAYS[-1:], 1)

    def barrier(candidate):
        checks = gate(candidate)
        assert checks and all(c["status"] == "pass" for c in checks)
        evict_conn(key[0])
        Path("checked").touch()
        wait_until(Path("resume").exists, "current day committed", timeout=100)
        return checks

    if history:
        with pytest.raises(HTTPException) as conflict:
            repair.execute(*key, review, gate=barrier)
        assert conflict.value.status_code == 409
        previous = dp.current(*key)
        assert previous["revision"] == 2 and previous["partitions"][:-1] == initial[:-1]
        fresh = _review(key, raw, DAYS[1:4], 2)
        assert fresh.plan_id != review.plan_id
        review = fresh
    result = repair.execute(*key, review, gate=gate)
    assert result["status"] == "published" and result["days"] == review.days
    assert result["delivery_suppressed"] and result["alerts_suppressed"]
    head = dp.current(*key)
    parts = head["partitions"]
    assert len(dp.history(*key)) == head["revision"] == (3 if history else 2)
    assert parts[0] == initial[0] and parts[-1]["revenue"] == "15.00"
    if history:
        assert parts[-1] == previous["partitions"][-1]
        assert all(parts[i]["version"] != initial[i]["version"] for i in range(1, 4))
        assert [p["revenue"] for p in parts] == ["1.00", "12.00", "13.00", "14.00", "15.00"]
    return dict(pid=os.getpid(), revision=head["revision"], totals=[p["revenue"] for p in parts],
                versions=[p["version"] for p in parts], stale_rejected=history)


async def _scheduled(history):
    from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_EXECUTED
    from pramanyx.agent.bootstrap import register_agent_plugins
    from pramanyx.automations import engine
    from pramanyx.notifications import executor
    from pramanyx.org.context import set_actor
    from pramanyx.pipeline import incremental, runner
    from pramanyx.security.authz import local_operator

    def forbidden(*args, **kwargs):
        Path("delivery").touch()
        raise AssertionError("Unexpected delivery or automation")

    executor.fire_action = engine.claim_delivery = engine.run_automation = forbidden
    register_agent_plugins()
    set_actor(local_operator())
    scheduler = runner._scheduler()
    scheduler.start(paused=True)
    finished, output = Event(), {}

    def completed(event):
        if event.exception:
            finished.set()
            return
        output[event.job_id] = event.retval
        if history or runner._JOB in output:
            scheduler.pause()
        if "partition" in output and (history or runner._JOB in output):
            finished.set()

    scheduler.add_listener(completed, EVENT_JOB_ERROR | EVENT_JOB_EXECUTED)
    try:
        async with runner.lifespan(None):
            if history:
                _prepare()
                scheduler.pause_job(runner._JOB)
            key, _, ids, _ = json.loads(Path("fixture.json").read_text())
            with ExitStack() as leases:
                if history:
                    # An entire page belongs to another live worker.
                    for name in ids[:-1]:
                        assert leases.enter_context(runner.exclusive(key[1], name))
                scheduler.add_job(_publish, "date", args=[history], id="partition")
                scheduler.resume()
                assert finished.wait(130) and output.get("partition")
                report = output["partition"]
                if not history:
                    assert runner._JOB in output
                    states = [incremental.inspect(key[0], name, owner=key[1]) for name in ids]
                    assert all(s["revision"] == 0 and s["automation"]["tries"] == 0 for s in states[:-1])
                    live = states[-1]
                    assert live["revision"] == len(live["history"]) == 1
                    assert live["cursor"] == "5" and float(live["total"]) == 55
                    report.update(current_output=live["automation"]["last_output"], total=live["total"])
                Path("history.json" if history else "current.json").write_text(json.dumps(report))
    finally:
        scheduler.shutdown()


if __name__ == "__main__":
    if os.getenv("PIPELINE_RECOVERY_ROOT") != str(Path.cwd()) or sys.argv[1:] not in (["current"], ["history"]):
        raise SystemExit("Run through pytest with a disposable fixture")
    sys.addaudithook(offline)
    asyncio.run(_scheduled(sys.argv[1] == "history"))


def test_postgres_history_survives_failed_profile_and_new_process(postgres):
    """The optional profile insert must not lose the primary audit entry."""
    root, env = postgres
    write = """
import json
from pathlib import Path
from pramanyx.security.audit import AuditLogger, _connect
from pramanyx.org.context import set_actor
from pramanyx.workspace.context import set_workspace_id
from pramanyx.agent.bootstrap import register_agent_plugins
register_agent_plugins()
set_actor('reader')
set_workspace_id('default')
from pramanyx.db.registry import add_connection
pilot = add_connection("pilot", "duckdb", ":memory:", workspace_id="default")
def log(profile):
    return AuditLogger.log(connection_id=pilot, sql="SELECT 42", row_count=1,
                           hypothesis_id="query_workbench", profile=profile)
first = log('{"ms":12}')
# A real constraint error exercises ROLLBACK TO, unlike a Python validation error.
c = _connect()
try:
    c.execute("ALTER TABLE query_profiles ADD CONSTRAINT test_fail CHECK (telemetry <> 'fail')")
    c.commit()
finally:
    c.close()
second = log("fail")
third = log('{"ms":14}')
Path("history-ids.json").write_text(json.dumps([pilot, first, second, third]))
"""
    read = """
import json
from pathlib import Path
from pramanyx.security.audit import AuditLogger, _connect
from pramanyx.org.context import set_actor
from pramanyx.workspace.context import set_workspace_id
from pramanyx.agent.bootstrap import register_agent_plugins
register_agent_plugins()
set_actor('reader')
set_workspace_id('default')
pilot,a,b,c = json.loads(Path("history-ids.json").read_text())
db = _connect()
try:
    assert {r[0] for r in db.execute("SELECT id FROM audit_log WHERE connection_id=?", (pilot,))} == {a,b,c}
    assert {r[0] for r in db.execute("SELECT audit_id FROM query_profiles")} == {a,c}
finally:
    db.close()
for key,ms in [(a,12),(c,14)]:
    result = AuditLogger.query_history(pilot, run_id=key)["items"]
    assert len(result) == 1 and result[0]["profile"] == {"ms":ms}, result
set_workspace_id("different")
assert not AuditLogger.query_history(pilot)["items"]
print("Three audit entries, two profiles, no cross-workspace history after restart", flush=True)
"""
    for script in (write, read):
        subprocess.run([sys.executable, "-c", script], cwd=root, env=env, timeout=90, check=True)
