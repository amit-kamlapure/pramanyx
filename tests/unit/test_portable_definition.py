"""Cross-engine portable semantics, collision and authority invariants."""

import json
from pathlib import Path

import duckdb
import pytest
from pydantic import ValidationError

from pramanyx.intake import portable as service
from pramanyx.metastore import store
from pramanyx.semantic.portable import (
    PortableBinding,
    PortableDefinition,
    Period,
    compile_period,
    meaning,
)


def example():
    return json.loads(
        (
            Path(__file__).resolve().parents[2] / "web/lib/portableExample.json"
        ).read_text()
    )


def mapping(doc):
    return PortableBinding.model_validate(
        dict(
            schema_name="main",
            tables={
                name: dict(table=name, columns={k: k for k in value.fields})
                for name, value in doc.sources.items()
            },
            groups=dict(steward="curators", unrestricted="finance", western="regional"),
        )
    )


@pytest.mark.parametrize(
    "patch",
    [
        dict(version="portable/2"),
        dict(revision=True),
        dict(currency="usd"),
        dict(sql="select 1"),
        dict(root="hidden"),
        dict(calendar="Europe/Berlin"),
        dict(id="id;"),
        dict(valid_from="2023-02-29"),
        dict(access={}),
        dict(access={"x": {"equals": {"missing": "West"}}}),
        dict(owner_requirement="western"),
        dict(private_notes="private"),
        dict(grants=["user:root"]),
        dict(
            metrics={
                "cycle": {
                    "label": "Bad",
                    "calculation": dict(op="ratio", left="cycle", right="cycle"),
                }
            }
        ),
    ],
)
def test_reject_unsafe_or_unbound(patch):
    with pytest.raises(ValidationError):
        PortableDefinition.model_validate(example() | patch)


def test_roundtrip_and_conflicts():
    d = PortableDefinition.model_validate(example())
    b = mapping(d)
    assert d == PortableDefinition.model_validate_json(d.model_dump_json())
    data = example()
    data["metrics"]["net_sales"]["label"] = "After returns"
    other = PortableDefinition.model_validate(data)
    assert meaning(other) == meaning(d)
    assert service.changes(d.model_dump(), other.model_dump()) == [
        dict(
            path="metrics.net_sales.label",
            **{"from": "Net sales", "to": "After returns"},
        )
    ]
    data["metrics"]["posted_refunds"]["calculation"]["date_field"] = "order_date"
    assert meaning(PortableDefinition.model_validate(data)) != meaning(d)
    assert service.collisions(d, {}, ["sales AFTER returns"])
    assert service.collisions(d, {}, ["Net_sales"])
    assert not service.collisions(d, {}, [])
    fields = {"orders": dict(d.sources["orders"].fields)}
    assert service.inspect_binding(d, b, fields, b.groups) == []
    del fields["orders"]["refund_date"]
    fields["orders"]["order_cents"] = "double"
    issues = service.inspect_binding(d, b, fields, {})
    assert len(issues) == 5
    assert any("refund_date" in reason for reason in issues)


def test_append_scope_and_stale_review(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "_DB_PATH", tmp_path / "local.db")
    d = PortableDefinition.model_validate(example())
    b = mapping(d)
    dest = ("acme", "main", "one")

    def save(rev, prev):
        return store.append_definition(
            *dest,
            previous=prev,
            package=d.id,
            revision=rev,
            definition=d.model_dump_json(),
            binding=b.model_dump_json(),
            group_stamps="{}",
            reviewer="admin",
        )

    assert save(1, 0)
    assert not save(1, 0)
    assert not save(2, 0)
    assert save(2, 1)
    assert store.current_definitions(*dest)[d.id]["revision"] == 2
    for scope in [
        ("other", "main", "one"),
        ("acme", "private", "one"),
        ("acme", "main", "two"),
    ]:
        assert not store.current_definitions(*scope)
    assert not store.list_grants(org_id="acme")


def test_rollups_and_join_fanout():
    raw = example()
    raw["sources"]["zones"] = dict(
        grain="code", fields={"code": "text", "area": "text"}
    )
    raw["joins"]["market"] = dict(
        source="zones", foreign_key="region", cardinality="many_to_one"
    )
    raw["metrics"]["gross_sales"]["calculation"]["include"]["area"] = "Domestic"
    doc = PortableDefinition.model_validate(raw)
    binding = mapping(doc)
    period = Period(
        id=doc.id, revision=1, start="2024-02-01", end="2024-02-29", as_of="2024-03-15"
    )
    with duckdb.connect() as db:
        db.execute("create table zones(code varchar,area varchar)")
        db.execute("insert into zones values ('West','Domestic'),('North','Domestic')")
        db.execute("""create table orders as select * from (values
          ('a',date '2024-01-13','West','completed',120,date '2024-02-01',80),
          ('b',date '2024-02-01','West','completed',100,date '2024-03-01',90),
          ('c',date '2024-02-29','North','completed',220,NULL,0),
          ('d',date '2024-02-29','North','completed',280,NULL,0),
          ('e',date '2024-02-29','West','cancelled',400,NULL,0)
          ) t(order_id,order_date,region,status,order_cents,refund_date,refund_cents)""")

        def read(*rights, p=period):
            return db.execute(compile_period(doc, binding, p, set(rights))).fetchone()

        assert read("western") == (True, 100, 80, 20, 1, 1, 100)
        assert read("unrestricted", "western") == (True, 600, 80, 520, 3, 1, 200)
        assert (
            read("western", p=period.model_copy(update=dict(start="2024-02-29")))[-1]
            is None
        )
        with pytest.raises(ValueError):
            read("western", p=period.model_copy(update=dict(as_of="2024-02-28")))
        with pytest.raises(ValueError):
            read()
        db.execute("insert into zones values ('West','Domestic')")
        assert read("western") == (False, None, None, None, None, None, None)


def test_review_bound_to_live_destination_and_member(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from fastapi import HTTPException
    from pramanyx.ontology import vocabulary
    from pramanyx.semantic import metrics

    monkeypatch.setattr(store, "_DB_PATH", tmp_path / "review.db")
    actor = SimpleNamespace(user_id="reviewer")
    dest = ("acme", "private", "live")
    monkeypatch.setattr(service, "destination", lambda *a, **k: (dest, actor))
    monkeypatch.setattr(service, "has_permission", lambda *a: True)
    monkeypatch.setattr(vocabulary, "synonyms_for", lambda *a: [])
    monkeypatch.setattr(metrics, "list_metrics", lambda **k: [])
    d = PortableDefinition.model_validate(example())
    b = mapping(d)
    stamps = {k: str(i) for i, k in enumerate(b.groups)}
    cols = {"orders": dict(d.sources["orders"].fields)}
    monkeypatch.setattr(service, "live_fields", lambda *a: cols)
    monkeypatch.setattr(service, "stamps", lambda *a: stamps)
    memberships = ["regional"]
    monkeypatch.setattr(service.groups, "groups_of", lambda *a: memberships)

    def review(approval=""):
        return service.review(None, "live", d, b, approval)

    approved = review()["review"]
    assert approved and not store.current_definitions(*dest)
    actor.user_id = "another"
    with pytest.raises(HTTPException, match="Review"):
        review(approved)
    actor.user_id = "reviewer"
    b.groups["western"] = "finance"
    with pytest.raises(HTTPException, match="Review"):
        review(approved)
    assert not store.current_definitions(*dest)
    b.groups["western"] = "regional"
    assert review(approved)["applied"]
    same = review()
    assert same["status"] == "identical"
    assert review(same["review"])["applied"]
    assert store.current_definitions(*dest)[d.id]["generation"] == 1
    assert not store.list_grants(org_id="acme")
    p = Period(
        id=d.id, revision=1, start="2024-02-01", end="2024-02-29", as_of="2024-03-15"
    )

    def statement():
        return service.statement(None, "live", p)[0]

    assert "West" in statement()
    cols["orders"]["order_cents"] = "double"
    with pytest.raises(HTTPException, match="destination changed"):
        statement()
    cols["orders"]["order_cents"] = "integer"
    memberships.clear()
    with pytest.raises(HTTPException, match="unavailable"):
        statement()
    memberships.append("regional")
    stamps["western"] = "recreated"
    with pytest.raises(HTTPException, match="unavailable"):
        statement()


def test_policy_routes():
    from pramanyx.rbac import Permission
    from pramanyx.rbac.policy import required_permission
    from pramanyx.workspace.catalog_access import _protected

    base = "/intake/portable/{conn_id}"
    for method, path, required in [
        ("GET", base, Permission.ANALYSIS_RUN),
        ("POST", base, Permission.ADMIN_MANAGE_ORG),
        ("POST", base + "/sample", Permission.ADMIN_MANAGE_ORG),
        ("POST", "/query/portable/{conn_id}", Permission.ANALYSIS_RUN),
    ]:
        assert required_permission(method, path) == required
        assert _protected(method, path)
