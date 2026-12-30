"""Quick must finish the requested comparison within its normal tool budget."""
from contextlib import closing

import duckdb
import pytest

from pramanyx.agent import converse_tools as ct
from pramanyx.agent.ask_router import decide_ask_route
from pramanyx.agent.question_shape import CHECK_RULE, question_shape
from pramanyx.db.connection import DuckDBConnection
from pramanyx.llm.faux import FauxToolCall, set_responses
from pramanyx.llm.provider import LLMProvider

QUESTION = "Compare output by site and reconcile to the total."
CHECK = "SELECT count(*) AS n, count(distinct id) AS keys_seen FROM batches"
FINAL = "SELECT site, sum(units) AS output FROM batches GROUP BY site ORDER BY site"


@pytest.mark.parametrize("mode", ["quick", "auto"])
@pytest.mark.parametrize("lookup", [True, False])
def test_comparison_runs_after_key_check(mode, lookup, monkeypatch, tmp_path):
    route = decide_ask_route(QUESTION, depth_override=mode, classifier=lambda q: pytest.fail(q))
    assert (route.depth, route.shape) == ("quick", "describe")
    assert CHECK_RULE not in ct.converse_system_prompt("", question=QUESTION, shape=route.shape)
    path = str(tmp_path / "batches.duckdb")
    with duckdb.connect(path) as db:
        db.execute("CREATE TABLE batches AS SELECT * FROM (VALUES (1,'A',10),(2,'A',3),(3,'B',8)) t(id,site,units)")
    with closing(DuckDBConnection(path, connection_id="fixture")) as db:
        monkeypatch.setattr(ct, "_connection", lambda *a, **k: db)
        monkeypatch.setattr(ct, "converse_system_prompt", lambda *a, **k: "")
        monkeypatch.setattr("pramanyx.routers.investigations.write_answer_receipt", lambda **k: {})
        frames = []

        def initial(cid, args, **kwargs):
            if not lookup:
                return {"outcome": "abstained"}
            out = ct.run_sql(cid, {"sql": CHECK}, emit=kwargs["emit"])
            return dict(out, sql=CHECK, outcome="answered", headline="The keys are unique.")

        monkeypatch.setattr(ct, "answer_question", initial)
        calls = [] if lookup else [FauxToolCall(name="run_sql", payload={"sql": CHECK})]
        set_responses([*calls, "The keys are unique.", FauxToolCall(name="run_sql", payload={"sql": FINAL}),
                       "A led with 13 units versus 8 for B."])
        result = ct.converse("fixture", QUESTION, shape=route.shape, max_steps=len(calls) + 3,
                             provider=LLMProvider(backend="faux", role="coder"),
                             tool_emit=lambda k, p: frames.append((k, p)))
        assert [p["rows"] for k, p in frames if k == "rows"] == [[["3", "3"]], [["A", "13"], ["B", "8"]]]
        assert result.answer.startswith("A led") and result.stop_reason == "answered"
        assert [s.tool for s in result.steps][-2:] == ["(answer held)", "run_sql"]


def test_checks_and_grouped_counts_remain_valid():
    assert question_shape("Do the two reports reconcile to each other?") == "check"
    assert question_shape("Verify unique IDs, then show output by site.") == "describe"
    assert question_shape("Show duplicate keys by site") == "check"
    assert not ct._count_probe("SELECT site, count(distinct id) FROM batches GROUP BY site")
    assert not ct._count_probe("SELECT count(distinct id) / count(*) FROM batches")


def test_no_retry_without_room_to_query_and_answer(monkeypatch):
    monkeypatch.setattr(ct, "answer_question", lambda *a, **k: dict(
        outcome="answered", sql=CHECK, headline="The keys are unique."))
    monkeypatch.setattr(ct, "converse_system_prompt", lambda *a, **k: "")
    set_responses(["Yes, the keys are unique."])
    result = ct.converse("fixture", QUESTION, shape="describe", max_steps=2,
                         provider=LLMProvider(backend="faux", role="coder"))
    assert result.stop_reason == "incomplete" and not result.steps
    assert "did not complete" in result.answer


def test_quick_requires_numeric_chart_data_before_execution(monkeypatch):
    monkeypatch.setattr("pramanyx.ontology.actions.expand_for", lambda sql, conn: (sql, []))
    monkeypatch.setattr(ct, "_connection", lambda *a, **kw: pytest.fail("decorative query executed"))
    result = ct.run_sql("local", {"sql": "select site, repeat('█', units) from batches"})
    assert result["retryable"] and result["next_tool"] == "run_sql"
    assert "Viz" in result["error"]


def test_final_comparison_reuses_only_full_permitted_receipted_rows():
    looked = {"columns": ["site", "units"], "row_count": 2, "sql": "SELECT " + "x" * 8000}
    shown = {"columns": {"columns": looked["columns"]}, "receipt_id": {"receipt_id": "receipt"},
             "rows": {"rows": [["Alpha", 12], ["Beta", 14]]}}
    ctx = ct._comparison_context(looked, shown)
    assert "Alpha" in ct._lookup_preface(ctx) and "Beta" in ct._lookup_preface(ctx)
    assert "comparison_rows" not in looked
    for changed in ({"inspect_warning": {}}, {"receipt_id": {}}, {"rows": {"rows": [["Alpha", 12]]}},
                    {"columns": {"columns": looked["columns"], "doors": ["row-policy"]}}):
        assert ct._comparison_context(looked, {**shown, **changed}) is looked
    restricted = {**looked, "doors": ["object-policy:test"]}
    assert ct._comparison_context(restricted, shown) is restricted


def test_comparison_keeps_room_for_the_close(monkeypatch):
    from types import SimpleNamespace

    from pramanyx.kernel import metering
    run = SimpleNamespace(total_tokens=7499)
    monkeypatch.setattr(metering, "current", lambda: run)
    monkeypatch.setattr(metering, "current_budget", lambda: (10000, None))
    assert not ct._reserve_closing_turn()
    run.total_tokens += 1
    assert ct._reserve_closing_turn()


def test_parts_cannot_redraw_data_with_text():
    from pramanyx.agent.present_tool import validate_parts
    for part in [{"kind": "section", "title": "Chart", "body": "North ████"},
                 {"kind": "fact_set", "facts": [{"label": "Sales", "value": "▓▓▓"}]}]:
        clean, problems = validate_parts([part])
        assert not clean and "Viz" in str(problems)


def test_markdown_text_charts_do_not_reach_the_stored_answer():
    from pramanyx.agent.deep_exhibits import without_drawings
    bars = "Bars on the same scale, ░ and █\n```text\nNorth ░░░░ ███\nSouth ░░ █\n```"
    assert without_drawings("North leads.\n" + bars + "\n\nLimited window.").split() == [
        "North", "leads.", "Limited", "window."]
    assert without_drawings("```sql\nselect count(*) from t\n```") == "```sql\nselect count(*) from t\n```"
