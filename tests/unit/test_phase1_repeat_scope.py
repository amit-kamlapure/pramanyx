"""One private departures database, overlapping source and target names, no transport."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from pramanyx.govern import departure, departure_store as store
from pramanyx.org.context import DEFAULT_ORG_ID, using_org


TEXT = "Nightly load finished without errors."
SOURCE = "weekly"
TARGET = "reports"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    monkeypatch.setenv("PRAMANYX_DEPARTURES_DB", str(tmp_path / "departures.db"))


def judge(org, *, automation=False, kind="notify", amount=None):
    text = TEXT if amount is None else f"Orders reached {amount:,} today."
    measurement = None if amount is None else departure.Measurement(
        source="fixture", values=[amount], rendered=True)
    return departure.gate_departure(
        org_id=org, conn_id="", kind=kind, target=TARGET, text=text, measurement=measurement,
        automation_id=SOURCE if automation else "", source_id="" if automation else SOURCE,
        source_kind="dashboard" if kind == "briefing" else "automation", source_name=org + " private report",
    )


def recent(**scope):
    return store.last_departed(source=SOURCE, target=TARGET, fingerprint=departure.message_shape_key(TEXT),
                               since="2000-01-01T00:00:00Z", **scope)


@pytest.mark.parametrize("automation", [True, False])
def test_independent_first_departures_and_same_org_repeats(automation):
    for org in ("east", "west"):
        with using_org(org):
            first = judge(org, automation=automation)
            assert first.state == "departed" and first.guards["repeat"] == "passed", first.checks["repeat"]
            store.record_delivery(first.record_id, "delivered")
            assert recent()["id"] == first.record_id
            duplicate = judge(org, automation=automation)
            assert duplicate.state == "held" and duplicate.guards["repeat"] == "held"
            assert "already departed" in duplicate.reason_sentence()
            assert recent()["id"] == first.record_id


def test_matching_private_dashboard_cannot_supply_another_orgs_receipt():
    with using_org("east"):
        first = judge("east", kind="briefing")
        assert first.state == "departed" and first.guards["repeat"] == "exempt"
        store.record_delivery(first.record_id, "delivered")
        row = store.get_departure(first.record_id)
        assert not row["text_preview"] and "east private report" in row["receipt"]
        assert judge("east", kind="briefing").state == "departed"
    with using_org("west"):
        prior = recent()
        assert prior is None, "repeat lookup returned a foreign private record"
        decision = judge("west")
        assert decision.state == "departed" and decision.guards["repeat"] == "passed"
        saved = json.dumps(store.get_departure(decision.record_id))
        assert first.record_id not in saved and "east private report" not in saved


def test_dispatch_uses_the_organization_it_records_even_outside_a_request():
    with using_org("east"):
        assert judge("east", amount=4100).state == "departed"
        other = judge("west", amount=4110)
        assert other.state == "departed" and "since" not in other.checks["repeat"], other.checks["repeat"]
        assert store.get_departure(other.record_id) is None
    with using_org("west"):
        assert store.get_departure(other.record_id)["org_id"] == "west"
        held = judge("east", amount=4110)
        assert held.state == "held" and "noise band" in held.checks["repeat"]


def historical(org, *, hours=2, delivery=""):
    ts = datetime.now(timezone.utc) - timedelta(hours=hours)
    return store.record_departure(
        id=f"past-{hours}", ts=ts.strftime("%Y-%m-%dT%H:%M:%SZ"), kind="notify",
        org_id=org, state="departed", automation_id=SOURCE, target=TARGET, delivery=delivery,
        fingerprint=departure.message_shape_key(TEXT), receipt=json.dumps({"source": org + " private history"}),
    )


def test_older_same_org_history_wins_over_newer_foreign_history():
    own = historical("east")
    foreign = historical("west", hours=1)
    with using_org("east"):
        assert recent()["id"] == own
        decision = judge("east", automation=True)
        assert decision.state == "held"
        timestamp = store.get_departure(own)["ts"][:16].replace("T", " ")
        assert timestamp in decision.checks["repeat"]
    with using_org("west"):
        assert recent()["id"] == foreign


@pytest.mark.parametrize(("delivery", "hours", "expected"), [
    ("", 1, "held"), ("uncertain", 1, "held"), ("not_delivered", 1, "departed"),
    ("delivered", departure.REPEAT_WINDOW_HOURS + 1, "departed"),
])
def test_same_org_historical_delivery_and_window_rules(delivery, hours, expected):
    original = historical("east", hours=hours, delivery=delivery)
    with using_org("east"):
        before = store.get_departure(original)
        assert before is not None
        assert judge("east", automation=True).state == expected
        assert store.get_departure(original) == before


@pytest.mark.parametrize("signed", [False, True])
def test_history_without_an_org_stays_local_and_unchanged(monkeypatch, signed):
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1" if signed else "0")
    original = historical("")
    with monkeypatch.context() as local:
        local.setenv("PRAMANYX_REQUIRE_IDENTITY", "0")
        before = store.get_departure(original)
        assert before is not None
    with using_org(DEFAULT_ORG_ID):
        assert (recent() is None) == signed
        assert (recent(org_id="") is None) == signed
        first = judge(DEFAULT_ORG_ID, automation=True)
        assert first.state == ("departed" if signed else "held")
        assert judge(DEFAULT_ORG_ID, automation=True).state == "held"
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "0")
    assert store.get_departure(original) == before


@pytest.mark.parametrize("signed", [False, True])
def test_named_history_never_becomes_global_when_the_lookup_scope_is_blank(monkeypatch, signed):
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1" if signed else "0")
    own = historical(DEFAULT_ORG_ID)
    historical("foreign", hours=1)
    with using_org(DEFAULT_ORG_ID):
        assert recent()["id"] == own
        blank = recent(org_id="")
        if signed:
            assert blank is None
        else:
            assert blank["id"] == own
        assert judge(DEFAULT_ORG_ID, automation=True).state == "held"
