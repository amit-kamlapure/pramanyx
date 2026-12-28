"""One metric engine — the metric-views plan's M2 (`docs/METRIC_VIEWS_PLAN_2026-11-25.md` §4.2; the user, 2026-11-26:
"Complete until M6").

``metric × dimensions × time grain × filters × period → SQL``, compiled deterministically by the object compiler that
already holds the join law (`semantic/object_query.py`): joins come from the ontology's links ONLY — a to-one link is
joined, a to-many one is pre-aggregated, an unmeasured or many-to-many one is refused, two paths with none pinned are
refused with both named — fiscal grains, and every dialect. The engine adds nothing to that law; it hands the compiler
the metric as what it already reads: a verified formula on the source's entity, and the metric's filters as a verified
segment of it, on a COPY of the graph (the served graph is never changed).

Coverage-gated: it compiles a metric written as parts whose source is an entity of the connection's ontology, and
otherwise says why — a statement cannot be grouped; a source no entity stands on has no links to join through — so a
caller falls back to the path it had, as the compiler always has.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Optional

#: The id the metric is handed to the compiler under, on the graph's copy — never a name a graph metric has.
ENGINE_METRIC_PREFIX = "__metric__"
#: The segment the metric's filters are applied as.
FILTERS_SEGMENT = "__metric_filters__"
GRAINS = ("hour", "day", "week", "month", "quarter", "year")


class NotCompiled(ValueError):
    """The engine does not compile this ask, and the message says why."""


class AmbiguousRole(NotCompiled):
    """Do not retry without a filter or substitute a different route."""

    def __init__(self, message: str, options=()):
        super().__init__(message)
        self.options = tuple(options)


def metric_field(m: Any, name: str) -> Any:
    return m.get(name) if isinstance(m, dict) else getattr(m, name, None)


def _bare(table: Any) -> str:
    return str(table or "").split(".")[-1].strip('`"[]').lower()


def entity_of(metric: Any, graph: Any):
    """The entity a metric's source stands on — the one whose table it is."""
    source = str(metric_field(metric, "source") or "").strip()
    for key in (source, _bare(source)):
        ent = graph.entity_for_table(key) if key else None
        if ent is not None:
            return ent
    want = _bare(source)
    for ent in (graph.entities or {}).values():
        backing = getattr(getattr(ent, "backing", None), "table", None)
        if want and want in {_bare(t) for t in [*(ent.source_tables or []), backing] if t}:
            return ent
    raise NotCompiled(f"its source {source} is no entity of this connection's ontology — the engine joins only through "
                      "the ontology's links, so it groups a metric whose source an entity stands on")


def metric_time_property(metric: Any, entity: Any) -> str:
    from pramanyx.semantic.metric_statement import split_grain
    table, column = split_grain(metric_field(metric, "time_column"))
    if not column:
        raise NotCompiled("its date is not set — a grain or a period needs the date its rows count on (Dates)")
    if table and _bare(table) != _bare(metric_field(metric, "source")):
        raise NotCompiled(f"its date is on {table}, not on its source {metric_field(metric, 'source')} — the engine reads a period "
                          "on the source's own date")
    props = entity.properties or {}
    if column in props:
        return column
    # Unquoted date bindings may have been normalised on registration.
    # Resolve only an unambiguous spelling on this same entity. The object
    # compiler still verifies the temporal type, visibility and row policy.
    matches = [key for key in props if key.isascii() and key.lower() == column.lower()]
    if column.isascii() and column.isidentifier() and len(matches) == 1:
        return matches[0]
    raise NotCompiled(f"its date {column} is not a unique property of {entity.id}")


def outcome_counted_by(metric: Any, measure: str, as_of: Any = None) -> str:
    """A cohort metric's measure with its outcome counted only before ``as_of`` — today in the person's clock when none
    is said — as the Metrics page and the Briefing count it (`metric_time.bound_outcome`): a return dated after the day
    it is read is not yet a return (2026-12-03, Metrics rebuilt as a canvas: theLook's November return rate read 10.1%
    on the canvas and 7.9% on the Metrics page, every return dated after today counted). Any other metric's measure, or
    one whose outcome the bound cannot rewrite, as written."""
    from datetime import date

    from pramanyx.semantic import metric_time as mt
    from pramanyx.semantic.metric_statement import split_grain
    if metric_field(metric, "time_kind") != "cohort" or not metric_field(metric, "outcome_column"):
        return measure
    try:
        import sqlglot
        tree = sqlglot.parse_one(measure)
    except Exception:  # noqa: BLE001 — a measure the parser cannot read is compiled as written, as before
        return measure
    if as_of:
        day = date.fromisoformat(str(as_of)[:10])
    else:
        from pramanyx.kernel.clock import person_clock, today_for
        day = today_for(person_clock())
    got, _why = mt.bound_outcome(tree, split_grain(str(metric_field(metric, "outcome_column")))[1], day)
    return got.sql() if got is not None else measure


def plan(metric: Any, graph: Any, *, by: Optional[list[str]] = None, grain: Optional[str] = None,
         start: Optional[str] = None, end: Optional[str] = None, filters: Optional[list[dict]] = None,
         limit: Optional[int] = 1000, as_of: Optional[str] = None) -> tuple[Any, dict]:
    """``(graph copy, object query)`` measuring ``metric`` grouped ``by`` dimensions (property paths of its source's
    entity, or through its to-one links: ``user.country``), by ``grain`` over ``[start, end)``, with ``filters``
    (the object query's own typed filters) — or :class:`NotCompiled`, saying why."""
    from pramanyx.ontology.models import Segment
    from pramanyx.semantic.metric_structure import NOT_GROUPABLE, structured
    if not structured(metric):
        raise NotCompiled(NOT_GROUPABLE)
    if graph is None or not getattr(graph, "entities", None):
        raise NotCompiled("this connection has no ontology yet — the engine joins only through its links")
    if grain and grain not in GRAINS:
        raise NotCompiled(f"a grain is one of {', '.join(GRAINS)}")
    ent = entity_of(metric, graph)
    g = graph.model_copy(update={"entities": {**graph.entities, ent.id: ent.model_copy()},
                                 "metrics": dict(graph.metrics or {})})
    query = {"object_type": ent.id, "measures": [], "by": list(by or []),
             "limit": int(limit) if limit is not None else None}
    _add_measure(g, query, metric, as_of)
    conds = [str(c).strip() for c in (metric_field(metric, "filters") or []) if str(c).strip()]
    if conds:
        mine = g.entities[ent.id]
        mine.segments = {**(mine.segments or {}), FILTERS_SEGMENT: Segment(
            id=FILTERS_SEGMENT, display_name="The metric's filters",
            filter_sql=" AND ".join(f"({c})" for c in conds), verified=True)}
        query["segment"] = FILTERS_SEGMENT
    if grain or start or end:
        query["time"] = metric_time_property(metric, ent)
        if grain:
            query["grain"] = grain
        if start:
            query["start"] = start
        if end:
            query["end"] = end
    if filters:
        query["filters"] = list(filters)
    return g, query


def _add_measure(g, query, metric, as_of):
    from pramanyx.ontology.models import OntologyMetric
    key = f"{ENGINE_METRIC_PREFIX}{metric_field(metric, 'name')}"
    g.metrics[key] = OntologyMetric(
        id=key, display_name=metric_field(metric, "label") or metric_field(metric, "name"), entity=query["object_type"],
        formula_sql=outcome_counted_by(metric, str(metric_field(metric, "measure")), as_of),
        tables=[str(metric_field(metric, "source"))], verified=True,
        verification_note="the metric's own measure, approved where its definition is")
    query["measures"].append({"metric": key})


@dataclass
class Compiled:
    """One statement the engine made: its SQL in the connection's dialect, its columns (the group keys, ``period`` when
    a grain is asked, then the value), the links it joined through and how, and what it says beside the figures."""
    sql: str
    columns: list[str]
    value: str
    links: list[dict] = field(default_factory=list)
    caveats: list[str] = field(default_factory=list)
    semantic_plan: Any = None
    history_id: str | None = field(default=None, init=False, repr=False, compare=False)
    logical: dict = field(default_factory=dict)
    physical: str = ""
    bound_request: dict = field(default_factory=dict, repr=False)


WINDOWS = ("cumulative", "trailing", "offset", "first", "last")


def check_window(window: Optional[dict]) -> str:
    """What is wrong with a window, in words — "" when nothing is."""
    if not window:
        return ""
    kind = str(window.get("kind") or "")
    if kind not in WINDOWS:
        return f"a window is one of {', '.join(WINDOWS)}"
    if "timezone" in window and (not isinstance(window["timezone"], str) or window["timezone"] == "source"):
        return "choose a valid IANA time zone"
    if window.get("basis", "calendar") not in ("calendar", "observed"):
        return "choose calendar or observed periods"
    if window.get("missing", "omit") not in ("omit", "zero", "null"):
        return "choose omit, zero or null for missing periods"
    if window.get("basis") == "observed" and kind not in ("offset", "trailing"):
        return "observed periods apply to offsets or trailing sums"
    if window.get("missing", "omit") != "omit" and (window.get("basis") == "observed" or kind in ("first", "last")):
        return "filling missing periods requires a calendar offset, trailing or cumulative window"
    if kind in ("trailing", "offset"):
        n = window.get("n")
        if not isinstance(n, int) or not 1 <= n <= 366:
            return f"a {kind} window counts 1 to 366 periods"
    return ""


def compile_metric(metric: Any, graph: Any, *, dialect: str = "duckdb", resolve: Optional[Callable[[str], Any]] = None,
                   overlay: Any = None, window: Optional[dict] = None, **ask) -> Compiled:
    """Bind all operands against one ontology and policy context before emitting any SQL."""
    from pramanyx.semantic.query_planner import Planner
    planner = Planner(graph, resolve, dialect)
    node = planner.bind(metric, ask, window)
    return _render(node, planner, overlay)


def _render(node, planner, overlay):
    dialect = planner.dialect
    if node.daily:
        base = _render(node.daily, planner, overlay)
    elif node.strategy == "align":
        parts = [(f"m{i}", _render(child, planner, overlay)) for i, child in enumerate(node.children)]
        base = _align(node.metric, parts, dialect)
    else:
        base = _aggregate(node, planner, overlay)
    strategy = base.physical
    if node.window:
        base = _windowed(node, base, planner, overlay)
    if (node.window or node.children) and node.request.get("limit", 1000) is not None:
        keys = [i for i, c in enumerate(base.columns, 1) if c != base.value]
        order = [str(i) for i in keys]
        if not node.calendar.grain:
            order.insert(0, f"{len(base.columns)} DESC")
        base.sql += f" ORDER BY {', '.join(order)} LIMIT {int(node.request.get('limit', 1000))}"
    base.logical = node.explain()
    base.bound_request = node.request
    if strategy:
        base.logical["optimization"] = strategy
    return base


def _aggregate(node, planner, overlay):
    """Compile one or several compatible inputs with the same object-query security checks."""
    import sqlglot
    from sqlglot import exp
    from pramanyx.semantic.object_query import AmbiguousLink, ObjectQueryRefused, compile_object_query
    from pramanyx.semantic.query_optimizer import reduce_before_join

    leaves = node.children or (node,)
    ask = dict(node.request)
    if node.children or node.window:
        ask["limit"] = None
    dialect = planner.dialect
    g, query = plan(leaves[0].metric, planner.graph, **ask)
    for child in leaves[1:]:
        _add_measure(g, query, child.metric, ask.get("as_of"))
    if node.calendar.timezone != "source":
        query["time_zone"] = node.calendar.timezone
    local_tree = []
    try:
        c = compile_object_query(query, g, dialect=dialect, overlay=overlay,
                                 fiscal_start_month=node.calendar.fiscal_start, _capture_tree=local_tree.append)
    except AmbiguousLink as e:
        raise AmbiguousRole(str(e)) from e
    except ObjectQueryRefused as e:
        raise NotCompiled(str(e)) from e
    executed = {(link.get("relationship_id"), link["from"], link["to"]) for link in c.links}
    if any(edge not in executed for edge in leaves[0].contribution.relationships):
        raise NotCompiled("the executed relationship differs from the requested relationship")
    value = f"{ENGINE_METRIC_PREFIX}{metric_field(node.metric, 'name')}"
    keys = c.columns[:-len(leaves)]
    physical = ""
    sql = c.sql
    if node.children or (dialect == "duckdb" and c.links):
        tree = local_tree[0] if local_tree else sqlglot.parse_one(sql, read=dialect)
        if dialect == "duckdb" and c.links and not overlay and not c.cross_source:
            reduced = reduce_before_join(tree, len(keys), c.links, g.entities[query["object_type"]])
            if reduced is not None:
                tree = reduced
                physical = "aggregate_before_join"
        if node.children:
            # Use the verified aggregate expressions, never splice a user's SQL into a new FROM.
            operands = {ref: projection.this for ref, projection in
                        zip(node.refs, tree.expressions[len(keys):])}
            expr = _expression(node.metric, dialect, operands)
            tree.set("expressions", [*tree.expressions[:len(keys)], exp.alias_(expr, value)])
            tree.set("order", None)
        if node.children or physical:
            sql = tree.sql(dialect=dialect)
    return Compiled(sql=sql, columns=[*keys, value], value=value, links=list(c.links),
                    caveats=list(c.caveats), physical=physical)


def _expression(metric, dialect, operands):
    import sqlglot
    from sqlglot import exp
    from pramanyx.semantic.metric_structure import safe_division

    def swap(n):
        if isinstance(n, exp.Anonymous) and n.name.upper() == "MEASURE":
            return operands[n.expressions[0].name].copy()
        return n
    return safe_division(sqlglot.parse_one(str(metric_field(metric, "measure")), read=dialect).transform(swap))


def _align(metric, parts, dialect):
    from sqlglot import exp
    from pramanyx.semantic.metric_structure import measure_refs
    refs = measure_refs(str(metric_field(metric, "measure")), dialect)
    name = metric_field(metric, "name")
    keys = [c for c in parts[0][1].columns if c != parts[0][1].value]
    renamed: dict[str, list[str]] = {}
    for alias, sub in parts[1:]:
        theirs = [c for c in sub.columns if c != sub.value]
        if len(theirs) != len(keys) or (theirs[-1:] == ["period"]) != (keys[-1:] == ["period"]):
            raise NotCompiled(f"the metrics it is built from group differently ({', '.join(keys) or 'one figure'} and "
                              f"{', '.join(theirs) or 'one figure'}) — group them by a dimension both reach")
        if theirs != keys:
            renamed[alias] = theirs              # the same dimension reached by another path: its column takes the first's name
    by_ref = {ref: (alias, sub) for ref, (alias, sub) in zip(refs, parts)}

    value_expr = _expression(metric, dialect, {
        ref: exp.column(sub.value, table=alias) for ref, (alias, sub) in by_ref.items()})
    value = f"{ENGINE_METRIC_PREFIX}{name}"
    # All branches contribute typed tuples, including groups absent in the first branch.
    # LEFT JOIN permits null-safe equality on BigQuery where FULL JOIN does not.
    if keys:
        select = exp.select(*(exp.column(k, table="_groups", quoted=True) for k in keys),
                            exp.alias_(value_expr, value)).from_("_groups")
        for alias, _ in parts:
            on = exp.and_(*(exp.NullSafeEQ(this=exp.column(k, table="_groups", quoted=True),
                                          expression=exp.column(k, table=alias, quoted=True)) for k in keys))
            select = select.join(alias, on=on, join_type="left")
    else:
        select = exp.select(exp.alias_(value_expr, value)).from_(parts[0][0])
        for alias, _ in parts[1:]:
            select = select.join(alias, join_type="cross")

    def lined_up(alias: str, sub: Compiled) -> str:
        if alias not in renamed:
            return f"({sub.sql}) AS _{alias}"
        cols = ", ".join([exp.alias_(exp.column(c), k).sql(dialect=dialect) for c, k in zip(renamed[alias], keys)]
                         + [exp.column(sub.value).sql(dialect=dialect)])
        return f"(SELECT {cols} FROM ({sub.sql}) AS _r{alias}) AS _{alias}"
    withs = ", ".join(f"{alias} AS (SELECT * FROM {lined_up(alias, sub)})" for alias, sub in parts)
    if keys:
        names = ", ".join(exp.column(k, quoted=True).sql(dialect=dialect) for k in keys)
        union = " UNION DISTINCT " if dialect in ("bigquery", "clickhouse") else " UNION "
        groups = union.join(f"SELECT {names} FROM {alias}" for alias, _ in parts)
        withs += f", _groups AS ({groups})"
    links = [ln for _, sub in parts for ln in sub.links]
    return Compiled(sql=f"WITH {withs} {select.sql(dialect=dialect)}", columns=[*keys, value], value=value,
                    links=links, caveats=[c for _, sub in parts for c in sub.caveats])


def link_join(metric: Any, graph: Any, path: str) -> Optional[dict]:
    """How a statement over ``metric``'s source reads a dimension one to-one link away (``user.country``):
    ``{table, local_col, remote_col, column}`` — the link the engine itself traverses (measured, to-one, its problem
    none), its target's backing table and the property's column — or None when the path is not one. The Briefing's
    breakdowns join through it (2026-11-26: they offered only the dated table's own columns)."""
    from pramanyx.semantic.object_query import link_problem, object_links
    name, _, prop = str(path or "").partition(".")
    if not prop or "." in prop or graph is None:
        return None
    try:
        ent = entity_of(metric, graph)
    except NotCompiled:
        return None
    for link in object_links(graph, ent):
        if link.name != name or not link.to_one or link_problem(link):
            continue
        p = (link.target.properties or {}).get(prop)
        tables = list(link.target.source_tables or [])
        if p is None or getattr(p, "is_derived", False) or not tables:
            return None
        return {"table": tables[0], "local_col": link.local_col, "remote_col": link.remote_col, "column": p.name}
    return None




def _calendar_order(grain: str, dialect: str) -> tuple[str, int]:
    """Numeric RANGE works on sparse buckets without substituting a previous observed row."""
    import sqlglot
    if grain in ("month", "quarter", "year"):
        sql = "EXTRACT(YEAR FROM period) * 12 + EXTRACT(MONTH FROM period)"
        width = {"month": 1, "quarter": 3, "year": 12}[grain]
    else:
        width = 7 if grain == "week" else 1
        if grain == "hour":
            if dialect == "mysql":
                return "TIMESTAMPDIFF(HOUR, '1970-01-01', period)", 1
            if dialect == "bigquery":
                return "TIMESTAMP_DIFF(TIMESTAMP(period), TIMESTAMP('1970-01-01'), HOUR)", 1
            sql = "date_diff('hour', TIMESTAMP '1970-01-01', CAST(period AS TIMESTAMP))"
        else:
            sql = "date_diff('day', DATE '1970-01-01', CAST(period AS DATE))"
    return sqlglot.transpile(sql, read="duckdb", write=dialect)[0], width


def _fill_periods(base, calendar, keys, v):
    """Build a bounded spine over only the authorized groups in the calculation."""
    from datetime import datetime, timedelta
    from pramanyx.semantic.query_planner import bucket_lookback
    grain = calendar.grain
    try:
        start = datetime.fromisoformat(calendar.start)
        end = datetime.fromisoformat(calendar.end)
        if start.tzinfo or end.tzinfo or end <= start:
            raise ValueError()
        last = end - timedelta(microseconds=1)
        _, visible = bucket_lookback(calendar.start, grain, 0, calendar.fiscal_start)
        first = calendar.history_start or visible
        _, stop = bucket_lookback(last.isoformat(), grain, 0, calendar.fiscal_start)
        lo, hi = map(datetime.fromisoformat, (first, stop))
        if grain in ("month", "quarter", "year"):
            count = ((hi.year - lo.year) * 12 + hi.month - lo.month) // {"month": 1, "quarter": 3, "year": 12}[grain]
        else:
            count = (hi - lo) // timedelta(**{grain + "s": 1})
    except (ValueError, OverflowError) as exc:
        raise NotCompiled("calendar rows need increasing local date or timestamp bounds") from exc
    if count >= 10000:
        raise NotCompiled("choose at most 10000 calendar periods")
    step = "3 months" if grain == "quarter" else f"1 {grain}"
    spine = f"generate_series(TIMESTAMP '{first}', TIMESTAMP '{stop}', INTERVAL '{step}') AS cal(period)"
    groups = ""
    prefix = ""
    on = "f.period = cal.period"
    if keys:
        groups = f"CROSS JOIN (SELECT DISTINCT {', '.join(keys)} FROM _facts) AS d"
        prefix = "".join(f"d.{k}, " for k in keys)
        on += "".join(f" AND f.{k} IS NOT DISTINCT FROM d.{k}" for k in keys)
    value = f"f.{v}" if calendar.missing == "null" else f"CASE WHEN f.period IS NULL THEN 0 ELSE f.{v} END"
    return (f"WITH _facts AS ({base.sql}) SELECT {prefix}cal.period, {value} AS {v}, "
            f"CASE WHEN cal.period >= TIMESTAMP '{visible}' THEN 1 ELSE 0 END AS _visible "
            f"FROM {spine} {groups} LEFT JOIN _facts AS f ON {on}")


def _windowed(node, base, planner, overlay):
    from pramanyx.ontology.window_measures import WindowMeasure, compile_measure
    ask, window, dialect = node.request, node.window, planner.dialect
    kind, n = window["kind"], window.get("n")
    keys = [c for c in base.columns if c not in (base.value, "period")]
    q = lambda c: f'"{c}"' if dialect not in ("bigquery", "mysql") else f"`{c}`"  # noqa: E731
    parts = ", ".join(q(k) for k in keys)
    v = q(base.value)
    history = False
    if kind == "cumulative":
        expr = compile_measure(WindowMeasure(expression=f"SUM({v})", order_by="period", range="cumulative",
                                             partition_by=tuple(q(k) for k in keys)))
    elif kind in ("trailing", "offset"):
        distance = n if kind == "offset" else n - 1
        if node.calendar.basis == "observed":
            order, width, frame = "period", 1, "ROWS"
        else:
            order, width = _calendar_order(ask["grain"], dialect)
            frame = "RANGE"
        preceding = f"{distance * width} PRECEDING"
        stop = preceding if kind == "offset" else "CURRENT ROW"
        agg = "MAX" if kind == "offset" else "SUM"
        partition = f"PARTITION BY {parts} " if keys else ""
        expr = f"{agg}({v}) OVER ({partition}ORDER BY {order} {frame} BETWEEN {preceding} AND {stop})"
        if node.history:
            prior = _render(node.history, planner, overlay)
            base.sql = (f"SELECT *, 1 AS _visible FROM ({base.sql}) AS _current "
                        f"UNION ALL SELECT *, 0 AS _visible FROM ({prior.sql}) AS _prior")
            history = True
    else:
        # a stock read at its period's edge: the base by day, then each period's first or last day
        day = base
        from pramanyx.sql.fiscal import fiscal_period_expr
        bucket = fiscal_period_expr(ask["grain"], "period", node.calendar.fiscal_start, dialect)
        order = "ASC" if kind == "first" else "DESC"
        over = f"PARTITION BY {', '.join([*(q(k) for k in keys), bucket])} ORDER BY period {order}"
        sql = (f"SELECT {''.join(f'{q(k)}, ' for k in keys)}{bucket} AS period, {q(day.value)} AS {v} FROM ("
               f"SELECT *, ROW_NUMBER() OVER ({over}) AS _edge FROM ({day.sql}) AS _d) AS _e WHERE _edge = 1")
        return Compiled(sql=sql, columns=[*keys, "period", base.value], value=base.value, links=day.links,
                        caveats=[*day.caveats, f"each {ask['grain']}'s {kind} day"])
    if node.calendar.missing != "omit":
        base.sql = _fill_periods(base, node.calendar, [q(k) for k in keys], v)
        history = True
    prefix = "".join(f"{q(k)}, " for k in keys)
    visible = ", _visible" if history else ""
    sql = f"SELECT {prefix}period, {expr} AS {v}{visible} FROM ({base.sql}) AS _b"
    if history:
        sql = f"SELECT {prefix}period, {v} FROM ({sql}) AS _windowed WHERE _visible = 1"
    periods = "period" if n == 1 else f"{n} periods"
    said = {"cumulative": "a running total", "trailing": f"the last {periods} summed",
            "offset": f"the figure {'one period' if n == 1 else periods} before"}
    return Compiled(sql=sql, columns=[*keys, "period", base.value], value=base.value, links=base.links,
                    caveats=[*base.caveats, said[kind]])


def _a_count(unit: str) -> bool:
    u = (unit or "").strip().lower()
    return u in {"count", "#", "n", "number", "items", "units", "rows"} or u.startswith("count")


def unit_of(metric: Any, resolve: Optional[Callable[[str], Any]] = None) -> tuple[Optional[str], str]:
    """A figure's unit: the one it declares; for a metric built from metrics with none declared, derived where it can
    be (§4.3) — two figures in one unit divided are a ratio, with none; a figure in a unit divided by a count keeps
    that unit — and said where it cannot be."""
    import sqlglot
    from sqlglot import exp

    from pramanyx.semantic.metric_structure import composed
    declared = str(metric_field(metric, "unit") or "").strip()
    if declared or not composed(metric) or resolve is None:
        return declared or None, ""
    node = sqlglot.parse_one(str(metric_field(metric, "measure")))
    while isinstance(node, exp.Paren):
        node = node.this
    if not isinstance(node, exp.Div) or not all(isinstance(x, exp.Anonymous) and str(x.name).upper() == "MEASURE"
                                                for x in (node.this, node.expression)):
        return None, "its unit is not derived from the metrics it is built from — say it on the metric"
    a, b = (resolve(str(x.expressions[0].name)) for x in (node.this, node.expression))
    # a count's unit is a count: "count", "#", "items" — a figure over it keeps its own unit
    def operand(m):
        u = str(metric_field(m, "unit") or "").strip() if m is not None else ""
        if u:
            return "" if _a_count(u) else u
        if m is not None and metric_field(m, "measure"):
            try:
                if isinstance(sqlglot.parse_one(metric_field(m, "measure")), exp.Count):
                    return ""
            except sqlglot.errors.ParseError:
                return None  # An unparseable measure cannot establish a count unit.
        return None

    ua, ub = operand(a), operand(b)
    if ua is None or ub is None:
        return None, "an input has no known unit — declare the unit on the metric"
    if ua and ua == ub:
        return None, f"a ratio of two figures in {ua} — it has no unit"
    if ua and not ub:
        return ua, f"{ua} for each of {metric_field(b, 'label') or metric_field(b, 'name')}"
    if not ua and not ub:
        return None, "a ratio of two counts — it has no unit"
    return None, "its unit is not derived from the metrics it is built from — say it on the metric"


@contextmanager
def runner(connection_id: str, schema_name: Optional[str], graph: Any, *,
           snapshot: dict | None = None, comparison=None) -> Iterator[Callable[..., tuple]]:
    """``run(metric, resolve=…, **ask) -> (Compiled, columns, rows)`` over the connection, through the object door as
    `POST /objects/query` reads: the accepted edits read as properties, row policies applied by the compiler, the guard
    battery on the statement."""
    from pramanyx.actions.overlay import accepted_object_edits
    from pramanyx.db.connection import open_connection_for_with_schema
    from pramanyx.ontology.security_sql import object_door
    from pramanyx.routers.ontology import resolve_effective_schema
    from pramanyx.sql.executor import execute_guarded
    db = open_connection_for_with_schema(connection_id,
                                         getattr(graph, "schema_name", None) or resolve_effective_schema(connection_id, schema_name))
    overlay = accepted_object_edits(connection_id)
    dialect = getattr(db, "dialect", "") or "duckdb"

    def run(metric: Any, *, resolve: Optional[Callable[[str], Any]] = None, **ask) -> tuple:
        if getattr(metric, "status", None) == "approved":
            from pramanyx.semantic.execution_plan import compile_plan
            compiled = compile_plan(metric, connection_id, schema_name, graph, dialect,
                                    resolve=resolve, overlay=overlay, **ask)
        else:
            compiled = compile_metric(metric, graph, dialect=dialect, resolve=resolve, overlay=overlay, **ask)
        from pramanyx.semantic.metric_snapshot import pin
        from contextlib import nullcontext
        if snapshot is not None and compiled.semantic_plan and ask.get("by"):
            from pramanyx.semantic.metric_roles import paired
            try:
                compiled.semantic_plan = paired(compiled.semantic_plan, graph, metric, resolve, overlay)
            except NotCompiled:
                pass  # Only an independently authorized alternative can be included.
        capture = pin(compiled.semantic_plan) if snapshot is not None else nullcontext()
        with object_door(), capture as evidence:
            result = execute_guarded(db, compiled.sql, query_id="metrics.query")
            compiled.history_id = getattr(result, "_history_id", None)
        if evidence and compiled.semantic_plan:
            from dataclasses import replace
            compiled.semantic_plan = replace(compiled.semantic_plan, snapshot=evidence)
            if snapshot is not None:
                snapshot.update(evidence)
        if result.error:
            raise RuntimeError(result.error)
        if compiled.semantic_plan and not compiled.semantic_plan.matches(result):
            raise RuntimeError("The executed SQL changed. Review the metric before using this result.")
        # the door hands SQL NULL back as the text "NULL": a value that is none is none (a dimension's text is its own)
        at = len(compiled.columns) - 1
        rows = [[None if (i == at and c == "NULL") else c for i, c in enumerate(r)] for r in (result.rows or [])]
        return compiled, list(result.columns or []) or compiled.columns, rows
    try:
        # Keep every comparison read inside the checked-out connection's transaction.
        if comparison is None:
            yield run
        else:
            with comparison.transaction(db):
                yield run
    finally:
        db.close()


def why_not_grouped(metric: Any, graph: Any, resolve: Optional[Callable[[str], Any]] = None) -> str:
    """Why ``metric`` cannot be grouped by the engine — "" when it can."""
    try:
        compile_metric(metric, graph, resolve=resolve, window={}, limit=1)
    except NotCompiled as e:
        return str(e)
    return ""


def dimensions(metric: Any, graph: Any, resolve: Optional[Callable[[str], Any]] = None) -> list[dict]:
    from pramanyx.semantic.query_planner import Planner
    return Planner(graph, resolve).dimensions(metric)
