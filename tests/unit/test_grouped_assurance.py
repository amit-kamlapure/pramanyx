"""Release checks must reproduce a complete typed grouped answer and its relationship choices."""
import json

import duckdb
import pytest

from pramanyx.ontology.release import ReleaseRefused
from pramanyx.semantic import assurance, grouped_assurance as grouped
from tests.unit import test_metric_views_m3 as shop
from tests.unit.test_metric_semantic_correctness import FIXTURE, METRICS, role_graph

graph = shop.graph


@pytest.fixture
def registry(graph, tmp_path, monkeypatch):
    from pramanyx.db.registry import add_connection
    from pramanyx.ontology.store import save_ontology
    from pramanyx.semantic.metrics import save_metric
    path = tmp_path / "roles.duckdb"
    with duckdb.connect(str(path)) as db:
        db.execute("CREATE SCHEMA ecommerce; SET schema='ecommerce'")
        db.execute(FIXTURE)
    metrics = tmp_path / "metrics.json"
    metrics.write_text("[]")
    monkeypatch.setenv("PRAMANYX_METRICS_PATH", str(metrics))
    connection = add_connection("Grouped release", "duckdb", str(path))
    g, _ = role_graph(graph, "original")
    g.connection_id, g.schema_name = connection, "ecommerce"
    save_ontology(connection, "ecommerce", g.schema_fingerprint, g)
    for m in METRICS.values():
        save_metric(m.model_copy(update={"connection": connection, "schema_name": "ecommerce", "tables": ["orders"]}))
    return connection, g, path


def run(conn, by="order_to_customer.country", limit=200):
    from pramanyx.routers.metrics import query_metric, _MetricQuery
    return query_metric(_MetricQuery(metric="ticket", schema_name="ecommerce", connection_id=conn, by=[by],
                                     limit=limit, capture_for_review=True))


def test_grouped_protection(registry, monkeypatch):
    from pramanyx.semantic.metrics import definition_at, save_metric
    conn, g, path = registry
    response = run(conn)
    assert not response.get("snapshot_reason"), response.get("snapshot_reason")
    receipt = response["receipt_id"]
    assert receipt
    report = assurance.protect(conn, receipt)
    row = report["rows"][0]
    assert row["contrast"] and row["alternative"] == "bill.country"
    assert row["actual"] == "2 groups" and not report["blocked"]
    assert "DE" not in json.dumps({k:v for k,v in assurance._cases(conn)[0].items() if k != "sealed"})
    assert assurance.dashboard(conn)["history"][0]["rows"][0]["contrast"] == row["contrast"]
    from pramanyx.db.pool import evict_conn
    evict_conn(conn)
    with duckdb.connect(str(path)) as db:
        db.execute("DELETE FROM ecommerce.orders")
    renamed = g.model_copy(deep=True)
    renamed.relationships["Customer_RELATES_TO_Order"].reverse_api_name = "buyer"
    renamed.relationships["billing"].reverse_api_name = "invoice_customer"
    renamed.relationships = dict(reversed(list(renamed.relationships.items())))
    assert not assurance.check(conn, "Renamed", graph=renamed)["blocked"]
    renamed.relationships["billing"].to_col = "customer_id"
    assert assurance.check(conn, "Mapping changed", graph=renamed)["blocked"]
    from pramanyx.semantic import metric_roles
    from pramanyx.semantic.query_planner import Planner
    from pramanyx.agent.governed_metric import dimensions_asked
    from functools import partial
    renamed.relationships["billing"].to_col = "billing_id"
    assert metric_roles.remember(conn, receipt)["saved"]
    with pytest.raises(ReleaseRefused, match="owner"):
        metric_roles.remember(conn, receipt, shared=True)
    root = definition_at("ticket", conn, "ecommerce")
    dims = Planner(renamed, METRICS.get).dimensions(root)
    pref = partial(metric_roles.preferred, conn, "ecommerce", root, renamed)
    assert dimensions_asked("Break down by country", dims, pref) == ["buyer.country"]
    assert dimensions_asked("Break down by invoice customer country", dims, pref) == ["invoice_customer.country"]
    assert not assurance.check(conn, "Label", candidate=root.model_copy(update={"label": "Spend"}))["blocked"]
    dep = definition_at("revenue", conn, "ecommerce")
    change = dep.model_copy(update={"filters": ["total_amount >= 40"]})
    diff = assurance.check(conn, "Population", name="revenue", candidate=change)
    assert diff["blocked"] == 1 and diff["rows"][0]["examples"]
    with pytest.raises(ReleaseRefused):
        save_metric(change)
    monkeypatch.setattr(grouped, "authorized", lambda src: False)
    assert assurance.dashboard(conn) == {"items": [], "history": []}
    with pytest.raises(ReleaseRefused):
        assurance.check(conn, "Access revoked", enforce=True)


def test_clipped_answer_cannot_be_protected(registry):
    conn, _, _ = registry
    response = run(conn, limit=1)
    with pytest.raises(ReleaseRefused, match="incomplete|complete"):
        assurance.protect(conn, response["receipt_id"])


def test_typed_grouping(registry):
    from pramanyx.semantic.answer_comparison import _evidence, Ledger
    conn, _, path = registry
    with duckdb.connect(str(path)) as db:
        db.execute("UPDATE ecommerce.orders SET status='NULL' WHERE order_id=2")
    result = run(conn, by="status")
    receipt = result["receipt_id"]
    _, evidence = _evidence(Ledger.default().artifact_by_id(receipt))
    assert {'["NULL"]', '[null]'} <= evidence["groups"].keys()
    assert not assurance.protect(conn, receipt)["blocked"]


def test_editor_preview_with_population_change(registry):
    from pramanyx.routers.metrics import AnswerRevision, _MetricQuery, check_answer_revision, query_metric
    conn, _, _ = registry
    result = query_metric(_MetricQuery(metric="revenue", schema_name="ecommerce", connection_id=conn,
                                        by=["status"], capture_for_review=True))
    receipt = result["receipt_id"]
    assurance.protect(conn, receipt)
    item = assurance.dashboard(conn)["items"][0]
    edit = AnswerRevision(receipt=receipt, definition_digest=item["definition_digest"],
                          label="New label", measure=item["measure"])
    assert not check_answer_revision(conn, edit)["blocked"]
    edit.predicates = ["total_amount >= 40"]
    preview = check_answer_revision(conn, edit)
    assert preview["blocked"] == 1 and preview["rows"][0]["examples"]
    assert not assurance.check(conn, "Unmodified")["blocked"]


def test_unauthorized_workspace_gets_no_old_values(registry):
    from pramanyx.workspace.context import workspace_scope
    conn, _, _ = registry
    assurance.protect(conn, run(conn)["receipt_id"])
    with workspace_scope("other"):
        assert assurance.dashboard(conn) == {"items": [], "history": []}
        with pytest.raises(ReleaseRefused, match="workspace"):
            assurance.check(conn, "Wrong scope", enforce=True)


def test_grouped_snapshot_needs_current_semantic_authorization(registry, monkeypatch):
    from pramanyx.db import metric_snapshot as platform
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.semantic import metric_snapshot
    from pramanyx.semantic.answer_comparison import receipt_owner

    conn, _, _ = registry
    receipt = run(conn)["receipt_id"]
    owner = receipt_owner()
    version = Ledger.default().kv_get("answer_values_" + owner, receipt)["version"]
    assert "relations" in metric_snapshot.load(owner, version)
    assert platform.load(owner, version) is None
    monkeypatch.setattr(grouped, "authorized", lambda src: False)
    assert metric_snapshot.load(owner, version) is None
