"""The industry's words for a connection's entities, and the rule that settles a word several of them answer to.

theLook, 2026-12-01: "the gross margin … for items that were not cancelled or returned" — "items" named no entity (the
order line is `OrderItem`, read from `order_items`), so the frame started from the stage's type and a check rewrote a
correct item-level statement. An industry knows what "item" means in its own business, and that it means several
things: an order line, a product, a SKU, a unit in stock. Which one a question means is the real work.

**Where the words come from.** An industry pack's map (`packs/*/ontology.yaml`) lists, per object, the `words` people
use for it in questions, and its `aliases`, the names its tables carry. The pack is the one bound to the connection;
else the one whose id or domains the connection's industry names (its business profile, or the organisation's
declared industry); else the map that matches the most of its tables. A word counts only for an object the map matched
to an entity on this connection (`packs/ontology_map.match_objects`): the data decides which meanings exist here.

**The overlap rule** — a question word several entities answer to is settled in this order, with no model:

1. a person's word wins: a span the entity's own names or a person's synonym already cover is not read here at all;
2. the longer phrase wins: "order items", "stock items", "line items" each name one thing;
3. what the question asks of it: a property or a stored value the question names that only one candidate holds
   ("returned" — the order line's `returned_at`; "cancelled" — a status the order line holds);
4. the link graph: the candidate that reaches the others the question names by measured to-one links;
5. still tied: no guess. The word stays unsettled and is said so, with its candidates, to whoever reads the question.

A word read this way is an industry word nobody here confirmed: every reading that uses one says so
(`IndustryRead.said`). A person's confirmation makes it a synonym (`ontology/vocabulary.py`), and step 1 takes over.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Optional

#: Words that never decide which entity a word means: they name keys, moments and units, not the thing.
_GENERIC = frozenset({"id", "at", "date", "time", "eur", "usd", "created", "updated", "is", "the", "of"})
_CACHE_SECONDS = 60.0
_cache: dict[tuple, tuple[float, Any]] = {}


def _words(text: str) -> list[str]:
    out = []
    text = re.sub(r"(?<=\w)-(?=\w)", "", str(text or ""))             # "E-commerce" is one word, as "ecommerce" is
    for w in re.findall(r"[a-z0-9]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", text).lower().replace("_", " ")):
        out.append(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w)
    return out


@dataclass(frozen=True)
class IndustryRead:
    """A question word read as an entity: its words, where it sits, the entity, and how the rule settled it."""
    text: str
    start: int
    end: int
    entity: str
    how: str
    pack: str
    #: The person chose this reading when asked (`ambiguity_ledger.keep_word`): theirs, not the rule's.
    chosen: bool = False

    @property
    def said(self) -> str:
        if self.chosen:
            return f"Read “{self.text}” as {self.entity}, as you chose when asked"
        return (f"Read “{self.text}” as {self.entity}: a word the {self.pack} pack gives it, not yet confirmed here"
                + (f" ({self.how})" if self.how else ""))


@dataclass(frozen=True)
class Unsettled:
    """A question word several entities answer to that nothing in the question decides between."""
    text: str
    start: int
    end: int
    candidates: tuple[str, ...]
    pack: str

    @property
    def said(self) -> str:
        return f"“{self.text}” can mean {' or '.join(self.candidates)} here; nothing in the question says which"


@dataclass
class Reading:
    pack: str = ""
    read: list[IndustryRead] = field(default_factory=list)
    unsettled: list[Unsettled] = field(default_factory=list)

    def names_for(self, entity_id: str) -> list[list[str]]:
        """The question's own words that name ``entity_id`` here — what a reader adds to the entity's names."""
        return [_words(r.text) for r in self.read if r.entity == entity_id]

    def steps(self) -> list[str]:
        return [r.said for r in self.read] + [u.said for u in self.unsettled]


# ── which pack, and its words on this connection ─────────────────────────────────────────────

def _industry_text(connection_id: str, schema: str) -> str:
    try:
        from pramanyx.starters import connection_industry
        return connection_industry(connection_id, schema) or ""
    except Exception as exc:  # noqa: BLE001 — no industry known: the data decides
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "industry words: the connection's industry", counter="industry_words.industry")
        return ""


def _map_packs() -> list[tuple[str, Any, list[str]]]:
    """Every pack with a map: ``(id, its map with its parents folded in, the words that name its industry)`` — read
    once a minute, not once a question."""
    hit = _cache.get(("__packs__",))
    if hit and time.monotonic() - hit[0] < _CACHE_SECONDS:
        return hit[1]
    from pramanyx.packs.ontology_map import load_pack_by_id, resolve_ontology
    from pramanyx.packs.roots import all_pack_ids
    out = []
    for pid in all_pack_ids():
        po = resolve_ontology(pid)
        if po is None or not po.objects:
            continue
        pack = load_pack_by_id(pid)
        manifest = getattr(pack, "manifest", None)
        said = set(_words(pid)) | {w for d in (getattr(manifest, "domains", None) or []) for w in _words(d)}
        said |= set(_words(getattr(manifest, "industry", "") or ""))
        out.append((pid, po, sorted(said - {"core", "extended", "map", "base"})))
    _cache[("__packs__",)] = (time.monotonic(), out)
    return out


def pack_for(graph, connection_id: str, schema: str) -> tuple[str, Any, dict[str, str]]:
    """``(pack id, its map, object name → entity id)`` for this connection, or ``("", None, {})``."""
    from pramanyx.packs.ontology_map import bound_pack_ids, match_objects, resolve_ontology
    bound = [p for p in bound_pack_ids(connection_id, schema) if resolve_ontology(p) is not None]
    candidates = []
    industry = set(_words(_industry_text(connection_id, schema)))
    for pid, po, said in _map_packs():
        matched = match_objects(po, graph)
        if not matched:
            continue
        named = len(industry & set(said))
        candidates.append((pid in bound, named, len(matched), pid, po, matched))
    if not candidates:
        return "", None, {}
    # bound first; then the industry the connection says it is; then the map its tables answer to best — and a map
    # that matches under three of them is a coincidence of table names, not this business
    best = max(candidates, key=lambda c: (c[0], c[1], c[2], c[3]))
    if not best[0] and not best[1] and best[2] < 3:
        return "", None, {}
    return best[3], best[4], best[5]


def words_on(graph) -> tuple[str, dict[tuple[str, ...], set[str]]]:
    """``(pack, phrase → the entity ids it names)`` on this graph's connection, cached for a minute."""
    conn, schema = str(getattr(graph, "connection_id", "") or ""), str(getattr(graph, "schema_name", "") or "")
    key = (conn, schema, tuple(sorted((e.id, tuple(e.source_tables or [])) for e in graph.entities.values())))
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < _CACHE_SECONDS:
        return hit[1]
    pack, po, matched = "", None, {}
    try:
        pack, po, matched = pack_for(graph, conn, schema)
    except Exception as exc:  # noqa: BLE001 — no pack read: the question is read on its own names, as before
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "industry words: the pack", counter="industry_words.pack")
    phrases: dict[tuple[str, ...], set[str]] = {}
    for obj in (po.objects if po is not None else []):
        eid = matched.get(obj.name)
        if not eid or eid not in graph.entities:
            continue
        for w in [obj.name, *obj.aliases, *(getattr(obj, "words", None) or [])]:
            ph = tuple(_words(w))
            if ph:
                phrases.setdefault(ph, set()).add(eid)
    value = (pack, phrases)
    _cache[key] = (time.monotonic(), value)
    return value


def person_words(synonyms) -> list[str]:
    """The words of a person's synonyms — `Synonym` rows or ``(subject_kind, subject_id, synonym)``."""
    out = []
    for row in synonyms or []:
        word = getattr(row, "synonym", None) if not isinstance(row, (tuple, list)) else (row[2] if len(row) > 2 else "")
        if word:
            out.append(str(word))
    return out


def for_connection(question: str, graph, connection_id: str) -> Reading:
    """`read` with the person's synonyms on ``connection_id`` — the human tier only, as the frame reads them — and the
    words they settled when asked."""
    person: list = []
    try:
        from pramanyx.ontology.vocabulary import synonyms_for
        person = [s for s in synonyms_for(connection_id) if getattr(s, "source", "") == "human"]
    except Exception as exc:  # noqa: BLE001 — without them an entity's own names still come first
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "industry words: a person's synonyms", counter="industry_words.person")
    return read(question, graph, person=person_words(person), kept=kept_for(connection_id))


# ── reading a question ───────────────────────────────────────────────────────────────────────

def _own_spans(seq: list[str], graph, person: set[tuple[str, ...]]) -> set[int]:
    """Positions a person's word, an entity's own name or a property's name already cover: not read here."""
    names: set[tuple[str, ...]] = set(person)
    for e in graph.entities.values():
        for t in (e.id, e.display_name or "", getattr(e, "api_name", "") or "", *(e.source_tables or [])):
            ph = tuple(_words(str(t).rsplit(".", 1)[-1]))
            if ph:
                names.add(ph)
        for p in e.properties or {}:
            ph = tuple(w for w in _words(p) if w not in _GENERIC)
            if len(ph) >= 2:                                  # "product department": a property, not a product
                names.add(ph)
    covered: set[int] = set()
    for ph in names:
        n = len(ph)
        for i in range(len(seq) - n + 1):
            if tuple(seq[i:i + n]) == ph:
                covered |= set(range(i, i + n))
    return covered


def _named(seq: list[str], graph) -> set[str]:
    """The entities the question names by their own names."""
    out = set()
    for e in graph.entities.values():
        for t in (e.id, e.display_name or "", *(e.source_tables or [])):
            ph = _words(str(t).rsplit(".", 1)[-1])
            if ph and any(seq[i:i + len(ph)] == ph for i in range(len(seq) - len(ph) + 1)):
                out.add(e.id)
                break
    return out


def _asked(graph, seq: list[str], span: range) -> set[str]:
    """The entities holding something the question asks for — a property whose words it says, or a value one stores —
    said outside the word being read; each entity once per thing it holds, as ``entity_id:property``."""
    outside = [w for i, w in enumerate(seq) if i not in span]
    said, text = set(outside), " ".join(outside)
    hits: set[str] = set()
    for e in graph.entities.values():
        for pname, p in (e.properties or {}).items():
            if pname == "id" or pname.endswith("_id"):
                continue
            pw = [w for w in _words(pname) if w not in _GENERIC]
            if pw and all(w in said for w in pw):
                hits.add(f"{e.id}:{pname}")
                continue
            for v in (getattr(p, "sample_values", None) or [])[:50]:
                vw = _words(v)
                if vw and len(" ".join(vw)) > 3 and re.search(rf"\b{re.escape(' '.join(vw))}\b", text):
                    hits.add(f"{e.id}:{pname}")
                    break
    return hits


def _reach(graph, eid: str) -> set[str]:
    from pramanyx.ontology.framing import to_one_reach
    return to_one_reach(graph, eid, 2)


def _score(graph, eid: str, asked: set[str], named: set[str]) -> tuple[int, int, int]:
    """How well ``eid`` answers the question: what it holds or reaches by measured to-one links of what is asked (a
    question is answered from one object, reading its parents), then what it holds itself, then the others the question
    names that it reaches."""
    reach = _reach(graph, eid)
    holds = {a.split(":", 1)[1] for a in asked if a.split(":", 1)[0] == eid}
    reached = {a.split(":", 1)[1] for a in asked if a.split(":", 1)[0] in reach}
    return len(reached), len(holds), len((named - {eid}) & reach)


def kept_for(connection_id: str) -> dict[str, str]:
    """The words the person asking settled when asked on this connection — ``{word: entity id}``; {} when nobody is
    known or none were kept."""
    try:
        from pramanyx.db.history import person_now
        from pramanyx.org.context import current_org_id
        from pramanyx.semantic.ambiguity_ledger import kept_words
        who = person_now()
        return kept_words(connection_id, who, current_org_id() or "") if who and connection_id else {}
    except Exception as exc:  # noqa: BLE001 — unread, the rule settles what it can and says the rest
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "industry words: the person's kept picks", counter="industry_words.kept")
        return {}


def read(question: str, graph, *, person: Optional[list] = None, kept: Optional[dict] = None) -> Reading:
    """The question's industry words, each read as one entity by the overlap rule or said to be unsettled. ``person``
    is the person's synonyms' words (they win before this reads anything); ``kept`` the words the person settled when
    asked, ``{word: entity id}`` — read for the person asking when not given."""
    if graph is None or not getattr(graph, "entities", None):
        return Reading()
    if kept is None:
        kept = kept_for(str(getattr(graph, "connection_id", "") or ""))
    pack, phrases = words_on(graph)
    if not phrases:
        return Reading(pack=pack)
    seq = _words(question)
    taken = _own_spans(seq, graph, {tuple(_words(p)) for p in person or [] if _words(p)})
    found: list[tuple[int, int, set[str]]] = []
    for ph in sorted(phrases, key=len, reverse=True):               # the longer phrase wins its words
        n = len(ph)
        for i in range(len(seq) - n + 1):
            span = set(range(i, i + n))
            if tuple(seq[i:i + n]) == ph and not span & taken:
                found.append((i, i + n, set(phrases[ph])))
                taken |= span
    named = _named(seq, graph) | {next(iter(c)) for _s, _e, c in found if len(c) == 1}
    out = Reading(pack=pack)
    words = re.findall(r"[A-Za-z0-9]+", question or "")
    picks = {" ".join(_words(k)): v for k, v in (kept or {}).items()}
    for start, end, cands in sorted(found):
        text = " ".join(words[start:end]) if len(words) == len(seq) else " ".join(seq[start:end])
        pick = picks.get(" ".join(seq[start:end]))
        if pick in cands:                                         # the person settled this word when asked
            out.read.append(IndustryRead(text, start, end, pick, "", pack, chosen=True))
            continue
        if len(cands) == 1:
            out.read.append(IndustryRead(text, start, end, next(iter(cands)), "", pack))
            continue
        asked = _asked(graph, seq, range(start, end))
        scored = sorted(((*_score(graph, c, asked, named), c) for c in cands), reverse=True)
        top, second = scored[0], scored[1]
        if top[:3] > second[:3]:
            how = ("it answers more of what the question asks" if top[0] > second[0]
                   else "it holds what the question asks itself" if top[1] > second[1]
                   else "it reaches the others the question names")
            out.read.append(IndustryRead(text, start, end, top[3], how, pack))
        else:
            out.unsettled.append(Unsettled(text, start, end, tuple(sorted(cands)), pack))
    return out
