from types import SimpleNamespace

import pytest
from fastapi import HTTPException


def test_only_current_personal_corrections_can_be_proposed(monkeypatch):
    from pramanyx import custom_agents
    from pramanyx.custom_agents import store
    from pramanyx.feedback import verdicts
    from pramanyx.routers import agents, learning

    agent = SimpleNamespace(config_rev="v2", connection_id="theLook")
    monkeypatch.setattr(custom_agents, "get_agent", lambda _id: agent)
    monkeypatch.setattr(agents, "_release_subject", lambda _id, conn: agent)
    monkeypatch.setattr(learning, "_me_user", lambda: "alex")
    row = dict(id=41, connection_id="theLook", verdict="correct", investigation_id="answer",
               corrected_sql="select 12", withdrawn_at="")
    monkeypatch.setattr(verdicts, "verdicts_of", lambda person: [row] if person == "alex" else [])
    monkeypatch.setattr(store, "add_golden", lambda *args, **kw: kw)
    request = agents.GoldenCreate(question="How many?", reference_sql="select 12",
        correction=agents.CorrectionSource(verdict_id=41, connection_id="theLook", revision="v2"))
    proposed = agents.create_agent_golden("orders", request)
    assert proposed["status"] == "candidate"
    assert proposed["from_investigation"] == "answer"
    assert "v2" in proposed["headline"]
    for changes in (dict(connection_id="other"), dict(revision="v1"), dict(verdict_id=42)):
        changed = request.model_copy(update={"correction": request.correction.model_copy(update=changes)})
        with pytest.raises(HTTPException) as error:
            agents.create_agent_golden("orders", changed)
        assert error.value.status_code == 409
    row["withdrawn_at"] = "now"
    with pytest.raises(HTTPException):
        agents.create_agent_golden("orders", request)


def test_completed_team_survives_chat_restore_without_a_fabricated_receipt():
    from pramanyx.db.history import save_chat_turn, get_session_turns
    from pramanyx.routers.investigations import _turn_to_ui_messages

    identifier = "abc0" * 8
    save_chat_turn("Compare two readings", "theLook", "They match", "",
                   session_id="completed-plan-test", team_run=identifier)
    turn = get_session_turns("completed-plan-test")[-1]
    parts = _turn_to_ui_messages(turn)[-1]["parts"]
    assert [p["data"] for p in parts if p["type"] == "data-done"] == [
        {"team_run": identifier, "has_receipt": False}]
