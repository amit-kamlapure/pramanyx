"""Durable queue consumers and their API lifespan."""
from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
import uuid
from contextlib import asynccontextmanager, contextmanager
from contextvars import Context

from fastapi import HTTPException

from pramanyx.cloud_workers import queue, workload
from pramanyx.db.errors import CONNECTION, TIMEOUT, classify_error

log = logging.getLogger(__name__)


class Lost(Exception):
    """No more reads or commits are allowed under this claim."""


class _FencedReader:
    """A guard can probe or retry after the first read. Fence each call."""

    def __init__(self, source, lease):
        self.source = source
        self.lease = lease

    def __getattr__(self, name):
        member = getattr(self.source, name)
        if not callable(member):
            return member

        def guarded(*args, **kwargs):
            self.lease.check()
            return member(*args, **kwargs)

        return guarded


class Lease:
    def __init__(self, claim, shutdown):
        self.claim = claim
        self.shutdown = shutdown
        self.done = threading.Event()
        self.lost = threading.Event()
        self.lock = threading.Lock()
        self.db = None
        self.expires = time.monotonic() + claim["spec"]["seconds"]

    def stopped(self):
        return self.lost.is_set() or self.shutdown.is_set() or time.monotonic() >= self.expires

    def check(self, *, heartbeat=False):
        verify = queue.renew if heartbeat else queue.may_read
        try:
            if not self.stopped() and verify(self.claim) and not self.stopped():
                return
        except Exception as exc:
            self.lost.set()
            raise Lost from exc
        self.lost.set()
        raise Lost

    def publish(self, index, value):
        # Serialize local loss with publication. The store still rechecks the
        # worker, attempt, lease, drain and sample index under the queue lock.
        with self.lock:
            if not self.stopped() and queue.checkpoint(self.claim, index, value):
                return
            raise Lost

    @contextmanager
    def watching(self, db):
        # Unbind under the same lock before returning the handle to its pool.
        with self.lock:
            self.db = db
        try:
            self.check()
            yield _FencedReader(db, self)
            self.check()
        finally:
            with self.lock:
                self.db = None

    def heartbeat(self):
        try:
            renew_at = time.monotonic() + queue.BEAT
            while not self.done.wait(0.25):
                if self.stopped():
                    raise Lost
                if time.monotonic() >= renew_at:
                    with self.lock:
                        self.check(heartbeat=True)
                    renew_at = time.monotonic() + queue.BEAT
        except Exception:
            self.lost.set()
            with self.lock:
                if self.db is not None:
                    self.db.interrupt()


def _execute(job, stop):
    lease = Lease(job, stop)
    thread = threading.Thread(target=lease.heartbeat, daemon=True, name="metric-lease")
    thread.start()
    try:
        start = len(job["samples"])
        for index in range(start, job["spec"]["samples"]):
            if index != start and lease.lost.wait(queue.SAMPLE_INTERVAL):
                raise Lost
            lease.check()
            value = workload.run(job, lease, index)
            lease.publish(index, value)
            if job.get("single"):
                break
    except Lost:
        # Never write a failure over the new owner's work. The due index
        # recovers expired attempts even if this process never returns.
        return
    except (PermissionError, HTTPException) as exc:
        if isinstance(exc, HTTPException) and exc.status_code == 429 and str(exc.detail).startswith("Daily "):
            queue.fail(job, "The organisation reached its daily read or estimated cost limit.")
        elif isinstance(exc, HTTPException) and exc.status_code in (429, 503):
            queue.fail(job, "Capacity or source temporarily unavailable.", retry=True)
        else:
            queue.fail(job, "The definition, source or operator permissions changed. Review before resubmitting.")
    except Exception as exc:
        if isinstance(exc, workload.TemporaryRead) or classify_error(exc) in (CONNECTION, TIMEOUT):
            queue.fail(job, "Source connection failed or timed out.", retry=True)
        else:
            log.warning("Metric job %s held (%s)", job["id"], type(exc).__name__)
            queue.fail(job, "Read withheld. Check the approved SQL, policies and single numeric result.")
    finally:
        lease.done.set()
        thread.join()


def serve(stop, local_owner=None):
    worker = uuid.uuid4().hex
    try:
        _consume(worker, stop, local_owner)
    finally:
        try:
            queue.depart(worker)
        except Exception:
            log.warning("Worker %s could not unregister. Its presence will expire.", worker[:10])


def _consume(worker, stop, local_owner):
    next_announcement = 0
    log.info("Metric worker %s started", worker[:10])
    while not stop.is_set():
        try:
            announce = time.monotonic() >= next_announcement
            if local_owner is not None and not local_development():
                return
            job = queue.claim(worker, announce, local_owner=local_owner)
            if announce:
                next_announcement = time.monotonic() + queue.BEAT
            if job:
                _execute(job, stop)
                continue
        except Exception as exc:
            log.warning("Worker %s could not reach queue (%s)", worker[:10], type(exc).__name__)
            stop.wait(queue.BEAT)
        stop.wait(1)


def _schedulers_disabled():
    disabled = os.getenv("PRAMANYX_DISABLE_SCHEDULERS", "").strip().lower()
    return disabled not in ("", "0", "no", "false")


def local_development():
    from pramanyx.cloud.boundary import hosted
    from pramanyx.db.backend import DB_URL_ENV, is_postgres
    from pramanyx.db.paths import state_dir
    from pramanyx.db.serving import serving_pid
    from pramanyx.security.authz import require_identity_enabled
    from pramanyx.security.exposure import bind_host, on_this_machine

    marker = state_dir() / ".cloud-organization"
    return (_schedulers_disabled() and not require_identity_enabled()
            and not os.getenv("VERCEL") and not hosted()
            and os.getenv("PRAMANYX_HOSTED", "").lower() in ("", "0", "false", "no")
            and os.getenv("PRAMANYX_DEPLOYMENT_ORG") is None
            and not marker.exists() and not marker.is_symlink()
            and not is_postgres() and not os.getenv(DB_URL_ENV)
            and on_this_machine(bind_host()) and serving_pid() == os.getpid())


class EmbeddedWorkers:
    """Owned by one API lifespan. Concurrent clicks share the same two slots."""

    def __init__(self):
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.threads = []

    def start(self, *, local_owner=None):
        count = 2 if local_owner is not None else 1
        with self.lock:
            if self.stop.is_set():
                raise HTTPException(503, "Workers are shutting down.")
            self.threads = [t for t in self.threads if t.is_alive()]
            while len(self.threads) < count:
                # A request that starts workers must not leak its identity
                # or workspace into their queue loop.
                thread = threading.Thread(target=Context().run, args=(serve, self.stop, local_owner),
                                          name="metric-worker", daemon=True)
                thread.start()
                self.threads.append(thread)
            return len(self.threads)

    def running(self):
        with self.lock:
            return sum(t.is_alive() for t in self.threads)

    def close(self):
        with self.lock:
            self.stop.set()
        for thread in self.threads:
            thread.join()


@asynccontextmanager
async def lifespan(app):
    pool = EmbeddedWorkers()
    try:
        if not os.getenv("VERCEL") and not _schedulers_disabled():
            pool.start()
        # ASGI copies this lifespan's state into its own requests. Overlapping
        # clients of the same app must never replace or close each other's pool.
        yield {"metric_workers": pool}
    finally:
        await asyncio.to_thread(pool.close)
