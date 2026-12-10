"""R4 of the 2026-12-08 audit — one answer in every place.

One clock resolver (person → workspace → organisation → UTC) that `GET /me/clock` reads too; "last quarter" a calendar
quarter and never the trailing three months; the answer states the dates it used; the receipt and the envelope name the
model that actually answered — a fallback named as one; a conversation with a turn under way is listed; a run still
running opens as its conversation.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from pramanyx.kernel import clock as C
from pramanyx.kernel import metering

#: 9 December 2026, 09:30 in Kolkata (04:00 UTC).
NOW = datetime(2026, 12, 9, 4, 0, tzinfo=timezone.utc)


def _settings(monkeypatch, *, mine: str = "", ours: str = "", workspace: dict | None = None):
    import pramanyx.db.user_prefs as prefs
    import pramanyx.orgsettings.store as org
    import pramanyx.workspace.store as ws
    monkeypatch.setattr(prefs, "preferred_timezone", lambda: mine)
    monkeypatch.setattr(org, "load_org_settings", lambda: SimpleNamespace(timezone=ours, fiscal_year_start_month=1))
    monkeypatch.setattr(ws, "get_workspace", lambda wid: (
        SimpleNamespace(settings_override=(workspace or {}).get(wid, {})) if wid in (workspace or {}) else None))


# ── one clock resolver ────────────────────────────────────────────────────────────────────────────────────────────

def test_the_clock_is_one_order_person_then_workspace_then_organisation_then_utc(monkeypatch):
    from pramanyx.workspace.context import workspace_scope
    _settings(monkeypatch, ours="America/New_York", workspace={"default": {"timezone": "Europe/Berlin"}, "bare": {}})
    assert C.resolve_clock() == ("America/New_York", "organisation")       # no workspace named: the organisation's
    with workspace_scope("default"):
        assert C.resolve_clock() == ("Europe/Berlin", "workspace")         # the workspace's own, before the org's
        token = C.set_clock_here("Asia/Calcutta")
        try:
            assert C.resolve_clock() == ("Asia/Calcutta", "browser")       # the person, before the workspace
            assert C.person_clock() == "Asia/Calcutta"                     # every door reads the same resolver
        finally:
            C.reset_clock_here(token)
    with workspace_scope("bare"):
        assert C.resolve_clock() == ("America/New_York", "organisation")   # a workspace that set none: the org's
    _settings(monkeypatch)
    assert C.resolve_clock() == ("", "utc")


def test_me_clock_reads_the_same_resolver_and_no_longer_ignores_the_workspace(monkeypatch):
    """`GET /me/clock` said "UTC, nothing else being set" while the Default workspace was set to Europe/Berlin."""
    from pramanyx.api import app
    _settings(monkeypatch, workspace={"default": {"timezone": "Europe/Berlin"}})
    client = TestClient(app)
    got = client.get("/me/clock", headers={"X-Pramanyx-Workspace": "default"}).json()
    assert (got["zone"], got["source"]) == ("Europe/Berlin", "the workspace")
    both = client.get("/me/clock", headers={"X-Pramanyx-Workspace": "default", C.CLOCK_HEADER: "Asia/Calcutta"}).json()
    assert (both["zone"], both["source"]) == ("Asia/Calcutta", "your browser")
    assert client.get("/me/clock").json()["source"] == "UTC, nothing else being set"
    assert len(got["last_quarter"]) == 2


# ── calendar periods ──────────────────────────────────────────────────────────────────────────────────────────────

def test_last_quarter_is_the_calendar_quarter_before_this_one_never_the_trailing_three_months(monkeypatch):
    _settings(monkeypatch)
    p = C.periods("Asia/Calcutta", NOW)
    assert p.this_quarter_start == date(2026, 10, 1)
    assert p.last_quarter == (date(2026, 7, 1), date(2026, 9, 30))
    assert p.quarter_before_last == (date(2026, 4, 1), date(2026, 6, 30))
    assert C.period_named("Why did our return rate change last quarter?", "Asia/Calcutta", NOW) == \
        (date(2026, 7, 1), date(2026, 10, 1))
    assert C.period_named("revenue this quarter", "Asia/Calcutta", NOW) == (date(2026, 10, 1), date(2026, 12, 10))
    line = C.clock_line("Asia/Calcutta", NOW)                              # what every prompt is told
    assert "last quarter is the whole quarter 2026-07-01 to 2026-09-30 — never the trailing three months" in line
    assert "the quarter before it 2026-04-01 to 2026-06-30" in line
    # early January: last quarter is October–December of the year before
    january = datetime(2027, 1, 3, 4, 0, tzinfo=timezone.utc)
    assert C.periods("Asia/Calcutta", january).last_quarter == (date(2026, 10, 1), date(2026, 12, 31))


def test_a_quarter_follows_the_organisations_fiscal_year(monkeypatch):
    monkeypatch.setattr(C, "fiscal_start", lambda: 2)                      # the year starts in February
    p = C.periods("", NOW)                                                 # 9 December: the Nov–Jan quarter
    assert p.this_quarter_start == date(2026, 11, 1)
    assert p.last_quarter == (date(2026, 8, 1), date(2026, 10, 31))


def test_last_month_and_yesterday_are_counted_on_the_persons_clock_and_stated_with_the_answer(monkeypatch):
    _settings(monkeypatch)
    late = datetime(2026, 11, 30, 20, 0, tzinfo=timezone.utc)             # 1 December 01:30 in Kolkata, still November in UTC
    here = C.period_read("orders by status last month", "Asia/Calcutta", late)
    assert (here["start"], here["end"], here["clock"]) == ("2026-11-01", "2026-11-30", "Asia/Calcutta")
    assert here["said"] == ("Dates used: 1 November 2026 to 30 November 2026 — counted from today, 1 December 2026, "
                            "on the Asia/Calcutta clock.")
    assert C.period_read("orders by status last month", "", late)["start"] == "2026-10-01"    # UTC's own November 30
    day = C.period_read("What was revenue yesterday?", "Asia/Calcutta", late)
    assert day["start"] == day["end"] == "2026-11-30" and "Dates used: 30 November 2026 —" in day["said"]
    assert C.period_read("orders by status", "Asia/Calcutta", late) == {}                      # names no period: says nothing
    token = C.set_clock_here("Asia/Calcutta")
    try:
        assert C.period_read("revenue last quarter")["clock"] == "Asia/Calcutta"               # None: the person's
    finally:
        C.reset_clock_here(token)


# ── the model that actually answered ──────────────────────────────────────────────────────────────────────────────

def test_the_run_names_the_model_that_answered_and_a_fallback_as_one():
    assert metering.answered_by() is None                                   # no run: nothing is claimed
    token = metering.start()
    try:
        assert metering.answered_by() is None                               # a run no model answered in
        metering.record_model("chatgpt", "primary-model", "coder")
        metering.record_model("chatgpt", "primary-model", "narrator")
        got = metering.answered_by()
        assert (got["id"], got["fallback"], got["said"]) == ("primary-model", False, "Answered by primary-model.")
        assert "model" not in str(metering.snapshot())                      # the cost blob is unchanged by it
    finally:
        metering.reset(token)
    token = metering.start()
    try:
        hop = {"backend": "chatgpt", "model": "primary-model", "why": "quota_cooldown"}
        metering.record_model("nvidia-nim", "fallback-model", "coder", hop)
        metering.record_model("nvidia-nim", "fallback-model", "narrator", hop)
        got = metering.answered_by()
        assert got["id"] == "fallback-model" and got["fallback"] is True
        assert got["primary"] == {"backend": "chatgpt", "id": "primary-model"}
        assert got["said"] == "Answered by fallback-model — the fallback; primary-model is out of its allowance."
    finally:
        metering.reset(token)
    said = metering.answered_by_said({"id": "fb", "fallback": True, "primary": {"id": "main"}, "why": "timeout"})
    assert said == "Answered by fb — the fallback; main did not respond."


def test_a_fallbacks_reply_is_recorded_as_the_fallbacks_at_the_one_place_every_reply_passes(monkeypatch):
    """The provider's own record of a call (`_record_llm_call`) is what feeds the run: a stand-in's reply carries the
    hop — which binding it stood in for, and why."""
    from pramanyx.llm import provider
    from pramanyx.obs import session_log
    monkeypatch.setattr(session_log, "emit", lambda *a, **k: None)
    monkeypatch.setattr(session_log, "capture_prompt", lambda *a, **k: {})
    token = metering.start()
    hop = provider._hop.set({"fallback_of": {"backend": "chatgpt", "model": "gpt-main", "why": "timeout"}, "link": 1})
    try:
        provider._record_llm_call(backend="nvidia-nim", model="nemotron", role="coder", prompt_tokens=1,
                                  completion_tokens=1, ms=1.0, ok=True, fallback=True)
        provider._record_llm_call(backend="chatgpt", model="gpt-main", role="coder", prompt_tokens=None,
                                  completion_tokens=None, ms=1.0, ok=False, fallback=False)   # the refusal: not an answer
        got = metering.answered_by()
    finally:
        provider._hop.reset(hop)
        metering.reset(token)
    assert got["id"] == "nemotron" and got["fallback"] is True and got["primary"]["id"] == "gpt-main"
    assert got["said"] == "Answered by nemotron — the fallback; gpt-main did not respond."


def test_the_envelope_and_the_public_receipt_carry_the_model_and_the_dates():
    from pramanyx.answer.envelope import EnvelopeFolder
    from pramanyx.routers.investigations import receipt_frame
    model = {"role": "coder", "id": "nemotron", "backend": "nvidia-nim", "fallback": True,
             "primary": {"backend": "chatgpt", "id": "gpt-main"}, "why": "quota_cooldown",
             "said": "Answered by nemotron — the fallback; gpt-main is out of its allowance."}
    period = {"start": "2026-11-01", "end": "2026-11-30", "clock": "Asia/Calcutta", "said": "Dates used: …"}
    frame = receipt_frame({"receipt_id": "rc1", "answered_by": model, "period": period, "learning": None})
    assert frame == {"receipt_id": "rc1", "answered_by": model, "period": period}
    assert receipt_frame({"receipt_id": "rc2", "answered_by": None, "period": None}) == {"receipt_id": "rc2"}
    folder = EnvelopeFolder(question="orders by status last month")
    folder.feed("headline", {"headline": "Shipped led."})
    folder.feed("receipt_id", frame)
    prov = folder.finish().provenance
    assert prov.receipt_id == "rc1" and prov.answered_by == model and prov.period == period


def test_a_receipt_that_recorded_only_the_configured_model_says_so_and_never_that_it_answered():
    from pramanyx.trust.receipt import build_public_receipt
    def made(payload: dict) -> dict:
        return build_public_receipt({"artifact": {"id": "a1", "kind": "chat_answer", "payload": payload},
                                     "lineage": []}, signed=False)
    old = made({"question": "q", "model": {"role": "coder", "id": "gpt-main"}})
    assert old["model"]["said"] == ("Model set for this install: gpt-main — the receipt did not record which model "
                                    "answered.")
    new = made({"question": "q", "period": {"said": "Dates used: …"},
                "model": {"role": "coder", "id": "nemotron", "backend": "nvidia-nim", "fallback": True,
                          "primary": {"id": "gpt-main"}, "why": "timeout"}})
    assert new["model"]["said"] == "Answered by nemotron — the fallback; gpt-main did not respond."
    assert new["period"] == {"said": "Dates used: …"}


# ── a conversation under way can be found, and a running run opens ────────────────────────────────────────────────

def test_a_conversation_with_a_turn_under_way_is_listed_and_marked(monkeypatch):
    from pramanyx.org.context import current_org_id
    from pramanyx.routers import investigations as inv
    here = current_org_id() or ""                                          # as the door notes it for a turn
    monkeypatch.setattr(inv, "_RUNNING_TURNS", {
        "new-one": {"question": "orders by status last month", "kind": "answer", "person": "", "org": here,
                    "conn": "c1", "began": "2026-12-09T04:00:00+00:00"},
        "old-one": {"question": "and by month?", "kind": "investigation", "person": "", "org": here, "conn": "c1",
                    "began": "2026-12-09T03:59:00+00:00"},
        "elsewhere": {"question": "other connection", "kind": "answer", "person": "", "org": here, "conn": "c2",
                      "began": "2026-12-09T04:00:00+00:00"},
        "other-org": {"question": "another organisation's", "kind": "answer", "person": "", "org": "org-b",
                      "conn": "c1", "began": "2026-12-09T04:00:00+00:00"}})
    listed = [{"session_id": "old-one", "title": "revenue by month", "turns": 2, "last_at": "2026-12-09T03:00:00+00:00"},
              {"session_id": "done", "title": "finished", "turns": 1, "last_at": "2026-12-08T03:00:00+00:00"}]
    got = inv._with_running(listed, conn_id="c1", person="", single_person=True)
    assert [t["session_id"] for t in got] == ["new-one", "old-one", "done"]
    assert got[0]["running"] is True and got[0]["title"] == "orders by status last month" and got[0]["turns"] == 0
    assert got[1]["running"] is True and got[1]["title"] == "revenue by month"          # its own title is kept
    assert "running" not in got[2]


def test_a_run_still_running_opens_as_the_conversation_answering_it(monkeypatch):
    """⌘K and Agent runs ▸ Open on a running run said "No finished run by that id" — and ⌘K asked it again."""
    from pramanyx.db import history
    from pramanyx.routers import investigations as inv
    monkeypatch.setattr(history, "get_run_turns", lambda run_id: ("", []))
    rows = {"running-in-a-chat": {"status": "running", "session_id": "s-1"},
            "running-alone": {"status": "running", "session_id": ""},
            "finished-empty": {"status": "complete", "session_id": "s-2"}}
    monkeypatch.setattr(history, "get_investigation", lambda run_id: rows.get(run_id))
    monkeypatch.setattr(inv, "_seen_or_404", lambda session: {})
    assert inv.get_run_messages("running-in-a-chat") == {"session_id": "s-1", "messages": [], "running": True}
    from fastapi import HTTPException
    for missing in ("running-alone", "finished-empty", "no-such-run"):
        with pytest.raises(HTTPException) as refused:
            inv.get_run_messages(missing)
        assert refused.value.status_code == 404


def test_the_receipt_written_for_an_answer_names_the_model_that_answered_it_not_the_one_configured(monkeypatch):
    """The audit saw a receipt read the primary model on an answer the fallback had written: the writer stamped the
    CONFIGURED coder. It now stamps what the run's own calls recorded, and states the dates the question was read as."""
    import uuid

    from pramanyx.kernel.ledger import Ledger
    from pramanyx.llm import provider
    from pramanyx.routers import investigations as inv
    _settings(monkeypatch)
    monkeypatch.setattr(provider, "get_provider", lambda role: SimpleNamespace(model="the-configured-model"))
    conn = "conn-" + uuid.uuid4().hex[:6]
    token, here = metering.start(), C.set_clock_here("Asia/Calcutta")
    try:
        metering.record_model("nvidia-nim", "the-fallback-model", "coder",
                              {"backend": "chatgpt", "model": "the-configured-model", "why": "quota_exhausted"})
        out = inv.write_answer_receipt(kind="chat_answer", natural_key=f"chat:{conn}:m1",
                                       question="orders by status last month",
                                       sqls=["SELECT status, COUNT(*) FROM orders GROUP BY 1"],
                                       headline="Shipped led", schema="", connection_id=conn)
    finally:
        C.reset_clock_here(here)
        metering.reset(token)
    assert out["answered_by"]["id"] == "the-fallback-model" and out["answered_by"]["fallback"] is True
    assert out["answered_by"]["said"] == ("Answered by the-fallback-model — the fallback; the-configured-model is out "
                                          "of its allowance.")
    assert out["period"]["clock"] == "Asia/Calcutta" and out["period"]["said"].startswith("Dates used: 1 ")
    kept = Ledger.default().receipt_by_id(out["receipt_id"])["artifact"]["payload"]
    assert kept["model"]["id"] == "the-fallback-model" and kept["model"]["primary"]["id"] == "the-configured-model"
    assert kept["period"]["start"] == out["period"]["start"]
    # no call answered in the run (a cached or model-free answer): the configured model, said as only that
    quiet = inv.write_answer_receipt(kind="chat_answer", natural_key=f"chat:{conn}:m2", question="orders by status",
                                     sqls=["SELECT 1"], headline="x", schema="", connection_id=conn)
    assert quiet["answered_by"] == {"role": "coder", "id": "the-configured-model", "configured": True}
    assert quiet["period"] is None


def test_the_envelope_names_the_model_at_the_turns_end_even_when_the_receipt_was_written_before_any_call():
    """A governed reading writes its receipt before a model writes the sentence under it: the answer on screen named
    no model (seen on the scratch install, "58 orders were placed yesterday.")."""
    from pramanyx.answer.envelope import EnvelopeFolder
    from pramanyx.routers import investigations as inv
    folder = EnvelopeFolder(question="how many orders were placed yesterday")
    folder.feed("headline", {"headline": "58 orders were placed yesterday."})
    folder.feed("receipt_id", {"receipt_id": "rc9", "answered_by": {"role": "coder", "id": "set-model", "configured": True}})
    token = metering.start()
    try:
        metering.record_model("nvidia-nim", "the-narrator", "narrator")
        inv._name_the_model(folder)
    finally:
        metering.reset(token)
    prov = folder.finish().provenance
    assert prov.receipt_id == "rc9" and prov.answered_by["said"] == "Answered by the-narrator."
    untouched = EnvelopeFolder(question="q")
    untouched.feed("headline", {"headline": "x"})
    inv._name_the_model(untouched)                                           # outside a run: nothing is claimed
    assert untouched.finish().provenance.answered_by == {}
