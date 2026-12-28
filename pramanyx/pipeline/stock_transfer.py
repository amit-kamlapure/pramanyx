"""Private stock scenarios. No connector writes, deliveries or execution grants."""

from copy import deepcopy
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from pramanyx.pipeline import fabric
from pramanyx.pipeline.incremental import source_digest

Identifier = Annotated[str, Field(min_length=1, max_length=80)]
Units = Annotated[int, Field(gt=0, le=1_000_000_000, strict=True)]


class ScenarioInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Promise(ScenarioInput):
    id: Identifier
    units: Units


class Location(ScenarioInput):
    id: Identifier
    kind: Literal["Store", "Warehouse"]
    sku: Identifier
    unit: Identifier
    balance: int | None = Field(default=None, ge=0, le=1_000_000_000, strict=True)
    balance_field: Identifier | None = None
    replenishes: Identifier | None = None
    eligible: bool = Field(strict=True)
    unit_cost: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    currency: str = Field(pattern="^[A-Z]{3}$")
    promises: list[Promise] = Field(max_length=100)

    @model_validator(mode="after")
    def validate_location(self):
        if (self.balance is None) == (self.balance_field is None):
            raise ValueError("Choose one balance or a linked field.")
        if self.id == self.replenishes:
            raise ValueError("Choose a different destination.")
        if len({p.id for p in self.promises}) != len(self.promises):
            raise ValueError("Use unique promise IDs at each location.")
        return self


class StockMove(ScenarioInput):
    origin: Identifier
    destination: Identifier
    units: Units = 10


def locations(events):
    return {
        e["location"]["id"]: {**e["location"], "revision": e["revision"]}
        for e in events
        if e["kind"] == "Stock location"
    }


def register(events, location):
    current = locations(events)
    previous = current.get(location.id)
    if previous and previous["kind"] != location.kind:
        raise HTTPException(409, "A location ID cannot change type.")
    if location.replenishes and location.replenishes not in current:
        raise HTTPException(422, "Register the destination first.")
    return dict(kind="Stock location", location=location.model_dump(mode="json"))


def _side(location, fields, delta):
    before = location["balance"]
    if field := location["balance_field"]:
        value = fields.get(field, {}).get("value")
        if (
            value is None
            or not str(value).isascii()
            or not str(value).isdigit()
            or len(str(value)) > 10
        ):
            raise HTTPException(
                409, "Refresh the linked whole-unit balance before previewing."
            )
        before = int(value)
    after = before + delta
    if after < 0:
        raise HTTPException(409, "Insufficient stock at the source.")
    # Allocate available stock in the supplied priority order.
    remaining = [before, after]
    affected = []
    for promise in location["promises"]:
        units = promise["units"]
        covered = [min(n, units) for n in remaining]
        if covered[0] != covered[1]:
            affected.append(
                dict(
                    **promise,
                    short_before=units - covered[0],
                    short_after=units - covered[1],
                )
            )
        remaining = [n - c for n, c in zip(remaining, covered)]
    # A caller editing a preview must not mutate the journal's nested promises.
    return dict(location=deepcopy(location), before=before, after=after, affected=affected)


def preview(events, fields, transfer):
    current = locations(events)
    a, b = current.get(transfer.origin), current.get(transfer.destination)
    if not a or not b or a == b or a["replenishes"] != b["id"]:
        raise HTTPException(409, "Choose a linked replenishment route.")
    if not (a["eligible"] and b["eligible"]):
        raise HTTPException(
            403, "Both locations must permit transfers in this scenario."
        )
    if a["sku"] != b["sku"] or a["unit"] != b["unit"]:
        raise HTTPException(409, "Choose matching SKUs and inventory units.")
    return dict(
        request=transfer.model_dump(),
        origin=_side(a, fields, -transfer.units),
        destination=_side(b, fields, transfer.units),
        currency=a["currency"],
        cost=format(Decimal(a["unit_cost"]) * transfer.units, ".2f"),
    )


def token(owner, object_id, events, result):
    return source_digest([owner, object_id, len(events), result])


def simulation_receipt_id(owner, object_id, receipt):
    """Identify exactly one pinned scenario. This conveys no authority."""
    if receipt.get("kind") != "Transfer preview":
        raise ValueError("Choose a pinned transfer preview.")
    return source_digest(["stock simulation", owner, object_id, receipt])


def simulation_approval_current(owner, object_id, events, approved_receipt_id):
    """Compare a simulated approval with the complete current, access-checked history.

    Follow the pinning rule conservatively. Any later revision requires fresh
    review, even if balances moved back. Linked evidence can expire in place.
    """
    if not events or not approved_receipt_id:
        return False
    pin = events[-1]
    if pin.get("kind") != "Transfer preview" or pin.get("revision") != len(events):
        return False
    if simulation_receipt_id(owner, object_id, pin) != approved_receipt_id:
        return False
    try:
        move = StockMove.model_validate(pin["scenario"]["request"])
        current = preview(events, fabric.project(events)["fields"], move)
    except (HTTPException, KeyError, TypeError, ValueError):
        return False
    return current == pin["scenario"]
