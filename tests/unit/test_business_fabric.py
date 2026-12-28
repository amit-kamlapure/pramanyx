"""Business reviews are private projections. An old receipt never grants access."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException, Request, Response

from pramanyx.org.context import using_org
from pramanyx.pipeline import fabric as log
from pramanyx.rbac.agent_gate import AGENT_HEADER, AGENT_MARK
from pramanyx.routers import fabric as api


@pytest.fixture
def context(monkeypatch):
    monkeypatch.setenv("PRAMANYX_SECRET_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(api, "allowed_tools", lambda request, workspace: {"catalog"})
    monkeypatch.setattr(api, "require_identity_enabled", lambda: False)
    monkeypatch.setattr(api, "caller", lambda: "a")
    request = Request({"type": "http", "headers": []})
    owner = api.review_session(request, Response())
    obj = api.change(
        "new", api.Change(op="create", revision=0, name="Internal"), request, owner
    )
    return request, owner, obj["id"]


def test_personal_review_and_cache_policy(context, monkeypatch):
    request, owner, key = context
    response = Response()
    assert api.review_session(request, response) == owner
    assert "no-store" in response.headers["Cache-Control"]
    with using_org("different"):
        assert not log.history(api.review_session(request, Response()), key)
    monkeypatch.setattr(api, "caller", lambda: "b")
    assert not log.history(api.review_session(request, Response()), key)
    agent = Request(
        {
            "type": "http",
            "headers": [(AGENT_HEADER.lower().encode(), AGENT_MARK.encode())],
        }
    )
    with pytest.raises(HTTPException) as e:
        api.review_session(agent, Response())
    assert e.value.status_code == 403
    monkeypatch.setattr(api, "allowed_tools", lambda request, workspace: set())
    with pytest.raises(HTTPException):
        api.review_session(request, Response())


def test_access_is_checked_before_even_the_first_revision(context, monkeypatch):
    request, owner, key = context
    source = dict(
        origin="origin",
        record="record",
        scope="private",
        conn_id="a",
        table="main.Customers",
        key="id",
        measure="name",
        external_id="1",
    )
    events = log.history(owner, key)
    event = log.observation(events, source, "Name", "Confidential", "1", "", "")
    history = log.append(owner, key, events, event, "a")
    with pytest.raises(HTTPException) as stale:
        log.append(owner, key, events, event, "a")
    assert stale.value.status_code == 409
    with log.journal() as db:
        ciphertext = db.execute(
            "SELECT event FROM fabric_events WHERE object_id=? AND revision=2", (key,)
        ).fetchone()[0]
        assert "Confidential" not in ciphertext
    monkeypatch.setattr(api, "pipeline_scope", lambda *args, **kwargs: "private")
    monkeypatch.setattr(api, "source_visible", lambda *args: True)
    view = api._view(key, history)
    assert "scope" not in view["facts"][0]["source"]
    assert history[-1]["source"]["scope"] == "private"
    assert api.review(key, request, None, owner)["facts"][0]["value"] == "Confidential"
    monkeypatch.setattr(api, "source_visible", lambda *args: False)
    for through in [None, 1, 2]:
        with pytest.raises(HTTPException) as denied:
            api.review(key, request, through, owner)
        assert denied.value.status_code == 403
    index = api.reviews(request, owner)
    assert index["withheld"] and key not in {r["id"] for r in index["items"]}
    monkeypatch.setattr(api, "source_visible", lambda *args: True)
    monkeypatch.setattr(api, "pipeline_scope", lambda *args, **kwargs: "replacement")
    with pytest.raises(HTTPException):
        api.review(key, request, None, owner)


def test_retries_corrections_and_undo(context):
    request, owner, key = context

    def submit(op, **args):
        version = len(log.history(owner, key))
        return api.change(
            key, api.Change(op=op, revision=version, **args), request, owner
        )

    def report(value="Failed", event="1", version="1", remap=False, name="Billing"):
        return submit(
            "report",
            name=name,
            external_id="123",
            field="Payment",
            value=value,
            event_id=event,
            version=version,
            remap=remap,
        )

    def link(record, relation):
        return submit(
            "link", record=record, relation=relation, reason="Contract reviewed"
        )

    record = report()["facts"][0]["source"]["record"]
    assert not link(record, "Related payer")["fields"]
    link(record, "Same object")
    other = report("Paid", name="Support")["facts"][1]["source"]["record"]
    assert other != record
    assert link(other, "Same object")["fields"]["Payment"]["value"] is None
    assert (
        submit("authority", field="Payment", record=record)["fields"]["Payment"][
            "value"
        ]
        == "Failed"
    )
    link(other, "Review")
    link(other, "Separate")
    submit("rule", conditions={"Payment": "Failed"})
    approved = submit("approve")["approval"]
    assert report()["approval"] == approved
    with pytest.raises(HTTPException) as reused:
        report("Paid")
    assert reused.value.status_code == 409
    assert report("Paid", "2", "2")["status"] == "Unverified"
    assert report()["held"]
    assert report("Paid", "2", "2", True)["status"] == "Conditions not met"
    assert report()["approval"] is None
    assert api.review(key, request, approved, owner)["approval"] == approved


def test_no_resurrection_after_expiry():
    start = datetime.now(timezone.utc)
    end = start + timedelta(days=1)
    source = dict(record=uuid4().hex, origin="source")

    def read(events):
        return log.observation(events, source, "Payment", "Failed", "1", "", "")

    events = [
        read([]),
        dict(
            kind="Relationship",
            record=source["record"],
            relation="Same object",
            reason="Reviewed",
        ),
        dict(kind="Rule", conditions={"Payment": "Failed"}),
        dict(kind="Approved"),
    ]
    for i, event in enumerate(events, 1):
        event.update(received=start.isoformat(), revision=i)
    assert log.project(events, start)["approval"] == 4
    assert log.project(events, end)["status"] == "Unverified"
    fresh = log.project(
        [*events, dict(read(events), revision=5, received=end.isoformat())], end
    )
    assert fresh["status"] == "Review required" and fresh["approval"] is None


def test_withdrawal_blocks_old_and_current_links(context):
    request, owner, key = context
    assert api.change(key, api.Change(op="withdraw", revision=1), request, owner)[
        "withdrawn"
    ]
    assert log.history(owner, key)[-1]["kind"] == "Withdrawn"
    for through in [None, 1]:
        with pytest.raises(HTTPException) as denied:
            api.review(key, request, through, owner)
        assert denied.value.status_code == 410
    with pytest.raises(HTTPException):
        api.change(key, api.Change(op="report", revision=2), request, owner)


def test_two_clocks_and_prior_graph_immutable(context):
    request, owner, key = context
    old = datetime.now(timezone.utc) - timedelta(days=8)
    event = api.Change(
        op="report",
        revision=1,
        name="Support",
        field="State",
        event_id="e",
        value="Late",
        external_id="4",
        effective=old,
    )
    record = api.change(key, event, request, owner)["facts"][0]["source"]["record"]
    link = api.Change(
        op="link",
        revision=2,
        record=record,
        reason="contract",
        relation="Same object",
        effective=old,
    )
    api.change(key, link, request, owner)
    cut = datetime.now(timezone.utc)
    api.change(
        key,
        link.model_copy(update={"revision": 3, "relation": "Related payer"}),
        request,
        owner,
    )
    edges = api.relationships(key, request, cut, None, owner)["edges"]
    assert edges[0]["then"]["relation"] == "Same object"
    assert edges[0]["later"]["relation"] == "Related payer"
    assert api.relationships(key, request, old, cut, owner)["edges"][0]["then"] is None
    with pytest.raises(HTTPException):
        api.relationships(key, request, cut, old, owner)


def test_owner_inbox_supersedes_and_rejects_stale_decision(context, monkeypatch):
    from pramanyx.routers import needs_you
    from types import SimpleNamespace

    request, owner, key = context
    monkeypatch.setattr(api, "allowed_tools", lambda *_: {"catalog", "inbox"})
    scope = SimpleNamespace(person="a", workspace_id=None, connections={})
    base = {
        "lanes": [dict(id="decide", count=0, unread=0, rows=[])],
        "badge": 0,
        "waiting": 0,
        "said": [],
    }
    monkeypatch.setattr(needs_you, "_needs_you", lambda _: base)

    def pending():
        view = needs_you._personal(request, scope)
        assert not base["lanes"][0]["rows"] and not view["said"]
        return [r for r in view["lanes"][0]["rows"] if r["id"] == key]

    def submit(revision, op, **kwargs):
        return api.change(
            key, api.Change(op=op, revision=revision, **kwargs), request, owner
        )

    event = dict(name="Billing", external_id="3", field="Payment")
    record = submit(1, "report", **event, event_id="1", value="Late")["facts"][0][
        "source"
    ]["record"]
    submit(2, "link", record=record, relation="Same object", reason="bill")
    submit(3, "rule", conditions={"Payment": "Late"})
    assert len(pending()) == 1
    submit(4, "report", **event, event_id="1", value="Late")
    assert pending()[0]["resolve"] == {"revision": "5", "evidence": "4"}
    with pytest.raises(HTTPException) as stale:
        submit(4, "approve")
    assert stale.value.status_code == 409
    submit(5, "reject", reason="disputed")
    assert not pending()
    with pytest.raises(HTTPException):
        submit(6, "approve")
    submit(6, "report", **event, event_id="2", value="Paid")
    assert not pending()
    submit(7, "report", **event, event_id="3", value="Late")
    assert len(pending()) == 1
    monkeypatch.setattr(api, "allowed_tools", lambda *_: {"inbox"})
    assert not pending()


def test_watch_only_changes_to_this_objects_field(context):
    request, owner, key = context

    def send(op, **args):
        return api.change(key, api.Change(op=op, revision=len(log.history(owner, key)), **args), request, owner)

    def report(field, value):
        return send("report", name="Orders", external_id="x", field=field, value=value, event_id=uuid4().hex)

    record = next(iter(report("Country", "France")["records"]))
    send("link", record=record, relation="Same object", reason="Matched")
    send("rule", conditions={"Country": "France"})
    send("assign", field="Country", value="France", name="Market observer")
    assert "wakes" not in report("Channel", "Online")["timeline"][-1]
    assert "wakes" not in report("Country", "France")["timeline"][-1]
    changed = report("Country", "Spain")["timeline"][-1]
    assert len(changed["wakes"]) == 1
    assert changed["wakes"][0]["outcome"] == "Investigate change"
    assert report("Country", "France")["timeline"][-1]["wakes"][0]["outcome"] == "Within expectation"
    send("unassign", field="Country")
    assert "wakes" not in report("Country", "Spain")["timeline"][-1]
    assert "wakes" not in log.history(owner,key)[0]


def test_dissent_and_point_in_time_policy(context):
    request, owner, key = context

    def send(op, **args):
        return api.change(key, api.Change(op=op, revision=len(log.history(owner,key)), **args), request, owner)

    rec = dict(name="Records", external_id="A", field="Market")
    record = next(iter(send("report", **rec, event_id="1", value="NE")["records"]))
    send("link", record=record, relation="Same object", reason="Account")
    send("rule", conditions={"Market":"NE"})
    dissent = dict(reason="May be home address", disproof="Check shipping market")
    with pytest.raises(HTTPException):
        send("dissent", citation=1, **dissent)
    send("dissent", citation=2, **dissent)
    approved = send("approve")
    assert approved["dissent"][0]["without"] == "Unverified"
    assert approved["timeline"][-1]["dissent"] == [5]
    assert approved["approval"] == 6
    other = api.change("new", api.Change(op="create", revision=0, name="Another"), request, owner)
    assert not send("rule", conditions={"Market":"SW"})["dissent"]
    send("report", **rec, event_id="2", value="SW")
    before = log.history(owner,key)
    past = api.replay(key,6,4,7,request,owner)
    assert [r["status"] for r in past["results"]] == ["Review required","Conditions not met"]
    assert past["inputs"]["Market"]["value"] == "NE"
    assert past["approval"] == 6
    assert api.replay(key, 8, 4, 7, request, owner)["results"][1]["status"] == "Review required"
    with pytest.raises(HTTPException):
        api.replay(key, 6, 4, 5, request, owner)
    cut = api.twin(key, 6, request, owner)
    assert not any(o["id"] == other["id"] for o in cut["objects"])
    assert cut["objects"][0]["fields"]["Market"]["value"] == "NE"
    assert "origin" not in str(cut)
    assert log.history(owner,key) == before
    assert not log.cuts("different", key, 8)
    api.change(other["id"], api.Change(op="withdraw", revision=1), request, owner)
    updated = api.twin(key, 8, request, owner)
    assert not any(o["id"] == other["id"] for o in updated["objects"])
    assert updated["withheld"]
    send("withdraw")
    with pytest.raises(HTTPException):
        api.replay(key,6,4,7,request,owner)


def test_only_withdrawn_history_is_excluded_from_scan(context):
    request, owner, key = context
    assert key in log.review_candidates(owner)
    assert key not in log.review_candidates(owner + "-other")
    api.change(key, api.Change(op="withdraw", revision=1), request, owner)
    assert key not in log.review_candidates(owner)
    assert log.history(owner, key)[-1]["kind"] == "Withdrawn"

def test_decision_restates_only_links_at_invoice_time(context, monkeypatch):
    request, owner, key = context
    from pramanyx.pipeline.fabric_decisions import explain
    monday = "2026-01-05T14:00:00Z"
    monkeypatch.setattr(log, "now_iso_z", lambda: monday)
    def write(op, **kw):
        return api.change(key, api.Change(op=op, revision=len(log.history(owner, key)), **kw), request, owner)
    def add(name, field, value):
        state = write("report", name=name, field=field, value=value, event_id=name, external_id=name)
        rec = state["timeline"][-1]["source"]["record"]
        write("link", record=rec, relation="Same object", reason="initial",
              effective="2026-01-01T00:00:00Z")
        return rec
    add("CRM", "renewal", "due")
    payer = add("Billing", "balance", "late")
    add("Support", "severity", "high")
    for hour, amount in [(11, "20.05"), (12, "35.02")]:
        write("invoice", record=payer, external_id=str(hour), amount=amount, currency="USD",
              effective=f"2026-01-05T{hour}:00:00Z")
    # Write the decision rule at the original clock. The current calendar would expire these facts.
    events = log.history(owner, key)
    rule = dict(kind="Rule", conditions={"renewal":"due","balance":"late","severity":"high"})
    through = len(log.append(owner, key, events, rule, "analyst"))
    monkeypatch.setattr(log, "now_iso_z", lambda: "2026-01-07T10:00:00Z")
    write("link", record=payer, relation="Related payer", reason="CRM correction",
          effective="2026-01-05T12:00:00Z")
    correction = through + 1
    log.append(owner, key, log.history(owner, key), dict(kind="Rule", conditions={"severity":"low"}), "a")
    data = api.decision(key, through, correction, request, "event", owner)
    assert data["original"]["status"] == "Review required"
    assert data["restated"]["status"] == "Unverified"
    assert data["restated"]["rule"] == through != data["today"]["rule"]
    assert data["reconciled"] and [r["invoice"] for r in data["changes"]] == ["12"]
    assert data["changes"][0]["corrected_edge"]["late"]
    assert data["restated_invoices"][0]["edge"]["until"].startswith("2026-01-05T12:")
    assert {t["restated"] for t in data["totals"]} == {"20.05","35.02"}
    events = log.history(owner, key)
    assert not explain(events, through, through, "event")["changes"]
    for mode in ("period_end", "current"):
        assert len(explain(events, through, correction, mode)["changes"]) == 2
    assert explain(events, 1, correction, "event")["missing"]
    approved = events[:through] + [dict(kind="Approved", revision=through + 1)]
    assert log.project(approved, datetime.fromisoformat(approved[-2]["received"]))["approval"] == through + 1
    receipt = dict(kind="Invoice", revision=through + 2)
    assert log.project([*approved, receipt], datetime.fromisoformat(approved[-2]["received"]))["approval"] == through + 1
    write("withdraw")
    with pytest.raises(HTTPException, match="withdrawn"):
        api.decision(key, through, correction, request, "event", owner)


def test_private_transfer_receipt_recheck_and_replay(context):
    request, owner, key = context

    def send(op, revision, **args):
        return api.change(key, api.Change(op=op, revision=revision, **args), request, owner)

    store = dict(id="S", kind="Store", sku="P", unit="box", balance=3, eligible=True,
                 unit_cost="0", currency="USD", promises=[dict(id="C", units=9)])
    depot = dict(store, id="W", kind="Warehouse", replenishes="S", balance=25,
                 unit_cost="2.35", promises=[dict(id="A", units=12), dict(id="B", units=10)])
    send("stock_location", 1, location=store)
    send("stock_location", 2, location=depot)
    move = api.stock_transfer.StockMove(origin="W", destination="S")

    def simulate():
        return api.transfer_preview(key, move, request, owner)

    preview = simulate()
    assert len(log.history(owner, key)) == 3
    result = preview["scenario"]
    assert result["cost"] == "23.50"
    assert result["origin"]["after"] == 15
    assert result["destination"]["after"] == 13
    assert result["origin"]["affected"] == [dict(id="B", units=10, short_before=0, short_after=7)]
    assert result["destination"]["affected"] == [dict(id="C", units=9, short_before=6, short_after=0)]
    args = dict(transfer=move, preview_token=preview["preview_token"])
    with pytest.raises(HTTPException, match="Preview"):
        send("pin_transfer", 3, **dict(args, transfer=move.model_copy(update={"units": 1})))
    pinned = send("pin_transfer", 3, **args)
    assert pinned["transfers"][0]["scenario"] == result
    assert pinned["stock"][1]["balance"] == 25
    args["preview_token"] = simulate()["preview_token"]
    send("stock_location", 4, location=dict(depot, balance=14))
    with pytest.raises(HTTPException, match="Preview"):
        send("pin_transfer", 5, **args)
    assert simulate()["scenario"]["origin"]["after"] == 4
    send("stock_location", 5, location=dict(depot, eligible=False))
    with pytest.raises(HTTPException, match="permit"):
        send("pin_transfer", 6, **args)
    assert api._view(key, log.history(owner, key), 4)["transfers"] == pinned["transfers"]
    assert api._view(key, log.history(owner, key), 3)["transfers"] == []
    with pytest.raises(HTTPException, match="unavailable"):
        api.transfer_preview(key, move, request, "other")


def test_transfer_linked_field_must_resolve_and_route_must_match():
    stock = api.stock_transfer
    base = dict(sku="SKU", unit="box", currency="USD", unit_cost="1", eligible=True, promises=[])
    a = stock.Location(id="a", kind="Warehouse", balance_field="balance", replenishes="b", **base)
    b = stock.Location(id="b", kind="Store", balance=1, **base)
    events = [dict(stock.register([], b), revision=1)]
    events.append(dict(stock.register(events, a), revision=2))
    move = stock.StockMove(origin="a", destination="b")
    for value in (None, "-5", "1.9", "9"):
        with pytest.raises(HTTPException):
            stock.preview(events, {"balance": {"value": value}}, move)
    fields = {"balance": {"value": "12"}}
    assert stock.preview(events, fields, move)["origin"]["after"] == 2
    for changes in ({"unit":"piece"}, {"sku":"Other"}, {"eligible": False}):
        updated = dict(stock.register(events, b.model_copy(update=changes)), revision=3)
        with pytest.raises(HTTPException):
            stock.preview([*events, updated], fields, move)
    with pytest.raises(HTTPException):
        stock.preview(events, fields, stock.StockMove(origin="b", destination="a"))
