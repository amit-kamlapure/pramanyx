"""Evidence peer layer — scope-recent claims query (backlog #8), served from the Record since 2026-11-30.

A deep analysis's findings are claims in the Record under one key prefix per analysis
(`record/writers.finding_key`); the scope-level layer resolves a connection/canvas to its investigation
IDs (history) and reads each one's findings (`record/deep_findings.recent`): newest first, limited.
"""
import uuid

from pramanyx.evidence.models import EvidenceClaim
from pramanyx.record import claims as C
from pramanyx.record import deep_findings as F
from pramanyx.record.writers import book_deep_findings, finding_key


def _conn():
    return "conn-" + uuid.uuid4().hex[:6]


def _book(conn, inv, *rows):
    """Book findings for one analysis as its receipt would: ``rows`` are (text, created_at)."""
    return book_deep_findings(investigation_id=inv, connection_id=conn, receipt_id="rcpt-" + inv,
                              findings=[EvidenceClaim(investigation_id=inv, claim_text=t, created_at=at,
                                                      sql_source="SELECT 1") for t, at in rows])


def test_recent_claims_scoped_to_investigation_ids():
    conn = _conn()
    _book(conn, "invA", ("claim a1", "2026-06-01T00:00:00Z"), ("claim a2", "2026-06-03T00:00:00Z"))
    _book(conn, "invB", ("claim b1", "2026-06-02T00:00:00Z"))
    _book(conn, "invC", ("claim c1", "2026-06-09T00:00:00Z"))           # out of scope

    texts = [c.statement.text for c in F.recent(conn, ["invA", "invB"], limit=50)]
    assert "claim c1" not in texts                       # invC excluded
    # newest-first across the in-scope investigations
    assert texts == ["claim a2", "claim b1", "claim a1"]
    # another connection's analysis of the same id is not this one's
    assert F.recent(_conn(), ["invA"], limit=50) == []


def test_recent_claims_respects_limit():
    conn = _conn()
    _book(conn, "invA", *[(f"c{i}", f"2026-06-0{i+1}T00:00:00Z") for i in range(5)])
    out = F.recent(conn, ["invA"], limit=2)
    assert [c.statement.text for c in out] == ["c4", "c3"]   # the 2 newest


def test_recent_claims_empty_scope_returns_empty():
    conn = _conn()
    _book(conn, "invA", ("a", "2026-06-01T00:00:00Z"))
    assert F.recent(conn, [], limit=50) == []


def test_sparse_history_only_reads_matching_investigations_and_stops_at_limit(monkeypatch):
    conn = _conn()
    _book(conn, "invA", ("a", "2026-06-01T00:00:00Z"))
    _book(conn, "invAB", ("outside", "2026-06-02T00:00:00Z"))
    _book(conn, "invB", ("b", "2026-05-01T00:00:00Z"))
    calls = []
    read = F.of_investigation

    def counted(cid, inv):
        calls.append(inv)
        return read(cid, inv)

    monkeypatch.setattr(F, "of_investigation", counted)
    ids = ["inv", *[f"empty_{i}" for i in range(140)], "invA", "invB"]
    assert [c.statement.text for c in F.recent(conn, ids, limit=1)] == ["a"]
    assert calls == ["invA"]
    assert [c.statement.text for c in F.recent(conn, ids)] == ["a", "b"]
    assert calls == ["invA", "invA", "invB"]


def test_recent_claims_unknown_ids_returns_empty():
    conn = _conn()
    _book(conn, "invA", ("a", "2026-06-01T00:00:00Z"))
    assert F.recent(conn, ["ghost"], limit=50) == []
    # a prefix of another analysis's id is not that analysis
    assert F.recent(conn, ["inv"], limit=50) == []


def test_an_analysis_reads_back_in_the_order_found_in_the_shape_the_web_reads():
    conn, inv = _conn(), "inv-" + uuid.uuid4().hex[:6]
    _book(conn, inv, ("first", "2026-06-01T00:00:00Z"), ("second", "2026-06-01T00:00:00Z"))
    got = [F.as_evidence(c) for c in F.of_investigation(conn, inv)]
    assert [g["claim_text"] for g in got] == ["first", "second"]
    one = got[0]
    assert set(one) >= {"id", "investigation_id", "hypothesis_id", "claim_text", "sql_source", "metric_used",
                        "data_freshness", "confidence", "created_at", "owner_feedback", "feedback_note",
                        "downstream_recommendations", "outcome_status"}
    assert one["investigation_id"] == inv and one["sql_source"] == "SELECT 1" and one["confidence"] is None
    assert one["owner_feedback"] is None and one["created_at"] == "2026-06-01T00:00:00Z"
    assert one["claim_kind"] == "finding" and one["tier"] == "measured"
    assert C.get(one["id"]).key.startswith(F.key_prefix(conn, inv))


# ── an investigation's own notes are not claims (2026-10-14: 134 of theLook's last 500) ──────────

def test_the_spec_and_a_skipped_phase_are_not_claims():
    from pramanyx.evidence.linker import extract_claims_from_ada_phases
    phases = [
        {"phase_id": "intake", "findings": [
            {"finding_id": "intake_spec", "title": "Investigation Specification", "sql": "",
             "interpretation": "Investigating Revenue in last month.", "error": None}]},
        {"phase_id": "decomposition", "findings": [
            {"finding_id": "decomposition_skip", "title": "Skipped", "sql": "",
             "interpretation": "structured output empty: the model returned no content.", "error": None},
            {"finding_id": "d1", "title": "Revenue by country", "sql": "SELECT 1",
             "interpretation": "China leads. The rest follow.", "error": None}]},
    ]
    claims = extract_claims_from_ada_phases(investigation_id="inv1", phases=phases)
    assert [c.claim_text for c in claims] == ["Revenue by country: China leads."]


def test_a_claim_is_cut_where_its_sentence_ends_never_inside_a_figure():
    """theLook, 2026-11-10: 69 of the latest 80 claims ended mid-number — `split(".")` cut "z = 0.33" at "0."."""
    from pramanyx.evidence.linker import extract_claims_from_ada_phases
    phases = [{"phase_id": "baseline", "findings": [
        {"finding_id": "b1", "title": "Z-Score of Observation Day vs. 12-Day Trailing Baseline", "sql": "SELECT 1",
         "interpretation": "The 2026-11-02 revenue of $18,002 is only 0.33 standard deviations above the mean. "
                           "It sits within the normal range.", "error": None},
        {"finding_id": "b2", "title": "Comparison", "sql": "SELECT 1",
         "interpretation": "Revenue rose 4.9% vs. the prior day, e.g. 841 more", "error": None}]}]
    claims = extract_claims_from_ada_phases(investigation_id="inv1", phases=phases)
    assert [c.claim_text for c in claims] == [
        "Z-Score of Observation Day vs. 12-Day Trailing Baseline: The 2026-11-02 revenue of $18,002 is only 0.33 "
        "standard deviations above the mean.",
        "Comparison: Revenue rose 4.9% vs. the prior day, e.g. 841 more.",
    ]


def test_a_booked_spec_or_skip_is_not_read_as_a_claim():
    """Before 2026-10-14 the Record booked an analysis's own notes as open hypotheses; they stay there, unread."""
    conn = _conn()
    _book(conn, "invA", ("Revenue by country: China leads.", "2026-06-01T00:00:00Z"))
    for i, text in enumerate(("Investigation Specification: Investigating Revenue.", "Skipped: structured output empty.")):
        C.book(C.Claim(kind="hypothesis", tier="said", state="open", statement=C.Statement(text=text),
                       about=C.About(kind="connection", key=conn), extra={"investigation_id": "invA"}),
               key=finding_key(conn, "invA", f"note{i}"), conn_id=conn)
    assert [c.statement.text for c in F.recent(conn, ["invA"])] == ["Revenue by country: China leads."]
    assert [c.statement.text for c in F.of_investigation(conn, "invA")] == ["Revenue by country: China leads."]
