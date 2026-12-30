"""K4 — the error taxonomy: failure is data, never silence.

The measured baseline was 207 except-blocks whose body is a bare ``pass`` /
``continue`` — each one a place where the platform eats a failure and the user
later sees a blank panel, a missing ontology, or vanished sample data with no
trail. The kernel rule:

    The ONLY legal way to swallow an exception is ``tolerate()``.

``tolerate`` keeps the resilience (the caller continues) but makes the failure
observable three ways: a log line with the *reason the swallow is acceptable*,
a stats counter, and a journal event (so "what failed at 14:32" stays a query).
A ratchet test (tests/unit/test_kernel_contracts.py) pins the bare-swallow
count: new ones fail CI; the number can only go down.

Usage::

    try:
        refresh_cache(conn_id)
    except Exception as exc:
        tolerate(exc, "cache refresh is best-effort; next poll retries",
                 counter="cache.refresh", conn_id=conn_id)
"""
from __future__ import annotations

import logging
import os
import re
from typing import Optional

logger = logging.getLogger(__name__)


def tolerate(
    exc: BaseException,
    reason: str,
    *,
    counter: Optional[str] = None,
    conn_id: Optional[str] = None,
    canvas_id: Optional[str] = None,
    level: int = logging.WARNING,
) -> None:
    """Record a deliberately-swallowed exception. Never raises."""
    try:
        logger.log(level, "tolerated: %s (%s: %s)", reason, type(exc).__name__, exc)
    except Exception:
        pass
    try:
        from pramanyx.stats import stats
        stats.inc(f"tolerated.{counter or 'uncategorized'}")
    except Exception:
        pass
    if os.environ.get("PRAMANYX_KERNEL_EVENTS", "1") != "0":
        try:
            from pramanyx.kernel.ledger import Ledger
            from pramanyx.kernel.jobs import current_job_id
            Ledger.default().emit(
                "error.tolerated",
                {"reason": reason, "error": f"{type(exc).__name__}: {str(exc)[:300]}",
                 **({"counter": counter} if counter else {})},
                conn_id=conn_id, canvas_id=canvas_id, job_id=current_job_id(),
            )
        except Exception:
            pass


# Instructor stringifies its wrapper as an XML-ish transcript of every attempt. Seeing it
# rendered live is what prompted this: the most prominent line of a failed turn was
# `<failed_attempts> <generation number="1"> <exception> Connection error. </exception> …`,
# with the actual cause — two words — buried inside it.
_ATTEMPT_DUMP_RE = re.compile(r"<(?:last_)?exception>\s*(.*?)\s*</(?:last_)?exception>",
                              re.DOTALL | re.IGNORECASE)


COMPONENT_UNAVAILABLE = "Coworker could not load a required component. Retry after the service is restarted."


def component_failure(text: str) -> bool:
    """Also recognise a server import failure inside the stop sentence of an older run."""
    return bool(re.search(r"cannot import name ['\"]|No module named ['\"]|(?:ModuleNotFoundError|ImportError):", text, re.I))


def legible(text: str) -> str:
    """The human-readable cause inside a provider/library wrapper dump.

    LOSSLESS in the sense that matters: it drops only scaffolding, never the message. If
    no dump is recognised the text is returned untouched, so every other site's wording is
    exactly what it was — this narrows "message is never rewritten" to "message is never
    *replaced*", which is the property that mattered (no consumer loses information).

    Sibling of :func:`pramanyx.llm.reliability._validation_detail`, which does the same dig
    for the repair prompt. Same wrapper, same problem, two audiences. It lives here, beside
    ``tolerate``, so the kernel's own stop sentence (`kernel/jobs.py`) reads a dump the same way
    the answer path (`agent/answer_errors.py`) does: 2026-12-10 a failed deep run showed the
    whole ``<failed_attempts>`` transcript of four 429s as its reason.
    """
    raw = (text or "").strip()
    if component_failure(raw):
        return COMPONENT_UNAVAILABLE
    if "<failed_attempts>" not in raw and "<last_exception>" not in raw:
        return raw
    seen: list[str] = []
    for m in _ATTEMPT_DUMP_RE.finditer(raw):
        part = " ".join(m.group(1).split())
        if part and part.lower() != "none" and part not in seen:
            seen.append(part)
    return " · ".join(seen) if seen else raw
