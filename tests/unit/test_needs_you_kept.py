"""The Needs-you view is kept for a short while and read afresh on any change (2026-12-15).

The rail asks for the count on every page; building it read every queue — 0.55 s a page warm, 3.8 s cold — and every
other read on the page waited behind it in the one process. Kept for `KEPT_S` per person, connections and the newest
event, and never across a write the API served.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from pramanyx.routers import needs_you as R


@pytest.fixture
def built(monkeypatch):
    calls = []
    head = {"seq": 7}
    monkeypatch.setattr(R, "_newest_event", lambda: head["seq"])
    monkeypatch.setattr("pramanyx.record.needs_you.needs_you",
                        lambda scope: calls.append(scope.person) or {"badge": len(calls), "waiting": 0, "lanes": []})
    R.forget_kept()
    return calls, head


def _scope(person="ana", conns=("c1",)):
    return SimpleNamespace(person=person, workspace_id="default", connections={c: c for c in conns}, curator=False)


def test_a_second_page_within_the_while_reads_what_was_kept(built):
    calls, _ = built
    assert R._needs_you(_scope())["badge"] == 1
    assert R._needs_you(_scope())["badge"] == 1
    assert calls == ["ana"]


def test_a_new_event_or_a_write_reads_it_afresh(built):
    from pramanyx.kernel import write_generation
    calls, head = built
    R._needs_you(_scope())
    head["seq"] = 8                                   # an alert, a run, a proposal: the journal moved
    R._needs_you(_scope())
    write_generation.bump()                           # a person marked something read
    R._needs_you(_scope())
    assert len(calls) == 3


def test_one_persons_view_is_never_anothers(built):
    calls, _ = built
    R._needs_you(_scope("ana"))
    R._needs_you(_scope("ben"))
    R._needs_you(_scope("ana", ("c1", "c2")))
    assert calls == ["ana", "ben", "ana"]


def test_an_unreadable_journal_keeps_nothing(built, monkeypatch):
    calls, _ = built
    monkeypatch.setattr(R, "_newest_event", lambda: -1)
    R._needs_you(_scope()); R._needs_you(_scope())
    assert len(calls) == 2


def test_cached_maintenance_keeps_history_for_readers_without_granting_chat():
    from pramanyx.routers.needs_you import _visible_maintenance
    rows = [{"page": "recents", "read": False}, {"page": "graph", "read": True}]
    data = {"lanes": [{"id": "look_after", "rows": rows, "unread": 1, "count": 2}],
            "badge": 1, "waiting": 2}
    visible = _visible_maintenance(data, {"conversations"})
    assert visible["lanes"][0]["rows"] == [rows[0]]
    assert visible["waiting"] == visible["badge"] == 1
    assert _visible_maintenance(data, {"ontology"})["badge"] == 0
    assert len(data["lanes"][0]["rows"]) == 2
