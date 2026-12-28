"""One weekly executive read for the private Slack card and its native view."""
from __future__ import annotations

import calendar
import logging
import re
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from statistics import median

from pramanyx.answer.saved_chart import briefing_notes
from pramanyx.db.admission import governed_read
from pramanyx.kernel.concurrency import ContextThreadPoolExecutor
from pramanyx.kernel.parallel_safety import fanout_region as _fanout_region
from pramanyx.semantic.execution_plan import definition_digest

REVENUE = "revenue"
MARGIN = "gross_margin_percentage"
CONVERSION_METRIC = "session_to_purchase_conversion_rate"
METRICS = (REVENUE, MARGIN, CONVERSION_METRIC)
# Shared by metric definitions, saved watch scopes and daily readings.
DEFINITION_HASH_KEY = "digest"
WEEK = timedelta(days=7)
DAY = timedelta(days=1)
log = logging.getLogger(__name__)
LABELS = {REVENUE: "Revenue", MARGIN: "Gross margin", CONVERSION_METRIC: "Session conversion"}
COMPARE = {"prior": "Previous period", "month": "Month over month", "year": "Year over year"}
DIMENSIONS = {"channel": "traffic_source", "country": "country"}
DRILLS = {"summary": "Overview", "channel": "By channel", "country": "By country", "day": "By day"}
QUESTIONS = {"change": "What changed?", "peak": "When did revenue peak?",
             "swing": "Which day moved revenue most?", "anomaly": "Investigate revenue anomalies"}
# Contract for the additive USD series in saved cards and daily watches.
AMOUNT_METRIC = REVENUE
AMOUNT_LABEL = LABELS[AMOUNT_METRIC]
DEFAULT = dict(days=7, compare="prior", metric=AMOUNT_METRIC, channel="", country="", drill="summary")
WITHHELD = "Gross margin withheld. Its approved definition does not support customer filters."


def period_end(selected: date | None, today: date) -> date:
    """Inclusive UTC end. With no selection, take the last closed Mon–Sun."""
    end = selected or today - timedelta(days=today.weekday() + 1)
    if end >= today or end < today - timedelta(days=730):
        raise ValueError("Choose a past date in the last two years.")
    return end


def definitions(conn: str, schema: str) -> dict:
    from pramanyx.routers.metrics import metric_for_read
    result = {}
    for name in METRICS:
        m = metric_for_read(name, conn, schema)
        if not m or m.status != "approved" or not m.time_column:
            raise ValueError("Missing approved, dated metric")
        result[name] = {DEFINITION_HASH_KEY: definition_digest(m), "version": m.version, "unit": m.unit}
    if (result[REVENUE]["unit"] not in ("$", "USD") or
            not result[MARGIN]["unit"].lower().startswith("percent 0-100") or
            not result[CONVERSION_METRIC]["unit"].lower().startswith("ratio")):
        raise ValueError("Incompatible metric units")
    return result


def _number(raw) -> Decimal:
    if raw is None or not (value := Decimal(str(raw))).is_finite():
        raise ValueError("No measured value")
    return value


def windows(end, settings):
    days = settings["days"]
    if not 1 <= days <= 31:
        raise ValueError("Select 1–31 days.")
    length = timedelta(days=days)
    mode = settings["compare"]
    if mode == "prior":
        before = end - length
    else:
        y, m = divmod(end.year * 12 + end.month - 1 - {"month": 1, "year": 12}[mode], 12)
        before = date(y, m + 1, min(end.day, calendar.monthrange(y, m + 1)[1]))
    return [(d + DAY - length, d + DAY) for d in (end, before)]


def choices(data, field):
    if field in DIMENSIONS:
        return {"all": "All channels" if field == "channel" else "All countries",
                **{str(i): value for i, value in enumerate(data["options"][field])}}
    if field == "metric":
        return {k["metric"]: k["label"] for k in data["kpis"]}
    if field == "drill" and data["settings"]["metric"] == MARGIN:
        return {"summary": "Overview"}
    return {"compare": COMPARE, "range": {str(i): f"{i} days" for i in (7, 14, 28, 31)},
            "drill": DRILLS, "ask": QUESTIONS}[field]


def selection(data, action, value, selected):
    settings = {**DEFAULT, **data.get("settings", {})}
    end = date.fromisoformat(data["end"])
    if action == "previous":
        end -= timedelta(days=settings["days"])
    elif action == "date":
        end = selected
    elif action == "begin":
        settings["days"] = (end - selected).days + 1
    elif action not in ("refresh", "explore"):
        if value not in choices(data, action):
            raise ValueError("Invalid choice")
        if action in DIMENSIONS:
            settings[action] = "" if value == "all" else choices(data, action)[value]
            if settings["metric"] == MARGIN:
                settings["metric"] = REVENUE
        elif action == "range":
            settings["days"] = int(value)
        elif action != "ask":
            settings[action] = value
            if settings["metric"] == MARGIN:
                settings["drill"] = "summary"
    windows(end, settings)
    return end, settings


def path(metric, field):
    # Customer acquisition, including for sessions. The event's own source is a different role.
    role = "event_to_user" if metric == CONVERSION_METRIC else "order_item_to_user"
    return role + "." + DIMENSIONS[field]


@governed_read
def read(conn, schema, name, window, filters, group, daily):
    from pramanyx.routers.metrics import answer_metric
    first, stop = window
    result = answer_metric(
        connection_id=conn, schema_name=schema, metric=name, grain="day" if daily else None,
        start=first.isoformat(), end=stop.isoformat(), limit=1000,
        by=[path(name, key) for key in group],
        filters=[dict(path=path(name, field), op="=", value=value) for field, value in filters.items()])
    expected = (["period"] if daily else []) + [DIMENSIONS[field] for field in group] + [name]
    if result["columns"] != expected or len(result["rows"]) >= 1000 or result.get("unfollowed"):
        raise ValueError("Incomplete metric read")
    plan = result.get("semantic_plan") or {}
    # The private handoff needs the actual read, never a later SQL-text match.
    evidence = dict(metric=name, version=plan.get("version"), run_id=result.get("run_id"),
                    start=str(first), stop=str(stop), grain="day" if daily else "period",
                    paths=[p["path"] for p in plan.get("selected_paths", [])])
    return {"rows": result["rows"], "notes": result.get("caveats") or [], "evidence": evidence}


def _timed(conn, schema, key, *args):
    start = time.monotonic()
    result = read(conn, schema, *args)
    log.info("Briefing read %s elapsed_ms=%d queued_ms=%d", key, (time.monotonic() - start) * 1000,
             result.get("compute", {}).get("wait_ms", 0))
    return result


def _queries(end, settings, options):
    current, prior = windows(end, settings)
    filters = {field: settings[field] for field in DIMENSIONS if settings[field]}
    focus, drill = settings["metric"], settings["drill"]
    if focus == MARGIN and (filters or drill != "summary"):
        raise ValueError(WITHHELD)
    queries = {}
    if prior[1] >= current[0]:
        queries["revenue"] = (REVENUE, (prior[0], current[1]), filters, [], True)
    else:
        for i, window in enumerate((current, prior)):
            queries[f"revenue{i}"] = (REVENUE, window, filters, [], True)
    for name in (MARGIN, CONVERSION_METRIC):
        if filters and name == MARGIN:
            continue
        for i, window in enumerate((current, prior)):
            queries[f"{name}{i}"] = (name, window, filters, [], False)
    if not filters or not options:
        queries["choices"] = (REVENUE, current, {}, list(DIMENSIONS), False)
    if drill in DIMENSIONS or (drill == "day" and focus != REVENUE):
        for i, window in enumerate((current, prior)):
            queries[f"drill{i}"] = (focus, window, filters, [drill] if drill in DIMENSIONS else [], drill == "day")
    return queries


def measure(conn, schema, end, settings=None, options=None):
    settings = settings or DEFAULT.copy()
    queries = _queries(end, settings, options)
    # Each worker gets the same principal, active agent, policy and metering context.
    # Acquire a separate admission ticket per read. Never keep an outer slot while waiting.
    with _fanout_region("briefing.metric_reads"), ContextThreadPoolExecutor(max_workers=2, thread_name_prefix="briefing") as workers:
        jobs = {k: workers.submit(_timed, conn, schema, k, *args) for k, args in queries.items()}
        results = {key: job.result() for key, job in jobs.items()}
    return summarize(results, end, settings, options)


def _format(metric, v):
    if v is None:
        return "—"
    return f"${v:,.2f}" if metric == REVENUE else f"{v:.2f}%"


def _change(metric, v, old):
    if v is None or old is None:
        return "—"
    if metric == REVENUE:
        return f"{(v - old) / abs(old):+.1%}" if old else "No baseline"
    return f"{v - old:+.2f} pp"


def _values(rows, metric, daily=False):
    values = {}
    for raw, value in rows:
        key = date.fromisoformat(str(raw)[:10]) if daily else str(raw)
        if key in values:
            raise ValueError("Duplicate group")
        values[key] = _number(value) * (100 if metric == CONVERSION_METRIC else 1)
    return values


def summarize(results, end, settings, options):
    (start, until), (prior, stop) = cuts = windows(end, settings)
    filtered = any(settings[k] for k in DIMENSIONS)
    notes = briefing_notes(dict.fromkeys(n for result in results.values() for n in result["notes"]))
    if filtered:
        notes.append(WITHHELD)
    if "choices" in results:
        options = {k: sorted({str(row[i]) for row in results["choices"]["rows"]
                              if row[i] not in (None, "NULL", "") and len(str(row[i])) <= 75})
                   for i, k in enumerate(DIMENSIONS)}
        if any(len(values) > 99 for values in options.values()):
            raise ValueError("Too many options")
    if not options:
        raise ValueError("Missing filter choices")
    days = _values([row for key in results if key.startswith("revenue") for row in results[key]["rows"]],
                   REVENUE, True)
    required = {first + i * DAY for first, _ in cuts for i in range(settings["days"])}
    if not set(days) <= required or (not filtered and set(days) != required):
        raise ValueError("Incomplete revenue coverage")
    if any(not any(a <= d < b for d in days) for a, b in cuts):
        raise ValueError("No revenue in one of the two periods")
    if set(days) != required:
        notes.append("Days without matching sales have no plotted value. Totals include matching rows only.")
    kpis = []
    for name, label in LABELS.items():
        if name == MARGIN and filtered:
            continue
        if name == REVENUE:
            values = [sum(v for d, v in days.items() if a <= d < b) for a, b in cuts]
        else:
            values = []
            for i in range(2):
                [[value]] = results[name + str(i)]["rows"]
                values.append(_number(value) * (100 if name == CONVERSION_METRIC else 1))
        v, old = values
        kpis.append(dict(metric=name, label=label, change=_change(name, v, old), value=_format(name, v),
                         previous=_format(name, old), numbers=[float(v), float(old)]))
    peak = max((d for d in days if d >= start), key=days.get)
    data = dict(start=str(start), end=str(end), prior=str(prior), prior_end=str(stop - DAY), kpis=kpis,
                read_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                daily=[[str(d), float(days[d]) if d in days else None] for d in sorted(required)],
                insight=f"{peak:%A, %b %d} led the period with ${days[peak]:,.2f} in revenue.",
                settings=settings, options=options, notes=notes, breakdown=[],
                reads=[result["evidence"] for key, result in results.items()
                       if key.startswith("revenue") and result.get("evidence")])
    focus, drill = settings["metric"], settings["drill"]
    if drill != "summary":
        daily = drill == "day"
        groups = [days, days] if daily and focus == REVENUE else [
            _values(results[f"drill{i}"]["rows"], focus, daily) for i in range(2)]
        if daily:
            pairs = [(str(start + DAY*i), groups[0].get(start + DAY*i), groups[1].get(prior + DAY*i))
                     for i in range(settings["days"])]
        else:
            pairs = [(k if k != "NULL" else "Unattributed", groups[0].get(k), groups[1].get(k))
                     for k in groups[0].keys() | groups[1].keys()]
            pairs.sort(key=lambda row: (row[1] is None, -(row[1] or 0), row[0]))
        data["breakdown"] = [dict(label=k, value=_format(focus, v), previous=_format(focus, p),
                                  change=_change(focus, v, p)) for k, v, p in pairs]
    return data

def answer(data, question, revision):
    """Answer only from this revision. Never use a different date or a fresh warehouse result."""
    values = {date.fromisoformat(d): Decimal(str(v)) for d, v in data["daily"] if v is not None}
    start, prior = (date.fromisoformat(data[k]) for k in ("start", "prior"))
    focus = data["settings"]["metric"]
    kpi = next(k for k in data["kpis"] if k["metric"] == focus)
    if question == "change":
        text = f"{kpi['label']} moved from {kpi['previous']} to {kpi['value']} ({kpi['change']})."
    elif question == "peak":
        text = data["insight"]
    elif question == "swing":
        pairs = [(v - values[prior + (d - start)], d) for d, v in values.items()
                 if d >= start and prior + (d - start) in values]
        if not pairs:
            text = "No aligned days have revenue in both periods."
        else:
            delta, d = max(pairs, key=lambda pair: abs(pair[0]))
            text = f"Revenue on {d} changed by {delta:+,.2f} USD versus {prior + (d - start)}, the largest absolute move."
    else:
        baseline = [v for d, v in values.items() if prior <= d < start]
        if len(baseline) < 7:
            text = "At least seven non-overlapping baseline days with revenue are needed to check for unusual days."
        else:
            level = median(baseline)
            mad = median(abs(v - level) for v in baseline)
            outliers = [(abs(v - level), d) for d, v in values.items() if d >= start
                        and abs(v - level) * Decimal("0.67449") > Decimal("3.5") * mad]
            if not mad:
                text = "Baseline revenue has no median absolute variation. Anomaly scoring is unavailable."
            else:
                label = "day" if len(outliers) == 1 else "days"
                text = (f"{len(outliers)} unusual revenue {label} against a ${level:,.2f} median "
                        f"({len(baseline)} earlier days, absolute modified z-score above 3.5).")
                if outliers:
                    _, d = max(outliers)
                    text += (f" Largest deviation on {d} at ${values[d]:,.2f}. "
                             "Inspect channel and country contributions before assigning a cause.")
    data["answer"] = {"question": QUESTIONS[question], "text": text, "revision": revision}


def chart(data):
    settings = data["settings"]
    focus = settings["metric"]
    kpi = next(k for k in data["kpis"] if k["metric"] == focus)
    if focus != REVENUE:
        return {"title": LABELS[focus] + " · %", "columns": ["Window", LABELS[focus]],
                "rows": [["Comparison", kpi["numbers"][1]], ["Selected", kpi["numbers"][0]]], "type": "bar"}
    if settings["compare"] == "prior" and settings["days"] <= 10:
        return {"title": "Daily revenue · USD", "columns": ["date", "revenue"],
                "rows": data["daily"], "type": "line" if settings["days"] > 1 else "bar"}
    # Align the two periods by offset. Don't plot a year of unmeasured days.
    series = dict(data["daily"])
    current, prior = date.fromisoformat(data["start"]), date.fromisoformat(data["prior"])
    rows = [[f"Day {i+1:02}", name, series[str(first+i*DAY)]]
            for i in range(settings["days"]) for name, first in (("Selected", current), ("Comparison", prior))]
    return {"title": "Daily revenue · USD", "columns": ["Offset", "Series", "Revenue"],
            "rows": rows, "type": "multi-line" if settings["days"] > 1 else "grouped-bar"}


def native_chart(data):
    from pramanyx.export.echarts import slack_visualization
    spec = chart(data)
    return slack_visualization(dict(columns=spec["columns"], rows=spec["rows"], chart_type=spec["type"],
                                    title=spec["title"], labels=False),
                               money_symbol="$" if data["settings"]["metric"] == REVENUE else "")


def private_chart(data, token):
    from pramanyx.export.echarts import render_chart_svg, svg_to_png
    from pramanyx.slackbots.post import upload_file
    spec = chart(data)
    svg = render_chart_svg(spec["columns"], spec["rows"], spec["type"], spec["title"],
                           width=640, height=230, labels=False,
                           money_symbol="$" if data["settings"]["metric"] == REVENUE else "")
    png = svg_to_png(svg) if svg else None
    if not png:
        return None
    ok, result = upload_file(token, "", data=png, filename="briefing.png", private=True)
    return result["file_id"] if ok else None


def compose(data, card_id, revision, url, file_id=None, native=None, *, workspace=""):
    def text(value, kind="plain_text"):
        return {"type": kind, "text": value}

    def button(action, caption, **extra):
        return {"type": "button", "text": text(caption), "action_id": "weekly_" + action, **extra}

    def section(value):
        return {"type": "section", "text": text(value)}

    def context(value):
        return {"type": "context", "elements": [text(value)]}

    def actions(group, *items):
        return {"type": "actions", "block_id": f"weekly.{card_id}.{revision}.{group}", "elements": list(items)}

    def picker(field, placeholder):
        options = choices(data, field)
        active = settings.get(field)
        if field in DIMENSIONS:
            active = next((k for k, v in options.items() if v == active), "all")
        if field == "range":
            active = str(settings["days"])
        selection = [{"text": text(label), "value": value} for value, label in options.items()]
        menu = {"type": "static_select", "action_id": "weekly_" + field,
                "placeholder": text(placeholder), "options": selection}
        if active in options:
            menu["initial_option"] = next(item for item in selection if item["value"] == active)
        return menu

    def calendar_picker(action, value, label):
        return {"type": "datepicker", "action_id": "weekly_" + action,
                "initial_date": value, "placeholder": text(label)}

    settings = data["settings"]
    title = "Weekly executive briefing" if settings["days"] == 7 else "Executive briefing"
    dates = f"{data['start']} – {data['end']} UTC  ·  vs {data['prior']} – {data['prior_end']}"
    scope = f"Acquisition · {settings['channel'] or 'All channels'}   /   {settings['country'] or 'All countries'}"
    source = f"Approved metrics  ·  Read {data['read_at']}  ·  Revision {revision}"
    items = data["kpis"]
    blocks = [{"type": "header", "text": text(title)}, context(dates), context(scope),
              {"type": "section", "fields": [text(f"*{k['label']}*\n{k['value']}   {k['change']}", "mrkdwn")
                                             for k in items]},
              context(COMPARE[settings["compare"]] + " · pp = percentage points")]
    summary = [title, dates, scope, *(f"{k['label']} {k['value']} ({k['change']})" for k in items)]
    for note in briefing_notes(data["notes"]):
        if note == WITHHELD or note.startswith("Days without"):
            blocks.append(context(note))
            summary.append(note)
    if native:
        blocks.insert(3, native)
    elif file_id:
        blocks.insert(3, {"type": "image", "slack_file": {"id": file_id}, "alt_text": chart(data)["title"]})
    else:
        blocks.append(context("Chart unavailable here. Open in Pramanyx for the full view."))
    finding = data["insight"]
    blocks.append(section(finding))
    summary.append(finding)
    if data["breakdown"]:
        rows = data["breakdown"]
        label = LABELS[settings["metric"]] + " · " + DRILLS[settings["drill"]]
        caption = "Selected / comparison / change"
        if len(rows) > 6:
            caption += f" · Showing 6 of {len(rows)}. Open in Pramanyx for all."
        lines = [f"{row['label']}   {row['value']} / {row['previous']} / {row['change']}" for row in rows[:6]]
        blocks.extend([section(label), context(caption), section("\n".join(lines))])
        summary.extend([label, caption, *lines])
    if data.get("answer"):
        a = data["answer"]
        reply = f"{a['question']} · Based on revision {a['revision']}\n{a['text']}"
        blocks.append(section(reply))
        summary.append(reply)
    blocks.append(context(source))
    if data.get("expanded"):
        blocks.extend([
                   actions("period", calendar_picker("begin", data["start"], "From"),
                           calendar_picker("date", data["end"], "Through"), picker("range", "Days"),
                           picker("compare", "Compare")),
                   actions("filter", picker("channel", "Channel"), picker("country", "Country"),
                           picker("metric", "Focus metric"), picker("drill", "Break down")),
                   actions("tools", button("previous", "Previous week" if settings["days"] == 7 else "Previous period"),
                           button("refresh", "Refresh", style="primary"), picker("ask", "Ask a follow-up"),
                           button("reset", "Reset view"))])
    from pramanyx.slackbots.continuity import continue_button
    blocks.append(actions("view", continue_button(f"weekly.{card_id}.{revision}", workspace),
                          button("explore", "Hide filters" if data.get("expanded") else "Explore filters"),
                          button("open", "Open in Pramanyx ↗", url=url)))
    return {"text": "\n".join([*summary, source]), "blocks": blocks, "unfurl_links": False, "unfurl_media": False}


DRIVERS = {"Compare revenue by acquisition channel for these two days.": "channel",
           "Compare revenue by country for these two days.": "country"}


def driver(question):
    """Restrict the direct route to the selected pair and one approved dimension."""
    if question in DRIVERS:
        return DRIVERS[question]
    match = re.fullmatch(
        r"(?:which|what) (acquisition channel|country) (?:contributed (?:the )?most to|drove)"
        r" (?:the )?revenue (?:increase|decrease|change|growth)"
        r"(?: (?:between|across|for) (?:these|the selected) (?:two )?(?:days|dates))?[?.!]?"
        r"(?: show (?:its )?revenue (?:on|for) both (?:days|dates) and the (?:dollar )?change[.!]?)?",
        " ".join(question.casefold().split()))
    if match:
        return "country" if match[1] == "country" else "channel"
    return None


def contributions(days, totals, groups, dimension, notes):
    """Only rank additive contributions that reconcile with BOTH historical totals."""
    for values, expected in zip(groups, totals, strict=True):
        if not values or round(sum(values.values()), 2) != round(expected, 2):
            raise ValueError("Daily revenue changed")
    current, prior = groups
    delta = totals[0] - totals[1]
    changes = [(k, current.get(k, Decimal(0)), prior.get(k, Decimal(0)))
               for k in current.keys() | prior.keys()]
    changes.sort(key=lambda r: ((r[2]-r[1]) * (1 if delta >= 0 else -1), r[0]))
    name = "Acquisition channel" if dimension == "channel" else "Country"
    label, new, old = changes[0]
    first = new-old
    tied = sum(a-b == first for _, a, b in changes)
    leader = f"{label} " + ("tied for the largest" if tied > 1 else "had the largest")
    change = "increase" if delta >= 0 else "decrease"
    text = (f"{leader} {change}, from ${old:,.2f} to ${new:,.2f} ({first:+,.2f} USD)."
            if round(delta, 2) else "Total revenue was unchanged to the cent.")
    if current.keys() != prior.keys():
        notes = [*notes, "Groups without matching sales on one date contribute zero on that date."]
    return dict(text=text, details=f"{days[0]} versus {days[1]} UTC. Both totals match the saved revenue "
                "to the cent. These are contributions, not proof of cause.",
                sources=["Approved revenue · customer "+name.lower()], warnings=list(dict.fromkeys(notes)),
                grid=dict(columns=[name, str(days[0]), str(days[1]), "Change (USD)"],
                          rows=[[k, float(round(a, 2)), float(round(b, 2)), float(round(a-b, 2))]
                                for k, a, b in changes]))
