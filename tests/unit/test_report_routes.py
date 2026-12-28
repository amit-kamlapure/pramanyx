"""Regression checks for consent, scope, pricing, exactness and routing refusal."""

import asyncio
from types import SimpleNamespace
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from pramanyx.metastore import store
from pramanyx.semantic import report_routes as service
from pramanyx.semantic.portable import PortableDefinition
from tests.unit.test_portable_definition import example, mapping

DESCR = dict(
    id="order_book",
    revision=1,
    peer_connection_id="other",
    snapshot="test1",
    captured_at="2024-03-15T17:00:00+05:30",
    expires_at="2024-03-16T11:30:00Z",
    allow_summary=True,
    expected_bytes=77,
)
PERIOD = dict(
    id="order_book",
    revision=1,
    start="2024-02-01",
    end="2024-02-29",
    as_of="2024-03-15",
)
DATA = dict(
    columns=["grain_ok", "metric", "row_proof"],
    rows=[[True, "1234567890123456789", "a" * 64]],
    receipt_id="q",
)


def test_protected():
    from pramanyx.rbac import Permission
    from pramanyx.rbac.policy import required_permission
    from pramanyx.workspace.catalog_access import _protected

    for method, suffix, permission in [
        ("POST", "/register", Permission.ADMIN_MANAGE_ORG),
        ("POST", "", Permission.ANALYSIS_RUN),
        ("GET", "/{package}", Permission.ANALYSIS_RUN),
    ]:
        path = "/query/routes/{conn_id}" + suffix
        assert required_permission(method, path) == permission
        assert _protected(method, path)


def test_window():
    profile = service.RouteProfile(**DESCR)
    profile.check_freshness(datetime(2024, 3, 15, 11, 30, tzinfo=timezone.utc))
    for when in [
        datetime(2024, 3, 15, 11, 29, tzinfo=timezone.utc),
        datetime(2024, 3, 16, 11, 30, tzinfo=timezone.utc),
    ]:
        with pytest.raises(service.Held):
            profile.check_freshness(when)
    for patch in [
        dict(captured_at="2024-03-15"),
        dict(expires_at=profile.captured_at),
        dict(allow_summary=1),
    ]:
        with pytest.raises(ValidationError):
            service.RouteProfile(**(DESCR | patch))


@pytest.mark.parametrize(
    "fields",
    [
        dict(cached=True),
        dict(truncated=True),
        dict(error="fail"),
        dict(columns=["grain_ok", "row_proof"], rows=[[True, "b" * 64]]),
        dict(rows=[[True, "nan", "b" * 64]]),
        dict(rows=[[False, 1, "a" * 64]]),
        dict(rows=[[True, 1, ""]]),
        dict(rows=[]),
    ],
)
def test_incomplete_results_held(fields):
    with pytest.raises(service.Held):
        service.exact_report(DATA | fields)


def path(cid):
    return dict(
        connection=cid,
        profile=service.RouteProfile(**DESCR),
        engine="duckdb",
        snapshot="a",
        captured="",
        expires="",
        generation=1,
        definition=1,
        meaning="abc",
        binding=1,
        schema_name="main",
        sql="SELECT 1",
    )


def test_single_cent_is_material_even_above_double_precision():
    proof, values = service.exact_report(DATA)
    assert values == dict(metric=Decimal("1234567890123456789"))
    for change in [
        [True, "1234567890123456790", proof],
        [True, "1234567890123456789", "b" * 64],
        [True, None, proof],
    ]:
        with pytest.raises(service.Held):
            service.evaluate(
                path("other"), DATA | dict(rows=[change]), 1, False, (proof, values)
            )


@pytest.mark.parametrize(
    "kind,dsn",
    [
        ("postgres", "host=example.org"),
        ("postgres", "host=/tmp hostaddr=127.0.0.1"),
        ("postgres", "host=/tmp,elsewhere"),
        ("trino", "local"),
        ("duckdb", ":memory:"),
    ],
)
def test_remote_and_unknown_engines_excluded(monkeypatch, kind, dsn):
    monkeypatch.setattr(service, "get_dsn", lambda _: (kind, dsn))
    with pytest.raises(service.Held):
        service.local_engine("other")


def test_concurrent_reviews_are_scoped_to_current_definition(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "_DB_PATH", tmp_path / "test.db")
    d = PortableDefinition.model_validate(example())
    dest = ("org", "ws", "current")
    assert store.append_definition(
        *dest,
        previous=0,
        package=d.id,
        revision=1,
        definition=d.model_dump_json(),
        binding=mapping(d).model_dump_json(),
        group_stamps="{}",
        reviewer="admin",
    )
    seen = []

    def check(request, cid, *, admin=False):
        assert admin
        seen.append(cid)
        return (*dest[:2], cid), SimpleNamespace(user_id="reviewer")

    monkeypatch.setattr(service.portable, "destination", check)
    registration = service.RouteRegistration(
        previous=0, profile=service.RouteProfile(**DESCR)
    )
    assert service.register(None, "current", registration) == dict(generation=1)
    assert seen == ["current", "other"]
    with pytest.raises(HTTPException, match="changed"):
        service.register(None, "current", registration)
    assert store.route_profile(*dest, d.id)["reviewer"] == "reviewer"
    assert store.route_profile("org", "other", "current", d.id) is None
    assert not store.list_grants(org_id="org")


def test_review_requires_same_actor_registration_and_budget_before_query(monkeypatch):
    from pramanyx.routers import query

    actor = SimpleNamespace(user_id="first")
    paths = [path("current"), path("other")]
    budget = [1]
    dispatched = []
    stored = []

    async def read(body, *_):
        assert not body.use_cache
        assert body.source == "query_workbench" and body.price_revision == budget[0]
        assert body.limit == 2 and body.format == "legacy"
        dispatched.append(body.conn_id)
        return DATA

    monkeypatch.setattr(
        service.portable, "destination", lambda *a: (("org", "ws", "current"), actor)
    )
    monkeypatch.setattr(service.portable, "statement", lambda *a: None)
    monkeypatch.setattr(service, "checked_routes", lambda *a: (paths, budget[0]))
    monkeypatch.setattr(query, "query_run", read)
    monkeypatch.setattr(service, "record", lambda *a: stored.append(a) or "receipt")

    def run(**kwargs):
        return asyncio.run(
            service.compare(
                None, None, "current", service.RouteChoice(**PERIOD, **kwargs)
            )
        )

    token = run()["review"]
    assert dispatched == ["current", "other"]
    dispatched.clear()
    actor.user_id = "second"

    def reject():
        with pytest.raises(HTTPException):
            run(choose="other", review=token)
        assert not dispatched and not stored

    reject()
    actor.user_id = "first"
    budget[0] += 1
    reject()
    budget[0] = 1
    paths[1]["generation"] += 1
    reject()
    paths[1]["generation"] = 1
    assert run(choose="other", review=token)["receipt"] == "receipt"
    assert dispatched == ["current", "other"] and len(stored) == 1
    assert "row_proof" not in str(stored)

    async def unavailable(body, *_):
        if body.conn_id == "other":
            raise RuntimeError("private connection details")
        return DATA

    monkeypatch.setattr(query, "query_run", unavailable)
    with pytest.raises(HTTPException) as failure:
        run(choose="other", review=token)
    assert failure.value.status_code == 409
    assert "unavailable" in failure.value.detail
    assert "private connection" not in failure.value.detail
    assert len(stored) == 1
