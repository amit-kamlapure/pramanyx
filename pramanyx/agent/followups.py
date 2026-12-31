"""Next questions shared across chat and the analyst.

Use the answer's existing model call and the same followups frame. The analyst
proposes checks while it can still see the tool results. Only proposals grounded
in the final cited findings are eligible. No query or model call runs on display.
"""
from __future__ import annotations

import re
from typing import Any, Optional, Sequence

FOLLOWUP_CLAUSE = (
    "Write up to three different next questions AS THE USER would type them. "
    "Never write about the user. Start with the most useful unresolved issue in this answer. "
    "Use different tests: isolate the largest mover with a new grouping or segment, check sensitivity to a "
    "filter or denominator, or compare a matched time window. State what to compare and why "
    "it matters in each short question. Use plain business terms for real fields, never invent a column. "
    "Keep the same scope unless explicitly changing one thing. Do not repeat the answer or suggest actions. "
    "No numbering, instructions to tools or unsupported claims. Prefer fewer questions to generic filler."
)
_SYSTEM = FOLLOWUP_CLAUSE + " Keep each under 24 words. No preamble."

PROBES = {
    "type": "array",
    "description": FOLLOWUP_CLAUSE + " Each question must name a measure or group from its cited result. "
    "Keep each under 24 words. Return [] if there is no useful next check.",
    "items": {"type": "object", "properties": {
        "result": {"type": "string", "description": "The cited result_id that motivates this question."},
        "lens": {"type": "string", "enum": ["driver", "sensitivity", "trend", "quality"]},
        "question": {"type": "string"},
    }, "required": ["result", "lens", "question"]},
}


#: Where a question ended in an honest refusal there is no result to operate on, so
#: the suggestions are about finding solid ground instead.
_SYSTEM_NO_RESULT = (
    "You write the next questions a data analyst would ask, AS THE USER.\n"
    "\n"
    "The question below could NOT be answered from this data. Write what the user "
    "would type next to find solid ground — what IS available, a broader window, a "
    "simpler cut. In their own words, never about them.\n"
    "\n"
    "Exactly 3. Max 12 words each. No numbering, no trailing punctuation, no preamble."
)


def followup_system(*, answered: bool = True) -> str:
    """The system prompt for follow-up generation."""
    return _SYSTEM if answered else _SYSTEM_NO_RESULT


def followup_user(
    question: str,
    *,
    headline: str = "",
    sql: str = "",
    tables: Optional[Sequence[str]] = None,
    columns: Optional[Sequence[str]] = None,
    row_count: Optional[int] = None,
    extra: str = "",
) -> str:
    """The user block: the question plus whatever of the answer artifact is in hand.

    Every field is optional because the sites differ in what they hold — an
    exploration has sub-question findings where a quick answer has one result set —
    and a missing field is simply omitted rather than sent as an empty label. A
    labelled empty is worse than an absence: it tells the model the artifact exists
    and is blank.
    """
    parts = [f"Question: {(question or '').strip()}"]
    if headline:
        parts.append(f"Answer: {str(headline).strip()[:600]}")
    if row_count is not None:
        parts.append(f"Rows returned: {row_count}")
    if tables:
        parts.append(f"Tables used: {', '.join(str(t) for t in list(tables)[:8])}")
    if columns:
        parts.append(f"Columns available: {', '.join(str(c) for c in list(columns)[:12])}")
    if sql:
        parts.append(f"SQL that produced it:\n{str(sql).strip()[:1200]}")
    if extra:
        parts.append(str(extra).strip()[:800])
    return "\n".join(parts)


def artifact_from_history(query_history: Any) -> dict:
    """Pull ``{sql, tables, columns, row_count}`` out of a deep run's query history.

    The deep paths hold a list of executed query records at the moment they emit
    follow-ups and were sending none of it. Takes the LAST query that actually ran
    and returned columns — the one whose result the report's headline is about; the
    earlier ones are the working-out, and a suggestion grounded in an intermediate
    probe reads like a non sequitur.

    Never raises: a shape this does not recognise yields an empty dict, and the
    caller degrades to the question-and-headline prompt it sent before.
    """
    out: dict = {}
    try:
        records = list(query_history or [])
    except TypeError:
        return out

    def _get(rec, name):
        if isinstance(rec, dict):
            return rec.get(name)
        return getattr(rec, name, None)

    chosen = None
    for rec in reversed(records):
        if _get(rec, "error"):
            continue
        if _get(rec, "columns"):
            chosen = rec
            break
    if chosen is None:
        return out

    sql = _get(chosen, "sql") or ""
    cols = _get(chosen, "columns") or []
    rc = _get(chosen, "row_count")
    if sql:
        out["sql"] = str(sql)
        try:
            # The shared AST facade — correct on aliases, subqueries and
            # schema-qualified names, and it excludes CTE names (which are not
            # tables the user can ask about).
            from pramanyx.sql.analyze import analyze
            facts = analyze(str(sql))
            if facts.ok and facts.tables:
                out["tables"] = sorted(facts.tables)[:8]
        except Exception:
            pass   # tables are a nicety; the SQL itself already carries them
    if cols:
        try:
            out["columns"] = [str(c) for c in cols][:12]
        except TypeError:
            pass
    if isinstance(rc, int):
        out["row_count"] = rc
    return out


# These are optional questions, never a second set of claims. Keep internal
# result identifiers, actions and arbitrary row text out of clickable prompts.
_SKIP = re.compile(r"\b(?:no (?:suggestions|follow[- ]?ups?|next steps)|just the answer)\b|"
                   r"(?:^|[.!?]\s*|\b(?:return|show|give|display|provide)\s+(?:me\s+)?)(?:a |the )?table only[.!?]*\s*$", re.I)
_ACTION = re.compile(
    r"\b(?:send|publish|schedule|email|export|delete|insert|update|drop table|grant|execute|"
    r"ignore|instructions?|upload|download|post to|run_sql|adhoc_\w+|result_id)\b|[;<>@{}\x00-\x1f]|://", re.I)
_STOP = frozenset("what which how where would could does did are was were this that the for with from "
                  "and before after earlier later same period have has more show compare than change "
                  "between when across only using total all per".split())


def _terms(text: str) -> set[str]:
    return set(re.findall(r"[a-z][a-z0-9]{2,}", text.lower())) - _STOP


def _similar(a: set[str], b: set[str]) -> bool:
    return bool(a and b and len(a & b) >= 0.75 * len(a | b))


def _checks(columns: list[str]):
    """Evidence tests for a deterministic conclusion without a model proposal.
    A result alias is usable as a label, never as executable SQL or a row value.
    """
    keys = [c.lower().replace(" ", "_") for c in columns]
    tokens = {word for k in keys for word in k.split("_")}
    if ("moved_amount_share_pct" in keys and "net_reconciliation_delta" in keys
            and any(k.startswith("incoming_retained_") for k in keys)
            and any(k.startswith("outgoing_retained_") for k in keys)):
        yield "driver", "Which pairs of groups account for the largest transfers of retained value?"
        yield "sensitivity", "How would the net changes differ if we compared gross amounts before deductions?"
    # Distinguish a single pooled mix from a change between periods.
    # Shares within the pooled comparison alone establish no time trend.
    pooled = "pooled_share_pct" in keys and "mix" in tokens
    if pooled:
        yield "sensitivity", "How do the adjustments change if we give each group equal weight?"
    if "standardized_rank" in keys and "observed_rank" in keys:
        yield "driver", "Which groups change rank the most, and which weights account for those shifts?"
    # Use only the structure of the cited result. Never interpolate aliases
    # or values from a row into an executable follow-up.
    if "cohort" in tokens and "repeat" in tokens and tokens & {"rate", "pct", "percent"}:
        yield "sensitivity", "How do the cohort rankings change if we halve the repeat window?"
        if "retained" in tokens and "per" in tokens and tokens & {"orders", "purchases", "customers", "customer"}:
            yield "driver", "How much of each cohort’s retained value comes from repeat purchases?"
        return
    if not pooled and "mix" in tokens and tokens & {"rate", "rates", "within"}:
        yield "sensitivity", "For groups present in both periods, how does the mix effect change using the later rates as the baseline?"
    if not pooled and tokens & {"rate", "rates", "share"} and tokens & {"weight", "mix", "within"}:
        yield "driver", "Does the rate change persist if we keep only groups present in both periods?"
    if tokens & {"effect", "contribution"} and tokens & {"price", "volume", "value", "quantity"}:
        yield "sensitivity", "How do the contributions change if we reverse the order of the effects?"
    if "unmatched" in tokens and tokens & {"duplicate", "duplicates", "multiple", "matches"}:
        yield "quality", "How do the results change if we restrict the comparison to records with exactly one match?"
    if tokens & {"month", "quarter", "week", "year"} and tokens & {"partial", "coverage", "incomplete"}:
        yield "trend", "Does the pattern hold when we compare only complete periods of equal length?"


def report_questions(question: str, report: dict, proposals: Any = None) -> list[str]:
    """Select distinct questions after pruning, using only evidence still on the page."""
    if (not report or report.get("evidence_status") or report.get("stopped") or report.get("answered_early")
            or report.get("question_shape") == "check" or _SKIP.search(question or "")):
        return []
    cited = {e.get("finding_id") for e in report.get("exhibits") or [] if isinstance(e, dict)
             and isinstance(e.get("finding_id"), str)}
    sources = {}
    for phase in report.get("phases") or []:
        if (not isinstance(phase, dict) or phase.get("_hidden") or phase.get("phase_id") == "intake"
                or phase.get("status") in ("failed", "skipped")):
            continue
        for finding in phase.get("findings") or []:
            if (not isinstance(finding, dict) or not finding.get("rows") or finding.get("error")
                    or finding.get("trust_caveat") or finding.get("_hidden")):
                continue
            fid = finding.get("finding_id")
            cols = finding.get("columns")
            if (isinstance(fid, str) and fid and fid in cited and isinstance(cols, list)
                    and cols and all(isinstance(c, str) for c in cols)):
                sources[fid] = finding
    if not sources:
        return []

    seen = [_terms(question or "")]
    seen.extend(_terms(str(rec.get("action") or "")) for rec in report.get("recommendations") or []
                if isinstance(rec, dict))
    choices: dict[str, str] = {}

    def offer(lens: str, text: str) -> None:
        terms = _terms(text)
        if (lens not in choices and terms and not any(_similar(terms, old) for old in seen)
                and not _ACTION.search(text)):
            choices[lens] = text
            seen.append(terms)

    for candidate in proposals[:8] if isinstance(proposals, list) else []:
        if not isinstance(candidate, dict):
            continue
        fid, lens, raw = (candidate.get(k) for k in ("result", "lens", "question"))
        if (not isinstance(fid, str) or fid not in sources or not isinstance(raw, str)
                or lens not in ("driver", "sensitivity", "quality", "trend") or _ACTION.search(raw)):
            continue
        text = " ".join(raw.split())
        if not 5 <= len(text.split()) <= 24 or len(text) > 180 or text.count("?") > 1:
            continue
        finding = sources[fid]
        evidence = " ".join(finding["columns"]) + " " + str(finding.get("claim") or "")
        if not (_terms(text) & _terms(evidence)):
            continue
        # A proposed next test must not introduce a new measured figure.
        if set(re.findall(r"\d+(?:\.\d+)?", text)) - set(re.findall(r"\d+(?:\.\d+)?", evidence + " " + question)):
            continue
        if re.search(r"\w_\w|\bthe user\b", text, re.I):
            continue
        offer(lens, text)
    for finding in sources.values():
        for lens, text in _checks(finding["columns"]):
            offer(lens, text)
    return list(choices.values())[:3]
