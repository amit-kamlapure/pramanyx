"""Drive the product routes and agent tool against a registered DuckDB warehouse."""
import asyncio
import json

import duckdb
import httpx
import pytest

from pramanyx.semantic.metrics import MetricDefinition, save_metric


@pytest.fixture
def warehouse(tmp_path, monkeypatch):
    monkeypatch.setenv("PRAMANYX_LLM_MAX_RETRIES", "0")
    from pramanyx.canvas.models import CanvasScope
    from pramanyx.canvas.store import create_canvas
    from pramanyx.db.registry import add_connection
    path = tmp_path / "metrics.json"
    path.write_text("[]")
    monkeypatch.setenv("PRAMANYX_METRICS_PATH", str(path))
    db_path = tmp_path / "sales.duckdb"
    with duckdb.connect(str(db_path)) as db:
        for scope in ("finance", "staging"):
            db.execute(f"CREATE SCHEMA {scope}")
            db.execute(f"CREATE TABLE {scope}.orders AS SELECT * FROM (VALUES "
                       "(100, 80, true), (20, 10, true), (900, 900, false)) t(gross, net, paid)")
    conn = add_connection("Plan test", "duckdb", str(db_path))
    boards = {}
    for scope, col in [("finance", "net"), ("staging", "gross")]:
        boards[scope] = create_canvas(scope, [CanvasScope(connection_id=conn, schema_name=scope)]).id
        save_metric(MetricDefinition(name="revenue", label="Revenue", connection=conn, schema_name=scope,
                                     status="approved", version=3, tables=[f"{scope}.orders"], unit="USD",
                                     sql=f"SELECT SUM({col}) AS revenue FROM {scope}.orders WHERE paid"))
    return conn, boards


@pytest.mark.parametrize("scope,expected", [("finance", 90), ("staging", 120)])
def test_four_surfaces(warehouse, scope, expected):
    from pramanyx.agent.metric_tools import metric_tools
    from pramanyx.api import app
    from pramanyx.mcp.client import PramanyxClient
    conn, boards = warehouse
    client = PramanyxClient(base_url="http://testserver", transport=httpx.ASGITransport(app=app))
    ask = asyncio.run(client.ask("What is Revenue?", conn, schema=scope))
    canvas = asyncio.run(client.ask("What is Revenue?", conn, canvas=boards[scope]))
    coworker = asyncio.run(client.get_metric(connection=conn, schema=scope, name="revenue"))
    from pramanyx.org.context import reset_actor, set_actor
    from pramanyx.security.authz import local_operator
    token = set_actor(local_operator())
    try:
        agent = metric_tools(conn, schema_scope=scope)[0].run({"metric": "revenue"})
    finally:
        reset_actor(token)
    for surface, result in zip(("Ask", "Canvas", "Coworker", "Agent"), (ask, canvas, coworker, agent)):
        plan = result.get("semantic_plan") or {}
        print(scope, surface, result.get("rows") or result.get("value"), plan.get("why"), result.get("sql"), result.get("error"))
    assert [float(r["rows"][0][0]) for r in (ask, canvas, agent)] == [expected] * 3
    assert coworker["value"] == expected
    plan = ask["semantic_plan"]
    assert plan["schema"] == scope and plan["version"] == 3 and plan["unit"] == "USD"
    assert plan["sql"] == ask["sql"] and "paid" in plan["sql"]
    assert "paid" in plan["why"].lower() and ("net" if scope == "finance" else "gross") in plan["why"].lower()
    assert all(r["semantic_plan"] == plan for r in (canvas, coworker, agent))
    for answer in (ask, canvas):
        assert answer["receipt"]["artifact"]["payload"]["semantic_plan"] == plan


def test_grouped_ontology_plan(warehouse, tmp_path):
    from pramanyx.agent.metric_tools import metric_tools
    from pramanyx.api import app
    from pramanyx.canvas.models import CanvasScope
    from pramanyx.canvas.store import create_canvas
    from pramanyx.db.registry import add_connection
    from pramanyx.mcp.client import PramanyxClient
    from pramanyx.ontology.models import OntologyGraph
    from pramanyx.ontology.store import save_ontology
    from pramanyx.org.context import reset_actor, set_actor
    from pramanyx.security.authz import local_operator
    from tests.unit.test_object_bindings import GRAPH
    path = tmp_path / "orders.duckdb"
    with duckdb.connect(str(path)) as db:
        db.execute("CREATE SCHEMA ecommerce; CREATE TABLE ecommerce.orders AS SELECT * FROM (VALUES "
                   "(1, 90, 'paid'), (2, 30, 'paid'), (3, 20, 'pending'), (4, 999, 'cancelled')) "
                   "t(order_id, total_amount, status)")
    conn = add_connection("Orders", "duckdb", str(path))
    graph = OntologyGraph.model_validate(json.loads(GRAPH.read_text()))
    graph.connection_id, graph.schema_name = conn, "ecommerce"
    save_ontology(conn, "ecommerce", graph.schema_fingerprint, graph)
    canvas = create_canvas("Orders", [CanvasScope(connection_id=conn, schema_name="ecommerce")])
    save_metric(MetricDefinition(name="order_revenue", label="Order revenue", connection=conn,
                                 schema_name="ecommerce", status="approved", version=4, source="orders",
                                 measure="SUM(total_amount)", filters=["status <> 'cancelled'"],
                                 sql="SELECT SUM(total_amount) FROM ecommerce.orders WHERE status <> 'cancelled'"))
    client = PramanyxClient(base_url="http://testserver", transport=httpx.ASGITransport(app=app))
    q = "What is order revenue by status?"
    ask = asyncio.run(client.ask(q, conn, schema="ecommerce"))
    board = asyncio.run(client.ask(q, conn, canvas=canvas.id))
    coworker = asyncio.run(client.get_metric(connection=conn, schema="ecommerce", name="order_revenue", by=["status"]))
    token = set_actor(local_operator())
    try:
        agent = metric_tools(conn, schema_scope="ecommerce")[0].run({"metric": "order_revenue", "by": ["status"]})
    finally:
        reset_actor(token)
    for r in (ask, board, coworker, agent):
        print(r.get("rows"), r.get("semantic_plan", {}).get("why"), r.get("sql"), r.get("grouped_error"), r.get("error"))
    for r in (ask, board, coworker, agent):
        assert {key: float(value) for key, value in r["rows"]} == {"paid": 120, "pending": 20}
        assert r["semantic_plan"] == ask["semantic_plan"]
    assert ask["semantic_plan"]["ontology"] == graph.schema_fingerprint
    from pramanyx.semantic.answer_comparison import compare
    token = set_actor(local_operator())
    try:
        for result in (ask, board, coworker):
            diff = compare(result["receipt_id"], agent["receipt_id"])
            assert diff["same_plan"] and not diff["rows"] and "agree" in diff["note"]
            assert diff["left"]["count"] == diff["right"]["count"] == 2
    finally:
        reset_actor(token)


def test_explain_difference(warehouse, tmp_path):
    # Keep the warehouse read-only while a producer publishes a new partition.
    source = tmp_path / "orders.parquet"
    with duckdb.connect(str(tmp_path / "sales.duckdb")) as db:
        db.execute("COPY finance.orders TO ? (FORMAT PARQUET)", [str(source)])
        db.execute("DROP TABLE finance.orders")
        db.execute(f"CREATE VIEW finance.orders AS SELECT * FROM read_parquet('{source}')")
    asyncio.run(_compare_surfaces(warehouse, source))


async def _compare_surfaces(warehouse, source):
    from itertools import permutations

    from pramanyx.agent.metric_tools import metric_tools
    from pramanyx.api import app
    from pramanyx.mcp.client import PramanyxClient
    from pramanyx.org.context import reset_actor, set_actor
    from pramanyx.security.authz import local_operator

    conn, boards = warehouse
    transport = httpx.ASGITransport(app=app)
    client = PramanyxClient(base_url="http://testserver", transport=transport)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as api:
        async def ask(**kwargs):
            res = await api.post("/ask", json=dict(question="What is Revenue?", connection_id=conn,
                                                  depth="quick", allow_clarify=False, **kwargs))
            res.raise_for_status()
            frames = [json.loads(s[5:]) for s in res.text.splitlines() if s.startswith("data:") and "receipt_id" in s]
            return next(f["receipt_id"] for f in frames if f.get("type") == "receipt_id")

        ids = {"Ask": await ask(schema="finance"), "Data Canvas": await ask(canvas_id=boards["staging"])}
        result = await client.get_metric(connection=conn, schema="staging", name="revenue")
        ids["Coworker"] = result["receipt_id"]
        token = set_actor(local_operator())
        try:
            ids["Agent"] = metric_tools(conn, schema_scope="finance")[0].run({"metric": "revenue"})["receipt_id"]
        finally:
            reset_actor(token)
        root = "/answer-comparisons"
        listing = (await api.get(root, params={"q": conn})).raise_for_status().json()["items"]
        assert {r["surface"]: r["id"] for r in listing} == ids
        values = {"Ask": 90, "Agent": 90, "Data Canvas": 120, "Coworker": 120}
        for a, b in permutations(ids, 2):
            diff = (await api.get(root + "/difference", params=dict(left=ids[a], right=ids[b]))).raise_for_status().json()
            delta = values[b] - values[a]
            print(a, b, diff["rows"], [c["field"] for c in diff["changes"]])
            assert float(diff["rows"][0]["delta"]) == delta
            assert diff["left"]["source_version"], diff["left"]["snapshot_reason"]
            assert diff["right"]["source_version"], diff["right"]["snapshot_reason"]
            assert diff["attribution"], diff["note"]
            assert diff["attribution"]["effects"] == {"definition": str(delta), "filters": "0", "data": "0"}
            assert diff["same_plan"] == (delta == 0)
            if delta:
                assert {"Dataset", "Formula", "SQL"} <= {c["field"] for c in diff["changes"]}
                assert all(term in diff["explanation"].lower() for term in ("net", "gross", "finance", "staging"))
        with duckdb.connect() as producer:
            producer.execute("CREATE TABLE orders AS SELECT * FROM read_parquet(?)", [str(source)])
            producer.execute("UPDATE orders SET net = net + 5, gross = gross + 20 WHERE paid")
            producer.execute("COPY orders TO ? (FORMAT PARQUET)", [str(source)])
        again = await ask(schema="finance")
        change = (await api.get(root + "/difference", params=dict(left=ids["Ask"], right=again))).raise_for_status().json()
        assert change["same_plan"] and float(change["rows"][0]["delta"]) == 10
        assert change["attribution"]["effects"] == {"definition": "0", "filters": "0", "data": "10"}
        save_metric(MetricDefinition(name="revenue", label="Revenue", connection=conn, schema_name="finance",
                                     status="approved", version=4, tables=["finance.orders"], unit="USD",
                                     sql="SELECT SUM(gross) AS revenue FROM finance.orders"))
        revised = await ask(schema="finance")
        # Prove all eight queries can execute even after the live source disappears.
        source.rename(source.with_suffix(".offline"))
        for left, right in [(ids["Ask"], revised), (revised, ids["Ask"])]:
            result = (await api.get(root + "/difference", params=dict(left=left, right=right))).raise_for_status().json()
            print("Replay", result["attribution"], result["note"])
            sign = 1 if left == ids["Ask"] else -1
            effects = result["attribution"]["effects"]
            assert effects == {"definition": str(sign * 45), "filters": str(sign * 900), "data": str(sign * 25)}
            assert result["attribution"]["total"] == str(sign * 970)
            assert len(result["attribution"]["runs"]) == 8
        for right, code in [(ids["Ask"], 422), ("missing", 404)]:
            assert (await api.get(root + "/difference", params=dict(left=ids["Ask"], right=right))).status_code == code


@pytest.mark.parametrize("supervised", [False, True], ids=["inline", "supervised"])
def test_scheduled_answer_impact(warehouse, monkeypatch, supervised):
    from pramanyx.api import app
    from pramanyx.automations.models import Automation, Condition, Effect
    from pramanyx.automations.scheduler import _run_one
    from pramanyx.automations.store import last_run, upsert_automation
    from pramanyx.kernel import jobs
    from pramanyx.mcp.client import PramanyxClient
    from pramanyx.monitors.models import Monitor
    from pramanyx.monitors.runner import check_monitor, monitor_connection
    from pramanyx.monitors.store import get_monitor, upsert_monitor
    from pramanyx.org.context import reset_actor, set_actor
    from pramanyx.security.authz import local_operator

    conn, _ = warehouse
    transport = httpx.ASGITransport(app=app)
    client = PramanyxClient(base_url="http://testserver", transport=transport)
    clock = Condition(kind="schedule", config={"cron": "0 9 * * *"})

    def schedule(name, schema="", **kw):
        step = Effect(kind="metric_value", config={"metric": "revenue", "schema_name": schema})
        return upsert_automation(Automation(name=name, conn_id=conn, conditions=[clock], effects=[step], **kw))

    finance = schedule("Finance daily", "finance")
    staging = schedule("Staging daily", "staging")
    schedule("Hidden", "finance", workspace_id="another-workspace")
    legacy = schedule("Needs a dataset")
    alert = Monitor(conn_id=conn, name="Finance below 100", metric_name="revenue", schema_name="finance",
                    warning_threshold=100)
    upsert_monitor(alert)
    upsert_monitor(Monitor(conn_id=conn, name="Unrelated", metric_name="revenue", custom_sql="SELECT 1"))
    alert = get_monitor(alert.id)
    assert alert.schema_name == "finance"
    follower = Automation(conn_id=conn, name="Watch the floor", conditions=[
        Condition(kind="metric", config={"monitor_id": alert.id})], effects=[finance.effects[0]])
    upsert_automation(follower)

    async def run_schedules():
        # Own the loop and kernel instead of racing a previous TestClient's
        # shutdown. Drain real queued work before reading either run.
        with monkeypatch.context() as patch:
            patch.setattr(jobs, "_main_loop", asyncio.get_running_loop() if supervised else None)
            patch.setattr(jobs, "_closing_loop", None)
            patch.setattr(jobs, "_kernel", jobs.JobKernel())
            patch.delenv("VERCEL", raising=False)
            for automation in (legacy, finance):
                await asyncio.to_thread(_run_one, automation)
            if supervised:
                await jobs.drain_background_ticks()

    asyncio.run(run_schedules())

    def scheduled_effect(automation):
        run = last_run(automation.id)
        assert run and run.effects, f"No effect recorded for {automation.name}"
        return run.effects[0]

    rejected = scheduled_effect(legacy)
    assert rejected.status == "dispatch_error" and "dataset" in rejected.message
    read = scheduled_effect(finance)
    assert read.status == "executed" and read.data["value"] == 90 and read.data["plan_id"]
    token = set_actor(local_operator())
    try:
        db = monitor_connection(alert)
        try:
            assert check_monitor(alert, db, suppress=False).alert.current_value == 90
            assert "dataset" in check_monitor(alert.model_copy(update={"schema_name": ""}), db, suppress=False).failed
        finally:
            db.close()
    finally:
        reset_actor(token)

    async def preview():
        other = await client.get_metric(connection=conn, schema="finance", name="revenue")
        assert other["semantic_plan"]["id"] == read.data["plan_id"]
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as api:
            params = {"left": read.data["receipt_id"], "right": other["receipt_id"]}
            return (await api.get("/answer-comparisons/difference", params=params)).raise_for_status().json()

    result = asyncio.run(preview())
    assert result["left"]["surface"] == "Schedule" and result["attribution"]["total"] == "0"
    items = {item["id"]: item for item in result["impact"]["items"]}
    assert set(items) == {finance.id, alert.id, legacy.id, follower.id}, result["impact"]
    assert items[finance.id]["next_run"] and items[legacy.id]["links"] == ["Choose a dataset"]
    assert staging.id not in items


def test_configured_agent(warehouse):
    from pramanyx.custom_agents import create_agent
    from pramanyx.custom_agents.reach import fold_ask
    conn, _ = warehouse
    agent = create_agent("Finance", connection_id=conn, schema_scope="finance")
    result = asyncio.run(fold_ask(agent_id=agent.id, question="What is Revenue?", connection_id=conn, depth="quick"))
    print(result.get("error"), result.get("rows"), result.get("semantic_plan"))
    assert float(result["rows"][0][0]) == 90
    assert result["semantic_plan"]["schema"] == "finance"


def test_period_plan(warehouse, tmp_path):
    from datetime import timedelta

    from pramanyx.agent.metric_tools import query_metric
    from pramanyx.api import app
    from pramanyx.kernel.clock import period_named, person_clock
    from pramanyx.mcp.client import PramanyxClient
    from pramanyx.org.context import reset_actor, set_actor
    from pramanyx.security.authz import local_operator
    conn, boards = warehouse
    question = "What is Paid income over the last 7 days?"
    first, stop = period_named(question, person_clock())
    with duckdb.connect(str(tmp_path / "sales.duckdb")) as db:
        db.execute("CREATE TABLE finance.sales AS SELECT * FROM (VALUES "
                   f"(DATE '{first}', 25), (DATE '{stop - timedelta(days=1)}', 45), "
                   f"(DATE '{stop}', 500)) t(paid_at, amount)")
    save_metric(MetricDefinition(name="paid_income", label="Paid income", connection=conn,
                                 schema_name="finance", status="approved", time_kind="flow",
                                 time_column="sales.paid_at", tables=["finance.sales"],
                                 sql="SELECT SUM(amount) AS paid_income FROM finance.sales"))
    client = PramanyxClient(base_url="http://testserver", transport=httpx.ASGITransport(app=app))
    ask = asyncio.run(client.ask(question, conn, schema="finance"))
    board = asyncio.run(client.ask(question, conn, canvas=boards["finance"]))
    dates = dict(start=first.isoformat(), end=stop.isoformat())
    coworker = asyncio.run(client.get_metric(connection=conn, schema="finance", name="paid_income", **dates))
    token = set_actor(local_operator())
    try:
        agent = query_metric(conn, {"metric": "paid_income", **dates}, schema_scope="finance")
    finally:
        reset_actor(token)
    for r in (ask, board, coworker, agent):
        print(r.get("rows"), (r.get("semantic_plan") or {}).get("why"), r.get("grouped_error"), r.get("refused"))
    for r in (ask, board, coworker, agent):
        assert float(r["rows"][0][0]) == 70
        assert r["semantic_plan"] == ask["semantic_plan"]
    from pramanyx.semantic.answer_comparison import compare
    shorter = asyncio.run(client.get_metric(connection=conn, schema="finance", name="paid_income",
                                            start=(first + timedelta(days=1)).isoformat(), end=stop.isoformat()))
    token = set_actor(local_operator())
    try:
        for original in (ask, board, coworker, agent):
            diff = compare(original["receipt_id"], shorter["receipt_id"])
            assert diff["attribution"], diff["note"]
            assert diff["attribution"]["effects"] == {"definition": "0", "filters": "-25", "data": "0"}
    finally:
        reset_actor(token)


def test_coworker_rejects_revision_change():
    from pramanyx.mcp.client import PramanyxClient

    def change(request):
        if request.url.path == "/metrics":
            return httpx.Response(200, json=[dict(name="revenue", status="approved", definition_digest="old")])
        return httpx.Response(200, json={"value": 999, "semantic_plan": {"definition_digest": "new"}})

    client = PramanyxClient(base_url="http://testserver", transport=httpx.MockTransport(change))
    result = asyncio.run(client.get_metric(connection="sales", name="revenue"))
    assert "changed" in result["value_error"] and "value" not in result


def test_plan_rejects_sql_drift_and_tracks_revisions():
    from types import SimpleNamespace

    from pramanyx.semantic.execution_plan import bind
    m = MetricDefinition(name="orders", label="Orders", connection="c", sql="SELECT COUNT(*) FROM orders",
                         status="approved", version=1)
    plan = bind(m, "c", "finance")
    m.version = 2
    assert plan.explain()["version"] == 1
    assert bind(m, "c", "finance").explain()["id"] != plan.explain()["id"]
    assert plan.matches(SimpleNamespace(sql=plan.sql + " /* pramanyx asked_by=user */"))
    assert not plan.matches(SimpleNamespace(sql=plan.sql + " WHERE false"))
    assert not plan.matches(SimpleNamespace(sql=None))


def test_dependency_version_and_approval_are_part_of_the_plan():
    from pramanyx.ontology.models import OntologyGraph
    from pramanyx.semantic.execution_plan import compile_plan
    from pramanyx.semantic.metric_engine import NotCompiled
    from tests.unit.test_metric_views_m3 import AVERAGE, LINES, REVENUE
    from tests.unit.test_object_bindings import GRAPH
    graph = OntologyGraph.model_validate(json.loads(GRAPH.read_text()))
    metrics = {m.name: m.model_copy(update={"status": "approved", "version": 1}) for m in (AVERAGE, LINES, REVENUE)}

    def build():
        return compile_plan(metrics[AVERAGE.name], "m3-t", "ecommerce", graph, "duckdb",
                            overlay=None, resolve=metrics.get).semantic_plan.explain()

    first = build()
    assert {m["metric"] for m in first["dependencies"]} == {LINES.name, REVENUE.name}
    metrics[LINES.name].version += 1
    assert build()["id"] != first["id"]
    metrics[LINES.name].status = "draft"
    with pytest.raises(NotCompiled, match="unapproved"):
        build()
