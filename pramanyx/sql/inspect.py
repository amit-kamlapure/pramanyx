"""Semantic SQL inspector — the "Inspect" step.

After SQL executes successfully, this module runs a lightweight second LLM call
that checks whether the SQL *logically* answers the question.  Syntactic lint
(`lint.py`) catches anti-patterns before execution; Inspect catches semantic
mismatches that only make sense once you see the question + query together.

Examples of what it catches:
  • "Top 10 customers" → query returns products (wrong table)
  • "For a single month" → query still groups by month (temporal filter missing)
  • "Freight-to-price ratio" → denominator is freight not price (columns swapped)
  • "Active customers" → no status filter on the customers table

Design
------
• Uses the "narrator" provider (fast/cheap model) — NOT the coder.
• Non-blocking: failures here never prevent the user from seeing results.
• Returns InspectResult with valid=True when everything looks fine.
• When valid=False, the caller streams an `inspect_warning` SSE event to the
  frontend so the user knows the result may be questionable.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from pydantic import BaseModel

from pramanyx.llm.provider import get_provider

logger = logging.getLogger(__name__)


# ── Result type ───────────────────────────────────────────────────────────────

@dataclass
class InspectResult:
    valid: bool
    issues: list[str] = field(default_factory=list)
    suggested_fix: str = ""     # plain-English hint for the rewrite step


# ── Pydantic model for structured LLM output ─────────────────────────────────

class _InspectAnswer(BaseModel):
    valid: bool = True
    issues: list[str] = []
    suggested_fix: str = ""


_INSPECT_SYSTEM = (
    "You are a senior data analyst reviewing whether a SQL query correctly answers a business question. "
    "Be precise and concise. Only flag genuine logical problems — do NOT nitpick style or formatting. "
    "If the SQL is correct, say so by returning valid=true with an empty issues list."
)

_INSPECT_PROMPT = """\
QUESTION:
{question}

SQL EXECUTED SUCCESSFULLY:
{sql}
{schema_block}{declared_block}{asked_block}
FIRST FEW RESULT COLUMNS AND ROWS (sample):
{result_sample}

The database resolved the tables and columns used by this statement. The schema excerpt can omit
objects and aliases. Absence from the excerpt is never evidence that this query cannot run.
Execution alone does not establish business correctness. Check:
1. Are the right tables used (e.g. did "customers" question end up querying products)?
2. Are all stated filters applied (e.g. "for a single month" → is there a WHERE date filter)?
3. Is the aggregation correct (e.g. "ratio" → SUM/SUM not AVG)?
4. Are column semantics correct (numerator / denominator not swapped)?
5. Does the result shape match the question (e.g. "by state" → state column present)?
{grain_rule}
A relative period in the question ("last month", "yesterday", "this year", "last 30 days") is resolved by the platform
to calendar dates in the asker's own clock BEFORE the SQL is written: literal dates for it are the CORRECT reading. Never
flag them, and never suggest anchoring the period to the data's latest date instead.

What this organisation DECLARED (above, when given) is the authority on what its words mean: a choice the approved
metric, a definition or a correction makes is CORRECT — never flag it, whatever you would have chosen. Flag only what
makes the result answer a different question than the one asked, as the organisation defines it.

Each issue is a FACT about what this result counts, in plain words a person reads ("It counts returned items as
revenue."): it is used to repair the query, and said to the person only if it cannot be repaired. Never a doubt ("may"),
never an instruction to whoever writes the SQL, never SQL, never a column or function name the person did not use.

Any additional column in suggested_fix MUST appear verbatim in the schema excerpt. If you lack
evidence for an alternative, describe the logical discrepancy only. Never invent a plausible-sounding column.

Return:
- valid: true if no significant issues
- issues: list of specific problems found (empty if valid)
- suggested_fix: one sentence describing what to change (empty if valid)
"""

_GRAIN_RULE = ("6. Do NOT flag time-GRAIN mismatches (monthly vs yearly etc.) — a separate "
               "deterministic gate owns that; focus on the checks above.\n")


def _about(issue: str, named: list[tuple[str, list[str], str]]) -> bool:
    """Whether a finding objects to a condition the question itself asks for: it quotes the value ('Returned'), or
    names its column and its value together."""
    low = issue.lower()
    for col, vals, written in named:
        if written.lower() in low:
            return True
        for v in vals:
            if re.search(r"['\"`]" + re.escape(v.lower()) + r"['\"`]", low) or (
                    col.lower() in low and re.search(r"\b" + re.escape(v.lower()) + r"\b", low)):
                return True
    return False


# ── Inspector ─────────────────────────────────────────────────────────────────

def inspect(
    question: str,
    sql: str,
    columns: list[str],
    rows: list[list],
    max_rows: int = 5,
    schema: str = "",
    skip_grain: bool = False,
    declared: str = "",
    dialect: str = "",
) -> InspectResult:
    """Run semantic inspection.  Never raises — returns valid=True on any error.

    ``schema`` (the rendered schema slice) grounds the inspector so it stops
    inventing columns in ``suggested_fix``. ``skip_grain`` tells it to leave
    time-grain mismatches to the deterministic grain-feasibility gate (which owns
    that verdict), so the two don't emit contradictory advice.

    A condition the question itself asks for — ``status = 'Returned'`` for "how many order items were returned"
    (`answer.part_of_whole.conditions_named`) — is the question's, not a departure from a definition: the check is told
    so, and a finding that objects to one is dropped (2026-12-10: "The query includes a filter on status = 'Returned'
    which is not part of…" stood beside a count of returned items, and its repair spent the answer's time)."""
    try:
        sample_rows = rows[:max_rows]
        if columns and sample_rows:
            header = " | ".join(columns[:8])
            lines  = [header, "-" * len(header)]
            for row in sample_rows:
                lines.append(" | ".join(str(v)[:30] for v in row[:8]))
            result_sample = "\n".join(lines)
        else:
            result_sample = "(no rows)"

        from pramanyx.answer.part_of_whole import conditions_named
        named = conditions_named(sql, question, dialect)
        schema_block = f"\nSCHEMA EXCERPT (partial):\n{schema}\n" if schema else ""
        declared_block = (f"\nWHAT THIS ORGANISATION DECLARED (the authority on what its words mean):\n{declared}\n"
                          if declared.strip() else "")
        prompt = _INSPECT_PROMPT.format(
            question=question,
            sql=sql,
            schema_block=schema_block,
            declared_block=declared_block,
            grain_rule=_GRAIN_RULE if skip_grain else "",
            result_sample=result_sample,
            asked_block=(
                "\nCONDITIONS THE QUESTION ITSELF ASKS FOR (its own words name each value — what was asked, never a "
                "departure from a definition; never flag them):\n" + "\n".join(w for _c, _v, w in named) + "\n"
                if named else ""),
        )

        answer: _InspectAnswer = get_provider("narrator").complete(
            system=_INSPECT_SYSTEM,
            user=prompt,
            response_model=_InspectAnswer,
        )

        issues = [i for i in (answer.issues or []) if not _about(str(i), named)]
        if len(issues) < len(answer.issues or []):
            # said where an operator reads it: a finding not acted on is not silently gone
            logger.info("[inspect] a finding objected to a condition the question asks for, so it was not used: %r",
                        [str(i)[:240] for i in (answer.issues or []) if i not in issues])
        if len(issues) < len(answer.issues or []) and not issues:
            return InspectResult(valid=True)      # every finding objected to what the question asked for
        fix = answer.suggested_fix or ""
        return InspectResult(
            valid=answer.valid,
            issues=issues,
            suggested_fix="" if _about(fix, named) else fix,
        )
    except Exception:
        return InspectResult(valid=True)   # non-blocking — assume OK on failure
