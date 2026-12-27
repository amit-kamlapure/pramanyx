"""Review and publish selected daily product partitions without scheduling deliveries.

A preview is a deterministic reading of the authorized product and capture.
Only data_product.rebuild writes a release, under its existing revision lock.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from pramanyx.pipeline import data_product as dp


class PlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    raw_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    expected_revision: int = Field(ge=0)
    days: list[str] = Field(min_length=1, max_length=dp.MAX_ROWS)

    @field_validator("days")
    @classmethod
    def calendar_days(cls, days: list[str]) -> list[str]:
        if len(set(days)) != len(days) or any(date.fromisoformat(d).isoformat() != d for d in days):
            raise ValueError("Choose distinct calendar days in YYYY-MM-DD form.")
        return sorted(days)


class RepairExecution(PlanRequest):
    plan_id: str = Field(pattern=r"^[a-f0-9]{64}$")


def plan(conn_id: str, scope: str, product_id: str, body: PlanRequest) -> dict:
    key = conn_id, scope, product_id
    head = dp.current(*key)
    if not head or head["revision"] != body.expected_revision:
        raise HTTPException(409, "Load the current published product and replan.")
    capture = next((s for s in dp.snapshots(*key) if s["raw_id"] == body.raw_id), None)
    if capture is None:
        raise HTTPException(404, "Raw version unavailable.")
    if not dp.verify_candidate(capture):
        raise HTTPException(503, "Capture could not be verified.")
    if any(head[k] != capture[k] for k in ("definition", "source_types")):
        raise HTTPException(409, "A matching full release is required before repairing days.")

    existing = {p["day"]: p for p in head["partitions"]}
    outputs = []
    for day in body.days:
        old = existing.get(day)
        outputs.append(dict(day=day, action="replace" if old else "add",
                            previous_version=old["version"] if old else None,
                            previous_rows=old["row_count"] if old else 0))
    retained = len(existing.keys() - set(body.days))
    # The join is validated across the entire capture even for a one-day repair.
    work = dict(fact_rows=capture["fact_count"], dimension_rows=capture["dimension_count"],
                partitions_to_rebuild=len(outputs), partitions_to_retain=retained,
                manifest_rows=retained + len(outputs))
    spec = capture["definition"]
    preview = dict(
        conn_id=conn_id, product_id=product_id, owner=head["owner"], metric=head["metric"],
        expected_revision=head["revision"], release_id=head["release_id"],
        raw_id=capture["raw_id"], captured_at=capture["captured_at"], days=list(body.days),
        inputs=[spec["fact_table"], spec["dimension_table"]],
        impacted_outputs=outputs, estimated_work=work, delivery_suppressed=True, alerts_suppressed=True,
    )
    # Bind the confirmation to both immutable inputs and the caller's scope.
    binding = [scope, head["manifest_digest"], capture["digest"], preview]
    encoded = json.dumps(binding, sort_keys=True, separators=(",", ":")).encode()
    return dict(preview, plan_id=hashlib.sha256(encoded).hexdigest())


def execute(conn_id: str, scope: str, product_id: str, body: RepairExecution, *, gate: dp.Gate) -> dict:
    preview = plan(conn_id, scope, product_id, body)
    if preview["plan_id"] != body.plan_id:
        raise HTTPException(409, "The repair selection changed. Review a new plan.")
    if not callable(gate):
        raise HTTPException(503, "The release quality gate is unavailable.")
    # Never rebase automatically. A writer may win even during the quality checks.
    receipt = dp.rebuild(conn_id, scope, product_id, preview["raw_id"],
                         expected_revision=preview["expected_revision"], days=preview["days"], gate=gate)
    return dict(receipt, plan_id=preview["plan_id"], delivery_suppressed=True, alerts_suppressed=True)
