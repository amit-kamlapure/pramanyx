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
#: A dimension with at most this many values has them listed (a status, a tier): the model writes a filter's value as the
#: data holds it. A longer one is named without its values (Snowflake's rule: inline values for low-cardinality only).
LISTED_VALUES = 12
#: How many times the compiler's refusal goes back to the model.
REPAIRS = 2

SYSTEM = """You turn a business question into ONE object query over the catalog given. Reply with:
query_json — the query as a JSON object, or "" when one query cannot answer the question;
unanswerable — "" when you wrote a query, else what one object query cannot express.

The query's shape:
{"object_type": <an entity>, "measures": [{"name": <output name>, "agg": "count"|"count_distinct"|"sum"|"avg"|"min"|"max",
  "path": <property, or link.property>, "metric": <an approved metric's name, instead of agg and path>,
  "where": [<filter>], "minus": {<a measure term>}, "divide_by": {<a measure term>}, "scale": 100 for a percentage,
  "decimals": <n>}],
 "filters": [{"path": <property or link.property>, "op": "="|"!="|"in"|"not_in"|">"|">="|"<"|"<="|"is_null"|"not_null",
   "value": <v> | "values": [..], "value_path": <another property, to compare two properties>}],
 "segment": <a segment's name>, "by": [<property or link.property>], "time": <a timestamp property>,
 "start": "YYYY-MM-DD", "end": "YYYY-MM-DD" (exclusive), "grain": "day"|"week"|"month"|"quarter"|"year",
 "order_by": <a measure's name>, "descending": true|false, "limit": <n>}

"by" is the requested grain only. A property qualified by its entity is one grouping, never an implicit
request for that entity's ID. Sorting does not add a grouping. Use the measure name for order_by.
Group keys already break ties in ascending order. Use decimals only on measures needing rounding.

Use only names in the catalog. Count the entity the question counts. Reach another entity's property through a to-one
link, as link.property. A share or a percentage is one measure with "where", divided by the same measure without it,
scale 100. A margin or a difference is one measure "minus" another; it stays an amount unless the question asks for a
percentage. A condition on the thing counted reads that thing's own properties (an item's status, not its order's). A value a property holds is written exactly as the catalog lists it. When an approved metric is what the
question asks for, use it by name; its definition is the organisation's. A period is the dates TODAY gives."""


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
    from pramanyx.semantic.object_query import object_links
    said = _words(question)
    industry_named: dict[str, set] = {}
    for r in getattr(industry, "read", None) or []:
        industry_named.setdefault(r.entity, set()).update(_words(r.text))
    for u in getattr(industry, "unsettled", None) or []:
        for c in u.candidates:
            industry_named.setdefault(c, set()).update(_words(u.text))
    scored = []
    for e in graph.entities.values():
        own = _words(e.id) | _words(e.display_name or "") | _words(getattr(e, "api_name", "") or "")
        own |= industry_named.get(e.id, set())
        for t in e.source_tables or []:
            own |= _words(str(t).rsplit(".", 1)[-1])
        props = sum(1 for p in (e.properties or {}) if (pw := _words(p) - {"eur", "usd", "id"}) and pw <= said)
        keyed = sum(3 for m in named_metrics if str(getattr(m, "entity", "") or "").lower() in
                    {e.id.lower(), str(getattr(e, "api_name", "")).lower()})
        score = len(own & said) * 3 + props + keyed
        if score:
            scored.append((score, e.id))
    chosen = [graph.entities[i] for _, i in sorted(scored, key=lambda s: (-s[0], s[1]))[:MOST_NAMED]]
    for e in list(chosen):
        for link in object_links(graph, e):
            if link.to_one and link.target not in chosen and len(chosen) < MOST_SHOWN:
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
    from pramanyx.routers.ontology import served_ontology_graph
    from pramanyx.semantic.metrics import metrics_named_in
    from pramanyx.semantic.object_query import object_catalog
    graph = served_ontology_graph(connection_id, schema_scope)
    if graph is None or not graph.entities:
        return "", [], graph
    graph = _canvas_graph(graph)
    if not graph.entities:
        return "", [], graph
    named = [m for m in metrics_named_in(question, connection_id, schema_scope) if getattr(m, "status", "") == "approved"]
    from pramanyx.ontology.industry_words import for_connection
    industry = for_connection(question, graph, connection_id)
    chosen = _chosen(question, graph, named, industry)
    if not chosen:
        return "", [], graph
    try:
        from pramanyx.actions.overlay import accepted_object_edits
        overlay = accepted_object_edits(connection_id)
    except Exception:  # noqa: BLE001 — the catalog without the accepted edits still serves
        overlay = None
    by_type = {t["id"]: t for t in object_catalog(graph, overlay).get("object_types", [])}
    from pramanyx.ontology import security
    lines: list[str] = []
    for e in chosen:
        t = by_type.get(e.id)
        if t is None:
            continue
        # a value a reader may not see is never listed: none of an entity whose rows are narrowed for them (a value may
        # be one of the rows withheld), none of a property masked for them
        narrowed = security.row_condition(e, "__rp") is not None and not security.sees_every(e, security.reader())
        lines.append(f"{t['object_type']}" + (f" (time: {t['time']})" if t.get("time") else ""))
        for role in ("measure", "ordinal", "flag", "dimension", "timestamp", "text"):
            names = t["properties"].get(role) or []
            if not names:
                continue
            if role == "dimension":
                said = []
                for n in names[:30]:
                    values = [] if narrowed or security.masked(e, n) else \
                        list((e.properties.get(n).sample_values if e.properties.get(n) else []) or [])
                    said.append(f"{n} [{', '.join(map(str, values))}]" if 0 < len(values) <= LISTED_VALUES else n)
                lines.append(f"  dimension: {'; '.join(said)}")
            else:
                lines.append(f"  {role}: {', '.join(names[:30])}")
        links = [f"{lk['name']} → {lk['to']} [{lk['cardinality']}]" for lk in t.get("links") or [] if lk.get("usable")]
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
    return "\n".join(lines), chosen, graph


def ask(question: str, connection_id: str, *, dialect: str = "duckdb", schema_scope: Optional[str] = None,
        today: str = "", history: str = "", provider: Any = None) -> Optional[TypedAnswer]:
    """The question as one typed query: chosen by the model, compiled by the platform — or None when the question names
    nothing the catalog holds. A ``TypedAnswer`` with no ``sql`` says why: the model's ``unanswerable``, or the
    compiler's last ``refused``."""
    catalog, chosen, graph = catalog_for(question, connection_id, schema_scope=schema_scope)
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
    try:
        from pramanyx.actions.overlay import accepted_object_edits
        overlay = accepted_object_edits(connection_id)
    except Exception:  # noqa: BLE001
        overlay = None
    from pramanyx.kernel.clock import fiscal_start
    asked = user
    from pramanyx.agent import deadline as _deadline
    for _ in range(1 + REPAIRS):
        if out.attempts and _deadline.skip("another try at the typed query (the last resort wrote the statement)"):
            break
        out.attempts += 1
        out.chars += len(SYSTEM) + len(asked)
        reply: _Reply = provider.complete(system=SYSTEM, user=asked, response_model=_Reply)
        if (reply.unanswerable or "").strip() and not (reply.query_json or "").strip():
            out.unanswerable = reply.unanswerable.strip()
            return out
        try:
            query = json.loads(_json_text(reply.query_json))
        except (json.JSONDecodeError, TypeError) as exc:
            out.refused = f"the query was not JSON ({exc.msg if hasattr(exc, 'msg') else exc})"
            asked = user + f"\n\nYOUR REPLY: {str(reply.query_json)[:1500]}\nIT WAS NOT A JSON OBJECT. Reply with one."
            continue
        try:
            from pramanyx.sql.grain_intent import expected_grain, extra_group_key
            groups = query.get("by") if isinstance(query, dict) else None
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
            joint = bool(re.search(r"\b(most|least|fewest|highest|lowest|largest|smallest|maximum|minimum|ties)\b",
                                   question, re.I) and not re.search(
                r"\b(single|only one|just one|(?:top|limit|bottom) (?:1|one))\b", question, re.I))
            compiled = compile_object_query(query, graph, dialect=dialect, fiscal_start_month=fiscal_start(),
                                            include_first_ties=joint,
                                            overlay=overlay, metrics=keyed_metrics_for(connection_id, graph.schema_name))
        except ObjectQueryRefused as exc:
            out.query, out.refused = query, str(exc)
            asked = (user + f"\n\nYOUR QUERY: {json.dumps(query)}\nTHE COMPILER REFUSED IT: {exc}\n"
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
        steps.append(f"Keep {f.get('path')} {f.get('op', '=')} {f.get('value', f.get('values', ''))}".strip())
    steps.append("Compute " + " and ".join(what))
    if by:
        steps.append("Group by " + ", ".join(by))
    chart = "trend" if query.get("grain") else ("magnitude" if by else "counter")
    return caption, steps, chart


def last_resort_tables(answer: Optional[TypedAnswer]) -> list[str]:
    """The tables a SQL fallback may be shown: the ones the catalog's entities read — never the warehouse."""
    return list(dict.fromkeys(answer.tables)) if answer is not None else []
