"""A stalled event loop cannot turn pending admission into a failed or duplicate send."""
import asyncio
from types import SimpleNamespace

from pramanyx.automations import scheduler
from pramanyx.kernel import jobs


def test_stalled_loop_deduplicates_pending_and_accepts_other_clocks(monkeypatch):
    async def scenario():
        loop = asyncio.get_running_loop()
        monkeypatch.setattr(jobs, "_main_loop", loop)
        ran = []
        admitted = []

        async def submit(kind, coro, **kwargs):
            admitted.append(kwargs["idempotency_key"])
            await coro()
            return "job"

        monkeypatch.setattr(jobs, "kernel", lambda: SimpleNamespace(submit=submit, _tasks={}))

        def offer(key):
            return jobs.submit_background_tick("automation", lambda: ran.append(key),
                                               idempotency_key=key, defer=True, timeout=0)

        # No yield to the loop until after a second heartbeat.
        first = offer("a")
        assert first is offer("a")
        second = offer("b")
        assert not ran and not admitted
        assert await asyncio.wrap_future(first) == "job"
        assert await asyncio.wrap_future(second) == "job"
        assert sorted(ran) == sorted(admitted) == ["a", "b"]
        assert await asyncio.wrap_future(offer("a")) == "job"
        assert ran.count("a") == 2
        assert not jobs._pending_ticks

    asyncio.run(scenario())


def test_admission_error_is_visible_and_releases_key(monkeypatch, caplog):
    async def scenario():
        monkeypatch.setattr(jobs, "_main_loop", asyncio.get_running_loop())

        async def submit(kind, coro, **kwargs):
            raise RuntimeError("store unavailable")

        monkeypatch.setattr(jobs, "kernel", lambda: SimpleNamespace(submit=submit))
        pending = jobs.submit_background_tick("automation", lambda: None,
                                              defer=True, idempotency_key="automation:test")
        await asyncio.gather(asyncio.wrap_future(pending), return_exceptions=True)
        assert "automation:test failed (RuntimeError)" in caplog.text
        assert not jobs._pending_ticks

    asyncio.run(scenario())


def test_shutdown_drains_local_execution_and_declines_late_offers(monkeypatch):
    async def scenario():
        monkeypatch.setattr(jobs, "_main_loop", asyncio.get_running_loop())
        monkeypatch.setattr(jobs, "_closing_loop", None)
        gate = asyncio.Event()
        started = asyncio.Event()
        tasks = {}

        async def submit(kind, coro, **kwargs):
            tasks["local"] = asyncio.create_task(gate.wait())
            started.set()
            return "local"

        monkeypatch.setattr(jobs, "kernel", lambda: SimpleNamespace(submit=submit, _tasks=tasks))

        def offer():
            return jobs.submit_background_tick("automation", lambda: None,
                                               defer=True, idempotency_key="a")

        first = offer()
        await started.wait()
        await jobs.drain_background_ticks(timeout=0)
        assert offer().cancelled()
        assert not first.done() and not tasks["local"].done()
        gate.set()
        await jobs.drain_background_ticks()
        assert first.result(timeout=0) == "local"
        assert not jobs._pending_ticks

    asyncio.run(scenario())


def test_queued_target_is_refreshed_and_cannot_follow_a_scope_change(monkeypatch):
    old = SimpleNamespace(id="a", conn_id="c", workspace_id="w", enabled=True)
    current = SimpleNamespace(**vars(old))
    monkeypatch.setattr("pramanyx.automations.store.get_automation", lambda key: current)
    assert scheduler._current_tick_target(old) is current
    current.enabled = False
    assert scheduler._current_tick_target(old) is None
    current.enabled = True
    current.workspace_id = "other"
    assert scheduler._current_tick_target(old) is None
    monkeypatch.setattr("pramanyx.automations.store.get_automation", lambda key: None)
    assert scheduler._current_tick_target(old) is None


def test_monitor_disabled_during_admission_is_skipped(monkeypatch):
    from pramanyx.automations.adopt import monitor_as_automation

    monitor = SimpleNamespace(id="m", conn_id="c", name="Sales", check_cron="0 9 * * *", enabled=True)
    old = monitor_as_automation(monitor)
    monkeypatch.setattr("pramanyx.monitors.store.get_monitor", lambda key: monitor)
    assert scheduler._current_tick_target(old).enabled
    monitor.enabled = False
    assert scheduler._current_tick_target(old) is None
