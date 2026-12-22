"""Private Mission completion forecasts and pre-registered historical comparisons.

Use the Fabric journal's encrypted, compare-and-append receipts. Only aggregates
and the fingerprint of a complete governed projection survive a request.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from statistics import mean
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from pramanyx.db.metric_snapshot import source_fingerprint
from pramanyx.pipeline import cdc, fabric, incremental
from pramanyx.record import mission, scenario


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True, allow_inf_nan=False)
    conn_id: str
    revision: int = Field(ge=0)
    audience: str


class Source(Change):
    table: str = Field(max_length=260)
    key: str = Field(max_length=128)
    completed: str = Field(max_length=128)


class Forecast(Source):
    kind: Literal["forecast"]
    days: Literal[1, 7]
    change: float = Field(ge=-100, le=1000)
    share: float = Field(gt=0, le=100)
    assumption: str = Field(min_length=1, max_length=400)


class Register(Source):
    kind: Literal["register"]
    started: str = Field(max_length=128)
    group: str = Field(max_length=128)
    control: str = Field(min_length=1, max_length=100)
    candidate: str = Field(min_length=1, max_length=100)
    hypothesis: str = Field(min_length=3, max_length=400)
    budget: int = Field(ge=1, le=5000)
    max_hours: float = Field(gt=0, le=8760)


class Advance(Change):
    kind: Literal["advance"]
    registration: int = Field(gt=0)


def _check(conn, table, columns):
    if (len(table.split(".")) != 2 or len(set(columns)) != len(columns)
            or not all(incremental.SOURCE_IDENTIFIER.fullmatch(s) for s in [*table.split("."), *columns])):
        raise HTTPException(422, "Choose a qualified table and distinct source fields.")
    if not all(incremental.source_visible(conn, dict(table=table, key=columns[0], measure=c)) for c in columns[1:]):
        raise HTTPException(403, "Evidence withheld. Check table and field access.")


def _read(conn, table, columns):
    from pramanyx.routers.fabric import visible_columns

    _check(conn, table, columns)
    with incremental.open_source(conn) as db:
        available = visible_columns(db, conn, table)
        if not set(columns).issubset(available):
            raise HTTPException(409, "A field is missing. Review the source mapping.")
        projection = ", ".join(f'"{c}"' for c in columns)
        name = ".".join(f'"{s}"' for s in table.split("."))
        limit = cdc.SNAPSHOT_LIMIT + 1
        sql = f"SELECT {projection}, COUNT(*) OVER () FROM {name} LIMIT {limit}"
        try:
            raw = incremental.read_source(db, conn, sql, limit)
        except cdc.Held as exc:
            raise HTTPException(409, str(exc)) from None
    if not raw or len(raw) >= limit or any(int(r[-1]) != len(raw) for r in raw):
        raise HTTPException(422, "Select a complete table with 1–10,000 records.")
    rows = sorted(tuple(str(v) if v is not None else "NULL" for v in r[:-1]) for r in raw)
    if any(r[0] in ("NULL", "") for r in rows) or len({r[0] for r in rows}) != len(rows):
        raise HTTPException(422, "Choose a unique, non-empty record key.")
    return rows


def _time(raw):
    try:
        value = datetime.fromisoformat(raw)
        return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value
    except (ValueError, OverflowError):
        raise HTTPException(422, "Use ISO dates or timestamps for start and completion times.") from None


def forecast(plan, rows):
    days = plan["days"]
    if days not in (1, 7):
        raise HTTPException(422, "Choose daily or weekly windows.")
    counts = Counter(_time(completed).date() for _, completed in rows if completed != "NULL")
    # Exclude both edge days, which may be only partly observed.
    if not counts or (max(counts) - min(counts)).days <= days * scenario.HISTORY_WINDOWS:
        raise HTTPException(422, "Need six interior windows between the first and last completion dates.")
    end = max(counts)
    windows = []
    for index in range(scenario.HISTORY_WINDOWS, 0, -1):
        start = end - timedelta(days=days * index)
        n = sum(counts[start + timedelta(days=i)] for i in range(days))
        if not n:
            raise HTTPException(422, "A whole window has no completions. Check for gaps or choose weekly windows.")
        windows.append(dict(start=start.isoformat(), count=n))
    projection = scenario.history_of([w["count"] for w in windows], days=days)
    factor = 1 + plan["share"] * plan["change"] / 10000
    baseline = dict(value=projection.value, low=max(0, projection.low), high=projection.high)
    return dict(windows=windows, start=end.isoformat(), missing=len(rows) - counts.total(),
                baseline=baseline, coverage=projection.coverage, backtest=projection.backtest,
                simulated={k: v * factor for k, v in baseline.items()})


def groups(plan, rows):
    control, candidate = plan["control"], plan["candidate"]
    if control == candidate or "NULL" in (control, candidate):
        raise HTTPException(422, "Choose two distinct, non-null groups.")
    samples = {control: [], candidate: []}
    missing = 0
    for key, completed, started, group in rows:
        if group not in samples:
            continue
        if "NULL" in (completed, started):
            missing += 1
            continue
        start = _time(started)
        duration = (_time(completed) - start).total_seconds() / 3600
        if duration < 0:
            raise HTTPException(422, "A completion precedes its start. Review the timestamps.")
        samples[group].append((start, key, duration))
    if min(map(len, samples.values())) < plan["budget"]:
        raise HTTPException(422, "Each group needs enough dated completions for the per-group budget.")
    return [sorted(samples[g]) for g in (control, candidate)], missing


def compare(plan, samples, previous):
    # Pair by start time rank within each group. Check the registered cumulative
    # stop rule at each checkpoint, including the last one.
    count = min(previous + 10, plan["budget"])
    control, candidate = (mean(s[2] for s in arm[:count]) for arm in samples)
    status = ("halted" if candidate > plan["max_hours"] else
              "complete" if count == plan["budget"] else "running")
    return dict(status=status, count=count, control_hours=control, candidate_hours=candidate,
                difference=candidate - control)


class Trials:
    def __init__(self, review, principal):
        self.review = review
        self.m = review.m
        if len(self.m.scope.connections) != 1:
            raise HTTPException(422, "Choose a mission on one connection.")
        self.conn = self.m.scope.connections[0]
        self.principal = principal
        self.scope = incremental.pipeline_scope(self.conn, principal, fabric=True)
        self.owner = "mission-trials:" + source_fingerprint([review.scope, review.who])
        self.events = fabric.history(self.owner, self.m.key)
        # The projection is authoritative for field bindings, including
        # earlier receipts whose form labels have changed.
        for event in self.events:
            columns = event["columns"]
            event["plan"]["completed"] = columns[1]
            if event["kind"] != "forecast":
                event["plan"]["started"] = columns[2]
        self._authorize()

    def _authorize(self):
        seen = set()
        for event in self.events:
            if event["scope"] != self.scope or event["actor"] != self.review.who:
                raise HTTPException(403, "Source changed. Trial evidence withheld.")
            key = event["plan"]["table"], tuple(event["columns"])
            if key not in seen:
                _check(self.conn, *key)
                seen.add(key)

    def view(self):
        return dict(audience=self.review.audience,
                    events=[{k: v for k, v in e.items() if k != "scope"} for e in self.events])

    def save(self, body):
        if (body.audience != self.review.audience or body.conn_id != self.conn
                or body.revision != len(self.events)):
            raise HTTPException(409, "Mission or history changed. Refresh before continuing.")
        if isinstance(body, Advance):
            prior = next((e for e in reversed(self.events) if e["kind"] != "forecast"), None)
            if (not prior or prior["registration"] != body.registration or prior["mission"] != self.m.id
                    or prior["status"] not in ("registered", "running")):
                raise HTTPException(409, "This trial has stopped or changed. Review its history.")
            plan, columns = prior["plan"], prior["columns"]
        else:
            plan = body.model_dump(exclude={"conn_id", "revision", "audience", "kind"})
            columns = [body.key, body.completed]
            if isinstance(body, Register):
                columns.extend([body.started, body.group])
        rows = _read(self.conn, plan["table"], columns)
        fingerprint = source_fingerprint([plan["table"], columns, rows])
        event = dict(kind=body.kind, plan=plan, columns=columns, scope=self.scope, evidence=fingerprint,
                     mission=self.m.id, version=self.m.version, records=len(rows))
        if isinstance(body, Forecast):
            event.update(forecast(plan, rows))
        else:
            if isinstance(body, Advance) and fingerprint != prior["evidence"]:
                raise HTTPException(409, "Source rows changed. Register a new trial.")
            samples, missing = groups(plan, rows)
            event.update(missing=missing, available=[len(s) for s in samples])
            if isinstance(body, Register):
                event.update(status="registered", registration=body.revision + 1, count=0)
            else:
                event.update(registration=body.registration, **compare(plan, samples, prior["count"]))
        current = mission.latest(self.m.key)
        if (not current or current.id != self.m.id
                or incremental.pipeline_scope(self.conn, self.principal, fabric=True) != self.scope):
            raise HTTPException(409, "Mission or source changed. Refresh before continuing.")
        _check(self.conn, plan["table"], columns)
        self.events = fabric.append(self.owner, self.m.key, self.events, event, self.review.who)
