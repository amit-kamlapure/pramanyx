"""Standing synthesis stays private, including chat, cached tools and the graph."""
from contextlib import contextmanager
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from pramanyx.agent import platform_tools
from pramanyx.canvas import store as canvases
from pramanyx.canvas.models import CanvasScope
from pramanyx.db import registry
from pramanyx.db.connection import result_cache_tenancy
from pramanyx.explorer import store
from pramanyx.explorer.dossier import receipt_key
from pramanyx.kernel.ledger import Ledger
from pramanyx.knowledge import brief_context, briefing
from pramanyx.metastore import store as grants
from pramanyx.ontology import context_graph_store as graphs
from pramanyx.ontology.context_graph import ContextGraph, RetiredNode, add_briefs
from pramanyx.ontology.context_graph_export import build_pack_payload
from pramanyx.org import context
from pramanyx.rbac.store import assign_role
from pramanyx.security.authz import Principal
from pramanyx.workspace import catalog_access, store as workspaces
from pramanyx.workspace.context import workspace_scope

A, B = "a@example.invalid", "b@example.invalid"


@contextmanager
def reader(lab, who):
    actor = context.set_actor(who)
    user = context.set_user_id(who)
    token = catalog_access._reader.set(catalog_access.Reader(Principal(who, lab.org), False, False))
    try:
        with workspace_scope(lab.ws):
            yield
    finally:
        catalog_access._reader.reset(token)
        context.reset_user_id(user)
        context.reset_actor(actor)


@pytest.fixture
def lab(tmp_path, monkeypatch):
    import duckdb
    from pramanyx.api import app

    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    monkeypatch.setenv("PRAMANYX_IDENTITY_FROM_PROXY", "1")
    monkeypatch.setattr(graphs, "_ROOT", tmp_path / "graphs")
    monkeypatch.setattr(briefing, "_CACHE_PATH", tmp_path / "story.json")
    monkeypatch.setattr(store, "_DATA_DIR", tmp_path)
    monkeypatch.setattr("pramanyx.explorer.revalidate_live.revalidate_for_briefing", lambda *a: None)
    monkeypatch.setattr("pramanyx.knowledge.patterns.get_patterns", lambda *a, **kw: [])
    db = tmp_path / "lab.duckdb"
    with duckdb.connect(str(db)) as conn:
        conn.execute("CREATE TABLE orders AS SELECT 1 AS id")

    case = SimpleNamespace(org=uuid4().hex, calls=[], client=TestClient(app))
    with context.using_org(case.org):
        workspaces.ensure_default_workspace()
        case.ws = next(w.id for w in workspaces.list_workspaces() if w.is_default)
        case.cid = registry.add_connection("Lab", "duckdb", str(db), workspace_id=case.ws)
        case.url = f"/exploration/{case.cid}/briefing"
        case.canvas = canvases.create_canvas("Test", [CanvasScope(connection_id=case.cid)], created_by="user:"+A)
        graphs.save_graph(ContextGraph(org_id=case.org, connection_id=case.cid, schema_name="main"))
        items = []
        for who in (A, B):
            assign_role(case.org, who, "analyst")
            grants.add_grant("user:"+who, "workspace:"+case.ws, "catalog_read", source="explicit")
            with reader(case, who):
                items.append(dict(id=who, finding="Count is 1", domain="Test", sql="SELECT COUNT(*) FROM orders",
                                  confidence=0.9, novelty=3, policy_scope=result_cache_tenancy()))
        case.items = items
        data = {**store._empty(), store.FINDINGS: items}
        store.save(case.cid, data)
        store.save(case.cid+"__main", data)
        store.save_canvas(case.canvas.id, data)

        def complete(**kwargs):
            case.calls.append(context.current_actor())
            return briefing.BriefingNarrative(
                narrative=f"Read {len(case.calls)} [1]", headline_theme="Orders",
                citations=[briefing.BriefingCitation(ref="1", insight_id="model", domain="Test", finding="Count is 1")])

        monkeypatch.setattr("pramanyx.llm.provider.get_provider", lambda *a: SimpleNamespace(complete=complete))
        yield case
        case.client.close()


def post(lab, who, suffix="", *, canvas=False, status=200):
    url = f"/exploration/canvas/{lab.canvas.id}/briefing" if canvas else lab.url
    res = lab.client.post(url + suffix, headers={"X-Pramanyx-Org": lab.org, "X-Pramanyx-User": who,
                                                 "X-Pramanyx-Workspace": lab.ws})
    assert res.status_code == status, res.text
    result = res.json()
    assert "_standing" not in result
    if result.get("available"):
        assert result["citations"][0]["insight_id"] == who
    return result


def assert_context(lab, who, expected):
    with reader(lab, who):
        entry = briefing.peek_entry(lab.cid)
        assert (entry or {}).get("narrative") == expected
        assert platform_tools.get_briefing(lab.cid, {}).get("narrative") == expected
        block = brief_context.brief_block_for_scope(lab.cid, None)
        assert (expected in block) if expected else not block
        graph = graphs.committed_graph(lab.org, lab.cid, "main")
        node = graph.nodes.get("brief:" + lab.cid)
        assert (node.summary if node else None) == expected
        assert not any(n["kind"] == "brief" for n in build_pack_payload(graph)["nodes"])


def test_two_readers_refresh_and_context(lab):
    assert post(lab, A)["narrative"] == "Read 1 [1]"
    assert_context(lab, B, None)
    assert post(lab, B, "?period=history")["narrative"] == "Read 2 [1]"
    assert post(lab, B, "?refresh=true")["narrative"] == "Read 3 [1]"
    assert post(lab, A)["narrative"] == "Read 1 [1]"
    assert_context(lab, A, "Read 1 [1]")
    assert_context(lab, B, "Read 3 [1]")
    assert lab.calls == [A, B, B]
    assert "Read " not in graphs.graph_path(lab.org, lab.cid, "main").read_text()
    assert not Ledger.default().artifacts_of_kind("briefing", conn_id=lab.cid)
    post(lab, "ungranted", status=403)


def test_schema_and_canvas_are_private_and_purge_together(lab):
    for who in (A, B):
        schema = post(lab, who, "?schema=main")
        canvas = post(lab, who, canvas=True)
        with reader(lab, who):
            assert schema["narrative"] in brief_context.brief_block_for_scope(lab.cid, "main")
            assert canvas["narrative"] in brief_context.brief_block_for_scope(lab.cid, None, lab.canvas.id)
            assert schema["narrative"] != canvas["narrative"]
    canvases.set_sharing(lab.canvas.id, "chosen", [])
    post(lab, B, canvas=True, status=403)
    with reader(lab, B):
        assert not briefing.peek_briefing("canvas:" + lab.canvas.id)
    assert post(lab, A, canvas=True)["available"]
    assert briefing.invalidate(lab.cid) == 4
    assert not briefing._store().load()


def test_revoke_after_generation_withholds_only_that_reader(lab):
    post(lab, A)
    post(lab, B)
    grants.revoke_grant("user:"+A, "workspace:"+lab.ws, "catalog_read")
    post(lab, A, status=404)
    assert_context(lab, A, None)
    assert_context(lab, B, "Read 2 [1]")


def test_uncited_input_removed_or_changed(lab):
    extra = dict(lab.items[0], id="extra", novelty=1, finding="Other result")
    def save(rows):
        store.save(lab.cid+"__main", {**store._empty(), store.FINDINGS: rows})
    save([*lab.items, extra])
    post(lab, A)
    save(lab.items)
    assert_context(lab, A, None)
    assert post(lab, A)["narrative"] == "Read 2 [1]"
    save([dict(lab.items[0], finding="Corrected"), lab.items[1]])
    assert_context(lab, A, None)
    assert post(lab, A)["narrative"] == "Read 3 [1]"


def test_policy_change_without_user_change(lab, monkeypatch):
    post(lab, A)
    monkeypatch.setattr("pramanyx.db.connection.result_replay_allowed", lambda *args: False)
    assert_context(lab, A, None)
    assert not post(lab, A)["available"]
    assert lab.calls == [A]


def test_recheck_before_returning_a_new_story(lab, monkeypatch):
    generate = briefing.generate_narrative

    def withdraw(*args, **kwargs):
        result = generate(*args, **kwargs)
        grants.revoke_grant("user:"+A, "workspace:"+lab.ws, "catalog_read")
        return result

    monkeypatch.setattr(briefing, "generate_narrative", withdraw)
    post(lab, A, status=404)
    assert not briefing._store().load()


def test_legacy_cache_live_and_retired_graph_nodes_are_never_read(lab):
    old = {"narrative": "Legacy text", "citations": []}
    briefing._store().put(lab.cid, old)
    path = graphs.graph_path(lab.org, lab.cid, "main")
    graph = ContextGraph.model_validate_json(path.read_text())
    add_briefs(graph, [{"id": lab.cid, "text": old["narrative"]}])
    graph.retired["brief:old"] = RetiredNode(node=graph.nodes["brief:"+lab.cid], retired_at="earlier")
    path.write_text(graph.model_dump_json())
    assert_context(lab, A, None)
    assert post(lab, A)["available"]
    with reader(lab, A):
        current = graphs.graphs_for_connection(lab.org, lab.cid)[0]
        assert "Legacy text" not in current.model_dump_json()
        graphs.save_graph(current)
        assert "Read 1" not in path.read_text()
        assert not briefing.peek_briefing(next(k for k in briefing._store().load() if "#standing:" in k))
    assert briefing._store().get(lab.cid) == old


def test_policy_outage_does_not_reuse_or_save(lab, monkeypatch):
    post(lab, A)
    monkeypatch.setattr("pramanyx.db.connection.result_cache_tenancy", lambda: "rp-blocked:unknown")
    with reader(lab, A):
        assert not briefing.peek_briefing(lab.cid)
        with pytest.raises(HTTPException):
            briefing.get_briefing(lab.cid, {}, [])
    assert lab.calls == [A]


def test_equal_policy_and_identical_inputs_still_private(lab, monkeypatch):
    token = lab.items[0]["policy_scope"]
    monkeypatch.setattr("pramanyx.db.connection.result_cache_tenancy", lambda: token)
    with reader(lab, A):
        from pramanyx.routers.exploration import standing_inputs
        data, _ = standing_inputs(lab.cid, lab.cid)
        assert briefing.get_briefing(lab.cid, data, [])["narrative"] == "Read 1 [1]"
    assert_context(lab, B, None)
    with reader(lab, B):
        assert briefing.get_briefing(lab.cid, data, [], persist=False)["narrative"] == "Read 2 [1]"
        assert not briefing.peek_briefing(lab.cid)
        assert briefing.get_briefing(lab.cid, data, [])["narrative"] == "Read 3 [1]"
    assert_context(lab, A, "Read 1 [1]")
    assert_context(lab, B, "Read 3 [1]")


def test_revocation_during_cache_hit(lab, monkeypatch):
    post(lab, A)

    def withdraw(*args):
        grants.revoke_grant("user:"+A, "workspace:"+lab.ws, "catalog_read")
        return False, None

    monkeypatch.setattr(briefing, "_brief_rebuild_decision", withdraw)
    post(lab, A, status=404)
    assert lab.calls == [A]


def test_private_graph_is_lexical_only(lab, monkeypatch):
    from pramanyx.ontology import context_graph_search as search
    from pramanyx.semantic import vector_store

    post(lab, A)
    with reader(lab, A):
        graph = graphs.committed_graph(lab.org, lab.cid, "main")
        assert search.lexical_search(graph, "Orders", 1)[0][0].id == "brief:"+lab.cid
        assert search.index_graph(graph) == 0
        monkeypatch.setattr(vector_store, "collection_count", lambda *a: 1)
        monkeypatch.setattr(vector_store, "search", lambda *a, **kw: [
            {"payload": {"node_id": "brief:"+lab.cid}, "score": 1.0}])
        assert not search._vector_search(graph, "", 1, vector=[1.0])


def test_dossier_text_is_projected_only_for_the_current_reader(lab, monkeypatch):
    import asyncio
    from pramanyx.routers.exploration import get_finding_receipt
    from pramanyx.routers.investigations import _build_origin_finding
    from pramanyx.routers.ledger import export_lines

    item = lab.items[0]
    monkeypatch.setattr("pramanyx.db.connection.result_cache_tenancy", lambda: item["policy_scope"])
    key = receipt_key(lab.cid, A)
    payload = {**item, "dossier": {**item, "narrative": "Unscoped old words"}}
    led = Ledger.default()
    led.artifact_write("finding", key, payload, conn_id=lab.cid)
    post(lab, A)
    for who, expected in [(A, "Read 1"), (B, "")]:
        with reader(lab, who):
            rec = get_finding_receipt(lab.cid, A)
            assert rec["artifact"]["payload"]["dossier"].get("narrative", "") == expected
            origin = asyncio.run(_build_origin_finding(lab.cid, A, "", None))
            assert origin["narrative"] == expected
            lines = "".join(export_lines(["finding"], lab.cid, 1))
            assert "Unscoped old words" not in lines and "Read 1" not in lines
    assert led.artifact_latest(key)["payload"] == payload


def test_narrowing_canvas_stops_replay_and_regeneration(lab):
    def select(table):
        canvases.update_canvas(lab.canvas.id, scopes=[CanvasScope(connection_id=lab.cid, tables=[table])])

    select("orders")
    assert post(lab, A, canvas=True)["available"]
    select("other")
    with reader(lab, A):
        assert not briefing.peek_briefing("canvas:" + lab.canvas.id)
    assert not post(lab, A, canvas=True)["available"]
    assert lab.calls == [A]


def test_canvas_limits_metric_moves_during_measurement_synthesis_and_replay(lab, monkeypatch):
    from pramanyx.db.doors import held
    from pramanyx.knowledge import standing

    canvases.update_canvas(lab.canvas.id, scopes=[CanvasScope(connection_id=lab.cid, tables=["orders"])])
    allowed = "SELECT SUM(id) FROM orders"
    outside = "SELECT SUM(pay) FROM payroll"
    observed = []
    generate = briefing.generate_narrative

    def measure():
        observed.append(held())
        # A materialized result can come back without executing SQL at the door.
        return [dict(lab.items[0], id="inside", sql=allowed),
                dict(lab.items[0], id="outside", sql=outside)]

    def capture(data, *args, **kwargs):
        observed.append([item["sql"] for item in data["Key Metrics"]])
        return generate(data, *args, **kwargs)

    monkeypatch.setattr("pramanyx.routers.exploration._metric_moves_provider", lambda *a: measure)
    monkeypatch.setattr(briefing, "generate_narrative", capture)
    scope = "canvas:" + lab.canvas.id
    with reader(lab, A):
        from pramanyx.routers.exploration import generate_canvas_briefing
        assert generate_canvas_briefing(lab.canvas.id)["available"]
        assert observed[1] == [allowed]
        assert observed[0] and observed[0].tables == ("orders",)
        assert briefing.peek_briefing(scope)
        key = standing.cache_key(scope, standing._reader())
        entry = briefing._store().get(key)
        assert entry["_standing"]["queries"] == [allowed]
        entry["_standing"]["queries"].append(outside)
        briefing.keep_entry(key, entry)
        assert briefing.peek_briefing(scope) is None


def test_period_attribution_requires_persistence_and_approval(lab, monkeypatch):
    from pramanyx.briefing import approval

    ledger = Ledger.default()
    key = receipt_key(lab.cid, A)
    item = lab.items[0]
    ledger.artifact_write("finding", key, {**item, "dossier": item}, conn_id=lab.cid)
    period = dict(period="day", label="Day", covers="today", compared_with="yesterday")

    def build(persist):
        return briefing.get_briefing(lab.cid, {"Test": [item]}, [], period=period, persist=persist)

    def revoke():
        raise approval.Held("revoked")

    with reader(lab, A):
        assert build(False)["narrative"]
        assert len(ledger.artifact_versions(key)) == 1
        with monkeypatch.context() as patch:
            patch.setattr(approval, "recheck", revoke)
            with pytest.raises(approval.Held, match="revoked"):
                build(True)
        assert len(ledger.artifact_versions(key)) == 1
        assert build(True)["narrative"]
        assert len(ledger.artifact_versions(key)) == 2
        assert ledger.artifact_latest(key)["payload"]["dossier"]["narrative_source"] == "period"


@pytest.mark.parametrize("canvas", [False, True])
def test_unscoped_promise_details_never_reach_private_brief_or_cache(lab, monkeypatch, canvas):
    from pramanyx.knowledge import standing

    def chains(*args):
        return [dict(id="promise-chain", finding="Ticket PRIVATE-42 closed", sql="", promise_chain=True)]

    monkeypatch.setattr("pramanyx.knowledge.promise_chains.promise_chain_findings", chains)
    assert "PRIVATE-42" not in str(post(lab, A, canvas=canvas))
    assert "PRIVATE-42" not in str(briefing._store().load())
    with reader(lab, A):
        scope = "canvas:" + lab.canvas.id if canvas else lab.cid
        key = standing.cache_key(scope, standing._reader())
        old = briefing._store().get(key)
        old["_standing"].pop("local_chains")
        old["held_back"] = chains()
        briefing.keep_entry(key, old)
        assert briefing.peek_briefing(scope) is None
    assert "PRIVATE-42" not in str(post(lab, A, canvas=canvas))


def test_local_operator_still_sees_held_promise_details(lab, monkeypatch):
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "0")
    chain = dict(id="promise-chain", finding="Ticket LOCAL-42 closed", sql="", promise_chain=True)
    result = briefing.get_briefing(lab.cid, {}, [], promise_chains=lambda: [chain], persist=False)
    assert result["held_back"][0]["finding"] == chain["finding"]
