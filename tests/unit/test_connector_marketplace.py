"""Marketplace uses the real Fabric projection, receipt store and access gates."""

from contextlib import nullcontext
import json
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException, Request

from pramanyx.connectors.extensions import parse_manifest, releases
from pramanyx.pipeline import fabric
from pramanyx.routers import fabric as reviews
from pramanyx.routers import marketplace as market


@pytest.fixture
def session(monkeypatch):
    monkeypatch.setenv("PRAMANYX_SECRET_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(reviews, "pipeline_scope", lambda *a, **kw: "private")
    monkeypatch.setattr(reviews, "source_visible", lambda *a: True)
    monkeypatch.setattr(reviews, "open_source", lambda conn: nullcontext(None))
    monkeypatch.setattr(
        reviews,
        "visible_columns",
        lambda *a: {"CustomerID": "text", "Country": "text", "City": "text"},
    )
    monkeypatch.setattr(market, "get_conn_type", lambda conn: "sqlite")
    monkeypatch.setattr(reviews, "get_conn_type", lambda conn: "sqlite")

    def read(db, conn, sql, limit, params):
        assert conn == "north" and limit == 2 and params == {"record_id": "ALFKI"}
        assert "ALFKI" not in sql
        return [("ALFKI", "Berlin" if '"City"' in sql else "Germany")]

    monkeypatch.setattr(reviews, "read_source", read)
    return Request({"type": "http", "headers": []}), uuid4().hex


def grant(i=0, revision=0, **changes):
    document = releases()[i].model_dump_json()
    preview = market.inspect_manifest(market.Document(document=document), "owner")
    return market.Grant(
        **dict(
            dict(
                document=document,
                fingerprint=preview["fingerprint"],
                conn_id="north",
                external_id="ALFKI",
                name="Customer review",
                revision=revision,
            ),
            **changes,
        )
    )


@pytest.mark.parametrize(
    "change",
    [
        {"act": "write"},
        {"listen": "background"},
        {"dsn": "outside"},
        {"table": "main.a;drop"},
        {"key": "Country"},
        {"column": "*"},
        {"version": True},
        {"engine": "unregistered"},
        {"sdk": "fabric/2"},
    ],
)
def test_sdk_refuses_extensions_outside_contract(change):
    with pytest.raises(HTTPException) as denied:
        market.Document(
            document=json.dumps(dict(releases()[0].model_dump(), **change))
        ).parse()
    assert denied.value.status_code == 422


def test_sdk_roundtrip_and_duplicate_rejection():
    for manifest in releases():
        assert (
            parse_manifest(manifest.model_dump_json(indent=2)).fingerprint
            == manifest.fingerprint
        )
    with pytest.raises(ValueError, match="Duplicate"):
        parse_manifest('{"act": "write", "act": "none"}')


def test_real_review_upgrade_and_withdrawal(session):
    request, owner = session
    item = market.install("new", grant(), request, owner)
    key = item["id"]
    assert not market.catalog(request, "different")["installed"]
    assert market.catalog(request, owner)["installed"] == [item]
    state = reviews.review(key, request, None, owner)
    assert state["facts"][0]["value"] == "Germany"
    assert not state["fields"]
    record = state["facts"][0]["source"]["record"]
    reviews.change(
        key,
        reviews.Change(
            op="link",
            record=record,
            revision=1,
            relation="Same object",
            reason="Verified key",
        ),
        request,
        owner,
    )
    with pytest.raises(HTTPException, match="changed"):
        market.install(key, grant(1, 1), request, owner)
    upgraded = market.install(key, grant(1, 2), request, owner)
    assert [g["revision"] for g in upgraded["grants"]] == [1, 3]
    assert "City" not in reviews.review(key, request, 2, owner)["fields"]
    state = reviews.review(key, request, None, owner)
    assert state["fields"]["City"]["value"] == "Berlin"
    assert state["fields"]["Country"]["value"] == "Germany"
    with pytest.raises(HTTPException, match="changed"):
        market.revoke(key, market.Revocation(revision=2), owner)
    with pytest.raises(HTTPException, match="unavailable"):
        market.revoke(key, market.Revocation(revision=3), "different")
    market.revoke(key, market.Revocation(revision=3), owner)
    assert not market.catalog(request, owner)["installed"]
    for through in (1, None):
        with pytest.raises(HTTPException) as denied:
            reviews.review(key, request, through, owner)
        assert denied.value.status_code == 410
    with pytest.raises(HTTPException, match="withdrawn"):
        market.install(key, grant(1, 4), request, owner)
    assert fabric.history(owner, key)[-1]["kind"] == "Withdrawn"


def test_failure_preserves_grant_and_policy_blocks_replay(session, monkeypatch):
    request, owner = session
    with pytest.raises(HTTPException, match="Manifest changed"):
        market.install("new", grant(fingerprint="0" * 64), request, owner)
    assert not market.catalog(request, owner)["installed"]
    key = market.install("new", grant(), request, owner)["id"]
    for attempt in (grant(0, 1), grant(2, 1), grant(1, 1, external_id="other")):
        with pytest.raises(HTTPException):
            market.install(key, attempt, request, owner)
    monkeypatch.setattr(reviews, "visible_columns", lambda *a: {})
    with pytest.raises(HTTPException, match="Installation unchanged"):
        market.install(key, grant(1, 1), request, owner)
    assert len(fabric.history(owner, key)) == 1
    monkeypatch.setattr(reviews, "source_visible", lambda *a: False)
    view = market.catalog(request, owner)
    assert not view["installed"] and view["withheld"] == [{"id": key, "revision": 1}]
    with pytest.raises(HTTPException, match="withheld"):
        market.install(key, grant(1, 1), request, owner)
    market.revoke(key, market.Revocation(revision=1), owner)
    assert not market.catalog(request, owner)["withheld"]


def test_custom_sdk_release_and_fabric_withdrawal(session):
    request, owner = session

    def custom(i, revision, **overrides):
        data = dict(
            releases()[i].model_dump(), package="my-accounts", object_type="Account"
        )
        manifest = market.ConnectorManifest(**(data | overrides))
        return grant(
            i,
            revision,
            document=manifest.model_dump_json(),
            fingerprint=manifest.fingerprint,
        )

    item = market.install("new", custom(0, 0), request, owner)
    key = item["id"]
    assert reviews.review(key, request, None, owner)["object_type"] == "Account"
    with pytest.raises(HTTPException, match="redefine"):
        market.install(key, custom(1, 1, field="Country"), request, owner)
    with pytest.raises(HTTPException, match="different package"):
        market.install(key, custom(1, 1, table="main.Other"), request, owner)
    market.install(key, custom(1, 1), request, owner)
    reviews.change(key, reviews.Change(op="withdraw", revision=2), request, owner)
    assert not market.catalog(request, owner)["installed"]
    with pytest.raises(HTTPException, match="withdrawn"):
        market.install(key, custom(1, 3, version=3), request, owner)


def test_plain_reviews_cannot_be_upgraded_or_revoked_in_marketplace(session):
    request, owner = session
    item = reviews.change(
        "new", reviews.Change(op="create", name="Plain", revision=0), request, owner
    )
    key = item["id"]
    with pytest.raises(HTTPException, match="Installation unavailable"):
        market.install(key, grant(1, 1), request, owner)
    with pytest.raises(HTTPException, match="Installation unavailable"):
        market.revoke(key, market.Revocation(revision=1), owner)
    assert reviews.review(key, request, None, owner)["name"] == "Plain"
