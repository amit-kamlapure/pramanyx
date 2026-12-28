"""Roadmap 27. Run with source/.venv/bin/python -B in a disposable source copy.

Only pramanyx/ and this script are needed. No application server or external source.
Emit JSON on stdout. A terminal job failure returns 1 even if its evidence checks pass.
PostgreSQL 18 needs permission to use shared memory.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path

BIN = Path("/Library/PostgreSQL/18/bin")
SCRIPT = Path(__file__).resolve()
METRIC = "SELECT SUM(amount) AS total FROM public.orders27"
PERSON = "worker27@example.invalid"


def offline(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto", "socket.bind"}:
        raise PermissionError("Offline drill. PostgreSQL uses libpq on a private Unix socket.")


def copy_code(root):
    # Some installation files (including metrics.instance.json) live under cwd.
    exclude = shutil.ignore_patterns("__pycache__", ".*", "*.db", "*.sqlite*", "*.pem", "*.key")

    def ignore(path, names):
        return exclude(path, names) | {name for name in names if (Path(path) / name).is_symlink()}

    shutil.copytree(SCRIPT.parents[1] / "pramanyx", root / "pramanyx", ignore=ignore)


@contextmanager
def cluster(root):
    data = root / "cluster"
    log = root / "server.log"
    subprocess.run([BIN / "initdb", "-D", data, "-U", "owner27", "--auth-local=trust",
                    "--auth-host=reject", "--no-locale", "-E", "UTF8"],
                   check=True, stdout=subprocess.DEVNULL)
    with (data / "postgresql.conf").open("a") as config:
        config.write(f"""
listen_addresses = ''
unix_socket_directories = '{root}'
unix_socket_permissions = 0700
port = 52927
log_timezone = 'UTC'
log_line_prefix = '%m [%p] %u %a '
""")
    ctl = [BIN / "pg_ctl", "-D", data, "-l", log, "-w"]
    subprocess.run([*ctl, "start"], check=True, stdout=subprocess.DEVNULL)
    try:
        yield log
    finally:
        subprocess.run([*ctl, "-m", "fast", "stop"], check=True, stdout=subprocess.DEVNULL)


def seed_source(stack):
    import psycopg2

    def connect(name):
        conn = stack.enter_context(closing(psycopg2.connect(dbname=name, user="owner27")))
        conn.autocommit = True
        return stack.enter_context(conn.cursor())

    admin = connect("postgres")
    admin.execute("SELECT current_setting('listen_addresses'), inet_server_addr(), version()")
    listen, address, version = admin.fetchone()
    assert listen == "" and address is None
    admin.execute("CREATE DATABASE warehouse27")
    admin.execute("CREATE DATABASE queue27")
    admin.execute("CREATE ROLE reader27 LOGIN")
    admin.execute("ALTER ROLE reader27 SET default_transaction_read_only = on")
    admin.execute("ALTER ROLE reader27 SET statement_timeout = '30s'")
    admin.execute("ALTER ROLE reader27 SET log_statement = 'all'")
    source = connect("warehouse27")
    # Record actual row visits in the server log even if the client disappears.
    # No product hooks. A lock on the third row lets us observe a read in progress.
    source.execute("""
        CREATE TABLE public.orders27 (n int, amount int);
        INSERT INTO public.orders27 VALUES (1,10),(2,20),(3,30);
        GRANT SELECT ON public.orders27 TO reader27;
        CREATE FUNCTION public.observe27(n int) RETURNS boolean LANGUAGE plpgsql AS $$
        BEGIN
          RAISE LOG 'visit27 %', n;
          IF n = 3 THEN
            PERFORM pg_advisory_xact_lock_shared(27);
            RAISE LOG 'passed27';
          END IF;
          RETURN true;
        END $$;
        ALTER TABLE public.orders27 ENABLE ROW LEVEL SECURITY;
        CREATE POLICY observe ON public.orders27 FOR SELECT TO reader27 USING (public.observe27(n));
    """)
    return source, version


def seed_product():
    from fastapi import Request
    from pramanyx.agent.bootstrap import register_agent_plugins
    from pramanyx.org.context import set_actor, set_user_id
    from pramanyx.rbac.store import assign_role
    from pramanyx.routers import cloud_workers as api
    from pramanyx.security.authz import resolve_principal
    from pramanyx.semantic.metrics import MetricDefinition, save_metric
    from pramanyx.workspace.context import set_workspace_id
    from pramanyx.workspace.store import ensure_default_workspace

    register_agent_plugins()
    ensure_default_workspace()
    assign_role("default", PERSON, "owner")
    request = Request({"type": "http", "path": "/cloud-workers/mydb",
                       "headers": [(b"x-pramanyx-org", b"default"), (b"x-pramanyx-user", PERSON.encode())]})
    request.state.principal = resolve_principal(request)
    set_actor(PERSON)
    set_user_id(PERSON)
    set_workspace_id("default")
    save_metric(MetricDefinition(name="total27", connection="mydb", schema_name="public",
                                 label="Orders 27", sql=METRIC, tables=["orders27"],
                                 status="approved", version=1, approved_by="fixture27"))
    auth = api._identity(request, "mydb")
    assert auth["verified_by"] == "proxy"
    return request, auth


def launch(stack, root, name):
    log = root / f"{name}.log"
    output = stack.enter_context(log.open("w"))
    process = subprocess.Popen([sys.executable, "-B", "-m", "pramanyx.cloud_workers"],
                               env=dict(os.environ, PGAPPNAME=name), stdout=output, stderr=output)

    def stop():
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()

    stack.callback(stop)
    return process, log


def wait(probe, workers, seconds=45):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        for process, log in workers.values():
            if process.poll() is not None:
                raise RuntimeError(log.read_text()[-2000:])
        found = probe()
        if found:
            return found
        time.sleep(.05)
    raise TimeoutError(probe.__name__)


def rehearse(stack, root, source, retries):
    from fastapi import Response
    from pramanyx.cloud_workers import queue, workload
    from pramanyx.db import admission
    from pramanyx.routers import cloud_workers as api

    request, auth = seed_product()
    owner = workload.owner(auth)

    def board():
        return api.WorkerBoard.model_validate(api.board(request, Response(), api._identity(request, "mydb")))

    def snapshot():
        return queue.dashboard(owner, auth, admin=True)

    initial = board()
    assert initial.shared and not initial.jobs and initial.used == initial.unit_micros == 0
    plan, = initial.plans
    workers = {name: launch(stack, root, name) for name in ("first27", "second27")}
    wait(lambda: snapshot()["online"] == 2, workers)
    online = snapshot()["workers"]
    ids = {}
    for name, (_, log) in workers.items():
        prefix = re.search(r"Metric worker (\w+) started", log.read_text())[1]
        ids[name], = [w["id"] for w in online if w["id"].startswith(prefix)]
    assert len(set(ids.values())) == 2
    body = api.WorkerRequest(request_id=uuid.uuid4().hex, plan=plan.id, samples=5, retries=retries, seconds=60)
    identifier = api.submit(body, auth)["id"]

    def job():
        row, = snapshot()["jobs"]
        assert row["id"] == identifier
        return row

    def three_saved():
        row = job()
        assert row["due"] is not None, row["events"]
        return len(row["samples"]) == 3

    wait(three_saved, workers)
    source.execute("SELECT pg_try_advisory_lock(27)")
    assert source.fetchone()[0]

    def blocked():
        source.execute("""
            SELECT pid, application_name, query, wait_event, query_start
              FROM pg_stat_activity WHERE usename = 'reader27' AND state = 'active'
               AND wait_event = 'advisory' AND pg_backend_pid() = ANY(pg_blocking_pids(pid))
        """)
        return source.fetchone()

    backend, killed, sql, event, started = wait(blocked, workers)
    before = job()
    assert before["worker"] == ids[killed] and before["attempt"] == 1
    assert len(before["samples"]) == before["dispatch"] == 3 and before["grant"]["reads"] == 4
    assert METRIC in sql
    lane, capacity = admission._scope("mydb")
    personal, quota = admission._personal(lane, capacity)

    def slots():
        # Observe only. locked_lane() would itself evict expired reservations.
        with admission.policy_store() as db, db:
            rows = db.execute("SELECT started, expires FROM read_slots WHERE lane=? ORDER BY ordinal",
                              (personal,)).fetchall()
            return [dict(started=bool(r[0]), expires=r[1]) for r in rows]

    admission_log = dict(workspace_capacity=capacity, personal_capacity=quota, before_loss=slots())
    victim, _ = workers.pop(killed)
    survivor, = workers
    loss_epoch = time.time()
    loss = time.monotonic()
    victim.kill()
    code = victim.wait(timeout=5)
    assert code == -signal.SIGKILL
    # Confirm the statement outlived its worker. Keep the first three values
    # distinguishable from fresh measurements taken after the lease expires.
    assert blocked()[:2] == (backend, killed)
    source.execute("SELECT pg_advisory_unlock(27)")
    assert source.fetchone()[0]
    source.execute("INSERT INTO public.orders27 VALUES (4,40)")
    elapsed = {}

    def recovered():
        row = job()
        if row["attempt"] == 2 and "waiting" not in admission_log:
            observed = slots()
            if any(not s["started"] for s in observed):
                admission_log["waiting"] = observed
        for key, seen in [("retrying", row["status"] == "Retrying"), ("takeover", row["attempt"] == 2),
                          ("next_checkpoint", len(row["samples"]) >= 4), ("terminal", row["due"] is None)]:
            if seen:
                elapsed.setdefault(key, round(time.monotonic() - loss, 3))
        return row if row["due"] is None else None

    final = wait(recovered, workers, seconds=90)
    admission_log["terminal"] = slots()
    completed = final["status"] == "Succeeded"
    last = final["attempt"]
    if not completed:
        assert retries == 1 and last == 2 and final["status"] == "Failed", final["events"]
        assert "Capacity or source temporarily unavailable" in final["events"][-1]["message"]
        assert admission_log["terminal"] == admission_log["before_loss"]
    assert final["due"] is None and final["dispatch"] is None
    assert final["worker"] == ids[survivor] and 2 <= last <= retries + 1 and final["retried"] == last - 1
    assert final["samples"][:3] == before["samples"]
    expected = [(1, "60")] * 3 + ([(last, "100")] * 2 if completed else [])
    assert [(r["attempt"], r["value"]) for r in final["samples"]] == expected
    assert any(e["message"].startswith("Worker lease expired.") for e in final["events"])
    assert len(elapsed) == (4 if completed else 3)
    result = board()
    visible, = result.jobs
    assert not visible.withheld and visible.model_dump()["samples"] == final["samples"]
    assert result.used == final["charged"] == 5 + 2 * (last - 1)
    assert final["grant"]["reads"] == (6 if completed else 4) and final["grant"]["spent_micros"] == 0
    return dict(job_id=identifier, status=final["status"], worker_ids=ids, retries=retries,
                personal_slots=admission_log, sample_interval_s=result.interval, attempt_timeout_s=body.seconds,
                pids={killed: victim.pid, survivor: workers[survivor][0].pid},
                loss=dict(worker=killed, exit_code=code, backend_pid=backend, query=sql, wait_event=event,
                          epoch_seconds=loss_epoch,
                          query_start=started.isoformat(), still_blocked_after_exit=True,
                          saved=before["samples"], lease_due=before["due"], heartbeat=before["heartbeat"]),
                observed_seconds_from_sigkill=elapsed, events=final["events"], samples=final["samples"],
                sample_count=len(visible.samples), hourly_reservations=result.used,
                grant_dispatches=final["grant"]["reads"], configured_unit_micros=result.unit_micros,
                grant_spent_micros=final["grant"]["spent_micros"], cost_usd=None,
                cost_basis="Unpriced local source. No provider bill or measured host cost.")


def verify_reads(result, lines):
    reads = []
    other = []
    active = {}
    for line in lines:
        match = re.search(r"\[(\d+)\] reader27 (\w+) LOG:  (.+)", line)
        assert match, line
        pid, name, message = match.groups()
        if message.startswith("statement: "):
            if METRIC not in message:
                other.append(message.removeprefix("statement: "))
                active.pop(pid, None)
                continue
            read = dict(at=line.split(" [")[0], backend_pid=int(pid), worker=name, rows=[])
            reads.append(read)
            active[pid] = read
        elif message.startswith("visit27 "):
            active[pid]["rows"].append(int(message.split()[-1]))
        elif message == "passed27":
            active[pid]["passed_barrier"] = True
    dispatches = [e for e in result["events"] if e["message"].startswith("Grant checked for sample")]
    assert len(reads) == len(dispatches) == result["grant_dispatches"]
    assert reads[3]["backend_pid"] == result["loss"]["backend_pid"]
    for read, event in zip(reads, dispatches, strict=True):
        assert result["worker_ids"][read["worker"]] == event["worker"]
        read.update(sample=int(event["message"].split()[-1].rstrip(".")), attempt=event["attempt"])
        assert read["rows"] == ([1, 2, 3] if read["attempt"] == 1 else [1, 2, 3, 4])
        assert read["passed_barrier"]
    positions = [r["sample"] for r in reads]
    assert positions == ([1, 2, 3, 4, 4, 5] if result["status"] == "Succeeded" else [1, 2, 3, 4])
    result.update(physical_metric_reads=len(reads), duplicate_reads=len(reads) - len(set(positions)),
                  metric_reads=reads, reader_statements=len(reads) + len(other), other_statements=other)


def run(root, retries):
    sys.addaudithook(offline)
    import pramanyx
    assert Path(pramanyx.__file__).resolve().parent == Path.cwd() / "pramanyx"
    with cluster(root) as log, ExitStack() as stack:
        source, version = seed_source(stack)
        try:
            result = rehearse(stack, root, source, retries)
        except Exception:
            for file in root.glob("*27.log"):
                print(file.read_text()[-1000:], file=sys.stderr)
            raise
    lines = [line for line in log.read_text().splitlines() if " reader27 " in line and "LOG:" in line]
    verify_reads(result, lines)
    modules = ("cloud_workers/__main__.py", "cloud_workers/queue.py", "cloud_workers/runner.py",
               "cloud_workers/workload.py", "db/admission.py", "db/lanes.py", "routers/cloud_workers.py")
    result.update(server=version, source_log=lines, tcp_listeners=False,
                  module_sha256={name: hashlib.sha256((root / "pramanyx" / name).read_bytes()).hexdigest()
                                 for name in modules})
    print(json.dumps(result, indent=2))
    return result["status"] == "Succeeded"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retries", type=int, choices=(1, 2), default=2)
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit("Assertions required")
    with tempfile.TemporaryDirectory(prefix="w27-", dir="/private/tmp") as folder:
        root = Path(folder)
        for name in ("home", "state", "tmp"):
            (root / name).mkdir()
        os.environ.clear()
        os.environ.update(
            HOME=str(root / "home"), TMPDIR=str(root / "tmp"), PATH="/usr/bin:/bin",
            PGHOST=folder, PGPORT="52927", PGPASSFILE=str(root / "no-password-file"), LC_ALL="C",
            PRAMANYX_SKIP_DOTENV="1", PRAMANYX_DISABLE_SCHEDULERS="1", PRAMANYX_EMBED_BACKEND="disabled",
            PRAMANYX_STATE_DIR=str(root / "state"), PRAMANYX_REQUIRE_IDENTITY="1",
            PRAMANYX_IDENTITY_FROM_PROXY="1", PRAMANYX_SECRET_KEY=base64.urlsafe_b64encode(os.urandom(32)).decode(),
            PRAMANYX_DB_URL="postgresql://owner27@/queue27",
            PRAMANYX_DEFAULT_POSTGRES_DSN="postgresql://reader27@/warehouse27",
        )
        copy_code(root)
        os.chdir(root)
        sys.path.insert(0, folder)
        try:
            passed = run(root, args.retries)
        finally:
            os.chdir(SCRIPT.parent)
        if not passed:
            raise SystemExit(1)
