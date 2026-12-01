"""An industry's words for a connection's entities, and the rule that settles a word several of them answer to
(2026-12-01, the user: "an item is conceptually similar to a product, to an SKU, a part — how to handle such
potentially duplicate terms is the real win").

The samples warehouse's graph and the shipped core e-commerce map: "item" is a word the map gives the order line AND the
product, on purpose. Each test is a question whose own words decide which one it means — or do not, and then nothing
is guessed. No model is called.
"""
from __future__ import annotations

import json
import uuid
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from pramanyx.ontology import industry_words as W
from pramanyx.ontology.models import OntologyGraph

REPO = Path(__file__).resolve().parents[2]
GRAPH = REPO / "evals" / "ablation_samples_ecommerce_ontology_measured.json"


@pytest.fixture
def graph(monkeypatch):
    W._cache.clear()
    monkeypatch.setattr(W, "_industry_text", lambda c, s: "Online retail e-commerce")
    monkeypatch.setattr("pramanyx.packs.ontology_map.bound_pack_ids", lambda c, s: [])
    return OntologyGraph.model_validate(json.loads(GRAPH.read_text()))


def _read(question, graph, person=()):
    r = W.read(question, graph, person=list(person))
    return {x.text.lower(): x.entity for x in r.read}, {u.text.lower(): u.candidates for u in r.unsettled}, r


def test_the_connections_industry_picks_the_map_and_its_words_name_only_what_the_data_holds(graph):
    pack, phrases = W.words_on(graph)
    assert pack in ("core-ecommerce", "ecommerce-extended", "fashion-ecommerce")
    named = {e for es in phrases.values() for e in es}
    assert named <= set(graph.entities), "a word names only an entity this connection has"
    assert phrases[("item",)] >= {"OrderItem", "Product"}, "the overlap is the map's, on purpose"
    assert "Warehouse" not in named, "no table for it here, so no word for it"


@pytest.mark.parametrize("question, word, entity, how", [
    ("What is the total quantity of items by category?", "items", "OrderItem", "answers more"),
    ("How many items are out of stock?", "items", "Product", "holds what the question asks itself"),
    ("How many shoppers are there in each country?", "shoppers", "Customer", ""),
])
def test_a_word_several_entities_answer_to_is_settled_by_what_the_question_asks(graph, question, word, entity, how):
    read, unsettled, r = _read(question, graph)
    assert read.get(word) == entity and not unsettled
    assert all("not yet confirmed here" in s for s in r.steps() if s.startswith("Read"))
    assert how in r.read[0].how


def test_a_word_nothing_in_the_question_settles_is_said_and_never_guessed(graph):
    read, unsettled, r = _read("How many items are there?", graph)
    assert not read and set(unsettled["items"]) >= {"OrderItem", "Product"}
    assert "nothing in the question says which" in r.steps()[0]


def test_an_entitys_own_name_and_a_persons_word_come_before_the_industrys(graph):
    read, unsettled, _ = _read("How many order items are there?", graph)
    assert not read and not unsettled, "the table's own name: nothing for the industry to read"
    read, unsettled, _ = _read("How many items are there?", graph, person=["items"])
    assert not read and not unsettled, "a person's word wins before the rule runs"
    read, _, _ = _read("What is the product name of the most reviewed product?", graph)
    assert "product" not in read, "a property's name and the entity's own name are not industry words"


# ── the readers use it ─────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def conn(graph, tmp_path, monkeypatch):
    path = tmp_path / "metrics.json"
    path.write_text("[]")
    monkeypatch.setenv("PRAMANYX_METRICS_PATH", str(path))
    monkeypatch.setattr("pramanyx.routers.ontology.served_ontology_graph", lambda cid, s=None: graph)
    monkeypatch.setattr("pramanyx.actions.overlay.accepted_object_edits", lambda cid: [])
    monkeypatch.setattr("pramanyx.kernel.clock.person_clock", lambda *a, **k: "UTC")
    monkeypatch.setattr("pramanyx.kernel.clock.fiscal_start", lambda: 1)
    monkeypatch.setattr("pramanyx.ontology.vocabulary.synonyms_for", lambda c: [])
    return "iw" + uuid.uuid4().hex[:6]


@pytest.fixture(scope="module")
def warehouse(tmp_path_factory):
    from pramanyx.demo.setup import _seed_ecommerce
    path = tmp_path_factory.mktemp("samples") / "samples.duckdb"
    con = duckdb.connect(str(path))
    _seed_ecommerce(con)
    con.execute("SET search_path = 'ecommerce'")
    yield con
    con.close()


def _rows(con, sql):
    return sorted(tuple(round(float(v), 4) if isinstance(v, (float, Decimal)) else v for v in row)
                  for row in con.execute(sql).fetchall())


def test_the_structured_reading_counts_the_entity_an_industry_word_names_and_says_how(conn, warehouse):
    from pramanyx.agent import structured_reading as S
    r = S.read("How many shoppers are there in each country?", conn, dialect="duckdb")
    assert r is not None and r.complete, r and r.leftover
    assert any("not yet confirmed here" in s for s in r.steps)
    assert _rows(warehouse, r.sql) == _rows(warehouse, "SELECT country, COUNT(*) FROM customers GROUP BY 1")


def test_the_typed_querys_catalog_holds_the_settled_entity_and_says_how_the_word_was_read(conn):
    from pramanyx.agent import typed_query as TQ
    text, chosen, _ = TQ.catalog_for("What is the total quantity of items by category?", conn)
    assert chosen and chosen[0].id == "OrderItem"
    assert "WORD: Read “items” as OrderItem" in text
    text, chosen, _ = TQ.catalog_for("How many items are there?", conn)
    assert {"OrderItem", "Product"} <= {e.id for e in chosen} and "can mean" in text


def test_the_frame_reads_a_settled_word_as_its_entity_and_notes_it(graph, monkeypatch):
    monkeypatch.setattr("pramanyx.ontology.vocabulary.synonyms_for", lambda c: [])
    from pramanyx.ontology.framing import frame_question
    frame = frame_question("What is the total quantity of items by category?", graph)
    assert any(t.kind == "entity" and t.target == "OrderItem" and t.via == "industry word" for t in frame.terms)
    assert any("not yet confirmed here" in n for n in frame.notes)


def test_a_hyphenated_industry_is_the_packs_word_and_fashion_names_its_own_pack(graph, monkeypatch):
    """Lux, 2026-12-01: "Luxury Fashion Multi-Brand E-commerce" split "E-commerce" in two and read the generic map."""
    assert W._words("E-commerce") == ["ecommerce"]
    monkeypatch.setattr(W, "_industry_text", lambda c, s: "Luxury Fashion Multi-Brand E-commerce")
    W._cache.clear()
    assert W.pack_for(graph, "c", "s")[0] == "fashion-ecommerce"


# ── a tie is asked once, and the person's pick settles the word for them alone ─────────────────────────────────────

def _as(person):
    from pramanyx.org.context import set_user_id
    return set_user_id(person)


def test_a_tied_word_is_asked_once_with_each_thing_as_a_choice_and_the_pick_is_kept_for_the_asker_alone(conn, graph):
    """"How many items are there?" — the order line or the product. Ana is asked, picks the product, and is not asked
    again; her next question reads "items" as the product and says it was her choice. Bo, who picked nothing, is still
    asked — her pick never answers his question."""
    from types import SimpleNamespace

    from pramanyx.agent.clarify import assess_clarification
    from pramanyx.org.context import reset_user_id
    from pramanyx.routers import investigations as I
    q = "How many items are there?"
    t = _as("ana@example.com")
    try:
        ask = assess_clarification(q, conn)
        assert ask.should_ask and ask.source == "industry_word" and ask.terms == ["items"]
        product = next(o for o in ask.options if "product" in o.lower())
        assert len(ask.options) >= 2 and "Which do you mean?" in ask.question
        # the app sends the chip back with the turn; the door keeps it before the answer runs
        I._keep_clarify_answer(SimpleNamespace(clarify_reading=product, clarify_subject=q,
                                               clarify_source="industry_word", question=f"{q} — {product}"), conn)
        assert not assess_clarification(q, conn).should_ask, "asked once"
        r = W.for_connection("How many items were reviewed?", graph, conn)
        assert [(x.entity, x.chosen) for x in r.read] == [("Product", True)]
        assert "as you chose when asked" in r.steps()[0]
    finally:
        reset_user_id(t)
    t = _as("bo@example.com")
    try:
        assert assess_clarification(q, conn).should_ask, "her pick is hers"
    finally:
        reset_user_id(t)


def test_a_door_that_cannot_ask_back_answers_and_says_the_word_was_not_settled(conn):
    """The Coworker's tools and an agent's doors set `allow_clarify` false: nothing is asked; the typed query's catalog
    says what the word can mean, and the reading never guesses."""
    from pramanyx.agent import structured_reading as S
    from pramanyx.agent import typed_query as TQ
    assert S.read("How many items are there?", conn, dialect="duckdb") is None
    text, _chosen, _ = TQ.catalog_for("How many items are there?", conn)
    assert "WORD: “items” can mean" in text
