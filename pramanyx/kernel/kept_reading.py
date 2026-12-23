"""A costly reading kept for a short while, and said to be kept (R8, 2026-12-09).

Some reads are views over many stores — Discover's every-kind reading, a connection's knowledge review queue — and cost
seconds to make, while a person moving between pages asks for the same one again within a minute. `KeptReading` keeps
each reading under the key it was asked for, for `life_s` seconds, and never across a relevant write this API served
(`kernel.write_generation`): what a person just changed is always read afresh. What changes without a request (a
background job) shows within `life_s`. A reading served from what was kept comes with a sentence saying when it was
read — withheld is said, never implied — and every caller gets its own copy.
"""
from __future__ import annotations

import copy
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Hashable, Optional


class KeptReading:
    def __init__(self, name: str, life_s: float, *, include_visits: bool = True):
        self.name = name
        self.life_s = float(life_s)
        self._include_visits = include_visits
        self._kept: dict[Hashable, tuple[float, int, str, Any]] = {}
        self._pending: dict[tuple[Hashable, int], threading.Event] = {}
        self._lock = threading.Lock()

    def said(self, at: str, age_s: float) -> str:
        return (f"Read at {at} UTC, {int(age_s)} s ago — kept for up to {int(self.life_s)} s; "
                f"a change made here reads it afresh.")

    def read(self, key: Optional[Hashable], make: Callable[[], Any]) -> tuple[Any, Optional[str]]:
        """``(value, said)``: the reading for ``key`` — kept, with ``said`` the sentence that says so when it is a
        second or more old, or made now, with ``said`` None. A ``key`` of None is never kept."""
        from pramanyx.kernel import write_generation
        if key is None or self.life_s <= 0:
            return make(), None
        # Join only an identical, cacheable request. Wait outside the lock, then
        # check generation and age again. Neither failures nor stale reads propagate.
        while True:
            with self._lock:
                generation = write_generation.current(include_visits=self._include_visits)
                hit = self._kept.get(key)
                started = time.monotonic()
                if hit is not None and hit[1] == generation and started - hit[0] < self.life_s:
                    break
                token = (key, generation)
                pending = self._pending.get(token)
                if pending is None:
                    pending = self._pending[token] = threading.Event()
                    hit = None
                    break
            if not pending.wait(self.life_s):
                return make(), None
        if hit is not None:
            age = started - hit[0]
            return copy.deepcopy(hit[3]), (self.said(hit[2], age) if age >= 1 else None)
        try:
            value = make()
            at = datetime.now(timezone.utc).strftime("%H:%M:%S")
            snapshot = copy.deepcopy(value)
            with self._lock:
                if (self._pending.get(token) is pending
                        and generation == write_generation.current(include_visits=self._include_visits)):
                    self._kept[key] = (started, generation, at, snapshot)
                now = time.monotonic()
                for k in [k for k, v in self._kept.items() if now - v[0] >= self.life_s]:
                    self._kept.pop(k, None)
            return value, None
        finally:
            with self._lock:
                if self._pending.get(token) is pending:
                    del self._pending[token]
                pending.set()

    def forget(self) -> None:
        with self._lock:
            self._kept.clear()
            for pending in self._pending.values():
                pending.set()
            self._pending.clear()
