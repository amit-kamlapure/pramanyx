"""The answers a person overruled — the platform's seam (audit R5, 2026-12-09).

An answer whose latest standing verdict is reject or correct is no "earlier answer" for the cross-session recall
(`db.history.find_prior_answers`) to hand the model as a baseline: a rejected 0.1285 was recalled beside its own
correction. WHICH answers are overruled is the verdict store (`feedback/verdicts.py`), on the agent side of the
boundary — so the agent registers its reader here at bootstrap and the platform reads through the seam, never
importing it.

With no reader registered (a bare platform, a harness outside the app) there is no verdict store, so nothing is
overruled: the platform runs raw. A reader that is registered and FAILS raises `VerdictsUnread` — the caller recalls
nothing then, since an unchecked recall may be the rejected one.
"""
from __future__ import annotations

from typing import Callable, Optional

# fn(connection_id) -> (the overruled answers' ids, the normalised SQL they ran)
Overruled = Callable[[str], tuple[set[str], set[str]]]

_reader: Optional[Overruled] = None


class VerdictsUnread(RuntimeError):
    """The verdict store could not be read: what a person overruled is unknown."""


def register_overruled_reader(fn: Overruled) -> None:
    """Install (or replace) the reader. The agent registers the real one at bootstrap; tests may register fakes."""
    global _reader
    _reader = fn


def clear() -> None:
    """Drop the reader (test isolation)."""
    global _reader
    _reader = None


def registered() -> bool:
    return _reader is not None


def overruled_answers(connection_id: str = "") -> set[str]:
    """The ids of the answers a person overruled on ``connection_id`` (every connection when ''). Empty with no reader
    registered; `VerdictsUnread` when the registered reader fails."""
    if _reader is None:
        return set()
    try:
        answers, _queries = _reader(connection_id)
    except Exception as exc:  # noqa: BLE001 — said to the caller, which recalls nothing
        raise VerdictsUnread(f"the verdicts could not be read: {exc}") from exc
    return set(answers)
