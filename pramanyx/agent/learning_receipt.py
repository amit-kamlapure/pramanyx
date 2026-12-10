"""Per-run answer receipts — make the machinery's per-answer work visible (the S3 receipts family).

Hosts two sibling, flag-gated receipts built from the shared run accumulator (``kernel/metering.py``):
the **Learning Receipt** (Wave 1 · E4, below) and the **Activation Receipt** (Wave 1 · E3,
``build_activation_receipt`` — which self-gating guards fired this run and why).

Learning Receipt (Wave 1 · E4) — make the closed loop's per-answer work visible.

Pramanyx's closed loop is captured and read back into prompts, but per answer the only visible learning
signal was the single ``◆ resolved reading`` badge. This builds a compact summary of what the loop DID on
one run, combining two sources:

  * **receipt-time read-backs** — the ambiguity resolutions THIS question matched (already computed by the
    Trust-Receipt writer via ``retrieve_resolutions``): readings reused, and how many were *corrections*
    (settled by a user/reviewer, not a probe);
  * **runtime events** — the ``LearningSignals`` the run accumulated (``kernel/metering.py``):
    resolutions crystallized, trusted plan-as-programs replayed.

Unconditional since the flag endgame graduated ``learning.receipt`` (its off-path is deleted; the
tombstone lives in ``kernel/flags.py``). Returns ``None`` when nothing happened, so an all-zero
receipt never adds noise — that emptiness, not a flag, is what keeps a quiet run byte-identical.
"""
from __future__ import annotations

from typing import Optional

def build_learning_receipt(resolved_ambig: Optional[list[dict]] = None,
                           corrections: Optional[list[dict]] = None) -> Optional[dict]:
    """A per-run learning summary, or ``None`` when nothing happened.

    ``resolved_ambig`` is the Trust-Receipt writer's list of ``{subject, reading, source[, state]}`` for the
    resolutions this question matched; pass it so the two receipts agree (single source of truth).

    ``corrections`` is the answer's own account of each correction that matched its question — ``{id, note, state}``
    — and the only thing ``corrections_applied`` counts: a correction is APPLIED when it changed the statement
    (2026-12-09; until then every matching reading a person or a verdict had settled was counted as an applied
    correction, changed statement or not). The ones that matched and changed nothing are ``corrections_matched``."""
    ra = resolved_ambig or []
    by_source: dict[str, int] = {}
    for r in ra:
        src = r.get("source") or "?"
        by_source[src] = by_source.get(src, 0) + 1

    from pramanyx.kernel import metering
    snap = metering.learning_snapshot() or {}

    cs = list(corrections or [])
    applied = sum(1 for c in cs if c.get("state") == "applied")
    receipt = {
        "readings_reused": len(ra),
        "corrections_applied": applied,
        "corrections_matched": max(len(cs), sum(1 for r in ra if r.get("source") == "verdict")) - applied,
        "by_source": by_source,
        "resolutions_crystallized": int(snap.get("resolutions_crystallized", 0) or 0),
    }
    # An all-zero receipt is noise — only surface when the loop actually did something this run.
    if not any(receipt[k] for k in receipt if k != "by_source"):
        return None
    return receipt


def build_activation_receipt() -> Optional[list]:
    """The self-gating guards that fired this run, each with the deterministic trigger that fired it (the
    Activation Receipt, Wave 1 · E3) — or ``None`` when nothing fired. Entries are
    ``{capability, reason, count}``, deduped by capability (a guard may fire several times
    a run) in first-fired order. The 'why' is centralized in ``flags.CAPABILITY_TRIGGER`` so touchpoints
    only record the capability name."""
    from pramanyx.kernel import metering
    fired = metering.activations_snapshot() or []
    if not fired:
        return None
    from pramanyx.kernel.flags import CAPABILITY_TRIGGER
    counts: dict[str, int] = {}
    for cap in fired:
        counts[cap] = counts.get(cap, 0) + 1
    return [{"capability": cap, "reason": CAPABILITY_TRIGGER.get(cap, ""), "count": n}
            for cap, n in counts.items()]
