"""Synthetic signed requests through the product API. No lifespan, warehouse or external service."""
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from pramanyx.db import registry
from pramanyx.identity import provisioning
from pramanyx.kernel import lifecycle
from pramanyx.kernel.ledger import Ledger
from pramanyx.metastore import store as grants
from pramanyx.ontology import overrides, release, release_journal, release_owner
from pramanyx.ontology.edit_lock import exclusive
from pramanyx.org.context import using_org
from pramanyx.rbac import directory, groups, offboarding, store as roles
from pramanyx.rbac.permissions import Permission
from pramanyx.rbac.policy import required_permission
from pramanyx.workspace import store as workspaces

ORG = "release-lab"
ADMIN = "admin@example.invalid"
ANA = "ana@example.invalid"
BO = "bo@example.invalid"
CONN, SCHEMA = registry.BUILTIN_ID, "main"
URL = "/ontology/release"
POST = URL + "/owner"
PARAMS = {"connection_id": CONN, "schema_name": SCHEMA}


def _headers(user=ADMIN, ws="team", org=ORG):
    return {"X-Pramanyx-Org": org, "X-Pramanyx-User": user, "X-Pramanyx-Workspace": ws}


def _setup(ws="team"):
    workspaces.create_workspace("Team", [CONN], workspace_id=ws)
    roles.assign_role(ORG, ADMIN, "owner")
    roles.assign_role(ORG, ANA, "analyst")
    grants.add_grant("user:" + ANA, "workspace:" + ws, "catalog_read")
    directory.apply_import(ORG, f"email,name\n{BO},Bo\n")
    groups.upsert_group(ORG, "sales", "Sales")
    groups.add_member(ORG, "sales", "user:" + BO)
    grants.add_grant("group:sales", "workspace:" + ws, "catalog_read")


@pytest.fixture
def api(tmp_path, monkeypatch):
    from pramanyx.api import app

    for module in (workspaces, roles, grants):
        monkeypatch.setattr(module, "_DB_PATH", tmp_path / (module.__name__ + ".db"))
    monkeypatch.setattr(registry, "REGISTRY_DB", tmp_path / "registry.db")
    for name in ("_ROOT", "_SEED_ROOT", "_DRAFT_ROOT"):
        monkeypatch.setattr(overrides, name, tmp_path / name)
    monkeypatch.setenv("PRAMANYX_SYSTEM_DB", str(tmp_path / "ledger.db"))
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    monkeypatch.setenv("PRAMANYX_IDENTITY_FROM_PROXY", "1")
    monkeypatch.setenv("PRAMANYX_RBAC_DEFAULT_ROLE", "viewer")
    monkeypatch.setenv("PRAMANYX_RBAC_AUTO_BOOTSTRAP", "0")
    for key in ("PRAMANYX_SCIM_REQUIRED", "PRAMANYX_SCIM_TOKEN", "PRAMANYX_DEPLOYMENT_ORG", "PRAMANYX_OIDC_ISSUER"):
        monkeypatch.delenv(key, raising=False)
    with using_org(ORG):
        _setup()
        release.ensure_first_release(CONN, SCHEMA)
        client = TestClient(app)
        yield client
        client.close()


def _review(api, **kwargs):
    response = api.get(URL, params=PARAMS, headers=_headers(**kwargs))
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    return response.json()


def _body(state, user=ANA):
    return {"owner_id": user, "release_id": state["release_id"], "version": state["version"]}


def _assign(api, body, params=PARAMS, **kwargs):
    return api.post(POST, params=params, headers=_headers(**kwargs), json=body)


def test_handoffs_survive_reopen_without_changing_history_or_permissions(api, monkeypatch):
    ledger = Ledger.default()
    key = release._key(CONN, SCHEMA)
    original = ledger.artifact_versions(key)
    access = (grants.list_grants(), roles.list_assignments(ORG))
    first = _review(api)
    state = first["ownership"]
    assert state["may_assign"] and state["release_id"] == first["published"]["id"]
    assert first["published"]["by"] == "" and state["current_owner"] is None and not state["handoffs"]
    request = _body(state)
    assigned = _assign(api, request)
    assert assigned.status_code == 200, assigned.text
    result = assigned.json()
    assert result["current_owner"] == ANA and result["version"] != state["version"]
    assert _assign(api, request).json() == _assign(api, _body(result)).json() == result
    assert _assign(api, _body(state, BO)).status_code == 409
    second = _assign(api, _body(result, BO)).json()
    assert second["current_owner"] == BO and second["version"] != result["version"]
    assert _assign(api, request).status_code == 409
    reopened = Ledger(ledger.path)
    monkeypatch.setattr(Ledger, "default", staticmethod(lambda: reopened))
    latest = _review(api)
    assert latest.pop("ownership") == second
    first.pop("ownership")
    assert latest == first and reopened.artifact_versions(key) == original
    assert (grants.list_grants(), roles.list_assignments(ORG)) == access
    reader = _review(api, user=BO)["ownership"]
    assert reader == {**second, "may_assign": False}
    assert [(h["from_owner"], h["to_owner"], h["by"]) for h in reader["handoffs"]] == [
        (ANA, BO, ADMIN), (None, ANA, ADMIN)]
    assert all(h["at"] for h in reader["handoffs"])
    assert _assign(api, _body(reader), user=BO).status_code == 403


def test_only_signed_admin_can_assign_and_cannot_forge_evidence(api, monkeypatch):
    assert required_permission("POST", POST) == Permission.ADMIN_MANAGE_ORG
    body = _body(_review(api)["ownership"])
    assert _assign(api, body, user=ANA).status_code == 403
    assert _assign(api, dict(body, by=ADMIN)).status_code == 422
    assert _assign(api, dict(body, version="wrong")).status_code == 409
    assert _assign(api, dict(body, release_id="fixture/main@0")).status_code == 409
    for user in ("anonymous", "service:bot", "agent:test"):
        roles.assign_role(ORG, user, "owner")
        assert _assign(api, body, user=user).status_code == 403
    assert api.post(POST, params=PARAMS, json=body).status_code == 401
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "0")
    assert _assign(api, body).status_code == 403
    assert not _review(api)["ownership"]["may_assign"]
    assert not Ledger.default().artifacts_of_kind(release_owner.KIND)


def test_membership_and_catalog_access_are_both_required_and_rechecked(api):
    state = _review(api)["ownership"]
    roles.assign_role("foreign", "elsewhere", "owner")
    roles.assign_role(ORG, "no-access", "viewer")
    assert _assign(api, _body(state, "no-access")).status_code == 422
    for target in ["elsewhere", "grant-only", "*", "anonymous", "group:sales", "service:bot", "agent:test"]:
        grants.add_grant("user:" + target, "workspace:team", "catalog_read")
        assert _assign(api, _body(state, target)).status_code == 422
    assert groups.remove_member(ORG, "sales", "user:" + BO)
    assert _assign(api, _body(state, BO)).status_code == 422
    assert api.get(URL, headers=_headers(BO), params=PARAMS).status_code == 403
    assert _assign(api, _body(state)).status_code == 200
    assert grants.revoke_grant("user:" + ANA, "workspace:team", "catalog_read")
    assert _assign(api, _body(state)).status_code == 422
    assert api.get(URL, headers=_headers(ANA), params=PARAMS).status_code == 403
    kept = _review(api)["ownership"]
    assert kept["current_owner"] == ANA and len(kept["handoffs"]) == 1


def test_suspended_or_departed_people_are_ineligible_despite_old_grants(api, monkeypatch):
    state = _review(api)["ownership"]
    roles.assign_role(ORG, BO, "viewer")
    directory.apply_import(ORG, f"email,name\n{ANA},Ana\n")
    assert not directory.person(ORG, BO).active
    assert _assign(api, _body(state, BO)).status_code == 422
    monkeypatch.setattr(offboarding, "disabled", lambda org, user: user == ANA)
    assert _assign(api, _body(state)).status_code == 422
    assert _review(api)["ownership"] == state


def test_managed_identity_must_have_signed_in_and_still_be_active(api, monkeypatch):
    from types import SimpleNamespace
    import time

    state = _review(api)["ownership"]
    monkeypatch.setenv("PRAMANYX_SCIM_REQUIRED", "1")
    monkeypatch.setenv("PRAMANYX_DEPLOYMENT_ORG", ORG)
    now = int(time.time())
    monkeypatch.setattr(provisioning, "time", SimpleNamespace(time=lambda: now - 5))
    for user in (ADMIN, ANA):
        provisioning.save(ORG, {"email": user, "active": True})
    assert provisioning.allowed(ORG, ADMIN, now, "subject-admin")
    assert _assign(api, _body(state)).status_code == 422
    assert provisioning.allowed(ORG, ANA, now, "subject-ana")
    assert _assign(api, _body(state)).status_code == 200
    previous = provisioning.search(ORG, "username", ANA, 0, 1)[1][0]
    provisioning.save(ORG, {"email": ANA, "active": False}, previous)
    assert _assign(api, _body(state)).status_code == 422


def test_workspace_scope_and_tenant_cannot_be_swapped(api):
    state = _review(api)["ownership"]
    body = _body(state)
    workspaces.create_workspace("No catalog", [], workspace_id="empty")
    workspaces.create_workspace("Also visible", [CONN], workspace_id="second")
    grants.add_grant("user:" + ANA, "workspace:second", "catalog_read")
    assert _assign(api, body, ws="").status_code == 403
    assert _assign(api, body, ws="empty").status_code == 404
    assert _assign(api, body, ws="second").status_code == 409
    assert _assign(api, body, params=dict(PARAMS, workspace_id="second")).status_code == 400
    assert _assign(api, body, params=[*PARAMS.items(), ("connection_id", CONN)]).status_code == 400
    assert _assign(api, body, params=dict(PARAMS, schema_name="missing")).status_code == 409
    release.ensure_first_release(CONN, "other")
    assert _assign(api, body, params=dict(PARAMS, schema_name="other")).status_code == 409
    assert _assign(api, body).status_code == 200
    with using_org("other"):
        workspaces.create_workspace("Other", [CONN], workspace_id="foreign")
        roles.assign_role("other", ADMIN, "owner")
        roles.assign_role("other", ANA, "owner")
        release.ensure_first_release(CONN, SCHEMA)
        assert _assign(api, body, org="other", ws="foreign").status_code == 409
        assert _assign(api, body, org="other").status_code == 403
        other = _review(api, org="other", ws="foreign")["ownership"]
        assert other["current_owner"] is None and other["version"] != state["version"]
    assert _review(api)["ownership"]["current_owner"] == ANA


def test_owner_never_rolls_forward_or_changes_the_original_publisher(api):
    first = _review(api)["ownership"]
    assigned = _assign(api, _body(first)).json()
    release._record(CONN, SCHEMA, by="original", note="Published", changes=[])
    assert _assign(api, _body(assigned, BO)).status_code == 409
    next_release = _review(api)
    assert next_release["published"]["by"] == "original"
    current = next_release["ownership"]
    assert current["current_owner"] is None and current["handoffs"] == []
    assert _assign(api, _body(current, BO)).status_code == 200
    assert _review(api)["published"] == next_release["published"]
    assert len(Ledger.default().artifacts_of_kind(release_owner.KIND)) == 2


def test_interrupted_publication_and_nonpublished_head_cannot_be_assigned(api):
    state = _review(api)["ownership"]
    with exclusive(CONN, SCHEMA):
        release_journal.write(CONN, SCHEMA, dict(connection=CONN, schema=SCHEMA, phase="applying",
                                                 rows=[], id="pending", by=ADMIN, at="now", previous=state["release_id"],
                                                 before=[]))
    assert not _review(api)["ownership"]["may_assign"]
    assert _assign(api, _body(state)).status_code == 409
    release_journal.finish(CONN, SCHEMA)
    lifecycle.record(release.KIND, release._key(CONN, SCHEMA), {}, "archived", conn_id=CONN)
    assert _assign(api, _body(state)).status_code == 409
    assert not Ledger.default().artifacts_of_kind(release_owner.KIND)


def test_competing_assignments_only_one_commits(api):
    state = _review(api)["ownership"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda user: _assign(api, _body(state, user)), (ANA, BO)))
    assert sorted(r.status_code for r in results) == [200, 409]
    assert len(_review(api)["ownership"]["handoffs"]) == 1


def test_release_changes_at_commit_fail_closed(api, monkeypatch):
    state = _review(api)["ownership"]
    ledger = Ledger.default()
    write = ledger.artifact_write

    def publish_first(kind, *args, **kwargs):
        if kind == release_owner.KIND:
            release._record(CONN, SCHEMA, by=BO, note="New release", changes=[])
        return write(kind, *args, **kwargs)

    monkeypatch.setattr(ledger, "artifact_write", publish_first)
    assert _assign(api, _body(state)).status_code == 409
    assert not ledger.artifacts_of_kind(release_owner.KIND)


def test_generic_lifecycle_and_export_cannot_bypass_owner_api(api):
    state = _review(api)["ownership"]
    assert _assign(api, _body(state)).status_code == 200
    row, = Ledger.default().artifacts_of_kind(release_owner.KIND)
    for action in ("publish", "revert"):
        params = {"natural_key": row["natural_key"], "version": 1, "to_version": 1}
        response = api.post(f"/lifecycle/{release_owner.KIND}/{action}", headers=_headers(ANA), params=params)
        assert response.status_code == 409, response.text
    exported = api.get("/ledger/v1/export", headers=_headers(), params={"kinds": release_owner.KIND})
    assert exported.status_code == 200 and not exported.text
    assert len(_review(api)["ownership"]["handoffs"]) == 1


def test_no_release_means_no_appointment_and_no_implicit_publication(api):
    params = dict(PARAMS, schema_name="empty")
    data = api.get(URL, headers=_headers(), params=params).json()
    assert data["published"] is None
    assert data["ownership"] == dict(release_id="", current_owner=None, may_assign=False, version="", handoffs=[])
    assert _assign(api, _body(_review(api)["ownership"]), params=params).status_code == 409
    assert release.current(CONN, "empty") is None


def test_failed_audit_append_cannot_change_the_owner(api, monkeypatch):
    state = _assign(api, _body(_review(api)["ownership"])).json()
    ledger = Ledger.default()
    write = ledger.artifact_write

    def unavailable(kind, *args, **kwargs):
        if kind == release_owner.KIND:
            raise OSError("private storage detail")
        return write(kind, *args, **kwargs)

    monkeypatch.setattr(ledger, "artifact_write", unavailable)
    response = _assign(api, _body(state, BO))
    assert response.status_code == 503 and "private storage detail" not in response.text
    assert _review(api)["ownership"] == state


def test_agent_keeps_release_review_without_appointment_details_or_write_authority(api):
    from pramanyx.rbac.agent_gate import AGENT_HEADER, AGENT_MARK

    data = _review(api)
    body = _body(data.pop("ownership"))
    assert _assign(api, body).status_code == 200
    headers = {**_headers(), AGENT_HEADER: AGENT_MARK}
    response = api.get(URL, headers=headers, params=PARAMS)
    assert response.status_code == 200, response.text
    review = response.json()
    assert review.pop("ownership") == dict(release_id=body["release_id"], may_assign=False,
                                           current_owner=None, version="", handoffs=[])
    assert review == data
    assert api.post(POST, headers=headers, params=PARAMS, json=body).status_code == 403


def test_duplicate_scope_and_replay_recheck_admin_identity(api):
    body = _body(_review(api)["ownership"])
    assert _assign(api, body).status_code == 200
    for field, value in [("connection_id", CONN), ("schema_name", SCHEMA), ("workspace_id", "team")]:
        params = [*PARAMS.items(), (field, value)] if field in PARAMS else [
            *PARAMS.items(), (field, value), (field, value)]
        assert api.get(URL, headers=_headers(), params=params).status_code == 400
        assert _assign(api, body, params=params).status_code == 400
    for name, value in _headers().items():
        headers = [*_headers().items(), (name, value)]
        assert api.post(POST, headers=headers, params=PARAMS, json=body).status_code == 400
    roles.assign_role(ORG, BO, "owner")
    assert _assign(api, body, user=BO).status_code == 409
    assert roles.revoke_role(ORG, ADMIN, "owner")
    assert _assign(api, body).status_code == 403
    assert len(_review(api, user=BO)["ownership"]["handoffs"]) == 1
