"""A count of the writes this API process has served — what a kept reading is checked against (R8, 2026-12-09).

A read that is costly to make (Discover's every-kind reading, the Atlas and search over it) is kept for a short while,
and a kept reading must never hide what a person just did. Every request that can change something — anything but
GET, HEAD and OPTIONS — moves this count when it is done (`api._WriteGenerationMiddleware`), and a reading kept under an
older count is read afresh. What changes without a request (a background job) is bounded by the reading's own short
life, and a reading served from what was kept says when it was read.
"""
from __future__ import annotations

import threading

_lock = threading.Lock()
_generation = 0
_content_generation = 0

#: The methods that only read.
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def current(*, include_visits: bool = True) -> int:
    """Only views independent of navigation_usage may ignore a committed visit counter."""
    with _lock:
        return _generation if include_visits else _content_generation


def bump(*, visit_only: bool = False) -> int:
    """Count every write. A visit records telemetry without changing content or access."""
    global _generation, _content_generation
    with _lock:
        _generation += 1
        if not visit_only:
            _content_generation += 1
        return _generation
