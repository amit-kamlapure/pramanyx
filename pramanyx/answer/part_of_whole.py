"""A one-figure answer that is a part of a whole says its share of the whole.

"How many orders were cancelled in fiscal year 2025?" — the platform said 801; the plain model said 801 and that it is
about 4% of the year's orders (LuxExperience, the Answer Pairs of 2026-11-30). The share is what makes the count
readable, and the statement that counted the part already holds the whole: the same statement without the condition
that picks the part. So the whole is DERIVED from the statement by code — one small query more, only for this shape —
never asked of the model, whose rule is one column for a "how many" (`agent.prompts.ANSWER_SHAPE_RULES`).

What counts as the part is narrow on purpose:

* the statement is one SELECT returning one COUNT or SUM, grouped by nothing;
* a condition is the part only when it SELECTS (``=``, ``IN``, ``LIKE`` or a bare true/false column) on a column that
  is neither a time nor an identifier, AND the question names its value ("cancelled" for ``status = 'Cancelled'``) —
  so a declared filter the executor wrote in (`status IN ('Complete', 'Shipped')` for revenue), a period, or an
  exclusion (``<>``, ``NOT IN``) is the whole's too, and stays;
* the whole is run through the same door as the part, so the same declared rules and access apply.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

_TIME = re.compile(r"(date|time|_at$|_on$|year|month|quarter|week|day|period|^fy|fiscal|_ts$)", re.I)
_IDENT = re.compile(r"(^id$|_id$|_key$|_code$|^uuid|_uuid$|_number$|_no$)", re.I)


@dataclass
class Whole:
    sql: str                 # the statement without the conditions that pick the part
    columns: list[str]       # the columns of the conditions taken off, as the reader should hear them
    counts: bool             # a COUNT (a number of things) rather than a SUM (an amount)
    noun: str                # what is counted, from the table read ("orders"); "" when the statement joins


def _conjuncts(node) -> list:
    from sqlglot import exp
    if isinstance(node, exp.And):
        return _conjuncts(node.left) + _conjuncts(node.right)
    if isinstance(node, exp.Paren):
        return _conjuncts(node.this)
    return [node]


def _values(cond) -> tuple[Optional[str], list[str]]:
    """The column a selecting condition is on and the values it selects, or (None, []) when it is not one."""
    from sqlglot import exp
    if isinstance(cond, (exp.EQ, exp.Like, exp.ILike)):
        col, lit = (cond.left, cond.right) if isinstance(cond.left, exp.Column) else (cond.right, cond.left)
        if isinstance(col, exp.Column) and isinstance(lit, exp.Literal):
            return col.name, [str(lit.this)]
    if isinstance(cond, exp.In) and isinstance(cond.this, exp.Column):
        vals = [str(v.this) for v in cond.expressions if isinstance(v, exp.Literal)]
        if vals and len(vals) == len(cond.expressions):
            return cond.this.name, vals
    if isinstance(cond, exp.Column):                         # WHERE is_vip
        return cond.name, [cond.name]
    if isinstance(cond, exp.EQ) and isinstance(cond.left, exp.Column) and isinstance(cond.right, exp.Boolean):
        return cond.left.name, [cond.left.name]
    return None, []


def value_named(value: str, question: str) -> bool:
    """Whether the question names a condition's value: every word of it (three letters or more) is in the question, or
    its stem is ("cancelled" for ``'Cancelled'``, "return" for ``'Returned'``)."""
    words = [w for w in re.split(r"[^a-z0-9]+", value.lower().replace("_", " ")) if len(w) >= 3]
    q = question.lower()
    return bool(words) and all(w in q or (w.endswith("ed") and w[:-2] in q) for w in words)


#: "not returned", "excluding cancelled", "other than complete": a value the question names to leave it out.
_LEFT_OUT = r"\b(?:not|non|excluding|exclude|except|without|other\s+than|besides|apart\s+from)\W+(?:\w+\W+){0,2}"


def conditions_named(sql: str, question: str, dialect: str = "") -> list[tuple[str, list[str], str]]:
    """The conditions of a statement that select what the question itself asks for — ``status = 'Returned'`` for "how
    many order items were returned" — as ``(column, values, the condition as written)``. The same rule the part of a
    whole is found by (`value_named`, a selecting condition on a column that is neither a time nor an identifier); a
    value the question names only to leave out ("not returned") is not one. [] when the statement cannot be read."""
    try:
        import sqlglot
        from sqlglot import exp
        tree = sqlglot.parse_one(sql, read=dialect or None)
    except Exception:  # noqa: BLE001 — a statement this reader cannot parse names nothing here
        return []
    q = " ".join(question.lower().split())
    out: list[tuple[str, list[str], str]] = []
    for sel in tree.find_all(exp.Select):
        where = sel.args.get("where")
        if where is None:
            continue
        for cond in _conjuncts(where.this):
            col, vals = _values(cond)
            if not col or _TIME.search(col) or _IDENT.search(col):
                continue
            named = [v for v in vals if value_named(v, question) and not any(
                re.search(_LEFT_OUT + re.escape(w[:-2] if w.endswith("ed") and w not in q else w), q)
                for w in re.split(r"[^a-z0-9]+", v.lower().replace("_", " ")) if len(w) >= 3)]
            if named:
                out.append((col, named, cond.sql(dialect=dialect or None)))
    return out


def whole_of(sql: str, question: str, dialect: str = "duckdb") -> Optional[Whole]:
    """The statement that counts the whole a one-figure answer is part of, or None when the answer is not one."""
    try:
        import sqlglot
        from sqlglot import exp
        tree = sqlglot.parse_one(sql, read=dialect)
    except Exception:  # noqa: BLE001 — a statement this reader cannot parse has no whole it can derive
        return None
    if not isinstance(tree, exp.Select) or tree.args.get("group") or tree.args.get("having") or tree.args.get("with"):
        return None
    if len(tree.expressions) != 1:
        return None
    agg = tree.expressions[0].unalias()
    if not isinstance(agg, (exp.Count, exp.Sum)) or agg.find(exp.Window):
        return None
    where = tree.args.get("where")
    if where is None:
        return None
    keep, taken = [], []
    for cond in _conjuncts(where.this):
        col, vals = _values(cond)
        if col and not _TIME.search(col) and not _IDENT.search(col) and any(value_named(v, question) for v in vals):
            taken.append(col)
        else:
            keep.append(cond)
    if not taken:
        return None
    whole = tree.copy()
    if keep:
        cond = keep[0]
        for c in keep[1:]:
            cond = exp.and_(cond, c)
        whole.set("where", exp.Where(this=cond))
    else:
        whole.set("where", None)
    tables = list(tree.find_all(exp.Table))
    noun = tables[0].name.replace("_", " ") if len(tables) == 1 else ""
    return Whole(sql=whole.sql(dialect=dialect), columns=list(dict.fromkeys(c.replace("_", " ") for c in taken)),
                 counts=isinstance(agg, exp.Count), noun=noun)


def _number(v) -> Optional[float]:
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def share_said(part, whole_value, whole: Whole) -> str:
    """The sentence under the figure: "That is 4.0% of all 19,901 orders, every status included." — '' when the two
    figures cannot make a share (no whole, a whole of zero, a part larger than its whole), and when the whole is no
    larger than its part: another kept condition still picked the same rows (a period bound on `returned_at` for
    "returned"), so the whole did not widen, and "100.0% of all 916" would say something false (audit 2026-12-10)."""
    p, w = _number(part), _number(whole_value)
    if p is None or w is None or w <= 0 or p < 0 or p >= w:
        return ""
    share = 100.0 * p / w
    pct = f"{share:.1f}%" if share >= 0.1 else "under 0.1%"
    every = " and ".join(whole.columns)
    if whole.counts:
        figure = f"{int(round(w)):,}" if float(w).is_integer() else f"{w:,.2f}"
        what = f"all {figure} {whole.noun}".rstrip() if whole.noun else f"all {figure}"
    else:
        what = f"the {w:,.2f} total"
    return f"That is {pct} of {what}, every {every} included."
