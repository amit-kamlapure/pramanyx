"""ON-10 — the investigation's half of framing (ROADMAP §3.15, the second movement).

`pramanyx.ontology.framing` resolves a question's words against the declared ontology with no model and no store. This
module does the two things that take more than that. It reads the SERVED graph for the question's scope — the cached
ontology with every declaration overlaid, under the same scope law the ontology doors use — and a person's synonyms.
And, only when the question's words fit several declared definitions equally, it asks a model which of THEM the
question means. The model names one listed definition or none; a name that is not listed chooses nothing
(`frame_question` refuses it and says so). A model never writes a definition here.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Optional

from pydantic import BaseModel, Field

from pramanyx.ontology.framing import DEFAULT_HOPS, Frame, frame_question, frame_reading

logger = logging.getLogger(__name__)


class DefinitionChoice(BaseModel):
    definition: str = Field(default="", description=(
        "The name of the ONE listed definition the question means, copied exactly as listed — or an empty string "
        "when none of them is what the question asks about."))


# `DefinitionChoiceWithConfidence` — the same choice asked to rate its own certainty, behind
# `framing.choice_confidence` — was DELETED 2026-10-04 (phase 0 of the 2027 study, ROADMAP §6
# item 39; kill 6). Its grid never fired (no authored question frames to two usable definitions),
# and the one calibration the platform has taken of a model's stated confidence (CP-2,
# 2026-10-04) found it right 61% of the time at a stated confidence of about 1.0: a number that
# does not separate cannot rank a queue, which is the exit the flag's own entry named.


_CHOOSE_SYSTEM = (
    "You read a business question against definitions its business DECLARED. The question's words fit several of the "
    "listed definitions. Name the ONE the question means, exactly as it is listed, or return an empty string when none "
    "of them is what the question asks about. Never name anything that is not listed.")


def served_graph(connection_id: str, schema_name: Optional[str] = None):
    """The ontology an investigation on this scope reads: the cached graph for the schema — or, with no schema named,
    the connection's own configured schema — with every declaration overlaid. None when none is built. A schema that
    names nothing built is NOT answered with another schema's graph, unless the connection has only one."""
    from pramanyx.ontology.store import list_schemas, load_latest_ontology
    try:
        schema = schema_name
        if not schema:
            from pramanyx.db.registry import get_meta
            schema = (get_meta(connection_id) or {}).get("schema_name") or ""
        graph = load_latest_ontology(connection_id, schema) if schema else None
        if graph is None:
            built = list_schemas(connection_id)
            if len(built) == 1:
                graph = load_latest_ontology(connection_id, built[0])
        return graph
    except Exception as exc:  # noqa: BLE001 — no ontology is a frame with nothing in it, never a failed run
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the served ontology could not be read; the question is framed against nothing",
                 counter="framing.served_graph", conn_id=connection_id)
        return None


def person_synonyms(connection_id: str) -> list:
    """A person's synonyms on this connection — the human tier only: a mined or model-proposed synonym widens
    retrieval elsewhere, but a frame reads the business's words, and "a model suggested it" is not that."""
    try:
        from pramanyx.ontology.vocabulary import synonyms_for
        return [s for s in synonyms_for(connection_id) if s.source == "human"]
    except Exception as exc:  # noqa: BLE001
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "synonyms are an extra way to name a declaration; the frame reads declared names without them",
                 counter="framing.synonyms", conn_id=connection_id)
        return []


def _read_for_its_shape(frame: Optional[Frame]) -> Optional[Frame]:
    """A question that asks to SEE the data tests no driver, and its reading names none: Q3's ended "Starting from
    Order (orders); testing revenue, gender, status." over a table of monthly revenue (2026-10-03)."""
    if frame is not None and frame.defines:
        from pramanyx.agent.question_shape import question_shape
        if question_shape(frame.question) in ("describe", "check"):
            frame.reading = frame_reading(frame, tests=False)
    return frame


def choose_definition(frame: Frame, graph: Any, *, provider: Any = None, synonyms: Any = (),
                      dialect: str = "duckdb", conn_id: str = "", trace_id: str = "",
                      inv_id: str = "", metrics: Any = ()) -> Frame:
    """When the question's words fit several declared definitions equally, a model chooses which of them the question
    means. Unambiguous frames are returned untouched and cost no call."""
    if not frame.ambiguous:
        return frame
    listing = "\n".join(f"- {c.name}: {c.label} — {c.definition}" for c in frame.candidates())
    try:
        if provider is None:
            from pramanyx.llm.provider import get_provider
            provider = get_provider("fast")
        choice = provider.complete(
            system=_CHOOSE_SYSTEM,
            user=f"QUESTION: {frame.question}\n\nDECLARED DEFINITIONS THE WORDS FIT:\n{listing}\n\n"
                 "Which one does the question mean?",
            response_model=DefinitionChoice, temperature=0.0)
    except Exception as exc:  # noqa: BLE001 — an unchosen frame still lists every candidate
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the model could not choose among the declared definitions; the frame keeps all of them",
                 counter="framing.choose")
        return frame
    name = (getattr(choice, "definition", "") or "").strip()
    # Decision record: the menu is the listing the model was SHOWN (name: label — definition),
    # the label is the candidate's index, and "picked none of them" is a real -1 row. The
    # provider-failed path above records nothing — no decision was made there.
    from pramanyx.learning.decisions import record_decision
    _names = [c.name for c in frame.candidates()]
    _menu = [" ".join(f"{c.name}: {c.label} — {c.definition}".split()) for c in frame.candidates()]
    record_decision("framing.definition", frame.question, _menu,
                    label=_names.index(name) if name in _names else -1,
                    chosen=name if name in _names else "", source="llm",
                    conn_id=conn_id, trace_id=trace_id, inv_id=inv_id)
    if not name:
        frame.notes.append("a model read none of the declared definitions as what the question means")
        return frame
    return _read_for_its_shape(frame_question(frame.question, graph, synonyms=synonyms, hops=frame.hops,
                                              dialect=dialect, choice=name, chosen_by="model", metrics=metrics))


def defined_words(connection_id: str) -> list[str]:
    """Every written Definition's word on this connection and its other names — the names from the vocabulary, the one
    synonym store (2026-11-30) — as written. [] when none, or unread."""
    if not connection_id:
        return []
    try:
        from pramanyx.ontology.vocabulary import definition_subject, definition_words
        from pramanyx.record.writers import definitions
        other_names = definition_words(connection_id)
        out: list[str] = []
        for c in definitions(connection_id):
            term, area = str(c.extra.get("term") or ""), str(c.extra.get("area") or "")
            out.extend([term, *other_names.get(definition_subject(term, area), [])])
        return [w for w in dict.fromkeys(w.strip() for w in out) if w]
    except Exception as exc:  # noqa: BLE001 — unread, no Definition's word counts as known: each gate decides as before
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the definitions could not be read", counter="framing.defined", conn_id=connection_id)
        return []


def _said(word: str, question: str) -> bool:
    """The word as written in the question, or its plural ("active customers") — case, spacing and punctuation aside."""
    w = re.sub(r"[^a-z0-9]+", " ", (word or "").lower()).strip()
    q = re.sub(r"[^a-z0-9]+", " ", (question or "").lower())
    return bool(w) and re.search(rf"(?<![a-z0-9]){re.escape(w)}(?:s|es)?(?![a-z0-9])", q) is not None


def framed_terms(question: str, connection_id: str, schema_name: Optional[str] = None) -> list[str]:
    """The words of ``question`` the declared ontology resolves — a rule, a metric, an entity, a person's synonym — as
    written, by the frame the answer's context is given (no model, no warehouse), then each written Definition's word or
    other name the question says (`defined_words`). [] when nothing is known or nothing can be read. One reading for
    every gate that asks whether a word is known: the value probe (a known word is never "not present in this data")
    and the clarify door (a known word is never asked about) — so a Definition's other name is known to both."""
    if not connection_id:
        return []
    out: list[str] = []
    try:
        graph = served_graph(connection_id, schema_name)
        frame = frame_question(question, graph, synonyms=person_synonyms(connection_id)) if graph is not None else None
    except Exception as exc:  # noqa: BLE001 — unread, no word counts as known: each gate decides as before
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the declared ontology could not frame the question", counter="framing.terms",
                 conn_id=connection_id)
        frame = None
    for t in getattr(frame, "terms", None) or []:
        text = str((t.get("text") if isinstance(t, dict) else getattr(t, "text", "")) or "").strip()
        if text:
            out.append(text)
    out.extend(w for w in defined_words(connection_id) if _said(w, question) and w not in out)
    return out


def resolve_frame(question: str, connection_id: str, schema_name: Optional[str] = None, *, dialect: str = "duckdb",
                  provider: Any = None, choose: bool = True, hops: int = DEFAULT_HOPS,
                  trace_id: str = "", inv_id: str = "") -> Optional[Frame]:
    """The frame of ``question`` on its scope, a model's choice included when the words fit several definitions — or
    None when the scope has no ontology."""
    graph = served_graph(connection_id, schema_name)
    if graph is None:
        return None
    synonyms = person_synonyms(connection_id)
    # A scheduled run's question arrives with code-written context in front of it; the frame is
    # of what was ASKED. The context names periods and quotes the last report, and its words are
    # not the person's.
    from pramanyx.automations.temporal import ask_of
    from pramanyx.semantic.object_query import keyed_metrics_for
    metrics = keyed_metrics_for(connection_id, graph.schema_name)     # Arc OC-3
    frame = frame_question(ask_of(question), graph, synonyms=synonyms, hops=hops, dialect=dialect, metrics=metrics)
    if choose and frame.ambiguous:
        frame = choose_definition(frame, graph, provider=provider, synonyms=synonyms, dialect=dialect,
                                  conn_id=connection_id, trace_id=trace_id, inv_id=inv_id, metrics=metrics)
    # PENDING item 12 — a question on a scope that declares definitions and reached none of them is
    # counted (the run's trace id, never the question's text), so how often wording misses is known.
    from pramanyx.ontology.framing_misses import record as _record_miss
    _record_miss(frame, graph, connection_id, schema_name, trace_id=trace_id, inv_id=inv_id)
    return _read_for_its_shape(frame)


def frame_from_state(state: dict, *, dialect: str = "duckdb", provider: Any = None) -> Optional[Frame]:
    """The frame a run carries (the investigation door frames the question before the graph starts and hands the frame
    in), completed with a model's choice when it is still ambiguous — or framed here, for a caller that did not."""
    carried = state.get("ontology_frame")
    connection_id = state.get("connection_id", "") or ""
    schema = state.get("scope_schema", "") or None
    _trace = state.get("trace_id", "") or ""
    _inv = state.get("investigation_id", "") or ""
    if isinstance(carried, dict) and carried.get("question") == state.get("question"):
        try:
            frame = Frame.model_validate(carried)
        except Exception:  # noqa: BLE001 — a hand-edited checkpoint frames again, never reads as a frame
            frame = None
        if frame is not None:
            if not frame.ambiguous:
                return frame
            graph = served_graph(connection_id, schema)
            if graph is None:
                return frame
            from pramanyx.semantic.object_query import keyed_metrics_for
            return choose_definition(frame, graph, provider=provider, synonyms=person_synonyms(connection_id),
                                     dialect=dialect, conn_id=connection_id, trace_id=_trace, inv_id=_inv,
                                     metrics=keyed_metrics_for(connection_id, graph.schema_name))
    if not connection_id:
        return None
    return resolve_frame(state.get("question", "") or "", connection_id, schema, dialect=dialect, provider=provider,
                         trace_id=_trace, inv_id=_inv)


__all__ = ["DefinitionChoice", "choose_definition", "frame_from_state", "person_synonyms", "resolve_frame",
           "served_graph"]
