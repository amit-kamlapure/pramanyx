"""K1 — user-initiated jobs are bounded by PRAMANYX_MAX_CONCURRENT_JOBS so a
/investigate loop can't exhaust the single process (AUDIT_2026-06-27.md #4).
Background explorers are exempt (idempotency-bounded per connection) and must
still run while user jobs are saturated.

No pytest-asyncio in the env — drive the kernel inside asyncio.run.
"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from pramanyx.kernel.jobs import JobKernel, JobState


@pytest.fixture()
def ledger(tmp_path):
    from pramanyx.kernel.ledger import Ledger
    return Ledger(tmp_path / "system.db")


def run(coro):
    return asyncio.run(coro)


def test_concurrent_keyed_admission(tmp_path):
    from pramanyx.kernel.ledger import Ledger

    workers = [Ledger(tmp_path / "system.db") for _ in range(8)]
    ready = Barrier(len(workers))

    def submit(i):
        ready.wait(timeout=5)
        return workers[i].job_insert({
            "id": str(i), "kind": "investigation", "state": JobState.PENDING,
            "created_at": "2026-12-15", "attempt": 1, "idempotency_key": "daily",
        }, deduplicate_states=JobState.ACTIVE)

    with ThreadPoolExecutor(len(workers)) as pool:
        ids = list(pool.map(submit, range(len(workers))))
    assert len(set(ids)) == 1
    assert len(workers[0].jobs_where()) == 1


def test_key_is_local_to_org_and_reusable_after_completion(ledger):
    async def main():
        k = JobKernel(ledger)

        async def submit(org):
            return await k.submit("investigation", lambda: asyncio.sleep(0),
                                  org_id=org, idempotency_key="daily")

        a = await submit("a")
        assert await submit("a") == a
        b = await submit("b")
        assert b != a
        await asyncio.gather(*k._tasks.values())
        assert await submit("a") != a
        await asyncio.gather(*k._tasks.values())
    run(main())


def test_peer_boot_and_cancel_while_queued(ledger, monkeypatch):
    monkeypatch.setenv("PRAMANYX_MAX_CONCURRENT_JOBS", "1")
    monkeypatch.setattr("pramanyx.kernel.jobs._HEARTBEAT_SECONDS", 0.02)

    async def main():
        owner, peer = JobKernel(ledger), JobKernel(ledger)
        release = asyncio.Event()
        ran, finished = [], []

        async def work():
            ran.append(True)

        await owner.submit("investigation", release.wait)
        jid = await owner.submit("investigation", work, on_finish=lambda _, s: finished.append(s))
        first = ledger.job_get(jid)["heartbeat_at"]
        async with asyncio.timeout(3):
            while ledger.job_get(jid)["heartbeat_at"] == first:
                await asyncio.sleep(0.01)
        peer.boot_recovery()
        assert ledger.job_get(jid)["state"] == JobState.PENDING
        assert peer.cancel(jid)
        release.set()
        await asyncio.gather(*owner._tasks.values(), return_exceptions=True)
        assert not ran and finished == [JobState.CANCELLED]
        assert not owner._tasks
    run(main())


def test_recovery_rechecks_lease_and_only_one_peer_resumes(ledger, monkeypatch):
    for jid in ("renewed", "lost"):
        ledger.job_insert({"id": jid, "kind": "exploration", "state": JobState.RUNNING,
                           "created_at": "2000-01-01", "heartbeat_at": "2000-01-01", "attempt": 1})
    snapshot = ledger.jobs_where()
    monkeypatch.setattr(ledger, "active_jobs", lambda states: iter(snapshot))
    ledger.job_update("renewed", heartbeat_at="2099-01-01")
    assert [j["id"] for j in JobKernel(ledger).boot_recovery()] == ["lost"]
    assert JobKernel(ledger).boot_recovery() == []
    assert ledger.job_get("renewed")["state"] == JobState.RUNNING
    assert len(ledger.events(kind="job.orphaned")) == 1


def test_scope_cancel_visits_every_page_once(ledger):
    for i in range(503):
        ledger.job_insert({"id": str(i), "kind": "investigation", "state": JobState.PENDING,
                           "conn_id": "c", "canvas_id": "board", "attempt": 1, "created_at": "2000-01-01"})
    assert JobKernel(ledger).cancel_scope(conn_id="c") == 503
    assert not ledger.jobs_where(states=list(JobState.ACTIVE))


def test_bounded_kind_respects_the_cap(ledger, monkeypatch):
    monkeypatch.setenv("PRAMANYX_MAX_CONCURRENT_JOBS", "2")

    async def main():
        k = JobKernel(ledger)
        release = asyncio.Event()
        running = []

        def make_work(i):
            async def work():
                running.append(i)
                await release.wait()
            return work

        ids = [await k.submit("investigation", make_work(i), conn_id=f"c{i}") for i in range(5)]
        # Let the loop schedule the gated tasks.
        await asyncio.sleep(0.05)
        # Only the cap may be RUNNING; the rest sit PENDING behind the semaphore.
        assert len(running) == 2
        states = [ledger.job_get(j)["state"] for j in ids]
        assert states.count(JobState.RUNNING) == 2
        assert states.count(JobState.PENDING) == 3

        release.set()
        for j in ids:
            while j in k._tasks:
                await asyncio.sleep(0.01)
        return ids

    ids = run(main())
    assert all(ledger.job_get(j)["state"] == JobState.SUCCEEDED for j in ids)


def test_exploration_is_exempt_from_the_cap(ledger, monkeypatch):
    monkeypatch.setenv("PRAMANYX_MAX_CONCURRENT_JOBS", "1")

    async def main():
        k = JobKernel(ledger)
        release = asyncio.Event()
        running = []

        def make_work(i):
            async def work():
                running.append(i)
                await release.wait()
            return work

        # Distinct idempotency keys so they don't collapse into one job.
        for i in range(4):
            await k.submit("exploration", make_work(i), conn_id=f"c{i}",
                           idempotency_key=f"explore:{i}")
        await asyncio.sleep(0.05)
        # All four run despite the cap of 1 — exploration is unbounded.
        assert len(running) == 4
        release.set()
        while k._tasks:
            await asyncio.sleep(0.01)

    run(main())


def test_queued_job_cancel_closes_the_row(ledger, monkeypatch):
    monkeypatch.setenv("PRAMANYX_MAX_CONCURRENT_JOBS", "1")

    async def main():
        k = JobKernel(ledger)
        release = asyncio.Event()

        async def blocker():
            await release.wait()

        running_id = await k.submit("investigation", blocker, conn_id="c0")
        queued_id = await k.submit("investigation", blocker, conn_id="c1")
        await asyncio.sleep(0.05)
        assert ledger.job_get(queued_id)["state"] == JobState.PENDING

        # Cancel the still-queued job — it must reach a terminal state, not leak.
        k.cancel(queued_id)
        await asyncio.sleep(0.02)
        assert ledger.job_get(queued_id)["state"] == JobState.CANCELLED

        release.set()
        while k._tasks:
            await asyncio.sleep(0.01)
        return running_id

    rid = run(main())
    assert ledger.job_get(rid)["state"] == JobState.SUCCEEDED


def test_default_cap_when_env_unset(monkeypatch):
    monkeypatch.delenv("PRAMANYX_MAX_CONCURRENT_JOBS", raising=False)
    from pramanyx.kernel.jobs import _max_concurrent_jobs
    assert _max_concurrent_jobs() == 8
