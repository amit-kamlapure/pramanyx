"""Race isolated workers after a real DuckDB read, then consume the committed output offline."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

EXPECTED = [["7", "25", "25"]]


def offline(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
        raise PermissionError("This recovery check is offline")


def wait_until(predicate, description, *, children=(), timeout=60):
    deadline = time.monotonic() + timeout
    while not predicate():
        if any(p.poll() is not None for p in children) or time.monotonic() > deadline:
            raise RuntimeError(f"Waiting for {description} failed")
        time.sleep(.025)


async def worker(role):
    """Use only this process's paused scheduler. Invoke the registered tick explicitly."""
    sys.addaudithook(offline)
    import duckdb
    from pramanyx.agent.bootstrap import register_agent_plugins
    from pramanyx.db.registry import add_connection
    from pramanyx.org.context import set_actor
    from pramanyx.pipeline import incremental as pipeline, runner
    from pramanyx.security.authz import local_operator
    from pramanyx.workspace.store import ensure_default_workspace

    register_agent_plugins()
    set_actor(local_operator())
    first = role == "first"
    scheduler = runner._scheduler()
    scheduler.start(paused=True)
    try:
        async with runner.lifespan(None):
            tick = scheduler.get_job(runner._JOB).func
            if first:
                ensure_default_workspace()
                source = Path("synthetic.duckdb").resolve()
                with duckdb.connect(str(source)) as db:
                    db.execute("CREATE TABLE orders AS SELECT 7 AS id, 25 AS amount")
                conn = add_connection("Synthetic orders", "duckdb", str(source))
                owner = pipeline.pipeline_scope(conn, None)
                definition = pipeline.PipelineDefinition(name="Orders", table="main.orders",
                                                         key="id", measure="amount", mode="append")
                key = pipeline.create(conn, definition, owner)["id"]
                pipeline.start(conn, key, pipeline.PipelineStart(revision=0, generation=0, minutes=5, size=10), owner)
                Path("job.json").write_text(json.dumps([conn, key]))
            else:
                conn, key = json.loads(Path("job.json").read_text())
                owner = pipeline.pipeline_scope(conn, None)
                before = pipeline.inspect(conn, key, owner=owner)
                assert before["revision"] == before["batches"] == before["processed"] == 0
                assert before["cursor"] is None and before["total"] == "0" and before["history"] == []
                clock = before["automation"]
                assert clock["tries"] == 1 and clock["enabled"] and not clock["checked"]
                assert clock["last_output"] is None
                delay = clock["due"] - time.time()
                assert delay <= runner.retry_delay(1) + 1
                if delay > 0:
                    time.sleep(delay)

            read_page = pipeline._page
            reads = []

            def observed(*args):
                rows = read_page(*args)
                reads.append(rows)
                if first:
                    # No change to the application clock or commit path. Block on a
                    # parent-held pipe only after the complete page is validated.
                    Path("read.json").write_text(json.dumps(rows))
                    Path("ready").touch()
                    sys.stdin.buffer.read(1)
                    raise SystemExit("Parent closed the barrier without killing the worker")
                return rows

            pipeline._page = observed
            if not first:
                # The clock is still due after a process dies. A late poll
                # *before* death must lose even after the retry delay expires.
                locks = []
                exclusive = runner.exclusive

                @contextmanager
                def observe_lock(*args):
                    with exclusive(*args) as acquired:
                        locks.append(acquired)
                        yield acquired

                runner.exclusive = observe_lock
                if role == "peer":
                    tick()
                    assert locks == [False] and not reads
                    assert pipeline.inspect(conn, key, owner=owner) == before
                    Path("contended").touch()
                    wait_until(Path("killed").exists, "first worker termination")

                # Neither successor can enter dispatch until both ticks have
                # selected the same persisted due slot. Hold the winner until
                # the losing tick has returned, independent of CPU scheduling.
                other = "successor" if role == "peer" else "peer"
                dispatch = runner._dispatch
                selected = []

                def race(*args):
                    selected.append(args[-1])
                    Path(role + ".selected").touch()
                    wait_until(Path(other + ".selected").exists, "other worker selection")
                    dispatch(*args)

                def racing_page(*args):
                    rows = observed(*args)
                    wait_until(Path(other + ".finished").exists, "losing worker return")
                    return rows

                runner._dispatch = race
                pipeline._page = racing_page
            tick()
            if first:
                raise AssertionError("The scheduled worker never reached the read barrier")
            Path(role + ".finished").touch()
            wait_until(Path(other + ".finished").exists, "winning worker commit")
            assert selected == [clock["due"]]
            assert len(locks) == (2 if role == "peer" else 1)
            tick()  # A second poll before the next due time must have no effect.
            after = pipeline.inspect(conn, key, owner=owner)
            assert reads == ([EXPECTED] if locks[-1] else [])
            assert after["revision"] == after["batches"] == after["processed"] == 1
            assert after["cursor"] == "7" and after["total"] == "25" and after["status"] == "Caught up"
            assert len(after["history"]) == 1
            receipt = after["history"][0]
            assert receipt["automatic"] and receipt["attempt"] == 2 and receipt["count"] == 1
            assert receipt["revision"] == 1 and receipt["cursor"] == "7" and not receipt["error"]
            assert after["automation"]["tries"] == 0 and after["automation"]["checked"] == receipt["updated"]
            last = after["automation"]["last_output"]
            for field in ("revision", "cursor", "updated", "attempt", "automatic"):
                assert last[field] == receipt[field]
            assert after["automation"]["due"] > time.time()
            assert pipeline.output(conn, key, 1, owner) == EXPECTED
            with runner.store() as db:
                assert db.execute("SELECT COUNT(*) FROM incremental_attempts").fetchone()[0] == 1
            Path(role + ".json").write_text(json.dumps(dict(
                pid=os.getpid(), locks=locks, reads=len(reads), selected_due=selected[0],
                before_cursor=before["cursor"], cursor=after["cursor"],
                interrupted_attempt=clock["tries"], last_output=last, output=pipeline.output(conn, key, 1, owner),
                batches=after["batches"], total=after["total"], receipts=after["history"],
                generation=after["automation"]["generation"], checked=after["automation"]["checked"])))
    finally:
        scheduler.shutdown()


def _race(command, root, env):
    children = []
    with ExitStack() as stack:
        def start(role):
            # Distinct automation roots, same pipeline store and source.
            local = dict(env, PRAMANYX_AUTOMATIONS_DB=str(root / role / "automations.db"))
            child = stack.enter_context(subprocess.Popen(
                [*command, role], cwd=root, env=local, stdin=subprocess.PIPE))
            children.append(child)
            return child

        try:
            first = start("first")
            wait_until((root / "ready").exists, "first source read", children=children)
            assert json.loads((root / "read.json").read_text()) == EXPECTED
            peer = start("peer")
            wait_until((root / "contended").exists, "overdue contention", children=children)
            first.kill()
            first.wait(timeout=15)
            if os.name == "posix":
                assert first.returncode == -signal.SIGKILL
            (root / "killed").touch()
            successor = start("successor")
            for child in (successor, peer):
                if child.wait(timeout=90):
                    raise RuntimeError("Recovery process failed")
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()

    result = {}
    workers = {}
    for role in ("peer", "successor"):
        report = json.loads((root / (role + ".json")).read_text())
        workers[role] = {name: report.pop(name) for name in ("pid", "locks", "reads", "selected_due")}
        if result:
            assert report == result
        result = report
    assert sorted(w["reads"] for w in workers.values()) == [0, 1]
    assert len({w["selected_due"] for w in workers.values()}) == 1
    return dict(result, workers=workers, page_reads=1 + sum(w["reads"] for w in workers.values()))


def downstream():
    """A fresh process pulls the public output into a disposable downstream source."""
    sys.addaudithook(offline)
    from threading import Event
    from types import SimpleNamespace

    import duckdb
    from apscheduler.events import EVENT_JOB_EXECUTED, EVENT_JOB_ERROR
    from fastapi import FastAPI, Request
    from fastapi.testclient import TestClient

    from pramanyx.agent.bootstrap import register_agent_plugins
    from pramanyx.automations import operational
    from pramanyx.db.pool import evict_conn
    from pramanyx.db.registry import add_connection
    from pramanyx.org.context import set_actor
    from pramanyx.pipeline import incremental as pipeline, runner
    from pramanyx.security.authz import local_operator

    register_agent_plugins()
    logging.getLogger("httpx").setLevel(logging.WARNING)
    set_actor(local_operator())
    conn, key = json.loads(Path("job.json").read_text())
    upstream = f"/pipelines/{conn}/{key}"
    sink = str(Path("received.duckdb").resolve())
    with duckdb.connect(sink) as db:
        db.execute("""CREATE TABLE received (
            id INTEGER PRIMARY KEY, amount INTEGER, revision INTEGER, produced_at VARCHAR)""")
    target = add_connection("Synthetic downstream", "duckdb", sink)
    app = FastAPI()
    app.include_router(pipeline.router)
    scheduler = runner._scheduler()
    finished = Event()
    errors = []

    def completed(event):
        if event.job_id == runner._JOB:
            scheduler.pause()
            if event.exception:
                errors.append(event.exception)
            finished.set()

    def heartbeat():
        # Run the real registered interval job on its own scheduler thread.
        finished.clear()
        scheduler.resume()
        assert finished.wait(20) and not errors

    def poll_when_due():
        due = get(url)["automation"]["due"]
        assert due is not None and due - time.time() <= 3
        wait_until(lambda: time.time() >= due, "downstream poll", timeout=10)
        heartbeat()

    def get(url):
        response = client.get(url)
        response.raise_for_status()
        return response.json()

    def post(url, **body):
        response = client.post(url, json=body)
        response.raise_for_status()
        return response.json()

    def pull():
        # This transfer is the verification client, not a built-in subscription.
        # Read only the committed revision. The key constraint catches replays.
        state = get(upstream)
        output = state["automation"]["last_output"]
        rows = get(upstream + "/output/" + str(output["revision"]))
        assert state["status"] == "Caught up" and state["revision"] == output["revision"]
        evict_conn(target)
        with duckdb.connect(sink) as db:
            db.executemany("INSERT INTO received VALUES (?,?,?,?)", [
                (entity, amount, output["revision"], output["updated"]) for entity, amount, _ in rows])
        return output

    def observe():
        state = get(url)
        clock = state["automation"]
        last = clock["last_output"]
        values = get(url + "/values?revision=" + str(state["revision"]))
        receipt = next(r for r in state["history"] if r["revision"] == last["revision"])
        assert receipt["updated"] == last["updated"]
        assert get(url + "/output/" + str(last["revision"]))[-1][2] == state["total"]
        # Check the independent Schedules projection against the committed state.
        request = Request({"type": "http", "headers": [], "query_string": b""})
        item, = operational._pipelines(request, SimpleNamespace(connections={target: "Synthetic downstream"}))
        assert item["id"] == state["id"] and item["last_run_at"] == clock["checked"]
        assert item["last_status"] == f'{state["status"]} · Batch {state["batches"]} · checkpoint {state["cursor"]}'
        return dict(revision=state["revision"], generation=clock["generation"], checked=clock["checked"],
                    status=item["last_status"], schedule=item["state"], output=last, values=values)

    scheduler.start(paused=True)
    scheduler.add_listener(completed, EVENT_JOB_EXECUTED | EVENT_JOB_ERROR)
    release = Event()
    try:
        with TestClient(app) as client:
            assert [job.id for job in scheduler.get_jobs()] == [runner._JOB]
            recovered = pull()
            created = post(f"/pipelines/{target}", name="Received orders", table="main.received",
                           key="id", measure="amount", mode="snapshot")
            url = f'/pipelines/{target}/{created["id"]}'
            post(url + "/start", revision=0, generation=0, minutes=5, size=10, poll_seconds=2, ceiling=30)
            heartbeat()
            initial = observe()
            assert initial["values"] == [["7", "25"]] and initial["revision"] == 1
            assert initial["output"]["updated"] >= recovered["updated"]
            # Let the real poll become due, without modifying its clock.
            poll_when_due()
            idle = observe()
            assert idle["checked"] > initial["checked"] and idle["output"] == initial["output"]
            assert idle["values"] == initial["values"] and idle["revision"] == 1

            post(upstream + "/pause", generation=1)
            with duckdb.connect(str(Path("synthetic.duckdb").resolve())) as db:
                db.execute("INSERT INTO orders VALUES (8,40)")
            post(upstream + "/start", generation=2, revision=1, minutes=5, size=10)
            heartbeat()
            newer = pull()
            assert newer["revision"] == 2 and newer["cursor"] == "8"
            poll_when_due()
            held = observe()
            assert held["revision"] == 2 and held["schedule"] == "failed"
            assert held["values"] == initial["values"] and held["output"] == initial["output"]
            assert held["checked"] > newer["updated"] > held["output"]["updated"]
            assert get(url + "/output/2") == []
            assert client.get(url + "/values?revision=1").status_code == 409

            # Pause after a real read. The in-flight transaction must roll
            # back the tentative CDC index changes along with its receipt.
            read = Event()
            page = pipeline._page

            def barrier(*args):
                rows = page(*args)
                if args[1] == target and rows:
                    read.set()
                    if not release.wait(20):
                        raise TimeoutError("Pause not observed")
                return rows

            pipeline._page = barrier
            post(url + "/start", generation=1, revision=2, minutes=5, size=10)
            finished.clear()
            scheduler.resume()
            try:
                assert read.wait(20)
                post(url + "/pause", generation=2)
            finally:
                release.set()
                pipeline._page = page
            assert finished.wait(20) and not errors
            paused = observe()
            assert paused["generation"] == 3 and paused["revision"] == 2
            assert paused["values"] == held["values"] and paused["output"] == held["output"]
            assert paused["checked"] == held["checked"] and client.get(url + "/output/3").status_code == 404
            post(url + "/start", generation=3, revision=2, minutes=5, size=10)
            heartbeat()
            fresh = observe()
            assert fresh["revision"] == fresh["output"]["revision"] == 3 and fresh["schedule"] == "on"
            assert fresh["output"]["updated"] > held["checked"]
            assert fresh["values"] == [["7", "25"], ["8", "40"]]
            assert get(url + "/output/3") == [["8", "40", "65", "8", "Insert"]]
            assert client.get(url + "/values?revision=2").status_code == 409
            assert len(get(url)["history"]) == 3
            evict_conn(target)
            with duckdb.connect(sink) as db:
                versions = db.execute("SELECT revision,produced_at FROM received ORDER BY id").fetchall()
            assert versions == [(1, recovered["updated"]), (2, newer["updated"])]
            Path("downstream.json").write_text(json.dumps(dict(
                recovered=recovered, newer=newer, initial=initial, idle=idle, held=held, paused=paused, fresh=fresh)))
    finally:
        release.set()
        scheduler.shutdown()
        evict_conn(conn)
        evict_conn(target)


def verify():
    from cryptography.fernet import Fernet

    checkout = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="pipeline-recovery-") as tmp:
        root = Path(tmp).resolve()
        for folder in ("home", "data", "tmp"):
            (root / folder).mkdir()
        # Some stores resolve relative to the installed package, others to cwd.
        shutil.copytree(checkout / "pramanyx", root / "pramanyx", ignore=shutil.ignore_patterns(
            "__pycache__", "*.sqlite*", "*.duckdb*", "*.db*", ".env*"))
        env = dict(PATH=os.environ["PATH"], PYTHONPATH=str(root), HOME=str(root / "home"),
                   TMPDIR=str(root / "tmp"), PRAMANYX_STATE_DIR=str(root / "data"),
                   PRAMANYX_LOCAL_USER="synthetic-operator", PRAMANYX_SKIP_DOTENV="1",
                   PRAMANYX_DISABLE_SCHEDULERS="1", PRAMANYX_EMBED_BACKEND="disabled",
                   PRAMANYX_SECRET_KEY=Fernet.generate_key().decode(), PIPELINE_RECOVERY_ROOT=str(root))
        command = [sys.executable, str(Path(__file__).resolve())]
        result = _race(command, root, env)
        subprocess.run([*command, "downstream"], env=env, cwd=root, timeout=120, check=True, stdout=sys.stderr)
        result["downstream"] = json.loads((root / "downstream.json").read_text())
        assert result["downstream"]["recovered"] == result["last_output"]
        return result


if __name__ == "__main__":
    if len(sys.argv) == 1:
        print(json.dumps(verify(), indent=2))
    elif sys.argv[1] == "downstream" and os.getenv("PIPELINE_RECOVERY_ROOT") == str(Path.cwd()):
        downstream()
    elif sys.argv[1] in {"first", "peer", "successor"} and os.getenv("PIPELINE_RECOVERY_ROOT") == str(Path.cwd()):
        asyncio.run(worker(sys.argv[1]))
    else:
        raise SystemExit("Run without arguments to create an isolated fixture")
