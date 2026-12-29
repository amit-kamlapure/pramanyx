"""A question read into the platform's own structure before any model writes SQL (2026-11-30).

The user, that day: "the major thing that is making our platform blind is one big dinosaur of a prompt which technically
says forget everything that you have built just follow the prompt". The quick answer handed every question to one
~40,000-character request — schema, notes, catalog, examples, rules — and a model wrote the SQL from scratch, while the
metric engine and the object compiler that already answer these questions were pasted in as hints. Two no-model demos
over the 38 Answer Pairs and metric-bar questions (theLook, Lux) measured the other way round: read the question into a
governed metric or an object query first, and 13 of 28 figure questions are answered with no SQL call, 9 more need only
a small addition; every checked figure was right.

So a question is read here, words only — no model, no embedding:

* **A governed metric it names** — the metric engine's statement for it (`governed_metric.reference`), or, where that is
  not offered, the object compiler with the metric as the measure of the object it is keyed to. A governed metric is
  never answered from raw columns: a question naming one that neither can compile is not read here at all.
* **Otherwise the object it counts or averages** — "how many orders …", "the average age of users …".

Then what the question cuts it by: a segment it names, values the data holds (the ontology's stored values — never a
live lookup), "not <verb>" on a ``<verb>_at`` column, a fiscal year, a breakdown, a grain, the period (`period_named`,
the one reading of a period), an order and a limit. Every word of the question is accounted for or it is not: a reading
that accounts for all of them is **complete** — the platform runs it, and a model only writes the sentence — and one
with words left over is **partial** — a model is handed this statement and those words, not the warehouse
(:meth:`Reading.request`). One word makes one filter; a value said after "not", "no", "excluding", "except" or
"without" is left for the model, never made a filter the other way round.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

COMPLETE, PARTIAL = "complete", "partial"

#: Words that ask, link or format and change nothing about the figure.
_FILLER = frozenset("""
what was is were are be the a an how many much number of count in each by per for every across which there do does did
have has had been with that it its their and or to from on at me us show tell give please our my total distinct
largest first highest lowest worst best top rounded decimal decimals eur euro euros usd dollar dollars amount
came placed signed up opened left hold contained bring brings most least fewest average mean sum value values all overall
list get see find i we you doe s
""".split())
_PERIOD_WORDS = frozenset("""last past previous prior this current yesterday today day days week weeks month months
quarter quarters year years to date ytd mtd qtd so far over during since""".split())
_MONTHS = frozenset("""january february march april may june july august september october november december""".split())
_NEGATION = re.compile(r"\b(not|no|excluding|except|without|other than|besides)\b", re.I)
#: Words that ask for a figure per something — "which three payment methods" asks for one per method, as "by" does.
_GROUPING = re.compile(r"\b(by|per|each|every|across|broken down|breakdown|split|which)\b", re.I)
_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
        "twenty": 20}


def _sing(w: str) -> str:
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def words(text: str) -> list[str]:
    """Lower-case words, singular, camel case split: "OrderItem" → order, item; "orders" → order."""
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", str(text or "")).replace("_", " ")
    return [_sing(w) for w in re.findall(r"[a-z0-9]+", spaced.lower())]


def _at(seq: list[str], phrase: list[str]) -> list[int]:
    n = len(phrase)
    return [i for i in range(len(seq) - n + 1) if n and seq[i:i + n] == phrase]


@dataclass
class Reading:
    path: str                      # COMPLETE or PARTIAL
    source: str                    # "metric" (the metric engine), "object" (the object compiler)
    sql: str
    caption: str                   # what the statement measures, in words: the answer's placeholder title
    steps: list[str]
    chart_type: str
    leftover: list[str] = field(default_factory=list)
    query: Optional[dict] = None   # the object query, when the object compiler made the statement
    metric: str = ""
    tables: list[str] = field(default_factory=list)
    reference: Any = None          # the governed metric reference, when the metric engine made it
    count_followups: tuple[str, ...] = ()

    @property
    def complete(self) -> bool:
        return self.path == COMPLETE

    def request(self, question: str, *, schema_tables: str = "") -> str:
        """What a model is handed for a partial reading: the statement, what it already answers, the words it does not,
        and only the tables it reads or those words name. The clock and the dialect are added by the caller."""
        return ("THE PLATFORM'S STATEMENT — compiled from this organisation's own definitions (its approved metrics, "
                "its objects, their links and measured joins). It already answers: " + self.caption + ".\n"
                + self.sql.strip() + "\n\n"
                + "THE QUESTION ALSO ASKS (words the statement does not cover yet): " + ", ".join(self.leftover) + "\n"
                "Change the statement only to add that. Keep its measure, its filters, its joins and the date its period "
                "is counted by; never re-derive what it already computes.\n\n"
                + (("TABLES (the ones it reads and the ones the question's other words name):\n" + schema_tables.strip()
                    + "\n\n") if schema_tables.strip() else "")
                + "QUESTION: " + question.strip() + "\n")

    def event(self) -> dict:
        return {"path": self.path, "source": self.source, "metric": self.metric, "leftover": self.leftover,
                **({"query": self.query} if self.query else {})}


def read(question: str, connection_id: str, *, schema_scope: Optional[str] = None, dialect: str = "duckdb",
         clock: str = "", names: Any = None) -> Optional[Reading]:
    """The question read into a governed metric or an object query — or None: nothing it names is one, a governed
    metric it names cannot be compiled, or the compiler refused what was read (a refusal is never guessed past)."""
    from pramanyx.semantic.metrics import ambiguous_dataset, resolve_metric_names
    if names is None:
        names = resolve_metric_names(question, connection_id, schema_scope)
    named = [m for m in names.named if getattr(m, "status", "") == "approved"]
    # This reader emits one metric. Preserve multi-measure intent for the typed planner.
    if names.ambiguous or len(named) > 1 or ambiguous_dataset(named):
        return None
    if named:
        return _metric_reading(question, connection_id, named[0], schema_scope=schema_scope, dialect=dialect,
                               clock=clock, names=names)
    from pramanyx.agent.question_plan import needs_group_filter
    if needs_group_filter(question):
        return None
    return _object_reading(question, connection_id, schema_scope=schema_scope, dialect=dialect, clock=clock)


# ── a governed metric ─────────────────────────────────────────────────────────

def _metric_reading(question, connection_id, m, *, schema_scope, dialect, clock, names) -> Optional[Reading]:
    from pramanyx.agent import governed_metric as G
    from pramanyx.semantic.metric_engine import AmbiguousRole
    # Treat an explicit request for the approved definition as a catalog lookup
    # only when it consumes the entire label. Never discard a filter or a period.
    label = (m.label or m.name or "").strip()
    if label and re.fullmatch(
        r"(?:show|give me|what is) (?:the )?approved (?:metric )?" + re.escape(label) + r"[?.]?",
        question.strip(), re.I,
    ):
        question = label
    ref = None
    try:
        ref = G.reference(question, connection_id, schema_scope=schema_scope, dialect=dialect, clock=clock, selected=m, names=names)
    except AmbiguousRole:
        raise
    except Exception as exc:  # noqa: BLE001 — the object compiler may still compile it
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "structured reading: the metric engine's reference", counter="structured_reading.metric")
    if ref is not None and ref.metric == m.name:
        seq = words(G._without_name(_asked(question), m))
        used = set()
        for path in ref.by:
            used |= set(words(path.split(".")[-1]))
            used |= {w for w in words(path) if w in seq and _before(seq, w, words(path.split(".")[-1]))}
        if ref.grain:
            used |= set(words(ref.grain)) | {"daily", "weekly", "monthly", "quarterly", "yearly", "annual", "trend",
                                             "time", "over"}
        if ref.start:
            used |= _PERIOD_WORDS | _MONTHS
        for table in getattr(m, "tables", None) or []:       # "customer service tickets": its table's own words
            used |= set(words(str(table).rsplit(".", 1)[-1]))
        for _what, said in getattr(ref, "narrowed", None) or []:   # a declared rule, a fiscal year: read, not left over
            used |= set(words(said))
        places, said_rounding = _rounding(question)
        used |= said_rounding
        leftover = _leftover(seq, used)
        fiscal = any(what.startswith("fiscal year") for what, _said in getattr(ref, "narrowed", None) or [])
        if _period_said(question) and not ref.start and not fiscal and not re.search(r"\d{4}-\d\d-\d\d", ref.sql or ""):
            leftover.append("(the period)")
        cut = ", ".join(x for x in (f"by {', '.join(ref.by)}" if ref.by else "", f"by {ref.grain}" if ref.grain else "",
                                    f"from {ref.start} up to {ref.end}" if ref.start else "") if x)
        engine = Reading(path=PARTIAL if leftover else COMPLETE, source="metric", sql=ref.sql,
                         caption=(ref.label + (f" ({cut})" if cut else "")), leftover=leftover,
                         steps=_steps_metric(ref) + ([f"Round to {places} decimal places"] if places is not None else []),
                         chart_type=_chart(ref.by, ref.grain), metric=m.name, reference=ref)
        if engine.complete or not getattr(m, "entity", ""):
            return engine
        # the object compiler reads what the engine does not (a fiscal year on its column, a value the data holds)
        objects = _object_reading(question, connection_id, schema_scope=schema_scope, dialect=dialect, clock=clock,
                                  metric=m)
        return objects if objects is not None and len(objects.leftover) < len(engine.leftover) else engine
    if getattr(m, "entity", ""):
        return _object_reading(question, connection_id, schema_scope=schema_scope, dialect=dialect, clock=clock,
                               metric=m)
    return None


def _before(seq: list[str], w: str, column: list[str]) -> bool:
    """Whether ``w`` is said right before the column's words ("product" in "product category")."""
    return any(seq[i + 1:i + 1 + len(column)] == column for i, x in enumerate(seq) if x == w)


def _steps_metric(ref) -> list[str]:
    steps = [f"Read the approved metric {ref.label}" + (f": {ref.means}" if ref.means else "")]
    if ref.filters:
        steps.append("Keep its own filters: " + "; ".join(ref.filters))
    for what, _said in getattr(ref, "narrowed", None) or []:
        steps.append(f"Keep only {what}")
    if ref.by:
        steps.append("Group by " + ", ".join(p.split(".")[-1].replace("_", " ") for p in ref.by))
    if ref.grain:
        steps.append(f"One figure per {ref.grain}")
    if ref.start:
        steps.append(f"Count from {ref.start} up to {ref.end}" + (f" by {ref.dated_by}" if ref.dated_by else ""))
    return steps


# ── an object ─────────────────────────────────────────────────────────────────

def _object_reading(question, connection_id, *, schema_scope, dialect, clock, metric=None) -> Optional[Reading]:
    from pramanyx.routers.ontology import served_ontology_graph
    from pramanyx.semantic.object_query import ObjectQueryRefused, compile_object_query, keyed_metrics_for, object_links
    graph = served_ontology_graph(connection_id, schema_scope)
    if graph is None or not graph.entities:
        return None
    q = _asked(question)
    seq = words(q)
    names = {e.id: _names(e) for e in graph.entities.values()}
    from pramanyx.ontology.industry_words import for_connection
    industry = for_connection(q, graph, connection_id)
    for r in industry.read:                       # "items", read as the order line: its name in this question
        names.setdefault(r.entity, []).append(words(r.text))
    used: set[str] = set()

    # 1. what is measured, and of which object
    ent, measure, mprop = None, None, ""
    if metric is not None:
        ent = next((e for e in graph.entities.values()
                    if str(metric.entity).lower() in {e.id.lower(), e.api_name.lower()}), None)
        measure = {"metric": metric.name, "name": metric.name}
        used |= set(words(metric.label or "")) | set(words(metric.name)) | set(words(re.sub(r"\([^)]*\)", "", metric.label or "")))
    else:
        cue = re.search(r"\bhow many\b|\bnumber of\b|\bcount of\b|\bcount\b|\b(?:the )?(?:most|fewest|least)\b(?=\s+\w)",
                        q, re.I)
        agg = re.search(r"\b(average|avg|mean|total|sum of)\b", q, re.I)
        if cue:
            after = len(words(q[:cue.end()]))
            found = sorted((i, -len(ph), eid) for eid, phs in names.items() for ph in phs for i in _at(seq, ph)
                           if i >= after)
            if found:
                ent = graph.entities[found[0][2]]
                measure = {"agg": "count_distinct" if re.search(r"\bdistinct\b", q, re.I) else "count",
                           "name": "count"}
        elif agg:
            fn = {"average": "avg", "avg": "avg", "mean": "avg", "total": "sum", "sum of": "sum"}[agg.group(1).lower()]
            best = None
            for e in graph.entities.values():
                for pname, p in (e.properties or {}).items():
                    if p.semantic_type not in ("measure", "ordinal"):
                        continue
                    core = [w for w in words(pname) if w not in ("eur", "usd")]
                    if core and all(w in seq for w in core):
                        score = (len(core), any(_at(seq, ph) for ph in names[e.id]))
                        if best is None or score > best[0]:
                            best = (score, e, pname)
            if best:
                ent, mprop = best[1], best[2]
                measure = {"agg": fn, "path": mprop, "name": f"{fn}_{mprop}"}
                used |= set(words(mprop))
    if ent is None or measure is None:
        return None
    for ph in names[ent.id]:
        used |= set(ph)
    reach = [("", ent)] + [(lk.name, lk.target) for lk in object_links(graph, ent) if lk.to_one]
    query: dict = {"object_type": ent.api_name or ent.id, "measures": [measure], "filters": [], "by": []}
    steps = [f"Read the approved metric {metric.label or metric.name}" if metric is not None
             else (f"Count {ent.display_name or ent.id} objects" if measure.get("agg", "").startswith("count")
                   else f"Take the {measure['agg']} of {mprop.replace('_', ' ')} over {ent.display_name or ent.id}")]
    steps[:0] = industry.steps()

    # A partial one-measure seed incorrectly anchors the writer on just one
    # half of a compound request. Let the typed planner choose all measures.
    if metric is None and re.search(r"\b(?:and|plus|also)\b|,", q, re.I):
        aggregates = re.findall(
            r"\b(number of|how many|count|average|avg|mean|sum|minimum|maximum|min|max)\b",
            q, re.I,
        )
        families = {"count" if a in ("number of", "how many", "count") else
                    "avg" if a in ("average", "mean", "avg") else a for a in map(str.lower, aggregates)}
        if len(families) > 1:
            return None

    # 2. a segment it names — the ones the compiler accepts: verified on the entity, or derived by a declared rule
    for sname in sorted(_segments(graph, ent), key=len, reverse=True):
        sw = [w for w in words(sname) if all(w not in ph for ph in names[ent.id])]
        alt = {"completed": "complete", "complete": "completed"}
        if sw and all(w in seq or alt.get(w) in seq for w in sw) and not _negated(q, sw):
            query["segment"] = sname
            used |= set(sw) | {alt[w] for w in sw if w in alt}
            steps.append(f"Keep the {sname.replace('_', ' ')} segment")
            break

    # 2b. a declared rule it names that these objects reach ("orders placed by VIP customers", "EU markets"): its
    # filters, from this object — the rule a segment already applied is not applied twice
    from pramanyx.ontology.framing import rules_named
    for r in rules_named(q, graph, ent.id):
        if r.id == query.get("segment"):
            continue
        query["filters"].extend(r.filters)
        used |= set(words(r.matched)) | set(words(r.about))
        steps.append(f"Keep only the declared rule {r.label}")

    # A single explicit null test can be compiled without asking a writer
    # to complete a partial count. A missing related row is a different test.
    null_test = _null_predicate(q, ent)
    if null_test is not None:
        prop, op, matched = null_test
        query["filters"].append({"path": prop, "op": op})
        used.update(words(matched))
        steps.append(f"Keep rows where {prop} is {'not ' if op == 'not_null' else ''}null")

    # 3. "not <verb>": its <verb>_at / <verb>_date is empty; a fiscal year on a fiscal_year column
    for mt in re.finditer(r"\bnot (?:been |yet |ever )?([a-z]+)", q, re.I):
        verb = mt.group(1).lower()
        for pname, p in (ent.properties or {}).items():
            if pname in (f"{verb}_at", f"{verb}_date") and p.semantic_type == "timestamp":
                query["filters"].append({"path": pname, "op": "is_null"})
                used |= {"not", "been", "yet", "ever", _sing(verb)}
                steps.append(f"Keep the ones not {verb} ({pname} is empty)")
    fy = re.search(r"\bfiscal year (\d{4})\b|\bfy ?(\d{4})\b", q, re.I)
    if fy:
        year = int(fy.group(1) or fy.group(2))
        for ln, tgt in reach:
            if "fiscal_year" in (tgt.properties or {}):
                query["filters"].append({"path": f"{ln + '.' if ln else ''}fiscal_year", "op": "=", "value": year})
                used |= {"fiscal", "year", "fy", str(year)}
                steps.append(f"Fiscal year {year}")
                break

    # 4. the breakdown: a property of the object or one link away whose words are all said, each covering a new word
    if _GROUPING.search(q):
        cands = []
        for i, (ln, tgt) in enumerate(reach):
            for pname, p in (tgt.properties or {}).items():
                if p.semantic_type not in ("dimension", "key", "text") or pname == "id" or pname.endswith("_id"):
                    continue
                pw = words(pname)
                if pw and all(w in seq for w in pw):
                    ent_w = {w for ph in names[tgt.id] for w in ph if _before(seq, w, pw)} if ln else set()
                    cov = frozenset(set(pw) | ent_w)
                    cands.append((-len(cov), 0 if ent_w else 1, 0 if not ln else 1, i, f"{ln + '.' if ln else ''}{pname}",
                                  cov))
        for i, (ln, tgt) in enumerate(reach):
            shown = getattr(getattr(tgt, "display_property", None), "name", "") or ""
            if not ln or not shown or shown not in (tgt.properties or {}):
                continue
            for ph in names[tgt.id]:
                for at in _at(seq, ph):
                    # "each distribution center" — not "placed by users", where "by" names who, not a breakdown; and
                    # after the object's own column of that name ("each warehouse": the shipment's warehouse first)
                    if at and seq[at - 1] in ("each", "every", "per", "across"):
                        cands.append((-len(ph), 1, 1, i, f"{ln}.{shown}", frozenset(ph)))
        covered: set[str] = set()
        for *_, path, cov in sorted(cands, key=lambda c: c[:4]):
            if cov <= covered or cov <= set(words(mprop)):
                continue
            from pramanyx.sql.grain_intent import extra_group_key
            if extra_group_key(q, [*query["by"], path]):
                continue
            query["by"].append(path)
            covered |= cov
            if len(query["by"]) == 2:
                break
        used |= covered
        for path in query["by"]:                 # "orders placed by users in each country": the user is said
            ln = path.split(".")[0] if "." in path else ""
            tgt = next((t_ for l_, t_ in reach if l_ == ln), None) if ln else None
            if tgt is not None:
                used |= {w for ph in names[tgt.id] for w in ph}
        if query["by"]:
            steps.append("Group by " + ", ".join(p.split(".")[-1].replace("_", " ") for p in query["by"]))

    # 5. values the data holds, said in the question — the object's own first; one word, one filter
    taken = set(used)
    for ln, tgt in reach:
        for pname, p in (tgt.properties or {}).items():
            if p.semantic_type != "dimension":
                continue
            path = f"{ln + '.' if ln else ''}{pname}"
            hit = []
            for v in p.sample_values or []:
                vw = words(v)
                if not vw or set(vw) <= taken or not _at(seq, vw) or _negated(q, vw):
                    continue
                # a short code or an everyday word ("IN" for India, "US", "home") only as the data writes it
                if (len(str(v)) <= 3 or set(vw) <= _FILLER) and not re.search(rf"\b{re.escape(str(v))}\b", q):
                    continue
                hit.append(v)
            if hit and path not in query["by"]:
                query["filters"].append({"path": path, "op": "=", "value": hit[0]} if len(hit) == 1
                                        else {"path": path, "op": "in", "values": hit})
                for v in hit:
                    taken |= set(words(v))
                steps.append(f"Keep {pname.replace('_', ' ')} {' or '.join(hit)}")
    used |= taken

    # 6. the grain and the period, on the metric's own date or the object's time
    from pramanyx.agent.governed_metric import grain_asked
    from pramanyx.kernel.clock import period_named, person_clock
    time_col = str(getattr(metric, "time_column", "") or "") or str(getattr(ent, "time_property", "") or "") \
        or _time_of(ent)
    grain = grain_asked(q)
    if grain and time_col:
        query.update(grain=grain, time=time_col)
        used |= set(words(grain)) | {"daily", "weekly", "monthly", "quarterly", "yearly", "annual", "trend", "time"}
        steps.append(f"One figure per {grain}")
    span = period_named(q, clock or person_clock())
    if span and time_col:
        query.update(time=time_col, start=span[0].isoformat(), end=span[1].isoformat())
        used |= _PERIOD_WORDS | _MONTHS
        steps.append(f"Count from {span[0].isoformat()} up to {span[1].isoformat()} by {time_col}")

    # 6b. the rounding the question asks for, on the measure itself
    places, said_rounding = _rounding(q)
    if places is not None:
        measure["decimals"] = places
        used |= said_rounding
        steps.append(f"Round to {places} decimal places")

    # 7. an order and a limit
    lim = re.search(r"\b(?:top|which|the|first)\s+(\d+|" + "|".join(_NUM) + r")\b", q, re.I)
    if lim:
        n = lim.group(1).lower()
        query["limit"] = int(n) if n.isdigit() else _NUM[n]
        used.add(n)
    if query.get("limit") or re.search(r"\b(largest|highest|most|worst|biggest) first\b|\bthe most\b", q, re.I):
        query.update(order_by=measure["name"], descending=True)
    elif re.search(r"\b(lowest|smallest|least|fewest) first\b", q, re.I):
        query.update(order_by=measure["name"], descending=False)

    leftover = _leftover(seq, used)
    if _period_said(q) and "start" not in query and "fiscal_year" not in str(query["filters"]):
        leftover.append("(the period)")
    try:
        from pramanyx.actions.overlay import accepted_object_edits
        from pramanyx.kernel.clock import fiscal_start
        compiled = compile_object_query(query, graph, dialect=dialect, fiscal_start_month=fiscal_start(),
                                        overlay=accepted_object_edits(connection_id),
                                        metrics=keyed_metrics_for(connection_id, graph.schema_name))
    except ObjectQueryRefused:
        return None
    label = (metric.label or metric.name) if metric is not None else \
        (f"{ent.display_name or ent.id} count" if measure.get("agg", "").startswith("count")
         else f"{measure['agg']} {mprop.replace('_', ' ')}")
    cut = ", ".join(x for x in (f"by {', '.join(p.split('.')[-1].replace('_', ' ') for p in query['by'])}"
                                if query["by"] else "",
                                f"from {query['start']} up to {query['end']}" if query.get("start") else "") if x)
    # A plain whole-object count already has its sentence. Its next questions
    # can come from readable dimensions on that same object, without a writer.
    followups = ()
    plain = re.fullmatch(r"how many ([\w -]+?)(?: are there)?[?.]?", q.strip(), re.I)
    if (not leftover and plain and words(plain[1]) in names[ent.id] and measure.get("agg") == "count"
            and not any(query.get(k) for k in ("by", "filters", "segment", "start", "limit", "grain"))):
        from pramanyx.ontology.security import masked
        dimensions = [key.replace("_", " ") for key, prop in ent.properties.items()
                      if prop.semantic_type == "dimension" and key != "id" and not key.endswith("_id")
                      and re.fullmatch(r"[\w ]+", key) and not masked(ent, key)]
        followups = tuple(f"How many {plain[1]} are there by {dim}?" for dim in dimensions[:3])
    return Reading(path=PARTIAL if leftover else COMPLETE, source="object", sql=compiled.sql,
                   caption=label + (f" ({cut})" if cut else ""), steps=steps,
                   chart_type=_chart(query["by"], query.get("grain")), leftover=leftover, query=query,
                   metric=getattr(metric, "name", "") or "", tables=list(getattr(ent, "source_tables", []) or []),
                   count_followups=followups)


def _null_predicate(question: str, entity) -> Optional[tuple[str, str, str]]:
    """Read an unambiguous, terminal field predicate on the measured object."""
    if not re.search(r"\bnull\s*[?.]?\s*$", question, re.I) or re.search(
            r"\b(?:and|or|except|excluding|without|unless|neither|nor)\b", question, re.I):
        return None
    match = re.search(r"\b(?:where|whose|with)\s+(?:the\s+)?([\w ]+?)\s+is\s+(not\s+)?null\s*[?.]?\s*$",
                      question, re.I)
    if not match:
        return None
    field = words(match.group(1))
    candidates = [name for name, prop in (entity.properties or {}).items()
                  if field in (words(name), words(getattr(prop, "display_name", "")))]
    if len(candidates) != 1:
        return None
    return candidates[0], "not_null" if match.group(2) else "is_null", match.group()


def _asked(question: str) -> str:
    """The question without a closing instruction on how to lay the answer out ("Return the region and the count,
    largest first.") — its order is kept, its words are not things to measure."""
    q = question or ""
    m = re.search(r"[.?!]\s*return (?:the|both|each|only)\b(.*)$", q, re.I | re.S)
    if not m:
        return q
    tail = m.group(1)
    order = re.search(r"\b(largest|highest|most|worst|biggest|lowest|smallest|least|fewest) first\b", tail, re.I)
    return q[:m.start() + 1] + (f" {order.group(0)}" if order else "")


def _names(e) -> list[list[str]]:
    """How a question names an entity: its id, its display name, its table."""
    out = {tuple(words(e.id)), tuple(words(e.display_name or "")), tuple(words(e.api_name or ""))}
    for t in e.source_tables or []:
        out.add(tuple(words(str(t).rsplit(".", 1)[-1])))
    return [list(x) for x in out if x]


def _segments(graph, ent) -> list[str]:
    """The segment names `compile_object_query` accepts for ``ent`` (the catalog's own list, `object_catalog`): a
    verified one with its filter, and one a declared process or rule derives ("vip_customers" on LuxExperience)."""
    names = [k for k, s in (ent.segments or {}).items() if s.verified and (s.filter_sql or "").strip()]
    try:
        from pramanyx.semantic.object_query import derived_for
        names += [d.name for d in derived_for(graph, ent).segments if d.usable]
    except Exception as exc:  # noqa: BLE001 — the entity's own segments still read
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "structured reading: derived segments", counter="structured_reading.segments")
    return list(dict.fromkeys(names))


def _time_of(ent) -> str:
    for pname, p in (ent.properties or {}).items():
        if p.semantic_type == "timestamp":
            return pname
    return ""


def _negated(q: str, phrase_words: list[str]) -> bool:
    """Whether the phrase is said after a negation within its clause: "not cancelled or returned"."""
    toks = re.findall(r"[a-z0-9]+", (q or "").lower())
    norm = [_sing(w) for w in toks]
    for i in _at(norm, phrase_words):
        window = " ".join(toks[max(0, i - 5):i])
        if _NEGATION.search(window) and not re.search(r"\b(and|but|which|that|where|who)\b\s*$", window):
            return True
    return False


def _period_said(q: str) -> bool:
    return bool(re.search(r"\b(last|past|previous|prior|this|current|yesterday|today|ytd|mtd|qtd|since|fiscal|fy ?\d{4}|"
                          r"q[1-4]|\d{4}|" + "|".join(_MONTHS) + r")\b", q or "", re.I))


_ROUNDING = re.compile(
    r"\b(?:round(?:ed)?\s+(?:it\s+|them\s+|the\s+\w+\s+)?(?:to|at)\s+)?(?:the\s+)?(\d+|" + "|".join(_NUM) + r"|a)\s+"
    r"decimals?(?:\s+places?)?\b|\bround(?:ed)?\s+to\s+(?:the\s+)?nearest\s+(whole\s+number|integer|unit)\b", re.I)


def _rounding(q: str) -> tuple[Optional[int], set[str]]:
    """"Round to two decimal places", "rounded to 2 decimals", "to the nearest whole number": the places, and the words
    that said it — read by the platform, not left to a model (2026-12-01: on LuxExperience "round to two decimal places"
    was the only word left over on two questions, each then completed by a model and judged by another)."""
    m = _ROUNDING.search(q or "")
    if not m:
        return None, set()
    if m.group(2):
        n = 0
    else:
        word = m.group(1).lower()
        n = int(word) if word.isdigit() else 1 if word == "a" else _NUM.get(word)
    if n is None:
        return None, set()
    return n, set(words(m.group(0))) | {"round", "rounded", "decimal", "decimals", "place", "places"}


def _leftover(seq: list[str], used: set[str]) -> list[str]:
    return sorted({w for w in seq if w not in used and w not in _FILLER and not w.isdigit()})


def _chart(by: list, grain: Optional[str]) -> str:
    if grain:
        return "trend"
    return "magnitude" if by else "counter"
