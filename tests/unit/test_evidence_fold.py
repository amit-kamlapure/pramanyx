"""The one-off fold of the retired evidence store into the Record (`record/evidence_fold`, 2026-11-30).

What these hold: the fold books what only the store held — measured only on the run's deep report receipt, else a
hypothesis at tier `said` — gives a finding the receipt already booked only its review, as a quiet version, never turns
a legacy `validated` into a confirmation, skips an analysis's own notes and a row whose run is gone, leaves the file
byte for byte as it was, books nothing the second time, and runs once: a marker in the ledger, written only when
nothing failed.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid

from pramanyx.evidence.models import EvidenceClaim
from pramanyx.kernel.ledger import DEEP_REPORT_KIND, Ledger
from pramanyx.record import claims as C
from pramanyx.record import deep_findings as F
from pramanyx.record import evidence_fold as fold
from pramanyx.record.writers import book_deep_findings, finding_key


def _conn() -> str:
    return "conn-" + uuid.uuid4().hex[:6]


_SCHEMA = """CREATE TABLE evidence_claims (
    id TEXT PRIMARY KEY, investigation_id TEXT NOT NULL, hypothesis_id TEXT, claim_text TEXT NOT NULL,
    sql_source TEXT, metric_used TEXT, data_freshness TEXT, confidence REAL, created_at TEXT NOT NULL,
    owner_feedback TEXT, feedback_note TEXT, downstream_recommendations TEXT NOT NULL DEFAULT '[]',
    outcome_status TEXT)"""


def _store(path, rows):
    con = sqlite3.connect(str(path))
    con.execute(_SCHEMA)
    for r in rows:
        con.execute("INSERT INTO evidence_claims (id, investigation_id, hypothesis_id, claim_text, sql_source, "
                    "confidence, created_at, owner_feedback, feedback_note) VALUES (?,?,?,?,?,?,?,?,?)",
                    (r["id"], r["inv"], r.get("phase"), r["text"], r.get("sql"), r.get("confidence"),
                     r.get("at", "2026-11-01T00:00:00Z"), r.get("feedback"), r.get("note")))
    con.commit()
    con.close()


def _digest(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_the_fold_books_what_only_the_store_held_and_carries_reviews_over(tmp_path):
    from pramanyx.db import history
    conn, conn2 = _conn(), _conn()
    booked = history.create_investigation("receipted run", conn)
    unbooked = history.create_investigation("run whose receipt failed", conn2)
    # the receipted run's finding is in the Record already, under the store row's id
    assert book_deep_findings(investigation_id=booked, connection_id=conn, receipt_id="rcpt-1", findings=[
        EvidenceClaim(id="row-booked", investigation_id=booked, claim_text="Refunds doubled", sql_source="SELECT 1")])
    # the second run has a deep report receipt, so a row with a query behind it is measured on it
    receipt = Ledger.default().artifact_write(DEEP_REPORT_KIND, f"ada:{conn2}:{unbooked}", {"question": "q"},
                                              conn_id=conn2)
    path = tmp_path / "evidence_ledger.db"
    _store(path, [
        {"id": "row-booked", "inv": booked, "text": "Refunds doubled", "sql": "SELECT 1",
         "feedback": "disputed", "note": "test orders included"},
        {"id": "row-measured", "inv": unbooked, "phase": "p1", "text": "Churn rose in March", "sql": "SELECT 2",
         "confidence": 0.8, "feedback": "validated"},
        {"id": "row-said", "inv": unbooked, "text": "Pricing is the likeliest driver"},
        {"id": "row-note", "inv": unbooked, "text": "Skipped: structured output empty."},
        {"id": "row-orphan", "inv": "gone-run", "text": "From a run deleted since", "sql": "SELECT 3"},
    ])
    before = _digest(path)

    counts = fold.fold(source=path)

    assert counts == {"rows": 5, "run_notes": 1, "no_connection": 1, "review_added": 1, "already": 0,
                      "booked_measured": 1, "booked_hypothesis": 1, "failed": 0}
    assert _digest(path) == before                                   # the file is read, never written
    # the booked finding gained the review only, as a new version, kept quiet; nobody was recorded, so it stays measured
    held = C.latest(finding_key(conn, booked, "row-booked"))
    assert held.version == 2 and held.tier == "measured" and held.extra["legacy_feedback"] == "disputed"
    assert held.extra["legacy_feedback_note"] == "test orders included"
    assert F.as_evidence(held)["owner_feedback"] == "disputed"
    # a legacy `validated` is never a confirmation: measured on the run's receipt, the review carried as legacy
    measured = C.latest(finding_key(conn2, unbooked, "row-measured"))
    assert measured.kind == "finding" and measured.tier == "measured" and measured.confidence is None
    assert [(w.kind, w.ref) for w in measured.warrants] == [("run", receipt)]
    assert measured.extra["legacy_feedback"] == "validated" and "approved_by" not in measured.extra
    said = C.latest(finding_key(conn2, unbooked, "row-said"))
    assert said.kind == "hypothesis" and said.tier == "said" and said.state == "open"
    assert C.latest(finding_key(conn2, unbooked, "row-note")) is None
    assert F.count_awaiting_review(conn2) == 1                       # the legacy review counts as reviewed

    # run twice, the second run books and restates nothing
    again = fold.fold(source=path)
    assert again["already"] == 3 and again["review_added"] == 0 and again["booked_measured"] == 0
    assert C.latest(finding_key(conn, booked, "row-booked")).version == 2


def test_a_row_with_a_query_but_no_receipt_is_a_hypothesis(tmp_path):
    from pramanyx.db import history
    conn = _conn()
    run = history.create_investigation("no receipt kept", conn)
    path = tmp_path / "ev.db"
    _store(path, [{"id": "r1", "inv": run, "text": "Orders fell 4%", "sql": "SELECT 4"}])
    assert fold.fold(source=path)["booked_hypothesis"] == 1
    c = C.latest(finding_key(conn, run, "r1"))
    assert c.kind == "hypothesis" and c.tier == "said" and "no receipt" in c.extra["why_hypothesis"]
    assert F.as_evidence(c)["sql_source"] == "SELECT 4"


def test_the_fold_runs_once_and_a_missing_store_is_nothing_to_fold(tmp_path):
    led = Ledger.default()
    led.meta_set(fold.MARKER, "")
    try:
        got = fold.fold_once(source=tmp_path / "absent.db")
        assert got is not None and got["rows"] == 0
        assert json.loads(led.meta_get(fold.MARKER))["rows"] == 0
        assert fold.fold_once(source=tmp_path / "absent.db") is None   # the marker makes every later start a no-op
    finally:
        led.meta_set(fold.MARKER, "")


def test_an_unreadable_store_leaves_the_marker_unset(tmp_path):
    led = Ledger.default()
    led.meta_set(fold.MARKER, "")
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"not a database at all, just bytes" * 64)
    try:
        got = fold.fold_once(source=bad)
        assert got["read_failed"] == 1 and not led.meta_get(fold.MARKER)
    finally:
        led.meta_set(fold.MARKER, "")
