"""Test the actual Record scenario math, journal, mission and stale request guards."""
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from pramanyx.org.context import current_org_id
from pramanyx.record import mission as M
from pramanyx.record import mission_review as R
from pramanyx.record import trials as T


def test_interval_and_conditional_scenario_exclude_partial_days():
    plan = dict(days=1, change=-30, share=50)
    rows = [(str(i), f"2025-04-{i:02d}") for i in range(1, 9) for _ in range(i)]
    result = T.forecast(plan, rows + [("missing", "NULL")])
    assert [w["count"] for w in result["windows"]] == [2, 3, 4, 5, 6, 7]
    assert result["start"] == "2025-04-08" and result["missing"] == 1
    assert result["backtest"]["cases"] == 4 and result["coverage"] == 0.8
    base = result["baseline"]
    assert base["low"] < base["value"] == 4.5 < base["high"]
    for field, value in base.items():
        assert result["simulated"][field] == pytest.approx(value * .85)
    for bad in [[], rows[1:], [r for r in rows if r[0] != "4"], rows + [("other", "bad")]]:
        with pytest.raises(HTTPException):
            T.forecast(plan, bad)


@pytest.fixture
def book(monkeypatch):
    m = M.write_mission(M.Mission(name="Evaluate " + uuid4().hex, owner="user:ana",
                        objective=M.Objective(metric="completions", spec={"metric_sql": "1"}),
                        scope=M.Scope(connections=["retail"])), by="user:ana")
    rows = [(f"{g}{i}", f"2026-03-{2 + (g == 'B'):02d}", "2026-03-01", g)
            for g in ("A", "B") for i in range(12)]
    monkeypatch.setattr(T.incremental, "pipeline_scope", lambda *a, **kw: "retail-scope")
    monkeypatch.setattr(T.incremental, "source_visible", lambda *_: True)
    monkeypatch.setattr(T, "_read", lambda *_: rows)

    def open_book(workspace="shop", user="local:ana"):
        review = R.Review(m, (current_org_id(), workspace, user, ""), lambda _: True)
        return T.Trials(review, None)

    body = dict(kind="register", revision=0, conn_id="retail", audience=open_book().view()["audience"],
                table="main.cases", key="id", completed="sent", started="opened", group="team",
                control="A", candidate="B", budget=12, max_hours=36, hypothesis="B completes as fast as A")
    return open_book, body, rows


def advance(body, revision=1):
    return T.Advance(kind="advance", registration=1, revision=revision, audience=body["audience"], conn_id="retail")


def test_breach_stays_halted_across_reads_and_concurrent_registration_loses(book):
    open_book, body, rows = book
    stale = open_book()
    open_book().save(T.Register(**body))
    with pytest.raises(HTTPException, match="Review changed"):
        stale.save(T.Register(**body))
    assert "candidate_hours" not in open_book().events[0]
    open_book().save(advance(body))
    result = open_book().events[-1]
    assert (result["status"], result["count"], result["difference"]) == ("halted", 10, 24)
    assert "scope" not in open_book().view()["events"][0]
    with pytest.raises(HTTPException, match="stopped"):
        open_book().save(advance(body, 2))
    assert len(open_book().events) == 2


def test_equal_limit_passes_and_final_batch_respects_budget(book):
    open_book, body, rows = book
    body["max_hours"] = 48
    open_book().save(T.Register(**body))
    open_book().save(advance(body))
    assert open_book().events[-1]["status"] == "running"
    open_book().save(advance(body, 2))
    result = open_book().events[-1]
    assert result["status"] == "complete" and result["count"] == 12
    with pytest.raises(HTTPException, match="stopped"):
        open_book().save(advance(body, 3))


def test_source_scope_and_stale_inputs(book, monkeypatch):
    open_book, body, rows = book
    for override in ({"conn_id": "other"}, {"audience": "old"}, {"candidate": "A"}, {"budget": 13}):
        with pytest.raises(HTTPException):
            open_book().save(T.Register(**(body | override)))
    with pytest.raises(ValidationError):
        T.Register(**body, status="complete")
    with pytest.raises(ValidationError):
        T.Register(**(body | {"max_hours": float("nan")}))
    open_book().save(T.Register(**body))
    assert not open_book("another").events
    with pytest.raises(HTTPException):
        open_book(user="local:bob")
    rows.pop()
    with pytest.raises(HTTPException, match="Source rows changed"):
        open_book().save(advance(body))
    monkeypatch.setattr(T.incremental, "source_visible", lambda _, state: state["measure"] != "team")
    with pytest.raises(HTTPException, match="withheld"):
        open_book()


def test_reject_invalid_fields_before_opening_source():
    for table, fields in [("a.cases;--", ["a", "b"]), ("a.b", ["id", "id"]), ("a.b", ["id", "COUNT(*)"])]:
        with pytest.raises(HTTPException):
            T._read("shop", table, fields)
