"""Row-level-security SQL rewrite (Rec 7): AND per-table row filters into a query, deterministically.

Given ``{table: predicate}`` filters (from ``rbac/row_policy.resolve_row_filters``), rewrite every base-table
reference to that table as a filtered subquery — ``FROM orders o`` → ``FROM (SELECT * FROM orders WHERE
<predicate>) AS o`` — so a role physically cannot read rows outside its filter, regardless of the query's
shape (joins, aggregates, nested SELECTs). The alias is preserved so all downstream ``o.col`` references still
resolve. Mirrors the parse → walk/transform → regenerate idiom of ``sql/fanout.py`` / ``sql/identifiers.py``.

Fail-CLOSED by contract: a policy that cannot be applied safely RAISES — the caller (the connection-layer
enforcer) turns that into a blocked query, never a silent unfiltered run. In particular, if a policied table
name collides with a CTE name (the CTE could shadow the real table and slip data past the filter) we raise.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import sqlglot
import sqlglot.expressions as exp


def _policy_tree(sql: str, dialect: str):
    # EXPLAIN can be an opaque Command with the actual query stored as text.
    # Walking its Table nodes would incorrectly conclude that it reads nothing.
    statements = sqlglot.parse(sql, read=dialect, error_level=sqlglot.ErrorLevel.RAISE)
    if len(statements) != 1 or not isinstance(statements[0], exp.Query) or statements[0].find(exp.Command):
        raise PolicyRefused("access policies require a single query whose sources can be checked")
    return statements[0]


def _outer_alias(table: exp.Table):
    alias = table.args.get("alias")
    return alias.copy() if alias else exp.TableAlias(this=table.this.copy())


def inject_row_filters(sql: str, filters: dict[str, str], dialect: str = "duckdb") -> str:
    """Return ``sql`` with each policied base table wrapped in a filtered subquery. No-op when no policied
    table appears. Raises on parse failure or a policied-table/CTE-name collision (fail-closed)."""
    if not filters:
        return sql
    rules = []
    for key, predicate in filters.items():
        parts = [bare_name(p) for p in key.split(".")]
        if not all(parts) or not predicate.strip():
            raise PolicyRefused("invalid row policy")
        rules.append(EntityRule(parts[-1], parts[-2] if len(parts) > 1 else "", predicate=predicate))
    tree = _policy_tree(sql, dialect)

    cte_names = {(c.alias_or_name or "").lower() for c in tree.find_all(exp.CTE)}
    collision = cte_names & {r.table for r in rules}
    if collision:
        # A CTE shadowing a policied table could leak the real table's rows — refuse rather than guess.
        raise ValueError(f"row policy: CTE name collides with a policied table ({', '.join(sorted(collision))})")

    changed = False
    for tbl in reversed(list(tree.find_all(exp.Table))):
        predicates = [r.predicate for r in rules if _matches(tbl, r)]
        if not predicates:
            continue
        if tbl.args.get("pivots") or tbl.args.get("joins"):
            raise PolicyRefused("cannot safely filter a compound table reference")
        bare = tbl.copy()                     # copy (not reuse) so the inner ref has its own nodes
        bare.set("alias", None)               # the alias moves to the wrapping subquery, not the inner table
        sub = sqlglot.select("*").from_(bare).where(*predicates, dialect=dialect).subquery()
        sub.set("alias", _outer_alias(tbl))
        tbl.replace(sub)
        changed = True

    return tree.sql(dialect=dialect) if changed else sql


# ── Arc ED, ED-1 — an entity's declarations applied to the table that backs it ───────────────────────────────────────

@dataclass(frozen=True)
class EntityRule:
    """One entity's declarations as the SQL door applies them to the table that backs it (`ontology/security_sql.py`).

    ``predicate`` is the reader's objects as DuckDB SQL over the alias ``__rp`` (`ontology/security.row_condition`), or
    None when their rows are not restricted. ``masked`` pairs each column the reader may not read with why. ``refused``
    is set when the declarations cannot be applied to raw SQL at all (an entity backed by a query, whose base tables
    hold the rows it restricts): any statement reading the table is refused, with why."""
    table: str                       # the backing table's bare name, lower case
    schema: str = ""                 # its schema or dataset, lower case; "" matches any
    entity: str = ""
    predicate: Optional[str] = None
    masked: tuple = ()               # ((column, why), ...)
    refused: str = ""


class PolicyRefused(ValueError):
    """The statement reads what the reader may not; the message says what and why."""


def bare_name(name: str) -> str:
    return str(name or "").strip().strip('`"[]').lower()


def _matches(table: exp.Table, rule: EntityRule) -> bool:
    """Whether a table reference reads the rule's table. An unqualified reference, or a rule whose backing names no
    schema, matches by name alone: reading too many tables as policied refuses or narrows more than it must, while
    reading too few would leak, so the doubt is resolved toward the policy."""
    if bare_name(table.name) != rule.table:
        return False
    schema = bare_name(table.db)
    return not schema or not rule.schema or schema == rule.schema


def apply_entity_rules(sql: str, rules: list, dialect: str = "duckdb") -> tuple[str, list]:
    """``(sql, applied)``: ``sql`` with every table a rule restricts read through the reader's rows, and the rules
    whose rows were narrowed. Raises `PolicyRefused` when the statement reads a column masked for the reader (a
    ``SELECT *`` over the table included), or a table whose declarations cannot be applied, and on a parse failure or
    a policied table shadowed by a CTE (fail-closed, as `inject_row_filters`). Returns ``sql`` unchanged, as written,
    when no rule's table is read."""
    rules = [r for r in rules if r.masked or r.refused or r.predicate is not None]
    if not rules:
        return sql, []
    tree = _policy_tree(sql, dialect)
    cte_names = {(c.alias_or_name or "").lower() for c in tree.find_all(exp.CTE)}
    shadowed = cte_names & {r.table for r in rules}
    if shadowed:
        raise PolicyRefused(f"a CTE named {', '.join(sorted(shadowed))} shadows a table an object policy restricts")
    hits = [(t, r) for t in list(tree.find_all(exp.Table)) if bare_name(t.name) not in cte_names
            for r in rules if _matches(t, r)]
    if not hits:
        return sql, []
    for _t, r in hits:
        if r.refused:
            raise PolicyRefused(r.refused)
        if r.predicate is not None and not r.predicate.strip():
            raise PolicyRefused("the row policy has no condition")
        if _t.args.get("pivots") or _t.args.get("joins"):
            raise PolicyRefused("cannot safely apply object policies to a compound table reference")
    for t, r in hits:
        if not r.masked:
            continue
        why = dict(r.masked)
        names = {bare_name(t.alias_or_name), bare_name(t.name)}
        first = next(iter(why.values()))
        # A positional rename, whole-row expression or dynamic column list can read a
        # property without ever spelling its name as a Column node.
        if (t.alias_column_names or isinstance(t.parent, exp.Subquery)
                or tree.find(exp.Columns, exp.PositionalColumn)):
            raise PolicyRefused(f"{first} — use explicit column names")
        for join in tree.find_all(exp.Join):
            if join.method == "NATURAL" or any(bare_name(k.name) in why for k in join.args.get("using") or []):
                raise PolicyRefused(f"{first} — the join could read a masked property")
        for col in tree.find_all(exp.Column):
            if isinstance(col.this, exp.Star):
                continue
            name = bare_name(col.name)
            if name in names and (not col.table or bare_name(col.table) == bare_name(t.db)):
                raise PolicyRefused(f"{first} — a whole row could include that property")
            if name in why and (not col.table or bare_name(col.table) in names):
                raise PolicyRefused(f"{why[name]} — a statement that reads it is refused")
        home = t.find_ancestor(exp.Select)
        for star in tree.find_all(exp.Star):
            if isinstance(star.parent, exp.Count) and star.parent.this is star:
                continue
            if isinstance(star.parent, exp.Column):
                reads_table = bare_name(star.parent.table) in names
            else:
                reads_table = star.find_ancestor(exp.Select) is home
            if reads_table:
                raise PolicyRefused(f"{first} — `SELECT *` over {t.name} would read it; name the columns instead")
    # Replace each physical reference exactly once. Two entities can restrict the
    # same table, and replacing a detached node a second time loses the second rule.
    applied = [r for _, r in hits if r.predicate is not None]
    for t in reversed(list(tree.find_all(exp.Table))):
        predicates = [r.predicate for table, r in hits if table is t and r.predicate is not None]
        if not predicates:
            continue
        inner = t.copy()
        inner.set("alias", exp.TableAlias(this=exp.to_identifier("__rp")))
        sub = exp.select("*").from_(inner).where(*predicates, dialect="duckdb").subquery()
        sub.set("alias", _outer_alias(t))
        t.replace(sub)
    return (tree.sql(dialect=dialect) if applied else sql), applied
