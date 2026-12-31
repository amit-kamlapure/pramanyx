"""Offline A/B check for replacing older results with protected references.

No additional storage or production prompt path. The supplied evaluator sees
the same recent evidence in both trials. Token cost includes recalled text.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from time import perf_counter_ns
from typing import Callable

from pramanyx.llm.context_budget import estimate_tokens


@dataclass(frozen=True)
class Scope:
    workspace: str
    actor: str
    investigation: str
    revision: int


@dataclass(frozen=True)
class Reading:
    values: dict[str, Decimal]
    citations: frozenset[str]
    caveats: frozenset[str]


def compare(scope: Scope, evidence: dict[str, str], current: Callable[[], Scope | None],
            evaluate: Callable[[dict[str, str], Callable[[str], str]], Reading]) -> dict:
    """current resolves live permission and revision, returning None if revoked."""
    full = dict(evidence)
    cost = sum(estimate_tokens(k + v) for k, v in full.items())
    if len(full) < 8 or cost < 4096:
        return {"eligible": False}

    def check():
        if not all((scope.actor, scope.workspace, scope.investigation)) or current() != scope:
            raise PermissionError("Evidence access or revision changed.")

    def trial(compact):
        check()
        start = perf_counter_ns()
        older = set(list(full)[:-3]) if compact else set()
        context = {k: "[recall by id]" if k in older else v for k, v in full.items()}
        tokens = sum(estimate_tokens(k + v) for k, v in context.items())
        recalled = set()
        active = True

        def recall(key):
            nonlocal tokens
            check()
            if not active or key not in older:
                raise PermissionError("Invalid evidence reference.")
            tokens += estimate_tokens(key + full[key])
            recalled.add(key)
            return full[key]

        try:
            reading = evaluate(context, recall)
        finally:
            active = False
        check()
        return reading, dict(input_tokens=tokens, latency_ns=perf_counter_ns() - start,
                             recalls=len(recalled)), older - recalled

    baseline, original, _ = trial(False)
    candidate, compact, unseen = trial(True)
    missing = baseline.citations - candidate.citations
    unsupported = (candidate.citations | baseline.citations) - full.keys() | (candidate.citations & unseen)
    exact = bool(baseline.values) and candidate.values == baseline.values
    valid = (exact and bool(baseline.citations) and not missing and not unsupported
             and candidate.caveats == baseline.caveats)
    check()
    return dict(eligible=True, original=original, compact=compact, missing_citations=len(missing),
                unsupported_citations=len(unsupported), exact_numbers=exact,
                accepted=valid and compact["input_tokens"] < original["input_tokens"])
