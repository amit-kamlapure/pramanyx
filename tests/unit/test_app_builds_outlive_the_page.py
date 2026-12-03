"""A build a person asked for runs until it is done or they stop it (2026-12-02: a tab reloaded mid-change, the stream
closed, and the change stopped with it). `apps/running.py`."""
from __future__ import annotations

import asyncio
import threading
import time

from pramanyx.apps import running


def _wait(b: running.Running, s: float = 5.0) -> None:
    end = time.monotonic() + s
    while not b.done and time.monotonic() < end:
        time.sleep(0.02)


def test_a_build_runs_without_anyone_listening_and_a_second_ask_joins_it():
    gate = threading.Event()

    def run(hear, stop):
        hear({"type": "tried", "op": "metric", "ok": True})
        gate.wait(2)
        hear({"type": "tested", "status": "passed", "app_id": "a1"})
        return {"built": True, "app_id": "a1", "test": "passed"}

    b = running.start("c", "ana", "a1", "", run)
    again = running.start("c", "ana", "a1", "", run)
    assert again is b, "a second ask on the same app joins the build that runs"
    assert running.of_app("c", "ana", "a1") is b and not b.done
    gate.set()
    _wait(b)
    said = running.said_now(running.of_app("c", "ana", "a1"))
    assert not said["running"] and said["result"]["test"] == "passed"
    assert [f["type"] for f in said["frames"]] == ["tried", "tested", "done"]


def test_a_page_that_comes_back_hears_the_rest_and_leaving_stops_nothing():
    gate = threading.Event()
    b = running.start("c", "bo", "a2", "chart", lambda hear, stop: (hear({"type": "started"}), gate.wait(2),
                                                                   hear({"type": "kept"}), {"built": True})[-1])

    async def first_two() -> list[str]:
        out = []
        async for frame in running.told(b):
            out.append(frame)
            if len(out) == 2:
                break                     # the page leaves
        return out

    assert '"build"' in asyncio.run(first_two())[0]
    gate.set()
    _wait(b)
    assert b.done and b.result == {"built": True}, "leaving stopped the telling, not the build"

    async def rest() -> list[str]:
        return [f async for f in running.told(b, since=1)]

    tail = asyncio.run(rest())
    assert any('"kept"' in f for f in tail) and tail[-1].strip().endswith('{"type": "end"}')


def test_stop_is_the_persons_act():
    seen = threading.Event()

    def run(hear, stop):
        seen.set()
        stop.wait(2)
        return {"built": False, "stopped": stop.is_set()}

    b = running.start("c", "cy", "a3", "", run)
    seen.wait(2)
    assert running.stop(b) is True
    _wait(b)
    assert b.result == {"built": False, "stopped": True}
    assert running.stop(b) is False
