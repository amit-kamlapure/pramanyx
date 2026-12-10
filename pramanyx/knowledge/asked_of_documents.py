"""What the uploaded documents hold of a question — read by code, before any model, at every door (R7b, 2026-12-09).

A test glossary uploaded to Documents defined "premium order" and an audit codeword. Asked "According to our documents,
what is a premium order, and what is the audit codeword?", Home and the Ask panel alike asked back "What counts as
“premium” here?" (the clarify gate's subjective-qualifier rule fired before anything read the documents), and the best
guess ran SQL and said "the source documents are needed". The documents were indexed and searchable; nothing asked them.

This module is the one reading of "the documents hold this": the words a question asks the meaning of
(:func:`asked_terms`), whether it asks for a meaning or a rule rather than a figure (:func:`asks_a_meaning`), and the
uploaded passages that hold one of those words (:func:`passages_holding`) — scoped exactly as the documents block every
engine is given is (`indexer.build_external_context_section`): an agent's own documents only, never a deprecated one,
never the compiled schema write-ups. A passage HOLDS a word when it says it, in so many words — a nearest-meaning hit on
its own is not a definition.

Readers: the clarify gate does not ask what a word means when the documents say (`agent/clarify.py`); the door answers
a question about a meaning from the passages, citing each document (`routers/investigations._stream_documents_answer`);
the quick answer is handed the documents when a figure's question names a word they define.
"""
from __future__ import annotations

import re
from typing import Optional

#: A question that names the documents as where its answer is.
ASKS_DOCUMENTS = re.compile(
    r"\b(?:according to|in|from|per|as per|based on|what do|what does)\s+(?:our|the|my|your)\s+"
    r"(?:documents?|docs|glossary|glossaries|handbook|handbooks|policy|policies|playbook|wiki|guide|guidelines|manual)\b",
    re.IGNORECASE)

#: The shapes of asking what a word means or what a rule says. Each captures the word asked about.
_MEANING_ASKS = (
    re.compile(r"\bwhat(?:'s| is| are)\s+(?:a|an)\s+(?P<t>[^?,.;:!]+)", re.IGNORECASE),
    re.compile(r"\bwhat(?:'s| is| are)\s+(?:the|our)\s+(?P<t>[^?,.;:!]*?\b(?:policy|policies|rule|rules|process|procedure|"
               r"definition|codeword|code word|code|meaning|criteria|threshold)\b(?:\s+(?:for|of|on)\s+[^?,.;:!]+)?)",
               re.IGNORECASE),
    re.compile(r"\bwhat does\s+(?:a|an|the|our)?\s*(?P<t>[^?,.;:!]+?)\s+mean\b", re.IGNORECASE),
    re.compile(r"\bwhat is meant by\s+(?:a|an|the)?\s*(?P<t>[^?,.;:!]+)", re.IGNORECASE),
    re.compile(r"\bwhat counts as\s+(?:a|an|the)?\s*(?P<t>[^?,.;:!]+)", re.IGNORECASE),
    re.compile(r"\b(?:define|definition of|meaning of|explain the term)\s+(?:a|an|the|our)?\s*(?P<t>[^?,.;:!]+)",
               re.IGNORECASE),
    re.compile(r"[“\"](?P<t>[^”\"]{2,60})[”\"]"),
)

#: A question that asks for a figure — a count, an amount, a period, a comparison — is a question for the data, whatever
#: word it defines on the way.
_DATA_ASK = re.compile(
    r"\b(?:how many|how much|number of|count of|total|sum of|average|avg|median|trend|compare|compared|versus|vs\.?|"
    r"growth|grew|fell|rose|change[ds]?|increase[ds]?|decrease[ds]?|top \d+|bottom \d+|by (?:month|week|day|year|"
    r"quarter|category|region|country|channel|status|segment|product|brand)|per (?:month|week|day|year)|last "
    r"(?:day|week|month|quarter|year)|this (?:week|month|quarter|year)|yesterday|today|ytd|year to date|in (?:19|20)\d\d)\b"
    r"|\b(?:19|20)\d\d\b|%",
    re.IGNORECASE)

#: Words that end the thing asked about ("a premium order, and what is the audit codeword" → "premium order").
_TAIL = re.compile(r"\s+(?:and|or|but|in|on|for this|here|now|please)\b.*$", re.IGNORECASE)
_LEAD = re.compile(r"^(?:our|the|a|an|this|that)\s+", re.IGNORECASE)
#: Too general to be a word a document defines.
_GENERIC = {"it", "this", "that", "thing", "things", "data", "the data", "question", "answer", "number", "value"}
#: The most words a term may have — longer is a clause, not a word.
_MAX_WORDS = 5


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s-]", " ", (text or "").lower())).strip()


def asked_terms(question: str, extra: tuple[str, ...] = ()) -> list[str]:
    """The words a question asks the meaning of, lower-cased, each once, in the order asked — plus ``extra`` (the clarify
    gate's subjective qualifiers it found). [] when it asks the meaning of nothing."""
    found: list[str] = []
    for pat in _MEANING_ASKS:
        for m in pat.finditer(question or ""):
            term = _LEAD.sub("", _TAIL.sub("", m.group("t").strip())).strip()
            term = _norm(term)
            if term and term not in _GENERIC and len(term.split()) <= _MAX_WORDS and term not in found:
                found.append(term)
    for t in extra:
        n = _norm(t)
        if n and n not in found:
            found.append(n)
    return found


def asks_a_meaning(question: str) -> bool:
    """A question for the documents, not the data: it asks what a word means or what a rule says (or names the
    documents as where the answer is), and asks for no figure."""
    q = question or ""
    if _DATA_ASK.search(q):
        return False
    return bool(ASKS_DOCUMENTS.search(q)) or bool(asked_terms(q))


def holds(passage: dict, term: str) -> bool:
    """The passage says the word, in so many words (its title or its text)."""
    t = _norm(term)
    return bool(t) and f" {t} " in f" {_norm(str(passage.get('title') or ''))} {_norm(str(passage.get('text') or ''))} "


def passages_holding(question: str, connection_id: Optional[str] = None, *, terms: Optional[list[str]] = None,
                     top_k: int = 4) -> list[dict]:
    """The uploaded passages that hold a word the question asks about (``terms``, default :func:`asked_terms`), best
    first, at most ``top_k`` — each the search's hit plus ``holds``: the words it holds. Scoped as the documents block
    every engine is given: the connection's (and every connection's) uploads, an active agent's own documents only, no
    deprecated document, no compiled schema write-up. [] when it asks about no word, when none holds one, or when the
    documents could not be searched (said to the counter, never raised: the question is answered as it was before)."""
    words = list(terms) if terms is not None else asked_terms(question)
    if not words:
        return []
    try:
        from pramanyx.knowledge.indexer import uploaded_passages
        hits = uploaded_passages(question, connection_id=connection_id or None, top_k=max(top_k * 6, 24))
    except Exception as exc:  # noqa: BLE001 — unread, the question is answered as before; the counter says it
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the documents could not be searched for a word the question asks about",
                 counter="knowledge.asked_of_documents")
        return []
    out: list[dict] = []
    for h in hits:
        held = [w for w in words if holds(h, w)]
        if held:
            out.append({**h, "holds": held})
        if len(out) >= top_k:
            break
    return out
