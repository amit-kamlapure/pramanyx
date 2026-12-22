"""Marketplace planner, isolated trials and installed Fabric workflows."""

from contextlib import nullcontext
import json
import sqlite3
from uuid import uuid4

from cryptography.fernet import Fernet
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
import pytest

from pramanyx.connectors import bundles, extensions
from pramanyx.pipeline import fabric
from pramanyx.routers import fabric as reviews
from pramanyx.routers import marketplace as market
from pramanyx.workspace.context import workspace_scope


@pytest.fixture
def session(monkeypatch):
    monkeypatch.setenv("PRAMANYX_SECRET_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(
        reviews, "pipeline_scope", lambda *a, **kw: market.current_workspace_id()
    )
    monkeypatch.setattr(reviews, "source_visible", lambda *a: True)
    monkeypatch.setattr(market, "get_conn_type", lambda conn: "sqlite")
    monkeypatch.setattr(reviews, "get_conn_type", lambda conn: "sqlite")
    with sqlite3.connect(":memory:") as db:
        db.execute(
            "CREATE TABLE suppliers(SupplierID INTEGER, home_region TEXT, secret TEXT)"
        )
        db.execute("INSERT INTO suppliers VALUES(7, 'West', 'hidden')")

        class Handle:
            def table_info(self, table):
                assert table == "suppliers"
                return db.execute("PRAGMA table_info(suppliers)").fetchall()

        monkeypatch.setattr(reviews, "open_source", lambda conn: nullcontext(Handle()))
        monkeypatch.setattr(
            reviews,
            "read_source",
            lambda h, conn, sql, limit, params: db.execute(sql, params).fetchall(),
        )
        with workspace_scope("author"):
            yield Request({"type": "http", "headers": []}), uuid4().hex, db
    db.close()


def generated(request, owner):
    goal = market.Goal(
        conn_id="db", table="main.suppliers", subject="Supplier", field="Home region"
    )
    result = market.generate(goal, request, owner)
    mapping = result["manifest"]
    assert (mapping.key, mapping.column) == ("SupplierID", "home_region")
    return market.Trial(
        document=mapping.model_dump_json(),
        conn_id="db",
        external_id="7",
        name="Private review",
        fingerprint=result["fingerprint"],
        portable=False,
    )


def _tested(request, owner, trial):
    result = market.trial(trial, request, owner)
    assert len(result["checks"]) == 3 and "West" not in str(result)
    return market.Approval(**trial.model_dump(), ticket=result["ticket"], confirm=True)


def package(request, owner):
    source = market.approve(
        _tested(request, owner, generated(request, owner)), request, owner
    )
    body = market.Recipe(
        revision=1,
        equals="West",
        clear="East",
        app=bundles.ReviewApp(
            title="Region", guidance="Check address", layout="decision"
        ),
    )
    result = market.export_package(source["id"], body, request, owner)
    text = result["package"].model_dump_json()
    assert all(
        key not in text
        for key in [
            "conn_id",
            "external_id",
            "scope",
            "administrator",
            "ticket",
            "Private review",
        ]
    )
    return market.Trial(
        document=text,
        conn_id="db",
        external_id="7",
        name="Destination",
        fingerprint=result["fingerprint"],
        portable=True,
    )


def test_isolation_replay_and_scoping(session):
    request, owner, db = session
    trial = generated(request, owner)
    grant = _tested(request, owner, trial)
    assert not market.catalog(request, owner)["installed"]
    with pytest.raises(HTTPException, match="administrator"):
        market.install(
            "new",
            market.Grant(**trial.model_dump(exclude={"portable"}), revision=0),
            request,
            owner,
        )
    with workspace_scope("second"), pytest.raises(HTTPException, match="Grant changed"):
        market.approve(grant, request, owner)
    with pytest.raises(HTTPException, match="Grant changed"):
        market.approve(grant, request, "other")
    for changes in (
        dict(name="new"),
        dict(external_id="8"),
        dict(ticket="bogus"),
        dict(confirm=False),
    ):
        with pytest.raises(HTTPException):
            market.approve(grant.model_copy(update=changes), request, owner)
    db.execute("UPDATE suppliers SET home_region='East'")
    with pytest.raises(HTTPException, match="source changed"):
        market.approve(grant, request, owner)
    assert not market.catalog(request, owner)["installed"]
    approved = _tested(request, owner, trial)
    saved = market.approve(approved, request, owner)
    assert saved["approval"]
    with pytest.raises(HTTPException, match="changed"):
        market.approve(approved, request, owner)


def test_requires_admin(session, monkeypatch):
    from pramanyx.rbac import resolver
    from pramanyx.security import authz

    request, owner, _ = session
    approval = _tested(request, owner, generated(request, owner))
    api = FastAPI()
    api.include_router(market.router)
    api.dependency_overrides[market.connection_owner_guard] = lambda: None
    api.dependency_overrides[reviews.review_session] = lambda: owner
    api.dependency_overrides[market.reserve] = lambda: None
    monkeypatch.setattr(authz, "get_principal", lambda req: object())
    monkeypatch.setattr(resolver, "maybe_bootstrap_owner", lambda p: None)
    monkeypatch.setattr(
        resolver,
        "has_permission",
        lambda p, perm: perm != market.Permission.ADMIN_MANAGE_ORG,
    )
    reply = TestClient(api).post("/marketplace/approve", json=approval.model_dump())
    assert reply.status_code == 403
    assert reply.json()["detail"]["permission"] == "admin.manage_org"


def test_visibility_duplicates_and_unstable_read(session, monkeypatch):
    request, owner, db = session
    trial = generated(request, owner)
    with monkeypatch.context() as scope:
        scope.setattr(reviews, "source_visible", lambda c, s: s.get("key") != "home_region")
        with pytest.raises(HTTPException, match="visible match"):
            generated(request, owner)
    with monkeypatch.context() as scope:
        values = iter(["West", "East"])
        scope.setattr(reviews, "read_source", lambda *a, **kw: [("7", next(values))])
        with pytest.raises(HTTPException, match="changed between reads"):
            market.trial(trial, request, owner)
    db.execute("INSERT INTO suppliers VALUES(7, 'West', 'other')")
    with pytest.raises(HTTPException, match="one key"):
        market.trial(trial, request, owner)
    assert not market.catalog(request, owner)["installed"]


def test_portable_workflow(session, monkeypatch):
    request, author, db = session
    trial = package(request, author)
    source = _tested(request, author, trial)
    owner = uuid4().hex
    with workspace_scope("destination"):
        with pytest.raises(HTTPException, match="Grant changed"):
            market.approve(source, request, owner)
        grant = _tested(request, owner, trial)
        saved = market.approve(grant, request, owner)
        key = saved["id"]
        with pytest.raises(HTTPException, match="Already installed"):
            market.approve(grant, request, owner)
        view = reviews.review(key, request, None, owner)
        assert view["rule"] == {"Home region": "West"}
        assert saved["bundle"]["decision"] == "Review required"
        assert all(c["passed"] for c in saved["bundle"]["evaluation"])
        assert not fabric.history(author, key)
        run = market.WorkflowRun(revision=3, conn_id="db")
        with pytest.raises(HTTPException, match="granted connection"):
            market.run_package(
                key, run.model_copy(update={"conn_id": "other"}), request, owner
            )
        db.execute("UPDATE suppliers SET home_region='East'")
        changed = market.run_package(key, run, request, owner)["bundle"]
        assert changed["runs"] == [4] and changed["decision"] == "Conditions not met"
        with pytest.raises(HTTPException, match="changed"):
            market.run_package(key, run, request, owner)
        monkeypatch.setattr(reviews, "source_visible", lambda *a: False)
        assert not market.catalog(request, owner)["installed"]
        with pytest.raises(HTTPException, match="withheld"):
            market.run_package(
                key, market.WorkflowRun(revision=4, conn_id="db"), request, owner
            )
        market.revoke(key, market.Revocation(revision=4), owner)
        with pytest.raises(HTTPException, match="withdrawn"):
            market.run_package(key, run, request, owner)


def test_untrusted_package(session):
    request, owner, _ = session
    raw = json.loads(package(request, owner).document)
    for edit in [
        dict(conn_id="remote"),
        dict(workflow="write"),
        dict(approval=True),
        dict(app=dict(raw["app"], script="external")),
        dict(equals="South"),
        dict(connector=dict(raw["connector"], sql="SELECT 1")),
    ]:
        with pytest.raises(HTTPException):
            market.inspect_package(
                market.PackageDocument(document=json.dumps(raw | edit)), owner
            )
    with pytest.raises(ValueError, match="Ambiguous"):
        extensions.propose(
            "sqlite",
            "main.things",
            ["ID", "thing_name", "ThingName"],
            "Thing",
            "Thing name",
        )
