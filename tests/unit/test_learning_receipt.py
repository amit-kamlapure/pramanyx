"""Per-run Learning Receipt (Wave 1 · E4) — the closed loop's per-answer work, made visible.

Covers the run accumulator (LearningSignals on RunMetrics), the pure builder, and the crystallize
touchpoint. Flag-gated (learning.receipt): off → None → byte-identical (no receipt section, no SSE).
"""
from __future__ import annotations

import pytest

from pramanyx.agent.learning_receipt import build_activation_receipt, build_learning_receipt
from pramanyx.kernel import metering


@pytest.fixture
def run():
    """An active metered run — mirrors the answer path's _metered_stream wrapper."""
    token = metering.start()
    try:
        yield
    finally:
        metering.reset(token)


def _ra(*sources):
    """A resolved-ambiguity list shaped like the Trust-Receipt writer's _resolved_ambig."""
    return [{"subject": f"s{i}", "reading": "r", "source": s} for i, s in enumerate(sources)]


# ── the run accumulator ───────────────────────────────────────────────────────

def test_record_learning_is_noop_without_a_run():
    assert metering.learning_snapshot() is None
    metering.record_learning(resolutions_crystallized=1)     # background/seed call must not crash
    assert metering.learning_snapshot() is None


def test_record_learning_accumulates_within_a_run(run):
    metering.record_learning(resolutions_crystallized=1)
    metering.record_learning(resolutions_crystallized=1)
    assert metering.learning_snapshot() == {"resolutions_crystallized": 2}


def test_record_learning_ignores_unknown_fields(run):
    metering.record_learning(bogus_field=5, resolutions_crystallized=1)
    snap = metering.learning_snapshot()
    assert snap["resolutions_crystallized"] == 1 and "bogus_field" not in snap


def test_cost_snapshot_stays_byte_identical(run):
    # Learning rides the same accumulator but is a SEPARATE surface — the cost blob stamped on the
    # Trust Receipt must not gain a `learning` key.
    metering.record_learning(resolutions_crystallized=3)
    assert "learning" not in metering.snapshot()


# ── the pure builder ──────────────────────────────────────────────────────────

def test_receipt_is_none_when_nothing_happened(monkeypatch, run):
    assert build_learning_receipt([]) is None                # all-zero receipt is noise → suppressed


def test_receipt_counts_readings_and_corrections(monkeypatch, run):
    r = build_learning_receipt(_ra("probe", "user", "verdict"))
    assert r["readings_reused"] == 3
    # a correction is APPLIED only when the answer says it changed the statement (2026-12-09); a verdict's reading
    # that merely matched the question is counted as matched
    assert (r["corrections_applied"], r["corrections_matched"]) == (0, 1)
    applied = build_learning_receipt(_ra("verdict"), corrections=[{"id": 7, "note": "n", "state": "applied"}])
    assert (applied["corrections_applied"], applied["corrections_matched"]) == (1, 0)
    assert r["by_source"] == {"probe": 1, "user": 1, "verdict": 1}
    assert r["resolutions_crystallized"] == 0


def test_receipt_merges_runtime_events(monkeypatch, run):
    metering.record_learning(resolutions_crystallized=1)
    r = build_learning_receipt([])                           # no readings, but runtime events → still surfaced
    assert r is not None and r["readings_reused"] == 0
    assert r["resolutions_crystallized"] == 1


# ── the touchpoint (end to end) ───────────────────────────────────────────────

def test_crystallize_records_a_signal_within_a_run(run):
    from pramanyx.semantic.ambiguity_ledger import crystallize_user_choice, purge_connections
    purge_connections(["lr_cryst"])
    crystallize_user_choice("lr_cryst", "top products", "by revenue")
    assert metering.learning_snapshot()["resolutions_crystallized"] == 1


# ── the Trust-Receipt integration (no LLM) ────────────────────────────────────

def _capture_artifacts(monkeypatch):
    """Patch artifact_write/emit on the Ledger CLASS; return the captured-payload list.

    On the class, not on the singleton. Patched on the instance, monkeypatch "restores" by setting the old
    bound method ON THE INSTANCE, where there was none before: from then on the singleton carries its own
    `emit`, which shadows the class's, and every later test that patches `Ledger.emit` patches something the
    singleton no longer reads. Receipt 2026-11-13: `test_tc5_govern_justifications` raised from a patched
    `Ledger.emit`, the route never saw it, and a read that must be refused was served — but only when this
    file had run first in the same process, which a new set of test files made CI's sharding do."""
    from pramanyx.kernel.ledger import Ledger
    payloads: list[dict] = []
    monkeypatch.setattr(Ledger, "artifact_write", lambda self, kind, nk, payload, **kw: payloads.append(payload))
    monkeypatch.setattr(Ledger, "emit", lambda self, *a, **k: None)
    return payloads


def test_write_answer_receipt_attaches_and_returns_learning(monkeypatch, run):
    monkeypatch.setenv("PRAMANYX_CLOSED_LOOP", "1")            # retrieve_resolutions is closed_loop-gated
    from pramanyx.semantic.ambiguity_ledger import crystallize_user_choice, purge_connections
    purge_connections(["lr_wr"])
    crystallize_user_choice("lr_wr", "top products", "by revenue")   # matched below + records crystallized=1
    payloads = _capture_artifacts(monkeypatch)

    from pramanyx.routers.investigations import _write_answer_receipt
    out = _write_answer_receipt(
        kind="chat_answer", natural_key="chat:lr_wr:t1", question="what are the top products?",
        sqls=["SELECT 1"], headline="Top products", schema="", connection_id="lr_wr")

    lr = out["learning"]
    assert lr and lr["readings_reused"] >= 1 and lr["resolutions_crystallized"] == 1
    assert payloads and payloads[0].get("learning") == lr    # the SAME receipt is persisted + returned


def test_record_activation_noop_without_a_run():
    assert metering.activations_snapshot() is None
    metering.record_activation("deep_analysis.premise_check")          # off-run touchpoint must not crash
    assert metering.activations_snapshot() is None


def test_activation_receipt_none_when_nothing_fired(monkeypatch, run):
    assert build_activation_receipt() is None


def test_activation_receipt_aggregates_with_reasons(monkeypatch, run):
    metering.record_activation("deep_analysis.premise_check")
    metering.record_activation("capability.contract")
    metering.record_activation("capability.contract")        # fired twice this run
    r = build_activation_receipt()
    assert r is not None
    by = {e["capability"]: e for e in r}
    assert by["deep_analysis.premise_check"]["count"] == 1 and by["deep_analysis.premise_check"]["reason"]   # trigger text present
    assert by["capability.contract"]["count"] == 2


def test_write_answer_receipt_carries_activations(monkeypatch, run):
    metering.record_activation("capability.contract")
    payloads = _capture_artifacts(monkeypatch)

    from pramanyx.routers.investigations import _write_answer_receipt
    out = _write_answer_receipt(
        kind="chat_answer", natural_key="chat:act:t1", question="anything",
        sqls=["SELECT 1"], headline="h", schema="", connection_id="act")

    assert out["learning"] is None                           # learning flag off
    assert out["activations"] and out["activations"][0]["capability"] == "capability.contract"
    assert payloads and payloads[0].get("activations") == out["activations"]
