"""Private directory lifecycle. Never dispatch a message or contact an IdP."""
import asyncio
import secrets
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from pramanyx.govern import departure
from pramanyx.identity import provisioning, scim
from pramanyx.kernel.job_auth import require_job_identity
from pramanyx.kernel.jobs import JobKernel, JobState
from pramanyx.kernel.ledger import Ledger
from pramanyx.org.context import set_user_id, reset_user_id, using_org
from pramanyx.rbac import groups, store
from pramanyx.security import sessions
from pramanyx.security.authz import Principal


@pytest.fixture
def directory(tmp_path, monkeypatch):
    token = secrets.token_urlsafe(36)
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    monkeypatch.setenv("PRAMANYX_DEPLOYMENT_ORG", "pilot")
    monkeypatch.setenv("PRAMANYX_SCIM_TOKEN", token)
    monkeypatch.setenv("PRAMANYX_OIDC_ISSUER", "https://pilot.invalid")
    monkeypatch.setenv("PRAMANYX_OIDC_AUDIENCE", "pilot")
    monkeypatch.setenv("PRAMANYX_OIDC_ORG_CLAIM", "tenant")
    monkeypatch.delenv("PRAMANYX_IDENTITY_FROM_PROXY", raising=False)
    monkeypatch.setattr(store, "_DB_PATH", tmp_path / "rbac.db")
    ledger = Ledger(tmp_path / "ledger.db")
    monkeypatch.setattr(Ledger, "default", staticmethod(lambda: ledger))
    app = FastAPI()
    app.include_router(scim.router)
    from types import SimpleNamespace
    clock = SimpleNamespace(time=lambda: time.time() - 4)
    monkeypatch.setattr(provisioning, "time", clock)
    with TestClient(app, headers={"Authorization": "Bearer " + token}) as client, using_org("pilot"):
        yield client, ledger


def _provision(client, name):
    response = client.post("/scim/v2/Users", json={"userName": name, "active": True})
    assert response.status_code == 201, response.text
    store.assign_role("pilot", name, "analyst")
    issued = int(provisioning.time.time()) + 1
    assert provisioning.allowed("pilot", name, issued, "pilot/" + name)
    return "/scim/v2/Users/" + response.json()["id"], issued


def _active(client, path, active):
    result = client.patch(path, json={"Operations": [{"op": "replace", "path": "active", "value": active}]})
    assert result.status_code == 200 and result.json()["active"] is active


def test_two_readers_two_sessions_audit_and_queued_job(directory):
    client, ledger = directory
    people = ["one@example.invalid", "two@example.invalid"]
    groups.upsert_group("pilot", "finance", "Finance")
    groups.upsert_group("pilot", "sales", "Sales")
    readers = {}
    for name in people:
        path, issued = _provision(client, name)
        principal = Principal(user_id=name, org_id="pilot")
        cookies = [sessions.mint(principal, issued_at=issued)[0] for _ in range(2)]
        assert all(sessions.resolve(c) for c in cookies)
        groups.add_member("pilot", "sales", "user:" + name)
        readers[name] = (path, issued, cookies)

    async def exercise(name):
        path, issued, cookies = readers[name]
        ran = []
        kernel = JobKernel(ledger)

        async def work():
            ran.append(True)

        session = set_user_id(name)
        try:
            jid = await kernel.submit("automation", work)
            auth = ledger.job_get(jid)["auth"]
            require_job_identity(auth, "pilot")
            assert groups.remove_member("pilot", "sales", "user:" + name)
            groups.add_member("pilot", "finance", "user:" + name)
            with pytest.raises(PermissionError, match="changed"):
                require_job_identity(auth, "pilot")
            # No event-loop yield between submitting and changing the membership.
            while jid in kernel._tasks:
                await asyncio.sleep(.01)
            assert not ran and ledger.job_get(jid)["state"] == JobState.FAILED
            second = await kernel.submit("automation", work)
            captured = ledger.job_get(second)["auth"]
            _active(client, path, False)
            assert all(sessions.resolve(c) is None for c in cookies)
            while second in kernel._tasks:
                await asyncio.sleep(.01)
            assert not ran and ledger.job_get(second)["state"] == JobState.FAILED
            _active(client, path, True)
            assert all(sessions.resolve(c) is None for c in cookies)
            assert not provisioning.allowed("pilot", name, issued, "pilot/" + name)
            assert provisioning.allowed("pilot", name, int(time.time()) + 1, "pilot/" + name)
            with pytest.raises(PermissionError):
                require_job_identity(captured, "pilot")
            fresh = await kernel.submit("automation", work)
            while fresh in kernel._tasks:
                await asyncio.sleep(.01)
            assert ran == [True] and ledger.job_get(fresh)["state"] == JobState.SUCCEEDED
        finally:
            reset_user_id(session)

    # Advance beyond the provisioning second before revoking the first identities.
    provisioning.time.time = time.time
    for i, name in enumerate(people):
        asyncio.run(exercise(name))
        if not i:
            assert all(sessions.resolve(c) for c in readers[people[1]][2])
    events = ledger.events(kind="directory.scim", org_id="pilot")
    assert len(events) == 6
    assert not any(name in str(events) for name in people)


def test_suspended_job_cannot_leave_even_after_restore(directory):
    client, ledger = directory
    name = "scheduled@example.invalid"
    path, _ = _provision(client, name)
    states = []
    provisioning.time.time = time.time

    async def scenario():
        async def work():
            states.append(departure._authority("pilot").outcome)
            _active(client, path, False)
            states.append(departure._authority("pilot").outcome)
            _active(client, path, True)
            states.append(departure._authority("pilot").outcome)
        kernel = JobKernel(ledger)
        token = set_user_id(name)
        try:
            jid = await kernel.submit("automation", work)
            while jid in kernel._tasks:
                await asyncio.sleep(.01)
        finally:
            reset_user_id(token)
    asyncio.run(scenario())
    assert states == [departure.PASSED, departure.HOLDS, departure.HOLDS]


def test_gate_failure_never_reaches_delivery(monkeypatch):
    from pramanyx.automations import engine
    from pramanyx.automations.models import Automation, Condition, Effect

    def unavailable(**kwargs):
        raise RuntimeError("policy store offline")

    effect = Effect(kind="email", config={"to": "test@example.invalid", "message": "Ready"})
    auto = Automation(name="Test", conn_id="pilot", conditions=[
        Condition(kind="schedule", config={"cron": "0 8 * * *"})], effects=[effect])
    monkeypatch.setattr(departure, "gate_departure", unavailable)
    monkeypatch.setattr("pramanyx.automations.email.send_email",
                        lambda *args, **kwargs: pytest.fail("transport should never run"))
    result = engine._dispatch_email(effect, auto)
    assert result.status == "held" and "No message was sent" in result.message
    assert departure._guarded("authority", unavailable).outcome == departure.HOLDS
