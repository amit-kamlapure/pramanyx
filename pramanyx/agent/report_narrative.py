"""Reader-facing contract for analytical answers, independent of the dataset and model."""
from __future__ import annotations

import re

_METHODS = re.compile(
    r"\b(?:statistic(?:s|al|ally)?|significan(?:t|ce)|confidence intervals?|p[- ]?values?|"
    r"z[- ]?(?:scores?|tests?)|hypothesis tests?|standard errors?|methodology)\b", re.I)
_DETAIL = re.compile(r"\b(?:comprehensive|exhaustive|in detail|detailed|step[- ]by[- ]step|walk me through)\b", re.I)


def reader_contract(question: str, *, cited: bool) -> str:
    """Use the same priorities for the initial conclusion and the checked report.
    Only fixed instructions, never question or result text, enter the system prompt.
    """
    from pramanyx.agent.question_shape import asks_for_decomposition

    parts = [
        "Lead with the decision-relevant finding and its scale. Use everyday terms.",
        "Give each distinct comparison or subquestion its own short paragraph, separated by a blank line. "
        "Keep the basis, units and any limit that changes the interpretation beside the finding.",
        "State a contributor and material offset when supported. Distinguish arithmetic attribution from cause.",
    ]
    if asks_for_decomposition(question):
        parts.append("Measure both totals and the requested components on the stated basis. "
                     "Reconcile signed effects to the net change before rounding. Name any residual. "
                     "If effects offset, distinguish share of gross movement from share of net change. "
                     "For a requested data-quality check quantify its effect in the measure's units, "
                     "separately from the breakdown. Identify missing evidence if either is unresolved.")
    if cited:
        parts.append("The reader sees the cited results and captions. Keep every requested breakdown there. "
                     "Do not enumerate their rows in prose or repeat a caption as the summary. "
                     "Use paragraphs only in the summary. Never duplicate an exhibit as a Markdown table. "
                     "Include the reconciliation in one short sentence if asked.")
    else:
        parts.append("Include the key evidence needed to understand the answer on its own.")
    parts.append("Describe the comparisons directly. Never name internal finding IDs or result IDs in prose "
                 "or captions, promise a particular table or chart layout, or draw text charts. "
                 "Leave rendering to Viz and present each comparison only once.")
    if _METHODS.search(question or ""):
        parts.append("Explain the requested method or test, its assumptions and uncertainty using the recorded evidence.")
    else:
        parts.append("Keep test notation and secondary diagnostics out of the summary and exhibit captions. "
                     "Express uncertainty in plain words where it affects the finding.")
    if _DETAIL.search(question or ""):
        parts.append("Give the requested supporting detail after the short answer.")
    else:
        parts.append("Aim for 60–100 words or fewer. Preserve every requested conclusion and material caveat.")
    return " ".join(parts)


def _key(value: str) -> str:
    return " ".join(str(value or "").casefold().split()).rstrip(".")


def _named(question: str, field: str, value: str) -> bool:
    # Dates in the reporting window are not deadlines. A team mentioned in a
    # question is not necessarily responsible for a recommended action.
    labels = r"owner|assigned to|owned by" if field == "owner" else r"deadline|due(?: date)?|timeline"
    # Only accept unambiguous labels, not passing mentions such as "due to delays".
    values = re.findall(rf"(?:^|[.;,\n])\s*(?:{labels})(?:\s*[:=]\s*|\s+is\s+)"
                        r"([^.;,!?\n]+)(?=[.;,\n]|$)", question or "", re.I)
    return bool(_key(value)) and {_key(v) for v in values} == {_key(value)}


def supported_assignments(action: str, owner: str, timeline: str, question: str, phases: list) -> tuple[str, str]:
    """Only display explicit assignments. A match in unrelated rows is insufficient."""
    owner, timeline = (owner or "").strip(), (timeline or "").strip()
    if not owner and not timeline:
        return "", ""
    explicit_owner = owner and _named(question, "owner", owner)
    explicit_time = timeline and _named(question, "timeline", timeline)
    if (not owner or explicit_owner) and (not timeline or explicit_time):
        return owner, timeline
    matches = set()
    for phase in phases:
        for finding in phase.get("findings") or []:
            cols = [_key(c) for c in finding.get("columns") or []]
            if "action" not in cols or finding.get("error") or len(set(cols)) != len(cols):
                continue
            for row in finding.get("rows") or []:
                if not isinstance(row, (list, tuple)) or len(row) != len(cols):
                    continue
                fields = dict(zip(cols, row))
                if _key(action) and _key(fields["action"]) == _key(action):
                    matches.add((_key(fields.get("owner")), _key(fields.get("timeline") or fields.get("deadline"))))
    named, due = next(iter(matches)) if len(matches) == 1 else ("", "")
    return (owner if explicit_owner or _key(owner) == named else "",
            timeline if explicit_time or _key(timeline) == due else "")
