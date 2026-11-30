"""The documents block of a prompt is lean (the user, 2026-11-30: "the prompt must be lean — just enough to give a
direction"): a compiled schema document restates the schema every engine already has, and a passage is capped."""
import pramanyx.knowledge.indexer as ix


def test_schema_documents_are_left_out_and_a_long_passage_is_cut(monkeypatch):
    hits = [{"doc_id": "s1", "chunk_index": 0, "title": "Inventory Item", "fqn": "thelook.InventoryItem", "text": "x" * 3800},
            {"doc_id": "u1", "chunk_index": 0, "title": "Returns policy", "filename": "returns.pdf", "text": "word " * 600}]
    monkeypatch.setattr(ix, "search_documents", lambda q, top_k=4, **k: [dict(h) for h in hits])
    monkeypatch.setattr(ix, "canvas_doc_ids", lambda c: [])
    monkeypatch.setattr("pramanyx.custom_agents.context.agent_doc_ids", lambda: None)
    monkeypatch.setattr(ix, "_document_marks", lambda: {})
    monkeypatch.setattr("pramanyx.trust.answer_inputs.note_given", lambda *a, **k: None)
    lean = ix.build_external_context_section("returns", top_k=2, schema_docs=False)
    assert "Inventory Item" not in lean and "Returns policy" in lean
    assert len(lean) < 1600 and lean.rstrip().endswith("…")
    assert "Inventory Item" in ix.build_external_context_section("returns", top_k=2)      # a caller that wants them
