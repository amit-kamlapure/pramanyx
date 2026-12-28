"""Ownership is independent of who schedules, reads, edits or withdraws a publication."""

from contextlib import closing, nullcontext
from datetime import date
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException, Request

from pramanyx.automations import email
from pramanyx.briefing import deliveries, delivery, guide, ranges, store, workspace
from pramanyx.briefing import versions as brief_versions
from pramanyx.briefing.compose import write
from pramanyx.briefing.models import BriefSubscription
from pramanyx.cards.models import StoredCard
from pramanyx.dashboards import cards, compose, delivery_access, sharing, versions
from pramanyx.dashboards.home import Home
from pramanyx.db import registry
from pramanyx.govern import departure_store
from pramanyx.identity import provisioning
from pramanyx.kernel.ledger import Ledger
from pramanyx.org import context
from pramanyx.rbac import groups
from pramanyx.rbac.store import assign_role
from pramanyx.routers import briefs, dashboards, exploration
from pramanyx.security.authz import Principal
from pramanyx.metastore import store as catalog
from pramanyx.workspace import store as spaces
from pramanyx.workspace.context import workspace_scope

OWNER = "publisher@example.invalid"
SUBSCRIBER = "scheduler@example.invalid"
RECIPIENT = "reader@example.invalid"
DASHBOARD_ID = "weekly"


def request_for(user):
    request = Request({"type": "http"})
    if user:
        request.state.principal = Principal(user_id=user, org_id=context.current_org_id())
    return request


@pytest.fixture
def source(tmp_path, monkeypatch):
    org = "private-" + uuid4().hex
    monkeypatch.setenv("PRAMANYX_LOCAL_USER", "fixture-operator")
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    monkeypatch.setenv("PRAMANYX_DEPARTURES_DB", str(tmp_path / "departures.db"))
    monkeypatch.setattr(registry, "REGISTRY_DB", tmp_path / "sources.db")
    monkeypatch.setattr(store, "_PATH", tmp_path / "subscriptions.json")
    ledger = Ledger(tmp_path / "ledger.sqlite")
    monkeypatch.setattr(Ledger, "default", staticmethod(lambda: ledger))
    with context.using_org(org):
        conn = registry.add_connection("Fixture", "duckdb", str(tmp_path / "fixture.duckdb"))
        ws = next(w.id for w in spaces.list_workspaces() if w.is_default)
        for user in (OWNER, SUBSCRIBER, RECIPIENT):
            catalog.add_grant("user:" + user, "workspace:" + ws, "catalog_read")
        with workspace_scope(ws):
            yield conn


def keep(home, title="Private"):
    card = cards.place(home, StoredCard(id=uuid4().hex, kind="kpi", title="Count", sql="SELECT 1"))
    result = versions.keep(
        home, compose.default_spec(title, [card]), approved_by="user:" + home.owner,
        source="fixture", written_by_model=False,
    )
    assert result.kept, result.sentences


@pytest.fixture
def published(source, monkeypatch):
    org = context.current_org_id()
    monkeypatch.setenv("PRAMANYX_SCIM_REQUIRED", "1")
    monkeypatch.setenv("PRAMANYX_DEPLOYMENT_ORG", org)
    groups.upsert_group(org, "team", "Team")
    for user in (OWNER, SUBSCRIBER, RECIPIENT):
        profile = provisioning.save(org, {"email": user, "active": True})
        assert provisioning.allowed(org, user, profile["cutoff"] + 1, "fixture-" + user)
        assign_role(org, user, "viewer" if user == RECIPIENT else "analyst")
        groups.add_member(org, "team", "user:" + user)
    home = Home(source, OWNER, DASHBOARD_ID)
    keep(home)
    dashboards.publish_dashboard(
        request_for(OWNER), DASHBOARD_ID, source,
        dashboards.PublishRequest(to=[{"kind": "group", "id": "team"}]),
    )
    return home


def schedule(home, subscriber=SUBSCRIBER, recipient=RECIPIENT):
    body = briefs._SubscriptionBody(
        conn_id=home.connection_id, content="dashboard", dashboard_owner=home.owner,
        dashboard=DASHBOARD_ID, name="Weekly", file_format="pdf", email_to=recipient,
        scheduled_by="forged", publication_owner="forged",
    )
    row = briefs.create_briefing_subscription(body, request_for(subscriber))
    return store.get_subscription(row["id"])


def test_owner_cannot_schedule_an_archived_version(published):
    home = published
    sub = schedule(home, OWNER, OWNER)
    dashboards.unpublish_dashboard(request_for(OWNER), DASHBOARD_ID, home.connection_id)
    with pytest.raises(delivery_access.Held, match="published"):
        delivery_access.capture(sub)
    assert versions.version(home, 2)["published_by"] == "user:" + OWNER
    assert versions.latest(home)["published_to"] == []


def test_local_owner_is_the_publisher_even_when_another_operator_withdraws(source, monkeypatch):
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "0")
    home = Home(source, "default", DASHBOARD_ID)
    keep(home)
    dashboards.publish_dashboard(
        request_for(None), DASHBOARD_ID, source,
        dashboards.PublishRequest(to=[{"kind": "role", "id": "owner"}]),
    )
    monkeypatch.setenv("PRAMANYX_LOCAL_USER", "local operator")
    with pytest.raises(HTTPException, match="named subscriber"):
        schedule(home, None)
    assert not store.list_subscriptions(source)
    monkeypatch.setenv("PRAMANYX_LOCAL_USER", "fixture-scheduler")
    sub = schedule(home, None)
    assert sub.scheduled_by == "fixture-scheduler"
    assert sub.dashboard_owner == "default" and sub.reader == "user:default"
    monkeypatch.setenv("PRAMANYX_LOCAL_USER", "fixture-worker")
    access, _ = delivery_access.capture(sub)
    assert access.record()["runner"] == "fixture-worker"
    assert access.record()["submitter"] == "fixture-scheduler"
    assert access.record()["publication_owner"] == "fixture-operator"
    legacy = sub.model_copy(update={"scheduled_by": ""})
    assert delivery_access.capture(legacy)[0].record()["submitter"] == "unrecorded"
    dashboards.unpublish_dashboard(request_for(None), DASHBOARD_ID, source)
    archived = versions.latest(home)
    assert archived["publication_owner"] == "fixture-operator"
    assert archived["approved_by"] == "user:fixture-worker"
    assert archived["published_by"] == "" and not archived["published_to"]


@pytest.mark.parametrize("republish", [False, True])
def test_unnamed_local_publication_requires_a_new_named_release_or_withdrawal(source, republish):
    home = Home(source, "default", "unnamed")
    keep(home)
    targets = [{"kind": "role", "id": "owner", "name": "Owner"}]
    assert versions.publish(home, targets, approved_by="person").status == versions.REFUSED
    ledger = Ledger.default()
    prior = ledger.artifact_latest(home.key)
    legacy = {**prior["payload"], "published_by": "person", "published_to": targets}
    legacy.pop("_lifecycle")
    ledger.artifact_write(versions.KIND, home.key, legacy, conn_id=source)
    assert versions.latest(home)["publication_owner"] == ""
    if republish:
        assert versions.publish(home, targets, approved_by="user:publisher").kept
        assert versions.latest(home)["publication_owner"] == "publisher"
        assert versions.version(home, 2)["publication_owner"] == ""
        return
    assert versions.publish(home, [], approved_by="user:archiver").kept
    assert versions.latest(home)["publication_owner"] == ""


def test_suspension_and_retirement_preserve_attribution_after_reopen(published, tmp_path, monkeypatch):
    home = published
    keep(home, "Later draft")
    org = context.current_org_id()
    _, (profile,) = provisioning.search(org, "username", OWNER, 0, 1)
    provisioning.save(org, {"email": OWNER, "active": False}, previous=profile)
    with pytest.raises(PermissionError):
        provisioning.job_membership(org, OWNER)
    assert versions.retire(home, approved_by="user:archiver").kept
    reopened = Ledger(tmp_path / "ledger.sqlite")
    monkeypatch.setattr(Ledger, "default", staticmethod(lambda: reopened))
    assert versions.latest(home)["retired"]
    assert [versions.version(home, v)["publication_owner"] for v in (2, 3, 4)] == [OWNER] * 3
    assert not sharing.shared_with(home.connection_id, RECIPIENT)


@pytest.mark.parametrize("change", ["none", "pause", "revoke"])
def test_delivery_names_three_different_people(published, monkeypatch, change):
    sub = schedule(published)
    sent = []
    attempts = []

    def transport(address, *args, before_send, **kwargs):
        attempts.append(address)
        if change == "pause":
            store.save_subscription(sub.model_copy(update={"enabled": False}))
        elif change == "revoke":
            assert groups.remove_member(context.current_org_id(), "team", "user:" + RECIPIENT)
        before_send()
        sent.append(address)
        return True, "fixture"

    monkeypatch.setattr(email, "send_email", transport)
    result = delivery.deliver_subscription(sub, delivery_key=sub.id)
    assert attempts == [RECIPIENT], result
    assert result["status"] == ("ok" if change == "none" else "held"), result
    saved = store.get_subscription(sub.id)
    assert saved.enabled == (change != "pause")
    assert saved.scheduled_by == SUBSCRIBER
    assert saved.dashboard_owner == OWNER and saved.reader == "user:" + SUBSCRIBER
    receipt = saved.last_delivery
    assert receipt["calculation"]["publication_owner"] == OWNER
    assert receipt["calculation"]["submitter"] == SUBSCRIBER
    assert receipt["calculation"]["runner"] == receipt["calculation"]["audience"] == RECIPIENT
    if change == "none":
        assert sent == [RECIPIENT] and receipt["send"] == receipt["calculation"]
    else:
        assert not sent and "send" not in receipt


@pytest.fixture
def receipt_dir(tmp_path, monkeypatch):
    root = tmp_path / "receipts"
    root.mkdir()
    monkeypatch.setenv("PRAMANYX_DEPARTURES_DB", str(root / "departures.db"))
    return root


def private_proofs():
    # Inspect the private ledger directly. No reader or new route for these identities.
    with closing(departure_store._connect()) as db:
        return [dict(r) for r in db.execute("SELECT * FROM dashboard_authorizations")]


@pytest.mark.parametrize("during_send", [False, True])
def test_deleted_dashboard_keeps_only_private_proof_until_source_purge(
    published, receipt_dir, monkeypatch, during_send,
):
    from pramanyx.db.purge import sweep_residue
    from pramanyx.routers import departures

    sub = schedule(published)
    sent = []

    def transport(address, *args, before_send, **kwargs):
        if during_send:
            assert store.delete_subscription(sub.id)
        before_send()
        sent.append(address)
        return True, "fixture"

    monkeypatch.setattr(email, "send_email", transport)
    result = delivery.deliver_subscription(sub, delivery_key=sub.id)
    assert result["status"] == ("held" if during_send else "ok"), result
    assert sent == ([] if during_send else [RECIPIENT])
    if not during_send:
        assert delivery.deliver_subscription(sub, delivery_key=sub.id)["duplicate"]
        original, = private_proofs()
        assert original["departure_id"] == result["departure_id"]
        # Even a later inconsistent schedule copy cannot rewrite the original proof.
        saved = store.get_subscription(sub.id)
        saved.last_delivery["calculation"]["publication_owner"] = "replacement"
        store.save_subscription(saved)
        briefs.delete_briefing_subscription(sub.id)
    assert store.get_subscription(sub.id) is None and not store.delete_subscription(sub.id)
    with pytest.raises(delivery_access.Held, match="removed"):
        delivery_access.recheck(sub, delivery_access.capture(sub)[0], scheduled=True)
    rid = result["departure_id"]
    access = result["access"]
    row = departures.get_one(rid)
    assert row["delivery"] == ("not_delivered" if during_send else "delivered")
    assert row["actor"] == "briefing:" + sub.id and row["source_id"] == DASHBOARD_ID
    for shared in (row, departure_store.list_departures(), Ledger.default().events(kind="brief.delivered")):
        assert OWNER not in str(shared) and SUBSCRIBER not in str(shared)
    assert private_proofs() == [{
        "departure_id": rid, "conn_id": sub.conn_id, "workspace": sub.workspace_id,
        "publication_owner": OWNER, "published_version": 2, "submitter": SUBSCRIBER, "runner": RECIPIENT,
        "calculated_at": access["calculated_at"], "checked_at": access["checked_at"],
        "authorized_at": None if during_send else access["checked_at"],
    }]
    sweep_residue(sub.conn_id, root=receipt_dir)
    assert departure_store.get_departure(rid) is None and not private_proofs()


@pytest.mark.parametrize("case", ["existing", "held", "unknown", "other_org", "other_schedule", "purged"])
def test_existing_dashboard_receipt_requires_its_own_retained_departure(source, receipt_dir, case):
    from pramanyx.db.purge import sweep_residue

    sub = store.save_subscription(BriefSubscription(
        content="dashboard", conn_id=source, name="Confidential title", dashboard=DASHBOARD_ID,
        scheduled_by=SUBSCRIBER, dashboard_owner=OWNER, email_to=RECIPIENT,
    ))
    org = context.current_org_id()
    rid = departure_store.record_departure(
        id=uuid4().hex, kind="briefing", conn_id=source, org_id="other" if case == "other_org" else org,
        state="held" if case == "held" else "departed", source_kind="dashboard", source_id=DASHBOARD_ID,
        actor="briefing:other" if case == "other_schedule" else "briefing:" + sub.id,
    )
    if case == "purged":
        sweep_residue(source, root=receipt_dir)
    calc = {"org": org, "source": source, "workspace": "original", "published_version": 7,
            "submitter": SUBSCRIBER, "runner": RECIPIENT, "audience": "private destination"}
    if case != "unknown":
        calc["publication_owner"] = OWNER
    sub.last_delivery = {
        "calculation": calc, "send": dict(calc), "departure_id": rid, "decision": "private description",
        "calculated_at": "2026-12-20T10:00:00Z", "checked_at": "2026-12-20T10:00:01Z",
    }
    store.save_subscription(sub)
    assert store.delete_subscription(sub.id)
    if case in ("existing", "held"):
        proof, = private_proofs()
        assert proof["departure_id"] == rid and proof["publication_owner"] == OWNER
        assert proof["workspace"] == "original" and proof["published_version"] == 7
        assert proof["authorized_at"] == (None if case == "held" else sub.last_delivery["checked_at"])
        assert "private" not in str(proof) and sub.name not in str(proof)
    else:
        assert not private_proofs()
    assert (departure_store.get_departure(rid) is None) == (case in ("purged", "other_org"))
    if case == "other_org":
        with context.using_org("other"):
            assert departure_store.get_departure(rid)["org_id"] == "other"


def test_suspended_subscriber_cannot_send_and_ownership_does_not_move(published, monkeypatch):
    sub = schedule(published)
    org = context.current_org_id()
    _, (profile,) = provisioning.search(org, "username", SUBSCRIBER, 0, 1)
    provisioning.save(org, {"email": SUBSCRIBER, "active": False}, previous=profile)
    monkeypatch.setattr(email, "send_email", lambda *a, **kw: pytest.fail("unexpected transport"))
    result = delivery.deliver_subscription(sub, delivery_key=sub.id)
    assert result["status"] == "held" and "access" not in result
    saved = store.get_subscription(sub.id)
    assert (saved.dashboard_owner, saved.scheduled_by) == (OWNER, SUBSCRIBER)
    assert sharing.shared_with(sub.conn_id, RECIPIENT)[0]["publication_owner"] == OWNER


def test_guide_publication_names_approver_independently_of_newer_draft(source):
    guide.save(source, None, guide.BriefingGuide(), by="explorer")
    result = exploration.publish_briefing_guide(source, request_for(OWNER))
    assert result["version"]["by"] == "user:" + OWNER
    guide.save(source, None, guide.BriefingGuide(business="Draft"), by="user:" + SUBSCRIBER)
    _, current = guide.current(source)
    assert current.is_published and current.by == "user:" + OWNER


@pytest.mark.parametrize("mode", ["link", "snapshot"])
def test_collab_records_the_human_sharer_even_for_an_agent_answer(source, monkeypatch, mode):
    from cryptography.fernet import Fernet

    from pramanyx import secretvault
    from pramanyx.record import collab_agents, mission_review
    from pramanyx.slackbots import continuity

    cipher = Fernet(Fernet.generate_key())
    monkeypatch.setattr(secretvault, "vault_cipher", lambda **kw: cipher)
    scope = (context.current_org_id(), "fixture", "user:" + OWNER, "policy")
    team = mission_review.TeamChannels(source, scope, lambda conn: conn == source)
    agent = {"id": "agent", "name": "Fixture"}
    monkeypatch.setattr(continuity, "_personal_team", lambda *args: team)
    monkeypatch.setattr(collab_agents, "directory", lambda conn: [agent])
    room = collab_agents.AgentChat(team, agent)
    root = room._write("mission_post", "root", {
        "channel": "General", "text": "Check", "slack_root": True, "ask_connection": source,
        "sender": team.who,
    }, room.subject)
    answer = room._write("mission_post", "answer", {
        "channel": "General", "sender": "agent:Fixture", "agent": "agent", "text": "Measured.",
        "answer_to": root, "reply_to": root, "origin": {"at": "fixture", "figures": [{"value": 1}]},
    }, room.subject)
    body = continuity.Share(agent="agent", answer=answer, audience=team.audience, mode=mode,
                            destination=team.discussion()["channels"][0]["id"], note="Review")
    body.confirm = continuity.share(source, body, None, None)["digest"]
    result = continuity.share(source, body, None, None)
    post, = team.discussion()["posts"]
    assert post["id"] == result["id"] and mode in post["shared"]
    assert post["by"] == post["sender"] == "user:" + OWNER


@pytest.mark.parametrize("content", ["briefing", "alert_summary"])
@pytest.mark.parametrize("actor", [SUBSCRIBER, "service:fixture"])
def test_schedule_actor_is_server_bound_and_survives_alias_update(source, monkeypatch, content, actor):
    from pramanyx.notifications import store as triggers

    monkeypatch.setattr(triggers, "get_trigger", lambda key: object())
    body = briefs._SubscriptionBody(
        name="Daily", period="day", conn_id=source, trigger_id="fixture", content=content,
        scheduled_by="forged", publication_owner="forged", reader="user:forged",
    )
    saved = briefs.create_brief_subscription(body, request_for(actor))
    assert saved["scheduled_by"] == actor
    assert saved["reader"] == "" and not saved.get("publication_owner")
    paused = briefs.update_briefing_subscription(saved["id"], body.model_copy(update={"enabled": False}))
    assert not paused["enabled"] and paused["scheduled_by"] == actor
    assert store.get_subscription(saved["id"]).scheduled_by == actor


def test_inbox_creation_uses_bound_actor_but_never_backfills_legacy_schedules(source, monkeypatch):
    from pramanyx.actions import inbox
    from pramanyx.notifications import store as triggers

    monkeypatch.setattr(triggers, "get_trigger", lambda key: object())
    monkeypatch.setattr(inbox, "_record_outcome", lambda *args: None)
    proposal = SimpleNamespace(
        id="fixture", action_id="fixture", connection_id=source,
        params={"name": "New schedule", "trigger_id": "fixture", "scheduled_by": "forged"},
    )
    legacy = BriefSubscription(id="old", conn_id=source, name="Older schedule")
    store.save_subscription(legacy)
    token = context.set_user_id(SUBSCRIBER)
    try:
        acceptance = inbox._accept_brief_draft(proposal, actor=SUBSCRIBER)
        created = store.get_subscription(acceptance.outcome["subscription_id"])
        assert created.scheduled_by == SUBSCRIBER
        store.save_subscription(created.model_copy(update={"scheduled_by": RECIPIENT}))
        assert store.get_subscription(created.id).scheduled_by == SUBSCRIBER
        store.save_subscription(legacy.model_copy(update={"enabled": False, "scheduled_by": OWNER}))
        assert "scheduled_by" not in store.get_subscription(legacy.id).to_dict()
    finally:
        context.reset_user_id(token)
    automatic = store.save_subscription(BriefSubscription(conn_id=source, name="Unattributed"))
    assert not automatic.scheduled_by


@pytest.mark.parametrize("signed", [True, False])
def test_missing_principal_does_not_promote_server_account_in_signed_mode(source, monkeypatch, signed):
    from pramanyx.notifications import store as triggers

    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1" if signed else "0")
    monkeypatch.setattr(triggers, "get_trigger", lambda key: object())
    body = briefs._SubscriptionBody(name="Digest", conn_id=source, trigger_id="fixture")
    saved = briefs.create_briefing_subscription(body, request_for(None))
    assert saved.get("scheduled_by") == (None if signed else "fixture-operator")


@pytest.fixture
def edition(source, monkeypatch, tmp_path):
    from pramanyx.knowledge import briefing

    monkeypatch.setattr(briefing, "_CACHE_PATH", tmp_path / "cache.json")
    monkeypatch.setattr(ranges, "governed_metrics", lambda *args: [])
    monkeypatch.setattr("pramanyx.orgsettings.figure_currency", lambda *args: "USD")
    monkeypatch.setattr("pramanyx.business_profile.infer.gather_context", lambda *args: ("", []))
    monkeypatch.setattr("pramanyx.agent.tool_loop.run_tool_loop",
                        lambda *a, **kw: SimpleNamespace(stop_reason="budget"))
    guide.save(source, None, guide.BriefingGuide(), by="user:" + OWNER, publish=True)
    guide.save(source, None, guide.BriefingGuide(), by="user:" + RECIPIENT)
    spec, _ = ranges.resolve_range("last_week", today=date(2026, 10, 29), lag_days=1, lag_source="learned")
    return spec


def test_connection_generation_is_distinct_from_guide_publisher_and_reader(source, edition, monkeypatch):
    from pramanyx.briefing import continuity, organisation
    from pramanyx.kernel.agents import get_charter

    token = context.set_actor(RECIPIENT)
    try:
        entry = write.compose(source, edition, scope_key=source, llm=object(), known=lambda *args: [],
                              runner=lambda: nullcontext((None, "duckdb")))
    finally:
        context.reset_actor(token)
    cached = continuity.saved_issue(source, source, guide.Reader(name="Team", watches=""), edition.key)
    row = Ledger.default().artifact_by_id(entry["version"]["artifact_id"])
    assert "brief" in get_charter("briefer").job_kinds
    monkeypatch.setattr(organisation, "_visible_connections", lambda: [{"id": source}])
    folded, = briefs.get_organisation_briefing()["briefings"]
    for record in (entry, cached, entry["version"], row["payload"], folded):
        assert record["generated_by"] == "agent:briefer"
        assert record["publication_owner"] is None and record["approved_by"] is None
    assert cached["guide"]["published_by"] == "user:" + OWNER


def test_unchanged_historical_version_has_no_inferred_actor_or_approval(source):
    ledger = Ledger.default()
    args = dict(scope_key=source, range_key="week", recipe="week")
    key = brief_versions.natural_key(source, **args)
    old = {"period": {"measured": [{"name": "Count", "current": 1}]}}
    original = ledger.artifact_write(brief_versions.KIND, key, {"briefing": old}, conn_id=source)
    prior = brief_versions.record(source, old, **args)
    assert prior["artifact_id"] == original and not prior["kept"]
    assert prior.get("generated_by") is None
    newer = {"generated_by": "forged", "approved_by": OWNER, "publication_owner": OWNER,
             "period": {"measured": [{"name": "Count", "current": 5}]}}
    now = brief_versions.record(source, newer, **args)
    assert now["generated_by"] == "agent:briefer" and now["version"] == 2
    assert now["approved_by"] is None and now["publication_owner"] is None
    assert ledger.artifact_by_id(original)["payload"] == {"briefing": old}
    assert brief_versions.record(source, newer, **args)["generated_by"] == now["generated_by"]
    # A later send of the old version cannot borrow the replacement's attribution.
    sent = deliveries.record_delivery(
        conn_id=source, scope_key=source, to="fixture", to_kind="trigger",
        briefing={**old, "version": {**prior, "generated_by": "forged"}},
    )
    opened = deliveries.delivery(sent)
    assert opened["generated_by"] is opened["scheduled_by"] is opened["delivery_actor"] is None


def test_workspace_issue_and_each_successful_delivery_keep_separate_actors(source, edition, monkeypatch):
    from pramanyx.notifications import store as triggers

    sources = [workspace.Source(source, "Team", schema) for schema in ("east", "west")]
    monkeypatch.setattr(workspace, "connections", lambda ws: {source: "Team"})
    monkeypatch.setattr(workspace, "sources_for", lambda ws: sources)
    monkeypatch.setattr(workspace, "edit", lambda *a: ([0, 1], [{}, {}]))
    monkeypatch.setattr(ranges, "resolve_for", lambda *a, **kw: (edition, ""))
    monkeypatch.setattr(triggers, "get_trigger", lambda key: object())
    for item in sources:
        guide.save(source, item.schema, guide.BriefingGuide(), by="user:" + OWNER, publish=True)
    compose = write.compose

    def build(*args, **kwargs):
        return compose(*args, **kwargs, known=lambda *a: [],
                       runner=lambda: nullcontext((None, "duckdb")))

    monkeypatch.setattr(write, "compose", build)
    with workspace_scope("team"):
        body = briefs._SubscriptionBody(name="Group", conn_id=source, content="briefing", workspace_id="team",
                                        workspace_wide=True, trigger_id="fixture", scheduled_by="forged")
        saved = briefs.create_briefing_subscription(body, request_for(SUBSCRIBER))
        sub = store.get_subscription(saved["id"])
        assert sub.scheduled_by == SUBSCRIBER and not sub.reader
        parts = workspace.generate("team", "last_week", "", scheduled=True, llm=object())
    assert len(parts) == 2
    for _, _, entry in parts:
        assert entry["workspace_issue"]["generated_by"] == "agent:briefer"
        assert entry["guide"]["published_by"] == "user:" + OWNER
        assert entry["version"]["generated_by"] == "agent:briefer"
        entry["version"]["generated_by"] = "forged"
    verdict = SimpleNamespace(record_id="fixture", receipt_line=lambda: "Fixture")
    built = {"parts": parts, "held_lines": []}
    for status in ("held", "ok"):
        delivery._book_delivery(sub, built, verdict, {"status": status}, to="stub", to_kind="trigger")
        rows = Ledger.default().artifacts_of_kind(deliveries.KIND, conn_id=source)
        assert len(rows) == (0 if status == "held" else 2)
    assert store.delete_subscription(sub.id)
    for row in rows:
        opened = deliveries.delivery(row["id"])
        assert opened["generated_by"] == "agent:briefer"
        assert opened["scheduled_by"] == SUBSCRIBER
        assert opened["delivery_actor"] == "briefing:" + sub.id
        assert opened["publication_owner"] is None and opened["approved_by"] is None


@pytest.mark.parametrize("content", ["briefing", "alert_summary"])
def test_connection_send_separates_schedule_from_delivery_and_keeps_names_out_of_message(
    source, monkeypatch, content,
):
    from pramanyx.briefing import approval
    from pramanyx.notifications import executor, store as triggers
    from pramanyx.notifications.models import ActionTrigger

    monkeypatch.setattr(triggers, "get_trigger", lambda key: ActionTrigger(key, "Fixture", "webhook", "https://fixture.invalid"))
    monkeypatch.setattr("pramanyx.notifications.delivery_access.review_trigger", triggers.get_trigger)
    body = briefs._SubscriptionBody(name="Daily", conn_id=source, content=content, trigger_id="fixture")
    created = briefs.create_briefing_subscription(body, request_for(SUBSCRIBER))
    sub = store.get_subscription(created["id"])
    sent = []

    def accept(trigger, payload, *, before_send=None):
        before_send()
        sent.append(payload)
        return SimpleNamespace(status="ok", http_status=200, error=None)

    monkeypatch.setattr(executor, "fire_action", accept)
    if content == "briefing":
        assign_role(context.current_org_id(), OWNER, "owner")
        owner = request_for(OWNER).state.principal
        pending = approval.assign_owner(sub.id, OWNER, principal=owner)
        sub = approval.approve_schedule(sub.id, principal=owner, expected_scope=pending.to_dict()["approval"]["scope"])
        entry = {"period": {"period": "week", "covers": "fixture"}}
        entry["version"] = brief_versions.record(source, entry, scope_key=source, range_key="fixture", recipe="week")
        monkeypatch.setattr(delivery, "_turned_off", lambda sub: "")
        monkeypatch.setattr(delivery, "_paused_on_ended_data", lambda sub: "")
        monkeypatch.setattr(delivery, "build_period_departure", lambda sub: {
            "summary": "Report", "markdown": "Weekly report", "brief": entry, "held_lines": [],
        })
    else:
        digest = SimpleNamespace(alert_count=0, critical_count=0, sections=[], to_markdown=lambda: "Quiet")
        monkeypatch.setattr("pramanyx.monitors.alert_summary.build_alert_summary", lambda *a, **kw: digest)
    token = context.set_actor(RECIPIENT)
    try:
        result = delivery.deliver_subscription(sub)
    finally:
        context.reset_actor(token)
    assert result["status"] == "ok" and len(sent) == 1, result
    assert SUBSCRIBER not in str(sent[0]) and RECIPIENT not in str(sent[0])
    event, = Ledger.default().events(kind="brief.delivered", conn_id=source)
    assert SUBSCRIBER not in str(event["payload"])
    assert store.get_subscription(sub.id).scheduled_by == SUBSCRIBER
    assert event["payload"]["delivery_actor"] == "briefing:" + sub.id
    if content == "briefing":
        row, = deliveries.deliveries_of(source, entry, scope_key=source)["deliveries"]
        assert row["id"] == result["delivery_id"] and row["scheduled_by"] == SUBSCRIBER
        assert row["schedule_owner"] == row["schedule_approved_by"] == OWNER
        assert row["publication_owner"] is None and row["approved_by"] is None
        assert row["delivery_actor"] == "briefing:" + sub.id
        assert row["generated_by"] == "agent:briefer"
    else:
        assert not Ledger.default().artifacts_of_kind(deliveries.KIND, conn_id=source)


def test_workspace_preview_does_not_publish_before_approval(source, edition, monkeypatch):
    item = workspace.Source(source, "Team", "east")
    guide.save(source, item.schema, guide.BriefingGuide(), by="user:" + OWNER, publish=True)
    monkeypatch.setattr(workspace, "sources_for", lambda ws: [item])
    monkeypatch.setattr(workspace, "edit", lambda *a: ([0], [{}]))
    monkeypatch.setattr(ranges, "resolve_for", lambda *a, **kw: (edition, ""))
    monkeypatch.setattr(workspace, "keep_entry", lambda *a: pytest.fail("cached preview"))
    monkeypatch.setattr(brief_versions, "record", lambda *a, **kw: pytest.fail("versioned preview"))
    compose = write.compose

    def build(*args, **kwargs):
        assert not kwargs["persist"] and not kwargs["may_start_analysis"]
        kwargs["llm"] = object()
        return compose(*args, **kwargs, known=lambda *a: [],
                       runner=lambda: nullcontext((None, "duckdb")))

    monkeypatch.setattr(write, "compose", build)
    sub = BriefSubscription(id="preview", conn_id=source, name="Preview", content="briefing", period="week",
                            workspace_id="team", workspace_wide=True)
    with workspace_scope("team"):
        result = delivery.preview_subscription(sub)
    assert result["status"] == "preview" and not result["sent"], result
    assert "1 sources" in result["summary"]


def test_guide_editions_stay_on_named_release_after_many_drafts(source):
    published = guide.save(source, None, guide.BriefingGuide(business="Confirmed"),
                           by="user:" + OWNER, publish=True)
    for index in range(105):
        guide.save(source, None, guide.BriefingGuide(business=f"Draft {index}"), by="user:" + SUBSCRIBER)
    used, version = guide.current(source)
    assert used.business == "Confirmed"
    assert version.version == published.version and version.by == "user:" + OWNER
    data = exploration._guide_out(source, None)
    assert data["guide"]["business"] == "Draft 104"
    assert data["editions_read"] == {"version": published.version, "state": "published"}
    assert data["published_version"] == published.version
    assert data["versions"][-1]["by"] == "user:" + OWNER
    assert guide.publish(source, None, version=published.version, by="user:" + SUBSCRIBER)
    assert guide.current(source)[1].by == "user:" + SUBSCRIBER


def test_old_publication_resolves_within_its_kind_and_org(source):
    from pramanyx.kernel import lifecycle
    from pramanyx.routers import lifecycle as routes

    key = "fixture:" + source
    original = lifecycle.record("example", key, {"value": 11}, "published", by="user:" + OWNER)
    for i in range(101):
        lifecycle.save_draft("example", key, {"value": i})
    with context.using_org("different"):
        lifecycle.record("example", key, {"value": 200}, "published", by="user:" + SUBSCRIBER)
    lifecycle.record("unrelated", key, {"value": 15}, "published", by="user:" + SUBSCRIBER)
    public = lifecycle.resolve("example", key)
    assert public and public.artifact_id == original.artifact_id
    assert lifecycle.revision("example", key, version=original.version) == original
    assert lifecycle.revision("unrelated", key, version=original.version) is None
    response = routes.get_history("example", key)
    assert response.published_version == original.version
    assert response.revisions[-1].publication_owner == "user:" + OWNER
    assert response.editor_version == 102


def test_dashboard_publication_outlives_history_page(published):
    ledger = Ledger.default()
    home = published
    original = versions.published(home.key)
    row = ledger.artifact_latest(home.key)
    draft = dict(row["payload"], _lifecycle={"state": "draft"})
    for _ in range(1001):
        ledger.artifact_write(versions.KIND, home.key, draft, conn_id=home.connection_id)
    historical = {**original, "current": False}
    assert versions.published(home.key) == historical
    assert versions.version(home, original["version"]) == historical
    assert versions.latest(home)["published_version"] == original["version"]
