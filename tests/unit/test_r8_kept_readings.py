"""R8 (the 2026-12-08 audit's performance workstream): reads that were slow because they did the same costly work on
every call now keep what they read — each with what makes it out of date, and each saying so where a person sees it.

- Discover's every-kind reading (`discover.service.gather`) is kept for one person for a moment, never across a write
  this API served (`kernel.write_generation`), and a page served from it says when it was read.
- A connection's schemas (`routers._shared.schemas_of_connection`) and their tables (`routers.datasets._schemas_of`)
  are asked of the warehouse at most once in five minutes, again at once for new credentials or a schema change.
- A pack file is parsed once per content (`packs.loader._parse`); the packs' listing reads the Record once, not once
  per pack (`packs.record.listing`).
"""
from __future__ import annotations

import pytest

from pramanyx.discover import items as I
from pramanyx.discover import service as S
from pramanyx.discover.items import Found, Item, Scope
from pramanyx.kernel import write_generation


# ── Discover's reading ───────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def _counted_readers(monkeypatch):
    calls: list[str] = []

    def reader(kind):
        def read(scope):
            calls.append(kind)
            return Found(items=[Item(kind, f"c1:{kind}", f"a {kind}", connection_id="c1")])
        return read

    for kind in I.KINDS:
        monkeypatch.setitem(I.READERS, kind, reader(kind))
    return calls


def _scope(person="user:ana"):
    return Scope(None, person, {"c1": "theLook"})


def test_recent_work_reuses_only_unchanged_visible_kinds(_counted_readers, monkeypatch):
    monkeypatch.setattr(S, "put_use", lambda items: [])

    def recent(scope):
        return S.list_items(scope, kind="dashboard", sort="recent", limit=4)["total"]

    assert recent(_scope()) == 1
    write_generation.bump(visit_only=True)
    assert recent(_scope()) == 1
    assert _counted_readers == ["dashboard"]
    hidden = _scope()
    hidden.tools = frozenset({"canvases"})
    assert recent(hidden) == 0
    assert recent(_scope("user:bo")) == 1
    assert recent(Scope(None, "user:ana", {"c1": "theLook"}, workspace_id="other")) == 1
    write_generation.bump()
    assert recent(_scope()) == 1
    assert _counted_readers == ["dashboard"] * 4
    S.list_items(_scope(), kind="dashboard", sort="name")
    assert _counted_readers == ["dashboard"] * 5


def test_browse_areas_are_private_and_refresh_after_a_write(_counted_readers, monkeypatch):
    from pramanyx.discover import usage

    calls = []

    def areas(scope):
        calls.append(scope.person)
        return {I.OTHER: {"id": I.OTHER, "name": "Other", "question": ""}}

    monkeypatch.setattr(S, "areas_in_view", areas)
    monkeypatch.setattr(S, "put_use", lambda items: [])
    monkeypatch.setattr(usage, "recently_opened", lambda *args, **kwargs: [])
    S.home(_scope())
    write_generation.bump(visit_only=True)
    S.home(_scope())
    S.home(_scope("user:bo"))
    write_generation.bump()
    S.home(_scope())
    assert calls == ["user:ana", "user:bo", "user:ana"]


def test_catalog_worker_keeps_the_workspace_and_only_ignores_visits(monkeypatch):
    import asyncio
    from pramanyx.routers import datasets as router
    from pramanyx.workspace.context import current_workspace_id, workspace_scope

    calls = []

    def read(conn_id):
        calls.append((current_workspace_id(), conn_id))
        return {"workspace": current_workspace_id()}

    monkeypatch.setattr(router, "datasets", read)
    with workspace_scope("sales"):
        assert asyncio.run(router.get_datasets("retail"))["workspace"] == "sales"
        write_generation.bump(visit_only=True)
        assert asyncio.run(router.get_datasets("retail"))["workspace"] == "sales"
    with workspace_scope("finance"):
        assert asyncio.run(router.get_datasets("retail"))["workspace"] == "finance"
        write_generation.bump()
        assert asyncio.run(router.get_datasets("retail"))["workspace"] == "finance"
    assert calls == [("sales", "retail"), ("finance", "retail"), ("finance", "retail")]


def test_a_second_page_a_moment_later_is_served_from_the_reading_and_says_when_it_was_read(_counted_readers, monkeypatch):
    clock = [1000.0]
    import time as _time
    monkeypatch.setattr(_time, "monotonic", lambda: clock[0])
    S.gather(_scope())
    assert len(_counted_readers) == len(I.KINDS)
    clock[0] += 5
    again = S.gather(_scope())
    assert len(_counted_readers) == len(I.KINDS)              # nothing read again
    said = again[I.KINDS[0]].all_said()
    assert any(s.startswith("Read at ") and "5 s ago" in s for s in said), said


def test_a_write_served_in_between_reads_it_afresh(_counted_readers):
    S.gather(_scope())
    write_generation.bump()
    S.gather(_scope())
    assert len(_counted_readers) == 2 * len(I.KINDS)


def test_a_reading_older_than_its_life_is_read_again(_counted_readers, monkeypatch):
    clock = [1000.0]
    import time as _time
    monkeypatch.setattr(_time, "monotonic", lambda: clock[0])
    S.gather(_scope())
    clock[0] += S.GATHER_KEPT_S + 1
    S.gather(_scope())
    assert len(_counted_readers) == 2 * len(I.KINDS)


def test_another_person_never_gets_this_persons_reading(_counted_readers):
    S.gather(_scope("user:ana"))
    S.gather(_scope("user:bo"))
    assert len(_counted_readers) == 2 * len(I.KINDS)


def test_a_caller_changing_what_it_got_does_not_change_the_next_page(_counted_readers):
    first = S.gather(_scope())
    first[I.KINDS[0]].items.clear()
    assert S.gather(_scope())[I.KINDS[0]].items


def test_every_request_that_can_change_something_moves_the_count_and_a_read_does_not():
    from fastapi.testclient import TestClient

    from pramanyx.api import app
    client = TestClient(app)
    before = write_generation.current()
    client.get("/health")
    assert write_generation.current() == before
    client.post("/no-such-door-r8", json={})                   # refused or not, it was a write's request
    assert write_generation.current() == before + 1


# ── a connection's schemas and tables ────────────────────────────────────────────────────────────────────────────

def test_a_connections_schemas_are_asked_of_the_warehouse_once_in_their_life(monkeypatch):
    from pramanyx.routers import _shared as sh
    asked: list[str] = []
    key = ["k1"]
    monkeypatch.setattr(sh, "schemas_key", lambda conn: (conn, key[0]))
    monkeypatch.setattr(sh, "_read_schemas_of_connection", lambda conn: asked.append(conn) or ["a", "b"])
    assert sh.schemas_of_connection("c1") == ["a", "b"]
    assert sh.schemas_of_connection("c1") == ["a", "b"]
    assert asked == ["c1"]
    sh.schemas_of_connection("c1", fresh=True)                 # a person's start asks now
    assert asked == ["c1", "c1"]
    key[0] = "k2"                                              # new credentials or scope: another key
    sh.schemas_of_connection("c1")
    assert asked == ["c1", "c1", "c1"]
    sh.invalidate_schema_cache("c1")                           # a file added, a manual refresh
    sh.schemas_of_connection("c1")
    assert len(asked) == 4


def test_a_failed_or_empty_answer_is_never_kept(monkeypatch):
    from pramanyx.routers import _shared as sh
    asked: list[str] = []
    monkeypatch.setattr(sh, "schemas_key", lambda conn: (conn, "k"))
    monkeypatch.setattr(sh, "_read_schemas_of_connection", lambda conn: asked.append(conn) or [])
    sh.schemas_of_connection("c1")
    sh.schemas_of_connection("c1")
    assert len(asked) == 2


def test_the_datasets_door_lists_the_warehouse_once_in_the_same_life(monkeypatch):
    from pramanyx.db import registry
    from pramanyx.routers import _shared as sh
    from pramanyx.routers import catalog, datasets
    listed: list[str] = []
    monkeypatch.setattr(sh, "schemas_key", lambda conn: (conn, "k"))
    monkeypatch.setattr(registry, "get_conn_type", lambda conn: "bigquery")
    monkeypatch.setattr(catalog, "quick_schemas",
                        lambda conn, kind: listed.append(conn) or [{"name": "thelook", "tables": [{"name": "orders"}]}])
    first = datasets._schemas_of("c1")
    first[0]["tables"].clear()                                  # the caller's own copy
    assert datasets._schemas_of("c1") == [{"name": "thelook", "tables": [{"name": "orders"}]}]
    assert listed == ["c1"]
    sh.invalidate_schema_cache("c1")
    datasets._schemas_of("c1")
    assert listed == ["c1", "c1"]


# ── packs ───────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_pack_file_is_parsed_once_per_content(tmp_path, monkeypatch):
    from pramanyx.packs import loader
    parsed: list[str] = []
    real = loader.yaml.load
    # `yaml.load` is the process's own: count only THIS file's parses. A thread another test left running parsed a
    # column config while this one ran, and the bare count read 4 (the full suite, 2026-12-10).
    mine = {"name: one\nn: 1\n", "name: two\nn: 1\n"}
    monkeypatch.setattr(loader.yaml, "load",
                        lambda text, Loader: (text in mine and parsed.append(text)) or real(text, Loader=Loader))
    f = tmp_path / "m.yaml"
    f.write_text("name: one\nn: 1\n")
    a = loader._read_yaml(f)
    a["name"] = "changed by a caller"
    assert loader._read_yaml(f) == {"name": "one", "n": 1}       # parsed once, and the caller's change did not stick
    assert len(parsed) == 1
    f.write_text("name: two\nn: 1\n")                           # same size, rewritten at once: still read afresh
    assert loader._read_yaml(f)["name"] == "two"
    assert len(parsed) == 2


def test_the_packs_listing_reads_the_record_once_not_once_per_pack(monkeypatch):
    from pramanyx.packs import record
    from pramanyx.packs.roots import all_pack_ids
    from pramanyx.record import claims as C
    reads: list[int] = []
    real = C.list_claims
    monkeypatch.setattr(C, "list_claims", lambda **kw: reads.append(1) or real(**kw))
    rows = record.listing()
    assert len(rows) == len(all_pack_ids()) > 1
    assert len(reads) == 1


# ── claims, read once per view ──────────────────────────────────────────────────────────────────────────────────

def test_a_view_that_lists_claims_several_ways_reads_them_once_and_gets_the_same_answers(monkeypatch):
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.record import claims as C

    for i in range(6):
        C.book(C.Claim(kind="observation" if i % 2 else "finding", tier="measured", author="analyst", author_kind="agent",
                       statement=C.Statement(text=f"r8 claim {i}", metric="revenue", value=float(i), unit="EUR"),
                       about=C.About(kind="connection", key="c-r8"), status="Provisional", as_of="2026-09-12",
                       warrants=[C.Warrant(kind="run", ref=f"rcpt-{i}", detail="SELECT 1")]),
               key=C.claim_key("r8", str(i)))
    asks = [dict(kind="observation"), dict(kind="finding", limit=2), dict(about_key="c-r8"), dict(about_key="c-r8", limit=1)]
    outside = [[c.id for c in C.list_claims(**a)] for a in asks]

    led = Ledger.default()
    scans: list[int] = []
    real = led.artifacts_of_kind
    monkeypatch.setattr(led, "artifacts_of_kind", lambda *a, **kw: scans.append(1) or real(*a, **kw))
    with C.one_reading():
        inside = [[c.id for c in C.list_claims(**a)] for a in asks]
    assert inside == outside
    assert len(scans) == 1


# ── a connection's review queue, kept between visits ────────────────────────────────────────────────────────────

def test_the_review_queue_is_kept_between_visits_and_read_afresh_after_a_write(monkeypatch):
    """The Now page reads every connection's review queue on each visit; theLook's took four seconds. Asked the way the
    page asks (`GET /knowledge/{connection}/review`, no body), the second visit is the kept reading — and says so."""
    from fastapi.testclient import TestClient

    from pramanyx.api import app
    from pramanyx.knowledge import review as R
    made: list[str] = []
    monkeypatch.setattr(R, "review", lambda conn, area="", limit=200: made.append(conn) or {
        "connection_id": conn, "items": [], "total": 0, "by_kind": {"gap": 0, "candidate": 0, "conflict": 0},
        "unplaced": 0, "sources": {}, "unread": [], "areas": []})
    import time as _time
    clock = [5000.0]
    monkeypatch.setattr(_time, "monotonic", lambda: clock[0])
    client = TestClient(app)
    first = client.get("/knowledge/c-r8/review").json()
    assert first["kept_said"] is None
    clock[0] += 3
    second = client.get("/knowledge/c-r8/review").json()
    assert made == ["c-r8"] and second["kept_said"].startswith("Read at ") and "3 s ago" in second["kept_said"]
    client.post("/no-such-door-r8", json={})                   # a person changed something
    client.get("/knowledge/c-r8/review")
    assert made == ["c-r8", "c-r8"]
