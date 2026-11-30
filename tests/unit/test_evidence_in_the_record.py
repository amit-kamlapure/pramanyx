"""The evidence store folded into the Record (2026-11-30).

What these hold: a deep analysis's findings are read back from the Record by the Evidence routes in the shape the web
has always read; a review is a new VERSION naming the person, never an update — validated confirms a measured finding,
a hypothesis is refused validation and says why, disputed takes the corrected wording for a finding and the reason for
a hypothesis, needs context is a quiet restatement; a review sent with an earlier version's id, or the finding's own
id, reaches the version that stands; the review queue counts from the Record; the ledger's prefix read returns only
the current versions under the prefix, exactly; and the analyst's report receipt books what synthesis handed it.
The one-off fold of the retired store is `test_evidence_fold.py`.
"""
from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

from pramanyx.evidence.models import EvidenceClaim
from pramanyx.kernel.ledger import Ledger
from pramanyx.record import claims as C
from pramanyx.record import deep_findings as F
from pramanyx.record.writers import book_deep_findings, finding_key
from pramanyx.routers import investigations as inv


@pytest.fixture(autouse=True)
def _a_person(monkeypatch):
    monkeypatch.setenv("PRAMANYX_LOCAL_USER", "ana")


def _conn() -> str:
    return "conn-" + uuid.uuid4().hex[:6]


def _analysis(conn: str) -> tuple[str, list[str]]:
    """An analysis on ``conn`` whose receipt booked one measured finding and one hypothesis."""
    from pramanyx.db import history
    inv_id = history.create_investigation("why did returns rise?", conn)
    ids = book_deep_findings(investigation_id=inv_id, connection_id=conn, receipt_id="rcpt-" + inv_id[:8], findings=[
        EvidenceClaim(investigation_id=inv_id, hypothesis_id="p1", claim_text="Returns rose 12% in the north",
                      sql_source="SELECT region, COUNT(*) FROM returns GROUP BY 1"),
        EvidenceClaim(investigation_id=inv_id, hypothesis_id="p2", claim_text="Late dispatch is the likeliest driver")])
    assert len(ids) == 2
    return inv_id, ids


def _feedback(inv_id: str, claim_id: str, feedback: str, **kw) -> dict:
    return inv.submit_claim_feedback(inv_id, claim_id, inv.EvidenceFeedbackRequest(feedback=feedback, **kw),
                                     principal=None, request=None)


# ── read ───────────────────────────────────────────────────────────────────────────────────

def test_the_routes_read_the_findings_from_the_record_in_the_shape_the_web_reads():
    conn = _conn()
    inv_id, ids = _analysis(conn)
    got = inv.get_investigation_evidence(inv_id)
    assert [g["claim_text"] for g in got] == ["Returns rose 12% in the north", "Late dispatch is the likeliest driver"]
    assert [g["id"] for g in got] == ids
    assert [g["claim_kind"] for g in got] == ["finding", "hypothesis"]
    assert got[0]["sql_source"].startswith("SELECT region") and got[1]["sql_source"] is None
    assert all(g["owner_feedback"] is None and g["confidence"] is None and g["investigation_id"] == inv_id for g in got)
    assert [g["hypothesis_id"] for g in got] == ["p1", "p2"]
    recent = inv.get_recent_evidence(conn)
    assert {g["id"] for g in recent} == set(ids)
    assert inv.get_investigation_evidence("no-such-run") == []


# ── review ─────────────────────────────────────────────────────────────────────────────────

def test_validated_confirms_a_measured_finding_as_a_new_version_naming_the_person():
    conn = _conn()
    inv_id, (finding, _) = _analysis(conn)
    out = _feedback(inv_id, finding, "validated")
    assert out["owner_feedback"] == "validated" and out["id"] != finding
    now = C.get(out["id"])
    assert now.tier == "approved" and now.extra["approved_by"] == "user:ana" and now.version == 2
    assert C.get(finding).superseded_by == out["id"]                  # the first version kept, superseded
    # the same mark again, nothing new said, books nothing — sent with the old id it still reaches the one that stands
    again = _feedback(inv_id, finding, "validated")
    assert again["id"] == out["id"] and len(C.versions(now.key)) == 2


def test_a_hypothesis_is_refused_validation_and_the_refusal_says_why():
    conn = _conn()
    inv_id, (_, hypothesis) = _analysis(conn)
    with pytest.raises(HTTPException) as exc:
        _feedback(inv_id, hypothesis, "validated")
    assert exc.value.status_code == 422 and "hypothesis" in exc.value.detail and "run" in exc.value.detail
    assert len(C.versions(C.get(hypothesis).key)) == 1


def test_disputed_takes_the_corrected_wording_for_a_finding_and_the_reason_for_a_hypothesis():
    conn = _conn()
    inv_id, (finding, hypothesis) = _analysis(conn)
    with pytest.raises(HTTPException) as exc:
        _feedback(inv_id, finding, "disputed", note="looks off")
    assert exc.value.status_code == 422 and "corrected wording" in exc.value.detail
    out = _feedback(inv_id, finding, "disputed", corrected="Returns rose 7% in the north", note="excludes test orders")
    assert out["owner_feedback"] == "disputed" and out["claim_text"] == "Returns rose 7% in the north"
    assert out["feedback_note"] == "excludes test orders"
    now = C.get(out["id"])
    assert now.tier == "declared" and now.author == "user:ana" and C.get(finding).statement.text.startswith("Returns rose 12%")
    with pytest.raises(HTTPException):
        _feedback(inv_id, hypothesis, "disputed")                    # a refutation says why
    out = _feedback(inv_id, hypothesis, "disputed", note="dispatch times were flat all month")
    assert out["owner_feedback"] == "disputed" and out["feedback_note"] == "dispatch times were flat all month"
    assert C.get(out["id"]).state == "refuted" and C.get(out["id"]).extra["marked_wrong_by"] == "user:ana"


def test_needs_context_is_a_quiet_restatement_naming_the_person():
    conn = _conn()
    inv_id, (finding, _) = _analysis(conn)
    out = _feedback(inv_id, finding, "needs_context", note="which returns window?")
    assert out["owner_feedback"] == "needs_context" and out["feedback_note"] == "which returns window?"
    now = C.get(out["id"])
    assert now.extra["review"] == "needs_context" and now.extra["reviewed_by"] == "user:ana"
    assert now.tier == "measured" and now.statement.text == C.get(finding).statement.text
    assert any(w.kind == "attestation" and w.ref == "user:ana" for w in now.warrants)
    restated = [e for e in Ledger.default().events(kind="claim.restated", conn_id=conn, limit=50)]
    assert restated == []                                           # a review states nothing new


def test_a_review_reaches_the_finding_by_its_own_id_and_never_another_runs():
    conn = _conn()
    inv_id, (finding, _) = _analysis(conn)
    own_id = C.get(finding).extra["evidence_claim_id"]
    assert _feedback(inv_id, own_id, "needs_context")["owner_feedback"] == "needs_context"
    other, _ = _analysis(conn)
    with pytest.raises(HTTPException) as exc:
        _feedback(other, finding, "validated")
    assert exc.value.status_code == 404


def test_the_review_queue_counts_from_the_record():
    conn = _conn()
    inv_id, (finding, hypothesis) = _analysis(conn)
    assert F.count_awaiting_review(conn) == 2
    _feedback(inv_id, finding, "validated")
    assert F.count_awaiting_review(conn) == 1
    _feedback(inv_id, hypothesis, "needs_context")
    assert F.count_awaiting_review(conn) == 0
    from pramanyx.monitors.alert_summary import build_alert_summary
    conn2 = _conn()
    _analysis(conn2)
    queue = [s for s in build_alert_summary(conn2).sections if s.kind == "review_queue"]
    assert queue and queue[0].items[0].startswith("2 claim(s)")


# ── the ledger's prefix read ───────────────────────────────────────────────────────────────

def test_the_prefix_read_returns_the_current_versions_under_the_prefix_exactly():
    led = Ledger.default()
    p = "probe:deep:" + uuid.uuid4().hex[:6] + ":inv1:"
    # a kind of its own, so nothing that lists the Record's claims ever reads these
    led.artifact_write("prefix_probe", p + "a", {"v": 1})
    led.artifact_write("prefix_probe", p + "a", {"v": 2})
    led.artifact_write("prefix_probe", p + "b", {"v": 1})
    led.artifact_write("prefix_probe_other", p + "c", {"v": 1})
    led.artifact_write("prefix_probe", p.replace(":inv1:", ":inv10:") + "x", {"v": 1})   # a longer id, not this prefix
    got = led.artifacts_by_key_prefix(p, kind="prefix_probe")
    assert [(a["natural_key"][-1], a["payload"]["v"]) for a in got] == [("a", 2), ("b", 1)]
    assert len(led.artifacts_by_key_prefix(p)) == 3 and led.artifacts_by_key_prefix("") == []


def test_the_prefix_read_is_plain_sql_that_translates_to_postgres():
    from pramanyx.db.backend import translate
    sql = translate("SELECT * FROM artifacts WHERE natural_key >= ? AND natural_key < ? "
                    "AND superseded_by IS NULL AND org_id=? AND kind=? ORDER BY natural_key LIMIT ?")
    assert ">= %s" in sql and "< %s" in sql and "json" not in sql.lower()


def test_the_analysts_report_receipt_books_the_findings_synthesis_handed_it():
    from pramanyx.agent import analyst
    from pramanyx.db import history
    conn = _conn()
    run = history.create_investigation("why?", conn)
    handed = [EvidenceClaim(investigation_id=run, claim_text="Men added 36,698", sql_source="SELECT 1").model_dump()]
    rid = analyst._write_report_receipt({"headline": "August rose on Men"}, inv_id=run, connection_id=conn,
                                        question="why?", canvas_id="", emit=None, findings=handed)
    assert rid
    [c] = F.of_investigation(conn, run)
    assert c.kind == "finding" and c.tier == "measured" and [w.ref for w in c.warrants] == [rid]
    assert c.key == finding_key(conn, run, handed[0]["id"])
