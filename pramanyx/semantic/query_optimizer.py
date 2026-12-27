"""Conservative rewrites of the governed object compiler's DuckDB SELECT."""
import re

from sqlglot import exp


def reduce_before_join(tree, key_count, links, entity):
    """Reduce repeated foreign keys before a measured many-to-one join.

    Only the FK crosses the join alongside mergeable partials. In particular
    keep distinct on the actual FK (including orphans) rather than the dimension PK.
    Return None if the whole statement cannot be proved eligible.
    """
    if (len(links) != 1 or not links[0]["measured"] or links[0]["cardinality"] != "N:1"
            or not isinstance(tree, exp.Select) or not key_count or not tree.args.get("group")
            or len(tree.args.get("joins") or []) != 1
            or any(tree.args.get(k) for k in ("where", "having", "qualify", "with_", "distinct"))):
        return None
    tree = tree.copy()
    table = tree.args["from_"].this
    join = tree.args["joins"][0]
    on = join.args.get("on")
    if (not isinstance(table, exp.Table) or not isinstance(join.this, exp.Table)
            or join.side != "LEFT" or not isinstance(on, exp.EQ)):
        return None
    root, dim = table.alias_or_name, join.this.alias_or_name

    def column(node, alias):
        return isinstance(node, exp.Column) and node.table == alias and not node.is_star

    fk = on.this
    if not column(fk, root) or not column(on.expression, dim):
        return None
    key = entity.properties.get(fk.name)
    # Skip a second hash aggregation when the profile indicates few repeats.
    if not key or (key.distinct_fraction is not None and key.distinct_fraction >= 0.05):
        return None
    if not all(column(p.this, dim) for p in tree.expressions[:key_count]):
        return None
    partials = []
    for i, projection in enumerate(tree.expressions[key_count:]):
        agg = projection.this
        arg = agg.this
        if isinstance(agg, exp.Count) and isinstance(arg, exp.Distinct) and arg.expressions == [fk]:
            continue
        if isinstance(agg, exp.Sum) and column(arg, root):
            prop = entity.properties.get(arg.name)
            if not prop or not re.fullmatch(
                r"(?i)(?:(?:tiny|small|big)?int(?:eger)?|(?:decimal|numeric)(?:\(\d+,\s*\d+\))?)",
                prop.data_type or "",
            ):
                return None
        elif not (isinstance(agg, exp.Count) and (isinstance(arg, exp.Star) or column(arg, root))
                  and not agg.expressions):
            return None
        alias = f"_partial_{i}"
        if fk.name.lower() == alias:
            return None
        partials.append(exp.alias_(agg.copy(), alias))
        merged = exp.Sum(this=exp.column(alias, table=root))
        if isinstance(agg, exp.Count):
            merged = exp.cast(merged, "BIGINT")
        projection.set("this", merged)
    grouped = exp.select(fk.copy(), *partials).from_(table.copy()).group_by(fk.copy())
    tree.args["from_"].set("this", grouped.subquery(alias=root))
    return tree
