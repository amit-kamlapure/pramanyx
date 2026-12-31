"""What "today", "yesterday" and "last month" mean — one definition, for the platform and the coworker alike.

The user, 2026-11-17, after a scheduled "yesterday" on theLook was answered for 19 Oct: "there cannot be disagreement..
it has to be one stop shop for this.. Yesterday means day before current date.. based on the users time setting.. if no
data exists, it should say so.. thats it" — "applicable to entire ecosystem: harness and the platform".

Before this, three places each said what "yesterday" was, all in UTC: the scheduled run's note (moved back by the
source's learned settling lag), the SQL prompt's "newest day to read" (counted back from the settled day), and the
model's own reading. Now:

- **The person's clock** is one order (`person_clock`): a zone the person named, else the one they set for themselves,
  else the one they are in (the browser's, sent on every request as ``X-Pramanyx-Clock``), else the one the workspace
  they are in set, else the organisation's, else UTC (`resolve_clock` — the one resolver, `GET /me/clock` included).
- **A period is counted from today in that clock** (`periods`): yesterday is the day before today; last week the
  Monday–Sunday week before this one; last month the calendar month before this one; last quarter the whole quarter
  before this one (2026-12-08 audit: a deep run read it as the trailing three months); the last N days the N whole days
  ending yesterday, today being unfinished (`period_named`, 2026-11-26: two answers to one eval read "the last 30
  days" as 27 Oct–25 Nov and 28 Oct–26 Nov).
- **A period is never moved.** A source that keeps revising its recent days makes their figures provisional — said in
  one line — and never changes the day asked about. When the data holds nothing for the period, the answer says so.
"""
from __future__ import annotations

import re

import contextvars
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Optional

#: The browser's IANA zone, sent by the app and the coworker on every request to the API.
CLOCK_HEADER = "X-Pramanyx-Clock"

_here: contextvars.ContextVar[str] = contextvars.ContextVar("pramanyx_clock_here", default="")


def readable_zone(name: str) -> str:
    """``name`` when it is an IANA zone this install can read, else ""."""
    name = (name or "").strip()
    if not name or len(name) > 64:
        return ""
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo(name)
        return name
    except Exception:  # noqa: BLE001 — a zone this install cannot read is passed over, never guessed at
        return ""


def set_clock_here(zone: str) -> "contextvars.Token[str]":
    return _here.set(readable_zone(zone))


def reset_clock_here(token: "contextvars.Token[str]") -> None:
    _here.reset(token)


def clock_here() -> str:
    """The zone the person's browser is in, for this request — "" when none was sent."""
    return _here.get()


def _own_clock() -> str:
    try:
        from pramanyx.db.user_prefs import preferred_timezone
        return readable_zone(preferred_timezone())
    except Exception as exc:  # noqa: BLE001 — a preference that cannot be read leaves the next clock in the order
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the person's own clock could not be read", counter="kernel.clock.preference")
        return ""


def _workspace_clock() -> str:
    """The zone the workspace this request is in set for itself (its own override, never the organisation's value
    read through it) — "" when the request names no workspace or the workspace set none."""
    try:
        from pramanyx.workspace.context import current_workspace_id
        ws_id = current_workspace_id()
        if not ws_id:
            return ""
        from pramanyx.workspace.store import get_workspace
        ws = get_workspace(ws_id)
        return readable_zone(str(((ws.settings_override if ws else {}) or {}).get("timezone") or ""))
    except Exception as exc:  # noqa: BLE001 — a workspace that cannot be read leaves the organisation's clock
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the workspace's clock could not be read", counter="kernel.clock.workspace")
        return ""


def _org_clock() -> str:
    try:
        from pramanyx.orgsettings.store import load_org_settings
        return readable_zone(str(load_org_settings().timezone or ""))
    except Exception as exc:  # noqa: BLE001 — the organisation's settings unreadable: UTC, as before any were kept
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the organisation's clock could not be read; UTC", counter="kernel.clock.org")
        return ""


#: Where a clock came from, in the words a person is shown (`GET /me/clock`, an answer's "dates used" line).
CLOCK_SOURCES = {"named": "the zone you named", "own": "your setting", "browser": "your browser",
                 "workspace": "the workspace", "organisation": "the organisation", "utc": "UTC, nothing else being set"}


def resolve_clock(named: str = "", here: str = "") -> tuple[str, str]:
    """THE clock resolver — ``(zone, source)``, one order for every door and for `GET /me/clock`: a zone the person
    named; else the one they set for themselves; else the one they are in (``here``, else this request's browser zone);
    else the one the workspace they are in set; else the organisation's; else ``("", "utc")``. ``source`` is a key of
    `CLOCK_SOURCES`. (The 2026-12-08 audit: the workspace's own zone was read by nothing, and `/me/clock` worked its
    source out a second time, by comparing values.)"""
    if (zone := readable_zone(named)):
        return zone, "named"
    if (zone := _own_clock()):
        return zone, "own"
    if (zone := readable_zone(here) or clock_here()):
        return zone, "browser"
    if (zone := _workspace_clock()):
        return zone, "workspace"
    if (zone := _org_clock()):
        return zone, "organisation"
    return "", "utc"


def person_clock(named: str = "", here: str = "") -> str:
    """The person's clock — `resolve_clock`'s zone ("" is UTC)."""
    return resolve_clock(named, here)[0]


def _zone(clock: str):
    from zoneinfo import ZoneInfo
    return ZoneInfo(readable_zone(clock) or "UTC")


def now_in(clock: str = "", now: Optional[datetime] = None) -> datetime:
    """The moment ``now`` (default: this one) on ``clock``'s wall."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(_zone(clock))


def today_for(clock: str = "", now: Optional[datetime] = None) -> date:
    """Today, on the person's clock."""
    return now_in(clock, now).date()


def day_in_utc(day: date, clock: str = "") -> tuple[datetime, datetime]:
    """The UTC instants a day on ``clock`` runs between: [start, end)."""
    z = _zone(clock)
    start = datetime(day.year, day.month, day.day, tzinfo=z)
    nxt = day + timedelta(days=1)
    end = datetime(nxt.year, nxt.month, nxt.day, tzinfo=z)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def fiscal_start() -> int:
    """The month the organisation's fiscal year starts (1 = January) — one reading for every prompt, period and compiler
    (the grounding audit, 2026-11-26: the setting reached only the narrator, after the SQL was written)."""
    try:
        from pramanyx.orgsettings import effective_settings
        return int(effective_settings(None).fiscal_year_start_month or 1)
    except Exception as exc:  # noqa: BLE001 — unread, calendar years are the documented default
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the organisation's fiscal year could not be read; calendar years", counter="kernel.clock.fiscal")
        return 1


def fiscal_years(today: date, start_month: int) -> tuple[tuple[date, date], tuple[date, date]]:
    """``(this fiscal year, last fiscal year)`` as days ``[start, end)``, the year starting in ``start_month``."""
    y = today.year if today.month >= start_month else today.year - 1
    this = (date(y, start_month, 1), date(y + 1, start_month, 1))
    return this, (date(y - 1, start_month, 1), this[0])


@dataclass(frozen=True)
class Periods:
    """The relative periods a question can name, counted from today on one clock. Ends are inclusive days."""

    clock: str
    today: date
    yesterday: date
    this_week_start: date
    last_week: tuple[date, date]
    this_month_start: date
    last_month: tuple[date, date]
    this_year_start: date
    last_year: tuple[date, date]
    this_quarter_start: date = date.min
    last_quarter: tuple[date, date] = (date.min, date.min)
    quarter_before_last: tuple[date, date] = (date.min, date.min)


def _months_back(first: date, n: int) -> date:
    """The first of the month ``n`` months before the month ``first`` is in."""
    y, mo = first.year, first.month - n
    while mo <= 0:
        mo += 12
        y -= 1
    return date(y, mo, 1)


def quarter_start(day: date, fiscal_start_month: int = 1) -> date:
    """The first day of the quarter ``day`` is in — three whole months counted from the month the organisation's year
    starts (January unless it set another), so a quarter is a calendar period and never "the last three months"."""
    return _months_back(day.replace(day=1), (day.month - fiscal_start_month) % 3)


def periods(clock: str = "", now: Optional[datetime] = None) -> Periods:
    t = today_for(clock, now)
    week = t - timedelta(days=t.weekday())
    month = t.replace(day=1)
    last_month_end = month - timedelta(days=1)
    year = date(t.year, 1, 1)
    quarter = quarter_start(t, fiscal_start())
    last_q, before_q = _months_back(quarter, 3), _months_back(quarter, 6)
    return Periods(this_quarter_start=quarter, last_quarter=(last_q, quarter - timedelta(days=1)),
                   quarter_before_last=(before_q, last_q - timedelta(days=1)),
                   clock=readable_zone(clock), today=t, yesterday=t - timedelta(days=1), this_week_start=week,
                   last_week=(week - timedelta(days=7), week - timedelta(days=1)), this_month_start=month,
                   last_month=(last_month_end.replace(day=1), last_month_end), this_year_start=year,
                   last_year=(date(t.year - 1, 1, 1), date(t.year - 1, 12, 31)))


def _iso_z(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%MZ")


def clock_line(clock: str = "", now: Optional[datetime] = None) -> str:
    """The one statement of the date a model is given — the same words wherever it is asked."""
    p = periods(clock, now)
    zone = p.clock or "UTC"
    y0, y1 = day_in_utc(p.yesterday, p.clock)
    utc_note = "" if zone == "UTC" else f" (as UTC instants, {_iso_z(y0)} up to {_iso_z(y1)})"
    return (f"TODAY: {p.today:%A %Y-%m-%d} in {zone}. Every relative period in the question is counted from today on "
            f"this clock: yesterday is {p.yesterday.isoformat()}{utc_note}; last week is "
            f"{p.last_week[0].isoformat()} to {p.last_week[1].isoformat()}; last month is "
            f"{p.last_month[0]:%B %Y}; this month runs from {p.this_month_start.isoformat()} to today; last quarter "
            f"is the whole quarter {p.last_quarter[0].isoformat()} to {p.last_quarter[1].isoformat()} — never the "
            f"trailing three months — the quarter before it {p.quarter_before_last[0].isoformat()} to "
            f"{p.quarter_before_last[1].isoformat()}, and this quarter runs from {p.this_quarter_start.isoformat()} to "
            "today; the last N days "
            f"are the N whole days ending yesterday (the last 30 days: {(p.yesterday - timedelta(days=29)).isoformat()} "
            f"to {p.yesterday.isoformat()}); over the last or past year is the 365 days ending yesterday "
            f"({(p.yesterday - timedelta(days=364)).isoformat()} to {p.yesterday.isoformat()}), and last year alone "
            f"is {p.last_year[0].year}. "
            + _fiscal_words(p.today) +
            "A period the question names is never moved: when the data holds no rows for it, say so plainly and do "
            "not answer for another period instead.")


def _fiscal_words(today: date) -> str:
    start = fiscal_start()
    if start == 1:
        return ""
    this, last = fiscal_years(today, start)
    return (f"The fiscal year starts on the 1st of {date(2000, start, 1):%B}: this fiscal year runs from {this[0].isoformat()} "
            f"to today, last fiscal year from {last[0].isoformat()} to {(last[1] - timedelta(days=1)).isoformat()}; "
            "a fiscal quarter is three months from that start. ")


def provisional_since(settle_days: int, clock: str = "", now: Optional[datetime] = None) -> Optional[date]:
    """The last settled day of a source that keeps revising its most recent ``settle_days`` days: figures for any day
    after it are provisional. None for a source whose days settle the day after."""
    n = int(settle_days or 0)
    return today_for(clock, now) - timedelta(days=n) if n > 1 else None


def provisional_caveat(last_day: Optional[date], settle_days: int, clock: str = "",
                       now: Optional[datetime] = None) -> str:
    """The caveat an answer carries, as its own line, when the period it counts runs past the last settled day
    (`provisional_since`) — said by the platform, never spliced into the answer's sentence (2026-12-10: a count read
    "… includes provisional figures. was 916."). "" when the period ended on or before it, or the source's days settle
    the day after."""
    since = provisional_since(settle_days, clock, now)
    if since is None or last_day is None or last_day <= since:
        return ""
    return (f"Figures for days after {since.isoformat()} are provisional: this source keeps revising its most recent "
            f"{int(settle_days)} days.")


def provisional_line(settle_days: int, clock: str = "", now: Optional[datetime] = None) -> str:
    """What a source that keeps revising its recent days changes about an answer: its figures for those days are
    provisional. Never the day asked about. "" for a source whose days settle the day after."""
    n = int(settle_days or 0)
    since = provisional_since(n, clock, now)
    if since is None:
        return ""
    # "say so" was unconditional: an answer about October asked on 2026-11-30 carried "(provisional — the source revises
    # its most recent 29 days at each refresh)" though October ended before the first provisional day (theLook's canvas)
    return (f"This source keeps revising its most recent {n} days: figures for days after {since.isoformat()} are "
            "provisional — when the answer reports any of those days, say so in one short clause, and still answer for "
            f"the period asked. A period that ended on or before {since.isoformat()} is settled: say nothing about "
            "provisional figures for it.")


#: A period counted from today — "yesterday", "last month", "the past 6 months", "so far" (moved here 2026-11-17 from
#: `agent/investigate.py`, so the answer path and the answer-divergence detector read one definition).
RELATIVE_PERIOD_RE = re.compile(
    r"\b(today|yesterday|tonight|this\s+(?:day|week|month|quarter|year)|last|past|previous|prior|recent(?:ly)?|"
    r"trailing|so\s+far|to\s+date|mtd|qtd|ytd)\b", re.I)


def names_a_relative_period(question: str) -> bool:
    """True when the question names a period counted from today — "yesterday", "last month", "the past 6 months",
    "recent" — which is read on the person's clock from today and never from the data's last day (the user,
    2026-11-17)."""
    return bool(RELATIVE_PERIOD_RE.search(question or ""))



_LAST_N = re.compile(r"\b(?:last|past|previous|prior|trailing)\s+(\d{1,3})\s+(day|week|month)s?\b", re.I)


def _spans_named(question: str, clock: str = "", now: Optional[datetime] = None) -> list[tuple[int, str, tuple[date, date],
                                                                                         tuple[date, date] | None, tuple[date, date] | None]]:
    """Every relative period the question names, in the order it names them: ``(where, what, span, the same period
    before it, the same period running now)`` — each span days ``[start, end)``. The last N days, weeks or months end
    yesterday; yesterday, today, this and last week, month, quarter and year are `periods`'."""
    q = (question or "").lower()
    p = periods(clock, now)
    day = timedelta(days=1)
    out: list = []
    taken: list[tuple[int, int]] = []

    def add(m: "re.Match", what: str, span, before, running) -> None:
        if any(a < m.end() and m.start() < b for a, b in taken):
            return                                   # "last month" inside "the last 3 months" is not a second period
        taken.append((m.start(), m.end()))
        out.append((m.start(), what, span, before, running))

    for m in _LAST_N.finditer(q):
        n, unit = int(m.group(1)), m.group(2).lower()
        if unit != "month":
            days = n * {"day": 1, "week": 7}[unit]
            span = (p.yesterday - timedelta(days=days - 1), p.today)
            add(m, "last_n", span, (span[0] - timedelta(days=days), span[0]), None)
            continue
        y, mo = p.today.year, p.today.month - n                 # the last N whole calendar months, this one unfinished
        while mo <= 0:
            mo += 12
            y -= 1
        first = date(y, mo, 1)
        add(m, "last_n", (first, p.this_month_start), (_months_back(first, n), first), None)
    # "over the last year", "in the past year": the year to yesterday, as the last N days are — not the calendar year
    # before this one, which "last year" alone names (theLook, 2026-11-27: "What stands out in our sales over the last
    # year?" was read as 2025 at every door, and the plain model beside them read the twelve months to date)
    for m in re.finditer(r"\b(?:over|in|during|across|for|within|through)\s+the\s+(?:last|past)\s+year\b|\bthe\s+past\s+year\b", q):
        span = (p.yesterday - timedelta(days=364), p.today)
        add(m, "past_year", span, (span[0] - timedelta(days=365), span[0]), None)
    for m in re.finditer(r"\b(this|current|last|previous|prior)\s+fiscal\s+year\b|\bfiscal\s+year\s+to\s+date\b|\bfytd\b", q):
        this, last = fiscal_years(p.today, fiscal_start())
        if m.group(1) in ("last", "previous", "prior"):
            before = (date(last[0].year - 1, last[0].month, 1), last[0])
            add(m, "fiscal_last", last, before, (this[0], p.today + day))
        else:
            add(m, "fiscal_this", (this[0], p.today + day), last, None)
    last_q, before_q = (p.last_quarter[0], p.last_quarter[1] + day), (p.quarter_before_last[0], p.quarter_before_last[1] + day)
    week_before = (p.last_week[0] - timedelta(days=7), p.last_week[0])
    month_before = (_months_back(p.last_month[0], 1), p.last_month[0])
    year_before = (date(p.today.year - 2, 1, 1), date(p.today.year - 1, 1, 1))
    for words, span, before, running in (
            ("yesterday", (p.yesterday, p.today), (p.yesterday - day, p.yesterday), (p.today, p.today + day)),
            ("today", (p.today, p.today + day), (p.yesterday, p.today), None),
            ("last week", (p.last_week[0], p.last_week[1] + day), week_before, (p.this_week_start, p.today + day)),
            ("this week", (p.this_week_start, p.today + day), (p.last_week[0], p.last_week[1] + day), None),
            ("last month", (p.last_month[0], p.last_month[1] + day), month_before, (p.this_month_start, p.today + day)),
            ("this month", (p.this_month_start, p.today + day), (p.last_month[0], p.last_month[1] + day), None),
            ("last quarter", last_q, before_q, (p.this_quarter_start, p.today + day)),
            ("previous quarter", last_q, before_q, (p.this_quarter_start, p.today + day)),
            ("this quarter", (p.this_quarter_start, p.today + day), last_q, None),
            ("last year", (p.last_year[0], p.last_year[1] + day), year_before, (p.this_year_start, p.today + day)),
            ("this year", (p.this_year_start, p.today + day), (p.last_year[0], p.last_year[1] + day), None)):
        for m in re.finditer(rf"\b{words}\b", q):
            add(m, words, span, before, running)
    return sorted(out, key=lambda x: x[0])


_MONTH_NAMES = ("january february march april may june july august september october november december").split()
_MONTH_WORD = re.compile(r"\b(" + "|".join(_MONTH_NAMES) + r")\b", re.I)


def calendar_month(question: str) -> Optional[tuple[date, date]]:
    """A single explicit month, never one end of a range or comparison."""
    match = re.search(r"\b(?:in|during|for)\s+([a-z]+)\s+([1-9]\d{3})\b", question, re.I)
    if not match or match[1].lower() not in _MONTH_NAMES or match[2] == "9999":
        return None
    rest = question[:match.start()] + question[match.end():]
    if _MONTH_WORD.search(rest) or re.search(
        r"\b(?:\d{4}|since|until|through|before|after|between|from|last|this|previous|today|yesterday|"
        r"fiscal|compared|versus|vs|to date)\b", rest, re.I
    ):
        return None
    year, month = int(match[2]), _MONTH_NAMES.index(match[1].lower()) + 1
    return date(year, month, 1), date(year + month // 12, month % 12 + 1, 1)


def period_named(question: str, clock: str = "", now: Optional[datetime] = None) -> Optional[tuple[date, date]]:
    """The period a question names, as days ``[start, end)`` on the person's clock — the same reading the answer's prompt
    is given (`clock_line`) — or None when it names none this can read. The last N days, weeks or months end yesterday;
    yesterday, today, this and last week, month and year are `periods`'."""
    named = _spans_named(question, clock, now)
    if not named:
        return None
    # the first the question names, in the order this always read them: the last N first, then the year to date, the
    # fiscal year, then the calendar words
    first_kinds = ("last_n", "past_year", "fiscal_last", "fiscal_this")
    for what in first_kinds:
        hit = next((x for x in named if x[1] == what), None)
        if hit:
            return hit[2]
    calendar = ("yesterday", "today", "last week", "this week", "last month", "this month", "last quarter",
                "previous quarter", "this quarter", "last year", "this year")
    return min((x for x in named), key=lambda x: calendar.index(x[1]) if x[1] in calendar else 99)[2]


#: Words that set one period against another: "vs last year", "compared with last month", "higher than last week".
_COMPARED = re.compile(r"\b(?:vs|versus|compared?\s+(?:to|with)|comparing|against|than|relative\s+to)(?=[\s.])", re.I)
_BEFORE_IT = re.compile(r"\bthe\s+(?:day|week|month|quarter|year)\s+before\b|\bthe\s+(?:previous|prior|preceding)\s+"
                        r"(?:day|week|month|quarter|year|period)\b|\bthe\s+period\s+before\b", re.I)


def periods_compared(question: str, clock: str = "", now: Optional[datetime] = None
                     ) -> Optional[tuple[tuple[date, date], tuple[date, date]]]:
    """The two periods a question sets against each other, ``(the one asked about, the one it is compared with)``, each
    days ``[start, end)`` — or None when it compares none. Two named ("this year vs last year") are read as named; one
    named after the words that compare ("vs last year") is the base, and the same period running now is the one asked
    about — the coworker's "Our return rate in Jeans looks high — vs other categories and last year" compared 2026 with
    2025 and was stamped 2025 alone (2026-12-10); one named before them ("last month compared with the month before") is
    the one asked about, against the same period before it."""
    named = _spans_named(question, clock, now)
    q = question or ""
    if len(named) >= 2 and named[0][2] != named[1][2]:
        return named[0][2], named[1][2]
    if len(named) != 1:
        return None
    where, _what, span, before, running = named[0]
    word = _COMPARED.search(q.lower())
    if not word:
        return None
    if word.start() < where and running and not _BEFORE_IT.search(q):
        return running, span
    if word.start() > where and before and _BEFORE_IT.search(q):
        return span, before
    return None


def matched_week(question: str, clock: str, now: Optional[datetime] = None
                 ) -> Optional[tuple[date, date, date, date]]:
    """A week-to-date diagnosis with no other baseline. Matched weekdays, end exclusive.

    On Monday both windows are empty. Never substitute Sunday or use a complete
    previous Monday against a Monday that is still in progress.
    """
    if not re.search(r"\bthis week\b", question, re.I):
        return None
    if (_COMPARED.search(question) or _BEFORE_IT.search(question)
            or re.search(r"\b(?:20\d{2}|yoy|year.over.year|fiscal|so far today|including today|through today|"
                         r"last|previous|prior|yesterday|today|target|budget|forecast)\b", question, re.I)):
        return None
    named = _spans_named(question, clock, now)
    if len(named) != 1 or named[0][1] != "this week":
        return None
    start, tomorrow = named[0][2]
    end = tomorrow - timedelta(days=1)
    week = timedelta(days=7)
    return start, end, start - week, end - week


def _day_words(day: date) -> str:
    return f"{day.day} {day:%B %Y}"


def period_read(question: str, clock: Optional[str] = None, now: Optional[datetime] = None) -> dict:
    """The dates a question's relative period was read as, for the answer to state — ``{"start", "end", "clock",
    "said"}``, both days inclusive — or {} when the question names no period `period_named` reads. The same reading the
    prompt was given, on the same clock (``clock`` None: the person's), so what an answer says it used is what every
    door was told to use."""
    zone = person_clock() if clock is None else readable_zone(clock)
    pair = periods_compared(question, zone, now)
    span = pair[0] if pair else period_named(question, zone, now)
    if not span:
        return {}

    def days_of(sp: tuple[date, date]) -> str:
        first, last_day = sp[0], sp[1] - timedelta(days=1)
        return _day_words(first) if first == last_day else f"{_day_words(first)} to {_day_words(last_day)}"

    start, last = span[0], span[1] - timedelta(days=1)
    days = days_of(span)
    today = today_for(zone, now)
    out = {"start": start.isoformat(), "end": last.isoformat(), "clock": zone or "UTC", "today": today.isoformat()}
    if pair:
        # an answer that sets two periods against each other used both: stating one says it read one year of two
        out.update({"compared_start": pair[1][0].isoformat(), "compared_end": (pair[1][1] - timedelta(days=1)).isoformat()})
        days = f"{days}, compared with {days_of(pair[1])}"
    # which DATES the period is — the clock decides that, by deciding what today is. It does not say where a day
    # starts inside a source that stores instants: the statement under the answer shows the bounds it compared.
    return {**out, "said": f"Dates used: {days} — counted from today, {_day_words(today)}, on the {zone or 'UTC'} clock."}
