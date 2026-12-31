"""Confirm a sum of cited distinct counts against a measured rollup of the same groups.

Distinct counts generally overlap. A second result can establish that they didn't
for this breakdown, without making its other cells evidence for the answer.
"""
from __future__ import annotations

import re
from itertools import islice
from typing import Iterable

from sqlglot import exp, parse_one
from sqlglot.optimizer.pushdown_projections import pushdown_projections
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.simplify import simplify

_MAX_FINDINGS = 32
_MAX_ROWS = 50  # the investigation's stored preview, including the grand total
_MAX_COLUMNS = 24
_MAX_SQL_CHARS = 8192


def _query(finding: dict, total_label: str | None) -> exp.Select | None:
    """Compare the actual grouped count queries, including their sources and filters.

    Accept a single grouping key and a plain COUNT(DISTINCT ...) projection.
    The confirming query must also compute the empty grouping set, explicitly
    identified by GROUPING(key). A category named 'Total' proves nothing.
    """
    query = parse_one(finding["sql"])
    if not isinstance(query, exp.Select) or query.find(exp.Limit, exp.Offset, exp.Having, exp.Qualify):
        return None
    query.set("order", None)
    # Allow a final SELECT * FROM last_cte ORDER BY ... and no other transformation.
    if query.ctes and query.named_selects == ["*"]:
        cte = query.ctes[-1]
        prefix = query.args["with_"]
        query.set("with_", None)
        if query != exp.select("*").from_(cte.alias) or not isinstance(cte.this, exp.Select):
            return None
        query = cte.this
        if query.ctes or cte.alias_column_names:
            return None
        prefix.set("expressions", prefix.expressions[:-1])
        if prefix.expressions:
            query.set("with_", prefix)
        query.set("order", None)
    if query.named_selects != finding["columns"]:
        return None
    key = query.expressions[0].unalias()
    group = query.args.get("group")
    if total_label is not None:
        if not isinstance(key, exp.Case) or not isinstance(key.args.get("default"), exp.Column):
            return None
        column = key.args["default"]
        flag = exp.Grouping(expressions=[column.copy()]).eq(1)
        if key != exp.case().when(flag, exp.Literal.string(total_label)).else_(column):
            return None
        key = column
        sets = [exp.Group(grouping_sets=[exp.GroupingSets(expressions=[term, exp.Tuple()])])
                for term in (key.copy(), exp.Paren(this=key.copy()))]
        if group not in [*sets, exp.Group(rollup=[exp.Rollup(expressions=[key.copy()])])]:
            return None
    elif not isinstance(key, exp.Column) or group != exp.Group(expressions=[key.copy()]):
        return None

    counts = [e for e in query.expressions[1:] if isinstance(e.unalias(), exp.Count)
              and isinstance(e.unalias().this, exp.Distinct)]
    if not counts:
        return None
    query.set("expressions", [key, *counts])
    query.set("group", exp.Group(expressions=[key.copy()]))
    # Ignore unused CTE columns (including ones brought in by *) and normalize
    # equivalent predicates such as BETWEEN and paired inclusive comparisons.
    return simplify(pushdown_projections(qualify(query, validate_qualify_columns=False, identify=False)))


def _complete(f: dict) -> bool:
    rows, columns = f.get("rows") or [], f.get("columns") or []
    sql = f.get("sql") or ""
    if not f.get("finding_id") or any(f.get(k) for k in (
            "error", "truncated", "trust_caveat", "caveats", "not_the_declared_measure")):
        return False
    return (len(sql) <= _MAX_SQL_CHARS and "distinct" in sql.lower()
            and 2 <= len(rows) <= _MAX_ROWS and f.get("row_count") == len(rows)
            and 2 <= len(columns) <= _MAX_COLUMNS and len(set(columns)) == len(columns)
            and all(len(row) == len(columns) and row[0] is not None for row in rows)
            and len({row[0] for row in rows}) == len(rows))


def _matching_total(detail: dict, other: dict) -> list | None:
    """All cited cells must repeat under their own group, in any row order."""
    if len(other["rows"]) != len(detail["rows"]) + 1:
        return None
    measures = detail["columns"][1:]
    if not set(measures).issubset(other["columns"][1:]):
        return None
    indices = [other["columns"].index(c) for c in measures]
    rows = {r[0]: r for r in other["rows"]}
    for key, *values in detail["rows"]:
        row = rows.pop(key, None)
        if row is None or [row[i] for i in indices] != values:
            return None
    total = next(iter(rows.values()))
    return [total[0], *(total[i] for i in indices)]


def reconciled_counts(findings: Iterable[dict], cited_ids: set[str]) -> set[tuple[str, str]]:
    """Return only (count, measure) pairs recomputed from complete cited rows.

    Bound the search to one small turn. Never choose between conflicting rollups.
    """
    candidates = list(islice(findings, _MAX_FINDINGS + 1))
    if not cited_ids or len(candidates) > _MAX_FINDINGS:
        return set()
    complete = [f for f in candidates if _complete(f)]
    if len({str(f["finding_id"]) for f in complete}) != len(complete):
        return set()
    others = [f for f in complete if str(f["finding_id"]) not in cited_ids]
    verified = set()
    queries = {}
    for detail in complete:
        if str(detail["finding_id"]) not in cited_ids:
            continue
        matches = [(other, row) for other in others
                   if (row := _matching_total(detail, other)) is not None and isinstance(row[0], str)]
        if not matches:
            continue
        query = _query(detail, None)
        if query is None:
            continue
        totals = []
        for other, row in matches:
            key = (other["finding_id"], row[0])
            if key not in queries:
                queries[key] = _query(other, row[0])
            if query == queries[key]:
                totals.append(row)
        if not totals:
            continue
        for count in query.expressions[1:]:
            name = count.alias
            if name not in detail["columns"][1:]:
                continue
            i = detail["columns"].index(name)
            cells = [str(row[i]) for row in detail["rows"]]
            if all(re.fullmatch(r"[0-9]{1,20}", cell) for cell in cells):
                value = str(sum(map(int, cells)))
                if all(str(row[i]) == value for row in totals):
                    verified.add((value, name.replace("_", " ")))
    return verified
