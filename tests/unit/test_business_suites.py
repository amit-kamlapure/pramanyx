from contextlib import closing
from dataclasses import replace

import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from pramanyx.evals import benchmark_history as history
from pramanyx.evals import business_suites as suites
from pramanyx.evals import store
from pramanyx.routers import business_suites as routes
from pramanyx.routers import profiles

CSV = "id,kind,value,expected\nprivate,case,1,0\nB,exception,4,1"


@pytest.fixture
def reader(monkeypatch, tmp_path):
    monkeypatch.setenv("PRAMANYX_SECRET_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(store, "_DB_PATH", tmp_path / "evals.db")
    return history.Access(("org", "ws", "user:owner", "policy"), True)


def create(reader):
    return suites.create(reader, suites.Create(name="Shipment", source="Orders",
                         csv_text=CSV, baseline=8, approved=True))


def act(reader, state, action, **fields):
    if action in ("approve", "release"):
        fields.setdefault("revision", state["runs"][-1]["revision"])
    change = suites.Change(head=state["head"], command=dict(action=action, **fields))
    return suites.load(reader, state["id"]).change(change)


def promote(reader, state, threshold):
    shadow = act(reader, state, "shadow", threshold=threshold)
    approved = act(reader, shadow, "approve")
    return act(reader, approved, "release")


def test_revision_approval_and_restore(reader, monkeypatch):
    state = create(reader)
    shadow = act(reader, state, "shadow", threshold=4)
    assert shadow["runs"][0]["score"] == dict(correct=2, prior=1, total=2, missed=0, predictions=[0, 1])
    assert act(reader, shadow, "try", value=4)["result"] == 0
    with pytest.raises(HTTPException, match="approval"):
        act(reader, shadow, "release")
    with pytest.raises(HTTPException, match="Stale"):
        act(reader, shadow, "approve", revision="0"*64)
    duplicate = suites.load(reader, state["id"])
    approved = act(reader, shadow, "approve")
    with pytest.raises(HTTPException, match="Stale"):
        duplicate.change(suites.Change(head=shadow["head"], command=dict(
            action="approve", revision=shadow["runs"][0]["revision"])))
    with monkeypatch.context() as m:
        m.setattr(suites, "CODE", "changed")
        with pytest.raises(HTTPException, match="Stale"):
            act(reader, approved, "release")
    released = act(reader, approved, "release")
    assert act(reader, released, "try", value=4)["result"] == 1
    restored = act(reader, released, "breach", revision=released["active"]["revision"])
    assert restored["active"] == state["active"]
    assert act(reader, restored, "try", value=4)["result"] == 0
    assert restored["log"][-1]["restored"] == state["active"]["revision"]
    with pytest.raises(HTTPException, match="Stale"):
        act(reader, approved, "release")


def test_revoke_blocks_history_pending_and_active(reader):
    first = promote(reader, create(reader), 4)
    next_version = act(reader, first, "append", source="Exceptions", approved=True,
                       csv_text="id,kind,value,expected\nsecret,exception,3,1")
    shadow = act(reader, next_version, "shadow", threshold=3)
    approved = act(reader, shadow, "approve")
    revoked = act(reader, approved, "revoke", grant=5)
    assert revoked["versions"] == [dict(grants=[1], blocked=False), dict(grants=[1, 5], blocked=True)]
    assert revoked["active"] == first["active"]
    assert "secret" not in str(revoked) and "score" not in revoked["runs"][1]
    assert not revoked["runs"][0]["blocked"]
    with pytest.raises(HTTPException, match="Stale"):
        act(reader, approved, "release")
    with pytest.raises(HTTPException, match="Stale"):
        act(reader, revoked, "release")
    with pytest.raises(HTTPException, match="blocked"):
        act(reader, revoked, "shadow", threshold=2)
    stopped = act(reader, revoked, "revoke", grant=1)
    assert stopped["active"]["number"] == 0 and "private" not in str(stopped)
    assert "private" not in str(suites.load(reader, stopped["id"]).view())


def test_restore_previous_promoted_revision(reader):
    first = promote(reader, create(reader), 4)
    second = promote(reader, act(reader, first, "append", source="Exceptions", approved=True,
                     csv_text="id,kind,value,expected\nC,case,3,1"), 3)
    assert act(reader, second, "breach", revision=second["active"]["revision"])["active"] == first["active"]


def test_regression_expiry_and_supersession(reader, monkeypatch):
    state = act(reader, create(reader), "shadow", threshold=0)
    assert "Case regression." in state["runs"][0]["reasons"]
    with pytest.raises(HTTPException, match="vetoed"):
        act(reader, state, "approve")
    shadow = act(reader, state, "shadow", threshold=4)
    approved = act(reader, shadow, "approve")
    with monkeypatch.context() as m:
        m.setattr(suites.time, "time", lambda: approved["runs"][-1]["expires"])
        with pytest.raises(HTTPException, match="Stale"):
            act(reader, approved, "release")
    fresh = act(reader, approved, "shadow", threshold=3)
    with pytest.raises(HTTPException, match="Stale"):
        act(reader, fresh, "release", revision=approved["runs"][-1]["revision"])


def test_scope_encryption_and_integrity(reader):
    state = create(reader)
    assert suites.index(reader)["suites"][0]["id"] == state["id"]
    for i in range(4):
        scope = list(reader.scope)
        scope[i] += "other"
        other = replace(reader, scope=tuple(scope))
        assert suites.index(other)["suites"] == []
        with pytest.raises(HTTPException, match="unavailable"):
            suites.load(other, state["id"])
    with closing(store._connect()) as db:
        assert "private" not in db.execute("SELECT evidence FROM eval_benchmark_reports").fetchone()[0]
        db.execute("UPDATE eval_benchmark_reports SET evidence='changed'")
        db.commit()
    with pytest.raises(HTTPException, match="integrity"):
        suites.load(reader, state["id"])


def test_admin_profile_and_invalid_grants(reader, monkeypatch):
    app = FastAPI()
    app.include_router(routes.router)
    client = TestClient(app)
    url = "/ai-factory/business-suites"
    monkeypatch.setattr(history, "access", lambda request: reader)
    monkeypatch.setattr(profiles, "allowed_tools", lambda request: [])
    assert client.get(url).status_code == 403
    monkeypatch.setattr(profiles, "allowed_tools", lambda request: ["ai-factory"])
    body = dict(name="Ship", baseline=4, source="Orders", approved=True, csv_text=CSV)
    assert client.post(url, json={**body, "approved": False}).status_code == 422
    for bad in ("nan", "inf", "unreviewed"):
        assert client.post(url, json={**body, "csv_text": CSV.replace(",4,", f",{bad},")}).status_code == 422
    assert client.post(url, json=body).status_code == 200
    monkeypatch.setattr(history, "access", lambda request: replace(reader, traces=False))
    assert client.post(url, json=body).status_code == 403
