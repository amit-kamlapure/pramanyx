"""Delete-investigation cascade (user feature + audit follow-up).

Deleting an investigation takes its history row and (best-effort) its RAG vector entry — not just the
history row, which previously left the investigation steering future analysis via prior-analyses
search. Its findings are claims in the Record (2026-11-30: the evidence store folded in), which
supersedes and never deletes: they stay, and go with their connection.

Hermetic: history redirected to tmp; the Record is the suite's own ledger, each test on connections of
its own; the vector index is absent, so the qdrant step is a guarded no-op (delete_by_filter returns 0)."""
from __future__ import annotations

import uuid

import pytest


@pytest.fixture
def history(tmp_path, monkeypatch):
    from pramanyx.db import history
    monkeypatch.setattr(history, "_DB_PATH", str(tmp_path / "history.db"))
    return history


def _conn() -> str:
    return "conn-" + uuid.uuid4().hex[:6]


def _finding(conn: str, inv_id: str) -> None:
    from pramanyx.evidence.models import EvidenceClaim
    from pramanyx.record.writers import book_deep_findings
    assert book_deep_findings(investigation_id=inv_id, connection_id=conn, receipt_id="rcpt-" + inv_id[:8],
                              findings=[EvidenceClaim(investigation_id=inv_id, claim_text="x declined 12%",
                                                      sql_source="SELECT 1")])


def _findings(conn: str, inv_id: str) -> list:
    from pramanyx.record.deep_findings import of_investigation
    return of_investigation(conn, inv_id)


def test_delete_one_takes_its_row_and_leaves_its_findings_in_the_record(history):
    from pramanyx.db.purge import purge_investigation_artifacts

    conn = _conn()
    keep = history.create_investigation("keep me", conn)
    drop = history.create_investigation("drop me", conn)
    _finding(conn, drop)
    _finding(conn, keep)

    counts = purge_investigation_artifacts(drop)

    assert counts["investigations"] == 1
    assert "evidence_claims" not in counts                 # no store of its own to purge any more
    assert history.get_investigation(drop) is None
    assert history.get_investigation(keep) is not None
    # the Record supersedes, never deletes: what the deleted run found stands, as does the other's
    assert [c.statement.text for c in _findings(conn, drop)] == ["x declined 12%"]
    assert len(_findings(conn, keep)) == 1


def test_delete_missing_is_a_noop(history):
    from pramanyx.db.purge import purge_investigation_artifacts
    assert purge_investigation_artifacts("nope").get("investigations") == 0


def test_bulk_clear_all(history):
    from pramanyx.db.purge import purge_investigations_bulk

    a = history.create_investigation("q1", _conn())
    b = history.create_investigation("q2", _conn())

    counts = purge_investigations_bulk(None)

    assert counts["investigations"] == 2
    assert "evidence_claims" not in counts
    assert {a, b}.isdisjoint(history.all_investigation_ids())
    assert history.all_investigation_ids() == []


def test_bulk_clear_scoped_to_connections(history):
    from pramanyx.db.purge import purge_investigations_bulk

    c1, c2 = _conn(), _conn()
    a = history.create_investigation("q1", c1)
    b = history.create_investigation("q2", c2)
    _finding(c1, a)

    counts = purge_investigations_bulk([c1])

    assert counts["investigations"] == 1
    assert history.get_investigation(a) is None
    assert history.get_investigation(b) is not None
    assert len(_findings(c1, a)) == 1                       # kept in the Record


def test_bulk_clear_empty_is_noop(history):
    from pramanyx.db.purge import purge_investigations_bulk
    assert purge_investigations_bulk(None) == {}
