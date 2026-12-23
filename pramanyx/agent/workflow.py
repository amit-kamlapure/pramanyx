"""Read-only investigations. Inference chooses and critiques work, never supplies figures."""

from __future__ import annotations

import re
from datetime import datetime, date, timezone
from decimal import Decimal
from typing import Literal

from pramanyx.db.doors import held_to

from . import group_match, team_inference, team_metrics
from .goal_team import BOUNDARY, Decision, Review
from .group_match import Hold, scope_key


class Filter(Decision):
    field: str
    op: Literal["=", "!=", ">", ">=", "<", "<="]
    value: str | float


class Task(Decision):
    key: str
    filters: list[Filter]
    dimension: str
    rank: Literal["all", "top", "bottom"]
    limit: int
    start: str
    end: str


class Plan(Decision):
    action: Literal["report", "match", "compare_values", "difference", "share", "reconcile", "clarify"]
    tasks: list[Task]
    clarification: str


RULES = """
Use only supplied keys and exact field names. Keep internal key names out of clarifications. Cover the entire request with 1 to 6
distinct readings. For follow-ups, keep prior requirements except where the latest question changes them. All supplied sources are authorized and must be represented. primary_source
only marks where the question started. Include the other sources equally.
In clarifications use business labels, never internal keys such as s1m1.
A reading has zero to three AND filters (numeric on fields, exact string = or != on
dimensions), at most one dimension for grouping (empty string for none), rank all
with limit 0 or top/bottom 1-25 per reading. Only use dates on dated measures.
Dates are ISO start inclusive, end exclusive, both empty strings for all dates.
Use report for separate results, side by side comparisons, or ranked breakdowns.
When asked whether two scalar readings from ONE source agree or match numerically,
use compare_values with two distinct readings for the same dates. This compares
only the reported numbers. It never joins records or equates definitions.
Only when shared_identity is supplied, use match for an exact inner match of two
independently aggregated breakdowns. This is the supported meaning of "join"
with an explicit dimension mapping. Use one reading per source, the supplied
dimension on each, rank all, limit 0, and identical dates. The equality is a
mapping, never a filter. Never guess a mapping or downgrade a match to report.
No outer, fuzzy, raw-row or ranked joins. Never calculate across sources.
Difference is second minus first, share
is first as percent of second, both require the SAME measure and two scalar readings.
For reconcile, order total then two complementary cuts of one additive measure.
No row joins, forecasts, inferred causes, actions, unlisted metrics or invented filters.
Clarify with no tasks if any part is unsupported, unclear or missing. Do not relax a
restriction. No commentary on success."""


def index(scopes):
    return {
        f"s{i}m{j}": (scope, metric)
        for i, scope in enumerate(scopes, 1)
        for j, metric in enumerate(scope["catalog"], 1)
    }


def plan(question, scopes, previous=""):
    items = index(scopes)
    if not items or len(items) > 200:
        raise Hold("Choose a narrower scope with 1–200 approved measures.")
    catalog = [
        dict(
            key=key,
            source=scope["name"],
            primary_source=scope is scopes[0],
            **{k: m[k] for k in ("label", "dimensions", "fields", "dated", "additive")},
        )
        for key, (scope, m) in items.items()
    ]
    payload = dict(
        previous_questions=previous,
        question=question,
        today=datetime.now(timezone.utc).date().isoformat(),
        catalog=catalog,
    )
    identity = scopes[0].get("identity")
    if identity:
        if not previous and (keys := group_match.exact_readings(identity, items)):
            fields = {
                scope_key(scope): field
                for scope, field in zip(scopes, identity.fields, strict=True)
            }
            proposal = Plan(
                action="match",
                tasks=[
                    Task(
                        key=key,
                        dimension=fields[scope_key(items[key][0])],
                        start="",
                        end="",
                        filters=[],
                        rank="all",
                        limit=0,
                    )
                    for key in keys
                ],
                clarification="",
            )
            validate(proposal, items, scopes)
            return proposal, None
        if not scopes[0]["model"]:
            raise Hold("For filters and follow-ups, check model access in Settings.")
        payload["shared_identity"] = {
            "label": identity.label,
            "mapping": [
                {"source": scope["name"], "dimension": field}
                for scope, field in zip(scopes, identity.fields, strict=True)
            ],
        }
    proposal, _ = team_inference.ask(
        BOUNDARY + RULES + "\nPlan the requested investigation.",
        payload,
        Plan,
        scopes[0]["model"],
    )
    if proposal.action == "clarify" or proposal.clarification:
        raise Hold(
            proposal.clarification[:300] or "Which measures and sources should I check?"
        )
    validate(proposal, items, scopes)
    return proposal, payload


def validate(proposal, items, scopes):
    tasks = proposal.tasks
    if not 1 <= len(tasks) <= 6 or any(t.key not in items for t in tasks):
        raise Hold("Choose up to six readings from the approved measures.")
    if {scope_key(items[t.key][0]) for t in tasks} != {scope_key(c) for c in scopes}:
        raise Hold(
            "I couldn’t map a measure to every source. Name the measure for each one."
        )
    for t in tasks:
        metric = items[t.key][1]
        if (
            t.dimension
            and t.dimension not in metric["dimensions"]
            and not (
                proposal.action == "match"
                and metric["match_fields"].get(t.dimension)
                in ("month", "seasonal month")
            )
        ):
            raise Hold("That grouping is unavailable for this measure.")
        if (t.rank == "all" and t.limit) or (
            t.rank != "all" and (not t.dimension or not 1 <= t.limit <= 25)
        ):
            raise Hold("Choose up to 25 groups for a ranking.")
        if t.start or t.end:
            if not metric["dated"] or date.fromisoformat(t.start) >= date.fromisoformat(
                t.end
            ):
                raise Hold("Choose an approved dated measure and a valid period.")
        if len(t.filters) > 3:
            raise Hold("Use at most three filters per measure.")
        for f in t.filters:
            if isinstance(f.value, str):
                if (
                    f.op not in {"=", "!="}
                    or f.field not in metric["dimensions"]
                    or f.field in metric["fields"]
                    or not f.value.strip()
                ):
                    raise Hold("Check the category filter and its value.")
            elif f.field not in metric["fields"]:
                raise Hold("Check the numeric filter against the approved fields.")
    identity = scopes[0].get("identity")
    if identity or proposal.action == "match":
        if (
            not identity
            or proposal.action != "match"
            or len(tasks) != 2
            or len(scopes) != 2
        ):
            raise Hold(group_match.HELP)
        fields = {
            scope_key(scope): field
            for scope, field in zip(scopes, identity.fields, strict=True)
        }
        kinds = set()
        for task in tasks:
            scope, metric = items[task.key]
            field = fields[scope_key(scope)]
            if (
                sum(
                    m["label"].casefold() == metric["label"].casefold()
                    for m in scope["catalog"]
                )
                != 1
            ):
                raise Hold(
                    "A measure name is ambiguous. Choose narrower Data Canvases."
                )
            if (
                task.dimension != field
                or field not in metric["match_fields"]
                or task.rank != "all"
            ):
                raise Hold(
                    "Match both complete breakdowns using the exact mapped fields on the selected measures."
                )
            kinds.add(metric["match_fields"][field])
        if len(kinds) != 1:
            raise Hold("The selected categories must have the same type.")
        if len({(t.start, t.end) for t in tasks}) != 1:
            raise Hold("Use the same dates for both matched measures.")
        return
    if proposal.action == "compare_values":
        if (
            len(scopes) != 1 or len(tasks) != 2 or any(t.dimension for t in tasks)
            or (tasks[0].start, tasks[0].end) != (tasks[1].start, tasks[1].end)
        ):
            raise Hold("Choose two totals from one source over the same period.")
        return
    if proposal.action == "report":
        return
    if len({t.key for t in tasks}) != 1 or any(t.dimension for t in tasks):
        raise Hold(
            "I can report separate readings. Arithmetic requires the same approved measure and source."
        )
    if proposal.action == "reconcile":
        if (
            len(tasks) != 3
            or not items[tasks[0].key][1]["additive"]
            or len({(t.start, t.end) for t in tasks}) != 1
            or [len(t.filters) for t in tasks] != [0, 1, 1]
        ):
            raise Hold(
                "Reconciliation needs an additive total and two groups for the same dates."
            )
        a, b = [t.filters[0] for t in tasks[1:]]
        if (
            a.field != b.field
            or a.value != b.value
            or {">": "<=", ">=": "<", "<": ">=", "<=": ">", "=": "!=", "!=": "="}.get(
                a.op
            )
            != b.op
        ):
            raise Hold("The groups do not partition the same field.")
    elif len(tasks) != 2:
        raise Hold("Choose two readings of the same measure.")


def review(proposal, payload, model):
    decision, _ = team_inference.ask(
        BOUNDARY
        + RULES
        + """
Independently audit the proposed plan against the original request. Accept only
if every measure, source, filter, date, rank, breakdown and calculation is covered.
Hold cross-source totals, differences, ratios, causal claims and every join except
an exact match of complete groups on the supplied shared_identity. Refuse
ambiguous measures or changed mappings. Separate side by side results are valid. On hold say
what to clarify in one sentence. Never report any figures.""",
        dict(payload, proposal=proposal.model_dump()),
        Review,
        model,
    )
    if decision.verdict != "accept":
        raise Hold(
            decision.issue[:300]
            or "The plan missed a condition. Clarify the measures or filters."
        )


def execute(task, scope, metric, match_groups=False):
    with held_to(scope.get("held")):
        return team_metrics.measure(
            scope["connection"],
            metric["id"],
            metric["revision"],
            restrictions=tuple((f.field, f.op, f.value) for f in task.filters),
            dimension=task.dimension,
            match_groups=match_groups,
            start=task.start,
            end=task.end,
        )


def field_label(name):
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name.replace("_", " ")).lower()


def render(proposal, scopes, results):
    items = index(scopes)
    rows, tables, reasons, sides = [], [], [], []
    seen = set()
    multi = len(scopes) > 1
    grouped = any(task.dimension for task in proposal.tasks)
    for task, result in zip(proposal.tasks, results, strict=True):
        ctx, m = items[task.key]
        source = ctx["name"]
        if (scope_key(ctx), result["plan_id"]) in seen:
            raise Hold(
                "Two readings resolved to the same plan. Specify distinct groups or periods."
            )
        seen.add((scope_key(ctx), result["plan_id"]))
        parts = [m["label"]]
        if task.start:
            first, stop = date.fromisoformat(task.start), date.fromisoformat(task.end)
            if (
                first.month == first.day == stop.month == stop.day == 1
                and stop.year == first.year + 1
            ):
                parts.append(str(first.year))
            else:
                parts.append(f"{task.start} to {task.end} (exclusive)")
        parts.extend(
            f"{field_label(f.field)} {f.op} {f.value if isinstance(f.value, str) else format(f.value, 'g')}"
            for f in task.filters
        )
        label = " · ".join(parts)
        origin = [
            f"{source} · {table}" if multi else table for table in result["tables"]
        ]
        tables.extend(origin)
        if proposal.action == "match":
            sides.append(
                dict(
                    source=source,
                    dimension=task.dimension,
                    family=m["match_fields"][task.dimension],
                    label=label,
                    unit=result["unit"],
                    groups=result["groups"],
                )
            )
            reasons.append(
                f"{source} · {label} by {task.dimension} · {', '.join(result['tables'])} · plan {result['plan_id'][:12]}"
            )
            continue
        groups = [("", result.get("value"))]
        if task.dimension:
            groups = sorted(
                sorted(result["groups"], key=lambda pair: pair[0]),
                key=lambda pair: pair[1],
                reverse=task.rank != "bottom",
            )
            if task.limit:
                groups = groups[: task.limit]
            label += f" by {field_label(task.dimension)}"
        reasons.append(
            f"{source} · {label} · {', '.join(result['tables'])} · plan {result['plan_id'][:12]}"
        )
        for key, v in groups:
            row = [label, v, result["unit"]]
            if multi:
                row.append(source)
            if grouped:
                row.append((key or "(empty)") if task.dimension else None)
            rows.append(row)
    if proposal.action == "match":
        headline, rows, tables, reasons = group_match.render(
            scopes[0]["identity"], sides, tables, reasons
        )
        if scopes[0]["connection"] == scopes[1]["connection"]:
            note = (
                "Both canvases read the same plan on one connection."
                if results[0]["plan_id"] == results[1]["plan_id"]
                else "Both canvases use the same connection."
            )
            headline += " " + note
            reasons.append(note)
        return headline, rows, tables, reasons
    if len(rows) > 240:
        raise Hold("More than 240 results. Ask for a top group or a narrower period.")
    headline = "Results by measure"
    if proposal.action != "report":
        values = [Decimal(str(r[1])) for r in rows]
        if proposal.action == "compare_values":
            if len(rows) != 2 or grouped or multi:
                raise Hold("Choose two totals from one source.")
            if rows[0][2] != rows[1][2]:
                headline = "The units differ. The readings are shown separately."
            elif values[0] == values[1]:
                headline = "The reported numbers match. Their definitions may differ."
            else:
                headline = "The reported numbers differ."
        elif proposal.action == "difference":
            headline = f"Change from the first reading to the second: {values[1] - values[0]:+,f}."
        elif proposal.action == "share":
            if not values[1]:
                raise Hold("The denominator is zero. No percentage was calculated.")
            headline = f"The first reading is {values[0] * 100 / values[1]:,.2f}% of the second."
        else:
            gap = values[0] - sum(values[1:])
            headline = (
                f"Unreconciled amount: {gap:,f}."
                if gap
                else f"Both groups add up to {values[0]:,f}."
            )
    elif multi:
        headline = f"{len(scopes)} sources checked independently"
        # Keep each source together even when a planner interleaves tasks.
        order = list(dict.fromkeys(row[3] for row in rows))
        rows.sort(key=lambda row: order.index(row[3]))
    elif len(results) == 1 and grouped:
        headline = rows[0][0]
    return headline, rows, list(dict.fromkeys(tables)), reasons


def complex_request(text):
    return bool(
        re.search(
            r"\b(?:top|bottom|highest|lowest|rank|largest|smallest|breakdown|by|between|share|percent(?:age)?|ratio|across sources|separate(?:ly)?|independently|parallel|brief(?:ing)?|scorecard|audit|investigate|diagnose|review|assess|last|month|quarter|year|week|trend|from|during|in \d{4})\b",
            text,
            re.I,
        )
    )
