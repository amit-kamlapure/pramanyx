"""Run the real analysis loop and guarded comparison on a disposable DuckDB."""
from uuid import uuid4

import duckdb
from fastapi import HTTPException
import pytest

from pramanyx.agent import analysis_update as U, analyst
from pramanyx.db import history
from pramanyx.db.connection import DuckDBConnection
from pramanyx.org.context import set_actor, reset_actor
from pramanyx.semantic import metrics

QUESTION = "Why did newsletter conversion fall this week?"
INTAKE = dict(metric_table="sends", metric_label="Newsletter conversion",
              metric_sql="100.0 * SUM(orders) / NULLIF(SUM(delivered), 0)",
              metric_is_ratio=True, date_column="sent_on",
              comparison_start="2026-12-07", comparison_end="2026-12-13",
              observation_start="2026-12-14", observation_end="2026-12-20")


@pytest.fixture
def setup(monkeypatch):
    who = set_actor("ana")
    metric = metrics.MetricDefinition(name="conversion", label=INTAKE["metric_label"], sql=INTAKE["metric_sql"],
                                      tables=["sends"], dimensions=["campaign_type"], time_column="sent_on",
                                      status="approved", version=4, unit="%")
    monkeypatch.setattr(metrics, "list_metrics", lambda *a, **kw: [metric])
    try:
        yield metric
    finally:
        reset_actor(who)


def command():
    return U.ScopeChange(action="exclude", command=uuid4(), revision=1, dimension="campaign_type", value="Lifecycle")


def test_once_and_withdraw(setup):
    run = uuid4().hex
    U.start(run, "crm", None, INTAKE)
    change = command()
    assert U.submit(run, change) == U.submit(run, change)
    with pytest.raises(HTTPException):
        U.submit(run, command())
    with pytest.raises(HTTPException):
        U.submit(run, change.model_copy(update={"value": "Other"}))
    assert U.submit(run, change.model_copy(update={"action": "withdraw", "revision": 2}))["state"] == "withdrawn"
    assert U.claim_or_finish(run) is None
    assert U.submit(run, change)["state"] == "withdrawn"


def test_late_and_foreign(setup):
    run = uuid4().hex
    U.start(run, "crm", None, INTAKE)
    other = set_actor("bo")
    try:
        with pytest.raises(HTTPException) as e:
            U.submit(run, command())
        assert e.value.status_code == 404
    finally:
        reset_actor(other)
    assert U.claim_or_finish(run) is None
    with pytest.raises(HTTPException):
        U.submit(run, command())


@pytest.mark.parametrize("correct", [True, False])
def test_corrected_run(monkeypatch, setup, tmp_path, faux_llm, correct):
    path = str(tmp_path / "example.duckdb")
    with duckdb.connect(path) as con:
        con.execute("""CREATE TABLE sends(sent_on DATE, campaign_type VARCHAR, orders INTEGER, delivered INTEGER);
            INSERT INTO sends VALUES ('2026-12-07','Editorial',40,1000),('2026-12-13','Promo',20,500),
            ('2026-12-12','Lifecycle',40,500),('2026-12-14','Editorial',32,1000),
            ('2026-12-20','Promo',13,500),('2026-12-17','Lifecycle',5,500)""")
        fresh = con.execute("""SELECT 100.0 * SUM(orders) / SUM(delivered) FROM sends
            WHERE campaign_type <> 'Lifecycle' GROUP BY week(sent_on) ORDER BY week(sent_on)""").fetchall()
    db = DuckDBConnection(path)
    monkeypatch.setattr("pramanyx.agent.converse_tools._connection", lambda *a, **kw: db)
    monkeypatch.setattr(analyst, "build_analyst_context", lambda cid, q, **kw: (db, dict(
        connection_id=cid, schema_context=db.get_schema(), scope_schema="", canvas_id=None,
        canvas_schema_context="", data_catalog="")))
    monkeypatch.setattr("pramanyx.agent.investigate.ada_intake", lambda *a: {
        "_ada_intake": INTAKE.copy(), "investigation_phases": [
            {"phase_name": "Superseded", "phase_id": "old", "findings": []}]})
    if not correct:
        faux_llm.set_responses(["Newsletter conversion fell from 5% to 2.5%."] * 3)
        monkeypatch.setattr("pramanyx.agent.investigate.ada_synthesize", lambda state: {})
    frames = []
    measure = U.initial_breakdown
    original = []

    def after_measurement(run, *args):
        change = measure(run, *args)
        original.append(change)
        if correct:
            assert U.submit(run, command())["state"] == "queued"
        return change

    monkeypatch.setattr(U, "initial_breakdown", after_measurement)
    def emit(kind, data):
        frames.append((kind, data))

    try:
        result = analyst.run_analyst("crm", QUESTION, shape="diagnose", emit=emit,
                                     session_id="my-session", allow_update=True)
        initial = original[0]
        assert initial["mix"] == 0 and initial["within"] == -2.5
        assert initial["drivers"][0]["contribution"] == -1.75
        assert "35 of the 50 lost orders (70%" in initial["summary"]
        if not correct:
            assert result.report["rate_change"] == initial
            assert U.owned(result.investigation_id)["payload"]["state"] == "closed"
            return
        assert result.stop_reason == "scope_changed", result.report
        assert U.owned(result.investigation_id)["payload"]["state"] == "applied"
        assert len(result.report["phases"]) == 1
        rows = result.report["phases"][0]["findings"][0]["rows"]
        breakdown = result.report["rate_change"]
        assert [breakdown["before"], breakdown["after"]] == [r[0] for r in fresh] == [4, 3]
        assert {row[1] for row in rows} == {"Promo", "Editorial"}
        assert breakdown["drivers"][0]["segment"] == "Editorial"
        assert [e for e, _ in frames].count("answer_report") == 1
        saved = history.get_investigation(result.investigation_id)
        assert saved["query_history"][0]["phases"][0]["phase_name"] == "Superseded"
        assert saved["report"]["scope_update"]["state"] == "applied"
    finally:
        db.close()


@pytest.mark.parametrize("bad", ["missing", "unknown", "zero", "partial", "caveat"])
def test_withhold_incomplete_comparisons(bad):
    result = {"columns": ["period_id", "eligible_rows", "measured_value", "excluded_rows", "missing_rows"],
              "rows": [["1", "3", "4", "1", "0"], ["2", "4", "3", "1", "0"]]}
    if bad == "missing":
        result["rows"][1][4] = "1"
    if bad == "unknown":
        for row in result["rows"]:
            row[3] = "0"
    if bad == "zero":
        result["rows"][1][2] = "NaN"
    if bad == "partial":
        result["rows"].pop()
    if bad == "caveat":
        result["caveats"] = ["Could not verify."]
    rows, reason = U.checked_rows(result)
    assert not rows and reason


def test_race_with_close_and_withdrawal(setup):
    from concurrent.futures import ThreadPoolExecutor
    from contextvars import copy_context
    from threading import Barrier

    for withdraw in (False, True):
        run = uuid4().hex
        U.start(run, "crm", None, INTAKE)
        change = command()
        if withdraw:
            U.submit(run, change)
            change = change.model_copy(update={"action": "withdraw", "revision": 2})
        barrier = Barrier(2)

        def submit():
            barrier.wait(timeout=5)
            try:
                return U.submit(run, change)["state"]
            except HTTPException as e:
                assert e.status_code == 409
                return "lost"

        with ThreadPoolExecutor(1) as pool:
            response = pool.submit(copy_context().run, submit)
            barrier.wait(timeout=5)
            taken = U.claim_or_finish(run)
        assert bool(taken) == (response.result() == ("lost" if withdraw else "queued"))
        assert U.owned(run)["payload"]["state"] == ("checking" if taken else "withdrawn" if withdraw else "closed")


def test_update_scope_change_is_detected():
    assert not U.equivalent("SELECT 1", "SELECT 2")
    assert U.equivalent("SELECT 1", "SELECT 1 /* audited */")

def test_mix_shift_can_explain_entire_decline(setup):
    data = {"periods": [INTAKE[k] for k in ("comparison_start", "comparison_end", "observation_start", "observation_end")],
            "dimension": "campaign_type"}
    raw = dict(columns="period_id segment omitted numerator denominator incomplete".split(),
               rows=[[1, "Campaign A", 0, 8, 100, 0], [1, "Campaign B", 0, 2, 100, 0],
                     [2, "Campaign A", 0, 4, 50, 0], [2, "Campaign B", 0, 3, 150, 0]])
    change, reason = U.rate_change.explain(raw, setup, data)
    assert not reason and change["mix"] == change["change"] == -1.5
    assert change["within"] == 0
    assert "mix explains the full change" in change["summary"]
    assert "50% to 25%" in change["summary"]
    for row in ([2, "Campaign B", 0, 3, 0, 0], [2, "C", 0, 3, 150, 0], [2, "Campaign B", 0, 3, 150, 1]):
        raw["rows"][-1] = row
        assert U.rate_change.explain(raw, setup, data)[0] is None

def test_qualified_metric_scope(setup):
    assert U.start(uuid4().hex, "crm", None, {**INTAKE, "date_column": "sends.sent_on"}) == setup
    assert U.start(uuid4().hex, "crm", None, {**INTAKE, "date_column": "other.sent_on"}) is None
    assert U.start(uuid4().hex, "crm", None, {**INTAKE, "no_prior_period": True}) is None


def test_stopped_intake_is_not_a_measured_result():
    from pramanyx.routers.investigations import _turn_to_ui_messages, _error_event
    from pramanyx.kernel.jobs import describe_stop
    err = ImportError("cannot import name 'HOLD_MESSAGE' from 'app' (/Users/example/source/app.py)")
    why = str(err)
    phases = [{"phase_id": "intake", "status": "complete",
               "findings": [{"rows": [["Metric", "Conversion"]], "row_count": 1}]}]
    assert analyst.stopped_report({"investigation_phases": phases}, why) is None
    assert "/Users/" not in describe_stop(err)
    assert "required component" in _error_event(err)["message"]
    old = {"kind": "investigation", "id": "a", "question": QUESTION, "status": "complete",
           "deep_report": {"phases": phases, "stopped": why, "answered_early": why}, "envelope": {"body": why}}
    parts = _turn_to_ui_messages(old)[1]["parts"]
    assert [p["type"] for p in parts] == ["data-error"]
    assert "required component" in str(parts) and "/Users" not in str(parts)


def test_weekdays_are_matched_and_monday_never_becomes_sunday(monkeypatch):
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from pramanyx.agent.investigate import _align_diagnostic_week
    monkeypatch.setattr("pramanyx.kernel.clock.person_clock", lambda: "Asia/Kolkata")
    intake = SimpleNamespace(cross_sectional=False, **INTAKE)
    monday = datetime(2026, 12, 27, 22, tzinfo=timezone.utc)
    thursday = datetime(2026, 12, 31, 10, tzinfo=timezone.utc)
    reason = _align_diagnostic_week(intake, QUESTION, "", "", now=monday)
    assert "no complete day" in reason and intake.observation_start == "2026-12-28"
    assert not intake.comparison_start
    assert _align_diagnostic_week(intake, QUESTION, "", "", now=thursday) == ""
    assert (intake.observation_start, intake.observation_end) == ("2026-12-28", "2026-12-30")
    assert (intake.comparison_start, intake.comparison_end) == ("2026-12-21", "2026-12-23")
    assert _align_diagnostic_week(intake, QUESTION + " vs last year", "", "", now=monday) is None
    assert _align_diagnostic_week(intake, QUESTION, "", "2026-12-20", now=thursday)
    assert intake.period_without_rows


def test_presentation_does_not_change_evidence(setup):
    run = uuid4().hex
    U.start(run, "crm", None, INTAKE)
    cmd = U.ScopeChange(action="format", command=uuid4(), revision=1)
    assert U.submit(run, cmd) == U.submit(run, cmd)
    row = U.claim_or_finish(run)
    report = {"rate_change": dict(headline="5% to 2.5%", summary="50 fewer orders", within=-2.5, mix=0)}
    original = report["rate_change"].copy()
    assert not U.present(report, row)
    assert report["rate_change"] == original
    assert len(report["executive_summary"].splitlines()) == 3
    U.finish(run, row, "")
    assert U.submit(run, cmd)["state"] == "applied"


def test_review_checks_actor_destination_and_evidence(setup, monkeypatch):
    monkeypatch.setenv("PRAMANYX_ACTION_APPROVAL", "1")
    from pramanyx.agent import answer_review as review
    from pramanyx.record.mission_review import TeamChannels
    from pramanyx.org.context import current_org_id

    run = uuid4().hex
    U.start(run, "crm", None, INTAKE)
    cmd = command()
    U.submit(run, cmd)
    U.finish(run, U.claim_or_finish(run), "")
    room = TeamChannels("crm", (current_org_id(), "shop", "user:ana", "policy"), lambda _: True)
    receipt = room.ledger.artifact_write("report", f"ada:crm:{run}", {"investigation_id": run}, conn_id="crm")
    rate = dict(periods=U.owned(run)["payload"]["periods"], headline="4% to 3%", summary="15 fewer orders",
                before=4, after=3, change=-1, drivers=[dict(previousCount=60, currentCount=45,
                                                        previousBase=1500, currentBase=1500)])
    inv = dict(status="complete", question="PRIVATE", report=dict(rate_change=rate,
               scope_update=dict(command=str(cmd.command), instruction="Exclude Lifecycle")))
    def call(action, dest="", token=""):
        return review.review(run, review.ReviewRequest(action=action, destination=dest, confirm=token),
                             lambda: (room, U.owned(run), inv),
                             lambda scope, actor: review.actions.guard("collab.snapshot", scope, actor=actor))
    page = call("inspect")
    draft = call("draft", token=page["revision"])["draft"]
    assert draft["status"] == "draft" and draft["source_receipt"] == receipt
    assert draft["evaluation"]["flagged"] and "Lifecycle" not in str(draft)
    assert call("inspect")["draft"] == draft
    dest = page["channels"][0]["id"]
    records = []
    monkeypatch.setattr(review.departure, "_record", lambda **kw: records.append(kw) or True)
    preview = call("preview", dest)
    assert not records and "PRIVATE" not in str(preview)
    assert preview["scheduled"]["requires_approval"] and not preview["scheduled"]["allowed"]
    assert not room.discussion()["posts"]
    token = preview["review_key"]
    with pytest.raises(HTTPException):
        call("share", "other", token)
    rate["summary"] = "changed"
    with pytest.raises(HTTPException):
        call("share", dest, token)
    rate["summary"] = "15 fewer orders"
    assert preview["manual"]["allowed"], preview["manual"]
    assert call("share", dest, token) == call("share", dest, token)
    assert len(records) == len(room.discussion()["posts"]) == 1
    assert "PRIVATE" not in str(room.discussion()["posts"])
