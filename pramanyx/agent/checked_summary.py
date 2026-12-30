"""Reuse a complete analytical conclusion only for reconciled evidence."""
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from functools import partial

from pramanyx.answer.allocation import balanced_counts
from pramanyx.answer.scale import allocation_notes
from pramanyx.answer.written import written_figures

from pramanyx.agent.adjusted_amounts import checked_result
from pramanyx.agent.prompts_investigate import ADASynthesisModel, AnswerRecommendationModel
from pramanyx.agent.reassignment import REASSIGNMENT_CONTROLS
from pramanyx.agent.report_checks import run_report_checks
from pramanyx.agent.tool_loop import ToolSpec

_DETAIL = {
    "closing": {"type": "string", "description": "One distinct implication of the measured differences. Avoid causal claims, spending advice and repetition."},
    "next_check": {"type": "string", "description": "One useful next analysis and what it distinguishes. No assignments. Empty if none."},
    "confidence": {"type": "string", "enum": ["LOW", "MEDIUM", "HIGH"]},
    "basis": {"type": "string", "description": "State why the evidence warrants this confidence, including any limits."},
}


@dataclass
class AllocationReceipt:
    """Evidence from the guarded tool, never a status supplied by the model."""

    scope: dict
    result_id: str = ""
    question: str = ""

    def observe(self, tool: ToolSpec, roster: list[ToolSpec] | None = None) -> ToolSpec:
        def run(args):
            self.result_id = ""
            result = tool.run(args)
            if (args == self.scope and isinstance(result, dict) and result.get("calculation_check")
                    and not any(result.get(k) for k in ("too_few", "first_change_missing", "not_the_declared_measure"))):
                self.result_id = result["result_id"]
                if roster and (figures := _allocation_figures(result)):
                    finish = next((t for t in roster if t.name == "conclude"), None)
                    if finish and len(roster) > 2:
                        # The loop refreshes the menu on a size change. A gap
                        # reopens the original tools and invalidates this shortcut.
                        full = roster.copy()

                        def reopen(args):
                            if not str(args.get("missing") or "").strip():
                                return {"refused": "Name the missing evidence."}
                            roster[:] = full
                            self.result_id = ""
                            return {"next": "Use the restored tools to address the gap, then conclude."}

                        notes = partial(allocation_notes, self.question, result["columns"], result["rows"])
                        roster[:] = [
                            _compact_conclusion(finish, self.result_id, figures, notes),
                            ToolSpec("investigate_gap", "Reopen investigation for missing scope or evidence.",
                                     {"type": "object", "properties": {"missing": {"type": "string"}},
                                      "required": ["missing"]}, reopen),
                        ]
            return result

        return replace(tool, run=run)

    def draft(self, steps, conclusion):
        if (not self.result_id or [s.tool for s in steps] != ["reassign_amounts", "conclude"]
                or any(not s.ok or s.refused for s in steps)
                or [e["finding_id"] for e in conclusion.get("exhibits", [])] != [self.result_id]):
            return None
        return steps[-1].arguments.get("report_detail")


def with_report_fields(tool: ToolSpec, *, comparison=False) -> ToolSpec:
    """Request the writer's remaining fields in the analyst's existing tool call."""
    params = tool.parameters
    detail = {
        "type": "object", "properties": _DETAIL, "required": list(_DETAIL), "additionalProperties": False,
        "description": (
            "Finish the reader's report here. Include the main comparisons, counts, both shares, "
            "reconciliation and requested averages in answer. Explain any share difference. "
            "Use cents and two decimal places for shares and percentage points. "
            "Include a limitation in gaps. Keep next_check distinct from next_questions."
        ),
    }
    if comparison:
        detail["description"] = (
            "Complete the report in this call. In answer, cover all requested comparisons, the scope, "
            "denominators, direction, components and reconciliation. Use cents for money and two decimals "
            "for percentages. State a limitation in gaps. Supply key figures and distinct follow-up questions. "
            "Write an implication in closing without repeating the summary or claiming causation."
        )
    return replace(tool, parameters={
        **params, "properties": {**params["properties"], "report_detail": detail},
        "required": [*params["required"], "report_detail"],
    })


def _allocation_figures(result):
    """Bind display figures to cells already checked by the query. Never round a count."""
    columns, rows = result.get("columns") or [], result.get("rows") or []
    if not balanced_counts(columns, rows):
        return []
    unit = columns[3].rsplit("_", 1)[-1].upper()
    entity = columns[9][len("eligible_"):-len("_count")].replace("_", " ")
    total = rows[-1]
    try:
        retained, moved = (Decimal(str(total[i])) for i in (1, 3))
        if not all(x.is_finite() and abs(x) < 10**20 and x == x.quantize(Decimal("0.01"))
                   for x in (retained, moved)):
            return []
    except (ValueError, InvalidOperation):
        return []
    return [
        {"label": "Retained value", "value": written_figures(f"{retained:,.2f} {unit}")},
        {"label": "Retained value moved", "value": written_figures(f"{moved:,.2f} {unit}")},
        {"label": f"Eligible {entity} count", "value": f"{int(total[9]):,}"},
        {"label": f"Switched {entity} count", "value": f"{int(total[10]):,}"},
    ]


def _compact_conclusion(finish, result_id, figures, notes):
    """The model writes the interpretation. The verified receipt supplies the citation and figures."""
    fields = finish.parameters["properties"]
    properties = {k: fields[k] for k in ("headline", "answer", "gaps", "report_detail")}
    # The general conclusion permits empty gaps when all questions were
    # answered. A comparison still needs a boundary on interpretation.
    properties["gaps"] = {"type": "string", "minLength": 1, "description": (
        "State a concrete limitation even when every question was answered. Explain what changing "
        "assignment alone cannot establish. Include any missing evidence.")}
    properties["claim"] = fields["exhibits"]["items"]["properties"]["claim"]
    properties["follow_up"] = {"type": "string", "description": (
        "One distinct, short follow-up question about the measured groups or flows, or empty.")}

    instructions = (
        "Give key flows in amounts and counts, shares, and checks. "
        "Mention the average difference once with the two values if available. Otherwise leave the "
        "per-record comparison to the automatic calculation. "
    )
    automatic = bool(notes())
    if automatic:
        instructions = (
            "Interpret the requested category comparisons using key flows in amounts and counts. "
            "The verified share comparison, averages, and reconciliation are appended automatically. "
            "Do not repeat these portfolio figures. Answer every other part, including exceptions."
        )
        del properties["answer"]
        properties["category_analysis"] = {"type": "string", "description": (
            "Only the category findings, flows and implications. Omit the overall comparison and totals."
        )}
        properties["report_detail"] = {
            **fields["report_detail"],
            "description": "Give a distinct implication and next check. Put the limitation in gaps.",
        }

    def submit(args):
        answer = args.get("category_analysis" if automatic else "answer")
        if isinstance(answer, str) and answer.strip():
            extras = notes(said=answer)
            args = {**args, "answer": "\n\n".join([answer.strip(), *extras])}
        question = args.get("follow_up")
        return finish.run({
            **args, "exhibits": [{"result": result_id, "claim": args.get("claim")}],
            "figures": figures,
            "next_questions": [{"result": result_id, "lens": "driver", "question": question}] if question else [],
        })

    return replace(finish, description=(
        "Write the final report. The verified result, chart and exact figures are attached automatically. "
        "Use claim for the exhibit caption. Lead with evidence beyond the headline. State each finding once. "
        f"{instructions} For missing evidence use investigate_gap."),
        parameters={"type": "object", "properties": properties, "required": list(properties),
                    "additionalProperties": False}, run=submit)


def checked_summary(detail, conclusion, phases, question, evidence, licence, counts, *, comparison=None):
    """Return None to keep ordinary synthesis, including its repair opportunity."""
    if comparison:
        ids, detail = detail["ids"], detail["detail"]
    if (not isinstance(detail, dict) or set(detail) != set(_DETAIL)
            or not all(isinstance(v, str) for v in detail.values())
            or not detail["closing"].strip() or not detail["basis"].strip()
            or detail["confidence"] not in ("HIGH", "MEDIUM", "LOW")
            or not all(conclusion.get(k) for k in ("headline", "answer", "figures", "gaps"))
            or not conclusion.get("exhibits")):
        return None
    measured = [p for p in phases if p.get("phase_id") != "intake"]
    if comparison:
        from pramanyx.agent.comparison_plans import certified_grids
        if not certified_grids(comparison, ids, measured, conclusion["exhibits"]):
            return None
    else:
        if len(conclusion["exhibits"]) != 1:
            return None
        exhibit = conclusion["exhibits"][0]
        if len(measured) != 1 or measured[0].get("_hidden") or measured[0].get("status") in ("failed", "skipped"):
            return None
        findings = measured[0].get("findings", [])
        if len(findings) != 1 or findings[0].get("_hidden") or not exhibit.get("claim"):
            return None
        finding = findings[0]
        columns = finding.get("columns") or []
        controls = REASSIGNMENT_CONTROLS + (["retention_reconciliation_delta"] if len(columns) == 26 else [])
        if (not exhibit.get("finding_id") or finding.get("finding_id") != exhibit["finding_id"]
                or finding.get("trust_caveat") or not balanced_counts(columns, finding.get("rows"))
                or not checked_result(dict(finding, result_id=exhibit["finding_id"]), controls)):
            return None
    next_check = detail["next_check"].strip()
    draft = ADASynthesisModel(
        headline=conclusion["headline"], executive_summary=conclusion["answer"],
        closing_summary=detail["closing"].strip(), total_change_label="", attribution_waterfall=[],
        confidence=detail["confidence"], confidence_justification=detail["basis"].strip(),
        recommendations=[AnswerRecommendationModel(action=next_check)] if next_check else [],
        data_gaps=[],  # The accepted limitation is already rendered via _attach_conclusion.
    )
    if run_report_checks(draft, question, evidence, phases, licence, reconciled_counts=counts):
        return None
    return draft
