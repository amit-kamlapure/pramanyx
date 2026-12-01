"""An earlier answer is recalled only where it cannot show the person asking what their access policy hides
(2026-12-01: found while testing the answer's time limit — a reader whose policy hides pending orders was handed an
earlier answer's "pending=250" in the prompt's EARLIER ANSWERS section).

One row policy holds at every door; the recall of earlier answers is one. Each test saves an earlier answer as one
person and asks the same question as another, on the samples ontology with and without row policies declared.
"""
from __future__ import annotations

import uuid

import pytest

from tests.unit.test_object_actions import db, graph  # noqa: F401 — fixtures by name
from tests.unit.test_one_row_policy_at_every_door import as_reader  # noqa: F401 — fixtures by name
from tests.unit.test_ontology_security import secured  # noqa: F401 — fixtures by name

Q = "list the orders by status"


def _save(conn: str, figures: str) -> None:
    """An earlier answer, its rows the figures the person who asked was shown ("pending=250; shipped=800")."""
    from pramanyx.db.history import save_chat_turn
    rows = [[k, int(v)] for k, v in (f.split("=") for f in figures.split("; "))]
    save_chat_turn(Q, conn, f"Orders by status: {figures}", "SELECT status, COUNT(*) FROM orders GROUP BY 1",
                   session_id="s-" + uuid.uuid4().hex[:6], columns=["status", "n"], rows=rows)


def _recalled(conn: str) -> list[str]:
    from pramanyx.routers.investigations import resolve_prior_answers
    return [a["headline"] for a in resolve_prior_answers(Q, conn, "now-" + uuid.uuid4().hex[:6])]


@pytest.fixture
def conn() -> str:
    return "pa" + uuid.uuid4().hex[:8]


def test_a_readers_policy_keeps_another_persons_earlier_answer_out_of_their_prompt(secured, as_reader, conn,  # noqa: F811
                                                                                   monkeypatch):
    monkeypatch.setattr("pramanyx.routers.ontology.served_ontology_graph", lambda c, s=None: secured)
    as_reader("cleo")
    _save(conn, "pending=250; shipped=800")
    as_reader("ana")                                   # her policy admits shipped orders only
    assert _recalled(conn) == [], "another person's figures, counted as they may read, are not ana's to be shown"
    _save(conn, "shipped=800")
    assert _recalled(conn) == ["Orders by status: shipped=800"], "her own earlier answer is hers"
    from pramanyx.routers.investigations import build_prior_answers_section, resolve_prior_answers
    assert "pending" not in build_prior_answers_section(resolve_prior_answers(Q, conn, "x"))


def test_where_nothing_narrows_the_reader_an_earlier_answer_is_recalled_as_before(graph, as_reader, conn,  # noqa: F811
                                                                                  monkeypatch):
    monkeypatch.setattr("pramanyx.routers.ontology.served_ontology_graph", lambda c, s=None: graph)
    as_reader("cleo")
    _save(conn, "pending=250; shipped=800")
    as_reader("ana")
    assert _recalled(conn) == ["Orders by status: pending=250; shipped=800"]


def test_a_policy_that_cannot_be_read_keeps_only_the_askers_own(graph, as_reader, conn, monkeypatch):  # noqa: F811
    def unread(c, s=None):
        raise RuntimeError("the ontology store is down")
    monkeypatch.setattr("pramanyx.routers.ontology.served_ontology_graph", unread)
    as_reader("cleo")
    _save(conn, "pending=250")
    as_reader("ana")
    assert _recalled(conn) == []
