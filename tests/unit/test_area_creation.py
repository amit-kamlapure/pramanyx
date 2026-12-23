"""Create a single business area from a panel that may have an incomplete or stale view."""
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from pramanyx.orgsettings import store
from pramanyx.orgsettings.models import AreaDeclaration, OrgSettings
from pramanyx.semantic import areas, metric_map
from pramanyx.semantic.metric_map import Area, MetricMap


@pytest.fixture
def client(tmp_path, monkeypatch):
    from pramanyx.routers import metrics

    monkeypatch.setattr(store, "_PATH", tmp_path / "org_settings.json")
    monkeypatch.setattr(metrics, "_declared_schema", lambda conn: None)
    monkeypatch.setattr(areas, "install_names", lambda: {"elsewhere": ("Elsewhere", "")})
    package = Area(id="orders", name="Orders", question="", pack_id="retail")
    monkeypatch.setattr(metric_map, "map_for", lambda conn, schema: MetricMap(areas=[package]))
    store.save_org_settings(OrgSettings(company_name="Unchanged", areas=[
        AreaDeclaration(id="orders", name="Custom orders", icon="bag", question="A custom question",
                        description="Keep this", featured=[{"kind": "metric", "ref": "orders_total"}]),
        AreaDeclaration(id="hidden", technical_owners=["user:jo"]),
        AreaDeclaration(id="existing", name="Existing", parent="orders"),
    ]))
    app = FastAPI()
    app.include_router(metrics.router)
    return TestClient(app)


def test_create_preserves_all_declarations_and_settings(client, monkeypatch):
    from pramanyx.kernel.ledger import Ledger

    before = store.load_org_settings()
    events = []
    ledger = SimpleNamespace(emit=lambda kind, payload: events.append((kind, payload)))
    monkeypatch.setattr(Ledger, "default", classmethod(lambda cls: ledger))
    body = dict(id="support", name="Support", parent="existing", question="Who needs help?", icon="phone",
                description="Read **this**.", technical_owners=["user:ana"], business_owners=["user:bo"])
    result = client.post("/areas/shop", json=body)
    assert result.status_code == 201 and result.json() == {"id": "support"}
    assert store.load_org_settings() == before.model_copy(update={"areas": [*before.areas, AreaDeclaration(**body)]})
    created = areas.areas_for("shop")[-1]
    assert created == {**body, "source": "organisation", "featured": [], "pack_id": ""}
    [(kind, event)] = events
    assert kind == "area.changed" and event["area"] == "support" and event["by"].startswith("user:")
    assert event["changed"]["parent"] == {"from": "", "to": "existing"}


@pytest.mark.parametrize("area_id", ["orders", "other", "hidden", "existing", "elsewhere"])
def test_creation_cannot_replace_any_known_area(client, area_id):
    before = store._PATH.read_bytes()
    assert client.post("/areas/shop", json={"id": area_id, "name": "Replacement"}).status_code == 409
    assert store._PATH.read_bytes() == before


@pytest.mark.parametrize("invalid", [
    {"id": "Bad Id"}, {"name": " "}, {"parent": "unknown"}, {"parent": "support"}, {"icon": "bad icon"},
    {"description": "x" * 2001}, {"featured": [{"kind": "table", "ref": "x"}]},
])
def test_creation_validates_before_writing(client, invalid):
    before = store._PATH.read_bytes()
    assert client.post("/areas/shop", json={"id": "support", "name": "Support", **invalid}).status_code == 422
    assert store._PATH.read_bytes() == before


def test_creation_refuses_unreadable_settings(client):
    store._PATH.write_text("{")
    assert client.post("/areas/shop", json={"id": "support", "name": "Support"}).status_code == 422
    assert store._PATH.read_text() == "{"


def test_creation_counts_the_existing_branch_when_checking_depth(client):
    parent = "existing"
    for identifier in ("third", "fourth", "fifth", "sixth"):
        result = client.post("/areas/shop", json={"id": identifier, "name": identifier, "parent": parent})
        if identifier == "sixth":
            assert result.status_code == 422 and "6 levels deep" in result.json()["detail"]
        else:
            assert result.status_code == 201
        parent = identifier
    assert store.load_org_settings().areas[-1].id == "fifth"


def test_creation_is_a_human_admin_action(client, monkeypatch):
    from pramanyx.mcp.client import AGENT_HEADER, AGENT_MARK
    before = store._PATH.read_bytes()
    body = {"id": "support", "name": "Support"}
    assert client.post("/areas/shop", json=body, headers={AGENT_HEADER: AGENT_MARK}).status_code == 403
    monkeypatch.setattr("pramanyx.rbac.resolver.has_permission", lambda principal, perm: False)
    assert client.post("/areas/shop", json=body).status_code == 403
    assert store._PATH.read_bytes() == before


def test_concurrent_creations_do_not_lose_each_other(client):
    def create(identifier):
        return client.post("/areas/shop", json={"id": identifier, "name": identifier}).status_code

    with ThreadPoolExecutor(max_workers=3) as pool:
        assert sorted(pool.map(create, ["support", "service", "support"])) == [201, 201, 409]
    assert {a.id for a in store.load_org_settings().areas} == {"orders", "existing", "hidden", "support", "service"}
