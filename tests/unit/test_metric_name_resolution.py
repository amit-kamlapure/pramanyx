"""One governed meaning across a chat, a canvas, a Slack request and MCP."""

import asyncio
import json

import httpx
import pytest

from pramanyx.ontology.vocabulary import add_synonym
from pramanyx.semantic.metrics import MetricDefinition, metrics_named_in, save_metric
from tests.unit.test_semantic_execution_plan import warehouse  # noqa: F401


@pytest.fixture
def conflict(warehouse):  # noqa: F811
    conn, boards = warehouse
    save_metric(
        MetricDefinition(
            name="alternate_sales",
            label="Alternate Sales",
            connection=conn,
            schema_name="finance",
            status="approved",
            version=4,
            tables=["finance.orders"],
            unit="USD",
            sql="SELECT SUM(gross) AS alternate_sales FROM finance.orders WHERE paid",
        )
    )
    for name, word in [
        ("alternate_sales", "Revenue"),
        ("alternate_sales", "receipts"),
        ("revenue", "receipts"),
        ("alternate_sales", "billings"),
    ]:
        add_synonym(
            conn, "metric", name, word, source="mined", note="Private example 195763"
        )
    return conn, boards


def test_matching_is_local_to_the_words_not_the_entire_question(conflict):
    conn, _ = conflict

    def named(text):
        return [m.name for m in metrics_named_in(text, conn, "finance")]

    assert named("Revenue by country") == ["revenue"]
    assert set(named("Compare Revenue and billings")) == {"revenue", "alternate_sales"}
    assert named("billings") == ["alternate_sales"]
    assert not metrics_named_in("billings", conn, "staging")


async def surfaces(conflict, term):
    from pramanyx.api import app
    from pramanyx.custom_agents import create_agent
    from pramanyx.mcp.client import PramanyxClient

    conn, boards = conflict
    q = f"What is {term}?"
    agent = create_agent("Finance", connection_id=conn, schema_scope="finance")
    transport = httpx.ASGITransport(app=app)
    client = PramanyxClient(base_url="http://testserver", transport=transport)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as http:

        async def ask(**fields):
            response = await http.post(
                "/ask",
                json={
                    "question": q,
                    "connection_id": conn,
                    "depth": "auto",
                    "agent_id": agent.id,
                    **fields,
                },
            )
            response.raise_for_status()
            frames = [
                json.loads(line[5:])
                for line in response.text.splitlines()
                if line.startswith("data:")
            ]
            result = {
                k: frame[k]
                for frame in frames
                for k in ("semantic_plan", "rows", "headline")
                if k in frame
            }
            for frame in frames:
                if frame.get("type") == "clarify":
                    result["clarification"] = frame
            return result

        slack = await ask(session_id="slack-test", principal_ref="slack:U000123")
        coworker = await ask(surface="coworker", allow_clarify=True)
    return (
        coworker,
        await client.ask(q, conn, canvas=boards["finance"], allow_clarify=True),
        slack,
        await client.ask(q, conn, schema="finance", allow_clarify=True),
    )


def test_conflict_record_is_bound_and_redacted(conflict):
    results = asyncio.run(surfaces(conflict, "Revenue"))
    for result in results:
        assert float(result["rows"][0][0]) == 90
        plan = result["semantic_plan"]
        assert plan == results[0]["semantic_plan"]
        assert plan["resolution"] == {
            "metric": "revenue",
            "version": 3,
            "schema": "finance",
            "connection": conflict[0],
            "reason": "approved_name_over_synonym",
        }
        assert "195763" not in str(result) and "alternate_sales" not in str(plan)
    assert results[1]["receipt"]["artifact"]["payload"]["semantic_plan"] == plan


def test_equal_claims_ask_without_suggesting_private_candidates(conflict):
    results = asyncio.run(surfaces(conflict, "receipts"))
    for result in results:
        assert not result.get("rows") and not result.get("semantic_plan")
        text = (result.get("clarification") or {}).get("question") or result.get(
            "headline"
        )
        assert text == "Which approved metric do you mean? Use its full name."
        assert "195763" not in str(result) and "alternate_sales" not in str(result)


def test_clarifying_is_local_and_never_drops_the_other_terms(conflict):
    from pramanyx.semantic.metrics import resolve_metric_names

    conn, _ = conflict
    question = "Show receipts by country in April, excluding returns."
    names = resolve_metric_names(question, conn, "finance")
    assert (
        names.clarify(question, "Alternate Sales")
        == "Show alternate_sales by country in April, excluding returns."
    )
    assert names.clarify(question, "a third measure") is None
    assert (
        resolve_metric_names(question, conn, "staging").clarify(question, "Revenue")
        is None
    )
    assert resolve_metric_names(question, conn, "finance").ambiguous


def test_clarified_question_runs_the_claimed_measure_and_only_for_this_turn(conflict):
    from pramanyx.api import app

    async def send(detail):
        question = "What is receipts?"
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            return await client.post(
                "/ask",
                json={
                    "question": f"{question} — {detail}",
                    "connection_id": conflict[0],
                    "schema": "finance",
                    "surface": "coworker",
                    "skip_clarify": True,
                    "clarify_source": "metric_name",
                    "clarify_reading": detail,
                    "clarify_subject": question,
                },
            )

    assert asyncio.run(send("other")).status_code == 409
    for detail, expected in [("Alternate Sales", 120), ("Revenue", 90)]:
        response = asyncio.run(send(detail))
        response.raise_for_status()
        frames = [
            json.loads(line[5:])
            for line in response.text.splitlines()
            if line.startswith("data:")
        ]
        assert [
            float(frame["rows"][0][0])
            for frame in frames
            if frame.get("type") == "rows"
        ] == [expected]


def test_correction_preserves_resolution_and_snapshot_attribution(conflict):
    asyncio.run(_check_correction(conflict))


async def _check_correction(conflict):
    import duckdb

    from pramanyx.api import app
    from pramanyx.db import pool, registry
    from pramanyx.mcp.client import PramanyxClient

    conn, boards = conflict
    transport = httpx.ASGITransport(app=app)
    client = PramanyxClient(base_url="http://testserver", transport=transport)
    before = await client.ask("What is Revenue?", conn, schema="finance")
    pool.evict_conn(conn)
    with duckdb.connect(registry.get_dsn(conn)[1]) as db:
        db.execute("UPDATE finance.orders SET net=25 WHERE net=10 AND paid")
    after = await client.ask("What is Revenue?", conn, canvas=boards["finance"])
    assert [int(item["rows"][0][0]) for item in (before, after)] == [90, 105]
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as api:
        diff = (
            (
                await api.get(
                    "/answer-comparisons/difference",
                    params={"left": before["receipt_id"], "right": after["receipt_id"]},
                )
            )
            .raise_for_status()
            .json()
        )
    assert diff["same_plan"]
    assert diff["left"]["source_version"], diff["left"]["snapshot_reason"]
    assert diff["right"]["source_version"] != diff["left"]["source_version"]
    assert diff["attribution"]["effects"] == {
        "definition": "0",
        "filters": "0",
        "data": "15",
    }
