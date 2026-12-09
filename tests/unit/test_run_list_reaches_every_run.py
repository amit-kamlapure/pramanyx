"""R7b (2026-12-09): the run list reaches every run, its counts are true totals, and a scheduled run says so.

Measured on the audit's install: Agent runs read the newest 50 of 1,930 runs and searched only those ("No run matches."
for a real run of 1 December), "Didn't finish 0" sat over 84 runs that had not, Agent Ops "Deep runs" showed 2 of 580,
the Inbox read the newest 20 runs of any kind and kept the deep ones — none that day — while hundreds recommended
something, and Home never found the daily run because the list strips the schedule's context its test read.

The routes are driven with the query the app sends (`web/lib/api.ts` runListParams, getInvestigationCounts,
getRecommendingRuns).
"""
from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from pramanyx.automations.temporal import OBSERVATION_HEADER, is_scheduled_question
from pramanyx.db import history
from pramanyx.routers import investigations as inv

SCHEDULED_Q = f"{OBSERVATION_HEADER}\nThis is a scheduled daily run at 2026-12-08T09:00Z.\n\nWhat changed in theLook in the last day?"


@pytest.fixture
def runs(tmp_path, monkeypatch):
    """A history store of its own: 120 deep runs (every 40th failed, every 3rd recommending something), one old run
    of 1 December, 30 conversations, and two scheduled daily runs."""
    monkeypatch.setattr(history, "_DB_PATH", str(tmp_path / "history.db"))
    c = history._conn()
    history.ensure_once(c, history._ensure_schema)
    rows = []
    for i in range(120):
        report = {"headline": f"Finding {i}"}
        if i % 3 == 0:
            report["recommendations"] = [{"action": f"Do thing {i}", "expected_impact": "", "owner": "Ops"}]
        rows.append((f"d{i:03d}", f"Deep question {i}?", "c1", f"2026-11-{1 + i % 28:02d}T{i % 24:02d}:00:00+00:00",
                     "failed" if i % 40 == 39 else "complete", f"Finding {i}", json.dumps(report), "investigation", None))
    rows.append(("3e57c522", "Why did revenue change last month compared with the month before?", "c1",
                 "2026-10-01T16:18:17+00:00", "complete", "Revenue fell 4%",
                 json.dumps({"headline": "Revenue fell 4%", "recommended_actions": ["Check the promo calendar."]}),
                 "investigation", None))
    for i in range(30):
        rows.append((f"t{i:03d}", f"Chat question {i}?", "c2", f"2026-12-0{1 + i % 8}T10:{i:02d}:00+00:00", "complete",
                     f"Answer {i}", "{}", "chat", f"sess-{i}"))
    rows.append(("sch1", SCHEDULED_Q, "c1", "2026-12-08T09:01:00+00:00", "complete", "Revenue fell 12%", "{}",
                 "investigation", None))
    rows.append(("sch2", SCHEDULED_Q.replace("12-08", "12-07"), "c1", "2026-12-07T09:01:00+00:00", "complete",
                 "Revenue rose 3%", "{}", "investigation", None))
    c.executemany("INSERT INTO investigations (id, question, connection_id, started_at, status, headline, report_json, "
                  "kind, session_id) VALUES (?,?,?,?,?,?,?,?,?)", rows)
    c.commit()
    c.close()
    monkeypatch.setattr("pramanyx.metastore.accessible_catalog_ids", lambda ws: None if not ws else {"c1"})
    monkeypatch.setattr("pramanyx.playbook.outcomes.load_all_outcomes", lambda path=None: [])
    app = FastAPI()
    app.include_router(inv.router)
    return TestClient(app)


def test_the_list_pages_over_every_run_without_repeats_or_gaps(runs):
    seen = []
    for offset in range(0, 200, 50):
        page = runs.get("/investigations", params={"limit": 50, "offset": offset}).json()
        seen += [r["id"] for r in page]
    assert len(seen) == len(set(seen)) == 153                # 122 deep + 30 conversations + 1 old run
    assert "3e57c522" in seen


def test_a_search_reaches_a_run_older_than_any_page(runs):
    newest = [r["id"] for r in runs.get("/investigations", params={"limit": 50}).json()]
    assert "3e57c522" not in newest
    found = runs.get("/investigations", params={"limit": 50, "q": "revenue change last month compared"}).json()
    assert [r["id"] for r in found] == ["3e57c522"]
    assert runs.get("/investigations", params={"limit": 50, "q": "3e57c5"}).json()[0]["id"] == "3e57c522"   # by id
    # a conversation matches when any of its turns does; a LIKE wildcard in the words is taken literally
    assert [r["id"] for r in runs.get("/investigations", params={"limit": 50, "q": "Answer 7"}).json()] == ["sess-7"]
    assert [r["id"] for r in runs.get("/investigations", params={"limit": 50, "q": "12%"}).json()] == ["sch1"]
    assert runs.get("/investigations", params={"limit": 50, "q": "_"}).json() == []


def test_the_kind_and_unfinished_filters_run_in_the_store(runs):
    deep = runs.get("/investigations", params={"limit": 1000, "kind": "investigation"}).json()
    assert len(deep) == 123 and all(r["kind"] == "investigation" for r in deep)
    chats = runs.get("/investigations", params={"limit": 1000, "kind": "chat"}).json()
    assert len(chats) == 30 and all(r["kind"] == "chat" for r in chats)
    failed = runs.get("/investigations", params={"limit": 1000, "status": "unfinished"}).json()
    assert sorted(r["id"] for r in failed) == ["d039", "d079", "d119"]
    assert runs.get("/investigations", params={"kind": "nonsense"}).status_code == 422


def test_the_counts_are_every_runs_totals(runs):
    c = runs.get("/investigations/counts").json()
    assert c == {"runs": 153, "deep": 123, "chat": 30, "questions": 152, "unfinished": 3, "running": 0, "paused": 0,
                 "since": "2026-10-01T16:18:17+00:00"}
    assert runs.get("/investigations/counts", params={"q": "revenue change last month"}).json()["runs"] == 1
    # a workspace holding only c1 counts only c1's runs
    assert runs.get("/investigations/counts", params={"workspace_id": "w1"}).json()["chat"] == 0


def test_a_scheduled_run_says_so_though_its_question_comes_back_as_asked(runs):
    page = runs.get("/investigations", params={"limit": 3, "kind": "investigation"}).json()
    sch = next(r for r in page if r["id"] == "sch1")
    assert sch["question"] == "What changed in theLook in the last day?"            # the context stripped, as before
    assert sch["scheduled"] is True
    assert {r["id"]: r["scheduled"] for r in page} == {"sch1": True, "sch2": True, "d111": False}
    assert is_scheduled_question(SCHEDULED_Q) and not is_scheduled_question("What changed in theLook in the last day?")


def test_the_inbox_reads_every_deep_analysis_that_recommends_something(runs):
    got = runs.get("/investigations/recommendations", params={"limit": 100}).json()
    assert got["with_recommendations"] == 39 + 1                   # every 3rd of 120 that completed, and the old run
    assert got["deep_analyses"] == 120                             # 117 completed + the old run + 2 scheduled
    assert len(got["runs"]) == 40 and got["runs"][-1]["id"] == "3e57c522"
    assert got["runs"][-1]["recommended_actions"] == ["Check the promo calendar."]
    assert all(r["kind"] == "investigation" and r["status"] == "complete" for r in got["runs"])
    capped = runs.get("/investigations/recommendations", params={"limit": 10}).json()
    assert len(capped["runs"]) == 10 and capped["with_recommendations"] == 40
