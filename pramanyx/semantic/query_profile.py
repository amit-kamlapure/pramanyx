"""Compare manual query expressions to approved metrics at dispatch."""

import json

from pramanyx.kernel.errors import tolerate


def calculation(sql, conn, schema, dialect):
    """Bind references to approved definitions at dispatch. Manual SQL stays manual."""
    try:
        import sqlglot
        from sqlglot import exp

        from pramanyx.semantic.metrics import home_schema, list_metrics
        from pramanyx.sql.metric_filter_guard import measure_of, same_formula

        tree = sqlglot.parse_one(sql, read=dialect)
        if not isinstance(tree, exp.Select) or not tree.find(exp.AggFunc):
            return None
        tables = list(tree.find_all(exp.Table))
        refs = []
        for m in list_metrics(connection_id=conn) or []:
            if m.status != "approved" or m.connection not in (conn, "*"):
                continue
            measure = measure_of(m.sql, dialect)
            if not measure:
                continue
            # A matching aggregate is a comparison candidate, never proof of the same population.
            dataset = home_schema(m)
            if not any(t.name in measure["tables"] and (dataset == "*" or (t.db or schema).casefold() == dataset.casefold())
                       for t in tables):
                continue
            if any(same_formula(a.sql(dialect=dialect), measure["formula"], dialect)
                   for a in tree.find_all(exp.AggFunc)):
                refs.append(dict(name=m.name, version=m.version, schema=dataset, owner=m.connection))
        def clauses(kind):
            return [node.sql(dialect=dialect) for node in tree.find_all(kind)]
        value = json.dumps(dict(metrics=refs, groups=clauses(exp.Group), filters=clauses(exp.Where),
                                joins=clauses(exp.Join)), separators=(",", ":"))
        return value if len(value) <= 24000 else None
    except Exception as exc:
        tolerate(exc, "Statement calculation unavailable", counter="profile.calculation")
        return None
