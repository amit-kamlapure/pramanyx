"""The cron tick: auth contract, one-loop delegation, fault isolation.

The per-family monitor/brief blocks (and their `_due_in_window` lookback) were deleted
with the legacy schedulers (flag endgame Wave 4, 2026-08-06): the tick now delegates to
the automation engine's `tick_once`, which carries monitors and briefs as virtual
automations and owns due-ness ("did the cron match since the last run"). Driving the
families here as well DOUBLE-DELIVERED briefs — the engine tick delivered, then the
brief family's `trigger_now` delivered again.
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from pramanyx.routers import cron as C


SECRET = "s3cret"


@pytest.fixture()
def app():
    made = FastAPI()
    made.include_router(C.router)
    return made


@pytest.fixture()
def client(app, monkeypatch):
    """A caller that holds the secret — the only kind the tick answers."""
    monkeypatch.setenv("CRON_SECRET", SECRET)
    monkeypatch.delenv("VERCEL", raising=False)
    return TestClient(app, headers={"Authorization": f"Bearer {SECRET}"})


def test_secret_required_when_configured(app, monkeypatch):
    monkeypatch.setenv("CRON_SECRET", SECRET)
    bare = TestClient(app)
    assert bare.get("/cron/tick").status_code == 401
    assert bare.get("/cron/tick", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert bare.get("/cron/tick", headers={"Authorization": SECRET}).status_code == 401
    r = bare.get("/cron/tick", headers={"Authorization": f"Bearer {SECRET}"})
    assert r.status_code == 200 and r.json()["ok"] is True


def test_the_tick_is_never_open_with_no_secret_set_the_install_makes_its_own(app, monkeypatch):
    """Audit 2026-12-08, R1: with no CRON_SECRET a local install answered anyone — and a GET that runs an engine
    tick is one any web page can fire. Now the install makes a secret and the tick takes only that."""
    monkeypatch.delenv("CRON_SECRET", raising=False)
    monkeypatch.delenv("VERCEL", raising=False)
    ticks: list[int] = []
    from pramanyx.automations import scheduler as auto_sched
    monkeypatch.setattr(auto_sched, "tick_once", lambda: ticks.append(1) or {})
    bare = TestClient(app)
    refused = bare.get("/cron/tick")
    assert refused.status_code == 401 and "Bearer" in refused.json()["detail"]
    assert bare.get("/cron/tick", headers={"Authorization": "Bearer "}).status_code == 401
    assert ticks == []                                           # refused before anything ran
    from pramanyx.security import install_keys
    made = install_keys.get("cron")
    assert len(made) >= 32
    assert bare.get("/cron/tick", headers={"Authorization": f"Bearer {made}"}).status_code == 200 and ticks == [1]


def test_a_serverless_deployment_without_the_secret_refuses_outright(app, monkeypatch):
    monkeypatch.delenv("CRON_SECRET", raising=False)
    monkeypatch.setenv("VERCEL", "1")
    assert TestClient(app).get("/cron/tick").status_code == 403        # never an open faucet


def test_tick_runs_the_one_loop_and_reports_what_it_evaluated(client, monkeypatch):
    """ONE engine tick covers all three families; the endpoint reports the engine's
    own per-family evaluation counts rather than recomputing due-ness itself."""
    calls: list[int] = []

    from pramanyx.automations import scheduler as auto_sched

    def _tick_once():
        calls.append(1)
        return {"automations": 2, "monitors": 3, "briefs": 1}

    monkeypatch.setattr(auto_sched, "tick_once", _tick_once)

    body = client.get("/cron/tick").json()
    assert body["ok"] is True
    assert calls == [1], "exactly one engine tick per cron tick"
    assert body["counts"]["automations_tick"] == 1
    assert body["counts"]["monitors_evaluated"] == 3
    assert body["counts"]["briefs_evaluated"] == 1
    assert "stale_jobs_swept" in body["counts"]


def test_tick_survives_a_crashing_engine_tick(client, monkeypatch):
    """Fault isolation: a tick_once that raises must not take down the endpoint —
    the sweep and housekeeping families still run and the tick still answers."""
    from pramanyx.automations import scheduler as auto_sched
    monkeypatch.setattr(auto_sched, "tick_once",
                        lambda: (_ for _ in ()).throw(RuntimeError("boom")))

    body = client.get("/cron/tick").json()
    assert body["ok"] is True
    assert "automations_tick" not in body["counts"]
    assert "stale_jobs_swept" in body["counts"]


def test_the_per_family_lookback_is_gone():
    """`_due_in_window` was the families' own due-ness clock; with due-ness owned by
    the engine (since-last-run), a revived copy here would be a second, disagreeing
    clock — the drift the collapse removed."""
    assert not hasattr(C, "_due_in_window")
