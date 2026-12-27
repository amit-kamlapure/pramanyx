"""Reader projections for refused prose. Keep independent measured data and audit evidence."""
from __future__ import annotations

import re

from pramanyx.answer.collab import declined, withhold


def mixed_refusal(text: str) -> bool:
    return bool(text and declined(text) and re.search(r"\d|\|.*\|", text))


def refusal_text() -> str:
    return withhold({"text": ""}, blocked=True)["text"]


def step_for_reader(step: dict) -> dict:
    if step.get("tool") == "(answer held)":
        return {**step, "detail": "The draft needed another check against the evidence."}
    return step


def guard_for_reader(guard: dict) -> dict:
    if guard.get("guard") == "numeric grounding" and guard.get("action") in {
        "withheld the answer", "rewrote the answer"
    }:
        return {"guard": guard["guard"], "action": guard["action"],
                "detail": "The draft cited figures outside the measured result."}
    if guard.get("guard") in {"working_notes", "unit_premise", "headline_grounding"}:
        return {k: v for k, v in guard.items() if k != "before"}
    return guard


def project_chat(turn: dict) -> dict:
    """Apply the live rules to decoded historical turns, run summaries and report details."""
    if turn.get("steps"):
        turn["steps"] = [step_for_reader(s) for s in turn["steps"]]
    env = turn.get("envelope") or {}
    provenance = env.get("provenance") or {}
    if provenance.get("guard_receipts"):
        provenance["guard_receipts"] = [guard_for_reader(g) for g in provenance["guard_receipts"]]
    text = " ".join(str(s or "") for s in (
        turn.get("headline"), turn.get("said"), env.get("headline"), env.get("body")))
    # An old text-only envelope may already have lifted the refused table into a grid.
    if mixed_refusal(text) or (not turn.get("sql") and env.get("grid") and declined(text)):
        safe = refusal_text()
        turn["headline"] = safe
        if "said" in turn:
            turn["said"] = safe
        if env:
            env.update(headline=safe, body="", figures=[], exhibits=[], parts=[], follow_ups=[], caveats=[], gaps="")
        if not turn.get("sql"):
            if env:
                env.update(grid=None, chart=None)
            if "rows" in turn:
                turn.update(rows=[], columns=[], chart_type="none", insight=None, approach=[])
    return turn
