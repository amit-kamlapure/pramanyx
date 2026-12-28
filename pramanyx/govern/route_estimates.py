"""Compare local read paths using only the supplied advisory plans."""

from datetime import date
from decimal import Decimal
from math import inf, isfinite

from pramanyx.govern import run_cost
from pramanyx.util.time import now_iso


def _rank_key(row: dict) -> tuple:
    elapsed = row["elapsed_ms"]
    return (
        Decimal(row["high_usd"]),
        Decimal(row["low_usd"]),
        elapsed if elapsed is not None and isfinite(elapsed) else inf,
        not row["current"],
        row["connection"],
    )


def rank_paths(paths: list[dict]) -> list[dict]:
    """Annotate paths in the supplied sequence without selecting a route or reserving spend."""
    today = date.fromisoformat(now_iso()[:10])
    rows = []
    priced = []
    for path in paths:
        row = path.copy()
        plan: run_cost.Plan | None = row.pop("plan")
        row.update(
            low_usd=None,
            high_usd=None,
            price_source="",
            effective="",
            missing=[],
            rank=None,
        )
        rows.append(row)
        if not row["eligible"]:
            continue
        if plan is None or plan.mode != "advisory":
            row["missing"] = ["advisory_plan"]
            continue

        row["price_source"] = plan.card.source
        row["effective"] = plan.card.effective.isoformat()
        if plan.card.effective > today:
            row["missing"] = ["future_price_card"]
            continue

        quote = run_cost.estimate(plan, cached=False)
        row.update(
            low_usd=quote["low_usd"],
            high_usd=quote["high_usd"],
            missing=quote["missing"],
        )
        if row["high_usd"] is not None and row["low_usd"] is not None:
            priced.append(row)

    for rank, row in enumerate(sorted(priced, key=_rank_key), start=1):
        row["rank"] = rank
    return rows
