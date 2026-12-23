"""Bounded local fan-out on a saved metric receipt. No source access in workers.

The API is the broker. Each private channel is assigned one partition per pass.
Two partitions deliberately reuse numeric IDs. The second pass redelivers the
same events to the opposite processes, as after losing the first acknowledgments.
Only the aggregate receipt persists. The identity and action ledgers are trial-local.
"""
from __future__ import annotations

import json
import os
import sys
import time
from decimal import Decimal


def _consume():
    print(os.getpid(), flush=True)
    for line in sys.stdin:
        event = json.loads(line)
        woke = time.monotonic_ns()
        # Recompute on every delivery, including a retry on the other process.
        peak = str(max(map(Decimal, event["values"])))
        scope, number = event["key"]
        print(json.dumps(dict(key=[scope, number], peak=peak, woke=woke,
                              probe=[1 - scope, number])), flush=True)
    print(time.process_time_ns(), flush=True)


if __name__ == "__main__":
    _consume()
    sys.exit(0)


import socket
import subprocess
import tempfile
import threading
from contextlib import ExitStack, contextmanager
from pathlib import Path

from fastapi import HTTPException

from pramanyx.cloud_workers import queue, workload
from pramanyx.cloud_workers.studio import validated_job_source

# Initial dormant IDs -> activation stride within each partition.
TIERS = {256: 8, 2048: 8, 16384: 8, 1_000_000: 500}
_slot = threading.Lock()


@contextmanager
def _process():
    # Separate working directories, no inherited API environment or app imports.
    with tempfile.TemporaryDirectory() as root, ExitStack() as stack:
        parent, child = socket.socketpair()
        stack.enter_context(parent)
        stack.enter_context(child)
        parent.settimeout(4)
        worker = subprocess.Popen(
            [sys.executable, "-I", "-S", "-B", str(Path(__file__).resolve())],
            cwd=root, stdin=child, stdout=child, stderr=subprocess.DEVNULL, env={}, close_fds=True,
        )
        child.close()
        try:
            reader = stack.enter_context(parent.makefile("r", encoding="ascii"))
            yield worker, parent, reader
            worker.wait(timeout=2)
            if worker.returncode:
                raise ValueError("worker failed")
        finally:
            if worker.poll() is None:
                worker.kill()
                worker.wait()


class _Broker:
    def __init__(self, size, values):
        # Contiguous IDs in two disjoint partitions. One state byte per ID,
        # initially dormant. Only awakened IDs need action records.
        self.registry = (bytearray(size // 2), bytearray(size // 2))
        self.values = values
        self.actions = {}
        self.blocked = self.replays = 0

    def read(self, assigned, key):
        lane, number = key
        if lane != assigned or lane not in (0, 1):
            return None
        if not 0 <= number < len(self.registry[lane]) or not self.registry[lane][number]:
            return None
        return self.values

    def publish(self, assigned, key, peak):
        if self.read(assigned, key) is None:
            return False
        if key in self.actions:
            if self.actions[key] != peak:
                raise ValueError("inconsistent retry")
            self.replays += 1
            return False
        self.actions[key] = peak
        return True


def _measure(size, stride, values):
    broker_start = time.thread_time_ns()
    broker = _Broker(size, values)
    dormant = sum(lane.count(0) for lane in broker.registry)
    numbers = range(0, size // 2, stride)
    latency = []
    commits = []
    expected = str(max(map(Decimal, values)))
    with ExitStack() as stack:
        processes = [stack.enter_context(_process()) for _ in range(2)]
        pids = [int(reader.readline()) for _, _, reader in processes]
        if len(set(pids)) != 2 or any(pid != p.pid for pid, (p, _, _) in zip(pids, processes)):
            raise ValueError("missing process")
        start = time.monotonic_ns()
        for i in numbers:
            for lane in range(2):
                broker.registry[lane][i] = 1
        for retry in (0, 1):
            for i in numbers:
                if time.monotonic_ns() - start > 10_000_000_000:
                    raise TimeoutError
                # Both requests are in flight before collecting either result.
                for index, (_, channel, _) in enumerate(processes):
                    lane = index ^ retry
                    key = lane, i
                    payload = dict(key=key, values=broker.read(lane, key))
                    channel.sendall((json.dumps(payload) + "\n").encode())
                for index, (_, _, reader) in enumerate(processes):
                    result = json.loads(reader.readline())
                    lane = index ^ retry
                    key, other = tuple(result["key"]), tuple(result["probe"])
                    if key != (lane, i) or other != (1 - lane, i) or result["peak"] != expected:
                        raise ValueError("invalid response")
                    if not retry:
                        latency.append(result["woke"] - start)
                        # Probe a live, same-number identity via the actual dispatch
                        # and commit gates, with the channel's original authority.
                        if broker.read(lane, other) is None and not broker.publish(lane, other, expected):
                            broker.blocked += 1
                    if broker.publish(lane, key, result["peak"]):
                        commits.append(key)
        elapsed = time.monotonic_ns() - start
        for _, channel, _ in processes:
            channel.shutdown(socket.SHUT_WR)
        cpu = sum(int(reader.readline()) for _, _, reader in processes)

    latency.sort()
    unique = set(commits)
    remaining = sum(lane.count(0) for lane in broker.registry)
    if (dormant != size or len(unique) != dormant - remaining or min(latency) < 0
            or len(latency) != len(unique) or len(unique) != 2 * len(numbers)):
        raise ValueError("incomplete trial")
    broker_cpu = time.thread_time_ns() - broker_start
    return dict(identities=dormant, dormant=remaining, wakes=len(latency), processes=pids,
                state_bytes=sum(map(len, broker.registry)), broker_ms=broker_cpu / 1e6,
                p50_ms=latency[(len(latency) - 1) // 2] / 1e6,
                p95_ms=latency[(95 * len(latency) - 1) // 100] / 1e6,
                wall_ms=elapsed / 1e6, cpu_ms=cpu / 1e6,
                actions=len(commits), duplicates=len(commits) - len(unique),
                suppressed=broker.replays, blocked=broker.blocked, peak=expected)


def _receipt(db, auth, identifier):
    job = queue._find(db, identifier)
    source = validated_job_source(job, auth)
    grant = job.get("grant")
    if not grant or any(grant.get(k) != v for k, v in queue._binding(auth, job["spec"]).items()):
        raise HTTPException(409, "A matching read grant is required.")
    return job, queue.content_hash(source, grant, job["events"])


def trial(auth, identifier, tools, run=False):
    if "agentic-ops" not in tools:
        raise HTTPException(403, "Agent Ops access required.")
    with queue._transaction() as (db, _):
        job, source = _receipt(db, auth, identifier)
    plan = job["spec"]["plan"]
    workload.require_plan(auth, plan)
    prior = job.get("scale_trial")
    if not run:
        if prior and prior["source"] != source:
            raise HTTPException(409, "The source receipt changed. Run a new trial.")
        return {"report": prior}

    if not _slot.acquire(blocking=False):
        raise HTTPException(429, "A local scale trial is already running.")
    try:
        values = [s["value"] for s in job["samples"]]
        try:
            rows = [_measure(size, stride, values) for size, stride in TIERS.items()]
        except (OSError, ValueError, ArithmeticError, subprocess.SubprocessError) as exc:
            raise HTTPException(409, "Local processes did not finish. No new report saved.") from exc

        # Keep the queue transaction short. Recheck the plan, grant and source,
        # merging with the latest job so concurrent studio changes survive.
        workload.require_plan(auth, plan)
        grant = job["grant"]
        claimed = next((e["at"] for e in job["events"] if e["status"] == "Running"), None)
        with queue._transaction() as (db, now):
            saved, current = _receipt(db, auth, identifier)
            if current != source or saved.get("scale_trial") != prior:
                raise HTTPException(409, "Receipt changed during trial. Reopen the job.")
            report = dict(source=source, at=now, rows=rows, reads=grant["reads"],
                          spent_micros=grant["spent_micros"] if grant["limit_micros"] is not None else None,
                          claim_s=None if claimed is None else claimed - job["created"],
                          finish_s=job["events"][-1]["at"] - job["created"])
            saved["scale_trial"] = report
            queue._save(db, saved)
        return {"report": report}
    finally:
        _slot.release()
