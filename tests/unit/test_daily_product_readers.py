"""Personal daily products with synthetic identity and workspace inputs, no grant writes."""
import multiprocessing
from types import SimpleNamespace

import pytest
from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient

from pramanyx.db import registry
from pramanyx.metastore import store as catalogs
from pramanyx.org import context
from pramanyx.pipeline import data_product as dp, runner
from pramanyx.quality import product_release, results
from pramanyx.rbac import resolver, store as roles
from pramanyx.rbac.permissions import Permission
from pramanyx.routers.data_products import create_router
from pramanyx.security.authz import Principal
from pramanyx.workspace import store as workspaces
from pramanyx.workspace.catalog_access import bind_catalog_access
from pramanyx.workspace.context import workspace_scope
from pramanyx.workspace.models import Workspace
from tests.unit.test_phase2_product_release import SPEC, checks, mart as mart


def _inputs(patch, conn, permitted):
    patch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    patch.setenv("PRAMANYX_RBAC_AUTO_BOOTSTRAP", "0")
    patch.setattr(roles, "roles_for_user", lambda org, user: ["viewer" if user == "viewer" else "analyst"])
    workspace = Workspace(id="lab", name="Fixture", connection_ids=[conn])
    patch.setattr(workspaces, "list_workspaces", lambda: [workspace])
    patch.setattr(workspaces, "get_workspace", lambda ws: workspace if ws == "lab" else None)
    patch.setattr(catalogs, "grants_for_workspace", lambda *args, **kwargs: [])

    def grants(*, org_id, securable, source):
        if (org_id, securable, source) != ("default", "workspace:lab", "explicit"):
            return []
        return [SimpleNamespace(privilege="catalog_read", principal="user:" + u) for u in permitted]

    patch.setattr(catalogs, "list_grants", grants)


def _client(user):
    async def identity(request: Request):
        request.state.principal = Principal(user, "default")
        actor = context.set_actor(user)
        principal = context.set_user_id(user)
        try:
            with workspace_scope("lab"):
                yield
        finally:
            context.reset_user_id(principal)
            context.reset_actor(actor)

    app = FastAPI(dependencies=[Depends(identity), Depends(bind_catalog_access)])
    app.include_router(create_router(gate=product_release.gate))
    return TestClient(app)


@pytest.fixture
def readers(mart, monkeypatch):
    (conn, _, product), change = mart
    permitted = {"first", "second", "viewer"}
    _inputs(monkeypatch, conn, permitted)
    return conn, f"/pipelines/{conn}/data-products/{product}", permitted, change


def _build(client, path, revision):
    raw = client.post(path + "/capture", json=SPEC.model_dump())
    assert raw.status_code == 200, raw.text
    body = dict(raw_id=raw.json()["raw_id"], expected_revision=revision)
    return client.post(path + "/rebuild", json=body)


def _publish(client, path):
    response = _build(client, path, 0)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "published", response.text
    return client.get(path).json()


def _paths(path, head):
    return [path.rsplit("/", 1)[0], path, path + "?release_id=" + head["release_id"],
            path + "/history", path + "/snapshots"]


def _refused(client, path, head):
    for endpoint in _paths(path, head):
        reply = client.get(endpoint)
        assert reply.status_code in (403, 404), reply.text
        for private in (head["release_id"], head["raw_id"], head["metric"], head["owner"]):
            assert private not in reply.text


def test_personal_products_do_not_share_pins_history_or_raw_versions(readers):
    _, path, permitted, change = readers
    with _client("first") as first, _client("second") as second, _client("viewer") as viewer:
        one = _publish(first, path)
        assert one["owner"] == "first"
        assert second.get(path).json() is None
        assert second.get(path + "/snapshots").json() == []
        change("UPDATE orders SET paid=25 WHERE id=2")
        two = _publish(second, path)
        assert two["owner"] == "second"
        for reader, own, other, total in ((first, one, two, "30"), (second, two, one, "35")):
            assert own["partitions"][0]["revenue"] == total
            assert reader.get(path).json() == own
            assert reader.get(path, params={"release_id": own["release_id"]}).json() == own
            assert reader.get(path, params={"release_id": other["release_id"]}).status_code == 404
            assert reader.post(path + "/rebuild", json=dict(raw_id=other["raw_id"], expected_revision=1)).status_code == 404
            assert reader.post(path + "/rollback", json=dict(release_id=other["release_id"], expected_revision=1)).status_code == 404
            assert [r["raw_id"] for r in reader.get(path + "/snapshots").json()] == [own["raw_id"]]
            assert [r["release_id"] for r in reader.get(path + "/history").json()] == [own["release_id"]]
        _refused(viewer, path, one)
        permitted.remove("first")
        _refused(first, path, one)
        assert second.get(path).json() == two


def test_personal_reads_and_holds_are_not_cacheable(readers):
    _, path, _, change = readers
    with _client("first") as reader:
        head = _publish(reader, path)
        change("INSERT INTO buyers VALUES ('NULL')")
        hold = _build(reader, path, 1)
        assert hold.json()["status"] == "held"
        assert reader.get(path).json() == head
        for reply in [hold, *(reader.get(p) for p in _paths(path, head))]:
            assert reply.status_code == 200
            assert reply.headers.get("cache-control") == "private, no-store"


def test_workspace_withdrawal_while_reading_dated_totals(readers, monkeypatch):
    _, path, permitted, _ = readers
    with _client("first") as reader:
        head = _publish(reader, path)
        original_hash = dp._digest

        def withdraw(parts):
            value = original_hash(parts)
            permitted.discard("first")
            return value

        monkeypatch.setattr(dp, "_digest", withdraw)
        for endpoint in _paths(path, head)[1:3]:
            permitted.add("first")
            reply = reader.get(endpoint)
            assert "first" not in permitted
            assert reply.status_code in (403, 404)
            assert head["raw_id"] not in reply.text


def test_lost_write_permission_during_quality_recording_never_promotes(readers, monkeypatch):
    _, path, _, change = readers
    with _client("first") as reader:
        head = _publish(reader, path)
        change("UPDATE orders SET paid=1000")
        permissions = resolver.permissions_for
        record = product_release._record

        def withdraw(*args):
            evidence = record(*args)
            monkeypatch.setattr(resolver, "permissions_for",
                                lambda p: permissions(p) - {Permission.RESOURCE_WRITE})
            return evidence

        monkeypatch.setattr(product_release, "_record", withdraw)
        attempt = _build(reader, path, 1)
        assert reader.get(path).json() == head
        assert attempt.status_code == 200 and attempt.json()["status"] == "held"
        assert checks(attempt.json())["quality_access"]["status"] == "unavailable"
        assert reader.post(path + "/capture", json=SPEC.model_dump()).status_code == 403


def test_projection_withdrawal_during_personal_metadata_reads(readers, monkeypatch):
    _, path, _, _ = readers
    with _client("first") as reader:
        head = _publish(reader, path)
        visible = dp._visible
        for endpoint in _paths(path, head):
            with monkeypatch.context() as patch:
                def withdraw(*args):
                    value = visible(*args)
                    patch.setattr(dp, "result_replay_allowed", lambda *_: False)
                    return value

                patch.setattr(dp, "_visible", withdraw)
                response = reader.get(endpoint)
                assert response.status_code == 403
                assert head["raw_id"] not in response.text
        assert reader.get(path).json() == head


def test_late_write_loss_rolls_back_staged_days_and_receipt(readers, monkeypatch):
    _, path, _, change = readers
    with _client("first") as reader:
        head = _publish(reader, path)
        change("UPDATE orders SET paid=700")
        permissions = resolver.permissions_for
        connect = runner._connect
        staged = []

        def withdraw():
            staged.append(True)
            monkeypatch.setattr(resolver, "permissions_for",
                                lambda p: permissions(p) - {Permission.RESOURCE_WRITE})
            return 0

        def instrument(**kwargs):
            db = connect(**kwargs)
            db.create_function("lose_write", 0, withdraw)
            db.execute("""CREATE TEMP TRIGGER revoke AFTER INSERT ON product_releases
                          WHEN NEW.published_revision=2 BEGIN SELECT lose_write(); END""")
            return db

        monkeypatch.setattr(runner, "_connect", instrument)
        assert _build(reader, path, 1).status_code == 403
        assert staged == [True]
        assert reader.get(path).json() == head
        assert len(reader.get(path + "/history").json()) == 1
        with runner.store() as db:
            assert db.execute("SELECT COUNT(*) FROM product_days").fetchone() == (1,)


def _restart(conn, path, registry_path, quality_path, first, second, attempts):
    from pramanyx.agent.bootstrap import register_agent_plugins

    register_agent_plugins()
    registry.REGISTRY_DB = registry_path
    results._DB_PATH = quality_path
    with pytest.MonkeyPatch.context() as patch:
        _inputs(patch, conn, {"second", "viewer"})
        with _client("first") as revoked, _client("viewer") as viewer, _client("second") as allowed:
            _refused(revoked, path, first)
            _refused(viewer, path, second)
            assert allowed.get(path).json() == second
            assert allowed.get(path, params={"release_id": second["release_id"]}).json() == second
            assert allowed.get(path, params={"release_id": first["release_id"]}).status_code == 404
            assert allowed.get(path + "/history").json() == attempts
            for held in attempts[:2]:
                assert allowed.get(path, params={"release_id": held["release_id"]}).status_code == 404
            proof = {r.id for r in results.results_for_run(second["release_id"])}
            assert proof and proof == {c["check_id"] for c in checks(second).values()}


def test_failed_then_unavailable_rebuild_keeps_dated_head_across_process_restart(readers, monkeypatch):
    conn, path, permitted, change = readers
    with _client("first") as first, _client("second") as second:
        one = _publish(first, path)
        change("UPDATE orders SET paid=25 WHERE id=2")
        two = _publish(second, path)
        change("UPDATE orders SET id=NULL, paid=900 WHERE id=2")
        failed = _build(second, path, 1).json()
        assert failed["status"] == "held" and checks(failed)["quality_fact_key"]["status"] == "fail"
        assert second.get(path).json() == two
        with monkeypatch.context() as patch:
            patch.setattr(product_release, "gate_user_sql", lambda *_: "denied")
            unavailable = second.post(path + "/rebuild", json={
                "raw_id": failed["raw_id"], "expected_revision": 1,
            }).json()
        assert unavailable["status"] == "held"
        assert checks(unavailable)["quality_fact_key"]["status"] == "unavailable"
        assert first.get(path).json() == one
        assert second.get(path).json() == two
        attempts = second.get(path + "/history").json()
        assert attempts[:2] == [unavailable, failed] and len(attempts) == 3
        permitted.remove("first")
        _refused(first, path, one)
    child = multiprocessing.get_context("spawn").Process(
        target=_restart, args=(conn, path, registry.REGISTRY_DB, results._DB_PATH, one, two, attempts))
    child.start()
    try:
        child.join(45)
        assert child.exitcode == 0
    finally:
        if child.is_alive():
            child.terminate()
            child.join()
        child.close()
