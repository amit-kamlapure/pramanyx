"""Keep claims in a quick answer within the evidence its query actually read."""
from __future__ import annotations

import calendar
import re
from collections.abc import Iterable

from pramanyx.agent.question_shape import asks_for_figures
from pramanyx.sql.authored_text import literal_text


def fixed_text_answer(question: str, sql: str, dialect: str = "") -> bool:
    """A message in a SELECT with no input does not answer a request for figures.

    Leave labels beside real measures, table-dependent status checks and
    explicit requests for literal output alone. Invalid SQL belongs to repair.
    """
    if not question or not sql or "'" not in sql:
        return False
    if not (asks_for_figures(question)
            or re.search(r"\b(?:calculate|compute|measure|mean|percentile|percentage|ratio|rate)\b", question, re.I)):
        return False
    if re.search(r"\b(?:literal|constant (?:text|string|value)|example SQL|sample SQL|greeting|say hello|"
                 r"echo|define|meaning of|what does .+ mean|how (?:do I|to) (?:calculate|compute))\b",
                 question, re.I):
        return False

    import sqlglot
    from sqlglot import exp
    from sqlglot.errors import SqlglotError

    try:
        tree = sqlglot.parse_one(sql, read=dialect or None)
    except (SqlglotError, ValueError):
        return False
    if not isinstance(tree, exp.Select) or any(tree.args.get(k) for k in ("from_", "where", "having", "qualify")):
        return False
    texts = [literal_text(expr, {}) for expr in tree.expressions]
    return None not in texts and any(texts)


# Recognise the executor's own caveat (sql.periods.last_period_in_progress).
# Do not compute a second, possibly different, 'today' while writing the answer.
_OPEN_PERIOD = re.compile(r"The last (day|week|month|quarter) in these rows, (.+?), is still in progress\b")


def partial_period(caveats: Iterable[str] | None) -> str:
    """Return only a result-backed warning, never a word found in model prose."""
    return next((c for c in caveats or () if isinstance(c, str) and _OPEN_PERIOD.match(c)), "")


_COMPARISON = re.compile(
    r"\b(?:up|down|higher|lower|more than|less than|fewer|above|below|best|worst|highest|lowest|"
    r"peak\w*|trough|record (?:high|low)|rose|ris(?:e|es|ing)|grew|grown|growth|gained|jump\w*|"
    r"climb\w*|surg(?:e[ds]?|ing)|increas\w*|fell|fall\w*|declin\w*|decreas\w*|slip\w*|dip(?:s|ped|ping)?|drop\w*|"
    r"eased|slowed|rebound\w*|improv\w*|worsen\w*|doubled|halved|versus|vs|compared|outpac\w*|"
    r"overtook|outperform\w*|surpass\w*|recovered|recovery|slump\w*|change[ds]?|"
    r"from\s+[^!?\n]{1,80}\s+to)\b", re.I,
)
_CAUTION = re.compile(
    r"\b(?:cannot|can't|shouldn't|should not|do not|don't|not directly|no evidence of|not evidence of|"
    r"does not|doesn't|no (?:rise|fall|decline|increase|comparison))\b", re.I,
)
_CLOSED = re.compile(r"\b(?:completed|closed|finished) (?:days|weeks|months|quarters|periods)\b", re.I)
_MONTH = re.compile(r"\b(?:" + "|".join(calendar.month_name[1:]) + r")\b", re.I)
_QUARTER = re.compile(r"\bQ[1-4]\b", re.I)
_QUARTER_NAMES = ("first", "second", "third", "fourth")


def period_safe_text(text: str, caveat: str) -> str:
    """Withhold unsupported changes and rankings, retaining neutral facts and warnings.

    A trend without a named range can include the open bucket. Keep comparisons
    explicitly limited to finished periods. Never split decimal numbers or
    reassemble fragments of a sentence into a new claim.
    """
    match = _OPEN_PERIOD.match(caveat or "")
    if not text or not match or not _COMPARISON.search(text):
        return text
    grain, label = match.groups()
    current = label.split()[0] if grain in ("quarter", "month") else label.removeprefix("the week of ")

    def keep(sentence: str) -> bool:
        comparison = _COMPARISON.search(sentence)
        if sentence.strip() == caveat or not comparison:
            return True
        warning = _CAUTION.search(sentence.replace("’", "'"))
        if (warning and warning.start() < comparison.start()
                and not re.search(r"\b(?:but|yet|however|although)\b", sentence, re.I)):
            return True
        if re.search(rf"\b(?:{re.escape(current)}|latest|current|so far|in progress)\b", sentence, re.I):
            return False
        if grain == "quarter" and _QUARTER.fullmatch(current):
            ordinal = _QUARTER_NAMES[int(current[1]) - 1]
            if re.search(rf"\b{ordinal}\s+quarter\b", sentence, re.I):
                return False
        if grain == "quarter" and len(set(_QUARTER.findall(sentence.upper()))) >= 2:
            return True
        if grain == "month" and len(set(_MONTH.findall(sentence.upper()))) >= 2:
            return True
        return bool(_CLOSED.search(sentence))

    lines = []
    for line in text.splitlines():
        kept = [s for s in re.split(r"(?<=[.!?])\s+", line) if keep(s)]
        if kept:
            lines.append(" ".join(kept))
    return "\n".join(lines).strip()


def period_headline(text: str, caveat: str, columns: list, rows: list) -> str:
    """Replace a rejected comparison with a single verified, labelled count when available."""
    safe = period_safe_text(text, caveat)
    match = _OPEN_PERIOD.match(caveat or "")
    if safe or not match:
        return safe
    grain, label = match.groups()
    if len(columns) == 2 and re.fullmatch(r"(?:distinct|count)_[a-z_]+", str(columns[1])):
        from pramanyx.sql.periods import parse_period
        values = []
        for row in rows:
            if isinstance(row, dict):
                row = [row.get(c) for c in columns]
            if not isinstance(row, (list, tuple)) or len(row) != 2:
                continue
            period = parse_period(grain, row[0])
            if period and period[2] == label:
                values.append(str(row[1]))
        if len(values) == 1 and re.fullmatch(r"\d{1,20}", values[0]):
            metric = columns[1].removeprefix("count_").replace("_", " ")
            return f"{label} so far — {int(values[0]):,} {metric}."
    return caveat


def period_safe_turn(turn: dict) -> dict:
    """Apply today's presentation rules to a saved answer using its original cutoff.

    The chat parts and the envelope can each be rendered independently. Leave
    the archived report, evidence, and original guard receipts untouched.
    """
    env = turn.get("envelope")
    if not isinstance(env, dict) or turn.get("kind") == "investigation":
        return turn
    warning = partial_period(env.get("caveats"))
    if not warning:
        return turn
    grid = env.get("grid") or {}
    columns = turn.get("columns") or grid.get("columns") or []
    rows = turn.get("rows") or grid.get("rows") or []
    result = {**turn, "envelope": dict(env)}
    for part in (result, result["envelope"]):
        if part.get("headline"):
            part["headline"] = period_headline(part["headline"], warning, columns, rows)
    if env.get("body"):
        result["envelope"]["body"] = period_safe_text(env["body"], warning)
    narrative_data = turn.get("insight")
    if isinstance(narrative_data, dict):
        cleaned = dict(narrative_data)
        for field in ("narrative", "trend"):
            if isinstance(narrative_data.get(field), str):
                cleaned[field] = period_safe_text(narrative_data[field], warning)
        if isinstance(narrative_data.get("anomalies"), list):
            cleaned["anomalies"] = [safe for a in narrative_data["anomalies"]
                                    if isinstance(a, str) and (safe := period_safe_text(a, warning))]
        result["insight"] = cleaned
    return result
