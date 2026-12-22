"""The Ambiguity Ledger — resolution that COMPOUNDS.

A bare probe pipeline re-pays its full cost every time any user asks an ambiguous question; the
resolution evaporates after the answer. Pramanyx has what a paper harness cannot — a persistent
per-connection substrate — so a resolved ambiguity can be **crystallized once and reused
forever**. When a disagreement is settled (by a B1 probe, by a user's clarify choice, or by a
human verdict), we write a first-class `AmbiguityResolution`; the read path consults the ledger
FIRST, so a question that matches a resolved dimension injects the resolution as an authoritative
prior and skips candidates + probes entirely.

The consequence: a bare probe's cost curve is flat per question; Pramanyx's **burns down monotonically per
connection** — the ambiguity space of a deployed schema shrinks with use. Design:
docs/SOMA_LEVERAGE_AND_AMBIGUITY_LEDGER_2026-07-06.md §3/I1; the mechanical version of the
"living context graph that compounds" (memory: context-graph-closed-loop-gap).

House store idiom (mirrors `verify/verdicts.py`): `resolve_db_path` env override so the suite
NEVER touches live `data/` (the registry-wipe scar), `tune()` PRAGMAs, `run_migrations` for
forward-only schema evolution. Matching is deterministic lexical token-overlap (the
`trusted_queries` idiom via `semantic/lexical.tokenize`) — no embedding dependency, reproducible
in tests, and the whole record is receipt-ready evidence.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, Field

from pramanyx.db.migrations import Migration, add_column_if_missing, run_migrations
from pramanyx.db.sqlite_util import resolve_db_path
from pramanyx.db.backend import connect_store
from pramanyx.db.store_pool import ensure_once
from pramanyx.semantic.lexical import tokenize

_LOCK = threading.Lock()
_DB_PATH = resolve_db_path(
    "PRAMANYX_AMBIGUITY_LEDGER_DB",
    Path(__file__).parent.parent.parent / "data" / "ambiguity_ledger.db",
)

# Resolution authority — override-wins (the ontology idiom): a human verdict beats a user
# clarify, which beats an autonomous probe. A re-resolution only overwrites the reading when it
# arrives with >= authority, so machinery can never clobber a human decision.
_SOURCE_RANK = {"probe": 1, "user": 2, "verdict": 3}
#: The sources that are a person's decision; only one of these revives a superseded resolution.
_PEOPLE = frozenset({"user", "verdict"})


def _superseded_state(c: sqlite3.Connection) -> None:
    add_column_if_missing(c, "ambiguity_resolutions", "superseded_at", "TEXT")
    add_column_if_missing(c, "ambiguity_resolutions", "superseded_why", "TEXT NOT NULL DEFAULT ''")


def _person(c: sqlite3.Connection) -> None:
    add_column_if_missing(c, "ambiguity_resolutions", "person", "TEXT NOT NULL DEFAULT ''")


_MIGRATIONS: list = [  # forward-only
    Migration(2, "a superseded resolution is kept, with why, and never served", _superseded_state),
    Migration(3, "a resolution may be one person's own: served to them alone", _person),
]

#: The facet of a person's pick between a word's rival meanings (`keep_meaning`): one person's, never everyone's.
MEANING = "meaning"
#: The facet of what a person asked to be remembered about how they ask (`remember_for`, punch list 90): theirs alone.
MEMORY = "memory"
#: The facet of a person's pick of which entity an industry word means here (`keep_word`): theirs alone.
WORD = "word"


class Reading(BaseModel):
    """One candidate interpretation of an ambiguous dimension."""
    label: str                      # human-facing ("per-match totals", "career totals")
    sql_evidence: str = ""          # the differing SQL fragment that embodies this reading


class AmbiguityResolution(BaseModel):
    """A crystallized, reusable resolution of one ambiguity dimension on one connection."""
    connection_id: str
    org_id: str = ""
    schema_scope: str = ""                          # table/schema the dimension lives in
    dim_kind: str                                   # AmbiValue | AmbiIntent | AmbiSchema
    dim_facet: str                                  # literal|grain|aggregation|window|column
    subject: str                                    # what's ambiguous ("total runs by strikers")
    readings: list[Reading] = Field(default_factory=list)
    resolved_reading: str                           # the chosen reading's label
    resolved_sql: str = ""                          # canonical fragment/answer, when known
    resolution_source: str                          # probe | user | verdict
    evidence: str = ""                              # probe finding | user utterance | verdict id
    id: str = ""                                    # deterministic natural-key hash (auto)
    subject_fingerprint: str = ""                   # token signature (auto)
    created_at: str = ""
    last_used_at: Optional[str] = None
    use_count: int = 0
    #: When, and why, this reading was retired — kept as history, never served (`supersede_resolution`).
    superseded_at: Optional[str] = None
    superseded_why: str = ""
    #: A person's own resolution (a pick between a word's rival meanings): served to them alone, never as everyone's
    #: prior. "" for one the whole connection shares, as every resolution was before.
    person: str = ""

    def natural_key(self) -> str:
        """Same dimension on same connection ⇒ same row (idempotent burn-down); a person's own is theirs alone."""
        fp = self.subject_fingerprint or _fingerprint(self.subject)
        raw = f"{self.org_id}|{self.connection_id}|{self.dim_facet}|{fp}" + (f"|{self.person}" if self.person else "")
        return hashlib.sha1(raw.encode()).hexdigest()[:20]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _fingerprint(text: str) -> str:
    """Order-insensitive content-token signature — the matching + dedup key."""
    return " ".join(sorted(set(tokenize(text or ""))))


def _conn() -> sqlite3.Connection:
    c = connect_store(_DB_PATH)
    c.row_factory = sqlite3.Row
    ensure_once(c, _ensure_schema)
    return c


def _ensure_schema(c: sqlite3.Connection) -> None:
    c.execute("""
        CREATE TABLE IF NOT EXISTS ambiguity_resolutions (
            id                   TEXT PRIMARY KEY,
            org_id               TEXT NOT NULL DEFAULT '',
            connection_id        TEXT NOT NULL,
            schema_scope         TEXT NOT NULL DEFAULT '',
            dim_kind             TEXT NOT NULL,
            dim_facet            TEXT NOT NULL,
            subject              TEXT NOT NULL,
            subject_fingerprint  TEXT NOT NULL DEFAULT '',
            readings             TEXT NOT NULL DEFAULT '[]',
            resolved_reading     TEXT NOT NULL,
            resolved_sql         TEXT NOT NULL DEFAULT '',
            resolution_source    TEXT NOT NULL,
            evidence             TEXT NOT NULL DEFAULT '',
            created_at           TEXT NOT NULL,
            last_used_at         TEXT,
            use_count            INTEGER NOT NULL DEFAULT 0
        )
    """)
    c.execute("CREATE INDEX IF NOT EXISTS ix_ar_conn "
              "ON ambiguity_resolutions (org_id, connection_id)")
    run_migrations(c, _MIGRATIONS, store="ambiguity_ledger")
    c.commit()


def _row_to_res(row: sqlite3.Row) -> AmbiguityResolution:
    d = dict(row)
    d["readings"] = [Reading(**r) for r in json.loads(d.get("readings") or "[]")]
    return AmbiguityResolution(**d)


# ── write path (I1) ───────────────────────────────────────────────────────────
def save_resolution(res: AmbiguityResolution, *, replaces: str = "") -> AmbiguityResolution:
    """Crystallize a resolution (idempotent by natural key). A re-resolution of the same
    dimension updates the same row and **only overwrites the reading if it arrives with >=
    authority** (override-wins: verdict > user > probe) — so a probe never clobbers a human
    decision. created_at + use_count are preserved across updates."""
    res.subject_fingerprint = res.subject_fingerprint or _fingerprint(res.subject)
    res.id = res.id or res.natural_key()
    res.created_at = res.created_at or _now()
    with _LOCK:
        c = _conn()
        try:
            # A stale correction must not create a second live memory. Retire the
            # source and save its replacement in the same transaction.
            if replaces and replaces != res.id:
                changed = c.execute(
                    "UPDATE ambiguity_resolutions SET superseded_at=?, superseded_why=? "
                    "WHERE id=? AND person=? AND org_id=? AND dim_facet=? AND superseded_at IS NULL",
                    (_now(), f"replaced by its person: “{res.resolved_reading}”", replaces,
                     res.person, res.org_id, MEMORY))
                if not changed.rowcount:
                    raise MemoryNotTheirs(replaces)
            existing = c.execute(
                "SELECT resolution_source, created_at, use_count, superseded_at "
                "FROM ambiguity_resolutions WHERE id=?", (res.id,)).fetchone()
            if existing is not None and res.dim_facet == MEMORY and existing["superseded_at"]:
                # Repeating a retired preference is a new instruction. Keep the old tombstone.
                if replaces == res.id:
                    raise MemoryNotTheirs(replaces)
                if res.resolution_source == "user":
                    import uuid
                    res.id = uuid.uuid4().hex
                    existing = None
            if existing is not None:
                old_rank = _SOURCE_RANK.get(existing["resolution_source"], 0)
                new_rank = _SOURCE_RANK.get(res.resolution_source, 0)
                # A superseded reading stays retired until a PERSON resolves it again: the intake
                # re-pinning the same formula must not bring back what was retired — the mark is
                # the authority, not the row's absence (AGENTS.md, reversing durable intent).
                if new_rank < old_rank or (existing["superseded_at"] and res.resolution_source not in _PEOPLE):
                    # lower-authority re-resolution: keep the record as-is (don't downgrade)
                    return _row_to_res(c.execute(
                        "SELECT * FROM ambiguity_resolutions WHERE id=?", (res.id,)).fetchone())
                res.created_at = existing["created_at"]
                res.use_count = existing["use_count"]
            c.execute(
                """INSERT OR REPLACE INTO ambiguity_resolutions
                   (id, org_id, connection_id, schema_scope, dim_kind, dim_facet, subject,
                    subject_fingerprint, readings, resolved_reading, resolved_sql,
                    resolution_source, evidence, created_at, last_used_at, use_count,
                    superseded_at, superseded_why, person)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (res.id, res.org_id, res.connection_id, res.schema_scope, res.dim_kind,
                 res.dim_facet, res.subject, res.subject_fingerprint,
                 json.dumps([r.model_dump() for r in res.readings]), res.resolved_reading,
                 res.resolved_sql, res.resolution_source, res.evidence, res.created_at,
                 res.last_used_at, res.use_count, res.superseded_at, res.superseded_why, res.person),
            )
            c.commit()
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()
    _bump(f"ambiguity_ledger.resolved.{res.resolution_source}")
    return res


def crystallize_user_choice(connection_id: str, subject: str, reading: str, *,
                            org_id: str = "", clarify_source: str = "", resolved_sql: str = "",
                            readings: Optional[list] = None) -> Optional[AmbiguityResolution]:
    """I4 — the user answered a clarify by choosing a reading; crystallize it (source=user, the
    highest autonomous authority — only a reviewer verdict outranks it). The chosen reading is a
    valuable authoritative prior even without SQL, so `resolved_sql` is optional. Returns None on
    empty input (no-op). `clarify_source` maps the clarify kind to the taxonomy so a term choice
    ('urgent' → a status) records as AmbiValue and an interpretation choice as AmbiIntent."""
    if not (connection_id and (subject or "").strip() and (reading or "").strip()):
        return None
    kind, facet = (("AmbiValue", "literal") if clarify_source == "ambiguous_term"
                   else ("AmbiIntent", "grain"))
    res = save_resolution(AmbiguityResolution(
        connection_id=connection_id, org_id=org_id, dim_kind=kind, dim_facet=facet,
        subject=subject, readings=readings or [], resolved_reading=reading,
        resolved_sql=resolved_sql, resolution_source="user",
        evidence="the user chose this reading when asked to clarify"))
    from pramanyx.kernel import metering
    metering.record_learning(resolutions_crystallized=1)   # per-run Learning Receipt (Wave 1·E4); no-op off-run
    return res


def keep_meaning(connection_id: str, term: str, area: str, *, person: str,
                 org_id: str = "") -> Optional[AmbiguityResolution]:
    """A person, asked which area's meaning of ``term`` they meant, chose ``area`` (punch list 83; the ontology plan,
    Phase 1.4: "when rivals remain, ask the person … and keep the choice"). Kept as THEIRS: the next time they use the
    word without naming an area they are not asked again, and nobody else's question is answered by their pick — in
    Finance and in Marketing a word means its own. A later answer to the same ask replaces it; the Memory page's
    revoke removes it, and they are asked again."""
    if not (connection_id and (term or "").strip() and (area or "").strip() and (person or "").strip()):
        return None
    return save_resolution(AmbiguityResolution(
        connection_id=connection_id, org_id=org_id, dim_kind="AmbiIntent", dim_facet=MEANING,
        subject=term.strip(), resolved_reading=area.strip(), resolution_source="user", person=person.strip().lower(),
        evidence="chose this area's meaning when asked which they meant"))


def kept_meanings(connection_id: str, person: str, org_id: str = "") -> dict[str, str]:
    """``{term (lower-cased): area}`` — the meanings ``person`` chose when asked (`keep_meaning`)."""
    who = (person or "").strip().lower()
    if not (connection_id and who):
        return {}
    return {r.subject.strip().lower(): r.resolved_reading for r in list_resolutions(connection_id, org_id=org_id)
            if r.dim_facet == MEANING and r.person == who}


def keep_word(connection_id: str, word: str, entity: str, *, person: str, org_id: str = "") -> Optional[AmbiguityResolution]:
    """A person, asked which thing an industry word means here ("items": the order line, the inventory item or the
    product), chose ``entity`` (2026-12-01, the user: "ask once and remember"). Kept as THEIRS, as a meaning is: the
    next time they say the word they are not asked again, and nobody else's question is answered by their pick. A later
    answer replaces it; revoking it (`/learning/resolutions`) asks again."""
    if not (connection_id and (word or "").strip() and (entity or "").strip() and (person or "").strip()):
        return None
    return save_resolution(AmbiguityResolution(
        connection_id=connection_id, org_id=org_id, dim_kind="AmbiIntent", dim_facet=WORD,
        subject=word.strip().lower(), resolved_reading=entity.strip(), resolution_source="user",
        person=person.strip().lower(), evidence="chose what this word means here when asked"))


def kept_words(connection_id: str, person: str, org_id: str = "") -> dict[str, str]:
    """``{word (lower-cased): entity id}`` — the industry words ``person`` settled when asked (`keep_word`)."""
    who = (person or "").strip().lower()
    if not (connection_id and who):
        return {}
    return {r.subject.strip().lower(): r.resolved_reading for r in list_resolutions(connection_id, org_id=org_id)
            if r.dim_facet == WORD and r.person == who}


class MemoryNotTheirs(LookupError):
    """``replaces`` named no current memory of the person's: someone else's, already replaced, forgotten, or none."""


#: How many of a person's memories are read into each of their questions, newest first. The rest are kept and listed,
#: and each place that reads them says that the older ones were left out (`grounding.person_memory`, `/me/memories`).
READ_INTO_EACH_QUESTION = 20


def remember_for(person: str, text: str, *, org_id: str = "", replaces: str = "") -> Optional[AmbiguityResolution]:
    """A person asked to be remembered something about how they ask — "I prefer figures in EUR", "when I say revenue I
    mean net revenue" (punch list 90, 2026-11-18). Kept as THEIRS: read into their own questions on every connection,
    said where it shaped an answer, never anyone else's prior, and not an event anything subscribes to (the Record's
    claims are, which is why a memory is not one). Revoked by its person alone.

    ``replaces`` is the id of one of their CURRENT memories that this one changes ("in EUR" → "in USD"): that one is
    SUPERSEDED, not deleted — kept, with when and why, and never read into a question again (2026-11-26; LangChain's
    Persistent Agent lets the newer correction win in a nightly pass, here the person's own Allow decides it, when it is
    said). Two memories that contradict each other were both read into every question before this. A ``replaces`` that
    is not one of theirs raises :class:`MemoryNotTheirs`, and nothing is kept."""
    who = (person or "").strip().lower()
    said = " ".join((text or "").split())[:500]
    if not (who and said):
        return None
    res = AmbiguityResolution(
        connection_id="", org_id=org_id, dim_kind="AmbiIntent", dim_facet=MEMORY, subject=said, resolved_reading=said,
        resolution_source="user", person=who, evidence="asked to be remembered by its person")
    mine = memories_of(who, org_id=org_id)
    if replaces and not any(m.id == replaces for m in mine):
        raise MemoryNotTheirs(replaces)
    res.id = next((m.id for m in mine if m.subject_fingerprint == _fingerprint(said)), "")
    return save_resolution(res, replaces=replaces)


def forget_everything_of(person: str, org_id: str = "") -> dict[str, int]:
    """"Forget everything about me" (2026-11-26; from Persistent Agent's `!clear`, which erases a person's memory and
    checks it is empty before saying so). Every row that is the person's own — what they asked to be remembered, the
    memories they replaced, and the meanings they picked for a word — is DELETED, not superseded: a person erasing
    what is held about them is the deliberate exception to supersede-don't-delete, as `forget_for_me` already is for
    one memory. Rows shared by the connection are not theirs and are untouched. Returns how many of each went and how
    many of theirs are LEFT on a fresh read; the caller says it is done only when that is 0."""
    who = (person or "").strip().lower()
    if not who:
        return {"memories": 0, "meanings": 0, "other": 0, "left": 0}
    with _LOCK:
        c = _conn()
        try:
            facets = [r["dim_facet"] for r in c.execute(
                "SELECT dim_facet FROM ambiguity_resolutions WHERE person = ? AND org_id = ?", (who, org_id))]
            c.execute("DELETE FROM ambiguity_resolutions WHERE person = ? AND org_id = ?", (who, org_id))
            c.commit()
            left = c.execute("SELECT COUNT(*) FROM ambiguity_resolutions WHERE person = ? AND org_id = ?",
                             (who, org_id)).fetchone()[0]
        finally:
            c.close()
    if facets:
        _bump("ledger.person_forgotten")
    return {"memories": facets.count(MEMORY), "meanings": facets.count(MEANING),
            "other": len(facets) - facets.count(MEMORY) - facets.count(MEANING), "left": int(left)}


def memories_of(person: str, org_id: Optional[str] = None, *, include_replaced: bool = False) -> list[AmbiguityResolution]:
    """What ``person`` asked to be remembered, newest first; the ones they replaced too, only when ``include_replaced``
    (their history — each keeps ``superseded_at`` and ``superseded_why``)."""
    who = (person or "").strip().lower()
    if not who:
        return []
    from pramanyx.org.context import current_org_id
    org = current_org_id() if org_id is None else org_id
    scopes = {"", org} if org_id is None and org == "default" else {org}
    return [r for r in list_resolutions("", org_id=org if len(scopes) == 1 else "", include_superseded=include_replaced)
            if r.dim_facet == MEMORY and r.person == who and r.org_id in scopes]


def owner_of(res_id: str) -> Optional[str]:
    """Whose row ``res_id`` is: a person's own, "" for one the connection shares, None when there is no such row."""
    with _LOCK:
        c = _conn()
        try:
            row = c.execute("SELECT person FROM ambiguity_resolutions WHERE id = ?", (res_id,)).fetchone()
        finally:
            c.close()
    return None if row is None else str(row["person"] or "")


def crystallize_verdict(connection_id: str, subject: str, *, org_id: str = "",
                        corrected_sql: str = "", note: str = "") -> Optional[AmbiguityResolution]:
    """A reviewer's verdict is the HIGHEST authority — it overrides any probe/user resolution on
    the same dimension (override-wins) and outsorts them in retrieval. Crystallizes the reviewer's
    correction as the settled reading for the judged question. Returns None on empty input."""
    if not (connection_id and (subject or "").strip()):
        return None
    res = save_resolution(AmbiguityResolution(
        connection_id=connection_id, org_id=org_id, dim_kind="AmbiIntent", dim_facet="grain",
        subject=subject, resolved_reading=((note or "").strip() or "reviewer-corrected reading"),
        resolved_sql=corrected_sql, resolution_source="verdict",
        evidence=((note or "").strip() or "a reviewer corrected an earlier answer")))
    from pramanyx.kernel import metering
    metering.record_learning(resolutions_crystallized=1)   # per-run Learning Receipt (Wave 1·E4); no-op off-run
    return res


# ── read path (I1) ────────────────────────────────────────────────────────────
def retrieve_resolutions(question: str, connection_id: str, *, org_id: str = "",
                         top_k: int = 2, min_score: float = 0.34
                         ) -> list[tuple[AmbiguityResolution, float]]:
    """Resolutions on this connection whose subject overlaps the question, by token overlap
    (intersection / question-token count — the `trusted_queries` idiom). Conservative threshold
    so an unrelated question injects nothing. Newer/more-authoritative wins ties."""
    qtok = set(tokenize(question or ""))
    if not qtok:
        return []
    scored: list[tuple[AmbiguityResolution, float]] = []
    for res in list_resolutions(connection_id, org_id=org_id):
        if res.person:
            continue        # one person's own: read by its own reader for them (`kept_meanings`), never everyone's prior
        stok = set((res.subject_fingerprint or _fingerprint(res.subject)).split())
        if not stok:
            continue
        score = len(qtok & stok) / len(qtok)
        if score >= min_score:
            scored.append((res, round(score, 3)))
    scored.sort(key=lambda x: (x[1], _SOURCE_RANK.get(x[0].resolution_source, 0),
                               x[0].created_at), reverse=True)
    return scored[:top_k]


def build_resolution_block(matches: list[tuple[AmbiguityResolution, float]]) -> str:
    """Authoritative prompt section: this connection already RESOLVED this ambiguity — follow the
    resolved reading. Stronger than an example; it is a prior recorded from probe/user/verdict."""
    if not matches:
        return ""
    lines = [
        "RESOLVED AMBIGUITIES (settled earlier on THIS database — treat as authoritative; do NOT "
        "re-interpret these, apply the resolved reading exactly):",
    ]
    for res, _score in matches:
        src = {"probe": "a live probe", "user": "the user", "verdict": "a reviewer"}.get(
            res.resolution_source, res.resolution_source)
        lines.append(f'\n-- "{res.subject}" → {res.resolved_reading}  (resolved by {src})')
        if res.resolved_sql:
            lines.append(f"   canonical: {res.resolved_sql.strip()}")
        if res.evidence:
            lines.append(f"   because: {res.evidence.strip()[:200]}")
    lines.append("")
    return "\n".join(lines)


def record_hit(res_id: str) -> None:
    """Count a ledger-served resolution (the burn-down metric's numerator)."""
    with _LOCK:
        c = _conn()
        try:
            c.execute("UPDATE ambiguity_resolutions SET use_count = use_count + 1, "
                      "last_used_at = ? WHERE id = ?", (_now(), res_id))
            c.commit()
        finally:
            c.close()
    _bump("ambiguity_ledger.served")


# ── introspection / lifecycle ─────────────────────────────────────────────────
def list_resolutions(connection_id: str = "", org_id: str = "", *,
                     include_superseded: bool = False) -> list[AmbiguityResolution]:
    """The remembered readings; a superseded one only when ``include_superseded`` (its history)."""
    with _LOCK:
        c = _conn()
        try:
            q = "SELECT * FROM ambiguity_resolutions"
            args: tuple = ()
            clauses = [] if include_superseded else ["superseded_at IS NULL"]
            if connection_id:
                clauses.append("connection_id = ?"); args += (connection_id,)
            if org_id:
                clauses.append("org_id = ?"); args += (org_id,)
            if clauses:
                q += " WHERE " + " AND ".join(clauses)
            q += " ORDER BY created_at DESC"
            return [_row_to_res(r) for r in c.execute(q, args).fetchall()]
        finally:
            c.close()


def ledger_stats(connection_id: str = "", org_id: str = "") -> dict:
    """The moat metric: per connection, resolutions crystallized by source + total times served
    from the ledger. Served should grow while fresh probes/asks shrink — ambiguity burn-down."""
    rows = list_resolutions(connection_id, org_id=org_id)
    by_source: dict[str, int] = {}
    for r in rows:
        by_source[r.resolution_source] = by_source.get(r.resolution_source, 0) + 1
    return {
        "resolutions": len(rows),
        "by_source": by_source,
        "served_total": sum(r.use_count for r in rows),
    }


def supersede_resolution(res_id: str, why: str, org_id: Optional[str] = None) -> bool:
    """Retire one remembered reading and KEEP it: it is no longer served as a prior or bound to a
    run, and its row keeps what it said, when it was retired and why. Unlike `revoke_resolution`,
    which deletes, a later probe of the same dimension cannot bring it back — only a person's
    resolution does (`save_resolution`). Org-scoped like revoke. Returns whether a row was retired."""
    from pramanyx.org.context import current_org_id
    org = org_id if org_id is not None else current_org_id()
    with _LOCK:
        c = _conn()
        try:
            cur = c.execute("UPDATE ambiguity_resolutions SET superseded_at = ?, superseded_why = ? "
                            "WHERE id = ? AND org_id = ? AND superseded_at IS NULL",
                            (_now(), why, res_id, org))
            c.commit()
            done = cur.rowcount > 0
        finally:
            c.close()
    if done:
        _bump("ledger.superseded")
    return done


def revoke_resolution(res_id: str, org_id: Optional[str] = None) -> bool:
    """S5 cited memory — the REVOCABLE half of "remembered, cited, revocable".

    A remembered reading is a standing prior injected into every matching plan; a person who can see it must be able
    to retract it, one row at a time. Revoking SUPERSEDES (`supersede_resolution`): the row is kept with when and
    why, and is never served again. Until 2026-12-09 this deleted the row at one click — a reading the whole
    connection shared, gone with no history (the audit). The one deliberate delete left is a person erasing what is
    held about THEM (`forget_everything_of`). Org-scoped so a tenant can only revoke its own memory. Returns whether
    a row was retired."""
    return supersede_resolution(res_id, "revoked by a person", org_id=org_id)


def forget_own(res_id: str, person: str, org_id: Optional[str] = None) -> bool:
    """A person erases ONE row that is their own — what they asked to be remembered, a meaning they picked. Deleted,
    not superseded: a person erasing what is held about them is the deliberate exception to supersede-don't-delete
    (as `forget_everything_of` is for all of it). Never a row the connection shares: those are revoked, and kept
    (`revoke_resolution`). Returns whether a row went."""
    from pramanyx.org.context import current_org_id
    who = (person or "").strip().lower()
    if not who:
        return False
    org = org_id if org_id is not None else current_org_id()
    with _LOCK:
        c = _conn()
        try:
            cur = c.execute("DELETE FROM ambiguity_resolutions WHERE id = ? AND org_id = ? AND person = ?",
                            (res_id, org, who))
            c.commit()
            gone = cur.rowcount > 0
        finally:
            c.close()
    if gone:
        _bump("ledger.revoked")
    return gone


def supersede_verdict_reading(connection_id: str, subject: str, *, note: str = "", org_id: str = "",
                              why: str = "") -> bool:
    """Retire the reading `crystallize_verdict` kept for a correction that has been withdrawn — only while it is still
    that correction's: a later verdict on the same subject overwrote the row with its own words, and that one stands."""
    probe = AmbiguityResolution(connection_id=connection_id, org_id=org_id, dim_kind="AmbiIntent", dim_facet="grain",
                                subject=subject, resolved_reading="", resolution_source="verdict")
    probe.subject_fingerprint = _fingerprint(subject)
    res_id = probe.natural_key()
    with _LOCK:
        c = _conn()
        try:
            row = c.execute("SELECT resolved_reading, resolution_source FROM ambiguity_resolutions WHERE id = ? "
                            "AND superseded_at IS NULL", (res_id,)).fetchone()
        finally:
            c.close()
    if row is None or row["resolution_source"] != "verdict":
        return False
    said = (note or "").strip() or "reviewer-corrected reading"
    if (row["resolved_reading"] or "").strip() != said:
        return False
    return supersede_resolution(res_id, why or "its correction was withdrawn", org_id=org_id)


def purge_connections(connection_ids: list[str], org_id: Optional[str] = None) -> int:
    """Catalog-delete cascade — drop every resolution for the given connections. Returns the
    rows removed (observable, per the purge-hook contract)."""
    if not connection_ids:
        return 0
    placeholders = ",".join("?" for _ in connection_ids)
    with _LOCK:
        c = _conn()
        try:
            sql = f"DELETE FROM ambiguity_resolutions WHERE connection_id IN ({placeholders})"
            args = list(connection_ids)
            if org_id is not None:
                sql += " AND org_id = ?"; args.append(org_id)
            n = c.execute(sql, args).rowcount
            c.commit()
            return n
        finally:
            c.close()


def _bump(counter: str) -> None:
    try:
        from pramanyx.stats import stats
        stats.inc(counter)
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "ledger telemetry bump is best-effort", counter="ambiguity_ledger.bump_fail")


def memory_summary(person: str, org: str, *, keep: str = "", revision: str = "") -> list[dict]:
    """An extractive view of live preferences. Resolve only an exact, reviewed set of sources."""
    import re
    from pramanyx.db.metric_snapshot import source_fingerprint

    who = person.strip().lower()
    if not who:
        raise MemoryNotTheirs(keep)
    with _LOCK:
        c = _conn()
        try:
            rows = c.execute(
                "SELECT id, resolved_reading, created_at FROM ambiguity_resolutions "
                "WHERE person=? AND org_id=? AND dim_facet=? AND superseded_at IS NULL ORDER BY created_at DESC, id",
                (who, org, MEMORY)).fetchall()
            groups = {}
            for row in rows:
                text = row["resolved_reading"]
                assignment = re.fullmatch(r"([^:=]{1,120}?)\s*[:=]\s*(.+)", text)
                topic, value = assignment.groups() if assignment else ("", text)
                key = ("topic", topic.casefold()) if topic else ("source", row["id"])
                group = groups.setdefault(key, dict(topic=topic, sources=[]))
                group["sources"].append(dict(id=row["id"], text=text, at=row["created_at"], value=value))
            for group in groups.values():
                sources = group["sources"]
                group["revision"] = source_fingerprint(sources)
                group["conflict"] = len({s["value"] for s in sources}) > 1
                group["claim"] = "" if group["conflict"] else sources[0]["text"]
            if keep:
                selected = next((g for g in groups.values() if g["conflict"] and g["revision"] == revision
                                 and any(s["id"] == keep for s in g["sources"])), None)
                if not selected:
                    raise MemoryNotTheirs(keep)
                for source in sorted(selected["sources"], key=lambda s: s["id"]):
                    # Guard the winner too, so concurrent resolutions cannot retire both winners.
                    retiring = source["id"] != keep
                    cur = c.execute(
                        "UPDATE ambiguity_resolutions SET superseded_at=?, superseded_why=? "
                        "WHERE id=? AND person=? AND org_id=? AND dim_facet=? AND resolved_reading=? "
                        "AND superseded_at IS NULL",
                        (_now() if retiring else None, f"Preference resolved in favor of {keep}" if retiring else "",
                         source["id"], who, org, MEMORY, source["text"]))
                    if cur.rowcount != 1:
                        raise MemoryNotTheirs(keep)
                c.commit()
                _bump("ledger.superseded")
                return []
            return sorted(groups.values(), key=lambda g: not g["conflict"])
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()
