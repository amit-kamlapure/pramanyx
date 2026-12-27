"""Scheduled files use the recipient's policy and verify it again at the mail transport."""

import asyncio
import base64
import json
import re
import uuid
from email import policy
from email.parser import BytesParser
from pathlib import Path

import duckdb
import pytest

from pramanyx.automations import email
from pramanyx.briefing import delivery, store
from pramanyx.briefing.models import BriefSubscription
from pramanyx.cards.models import StoredCard
from pramanyx.dashboards import cards, versions
from pramanyx.dashboards.home import Home
from pramanyx.db import registry
from pramanyx.govern import departure_store
from pramanyx.integrations import broker
from pramanyx.metastore import store as catalog
from pramanyx.notifications import sent_once
from pramanyx.org import context
from pramanyx.rbac import groups, row_policy
from pramanyx.rbac.store import assign_role, revoke_role
from pramanyx.workspace import store as spaces
from pramanyx.workspace.context import workspace_scope

OWNER, READER = "owner@example.invalid", "reader@example.invalid"


@pytest.fixture
def scheduled(tmp_path, monkeypatch):
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    monkeypatch.setenv("PRAMANYX_DEPARTURES_DB", str(tmp_path / "departures.db"))
    monkeypatch.setattr(registry, "REGISTRY_DB", tmp_path / "sources.db")
    monkeypatch.setattr(store, "_PATH", tmp_path / "reports.json")
    monkeypatch.setitem(
        row_policy.ROW_POLICIES, "viewer", {"orders": "region = 'North'"}
    )
    path = tmp_path / "local.duckdb"
    with duckdb.connect(str(path)) as db:
        db.execute(
            "create table orders as select * from (values ('North',113), ('South',998)) t(region,amount)"
        )
    org = "pilot" + uuid.uuid4().hex[:8]
    with context.using_org(org):
        assign_role(org, OWNER, "analyst")
        assign_role(org, READER, "viewer")
        groups.upsert_group(org, "sales", "Sales")
        for person in [OWNER, READER]:
            groups.add_member(org, "sales", "user:" + person)
        cid = registry.add_connection("Reports", "duckdb", str(path))
        workspace = next(w.id for w in spaces.list_workspaces() if w.is_default)
        for person in (OWNER, READER):
            catalog.add_grant("user:" + person, "workspace:" + workspace, "catalog_read")
        home = Home(cid, OWNER, "reports")
        fixture = Path("web/lib/dashboards/premise.fixture.json").read_text()
        for key, name, col in [
            ("c7f3a001", "Amount", "sum(amount)"),
            ("c91b2002", "Orders", "count(*)"),
        ]:
            fixture = fixture.replace(key, key + org)
            cards.place(
                home,
                StoredCard(
                    id=key + org,
                    kind="kpi",
                    title=name,
                    sql=f"SELECT {col} FROM orders",
                ),
            )
        assert versions.keep(
            home,
            json.loads(fixture),
            approved_by="user:" + OWNER,
            source="author",
            written_by_model=False,
        ).kept
        assert versions.publish(
            home,
            [{"kind": "group", "id": "sales", "name": "Sales"}],
            approved_by="user:" + OWNER,
        ).kept
        sub = store.save_subscription(
            BriefSubscription(
                conn_id=cid,
                workspace_id=workspace,
                name="Weekly",
                content="dashboard",
                reader="user:" + OWNER,
                dashboard_owner=OWNER,
                dashboard="reports",
                email_to=READER,
                file_format="pdf",
            )
        )
        monkeypatch.setattr(email, "sending_connection", lambda *_: ("synthetic", ""))
        monkeypatch.setattr(broker, "fresh_access_token", lambda *_: "fake")
        mail = []

        def accept(url, **kwargs):
            assert url == email._SEND_URL
            raw = base64.urlsafe_b64decode(kwargs["json"]["raw"])
            mail.append(BytesParser(policy=policy.default).parsebytes(raw))
            return email.httpx.Response(200)

        monkeypatch.setattr(email.httpx, "post", accept)
        yield org, sub, mail


@pytest.mark.parametrize("person", [OWNER, READER])
@pytest.mark.parametrize("access", ["direct", "group", "membership", "both"])
def test_last_workspace_grant_at_mail_handoff(scheduled, monkeypatch, person, access):
    org, sub, mail = scheduled
    scope = "workspace:" + sub.workspace_id
    user = "user:" + person
    if access != "direct":
        groups.upsert_group(org, "readers", "Readers")
        groups.add_member(org, "readers", user)
        catalog.add_grant("group:readers", scope, "catalog_read")
    if access in {"membership", "group"}:
        assert catalog.revoke_grant(user, scope, "catalog_read")

    def revoke(*_):
        if access == "membership":
            assert groups.remove_member(org, "readers", user)
        elif access == "group":
            assert catalog.revoke_grant("group:readers", scope, "catalog_read")
        else:
            assert catalog.revoke_grant(user, scope, "catalog_read")
        return "fixture"

    monkeypatch.setattr(broker, "fresh_access_token", revoke)
    result = delivery.deliver_subscription(sub, delivery_key="report")
    assert "sales" in groups.groups_of(org, user)
    if access == "both":
        assert result["status"] == "ok" and len(mail) == 1, result
        return
    assert result["status"] == "held" and not mail and "workspace" in result["error"].lower(), result
    assert "send" not in result["access"] and result["markdown"] is None
    row = departure_store.get_departure(result["departure_id"])
    assert row["state"] == "held" and row["delivery"] == "not_delivered" and not row["text_preview"]
    monkeypatch.setattr(broker, "fresh_access_token", lambda *_: "fixture")
    assert delivery.deliver_subscription(sub, delivery_key="report")["status"] == "held"
    catalog.add_grant(user, scope, "catalog_read")
    assert delivery.deliver_subscription(sub, delivery_key="report")["status"] == "ok"
    assert delivery.deliver_subscription(sub, delivery_key="report")["duplicate"]
    assert len(mail) == 1 and "113" in mail[0].get_body().get_content()


def test_scheduled_job_runner_is_checked_separately_from_both_dashboard_readers(scheduled, monkeypatch):
    from pramanyx.kernel.jobs import JobKernel
    from pramanyx.kernel.ledger import Ledger

    org, sub, mail = scheduled
    runner = "job@example.invalid"
    scope = "workspace:" + sub.workspace_id
    assign_role(org, runner, "analyst")
    catalog.add_grant("user:" + runner, scope, "catalog_read")

    def revoke(*_):
        assert catalog.revoke_grant("user:" + runner, scope, "catalog_read")
        return "fixture"

    async def dispatch():
        kernel, results = JobKernel(Ledger.default()), []

        async def work():
            # A worker can have only the durable job identity at delivery time.
            token = context.set_user_id("")
            try:
                results.append(delivery.deliver_subscription(sub, delivery_key="job"))
            finally:
                context.reset_user_id(token)

        token = context.set_user_id(runner)
        try:
            job = await kernel.submit("automation", work)
            await asyncio.wait_for(kernel._tasks[job], timeout=10)
            return results[0]
        finally:
            context.reset_user_id(token)

    monkeypatch.setattr(broker, "fresh_access_token", revoke)
    result = asyncio.run(dispatch())
    assert result["status"] == "held" and "workspace" in result["error"] and not mail, result
    assert result["access"]["calculation"]["runner"] == READER
    assert departure_store.get_departure(result["departure_id"])["delivery"] == "not_delivered"


def test_unrecorded_signed_dashboard_workspace_stays_unknown(scheduled):
    _, sub, mail = scheduled
    with workspace_scope(sub.workspace_id):
        old = store.save_subscription(sub.model_copy(update={"workspace_id": ""}))
        result = delivery.deliver_subscription(old, delivery_key="historic")
    assert result["status"] == "held" and not mail and "unknown" in result["error"].lower(), result
    assert store.get_subscription(old.id).workspace_id == ""


def test_role_scoped_attachment_and_one_logical_send(scheduled):
    _org, sub, mail = scheduled
    key = sub.id + ":weekly"
    result = delivery.deliver_subscription(sub, delivery_key=key)
    assert result["status"] == "ok", result
    assert result["summary"] is result["markdown"] is None
    body = mail[0].get_body().get_content()
    assert "113" in body and "1,111" not in body, body
    assert next(mail[0].iter_attachments()).get_content().startswith(b"%PDF")
    audit = store.get_subscription(sub.id).last_delivery
    assert audit["calculation"] == audit["send"]
    assert audit["send"]["runner"] == audit["send"]["audience"] == READER
    assert (
        audit["send"]["submitter"] == OWNER and audit["send"]["source"] == sub.conn_id
    )
    assert not context.current_user_id()
    again = delivery.deliver_subscription(
        store.get_subscription(sub.id), delivery_key=key
    )
    assert again["duplicate"] and again["departure_id"] == result["departure_id"]
    assert len(mail) == store.get_subscription(sub.id).delivered == 1


@pytest.mark.parametrize(
    "change", ["audience", "submitter", "scope", "pause", "delete"]
)
def test_change_when_the_file_is_ready(scheduled, monkeypatch, change):
    org, sub, mail = scheduled

    def late_change(*_):
        if change == "audience":
            assert groups.remove_member(org, "sales", "user:" + READER)
        elif change == "submitter":
            assert revoke_role(org, OWNER, "analyst")
        elif change == "scope":
            monkeypatch.setitem(
                row_policy.ROW_POLICIES, "viewer", {"orders": "region = 'South'"}
            )
        elif change == "pause":
            store.save_subscription(sub.model_copy(update={"enabled": False}))
        else:
            assert store.delete_subscription(sub.id)
        return "fake"

    monkeypatch.setattr(broker, "fresh_access_token", late_change)
    result = delivery.deliver_subscription(sub, delivery_key=sub.id)
    assert result["status"] == "held" and not mail, result
    # A random source ID such as 02113990 can contain 113. Check standalone
    # amounts in all fields, including formatted decimals and unformatted totals.
    assert not re.search(r"(?<![\w.])(?:113|1,?111)(?!\w)", json.dumps(result))
    record = departure_store.decode_row(
        departure_store.get_departure(result["departure_id"])
    )
    assert "send" not in result["access"]
    assert record["delivery"] == sent_once.NOT_DELIVERED
    assert record["state"] == "held" and record["reasons"] == [result["error"]]
    assert record["text_preview"] == "" and not record["numerals"]
    if change == "pause":
        assert not store.get_subscription(sub.id).enabled
    if change == "delete":
        assert store.get_subscription(sub.id) is None
    if change == "audience":
        groups.add_member(org, "sales", "user:" + READER)
        monkeypatch.setattr(broker, "fresh_access_token", lambda *_: "fake")
        retry = delivery.deliver_subscription(
            store.get_subscription(sub.id), delivery_key=sub.id
        )
        assert retry["status"] == "ok" and len(mail) == 1, retry


def test_unknown_acknowledgement_and_unwritable_claim(scheduled, monkeypatch):
    _org, sub, mail = scheduled
    with monkeypatch.context() as m:
        m.setattr(sent_once, "_ledger", lambda: 1 / 0)
        assert (
            delivery.deliver_subscription(sub, delivery_key=sub.id)["status"] == "held"
        )
        assert not mail

    def timeout(*args, **kwargs):
        mail.append("attempt")
        raise email.httpx.ReadTimeout("unknown")

    monkeypatch.setattr(email.httpx, "post", timeout)
    result = delivery.deliver_subscription(sub, delivery_key=sub.id)
    assert result["status"] == "timeout", result
    assert delivery.deliver_subscription(sub, delivery_key=sub.id)["duplicate"]
    assert mail == ["attempt"]


def test_published_read_is_current_scoped_and_does_not_record_history(
    scheduled, monkeypatch
):
    from fastapi import HTTPException, Request

    from pramanyx.cards.store import get_card, upsert_card
    from pramanyx.dashboards.delivery_access import reading_as
    from pramanyx.routers import cards as routes
    from pramanyx.security.authz import Principal

    org, sub, _mail = scheduled
    home = Home(sub.conn_id, OWNER, sub.dashboard)
    key = "c7f3a001" + org
    card = get_card(key)
    card.refresh.last_value = 1111
    card.refresh.history = [1111]
    upsert_card(card)
    private = cards.place(
        home, StoredCard(id="draft" + org, title="Draft", sql="SELECT 42")
    )
    request = Request({"type": "http"})
    request.state.principal = Principal(user_id=READER, org_id=org)

    def calculate(card_id=key, version=2):
        return routes.read_published_card(
            request, card_id, sub.conn_id, OWNER, sub.dashboard, version
        )

    with reading_as(READER, ""):
        assert not routes.list_cards_route(connection_id=sub.conn_id)
        for direct in (
            routes.get_card_route,
            routes.run_card_route,
            routes.delete_card_route,
        ):
            with pytest.raises(HTTPException) as denied:
                direct(private.id)
            assert denied.value.status_code == 404
        assert get_card(private.id)
        output = calculate()
        assert output["value"] == 113, output
        assert (
            output["refresh"]["last_value"] is None and not output["refresh"]["history"]
        )
        assert get_card(key).refresh.history == [1111]
        for args in [(private.id, 2), (key, 3)]:
            with pytest.raises(HTTPException) as error:
                calculate(*args)
            assert error.value.status_code == 404
        run = routes._run_card

        def withdraw(*args, **kwargs):
            result = run(*args, **kwargs)
            assert groups.remove_member(org, "sales", "user:" + READER)
            return result

        monkeypatch.setattr(routes, "_run_card", withdraw)
        with pytest.raises(HTTPException) as error:
            calculate()
        assert error.value.status_code == 404
