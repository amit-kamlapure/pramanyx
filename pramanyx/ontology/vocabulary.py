"""Wave O1 — the vocabulary plane: synonyms, value dictionaries, and format specs.

**Synonyms did not exist as a store.** The scoping survey found the whole synonym story
living inside ``tools/schema_linker.build_connection_hints``: an expansion derived at query
time from metric names and the connection KB's title/tags, assembled inside a ``try/except``
that logs at debug. There is no record of a synonym, no source, no rank, nothing to review
and nothing a human can override. So this is construction, not a re-key — and the first
rule is that the linker must READ this store rather than keep its own parallel derivation,
or the platform ends up with two synonym dialects and Wave V's thirteen-spellings lesson
repeats on a smaller scale.

**Source rank is the whole governance story.** ``human > mined > pack > llm_candidate``. A
mined, pack-declared or model-proposed synonym is a *candidate*: recorded, retrievable, and
ranked below any human entry for the same subject. J4 is not weakened — a synonym does not
create or weight an edge, it only widens what a question can match — but the rank is what
keeps "the model suggested it" from ever reading as "the business decided it". ``pack`` (the
2027 study's close-out, C7) is the industry's word for a thing, written into a connection's
vocabulary when a pack is bound to it: below ``mined`` because this install's own titles and
tags are evidence about this install and an industry map is not, above a model's guess
because a pack author wrote it down and said where it was measured. A pack's term widens
retrieval the day the connection is made and reaches a prompt only once a person confirms it
(`add_synonym(..., source="human")` promotes it in place). A person's decline is a tombstone
(`decline_synonym`), so the next bind cannot resurrect what they already refused.

**Value dictionaries carry a hazard the program did not name.** A dictionary of a column's
low-cardinality values is built FROM table data, so publishing one for a
clearance-restricted table leaks its contents through the linker — the exact leak G5 closed
one layer up. :func:`visible_value_dictionaries` therefore applies the G5 trim, and the
scoping doc pins it as a gate. Generation runs under a service context and never a user's,
so the dictionary content itself is not shaped by whoever happened to trigger it (a
leakage carve-out pinned on purpose).

**Format specs are half of #189, deliberately.** Declaring that a metric is a percent with
one decimal is O1's job; *rendering* it is S2's (J11). Nothing here formats a number, and
no chart-level formatting hack should appear in between.

Deterministic and store-backed; no LLM anywhere in this module.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

from pramanyx.db.sqlite_util import resolve_db_path

#: Where a synonym came from, strongest first. The ORDER is the policy: a human entry
#: always outranks a mined one, a mined one outranks a pack's declared term, and a pack's
#: term outranks a model's proposal.
SOURCE_RANKS: tuple[str, ...] = ("human", "mined", "pack", "llm_candidate")
#: The source a pack's declared terms are written at on connect (C7); a person confirms one
#: by re-adding it as ``human``.
PACK_SOURCE = "pack"
#: The sources a word a metric or a Definition is known by is read from: a person's, mined, a pack's — never a model's
#: proposal.
READ_SOURCES = ("human", "mined", "pack")

#: What a synonym can be attached to. ``entity`` and ``property`` (Arc OC-3, 2026-10-09) name the ontology's own ids —
#: `Order`, `Order.status` — and are read as the table and column they come from at the moment they are read
#: (`ontology.keys.subject_columns`), so a re-pointed binding moves the entry with it.
#: ``definition`` (2026-11-30, one synonym store) is a Definition's word — keyed `definition_subject(term, area)` — so a
#: Definition's other names live here with every other synonym, and the Record keeps only what the word means.
SUBJECT_KINDS: tuple[str, ...] = ("table", "column", "metric", "term", "entity", "property", "definition")

#: A Definition's tier → the source its other names are kept at: a person's (declared, approved) is a person's; one only
#: said (a migration, an agent's draft) is mined until a person publishes it.
DEFINITION_TIER_SOURCE: dict[str, str] = {"approved": "human", "declared": "human", "said": "mined"}

#: Declared display formats (O1c). Small and closed: a format nobody can render is a
#: format that silently does nothing, and S2 has to implement each one.
FORMATS: tuple[str, ...] = ("number", "currency", "percent", "compact", "date", "text")

def _root() -> Path:
    """Resolved PER CALL, not at import — the trusted-queries store's DS-12 lesson,
    paid a third time (2026-09-05, by this store's own new prompt-block tests): a
    module-level resolution freezes whatever env the first import saw, which makes
    per-test isolation impossible and once let a suite write into live data/."""
    return resolve_db_path(
        "PRAMANYX_VOCABULARY_ROOT",
        Path(__file__).parent.parent.parent / "data" / "vocabulary")


def _rank_index(source: str) -> int:
    try:
        return SOURCE_RANKS.index(source)
    except ValueError:
        return len(SOURCE_RANKS)          # unknown source ranks below everything known


@dataclass(frozen=True)
class Synonym:
    """One alternative name for one subject, with where it came from."""

    connection_id: str
    subject_kind: str          # one of SUBJECT_KINDS
    subject_id: str            # the table/column/metric/term it names
    synonym: str
    source: str = "human"      # one of SOURCE_RANKS
    note: str = ""
    #: The word as a person wrote it ("MRR"), when that differs from the matched term ("mrr"); shown, never matched.
    written: str = ""

    @property
    def rank(self) -> int:
        return _rank_index(self.source)

    def to_dict(self) -> dict:
        return {"subject_kind": self.subject_kind, "subject_id": self.subject_id,
                "synonym": self.synonym, "source": self.source, "note": self.note}


@dataclass(frozen=True)
class FormatSpec:
    """How a metric or property should be displayed (O1c — declared here, rendered in S2)."""

    display_name: str = ""
    format: str = "number"
    decimals: Optional[int] = None
    currency: str = ""
    compact: bool = False

    def to_dict(self) -> dict:
        return {"display_name": self.display_name, "format": self.format,
                "decimals": self.decimals, "currency": self.currency,
                "compact": self.compact}


@dataclass
class ValueDictionary:
    """A column's low-cardinality values — what makes "womenswear" resolve to a real value."""

    connection_id: str
    table: str
    column: str
    values: list[str] = field(default_factory=list)
    truncated: bool = False        # more values existed than the cap allows

    def to_dict(self) -> dict:
        return {"table": self.table, "column": self.column,
                "values": list(self.values), "truncated": self.truncated}


# ── storage (YAML, git-reviewable, one file per connection) ──────────────────────────

def _path(connection_id: str) -> Path:
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in (connection_id or "_"))
    return _root() / f"{safe}.yaml"


def read_vocabulary(connection_id: str) -> dict:
    """The whole stored vocabulary document for a connection.

    Public because O7's interchange exports every section, and a bundle assembled from a
    private reader is a bundle that breaks the next time the reader is refactored.
    """
    return _read(connection_id)


def _read(connection_id: str) -> dict:
    p = _path(connection_id)
    if not p.exists():
        return {}
    try:
        import yaml

        return yaml.safe_load(p.read_text()) or {}
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate

        tolerate(exc, "an unreadable vocabulary file degrades to empty rather than "
                      "failing every question on the connection",
                 counter="ontology.vocabulary_read")
        return {}


def _write(connection_id: str, data: dict) -> None:
    """Every vocabulary change lands here, so here the schema linker's cached hints for the connection are dropped: a
    word added through the pack or intake doors was otherwise unseen by the linker until its cache turned over."""
    import yaml

    from pramanyx.tools.schema_linker import invalidate_hints

    p = _path(connection_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(yaml.safe_dump(data, sort_keys=True, allow_unicode=True))
    invalidate_hints(connection_id)


def add_synonym(connection_id: str, subject_kind: str, subject_id: str, synonym: str, *,
                source: str = "human", note: str = "") -> Synonym:
    """Record one synonym. Raises on an unknown kind or source rather than storing junk
    that would silently never rank. The word as written is kept beside the matched term
    when its case or spacing differ, so a Definition's "MRR" still reads as written."""
    if subject_kind not in SUBJECT_KINDS:
        raise ValueError(f"unknown subject kind {subject_kind!r} — known: {list(SUBJECT_KINDS)}")
    if source not in SOURCE_RANKS:
        raise ValueError(f"unknown synonym source {source!r} — known: {list(SOURCE_RANKS)}")
    written = " ".join(str(synonym or "").split())
    term = written.lower()
    if not term:
        raise ValueError("a synonym needs a term")
    as_written = {"written": written} if written != term else {}

    data = _read(connection_id)
    rows = list(data.get("synonyms") or [])
    # Identity is (kind, subject, term): re-adding the same synonym from a STRONGER source
    # promotes it, which is how a human confirming a mined candidate is recorded.
    for i, r in enumerate(rows):
        if (r.get("subject_kind") == subject_kind and r.get("subject_id") == subject_id
                and r.get("synonym") == term):
            if _rank_index(source) <= _rank_index(str(r.get("source") or "")):
                # a spelling it no longer has is dropped: "MRR" re-added as "mrr" reads as "mrr"
                rows[i] = {**{k: v for k, v in r.items() if k != "written"}, "source": source,
                           "note": note or r.get("note", ""), **as_written}
            break
    else:
        rows.append({"subject_kind": subject_kind, "subject_id": subject_id,
                     "synonym": term, "source": source, "note": note, **as_written})
    data["synonyms"] = rows
    _write(connection_id, data)
    return Synonym(connection_id, subject_kind, subject_id, term, source, note, written if as_written else "")


def synonyms_for(connection_id: str, *, subject_kind: Optional[str] = None) -> list[Synonym]:
    """Every synonym on a connection, strongest source first then alphabetical.

    The ordering is load-bearing for retrieval: a caller taking the first match must get
    the human entry when one exists, without having to know the rank rules.
    """
    rows = _read(connection_id).get("synonyms") or []
    out = [Synonym(connection_id=connection_id,
                   subject_kind=str(r.get("subject_kind") or ""),
                   subject_id=str(r.get("subject_id") or ""),
                   synonym=str(r.get("synonym") or ""),
                   source=str(r.get("source") or "human"),
                   note=str(r.get("note") or ""),
                   written=str(r.get("written") or ""))
           for r in rows if r.get("synonym")]
    if subject_kind:
        out = [s for s in out if s.subject_kind == subject_kind]
    return sorted(out, key=lambda s: (s.rank, s.subject_id, s.synonym))


#: Prompt-block cap. Human curation is small by nature; the cap only guards a
#: degenerate store from flooding the prompt.
_SYNONYM_BLOCK_CAP = 24


def connections_with_synonyms() -> list[str]:
    """Every connection this store holds a vocabulary for — what the census counts across."""
    root = _root()
    if not root.exists():
        return []
    return sorted(p.stem for p in root.glob("*.yaml"))


def _served_graph(connection_id: str):
    """The ontology this connection serves, read from the cache — never built here (a read never builds)."""
    try:
        from pramanyx.ontology.store import load_latest_ontology
        return load_latest_ontology(connection_id, None)
    except Exception:  # noqa: BLE001 — an unread graph leaves an entity entry said in its own words
        return None


def _reads(s: Synonym, graph) -> Optional[tuple[str, str]]:
    from pramanyx.ontology.keys import subject_columns
    return subject_columns(graph, s.subject_kind, s.subject_id)


def build_synonyms_block(connection_id: str, *, cap: int = _SYNONYM_BLOCK_CAP) -> str:
    """HUMAN-tier synonyms as a prompt section — the lever this store was
    missing: synonyms widened schema-linker retrieval but never reached
    the model, so a person could record "'sales value' means orders.amount" and the
    SQL writer never learned it. Synonyms now reach the model; auto-generated
    synonyms reduce accuracy, which is why ONLY the human tier renders here — `mined` and `llm_candidate` entries keep widening retrieval and
    stay out of the prompt until a human promotes them. '' when there are none, so
    a connection without curation keeps a byte-identical prompt."""
    humans = [s for s in synonyms_for(connection_id) if s.source == "human"][:max(1, cap)]
    if not humans:
        return ""
    graph = _served_graph(connection_id) if any(s.subject_kind in ("entity", "property") for s in humans) else None
    defined = _defined_words(connection_id) if any(s.subject_kind == "definition" for s in humans) else {}
    lines = ["BUSINESS SYNONYMS (human-curated; treat each as an exact alias when "
             "reading the question and when labelling results):"]
    for s in humans:
        subject = f"{s.subject_kind} {s.subject_id}".strip()
        if s.subject_kind == "definition":
            # said as the word a person defined, never its key: "mrr" means the defined word "Monthly Recurring Revenue"
            word, area = defined.get(s.subject_id) or (definition_word_of(s.subject_id), "")
            subject = f'the defined word "{word}"' + (f" (in {area})" if area else "")
        # An entry keyed to the ontology says what it names AND where that is read from, since the writer writes SQL.
        reads = _reads(s, graph) if s.subject_kind in ("entity", "property") else None
        if reads:
            subject += f" (table {reads[0]})" if s.subject_kind == "entity" else f" (column {reads[0]}.{reads[1]})"
        lines.append(f'- "{s.synonym}" means {subject}'
                     + (f" — {s.note}" if s.note else ""))
    lines.append("")
    return "\n".join(lines)


def _defined_words(connection_id: str) -> dict[str, tuple[str, str]]:
    """``{definition_subject: (word as written, area)}`` for the connection's current Definitions; {} when unread."""
    try:
        from pramanyx.record.writers import definitions
        return {definition_subject(str(c.extra.get("term") or ""), str(c.extra.get("area") or "")):
                (str(c.extra.get("term") or ""), str(c.extra.get("area") or "")) for c in definitions(connection_id)}
    except Exception as exc:  # noqa: BLE001 — unread, a Definition's synonym is said by its key's words
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the Definitions could not be read to name their synonyms", counter="ontology.vocabulary_defined")
        return {}


def synonym_expansion(connection_id: str) -> dict[str, set[str]]:
    """``term -> {subject ids}`` for the linker.

    The shape ``schema_linker`` already consumes, so adopting this store is a swap rather
    than a rewrite of the linker's matching. Strongest source wins a term outright: a human
    saying "revenue" means `gmv_eur` must not be diluted by a mined guess pointing the same
    word somewhere else.
    """
    best: dict[str, int] = {}
    out: dict[str, set[str]] = {}
    rows = synonyms_for(connection_id)
    graph = _served_graph(connection_id) if any(s.subject_kind in ("entity", "property") for s in rows) else None
    for s in rows:                                 # already strongest-first
        if s.subject_kind == "definition":
            # A Definition's word names no table or column: the linker reads its other names through the Definitions
            # it reads (`connection_kb.load_entries`, whose tags are these rows), never as a table to hint at.
            continue
        # The linker matches table and column names: an entry keyed to an entity or a property hands it the table and
        # column it is read from now; one the graph cannot place is left out rather than handed a name nothing matches.
        if s.subject_kind in ("entity", "property"):
            reads = _reads(s, graph)
            ids = {x for x in (reads or ()) if x}
            if not ids:
                continue
        else:
            ids = {s.subject_id}
        rank = best.get(s.synonym)
        if rank is None:
            best[s.synonym] = s.rank
            out[s.synonym] = set(ids)
        elif s.rank == rank:
            out[s.synonym] |= ids
        # a weaker source for a term already claimed is ignored
    return out


def remove_synonym(connection_id: str, subject_kind: str, subject_id: str,
                   synonym: str, *, by: str = "", note: str = "") -> bool:
    """Take one synonym away. SUPERSEDED, never deleted (2026-11-30): the row moves to the
    document's ``withdrawn`` list with who took it away and when, as `decline_synonym` keeps its
    tombstones, so "what did this word mean before" still answers. Every reader reads
    ``synonyms`` only, so a withdrawn row matches nothing. Re-adding the word puts it back.
    Returns whether anything was taken away."""
    term = " ".join(str(synonym or "").lower().split())
    data = _read(connection_id)
    rows = list(data.get("synonyms") or [])
    gone = [r for r in rows
            if (r.get("subject_kind") == subject_kind
                and r.get("subject_id") == subject_id and r.get("synonym") == term)]
    if not gone:
        return False
    from datetime import datetime, timezone
    at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    data["synonyms"] = [r for r in rows if r not in gone]
    data["withdrawn"] = [*(data.get("withdrawn") or []),
                         *({**r, "withdrawn_by": by, "withdrawn_at": at,
                            **({"withdrawn_why": note} if note else {})} for r in gone)]
    _write(connection_id, data)
    return True


def withdrawn_synonyms(connection_id: str) -> set[tuple[str, str, str]]:
    """``{(subject_kind, subject_id, term)}`` taken away on this connection and not put back — what a one-off fold
    checks so it never brings back a word a person removed."""
    data = _read(connection_id)
    live = {(str(r.get("subject_kind") or ""), str(r.get("subject_id") or ""), str(r.get("synonym") or ""))
            for r in (data.get("synonyms") or [])}
    return {(str(w.get("subject_kind") or ""), str(w.get("subject_id") or ""), str(w.get("synonym") or ""))
            for w in (data.get("withdrawn") or []) if w.get("synonym")} - live


def decline_synonym(connection_id: str, subject_kind: str, subject_id: str, synonym: str, *,
                    by: str = "", note: str = "") -> dict:
    """A person refuses a proposed synonym: the row goes, and a TOMBSTONE stays in the same
    document, so a later proposal of the same term (the next bind of the pack, the next mined
    scan) finds the refusal and does not resurrect it. The tombstone, not the row's absence, is
    the authority — `connectors/file/local_upload.py` paid for the other order. Returns the
    tombstone written."""
    term = " ".join(str(synonym or "").lower().split())
    if not term:
        raise ValueError("a declined synonym needs a term")
    data = _read(connection_id)
    rows = list(data.get("synonyms") or [])
    gone = [r for r in rows if (r.get("subject_kind") == subject_kind and r.get("subject_id") == subject_id
                                and r.get("synonym") == term)]
    data["synonyms"] = [r for r in rows if r not in gone]
    declined = [d for d in (data.get("declined") or [])
                if not (d.get("subject_kind") == subject_kind and d.get("subject_id") == subject_id
                        and d.get("synonym") == term)]
    from datetime import datetime, timezone
    stone = {"subject_kind": subject_kind, "subject_id": subject_id, "synonym": term,
             "source": str((gone[0].get("source") if gone else "") or ""), "by": by, "note": note,
             "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    declined.append(stone)
    data["declined"] = declined
    _write(connection_id, data)
    return stone


def declined_synonyms(connection_id: str) -> set[tuple[str, str, str]]:
    """``{(subject_kind, subject_id, term)}`` a person refused on this connection — what a
    proposer checks before writing a candidate."""
    return {(str(d.get("subject_kind") or ""), str(d.get("subject_id") or ""), str(d.get("synonym") or ""))
            for d in (_read(connection_id).get("declined") or []) if d.get("synonym")}


# ── a Definition's other names (2026-11-30: the vocabulary is the one synonym store) ─────

def definition_subject(term: str, area: str = "") -> str:
    """The subject id a Definition's other names are kept under: its word as the Record keys it
    (`record.writers.definition_term`), and its area when it has one — one word may mean one thing
    to Finance and another to Marketing, and each meaning has its own other names."""
    from pramanyx.record.writers import definition_term
    word, where = definition_term(term), definition_term(area)
    return f"{word}/in-{where}" if where else word


def definition_word_of(subject_id: str) -> str:
    """A definition subject's word, in words — ``active-customer/in-finance`` → ``active customer``."""
    return str(subject_id or "").split("/in-", 1)[0].replace("-", " ").strip()


def definition_words(connection_id: str) -> dict[str, list[str]]:
    """Each Definition's other names on this connection, by `definition_subject`, as written and in the order they were
    added — what a person, a pack or a mining said (never a model's proposal; `READ_SOURCES`)."""
    out: dict[str, list[str]] = {}
    for r in _read(connection_id).get("synonyms") or []:
        if r.get("subject_kind") == "definition" and r.get("synonym") and str(r.get("source") or "human") in READ_SOURCES:
            out.setdefault(str(r.get("subject_id") or ""), []).append(str(r.get("written") or r.get("synonym")))
    return out


def definition_aliases(connection_id: str, term: str, area: str = "") -> list[str]:
    """One Definition's other names — the one place every reader of them reads."""
    return definition_words(connection_id).get(definition_subject(term, area), [])


def set_definition_aliases(connection_id: str, term: str, area: str = "", aliases: Optional[Iterable[str]] = None, *,
                           tier: str = "declared", by: str = "") -> list[str]:
    """Keep a Definition's other names here, at the source its tier carries (`DEFINITION_TIER_SOURCE`). ``aliases`` is
    the whole list: a word it no longer names is WITHDRAWN (superseded, `remove_synonym`), never deleted; None keeps
    the list as it is and only lifts it to the tier's source (a draft published by its owner). Only the words a reader
    is shown are touched — a model's proposal for the word stays a proposal. Returns the names now kept."""
    subject = definition_subject(term, area)
    if not subject:
        return []
    source = DEFINITION_TIER_SOURCE.get(tier, "mined")
    current = definition_words(connection_id).get(subject, [])
    wanted = list(current) if aliases is None else [" ".join(str(a or "").split()) for a in aliases]
    wanted = [w for w in dict.fromkeys(wanted) if w]
    keep = {w.lower() for w in wanted}
    for w in current:
        if w.lower() not in keep:
            remove_synonym(connection_id, "definition", subject, w, by=by, note="taken off the Definition")
    note = f"another name for the Definition of {term.strip()}" + (f" in {area.strip()}" if area.strip() else "")
    for w in wanted:
        add_synonym(connection_id, "definition", subject, w, source=source, note=note)
    return wanted


def withdraw_definition_aliases(connection_id: str, term: str, area: str = "", *, by: str = "", why: str = "") -> int:
    """A Definition taken away takes its other names with it — each withdrawn, kept beneath. Returns how many."""
    subject = definition_subject(term, area)
    gone = 0
    for s in synonyms_for(connection_id, subject_kind="definition"):
        if s.subject_id == subject and remove_synonym(connection_id, "definition", subject, s.synonym, by=by,
                                                      note=why or "the Definition was taken away"):
            gone += 1
    return gone


#: The longest word a mined synonym may be: a usage claim's proposal is sometimes a sentence, and a sentence is not
#: another name for anything.
_MINED_WORD_MAX = 80


def add_mined_synonym(connection_id: str, subject: str, word: str, *, note: str = "") -> bool:
    """A synonym seen in people's own queries (a Record usage claim, tier mined) kept here at source ``mined`` — unless
    a person declined it or took it away, or it is no word at all. Never lowers a stronger source. True when written."""
    term = " ".join(str(word or "").lower().split())
    subject = str(subject or "").strip()
    if not (term and subject) or len(term) > _MINED_WORD_MAX:
        return False
    key = ("term", subject, term)
    if key in declined_synonyms(connection_id) or key in withdrawn_synonyms(connection_id):
        return False
    add_synonym(connection_id, "term", subject, word, source="mined", note=note or "seen in people's own queries")
    return True


def _fold_marker(connection_id: str) -> str:
    return f"vocabulary:definition-aliases-folded:{connection_id}"


def fold_definition_aliases(connection_id: str) -> int:
    """ONE-OFF, idempotent (2026-11-30): a connection's Definitions kept their other names on the claim
    (``extra.aliases``) and its mined synonyms only as Record usage claims; both now live here. Each current
    Definition's alias becomes a row at its tier's source, and each current usage claim of kind synonym a ``mined``
    row — the claims are not restated. A word a person declined or took away is never brought back, and a stronger
    source is never lowered, so a second run writes nothing; a once-marker in the ledger's meta (the pattern
    `util/json_store` imports its legacy files by) keeps a later run from reading at all. Returns the rows written."""
    if not connection_id:
        return 0
    from pramanyx.kernel.ledger import Ledger
    led = Ledger.default()
    if led.meta_get(_fold_marker(connection_id)):
        return 0
    from pramanyx.record import claims as record_claims
    from pramanyx.record.writers import definitions
    refused = declined_synonyms(connection_id) | withdrawn_synonyms(connection_id)
    have = {(s.subject_kind, s.subject_id, s.synonym) for s in synonyms_for(connection_id)}
    written = 0
    for c in definitions(connection_id, limit=5000):
        term, area = str(c.extra.get("term") or ""), str(c.extra.get("area") or "")
        subject = definition_subject(term, area)
        for alias in c.extra.get("aliases") or []:
            word = " ".join(str(alias or "").split())
            key = ("definition", subject, word.lower())
            if not (subject and word) or key in refused or key in have:
                continue
            add_synonym(connection_id, "definition", subject, word,
                        source=DEFINITION_TIER_SOURCE.get(c.tier, "mined"),
                        note=f"another name for the Definition of {term}" + (f" in {area}" if area else ""))
            have.add(key)
            written += 1
    for c in record_claims.list_claims(kind="usage", conn_id=connection_id, limit=5000):
        x = c.extra or {}
        if c.state == "withdrawn" or x.get("candidate_kind") != "synonym":
            continue
        key = ("term", str(x.get("subject") or "").strip(), " ".join(str(x.get("proposal") or "").lower().split()))
        if key in have:
            continue
        if add_mined_synonym(connection_id, key[1], str(x.get("proposal") or ""), note=f"seen in people's own queries ({c.key})"):
            have.add(key)
            written += 1
    from datetime import datetime, timezone
    led.meta_set(_fold_marker(connection_id), datetime.now(timezone.utc).isoformat(timespec="seconds"))
    return written


_FOLD_ALL_MARKER = "vocabulary:definition-aliases-folded:*"


def fold_every_connections_definition_aliases(*, force: bool = False) -> dict[str, int]:
    """`fold_definition_aliases` for every connection that has a Definition or a usage claim — the API's startup step.
    Once-marked as a whole too, so a later boot does not scan the Record again (``force`` scans anyway; each connection
    keeps its own marker). Returns ``{connection: rows written}`` for the connections it wrote to."""
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.record import claims as record_claims
    led = Ledger.default()
    if not force and led.meta_get(_FOLD_ALL_MARKER):
        return {}
    conns = {str(c.about.key or "") for c in record_claims.list_claims(kind="definition", limit=5000)}
    conns |= {str(c.about.key or "") for c in record_claims.list_claims(kind="usage", limit=5000)}
    out: dict[str, int] = {}
    for conn in sorted(x for x in conns if x and x != "-"):
        n = fold_definition_aliases(conn)
        if n:
            out[conn] = n
    from datetime import datetime, timezone
    led.meta_set(_FOLD_ALL_MARKER, datetime.now(timezone.utc).isoformat(timespec="seconds"))
    return out


# ── format specs (O1c) ──────────────────────────────────────────────────────────────

def set_format(connection_id: str, subject_id: str, spec: FormatSpec) -> FormatSpec:
    if spec.format not in FORMATS:
        raise ValueError(f"unknown format {spec.format!r} — known: {list(FORMATS)}")
    data = _read(connection_id)
    formats = dict(data.get("formats") or {})
    formats[subject_id] = spec.to_dict()
    data["formats"] = formats
    _write(connection_id, data)
    return spec


def clear_format(connection_id: str, subject_id: str) -> bool:
    """Take a subject's declared format off — its figures read as numbers again. True when there was one."""
    data = _read(connection_id)
    formats = dict(data.get("formats") or {})
    if subject_id not in formats:
        return False
    formats.pop(subject_id)
    data["formats"] = formats
    _write(connection_id, data)
    return True


def metric_words(connection_id: str) -> dict[str, list[str]]:
    """Each metric's other names on this connection, by metric — what people call it, strongest source first."""
    out: dict[str, list[str]] = {}
    for s in synonyms_for(connection_id, subject_kind="metric"):
        if s.source in READ_SOURCES:
            out.setdefault(s.subject_id, []).append(s.synonym)
    return out


def format_for(connection_id: str, subject_id: str) -> Optional[FormatSpec]:
    raw = (_read(connection_id).get("formats") or {}).get(subject_id)
    if not isinstance(raw, dict):
        return None
    return FormatSpec(display_name=str(raw.get("display_name") or ""),
                      format=str(raw.get("format") or "number"),
                      decimals=raw.get("decimals"),
                      currency=str(raw.get("currency") or ""),
                      compact=bool(raw.get("compact")))


# ── value dictionaries (O1b) ────────────────────────────────────────────────────────

#: Values kept per column. A dictionary exists to resolve a phrase to a real value, and a
#: list long enough to need scrolling is a list nobody reads and a prompt nobody affords.
MAX_VALUES = 50


def set_value_dictionary(connection_id: str, table: str, column: str,
                         values: Iterable[str]) -> ValueDictionary:
    """Record a column's value list. Truncation is DECLARED, never silent."""
    vals = [str(v) for v in values if str(v).strip()]
    truncated = len(vals) > MAX_VALUES
    vd = ValueDictionary(connection_id=connection_id, table=table, column=column,
                         values=vals[:MAX_VALUES], truncated=truncated)
    data = _read(connection_id)
    dicts = list(data.get("value_dictionaries") or [])
    dicts = [d for d in dicts if not (d.get("table") == table and d.get("column") == column)]
    dicts.append(vd.to_dict())
    data["value_dictionaries"] = dicts
    _write(connection_id, data)
    return vd


def value_dictionaries(connection_id: str) -> list[ValueDictionary]:
    """Every recorded dictionary — UNTRIMMED. Callers that put these in front of a user
    must use :func:`visible_value_dictionaries` instead."""
    return [ValueDictionary(connection_id=connection_id,
                            table=str(d.get("table") or ""),
                            column=str(d.get("column") or ""),
                            values=[str(v) for v in (d.get("values") or [])],
                            truncated=bool(d.get("truncated")))
            for d in (_read(connection_id).get("value_dictionaries") or [])]


def visible_value_dictionaries(
    connection_id: str, *, schema_name: str = "",
) -> tuple[list[ValueDictionary], str]:
    """The dictionaries the CALLER may see, plus the notice for any withheld.

    The hazard the program did not name: a value dictionary is built FROM table data, so
    surfacing one for a clearance-restricted table leaks its contents through the linker —
    precisely what G5 closed one layer up. New retrieval that skips the trim silently
    re-opens it, which is why the scoping doc pins this as a gate.
    """

    dicts = value_dictionaries(connection_id)
    if not dicts:
        return dicts, ""

    from pramanyx.govern.retrieval_trim import (
        caller_clearances,
        partition,
        securable_for_table,
    )

    result = partition(
        dicts,
        lambda d: securable_for_table(connection_id, schema_name, d.table),
        caller_clearances())
    return result.kept, result.notice()
