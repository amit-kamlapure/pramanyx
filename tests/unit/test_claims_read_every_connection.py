"""A view across every connection reads the claims in one pass (2026-12-15: the AI Factory's plan read them once per
connection — eight passes over the ledger, 12,934 claims parsed where 6,470 exist; 1.30 s → 0.74 s with one pass,
the plan's 209 items identical)."""
from __future__ import annotations

from types import SimpleNamespace

from pramanyx.record import claims as C

ARTS = [  # newest first, as the ledger answers
    {"conn_id": "c1", "id": "a1", "kind": "finding"},
    {"conn_id": "c2", "id": "a2", "kind": "definition"},
    {"conn_id": "c1", "id": "a3", "kind": "definition"},
    {"conn_id": None, "id": "a4", "kind": "finding"},
]


def _fake(monkeypatch):
    asked = []

    class Ledger:
        def artifacts_of_kind(self, kind, *, conn_id=None, limit=200, offset=0):
            asked.append(conn_id)
            rows = [a for a in ARTS if conn_id is None or a["conn_id"] == conn_id]
            return rows[offset:offset + limit]

    monkeypatch.setattr(C, "_ledger", lambda: Ledger())
    monkeypatch.setattr(C, "_from_artifact", lambda a: SimpleNamespace(
        id=a["id"], kind=a["kind"], about=SimpleNamespace(kind="connection", key=a["conn_id"] or ""), state="current"))
    return asked


def test_one_pass_answers_every_connection_as_its_own_read_did(monkeypatch):
    asked = _fake(monkeypatch)
    alone = {c: [x.id for x in C.list_claims(conn_id=c, limit=50)] for c in ("c1", "c2", "c3")}
    alone_findings = [x.id for x in C.list_claims(kind="finding", conn_id="c1", limit=50)]
    asked.clear()
    with C.one_reading():
        C.read_every_connection()
        together = {c: [x.id for x in C.list_claims(conn_id=c, limit=50)] for c in ("c1", "c2", "c3")}
        findings = [x.id for x in C.list_claims(kind="finding", conn_id="c1", limit=50)]
        every = [x.id for x in C.list_claims(limit=50)]
    assert together == alone == {"c1": ["a1", "a3"], "c2": ["a2"], "c3": []}
    assert findings == alone_findings == ["a1"]
    assert every == ["a1", "a2", "a3", "a4"]
    assert asked == [None]                                   # one pass of the ledger for all of it


def test_outside_a_reading_it_does_nothing(monkeypatch):
    asked = _fake(monkeypatch)
    C.read_every_connection()
    assert asked == []
