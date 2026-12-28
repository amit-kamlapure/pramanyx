"""Retail investigations retain their original evidence and a separate private decision."""

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Response
from pramanyx.record import retail_case as R

P = R.Period(
    id="order_book",
    revision=1,
    start="2024-02-29",
    end="2024-02-29",
    as_of="2024-02-29",
)


def test_row_policy_must_match_both_identities(monkeypatch):
    from pramanyx.db import connection

    principal = ("org", "reader", ["finance"])
    monkeypatch.setattr(connection, "_row_policy_principal", lambda: principal)
    assert connection.row_policy_for_actor("org", "reader") == principal
    assert connection.row_policy_for_actor("org", "other") is None
    assert connection.row_policy_for_actor("other", "reader") is None
    monkeypatch.setattr(connection, "_row_policy_principal", lambda: None)
    assert connection.row_policy_for_actor("org", "reader") is None


def sample(receipt="sql-1", refund=0):
    return dict(
        columns=[
            "grain_ok",
            "gross_sales",
            "posted_refunds",
            "completed_orders",
            "net_sales",
        ],
        rows=[[True, 12000, refund, 1, 12000 - refund]],
        receipt_id=receipt,
    )


def history():
    events = []

    def add(actor, kind, **fields):
        events.append(
            dict(
                kind=kind,
                actor=actor,
                revision=len(events) + 1,
                received="2024-03-01",
                **fields,
            )
        )

    add(
        "a",
        "Watch started",
        period=P.model_dump(),
        authority=dict(policy="private", revision=1),
        incident=dict(id="one"),
        current=R.observation(sample()),
    )
    add("a", "Finding", text="gross fell")
    add("a", "Decision recorded", decision="d", text="confidential")
    add("a", "Handoff offered", offer="b")
    return events, add


def test_private_authority_does_not_follow_handoff():
    events, add = history()
    with pytest.raises(HTTPException):
        R.project("key", events, "c")
    assert R.project("key", events, "b")["canAccept"]
    add("b", "Handoff accepted")
    peer = R.project("key", events, "b")
    assert peer["canControl"] and not peer["canDecide"]
    for action in ["decide", "recheck", "review", "accept"]:
        with pytest.raises(HTTPException):
            R.next_event(peer, action, "claim", R.observation(sample()))
    assert (
        "decision" not in peer
        and "confidential" not in str(peer)
        and "private" not in str(peer)
    )
    owner = R.project("key", events, "a")
    assert owner["decision"] == "d" and not owner["canControl"]
    with pytest.raises(HTTPException):
        R.next_event(owner, "offer", "c")
    add(
        "a",
        **R.next_event(owner, "recheck", "", R.observation(sample("corrected", 3000))),
    )
    assert "corrected" not in str(R.project("key", events, "b"))
    changed = R.project("key", events, "a")
    assert changed["pending"]
    add(
        "a", **R.next_event(changed, "recheck", "", R.observation(sample("same", 3000)))
    )
    assert [e["kind"] for e in events[-2:]] == ["Correction", "Outcome checked"]
    add("a", **R.next_event(changed, "review", "accepted"))
    assert not R.project("key", events, "a")["pending"]
    assert events[0]["current"]["values"]["net_sales"] == 12000


def test_cancel_stops_invitation_even_with_unchanged_report_access():
    events, add = history()
    add("a", **R.next_event(R.project("key", events, "a"), "cancel", ""))
    with pytest.raises(HTTPException):
        R.project("key", events, "b")


@pytest.mark.parametrize(
    "fault",
    ["no-grain", "no-receipt", "cached", "fraction", "wrong-net", "null", "ambiguous"],
)
def test_refuse_bad_evidence(fault):
    data = sample()
    if fault == "no-grain":
        data["rows"][0][0] = False
    elif fault == "no-receipt":
        del data["receipt_id"]
    elif fault == "cached":
        data["cached"] = True
    elif fault == "fraction":
        data["rows"][0][2] = 0.1
    elif fault == "wrong-net":
        data["rows"][0][4] = 3
    elif fault == "null":
        data["rows"][0][4] = None
    else:
        data["rows"] *= 2
    with pytest.raises(HTTPException):
        R.observation(data)


def test_missing_reference_withholds_the_case(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "__file__", str(tmp_path / "app/pramanyx/record/retail_case.py"))
    R._reference.cache_clear()
    with pytest.raises(HTTPException) as err:
        R._reference()
    assert err.value.status_code == 409


def test_approved_contract_and_calendar():
    d = R.PortableDefinition.model_validate_json(
        Path("web/lib/portableExample.json").read_text()
    )
    layout = SimpleNamespace(dashboard=SimpleNamespace(metric="net_sales"))
    R.contract(d, layout)
    assert d.root == "orders" and d.currency == "USD"
    d.metrics["gross_sales"].label = "Local gross"
    R.contract(d, layout)
    with pytest.raises(HTTPException):
        R.contract(d.model_copy(update={"root": "other"}), layout)
    swapped = d.model_copy(deep=True)
    swapped.metrics["net_sales"].calculation.left = "posted_refunds"
    with pytest.raises(HTTPException):
        R.contract(swapped, layout)
    assert R.preceding(P).start == "2024-02-28"
    d.currency = "EUR"
    with pytest.raises(HTTPException):
        R.contract(d, layout)
    d.currency = "USD"
    d.metrics["posted_refunds"].calculation.date_field = "order_date"
    with pytest.raises(HTTPException):
        R.contract(d, layout)


def test_revoke_during_measurement_denies_append(monkeypatch):
    events, _ = history()
    monkeypatch.setattr(R, "subject", lambda *a: ("store", "a"))
    monkeypatch.setattr(R.fabric, "history", lambda *a: events)
    current = dict(events[0]["authority"])
    monkeypatch.setattr(R, "approved", lambda *a: current)

    async def changed(*a):
        current["policy"] = "changed"
        return R.observation(sample("fresh", 3000))

    monkeypatch.setattr(R, "read", changed)
    monkeypatch.setattr(R.fabric, "journal", lambda: pytest.fail("appended"))
    with pytest.raises(HTTPException):
        asyncio.run(
            R.change(
                None,
                Response(),
                "c",
                R.CaseAction(action="recheck", case="retail_" + "a" * 32, version=4),
            )
        )


def test_equivalent_masks_ignore_reader_specific_explanations_only():
    from pramanyx.sql.rls import EntityRule

    def policy(column="secret", reason="denied for a", **changes):
        return R.restrictions(
            [EntityRule(table="orders", masked=((column, reason),), **changes)]
        )

    assert policy() == policy(reason="denied for b")
    assert policy() != policy(column="total")
    assert policy() != policy(predicate="__rp.region = 'West'")
    assert policy() != policy(refused="no access")
    assert policy() != policy(schema="another")
