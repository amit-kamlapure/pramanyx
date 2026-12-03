"""Governed metrics side by side, against another period and against the whole (2026-12-03, rebuilding the Weekly
Merchandising Review as a canvas a person builds by hand: "Revenue, Prior revenue, Δ Revenue %, Units sold, Return rate,
Δ vs store" by category, for the review week against the week before).

One canvas query reads them all, each the governed metric it is — never worked out in a page:

* ``metrics`` — several metrics read with the same ``by``, ``grain`` and period, their rows put side by side on the
  groups (and periods) they share. ``by`` is written as the first metric reads it; each other metric reads the same
  column through its own links (units sold is counted on inventory items, revenue on order items).
* ``compare`` — ``"prior"``: each metric also over the period just before, of the same length; ``"year"``: over the
  same days 52 weeks earlier. A row gains ``<m>_prior`` (or ``<m>_last_year``) and how far it moved: ``<m>_change``,
  relative, for an amount; ``<m>_change_pts``, in percentage points, for a rate.
* ``with_whole`` — each metric over every group (per period, with a grain) as ``<m>_all``; a row gains
  ``<m>_vs_all_pts`` for a rate (a category's return rate against the store's) and ``<m>_share`` for an amount.

A comparison needs both ends of the period (``start`` and ``end``), and says so when it has not.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Callable, Optional

#: How far back ``compare`` reads: the period before, or the same days a year (52 weeks) earlier.
COMPARES = ("prior", "year")
YEAR = timedelta(days=364)

#: ``read_one(metric, by, grain, start, end, filters=None)`` — ``filters`` keep one group's members (`read`).
ReadOne = Callable[..., dict]


class SetRefused(ValueError):
    """A metric set that cannot be read as asked, said in words."""


def _day(v: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(v)[:10])
    except (TypeError, ValueError):
        return None


def _num(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _rate(unit: str) -> bool:
    u = (unit or "").lower()
    return u.startswith("ratio") or u.startswith("percent") or u == "%" or u.startswith("share")


def whole_percent(unit: str) -> bool:
    """A rate kept as a percent of 100 (``percent 0-100``: a gross margin of 51.9) rather than a fraction (0.519)."""
    u = (unit or "").strip().lower()
    return u.startswith("percent") and "100" in u


def as_fraction(v: Any, unit: str) -> Optional[float]:
    """A metric's figure as a canvas reads a rate: a fraction, so 51.9 kept as a percent of 100 is 0.519 — written 51.9%,
    and its move against another period in points, as every other rate's (2026-12-03, Metrics rebuilt as a canvas: a
    gross margin of 51.9 was written 5,186% and its move of 0.05 points as 5.37)."""
    x = _num(v)
    return x / 100 if x is not None and whole_percent(unit) else x


def unit_of(unit: str) -> Optional[str]:
    """A metric's unit as a canvas table writes it: money in dollars, a rate as a fraction (``ratio`` — 0.124 is 12.4%,
    and 1.7 is 170%, never guessed from its size); a count as a number."""
    u = (unit or "").strip().lower()
    if u == "$" or u.startswith("usd") or u.startswith("currency"):
        return "currency:USD"
    if _rate(u):
        return "ratio"
    return None


def _key(row: list, n: int, shift: Optional[timedelta], grain: bool) -> tuple:
    """A row's groups (and period, moved by ``shift`` onto the period it is compared with), as one key."""
    head = list(row[:n])
    if grain and head:
        d = _day(head[-1])
        head[-1] = (d + shift).isoformat() if d and shift else (d.isoformat() if d else head[-1])
    return tuple(str(v) for v in head)


#: The most reads a set asks at once (12 since 2026-12-03: a set of nine groups read in two waves).
PARALLEL = 12


#: The most a set asks at once while it reads a metric group by group: one small read per group, each the governed query
#: it is — every one of a map's centres in one wave (2026-12-03: ten centres × two rates in two waves of sixteen, after
#: the set's other reads, took 32 s; eight such reads at once take what one takes).
PARALLEL_EACH = 40


def _read_all(plan: dict, read_one: ReadOne, parallel: int = PARALLEL) -> dict:
    """Each planned read's answer by its key, read side by side; the first refusal is raised as it was."""
    from concurrent.futures import ThreadPoolExecutor
    if len(plan) <= 1:
        return {k: read_one(*a) for k, a in plan.items()}
    with ThreadPoolExecutor(max_workers=min(parallel, len(plan))) as pool:
        futures = {k: pool.submit(read_one, *a) for k, a in plan.items()}
        return {k: f.result() for k, f in futures.items()}


def shift_of(compare: Optional[str], start: Any, end: Any) -> timedelta:
    """How far back a comparison reads: the period just before (its own length), or 52 weeks; refused in words when the
    period has no two ends or the comparison is not one of ours."""
    if compare not in COMPARES:
        raise SetRefused(f"compare is one of {', '.join(COMPARES)}")
    s, e = _day(start), _day(end)
    if not (s and e):
        raise SetRefused("a comparison needs the period's start and end, as days")
    return (e - s) if compare == "prior" else YEAR


def back_period(start: Any, end: Any, shift: timedelta) -> tuple[str, str]:
    """The period a comparison reads: this one moved back by ``shift``."""
    return (_day(start) - shift).isoformat(), (_day(end) - shift).isoformat()  # type: ignore[operator]


def compared(now: dict, back: dict, n: int, grain: bool, compare: str, shift: timedelta) -> dict:
    """An object query's answer beside the same query over the period it is compared with (2026-12-03, Fulfilment Ops
    Command on a canvas: orders placed, shipped, delivered and returned, each against the period before). Its first
    ``n`` columns are its groups (and period, with a grain); each other column ``m`` gains ``m_prior`` (or
    ``m_last_year``) and ``m_change``, how far it moved — relative, as an amount or a count moves. A group of the other
    period alone is not a row of this one."""
    cols = list(now.get("columns") or [])
    tag = "prior" if compare == "prior" else "last_year"
    was = {_key(r, n, shift, grain): r for r in back.get("rows") or []}
    measures = cols[n:]
    rows = []
    for r in now.get("rows") or []:
        then = was.get(_key(r, n, None, grain))
        extra: list = []
        for j, _m in enumerate(measures):
            a = _num(r[n + j]) if len(r) > n + j else None
            b = _num(then[n + j]) if then is not None and len(then) > n + j else None
            extra += [b, (round((a - b) / b, 6) if a is not None and b else None)]
        rows.append([*r, *extra])
    added = [c for m in measures for c in (f"{m}_{tag}", f"{m}_change")]
    units = {**(now.get("units") or {}), **{f"{m}_change": "ratio" for m in measures}}
    return {**now, "columns": [*cols, *added], "rows": rows, "units": units, "compare": compare}


def _groups_of(first: dict, nby: int) -> list[tuple]:
    groups: list[tuple] = []
    for r in first.get("rows") or []:
        g = tuple(r[:nby])
        if g not in groups:
            groups.append(g)
    return groups


def _each_plan(each: dict[str, list], first: dict, nby: int, grain: Optional[str], start: Any, end: Any,
               back: Optional[tuple]) -> dict:
    """The reads of each metric read group by group: once per group the first metric's rows hold, kept to the group's
    members by ``paths``."""
    plan: dict[tuple, tuple] = {}
    groups = _groups_of(first, nby)
    # A group its first value names alone — every centre's name its own — is kept to that value alone: a centre's latitude
    # and longitude beside its name tripled the joins each read ran, and matched a float exactly (2026-12-03, app speed).
    firsts = [g[0] for g in groups] if groups and nby > 1 else []
    named = bool(firsts) and None not in firsts and len(set(map(str, firsts))) == len(firsts)
    for name, paths in each.items():
        for g in groups:
            filters = [{"path": p, "op": "=", "value": v} for p, v in (zip(paths[:1], g[:1]) if named else zip(paths, g)) if v is not None]
            plan[("now", name, g)] = (name, [], grain, start, end, filters)
            if back:
                plan[("back", name, g)] = (name, [], grain, *back, filters)
    return plan


def _each_answers(each: dict[str, list], got: dict, first: dict, nby: int, grain: Optional[str], back: Optional[tuple]) -> dict:
    """Each metric read group by group, its answers put together as if it had been grouped: the groups' values, its
    period (with a grain), its value."""
    groups = _groups_of(first, nby)
    out: dict = {}
    for name in each:
        for when in ("now", "back") if back else ("now",):
            rows: list = []
            unit = label = None
            for g in groups:
                a = got[(when, name, g)]
                unit, label = unit or a.get("unit"), label or a.get("label")
                rows += [[*g, *r] for r in a.get("rows") or []]
            head = list(first.get("columns") or [])[:nby]
            out[(when, name)] = {"columns": [*head, *(["period"] if grain else []), name], "rows": rows, "unit": unit,
                                 "label": label}
    return out


def _read_each(each: dict[str, list], first: dict, nby: int, grain: Optional[str], start: Any, end: Any,
               back: Optional[tuple], read_one: ReadOne) -> dict:
    """Each such metric read once per group the first metric's rows hold, kept to the group's members by ``paths`` — its
    answers put together as if it had been grouped: the groups' values, its period (with a grain), its value."""
    got = _read_all(_each_plan(each, first, nby, grain, start, end, back), read_one, PARALLEL_EACH)
    return _each_answers(each, got, first, nby, grain, back)


def _read_pipelined(plan: dict, read_one: ReadOne, first_key: tuple, then: Optional[Callable[[dict], dict]]) -> dict:
    """The set's reads side by side — and, the moment the first metric answers, the reads its groups need (`then`) beside
    the rest still on their way, never after them. The first refusal is raised as it was."""
    from concurrent.futures import ThreadPoolExecutor
    if then is None:
        return _read_all(plan, read_one)
    with ThreadPoolExecutor(max_workers=PARALLEL_EACH) as pool:
        futures = {k: pool.submit(read_one, *a) for k, a in plan.items()}
        more = then(futures[first_key].result())
        futures.update({k: pool.submit(read_one, *a) for k, a in more.items()})
        return {k: f.result() for k, f in futures.items()}


#: What each of a set's reads is, said above its statement.
READ_WORDS = {"now": "the period", "back": "the period it is compared with", "all": "over every group"}


def statements_of(got: dict, labels: dict, compare: Optional[str]) -> dict:
    """Every statement a set ran, each under a line saying which metric and which read it is (2026-12-03: a canvas's metric
    query showed no SQL in the Data tab — a set ran a statement for each metric and said none of them). ``{}`` when no read
    said its statement; a read group by group says its first."""
    out: list[str] = []
    dialect = ""
    for key, answer in got.items():
        if not (isinstance(key, tuple) and len(key) == 2 and key[0] in READ_WORDS and isinstance(answer, dict)):
            continue
        sql = str(answer.get("sql") or "").strip().rstrip(";")
        if not sql:
            continue
        dialect = dialect or str(answer.get("dialect") or "")
        what = READ_WORDS[key[0]] if key[0] != "back" else ("the period before" if compare == "prior" else "a year earlier")
        out.append(f"-- {labels.get(key[1], key[1])}, {what}\n{sql}")
    return {"sql": ";\n\n".join(out) + ";", **({"dialect": dialect} if dialect else {})} if out else {}


def read(args: dict, read_one: ReadOne, translate: Callable[[str, list], Any]) -> dict:
    """The set's rows. ``read_one(metric, by, grain, start, end)`` answers one governed metric as the canvas's metric op
    does (``columns``, ``rows``, ``unit``, ``label``); ``translate(metric, by)`` is ``by`` as that metric reads it."""
    names = [str(m) for m in (args.get("metrics") or []) if str(m or "").strip()] or [str(args.get("metric") or "")]
    if not names[0]:
        raise SetRefused("a metric set names its metrics")
    by = list(args.get("by") or [])
    grain = args.get("grain") or None
    start, end = args.get("start") or None, args.get("end") or None
    compare = args.get("compare") or None
    if compare and compare not in COMPARES:
        raise SetRefused(f"compare is one of {', '.join(COMPARES)}")
    whole = bool(args.get("with_whole"))
    if compare and not (_day(start) and _day(end)):
        raise SetRefused("a comparison needs the period's start and end, as days")
    shift: Optional[timedelta] = None
    if compare == "prior":
        shift = _day(end) - _day(start)  # type: ignore[operator]
    elif compare == "year":
        shift = YEAR
    n = len(by) + (1 if grain else 0)

    # every read the set needs, asked at once: each is its own governed query, and none waits on another
    s_day, e_day = _day(start), _day(end)
    back = ((s_day - shift).isoformat(), (e_day - shift).isoformat()) if compare else None  # type: ignore[operator]
    plan: dict[tuple, tuple] = {}
    # a metric its groups' path reaches only across a one-to-many link (an order's centres, through its lines) is
    # never grouped by it — each row would count twice; it is read once per group, kept to that group's members
    each: dict[str, list] = {}
    for i, name in enumerate(names):
        mine = by if i == 0 else translate(name, by)
        if isinstance(mine, dict):
            each[name] = list(mine.get("each") or [])
        else:
            plan[("now", name)] = (name, mine, grain, start, end)
            if back:
                plan[("back", name)] = (name, mine, grain, *back)
        if whole:
            plan[("all", name)] = (name, [], grain, start, end)
    got = _read_pipelined(plan, read_one, ("now", names[0]),
                          (lambda first: _each_plan(each, first, len(by), grain, start, end, back)) if each else None)
    if each:
        got.update(_each_answers(each, got, got[("now", names[0])], len(by), grain, back))

    first: Optional[dict] = None
    keys: list[tuple] = []
    head: list = []
    cols: dict[str, dict] = {}            # column -> key -> value
    units: dict[str, str] = {}
    labels: dict[str, str] = {}
    said: list[str] = []
    for name in names:
        out = got[("now", name)]
        if first is None:
            first = out
            head = list(out.get("columns") or [])[:n]
        unit = str(out.get("unit") or "")
        labels[name] = str(out.get("label") or name)
        u = unit_of(unit)
        if u:
            units[name] = u
        here: dict = {}
        for row in out.get("rows") or []:
            k = _key(row, n, None, bool(grain))
            here[k] = as_fraction(row[n], unit) if len(row) > n else None
            if k not in keys:
                keys.append(k)
        cols[name] = here
        if out.get("truncated"):
            said.append(f"{labels[name]} has more groups than were read.")
        if compare:
            then = got[("back", name)]
            was = {_key(r, n, shift, bool(grain)): (as_fraction(r[n], unit) if len(r) > n else None) for r in then.get("rows") or []}
            tag = "prior" if compare == "prior" else "last_year"
            cols[f"{name}_{tag}"] = was
            if u:
                units[f"{name}_{tag}"] = u
            move: dict = {}
            for k, now in here.items():
                then = was.get(k)
                if now is None or then is None:
                    move[k] = None
                elif _rate(unit):
                    move[k] = round((now - then) * 100, 4)
                else:
                    move[k] = round((now - then) / then, 6) if then else None
            cname = f"{name}_change_pts" if _rate(unit) else f"{name}_change"
            cols[cname] = move
            units[cname] = "pp" if _rate(unit) else "ratio"
        if whole:
            all_out = got[("all", name)]
            alls = {(_key(r, 1, None, True) if grain else ()): as_fraction(r[1 if grain else 0], unit)
                    for r in all_out.get("rows") or [] if r}
            cols[f"{name}_all"] = {k: alls.get(k[len(by):] if grain else ()) for k in here}
            if u:
                units[f"{name}_all"] = u
            vs: dict = {}
            for k, now in here.items():
                a = alls.get(k[len(by):] if grain else ())
                if now is None or a is None:
                    vs[k] = None
                elif _rate(unit):
                    vs[k] = round((now - a) * 100, 4)
                else:
                    vs[k] = round(now / a, 6) if a else None
            vname = f"{name}_vs_all_pts" if _rate(unit) else f"{name}_share"
            cols[vname] = vs
            units[vname] = "pp" if _rate(unit) else "ratio"
    order = list(cols)
    rows = [[*k, *[cols[c].get(k) for c in order]] for k in keys]
    return {"columns": [*head, *order], "rows": rows, "units": units, "labels": labels,
            "said": said, "metric": names[0], "metrics": names, "governed": True, **statements_of(got, labels, compare),
            **({"by_column": first.get("by_column")} if first and first.get("by_column") else {})}
