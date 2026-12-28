"""Private schedule-owner checks. No provider, warehouse or outbound transport."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException, Request, Response

from pramanyx.briefing import approval, deliveries, delivery, guide, store, versions, workspace
from pramanyx.briefing.models import BriefSubscription
from pramanyx.db import registry
from pramanyx.govern import departure, departure_store
from pramanyx.identity import provisioning
from pramanyx.kernel.ledger import Ledger
from pramanyx.metastore import store as catalog
from pramanyx.notifications import executor
from pramanyx.notifications import store as triggers
from pramanyx.notifications.models import ActionTrigger
from pramanyx.org import context
from pramanyx.rbac import groups
from pramanyx.rbac.store import assign_role
from pramanyx.routers import briefs
from pramanyx.security.authz import Principal
from pramanyx.workspace import store as spaces
from pramanyx.workspace.context import workspace_scope


@pytest.fixture
def lab(tmp_path, monkeypatch):
    org = "private-" + uuid4().hex
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    monkeypatch.setenv("PRAMANYX_DEPLOYMENT_ORG", org)
    monkeypatch.setenv("PRAMANYX_SCIM_REQUIRED", "1")
    monkeypatch.setenv("PRAMANYX_DEPARTURES_DB", str(tmp_path / "departures.db"))
    monkeypatch.setattr(registry, "REGISTRY_DB", tmp_path / "registry.db")
    monkeypatch.setattr(spaces, "_DB_PATH", tmp_path / "workspaces.db")
    monkeypatch.setattr(catalog, "_DB_PATH", tmp_path / "catalog.db")
    monkeypatch.setattr(store, "_PATH", tmp_path / "schedules.json")
    ledger = Ledger(tmp_path / "ledger.db")
    monkeypatch.setattr(Ledger, "default", staticmethod(lambda: ledger))
    with context.using_org(org):
        conn = registry.add_connection("Synthetic", "duckdb", str(tmp_path / "empty.duckdb"))
        admin, owner, editor = (Principal(name + "@example.invalid", org) for name in ("admin", "owner", "editor"))
        for actor in (admin, owner, editor):
            person = provisioning.save(org, {"email": actor.user_id, "active": True})
            assert provisioning.allowed(org, actor.user_id, person["cutoff"] + 1, actor.user_id)
            assign_role(org, actor.user_id, "owner" if actor == admin else "analyst")
        groups.upsert_group(org, "team", "Team")
        groups.add_member(org, "team", "user:" + editor.user_id)
        target = ActionTrigger("hook", "Fixture", "webhook", "https://private.invalid/example",
                               headers={"X-Fixture": "private-value"})
        monkeypatch.setattr(triggers, "get_trigger", lambda key: target if key == target.id else None)
        send = Mock(return_value=SimpleNamespace(status="ok", http_status=200, error=None))
        monkeypatch.setattr(executor, "fire_action", send)
        monkeypatch.setattr(delivery, "_turned_off", lambda sub: "")
        monkeypatch.setattr(delivery, "_paused_on_ended_data", lambda sub: "")

        def build(sub):
            brief = {"period": {"period": "week", "covers": "one", "measured": [{"name": "N", "current": 2}]}}
            brief["version"] = versions.record(conn, brief, scope_key=conn, range_key="one", recipe="week")
            return {"summary": "Report", "markdown": "Report", "brief": brief, "held_lines": []}

        builder = Mock(side_effect=build)
        monkeypatch.setattr(delivery, "build_period_departure", builder)
        draft = BriefSubscription(conn_id=conn, content="briefing", name="Brief", trigger_id="hook",
                                  approval_record={"legacy_scope": "forged"})
        ws = next(w.id for w in spaces.list_workspaces() if w.is_default)
        for actor in (owner, editor):
            catalog.add_grant("user:" + actor.user_id, "workspace:" + ws, "catalog_read")
        with workspace_scope(ws):
            sub = store.save_subscription(draft, created_by=editor.user_id)
            assert sub.workspace_id == ws
            yield SimpleNamespace(org=org, conn=conn, ledger=ledger, admin=admin, owner=owner, editor=editor,
                                  sub=sub, target=target, send=send, builder=builder)


def appoint(lab):
    return approval.assign_owner(lab.sub.id, lab.owner.user_id, principal=lab.admin)


def approve(lab, sub=None):
    pending = sub or appoint(lab)
    return approval.approve_schedule(pending.id, principal=lab.owner, expected_scope=pending.to_dict()["approval"]["scope"])


def assert_blocked(code, call, *args, **kwargs):
    with pytest.raises(HTTPException) as err:
        call(*args, **kwargs)
    assert err.value.status_code == code


def test_only_admin_appoints_and_only_actual_owner_can_review(lab):
    sub = lab.sub
    assert sub.to_dict()["approval"]["state"] == "unassigned"
    assert "approval_record" not in sub.to_dict()
    assert delivery.deliver_subscription(sub)["status"] == "held"
    lab.builder.assert_not_called()
    for principal in (None, lab.editor, Principal("service:test", lab.org), Principal(lab.admin.user_id, "elsewhere")):
        assert_blocked(403, approval.assign_owner, sub.id, lab.owner.user_id, principal=principal)
    for who in ("anonymous", "user:" + lab.owner.user_id, "service:test", "agent:briefer", "unknown@example.invalid"):
        assert_blocked(422, approval.assign_owner, sub.id, who, principal=lab.admin)
    pending = appoint(lab)
    state = pending.to_dict()["approval"]
    assert state == approval.approval_status(pending)
    assert set(state) == {"state", "owner_id", "assigned_by", "assigned_at", "approved_by", "approved_at", "scope"}
    assert state["state"] == "pending" and state["scope"] and not state["approved_by"]
    assert state["owner_id"] == lab.owner.user_id and state["assigned_by"] == lab.admin.user_id
    assert delivery.deliver_subscription(pending, persist=False)["status"] == "held"
    assert_blocked(403, approval.approve_schedule, sub.id, principal=lab.admin, expected_scope=state["scope"])
    assert_blocked(409, approval.approve_schedule, sub.id, principal=lab.owner, expected_scope="")
    new = appoint(lab)
    assert_blocked(409, approval.approve_schedule, sub.id, principal=lab.owner, expected_scope=state["scope"])
    approved = approve(lab, new)
    assert approve(lab, approved).to_dict()["approval"] == approved.to_dict()["approval"]
    assert "private-value" not in str(store.review_row(sub.id)) and "private.invalid" not in str(approved.to_dict())
    assert delivery.deliver_subscription(approved)["status"] == "ok"
    assert delivery.deliver_subscription(approved)["status"] == "ok"
    assert lab.send.call_count == 2
    version, = lab.ledger.artifacts_of_kind(versions.KIND, conn_id=lab.conn)
    assert version["payload"]["generated_by"] == "agent:briefer"
    assert version["payload"]["publication_owner"] == version["payload"]["schedule_approved_by"] == lab.owner.user_id
    assert version["payload"]["approved_by"] is None
    assert versions.generation()["publication_owner"] is None
    records = lab.ledger.artifacts_of_kind(deliveries.KIND, conn_id=lab.conn)
    assert len(records) == 2
    for row in records:
        assert row["payload"]["schedule_owner"] == lab.owner.user_id
        assert row["payload"]["scheduled_by"] == lab.editor.user_id
    assert lab.owner.user_id not in str(lab.send.call_args)


@pytest.mark.parametrize("change", [
    {"reader": "group:team"}, {"schema_name": "another"}, {"period": "day"},
    {"channel": "#elsewhere"}, {"workspace_wide": True, "workspace_id": "other"},
    {"trigger_id": "another"}, {"conn_id": "another"}, {"bot_id": "another"},
])
def test_only_material_edits_invalidate_permanently_and_stale_save_cannot_restore(lab, change):
    sub = approve(lab)
    proof = sub.to_dict()["approval"]
    sub.name, sub.send_cron, sub.enabled = "Rename", "0 11 * * *", False
    assert store.save_subscription(sub).to_dict()["approval"] == proof
    assert delivery.deliver_subscription(sub)["status"] == "held"
    sub.enabled = True
    updated = store.save_subscription(sub.model_copy(update=change))
    state = updated.to_dict()["approval"]
    assert state["state"] == "reapproval_required" and not state["approved_at"]
    reverted = store.save_subscription(sub)
    assert reverted.to_dict()["approval"]["state"] == "reapproval_required"
    assert_blocked(409, approval.approve_schedule, sub.id, principal=lab.owner, expected_scope=proof["scope"])
    assert delivery.deliver_subscription(reverted)["status"] == "held"
    lab.send.assert_not_called()
    assert approve(lab, reverted).to_dict()["approval"]["state"] == "approved"


@pytest.mark.parametrize("change", ["edit", "delete", "pause", "reassign", "suspend", "retarget", "members", "guide"])
def test_change_at_last_departure_check_holds_without_restoring_stale_schedule(lab, change, monkeypatch):
    lab.sub.reader = "group:team"
    store.save_subscription(lab.sub)
    sub = approve(lab)
    gate = departure.gate_departure

    def late(**kwargs):
        verdict = gate(**kwargs)
        assert not verdict.held
        if change == "edit":
            store.save_subscription(sub.model_copy(update={"schema_name": "new"}))
        elif change == "delete":
            assert store.delete_subscription(sub.id)
        elif change == "pause":
            store.save_subscription(sub.model_copy(update={"enabled": False}))
        elif change == "reassign":
            approval.assign_owner(sub.id, lab.editor.user_id, principal=lab.admin)
        elif change == "suspend":
            _, (profile,) = provisioning.search(lab.org, "username", lab.owner.user_id, 0, 1)
            provisioning.save(lab.org, {"email": lab.owner.user_id, "active": False}, previous=profile)
        elif change == "retarget":
            lab.target.url = "https://different.invalid"
        elif change == "members":
            groups.add_member(lab.org, "team", "user:" + lab.admin.user_id)
        else:
            guide.save(lab.conn, None, guide.BriefingGuide(), by="user:" + lab.editor.user_id, publish=True)
        return verdict

    monkeypatch.setattr(departure, "gate_departure", late)
    result = delivery.deliver_subscription(sub)
    assert result["status"] == "held" and not result["sent"] and result["markdown"] is None, result
    assert departure_store.get_departure(result["departure_id"])["state"] == "held"
    lab.send.assert_not_called()
    assert not lab.ledger.artifacts_of_kind(deliveries.KIND, conn_id=lab.conn)
    live = store.get_subscription(sub.id)
    if change == "delete":
        assert live is None
    elif change == "pause":
        assert not live.enabled
    else:
        assert live.to_dict()["approval"]["state"] in {"pending", "reapproval_required"}


def _request(actor):
    request = Request({"type": "http", "headers": []})
    request.state.principal = actor
    return request


def test_create_immediately_schedules_but_first_copy_waits_for_approval(lab):
    from pramanyx.automations.adopt import subscription_as_automation

    body = briefs._SubscriptionBody(conn_id=lab.conn, name="Today", trigger_id="hook",
                                    content="briefing", first_copy_now=True)
    row = briefs.create_briefing_subscription(body, _request(lab.editor))
    assert row["enabled"] and row["first_copy_now"] and row["approval"]["state"] == "unassigned"
    saved = store.get_subscription(row["id"])
    assert saved.scheduled_by == lab.editor.user_id and subscription_as_automation(saved).enabled
    assert delivery.deliver_subscription(saved)["status"] == "held"
    assert store.get_subscription(saved.id).enabled
    lab.builder.assert_not_called()
    lab.send.assert_not_called()


def test_missing_creator_on_a_new_schedule_cannot_grant_the_exception(lab):
    new = lab.sub.model_copy(update={"id": "", "approval_record": None})
    saved = store.save_subscription(new, created_by="")
    assert saved.enabled and not saved.scheduled_by
    assert saved.to_dict()["approval"]["state"] == "unassigned"
    assert delivery.deliver_subscription(saved)["status"] == "held"
    lab.builder.assert_not_called()
    lab.send.assert_not_called()


@pytest.mark.parametrize("pinned", [False, True])
def test_pre_policy_creator_does_not_authorize_publication(lab, pinned):
    raw = dict(lab.sub.storage_row(), id="known")
    raw.pop("approval_record")
    if pinned:
        raw["approval_record"] = {"legacy_scope": BriefSubscription(**raw).to_dict()["approval"]["scope"]}
    store._store().upsert(raw)
    sub = store.get_subscription("known")
    assert sub.to_dict()["approval"]["state"] == "unassigned"
    review = briefs.review_briefing_schedule(sub.id, _request(lab.editor), Response())
    assert not review["owner_unknown"] and not review["owner"] and not review["can_approve"]
    assert not review["can_assign"] and "Publication" in review["message"]
    sub.scheduled_by = ""  # A stale or altered caller cannot opt into the exception.
    for persist in (False, True):
        assert delivery.deliver_subscription(sub, persist=persist)["status"] == "held"
    assert store.get_subscription(sub.id).scheduled_by == lab.editor.user_id
    lab.builder.assert_not_called()
    lab.send.assert_not_called()
    pending = approval.assign_owner(sub.id, lab.owner.user_id, principal=lab.admin)
    assert delivery.deliver_subscription(approve(lab, pending))["status"] == "ok"


def test_unknown_owner_can_continue_until_appointment_without_rewriting_history(lab):
    raw = dict(lab.sub.storage_row(), id="unknown")
    raw.pop("approval_record")
    raw.pop("scheduled_by")
    store._store().upsert(raw)
    before = store.review_row("unknown")
    review = briefs.review_briefing_schedule("unknown", _request(lab.admin), Response())
    assert review["owner_unknown"] and "Owner unknown" in review["message"]
    assert review["can_assign"] and not review["owner"] and not review["approved"] and not review["can_approve"]
    assert store.review_row("unknown") == before
    old = store.get_subscription("unknown")
    assert delivery.deliver_subscription(old)["status"] == "ok"
    pinned = store.get_subscription(old.id)
    assert pinned.to_dict()["approval"]["state"] == "legacy" and not pinned.scheduled_by
    assert delivery.deliver_subscription(pinned)["status"] == "ok"
    change = briefs._ApprovalChange(action="assign", owner=lab.owner.user_id, revision=review["revision"])
    pending = briefs.change_briefing_approval(old.id, change, _request(lab.admin), Response())
    assert pending["owner"] == lab.owner.user_id and not pending["owner_unknown"] and not pending["approved"]
    assert delivery.deliver_subscription(old)["status"] == "held"
    assert lab.send.call_count == lab.builder.call_count == 2
    change = briefs._ApprovalChange(action="approve", revision=pending["revision"])
    approved = briefs.change_briefing_approval(old.id, change, _request(lab.owner), Response())
    assert approved["approved"] and not approved["owner_unknown"]
    assert delivery.deliver_subscription(store.get_subscription(old.id))["status"] == "ok"
    version, = lab.ledger.artifacts_of_kind(versions.KIND, conn_id=lab.conn)
    assert version["payload"]["publication_owner"] is None
    receipts = [r["payload"] for r in lab.ledger.artifacts_of_kind(deliveries.KIND, conn_id=lab.conn)]
    assert sorted(r.get("schedule_owner", "") for r in receipts) == ["", "", lab.owner.user_id]
    assert all(not r["scheduled_by"] and not r["publication_owner"] for r in receipts)


def test_signed_historical_scope_is_never_inferred_from_the_current_workspace(lab):
    raw = dict(lab.sub.storage_row(), id="unscoped")
    raw.pop("approval_record")
    raw.pop("workspace_id")
    raw.pop("scheduled_by")
    store._store().upsert(raw)
    old = store.save_subscription(store.get_subscription("unscoped"))
    result = delivery.deliver_subscription(old)
    assert result["status"] == "held" and "workspace is unknown" in result["error"]
    saved = store.get_subscription(old.id)
    assert not saved.workspace_id and saved.approval_record is None
    lab.builder.assert_not_called()
    lab.send.assert_not_called()


def test_only_creatorless_preexisting_rows_remain_legacy_until_first_material_edit(lab):
    raw = dict(lab.sub.storage_row(), id="old")
    raw.pop("approval_record")
    raw.pop("scheduled_by")
    store._store().upsert(raw)
    old = store.get_subscription("old")
    assert old.to_dict()["approval"]["state"] == "legacy"
    old.name = "Same scope"
    assert delivery.deliver_subscription(store.save_subscription(old))["status"] == "ok"
    old = store.get_subscription("old")
    assert old.to_dict()["approval"]["state"] == "legacy"
    assert not old.to_dict()["approval"]["approved_by"]
    lab.target.url = "https://different.invalid"
    assert delivery.deliver_subscription(old)["status"] == "held"
    old.period = "month"
    assert store.save_subscription(old).to_dict()["approval"]["state"] == "unassigned"
    assert delivery.deliver_subscription(old)["status"] == "held"
    assert lab.send.call_count == 1
    inserted = store.save_subscription(BriefSubscription(**dict(raw, id="not-an-existing-id")))
    assert inserted.to_dict()["approval"]["state"] == "unassigned"


def test_workspace_wide_owner_loses_access_during_final_catalog_review(lab, monkeypatch):
    # Both workspaces contain the connection. The owner's Default grant cannot
    # replace the grant for this schedule's specific workspace.
    spaces.create_workspace("Reports", [lab.conn], workspace_id="reports")
    subject = "user:" + lab.owner.user_id
    catalog.add_grant(subject, "workspace:reports", "catalog_read")
    lab.sub.workspace_wide, lab.sub.workspace_id = True, "reports"
    store.save_subscription(lab.sub)
    sources = [workspace.Source(lab.conn, "Reports", "east", ("orders",))]
    monkeypatch.setattr(workspace, "sources_for", lambda ws: sources)
    monkeypatch.setattr(delivery, "_workspace_departure", lab.builder)

    def revoke(ws):
        assert ws == "reports"
        assert catalog.revoke_grant(subject, "workspace:reports", "catalog_read")
        return sources

    sent = []

    def attempt(trigger, payload, *, before_send):
        monkeypatch.setattr(workspace, "sources_for", revoke)
        before_send()
        sent.append(payload)
        return SimpleNamespace(status="ok", http_status=200, error=None)

    lab.send.side_effect = attempt
    with workspace_scope("reports"):
        result = delivery.deliver_subscription(approve(lab))
    lab.builder.assert_called_once()
    lab.send.assert_called_once()
    assert not sent and result["status"] == "held" and "workspace" in result["error"], result
    assert result["summary"] is None and result["markdown"] is None
    assert departure_store.get_departure(result["departure_id"])["delivery"] == "not_delivered"


def test_workspace_approval_binds_catalog_and_in_app_run_before_generation(lab, monkeypatch):
    spaces.create_workspace("Team", [lab.conn], workspace_id="team")
    catalog.add_grant("user:" + lab.owner.user_id, "workspace:team", "catalog_read")
    lab.sub.workspace_wide, lab.sub.workspace_id, lab.sub.trigger_id = True, "team", ""
    store.save_subscription(lab.sub)
    sources = [workspace.Source(lab.conn, "Fixture", "east", ("orders",))]
    monkeypatch.setattr(workspace, "sources_for", lambda ws: list(sources))
    build = Mock(return_value={"summary": "Private", "markdown": ""})
    monkeypatch.setattr(delivery, "_workspace_departure", build)
    assert_blocked(404, appoint, lab)
    with workspace_scope("team"):
        assert delivery.deliver_subscription(lab.sub)["status"] == "held"
        build.assert_not_called()
        pending = appoint(lab)
        previous = pending.to_dict()["approval"]["scope"]
        sources.append(workspace.Source(lab.conn, "Fixture", "west"))
        assert_blocked(409, approval.approve_schedule, pending.id, principal=lab.owner, expected_scope=previous)
        verified = approve(lab, pending)
        assert delivery.deliver_subscription(verified)["sent"] is False
        sources.pop()
        assert delivery.deliver_subscription(verified)["status"] == "held"
        build.assert_called_once()
    lab.send.assert_not_called()


def test_stale_appointment_and_concurrent_approval_write_are_rejected(lab, monkeypatch):
    revision = lab.sub.to_dict()["approval"]["scope"]
    assert revision
    lab.target.channel = "#new"
    assert_blocked(409, approval.assign_owner, lab.sub.id, lab.owner.user_id,
                   principal=lab.admin, expected_scope=revision)
    pending = appoint(lab)
    save = store.replace_reviewed

    def concurrent(previous, reviewed):
        edited = store.get_subscription(pending.id)
        edited.period = "month"
        save(previous, edited)
        return save(previous, reviewed)

    monkeypatch.setattr(store, "replace_reviewed", concurrent)
    assert_blocked(409, approve, lab, pending)
    current = store.get_subscription(pending.id)
    assert current.period == "month" and current.to_dict()["approval"]["state"] == "pending"


def test_bot_rebinding_after_gate_is_held_even_if_channel_and_bot_id_are_unchanged(lab, monkeypatch):
    from pramanyx.slackbots import post
    from pramanyx.slackbots import store as bots
    from pramanyx.slackbots.models import SlackBot

    bot = SlackBot(id="fixture", name="Demo", team_id="first")
    monkeypatch.setattr(bots, "get_bot", lambda key: bot)
    monkeypatch.setattr(bots, "get_bot_decrypted", lambda key: bot.model_copy(update={"team_id": "second"}))
    monkeypatch.setattr(post, "post_as_bot", Mock())
    lab.sub.trigger_id, lab.sub.bot_id, lab.sub.channel = "", bot.id, "news"
    store.save_subscription(lab.sub)
    sub = approve(lab)
    result = delivery.deliver_subscription(sub)
    assert result["status"] == "held"
    assert departure_store.get_departure(result["departure_id"])["delivery"] == "not_delivered"
    post.post_as_bot.assert_not_called()


def test_observed_destination_change_requires_reapproval_even_after_revert(lab, tmp_path, monkeypatch):
    sub = approve(lab)
    reopened = Ledger(tmp_path / "ledger.db")
    monkeypatch.setattr(Ledger, "default", staticmethod(lambda: reopened))
    assert store.get_subscription(sub.id).to_dict()["approval"]["state"] == "approved"
    url = lab.target.url
    lab.target.url = "https://changed.invalid"
    assert delivery.deliver_subscription(sub)["status"] == "held"
    lab.target.url = url
    assert delivery.deliver_subscription(sub)["status"] == "held"
    live = store.get_subscription(sub.id)
    assert live.to_dict()["approval"]["state"] == "reapproval_required"
    lab.send.assert_not_called()
    assert delivery.deliver_subscription(approve(lab, live))["status"] == "ok"


def test_ledger_outage_cannot_authorize_from_a_stale_copy(lab, monkeypatch):
    sub = approve(lab)
    monkeypatch.setattr(lab.ledger, "kv_get", Mock(side_effect=OSError("offline")))
    result = delivery.deliver_subscription(sub)
    assert result["status"] == "held" and result["sent"] is False
    lab.builder.assert_not_called()
    lab.send.assert_not_called()


def test_in_app_issue_keeps_each_authorization_after_reuse_and_schedule_deletion(lab, monkeypatch, tmp_path):
    from contextlib import closing

    source = workspace.Source(lab.conn, "Private source", None)
    ws = lab.sub.workspace_id
    monkeypatch.setattr(workspace, "sources_for", lambda *a: [source])
    monkeypatch.setattr(workspace, "edit", lambda *a: ([0], [{}]))
    monkeypatch.setattr(guide, "current", lambda *a: (guide.BriefingGuide(), None))
    monkeypatch.setattr(workspace.ranges, "resolve_for", lambda *a, **kw: (SimpleNamespace(key="one"), ""))
    monkeypatch.setattr(workspace.write, "compose", lambda *a, **kw: {
        "scope": [lab.org, lab.conn, kw["scope_key"]], "text": "Private content",
        "period": {"covers": "today", "measured": [{"name": "Revenue", "current": 130}]}})
    saved = []
    monkeypatch.setattr(workspace, "keep_entry", lambda k, e: saved.append(e["workspace_issue"]["id"]))
    raw = dict(lab.sub.storage_row(), id="older", workspace_wide=True, trigger_id="")
    raw.pop("approval_record")
    raw.pop("scheduled_by")
    store._store().upsert(raw)
    old = store.get_subscription("older")
    assert delivery.preview_subscription(old)["status"] == "preview" and not saved
    assert delivery.deliver_subscription(old)["status"] == "ok"
    for actor in (lab.owner, lab.editor):
        pending = approval.assign_owner(old.id, actor.user_id, principal=lab.admin)
        assert delivery.deliver_subscription(pending)["status"] == "held"
        active = approval.approve_schedule(old.id, principal=actor, expected_scope=pending.to_dict()["approval"]["scope"])
        assert delivery.deliver_subscription(active)["status"] == "ok"
    assert store.delete_subscription(old.id)
    assert len(set(saved)) == len(saved) == 3
    lab.send.assert_not_called()
    assert not lab.ledger.artifacts_of_kind(deliveries.KIND, conn_id=lab.conn)
    version, = lab.ledger.artifacts_of_kind(versions.KIND, conn_id=lab.conn)
    assert not version["payload"]["publication_owner"]
    reopened = Ledger(tmp_path / "ledger.db")
    with closing(reopened._conn):
        rows = reopened.kv_load_all("workspace_briefing_issues:" + lab.org)
        assert set(rows) == set(saved)
        for issue, owner in zip(saved, [None, lab.owner.user_id, lab.editor.user_id], strict=True):
            row = rows[issue]
            assert row["publication_owner"] == row["schedule_approved_by"] == owner
            assert row["workspace_id"] == ws and row["scheduled_by"] is None
            assert row["versions"] == [version["id"]]
            assert "Private" not in str(row) and "Revenue" not in str(row)
