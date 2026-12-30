"""Compile period analyses from approved expression trees and scoped entity keys.

The model selects an operation. It supplies no dates, SQL, identifiers or values.
Unrecognised algebra, incomplete coverage and unsafe grains go back to intake.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from sqlglot.errors import ParseError

from sqlglot import exp, parse_one

from pramanyx.kernel.errors import tolerate

_name = re.compile(r"[a-zA-Z_][a-zA-Z0-9_]*")


@dataclass(frozen=True)
class Calendar:
    grain: str
    starts: tuple[date, ...]

    def end(self, start):
        n = start.month - 1 + (3 if self.grain == "quarter" else 1)
        return date(start.year + n // 12, n % 12 + 1, 1)

    @property
    def labels(self):
        return [
            d.strftime("%B %Y")
            if self.grain == "month"
            else f"Q{1 + (d.month - 1) // 3} {d.year}"
            for d in self.starts
        ]


@dataclass(frozen=True)
class Operation:
    kind: str
    label: str
    sql: str
    calendar: Calendar
    columns: tuple[str, ...]
    description: str
    source: str
    time_column: str
    key: str = ""
    rate: str = ""
    settlement: int = 0


def _edges(graph, scope):
    for r in graph.relationships.values():
        if r.join_confidence not in ("exact", "declared", "verified"):
            continue
        if any(
            "." in t and t.rsplit(".", 1)[0] != scope
            for t in (r.from_table, r.to_table)
        ):
            continue
        yield (
            (r.from_table.split(".")[-1], r.from_col),
            (r.to_table.split(".")[-1], r.to_col),
        )


def _approved(m, scope, cols, edges):
    from pramanyx.semantic.metrics import datasets_read, same_dataset

    if (
        m.status != "approved"
        or m.filters
        or m.window
        or m.until_column
        or m.time_kind not in ("flow", "cohort")
        or not m.time_column
        or any(not same_dataset(s, scope) for s in datasets_read(m))
    ):
        return
    q = parse_one(m.sql, read="postgres")
    if (
        not isinstance(q, exp.Select)
        or len(q.selects) != 1
        or any(
            v
            for k, v in q.args.items()
            if k not in {"expressions", "from_", "from", "where", "joins"}
        )
        or q.find(exp.Subquery, exp.Window, exp.Filter)
        or len(list(q.find_all(exp.Select))) != 1
    ):
        return
    aliases = {}
    for t in q.find_all(exp.Table):
        if (
            t.catalog
            or t.db not in ("", scope)
            or t.name not in cols
            or t.name in aliases.values()
            or not _name.fullmatch(t.alias_or_name)
        ):
            return
        aliases[t.alias_or_name] = t.name
        t.set("db", exp.to_identifier(scope))

    def ref(c):
        table = (
            aliases.get(c.table)
            if c.table
            else next(iter(aliases.values()))
            if len(aliases) == 1
            else None
        )
        if c.name not in cols.get(table, ()) or not _name.fullmatch(c.name):
            raise ValueError("Unbound column")
        return table, c.name

    for c in q.find_all(exp.Column):
        ref(c)
    for join in q.find_all(exp.Join):
        cond = join.args.get("on")
        if not isinstance(cond, exp.EQ) or not all(
            isinstance(c, exp.Column) for c in (cond.left, cond.right)
        ):
            return
        a, b = ref(cond.left), ref(cond.right)
        if (a, b) not in edges and (b, a) not in edges:
            return
    owner, _, day = m.time_column.rpartition(".")
    owners = [
        a for a, t in aliases.items() if owner in (t, f"{scope}.{t}") and day in cols[t]
    ]
    if len(owners) != 1 or not _name.fullmatch(day):
        return
    return q, q.selects[0].unalias().unnest(), aliases, owners[0], day


def _coverage_paths(base, cols, edges):
    # Sibling facts share a declared parent. EXISTS preserves every denominator row.
    for (table, fk), parent in sorted(edges):
        if table != base or fk not in cols[base]:
            continue
        for (other, link), target in sorted(edges):
            if parent != target or other == base or link not in cols.get(other, ()):
                continue
            for key in sorted(cols[other]):
                if (
                    key != link
                    and key.endswith("_id")
                    and all(_name.fullmatch(c) for c in (key, other, link, fk))
                ):
                    yield fk, other, link, key


def compile_options(metrics, graph, scope, cols, cal):
    if not graph or graph.schema_name != scope or not _name.fullmatch(scope):
        return []
    ids = {
        t.split(".")[-1]: e.identity_key
        for e in graph.entities.values()
        for t in e.source_tables
    }
    edges = set(_edges(graph, scope))
    bound = []
    for m in metrics:
        try:
            parts = _approved(m, scope, cols, edges)
        except (ValueError, TypeError, AttributeError, ParseError) as exc:
            # Parser errors may include parts of the source expression.
            tolerate(ValueError(type(exc).__name__), "Skipping unsupported period expression",
                     counter="period_operators.unsupported")
            continue
        if parts and set(parts[2].values()) <= ids.keys():
            bound.append((m, *parts))
    options = []
    for m, q, f, aliases, owner, day in bound:
        clock = f"{owner}.{day}"
        conditions = [
            f"({clock} >= '{start}' AND {clock} < '{cal.end(start)}')"
            for start in cal.starts
        ]
        label = (
            "CASE "
            + " ".join(
                f"WHEN {cond} THEN '{name}'"
                for cond, name in zip(conditions, cal.labels)
            )
            + " END"
        )
        stmt = (
            q.where(" OR ".join(conditions), dialect="postgres")
            .group_by("1")
            .order_by("MIN(" + clock + ")")
        )

        def add(kind, fields, description, key="", rate=""):
            query = stmt.select(
                label + " AS period",
                *(f"{v} AS {k}" for k, v in fields.items()),
                append=False,
                dialect="postgres",
            )
            options.append(
                Operation(
                    kind,
                    m.label,
                    query.sql(dialect="postgres"),
                    cal,
                    ("period", *fields),
                    description,
                    f"{scope}.{aliases[owner]}",
                    m.time_column,
                    key,
                    rate,
                    m.settles_after_days or 0,
                )
            )

        if (
            m.unit == "EUR"
            and isinstance(f, exp.Sum)
            and isinstance(f.this, exp.Column)
            and len(aliases) == 1
            and m.time_kind == "flow"
        ):
            add(
                "series",
                {"amount_eur": f},
                "Period totals and consecutive changes in euros",
            )
        if len(cal.starts) != 2:
            continue
        if (
            len(aliases) == 1
            and m.time_kind == "flow"
            and not q.args.get("where")
            and isinstance(f, exp.Div)
            and isinstance(f.left, exp.Mul)
            and isinstance(f.left.left, exp.Sum)
            and str(f.left.right) in ("1", "1.0")
            and isinstance(f.right, exp.Nullif)
            and str(f.right.this) == "COUNT(*)"
            and str(f.right.expression) == "0"
        ):
            case = f.left.left.this
            if not isinstance(case, exp.Case) or len(case.args["ifs"]) != 1:
                continue
            branch = case.args["ifs"][0]
            if (
                not isinstance(branch.this, exp.Column)
                or str(branch.args["true"]) != "1"
                or str(case.args["default"]) != "0"
            ):
                continue
            for fk, other, link, key in _coverage_paths(aliases[owner], cols, edges):
                tag = f"EXISTS (SELECT 1 FROM {scope}.{other} AS tags WHERE tags.{link}={owner}.{fk} AND tags.{key} IS NOT NULL)"
                add(
                    "coverage",
                    {
                        "denominator": "COUNT(*)",
                        "converted": f.left.left,
                        "rate": f,
                        "converted_with_id": f"SUM(CASE WHEN ({branch.this}) AND {tag} THEN 1 ELSE 0 END)",
                        "other_with_id": f"SUM(CASE WHEN ({branch.this}) THEN 0 WHEN {tag} THEN 1 ELSE 0 END)",
                    },
                    f"Overall rates and check if {other}.{key} via {fk} covers both outcomes before splitting",
                    key=key,
                )
        if m.unit != "EUR":
            continue

        # Guard each line's uniqueness in the joined result, including null keys.
        def guarded(expr, fields):
            nonlocal stmt
            names = {c.table for c in expr.find_all(exp.Column)}
            if len(names) != 1:
                return
            alias = names.pop()
            pk = ids[aliases[alias]]
            if not pk or not _name.fullmatch(pk) or pk not in cols[aliases[alias]]:
                return
            # Require a unique line key in the database. A failed check removes
            # the period, which reconciliation refuses. Do not add an internal
            # check value to the user's measures or depend on driver coercion.
            stmt = stmt.having(f"COUNT(*)=COUNT(DISTINCT {alias}.{pk})")
            return fields

        if (
            isinstance(f, exp.Sub)
            and isinstance(f.left, exp.Sum)
            and isinstance(f.right, exp.Coalesce)
            and isinstance(f.right.this, exp.Sum)
            and m.time_kind == "cohort"
            and m.outcome_column
            and m.outcome_column.split(".")[-1]
            in {c.name for c in f.right.find_all(exp.Column)}
        ):
            # A one-to-many outcome would repeat the original amount. Reduce
            # it to one row per line before joining, keeping the declared CASE.
            join = next((j for j in stmt.find_all(exp.Join) if j.side == "LEFT"), None)
            if (
                join is None
                or len(f.right.expressions) != 1
                or str(f.right.expressions[0]) != "0"
            ):
                continue
            alias = join.this.alias_or_name
            links = [
                c for c in join.args["on"].find_all(exp.Column) if c.table == alias
            ]
            if (
                len(links) != 1
                or any(c.table != alias for c in f.right.find_all(exp.Column))
                or any(c.table == alias for c in f.left.find_all(exp.Column))
                or (
                    stmt.args.get("where")
                    and any(
                        c.table == alias
                        for c in stmt.args["where"].find_all(exp.Column)
                    )
                )
            ):
                continue
            reduced = (
                exp.select(links[0].copy(), f.right.this.copy().as_("amount_deducted"))
                .from_(join.this.copy())
                .group_by(links[0].copy())
            )
            join.set("this", reduced.subquery(alias))
            deduction = f"COALESCE(SUM({alias}.amount_deducted), 0)"
            fields = guarded(
                f.left,
                {
                    "before_eur": f.left,
                    "deduction_eur": deduction,
                    "net_eur": f"{f.left} - {deduction}",
                },
            )
            if fields:
                add(
                    "deduction",
                    fields,
                    f"Before, deductions from {m.outcome_column}, net and change by {m.time_column} cohort",
                )
        if not (
            m.time_kind == "flow"
            and isinstance(f, exp.Sum)
            and isinstance(f.this, exp.Mul)
            and isinstance(f.this.left, exp.Column)
            and isinstance(f.this.right.unnest(), exp.Sub)
        ):
            continue
        qty = f.this.left
        spread = f.this.right.unnest()
        if not all(isinstance(x, exp.Column) for x in (spread.left, spread.right)):
            continue
        sales = f"SUM({spread.left} * {qty})"
        costs = f"SUM({spread.right} * {qty})"
        expected = parse_one(
            f"({sales} - {costs}) / NULLIF({sales}, 0) * 100", read="postgres"
        )
        for other, oq, of, oa, oo, od in bound:
            if (
                of != expected
                or (aliases, owner, day) != (oa, oo, od)
                or other.time_kind != "flow"
                or q.copy().select("1", append=False)
                != oq.copy().select("1", append=False)
            ):
                continue
            fields = guarded(
                f,
                {
                    "units": f"SUM({qty})",
                    "sales_eur": sales,
                    "cost_eur": costs,
                    "margin_eur": f,
                    "margin_pct": of,
                },
            )
            if fields:
                add(
                    "spread",
                    fields,
                    f"Also {other.label}. Decompose amount and rate using {qty}, {spread.left} and {spread.right}, including mix",
                    rate=other.label,
                )
    return options
