"""What every SQL-writing prompt is told about the engine and the clock.

Measured 2026-09-29 on five Agent-mode runs against theLook (BigQuery), prompts captured:
no prompt that asked a model for SQL named the engine, today's date or how far the data
runs. What that cost, run by run:

- the intake placed "last 6 months" in 2024, because a model that is not told the date
  guesses it from the sample values; code re-anchored the window on the temporal path
  and not on the cross-sectional one, and one re-run answered June–November 2024;
- the analyst wrote ``created_at <= '2026-07-31'`` on a TIMESTAMP column, which drops
  the last day of the period (July published 3.6% under);
- an intake that returned nothing left the analyst with no window at all; it anchored on
  ``CURRENT_DATE``, and the "biggest rise" it reported was a month still filling, with
  rows dated a week into the future;
- the analyst wrote ``DATEADD(month, -13, CURRENT_DATE)`` and ``DATE_TRUNC('month', x)``
  and lost two statements to the engine before finding BigQuery's spelling by trial;
- the writer scheduled a recommendation for "Q1 2026", nine months in the past.

Each prompt now carries the same short block: the dialect to write and the date — today on the person's clock, with
every relative period counted from it (`kernel/clock.py`, 2026-11-17: one definition of "yesterday" for the whole
platform; a source still revising its recent days makes them provisional, never moves the period) — and every
window is handed over as a half-open filter, ready to paste, so the end bound is never
the model's to spell.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Optional

#: The engine's name as a person writing SQL for it would say it. An unlisted dialect is
#: named as sqlglot names it — never left out.
#: DE-3b: derived from each engine's declaration (`sql_name`, else its label), so the prompt
#: names a new engine the day it is declared.
from pramanyx.connectors.declarations import derive_engine_names  # noqa: E402

_ENGINE_NAMES = derive_engine_names()


def today_utc() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def engine_dialect(conn) -> str:
    """The dialect a statement written for ``conn`` is in — the engine's own where it runs
    SQL as written, DuckDB's where the door translates (GM-1's `authored_dialect`)."""
    if conn is None:
        return ""
    try:
        from pramanyx.db.dialects import authored_dialect
        return str(authored_dialect(conn) or "")
    except Exception:
        return str(getattr(conn, "dialect", "") or "")


def settled_day(today: str, coverage_end: str = "", settle_days: int = 1) -> str:
    """The last day whose rows are complete. ``settle_days`` before today when the data
    reaches that far (a source that restates its recent days is "in progress" for longer
    than one day — `settling.learned_lag_days`); the data's own last day when it stops
    earlier (a closed dataset's final day is as complete as it will ever be)."""
    try:
        t = date.fromisoformat((today or "")[:10])
    except ValueError:
        return (coverage_end or "")[:10]
    last = (t - timedelta(days=max(1, int(settle_days or 1)))).isoformat()
    end = (coverage_end or "")[:10]
    return min(end, last) if end else last


def dialect_line(conn=None, *, dialect: str = "") -> str:
    """The engine half of the block alone — for a prompt whose SQL must stay dynamic (a computed
    property's formula reads today's date at query time, so it is told the engine, not the clock).
    "" when the engine is not known, never guessed."""
    d = (dialect or engine_dialect(conn) or "").strip().lower()
    if not d:
        return ""
    return f"SQL DIALECT: {_ENGINE_NAMES.get(d, d)} — write every statement for this engine, in its own spelling."


def clock_block(*, today: str = "", coverage_end: str = "", settle_days: int = 1) -> str:
    """The clock half of every prompt, alone — the platform's one definition of the date (`kernel/clock.py`, the user,
    2026-11-17: "Yesterday means day before current date.. based on the users time setting.. if no data exists, it
    should say so"): today on the person's clock, every relative period counted from it and never moved. A source that
    keeps revising its recent days (``settle_days``) makes their figures provisional — said — and no longer moves the
    period back to a settled day. ``today`` (an ISO date) fixes the day when a caller has one."""
    from pramanyx.kernel.clock import clock_line, person_clock, provisional_line
    clock, now = person_clock(), None
    if (today or "")[:10]:
        try:
            fixed = date.fromisoformat(today[:10])
            clock, now = "", datetime(fixed.year, fixed.month, fixed.day, 12, tzinfo=timezone.utc)
        except ValueError:
            now = None
    said = clock_line(clock, now)
    if coverage_end:
        said += f" The data runs to {(coverage_end or '')[:10]}: a period after that has no rows yet — say so."
    if (provisional := provisional_line(settle_days, clock, now)):
        said += " " + provisional
    return said + " Never anchor a window on CURRENT_DATE or NOW(): use the literal dates you are given."


def sql_context(conn=None, *, dialect: str = "", today: str = "", coverage_end: str = "",
                settle_days: int = 1) -> str:
    """The block: one line for the engine, one for the clock (`clock_block`). The engine half is left out only when
    nothing is known of it, never guessed."""
    lines: list[str] = []
    engine = dialect_line(conn, dialect=dialect)
    if engine:
        lines.append(engine)
    lines.append(clock_block(today=today, coverage_end=coverage_end, settle_days=settle_days))
    return "\n".join(lines)


def window_filter(column: str, start: str, end: str) -> str:
    """A period as the filter to paste: ``col >= 'start' AND col < 'day after end'``.

    Half-open, with plain quoted dates: the end bound is the day AFTER the period's last
    day, so a TIMESTAMP column keeps that whole day (``<= '2026-07-31'`` keeps only its
    first instant), and a quoted date compares with DATE and TIMESTAMP columns alike on
    every engine here, where ``DATE '…'`` against a TIMESTAMP does not. Empty when the
    period or the column is unknown."""
    col, s, e = (column or "").strip(), (start or "")[:10], (end or "")[:10]
    if not (col and s and e):
        return ""
    try:
        after = (date.fromisoformat(e) + timedelta(days=1)).isoformat()
    except ValueError:
        return ""
    return f"{col} >= '{s}' AND {col} < '{after}'"


def window_text(label: str, start: str, end: str, column: str = "") -> str:
    """How a period is written into a prompt: its label, its inclusive dates, and — when
    the date column is known — the filter that selects exactly it."""
    s, e = (start or "")[:10], (end or "")[:10]
    head = f"{label} ({s} to {e} inclusive)" if s and e else (label or "")
    f = window_filter(column, s, e)
    return f"{head} — filter: {f}" if f else head


def learned_settle_days(connection_id: Optional[str]) -> int:
    """How many days back this source's rows stop moving (1 when nothing is learned)."""
    try:
        from pramanyx.settling.store import learned_lag_days
        return int(learned_lag_days(connection_id or "") or 1)
    except Exception:
        return 1


def timestamp_window_hint(period: dict) -> str:
    """Translate each named calendar range separately, including days which change UTC offset."""
    from pramanyx.kernel.clock import day_in_utc

    if not period or period["clock"] == "UTC":
        return ""
    windows = []
    for prefix in ("", "compared_"):
        if prefix + "start" not in period:
            continue
        first = date.fromisoformat(period[prefix + "start"])
        last = date.fromisoformat(period[prefix + "end"])
        start = day_in_utc(first, period["clock"])[0]
        end = day_in_utc(last, period["clock"])[1]
        windows.append(f"{first} through {last} = [{start.isoformat()}, {end.isoformat()})")
    return ("For timestamp instants use these inclusive starts and exclusive ends in UTC: "
            + ", ".join(windows) + ". Group by local day in " + period["clock"]
            + ". Keep calendar DATE columns as dates. Do not assume the zone of a naive timestamp.")


def date_filter_note(sql: str, dialect: str, period: dict) -> str:
    """Identify direct date casts that rely on the source zone. Never infer the column's stored zone."""
    if not period or period["clock"] == "UTC" or not sql:
        return ""
    import sqlglot
    from sqlglot import exp

    dates = set()
    for prefix in ("", "compared_"):
        if prefix + "start" in period:
            end = date.fromisoformat(period[prefix + "end"])
            dates.update((period[prefix + "start"], end.isoformat(), (end + timedelta(days=1)).isoformat()))
    try:
        tree = sqlglot.parse_one(sql, read=dialect)
    except (sqlglot.errors.SqlglotError, ValueError, RecursionError):
        return ""  # The receipt must still work with a connector-specific statement.
    for predicate in tree.find_all(exp.EQ, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.Between):
        for value in predicate.iter_expressions():
            if not isinstance(value, (exp.Date, exp.Cast)) or not isinstance(value.this, exp.Column):
                continue
            cast = isinstance(value, exp.Cast) and value.is_type("date")
            if not cast and not (isinstance(value, exp.Date) and not value.args.get("zone")):
                continue
            if any(lit.is_string and lit.this in dates for lit in predicate.find_all(exp.Literal)):
                return (f"The date filter on {value.this.name} uses the source's calendar. "
                        f"If it stores instants, check the day boundaries against {period['clock']}.")
    return ""
