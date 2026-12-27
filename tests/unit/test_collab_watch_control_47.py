"""Watch control policy on a disposable journal and synthetic signed channel."""
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Request, Response
from pydantic import ValidationError

from pramanyx.evals.schedule_access import acting
from pramanyx.org.context import current_user_id
from pramanyx.pipeline import fabric, fabric_refresh, runner
from pramanyx.rbac import directory, offboarding, resolver, store
from pramanyx.record import collab_watch as watch
from pramanyx.record.mission_review import TeamChannels
from pramanyx.routers import fabric as api, record
from pramanyx.routers.record import channel_session
from pramanyx.secretvault import decrypt_secret
from pramanyx.security.authz import Principal
from pramanyx.workspace.catalog_access import Reader
from tests.unit.test_collab_watch import RULE, ctx as ctx
from tests.unit.test_collab_watch_47 import clock as clock


def test_private_acknowledgement_and_correction_preserve_breach_until_fresh_read(ctx):
    c = ctx
    initial = c.start()
    link = dict(incident_id=initial["incident"]["id"])
    assert initial["handoff"] is None
    with pytest.raises(HTTPException):
        c.send("offer_handoff", recipient="user:reader", confirmed=True)
    with pytest.raises(ValidationError):
        c.send("correct", **link, correction="   ")
    with pytest.raises(HTTPException):
        c.send("acknowledge", incident_id="another")
    acknowledged = c.send("acknowledge", **link)
    assert acknowledged["incident"]["acknowledged_revision"] == 2
    with pytest.raises(HTTPException):
        c.send("acknowledge", **link)
    with pytest.raises(HTTPException):
        c.send("correct", **link, correction="Stale note", revision=1)
    corrected = c.send("correct", **link, correction="Fixed the upstream mapping")
    assert corrected["incident"]["correction_revision"] == 3
    assert corrected["timeline"][-1]["breach_revision"] == 1
    assert corrected["incident"]["recovered_revision"] is None
    assert corrected["status"] == initial["status"]
    assert len(c.reads) == 2 and not c.alerts() and not c.team().discussion()["posts"]
    assert c.send("check")["incident"]["recovered_revision"] is None
    c.value = 101
    recovered = c.send("check")
    assert recovered["incident"]["recovered_revision"] == 5 and len(c.reads) == 4
    assert recovered["timeline"][:3] == corrected["timeline"]
    with pytest.raises(HTTPException):
        c.send("correct", **link, correction="Already recovered")
    c.value = 125
    fresh = c.send("check")["incident"]
    assert fresh["id"] != link["incident_id"] and "acknowledged_revision" not in fresh
    with pytest.raises(HTTPException):
        c.send("acknowledge", **link)


@pytest.fixture
def members(clock, monkeypatch):
    from pramanyx.identity import provisioning
    from pramanyx.metastore import sync

    # No assignments, directory edits or live identity provider. Both the
    # interactive and worker paths see the current synthetic inputs.
    c = clock
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    c.members = {"starter", "next", "third"}
    c.allowed = c.members.copy()
    c.workspace_access = c.members.copy()
    c.active = c.members.copy()
    c.employed = c.members.copy()
    c.provisioned = c.members.copy()
    c.policies = dict.fromkeys(c.members, "policy")
    monkeypatch.setattr(store, "roles_for_user", lambda org, user: ["synthetic"] if user in c.members else [])
    monkeypatch.setattr(directory, "person", lambda org, user: SimpleNamespace(active=user in c.active))
    monkeypatch.setattr(offboarding, "disabled", lambda org, user: user not in c.employed)
    monkeypatch.setattr(provisioning, "allowed", lambda org, user, at: user in c.provisioned)
    monkeypatch.setattr(resolver, "has_permission", lambda principal, p: principal.user_id in c.allowed)
    monkeypatch.setattr(runner, "check_owner", lambda *args: None)
    monkeypatch.setattr(Reader, "permits", lambda self, ws: self.principal.user_id in c.workspace_access)
    monkeypatch.setattr(sync, "accessible_catalog_ids", lambda ws: {"c"})
    return c


@pytest.fixture
def channel(members, monkeypatch):
    c = members
    monkeypatch.setattr(runner, "job_auth_context", lambda kind: dict(
        org="business", person=current_user_id(), at="", verified_by="oidc", purpose=kind,
        roles=store.roles_for_user("business", current_user_id())))

    def room(user):
        scope = ("business", "team", "user:" + user, c.policies.get(user, "policy"))
        return TeamChannels("c", scope, lambda _: True)

    monkeypatch.setattr(record, "channel_session",
                        lambda conn, request, response: (None, None, room(current_user_id())))
    starter = room("starter")
    source = starter._write("mission_post", "synthetic-control", dict(
        sender=starter.who, channel="General", text="Review", shared=dict(snapshot=dict(monitor=c.meta))),
        starter.subject)

    def send(user, action="open", **options):
        with acting(("business", "team", "user:" + user, "policy")):
            request = Request({"type": "http", "headers": [], "state": {
                "principal": Principal(user_id=user, org_id="business")}})
            revision = options.pop("revision", None)
            if revision is None:
                revision = 0 if action == "open" else send(user)["revision"]
            body = watch.WatchChange(source=source, agent="agent", team=True, audience=room(user).audience,
                                     action=action, revision=revision, **options)
            return watch.operate("c", body, request, Response())

    preview = send("starter", "preview", rule=RULE)
    c.initial = send("starter", "start", rule=RULE, preview=preview["preview"])
    c.send = send
    c.posts = lambda: starter.discussion()["posts"]
    c.offer = lambda: send("starter", "offer_handoff", recipient="user:next", confirmed=True)
    c.accept = lambda: send("next", "accept_handoff", offer_revision=2, confirmed=True)
    return c


def _grant():
    with fabric.journal() as db:
        sealed, = db.execute("SELECT config FROM fabric_refresh WHERE token=?", (watch.TOKEN,)).fetchone()
    return json.loads(decrypt_secret(sealed))


def test_confirmed_handoff_moves_control_and_future_checks_without_posting(channel):
    c = channel
    incident = dict(incident_id=c.initial["incident"]["id"])
    before = _grant()
    with pytest.raises(ValidationError):
        c.send("starter", "offer_handoff", recipient="user:next")
    for target in ("user:starter", "user:unknown", "agent:analyst"):
        with pytest.raises(HTTPException):
            c.send("starter", "offer_handoff", recipient=target, confirmed=True)
    offered = c.offer()
    assert offered["mine"] and not offered["handoff"]["can_accept"]
    assert c.send("next")["handoff"]["can_accept"] and not c.send("third")["handoff"]["can_accept"]
    with pytest.raises(ValidationError):
        c.send("next", "accept_handoff", offer_revision=2)
    for user in ("starter", "third"):
        with pytest.raises(HTTPException):
            c.send(user, "accept_handoff", offer_revision=2, confirmed=True)
    with pytest.raises(HTTPException):
        c.send("next", "acknowledge", **incident)
    accepted = c.accept()
    assert accepted["owner"] == "user:next" and accepted["mine"]
    assert accepted["status"]["generation"] == 3 and accepted["status"]["due"] == c.initial["status"]["due"]
    assert _grant()["auth"]["person"] == "next" and _grant()["thread"] != before["thread"]
    assert "auth" not in json.dumps(accepted) and "synthetic" not in json.dumps(accepted["handoff"])
    assert accepted["timeline"][-1]["from_owner"] == "user:starter"
    assert c.send("starter")["timeline"] == accepted["timeline"] and not c.send("starter")["mine"]
    for action, args in [("check", {}), ("stop", {}), ("acknowledge", incident),
                         ("offer_handoff", dict(recipient="user:third", confirmed=True)),
                         ("correct", dict(**incident, correction="Old owner"))]:
        with pytest.raises(HTTPException) as denied:
            c.send("starter", action, **args)
        assert denied.value.status_code == 403
    with pytest.raises(HTTPException):
        c.accept()
    c.send("next", "acknowledge", **incident)
    c.send("next", "correct", **incident, correction="Revised upstream")
    assert len(c.posts()) == 1 and len(c.reads) == 2
    c.allowed.remove("starter")
    c.value = 101
    c.now += watch.DAY
    fabric_refresh.tick()
    reopened = c.send("next")
    assert reopened["status"]["enabled"]
    assert reopened["timeline"][-1]["actor"] == "user:next"
    assert reopened["incident"]["recovered_revision"] == 6
    assert len(c.posts()) == 2  # Only the original threshold notice on the normal tick.


@pytest.mark.parametrize("revoked", ["starter", "next"])
@pytest.mark.parametrize("gate", ["members", "allowed", "workspace_access", "active", "policies",
                                  "employed", "provisioned"])
def test_both_members_must_still_have_access_at_acceptance(channel, revoked, gate):
    c = channel
    offered = c.offer()
    config = _grant()
    if gate == "policies":
        c.policies[revoked] = "different"
    else:
        getattr(c, gate).remove(revoked)
    with pytest.raises(HTTPException):
        c.accept()
    assert c.send("third")["timeline"] == offered["timeline"]
    assert c.send("third")["owner"] == "user:starter"
    assert _grant() == config and len(c.posts()) == 1


def test_cancel_and_revision_fences(channel):
    c = channel
    c.offer()
    with pytest.raises(HTTPException):
        c.send("next", "cancel_handoff", offer_revision=2)
    c.send("starter", "cancel_handoff", offer_revision=2)
    with pytest.raises(HTTPException):
        c.accept()
    c.offer()
    with pytest.raises(HTTPException):
        c.accept()
    c.send("starter", "acknowledge", incident_id=c.initial["incident"]["id"])
    with pytest.raises(HTTPException):
        c.send("next", "accept_handoff", revision=4, offer_revision=4, confirmed=True)
    assert c.send("starter")["mine"] and len(c.posts()) == 1


@pytest.mark.parametrize("revoked", ["starter", "next"])
def test_revocation_during_handoff_rolls_back_both_records(channel, monkeypatch, revoked):
    c = channel
    offered = c.offer()
    before = _grant()
    insert = fabric.insert

    def revoke(*args, **kwargs):
        result = insert(*args, **kwargs)
        if result[-1]["kind"] == "Handoff accepted":
            c.workspace_access.remove(revoked)
        return result

    monkeypatch.setattr(fabric, "insert", revoke)
    with pytest.raises(HTTPException) as denied:
        c.accept()
    assert denied.value.status_code == 403
    assert c.send("third")["timeline"] == offered["timeline"]
    assert _grant() == before and len(c.posts()) == 1


def test_revoked_controller_cannot_resume_the_old_schedule(channel):
    c = channel
    c.offer()
    accepted = c.accept()
    c.workspace_access.remove("next")
    c.now += watch.DAY
    fabric_refresh.tick()
    stopped = c.send("third")
    assert not stopped["status"]["enabled"] and stopped["status"]["error"]
    assert stopped["timeline"] == accepted["timeline"]
    assert len(c.posts()) == 1 and len(c.reads) == 2


@pytest.mark.parametrize("transferred", [False, True])
def test_current_manual_access_required_for_incident_actions(channel, transferred):
    c = channel
    controller = "starter"
    if transferred:
        c.offer()
        c.accept()
        controller = "next"
    prior = c.send("third")
    c.workspace_access.remove(controller)
    incident = dict(incident_id=prior["incident"]["id"])
    for action, args in [("acknowledge", incident), ("correct", dict(**incident, correction="Denied"))]:
        with pytest.raises(HTTPException) as denied:
            c.send(controller, action, **args)
        assert denied.value.status_code == 403
    if transferred:
        with pytest.raises(HTTPException):
            c.send(controller, "check")
    assert prior["timeline"] == c.send("third")["timeline"] and len(c.reads) == 2


def test_pending_decision_follows_watch_control(channel):
    c = channel
    c.send("starter", "propose", proposal=dict(decision="Recheck mapping", goal="at least",
                                               due=str(c.now.date()), target=125))
    c.offer()
    accepted = c.send("next", "accept_handoff", offer_revision=3, confirmed=True)
    assert accepted["stage"] == "Proposed"
    for action in ("approve", "decline", "close"):
        with pytest.raises(HTTPException) as denied:
            c.send("starter", action)
        assert denied.value.status_code == 403
    assert c.send("next", "approve")["stage"] == "Approved"
    assert len(c.posts()) == 1


@pytest.fixture
def signed_team(members, monkeypatch):
    """Restore the real channel, result cache, object reader and request scopes."""
    from pramanyx.cloud import releases
    from pramanyx.db import connection, registry
    from pramanyx.identity import provisioning
    from pramanyx.kernel.registries import object_policies
    from pramanyx.ontology import security_sql, store as ontology
    from pramanyx.rbac import groups
    from pramanyx.security import oidc, sessions
    from pramanyx.workspace import store as workspaces

    c = members
    c.groups = {}
    c.entity = SimpleNamespace(row_policies=[], sensitive={})
    c.generations = dict.fromkeys(c.members, "1")
    monkeypatch.setattr(oidc, "configured", lambda: True)
    monkeypatch.setattr(provisioning, "managed", lambda: True)
    monkeypatch.setattr(provisioning, "job_membership", lambda org, user: c.generations[user])
    monkeypatch.setattr(sessions, "_binding", lambda: "synthetic-session")
    monkeypatch.setattr(groups, "groups_of", lambda org, who: c.groups.get(who, []))
    monkeypatch.setattr(releases, "production", lambda: {})
    monkeypatch.setattr(object_policies, "_tenancy", security_sql.tenancy_words)
    monkeypatch.setattr(ontology, "built_schemas", lambda conn: ["s"])
    monkeypatch.setattr(ontology, "load_latest_ontology",
                        lambda conn, schema: SimpleNamespace(entities={"Order": c.entity}))
    monkeypatch.setattr(workspaces, "get_workspace", lambda ws: SimpleNamespace(id="team") if ws == "team" else None)
    monkeypatch.setattr(registry, "list_connections", lambda: [{"id": "c"}])
    monkeypatch.setattr(record, "_record_session", lambda *args: {"conversations", "record"})
    monkeypatch.setattr(record, "_gate", lambda: lambda conn: current_user_id() in c.workspace_access)
    monkeypatch.setattr(record, "channel_session", channel_session)
    monkeypatch.setattr(api, "result_cache_tenancy", connection.result_cache_tenancy)

    def session(user, action=None, **options):
        with acting(("business", "team", "user:" + user, "")):
            request = Request({"type": "http", "headers": [], "state": {
                "principal": Principal(user_id=user, org_id="business")}})
            scope, _, team = channel_session("c", request, Response())
            if not action:
                return scope, team
            revision = options.pop("revision", 0)
            body = watch.WatchChange(source=c.source, agent="agent", team=True, audience=team.audience,
                                     action=action, revision=revision, **options)
            return watch.operate("c", body, request, Response())

    c.session = session
    with acting(("business", "team", "user:starter", "")):
        _, team = session("starter")
        c.source = team._write("mission_post", "signed-briefing", dict(
            sender=team.who, channel="General", text="Synthetic briefing",
            shared=dict(snapshot=dict(monitor=c.meta))), team.subject)
    preview = session("starter", "preview", rule=RULE)
    session("starter", "start", rule=RULE, preview=preview["preview"])
    return c


def test_signed_team_handoff_with_personal_cache_keys(signed_team):
    from pramanyx.record.collab_agents import AgentChat

    c = signed_team
    source, starter = c.session("starter")
    target, recipient = c.session("next")
    assert source[-1] != target[-1] and source[-1].startswith("rp:")
    assert starter.audience != recipient.audience and starter.reader != recipient.reader
    assert AgentChat(starter, c.agent).scope != AgentChat(recipient, c.agent).scope
    c.session("starter", "acknowledge", revision=1, incident_id=c.session("starter", "open")["incident"]["id"])
    offered = c.session("starter", "offer_handoff", recipient="user:next", confirmed=True, revision=2)
    assert starter.scope == recipient.scope
    assert c.session("third", "open")["timeline"] == offered["timeline"]
    assert not c.session("third", "open")["handoff"]["can_accept"]
    accepted = c.session("next", "accept_handoff", confirmed=True, offer_revision=3, revision=3)
    assert accepted["mine"] and not c.session("starter", "open")["mine"]
    assert c.session("third", "open")["timeline"] == accepted["timeline"]
    assert [p["id"] for p in starter.discussion()["posts"]] == [c.source]
    c.value = 101
    c.now += watch.DAY
    fabric_refresh.tick()
    recovered = c.session("third", "open")
    assert recovered["timeline"][-1]["actor"] == "user:next"
    assert recovered["incident"]["recovered_revision"] == 5


@pytest.mark.parametrize("user", ["starter", "next"])
def test_replaced_directory_identity_cannot_reuse_offer(signed_team, user):
    c = signed_team
    offered = c.session("starter", "offer_handoff", recipient="user:next", confirmed=True, revision=1)
    c.generations[user] = "2"
    with pytest.raises(HTTPException) as denied:
        c.session("next", "accept_handoff", revision=2, offer_revision=2, confirmed=True)
    assert denied.value.status_code == 403
    assert c.session("third", "open")["timeline"] == offered["timeline"]


def test_signed_private_watch_cannot_offer_or_be_opened_as_team(signed_team):
    from pramanyx.record.collab_agents import AgentChat

    c = signed_team
    with acting(("business", "team", "user:starter", "")):
        request = Request({"type": "http", "headers": [], "state": {
            "principal": Principal(user_id="starter", org_id="business")}})
        team = c.session("starter")[1]
        dm = AgentChat(team, c.agent)
        root = dm._write("mission_post", "root", dict(sender=dm.who, channel="General", text="Private",
                         slack_root=True, ask_connection="c"), dm.subject)
        source = dm._write("mission_post", "answer", dict(sender="agent:Analyst", channel="General",
                           reply_to=root, answer_to=root, text="Private", agent="agent", origin=c.meta), dm.subject)

        def send(action, revision=0, **fields):
            body = watch.WatchChange(source=source, agent="agent", audience=dm.audience, action=action,
                                     revision=revision, **fields)
            return watch.operate("c", body, request, Response())

        preview = send("preview", rule=RULE)
        started = send("start", rule=RULE, preview=preview["preview"])
        assert started["handoff"] is None
        with pytest.raises(HTTPException) as denied:
            send("offer_handoff", revision=1, recipient="user:next", confirmed=True)
        assert denied.value.status_code == 403
        assert send("open")["timeline"] == started["timeline"]
    c.source = source
    for user in ("starter", "next"):
        with pytest.raises(HTTPException):
            c.session(user, "open")


def test_shared_watch_rechecks_workspace_without_request_catalog_reader(signed_team, monkeypatch):
    c = signed_team
    monkeypatch.setattr(record, "_gate", lambda: lambda conn: True)
    c.workspace_access.remove("starter")
    with pytest.raises(HTTPException) as denied:
        c.session("starter", "open")
    assert denied.value.status_code == 403
    c.now += watch.DAY
    fabric_refresh.tick()
    state = c.session("third", "open")
    assert not state["status"]["enabled"] and state["status"]["error"]
    assert state["revision"] == 1
    assert len(c.reads) == 2


@pytest.mark.parametrize("change", ["membership", "workspace", "group", "object", "column", "row", "missing",
                                    "cloud", "inactive"])
def test_signed_channel_refuses_new_or_changed_access(signed_team, change, monkeypatch):
    from pramanyx.cloud import releases
    from pramanyx.ontology import store as ontology
    from pramanyx.rbac import row_policy

    c = signed_team
    prior = c.session("starter", "offer_handoff", recipient="user:next", confirmed=True, revision=1)
    original = c.session("starter")[1]
    if change == "membership":
        c.members.remove("next")
    elif change == "workspace":
        c.workspace_access.remove("next")
    elif change == "group":
        c.groups["user:next"] = ["different"]
    elif change == "object":
        c.entity.row_policies = ["restricted"]
    elif change == "column":
        c.entity.sensitive = {"customer": ["finance"]}
    elif change == "row":
        monkeypatch.setitem(row_policy.ROW_POLICIES, "synthetic", {"orders": "owner='{user_id}'"})
    elif change == "missing":
        monkeypatch.setattr(ontology, "load_latest_ontology", lambda *args: None)
    elif change == "cloud":
        monkeypatch.setattr(releases, "production", lambda: {"denied": ["orders"]})
    else:
        c.active.remove("next")
    with pytest.raises(HTTPException):
        c.session("next", "open")
    with pytest.raises(HTTPException):
        c.session("next", "accept_handoff", revision=2, offer_revision=2, confirmed=True)
    assert prior["owner"] == "user:starter"
    assert [p["id"] for p in original.discussion()["posts"]] == [c.source]


def test_never_rekey_a_preexisting_channel_or_dm(signed_team):
    from pramanyx.record.collab_agents import AgentChat

    c = signed_team
    # Recreate a previously populated individual channel with the same
    # personal cache key, before the team became eligible for shared access.
    c.entity.row_policies = ["restricted"]
    with acting(("business", "team", "user:third", "")):
        _, original = c.session("third")
        original._write("mission_post", "legacy", dict(sender=original.who, channel="General",
                                                       text="Legacy"), original.subject)
        dm = AgentChat(original, c.agent)
        dm._write("mission_post", "private", dict(sender=dm.who, channel="General", text="DM"), dm.subject)
    c.entity.row_policies = []
    _, restored = c.session("third")
    assert restored.scope == original.scope
    assert [p["text"] for p in restored.discussion()["posts"]] == ["Legacy"]
    assert [p["text"] for p in AgentChat(restored, c.agent).discussion()["posts"]] == ["DM"]
    _, starter = c.session("starter")
    assert [p["id"] for p in starter.discussion()["posts"]] == [c.source]
    assert not AgentChat(starter, c.agent).discussion()["posts"]
    with pytest.raises(HTTPException):
        c.session("starter", "offer_handoff", recipient="user:third", confirmed=True, revision=1)
