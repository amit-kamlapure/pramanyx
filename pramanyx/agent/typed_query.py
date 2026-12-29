"""A question the platform could not read on its own, asked of a model as ONE typed query — never as SQL (2026-11-30).

The user, that day: "now get rid of the big prompt". Until then a question the structure did not read
(`agent/structured_reading`) went to one ~40,000-character request — schema, notes, catalog, examples, rules — and a model
wrote its SQL. The systems that answer over a semantic layer with a small context do it the other way round (the
research read that day — a warehouse's analyst over semantic views, a lakehouse's metric views, a metrics layer queried
through tools, a BI tool's conversational analytics, a semantic API): the model picks the parts of a typed query and a
deterministic compiler writes the SQL.
The demo on the 13 questions that still took the big prompt: 10 compiled at 4,000–9,000 characters each, the other 3
said plainly what one query cannot express, and both "what share of returns broke the refund promise" questions — which
no path answered before — matched their references.

So the model is shown only what the question is about: the entities it names and the ones their to-one links reach —
each one's properties by role, the values a short dimension holds, its links, segments and approved metrics — and the
whole definition of every approved metric the question names. It returns one object query (`semantic.object_query`), or
says what one query cannot express. The compiler refuses what it cannot vouch for, naming why; that reason goes back to
the model, at most twice. A question one query cannot answer is the caller's to write SQL for, from these same tables
alone (:func:`last_resort_tables`) — never from the warehouse.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Optional

from pydantic import BaseModel, Field

#: The most entities the model is shown: the ones the question names, then the ones they link to.
MOST_NAMED = 4
MOST_SHOWN = 7
#: Only list a short dimension's values when the question mentions it or one of its values.
LISTED_VALUES = 12
#: A low-cardinality field can still contain paragraphs rather than labels.
LISTED_CHARS = 200
#: How many times the compiler's refusal goes back to the model.
REPAIRS = 2

SYSTEM = """Return ONE object query as query_json (a JSON string), unanswerable empty.
If it cannot preserve every measure, filter, date, grouping and sort, return empty query_json and explain why in
unanswerable. No SQL, invented names, approximations, second aggregation or window functions.

Query: {"object_type":entity,"measures":[measure],"filters":[filter],"segment":name,"by":[path],
"time":timestamp path,"start":"YYYY-MM-DD","end":"YYYY-MM-DD" (exclusive),"grain":"day"|"week"|"month"|"quarter"|"year",
"order_by":output name,"descending":true|false,"limit":n}. Use TODAY for periods. Omit unused fields.
Measure: {"name":output name, ...term, "minus":term,"divide_by":term,"scale":100 for percent,"decimals":0..12}.
Term: {"metric":approved name} OR {"agg":"count"|"count_distinct"|"sum"|"avg"|"min"|"max","path":path,"where":[filter]}.
Always use the approved metric when requested. Arithmetic applies AFTER aggregation, subtraction before division.
A share divides a filtered term by its unfiltered counterpart. A difference stays an amount unless asked for a percent.
Filter: {"path":path,"op":"="|"!="|"in"|"not_in"|">"|">="|"<"|"<="|"is_null"|"not_null"|"exists"|"not_exists",
"value":literal OR "values":[literals] OR "value_path":comparison path}. Use exact listed values.
Null and existence tests take no value. For existence use a link as path.
Path: local property or to-one link.property. Count the requested entity and filter on its own fields.
count without path counts rows. For distinct entities use count_distinct on their key.
Group only at the requested grain. Entity qualifiers and sorting add no grouping keys.
Rank by measure name. Group keys break ties ascending. Round only when requested."""


class _Reply(BaseModel):
    query_json: str = Field(default="", description="The object query as a JSON object, or \"\".")
    unanswerable: str = Field(default="", description="\"\" when a query was written, else what one query cannot express.")


@dataclass
class TypedAnswer:
    """What the model chose and what the compiler made of it."""
    sql: str = ""
    query: Optional[dict] = None
    caption: str = ""
    steps: list[str] = field(default_factory=list)
    chart_type: str = "auto"
    unanswerable: str = ""            # what one query cannot express, in the model's words
    refused: str = ""                 # the compiler's last refusal, when no query compiled
    attempts: int = 0
    chars: int = 0                    # every character the model was sent
    entities: list[str] = field(default_factory=list)
    tables: list[str] = field(default_factory=list)

    @property
    def compiled(self) -> bool:
        return bool(self.sql)


def _words(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z0-9]+", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", str(text or "")).replace("_", " ").lower()):
        out.add(w)
        if len(w) > 3 and w.endswith("s"):
            out.add(w[:-1])
        if len(w) > 4 and w.endswith("ies"):
            out.add(w[:-3] + "y")
    return out


def _chosen(question: str, graph: Any, named_metrics: list, industry: Any = None) -> list:
    """The entities the question names — by their own words, an industry word read as them (every candidate of one
    nothing settled), or a property's — and those their to-one links reach."""
    from pramanyx.semantic.object_query import link_problem, object_links
    said = _words(question)
    industry_named: dict[str, set] = {}
    for r in getattr(industry, "read", None) or []:
        industry_named.setdefault(r.entity, set()).update(_words(r.text))
    for u in getattr(industry, "unsettled", None) or []:
        for c in u.candidates:
            industry_named.setdefault(c, set()).update(_words(u.text))
    scored = []
    covered: set[str] = set()
    for e in graph.entities.values():
        names = [_words(e.id), _words(e.display_name), _words(e.api_name),
                 *(_words(str(t).rsplit(".", 1)[-1]) for t in e.source_tables or [])]
        own = industry_named.get(e.id, set()).union(*names)
        named = [name for name in names if name and name <= said]
        covered.update(*named)
        hints = own & said
        hits = 0
        for p in e.properties or {}:
            pw = _words(p) - {"eur", "usd"}
            if pw and pw <= said:
                hits += 1
            elif "id" in pw and pw - {"id"} <= said:
                hints.update(pw - {"id"})
        keyed = any(m.entity.lower() in {e.id.lower(), e.api_name.lower()}
                    for m in named_metrics if getattr(m, "entity", ""))
        direct = keyed or hits > 0 or e.id in industry_named or bool(named)
        if direct or hints:
            scored.append((not keyed, -(len(own & said) * 3 + hits), e.id, direct, hints))
    # Keep partial matches for unresolved nouns, but 'customers' on its own
    # should not pull in every table carrying customer_id.
    ranked = [(unkeyed, score, i) for unkeyed, score, i, direct, hints in scored if direct or hints - covered]
    chosen = [graph.entities[i] for _, _, i in sorted(ranked)[:MOST_NAMED]]
    for e in list(chosen):
        for link in object_links(graph, e):
            if (link.to_one and len(chosen) < MOST_SHOWN and link.target not in chosen
                    and not link_problem(link)):
                chosen.append(link.target)
    return chosen


def _canvas_graph(graph: Any) -> Any:
    """Restrict candidates before ranking and link expansion. Never edit the cached graph."""
    from pramanyx.db.doors import held

    scope = held()
    if not scope or not scope.tables:
        return graph

    from pramanyx.tools.table_names import bare, schema_of

    def key(table: str) -> tuple[str, str]:
        schema = schema_of(table) or (scope.schema or graph.schema_name or "").lower()
        return schema, bare(table)

    allowed = {key(t) for t in scope.tables}
    entities = {i: e for i, e in graph.entities.items()
                if e.source_tables and all(key(t) in allowed for t in e.source_tables)}
    return graph.model_copy(update={
        "entities": entities,
        "relationships": {i: r for i, r in graph.relationships.items()
                          if r.from_entity in entities and r.to_entity in entities},
        "table_to_entity": {t: i for t, i in graph.table_to_entity.items() if i in entities},
    })


def catalog_for(question: str, connection_id: str, *, schema_scope: Optional[str] = None) -> tuple[str, list, Any]:
    """``(text, entities, graph)`` — the small catalog a model is shown for this question; ("", [], graph) when the
    question names no entity."""
    text, chosen, graph, _ = prepare_catalog(question, connection_id, schema_scope=schema_scope)
    return text, chosen, graph


def prepare_catalog(question: str, connection_id: str, *, schema_scope: Optional[str], names=None):
    """One request-local catalog. The compiler sees exactly the same accepted edits."""
    from pramanyx.routers.ontology import served_ontology_graph
    from pramanyx.semantic.metrics import metrics_named_in
    from pramanyx.semantic.object_query import object_catalog
    graph = served_ontology_graph(connection_id, schema_scope)
    if graph is None or not graph.entities:
        return "", [], graph, None
    graph = _canvas_graph(graph)
    if not graph.entities:
        return "", [], graph, None
    matches = names.named if names is not None else metrics_named_in(question, connection_id, schema_scope)
    named = [m for m in matches if getattr(m, "status", "") == "approved"]
    from pramanyx.ontology.industry_words import for_connection
    industry = for_connection(question, graph, connection_id)
    chosen = _chosen(question, graph, named, industry)
    if not chosen:
        return "", [], graph, None
    try:
        from pramanyx.actions.overlay import accepted_object_edits
        overlay = accepted_object_edits(connection_id)
    except Exception:  # noqa: BLE001 — the catalog without the accepted edits still serves
        overlay = None
    subset = object_catalog(graph, overlay, entity_ids={e.id for e in chosen})
    by_type = {t["id"]: t for t in subset.get("object_types", [])}
    shown = {t["object_type"] for t in by_type.values()}
    terms = _words(question)
    from pramanyx.ontology import security
    lines: list[str] = []
    for e in chosen:
        t = by_type.get(e.id)
        if t is None:
            continue
        # a value a reader may not see is never listed: none of an entity whose rows are narrowed for them (a value may
        # be one of the rows withheld), none of a property masked for them
        narrowed = security.row_condition(e, "__rp") is not None and not security.sees_every(e, security.reader())
        stamp = t.get("time")
        lines.append(t["object_type"] + (f" (time: {stamp})" if stamp and not security.masked(e, stamp) else ""))
        key = t.get("key")
        if key and not security.masked(e, key):
            label = "verified row key" if t.get("key_unique") else "identity"
            lines.append(f"  {label}: {key}")
        for role in ("key", "identifier", "measure", "ordinal", "flag", "dimension", "timestamp", "text"):
            names = [n for n in t["properties"].get(role, []) if n != key and not security.masked(e, n)]
            if not names:
                continue
            # Put fields the question actually names before any display cap.
            if len(names) > 30:
                names = sorted(names, key=lambda n: -len(terms & _words(n)))
            if role == "dimension":
                said = []
                for n in names[:30]:
                    prop = e.properties.get(n)
                    values = prop.sample_values if not narrowed and prop else []
                    labels = ", ".join(map(str, values)) if values and len(values) <= LISTED_VALUES else ""
                    relevant = labels and len(labels) <= LISTED_CHARS and terms & (_words(n) | _words(labels))
                    said.append(f"{n} [{labels}]" if relevant else n)
                lines.append(f"  dimension: {'; '.join(said)}")
            else:
                lines.append(f"  {role}: {', '.join(names[:30])}")
        # Include the paths between shown entities, plus explicitly named links
        # (a presence check can use a link without its target's properties).
        links = [f"{lk['name']} → {lk['to']} [{lk['cardinality']}]"
                 for lk in t.get("links") or [] if lk.get("usable")
                 and (lk["to"] in shown or _words(lk["name"]) <= terms or _words(lk["to"]) <= terms)]
        if links:
            lines.append(f"  links: {'; '.join(links)}")
        if t.get("segments"):
            lines.append(f"  segments: {', '.join(t['segments'])}")
        if t.get("metrics"):
            lines.append(f"  approved metrics: {', '.join(t['metrics'])}")
    for said in industry.steps():                    # how a word nobody here confirmed was read, or that it was not
        lines.append(f"WORD: {said}")
    for m in named[:3]:
        filters = [str(f) for f in (m.filters or [])]
        lines.append(f"APPROVED METRIC {m.name} ({m.label}), the organisation's definition: "
                     + (str(m.sql or "").strip() or f"{m.measure} FROM {m.source}")
                     + (f"; its filters: {' AND '.join(filters)}" if filters else ""))
    return "\n".join(lines), chosen, graph, overlay


def _check_shape(query: dict) -> None:
    """The model must not get a plausible answer by sending a clause the compiler ignores."""
    from pydantic import ValidationError

    from pramanyx.semantic.object_query import MeasureTerm, ObjectFilter, ObjectMeasure, ObjectQuery, ObjectQueryRefused

    try:
        parsed = ObjectQuery.model_validate(query)
    except ValidationError as exc:
        issue = exc.errors()[0]
        path = ".".join(map(str, issue["loc"]))
        raise ObjectQueryRefused(f"Invalid query at {path}: {issue['msg']}") from exc

    def check(raw, typed, path):
        if isinstance(typed, BaseModel) and isinstance(raw, dict):
            if isinstance(typed, MeasureTerm) and typed.metric and ("agg" in raw or typed.path or typed.where):
                raise ObjectQueryRefused(f"{path}: use the approved metric alone, without agg, path or where.")
            if isinstance(typed, ObjectMeasure) and typed.decimals is not None and not 0 <= typed.decimals <= 12:
                raise ObjectQueryRefused(f"{path}.decimals must be between 0 and 12.")
            if isinstance(typed, ObjectFilter):
                operands = [typed.value is not None, bool(typed.values), bool(typed.value_path)]
                if sum(operands) > 1:
                    raise ObjectQueryRefused(f"{path}: use only one of value, values or value_path.")
                if any(operands) and typed.op in ("is_null", "not_null", "exists", "not_exists", "in_set", "not_in_set"):
                    raise ObjectQueryRefused(f"{path}: {typed.op} takes no comparison operand.")
            for key, value in raw.items():
                if key not in type(typed).model_fields:
                    raise ObjectQueryRefused(f"Unsupported clause {path}.{key}. Preserve the requirement.")
                check(value, getattr(typed, key), f"{path}.{key}")
        elif isinstance(raw, list) and isinstance(typed, list):
            for i, (item, value) in enumerate(zip(raw, typed)):
                check(item, value, f"{path}[{i}]")

    check(query, parsed, "query")
    if (parsed.time or parsed.time_zone) and not (parsed.grain or parsed.start or parsed.end):
        raise ObjectQueryRefused("A time or time_zone needs a grain, start or end.")
    if "descending" in query and not parsed.order_by:
        raise ObjectQueryRefused("A sort direction needs order_by.")


_DISTINCT_COUNT = re.compile(
    r"\b(?:how many|number of|count(?: of)?)\s+(?:distinct|unique|different)\s+"
    r"([\w ]{1,64}?)(?=[?.,!;]|$|\s+(?:for|by|per|are|is|did|were|was|from|in|with|have|had|has|on|that|"
    r"among|over|during|and|since)\b)", re.I)


def _check_distinct(question: str, query: dict, entity: Any) -> None:
    """Catch an explicit count of one identifiable field accidentally taken at the row grain."""
    from pramanyx.agent.structured_reading import words
    from pramanyx.ontology import security
    from pramanyx.semantic.object_query import ObjectQueryRefused

    match = _DISTINCT_COUNT.search(question)
    if not match or len(query["measures"]) != 1:
        return
    term = query["measures"][0]
    if term.get("metric") or term.get("minus") or term.get("divide_by"):
        return
    target = words(match[1])
    key = (entity.backing.primary_key if entity.backing else "") or entity.identity_key
    candidates = set()
    if key and target in (words(entity.id), words(entity.api_name), words(entity.display_name)):
        candidates.add(key)
    for name, prop in entity.properties.items():
        parts = words(name)
        if parts == target or (prop.semantic_type in ("key", "identifier") and parts == [*target, "id"]):
            candidates.add(name)
    if len(candidates) != 1:
        return
    field = candidates.pop()
    if security.masked(entity, field):
        raise ObjectQueryRefused("The requested distinct count needs a masked property.")
    path = term.get("path", "")
    agg = term.get("agg", "count")
    if agg == "count_distinct" and path.rsplit(".", 1)[-1].casefold() == field.casefold():
        return
    verified = entity.backing.verified if entity.backing else entity.grain_verified
    if agg == "count" and verified and field == key and path in ("", key):
        return
    raise ObjectQueryRefused(f"The question counts distinct {match[1]}. Use count_distinct on {field}.")


def _unique_fields(pairs: list[tuple[str, Any]]) -> dict:
    """json.loads otherwise silently takes the last occurrence, even for filters."""
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError(f"duplicate field {key!r}")
        fields[key] = value
    return fields


def ask(question: str, connection_id: str, *, dialect: str = "duckdb", schema_scope: Optional[str] = None,
        today: str = "", history: str = "", provider: Any = None, prepared=None) -> Optional[TypedAnswer]:
    """The question as one typed query: chosen by the model, compiled by the platform — or None when the question names
    nothing the catalog holds. A ``TypedAnswer`` with no ``sql`` says why: the model's ``unanswerable``, or the
    compiler's last ``refused``. A prepared catalog is only valid within this same request and reader scope."""
    if prepared is None:
        prepared = prepare_catalog(question, connection_id, schema_scope=schema_scope)
    catalog, chosen, graph, overlay = prepared
    if not catalog:
        return None
    from pramanyx.semantic.object_query import ObjectQueryRefused, compile_object_query, keyed_metrics_for
    if provider is None:
        from pramanyx.llm.provider import get_provider
        provider = get_provider("coder")
    user = "\n\n".join(x for x in (
        (today if today.lstrip().startswith("TODAY") else f"TODAY: {today}") if today else "",
        f"THE CONVERSATION SO FAR:\n{history.strip()}" if history.strip() else "",
        f"QUESTION: {question.strip()}",
        "CATALOG (the entities this question is about, and the ones they link to):\n" + catalog) if x)
    out = TypedAnswer(entities=[e.id for e in chosen],
                      tables=[str(t) for e in chosen for t in (e.source_tables or [])])
    from pramanyx.kernel.clock import fiscal_start
    from pramanyx.semantic.object_query import find_object_type
    asked = user
    seen = set()
    metrics = None
    fiscal = fiscal_start()
    from pramanyx.agent import deadline as _deadline
    for _ in range(1 + REPAIRS):
        if out.attempts and _deadline.skip("another try at the typed query (the last resort wrote the statement)"):
            break
        out.attempts += 1
        out.chars += len(SYSTEM) + len(asked)
        reply: _Reply = provider.complete(system=SYSTEM, user=asked, response_model=_Reply)
        if (reply.unanswerable or "").strip():
            out.unanswerable = reply.unanswerable.strip()
            return out
        try:
            query = json.loads(_json_text(reply.query_json), object_pairs_hook=_unique_fields)
            if not isinstance(query, dict):
                raise TypeError("expected an object")
        except (ValueError, TypeError) as exc:
            out.refused = f"the reply was not a JSON object ({exc})"
            asked = (user + f"\n\nYOUR REPLY: {reply.query_json[:1500]}\n"
                     f"IT WAS NOT A JSON OBJECT ({str(exc)[:200]}). Reply with one.")
            continue
        fingerprint = json.dumps(query, sort_keys=True)
        if fingerprint in seen:
            # A deterministic compiler already rejected this exact plan. Keep the reason for fallback.
            return out
        seen.add(fingerprint)
        try:
            from pramanyx.sql.grain_intent import expected_grain, extra_group_key, tie_preference
            _check_shape(query)
            root = query.get("object_type")
            entity = find_object_type(graph, root) if isinstance(root, str) and root.strip() else None
            if entity is None or entity.id not in out.entities:
                raise ObjectQueryRefused("Choose the entity being measured from the supplied catalog.")
            _check_distinct(question, query, entity)
            groups = query.get("by")
            if isinstance(groups, list) and all(isinstance(p, str) for p in groups):
                grain = expected_grain(question)
                if grain and grain.entity and re.search(r"\bone row per\b", question, re.I):
                    field = grain.entity.lower().replace(" ", "_")
                    if (any(field in e.properties for e in chosen)
                            and not any(field == path.rsplit(".", 1)[-1].lower() for path in groups)):
                        raise ObjectQueryRefused(f"Group by the requested property {field}, not another category.")
                problem = extra_group_key(question, groups)
                if problem:
                    raise ObjectQueryRefused(problem)
            # A superlative asks for the leaders, even when the model chose LIMIT 1.
            # An explicit single-row request still wins.
            preference = any(tie_preference(question[:m.start()])
                             for m in re.finditer(r"\b(?:for|in)\s+ties\b", question, re.I))
            tie_break = preference or re.search(r"\b(break (?:any |the )?ties|tie[- ]breaker)\b", question, re.I)
            if tie_break and re.search(
                r"\b(?:later|latest|last|higher|highest|larger|largest|descending|reverse)\b[^.?!]{0,38}"
                r"\b(?:in|for)\s+ties\b|\b(?:break (?:any |the )?ties|tie[- ]breaker)\b[^.?!]{0,52}"
                r"\b(?:later|latest|last|higher|highest|larger|largest|descending|reverse)\b", question, re.I,
            ):
                # The object compiler orders secondary keys ascending. A
                # different direction needs SQL, not another identical plan.
                out.unanswerable = "The requested tie-break needs a descending secondary sort."
                return out
            joint = not tie_break and bool(
                re.search(r"\b(most|least|fewest|highest|lowest|largest|smallest|maximum|minimum|ties)\b",
                          question, re.I)
                and not re.search(r"\b(single|only one|just one|(?:top|limit|bottom) (?:1|one))\b", question, re.I))
            if metrics is None:
                metrics = keyed_metrics_for(connection_id, graph.schema_name)
            compiled = compile_object_query(query, graph, dialect=dialect, fiscal_start_month=fiscal,
                                            include_first_ties=joint, overlay=overlay, metrics=metrics)
        except ObjectQueryRefused as exc:
            out.query, out.refused = query, str(exc)
            plan = json.dumps(query, ensure_ascii=False, separators=(",", ":"))
            asked = (user + f"\n\nYOUR QUERY: {plan[:2000]}\nTHE COMPILER REFUSED IT: {str(exc)[:1000]}\n"
                     "Reply with a corrected query, or say what one query cannot express.")
            continue
        out.query, out.sql, out.refused = query, compiled.sql, ""
        out.caption, out.steps, out.chart_type = _said(query)
        return out
    return out


def _json_text(text: str) -> str:
    """The JSON object in a reply that may wrap it in prose or a fence."""
    m = re.search(r"\{.*\}", str(text or ""), re.S)
    return m.group(0) if m else str(text or "")


def _said(query: dict) -> tuple[str, list[str], str]:
    """The query in words: its caption, its steps, the chart job it is."""
    what = []
    for m in query.get("measures") or []:
        if m.get("metric"):
            what.append(str(m["metric"]).replace("_", " "))
        else:
            what.append(f"{m.get('agg', 'count')} {str(m.get('path') or query.get('object_type', '')).replace('_', ' ')}"
                        + (" share" if m.get("divide_by") else ""))
    by = [str(p).split(".")[-1].replace("_", " ") for p in query.get("by") or []]
    caption = " and ".join(what) or str(query.get("object_type", ""))
    if by:
        caption += " by " + ", ".join(by)
    if query.get("start"):
        caption += f" from {query['start']} up to {query.get('end', '')}"
    steps = [f"Read {str(query.get('object_type', '')).replace('_', ' ')}" + (f", the {query['segment']} segment"
                                                                              if query.get("segment") else "")]
    for f in query.get("filters") or []:
        target = f.get("value_path") or f.get("value", f.get("values", ""))
        steps.append(f"Keep {f.get('path')} {f.get('op', '=')} {target}".strip())
    steps.append("Compute " + " and ".join(what))
    if by:
        steps.append("Group by " + ", ".join(by))
    chart = "trend" if query.get("grain") else ("magnitude" if by else "counter")
    return caption, steps, chart


def last_resort_tables(answer: Optional[TypedAnswer]) -> list[str]:
    """The tables a SQL fallback may be shown: the ones the catalog's entities read — never the warehouse."""
    return list(dict.fromkeys(answer.tables)) if answer is not None else []
