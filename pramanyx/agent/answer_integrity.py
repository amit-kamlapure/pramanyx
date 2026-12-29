"""Keep claims in a quick answer within the evidence its query actually read."""
from __future__ import annotations

import calendar
import re
from collections.abc import Iterable

from pramanyx.agent.question_shape import _ASKS_FOR_FIGURES_RE
from pramanyx.sql.authored_text import _literal_text


def fixed_text_answer(question: str, sql: str, dialect: str = "") -> bool:
    """A message in a SELECT with no input does not answer a request for figures.

    Leave labels beside real measures, table-dependent status checks and
    explicit requests for literal output alone. Invalid SQL belongs to repair.
    """
    if not question or not sql or "'" not in sql:
        return False
    if not (_ASKS_FOR_FIGURES_RE.search(question)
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
    texts = [_literal_text(expr, {}) for expr in tree.expressions]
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
    r"overtook|from\s+[^!?\n]{1,80}\s+to)\b", re.I,
)
_CAUTION = re.compile(
    r"\b(?:cannot|can't|shouldn't|should not|do not|don't|not directly|no evidence of|not evidence of|"
    r"does not|doesn't|no (?:rise|fall|decline|increase|comparison))\b", re.I,
)
_CLOSED = re.compile(r"\b(?:completed|closed|finished) (?:days|weeks|months|quarters|periods)\b", re.I)
_MONTH = re.compile(r"\b(?:" + "|".join(calendar.month_name[1:]) + r")\b", re.I)
_QUARTER = re.compile(r"\bQ[1-4]\b", re.I)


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
