"""ON-10 — the quick answer frames the question too.

The deep investigation has read a frame since ON-10: each business term resolved against what the business DECLARED — a
promise, a lag, a rule — with the SQL the object door compiles for it. The quick answer did not, so "what share of lines
broke the dispatch promise" re-derived "late" from column names on one door and read the declared definition on the
other. The frame is now one grounding producer, given to the quick answer and shown by the grounding receipt (the
receipt IS the prompt's blocks), with no model call: an ambiguous frame lists every definition the words fit.
"""
from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

from pramanyx.agent import grounding as G
from pramanyx.ontology import overrides as OV
from pramanyx.ontology import store as ST
from pramanyx.ontology.models import OntologyGraph
from pramanyx.util.json_store import KeyedJsonStore

REPO = Path(__file__).resolve().parents[2]
CONN = "frame-quick-t"
DISPATCH = "What percentage of order lines broke the dispatch promise?"


@pytest.fixture(autouse=True)
def served(tmp_path, monkeypatch):
    """Olist's declared business ontology — its order-to-delivery process and rules, measured — served for one scope."""
    monkeypatch.setattr(OV, "_ROOT", tmp_path / "ontology_overrides")
    monkeypatch.setattr(OV, "_DRAFT_ROOT", tmp_path / "ontology_overrides_draft")
    monkeypatch.setattr(ST, "_store", KeyedJsonStore(tmp_path / "onto_cache.json", max_entries=20))
    graph = OntologyGraph.model_validate(json.loads((REPO / "evals" / "ablation_olist_business_ontology.json").read_text()))
    ST.save_ontology(CONN, "ecommerce", "fp", graph.model_copy(update={"connection_id": CONN, "schema_name": "ecommerce"}))


def test_a_question_that_reaches_a_declared_definition_is_framed_for_the_quick_answer():
    block = G.question_frame(DISPATCH, CONN, schema_name="ecommerce")
    assert block.startswith("QUESTION FRAME") and "dispatch_breach_rate, compiled by the object door" in block
    assert block.endswith("\n\n")
    assert G.question_frame("How many sellers are there in each state?", CONN, schema_name="ecommerce") == ""


def test_an_ambiguous_question_lists_every_definition_it_fits_and_asks_no_model(monkeypatch):
    import pramanyx.agent.framing as AF

    def no_model(*_args, **_kwargs):
        raise AssertionError("the quick answer asked a model to choose a definition")
    monkeypatch.setattr(AF, "choose_definition", no_model)
    block = G.question_frame("What was late last month?", CONN, schema_name="ecommerce")
    assert "fit 2 declared definitions" in block
    assert "dispatch_breach_rate" in block and "delivery_breach_rate" in block


def test_the_grounding_receipt_carries_the_frame_the_answer_is_given():
    ctx = G.build_grounding_context(DISPATCH, CONN, eff_schema="ecommerce")
    frame = {b.key: b for b in ctx.blocks}["question_frame"]
    assert frame.present and frame.content == G.question_frame(DISPATCH, CONN, schema_name="ecommerce")
    empty = G.build_grounding_context("How many sellers are there in each state?", CONN, eff_schema="ecommerce")
    assert {b.key: b for b in empty.blocks}["question_frame"].present is False


def test_the_quick_answer_path_prepends_the_frame():
    """Wiring guard, the instructions block's idiom: a producer nothing consumes is the gap this closes."""
    from pramanyx.routers.investigations import _answer_core
    src = inspect.getsource(_answer_core)
    assert '_qctx.text("question_frame")' in src
    # since 2026-11-30 no request carries the warehouse: what people wrote travels in `_steering`, which reaches the
    # typed query and the last resort alike
    assert '_ask_typed(' in src and '(_steering, history_section)' in src and "                _steering,\n" in src


def test_the_frame_compiles_in_the_dialect_the_writer_writes():
    class Native:
        dialect, writes_native_sql = "bigquery", True

    class Translating:
        dialect, writes_native_sql = "postgres", False
    assert (G.writer_dialect(Native()), G.writer_dialect(Translating()), G.writer_dialect(None)) == (
        "bigquery", "duckdb", "duckdb")


def test_writer_and_rule_guard_share_one_frame(monkeypatch):
    from unittest.mock import Mock
    from pramanyx.agent import framing
    resolve = Mock(wraps=framing.resolve_frame)
    monkeypatch.setattr(framing, "resolve_frame", resolve)
    ctx = G.build_grounding_context(DISPATCH, CONN, db=object(), eff_schema="ecommerce", keys=("question_frame",))
    resolve.assert_called_once()
    assert ctx.text("question_frame").startswith("QUESTION FRAME")
    assert "dispatch_breach_rate" in str(ctx.extras["rule_frame"])
