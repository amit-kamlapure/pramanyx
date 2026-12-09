"""A costly reading kept for a short while, and said to be kept (R8, 2026-12-09).

Some reads are views over many stores — Discover's every-kind reading, a connection's knowledge review queue — and cost
seconds to make, while a person moving between pages asks for the same one again within a minute. `KeptReading` keeps
each reading under the key it was asked for, for `life_s` seconds, and never across a write this API served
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
    def __init__(self, name: str, life_s: float):
        self.name = name
        self.life_s = float(life_s)
        self._kept: dict[Hashable, tuple[float, int, str, Any]] = {}
        self._lock = threading.Lock()

    def said(self, at: str, age_s: float) -> str:
        return (f"Read at {at} UTC, {int(age_s)} s ago — kept for up to {int(self.life_s)} s; "
                f"a change made here reads it afresh.")

    def read(self, key: Optional[Hashable], make: Callable[[], Any]) -> tuple[Any, Optional[str]]:
        """``(value, said)``: the reading for ``key`` — kept, with ``said`` the sentence that says so when it is a
        second or more old, or made now, with ``said`` None. A ``key`` of None is never kept."""
        from pramanyx.kernel import write_generation
        generation = write_generation.current()
        if key is not None:
            with self._lock:
                hit = self._kept.get(key)
            now = time.monotonic()
            if hit is not None and hit[1] == generation and now - hit[0] < self.life_s:
                age = now - hit[0]
                return copy.deepcopy(hit[3]), (self.said(hit[2], age) if age >= 1 else None)
        started = time.monotonic()
        value = make()
        if key is not None:
            at = datetime.now(timezone.utc).strftime("%H:%M:%S")
            with self._lock:
                # Kept under the count read BEFORE the reading: a write served while it ran makes it out of date at once.
                self._kept[key] = (started, generation, at, copy.deepcopy(value))
                now = time.monotonic()
                for k in [k for k, v in self._kept.items() if now - v[0] >= self.life_s]:
                    self._kept.pop(k, None)
        return value, None

    def forget(self) -> None:
        with self._lock:
            self._kept.clear()
