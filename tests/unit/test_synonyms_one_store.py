"""Synonyms live in ONE store (2026-11-30): the vocabulary.

A word's other names lived in two places — the ontology vocabulary (`ontology/vocabulary.py`) and a Definition's own
``extra.aliases`` — and mined synonyms only as Record usage claims. The clarify gate read a Definition's aliases; the
value probe, the frame and the prompt's synonym block read only the vocabulary, so a word known at one door was "not
present in this data" at the next. Now a Definition's other names are vocabulary rows of subject kind ``definition``,
a removed word is superseded (kept beneath, never deleted), and a one-off fold moves what the claims held.
"""
from __future__ import annotations

import json
import uuid

import pytest

from pramanyx.ontology import vocabulary as V
from pramanyx.record import claims as C
from pramanyx.record import writers as W


def _conn() -> str:
    return "syn-" + uuid.uuid4().hex[:8]


def _rows(conn: str, kind: str = "definition") -> list[tuple[str, str, str]]:
    return [(s.subject_id, s.synonym, s.source) for s in V.synonyms_for(conn, subject_kind=kind)]


# ── the writers ──────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_definition_s_other_names_are_vocabulary_rows_and_never_the_claim_s():
    conn = _conn()
    W.write_definition(connection_id=conn, term="Monthly Recurring Revenue", text="Sum of active subscriptions.",
                       by="user:ana", aliases=["MRR", "recurring revenue"])
    claim = C.latest(W.definition_key(conn, "Monthly Recurring Revenue"))
    assert "aliases" not in claim.extra
    assert _rows(conn) == [("monthly-recurring-revenue", "mrr", "human"),
                           ("monthly-recurring-revenue", "recurring revenue", "human")]
    # the word as written is what a reader is shown; the matched term is folded
    assert V.definition_aliases(conn, "monthly recurring revenue") == ["MRR", "recurring revenue"]
    W.write_definition(connection_id=conn, term="Monthly Recurring Revenue", text="Sum of active subscriptions.",
                       by="user:ana", aliases=["mrr", "recurring revenue"])                 # a change of case only
    assert V.definition_aliases(conn, "monthly recurring revenue") == ["mrr", "recurring revenue"]


def test_a_word_taken_off_a_definition_is_withdrawn_kept_beneath_never_deleted():
    conn = _conn()
    W.write_definition(connection_id=conn, term="Churn", text="No order in 180 days.", by="user:ana",
                       aliases=["lapsed", "lost"])
    W.write_definition(connection_id=conn, term="Churn", text="No order in 180 days.", by="user:ana", aliases=["lapsed"])
    assert V.definition_aliases(conn, "Churn") == ["lapsed"]
    (gone,) = V.read_vocabulary(conn)["withdrawn"]
    assert (gone["subject_id"], gone["synonym"], gone["withdrawn_by"]) == ("churn", "lost", "user:ana")
    assert gone["withdrawn_at"]
    # aliases left out of a write keep the list as it is
    W.write_definition(connection_id=conn, term="Churn", text="No order in 120 days.", by="user:ana")
    assert V.definition_aliases(conn, "Churn") == ["lapsed"]


def test_a_draft_only_said_is_mined_until_its_owner_publishes_it():
    conn = _conn()
    W.draft_definition_for(connection_id=conn, term="Active customer", text="Paid in 30 days.", person="user:ana",
                           aliases=["active buyer"])
    assert _rows(conn) == [("active-customer", "active buyer", "mined")]
    W.approve_definition(connection_id=conn, term="Active customer", by="user:ana")
    assert _rows(conn) == [("active-customer", "active buyer", "human")]


def test_a_withdrawn_definition_takes_its_other_names_with_it():
    conn = _conn()
    W.write_definition(connection_id=conn, term="GMV", text="Gross merchandise value.", by="user:ana",
                       aliases=["gross sales"])
    W.withdraw_definition(connection_id=conn, term="GMV", by="user:ana", reason="not ours")
    assert _rows(conn) == []
    assert [w["synonym"] for w in V.read_vocabulary(conn)["withdrawn"]] == ["gross sales"]


def test_one_word_in_two_areas_keeps_two_lists_of_other_names():
    conn = _conn()
    W.write_definition(connection_id=conn, term="Active customer", area="Finance", text="Paid in 30 days.",
                       by="user:ana", aliases=["paying customer"])
    W.write_definition(connection_id=conn, term="Active customer", area="Marketing", text="Opened an email.",
                       by="user:bo", aliases=["engaged customer"])
    assert V.definition_aliases(conn, "Active customer", "Finance") == ["paying customer"]
    assert V.definition_aliases(conn, "Active customer", "Marketing") == ["engaged customer"]
    assert V.definition_subject("Active customer", "Finance") == "active-customer/in-finance"


def test_a_suggested_edit_s_names_wait_for_its_owner():
    conn = _conn()
    W.write_definition(connection_id=conn, term="GMV", text="Gross merchandise value.", by="user:ana")
    s = W.suggest_definition_edit(connection_id=conn, term="GMV", by="user:cai", aliases=["gross sales"])
    assert V.definition_aliases(conn, "GMV") == []                     # a suggestion, not yet the owner's word
    W.decide_definition_suggestion(connection_id=conn, term="GMV", suggestion_id=s["id"], by="user:ana", accept=True)
    assert V.definition_aliases(conn, "GMV") == ["gross sales"]


def test_remove_synonym_supersedes_any_row():
    conn = _conn()
    V.add_synonym(conn, "metric", "revenue", "takings")
    assert V.remove_synonym(conn, "metric", "revenue", "Takings", by="user:ana") is True
    assert V.synonyms_for(conn) == []
    assert V.withdrawn_synonyms(conn) == {("metric", "revenue", "takings")}
    assert V.remove_synonym(conn, "metric", "revenue", "takings") is False
    V.add_synonym(conn, "metric", "revenue", "takings")                 # put back by a person: no longer withdrawn
    assert V.withdrawn_synonyms(conn) == set() and V.metric_words(conn) == {"revenue": ["takings"]}


def test_a_mined_synonym_is_a_vocabulary_row_unless_a_person_declined_it():
    from pramanyx.ontology.candidates import Candidate
    conn = _conn()
    V.decline_synonym(conn, "term", "orders", "baskets", by="user:ana")
    cands = [Candidate(connection_id=conn, kind="synonym", subject="orders", proposal=p, origin="verdict",
                       source_rank="mined", evidence="seen") for p in ("purchases", "baskets")]
    W.book_usage_claims(connection_id=conn, candidates=cands)
    assert _rows(conn, "term") == [("orders", "purchases", "mined")]
    W.book_usage_claims(connection_id=conn, candidates=cands)          # a second mining writes nothing new
    assert _rows(conn, "term") == [("orders", "purchases", "mined")]


# ── the readers: one set of words at every door ──────────────────────────────────────────────────────────────


def test_the_clarify_gate_and_the_value_probe_know_the_same_words(monkeypatch):
    import pramanyx.agent.framing as AF
    from pramanyx.agent.clarify import _defined_words_in
    from pramanyx.semantic.answer_resolution import _declared_words, _norm_name
    conn = _conn()
    monkeypatch.setattr(AF, "served_graph", lambda c, s=None: None)     # no ontology: the Definitions still count
    W.write_definition(connection_id=conn, term="Active customer", text="Paid in 30 days.", by="user:ana",
                       aliases=["Paying shopper"])
    q = "how many paying shoppers did we have"
    assert AF.framed_terms(q, conn) == ["Paying shopper"]
    assert _defined_words_in(q, conn) == ["paying shopper"]
    assert _norm_name("Paying shopper") in _declared_words(q, conn)       # the probe never calls it "not present"
    # a withdrawn name is known to neither
    W.write_definition(connection_id=conn, term="Active customer", text="Paid in 30 days.", by="user:ana", aliases=[])
    assert AF.framed_terms(q, conn) == [] and _defined_words_in(q, conn) == []


def test_a_definition_s_other_name_frames_as_what_its_word_names():
    from pramanyx.ontology.framing import frame_question
    from pramanyx.ontology.models import OntologyGraph
    from tests.unit.test_object_bindings import GRAPH
    graph = OntologyGraph.model_validate(json.loads(GRAPH.read_text()))
    q = "How many baskets were placed last month?"
    plain = {(t.kind, t.target) for t in frame_question(q, graph).terms}
    framed = frame_question(q, graph, synonyms=[("definition", "order", "baskets")])
    got = {(t.kind, t.target, t.via) for t in framed.terms if t.text.lower() == "baskets"}
    assert ("entity", "Order", "synonym") in got and ("entity", "Order") not in plain
    # a word the graph declares nothing for frames nothing
    assert not [t for t in frame_question(q, graph, synonyms=[("definition", "no-such-word", "baskets")]).terms
                if t.text.lower() == "baskets"]


def test_the_prompt_block_names_the_defined_word():
    conn = _conn()
    W.write_definition(connection_id=conn, term="Monthly Recurring Revenue", area="Finance", text="Sum.", by="user:ana",
                       aliases=["MRR"])
    block = V.build_synonyms_block(conn)
    assert '- "mrr" means the defined word "Monthly Recurring Revenue" (in Finance)' in block


def test_the_knowledge_base_the_linker_and_the_record_door_read_the_vocabulary(monkeypatch):
    from pramanyx.ontology.context_graph_build import load_record_definitions
    from pramanyx.semantic import connection_kb as KB
    from pramanyx.tools import schema_linker
    conn = _conn()
    W.write_definition(connection_id=conn, term="Revenue", text="Completed order value.", by="user:ana",
                       aliases=["takings"])
    (entry,) = KB.load_entries(conn)
    assert entry.tags == ["takings"]
    assert load_record_definitions(conn)[0]["aliases"] == ["takings"]
    schema_linker.invalidate_hints(conn)
    _tables, _cols, synonyms = schema_linker.build_connection_hints(conn)
    assert "revenue" in synonyms.get("takings", set())
    # a Definition's word names no table: the linker is never handed one to hint at
    assert "revenue" not in V.synonym_expansion(conn).get("takings", set())


def test_discover_lists_a_definition_with_its_other_names(monkeypatch):
    from pramanyx.discover import items as D
    conn = _conn()
    W.write_definition(connection_id=conn, term="Revenue", text="Completed order value.", by="user:ana",
                       aliases=["takings"])
    W.approve_definition(connection_id=conn, term="Revenue", by="user:ana")
    (item,) = D.definitions(D.Scope(None, "user:ana", {conn: "Shop"})).items
    assert item.detail["synonyms"] == ["takings"]


# ── the one-off fold ─────────────────────────────────────────────────────────────────────────────────────────


def _legacy_definition(conn: str, term: str, aliases: list[str], tier: str = "approved", area: str = "") -> None:
    """A Definition as the writer booked it before 2026-11-30: its other names on the claim."""
    claim = C.Claim(kind="definition", tier=tier, status="Final", as_of="2026-11-01",
                    about=C.About(kind="connection", key=conn), statement=C.Statement(text=f"What {term} means."),
                    owner="user:ana", author="user:ana", author_kind="person" if tier != "said" else "system",
                    extra={"term": term, "area": area, "aliases": aliases})
    C.book(claim, key=W.definition_key(conn, term, area), conn_id=conn)


def _usage_synonym(conn: str, subject: str, proposal: str) -> None:
    claim = C.Claim(kind="usage", tier="mined", status="Provisional", as_of="2026-11-01",
                    about=C.About(kind="connection", key=conn), statement=C.Statement(text=f"{proposal} for {subject}"),
                    warrants=[C.Warrant(kind="query_history", ref=f"history:{conn}:x:{proposal}", detail="seen",
                                        content_hash=proposal)],
                    author="query history", author_kind="system",
                    extra={"candidate_kind": "synonym", "subject": subject, "proposal": proposal})
    C.book(claim, key=C.claim_key("usage", conn, "synonym", proposal), conn_id=conn)


def _forget_marker(conn: str) -> None:
    from pramanyx.kernel.ledger import Ledger
    Ledger.default().meta_set(f"vocabulary:definition-aliases-folded:{conn}", "")


def test_the_fold_moves_each_definition_s_aliases_and_each_mined_synonym_once():
    conn = _conn()
    _legacy_definition(conn, "GMV", ["Gross sales", "gmv total"])
    _legacy_definition(conn, "Active customer", ["shopper"], tier="said", area="Finance")
    _usage_synonym(conn, "orders", "purchases")
    before = [C.latest(W.definition_key(conn, "GMV")).id]
    assert V.fold_definition_aliases(conn) == 4
    assert V.definition_aliases(conn, "GMV") == ["Gross sales", "gmv total"]
    assert _rows(conn) == [("gmv", "gmv total", "human"), ("gmv", "gross sales", "human"),
                           ("active-customer/in-finance", "shopper", "mined")]
    assert _rows(conn, "term") == [("orders", "purchases", "mined")]
    assert [C.latest(W.definition_key(conn, "GMV")).id] == before          # the claims are not restated
    # once-marked: a second call reads nothing
    assert V.fold_definition_aliases(conn) == 0


def test_the_fold_is_idempotent_and_never_brings_back_a_word_a_person_removed():
    conn = _conn()
    _legacy_definition(conn, "GMV", ["gross sales", "gmv total"])
    V.fold_definition_aliases(conn)
    V.remove_synonym(conn, "definition", "gmv", "gmv total", by="user:ana")
    V.decline_synonym(conn, "definition", "gmv", "gross sales", by="user:ana")
    _forget_marker(conn)                                                    # as if it had never run
    assert V.fold_definition_aliases(conn) == 0
    assert V.definition_aliases(conn, "GMV") == []


def test_the_fold_runs_on_first_read_and_for_every_connection_at_startup():
    from pramanyx.semantic import connection_kb as KB
    one, two = _conn(), _conn()
    _legacy_definition(one, "GMV", ["gross sales"])
    _legacy_definition(two, "Churn", ["lapsed"])
    (entry,) = KB.load_entries(one)                                        # the read that folds the legacy file
    assert entry.tags == ["gross sales"]
    got = V.fold_every_connections_definition_aliases(force=True)
    assert got.get(two) == 1 and one not in got
    assert V.fold_every_connections_definition_aliases() == {}            # once-marked as a whole
    assert V.definition_aliases(two, "Churn") == ["lapsed"]


def test_a_write_folds_the_connection_first_so_no_old_name_is_lost():
    conn = _conn()
    _legacy_definition(conn, "GMV", ["gross sales"])
    W.write_definition(connection_id=conn, term="GMV", text="Gross merchandise value, net.", by="user:ana")
    assert V.definition_aliases(conn, "GMV") == ["gross sales"]
    assert "aliases" not in C.latest(W.definition_key(conn, "GMV")).extra


@pytest.mark.parametrize("tier, source", [("approved", "human"), ("declared", "human"), ("said", "mined")])
def test_a_definition_s_tier_names_its_source(tier, source):
    assert V.DEFINITION_TIER_SOURCE[tier] == source
