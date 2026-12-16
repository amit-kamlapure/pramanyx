"""A declaration is written under the schema of the graph the screen shows (2026-10-10).

Only a sole graph stored under the legacy default name may serve a different requested
schema. A named sibling must stay isolated. Edits always belong to the served graph.
"""
from __future__ import annotations

import json

import pytest

from pramanyx.ontology import overrides as OV
from pramanyx.ontology.models import OntologyGraph
from pramanyx.ontology.overrides import find_override
from tests.unit.test_action_design import ESCALATE
from tests.unit.test_object_bindings import GRAPH

CONN = "served-scope-t"


@pytest.fixture
def client(tmp_path, monkeypatch, request):
    from fastapi.testclient import TestClient

    from pramanyx.api import app
    from pramanyx.ontology import store as ST
    from pramanyx.util.json_store import KeyedJsonStore
    monkeypatch.setattr(OV, "_ROOT", tmp_path / "ontology_overrides")
    monkeypatch.setattr(OV, "_DRAFT_ROOT", tmp_path / "ontology_overrides_draft")
    monkeypatch.setattr(ST, "_store", KeyedJsonStore(tmp_path / "onto_cache.json", max_entries=20))
    schema = getattr(request, "param", "ecommerce")
    graph = OntologyGraph.model_validate({**json.loads(GRAPH.read_text()), "schema_name": schema})
    ST.save_ontology(CONN, schema, "fp", graph)
    monkeypatch.setattr("pramanyx.govern.guard", lambda *a, **k: None)
    return TestClient(app)


def test_a_named_sibling_schema_cannot_receive_an_action(client):
    r = client.put("/ontology/kinetic-actions/escalate_to_carrier",
                   params={"connection_id": CONN, "schema_name": "main"}, json=ESCALATE)
    assert r.status_code == 422
    with OV.viewing("draft"):
        for scope in ("ecommerce", "main"):
            assert find_override(CONN, scope, "action", "escalate_to_carrier") is None


@pytest.mark.parametrize("client,requested,served_schema", [
    ("ecommerce", "ecommerce", "ecommerce"),
    ("default", "main", "default"),
], indirect=["client"])
def test_an_action_declared_from_the_screen_is_kept_where_the_screen_reads_it(client, requested, served_schema):
    params = {"connection_id": CONN, "schema_name": requested}
    r = client.put("/ontology/kinetic-actions/escalate_to_carrier", params=params, json=ESCALATE)
    assert r.status_code == 200, r.text
    with OV.viewing("draft"):                                                   # a change waits in the draft (Arc OC-2)
        assert find_override(CONN, served_schema, "action", "escalate_to_carrier") is not None
        assert find_override(CONN, "main", "action", "escalate_to_carrier") is None
    served = client.get("/ontology", params={**params, "ontology_view": "draft"})   # as the editing screen reads it
    assert served.status_code == 200, served.text
    assert "escalate_to_carrier" in served.json()["kinetic_actions"]
