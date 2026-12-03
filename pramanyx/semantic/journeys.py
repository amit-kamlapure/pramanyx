"""Funnels and cohorts — two analyses the platform works out where the rows live, over all of them (the user, 2026-12-02:
"Build the funnel and cohort primitives… humans are going to use this products").

Before these, an app that wanted either read rows into the page and added them up there: Funnel Studio worked its funnel out
from one day's first 1,000 event rows and said "Last 30 days"; Cohort Retention read every order a thousand at a time. A
person deserves the answer the warehouse can give over everything, in one statement they can read in Inspect.

Both compile an ordinary object query as their first step (`object_query.compile_object_query`) and read over it, so each
inherits everything that query guarantees — governed paths, links read without fanning out, segments and filters, accepted
edits, keyed metrics, the reader's row policies, and the connection's dialect. What either adds over it is plain SQL (joins,
MIN, COUNT, CASE) that reads the same on every engine; the little that does not (the seconds between two moments, for time to
convert and a window to convert within) is written per dialect, and refused, said, where it is not.

- **Funnel** (`FunnelQuery`): journeys — the rows sharing a ``journey`` value, a session or a customer — and the ordered
  ``steps`` they reach: values of a ``step`` property (event types: product → cart → purchase). A journey enters at its first
  ``steps[0]`` in the range; it reaches step k at the first ``steps[k]`` after it reached step k−1 (strictly later), within
  ``within_hours`` of entering when that is set. Optionally split ``by`` one property, read on the row the journey entered at.
- **Cohort** (`CohortQuery`): the objects of a ``key`` (a customer) grouped by the period of their FIRST row (their first
  order's month), followed period by period: how many were active in each period after, and the sum of each measure. Shares,
  per-member values and running totals are worked out from those counts; a period the data has not reached — or has not
  finished — is said as such, never shown as nothing.

Neither is a Process (`ontology/processes.py`, GLOSSARY): a process is one entity's declared lifecycle measured from its own
moments; a funnel is steps a person picks over rows that record events, and a cohort follows members across periods.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from pramanyx.semantic.object_query import (
    ObjectFilter,
    ObjectMeasure,
    ObjectQuery,
    ObjectQueryRefused,
    compile_object_query,
    find_object_type,
    sql_literal,
)

MAX_STEPS = 8
#: The most cells a cohort answers: a connection stops a read at 500 rows (`semantic/completeness.cut`).
MAX_COHORT_CELLS = 480
MAX_COHORTS = 36
MAX_PERIODS = 36
#: A window to convert within, at most ninety days.
MAX_WITHIN_HOURS = 24 * 90

Grain = Literal["day", "week", "month", "quarter", "year"]


class FunnelQuery(BaseModel):
    """``objects(object_type).filter(…)`` grouped into journeys by ``journey``, counted at each of ``steps`` in order."""
    #: an argument it does not know is refused by name, never quietly left out of the answer
    model_config = ConfigDict(extra="forbid")
    object_type: str
    #: The property whose value makes one journey: a session, a customer.
    journey: str
    #: The property whose values are the steps: an event's type.
    step: str
    steps: list[str] = Field(min_length=2, max_length=MAX_STEPS)
    #: The moment that orders the steps; the type's own time when empty.
    time: str = ""
    start: str = ""                        # ISO date, inclusive: a journey enters on or after it
    end: str = ""                          # ISO date, EXCLUSIVE: a journey enters before it
    #: Instead of start and end: the last N days, today (UTC) included — what an `in_last` condition keeps, so a funnel
    #: on a canvas reads the same fortnight whoever opens it, and never goes stale (2026-12-03, Funnel Studio on a canvas).
    in_last: Optional[int] = None
    #: Each journey counted in the day, week or month it entered: the funnel period by period (its weekly conversion).
    grain: Optional[Literal["day", "week", "month"]] = None
    segment: str = ""
    filters: list[ObjectFilter] = Field(default_factory=list)
    #: One property to split the funnel by, read on the row each journey entered at (a traffic source).
    by: str = ""
    #: A journey counts a step only within these hours of entering; without it, before ``end``.
    within_hours: Optional[int] = None


#: The most members one cell lists — a connection hands back at most 500 rows.
MAX_MEMBERS = 480


class CohortCell(BaseModel):
    """One cell of a cohort table: the cohort (a day in its first period) and the periods since."""
    model_config = ConfigDict(extra="forbid")
    cohort: str
    period_index: int = Field(ge=0, le=MAX_PERIODS)


class CohortQuery(BaseModel):
    """``objects(object_type).filter(…)`` grouped by each ``key``'s first ``grain`` — followed for ``periods`` after."""
    model_config = ConfigDict(extra="forbid")
    object_type: str
    #: The property whose objects are followed: a customer's id on their orders.
    key: str
    time: str = ""
    grain: Grain = "month"
    #: How many cohorts — the last ones before ``end`` — and how many periods after each one's first.
    cohorts: int = Field(default=12, ge=1, le=MAX_COHORTS)
    periods: int = Field(default=12, ge=1, le=MAX_PERIODS)
    #: ISO date, EXCLUSIVE: the cohorts are the last ``cohorts`` periods starting before it; today when empty.
    end: str = ""
    segment: str = ""
    filters: list[ObjectFilter] = Field(default_factory=list)
    #: What each cell adds up beside its members: counts and sums only — each is added across the cohort's members.
    measures: list[ObjectMeasure] = Field(default_factory=list)
    #: Who is in one cell, instead of the table: the members of that cohort active in that period, with what they added
    #: up there — a person's click on a cell, read where the rows live (2026-12-02: a page paged a month's every order to
    #: find them).
    members: Optional[CohortCell] = None


@dataclass
class CompiledJourney:
    """A funnel or a cohort as SQL: ``sql`` counts it; ``timing_sql``, for a funnel, the time to convert (empty where the
    dialect is not one this module writes seconds for). ``inner`` is the object query it reads over, as compiled."""
    kind: str
    sql: str
    dialect: str
    object_type: str
    plan: list[str]
    inner: Any
    timing_sql: str = ""
    caveats: list[str] = field(default_factory=list)
    #: What the answer is shaped from: the steps, or the cohort's grain, periods and names.
    shape: dict = field(default_factory=dict)

    @property
    def withheld(self) -> list[str]:
        return list(getattr(self.inner, "withheld", []) or [])

    def to_dict(self) -> dict:
        inner = self.inner.to_dict()
        return {"path": "compiled", "kind": self.kind, "sql": self.sql, "dialect": self.dialect,
                "object_type": self.object_type, "plan": list(self.plan) + list(inner.get("plan") or []),
                "links": inner.get("links") or [], "caveats": list(self.caveats) + list(inner.get("caveats") or []),
                "overlay": inner.get("overlay") or [], "bindings": inner.get("bindings") or [],
                **({"timing_sql": self.timing_sql} if self.timing_sql else {})}


# ── dialect: the few things not written the same everywhere ─────────────────────────────────

def quote_name(name: str, dialect: str) -> str:
    from sqlglot import exp
    return exp.to_identifier(name, quoted=True).sql(dialect=_sqlglot(dialect))


def _sqlglot(dialect: str) -> str:
    return {"postgresql": "postgres", "sqlserver": "tsql", "mssql": "tsql"}.get(dialect, dialect)


def seconds_between(a: str, b: str, dialect: str) -> Optional[str]:
    """Whole seconds from moment ``a`` to moment ``b``, as the engine of this dialect writes it (its declaration,
    `connectors/declarations.py`) — or None where it is not written yet."""
    from pramanyx.connectors.declarations import by_dialect
    declared = by_dialect().get(_sqlglot(dialect)) or by_dialect().get(dialect)
    template = declared.seconds_between if declared is not None else None
    return template.format(a=a, b=b) if template else None


def _iso_shift(day: str, hours: int) -> str:
    """An ISO date (or moment) ``hours`` later, as an ISO moment."""
    moment = _parse(day)
    return (moment + timedelta(hours=hours)).isoformat(sep=" ", timespec="seconds")


def _parse(value: str) -> datetime:
    text = str(value).strip().replace("T", " ").replace("Z", "")
    try:
        return datetime.fromisoformat(text) if " " in text else datetime.combine(date.fromisoformat(text[:10]), datetime.min.time())
    except ValueError as exc:
        raise ObjectQueryRefused(f"'{value}' is not an ISO date") from exc


def _time_of(graph: Any, object_type: str, time: str, what: str) -> str:
    if time:
        return time
    entity = find_object_type(graph, object_type)
    if not getattr(entity, "created_at_col", ""):
        raise ObjectQueryRefused(f"a {what} needs the moment that orders its rows: name `time` — {object_type} has no "
                                 "time of its own")
    return str(entity.created_at_col)


def inner_query(query: dict, graph: Any, dialect: str, overlay: Optional[list], metrics: Optional[list]):
    try:
        return compile_object_query(ObjectQuery.model_validate(query), graph, dialect=dialect, overlay=overlay, metrics=metrics)
    except ValidationError as exc:
        detail = "; ".join(f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}" for e in exc.errors()[:5])
        raise ObjectQueryRefused(f"the query is malformed — {detail}") from exc


def validated(model: type[BaseModel], query: Any, what: str) -> Any:
    if isinstance(query, model):
        return query
    try:
        return model.model_validate(query)
    except ValidationError as exc:
        detail = "; ".join(f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}" for e in exc.errors()[:5])
        raise ObjectQueryRefused(f"the {what} is malformed — {detail}") from exc


# ── funnel ───────────────────────────────────────────────────────────────────────────────────

def compile_funnel(query: FunnelQuery | dict, graph: Any, *, dialect: str = "duckdb", overlay: Optional[list] = None,
                   metrics: Optional[list] = None) -> CompiledJourney:
    """A funnel as SQL over its rows, or `ObjectQueryRefused` with why."""
    q: FunnelQuery = validated(FunnelQuery, query, "funnel")
    dialect = (dialect or "duckdb").lower()
    steps = [str(s) for s in q.steps]
    if len(set(steps)) != len(steps):
        raise ObjectQueryRefused("a funnel's steps are each named once, in order")
    if q.within_hours is not None and not 1 <= q.within_hours <= MAX_WITHIN_HOURS:
        raise ObjectQueryRefused(f"within_hours is a whole number of hours from 1 to {MAX_WITHIN_HOURS}")
    if q.in_last is not None:
        from pramanyx.semantic.object_query import MAX_IN_LAST_DAYS, last_days
        if q.start or q.end:
            raise ObjectQueryRefused("a funnel's range is its start and end, or the last N days — not both")
        if not 1 <= q.in_last <= MAX_IN_LAST_DAYS:
            raise ObjectQueryRefused(f"in_last takes 1 to {MAX_IN_LAST_DAYS} days")
        start, end = last_days(q.in_last)
        q = q.model_copy(update={"start": start, "end": end})
    if q.grain and q.by:
        raise ObjectQueryRefused("a funnel is split by one thing: a property (by) or the period journeys entered (grain)")
    if not q.start or not q.end:
        raise ObjectQueryRefused("a funnel needs its range: start (inclusive) and end (exclusive) as ISO dates, or in_last")
    if _parse(q.start) >= _parse(q.end):
        raise ObjectQueryRefused("a funnel's start comes before its end")
    elapsed = seconds_between("a", "b", dialect)
    if q.within_hours is not None and elapsed is None:
        raise ObjectQueryRefused(f"a window to convert within is not written for {dialect} yet: ask without within_hours, "
                                 "and the funnel counts every step reached before its end")
    time = _time_of(graph, q.object_type, q.time, "funnel")
    # rows after the range's end count only within the window a journey has to convert
    reach_end = _iso_shift(q.end, q.within_hours) if q.within_hours else q.end
    by = [q.journey, q.step, time] + ([q.by] if q.by else [])
    inner = inner_query({"object_type": q.object_type, "segment": q.segment,
                    "filters": [f.model_dump() for f in q.filters] + [{"path": q.step, "op": "in", "values": steps}],
                    "measures": [{"agg": "count", "name": "rows"}], "by": by, "time": time,
                    "start": q.start, "end": reach_end}, graph, dialect, overlay, metrics)
    cols = list(inner.columns)
    J, S, T = (quote_name(c, dialect) for c in cols[:3])
    B = quote_name(cols[3], dialect) if q.by else ""
    lit = lambda v: sql_literal(v, q.step)  # noqa: E731
    end = sql_literal(q.end, time)

    def window(prev: str) -> str:
        if not q.within_hours:
            return ""
        return f" AND {seconds_between(prev + '.t1', 'base.t', dialect)} <= {int(q.within_hours) * 3600}"

    ctes = [f"base AS (SELECT q.{J} AS j, q.{S} AS s, q.{T} AS t{f', q.{B} AS b' if B else ''} FROM ({inner.sql}) AS q)",
            f"s1 AS (SELECT j, MIN(t) AS t1 FROM base WHERE s = {lit(steps[0])} AND t < {end} GROUP BY j)"]
    if B:
        # the split is read on the row the journey entered at; two rows at that very moment: the least value
        ctes.append(f"e AS (SELECT s1.j, MIN(base.b) AS b FROM s1 JOIN base ON base.j = s1.j AND base.s = {lit(steps[0])} "
                    "AND base.t = s1.t1 GROUP BY s1.j)")
    elif q.grain:
        # the period a journey entered: its first-step rows bucketed by the object query's own grain — the earliest bucket
        # is the bucket of its earliest such row, so the same moment `s1` enters it at
        periods = inner_query({"object_type": q.object_type, "segment": q.segment,
                          "filters": [f.model_dump() for f in q.filters] + [{"path": q.step, "op": "in", "values": [steps[0]]}],
                          "measures": [{"agg": "count", "name": "rows"}], "by": [q.journey], "time": time, "grain": q.grain,
                          "start": q.start, "end": q.end}, graph, dialect, overlay, metrics)
        pc = list(periods.columns)
        P2, J2 = quote_name(pc[0], dialect), quote_name(pc[1], dialect)
        ctes.append(f"e AS (SELECT q.{J2} AS j, MIN(q.{P2}) AS b FROM ({periods.sql}) AS q GROUP BY q.{J2})")
        B = "period"
    for k in range(2, len(steps) + 1):
        prev = f"s{k - 1}"
        ctes.append(f"s{k} AS (SELECT p.j, p.t1, MIN(base.t) AS t{k} FROM {prev} AS p JOIN base ON base.j = p.j "
                    f"AND base.s = {lit(steps[k - 1])} AND base.t > p.t{k - 1}{window('p')} GROUP BY p.j, p.t1)")
    joins = " ".join(f"LEFT JOIN s{k} ON s{k}.j = s1.j" for k in range(2, len(steps) + 1))
    counts = ", ".join(["COUNT(*) AS n1"] + [f"COUNT(s{k}.j) AS n{k}" for k in range(2, len(steps) + 1)])
    if B:
        # periods in their own order; a property's values, the largest first
        sql = (f"WITH {', '.join(ctes)} SELECT e.b AS b, {counts} FROM s1 JOIN e ON e.j = s1.j {joins} "
               f"GROUP BY e.b ORDER BY {'e.b' if q.grain else 'n1 DESC'}")
    else:
        sql = f"WITH {', '.join(ctes)} SELECT {counts} FROM s1 {joins}"
    last = len(steps)
    timing = ""
    if elapsed is not None:
        sec = seconds_between("s1.t1", f"s{last}.t{last}", dialect)
        # minutes to two hours, then hours to two days, then days — a histogram a connection hands back whole
        timing = (f"WITH {', '.join(ctes)} SELECT CASE WHEN x.sec < 7200 THEN FLOOR(x.sec / 60) "
                  "WHEN x.sec < 172800 THEN FLOOR(x.sec / 3600) * 60 ELSE FLOOR(x.sec / 86400) * 1440 END AS minutes, "
                  f"COUNT(*) AS n FROM (SELECT {sec} AS sec FROM s1 JOIN s{last} ON s{last}.j = s1.j) AS x GROUP BY 1")
    plan = [f"Funnel over {q.object_type}: a journey is one {q.journey}; steps are its {q.step} values "
            + " → ".join(steps) + ".",
            f"A journey enters at its first {steps[0]} from {q.start} to before {q.end}; it reaches each later step at the "
            "first one strictly after the step before"
            + (f", within {q.within_hours} hours of entering." if q.within_hours else f", before {q.end}."),
            *([f"Split by {q.by}, read on the row each journey entered at."] if q.by else []),
            *([f"Split by the {q.grain} each journey entered."] if q.grain else []),
            "Counted where the rows live, over all of them."]
    caveats = [] if timing else [f"Time to convert is not measured on {dialect} yet; the counts are."]
    return CompiledJourney("funnel", sql, dialect, q.object_type, plan, inner, timing_sql=timing, caveats=caveats,
                           shape={"steps": steps, "by": q.by or (q.grain or "")})


def shape_funnel(compiled: CompiledJourney, columns: list, rows: list, timing_rows: Optional[list] = None) -> dict:
    """The funnel a reader reads: a row per step (per split), its journeys, its share of those that entered and of the
    step before — and, over all of it, entered, converted, the biggest drop and the median time to convert."""
    from pramanyx.ontology.processes import quantile_cont
    steps: list[str] = compiled.shape["steps"]
    split = bool(compiled.shape.get("by"))
    n = len(steps)
    out_rows: list[list] = []
    totals = [0] * n
    for r in rows:
        values = list(r)
        label, counts = (values[0], values[1:1 + n]) if split else (None, values[:n])
        counts = [int(c or 0) for c in counts]
        for i, c in enumerate(counts):
            totals[i] += c
        for i, c in enumerate(counts):
            first, prev = counts[0], counts[i - 1] if i else counts[0]
            out_rows.append(([label] if split else []) + [i + 1, steps[i], c,
                                                          round(c / first, 6) if first else None,
                                                          round(c / prev, 6) if prev else None, first])
    drop = None
    for i in range(1, n):
        prev, now = totals[i - 1], totals[i]
        if prev:
            lost = 1 - now / prev
            if drop is None or lost > drop["share_lost"]:
                drop = {"from": steps[i - 1], "to": steps[i], "share_lost": round(lost, 6), "journeys_lost": prev - now}
    median = None
    if timing_rows:
        median = quantile_cont([(float(m), int(c)) for m, c in timing_rows if m is not None], 0.5)
    columns_out = ([compiled.shape["by"]] if split else []) + ["step_index", "step", "journeys", "of_entered", "of_previous"]
    # what a canvas's pieces read off a row without knowing how many steps there are (2026-12-03, Funnel Studio on a
    # canvas): the share lost from the step before, and whether it is the final step — "converted" is the final row's
    # …and the journeys that entered, on every row: a group's converted beside its entered, read off its final row
    columns_out += ["entered", "lost_from_previous", "final"]
    k = 1 if split else 0
    out_rows = [r + [round(1 - r[k + 4], 6) if r[k] > 1 and r[k + 4] is not None else None, r[k] == n] for r in out_rows]
    if split:
        # a group against the whole: its share of the journeys at the step, and how far its share of those that entered
        # sits from the whole funnel's — "above", "below" when more than two points under, else "typical"
        columns_out += ["share_of_step", "vs_all", "standing"]
        whole = [t / totals[0] if totals[0] else None for t in totals]
        extra = []
        for r in out_rows:
            i, c, of_entered = r[1] - 1, r[3], r[4]
            vs = round(of_entered - whole[i], 6) if of_entered is not None and whole[i] is not None else None
            standing = None if vs is None or r[1] == 1 else "above" if vs > 0 else "below" if vs < -0.02 else "typical"
            extra.append(r + [round(c / totals[i], 6) if totals[i] else None, vs if r[1] > 1 else None, standing])
        out_rows = extra
    if not split:
        # on the final step's row: the median minutes from entering to it, among the journeys that reached it — what a
        # canvas's figure reads (its other rows have none: it is measured end to end)
        columns_out.append("median_minutes_to_convert")
        out_rows = [r + [round(median, 2) if median is not None and r[0] == n else None] for r in out_rows]
    # a share is written as one (99.4%), never as the fraction it is held as (0.994)
    units = {"of_entered": "ratio", "of_previous": "ratio", "lost_from_previous": "ratio"}
    if split:
        units |= {"share_of_step": "ratio", "vs_all": "ratio"}
    return {"columns": columns_out, "rows": out_rows, "units": units,
            "funnel": {"steps": steps, "entered": totals[0], "converted": totals[-1],
                       "conversion": round(totals[-1] / totals[0], 6) if totals[0] else None,
                       "by_step": [{"step": s, "journeys": totals[i]} for i, s in enumerate(steps)],
                       "biggest_drop": drop,
                       "median_minutes_to_convert": median}}


# ── cohort ───────────────────────────────────────────────────────────────────────────────────

def _period_start(moment: date, grain: str) -> date:
    if grain == "day":
        return moment
    if grain == "week":
        return moment - timedelta(days=moment.weekday())
    if grain == "month":
        return moment.replace(day=1)
    if grain == "quarter":
        return date(moment.year, 3 * ((moment.month - 1) // 3) + 1, 1)
    return date(moment.year, 1, 1)


def _shift(start: date, grain: str, n: int) -> date:
    if grain == "day":
        return start + timedelta(days=n)
    if grain == "week":
        return start + timedelta(weeks=n)
    months = {"month": 1, "quarter": 3, "year": 12}[grain] * n
    y, m = divmod(start.month - 1 + months, 12)
    return date(start.year + y, m + 1, 1)


def periods_between(a: date, b: date, grain: str) -> int:
    """Whole periods from period start ``a`` to period start ``b``."""
    if grain == "day":
        return (b - a).days
    if grain == "week":
        return (b - a).days // 7
    months = (b.year - a.year) * 12 + (b.month - a.month)
    return months // {"month": 1, "quarter": 3, "year": 12}[grain]


def _as_day(value: Any) -> Optional[date]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return _parse(str(value)).date()
    except ObjectQueryRefused:
        return None


def compile_cohort(query: CohortQuery | dict, graph: Any, *, dialect: str = "duckdb", overlay: Optional[list] = None,
                   metrics: Optional[list] = None, today: Optional[date] = None) -> CompiledJourney:
    """A cohort table as SQL over its rows, or `ObjectQueryRefused` with why."""
    q: CohortQuery = validated(CohortQuery, query, "cohort")
    dialect = (dialect or "duckdb").lower()
    cells = q.cohorts * (q.periods + 1)
    if cells > MAX_COHORT_CELLS:
        raise ObjectQueryRefused(f"{q.cohorts} cohorts × {q.periods + 1} periods is {cells} cells; a cohort table holds at "
                                 f"most {MAX_COHORT_CELLS} — ask for fewer cohorts or fewer periods")
    for m in q.measures:
        if m.agg not in ("count", "sum") or m.divide_by is not None or m.minus is not None:
            raise ObjectQueryRefused(f"a cohort adds each measure up across its members: '{m.name or m.path}' must be a "
                                     "count or a sum (a share or an average is worked out from them)")
        if not m.name:
            raise ObjectQueryRefused("each cohort measure needs a name of its own")
    time = _time_of(graph, q.object_type, q.time, "cohort")
    now = today or datetime.now(timezone.utc).date()
    end = _parse(q.end).date() if q.end else now + timedelta(days=1)
    last_cohort = _period_start(end - timedelta(days=1), q.grain)
    first_cohort = _shift(last_cohort, q.grain, -(q.cohorts - 1))
    upto = _shift(last_cohort, q.grain, q.periods + 1)          # activity read up to the last cohort's last period
    measures = [m.model_dump() for m in q.measures] + [{"agg": "max", "path": time, "name": "__last"}]
    # the first period of every member is read over ALL their history — a cohort is who was new then, not who was seen
    inner = inner_query({"object_type": q.object_type, "segment": q.segment, "filters": [f.model_dump() for f in q.filters],
                    "measures": measures, "by": [q.key], "time": time, "grain": q.grain}, graph, dialect, overlay, metrics)
    cols = list(inner.columns)
    P, K = quote_name(cols[0], dialect), quote_name(cols[1], dialect)
    names = [m.name for m in q.measures]
    M = [quote_name(c, dialect) for c in cols[2:2 + len(names)]]
    L = quote_name(cols[2 + len(names)], dialect)
    per = ", ".join([f"q.{P} AS p", f"q.{K} AS k"] + [f"q.{c} AS m{i}" for i, c in enumerate(M)] + [f"q.{L} AS last_seen"])
    sums = "".join(f", SUM(per.m{i}) AS m{i}" for i in range(len(M)))
    lo, hi = sql_literal(first_cohort.isoformat(), time), sql_literal(_shift(last_cohort, q.grain, 1).isoformat(), time)
    until = sql_literal(upto.isoformat(), time)
    if q.members is not None:
        return _compile_members(graph, q, inner, P, K, M, L, names, time, dialect)
    nulls = "".join(f", NULL AS m{i}" for i in range(len(M)))
    # one row more, with no cohort: where the data ends, read over every row — a cohort with no members still has an end
    sql = (f"WITH per AS (SELECT {per} FROM ({inner.sql}) AS q), "
           "firsts AS (SELECT k, MIN(p) AS c FROM per GROUP BY k) "
           f"SELECT f.c AS cohort, per.p AS period, COUNT(DISTINCT per.k) AS members{sums}, MAX(per.last_seen) AS last_seen "
           f"FROM per JOIN firsts AS f ON f.k = per.k WHERE f.c >= {lo} AND f.c < {hi} AND per.p < {until} GROUP BY f.c, per.p "
           f"UNION ALL SELECT NULL AS cohort, NULL AS period, 0 AS members{nulls}, MAX(per.last_seen) AS last_seen FROM per")
    plan = [f"Cohort over {q.object_type}: each {q.key} belongs to the {q.grain} of its first row by {time}, read over all "
            "its history.",
            f"The {q.cohorts} cohorts from {first_cohort.isoformat()} to {last_cohort.isoformat()}, each followed "
            f"{q.periods} {q.grain}s after its first.",
            *([f"Each cell adds up {', '.join(names)} across the cohort's members."] if names else []),
            "Counted where the rows live, over all of them."]
    return CompiledJourney("cohort", sql, dialect, q.object_type, plan, inner,
                           shape={"grain": q.grain, "periods": q.periods, "measures": names, "units": _units_of(graph, q),
                                  "first": first_cohort.isoformat(), "last": last_cohort.isoformat(),
                                  "cohorts": q.cohorts})


def _units_of(graph: Any, q: CohortQuery) -> dict:
    """Each summed measure's unit, from the property it sums ("USD" → money in dollars); a count has none."""
    from pramanyx.semantic.object_query import property_at
    out: dict = {}
    for m in q.measures:
        if m.agg != "sum" or not m.path:
            continue
        try:
            _, prop, _ = property_at(graph, q.object_type, m.path)
        except ObjectQueryRefused:
            continue
        unit = str(getattr(prop, "unit", "") or "").strip()
        if unit.upper() in ("USD", "EUR", "GBP", "INR", "JPY") or unit == "$":
            out[m.name] = f"currency:{'USD' if unit == '$' else unit.upper()}"
    return out


def _compile_members(graph: Any, q: CohortQuery, inner: Any, P: str, K: str, M: list[str], L: str, names: list[str], time: str,
                     dialect: str) -> CompiledJourney:
    """The members of one cell: whose first period is the cohort's and who were active ``period_index`` periods later,
    each with what they added up in that period — the largest first (by the first measure, else by when they were last
    seen), one row more than shown, so a cut is known, not guessed."""
    cell = q.members
    assert cell is not None
    cohort = _period_start(_parse(cell.cohort).date(), q.grain)
    at = _shift(cohort, q.grain, cell.period_index)
    lit = lambda d: sql_literal(d.isoformat(), time)  # noqa: E731
    per = ", ".join([f"q.{P} AS p", f"q.{K} AS k"] + [f"q.{c} AS m{i}" for i, c in enumerate(M)] + [f"q.{L} AS last_seen"])
    sums = "".join(f", SUM(per.m{i}) AS m{i}" for i in range(len(M)))
    order = "m0 DESC, member" if M else "last_seen DESC, member"
    sql = (f"WITH per AS (SELECT {per} FROM ({inner.sql}) AS q), "
           "firsts AS (SELECT k, MIN(p) AS c FROM per GROUP BY k) "
           f"SELECT per.k AS member{sums}, MAX(per.last_seen) AS last_seen FROM per JOIN firsts AS f ON f.k = per.k "
           f"WHERE f.c >= {lit(cohort)} AND f.c < {lit(_shift(cohort, q.grain, 1))} "
           f"AND per.p >= {lit(at)} AND per.p < {lit(_shift(at, q.grain, 1))} "
           f"GROUP BY per.k ORDER BY {order} LIMIT {MAX_MEMBERS + 1}")
    plan = [f"Who is in one cell: each {q.key} whose first row by {time} was in the {q.grain} of {cohort.isoformat()}, active "
            f"{cell.period_index} {q.grain}{'s' if cell.period_index != 1 else ''} later ({at.isoformat()}).",
            *([f"With what each added up then: {', '.join(names)}; the largest first."] if names else []),
            "Read where the rows live, over all of them."]
    return CompiledJourney("cohort", sql, dialect, q.object_type, plan, inner,
                           shape={"members": True, "key": q.key.split(".")[-1], "measures": names, "cohort": cohort.isoformat(),
                                  "period": at.isoformat(), "period_index": cell.period_index, "grain": q.grain,
                                  "units": _units_of(graph, q)})


def shape_members(compiled: CompiledJourney, columns: list, rows: list) -> dict:
    """The members of one cell, as a reader reads them: each with what they added up and when last seen; a cut said."""
    s = compiled.shape
    names = list(s["measures"])
    cut = len(rows) > MAX_MEMBERS
    out_rows = [[r[0]] + [round(float(v or 0), 6) for v in list(r)[1:1 + len(names)]]
                + [(_as_day(r[1 + len(names)]) or "") and _as_day(r[1 + len(names)]).isoformat()] for r in rows[:MAX_MEMBERS]]
    said = [f"The {MAX_MEMBERS} largest are listed; the cell holds more."] if cut else []
    return {"columns": [s["key"], *names, "last_seen"], "rows": out_rows, "said": said, "truncated": cut,
            "units": s.get("units") or {},
            "cohort": {"members_of": {"cohort": s["cohort"], "period_index": s["period_index"], "period": s["period"],
                                      "grain": s["grain"]}, "listed": len(out_rows)}}


def shape_cohort(compiled: CompiledJourney, columns: list, rows: list) -> dict:
    """The cohort table a reader reads: a row per cohort and period since its first — members active, their share of the
    cohort, each measure, per member and running per member — and a period the data has not reached, or not finished,
    said as ``young`` with no value, never as nothing."""
    s = compiled.shape
    grain, periods, names = s["grain"], int(s["periods"]), list(s["measures"])
    cells: dict[tuple[date, int], list] = {}
    last_seen: Optional[date] = None
    for r in rows:
        values = list(r)
        seen = _as_day(values[3 + len(names)])
        if seen and (last_seen is None or seen > last_seen):
            last_seen = seen
        cohort, period = _as_day(values[0]), _as_day(values[1])
        if cohort is None or period is None:
            continue
        idx = periods_between(cohort, period, grain)
        if 0 <= idx <= periods:
            cells[(cohort, idx)] = [int(values[2] or 0)] + [float(v or 0) for v in values[3:3 + len(names)]]
    first, last = date.fromisoformat(s["first"]), date.fromisoformat(s["last"])
    # the period the data ends in is not over unless the data reaches its last day
    reached = _period_start(last_seen, grain) if last_seen else None
    finished = reached is not None and _shift(reached, grain, 1) - timedelta(days=1) <= last_seen
    out_rows: list[list] = []
    summary: list[dict] = []
    c = first
    while c <= last:
        size = (cells.get((c, 0)) or [0])[0]
        running = [0.0] * len(names)
        for idx in range(periods + 1):
            at = _shift(c, grain, idx)
            young = reached is None or at > reached or (at == reached and not finished)
            cell = cells.get((c, idx))
            if young:
                out_rows.append([c.isoformat(), idx, at.isoformat(), size, None, None]
                                + [None] * (3 * len(names)) + [True])
                continue
            members = cell[0] if cell else 0
            sums = cell[1:] if cell else [0.0] * len(names)
            running = [a + b for a, b in zip(running, sums)]
            out_rows.append([c.isoformat(), idx, at.isoformat(), size, members,
                             round(members / size, 6) if size else None]
                            + [round(v, 6) for v in sums]
                            + [round(v / size, 6) if size else None for v in sums]
                            + [round(v / size, 6) if size else None for v in running] + [False])
        if size:
            summary.append({"cohort": c.isoformat(), "members": size})
        c = _shift(c, grain, 1)
    young_cells = sum(1 for r in out_rows if r[-1])
    said = ([f"{young_cells} cell{'s' if young_cells != 1 else ''} after {reached.isoformat() if reached else 'the data'} "
             f"{'are' if young_cells != 1 else 'is'} left empty: the data has not reached "
             f"{'them' if young_cells != 1 else 'it'}{'' if finished else ', or that ' + grain + ' is not over'}."]
            if young_cells else [])
    columns_out = (["cohort", "period_index", "period", "cohort_members", "members", "share"]
                   + names + [f"{n}_per_member" for n in names] + [f"{n}_per_member_to_date" for n in names] + ["young"])
    units = {"share": "ratio"}
    for n, unit in (s.get("units") or {}).items():
        for col in (n, f"{n}_per_member", f"{n}_per_member_to_date"):
            units[col] = unit
    return {"columns": columns_out, "rows": out_rows, "said": said, "units": units,
            "cohort": {"grain": grain, "periods": periods, "measures": names, "cohorts": summary,
                       "data_ends": last_seen.isoformat() if last_seen else None,
                       "last_period_finished": bool(finished)}}
