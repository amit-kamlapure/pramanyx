"""Price measured activity separately from provider invoices.

The card is a planning model. The byte allowance is per logical run, shared by
its attempts. Decimal inputs stay exact until the final cent. Missing rates
are unknown only if the corresponding resource is consumed.
"""

from datetime import date
from decimal import Decimal, ROUND_HALF_UP, localcontext
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Rate = Annotated[str, StringConstraints(pattern=r"^[0-9]{1,8}(\.[0-9]{1,6})?$")]
Money = Annotated[str, StringConstraints(pattern=r"^[0-9]{1,10}(\.[0-9]{1,2})?$")]
Count = Annotated[int, Field(strict=True, ge=0, le=10**15)]
Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PriceCard(Record):
    source: Name
    effective: date
    currency: Literal["USD"] = "USD"
    platform: Rate | None = None
    statement: Rate | None = None
    egress_per_mib: Rate | None = None
    included_bytes: Count = 0
    idle_per_minute: Rate | None = None
    tokens_per_thousand: Rate | None = None


class Plan(Record):
    """Local SQL admission policy. Other provider and model caps remain independent."""

    card: PriceCard
    expected_bytes: Count
    org_daily: Money | None = None
    person_daily: Money | None = None
    mode: Literal["advisory", "enforced"] = "advisory"

    @model_validator(mode="after")
    def check_limits(self):
        if self.mode == "enforced" and self.org_daily is self.person_daily is None:
            raise ValueError("Set an organization or personal limit before enforcing.")
        return self


class Activity(Record):
    statements: Count = 0
    result_bytes: Count = 0
    tokens: Count = 0
    idle_seconds: Count = 0


class Attempt(Activity):
    outcome: Literal["success", "cached", "failed", "cancelled"]
    query_id: Name | None = None

    @model_validator(mode="after")
    def check_cache(self):
        if self.outcome == "cached" and self.statements:
            raise ValueError("A cache hit does not execute a statement.")
        return self


def cents(value: str | None) -> int | None:
    return None if value is None else int(Decimal(value) * 100)


def usd(value: int | None) -> str | None:
    return None if value is None else format(Decimal(value) / 100, ".2f")


def price(card: PriceCard, activities: tuple[Activity, ...]) -> dict:
    total = {
        key: sum(getattr(a, key) for a in activities) for key in Activity.model_fields
    }
    billable = max(0, total["result_bytes"] - card.included_bytes)
    with localcontext() as context:
        context.prec = 50
        units = {
            "platform": int(bool(activities)),
            "statement": total["statements"],
            "egress_per_mib": Decimal(billable) / (1024 * 1024),
            "tokens_per_thousand": Decimal(total["tokens"]) / 1000,
            "idle_per_minute": Decimal(total["idle_seconds"]) / 60,
        }
        charges = {}
        missing = []
        amount = Decimal(0)
        for kind, n in units.items():
            rate = getattr(card, kind)
            if n and rate is None:
                missing.append(kind)
                charges[kind] = None
                continue
            cost = Decimal(rate or "0") * n
            amount += cost
            charges[kind] = format(cost, ".9f")
        rounded = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return dict(
        usage=total,
        billable_bytes=billable,
        components=charges,
        usd=None if missing else str(rounded),
        missing=missing,
    )


def estimate(plan: Plan, cached: bool, attempts: int = 1) -> dict:
    if type(attempts) is not int or not 1 <= attempts <= 100:
        raise ValueError("Plan between one and 100 attempts.")
    lower = price(plan.card, (Activity(statements=int(not cached)),))
    upper = price(
        plan.card,
        (Activity(statements=int(not cached), result_bytes=plan.expected_bytes),)
        * attempts,
    )
    # Expected payload is advisory. Even a zero forecast cannot guarantee
    # that an included transfer allowance will cover all result bytes.
    if plan.card.egress_per_mib is None and "egress_per_mib" not in upper["missing"]:
        upper["missing"].append("egress_per_mib")
        upper["usd"] = None
    return dict(
        low_usd=lower["usd"],
        high_usd=upper["usd"],
        missing=upper["missing"],
        estimated_usage=upper["usage"],
        attempts=attempts,
        cached=cached,
    )
