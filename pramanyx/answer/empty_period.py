"""An answer with nothing in it says why (2026-12-08).

"What was revenue yesterday?" came back as ``NULL`` — in Home, the Ask panel and the Data Canvas alike — because the
source's latest day was the day before. A reader took a database word for a bug. The clock's own rule is that a period
with no data says so (`kernel/clock`): here it does, in a sentence, with the latest day that has data and its figure.

And the same for a figure that no period can give: an approved metric whose filter names a value the data does not
hold reads NULL everywhere, and said nothing.

Nothing here writes SQL of its own from scratch: the probe is the answer's own statement with its period lifted off
(the latest day its own rows reach), and the latest day's figure is the answer's own statement moved to that day.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Optional

_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December")
_ISO_DAY = re.compile(r"((?:19|20)\d{2})-(\d{2})-(\d{2})")


def day_said(d: date) -> str:
    return f"{d.day} {_MONTHS[d.month - 1]} {d.year}"


def nothing_came_back(columns: list, rows: list) -> bool:
    """No row, or one row whose every cell is empty — an aggregate over nothing."""
    if not rows:
        return True
    if len(rows) != 1:
        return False
    return all(c is None or (isinstance(c, str) and c.strip() in ("", "NULL", "None", "nan", "NaN")) for c in rows[0])


@dataclass
class Period:
    column: str          # the dated column, as the statement writes it
    start: date
    end: date            # exclusive
    probe: str = ""      # the statement's own rows with the period lifted off: MAX(column)

    @property
    def one_day(self) -> bool:
        return (self.end - self.start).days == 1


def _day(node) -> Optional[date]:
    from sqlglot import exp
    for lit in ([node] if isinstance(node, exp.Literal) else list(node.find_all(exp.Literal))):
        if lit.is_string:
            m = _ISO_DAY.match(str(lit.this).strip())
            if m:
                try:
                    return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                except ValueError:
                    return None
    return None


def period_of(sql: str, dialect: str = "") -> Optional[Period]:
    """The one period the statement's rows are cut to — ``col >= 'start' AND col < 'end'`` in one select — with the
    probe that lifts it off. None when it names none, or more than one (a comparison of two periods is not one empty
    period)."""
    try:
        import sqlglot
        from sqlglot import exp
        tree = sqlglot.parse_one(sql, read=dialect or None)
    except Exception:  # noqa: BLE001 — a statement that cannot be read names no period here
        return None
    found: list[tuple[Any, Any, Any, date, date]] = []
    for sel in tree.find_all(exp.Select):
        where = sel.args.get("where")
        if where is None:
            continue
        lows, highs = {}, {}
        for cmp in where.find_all(exp.GTE, exp.GT, exp.LT, exp.LTE):
            if cmp.find_ancestor(exp.Select) is not sel:
                continue
            col, d = cmp.this, _day(cmp.expression)
            if d is None or not list(col.find_all(exp.Column)) and not isinstance(col, exp.Column):
                continue
            key = col.sql(dialect=dialect or None)
            if isinstance(cmp, (exp.GTE, exp.GT)):
                lows[key] = (cmp, col, d if isinstance(cmp, exp.GTE) else d + timedelta(days=1))
            else:
                highs[key] = (cmp, col, d if isinstance(cmp, exp.LT) else d + timedelta(days=1))
        for btw in where.find_all(exp.Between):
            if btw.find_ancestor(exp.Select) is not sel:
                continue
            lo, hi = _day(btw.args.get("low")), _day(btw.args.get("high"))
            if lo and hi:
                key = btw.this.sql(dialect=dialect or None)
                lows[key], highs[key] = (btw, btw.this, lo), (btw, btw.this, hi + timedelta(days=1))
        for key in lows.keys() & highs.keys():
            found.append((sel, lows[key], highs[key], lows[key][2], highs[key][2]))
    if len(found) != 1:
        return None
    sel, low, high, start, end = found[0]
    if end <= start:
        return None
    probe = sel.copy()
    true = exp.true()
    # the copy's own predicates, found again by their text
    drop = {low[0].sql(dialect=dialect or None), high[0].sql(dialect=dialect or None)}
    for cmp in list(probe.args["where"].find_all(exp.GTE, exp.GT, exp.LT, exp.LTE, exp.Between)):
        if cmp.sql(dialect=dialect or None) in drop:
            cmp.replace(true.copy())
    col_sql = low[1].sql(dialect=dialect or None)
    probe.set("expressions", [exp.alias_(exp.Max(this=low[1].copy()), "latest")])
    for arg in ("group", "order", "limit", "having", "qualify", "distinct", "offset"):
        probe.set(arg, None)
    with_ = tree.args.get("with") or tree.args.get("with_")
    if with_ is not None and probe.args.get("with") is None and sel is not tree:
        probe.set("with", with_.copy())
    return Period(column=col_sql, start=start, end=end, probe=probe.sql(dialect=dialect or None))


@dataclass
class Said:
    sentence: str
    kind: str                       # "no_data_yet" | "no_rows_in_period" | "no_figure"
    latest: Optional[date] = None
    latest_value: Any = None

    def receipt(self) -> dict:
        return {"guard": "empty_result", "action": "said_empty", "kind": self.kind, "detail": self.sentence,
                "caveat": self.sentence}


def _first_cell(result) -> Any:
    rows = getattr(result, "rows", None) or []
    if getattr(result, "error", None) or not rows or not rows[0]:
        return None
    return rows[0][0]


def _moved(sql: str, period: Period, day: date) -> str:
    """The statement with its period moved to ``day`` — the two dates it names, where it names them."""
    a, b = period.start.isoformat(), period.end.isoformat()
    mark = "\x00"
    return (sql.replace(f"'{a}", f"'{mark}").replace(f"'{b}", f"'{(day + timedelta(days=1)).isoformat()}")
            .replace(f"'{mark}", f"'{day.isoformat()}"))


def explain(db, sql: str, columns: list, rows: list, *, dialect: str = "", label: str = "",
            filters: Optional[list[str]] = None, figure: Any = None) -> Optional[Said]:
    """Why ``sql`` gave nothing, in a sentence — or None when it gave something. ``figure(column, value)`` writes the
    latest day's value as the answer writes figures; ``label`` and ``filters`` are the governed metric's, when one
    was read."""
    if not nothing_came_back(columns, rows):
        return None
    what = (label or "").strip() or "This"
    period = period_of(sql, dialect)
    latest: Optional[date] = None
    if period is not None and db is not None:
        try:
            cell = _first_cell(db.execute("empty_period_probe", period.probe, internal=True))
            m = _ISO_DAY.match(str(cell or "").strip())
            if m:
                latest = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except Exception as exc:  # noqa: BLE001 — without the probe the period is still said empty
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "empty period: the latest-day probe is best-effort", counter="answer.empty_period.probe")
    if period is not None:
        span = (day_said(period.start) if period.one_day
                else f"{day_said(period.start)} to {day_said(period.end - timedelta(days=1))}")
        if latest is None:
            # the period lifted off, and still nothing: the definition itself matches no rows
            return Said(sentence=_no_figure(what, filters), kind="no_figure") if db is not None else Said(
                sentence=f"No data is recorded for {span}.", kind="no_rows_in_period")
        if latest >= period.start:
            return Said(sentence=(f"No rows match for {span}, though the data runs to {day_said(latest)} — the "
                                  "figure's own filters leave nothing in that period."),
                        kind="no_rows_in_period", latest=latest)
        value_said = ""
        value = None
        if period.one_day:
            try:
                # the answer's own statement on another day: checked and audited as the answer's was, never internal
                value = _first_cell(db.execute("empty_period_latest", _moved(sql, period, latest)))
                if value is not None and str(value).strip() not in ("", "NULL", "None"):
                    col = str((columns or [""])[-1])
                    value_said = f" ({figure(col, value) if figure else value})"
                else:
                    value = None
            except Exception as exc:  # noqa: BLE001 — the latest day is said without its figure
                from pramanyx.kernel.errors import tolerate
                tolerate(exc, "empty period: the latest day's figure is best-effort", counter="answer.empty_period.value")
        return Said(sentence=(f"No data is recorded for {span} yet. The latest day with data is "
                              f"{day_said(latest)}{value_said}."),
                    kind="no_data_yet", latest=latest, latest_value=value)
    if label:
        return Said(sentence=_no_figure(what, filters), kind="no_figure")
    return None


def _no_figure(what: str, filters: Optional[list[str]]) -> str:
    kept = "; ".join(str(f) for f in (filters or []) if str(f).strip())
    return (f"{what} has no figure: its definition matches no rows in this data"
            + (f" (it keeps only rows where {kept})" if kept else "")
            + ". It returns nothing for any period until its formula or that filter is corrected.")
