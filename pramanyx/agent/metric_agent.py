"""One analyst for interactive reads when no keyed analyst is configured."""

from __future__ import annotations

from . import goal_team, team_metrics, team_inference
from pramanyx.db.doors import held_to


class Selection(goal_team.Decision):
    reading: goal_team.Reading
    dimension: str
    clarification: str


def available(connection):
    from pramanyx.licensing import Capability, has_capability
    from pramanyx.llm import provider

    backend = provider.active_backend()
    return (
        backend in provider.NEEDS_KEY
        and not provider.usable_key(backend)
        and has_capability(Capability.DEEP_ANALYSIS, conn_id=connection)
    )


def select(question, ctx):
    return team_inference.ask(
        goal_team.BOUNDARY
        + """
You are a single analyst. Select exactly one approved metric by id. You can measure
it across all dates with one optional numeric cutoff (field from fields, op, value)
and one optional direct grouping dimension from dimensions. Set field and op to
empty strings and value to zero for no cutoff. Use an empty dimension if ungrouped.
For a request about drivers by a named grouping, select that breakdown as descriptive
evidence only. Never infer causes. If the question requires unavailable fields,
multiple readings, time windows, text filters, earlier context or an ambiguous metric,
ask one short clarification and leave metric_id empty. Never silently omit a constraint.
Use empty clarification on success.""",
        {
            "question": question,
            "catalog": [
                {key: m[key] for key in ("id", "label", "fields", "dimensions")}
                for m in ctx["catalog"]
            ],
        },
        Selection,
        ctx["model"],
    )[0]


def read(selection, ctx):
    cut = selection.reading
    metric = next((m for m in ctx["catalog"] if m["id"] == cut.metric_id), None)
    if selection.clarification or not metric:
        return (
            selection.clarification[:320]
            or "Which approved metric should I investigate?",
            [],
            [],
            [],
        )
    dim = selection.dimension
    with held_to(ctx.get("held")):
        evidence = team_metrics.measure(
            ctx["connection"],
            cut.metric_id,
            metric["revision"],
            cut.field,
            cut.op,
            cut.value,
            dimension=dim,
        )
    label = metric["label"]
    if cut.field:
        label += f" · {cut.field.replace('_', ' ')} {cut.op} {cut.value:g}"
    if not dim:
        return (
            f"{label} · {evidence['value']:,} {evidence['unit']}".strip(),
            [label],
            [[evidence["value"]]],
            evidence["tables"],
        )
    groups = sorted(evidence["groups"], key=lambda r: r[1], reverse=True)
    peak = groups[0]
    headline = (
        f"{label} by {dim} · {peak[0]} had the highest value ({peak[1]:,}). "
        "The breakdown alone cannot establish a cause."
    )
    return headline, [dim, label], groups, evidence["tables"]
