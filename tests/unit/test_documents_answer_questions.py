"""R7b (2026-12-09): uploaded documents answer the questions they hold.

A glossary uploaded to Documents defined "premium order" and an audit codeword. Asked "According to our documents, what
is a premium order, and what is the audit codeword?", Home and the Ask panel asked back "What counts as “premium” here?",
and the best guess ran SQL and said "the source documents are needed". These pin the fix at every layer it touches: the
one reading of what a question asks the meaning of (`knowledge.asked_of_documents`), the clarify gate that no longer
asks about a word the documents define, the door that answers a question about a meaning from the documents — with the
body the client sends, at quick and deep — and the receipt that names the document among the answer's sources.
"""
from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from pramanyx.knowledge import asked_of_documents as A
from pramanyx.routers import investigations as inv

GLOSSARY = {
    "doc_id": "doc-r7b", "title": "Audit R7B Glossary", "filename": "AUDIT R7b glossary.md", "chunk_index": 0, "fqn": "",
    "text": ("## Premium order\nA premium order is an order whose total sale price is at least 250 dollars and that was "
             "shipped with express delivery.\n\n## Audit codeword\nThe audit codeword for this quarter is HERON-47."),
    "score": 0.81, "matched_by": "meaning",
}
SCHEMA_DOC = {"doc_id": "schema-1", "title": "orders", "filename": "orders.md", "chunk_index": 0, "fqn": "thelook.orders",
              "text": "A premium order column does not exist here; orders hold status and created_at.", "score": 0.9}
OTHER = {"doc_id": "doc-kpi", "title": "KPI Handbook", "filename": "kpi.md", "chunk_index": 0, "fqn": "",
         "text": "Revenue is the sum of sale_price over completed order items.", "score": 0.7}
ASKED = "According to our documents, what is a premium order, and what is the audit codeword?"


@pytest.fixture
def corpus(monkeypatch):
    """The documents search answers with the glossary, a compiled schema document and another upload."""
    hits = [SCHEMA_DOC, GLOSSARY, OTHER]
    monkeypatch.setattr("pramanyx.knowledge.indexer.search_documents", lambda q, top_k=4, connection_id=None: list(hits))
    monkeypatch.setattr("pramanyx.knowledge.indexer._document_marks", lambda: {})
    monkeypatch.setattr("pramanyx.custom_agents.context.agent_doc_ids", lambda: None)
    return hits


# ── what a question asks the meaning of ──────────────────────────────────────────────────────────────────────────────

def test_the_words_a_question_asks_the_meaning_of():
    assert A.asked_terms(ASKED) == ["premium order", "audit codeword"]
    assert A.asked_terms("What does late return mean?") == ["late return"]
    assert A.asked_terms("What counts as a VIP customer here?") == ["vip customer"]
    assert A.asked_terms("How many orders were there yesterday?") == []


@pytest.mark.parametrize("question,meaning", [
    (ASKED, True),
    ("What does late return mean?", True),
    ("Per the policy, what is a late return?", True),
    ("How many premium orders were there last month?", False),          # a figure: the data's question
    ("What was revenue in 2024?", False),
    ("What is our item return rate?", False),                            # a value, not a meaning
])
def test_a_question_about_a_meaning_is_told_from_one_for_a_figure(question, meaning):
    assert A.asks_a_meaning(question) is meaning


def test_a_passage_holds_a_word_only_when_it_says_it_and_schema_write_ups_are_not_documents(corpus):
    held = A.passages_holding(ASKED, "c1")
    assert [p["doc_id"] for p in held] == ["doc-r7b"]                    # not the schema write-up, not the KPI handbook
    assert held[0]["holds"] == ["premium order", "audit codeword"]


def test_a_deprecated_document_and_an_agent_bound_to_none_hold_nothing(corpus, monkeypatch):
    monkeypatch.setattr("pramanyx.knowledge.indexer._document_marks", lambda: {"doc-r7b": {"status": "deprecated"}})
    assert A.passages_holding(ASKED, "c1") == []
    monkeypatch.setattr("pramanyx.knowledge.indexer._document_marks", lambda: {})
    monkeypatch.setattr("pramanyx.custom_agents.context.agent_doc_ids", lambda: set())
    assert A.passages_holding(ASKED, "c1") == []


def test_documents_that_cannot_be_searched_hold_nothing_and_the_question_goes_on(monkeypatch):
    from pramanyx.knowledge.indexer import DocumentSearchUnavailable

    def down(*a, **k):
        raise DocumentSearchUnavailable("the document store could not be read")
    monkeypatch.setattr("pramanyx.knowledge.indexer.search_documents", down)
    assert A.passages_holding(ASKED, "c1") == []


# ── the clarify gate ────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_gate_does_not_ask_what_a_word_means_when_the_documents_say(corpus, monkeypatch):
    from pramanyx.agent import clarify
    monkeypatch.setattr(clarify, "_defined_words_in", lambda q, c: [])
    monkeypatch.setattr(clarify, "industry_word_to_ask", lambda q, c: None)
    monkeypatch.setattr("pramanyx.semantic.areas.rival_meanings", lambda q, c: [])
    # held by the documents: not asked
    assert not clarify.assess_clarification("Show me the premium orders", "c1").should_ask
    # a question that names the documents as where its answer is: never asked back
    assert not clarify.assess_clarification(ASKED, "c1").should_ask
    # a qualifier no document defines is still asked about, as before
    asked = clarify.assess_clarification("Show me the loyal customers", "c1")
    assert asked.should_ask and asked.terms == ["loyal"]


# ── the door ────────────────────────────────────────────────────────────────────────────────────────────────────────

def _events(text: str) -> list[dict]:
    return [json.loads(ln[6:]) for ln in text.splitlines() if ln.startswith("data: ")]


class _Reader:
    """The model reading the passages: answers from them and names the one it used."""
    def __init__(self, held: bool = True):
        self.held, self.asked = held, []

    def complete(self, *, system, user, response_model, **k):
        self.asked.append(user)
        return response_model(held=self.held, used=[1], answer=(
            "From the Audit R7B Glossary: a premium order is an order of at least 250 dollars shipped with express "
            "delivery, and the audit codeword is HERON-47." if self.held else ""))


@pytest.fixture
def door(corpus, monkeypatch):
    async def model_body(*a, **k):                     # a body reached: the documents did not answer
        yield inv._sse("headline", {"headline": "ANSWERED FROM THE DATA"})
        yield inv._sse("done", {})
    for body in ("_stream_chat", "_stream_converse"):
        monkeypatch.setattr(inv, body, model_body)
    monkeypatch.setattr(inv, "_metered_stream", lambda gen, budget=None: gen)
    monkeypatch.setattr("pramanyx.agent.source_scope.said", lambda q, c: "")
    saved, receipts = [], []
    monkeypatch.setattr(inv, "save_chat_turn", lambda **k: saved.append(k) or "turn-1")
    monkeypatch.setattr(inv, "_write_answer_receipt", lambda **k: receipts.append(k) or {"receipt_id": "rcpt-1"})
    reader = _Reader()
    monkeypatch.setattr("pramanyx.llm.provider.get_provider", lambda role: reader)
    app = FastAPI()
    app.include_router(inv.router)
    return TestClient(app), reader, saved, receipts


# what the app's chat route sends (`web/app/api/chat/route.ts` upstreamRequest): Home's quick ask, and "/agent" deep
_BODY = {"connection_id": "c1", "canvas_id": None, "schema": None, "history": [], "session_id": "s-1",
         "agent_id": None, "skip_clarify": False, "clarify_reading": "", "clarify_subject": "", "clarify_source": "",
         "clarify_asked": "", "clarify_options": [], "insight_id": None, "deep": False, "seed_sql": None,
         "seed_context": "", "skip_cache": False, "mode": None, "purpose": "", "surface": "home", "brief_period": "",
         "focus": None}


@pytest.mark.parametrize("depth", ["auto", "deep"])
def test_the_door_answers_a_meaning_from_the_documents_and_cites_them(door, depth):
    client, reader, saved, receipts = door
    evs = _events(client.post("/ask", json={**_BODY, "question": ASKED, "depth": depth}).text)
    assert not any(e["type"] == "clarify" for e in evs), "asked back what the documents say"
    headline = next(e["headline"] for e in evs if e["type"] == "headline")
    assert "HERON-47" in headline and "ANSWERED FROM THE DATA" not in headline
    route = next(e for e in evs if e["type"] == "route")
    assert route["body"] == "documents" and "Audit R7B Glossary" in route["why"]
    # the model read only the passages that hold a word asked about
    assert "HERON-47" in reader.asked[0] and "KPI Handbook" not in reader.asked[0] and "thelook.orders" not in reader.asked[0]
    # saved as a turn of the conversation, and its receipt names the document it rests on
    assert saved and saved[0]["question"] == ASKED and saved[0]["session_id"] == "s-1"
    assert receipts[0]["guard_edges"] == [("document_cited", "document:doc-r7b", "Audit R7B Glossary")]
    assert any(e["type"] == "receipt_id" and e["receipt_id"] == "rcpt-1" for e in evs)


def test_a_question_for_a_figure_goes_on_to_the_data(door):
    client, reader, _saved, _receipts = door
    evs = _events(client.post("/ask", json={**_BODY, "question": "How many premium orders were there last month?",
                                             "depth": "auto"}).text)
    assert reader.asked == []                                            # no documents answer was written
    assert any(e.get("headline") == "ANSWERED FROM THE DATA" for e in evs)


def test_passages_the_model_reads_as_not_answering_leave_the_question_to_the_data(door):
    client, reader, saved, _receipts = door
    reader.held = False
    evs = _events(client.post("/ask", json={**_BODY, "question": "What is a premium order?", "skip_clarify": True,
                                             "depth": "auto"}).text)
    assert reader.asked and not saved
    assert any(e.get("headline") == "ANSWERED FROM THE DATA" for e in evs)


def test_the_quick_answer_is_given_the_documents_when_they_define_a_word_of_its_question(corpus):
    assert "docs" in inv._answer_context_for("How many premium orders were there last month?", "c1")
    assert "docs" not in inv._answer_context_for("How many orders were there last month?", "c1")
