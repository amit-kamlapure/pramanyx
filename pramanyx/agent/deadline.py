"""One answer's time: past it, the answer stops improving itself and says what stands (2026-12-01).

LuxExperience on a free model: one answer spent 7.7 minutes on four tries at a typed query, another 4 minutes on three
repairs of a statement that was right. The user: "what happens when the time limit is reached for retries? There must
be a contextually logical handling." Never a blank, never a guess — what was read decides what is said:

* a retry of the typed query is not made: the last resort writes the statement from the question's tables at once;
* a partial reading is not completed: the platform's own statement is the answer, and the words it did not apply are
  said;
* a repair is not made and the semantic check is not run: the statement that ran stands, and each check that objected
  to it, and the check that did not run, are said on the answer;
* the sentence is not written by a model: the platform states the figure from the rows itself.

The steps that produce an answer at all — the statement, running it — are never cut here: an answer with a caveat beats
none. The organisation's hard limit (the Responder's time budget, `kernel/metering`) still ends a run that goes past
it; this deadline is set well inside it, so the answer stops improving before it is stopped.

It travels with the turn as a context variable, which the answer core's pool and the threads it starts copy.
"""
from __future__ import annotations

import contextvars
import time
from dataclasses import dataclass, field
from typing import Optional

#: Without an organisation's time budget to take a share of, an answer improves itself for this long.
DEFAULT_SECONDS = 120.0
#: The share of the Responder's time budget an answer may spend improving itself; the rest is the hard limit's margin.
SHARE_OF_BUDGET = 0.4

_current: contextvars.ContextVar[Optional["AnswerDeadline"]] = contextvars.ContextVar("answer_deadline", default=None)


@dataclass
class AnswerDeadline:
    seconds: float
    t0: float = field(default_factory=time.monotonic)
    #: What was not done because the time was spent, in the order it was cut.
    cut: list[str] = field(default_factory=list)

    def spent(self) -> float:
        return time.monotonic() - self.t0

    def over(self) -> bool:
        return self.spent() > self.seconds

    def said(self) -> str:
        """The caveat the answer carries when anything was cut: what, and after how long."""
        if not self.cut:
            return ""
        return (f"Answered at the time limit ({self.spent():.0f} s of {self.seconds:.0f} s): "
                + "; ".join(dict.fromkeys(self.cut)) + ".")


def seconds_for(connection_id: str = "") -> float:
    """The deadline for an answer on ``connection_id``: the default, or a share of the Responder's governed time budget
    when that is less. A raised budget never stretches it: the budget is the hard stop for runs that must not go on,
    this is how long a quick answer keeps improving itself — on this install the budget is 1,200 s, and 40% of it would
    have let an answer improve itself for eight minutes (2026-12-01)."""
    try:
        from pramanyx.kernel.agents import RESPONDER_ID, effective_governance
        from pramanyx.workspace.store import workspace_for_connection
        budget = effective_governance(RESPONDER_ID, workspace_for_connection(connection_id)).time_budget_s
        if budget:
            return max(10.0, min(DEFAULT_SECONDS, float(budget) * SHARE_OF_BUDGET))
    except Exception as exc:  # noqa: BLE001 — no governance read: the default stands
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "answer deadline: the Responder's time budget", counter="deadline.budget")
    return DEFAULT_SECONDS


def start(seconds: float) -> contextvars.Token:
    """Start this answer's clock."""
    return _current.set(AnswerDeadline(seconds=float(seconds)))


def reset(token: contextvars.Token) -> None:
    _current.reset(token)


def current() -> Optional[AnswerDeadline]:
    return _current.get()


def skip(what: str) -> bool:
    """True when the answer's time is spent: ``what`` is not done, and is said. False — do it — when there is time,
    or no deadline is running (a caller outside an answer)."""
    d = _current.get()
    if d is None or not d.over():
        return False
    d.cut.append(what)
    return True
