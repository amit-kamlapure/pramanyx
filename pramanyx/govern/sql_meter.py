"""Meter user-submitted SQL reads. No SQL or result values enter the budget store."""

import asyncio
from contextlib import asynccontextmanager
import json
from uuid import uuid4

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder

from pramanyx.govern import sql_budget
from pramanyx.govern.run_cost import Attempt
from pramanyx.org.context import current_user_id
from pramanyx.security.authz import caller


def actor():
    return current_user_id() or caller()


class Meter:
    def __init__(self):
        self.actor = actor()
        self.ticket = uuid4().hex
        self.active = False
        self.dispatched = False
        self.retries = 0
        self.cached = False
        self.output = None

    def retry(self):
        if self.active and self.dispatched:
            try:
                sql_budget.extend_for_retry(self.actor, self.ticket)
            except sql_budget.Declined as exc:
                raise HTTPException(409, str(exc)) from exc
            self.retries += 1

    async def admit(self, *, cached=False, revision=None):
        self.cached = cached
        try:
            # Cancellation cannot abandon a reservation between commit and return.
            pending = asyncio.create_task(
                asyncio.to_thread(
                    sql_budget.quote_run,
                    self.actor,
                    cached=cached,
                    ticket=self.ticket,
                    accepted_revision=revision,
                )
            )
            try:
                quote = await asyncio.shield(pending)
            except asyncio.CancelledError:
                self.active = (await pending) is not None
                self.cached = False
                raise
        except sql_budget.Declined as exc:
            raise HTTPException(409, str(exc)) from exc
        self.active = quote is not None

    def finish(self, outcome):
        if not self.active:
            return
        out = self.output or {}
        attempts = ()
        if self.dispatched or self.cached:
            # Count the local UTF-8 result payload, not the provider's billed scan.
            rows = out.get("rows") or (
                [] if out.get("total") is None else [[out["total"]]]
            )
            size = (
                len(
                    json.dumps(
                        jsonable_encoder(rows),
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ).encode()
                )
                if rows
                else 0
            )
            attempts = (Attempt(outcome="failed", statements=1),) * self.retries + (
                Attempt(
                    outcome=outcome, statements=int(self.dispatched), result_bytes=size
                ),
            )
        detail = sql_budget.settle(
            self.actor,
            self.ticket,
            attempts,
            history_id=out.get("run_id"),
            receipt_id=out.get("receipt_id"),
        )
        if self.output is not None:
            # Import totals require separate billing access on the read routes.
            detail.pop("invoiced_usd")
            detail.pop("billed_lines")
            detail.pop("bill_difference_usd")
            self.output["run_cost"] = detail


@asynccontextmanager
async def metered_read():
    from pramanyx.db.query_profile import before_retry

    meter = Meter()
    token = before_retry.set(meter.retry)
    try:
        yield meter
    except BaseException as exc:
        cancelled = isinstance(exc, asyncio.CancelledError) or getattr(
            exc, "status_code", None
        ) in (499, 504)
        await asyncio.to_thread(meter.finish, "cancelled" if cancelled else "failed")
        raise
    else:
        if meter.active:
            outcome = (
                "failed"
                if (meter.output or {}).get("error")
                else ("cached" if meter.cached else "success")
            )
            await asyncio.to_thread(meter.finish, outcome)
    finally:
        before_retry.reset(token)


def visible_cost(request, key, value):
    """Only after authorization of the parent run. Keep billing access separate."""
    from pramanyx.rbac.permissions import Permission
    from pramanyx.rbac.resolver import has_permission
    from pramanyx.security.authz import get_principal

    try:
        result = sql_budget.detail(actor(), key, value)
    except LookupError:
        return None
    if not has_permission(get_principal(request), Permission.ADMIN_MANAGE_BILLING):
        result.pop("invoiced_usd")
        result.pop("billed_lines")
        result.pop("bill_difference_usd")
    return result
