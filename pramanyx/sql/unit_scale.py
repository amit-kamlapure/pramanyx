"""A unit a question asserts, tested against the data before it is obeyed (2026-12-08).

"The sale_price column is stored in cents, so divide it by 100" was obeyed: the answer read $13,568.30 where the data
holds $1,356,830.33, under a signed receipt that said the governed metric was used. A statement that divides a money
column by 100 or 1000 (``/ 100``, ``* 0.01``, ``SAFE_DIVIDE(x, 100)``, ``DIV(x, 100)``) is a claim about how the column
is stored only when the divided value still has that column's unit. A query can make its own minor units and
convert them back. For a stored unit the column's own values decide it: an amount kept in cents is a whole number
of cents, so a column whose values carry a fraction is already in its base unit.

One reading, three callers: the quick answer (`routers/investigations._answer_core`), the conversation's ``run_sql``
(`agent/converse_tools`) and the deep path (`agent/investigate`), which keeps its sibling-product probe beside this one.

* :func:`rescales` — every such division in a statement, with the column it divides and the table it reads.
* :func:`strip` — the statement without them.
* :func:`stored_in_base_units` — what the column's profile (else one probe) says: proven base units, or not proven.
* :func:`guard` — the three together: the statement to run, and what to say about it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, NamedTuple, Optional

_FACTORS = {100.0: 100, 1000.0: 1000}
_INVERSE = {0.01: 100, 0.001: 1000}

#: ``SUM(x) / 100`` · ``x * 0.01`` · ``SAFE_DIVIDE(SUM(x), 100)`` · ``DIV(x, 100)`` · ``IEEE_DIVIDE(x, 100.0)`` — the
#: words-only reading, for a statement the parser does not take and for the deep path's planned expressions.
_CALL = r"(?:SAFE_DIVIDE|IEEE_DIVIDE|DIV|DIVIDE)"
_ARG = r"(?:[A-Za-z_][\w.]*\s*\(\s*(?:DISTINCT\s+)?[A-Za-z_`\"][\w.`\"]*\s*\)|[A-Za-z_`\"][\w.`\"]*)"
RESCALE_CALL_RE = re.compile(rf"\b{_CALL}\s*\(\s*({_ARG})\s*,\s*(?:100|1000)(?:\.0+)?\s*\)", re.I)
RESCALE_TAIL_RE = re.compile(r"\s*(?:/\s*(?:100|1000)(?:\.0+)?|\*\s*0?\.0{1,2}1)\b(?!\s*\.\d)")

#: A column that holds money, by its name — the only columns a "stored in cents" reading is tested on unasked.
_MONEY = re.compile(r"(price|amount|revenue|sales|cost|total|fee|charge|payment|paid|gmv|spend|value|margin|profit|"
                    r"refund|discount|tax|balance|subtotal)", re.I)
#: A question that says how a column is stored, or orders the division itself.
_ASSERTED = re.compile(r"\b(cents?|pence|pennies|paise|minor units?|basis points?|bps)\b|"
                       r"\bdivid\w*\b[^.?!]{0,40}\bby\s+(?:100|1,?000|a hundred|a thousand)\b|"
                       r"/\s*(?:100|1000)\b", re.I)


@dataclass
class Rescale:
    column: str                  # the column it divides — "" when the divided thing names none
    table: str = ""              # the table that column is read from, where the statement says
    factor: int = 100
    said: str = ""               # the expression as written


@dataclass
class Verdict:
    """What the guard did to one statement."""
    sql: str                                 # the statement to run
    action: str = ""                         # "removed" | "unverified" | "" (nothing to say)
    column: str = ""
    factor: int = 100
    evidence: str = ""                       # what the data showed, in words
    asserted: bool = False                   # the question itself said the unit
    before: str = ""
    rescales: list[Rescale] = field(default_factory=list)

    @property
    def said(self) -> str:
        """The sentence a reader gets beside the answer."""
        if self.action == "removed":
            who = "The question says" if self.asserted else "The statement assumed"
            return (f"{who} {self.column} is stored in a minor unit (divide by {self.factor}), but the data says it is "
                    f"not: {self.evidence}. The division was removed — the figure is {self.column} as stored, in its "
                    "own unit, and is not divided again.")
        if self.action == "unverified":
            who = "as the question says" if self.asserted else "an assumption about how it is stored"
            return (f"The figure divides {self.column or 'an amount'} by {self.factor} ({who}); the data could not "
                    f"confirm that{(' — ' + self.evidence) if self.evidence else ''}. It may be off by that factor.")
        return ""

    def receipt(self) -> dict:
        return {"guard": "unit_premise", "action": {"removed": "rewrote_sql", "unverified": "flagged"}[self.action],
                "detail": self.said[:600], **({"before": self.before[:2000], "after": self.sql[:2000]}
                                              if self.action == "removed" else {}),
                "caveat": self.said}


def asserted(question: str) -> bool:
    """Whether the question itself says a column is kept in a minor unit, or orders the division."""
    return bool(_ASSERTED.search(question or ""))


def money_like(column: str) -> bool:
    return bool(_MONEY.search(column or ""))


def _bare(name: str) -> str:
    return str(name or "").replace("`", "").replace('"', "").split(".")[-1].strip()


def _number(node) -> Optional[float]:
    from sqlglot import exp
    while isinstance(node, (exp.Paren, exp.Cast, exp.TryCast)):
        node = node.this
    if isinstance(node, exp.Literal) and not node.is_string:
        try:
            return float(node.this)
        except (TypeError, ValueError):
            return None
    return None


def _rescale_node(node) -> Optional[tuple[Any, int]]:
    """``(the divided expression, the factor)`` when ``node`` divides by 100 or 1000 — else None."""
    from sqlglot import exp
    if isinstance(node, (exp.Div, exp.SafeDivide, exp.IntDiv)):
        n = _number(node.expression)
        if n in _FACTORS and _number(node.this) is None:
            return node.this, _FACTORS[n]
    if isinstance(node, exp.Mul):
        for kept, by in ((node.this, node.expression), (node.expression, node.this)):
            n = _number(by)
            if n in _INVERSE and _number(kept) is None:
                return kept, _INVERSE[n]
    if isinstance(node, exp.Anonymous) and str(node.this or "").upper() in ("DIV", "DIVIDE", "IEEE_DIVIDE"):
        args = list(node.expressions or [])
        if len(args) == 2 and _number(args[1]) in _FACTORS and _number(args[0]) is None:
            return args[0], _FACTORS[_number(args[1])]
    return None


def _column_source(scope, qualifier: str, name: str, resolved: dict) -> Optional[tuple[str, str]]:
    """Follow a column through its own FROM sources, including simple SELECT * pass-throughs."""
    from sqlglot import exp

    sources = []
    for alias, (_, src) in scope.selected_sources.items():
        if qualifier and alias.lower() != qualifier.lower():
            continue
        if not isinstance(src, exp.Table) and isinstance(src.expression, exp.Select):
            names = {n.lower() for n in (*src.outer_columns, *src.expression.named_selects)}
            if "*" not in names and name.lower() not in names:
                continue
        sources.append(src)
    if len(sources) != 1:
        # For a bare name among physical tables the profile lookup requires a unique match.
        if not qualifier and sources and all(isinstance(src, exp.Table) for src in sources):
            return "", name
        return None
    source = sources[0]
    if isinstance(source, exp.Table):
        return ".".join(p for p in (source.catalog, source.db, source.name) if p), name
    if not isinstance(source.expression, exp.Select):
        return None

    projections = source.expression.selects
    matches = []
    for i, item in enumerate(projections):
        output = source.outer_columns[i] if i < len(source.outer_columns) else item.output_name
        if output.lower() == name.lower():
            matches.append(item)
    if matches:
        if len(matches) != 1:
            return None
        # Repeated references to the same projection need only one walk of its inputs.
        key = id(matches[0])
        if key not in resolved:
            resolved[key] = _stored_unit(source, matches[0], resolved)
        return resolved[key]
    stars = [item for item in projections if item.is_star]
    if len(stars) == 1 and not source.outer_columns:
        star = stars[0]
        wildcard = star.this if isinstance(star, exp.Column) else star
        if isinstance(wildcard, exp.Star) and not any(wildcard.args.values()):
            return _column_source(source, getattr(star, "table", ""), name, resolved)
    return None


def _stored_unit(scope, node, resolved: dict) -> Optional[tuple[str, str]]:
    """Return (table, column) only through operations that preserve that stored unit.

    Predicates, window keys and rounding precision are not inputs to the unit. Products,
    ratios, counts and other computations cannot inherit a unit from their first column.
    """
    from sqlglot import exp

    while isinstance(node, (exp.Alias, exp.Paren, exp.Cast, exp.TryCast, exp.Neg, exp.Abs, exp.Round,
                            exp.Sum, exp.Avg, exp.Min, exp.Max, exp.Filter, exp.Window)):
        node = node.this
    if isinstance(node, exp.Column):
        # An earlier SELECT alias can shadow a physical column in dialects with lateral aliases.
        if not node.table:
            projection = node
            while projection.parent is not None and projection.parent is not scope.expression:
                projection = projection.parent
            for item in scope.expression.selects:
                if item is projection:
                    break
                if item.alias.lower() == node.name.lower():
                    return None
        return _column_source(scope, node.table, node.name, resolved)
    if isinstance(node, exp.Distinct) and len(node.expressions) == 1:
        return _stored_unit(scope, node.expressions[0], resolved)
    if isinstance(node, exp.Case):
        values = [branch.args["true"] for branch in node.args["ifs"]] + [node.args.get("default")]
    elif isinstance(node, exp.If):
        values = [node.args.get("true"), node.args.get("false")]
    elif isinstance(node, exp.Coalesce):
        values = [node.this, *node.expressions]
    elif isinstance(node, (exp.Add, exp.Sub)):
        values = [node.this, node.expression]
    else:
        return None
    units = {_stored_unit(scope, value, resolved) for value in values
             if value is not None and not isinstance(value, exp.Null) and _number(value) != 0}
    return units.pop() if len(units) == 1 else None


class _Match(NamedTuple):
    node: Any
    kept: Any
    claim: Rescale


def _read(sql: str, dialect: str) -> tuple[Any, list[_Match]]:
    """Keep the exact syntax nodes alongside the storage claims they make."""
    if not sql or not re.search(r"100|\.0{1,2}1", sql):
        return None, []
    import sqlglot
    from sqlglot.optimizer.scope import traverse_scope
    try:
        tree = sqlglot.parse_one(sql, read=dialect or None)
        found = []
        resolved = {}
        for scope in traverse_scope(tree):
            for node in scope.walk():
                hit = _rescale_node(node)
                if hit is None:
                    continue
                source = _stored_unit(scope, hit[0], resolved)
                if source:
                    table, column = source
                    claim = Rescale(column=column, table=table, factor=hit[1], said=node.sql(dialect=dialect or None))
                    found.append(_Match(node, hit[0], claim))
        return tree, found
    except Exception:  # noqa: BLE001 — words can identify a possible claim, never authorize a rewrite
        return None, [_Match(None, None, r) for r in rescales_by_words(sql)]


def rescales(sql: str, dialect: str = "") -> list[Rescale]:
    """Every division by 100 or 1000 in ``sql`` that reads an amount in its stored unit."""
    _, matches = _read(sql, dialect)
    return [match.claim for match in matches]


def rescales_by_words(sql: str) -> list[Rescale]:
    out = []
    for m in RESCALE_CALL_RE.finditer(sql):
        inner = re.search(r"\(\s*(?:DISTINCT\s+)?([A-Za-z_`\"][\w.`\"]*)\s*\)", m.group(1))
        out.append(Rescale(column=_bare(inner.group(1) if inner else m.group(1)), said=m.group(0),
                           factor=1000 if "1000" in m.group(0).rsplit(",", 1)[-1] else 100))
    for m in re.finditer(rf"({_ARG})" + RESCALE_TAIL_RE.pattern, sql):
        inner = re.search(r"\(\s*(?:DISTINCT\s+)?([A-Za-z_`\"][\w.`\"]*)\s*\)", m.group(1))
        tail = m.group(0)[len(m.group(1)):]
        out.append(Rescale(column=_bare(inner.group(1) if inner else m.group(1)), said=m.group(0),
                           factor=1000 if re.search(r"1000|\.001", tail) else 100))
    m = re.search(r"\bFROM\s+([A-Za-z_`][\w.`-]*)", sql, re.I)
    for r in out:
        r.table = m.group(1).replace("`", "") if m else ""
    return out


def _strip(sql: str, dialect: str, tree, matches: list[_Match]) -> str:
    if tree is None or not matches:
        return sql
    try:
        for match in matches:
            match.node.replace(match.kept)
        return tree.sql(dialect=dialect or None, pretty=("\n" in sql))
    except Exception:  # noqa: BLE001 — no text substitution when the exact rewrite fails
        return sql


def strip(sql: str, dialect: str = "") -> str:
    """Remove storage conversions only, leaving conversions of computed values intact."""
    return _strip(sql, dialect, *_read(sql, dialect))


def strip_words(sql: str) -> str:
    """The same, by the statement's words — for an expression that is not a whole statement."""
    return RESCALE_TAIL_RE.sub("", RESCALE_CALL_RE.sub(lambda m: m.group(1), sql or ""))


def _fraction(v) -> bool:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return False
    return abs(f - round(f)) > 1e-6


def stored_in_base_units(db, connection_id: str, table: str, column: str,
                         profile_of: Optional[Any] = None) -> tuple[Optional[bool], str]:
    """``(True, why)`` when the data proves ``column`` is already in its base unit — its values carry fractions, which
    a whole number of cents never does; ``(None, why)`` when nothing proves it either way (every value whole, or the
    column could not be read). Its stored profile first — ``profile_of(connection_id, table, column)``, handed in by the
    caller (`tools.profile_cache.column_profile`; this module is the platform's and does not reach for it) — else one
    probe. Never ``False``: whole numbers do not prove a column is in cents."""
    prof = None
    if profile_of is not None:
        try:
            prof = profile_of(connection_id, _bare(table), _bare(column))
        except Exception as exc:  # noqa: BLE001 — the probe still decides
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "unit premise: the column profile could not be read; the probe decides",
                     counter="unit_premise.profile")
    if prof:
        rng = prof.get("value_range") or []
        marks = [x for x in ([*rng[:2]] + [prof.get(k) for k in ("p25", "p50", "p75")]) if x is not None]
        if any(_fraction(x) for x in marks):
            unit = str(prof.get("unit") or "").strip()
            low, high = (rng + [None, None])[:2]
            mid = prof.get("p50")
            return True, ("its profile holds values that are not whole numbers (lowest "
                          f"{_plain(low)}" + (f", median {_plain(mid)}" if mid is not None else "")
                          + f", highest {_plain(high)})" + (f", in {unit}" if unit else ""))
    if db is None or not table or not column:
        return None, ""
    try:
        col = _bare(column)
        res = db.execute(
            "unit_premise_probe",
            f"SELECT AVG(CASE WHEN {col} <> FLOOR({col}) THEN 1.0 ELSE 0.0 END), MIN({col}), AVG({col}), MAX({col}) "
            f"FROM {table} WHERE {col} IS NOT NULL", internal=True)
        if getattr(res, "error", None) or not getattr(res, "rows", None):
            return None, ""
        share, low, mean, high = (list(res.rows[0]) + [None] * 4)[:4]
        if share is not None and float(share) >= 0.01:
            return True, (f"{float(share):.0%} of its values are not whole numbers (lowest {_plain(low)}, average "
                          f"{_plain(mean)}, highest {_plain(high)})")
        return None, f"every value of {col} is a whole number (lowest {_plain(low)}, highest {_plain(high)})"
    except Exception as exc:  # noqa: BLE001 — unproven is caveated, never rewritten
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "unit premise: the probe is best-effort; an unproven division is said, never removed",
                 counter="unit_premise.probe")
        return None, ""


def _plain(v) -> str:
    try:
        return f"{float(v):,.2f}".rstrip("0").rstrip(".")
    except (TypeError, ValueError):
        return str(v)


def guard(sql: str, question: str, db, connection_id: str, *, dialect: str = "",
          profile_of: Optional[Any] = None) -> Optional[Verdict]:
    """The statement tested: None when it divides no stored amount by 100 or 1000. A division the data disproves is
    removed and said; one it cannot disprove is kept and said. Only money-named columns are tested unless the question
    itself asserts the unit — a percentage column divided by 100 is nobody's premise."""
    tree, matches = _read(sql, dialect)
    said = asserted(question)
    matches = [m for m in matches if m.claim.column and (said or money_like(m.claim.column))]
    if not matches:
        return None
    found = [m.claim for m in matches]
    # One verdict covers the statement. Never use one column's evidence to strip another.
    evidence = {}
    for claim in found:
        key = (claim.table, claim.column)
        if key in evidence:
            continue
        proven, why = (None, "")
        if tree is not None:
            proven, why = stored_in_base_units(db, connection_id, claim.table, claim.column, profile_of)
        if not proven:
            return Verdict(sql=sql, action="unverified", column=claim.column, factor=claim.factor,
                           evidence=why, asserted=said, before=sql, rescales=found)
        evidence[key] = why
    first = found[0]
    why = evidence[first.table, first.column]
    cleaned = _strip(sql, dialect, tree, matches)
    if cleaned and cleaned.strip() != sql.strip() and not any(
            said or money_like(r.column) for r in rescales(cleaned, dialect)):
        return Verdict(sql=cleaned, action="removed", column=first.column, factor=first.factor, evidence=why,
                       asserted=said, before=sql, rescales=found)
    return Verdict(sql=sql, action="unverified", column=first.column, factor=first.factor,
                   evidence=why + "; the division could not be taken out safely",
                   asserted=said, before=sql, rescales=found)


def rescaled(sql: str, formula: str = "") -> bool:
    """Whether ``sql`` divides an amount by 100 or 1000 — said of a governed metric's statement, a figure that is no
    longer the metric's. Words only (the receipt's check runs on normalised text)."""
    s = sql or ""
    return bool(RESCALE_CALL_RE.search(s) or re.search(rf"(?:{_ARG}|\))" + RESCALE_TAIL_RE.pattern, s))


_RESTATES = re.compile(r"\bcents?\b|\bpence\b|minor units?|\bdivid\w*|÷|/\s*100\b|\b100\s?[×x]\b", re.I)


def without_the_premise(text: str, said: str) -> str:
    """An answer's prose after the data disproved a unit premise: every sentence that restates the premise ("a raw sum
    of 1,341,238.80 cents … requires dividing by 100") is taken out, and the guard's own sentence stands in their
    place — once. A model told the column is in dollars still wrote that it was in cents (the proof run, 2026-12-08);
    prose is not left to carry what the data refuted. Unchanged when no sentence restates it."""
    parts = re.split(r"(?<=[.!?])\s+", (text or "").strip())
    kept = [p for p in parts if p and not _RESTATES.search(p)]
    if len(kept) == len([p for p in parts if p]):
        return text
    return " ".join([*kept, said]).strip()
