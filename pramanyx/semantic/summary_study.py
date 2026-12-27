"""Offline diagnostics only. The serving planner never reads a summary or this verdict."""

from dataclasses import dataclass
from math import isfinite
import re


@dataclass(frozen=True)
class SummaryTrial:
    # The target binding includes dependencies, policy, role paths, cuts and SQL.
    target_id: str
    refreshed_at: float
    raw_ms: float
    summary_ms: float
    refresh_ms: float
    reads_per_refresh: int
    same_results: bool
    disjoint_orders: bool


def assess(plan, trial, *, now, max_age, authorized):
    """Gate a measured daily-to-monthly experiment on a fresh governed binding."""
    reasons = []
    if not authorized:
        return {"candidate": False, "reasons": ["permission"]}
    binding = plan.explain()
    if (
        not trial.target_id
        or binding.get("id") != trial.target_id
        or not binding.get("policy")
    ):
        reasons.append("binding")
    if not 0 <= now - trial.refreshed_at <= max_age or not isfinite(max_age):
        reasons.append("freshness")
    logical = binding.get("logical_plan", {})
    inputs = logical.get("inputs") or [logical]
    if (
        binding.get("cut") != {"grain": "month"}
        or binding.get("links")
        or logical.get("strategy") not in ("aggregate", "fused")
    ):
        reasons.append("scope")
    expressions = [i.get("contribution", {}).get("expression", "") for i in inputs]
    if any(re.search(r"\bdistinct\b", e, re.I) for e in expressions):
        reasons.append("distinct is not additive")
    elif not (
        len(inputs) in (1, 2)
        and all(i.get("strategy") == "aggregate" for i in inputs)
        and re.fullmatch(r"SUM\(\w+\)", expressions[0], re.I)
        and (
            len(inputs) == 1
            or (
                expressions[1].upper() == "COUNT(*)"
                and binding["measure"].replace(" ", "")
                == f"MEASURE({inputs[0]['metric']})/MEASURE({inputs[1]['metric']})"
            )
        )
    ):
        reasons.append("unsupported aggregation")
    if len(inputs) > 1 and not trial.disjoint_orders:
        reasons.append("overlapping orders")
    if not trial.same_results:
        reasons.append("results differ")
    savings = (
        trial.raw_ms - trial.summary_ms
    ) * trial.reads_per_refresh - trial.refresh_ms
    if (
        not all(
            isfinite(x) and x >= 0
            for x in (trial.raw_ms, trial.summary_ms, trial.refresh_ms)
        )
        or not isfinite(savings)
        or savings <= 0
        or trial.reads_per_refresh < 1
    ):
        reasons.append("no net savings")
    return {"candidate": not reasons, "reasons": reasons, "net_ms": savings}
