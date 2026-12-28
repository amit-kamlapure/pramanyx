"""Exact readings of the selected period in an imported daily revenue series."""
from __future__ import annotations

import math
import re
from datetime import date, timedelta

# Limited to unambiguous chart readings. A different period, filter, currency,
# aggregation or multi-part request belongs to the normal governed analyst.
_EXTREME = re.compile(
    r"(?:(?:which|what) (?:day|date)(?: (?:in|of|during) (?:this|the|that|same|that same|the same)"
    r" (?:briefing |selected )?(?:week|period|chart|briefing))? (?:had|has|saw|recorded) (?:the )?"
    r"(?P<rank>highest|lowest|most|least|peak|maximum|minimum) (?:daily )?revenue"
    r"|when did (?:daily )?revenue (?P<verb>peak|bottom out))"
    r"(?: (?:in|for) (?:this|the|that|same|that same|the same) (?:briefing |selected )?(?:week|period|briefing|chart))?"
    r"(?:[?.,! ]+(?:(?:please )?(?:give me|include|show|with) (?:the )?(?:date and )?(?:the )?"
    r"(?:amount|value|figure)(?: in usd)?|in usd))?[?!.]*"
)


def briefing_notes(notes, *, revenue_only=False):
    """Keep data caveats. The margin compiler's implementation note is not a warning."""
    hidden = {"Gross Margin Percentage is one whole statement: measured for the period as the Metrics page "
              "measures it, never grouped."}
    if revenue_only:
        hidden.add("Gross margin withheld. Its approved definition does not support customer filters.")
    return [note for note in notes or [] if not isinstance(note, str) or note not in hidden]


def chart_answer(source, question):
    origin = source.get("origin") or {}
    if (origin.get("source") != "Slack briefing" or source.get("failed") or source.get("unverified")
            or not (match := _EXTREME.fullmatch(" ".join(question.casefold().split())))):
        return None
    grid = source.get("grid") or {}
    period = origin.get("period")
    if period is None:
        # Before structured periods were recorded, this server-generated title
        # included the two intervals, selected first.
        dates = re.match(r"Executive briefing · (\d{4}-\d\d-\d\d) – (\d{4}-\d\d-\d\d) UTC vs ", origin.get("question", ""))
        period = dates.groups() if dates else ()
    try:
        start, end = map(date.fromisoformat, period)
        days = (end - start).days + 1
        if not 1 <= days <= 366:
            return None
        if grid["columns"] == ["date", "revenue"]:
            series = [(date.fromisoformat(d), v) for d, v in grid["rows"]]
        elif grid["columns"] == ["Offset", "Series", "Revenue"]:
            series = [(start + timedelta(days=int(label.removeprefix("Day ")) - 1), v)
                      for label, group, v in grid["rows"] if group == "Selected"]
        else:
            return None
        selected = [(d, float(v)) for d, v in series if start <= d <= end]
        if (len(selected) != days or len(dict(selected)) != days or
                not all(math.isfinite(v) for _, v in selected)):
            return None
    except (ValueError, KeyError, TypeError, OverflowError):
        return None
    low = match["rank"] in {"lowest", "least", "minimum"} or match["verb"] == "bottom out"
    amount = (min if low else max)(v for _, v in selected)
    winners = sorted(d for d, v in selected if v == amount)
    label = "lowest" if low else "highest"
    dates = ", ".join(d.strftime("%A, %B %d, %Y") for d in winners)
    return dict(text=f"The {label} daily revenue was ${amount:,.2f} USD on {dates} (UTC).",
                details=f"Saved briefing · {start} to {end} UTC · Read {origin['at']}",
                sources=["Saved daily revenue chart"], warnings=briefing_notes(source.get("warnings"), revenue_only=True),
                grid=dict(columns=["date", "revenue"], rows=[[str(d), amount] for d in winners]))
