"""The reader's words for a guard receipt.

A receipt is written by the mechanism that intervened — ``{"guard": "preflight_repair", "action":
"repaired_sql", "detail": "fixed (binder)"}`` — and the web has named each mechanism for the
reader since B2 (`web/components/GuardReceiptChain.tsx`: "SQL repaired before execution",
"repaired the SQL"). The export printed the raw fields instead: ``extra_filter_replan —
replanned_queries — Revenue change by platform…`` under a "Checks" heading on the page (CP-4's
"the PDF shows every field", 2f8ad418's export, 2026-10-15). One vocabulary, held here for every
Python door and in the TSX for the web; `tests/unit/test_guard_receipt_vocabulary.py` holds the
two equal, so a guard named on one surface is named the same on the other.
"""
from __future__ import annotations

#: What the reader gains from each guard — the backend names the mechanism, the surface names
#: the outcome. An unknown guard falls back to its id, spaced, so a new guard is visible before
#: this map learns its name.
GUARD_LABEL: dict[str, str] = {
    "canvas_scope": "Canvas scope",
    "agent_scope": "Measure excluded by the agent's instructions",
    "metric_scope": "Metric breakdown or period could not be verified",
    "unverified_answer": "Answer could not be verified",
    "approved_measures": "Answer unavailable from approved metrics",
    "semantic_plan": "Metric execution plan",
    "fanout_defan": "Join over-count prevented",
    "preflight_repair": "SQL repaired before execution",
    "sql_repair": "SQL repaired after its first run",
    "sql_lint": "Query quality issues fixed",
    "headline_grounding": "Headline re-grounded in the returned rows",
    "narration_inversion": "Universal claim qualified",
    "metric_relationship": "Which relationship to use is unclear",
    "measure_grain": "Wrong-grain total flagged",
    "id_arithmetic": "Untrustworthy magnitude flagged",
    "e1_trust_checks": "Trust checks added a caution",
    "concentration_pareto": "Chart switched to Pareto for a concentration question",
    "fanout_replan": "Queries re-planned around a join fan-out",
    "fanout_detected": "Join over-count flagged",
    "extra_filter_replan": "Queries re-planned around a filter the metric does not declare",
    "ambiguity_probe": "The question's readings were probed",
    "count_star_entity_grain": "Row count checked against the entity asked for",
    "repair_recheck": "A repair was re-checked before adoption",
    "result_shape": "The rows were checked against what the question asked",
    "usage_history": "What people run in this warehouse was read for an inconclusive answer",
    "working_notes": "The model's working notes were held back: they are not an answer",
    "time_order": "Timestamps that run backwards flagged",
    "day_window": "A period's last day read whole",
    "declared_filter": "The metric's declared filter applied",
    "declared_rule": "A business rule the query misread, fixed or flagged",
    "deep_unavailable": "A deep analysis needs a model that calls tools; answered directly",
    "warned_form": "A form people were warned off, checked",
    "metric_quality": "The governed metric's own quality checks said",
    "object_policy": "Read as your access policy allows",
    "identifiers": "A person's identifiers masked, each column said",
    "structured_reading": "Compiled from your definitions: the metric or the object the question names",
    "time_limit": "The answer's time was spent: what it did not do, said",
    "answer_caveats": "What qualifies this figure, said with it",
    "unit_premise": "A unit the question or the statement assumed, tested against the column's own values",
    "correction": "A correction a person recorded on an earlier answer to this question",
    "authored_text": "Text the statement wrote itself kept out of the data",
    "empty_result": "An empty result said in words: why there is no figure",
    "source_scope": "A source the question names that cannot be read from here, said",
    "currency": "A figure in a currency other than the one asked for, said: nothing converts without a rate",
}

#: The action as a verb phrase — the sub-line under the label.
ACTION_VERB: dict[str, str] = {
    "rewrote_sql": "rewrote the SQL",
    "repaired_sql": "repaired the SQL",
    "rewrote_headline": "rewrote the headline",
    "caveated_headline": "added a caution to the headline",
    "overrode_chart": "overrode the chart choice",
    "replanned_queries": "sent the plan back for correction",
    "hinted": "returned a repair hint to the model",
    "caveated": "carried a caveat instead of asserting",
    "flagged": "flagged it — no provable rewrite exists",
    "kept_original": "kept the original query",
    "said_not_as_asked": "said the result does not answer the question as asked",
    "referred": "gave it to the repair as a pointer, not as ground",
    "narrowed": "narrowed it to the rows you may see",
    "refused": "stopped the query",
    "answered_at_the_limit": "answered at the time limit, and said what it left undone",
    "as_it_stands": "gave the platform's statement as it stands",
    "corrected_by_a_person": "changed the platform's statement as a person's correction says",
    "applied": "applied — the statement changed",
    "not_applied": "matched, NOT applied — the statement is unchanged",
    "given": "given to the writer of the statement",
    "removed_column": "left the column out of the result",
    "not_answered": "did not answer it, and said why",
    "said_empty": "said so in place of an empty figure",
    "said_not_converted": "said which currency the figure is in, and that it was not converted",
}

#: How much of a receipt's detail a page line carries.
_DETAIL_CHARS = 240


def receipt_sentence(receipt: dict) -> str:
    """One receipt as the reader's line: what the check did for them, how, and the detail the
    guard recorded — never the raw field names."""
    guard = str(receipt.get("guard") or "").strip()
    action = str(receipt.get("action") or "").strip()
    detail = " ".join(str(receipt.get("detail") or "").split())
    label = GUARD_LABEL.get(guard) or guard.replace("_", " ") or "A check ran"
    verb = ACTION_VERB.get(action) or action.replace("_", " ")
    line = f"{label} — {verb}" if verb else label
    if detail:
        line += f": {detail[:_DETAIL_CHARS]}" + ("…" if len(detail) > _DETAIL_CHARS else "")
    return line
