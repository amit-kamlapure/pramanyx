"""Reconcile one normalized bill with retained, organization-scoped activity.

Only caller-supplied IDs and numeric summaries leave this module. No driver IDs,
SQL, source names, prompts, actor details or stored trace IDs are returned.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from pramanyx.obs.session_log import LLM_CALL, is_untraced, refused
from pramanyx.obs.usage import cost_of_call

_LIMIT = 20_000
Amount = Annotated[str, StringConstraints(pattern=r"^-?[0-9]{1,12}(\.[0-9]{1,6})?$")]
Reference = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_.:/@-]{1,160}$")]


class Charge(BaseModel):
    model_config = ConfigDict(extra="forbid")
    line: Reference
    day: date
    service: Literal["model", "warehouse", "egress", "other"]
    trace: Reference | None = None
    run: Reference | None = None
    usd: Amount


class Week(BaseModel):
    model_config = ConfigDict(extra="forbid")
    org: Reference
    start: date
    total_usd: Amount
    charges: list[Charge] = Field(min_length=1, max_length=2000)

    @model_validator(mode="after")
    def valid(self):
        if self.start > date.max - timedelta(days=7):
            raise ValueError("Invalid week.")
        if len({r.line for r in self.charges}) != len(self.charges):
            raise ValueError("Line IDs must be unique across the bill.")
        for r in self.charges:
            if not self.start <= r.day < self.start + timedelta(days=7):
                raise ValueError(
                    "Every charge must belong to the selected seven UTC days."
                )
            if r.run and (r.trace or r.service != "warehouse"):
                raise ValueError("Use run only for a warehouse charge and omit trace.")
        return self


def report(bill: Week):
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.org.context import current_org_id
    from pramanyx.security.audit import _connect

    org = current_org_id()
    if not org or bill.org != org:
        raise PermissionError
    start = bill.start.isoformat()
    end = (bill.start + timedelta(days=7)).isoformat()
    calls = Ledger.default().session_events(
        kind=LLM_CALL, org_id=org, since=start, until=end, limit=_LIMIT + 1
    )
    with closing(_connect()) as db:
        statements = db.execute(
            """SELECT id, trace_id FROM audit_log
               WHERE org_id=? AND ts>=? AND ts<? AND verdict='safe'
               ORDER BY ts DESC, id DESC LIMIT ?""",
            (org, start, end, _LIMIT + 1),
        ).fetchall()
    if len(calls) > _LIMIT or len(statements) > _LIMIT:
        raise OverflowError
    return reconcile(bill, calls, statements)


def reconcile(bill, calls, statements):
    traces = defaultdict(Counter)
    seen = set()
    unpriced = 0
    estimate = Decimal(0)
    usage = Counter()
    for event in calls:
        if refused(event):
            continue
        usd, priced = cost_of_call(event)
        if (
            priced
            and event.get("prompt_tokens") is not None
            and event.get("completion_tokens") is not None
        ):
            estimate += Decimal(str(usd))
        else:
            unpriced += 1
        facts = Counter(
            calls=1,
            tokens=event.get("total_tokens") or 0,
            missing_tokens=int(event.get("total_tokens") is None),
            retries=event.get("retries") or 0,
            failures=int(event.get("ok") == 0),
        )
        usage.update(facts)
        trace = event.get("trace_id")
        if trace and not is_untraced(trace):
            traces[trace].update(facts)
    for row in statements:
        seen.add(row["id"])
        trace = row["trace_id"]
        if trace and not is_untraced(trace):
            traces[trace]["statements"] += 1
    matched = Decimal(0)
    unmatched = Decimal(0)
    services = defaultdict(Decimal)
    results = []
    for r in bill.charges:
        facts = traces.get(r.trace, Counter())
        ok = bool(
            (r.service == "model" and facts["calls"])
            or (r.service == "warehouse" and (r.run in seen or facts["statements"]))
            or (r.service == "egress" and facts)
        )
        amount = Decimal(r.usd)
        services[r.service] += amount
        if ok:
            matched += amount
        else:
            unmatched += amount
        results.append(dict(line=r.line, matched=ok))
    difference = Decimal(bill.total_usd) - matched - unmatched
    return dict(
        start=bill.start.isoformat(),
        end_exclusive=(bill.start + timedelta(days=7)).isoformat(),
        total_usd=bill.total_usd,
        matched_usd=str(matched),
        unallocated_usd=str(unmatched),
        difference_usd=str(difference),
        balanced=difference == 0,
        lines=results,
        services={k: str(v) for k, v in services.items()},
        calls=usage["calls"],
        reported_tokens=usage["tokens"],
        missing_tokens=usage["missing_tokens"],
        retries=usage["retries"],
        failures=usage["failures"],
        statements=len(seen),
        unpriced_calls=unpriced,
        estimate_usd=str(estimate.quantize(Decimal("0.000001")))
        if usage["calls"] > unpriced
        else None,
    )
