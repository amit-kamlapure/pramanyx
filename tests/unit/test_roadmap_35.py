"""Recovery boundaries and display of pre-fix records. Live API paths are in verify_roadmap_35."""
from datetime import date
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from pramanyx.agent.metric_choice import PROMPT
from pramanyx.answer import disclosure
from pramanyx.db import history
from pramanyx.kernel.clock import calendar_month
from pramanyx.org.context import reset_user_id, set_user_id
from pramanyx.record.collab_agents import _pending_dm
from pramanyx.routers.investigations import AskRequest


def test_month_is_half_open_and_does_not_select_one_part_of_a_range():
    assert calendar_month("by region in December 2026.") == (date(2026, 12, 1), date(2027, 1, 1))
    assert calendar_month("during FEBRUARY 2024") == (date(2024, 2, 1), date(2024, 3, 1))
    for question in ("since April 2026", "in April", "in April and May 2026", "in April 2026 vs April 2025",
                     "in March 2026 through May 2026", "in May 9999", "for monthly totals"):
        assert calendar_month(question) is None


def test_pending_choice_is_only_the_askers_latest_turn():
    sid = uuid4().hex
    subject = "Receipts by region?"
    turn = history.save_chat_turn(subject, "synthetic", PROMPT, "", sid, metric_prompt={
        "event": {"source": "metric_name", "question": PROMPT}, "binding": "private35",
    })
    assert history.pending_metric(sid) == {"subject": subject, "binding": "private35"}
    assert not history.pending_metric(turn)
    assert "private35" not in str(history.investigation_for_reader(turn))
    assert history.get_session_turns(sid)[0]["clarify"]["question"] == PROMPT
    assert not history.reconstruct_session_history(sid)
    other = set_user_id("other-reader35")
    try:
        assert not history.pending_metric(sid)
        assert not any(t.get("clarify") for t in history.get_session_turns(sid))
    finally:
        reset_user_id(other)
    history.save_chat_turn("Different question", "synthetic", "New answer", "", sid)
    assert not history.pending_metric(sid)
    assert not any(t.get("clarify") for t in history.get_session_turns(sid))


def test_body_cannot_supply_a_pending_choice():
    req = AskRequest.model_validate({"question": "Gross", "_metric_resumed": True, "_metric_binding": "fake",
                                     "_metric_parent": {"subject": "private35", "binding": "fake"}})
    assert not req._metric_resumed and not req._metric_parent and not req._metric_binding
    assert "_metric_" not in str(req.model_dump())


def test_a_changed_definition_cannot_resume_and_new_questions_remain_independent(monkeypatch):
    from pramanyx.agent import metric_choice
    from pramanyx.semantic import metrics

    definitions = [metrics.MetricDefinition(name=name, label=name.title(), connection="synthetic",
                                             status="approved", version=1, sql=f"SELECT SUM({name}) FROM orders")
                   for name in ("gross", "net")]
    names = metrics.MetricNames(named=definitions, ambiguous=[(1, 2, {"gross", "net"})])
    monkeypatch.setattr(metrics, "resolve_metric_names", lambda *args: names)
    req = AskRequest(question="Gross", session_id=uuid4().hex, connection_id="synthetic")
    req._metric_parent = {"subject": "Show receipts by region", "binding": metric_choice.binding(req, "synthetic", names)}
    assert metric_choice.resume(req, "synthetic").question == "Show gross by region"
    definitions[0].version += 1
    with pytest.raises(HTTPException) as stale:
        metric_choice.resume(req, "synthetic")
    assert stale.value.status_code == 409
    independent = req.model_copy(update={"question": "How many stores are there?"})
    assert metric_choice.resume(independent, "synthetic") is independent


def test_dm_pair_must_match_reader_connection_target_and_latest_thread_reply():
    body = SimpleNamespace(reply_to="root", target="coworker")
    posts = [dict(id="root", sender="reader35", addressed="coworker", question="Show receipts", ask_connection="a"),
             dict(id="reply", agent="coworker", reply_to="root", answer_to="root", clarifying=True,
                  metric_binding="private35")]
    assert _pending_dm(posts, body, "reader35", "a")["subject"] == "Show receipts"
    assert not _pending_dm(posts, body, "other35", "a")
    assert not _pending_dm(posts, body, "reader35", "b")
    assert not _pending_dm(posts, SimpleNamespace(reply_to="other", target="coworker"), "reader35", "a")
    assert not _pending_dm(posts, SimpleNamespace(reply_to="root", target="other"), "reader35", "a")
    posts.append(dict(id="later", reply_to="root", answer_to="followup", agent="coworker"))
    assert not _pending_dm(posts, body, "reader35", "a")


def _stored(turn):
    db = history._conn()
    try:
        return tuple(db.execute("SELECT headline, report_json FROM investigations WHERE id=?", (turn,)).fetchone())
    finally:
        db.close()


@pytest.mark.parametrize("measured", [False, True])
def test_old_drafts_do_not_reappear_and_reading_does_not_rewrite_evidence(measured):
    sid, conn = uuid4().hex, uuid4().hex
    question = "How much by region?"
    headline = "I could not ground this answer." if measured else "I can't verify that. East was 781249."
    rows = [["East", 170 if measured else 781249]]
    turn = history.save_chat_turn(question, conn, headline, "SELECT 170" if measured else "", sid,
                                  columns=["region", "total"], rows=rows)
    guard = {"guard": "numeric grounding", "action": "withheld the answer",
             "detail": "781249", "before": "East had 781249."}
    envelope = dict(question=question, headline=headline, grid={"rows": rows}, chart={"type": "bar"},
                    provenance={"guard_receipts": [guard], "receipt_id": "receipt35"})
    assert history.attach_envelope(turn, envelope, said=headline,
                                   steps=[{"tool": "(answer held)", "detail": "781249"}])
    raw = _stored(turn)
    assert "781249" in str(raw)
    restored = history.get_session_turns(sid)[0]
    detail = history.investigation_for_reader(turn)
    assert history.get_investigation(turn)["report"]["envelope"]["provenance"]["guard_receipts"] == [guard]
    preview = history.list_investigations(connection_ids={conn})
    assert preview and "781249" not in str([restored, detail, preview, history.asked_before(question, conn)])
    assert restored["receipt_id"] == "receipt35"
    if measured:
        assert restored["rows"] == restored["envelope"]["grid"]["rows"] == rows
    else:
        assert not restored["rows"] and not restored["envelope"]["grid"] and not restored["envelope"]["chart"]
        assert not history.reconstruct_session_history(sid)
        assert not history.find_prior_answers(question, conn)
    assert _stored(turn) == raw


def test_guard_projection_preserves_original_rewrite_evidence():
    raw = {"guard": "numeric grounding", "action": "rewrote the answer", "before": "781249",
           "detail": "rejected 781249", "after": "170"}
    public = disclosure.guard_for_reader(raw)
    assert public["action"] == raw["action"] and "781249" not in str(public)
    assert raw["before"] == "781249"
    quick = dict(raw, guard="headline_grounding", action="rewrote_headline", detail="Recomputed from rows.")
    assert "781249" not in str(disclosure.guard_for_reader(quick))
    assert disclosure.guard_for_reader(quick)["after"] == "170"


def test_envelope_does_not_promote_a_declined_prose_table_into_a_chart():
    from pramanyx.answer.envelope import EnvelopeFolder

    folder = EnvelopeFolder(question="Totals?", connection_id="synthetic", session_id="s")
    folder.feed("headline", {"headline": "I can’t verify the total."})
    folder.feed("narrative", {"narrative": "| Region | Total |\n|---|---|\n| East | 781249 |"})
    held = folder.finish()
    assert not held.grid and not held.chart and "781249" not in str(held)
    folder.feed("columns", {"columns": ["region", "total"]})
    folder.feed("rows", {"rows": [["East", 170]]})
    measured = folder.finish()
    assert measured.grid.rows == [["East", 170]] and "781249" not in str(measured)
