"""Optional single-host, multi-process API pool for PostgreSQL deployments.

Run with python -m pramanyx.elastic. Use an independent clock for scheduled work.
The supervisor owns the listening socket. Spawn (never fork a live DB connection).
Scale on concurrent admitted work, never on rejected or waiting requests.
"""
from __future__ import annotations

import argparse
import logging
import multiprocessing
import os
import signal
import socket
import time

log = logging.getLogger("pramanyx.elastic")


def _serve(sock, state, online, maximum):
    import uvicorn

    from pramanyx.api import app
    from pramanyx.db import admission

    async def tracked(scope, receive, send):
        if scope["type"] == "lifespan":
            return await app(scope, receive, send)
        state[2] += 1
        try:
            await app(scope, receive, send)
        finally:
            state[2] -= 1

    class Server(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            if self.started:
                state[0] = 1

    admission.pool = (state, online, maximum)
    server = Server(uvicorn.Config(tracked, timeout_graceful_shutdown=60))
    server.run(sockets=[sock])


def supervise(sock, options):
    ctx = multiprocessing.get_context("spawn")
    online = ctx.RawValue("i", 0)
    workers = {}
    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    idle_since = busy_since = None
    failures = 0
    next_start = 0
    try:
        while not stopping:
            now = time.monotonic()
            for child, (state, started, retiring) in list(workers.items()):
                if not child.is_alive():
                    child.join()
                    del workers[child]
                    if not retiring:
                        log.error("API worker exited with code %s", child.exitcode)
                        failures = failures + 1 if now - started < 60 else 1
                        if failures >= 5:
                            raise RuntimeError("Repeated worker failure. Inspect API startup logs.")
                        next_start = now + min(10, 2 ** (failures - 1))
                elif (not state[0] and now - started > 120) or (retiring and now - retiring > 70):
                    child.kill()
            ready = [s for s, _, retired in workers.values() if s[0] and not retired]
            online.value = len(ready)
            stable = len(ready) == len(workers) and bool(ready)
            active = sum(s[1] for s in ready)
            busy = stable and active >= len(ready) * options.reads_per_worker
            busy_since = (busy_since or now) if busy else None
            idle_since = (idle_since or now) if stable and not active else None
            if now >= next_start and (len(workers) < options.minimum or
                    (len(workers) < options.maximum and busy_since and now - busy_since >= 0.25)):
                # Single writer per cell. Readiness and active count come from this
                # worker's event loop. No process-shared mutex to strand on a crash.
                state = ctx.RawArray("i", 3)
                child = ctx.Process(target=_serve, args=(sock, state, online, options.maximum))
                child.start()
                workers[child] = (state, now, None)
                idle_since = busy_since = None
            elif idle_since and now - idle_since >= options.idle and len(workers) > options.minimum:
                child = next((p for p in reversed(workers) if workers[p][0][2] == 0), None)
                if child is None:
                    time.sleep(0.25)
                    continue
                state, started, _ = workers[child]
                workers[child] = (state, started, now)
                child.terminate()  # uvicorn drains active connections on SIGTERM
                idle_since = None
            time.sleep(0.05)
    finally:
        sock.close()
        for child in workers:
            if child.is_alive():
                child.terminate()
        deadline = time.monotonic() + 70
        for child in workers:
            child.join(timeout=max(0, deadline - time.monotonic()))
            if child.is_alive():
                child.kill()
                child.join()


def main():
    from pramanyx.db.backend import is_postgres

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--minimum", type=int, default=1)
    parser.add_argument("--maximum", type=int, default=4)
    parser.add_argument("--reads-per-worker", type=int, default=2)
    parser.add_argument("--idle", type=int, default=180, help="Seconds without admitted reads before retiring a worker")
    args = parser.parse_args()
    if not is_postgres() or os.name != "posix":
        parser.error("Use a POSIX host with PRAMANYX_DB_URL pointing to PostgreSQL.")
    if not 1 <= args.minimum <= args.maximum <= 64 or args.idle < 10 or args.reads_per_worker < 1:
        parser.error("Choose 1–64 workers, a positive read threshold and at least 10 idle seconds.")
    os.environ["PRAMANYX_DISABLE_SCHEDULERS"] = "1"
    with socket.create_server((args.host, args.port), backlog=2048) as listener:
        supervise(listener, args)


if __name__ == "__main__":
    main()
