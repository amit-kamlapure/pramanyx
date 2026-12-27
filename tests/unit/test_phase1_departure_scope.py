"""Private shared ledger, synthetic sessions and identical target/source names. No transport."""
import json

import pytest
from fastapi.testclient import TestClient

from pramanyx.govern import attention, departure, departure_store as store
from pramanyx.kernel.ledger import Ledger
from pramanyx.org.context import DEFAULT_ORG_ID, current_org_id, using_org
from pramanyx.rbac import agent_gate, store as roles
from pramanyx.security import sessions
from pramanyx.security.authz import Principal


@pytest.fixture(autouse=True)
def private(tmp_path, monkeypatch):
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    monkeypatch.setenv("PRAMANYX_RBAC_AUTO_BOOTSTRAP", "0")
    monkeypatch.setenv("PRAMANYX_OIDC_ISSUER", "https://fixture.invalid")
    monkeypatch.setenv("PRAMANYX_OIDC_AUDIENCE", "receipts")
    monkeypatch.delenv("PRAMANYX_DEPLOYMENT_ORG", raising=False)
    monkeypatch.setenv("PRAMANYX_DEPARTURES_DB", str(tmp_path / "departures.db"))
    monkeypatch.setenv("PRAMANYX_SYSTEM_DB", str(tmp_path / "ledger.db"))
    monkeypatch.setattr(roles, "_DB_PATH", tmp_path / "roles.db")


def client(org, role="analyst"):
    from pramanyx.api import app

    person = role + "@fixture.invalid"
    roles.assign_role(org, person, role)
    cookie, _ = sessions.mint(Principal(org_id=org, user_id=person))
    return TestClient(app, cookies={sessions.COOKIE: cookie})


def row(org, key, state="departed", **fields):
    return store.record_departure(**{
        "id": key, "org_id": org, "kind": "notify", "state": state, "origin": "unattended",
        "target": "inbox", "addressed_to": "editor", "automation_id": "weekly",
        "investigation_id": "analysis", "receipt": json.dumps({"line": key}),
        "checks": json.dumps({"mission": "quality"}), **fields,
    })


def test_receipt_pages_filter_before_limit_and_summary_counts_only_own_work():
    row("east", "older", "held_probation", ts="2020-01-01T00:00:00Z")
    row("west", "newer", "held_owner", question='{"subject":"private"}')
    east = client("east")
    page = east.get("/departures?limit=1&awaiting=true&addressed_to=editor&org_id=west")
    assert [r["id"] for r in page.json()["departures"]] == ["older"]
    summary = east.get("/departures/summary").json()
    assert summary["by_state"] == {"held_probation": 1}
    assert summary["total"] == summary["awaiting"] == summary["ask_door"]["held"] == 1
    assert east.get("/departures/older").json()["receipt"] == {"line": "older"}
    assert client("west").get("/departures/newer").status_code == 200
    with using_org("east"):
        assert [r["id"] for r in store.departures_for(investigation_id="analysis", limit=1)] == ["older"]
        assert store.summary_counts(since="2021") == {"by_state": {}, "total": 0, "awaiting": 1}


@pytest.mark.parametrize("operation", ["read", "verdict", "answer"])
def test_foreign_receipt_is_missing_before_any_side_effect(operation, monkeypatch):
    from pramanyx.feedback import verdicts
    from pramanyx.semantic import ambiguity_ledger

    calls = []
    monkeypatch.setattr(verdicts, "record_verdict", lambda **kw: calls.append("feedback"))
    monkeypatch.setattr(ambiguity_ledger, "crystallize_user_choice", lambda *a, **kw: calls.append("choice"))
    row("west", "foreign", "held_owner", question='{"subject":"orders","readings":[{"label":"gross"}]}')
    east = client("east")
    path = "/departures/foreign"
    if operation == "read":
        response = east.get(path)
    elif operation == "verdict":
        response = east.post(path + "/verdict", json={"verdict": "accept", "org_id": "west"})
    else:
        response = east.post(path + "/answer", json={"reading": "gross"})
    assert response.status_code == 404, response.text
    assert response.json() == east.get("/departures/missing").json()
    assert not calls
    with using_org("west"):
        saved = store.get_departure("foreign")
        assert saved["verdict"] == saved["answer"] == ""
    if operation == "answer":
        own = client("west").post(path + "/answer", json={"reading": "gross"})
        assert own.json()["departure"]["answer"] == "gross" and calls == ["choice"]
    elif operation == "verdict":
        own = client("west").post(path + "/verdict", json={"verdict": "accept"})
        assert own.json()["departure"]["verdict"] == "accept" and calls == ["feedback"]


def test_other_org_cannot_change_receipt_or_transport_outcome():
    row("west", "sent")
    row("west", "pending")
    with using_org("east"):
        store.record_delivery("sent", "not_delivered")
        store.hold_before_transport("pending", "revoked")
        assert store.record_answer("pending", "answer") is None
        assert store.mark_departure("sent", "reject") is None
    with using_org("west"):
        assert store.get_departure("sent")["delivery"] == ""
        assert store.get_departure("pending")["state"] == "departed"
        store.record_delivery("sent", "uncertain")
        store.hold_before_transport("pending", "revoked")
        assert store.get_departure("sent")["delivery"] == "uncertain"
        assert store.get_departure("pending")["state"] == "held"


def test_foreign_marks_cannot_graduate_or_penalize_and_existing_denials_stand(monkeypatch):
    from pramanyx.automations import store as chains

    lookups = []
    monkeypatch.setattr(chains, "get_automation", lambda key: lookups.append(key))
    for i in range(departure.GRADUATION_MIN_MARKED):
        row("west", f"accept-{i}", verdict="accept")
    row("west", "unread", "held_probation", ts="2020-01-01T00:00:00Z")
    row("east", "own", "held_probation", investigation_id="")
    path = "/departures/own/verdict"
    body = {"verdict": "accept"}
    east = client("east")
    assert client("east", "viewer").post(path, json=body).status_code == 403
    agent = {agent_gate.AGENT_HEADER: agent_gate.AGENT_MARK}
    assert east.post(path, json=body, headers=agent).status_code == 403
    assert east.get("/departures/own").json()["verdict"] == ""
    result = east.post(path, json=body).json()
    assert result["precision"] == {"automation_id": "weekly", "marked": 1, "counts": {"accept": 1},
                                   "precision": 1.0, "unlanded": 0}
    assert not result["graduated"] and not lookups
    assert east.get("/departures/precision/weekly").json()["marked"] == 1
    assert client("west").get("/departures/precision/weekly").json()["unlanded"] == 1


@pytest.mark.parametrize("manual", [False, True])
def test_a_historical_id_cannot_graduate_another_organizations_schedule(tmp_path, monkeypatch, manual):
    from pramanyx.automations import store as chains
    from pramanyx.automations.models import Automation
    from pramanyx.metastore import store as catalog
    from pramanyx.workspace import store as spaces

    monkeypatch.setattr(chains, "_DB_PATH", tmp_path / "chains.db")
    monkeypatch.setattr(catalog, "_DB_PATH", tmp_path / "catalog.db")
    monkeypatch.setattr(spaces, "_DB_PATH", tmp_path / "spaces.db")
    chains._init_schema()
    workspaces = {}
    for org in ("east", "west"):
        with using_org(org):
            workspaces[org] = spaces.create_workspace("Private fixture", connection_ids=["fixture"]).id
            catalog.add_grant("user:analyst@fixture.invalid", "workspace:" + workspaces[org], "catalog_read")
    with using_org("west"):
        chains.upsert_automation(Automation(
            id="weekly", name="Fixture", conn_id="fixture", workspace_id=workspaces["west"],
            conditions=[{"kind": "schedule", "config": {"cron": "0 9 * * *"}}],
            effects=[{"kind": "notify", "config": {"trigger_id": "absent"}}],
            probation=True, declared_by="user:analyst@fixture.invalid"))

    def graduate(org):
        reader = client(org)
        reader.headers["X-Pramanyx-Workspace"] = workspaces[org]
        if manual:
            return reader.post("/automations/weekly/graduate")
        for i in range(departure.GRADUATION_MIN_MARKED):
            key = row(org, f"{org}-{i}", "held_probation", investigation_id="", conn_id="fixture")
            response = reader.post(f"/departures/{key}/verdict", json={"verdict": "accept"})
            assert response.status_code == 200, response.text
        return response

    result = graduate("east")
    if manual:
        assert result.status_code == 404
    else:
        assert not result.json()["graduated"]
    assert chains.get_automation("weekly").probation
    assert client("east").post("/automations/weekly/graduate", headers={
        "X-Pramanyx-Workspace": workspaces["west"]}).status_code == 404
    assert client("west").post("/automations/weekly/graduate").status_code == 404
    assert graduate("west").status_code == 200
    assert not chains.get_automation("weekly").probation


def test_schedule_replaced_between_review_and_write_stays_on_probation(tmp_path, monkeypatch):
    from pramanyx.automations import store as chains
    from pramanyx.automations.models import Automation

    monkeypatch.setattr(chains, "_DB_PATH", tmp_path / "chains.db")
    chains._init_schema()
    reviewed = chains.upsert_automation(Automation(
        id="weekly", name="Receipt race", conn_id="fixture", workspace_id="earlier",
        conditions=[{"kind": "schedule", "config": {"cron": "0 9 * * *"}}],
        effects=[{"kind": "notify", "config": {"trigger_id": "absent"}}], probation=True))
    assert chains.delete_automation(reviewed.id)
    chains.upsert_automation(reviewed.model_copy(update={"workspace_id": "replacement"}))
    assert chains.set_probation(reviewed.id, False, expected=reviewed) is None
    assert chains.get_automation(reviewed.id).probation


def judge(org, text, **kw):
    return departure.gate_departure(kind="notify", org_id=org, conn_id="", target="inbox",
                                     text=text, source_id="weekly", **kw)


def test_missing_signed_worker_scope_does_not_charge_bootstrap():
    with using_org(DEFAULT_ORG_ID):
        assert judge("", "Orders steady.").state == "held_budget"
        exempt = departure.gate_departure(kind="ledger_event", org_id="", conn_id="",
                                           target="machine", text="Record ready.")
        assert exempt.guards["attention"] == "exempt"
        assert store.list_departures() == []


def test_budget_counts_and_held_pages_do_not_cross_organizations():
    row("east", "ours", "held_budget", ts="2020-01-01T00:00:00Z")
    row("west", "theirs", "held_budget")
    row("west", "spent")
    with using_org("east"):
        assert store.count_departed_to("editor", since="") == 0
        assert store.count_departed_bearing("quality", since="") == 0
        assert [r["id"] for r in store.held_bearing("quality", limit=1)] == ["ours"]
        assert [r["id"] for r in store.held_by_budget(limit=1)] == ["ours"]
    budget = client("east").get("/attention/budget?addressee=inbox").json()
    assert budget["used"] == budget["held_count"] == 0
    west = client("west").get("/attention/budget?addressee=inbox").json()
    assert west["used"] == west["held_count"] == 1


def test_overrides_and_real_worker_charge_follow_recorded_org(monkeypatch):
    east, west = client("east"), client("west")
    for reader, slots in ((east, 0), (west, 1)):
        response = reader.post("/attention/slots", json={"addressee": "inbox", "slots": slots})
        assert response.json()["set_to"] == slots
    with using_org("west"):
        assert judge("east", "Orders steady.").state == "held_budget"
        assert current_org_id() == "west"
    with using_org("east"):
        assert judge("west", "Orders steady.").state == "departed"
        assert judge("west", "Returns stable.").state == "held_budget"
        assert current_org_id() == "east"
    reopened = Ledger(Ledger.default().path)
    monkeypatch.setattr(Ledger, "default", staticmethod(lambda: reopened))
    for reader, slots in ((east, 0), (west, 1)):
        budget = reader.get("/attention/budget?addressee=inbox").json()
        assert budget["used"] == budget["slots"] == slots
        assert budget["held_count"] == 1


def test_worker_mission_charge_uses_decision_scope():
    row("east", "spent")
    triage = {"mission": {"score": 1, "missions": [
        {"mission": "quality", "name": "Quality", "interruptions_per_week": 1}]}}
    with using_org("east"):
        assert judge("west", "Orders steady.", triage=triage).state == "departed"
        assert judge("west", "Returns steady.", triage=triage).state == "held_budget"


def test_unassigned_history_and_overrides_stay_local(monkeypatch):
    row("", "legacy")
    row(DEFAULT_ORG_ID, "named")
    Ledger.default().kv_put(attention.KV_STORE, "inbox", 3)
    for signed, org in ((True, DEFAULT_ORG_ID), (False, "other")):
        monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", str(int(signed)))
        with using_org(org):
            assert store.get_departure("legacy") is None
            assert store.mark_departure("legacy", "reject") is None
            assert attention.slots_for("inbox") == (0 if signed else attention.DEFAULT_SLOTS_PER_WEEK)
            assert store.summary_counts()["total"] == int(signed)
            if signed:
                assert store.summary_counts(org_id="")["total"] == 0
    with using_org(DEFAULT_ORG_ID):
        assert attention.slots_for("inbox") == 3
        assert attention.used_this_week("inbox") == 2
        assert store.summary_counts()["total"] == 2
        assert store.mark_departure("legacy", "correct")["org_id"] == ""
        assert store.precision_for("weekly")["counts"] == {"correct": 1}


@pytest.mark.parametrize("previous", [0, 1, 48291, None])
def test_unassigned_budget_stops_signed_delivery_without_disclosing_the_limit(previous):
    ledger = Ledger.default()
    ledger.kv_put(attention.KV_STORE, "inbox", previous)
    row("east", "already-spent")
    with using_org("west"):
        outcome = judge("east", "Returns steady.")
    assert outcome.state == "held_budget"
    assert judge(DEFAULT_ORG_ID, "Stock stable.").state == "held_budget"
    reader = client("east")
    budget = reader.get("/attention/budget?addressee=inbox")
    assert "no-store" in budget.headers.get("cache-control", "")
    data = budget.json()
    assert data["slots"] == data["left"] == 0 and data["used"] == 1
    assert data["on_hold"] and not data["can_set"] and "review" not in data
    receipt = reader.get("/departures/" + outcome.record_id).json()
    assert receipt["state"] == "held_budget" and receipt["remedy"]["guards"][0]["action"] == ""
    for surface in (data, receipt, reader.get("/attention/held").json()):
        text = json.dumps(surface).lower()
        assert "legacy" not in text and "unassigned" not in text and "set slots" not in text
        assert "48291 slots" not in text and "of 48291" not in text
    assert reader.post("/attention/slots", json={"addressee": "inbox", "slots": 10}).status_code == 403
    assert ledger.kv_get(attention.KV_STORE, "inbox") == previous


def test_only_current_human_admin_can_confirm_a_limit_for_this_org_and_target(monkeypatch):
    from pramanyx.security import delegation

    ledger = Ledger.default()
    for target in ("inbox", "second"):
        ledger.kv_put(attention.KV_STORE, target, 48291)
    path, save = "/attention/budget?addressee=inbox", "/attention/slots"
    admin, other = client("east", "owner"), client("west", "owner")
    data = admin.get(path).json()
    assert data["on_hold"] and data["can_set"] and "this organization" in data["note"]
    assert "48291" not in json.dumps(data)
    confirm = {"X-Pramanyx-Budget-Review": data["review"]}
    body = {"addressee": "inbox", "slots": 1}
    assert admin.post(save, json=body).status_code == 409
    assert other.post(save, json=body, headers=confirm).status_code == 409
    assert admin.post(save, json={**body, "addressee": "second"}, headers=confirm).status_code == 409
    token, _ = delegation.mint("owner@fixture.invalid", "east")
    for headers in ({agent_gate.AGENT_HEADER: agent_gate.AGENT_MARK}, {delegation.HEADER: token}):
        assert "review" not in admin.get(path, headers=headers).json()
        assert admin.post(save, json=body, headers={**headers, **confirm}).status_code == 403
    assert roles.revoke_role("east", "owner@fixture.invalid", "owner")
    roles.assign_role("east", "owner@fixture.invalid", "analyst")
    assert "review" not in admin.get(path).json()
    assert admin.post(save, json=body, headers=confirm).status_code == 403
    assert judge("east", "Delivery pending.").state == "held_budget"

    admin = client("east", "owner")
    assert admin.post(save, json=body, headers=confirm).status_code == 200
    assert admin.post(save, json={**body, "slots": 99}, headers=confirm).status_code == 409
    assert client("east").post(save, json={**body, "slots": 99}).status_code == 403
    assert ledger.kv_get(attention.KV_STORE, "inbox") == 48291
    reopened = Ledger(ledger.path)
    monkeypatch.setattr(Ledger, "default", staticmethod(lambda: reopened))
    assert admin.get(path).json()["slots"] == 1
    assert judge("east", "Delivery pending.").state == "departed"
    assert judge("east", "Second update.").state == "held_budget"
    assert judge("west", "Delivery pending.").state == "held_budget"
    west = other.get(path).json()
    assert west["on_hold"] and west["slots"] == 0
    assert other.post(save, json={**body, "slots": 0},
                      headers={"X-Pramanyx-Budget-Review": west["review"]}).status_code == 200
    assert judge("west", "Still blocked.").state == "held_budget"


@pytest.mark.parametrize("failure", ["old", "scoped", "count"])
def test_unreadable_budget_never_allows_a_signed_send(monkeypatch, failure):
    ledger = Ledger.default()
    ledger.kv_put(attention.KV_STORE, "inbox", 0)
    original = ledger.kv_get

    def read(namespace, *args):
        if namespace == (attention.KV_STORE if failure == "old" else "attention_slots:east"):
            raise RuntimeError("private fixture error")
        return original(namespace, *args)

    if failure == "count":
        monkeypatch.setattr(store, "count_departed_to", lambda *a, **kw: 1 / 0)
    else:
        monkeypatch.setattr(ledger, "kv_get", read)
    decision = judge("east", "Do not send.")
    assert decision.state == "held_budget"
    assert "private fixture error" not in str(decision)


def test_pinned_signed_org_cannot_implicitly_adopt_zero_or_lose_it_to_a_stale_review(monkeypatch):
    monkeypatch.setenv("PRAMANYX_DEPLOYMENT_ORG", "east")
    ledger = Ledger.default()
    ledger.kv_put(attention.KV_STORE, "inbox", 0)
    operator = client("east", "owner")
    review = operator.get("/attention/budget?addressee=inbox").json()["review"]
    with using_org("east"):
        with pytest.raises(PermissionError):
            attention.set_slots("inbox", 20)
        assert judge("east", "Still held.").state == "held_budget"
        assert attention.slots_for("another") == attention.DEFAULT_SLOTS_PER_WEEK

    insert = ledger.kv_put_if_absent

    def simultaneous_save(namespace, key, value, **kwargs):
        assert insert(namespace, key, 0)
        return insert(namespace, key, value, **kwargs)

    monkeypatch.setattr(ledger, "kv_put_if_absent", simultaneous_save)
    response = operator.post("/attention/slots", json={"addressee": "inbox", "slots": 7},
                             headers={"X-Pramanyx-Budget-Review": review})
    assert response.status_code == 409
    assert ledger.kv_get("attention_slots:east", "inbox") == 0
    assert judge("east", "Remains on hold.").state == "held_budget"


def test_unassigned_weekly_use_cannot_reopen_an_exhausted_default(monkeypatch):
    # The old count included unassigned history even without a saved override.
    # Neither that usage nor another named organization's usage is a signed read.
    for i in range(attention.DEFAULT_SLOTS_PER_WEEK - 1):
        row("", f"past-{i}")
    row("", "failed", delivery="not_delivered")
    row("west", "west-only")
    with using_org("east"):
        assert attention.slots_for("inbox") == attention.DEFAULT_SLOTS_PER_WEEK
        row("east", "last", delivery="uncertain")
        assert judge("east", "Orders stable.").state == "held_budget"
        assert attention.used_this_week("inbox") == 1
        current = attention.budget_view("inbox")
        assert current["on_hold"] and not current["can_set"] and "review" not in current
        assert current["used"] == 1 and current["left"] == 0
        assert attention.slots_for("elsewhere") == attention.DEFAULT_SLOTS_PER_WEEK
        monkeypatch.setattr(attention, "week_start", lambda now=None: "2999-01-01T00:00:00Z")
        assert attention.slots_for("inbox") == attention.DEFAULT_SLOTS_PER_WEEK
