"""Exercise the actual Record gates, identity-scoped policy, ledger and private routes in process."""
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from pramanyx.db import registry
from pramanyx.kernel.ledger import Ledger
from pramanyx.org import context
from pramanyx.rbac import directory, groups, row_policy, store
from pramanyx.record import buzz
from pramanyx.routers import profiles, record
from pramanyx.secretvault import is_encrypted
from pramanyx.security.authz import Principal, require_identity_enabled
from pramanyx.workspace.context import workspace_scope
from pramanyx.workspace.store import create_workspace

ROOT = "/record/private-channels/orders"
ANA, SAM, LEE, KIM = ("user:" + name + "@example.org" for name in ("ana", "sam", "lee", "kim"))


def setup_org(org):
    with context.using_org(org):
        directory.apply_import(org, "email,name\nana@example.org,Ana\nsam@example.org,Sam\n"
                               "lee@example.org,Lee\nkim@example.org,Kim\nunknown@example.org,Unknown")
        for who in (ANA, SAM, LEE, KIM):
            store.assign_role(org, who[5:], "analyst")
        return create_workspace("Shop", ["orders", "sales"]).id


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    monkeypatch.setenv("PRAMANYX_RBAC_AUTO_BOOTSTRAP", "0")
    monkeypatch.delenv("PRAMANYX_SCIM_TOKEN", raising=False)
    monkeypatch.delenv("PRAMANYX_SCIM_REQUIRED", raising=False)
    monkeypatch.delenv("PRAMANYX_DEPLOYMENT_ORG", raising=False)
    monkeypatch.setattr(registry, "list_connections", lambda: [{"id": c} for c in ("orders", "sales", "hidden")])
    monkeypatch.setattr(registry, "get_connection_org", lambda c: None)
    monkeypatch.setattr(registry, "is_registered", lambda c: True)
    org = uuid4().hex
    workspace = setup_org(org)
    app = FastAPI()
    app.include_router(record.router)

    @app.middleware("http")
    async def identity(request, call_next):
        user = request.headers.get("who", ANA)[5:]
        tenant = request.headers.get("org", org)
        with context.using_org(tenant), workspace_scope(request.headers.get("workspace", workspace)):
            if require_identity_enabled():
                request.state.principal = Principal(user_id=user, org_id=tenant)
            actor = context.set_actor(user)
            token = context.set_user_id(user if require_identity_enabled() else "")
            try:
                return await call_next(request)
            finally:
                context.reset_user_id(token)
                context.reset_actor(actor)

    with TestClient(app) as client:
        client.org = org
        yield client


def start(api, *members, who=ANA, title=""):
    response = api.post(ROOT, headers={"who": who}, json={"members": members, "title": title})
    assert response.status_code == 200, response.text
    return ROOT + "/" + response.json()["id"]


def test_direct_reuse_reader_preview_replies_and_reactions(api, monkeypatch):
    signals = []
    monkeypatch.setattr(buzz, "changed", signals.append)
    path = start(api, SAM, title="Ignore this alias")
    assert start(api, ANA, who=SAM) == start(api, SAM, ANA, SAM) == path
    private_id = path.split("/")[-1]
    ana = api.get(path).json()
    assert ana["mission"] == private_id
    assert ana["channels"] == [{"id": private_id, "name": "General", "muted": False,
                                "saved": [], "following": [], "read_through": ""}]
    assert ana["by"] == ANA and ana["members"] == [ANA, SAM]
    message = dict(audience=ana["audience"], kind="message", text="Private forecast")
    assert api.post(path, json=message).json() == {"saved": True}
    sam = {"who": SAM}
    other = api.get(path, headers=sam).json()
    assert other["reader"] != ana["reader"] and other["audience"] != ana["audience"]
    root, = other["posts"]
    assert root["sender"] == ANA and root["text"] == message["text"]
    assert message["text"] not in str(Ledger.default().artifact_by_id(root["id"]))
    assert api.post(path, headers=sam, json=message).status_code == 409
    reply = dict(audience=other["audience"], kind="message", text="Confirmed", reply_to=root["id"])
    assert api.post(path, headers=sam, json=reply).json() == {"saved": True}
    posts = api.get(path).json()["posts"]
    assert len(posts) == 2 and posts[-1]["reply_to"] == root["id"]
    reaction = dict(audience=ana["audience"], kind="reaction", reply_to=posts[-1]["id"], text="👍", active=True)
    assert api.post(path, json=reaction).json() == {"saved": True}
    assert api.get(path).json()["posts"][-1]["reactions"] == [dict(emoji="👍", count=1, mine=True)]
    assert api.get(path, headers=sam).json()["posts"][-1]["reactions"][0]["mine"] is False
    assert api.post(path, json={**reaction, "active": False}).status_code == 200
    assert not api.get(path).json()["posts"][-1].get("reactions")
    assert len(signals) == 4 and len(set(signals)) == 1
    index = api.get(ROOT)
    assert index.headers["cache-control"] == "private, no-store"
    row, = index.json()["channels"]
    assert row == dict(id=private_id, mission=private_id, private=True, title="Sam", name="General",
                       muted=False, read_through="",
                       reader=ana["reader"], members=[ANA, SAM], connections=["orders"], sender=SAM,
                       at=posts[-1]["at"], incoming=posts[-1]["at"] + "/" + posts[-1]["id"], preview="Confirmed")
    assert api.get(ROOT, headers=sam).json()["channels"][0]["title"] == "Ana"


def test_exact_group_and_foreign_targets(api):
    direct = start(api, SAM)
    group = start(api, SAM, LEE, title="Secret launch")
    assert group != start(api, LEE, SAM, title="Secret launch")
    assert len(api.get(ROOT, headers={"who": LEE}).json()["channels"]) == 2
    assert api.get(ROOT, headers={"who": KIM}).json()["channels"] == []
    view = api.get(group, headers={"who": LEE}).json()
    assert view["members"] == sorted([ANA, SAM, LEE])
    assert {c["title"] for c in api.get(ROOT, headers={"who": LEE}).json()["channels"]} == {"Secret launch"}
    rows = Ledger.default().artifacts_by_key_prefix("private_channel:", org_id=api.org)
    assert rows and all(is_encrypted(r["payload"]["sealed"]) for r in rows)
    assert "Secret launch" not in str(rows) and "example.org" not in str(rows)
    body = dict(kind="message", audience=view["audience"], text="For launch")
    assert api.post(group, headers={"who": LEE}, json=body).status_code == 200
    root, = api.get(group).json()["posts"]
    assert api.get(group, headers={"who": KIM}).status_code == 404
    assert api.post(group, headers={"who": KIM}, json=body).status_code == 404
    assert api.get(direct, headers={"who": LEE}).status_code == 404
    own = api.get(direct).json()["audience"]
    for change in [dict(kind="message", text="Wrong"), dict(kind="reaction", text="👍", active=True)]:
        assert api.post(direct, json=dict(change, audience=own, reply_to=root["id"])).status_code == 409
    for change in [dict(kind="channel"), dict(kind="message", text="Hidden")]:
        assert api.post(direct, json=dict(change, audience=own, channel="Side")).status_code == 422
    assert api.get(direct).json()["posts"] == []


def test_picker_and_start_never_grant_access(api):
    store.assign_role(api.org, KIM[5:], "owner")
    groups.upsert_group(api.org, "finance", "Finance")
    groups.add_member(api.org, "finance", LEE)
    before = store.list_assignments(api.org)
    assert api.get(ROOT).json() == {"people": [{"id": SAM, "name": "Sam"}], "channels": []}
    for members in ([], [ANA], [KIM], [SAM, LEE], ["user:unknown@example.org"], ["person:sam@example.org"],
                    ["user:missing@example.org"], [SAM, ""]):
        assert api.post(ROOT, json={"members": members}).status_code == 422
    assert api.post(ROOT, json={"members": [SAM], "by": LEE}).status_code == 422
    assert api.get(ROOT).json()["channels"] == []
    assert store.list_assignments(api.org) == before


def test_scopes_and_live_revocation(api, monkeypatch):
    path = start(api, SAM, LEE)
    body = dict(kind="message", text="Hidden forecast", audience=api.get(path).json()["audience"])
    assert api.post(path, json=body).status_code == 200
    with context.using_org(api.org):
        other = create_workspace("Other", ["orders"]).id
    foreign = uuid4().hex
    for root, headers in [(ROOT, {"workspace": other}), (ROOT, {"org": foreign, "workspace": setup_org(foreign)}),
                          (ROOT.replace("orders", "sales"), {})]:
        target = path.replace(ROOT, root)
        assert api.get(root, headers=headers).json()["channels"] == []
        assert api.get(target, headers=headers).status_code == 404
        assert api.post(target, json=body, headers=headers).status_code == 404
    assert api.get(ROOT.replace("orders", "hidden")).status_code == 404
    with monkeypatch.context() as patch:
        patch.setitem(row_policy.ROW_POLICIES, "analyst", {"orders": "region = 'West'"})
        assert api.get(path).status_code == 404
        assert api.get(ROOT).json()["channels"] == []
        patch.setitem(row_policy.ROW_POLICIES, "analyst", {"orders": "email = '{user_id}'"})
        assert api.get(ROOT).json()["people"] == []
    store.assign_role(api.org, SAM[5:], "owner")
    assert api.get(path).status_code == 404
    assert api.get(ROOT, headers={"who": SAM}).json()["channels"] == []
    store.revoke_role(api.org, SAM[5:], "owner")
    assert api.get(path).status_code == 200
    directory.apply_import(api.org, "email\nana@example.org\nsam@example.org")
    assert api.get(ROOT).json()["channels"] == []
    assert api.get(path, headers={"who": LEE}).status_code == 403
    assert api.post(path, json=body).status_code == 404
    assert api.get(path + "/changes?cursor=a").status_code == 404
    assert api.post(ROOT, json={"members": [SAM, LEE]}).status_code == 422


def test_watch_uses_authorized_scope_and_profile(api, monkeypatch):
    calls = []

    async def watch(scope, cursor):
        calls.append((scope, cursor))
        return {"changed": True}

    monkeypatch.setattr(buzz, "watch", watch)
    monkeypatch.setattr(buzz, "cursor", lambda scope: scope)
    path = start(api, SAM)
    scope = api.get(path).json()["cursor"]
    watch_path = path + "/changes?cursor=previous"
    assert api.get(watch_path, headers={"who": SAM}).json() == {"changed": True}
    assert api.get(watch_path, headers={"who": LEE}).status_code == 404
    assert api.get(watch_path, headers={"X-Pramanyx-Agent": "mcp"}).status_code == 403

    def tools(request, workspace):
        return {"record"} if request.state.principal.user_id == SAM[5:] else {"record", "conversations"}

    monkeypatch.setattr(profiles, "allowed_tools", tools)
    assert api.get(watch_path, headers={"who": SAM}).status_code == 403
    assert api.get(watch_path).status_code == 404
    assert calls == [(scope, "previous")]


def test_local_index_is_empty_only_after_channel_gate(api, monkeypatch):
    path = start(api, SAM)
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "0")
    monkeypatch.setenv("PRAMANYX_LOCAL_USER", ANA[5:])
    assert api.get(ROOT).json() == {"people": [], "channels": []}
    assert api.get(path).status_code == 403
    assert api.post(ROOT, json={"members": [SAM]}).status_code == 403
    assert api.get(ROOT.replace("orders", "hidden")).status_code == 404
    monkeypatch.setattr(profiles, "allowed_tools", lambda *a: {"conversations"})
    assert api.get(ROOT).status_code == 403


def test_attachment_stays_with_exact_conversation(api):
    path = start(api, SAM)
    other = start(api, SAM, LEE)
    file = {"name": "review.txt", "data": "aGVsbG8="}
    message = dict(kind="message", audience=api.get(path).json()["audience"], text="Brief", attachment=file)
    assert api.post(path, json=message).status_code == 200
    root, = api.get(path).json()["posts"]
    assert "data" not in root["attachment"]
    attachment = "/files/" + root["id"]
    assert api.get(path + attachment, headers={"who": SAM}).json() == file
    assert api.get(path + attachment, headers={"who": LEE}).status_code == 404
    assert api.get(other + attachment, headers={"who": SAM}).status_code == 404


def test_replaced_managed_identity_cannot_reopen_history(api, monkeypatch):
    from pramanyx.identity import provisioning

    monkeypatch.setenv("PRAMANYX_DEPLOYMENT_ORG", api.org)
    monkeypatch.setenv("PRAMANYX_SCIM_REQUIRED", "1")
    identities = {ANA[5:]: "first:0", SAM[5:]: "second:0"}

    def membership(org, email):
        assert org == api.org
        if email not in identities:
            raise PermissionError
        return identities[email]

    monkeypatch.setattr(provisioning, "job_membership", membership)
    path = start(api, SAM)
    assert api.get(path, headers={"who": SAM}).status_code == 200
    identities.pop(SAM[5:])
    assert api.get(ROOT).json() == {"people": [], "channels": []}
    assert api.get(path, headers={"who": SAM}).status_code == 403
    identities[SAM[5:]] = "replacement:0"
    assert api.get(path, headers={"who": SAM}).status_code == 404
    assert api.get(path).status_code == 404
    assert start(api, SAM) != path


def test_default_role_cannot_replace_assignment(api, monkeypatch):
    path = start(api, SAM)
    monkeypatch.setenv("PRAMANYX_RBAC_DEFAULT_ROLE", "analyst")
    store.revoke_role(api.org, SAM[5:], "analyst")
    assert api.get(path).status_code == 404
    assert api.get(ROOT, headers={"who": SAM}).status_code == 403
    assert api.post(ROOT, json={"members": [SAM]}).status_code == 422
    assert store.roles_for_user(api.org, SAM[5:]) == []

HUB = "/record/collab/orders/"


def find(api, who=SAM, **filters):
    result = api.post(HUB + "find", headers={"who": who}, json=filters)
    assert result.status_code == 200, result.text
    return result.json()["items"]


def manage(api, room, action, **fields):
    payload = dict(subject=room["mission"], audience=room["audience"], action=action,
                   destination="team" if room["mission"] == "orders" else "private", **fields)
    return api.post(HUB + "manage", headers={"who": room["by"]}, json=payload)


def test_search_correction_and_reader_state_across_sessions(api, monkeypatch):
    path = start(api, SAM)
    ana = api.get(path).json()
    for text in ("Budget draft", "Moved to Friday"):
        assert api.post(path, json=dict(audience=ana["audience"], kind="message", text=text)).is_success
    sam = api.get(path, headers={"who": SAM}).json()
    one, two = sam["posts"]
    assert find(api, LEE) == []
    assert len(find(api, show="Unread", sender="ANA", room="ana")) == 2
    assert manage(api, sam, "edit", post=one["id"], text="Wrong").status_code == 403
    assert manage(api, ana, "edit", post=one["id"], text="Budget final").is_success
    assert manage(api, ana, "edit", post=one["id"], text="Stale").status_code == 409
    updated = api.get(path).json()["posts"][0]
    assert updated["id"] == one["id"] and updated["history"] == ["Budget draft"]
    assert "Budget final" not in str(Ledger.default().artifact_by_id(updated["edit_id"]))
    assert not find(api, query="draft")
    assert find(api, query="FINAL")[0]["id"] == one["id"]
    assert manage(api, sam, "save", post=one["id"], active=True).is_success
    assert manage(api, sam, "mute", active=True).is_success
    assert not find(api, show="Unread")
    assert manage(api, sam, "follow", post=one["id"], active=True).is_success
    assert [x["id"] for x in find(api, show="Unread")] == [one["id"]]
    assert find(api, show="Saved")[0]["id"] == one["id"]
    assert not find(api, ANA, show="Saved")
    assert manage(api, sam, "read", post=two["id"]).is_success
    assert manage(api, sam, "read", post=one["id"]).json() == {"changed": False}
    assert api.get(ROOT, headers={"who": SAM}).json()["channels"][0]["read_through"].endswith(two["id"])
    assert not find(api, show="Unread")
    with monkeypatch.context() as patch:
        patch.setitem(row_policy.ROW_POLICIES, "analyst", {"orders": "region = 'West'"})
        assert not find(api, show="Saved")
        assert manage(api, sam, "follow", post=one["id"], active=False).status_code == 404
    store.assign_role(api.org, ANA[5:], "owner")
    assert not find(api, show="Saved")
    assert manage(api, sam, "save", post=one["id"], active=False).status_code == 404


def test_channel_owner_and_concurrent_replies(api):
    from concurrent.futures import ThreadPoolExecutor

    path = start(api, SAM, LEE, title="Launch team")
    ana = api.get(path).json()
    sam = api.get(path, headers={"who": SAM}).json()

    def post(room, text, reply=""):
        return api.post(path, headers={"who": room["by"]}, json=dict(
            audience=room["audience"], kind="message", text=text, reply_to=reply))

    assert post(ana, "Launch").is_success
    assert ana["channels"][0]["id"] == sam["channels"][0]["id"]
    assert find(api, ANA)
    root = find(api)[0]["id"]
    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(post, room, title, root) for room, title in [(ana,"Ready"), (sam,"Review")]]
        assert all(f.result().is_success for f in futures)
    assert len(find(api)) == 3
    assert manage(api, sam, "policy", mode="archived").status_code == 403
    assert manage(api, ana, "policy", mode="announcements").is_success
    assert post(sam, "Blocked").status_code == 403
    assert post(ana, "News").is_success
    state = api.get(path).json()["channels"][0]
    assert state["owner"] == ANA
    assert manage(api, ana, "policy", mode="archived", version=state["policy_id"]).is_success
    assert post(ana, "Archived").status_code == 403
    assert manage(api, ana, "policy", mode="open", version=state["policy_id"]).status_code == 409
    assert manage(api, ana, "edit", post=root, text="Hidden edit").status_code == 403
    assert len(find(api)) == 4


def test_team_channel_preserves_individual_object_policy(api):
    path = "/record/team-channels/orders"
    ana = api.get(path).json()
    body = dict(audience=ana["audience"], channel="Launch", kind="message", text="News")
    assert api.post(path, json=body).is_success
    assert find(api, ANA)[0]["text"] == "News"
    if ana["channels"][0]["id"] != api.get(path, headers={"who": SAM}).json()["channels"][0]["id"]:
        assert not find(api, SAM)
    assert manage(api, ana, "policy", channel="General", mode="archived").status_code == 403
    assert manage(api, ana, "policy", channel="Launch", mode="archived").is_success
    assert api.post(path, json=body).status_code == 403
