"""A governed metric as the answer's starting point — the metric engine where answers are actually made.

The metric-views plan's M5 offered `query_metric` to the conversation, and the bar measured it on theLook: the tool was
offered on all nine questions and called on none (2026-11-26) — the conversation hands every analytical question to
`answer_question`, whose core writes its SQL in one shot and never sees a tool. So the engine meets the answer there:
when a question names a governed metric written as parts, the core is handed that metric compiled by the engine for
this question — grouped by the dimensions it names, over the period it names (the one reading of a period,
`kernel/clock.period_named`), by a grain it asks — as its starting point, as the semantic compiler's reference query
is. The model may add what the question asks that the statement lacks; it is told not to re-derive the formula.

Always on (the user, 2026-11-30: "the engine must be a default with no option to turn it off.. thats the core Pramanyx
engine now"); `evals/metric_bar` measures it. Whether an answer adopted it is said on the stream (``governed_metric``).
Deterministic; no model.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

#: Words that ask for a figure broken down by something.
_GROUPING = re.compile(r"\b(by|per|each|every|across|for\s+all|breakdown|broken\s+down|split|which)\b", re.I)
_GRAIN = {"day": r"daily|per\s+day|by\s+day|each\s+day", "week": r"weekly|per\s+week|by\s+week|each\s+week",
          "month": r"monthly|per\s+month|by\s+month|each\s+month|month\s+by\s+month|over\s+time|trend",
          "quarter": r"quarterly|per\s+quarter|by\s+quarter", "year": r"yearly|annual|per\s+year|by\s+year"}
#: The most dimensions a question is read as grouping by.
MOST_BY = 2


@dataclass
class Reference:
    metric: str
    label: str
    sql: str
    by: list[str] = field(default_factory=list)
    grain: Optional[str] = None
    start: Optional[str] = None
    end: Optional[str] = None
    caveats: list[str] = field(default_factory=list)
    #: the metric's own measure and filters — what an answer must keep to have started from it
    measure: str = ""
    filters: list[str] = field(default_factory=list)
    #: what it measures, in its owners' words, its unit and the date it is counted by — so a name that reads like
    #: another thing ("placed to shipped" read as days, not a share) cannot turn it into one
    means: str = ""
    unit: str = ""
    dated_by: str = ""
    #: the question asks for this metric and nothing else — no breakdown, no grain, no condition of its own — so the
    #: platform runs the definition itself and the model only says what it found (2026-11-26)
    plain: bool = False
    #: its quality tests that failed today — said beside its figure (`quality_said`)
    quality: list[str] = field(default_factory=list)
    #: what the platform filtered it by beyond its own definition — declared rules the question names and a fiscal
    #: year it says — each with the words that asked for it, so a reading counts those words as read
    narrowed: list[tuple[str, str]] = field(default_factory=list)
    semantic_plan: object = None

    def prompt(self) -> str:
        cut = ", ".join(x for x in (f"by {', '.join(self.by)}" if self.by else "", f"by {self.grain}" if self.grain else "",
                                     f"from {self.start} up to {self.end}" if self.start else "",
                                     *(f"only {what}" for what, _said in self.narrowed)) if x)
        about = " ".join(x for x in (f"It measures: {self.means}." if self.means else "",
                                     f"Its unit: {self.unit}." if self.unit else "",
                                     f"A period is counted by {self.dated_by}." if self.dated_by else "") if x)
        return ("GOVERNED METRIC QUERY — the question asks for “" + self.label + "”, an approved metric. "
                + (about + " " if about else "") + "This statement is its definition compiled by the platform"
                + (f" ({cut})" if cut else "") + ": its measure, its filters, joins only through the ontology's links. "
                "The figure the question asks for is THIS query's — whatever its name suggests. Run it as written; "
                "change it only to add what the question asks that it lacks (a further filter, an order, a limit, "
                "renamed columns). Never re-derive the metric's formula, keep its filters, and keep the date its "
                "period is counted by. This takes precedence over any other reference query below:\n"
                + self.sql + "\n\n")

    def adopted_by(self, final_sql: str) -> bool:
        """Whether the answer started from it: its statement run as written or wrapped, or — rewritten, as a model may
        lift the engine's joins out of the wrapper (theLook, 2026-11-26) — the metric's measure and every one of its
        filters kept. An answer that changed the formula or dropped a filter did not."""
        def norm(s: str) -> str:
            return re.sub(r"\s+", "", re.sub(r"/\*.*?\*/", "", s or "", flags=re.S)).lower().rstrip(";")
        if not self.sql:
            return False
        from pramanyx.sql.unit_scale import rescaled
        if rescaled(final_sql or "") and not rescaled(self.sql):
            return False              # its figure divided by a hundred is not its figure (2026-12-08)
        said = norm(final_sql)
        if norm(self.sql) in said:
            return True
        if not self.measure:
            return False
        from pramanyx.semantic.enforcement import bare_signature
        keep = [bare_signature(norm(self.measure))] + [bare_signature(norm(f)) for f in self.filters]
        return all(k and k in said for k in keep)

    def frame(self, final_sql: str) -> dict:
        return {"metric": self.metric, "label": self.label, "by": self.by, "grain": self.grain, "start": self.start,
                "end": self.end, "adopted": self.adopted_by(final_sql)}


def _words(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z0-9]+", (text or "").lower()):
        out.add(w)
        if len(w) > 3 and w.endswith("s"):
            out.add(w[:-1])
    return out


def _entity_named_before(question: str, reach: str, column: list[str]) -> set[str]:
    """The words of the entity a dimension reaches, when the question says them right before its column — "product
    category" names the product's category; "order items … by category" does not name the order item's."""
    ent = [w for w in re.split(r"\W+", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", str(reach or "").split(".")[0]).lower()) if w]
    if not ent or not column:
        return set()
    toks = re.findall(r"[a-z0-9]+", (question or "").lower())
    norm = [w[:-1] if len(w) > 3 and w.endswith("s") else w for w in toks]
    phrase = ent + column
    n = len(phrase)
    return set(ent) if any(norm[i:i + n] == phrase for i in range(len(norm) - n + 1)) else set()


def _role_path(question: str, dims: list[dict], reach: str, default: str, preference=None) -> str:
    """Resolve competing relationship paths only when the question identifies one."""
    from pramanyx.semantic.metric_engine import AmbiguousRole
    choices = [d for d in dims if d.get("reach") == reach and d.get("relationship_ids")]
    if len(choices) < 2:
        return default
    column = reach.rsplit(".", 1)[-1].lower().split("_")
    matches = []
    for d in choices:
        role = d["via"].rsplit(".", 1)[-1].split("_to_")[-1]
        prefix = role.removesuffix("_" + reach.split(".")[0].lower())
        for alias in (role, prefix):
            if _entity_named_before(question, alias.replace("_", " "), column):
                matches.append((len(alias.split("_")), d["path"]))
                break
    if matches:
        longest = max(size for size, _ in matches)
        selected = [p for size, p in matches if size == longest]
        if len(selected) == 1:
            return selected[0]
    if not matches and preference is not None:
        saved = preference(reach, choices)
        if saved:
            return saved
    options = sorted(d["path"].replace("_", " ").replace(".", " ") for d in choices)
    raise AmbiguousRole("Which relationship should I use for " + " ".join(column) + "? "
                        + " or ".join(options), options)


def dimensions_asked(question: str, dims: list[dict], preference=None) -> list[str]:
    """The dimension paths ``question`` groups by — only when it asks for a breakdown — each a dimension whose column
    name's words all appear in it. One per thing asked: a dimension is taken only when it covers a word of the question
    no dimension taken before it covers, so "by product category" is the product's category — not that AND the copy
    of it an inventory item carries (2026-11-30: grouped by both, 2,000 rows where there are 26, and the metric bar
    turned the engine off on theLook). The one covering most of the question's words first; on a tie, the one whose
    entity the question names (the product's own category over another table's copy), then the metric's own source's,
    then the shorter column name."""
    if not _GROUPING.search(question or ""):
        return []
    said = _words(question)
    hits: list[tuple] = []
    for i, d in enumerate(dims):
        last = str(d["path"]).split(".")[-1]
        words = [w for w in re.split(r"[_\W]+", last.lower()) if w]
        if not words or not all(w in said for w in words):          # an id is grouped by only when its "id" is said
            continue
        named_entity = _entity_named_before(question, d.get("reach", ""), words)
        covers = set(words) | named_entity
        hits.append((-len(covers), 0 if named_entity else 1, 0 if not d.get("via") else 1, len(words), i,
                     d["path"], frozenset(covers), d.get("reach", d["path"])))
    out: list[str] = []
    covered: set[str] = set()
    reached: set[str] = set()
    for *_, path, covers, reach in sorted(hits, key=lambda h: h[:5]):     # last: the engine's own order of links
        if reach in reached or covers <= covered:
            continue
        covered |= covers
        reached.add(reach)
        out.append(_role_path(question, dims, reach, path, preference))
    return out[:MOST_BY]


def grain_asked(question: str) -> Optional[str]:
    for grain, pattern in _GRAIN.items():
        if re.search(rf"\b(?:{pattern})\b", question or "", re.I):
            return grain
    return None


def reference(question: str, connection_id: str, *, schema_scope: Optional[str] = None, dialect: str = "duckdb",
              clock: str = "", selected=None, names=None) -> Optional[Reference]:
    """The governed metric ``question`` names, compiled for it — or None: no governed
    metric named, one not written as parts, or one the engine does not compile as asked."""
    from pramanyx.kernel.clock import calendar_month, period_named, person_clock
    from pramanyx.routers.ontology import served_ontology_graph
    from pramanyx.semantic import metric_engine as E
    from pramanyx.semantic.execution_plan import compile_plan
    from pramanyx.semantic.metric_structure import structured
    from pramanyx.semantic.metrics import ambiguous_dataset, approved_dependency, resolve_metric_names
    names = names or resolve_metric_names(question, connection_id, schema_scope)
    if names.ambiguous:
        return None
    named = [selected] if selected is not None else names.named
    named = [m for m in named if getattr(m, "status", "") == "approved"]
    if not named or ambiguous_dataset(named):
        return None
    m = named[0]
    # the metric's own name is not the question's breakdown or grain: "Daily Active Users" is not asked by day
    question = _without_name(question, m)
    plain = plain_ask(question)
    if not structured(m):
        ref = _statement_reference(m, question, dialect=dialect, clock=clock or person_clock(),
                                   connection_id=connection_id, schema=schema_scope)
        if ref is not None:
            ref.semantic_plan = ref.semantic_plan.resolved(names)
            ref.plain, ref.quality = plain, _quality_or_none(m, connection_id, schema_scope)
        return ref
    graph = served_ontology_graph(connection_id, schema_scope)
    if graph is None:
        return None
    resolve = lambda ref: approved_dependency(ref, connection_id, schema_scope)  # noqa: E731
    from functools import partial
    from pramanyx.semantic.metric_roles import preferred
    by = dimensions_asked(question, E.dimensions(m, graph, resolve),
                          partial(preferred, connection_id, schema_scope, m, graph))
    grain = grain_asked(question)
    span = period_named(question, clock or person_clock()) or calendar_month(question)
    start, end = (span[0].isoformat(), span[1].isoformat()) if span else (None, None)
    filters, narrowed = _narrowing(question, m, graph)
    if any(n[0].startswith("fiscal year") for n in narrowed):
        by = [b for b in by if b.rsplit(".", 1)[-1] != "fiscal_year"]     # "fiscal year 2025" is a filter, not a cut
    by = _by_the_rules_property(by, filters)
    from pramanyx.semantic.metric_structure import composed
    # Composed metrics have their own final ordering. Keep ranked intent explicit.
    top = _top_asked(question) if by and not grain and not composed(m) else None
    from pramanyx.actions.overlay import accepted_object_edits
    overlay = accepted_object_edits(connection_id)

    def compile_cut(limit, conditions):
        return compile_plan(m, connection_id, schema_scope, graph, dialect, resolve=resolve, overlay=overlay,
                            by=by, grain=grain, start=start, end=end, limit=limit, filters=conditions)

    try:
        compiled = compile_cut(top[0] if top else 1000, filters)
    except E.AmbiguousRole:
        raise
    except E.NotCompiled:
        if not filters:
            return None
        try:                                    # the definition alone still stands; what it could not take stays words
            filters, narrowed = [], []
            compiled = compile_cut(1000, [])
        except E.AmbiguousRole:
            raise
        except E.NotCompiled:
            return None
    if top:
        narrowed = [*narrowed, (f"the top {top[0]}", top[1])]
    return Reference(metric=m.name, label=m.label or m.name, sql=compiled.sql, by=by, grain=grain,
                     semantic_plan=compiled.semantic_plan.resolved(names),
                     start=start, end=end, caveats=list(compiled.caveats), measure=str(m.measure or ""),
                     filters=[str(f) for f in (m.filters or [])],
                     means=" ".join(str(m.caveats or "").split("\n\n")[0].split())[:300], unit=str(m.unit or ""),
                     dated_by=str(m.time_column or "") if start else "",
                     plain=plain and not by and not grain and not narrowed,
                     quality=_quality_or_none(m, connection_id, schema_scope), narrowed=narrowed)


_FISCAL = re.compile(r"\bfiscal year (\d{4})\b|\bfy ?(\d{4})\b", re.I)


_COUNTS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
           "ten": 10, "twenty": 20}
_TOP = re.compile(r"\b(?:top|which|first)\s+(\d+|" + "|".join(_COUNTS) + r")\b", re.I)


def _top_asked(question: str) -> Optional[tuple[int, str]]:
    """"Which three EU markets had the highest GMV" — the breakdown's first N, largest first (the engine orders a
    breakdown by its figure, largest first): ``(N, the words that said it)``, or None."""
    t = _TOP.search(question or "")
    if not t:
        return None
    n = t.group(1).lower()
    return (int(n) if n.isdigit() else _COUNTS[n]), t.group(1)


def _by_the_rules_property(by: list[str], filters: list[dict]) -> list[str]:
    """A breakdown the question says in a word of the property a rule it names is defined on — "the EU markets … and
    the country", where EU markets is a set of ship countries — is by that property, not by another of the same word
    (the customer's country): the markets are counted where the rule counts them (Lux, 2026-12-01)."""
    ruled = [str(f.get("path") or "") for f in filters if f.get("op") == "in"]
    out = []
    for b in by:
        col = set(_words(b.rsplit(".", 1)[-1]))
        own = next((r for r in ruled if r != b and col and col <= _words(r.rsplit(".", 1)[-1])), None)
        out.append(own or b)
    return list(dict.fromkeys(out))


def _narrowing(question: str, m, graph) -> tuple[list[dict], list[tuple[str, str]]]:
    """What the question narrows a metric written as parts to, beyond its definition: each declared rule it names that
    the metric's objects reach (`framing.rules_named`), and a fiscal year on a ``fiscal_year`` column they carry. Returns
    the object query's filters and, for each, ``(what was applied, the words that asked for it)``. A metric built from
    metrics is left as it is: its parts sit on different objects, and a path from one is not a path from another."""
    from pramanyx.ontology.framing import rules_named
    from pramanyx.semantic import metric_engine as E
    from pramanyx.semantic.metric_structure import composed
    from pramanyx.semantic.object_query import object_links
    if composed(m):
        return [], []
    try:
        ent = E.entity_of(m, graph)
    except E.NotCompiled:
        return [], []
    filters: list[dict] = []
    narrowed: list[tuple[str, str]] = []
    for r in rules_named(question, graph, ent.id):
        filters.extend(r.filters)
        narrowed.append((f"the declared rule {r.label}", f"{r.matched} {r.about}"))
    fy = _FISCAL.search(question or "")
    if fy:
        year = int(fy.group(1) or fy.group(2))
        reach = [("", ent)] + [(lk.name, lk.target) for lk in object_links(graph, ent) if lk.to_one]
        for ln, tgt in reach:
            if "fiscal_year" in (tgt.properties or {}):
                filters.append({"path": f"{ln + '.' if ln else ''}fiscal_year", "op": "=", "value": year})
                narrowed.append((f"fiscal year {year}", fy.group(0)))
                break
    return filters, narrowed


def _quality_or_none(m, connection_id: str, schema_scope=None) -> list[str]:
    try:
        return quality_said(m, connection_id, schema_scope)
    except Exception as exc:  # noqa: BLE001 — tests that could not run are said as not run, never as passed
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "governed metric: its quality tests could not be run", counter="governed.quality")
        return [f"its quality tests could not be run ({type(exc).__name__})"]


QUALITY_KIND = "metric_quality"


def quality_said(m, connection_id: str, schema_scope=None) -> list[str]:
    """A governed metric's quality tests that fail, run at most once a day when an answer uses it — each in a sentence
    (the grounding audit, 2026-11-26: tests ran only at the departure gate and on a person's click, and a metric failing
    them was used as if sound). [] when it has none, or they pass."""
    tests = list(getattr(m, "quality_tests", None) or [])
    if not tests:
        return []
    from datetime import date

    from pramanyx.kernel.ledger import Ledger
    from hashlib import sha256

    scope = schema_scope or getattr(m, "schema_name", None)
    fingerprint = sha256(repr((scope, getattr(m, "sql", ""), tests)).encode()).hexdigest()
    key, today = f"{QUALITY_KIND}:{connection_id}/{m.name}/{fingerprint}", date.today().isoformat()
    led = Ledger.default()
    kept = led.kv_get(QUALITY_KIND, key)
    if isinstance(kept, dict) and kept.get("day") == today:
        return list(kept.get("failed") or [])
    from pramanyx.db.connection import open_connection_for
    from pramanyx.semantic.metrics import validate_metric
    if scope and scope != "*":
        from pramanyx.db.connection import open_connection_for_with_schema
        db = open_connection_for_with_schema(connection_id, scope)
    else:
        db = open_connection_for(connection_id)
    try:
        got = validate_metric(m, db)
    finally:
        db.close()
    failed = [f"its quality test “{r.test_sql[:160]}” failed" + (f" ({r.error[:120]})" if r.error else "")
              for r in got.results if not r.passed]
    led.kv_put(QUALITY_KIND, key, {"day": today, "failed": failed})
    return failed


def _without_name(question: str, m) -> str:
    """``question`` with the metric's label and name taken out — what is left says how it is cut."""
    out = question or ""
    label = str(m.label or "")
    names = {label, re.sub(r"\s*\([^)]*\)", "", label), str(m.name or ""), str(m.name or "").replace("_", " ")}
    if not any(n.strip() and re.search(re.escape(n), out, flags=re.I) for n in names):
        # named by the end of its label ("net revenue" for "AUDIT R3 net revenue" — `metrics.most_specific`)
        from pramanyx.semantic.metrics import said_as
        tail = said_as(out, m)
        if tail:
            return re.sub(r"\b" + r"[\s_\-]+".join(map(re.escape, tail.split())) + r"\b", " ", out, flags=re.I)
    for n in sorted(names, key=len, reverse=True):
        if n.strip():
            out = re.sub(re.escape(n), " ", out, flags=re.I)
    return out


#: Words that ask for a figure without changing it: the question's grammar, a period, a politeness.
_PLAIN = set("""what was is were are the a an our my me show tell give please how much many value figure number
current overall so far to date ytd mtd qtd over in during for of last past previous prior this that these recent
recently today yesterday day days week weeks month months quarter quarters year years period periods it its""".split())


def plain_ask(rest: str) -> bool:
    """Whether what is left of a question once the metric's name is taken out asks only for its figure — the
    question's grammar, a period, numbers — and nothing that cuts or conditions it."""
    words = re.findall(r"[a-z]+", (rest or "").lower())
    return all(w in _PLAIN for w in words)


def _statement_reference(m, question: str, *, dialect: str, clock: str, connection_id: str, schema) -> Optional[Reference]:
    """A governed metric kept as a statement (its joins not split into parts): its own statement as the starting point —
    over the period the question names, cut by the same window the Briefing measures it in (`metric_time.measure_sql`),
    or whole when no period is named. Never for a breakdown or a grain: a statement is one figure (2026-11-26:
    LuxExperience's email rates were answered from other tables while their statements sat unused)."""
    from pramanyx.kernel.clock import calendar_month, period_named
    from pramanyx.semantic.execution_plan import statement_plan
    if _GROUPING.search(question or "") or grain_asked(question):
        return None
    span = period_named(question, clock) or calendar_month(question)
    start, end = (span[0].isoformat(), span[1].isoformat()) if span else (None, None)
    try:
        plan = statement_plan(m, connection_id, schema, dialect, start=start, end=end)
    except ValueError:
        return None
    return Reference(metric=m.name, label=m.label or m.name, sql=plan.sql, semantic_plan=plan, start=start, end=end,
                     means=" ".join(str(m.caveats or "").split("\n\n")[0].split())[:300], unit=str(m.unit or ""),
                     dated_by=str(m.time_column or "") if start else "")
