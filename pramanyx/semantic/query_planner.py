"""Bind business meaning before rendering SQL. No result cache or access decisions survive a request."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Callable, Optional

from pramanyx.semantic.metric_engine import (
    AmbiguousRole, GRAINS, NotCompiled, check_window, entity_of, metric_field, metric_time_property, unit_of,
)
from pramanyx.semantic.metric_structure import measure_refs, structured


@dataclass(frozen=True)
class Contribution:
    source: str
    entity: str
    key: str
    key_verified: bool
    event_column: str
    expression: str
    predicates: tuple[str, ...]
    relationships: tuple[tuple[str, str, str], ...]

    def population(self):
        return (self.source, self.entity, self.key, self.key_verified,
                self.event_column, self.predicates, self.relationships)


@dataclass(frozen=True)
class TimeRange:
    grain: str
    start: Optional[str]
    end: Optional[str]
    fiscal_start: int
    basis: str
    missing: str
    timezone: str
    history_start: Optional[str] = None
    history_end: Optional[str] = None


@dataclass(frozen=True)
class LogicalPlan:
    metric: Any
    request: dict
    window: dict
    calendar: TimeRange
    contribution: Optional[Contribution]
    children: tuple[LogicalPlan, ...]
    refs: tuple[str, ...]
    strategy: str
    additive: bool
    unit: Optional[str]
    history: Optional[LogicalPlan] = None
    daily: Optional[LogicalPlan] = None

    def explain(self):
        info = {"metric": metric_field(self.metric, "name"), "strategy": self.strategy,
                "group_by": list(self.request.get("by") or []), "unit": self.unit,
                "additive": self.additive, "limit": self.request.get("limit", 1000)}
        if self.contribution:
            info["contribution"] = asdict(self.contribution)
        if self.children:
            info["inputs"] = [child.explain() for child in self.children]
        if self.calendar.grain or self.calendar.start or self.calendar.end:
            info["calendar"] = asdict(self.calendar)
        if self.window:
            info["window"] = self.window
        return info


class Planner:
    """One dependency resolver and ontology snapshot per request, shared by discovery and execution."""

    def __init__(self, graph, resolve=None, dialect="duckdb"):
        from pramanyx.kernel.clock import fiscal_start
        self.graph = graph
        self.lookup = resolve
        self.dialect = dialect
        self.fiscal = fiscal_start()
        self._dependencies = {}

    def resolve(self, name):
        if name not in self._dependencies:
            self._dependencies[name] = self.lookup(name) if self.lookup else None
        return self._dependencies[name]

    def anchor(self, metric):
        from pramanyx.semantic.metric_structure import NOT_GROUPABLE
        if not structured(metric):
            raise NotCompiled(NOT_GROUPABLE)
        return metric_anchor(metric, self.graph, self.resolve)

    def dimensions(self, metric):
        return dimensions(metric, self.graph, self.resolve)

    def bind(self, metric, request, window=None, seen=frozenset(), zone=""):
        from pramanyx.semantic.metrics import metric_additivity
        from pramanyx.semantic.metric_structure import NOT_GROUPABLE
        name = metric_field(metric, "name")
        if name in seen:
            raise NotCompiled(f"MEASURE({name}) goes round in a circle")
        win = dict(window if window is not None else (metric_field(metric, "window") or {}))
        problem = check_window(win)
        if problem:
            raise NotCompiled(problem)
        grain = request.get("grain") or ""
        if win and not grain:
            raise NotCompiled("a window runs across periods — choose a grain")
        if grain and grain not in GRAINS:
            raise NotCompiled(f"a grain is one of {', '.join(GRAINS)}")
        limit = request.get("limit", 1000)
        if limit is not None and not 1 <= int(limit) <= 10000:
            raise NotCompiled("limit must be between 1 and 10000")
        if request.get("by") or request.get("filters"):
            request = _expand_reaches(metric, self.graph, self.resolve, request)
        if not self.graph or not getattr(self.graph, "entities", None):
            raise NotCompiled("this connection has no ontology yet")
        kind = win.get("kind")
        if zone and win.get("timezone") and zone != win["timezone"]:
            raise NotCompiled("the inputs must use the same time zone")
        zone = win.get("timezone") or zone
        basis = win.get("basis", "calendar")
        missing = win.get("missing", "omit")
        if (zone or missing != "omit") and self.dialect != "duckdb":
            raise NotCompiled("explicit time zones and generated calendar rows currently require DuckDB")
        start, end = request.get("start"), request.get("end")
        if missing != "omit" and not (start and end):
            raise NotCompiled("choose both start and exclusive end to display missing periods")
        additive = metric_additivity(metric)
        if kind in ("cumulative", "trailing") and not additive:
            label = "running total" if kind == "cumulative" else "trailing sum"
            raise NotCompiled(f"a {label} of a rate or an average is not that rate — window its inputs instead")
        history = None
        lo = hi = None
        if start and kind in ("trailing", "offset"):
            distance = win["n"] - (kind == "trailing")
            if distance:
                lo, hi = bucket_lookback(start, grain, distance if basis == "calendar" else 0, self.fiscal)
                if basis == "observed":
                    lo = None  # No fixed time bound contains N observations on a sparse series.
                history = self.bind(metric, {**request, "start": lo, "end": hi, "limit": None}, {}, seen, zone)
        calendar = TimeRange(grain, start, end, self.fiscal, basis, missing, zone or "source", lo, hi)
        if kind in ("first", "last"):
            daily = self.bind(metric, {**request, "grain": "day", "limit": None}, {}, seen, zone)
            return LogicalPlan(metric, request, win, calendar, daily.contribution, daily.children,
                               daily.refs, daily.strategy, additive, daily.unit, daily=daily)
        refs = measure_refs(str(metric_field(metric, "measure") or ""), self.dialect)
        children = []
        contribution = None
        if refs:
            anchor = metric_anchor(metric, self.graph, self.resolve)
            for ref in refs:
                child = self.resolve(ref)
                if child is None:
                    raise NotCompiled(f"MEASURE({ref}) names no metric of this connection")
                try:
                    branch = _branch_request(request, anchor, metric_anchor(child, self.graph, self.resolve), self.graph)
                    children.append(self.bind(child, {**branch, "limit": None}, None, seen | {name}, zone))
                except AmbiguousRole:
                    raise
                except NotCompiled as exc:
                    raise NotCompiled(f"MEASURE({ref}) {exc}") from exc
            if grain and any(c.calendar.timezone != children[0].calendar.timezone for c in children):
                raise NotCompiled("the inputs must use the same time zone")
            strategy = "fused" if self.dialect == "duckdb" and _compatible(children) else "align"
        else:
            if not structured(metric):
                raise NotCompiled(NOT_GROUPABLE)
            from pramanyx.semantic.measure_grain import entity_grain_misuse
            entity = entity_of(metric, self.graph)
            problem = entity_grain_misuse(entity, metric_field(metric, "measure"), self.dialect)
            if problem:
                raise NotCompiled(problem)
            clock = metric_time_property(metric, entity) if grain or start or end else ""
            contribution = Contribution(
                metric_field(metric, "source"), entity.id, entity.identity_key, entity.grain_verified,
                clock, metric_field(metric, "measure"), tuple(metric_field(metric, "filters") or ()), tuple(_requested_links(entity, self.graph, request)))
            strategy = "aggregate"
        unit, _ = unit_of(metric, self.resolve)
        return LogicalPlan(metric, request, win, calendar, contribution, tuple(children), tuple(refs),
                           strategy, additive, unit, history)


def _compatible(children):
    """Only combine leaves with identical populations in this single graph, policy and edit context."""
    from sqlglot import exp, parse_one
    from sqlglot.errors import ParseError
    first = children[0]
    for child in children:
        if (not child.contribution or child.children or child.window or child.request != first.request or
                child.contribution.population() != first.contribution.population() or child.calendar != first.calendar):
            return False
        # Independent filters, stock readings, custom SQL and linked measures stay isolated.
        try:
            expr = parse_one(metric_field(child.metric, "measure"), read="duckdb")
        except (ValueError, ParseError):
            return False
        if not isinstance(expr, (exp.Sum, exp.Count, exp.Min, exp.Max, exp.Avg)):
            return False
        if not isinstance(expr.this, (exp.Column, exp.Star)) or any(c.table for c in expr.find_all(exp.Column)):
            return False
    return True


def metric_anchor(metric, graph, resolve):
    """The first leaf supplies the vocabulary of a composed request."""
    from pramanyx.semantic.metric_structure import composed, measure_refs
    seen = set()
    while composed(metric):
        name = metric_field(metric, "name")
        if name in seen:
            raise NotCompiled(f"MEASURE({name}) goes round in a circle")
        seen.add(name)
        refs = measure_refs(metric_field(metric, "measure"))
        metric = resolve(refs[0]) if refs and resolve else None
        if metric is None:
            raise NotCompiled("the source of a referenced measure cannot be resolved")
    return entity_of(metric, graph)


def _expand_reaches(metric, graph, resolve, ask):
    """An entity-qualified property is shorthand only when there is a single permitted route."""
    if graph is None:
        return ask
    by = list(ask.get("by") or [])
    filters = [dict(f) for f in ask.get("filters") or []]
    choices = None

    def resolve_path(path):
        nonlocal choices
        owner, dot, field = path.partition(".")
        if not dot or "." in field or owner not in graph.entities:
            return path
        if choices is None:
            choices = dimensions(metric, graph, resolve)
        if any(d["path"] == path for d in choices):
            return path
        routes = sorted(d["path"] for d in choices if d["reach"] == path)
        if len(routes) > 1:
            raise AmbiguousRole(f"Which relationship should I use for {field}? " + " or ".join(routes), routes)
        if not routes:
            raise NotCompiled(f"{path} is not an available dimension")
        return routes[0]

    for f in filters:
        for key in ("path", "value_path"):
            if isinstance(f.get(key), str) and f.get("op") not in ("exists", "not_exists"):
                f[key] = resolve_path(f[key])
    return {**ask, "by": [resolve_path(b) for b in by], "filters": filters}


def _branch_request(ask, anchor, source, graph):
    """A path keeps its role. Only remove a prefix when this input starts on that very path."""
    from pramanyx.semantic.object_query import AmbiguousLink, link_problem, named_link, object_links

    def translate(path):
        if source.id == anchor.id:
            return path
        entity = anchor
        steps = path.split(".")
        for i, seg in enumerate(steps[:-1]):
            try:
                hop = named_link(graph, entity, seg)
            except AmbiguousLink as exc:
                raise AmbiguousRole(str(exc)) from exc
            if not hop or not hop.to_one or link_problem(hop):
                raise NotCompiled(f"cannot bind {path} through {seg}")
            entity = hop.target
            if entity.id == source.id:
                return ".".join(steps[i + 1:])
        # In the other direction a local property can be shared through one measured
        # link to its owner. Never map unrelated roles by destination alone.
        links = [h for h in object_links(graph, source) if h.target.id == anchor.id
                 and h.to_one and not link_problem(h)]
        if len(links) > 1:
            raise AmbiguousRole(f"choose a relationship from {source.id} to {anchor.id} for {path}")
        if not links:
            raise NotCompiled(f"{path} is not a dimension {source.id} reaches through {anchor.id}")
        return f"{links[0].name}.{path}"

    filters = []
    for cond in ask.get("filters") or []:
        row = dict(cond)
        if source.id != anchor.id and (row.get("sets") or row.get("op") in ("exists", "not_exists")):
            raise NotCompiled("a set or existence filter needs an explicit relationship for each source")
        for key in ("path", "value_path"):
            if row.get(key):
                row[key] = translate(row[key])
        filters.append(row)
    return {**ask, "by": [translate(b) for b in ask.get("by") or []], "filters": filters}


def _requested_links(entity, graph, ask):
    """Keep ordered directed hops per request, including both sides of a property comparison."""
    from pramanyx.semantic.object_query import AmbiguousLink, named_link
    paths = [(b, False) for b in ask.get("by") or []]
    for condition in ask.get("filters") or []:
        f = dict(condition)
        paths.extend((f[k], k == "path" and f.get("op") in ("exists", "not_exists"))
                     for k in ("path", "value_path") if f.get(k))
    requested = []
    for path, whole in paths:
        here = entity
        steps = str(path).split(".")
        for seg in steps if whole else steps[:-1]:
            try:
                hop = named_link(graph, here, seg)
            except AmbiguousLink as exc:
                raise AmbiguousRole(str(exc)) from exc
            if not hop:  # Object queries also support detail bindings and derived properties.
                break
            requested.append((hop.rel.id, here.id, hop.target.id))
            here = hop.target
    return requested


def bucket_lookback(start: str, grain: str, count: int, fiscal: int) -> tuple[str, str]:
    """The requested number of complete buckets before the first displayed bucket."""
    from datetime import datetime, timedelta
    try:
        first = datetime.fromisoformat(start.strip()).replace(minute=0, second=0, microsecond=0)
        if grain != "hour":
            first = first.replace(hour=0)
        if grain in ("month", "quarter", "year"):
            step = {"month": 1, "quarter": 3, "year": 12}[grain]
            month = first.year * 12 + first.month - 1
            month -= (month - (fiscal - 1)) % step

            def boundary(i):
                return first.replace(year=i // 12, month=i % 12 + 1, day=1)

            first, previous = boundary(month), boundary(month - step * count)
        else:
            if grain == "week":
                first -= timedelta(days=first.weekday())
            previous = first - timedelta(**{grain + "s": count})
    except (OverflowError, ValueError) as exc:
        raise NotCompiled("the calculation needs a valid lookback range") from exc
    return previous.isoformat(), first.isoformat()


def dimensions(metric: Any, graph: Any, resolve: Optional[Callable[[str], Any]] = None,
               *, _seen: frozenset = frozenset()) -> list[dict]:
    """List authorized to-one paths that can bind on every input, in the first input's vocabulary."""
    from pramanyx.ontology.security import masked
    from pramanyx.rbac.principal_grant import outside
    from pramanyx.semantic.metric_structure import composed, measure_refs, structured
    from pramanyx.semantic.object_query import MAX_LINK_HOPS, link_problem, object_links
    if graph is None:
        return []
    if composed(metric):
        name = metric_field(metric, "name")
        if name in _seen:
            return []
        refs = [resolve(r) for r in measure_refs(str(metric_field(metric, "measure")))] if resolve else []
        if not refs or any(r is None for r in refs):
            return []
        each = [dimensions(r, graph, resolve, _seen=_seen | {name}) for r in refs]
        if not all(each):
            return []
        anchor = metric_anchor(refs[0], graph, resolve)
        shared = each[0]
        for ref, options in zip(refs[1:], each[1:]):
            source = metric_anchor(ref, graph, resolve)
            valid = {(d["path"], d["reach"]) for d in options}
            kept = []
            for d in shared:
                try:
                    path = _branch_request({"by": [d["path"]]}, anchor, source, graph)["by"][0]
                except NotCompiled:
                    continue
                if (path, d["reach"]) in valid:
                    kept.append(d)
            shared = kept
        return shared
    if not structured(metric):
        return []
    try:
        ent = entity_of(metric, graph)
    except NotCompiled:
        return []

    out = []

    def visit(entity, steps, ids, seen):
        if outside(entity):
            return
        via = ".".join(steps)
        for name, p in sorted((entity.properties or {}).items()):
            if masked(entity, p.name):
                continue
            label = p.display_name or p.name
            out.append({"path": ".".join((*steps, name)), "type": p.data_type or "", "via": via,
                        "label": f"{entity.display_name or entity.id} · {label}" if steps else label,
                        "reach": f"{entity.id}.{name}", "relationship_ids": list(ids)})
        if len(steps) == MAX_LINK_HOPS:
            return
        links = object_links(graph, entity)
        for h in sorted(links, key=lambda x: x.rel.id):
            if h.target.id in seen or not h.to_one or link_problem(h):
                continue
            if any(x is not h and h.name.lower() in (x.name.lower(), x.business.lower()) for x in links):
                continue
            visit(h.target, (*steps, h.name), (*ids, h.rel.id), seen | {h.target.id})

    visit(ent, (), (), {ent.id})
    from collections import Counter
    counts = Counter(d["reach"] for d in out)
    for d in out:
        if counts[d["reach"]] > 1:
            d["label"] += " via " + d["via"]
    return out
