"""Text a model wrote into its own statement is not data (2026-12-08).

A statement selected ``'Figures for November 10–30 are provisional.' AS note`` beside its counts; the rows came back
with that sentence in every one, the source table showed a ``Note`` column, and the narrative reported "the results
flag figures for November 10–30 as provisional" — the model's own remark, quoted back as if the warehouse had said it.

A column whose value, in every branch of the statement's outermost select, is a string the statement itself spells
out — and which reads as prose, three words or more — carries nothing the data holds. It is taken out of the rows
before anything reads them, and said: on the receipt, and to the model that wrote it. A short label a statement uses
to tell its branches apart (``'this month' AS period``) is how a comparison is written, and stays.
"""
from __future__ import annotations

from typing import Optional


def _prose(text: str) -> bool:
    words = [w for w in str(text or "").split() if any(ch.isalpha() for ch in w)]
    return len(words) >= 3 and len(str(text)) >= 15


def _literal_text(node, aliases: dict, depth: int = 0) -> Optional[str]:
    """The string ``node`` spells out, "" for a bare NULL, None when it reads anything stored."""
    from sqlglot import exp
    while isinstance(node, (exp.Paren, exp.Cast, exp.TryCast, exp.Alias)):
        node = node.this
    if isinstance(node, exp.Literal):
        return str(node.this) if node.is_string else None
    if isinstance(node, exp.Null):
        return ""
    if isinstance(node, exp.Concat) or isinstance(node, exp.DPipe):
        parts = [_literal_text(p, aliases, depth) for p in (node.expressions or [node.this, node.expression])]
        return " ".join(p for p in parts if p) if all(p is not None for p in parts) else None
    if isinstance(node, exp.Column) and not node.table and depth < 3:
        inner = aliases.get(node.name.lower())
        if inner is not None:
            return _literal_text(inner, aliases, depth + 1)
    return None


def placeholder_columns(sql: str, dialect: Optional[str] = None) -> Optional[list[str]]:
    """Named NULL projections in a generated answer, distinct from actual missing data.

    Leave set operations, conditional expressions and aggregates alone. An outer
    SELECT that directly assigns NULL to a field has never read that field.
    None indicates an unsupported statement, distinct from a clear check.
    """
    if "null" not in (sql or "").lower():
        return []
    import sqlglot
    from sqlglot import exp
    from sqlglot.errors import SqlglotError

    try:
        tree = sqlglot.parse_one(sql, read=dialect or None)
    except (SqlglotError, ValueError):
        return None
    if not isinstance(tree, exp.Select):
        return None
    names = []
    for item in tree.expressions:
        if not isinstance(item, exp.Alias):
            continue
        node = item.this
        while isinstance(node, (exp.Cast, exp.Paren)):
            node = node.this
        if isinstance(node, exp.Null):
            names.append(item.alias)
    return names


def authored_columns(sql: str, dialect: str = "") -> list[str]:
    """The output columns of ``sql`` that are prose the statement wrote itself — in every branch a spelled-out string
    (or NULL), at least one of them a sentence. [] when the statement cannot be read (nothing is ever dropped on a
    guess)."""
    if not sql or "'" not in sql:
        return []
    try:
        import sqlglot
        from sqlglot import exp
        tree = sqlglot.parse_one(sql, read=dialect or None)
    except Exception:  # noqa: BLE001
        return []
    aliases: dict = {}
    for a in tree.find_all(exp.Alias):
        if a.alias and isinstance(a.this, (exp.Literal, exp.Null, exp.Cast, exp.Concat, exp.DPipe, exp.Paren)):
            aliases.setdefault(a.alias.lower(), a.this)

    def leaves(node) -> list:
        if isinstance(node, exp.Subquery):
            return leaves(node.this)
        if isinstance(node, (exp.Union, exp.Intersect, exp.Except)):
            return leaves(node.this) + leaves(node.expression)
        return [node] if isinstance(node, exp.Select) else []

    selects = leaves(tree)
    if not selects or any(len(s.expressions) != len(selects[0].expressions) for s in selects):
        return []
    out: list[str] = []
    for i, first in enumerate(selects[0].expressions):
        if isinstance(first, exp.Star):
            return []
        name = first.alias_or_name
        texts = [_literal_text(s.expressions[i], aliases) for s in selects]
        if name and all(t is not None for t in texts) and any(_prose(t) for t in texts):
            out.append(name)
    return out


def without(columns: list, rows: list, names: list[str]) -> tuple[list, list]:
    """``columns`` and ``rows`` with the named columns taken out (names compared without case)."""
    drop = {str(n).lower() for n in names}
    keep = [i for i, c in enumerate(columns or []) if str(c).lower() not in drop]
    if len(keep) == len(columns or []) or not keep:
        return list(columns or []), list(rows or [])
    return [columns[i] for i in keep], [[r[i] for i in keep if i < len(r)] for r in rows or []]


def said(names: list[str]) -> str:
    cols = ", ".join(f"“{n}”" for n in names)
    return (f"The column{'s' if len(names) > 1 else ''} {cols} held text written into the statement itself, not "
            f"anything the data says, and {'were' if len(names) > 1 else 'was'} left out of the result.")
