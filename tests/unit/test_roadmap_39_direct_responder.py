"""Direct Responder paths. Exercise the actual streaming bridge with no model or registry I/O."""
import asyncio
import json
import threading

import pytest
from fastapi import HTTPException

from pramanyx import licensing
from pramanyx.agent import source_scope
from pramanyx.canvas import store as canvas
from pramanyx.evals import deployment
from pramanyx.kernel import metering
from pramanyx.llm import provider
from pramanyx.obs import session_log
from pramanyx.routers import investigations as inv


@pytest.mark.parametrize("door,state", [
    (door, state)
    for door in ("chat", "deep")
    for state in ("managed", "unmanaged", "mismatch", "unavailable")
] + [("quick", "job")])
def test_direct_responder_release(monkeypatch, door, state):
    conn = "fixture39"
    budget = (321, 45)
    checks, calls, events = [], [], []
    loop_thread = threading.get_ident()
    # A rollback to an inherited route has no explicit pin. Use its resolved model.
    route = deployment.Route("ollama", "pramanyx-own-fixture:v1", "version39", "", "workspace39",
                             {"publication": "fixture-publication"})

    def verify(connection):
        checks.append((connection, threading.get_ident()))
        if state == "mismatch":
            raise HTTPException(409, "private alias detail")
        if state == "unavailable":
            raise RuntimeError("private registry failure")
        return route if state == "managed" else None

    def answer(question, connection, history, *, emit, **kwargs):
        calls.append((connection, provider.current_run_model(), metering.current_budget(), kwargs))
        emit("headline", {"headline": "Synthetic answer"})
        emit("done", {})

    async def job(body, *, kind, conn_id, **kwargs):
        assert door == "quick" and kind == "answer" and conn_id == conn
        yield inv._sse("job", {})

    monkeypatch.setattr(inv, "_job_streamed_body", job)
    monkeypatch.setattr(deployment, "verify_job_release", verify)
    monkeypatch.setattr(inv, "_answer_core", answer)
    monkeypatch.setattr(inv, "_insight_budget", lambda connection: budget)
    monkeypatch.setattr(canvas, "resolve_connection_id", lambda canvas_id: conn)
    monkeypatch.setattr(session_log, "emit", lambda kind, **kw: events.append((kind, kw)))
    monkeypatch.setattr(inv, "_exact_governed_answer", lambda *_: None)
    monkeypatch.setattr(source_scope, "said", lambda *_: "")
    monkeypatch.setattr(licensing, "has_capability", lambda *a, **kw: True)
    monkeypatch.setattr(inv, "_converse_eligible", lambda *_: False)
    monkeypatch.setattr(inv, "_analyst_eligible", lambda *_: False)

    async def run():
        token = provider.set_run_model("inherited39")
        try:
            question = "Why did orders drop?"
            if door == "chat":
                req = inv.ChatRequest(question=question, connection_id="unused", canvas_id="canvas39")
                response = await inv.chat_endpoint(req, None)
                stream = response.body_iterator
            else:
                req = inv.AskRequest(question=question, connection_id=conn, depth=door,
                                     schema_name="schema39", skip_clarify=True)
                stream = inv.build_ask_stream(req, None)
            frames = [json.loads(frame.removeprefix("data: ")) async for frame in stream]
            assert provider.current_run_model() == "inherited39"
            return frames
        finally:
            provider.reset_run_model(token)

    frames = asyncio.run(run())
    if door == "quick":
        assert [f["type"] for f in frames] == ["route", "job"]
        assert not checks and not calls
        return
    assert [c for c, _ in checks] == [conn]
    assert checks[0][1] != loop_thread
    assert events[-1][0] == session_log.FINAL_RESPONSE
    assert events[-1][1]["ok"] == (state in ("managed", "unmanaged"))
    assert "private" not in str((frames, events))
    if door == "deep":
        first = frames.pop(0)
        assert first["type"] == "route" and first["depth"] == "deep"
        last = frames.pop()
        assert last["type"] == "envelope"
        assert bool(last["envelope"]["error"]) == (state in ("mismatch", "unavailable"))
    if state in ("mismatch", "unavailable"):
        assert calls == []
        assert [f["type"] for f in frames] == ["error"]
        assert "Responder" in frames[0]["message"]
        return

    call, = calls
    assert call[:3] == (conn, route.model if state == "managed" else "inherited39", budget)
    if door == "deep":
        assert frames.pop(0)["guard"] == "deep_unavailable"
        assert call[3]["assumed_default"] and call[3]["schema_scope"] == "schema39"
    else:
        assert call[3]["canvas_id"] == "canvas39"
    assert [f["type"] for f in frames] == ["headline", "done"]
