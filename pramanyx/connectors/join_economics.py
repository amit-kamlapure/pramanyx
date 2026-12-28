"""Row movement and time evidence for the batched cross-source join.

A row here is a data row brought back to the platform. Keys travel in the
opposite direction. Neither measure is a warehouse scan or a wire byte count.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone

from pramanyx.control_plane.contracts.execution import QueryResult


def _count(name: str, value: int) -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"{name} must be a non-negative integer")
    return value


@dataclass(frozen=True)
class JoinBudget:
    """Caps for the whole join, including unsuccessful reconciliation passes."""

    max_rows: int
    max_keys: int | None = None
    max_batches: int | None = None

    def __post_init__(self):
        _count("max_rows", self.max_rows)
        for name in ("max_keys", "max_batches"):
            value = getattr(self, name)
            if value is not None:
                _count(name, value)


def _utc(t: datetime | None) -> str | None:
    if t is None:
        return None
    if t.utcoffset() is None:
        raise ValueError("Source timestamps must include a timezone")
    return t.astimezone(timezone.utc).isoformat()


@dataclass(frozen=True)
class SourceTime:
    """Trusted source evidence. Only set applied_cutoff for a read actually pinned
    by the source. as_of is the data watermark, read_at the completion of a read.
    A materialized driver may have no record of when it was read.
    """

    as_of: datetime | None = None
    applied_cutoff: datetime | None = None
    read_at: datetime | None = None

    def __post_init__(self):
        for t in (self.as_of, self.applied_cutoff, self.read_at):
            _utc(t)

    def evidence(self, now: datetime, max_age_seconds: int | None) -> dict:
        stale = False
        if self.as_of is not None:
            if self.applied_cutoff is not None and self.as_of < self.applied_cutoff:
                stale = True
            if max_age_seconds is not None and (now - self.as_of).total_seconds() > max_age_seconds:
                stale = True
        return {"read_at": _utc(self.read_at), "as_of": _utc(self.as_of),
                "applied_cutoff": _utc(self.applied_cutoff),
                "freshness": "stale" if stale else (
                    "fresh" if self.as_of is not None and max_age_seconds is not None else "unknown")}


def preview_join(
    *, left_rows: int, distinct_keys: int, right_rows: int | None,
    budget: JoinBudget | None = None, key_chunk: int = 1000,
    left_time: SourceTime = SourceTime(), right_time: SourceTime = SourceTime(),
    max_age_seconds: int | None = None, now: datetime | None = None,
) -> dict:
    """Pure preview of one keyed pass. Supply matching right rows INCLUDING duplicates
    or a conservative bound, never assume a single match per key. None means unknown.
    The operating limits on result size and redaction still apply separately.
    """
    _count("left_rows", left_rows)
    if _count("distinct_keys", distinct_keys) > left_rows:
        raise ValueError("More distinct keys than left rows")
    if not _count("key_chunk", key_chunk):
        raise ValueError("key_chunk must be positive")
    if max_age_seconds is not None:
        _count("max_age_seconds", max_age_seconds)
    if right_rows is not None:
        _count("right_rows", right_rows)
    if not distinct_keys:
        right_rows = 0
    batches = (distinct_keys + key_chunk - 1) // key_chunk
    now = now or datetime.now(timezone.utc)
    _utc(now)
    sources = {"left": left_time.evidence(now, max_age_seconds),
               "right": right_time.evidence(now, max_age_seconds)}
    common = left_time.applied_cutoff
    if common != right_time.applied_cutoff:
        common = None
    stale = [side for side, leg in sources.items() if leg["freshness"] == "stale"]
    label = "common_cutoff" if common else "best_effort"
    transfer = None if right_rows is None else left_rows + right_rows
    return {"left_rows": left_rows, "right_rows": right_rows, "transfer_rows": transfer,
            "distinct_keys": distinct_keys, "batches": batches, "keys_sent": distinct_keys,
            "execution": "local_hash_join", "pushdown": "right_key_in",
            "consistency": "stale" if stale else label, "common_cutoff": _utc(common),
            "stale_sources": stale, "sources": sources,
            **decision(budget, transfer, distinct_keys, batches)}


def decision(budget: JoinBudget | None, rows: int | None, keys: int, batches: int) -> dict:
    """Shared check for both full projections and keyed reads."""
    if rows is not None:
        _count("rows", rows)
    _count("keys", keys)
    _count("batches", batches)
    reason = None
    if budget is not None:
        for name, value, cap in (("keys", keys, budget.max_keys), ("batches", batches, budget.max_batches),
                                 ("rows", rows, budget.max_rows)):
            if cap is not None and (value is None or value > cap):
                amount = "unknown" if value is None else f"{value:,}"
                reason = f"transfer budget for {name}: {amount} estimated, limit {cap:,}"
                break
    return {"allowed": reason is None, "reason": reason}


class JoinResult(QueryResult):
    """Keep the shared query contract intact. No keys or sample values in economics."""

    economics: dict

    @classmethod
    def attach(cls, result: QueryResult, economics: dict) -> JoinResult:
        # Already validated by the execution door. Avoid recopying a large driver.
        return cls.model_construct(**{k: getattr(result, k) for k in QueryResult.model_fields},
                                   economics=economics)


class TransferRefused(Exception):
    """Do not swallow an exhausted budget as an optional reconciliation miss."""


def projection_stamp(alias: str, dialect: str, *, fields: tuple[str, str] | None = None) -> str:
    """One scalar per projection on DuckDB and PostgreSQL. Sort fixed-width
    row checksums so order is immaterial and duplicate multiplicity survives.
    Compare only on the same engine. This is change detection, not a snapshot.
    """
    # A bare table alias can resolve to a same-named scalar column. Select
    # the entire record explicitly. Each aggregate has one input projection.
    if fields:
        # The guided join knows both columns. A wildcard here would require
        # permission to see unrelated columns on a partially masked table.
        quoted = (name.replace('"', '""') for name in fields)
        args = ", ".join(f'{alias}."{name}"' for name in quoted)
        record = f"ROW({args})"
    else:
        record = f"{alias}.*" if dialect == "postgres" else "struct_pack(*COLUMNS(*))"
    row = f"md5(CAST(row_to_json({record}) AS VARCHAR))"
    return f"md5(coalesce(string_agg({row}, '' ORDER BY {row}), ''))"


def valid_stamp(value) -> bool:
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{32}", value) is not None


@dataclass
class JoinMeter:
    budget: JoinBudget | None
    left_time: SourceTime
    right_time: SourceTime
    max_age_seconds: int | None
    left_rows: int = 0
    right_rows: int = 0
    distinct_keys: int = 0
    batches: int = 0
    keys_sent: int = 0
    probes: int = 0
    estimate: int | None = None
    right_bound: int | None = None
    left_id: str | None = None
    right_id: str | None = None
    # Outgoing distinct key counts reserved by a scalar preflight.
    key_bounds: dict[str, int] = field(default_factory=dict)
    left_read: bool = False
    right_read: bool = False
    stamps: dict[str, str] = field(default_factory=dict, repr=False)
    changed_side: str | None = None

    def changed(self, side: str) -> None:
        self.changed_side = side
        raise TransferRefused(f"{side} source content changed during the join. Retry the complete join.")

    def observe(self, side: str, stamp: str) -> None:
        if not valid_stamp(stamp):
            raise TransferRefused("missing source content check")
        if self.stamps.setdefault(side, stamp) != stamp:
            self.changed(side)

    def __post_init__(self):
        if self.right_bound is not None:
            _count("right_rows", self.right_bound)
        if self.max_age_seconds is not None:
            _count("max_age_seconds", self.max_age_seconds)

    def preflight(self, rows: int, keys: int = 0, batches: int = 0):
        self.estimate = self.left_rows + self.right_rows + rows
        check = decision(self.budget, self.estimate, self.keys_sent + keys, self.batches + batches)
        if not check["allowed"]:
            raise TransferRefused(check["reason"])

    def received(self, side: str, rows: int):
        finished = datetime.now(timezone.utc)
        if side == "left":
            # A two-source join shares a meter. Its driver's link columns
            # do not belong to the lookup. A chain has one meter per step.
            self.key_bounds.clear()
            self.left_read = True
            self.left_rows = rows
            self.left_time = replace(self.left_time, read_at=finished)
        else:
            self.right_read = True
            self.right_rows += rows
            self.right_time = replace(self.right_time, read_at=finished)

    def finish(self, result: QueryResult) -> JoinResult:
        # An estimate, an attempted read or a skipped leg is not evidence of
        # an applied cutoff. A materialized input can have its own prior evidence.
        data = preview_join(left_rows=self.left_rows, right_rows=self.right_rows,
                            distinct_keys=self.distinct_keys,
                            left_time=self.left_time if self.left_read else SourceTime(),
                            right_time=self.right_time if self.right_read else SourceTime(),
                            max_age_seconds=self.max_age_seconds)
        # A driver error may quote SQL or a key. Keep it out of the cost record.
        reason = result.error
        if reason and not reason.startswith("cross-source join refused: "):
            reason = "Source read or result check failed"
        data.update(batches=self.batches, keys_sent=self.keys_sent, count_probes=self.probes,
                    estimated_transfer_rows=self.estimate, allowed=not result.error,
                    reason=reason, output_rows=result.row_count)
        data["sources"]["left"]["connection_id"] = self.left_id
        data["sources"]["right"]["connection_id"] = self.right_id
        if result.error:
            data["common_cutoff"] = None
            if data["consistency"] == "common_cutoff":
                data["consistency"] = "best_effort"
        if self.changed_side:
            data.update(consistency="changed", changed_source=self.changed_side)
            source = data["sources"][self.changed_side]
            source["applied_cutoff"] = None
            if source["freshness"] != "stale":
                source["freshness"] = "unknown"
        if self.budget:
            data["budget"] = asdict(self.budget)
        joined = JoinResult.attach(result, data)
        if data["stale_sources"]:
            joined.caveats = [*result.caveats, "Stale cross-source data: " + ", ".join(data["stale_sources"])]
        return joined


@dataclass
class ChainLeg:
    """A source projection and its keyed read. Local intermediate rows cost no transfer."""

    connection_id: str
    rows: int | None = None
    keys: int = 0
    batches: int = 0
    meter: JoinMeter = field(default_factory=lambda: JoinMeter(None, SourceTime(), SourceTime(), None))

    @property
    def transferred(self) -> int:
        return self.meter.left_rows + self.meter.right_rows


class ChainBudget:
    """Reserve the full plan first. At each step replace estimates by actuals
    only for completed legs. The current leg can spend spare capacity on retries
    but never the allowance reserved for a later source.
    """

    def __init__(self, budget: JoinBudget, ordered_ids: list[str]):
        # Reports are keyed by connection ID. Never let a repeated projection
        # replace a prior leg's spend or clock.
        if len(set(ordered_ids)) != len(ordered_ids):
            raise TransferRefused("a chain budget requires one step per connection")
        self.budget = budget
        self.legs = [ChainLeg(cid) for cid in ordered_ids]
        self.index = 0

    def check(self):
        rows = keys = batches = 0
        for i, leg in enumerate(self.legs):
            self.index = i
            if leg.rows is None:
                raise TransferRefused("missing source estimate")
            rows += leg.rows
            keys += leg.keys
            batches += leg.batches
            check = decision(self.budget, rows, keys, batches)
            if not check["allowed"]:
                raise TransferRefused(check["reason"])

    def begin(self, index: int) -> JoinMeter:
        self.index = index
        before, after = self.legs[:index], self.legs[index + 1:]
        rows = sum(s.transferred for s in before) + sum(s.rows for s in after)
        keys = sum(s.meter.keys_sent for s in before) + sum(s.keys for s in after)
        batches = sum(s.meter.batches for s in before) + sum(s.batches for s in after)
        meter = self.legs[index].meter
        meter.budget = JoinBudget(
            self.budget.max_rows - rows,
            None if self.budget.max_keys is None else self.budget.max_keys - keys,
            None if self.budget.max_batches is None else self.budget.max_batches - batches,
        )
        return meter

    def report(self, result: QueryResult, reason: str | None) -> dict:
        sources = {}
        now = datetime.now(timezone.utc)
        for i, leg in enumerate(self.legs):
            m = leg.meter
            clock = m.right_time if i else m.left_time
            sources[leg.connection_id] = {
                **clock.evidence(now, None), "connection_id": leg.connection_id, "step": i,
                "estimated_rows": leg.rows, "transfer_rows": leg.transferred,
                "distinct_keys": m.distinct_keys, "keys_sent": m.keys_sent, "batches": m.batches,
                "count_probes": m.probes,
            }
        complete = all(s.rows is not None for s in self.legs)
        changed = next((s.connection_id for s in self.legs if s.meter.changed_side), None)
        totals = {k: sum(s[k] for s in sources.values()) for k in
                  ("transfer_rows", "distinct_keys", "keys_sent", "batches", "count_probes")}
        return {
            **totals, "budget": asdict(self.budget), "sources": sources,
            "allowed": not result.error, "reason": reason, "blocked_step": self.index if reason else None,
            "left_rows": self.legs[0].transferred, "right_rows": totals["transfer_rows"] - self.legs[0].transferred,
            "estimated_transfer_rows": sum(s.rows for s in self.legs) if complete else None,
            "estimated_keys": sum(s.keys for s in self.legs) if complete else None,
            "estimated_batches": sum(s.batches for s in self.legs) if complete else None,
            "execution": "local_hash_join", "pushdown": "right_key_in", "output_rows": result.row_count,
            "consistency": "changed" if changed else "best_effort", "stale_sources": [], "common_cutoff": None,
            **({"changed_source": changed} if changed else {}),
        }
