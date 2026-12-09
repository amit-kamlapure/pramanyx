"""A what-if a person can move (2026-12-09, audit R10): the scenario ladder's first method, drawn as a control.

The coworker was asked what a figure would have been last quarter had a rate fallen by 20%, "Give me a control I can
adjust" (the 2026-12-08 audit, finding 7). It worked for twelve minutes and left a formula in its trace that nobody
saw. A what-if is :func:`pramanyx.record.scenario.identity` — exact arithmetic inside a declared formula, over inputs —
with one input a person moves. This is that, checked before it is drawn:

- **Every base figure stands on an answer.** An input other than the assumption carries the answer it was read from
  (an ``investigation_id``), and its value must be a figure that answer's rows hold, at the precision it is written —
  the departure gate's reading (`govern/departure_basis.measurement_for_analysis`). A figure the model worked out is
  refused by name: there is no ``llm_inferred`` provenance, and a scenario's base is data, never a model's number.
  A rate the model worked out is not an input: its parts are, and the formula divides them.
- **The assumption is said to be one.** The value a person moves is theirs, not data: it has a range, a starting
  point where the scenario equals what happened ("as it is"), and the answer says it is an assumption.
- **The formula is arithmetic, nothing else**: names, numbers, ``+ - * /`` and brackets (`scenario.identity`). It is
  worked at the assumption's every end of its range before it is drawn, so a control never lands on a division by
  zero. The page recomputes it as the control moves, from these same numbers and this same formula — no model call.

Nothing is stored: a what-if in a conversation is a reading of figures already answered. A scenario booked FOR a
decision is the Record's (`scenario.book_scenario`).
"""
from __future__ import annotations

import math
import re
from typing import Callable, Optional

from pydantic import BaseModel, Field

from pramanyx.record.scenario import FormulaRefused, identity

#: A name a formula may use: a word, as the formula's own grammar reads one.
NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,40}$")
#: The most base figures one what-if reads; a control over more is not one a person reads.
MAX_INPUTS = 8
#: How many points along the assumption's range are worked before the control is drawn.
SAMPLES = 9


class WhatIfInput(BaseModel):
    name: str = Field(description="The name the formula uses for it.")
    label: str = Field(default="", description="What it is, in the person's words.")
    value: float = Field(description="The figure, as the answer it came from gave it.")
    answer_id: str = Field(description="The answer it was read from: its investigation_id.")


class WhatIfAssumption(BaseModel):
    name: str = Field(description="The name the formula uses for it.")
    label: str = Field(default="", description="What it is, in the person's words.")
    value: float = Field(description="Where the control starts: the person's own what-if.")
    as_is: float = Field(description="The value at which the scenario equals what happened.")
    min: float
    max: float
    step: float = 0.0
    unit: str = Field(default="number", description="percent (a fraction, 0.2 is 20%) or number.")


class WhatIf(BaseModel):
    connection_id: str = ""
    question: str = Field(default="", max_length=2000)
    label: str = Field(default="", max_length=200, description="What the formula gives, in words.")
    formula: str = Field(max_length=500)
    unit: str = Field(default="", max_length=20, description="The result's unit: USD, %, items…")
    inputs: list[WhatIfInput] = Field(default_factory=list, max_length=MAX_INPUTS)
    assumption: WhatIfAssumption


class WhatIfRefused(ValueError):
    """A what-if that cannot be drawn as asked; the sentence says which part and why."""


def decimals_written(value: float) -> int:
    """How many decimals a figure was written with (up to six): the precision it is matched at."""
    text = repr(float(value))
    if "e" in text or "E" in text:
        return 6
    whole, _, frac = text.partition(".")
    frac = frac.rstrip("0")
    return min(len(frac), 6)


def found_in(value: float, cells: list[float]) -> bool:
    """Whether a figure is one of an answer's cells, at the precision it is written — or a share's hundredfold."""
    tolerance = 0.5 * 10 ** (-decimals_written(value)) + 1e-9
    for cell in cells:
        if not isinstance(cell, (int, float)) or isinstance(cell, bool) or not math.isfinite(cell):
            continue
        if abs(cell - value) <= tolerance:
            return True
        if abs(cell) <= 1.0 and abs(cell * 100.0 - value) <= tolerance:
            return True
    return False


def check(asked: WhatIf, cells_of: Callable[[str], Optional[list[float]]], readable: Callable[[str], bool]) -> dict:
    """The what-if as it is drawn: its base figures each found in the answer it cites, its formula worked along the
    assumption's range. Raises :class:`WhatIfRefused` naming what was wrong."""
    a = asked.assumption
    names = [i.name for i in asked.inputs] + [a.name]
    for name in names:
        if not NAME.match(name):
            raise WhatIfRefused(f"'{name}' is not a name a formula can use: letters, digits and _ only")
    if len(set(names)) != len(names):
        raise WhatIfRefused("each input and the assumption need a name of their own")
    if not (math.isfinite(a.min) and math.isfinite(a.max) and a.min < a.max):
        raise WhatIfRefused("the assumption's range runs from a smaller number to a larger one")
    for which, v in (("starts at", a.value), ("is as it is at", a.as_is)):
        if not a.min <= v <= a.max:
            raise WhatIfRefused(f"the assumption {which} {v}, outside its range {a.min} to {a.max}")
    if a.unit not in ("percent", "number"):
        raise WhatIfRefused("the assumption's unit is percent (a fraction) or number")

    sources: list[dict] = []
    cached: dict[str, Optional[list[float]]] = {}
    for i in asked.inputs:
        aid = i.answer_id.strip()
        if not re.match(r"^[A-Za-z0-9_-]{1,64}$", aid):
            raise WhatIfRefused(f"'{i.name}' names no answer it was read from; give the answer's investigation_id")
        if not readable(aid):
            raise WhatIfRefused(f"'{i.name}' cites an answer that is not yours to read")
        if aid not in cached:
            cached[aid] = cells_of(aid)
        cells = cached[aid]
        if not cells:
            raise WhatIfRefused(f"'{i.name}' cites an answer that kept no rows to read it from")
        if not found_in(i.value, cells):
            raise WhatIfRefused(
                f"'{i.name}' = {i.value} is not a figure in the rows of the answer it cites ({aid}). Every base figure "
                "is one an answer gave; a figure worked out from others is not an input — give its parts as inputs and "
                "let the formula work it out")
        sources.append({"name": i.name, "label": i.label or i.name, "value": i.value, "answer_id": aid})

    fixed = {i.name: i.value for i in asked.inputs}
    span = a.max - a.min
    points = sorted({a.min, a.max, a.value, a.as_is, *(a.min + span * k / (SAMPLES - 1) for k in range(SAMPLES))})
    try:
        for p in points:
            got = identity(asked.formula, {**fixed, a.name: p}, unit=asked.unit, varied=[a.name]).value
            if got is None or not math.isfinite(got):
                raise WhatIfRefused(f"the formula gives no number when {a.name} is {p}")
        at_value = identity(asked.formula, {**fixed, a.name: a.value}, unit=asked.unit, varied=[a.name])
        as_is = identity(asked.formula, {**fixed, a.name: a.as_is}, unit=asked.unit, varied=[a.name])
    except FormulaRefused as exc:
        raise WhatIfRefused(f"the formula: {exc}") from exc
    unused = [n for n in names if not re.search(rf"\b{re.escape(n)}\b", asked.formula)]
    if a.name in unused:
        raise WhatIfRefused(f"the formula does not use the assumption '{a.name}', so moving it changes nothing")

    step = a.step if a.step > 0 else span / 100.0
    return {
        "connection_id": asked.connection_id,
        "question": asked.question,
        "label": asked.label,
        "formula": asked.formula,
        "unit": asked.unit,
        "inputs": sources,
        "assumption": {"name": a.name, "label": a.label or a.name, "value": a.value, "as_is": a.as_is,
                       "min": a.min, "max": a.max, "step": step, "unit": a.unit},
        "value": at_value.value,
        "as_is_value": as_is.value,
        "method": "identity",
        "must_say": [f"{a.label or a.name} is an assumption, not data", *at_value.must_say],
        "unused": [n for n in unused if n != a.name],
    }
