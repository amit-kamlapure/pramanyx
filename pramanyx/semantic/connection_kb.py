"""Per-connection knowledge — the Semantic Layer's business definitions, read per question.

ONE STORE WITH DEFINITIONS (the user, 2026-11-14: "Semantic Layer and Definition can be made one"). An entry is a
Definition (a Record claim of kind ``definition``, `record/writers.py`): its title is the definition's word, its body
what the word means, its tags the word's other names — kept in the vocabulary, the one synonym store
(`ontology/vocabulary.py`, subject kind ``definition``, since 2026-11-30) — and its kind (metric, synonym, rule, join, note) and id ride on
the claim. Writing one is a person's (tier declared); removing one withdraws it, its wording kept — the JSON file this
module wrote until then deleted it. Every reader below — the SQL writer's prompt, the definitional answer, the schema
linker's hints — reads Definitions through the same functions, so nothing that read the knowledge base moved. A
connection's old file is folded in once, on first read, and kept beside as ``*.json.folded``.

Storage:  the Record (claims of kind ``definition``), formerly data/knowledge_{conn_id}.json
Vectors:  Qdrant collection  pramanyx_connection_kb  (filtered by connection_id)

Entry shape:
{
  "id":           "mrr_definition",
  "title":        "Monthly Recurring Revenue (MRR)",
  "kind":         "metric" | "synonym" | "rule" | "join" | "note",
  "body":         "MRR = SUM of active subscription amounts billed monthly.",
  "tags":         ["mrr", "revenue", "subscription"],
  "connection_id": "conn_abc123"
}
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from pathlib import Path
from typing import Literal

# IN-4: the data home once `migrate-state` has run, the checkout until then. A module constant
# like its siblings — resolved at import, which a deployment does after the marker is written.
from pramanyx.db.home import rehome as _rehome  # noqa: E402
_DATA_DIR = _rehome(Path(__file__).parent.parent.parent / "data")
_COLLECTION = "pramanyx_connection_kb"
_MIN_SCORE   = 0.55   # lower than general KB — these are domain-specific so cast wider
_TOP_K       = 4

KnowledgeKind = Literal["metric", "synonym", "rule", "join", "note"]


# ── Data class ────────────────────────────────────────────────────────────────

class KnowledgeEntry:
    def __init__(
        self,
        id: str,
        title: str,
        body: str,
        kind: KnowledgeKind = "note",
        tags: list[str] | None = None,
        connection_id: str = "",
        standing: dict | None = None,
        area: str = "",
    ) -> None:
        self.standing      = standing or {}     # the Definition's: tier, owner, approved_by
        self.area          = area               # the area it is defined in (one word may mean more than one thing)
        self.suggested: dict | None = None      # set when a write was filed as a suggested edit for its owner
        self.id            = id
        self.title         = title
        self.body          = body
        self.kind          = kind
        self.tags          = tags or []
        self.connection_id = connection_id

    def to_dict(self) -> dict:
        return {
            "id":            self.id,
            "title":         self.title,
            "body":          self.body,
            "kind":          self.kind,
            "tags":          self.tags,
            "connection_id": self.connection_id,
            "area":          self.area,
            **({"standing": self.standing} if self.standing else {}),
            **({"suggested": self.suggested} if self.suggested else {}),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "KnowledgeEntry":
        return cls(
            id=d.get("id", str(uuid.uuid4())[:8]),
            title=d.get("title", ""),
            body=d.get("body", ""),
            kind=d.get("kind", "note"),
            tags=d.get("tags", []),
            connection_id=d.get("connection_id", ""),
            area=d.get("area", "") or "",
        )

    def _stable_id(self) -> str:
        key = f"{self.connection_id}:{self.id}"
        return hashlib.sha1(key.encode()).hexdigest()[:16]

    def render(self) -> str:
        kind_label = {
            "metric":  "METRIC DEFINITION",
            "synonym": "SYNONYM",
            "rule":    "BUSINESS RULE",
            "join":    "JOIN GUIDANCE",
            "note":    "NOTE",
        }.get(self.kind, "NOTE")
        tag_str = f"  [{', '.join(self.tags)}]" if self.tags else ""
        return f"── {self.title} ({kind_label}){tag_str}\n{self.body}"


# ── Persistence ───────────────────────────────────────────────────────────────

def _path(connection_id: str) -> Path:
    return _DATA_DIR / f"knowledge_{connection_id}.json"


def purge_connection(connection_id: str) -> int:
    """Delete this connection's entire knowledge store — the JSON file (source of
    truth) and all its vector points (catalog-delete cascade). Returns 1 if a JSON
    file was removed, else 0. The vector purge is best-effort."""
    try:
        from qdrant_client.models import FieldCondition, Filter, MatchValue
        from pramanyx.semantic.vector_store import delete_by_filter
        delete_by_filter(_COLLECTION, Filter(must=[
            FieldCondition(key="connection_id", match=MatchValue(value=connection_id)),
        ]))
    except Exception as e:
        # Vector index is best-effort; the JSON file is the source of truth.
        from pramanyx.kernel.errors import tolerate
        tolerate(e, "connection_kb purge: vector delete", counter="connection_kb.purge.vector")
    from pramanyx.record.writers import definitions, withdraw_definition
    gone = 0
    for c in definitions(connection_id):
        if withdraw_definition(connection_id=connection_id, term=str(c.extra.get("term") or ""),
                               area=str(c.extra.get("area") or ""), by_platform=True, by="connection removed",
                               reason="the connection was removed"):
            gone += 1
    p = _path(connection_id)
    if p.exists():
        p.unlink()
        gone = gone or 1
    return gone


def _fold_legacy_file(connection_id: str) -> None:
    """A connection's knowledge file from before Definitions, folded into them once: each entry becomes a Definition
    at tier said — no person is known to have declared it here — and the file is kept as ``*.json.folded``."""
    p = _path(connection_id)
    if not p.exists():
        return
    try:
        raw = json.loads(p.read_text())
    except Exception as exc:  # noqa: BLE001 — an unreadable file is left where it is, said
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "a connection's knowledge file could not be read to fold into Definitions; it is left in place",
                 counter="connection_kb.fold")
        return
    from pramanyx.record.writers import write_definition
    for d in raw if isinstance(raw, list) else []:
        e = KnowledgeEntry.from_dict(d)
        if (e.title or "").strip() and (e.body or "").strip():
            write_definition(connection_id=connection_id, term=e.title, text=e.body, by="knowledge-base file",
                             aliases=e.tags, kind=e.kind, entry_id=e.id, by_person=False)
    p.rename(p.with_suffix(".json.folded"))


def _entry_of(claim, words: dict | None = None) -> KnowledgeEntry:
    """A Definition as an entry; its tags its other names, read from the vocabulary (``words``: the connection's
    `definition_words`, read once by a caller listing many)."""
    from pramanyx.ontology.vocabulary import definition_subject, definition_words
    from pramanyx.record.writers import definition_term
    term = str(claim.extra.get("term") or "")
    area = str(claim.extra.get("area") or "")
    if words is None:
        words = definition_words(claim.about.key)
    default_id = definition_term(term) + (f"-in-{definition_term(area)}" if definition_term(area) else "")
    return KnowledgeEntry(id=str(claim.extra.get("entry_id") or default_id), title=term,
                          body=claim.statement.text, kind=claim.extra.get("kb_kind") or "note",
                          tags=list(words.get(definition_subject(term, area), [])), connection_id=claim.about.key,
                          area=area,
                          standing={"tier": claim.tier, "owner": claim.owner, "approved_by": claim.extra.get("approved_by", ""),
                                    "area": area, "links": claim.extra.get("links") or [],
                                    "suggestions": len(claim.extra.get("suggestions") or [])})


def load_entries(connection_id: str) -> list[KnowledgeEntry]:
    """The connection's current Definitions, as entries."""
    from pramanyx.ontology.vocabulary import definition_words, fold_definition_aliases
    from pramanyx.record.writers import definitions
    _fold_legacy_file(connection_id)
    # the one-off fold of the Definitions' other names into the vocabulary, beside the legacy file's (once-marked)
    fold_definition_aliases(connection_id)
    words = definition_words(connection_id)
    return [_entry_of(c, words) for c in definitions(connection_id) if (c.extra.get("term") or "").strip()]


def area_entries(connection_id: str, own: list[KnowledgeEntry] | None = None) -> list[KnowledgeEntry]:
    """The Definitions this connection is given from its Areas (the Atlas plan's A8, 2026-11-25): a Definition placed in
    an Area holds for every connection the Area spans, so a published one written on another connection, in an Area
    this connection is in, is this connection's too. A draft never travels; this connection's own Definition of the same
    word in the same Area stands over it; a Definition placed in no Area stays on its connection. Definitions are the
    organisation's words, not rows: they are read within the organisation, as every Definition is."""
    from pramanyx.record.writers import definition_term, definitions
    from pramanyx.semantic.areas import areas_for
    here = {str(a.get("id")) for a in areas_for(connection_id) if a.get("id") and a.get("id") != "other"}
    if not here:
        return []
    mine = {(definition_term(e.title), definition_term(e.area)) for e in (own if own is not None else load_entries(connection_id))}
    from pramanyx.ontology.vocabulary import definition_words
    out: list[KnowledgeEntry] = []
    words: dict[str, dict] = {}
    for c in definitions(""):
        term, area = str(c.extra.get("term") or "").strip(), str(c.extra.get("area") or "")
        key = (definition_term(term), definition_term(area))
        if not term or c.about.key == connection_id or c.tier != "approved" or area not in here or key in mine:
            continue
        mine.add(key)         # one word in one Area once: two connections publishing it give the first read
        if c.about.key not in words:
            words[c.about.key] = definition_words(c.about.key)
        out.append(_entry_of(c, words[c.about.key]))
    return out


def save_entries(connection_id: str, entries: list[KnowledgeEntry]) -> None:
    """Write each entry as a Definition (what a whole-list save meant: these are the entries)."""
    for e in entries:
        upsert_entry(connection_id, e)


def _who() -> tuple[str, bool]:
    """Who writes: the person the request acts for, else no person."""
    try:
        from pramanyx.security.authz import acting_person
        who = acting_person(None) or ""
    except Exception:  # noqa: BLE001 — outside a request there is no person
        who = ""
    return (who, True) if who else ("knowledge base", False)


def upsert_entry(connection_id: str, entry: KnowledgeEntry) -> KnowledgeEntry:
    """Write an entry as the Definition of its title. An entry whose title changed withdraws the Definition of the old
    one: the id stays the entry's, the word is the Definition's."""
    from pramanyx.record.writers import (
        NotTheOwner,
        definition_term,
        suggest_definition_edit,
        withdraw_definition,
        write_definition,
    )
    entry.connection_id = connection_id
    if not entry.id:
        entry.id = (definition_term(entry.title) + (f"-in-{definition_term(entry.area)}" if definition_term(entry.area)
                                                    else "")) or str(uuid.uuid4())[:8]
    who, person = _who()
    previous = next((e for e in load_entries(connection_id) if e.id == entry.id), None)
    try:
        if previous is not None and (definition_term(previous.title), definition_term(previous.area)) != \
                (definition_term(entry.title), definition_term(entry.area)):
            withdraw_definition(connection_id=connection_id, term=previous.title, area=previous.area, by=who,
                                reason=f"renamed to {entry.title}")
        write_definition(connection_id=connection_id, term=entry.title, text=entry.body, by=who, aliases=entry.tags,
                         kind=entry.kind, entry_id=entry.id, by_person=person, area=entry.area)
    except NotTheOwner:
        # Someone else's definition: the change is a suggested edit for its owner, and the wording stands until then.
        entry.suggested = suggest_definition_edit(connection_id=connection_id, term=(previous or entry).title,
                                                  area=(previous or entry).area, by=who, text=entry.body,
                                                  aliases=entry.tags)
        return entry
    _index_entry(entry)
    _invalidate_linker_hints(connection_id)
    return entry


def delete_entry(connection_id: str, entry_id: str) -> bool:
    """Withdraw the entry's Definition — its wording kept, never deleted."""
    from pramanyx.record.writers import withdraw_definition
    entry = next((e for e in load_entries(connection_id) if e.id == entry_id), None)
    if entry is None:
        return False
    withdraw_definition(connection_id=connection_id, term=entry.title, area=entry.area, by=_who()[0], reason="removed")
    _delete_from_index(connection_id, entry_id)
    _invalidate_linker_hints(connection_id)
    return True


def _invalidate_linker_hints(connection_id: str) -> None:
    """Refresh the schema-linker's per-connection hint cache after a KB edit."""
    try:
        from pramanyx.tools.schema_linker import invalidate_hints
        invalidate_hints(connection_id)
    except Exception:
        pass


# ── Vector index ──────────────────────────────────────────────────────────────
# Repointed at pramanyx.semantic.vector_store (the working Qdrant wrapper). The old
# path imported get_qdrant_client / VECTOR_SIZE from embedder.py — neither symbol
# exists there — so every index and search raised ImportError, was swallowed by a
# bare `except: pass`, and retrieval silently degraded to an UNRANKED entries[:k].
# Wave C2 fix: use the public wrapper (same substrate the context graph uses), count
# failures through tolerate, and make the fallback a RANKED lexical rank.

def _entry_payload(entry: KnowledgeEntry) -> dict:
    return {
        "connection_id": entry.connection_id,
        "entry_id":      entry.id,
        "title":         entry.title,
        "body":          entry.body,
        "kind":          entry.kind,
        "tags":          entry.tags,
    }


def _index_entry(entry: KnowledgeEntry) -> None:
    try:
        from pramanyx.semantic.embedder import embed_one
        from pramanyx.semantic.vector_store import ensure_collection, upsert
        ensure_collection(_COLLECTION)
        text = f"{entry.title}\n{entry.body}"
        if entry.tags:
            text += "\n" + " ".join(entry.tags)
        upsert(_COLLECTION, [{
            "id": f"{entry.connection_id}:{entry.id}",
            "vector": embed_one(text),
            "payload": _entry_payload(entry),
        }])
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "connection-KB vector index is best-effort; the JSON file is the "
                      "source of truth", counter="connection_kb.index")


def _delete_from_index(connection_id: str, entry_id: str) -> None:
    try:
        from qdrant_client.models import FieldCondition, Filter, MatchValue
        from pramanyx.semantic.vector_store import delete_by_filter
        delete_by_filter(_COLLECTION, Filter(must=[
            FieldCondition(key="connection_id", match=MatchValue(value=connection_id)),
            FieldCondition(key="entry_id",      match=MatchValue(value=entry_id)),
        ]))
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "connection-KB vector delete is best-effort", counter="connection_kb.delete")


def rebuild_index(connection_id: str) -> int:
    """Re-index all entries for a connection. Returns count indexed."""
    entries = load_entries(connection_id)
    for e in entries:
        _index_entry(e)
    return len(entries)


# ── Retrieval ─────────────────────────────────────────────────────────────────

def _lexical_rank(question: str, entries: list, top_k: int) -> list:
    """Deterministic token-overlap rank — the floor when Qdrant is unreachable. The
    old fallback returned entries[:top_k] (arbitrary order); this at least RANKS by
    relevance, so an unavailable vector store degrades to worse recall, never to
    unranked noise (the connection-KB analogue of the context-graph search floor)."""
    import re
    q = {t for t in re.findall(r"[a-z0-9_]+", (question or "").lower()) if len(t) > 2}
    if not q:
        return entries[:top_k]
    scored = [(len({t for t in re.findall(r"[a-z0-9_]+", e.render().lower()) if len(t) > 2} & q), e)
              for e in entries]
    scored.sort(key=lambda x: x[0], reverse=True)
    return [e for _s, e in scored[:top_k]]


#: The PROMPT header — an instruction addressed to a model. Reader-facing renders
#: must never carry it (see retrieve_for_reader).
_PROMPT_HEADER = ("DOMAIN KNOWLEDGE — what words mean on this connection. Each says whose word it is: one APPROVED BY ITS "
                  "OWNER is the business's definition, used exactly when writing SQL; one NOT YET APPROVED is someone's "
                  "wording — use it, and say in the answer that its definition is not yet approved; one only SAID is a "
                  "hint, never the definition.")


_TIER_ORDER = {"approved": 0, "declared": 1}


def _behind(entry, connection_id: str) -> tuple[int, int]:
    """The standing of the person behind a definition — who published it, else who owns it — in its own area, as a
    sort key (punch list 86): within a tier, an area's owner's word first, then the person whose answers in that area
    were most often right. Never across tiers; relevance orders what stands equal."""
    st = entry.standing or {}
    person = str(st.get("approved_by") or st.get("owner") or "")
    area = str(st.get("area") or "")
    if not person or not area:
        return (0, 0)
    try:
        from pramanyx.semantic.areas import standing
        owner, right = standing(person, area, connection_id)
    except Exception as exc:  # noqa: BLE001 — unread standing orders nothing
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "a definition's standing could not be read", counter="connection_kb.standing")
        return (0, 0)
    return (-owner, -right)


def standing_words(standing: dict) -> str:
    """Whose word a Definition is, for the planner (2026-11-17: an owner's approval changed nothing the model saw — the
    block said "use these exactly" of every definition, approved or not, and named no owner)."""
    tier = str((standing or {}).get("tier") or "")
    owner = str((standing or {}).get("owner") or "").strip()
    by = str((standing or {}).get("approved_by") or "").strip()
    area = str((standing or {}).get("area") or "").strip()
    where = f"in {area}: " if area else ""
    if tier == "approved":
        said = f"{where}APPROVED BY ITS OWNER{f' ({by or owner})' if (by or owner) else ''}"
    elif tier == "declared":
        said = f"{where}NOT YET APPROVED by its owner{f' ({owner})' if owner else ''}"
    else:
        said = f"{where}SAID only, never approved — a hint, not the definition"
    links = [f"{link.get('kind')} {link.get('label') or link.get('ref')}" for link in (standing or {}).get("links") or []
             if link.get("kind") in ("table", "metric", "definition")]
    return said + (f"; refers to {', '.join(links[:6])}" if links else "")


def _render_block(entries: list, header: str | None = _PROMPT_HEADER, home: str = "") -> str:
    if not entries:
        return ""
    lines = [header] if header else []
    for e in entries:
        if lines:
            lines.append("")
        # The planner is told whose word each is — and, for one written on another connection of its Area (A8), that it
        # holds across the Area; a reader's answer gets the definition's own prose.
        elsewhere = home and getattr(e, "connection_id", "") not in ("", home)
        lines.append(e.render() + (f"\n   [{standing_words(e.standing)}"
                                   f"{'; defined on another connection, for every connection its Area spans' if elsewhere else ''}]"
                                   if header else ""))
    return "\n".join(lines)


def retrieve_for_reader(question: str, connection_id: str, top_k: int = _TOP_K) -> str:
    """The same relevant entries rendered as part of an ANSWER — no instruction header.

    ``retrieve_for_question`` writes a prompt block whose first line tells a MODEL what
    to do with the definitions; the definitional chat path once appended that block
    verbatim to the user's answer. A reader gets the entries' own prose and nothing
    addressed to someone else."""
    return _render_block(_relevant_entries(question, connection_id, top_k), header=None)


def definition_standing(entry, connection_id: str):
    """Where a Definition stands in the one order (`trust.standing`, A2): published before a draft, a draft before one
    only said; within those, its Area's contact's word first, then the person most often right there (punch list 86);
    then the answers that drew on it this month (A1); then the newest."""
    from pramanyx.discover.usage import answers_of
    from pramanyx.trust.standing import Standing
    tier = str((entry.standing or {}).get("tier") or "")
    owner, right = _behind(entry, connection_id)
    title = str(getattr(entry, "title", "") or "")
    ref = f"{getattr(entry, 'connection_id', '') or connection_id}/{title}/{getattr(entry, 'area', '') or ''}"
    # A2b — a published Definition an eval showed reaching an answer stands on a person's word AND the data's
    # (`evals.context_layer`): "both", above one only a person vouches for
    person = tier in _TIER_ORDER
    measured = person and tier != "declared" and bool(title) and _measured_by_eval(ref)
    return Standing(tier=("both" if measured else "person") if person else "said", draft=tier == "declared",
                    owner_word=owner < 0, right=-right,
                    uses=answers_of("definition", f"{getattr(entry, 'connection_id', '') or connection_id}/{title}/"
                                  f"{getattr(entry, 'area', '') or ''}") if title else None)


def _measured_by_eval(ref: str) -> bool:
    try:
        from pramanyx.evals.context_layer import measured
        return measured("definition", ref)
    except Exception:  # noqa: BLE001 — unread, not measured: nothing is claimed of it
        return False


def order_definitions(entries: list, connection_id: str) -> list:
    """The relevant Definitions in the one order — a stable sort, so relevance orders what stands equal."""
    from pramanyx.trust.standing import order
    return order(entries, lambda e: definition_standing(e, connection_id))


def retrieve_for_question(question: str, connection_id: str, top_k: int = _TOP_K) -> str:
    """Return a formatted block of relevant knowledge entries for *question*,
    headed for PROMPT injection.

    Returns empty string if nothing is relevant or if the knowledge store is
    empty — callers should skip injecting when the result is falsy.

    One authority order (2026-11-17): of the relevant entries, a published definition is read before a draft and a
    draft before one only said. A word the organisation defines differently in two areas of the business is said
    first, with the area the question chose — or the instruction to answer each meaning, named, never one picked.
    """
    entries = order_definitions(_relevant_entries(question, connection_id, top_k), connection_id)
    # each Definition put in front of the model writing an answer, as Discover names it (A1: "used in N answers")
    from pramanyx.trust.answer_inputs import note_given
    for e in entries:
        title = str(getattr(e, "title", "") or "")
        if title:   # under the connection it was written on — one from its Area (A8) is that connection's Definition
            note_given("definition", f"{getattr(e, 'connection_id', '') or connection_id}/{title}/{getattr(e, 'area', '') or ''}", title)
    rivals = ""
    try:
        from pramanyx.semantic.areas import rival_meanings, rival_meanings_block
        rivals = rival_meanings_block(rival_meanings(question, connection_id))
    except Exception as exc:  # noqa: BLE001 — unread, the definitions are said without it
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "rival meanings could not be read", counter="connection_kb.rivals")
    block = _render_block(entries, home=connection_id)
    return "\n\n".join(x for x in (rivals, block) if x)


def _area_entries_or_none(connection_id: str, own: list) -> list:
    """The Definitions this connection's Areas give it (A8) — none, said in the log, when they could not be read."""
    try:
        return area_entries(connection_id, own)
    except Exception as exc:  # noqa: BLE001 — unread, the connection's own Definitions still stand
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the Definitions an Area gives a connection could not be read", counter="kb.area_entries",
                 conn_id=connection_id)
        return []


def _relevant_entries(question: str, connection_id: str, top_k: int = _TOP_K) -> list:
    """The ranked relevant entries themselves — retrieval without a register."""
    own = load_entries(connection_id)
    entries = own + _area_entries_or_none(connection_id, own)
    if not entries:
        return []
    # A Definition the question names outright is relevant whatever a vector says: theLook, 2026-12-01 — "How did “Repeat
    # buyer” change over the last 30 days?" cleared no similarity threshold, and the answer was given no definition of
    # the very word it was asked about. Named first; the ranked rest after.
    named = _named_in(question, entries)
    return (named + [e for e in _ranked_entries(question, connection_id, entries, top_k) if e not in named])[:max(
        top_k, len(named))]


def _named_in(question: str, entries: list) -> list:
    """The entries whose title the question says as a phrase ("repeat buyer" in "How did “Repeat buyer” change …")."""
    said = " " + " ".join(re.findall(r"[a-z0-9]+", (question or "").lower())) + " "
    out = []
    for e in entries:
        title = " ".join(re.findall(r"[a-z0-9]+", str(getattr(e, "title", "") or "").lower()))
        if title and f" {title} " in said and e not in out:
            out.append(e)
    return out


def _ranked_entries(question: str, connection_id: str, entries: list, top_k: int) -> list:
    """The entries ranked by relevance to the question: vector ⊕ BM25 where the vector index answers, else lexical."""
    try:
        from pramanyx.semantic.embedder import embed_one
        from pramanyx.semantic.lexical import hybrid_rerank
        from pramanyx.semantic.vector_store import collection_count, search
        from qdrant_client.models import FieldCondition, Filter, MatchAny, MatchValue
        if collection_count(_COLLECTION) == 0:
            return _lexical_rank(question, entries, top_k)
        # embed_one → a FLAT 768-vec (embed() nests [[…]] for a single string, which
        # Qdrant rejects — the original R7 note).
        vec = embed_one(question)
        # this connection's Definitions and those its Areas give it (A8), each indexed under its own connection
        homes = sorted({connection_id, *(e.connection_id for e in entries if e.connection_id)})
        hits = search(_COLLECTION, vec, top_k=top_k * 3, query_filter=Filter(must=[
            FieldCondition(key="connection_id", match=MatchValue(value=connection_id)) if len(homes) == 1
            else FieldCondition(key="connection_id", match=MatchAny(any=homes)),
        ]))
        by_id = {e.id: e for e in entries}
        cands = [{"score": h.get("score", 0.0), "entry_id": (h.get("payload") or {}).get("entry_id")}
                 for h in hits
                 if h.get("score", 0.0) >= _MIN_SCORE and (h.get("payload") or {}).get("entry_id") in by_id]
        # Vector search ran and nothing cleared the threshold ⇒ inject nothing (conservative,
        # as before) — NOT the lexical fallback, which is only for when there is no vector
        # signal at all (Qdrant down / never indexed).
        if not cands:
            return []
        # HYBRID rerank: blend vector score with BM25 over each entry's text so an exact
        # metric/column name surfaces; preserve the reranked order, then take top_k.
        cands = hybrid_rerank(question, cands, text_of=lambda c: by_id[c["entry_id"]].render())
        return [by_id[c["entry_id"]] for c in cands][:top_k]
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "connection-KB vector retrieval is best-effort; ranked lexical "
                      "fallback used (never unranked)", counter="connection_kb.retrieve")
        return _lexical_rank(question, entries, top_k)
