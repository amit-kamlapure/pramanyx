"""Synthetic Record and departures only. No transport, web server, model or source."""
from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from pramanyx.db import registry
from pramanyx.evals.schedule_access import acting
from pramanyx.govern import departure_store
from pramanyx.kernel.ledger import Ledger
from pramanyx.kernel.registries import object_policies
from pramanyx.metastore import store as grants
from pramanyx.ontology import security_sql
from pramanyx.org import context
from pramanyx.rbac import directory, store
from pramanyx.record import claims, decisions, writers
from pramanyx.routers import record
from pramanyx.routers.decision_lineage import router
from pramanyx.security.authz import Principal
from pramanyx.semantic.answer_comparison import attribution, receipt_owner
from pramanyx.trust.lineage_edges import column_edges
from pramanyx.workspace.catalog_access import bind_catalog_access
from pramanyx.workspace.context import current_workspace_id
from pramanyx.workspace.store import create_workspace

OWNER, READER, OTHER = ("a@example.org", "b@example.org", "c@example.org")
PRIVATE = "do-not-copy-private-message"
CONN = "test21"
VERSION = "a" * 64 + "." + "b" * 64
SQL = "SELECT SUM(o.total) FROM shop.orders o WHERE o.region = 'do-not-copy-private-message'"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    monkeypatch.setenv("PRAMANYX_RBAC_AUTO_BOOTSTRAP", "0")
    for name in ("PRAMANYX_DEPLOYMENT_ORG", "PRAMANYX_SCIM_REQUIRED", "PRAMANYX_SCIM_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(registry, "list_connections", lambda: [{"id": CONN}, {"id": "other"}])
    monkeypatch.setattr(registry, "get_conn_type", lambda _: "duckdb")
    # Equivalent to the three object policy registrations at app startup.
    monkeypatch.setattr(object_policies, "_applies", security_sql.applies)
    monkeypatch.setattr(object_policies, "_apply", security_sql.apply)
    monkeypatch.setattr(object_policies, "_tenancy", security_sql.tenancy_words)
    monkeypatch.setattr(registry, "get_connection_org", lambda _: None)
    monkeypatch.setattr(registry, "is_registered", lambda _: True)
    org = uuid4().hex
    with context.using_org(org):
        directory.apply_import(org, f"email,name\n{OWNER},A\n{READER},B\n{OTHER},C")
        for person in (OWNER, READER, OTHER):
            store.assign_role(org, person, "analyst")
        workspace = create_workspace("Test lineage", [CONN]).id
        for user in (OWNER, READER, OTHER):
            grants.add_grant("user:" + user, "workspace:" + workspace, "catalog_read")

    app = FastAPI(dependencies=[Depends(bind_catalog_access)])
    app.include_router(router)
    app.include_router(record.router)

    @app.middleware("http")
    async def identity(request, call_next):
        user = request.headers.get("who", OWNER)
        with acting((org, request.headers.get("workspace", workspace), "user:" + user, "")):
            request.state.principal = Principal(org_id=org, user_id=user)
            return await call_next(request)

    with acting((org, workspace, "user:" + OWNER, "")), TestClient(app) as api:
        yield api


def answer(run="one", *, sql=SQL, extras=None, conn=CONN, columns=None):
    ledger = Ledger.default()
    key = f"chat:{conn}:{run}"
    edges = [("source_sql", "sql", sql), ("metric_used", "metric:sales", PRIVATE),
             ("metric_available", "metric:unused", PRIVATE), ("metric_drift", "metric:drift", PRIVATE)]
    edges.extend(column_edges([sql], dialect="duckdb") if columns is None else columns)
    payload = {**attribution(None, "", "ask_panel"), "question": PRIVATE, "headline": PRIVATE, "sql": sql,
               "chart_type": "line", "chart_config": {"title": PRIVATE}, **(extras or {})}
    rid = ledger.artifact_write("chat_answer", key, payload, conn_id=conn, lineage=edges)
    cid = writers.book_answer_observation(kind="chat_answer", natural_key=key, receipt_id=rid,
                                          connection_id=conn, question=PRIVATE, headline=PRIVATE, sql=sql)
    assert cid
    return rid, cid


def decision(*ids):
    did = decisions.book_decision(decisions.Decision(
        question=PRIVATE, connection_id=CONN, relied_on=list(ids), approvers=[OTHER],
        source=decisions.Source(kind="declared", ref=uuid4().hex, detail=PRIVATE),
        review_on="2030-01-01", extra={"evidence": [{"excerpt": PRIVATE}]}))
    return f"/record/decisions/{did}/lineage"


def deliver(recipient=READER, *, run="one", state="departed", delivery="delivered", **fields):
    row = dict(id=uuid4().hex, org_id=context.current_org_id(), conn_id=CONN, kind="email",
               target="email:" + recipient, text_preview=PRIVATE, receipt=PRIVATE, addressed_to=OTHER,
               investigation_id=run, state=state)
    departure_store.record_delivery(departure_store.record_departure(**{**row, **fields}), delivery)


def recipients(client, path, column="shop.orders.total"):
    response = client.get(path + "/recipients", params={"column": "column:" + column})
    assert response.status_code == 200, response.text
    assert PRIVATE not in response.text
    return response.json()


def test_receipt_to_decision_and_back_to_permitted_deliveries(client):
    rid, cid = answer()
    Ledger.default().kv_put("answer_values_" + receipt_owner(), rid, {"version": VERSION, "groups": {PRIVATE: 21}})
    _, second = answer("two", sql="SELECT x.total FROM returns.orders x")
    declared = client.post("/record/decisions", json={
        "question": "Extend the promotion?", "chosen": "Extend", "connection_id": CONN,
        "run_id": "one", "relied_on": [second], "review_on": "2030-01-01", "note": PRIVATE,
    })
    assert declared.status_code == 201, declared.text
    assert set(declared.json()["relied_on"]) == {cid, second}
    path = f"/record/decisions/{declared.json()['id']}/lineage"
    deliver()
    deliver()
    deliver(OTHER, run="two")
    deliver(OTHER, state="held")
    deliver(OTHER, delivery="not_delivered")
    deliver(OTHER, delivery="uncertain")
    deliver(OTHER, org_id="different")
    deliver(OTHER, conn_id="other")
    deliver(OTHER, kind="slack_post", target=PRIVATE)
    deliver("unknown@example.org")
    response = client.get(path)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    for hidden in (PRIVATE, READER, OTHER, "unused", "drift", SQL):
        assert hidden not in response.text
    graph = response.json()
    assert not graph["truncated"] and not graph["saved"]
    edges = {(e["source"], e["target"]) for e in graph["edges"] if e["status"] == "verified"}
    assert {s for s, _ in edges if s.startswith("column:")} == {
        "column:shop.orders.region", "column:shop.orders.total", "column:returns.orders.total"}
    transform, result = "transformation:" + rid, "answer:" + rid
    assert {("input_version:" + VERSION, transform), ("metric:sales", transform),
            ("column:shop.orders.region", transform), (transform, result),
            ("visualization:" + rid + "/line", result), (result, "claim:" + cid),
            ("claim:" + cid, graph["root"])} <= edges
    reverse = recipients(client, path)
    assert reverse["withheld"] and not reverse["truncated"]
    assert OTHER not in str(reverse)
    assert [e for e in reverse["edges"] if e["target"].startswith("recipient:")] == [
        dict(source=result, target="recipient:" + READER, relation="investigation_delivery", status="inferred")]
    assert any(e["target"] == graph["root"] for e in reverse["edges"])
    assert READER not in str(recipients(client, path, "returns.orders.total"))
    assert OTHER in str(recipients(client, path, "returns.orders.total"))
    assert client.get(path + "/recipients", params={"column": "column:orders.total"}).status_code == 404
    store.revoke_role(context.current_org_id(), READER, "analyst")
    assert READER not in str(recipients(client, path))


def test_saved_edges_pin_versions_and_never_cache_recipients_or_raw_labels(client):
    ledger = Ledger.default()
    rid, cid = answer()
    ledger.kv_put("answer_values_" + receipt_owner(), rid, {"version": VERSION})
    path = decision(cid)
    deliver()
    assert client.post(path).json()["saved"]
    assert client.post(path).json()["saved"]
    snap, = ledger.artifacts_of_kind("decision_lineage", conn_id=CONN)
    assert snap["version"] == 1
    rows = ledger.lineage_of_many([snap["id"]])
    assert {r[1] for r in rows} == {"reads", "input_version", "metric_used", "chart_intent", "executed_sql",
                                      "relied_on", "warrant:run"}
    for hidden in (PRIVATE, READER, "shop.orders", "sales"):
        assert hidden not in str((snap, rows))
    ledger.kv_put("answer_values_" + receipt_owner(), "evict", {}, max_entries=1)
    assert ledger.kv_get("answer_values_" + receipt_owner(), rid) is None
    answer(sql="SELECT p.price FROM shop.products p")
    response = client.get(path)
    assert response.json()["saved"] and rid in response.text and VERSION in response.text
    assert "products" not in response.text
    reverse = recipients(client, path)
    assert reverse["withheld"] and READER not in str(reverse)


def test_nested_claim_missing_run_inferred_columns_and_no_conversation_content(client):
    rid, cid = answer(columns=[("column", "column:shop.orders.total", '{"confidence":"likely"}'),
                               ("lineage", "level:table", PRIVATE)], extras={"chart_type": PRIVATE})
    nested = claims.book(claims.Claim(
        kind="hypothesis", tier="said", statement=claims.Statement(text=PRIVATE),
        warrants=[claims.Warrant(kind="claim", ref=cid),
                  claims.Warrant(kind="run", ref="absent"),
                  claims.said_warrant("conversation", PRIVATE, PRIVATE, shared=True)]),
        key=claims.claim_key("nested", rid), conn_id=CONN)
    path = decision(nested, "absent")
    response = client.get(path)
    assert response.status_code == 200, response.text
    assert PRIVATE not in response.text
    edges = response.json()["edges"]
    assert {"source": "claim:" + cid, "target": "claim:" + nested,
            "relation": "warrant:claim", "status": "verified"} in edges
    assert {e["relation"] for e in edges if e["status"] == "missing"} == {
        "reads", "input_version", "chart_intent", "warrant:run", "relied_on"}
    assert {e["source"] for e in edges if e["status"] == "inferred"} == {
        "column:shop.orders.total", "column:shop.orders.region"}
    assert client.get(decision()).json()["edges"][0]["status"] == "missing"


def test_scope_and_receipt_visibility_rechecked_after_save(client):
    rid, cid = answer()
    _, foreign = answer("foreign", sql="SELECT o.forbidden FROM other.orders o", conn="other")
    path = decision(cid, foreign)
    assert "forbidden" not in client.post(path).text
    response = client.get(path, headers={"who": OTHER})
    assert response.status_code == 200 and "missing:warrant:run" in response.text
    assert rid not in response.text and "shop.orders" not in response.text
    assert client.get(path + "/recipients", headers={"who": OTHER},
                      params={"column": "column:shop.orders.total"}).status_code == 404
    other_ws = create_workspace("Outside", ["other"]).id
    assert client.get(path, headers={"workspace": other_ws}).status_code == 404


def test_exact_sealed_answer_published_to_active_members_only(client):
    from fastapi import Request, Response
    from pramanyx.record import private_channels

    rid, cid = answer()
    path = decision(cid)
    request = Request({"type": "http", "headers": []})
    request.state.principal = Principal(org_id=context.current_org_id(), user_id=OWNER)
    inbox = private_channels._inbox(CONN, request, Response())
    for person, reference in [(READER, rid), (OTHER, "different")]:
        key = inbox.start(private_channels.StartConversation(members=["user:" + person], title=PRIVATE))
        room = private_channels.private_session(CONN, key, request, Response())
        question = room._write("mission_post", "ask", dict(sender=room.who, text=PRIVATE), key)
        room._write("mission_post", "answer-ask", dict(agent="example", answer_to=question, text=PRIVATE,
                    details=PRIVATE, receipt=reference, grid={"rows": [[PRIVATE]]}), key)
    reverse = recipients(client, path)
    assert [e for e in reverse["edges"] if e["target"].startswith("recipient:")] == [
        dict(source="answer:" + rid, target="recipient:" + READER, relation="shared_answer", status="verified")]
    assert OTHER not in str(reverse) and key not in str(reverse)
    assert READER not in client.post(path).text
    store.revoke_role(context.current_org_id(), READER, "analyst")
    assert READER not in str(recipients(client, path))


def test_table_clearance_hides_source_and_recipients(client):
    from pramanyx.govern.tag_store import set_tag
    from pramanyx.metastore.models import table_securable

    rid, cid = answer()
    path = decision(cid)
    deliver()
    assert rid in client.get(path).text
    set_tag(table_securable(CONN, "shop", "orders"), "pii", "true", set_by="fixture")
    result = client.get(path)
    assert result.status_code == 200 and rid not in result.text
    assert "shop.orders" not in result.text
    assert client.get(path + "/recipients", params={"column": "column:shop.orders.total"}).status_code == 404


def test_finding_decision_traces_its_recorded_query_under_current_policy(client):
    from pramanyx.db.connection import result_cache_tenancy
    from pramanyx.metastore.models import artifact_securable
    from pramanyx.govern.tag_store import set_tag

    finding = {"id": "finding-test", "finding": PRIVATE, "sql": SQL, "policy_scope": result_cache_tenancy()}
    rid = Ledger.default().artifact_write("finding", "insight:test21:finding-test", finding, conn_id=CONN,
                                          lineage=[("source_sql", "sql", SQL), *column_edges([SQL])])
    cid = writers.book_explorer_finding(finding=finding, sql=SQL, connection_id=CONN, receipt_id=rid)
    path = decision(cid)
    response = client.get(path)
    assert response.status_code == 200 and "shop.orders.total" in response.text
    assert PRIVATE not in response.text and "missing:metric_used" in response.text
    set_tag(artifact_securable("finding", rid), "pii", "true", set_by="fixture")
    hidden = client.get(path)
    assert "missing:warrant:run" in hidden.text and rid not in hidden.text


def test_changed_object_policy_reauthorizes_immutable_answer(client, monkeypatch):
    from pramanyx.sql.rls import PolicyRefused

    rid, cid = answer()
    path = decision(cid)
    assert rid in client.post(path).text

    def refuse(*args):
        raise PolicyRefused(PRIVATE)

    monkeypatch.setattr(object_policies, "_apply", refuse)
    result = client.get(path)
    assert result.status_code == 200 and "missing:warrant:run" in result.text
    assert all(s not in result.text for s in (rid, PRIVATE, "shop.orders"))


@pytest.mark.parametrize("shared_policy", [False, True])
def test_exact_mission_and_team_replies_use_current_participants(client, monkeypatch, shared_policy):
    from fastapi import Request, Response

    from pramanyx.record import mission, mission_review

    if shared_policy:
        # A shared policy partition is distinct from the default person-specific token.
        monkeypatch.setattr(object_policies, "_tenancy", lambda: "shared-policy")
    rid, cid = answer()
    path = decision(cid)
    request = Request({"type": "http", "headers": []})
    request.state.principal = Principal(org_id=context.current_org_id(), user_id=OWNER)
    scope, visible, team = record.channel_session(CONN, request, Response())
    shared = mission.write_mission(mission.Mission(
        name=PRIVATE, objective=mission.Objective(metric="sales"),
        scope=mission.Scope(connections=[CONN]), owner="user:" + READER), by=team.who)
    review = mission_review.Review(shared, scope, visible)

    def post(room, key, reference, **fields):
        question = room._write("mission_post", key, dict(sender=room.who, ask_connection=CONN, text=PRIVATE),
                               room.subject)
        room._write("mission_post", "answer-" + key, dict(agent="agent", answer_to=question, text=PRIVATE,
                    receipt=reference, channel="General", **fields), room.subject)

    post(review, "wrong", "other-receipt")
    post(review, "failed", rid, failed=True)
    post(team, "valid", rid)
    first = recipients(client, path)
    assert not any(e["target"].startswith("recipient:") for e in first["edges"])
    assert dict(source="answer:" + rid, target="delivery:team", relation="team_answer",
                status="verified") in first["edges"]
    assert first["withheld"]
    post(review, "valid", rid)
    result = recipients(client, path)
    assert dict(source="answer:" + rid, target="delivery:mission", relation="mission_answer",
                status="verified") in result["edges"]
    if not shared_policy:
        assert READER not in str(result) and result["withheld"]
        return
    assert dict(source="answer:" + rid, target="recipient:" + READER, relation="mission_answer",
                status="verified") in result["edges"]
    assert shared.id not in str(result) and OTHER not in str(result)
    assert READER not in client.post(path).text
    store.revoke_role(context.current_org_id(), READER, "analyst")
    assert READER not in str(recipients(client, path))
    store.assign_role(context.current_org_id(), READER, "analyst")
    mission.write_mission(shared.model_copy(update={"owner": "user:" + OTHER}), by=team.who)
    changed = recipients(client, path)
    assert READER not in str(changed) and OTHER not in str(changed)


def test_confirmed_slack_dm_and_trigger_hide_targets_and_recheck_links(client):
    from pramanyx.identity import store as links
    from pramanyx.slackbots import store as bots
    from pramanyx.slackbots.models import SlackBot

    rid, cid = answer()
    path = decision(cid)
    bot = bots.save_bot(SlackBot(connection_id=CONN, workspace_id=current_workspace_id(), name=PRIVATE))
    external = "U0123ABCD"
    target = f"{bot.id}:{external}"
    links.put_link("slack", external, READER)
    for outcome in ("", "not_delivered", "uncertain"):
        deliver(kind="slack_post", target=target, delivery=outcome)
    deliver(kind="notify", state="held", target=PRIVATE)
    deliver(kind="slack_post", target=target, conn_id="wrong")
    assert not any(e["target"].startswith(("recipient:", "delivery:")) for e in recipients(client, path)["edges"])
    deliver(kind="slack_post", target=target)
    for kind in ("notify", "recommendation", "review_question"):
        deliver(kind=kind, target=PRIVATE)
    response = recipients(client, path)
    assert external not in str(response) and bot.id not in str(response) and OTHER not in str(response)
    assert response["withheld"]
    assert dict(source="answer:" + rid, target="recipient:" + READER,
                relation="slack_direct", status="inferred") in response["edges"]
    assert {e["target"] for e in response["edges"] if e["relation"] == "confirmed_delivery"
            and e["status"] == "verified"} == {
                "delivery:slack_post", "delivery:notify", "delivery:recommendation", "delivery:review_question"}
    assert READER not in client.post(path).text
    store.revoke_role(context.current_org_id(), READER, "analyst")
    assert READER not in str(recipients(client, path))
    store.assign_role(context.current_org_id(), READER, "analyst")
    links.put_link("slack", external, OTHER)
    changed = recipients(client, path)
    assert READER not in str(changed) and OTHER not in str(changed)
    links.delete_link("slack", external)
    assert OTHER not in str(recipients(client, path))
    answer()
    assert "confirmed_delivery" not in str(recipients(client, path))


def test_matching_chat_and_report_names_do_not_identify_a_delivery(client):
    _, cid = answer()
    path = decision(cid)
    deliver()
    assert READER in str(recipients(client, path))
    Ledger.default().artifact_write("ada_report", f"ada:{CONN}:one", {"headline": PRIVATE}, conn_id=CONN)
    ambiguous = recipients(client, path)
    assert ambiguous["withheld"] and READER not in str(ambiguous)
    assert not any(e["target"].startswith("delivery:") for e in ambiguous["edges"])


def test_revoking_reader_access_rechecks_each_recipient_and_the_caller(client):
    from pramanyx.rbac import groups

    ws = "workspace:" + current_workspace_id()
    org = context.current_org_id()
    groups.upsert_group(org, "finance", "Finance")
    for person in (OWNER, READER, OTHER):
        groups.add_member(org, "finance", "user:" + person)
    grants.add_grant("group:finance", ws, "catalog_read")
    _, cid = answer()
    path = decision(cid)
    deliver()
    deliver(OTHER)
    assert client.post(path).json()["saved"]
    assert READER in str(recipients(client, path))
    assert grants.revoke_grant("user:" + READER, ws, "catalog_read")
    assert READER in str(recipients(client, path))
    assert grants.revoke_grant("group:finance", ws, "catalog_read")
    result = recipients(client, path)
    assert READER not in str(result) and OTHER in str(result) and result["withheld"]
    assert grants.revoke_grant("user:" + OWNER, ws, "catalog_read")
    assert client.get(path).status_code == 404
    assert client.get(path + "/recipients", params={"column": "column:shop.orders.total"}).status_code == 404


def test_recipient_object_policy_is_checked_under_their_own_identity(client, monkeypatch):
    from pramanyx.sql.rls import PolicyRefused

    _, cid = answer()
    path = decision(cid)
    deliver()
    deliver(OTHER)

    def apply(conn, sql, dialect):
        if context.current_user_id() == READER:
            raise PolicyRefused(PRIVATE)
        return sql

    monkeypatch.setattr(object_policies, "_apply", apply)
    result = recipients(client, path)
    assert READER not in str(result) and OTHER in str(result) and result["withheld"]


def test_secondary_catalog_and_disallowed_primary_statement_cannot_bypass_the_walk(client):
    from pramanyx.govern.tag_store import set_tag
    from pramanyx.metastore.models import table_securable

    rid, cid = answer(extras={"semantic_plan": {"source_connection_ids": [CONN, "other"]}})
    rid2, cid2 = answer("two", extras={"sql": "SELECT a.hidden FROM sealed.audit a"})
    set_tag(table_securable(CONN, "sealed", "audit"), "pii", "true", set_by="fixture")
    path = decision(cid, cid2)
    deliver()
    response = client.get(path)
    assert response.status_code == 200 and "missing:warrant:run" in response.text
    assert all(s not in response.text for s in (rid, rid2, PRIVATE, "shop.orders", "sealed.audit"))
    assert client.get(path + "/recipients", params={"column": "column:shop.orders.total"}).status_code == 404


def test_legacy_statements_recover_known_inputs_without_promoting_them_to_verified(client):
    rid, cid = answer(columns=[("source_sql", "sql", "SELECT x.cost FROM shop.returns x")],
                      extras={"columns": ["shop.orders.total", "private." + PRIVATE]})
    path = decision(cid)
    deliver()
    graph = client.get(path).json()
    assert PRIVATE not in str(graph)
    assert {(e["source"], e["status"]) for e in graph["edges"] if e["relation"] == "reads"} == {
        ("column:shop.orders.total", "inferred"), ("column:shop.orders.region", "inferred"),
        ("column:shop.returns.cost", "inferred"), ("missing:reads", "missing")}
    reverse = recipients(client, path, "shop.returns.cost")
    assert READER in str(reverse) and rid in str(reverse)


def test_confirmed_answer_correction_requires_chat_and_matching_source_reference(client):
    rid, cid = answer()
    path = decision(cid)
    fields = dict(kind="answer_correction", source_kind="answer", source_id="one",
                  target="private-bot:D0123ABCD")
    for status in ("", "uncertain", "not_delivered"):
        deliver(**fields, delivery=status)
    deliver(**fields, state="held")
    deliver(**{**fields, "source_id": "wrong"})
    deliver(**{**fields, "source_kind": "automation"})
    deliver(**fields, org_id="another")
    deliver(**fields, conn_id="other")
    assert "confirmed_delivery" not in str(recipients(client, path))
    deliver(**fields)
    result = recipients(client, path)
    assert result["withheld"]
    assert dict(source="investigation:" + rid, target="delivery:answer_correction",
                relation="confirmed_delivery", status="verified") in result["edges"]
    assert dict(source="answer:" + rid, target="investigation:" + rid,
                relation="investigation_reference", status="inferred") in result["edges"]
    assert all(s not in str(result) for s in ("private-bot", "D0123ABCD", "recipient:", OTHER))

    key = f"ada:{CONN}:report"
    report = Ledger.default().artifact_write("ada_report", key, {**attribution(None, "", "ask_panel"), "sql": SQL},
                                            conn_id=CONN, lineage=column_edges([SQL]))
    claim = writers.book_answer_observation(kind="ada_report", natural_key=key, receipt_id=report,
                                           connection_id=CONN, question=PRIVATE, headline=PRIVATE, sql=SQL)
    deliver(**{**fields, "source_id": "report"}, run="report")
    deliver(kind="recommendation", source_kind="analysis", source_id="report", run="report", target=PRIVATE)
    result = recipients(client, decision(claim))
    assert "delivery:recommendation" in str(result) and "answer_correction" not in str(result)


def test_finding_shares_use_finding_identity_and_never_guess_trigger_recipients(client):
    from pramanyx.db.connection import result_cache_tenancy

    fid = "private-finding-id"
    key = f"insight:{CONN}:{fid}"
    finding = dict(id=fid, finding=PRIVATE, sql=SQL, policy_scope=result_cache_tenancy())
    ledger = Ledger.default()
    rid = ledger.artifact_write("finding", key, finding, conn_id=CONN,
                                lineage=[("source_sql", "sql", SQL), *column_edges([SQL])])
    cid = writers.book_explorer_finding(finding=finding, sql=SQL, connection_id=CONN, receipt_id=rid)
    path = decision(cid)
    fields = dict(kind="finding_share", source_kind="finding", source_id=fid, run="", target="email:" + READER)
    for override in ({"state": "held"}, {"delivery": "uncertain"}, {"delivery": "not_delivered"},
                     {"source_id": "another"}, {"source_kind": "answer"}, {"conn_id": "other"},
                     {"org_id": "another"}, {"kind": "briefing"}, {"kind": "mission_report"}):
        deliver(**{**fields, **override})
    deliver(run=fid)
    assert "confirmed_delivery" not in str(recipients(client, path))
    deliver(**fields)
    result = recipients(client, path)
    assert result["withheld"]
    assert dict(source="answer:" + rid, target="finding:" + rid, relation="finding_reference",
                status="inferred") in result["edges"]
    assert dict(source="finding:" + rid, target="delivery:finding_share", relation="confirmed_delivery",
                status="verified") in result["edges"]
    assert all(s not in str(result) for s in (fid, "recipient:", READER, OTHER))
    assert "finding_share" not in client.post(path).text
    ledger.artifact_write("finding", key, finding, conn_id=CONN)
    assert "confirmed_delivery" not in str(recipients(client, path))


def test_private_group_reply_requires_live_members_and_exact_question(client):
    from fastapi import Request, Response
    from pramanyx.record import private_channels

    rid, cid = answer()
    request = Request({"type": "http", "headers": []})
    request.state.principal = Principal(org_id=context.current_org_id(), user_id=OWNER)
    inbox = private_channels._inbox(CONN, request, Response())
    key = inbox.start(private_channels.StartConversation(members=["user:" + READER, "user:" + OTHER], title=PRIVATE))
    room = private_channels.private_session(CONN, key, request, Response())
    question = room._write("mission_post", "ask", dict(sender=room.who, text=PRIVATE, ask_connection=CONN), key)
    reply = dict(agent="example", text=PRIVATE, receipt=rid, answer_to=question, reply_to=question)
    room._write("mission_post", "answer-wrong", reply, key)
    path = decision(cid)
    assert "recipient:" not in str(recipients(client, path))
    room._write("mission_post", "answer-ask", reply, key)
    result = recipients(client, path)
    assert key not in str(result) and question not in str(result)
    assert READER in str(result) and OTHER in str(result)
    assert grants.revoke_grant("user:" + READER, "workspace:" + current_workspace_id(), "catalog_read")
    assert "recipient:" not in str(recipients(client, path))


def test_correction_target_is_only_named_for_an_unchanged_direct_link(client):
    from pramanyx.identity import store as links
    from pramanyx.slackbots import store as bots
    from pramanyx.slackbots.models import SlackBot

    _, cid = answer()
    path = decision(cid)
    bot = bots.save_bot(SlackBot(connection_id=CONN, workspace_id=current_workspace_id(), name=PRIVATE))
    external = "U00000001"
    links.put_link("slack", external, READER)
    fields = dict(kind="answer_correction", source_kind="answer", source_id="one", target=f"{bot.id}:{external}")
    deliver(**fields, delivery="uncertain")
    result = recipients(client, path)
    assert result["withheld"] and "confirmed_delivery" not in str(result)
    deliver(**fields)
    result = recipients(client, path)
    assert READER in str(result) and "correction_direct" in str(result)
    assert external not in str(result) and bot.id not in str(result)
    links.put_link("slack", external, OTHER)
    result = recipients(client, path)
    assert "recipient:" not in str(result) and "delivery:answer_correction" in str(result)


def test_thread_withheld_by_conversation_projection_cannot_verify_a_delivery(client):
    from fastapi import Request, Response

    rid, cid = answer()
    request = Request({"type": "http", "headers": []})
    request.state.principal = Principal(org_id=context.current_org_id(), user_id=OWNER)
    team = record.channel_session(CONN, request, Response())[2]
    question = team._write("mission_post", "ask", dict(sender=team.who, text=PRIVATE, ask_connection=CONN,
                                                        slack_root=True), team.subject)
    team._write("mission_post", "answer-ask", dict(agent="agent", sender="agent:agent", text=PRIVATE,
                receipt=rid, answer_to=question,
                reply_to=question, warnings=["Answered at the time limit without semantic check"]), team.subject)
    assert team.discussion()["posts"][-1]["unverified"]
    result = recipients(client, decision(cid))
    assert result["withheld"] and "delivery:team" not in str(result)


def test_unrelated_delivery_types_never_create_recipients_from_targets_or_owners(client):
    _, cid = answer()
    for kind in ("mission_report", "monitor_alert", "briefing", "agent_alert", "ledger_event", "finding_share"):
        deliver(kind=kind, source_kind="briefing", source_id="one")
    result = recipients(client, decision(cid))
    assert result["withheld"]
    assert all(s not in str(result) for s in ("recipient:", "delivery:", READER, OTHER))
