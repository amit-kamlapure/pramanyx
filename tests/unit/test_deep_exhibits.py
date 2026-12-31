"""Offline boundaries for Deep evidence and the report written from it."""
from types import SimpleNamespace

import pytest

from pramanyx.agent import analyst, deep_exhibits, investigate
from pramanyx.agent.report_narrative import reader_contract


def _turn():
    return analyst.AnalystTurn(connection_id="test", conn=SimpleNamespace(dialect="duckdb"),
                               state={"question": "Compare sites", "investigation_phases": []})


def test_text_sql_is_retryable_before_the_read_and_numeric_retry_is_citable(monkeypatch):
    turn = _turn()
    reads = []

    def read(cid, args, **kwargs):
        reads.append(args["sql"])
        return {"columns": ["site", "before", "after"], "rows": [["A", 9, 3], ["B", 3, 5]]}

    monkeypatch.setattr("pramanyx.agent.converse_tools.run_sql", read)
    run = next(t.run for t in analyst.analyst_tools(turn) if t.name == "run_sql")
    for expression in ("REPEAT('█', round(amount))", "repeat('#', n) || printf('%d', n)",
                       "REPLICATE('=', n)", "rpad('', cast(n as int), '▌')", "repeat(chr(9608), n)",
                       "sparkline(amount)", "repeat /* draw */ ('▓', n)"):
        error = run({"sql": f"select site, {expression} as display from events"})
        assert error["retryable"] and error["next_tool"] == "run_sql"
        assert "numeric" in error["instruction"] and "Viz" in error["instruction"]
    assert not reads and not turn.evidence_rows and not turn.emitted_phases
    sql = "SELECT site, before, after FROM events"
    assert run({"sql": sql})["result_id"] == "adhoc_1_1"
    assert reads == [sql]
    assert turn.state["investigation_phases"][0]["findings"][0]["rows"][0] == ["A", 9, 3]


@pytest.mark.parametrize("sql", ["SELECT lpad(code, 8, '0') FROM places",
                                 "SELECT repeat(' ', depth), n FROM tree",
                                 "SELECT repeat(label, 2) FROM labels -- repeat('█', n)",
                                 "SELECT n AS repeat_rate FROM t /* REPEAT('#', n) */"])
def test_normal_sql_keeps_its_meaning(sql):
    assert not deep_exhibits.text_chart_sql(sql)


def test_phase_sql_and_unexpected_text_rows_cannot_become_evidence():
    denied = investigate._execute_safe(None, "comparison", "SELECT repeat('█', volume) FROM t")
    assert "numeric" in denied.error and not denied.rows
    turn = _turn()
    error = analyst._record_evidence(turn, {}, {"columns": ["site", "share"], "rows": [["A", "███ 40%"]]})
    assert error["kind"] == "text_chart" and not turn.evidence_rows and not turn.emitted_phases


def test_citations_are_structural_and_the_saved_report_keeps_source_cells():
    turn = _turn()
    finding = {"finding_id": "adhoc_3_1", "columns": ["site", "n"], "rows": [["adhoc_3_1", 15]]}
    turn.state["investigation_phases"] = [{"phase_id": "adhoc_3", "findings": [finding]}]
    draft = {"headline": "North leads (adhoc_3_1)", "answer": "North leads with 15 [adhoc_3_1].",
             "exhibits": [{"result": "adhoc_3_1", "claim": "North leads with 15 (adhoc_3_1)."}]}
    out = analyst.conclude(turn, draft)
    assert out["headline"] == "North leads" and out["answer"] == "North leads with 15."
    assert out["exhibits"] == [{"finding_id": "adhoc_3_1", "claim": "North leads with 15."}]
    report = {"phases": turn.state["investigation_phases"],
              "executive_summary": "The comparison (adhoc_3_1) shows a lead [decomp_0_2].",
              "closing_summary": "North █████ 15", "data_gaps": ["No earlier values (baseline_1)."]}
    deep_exhibits.clean_report(report)
    assert report["executive_summary"] == "The comparison shows a lead."
    assert report["closing_summary"] == "North 15"
    assert report["data_gaps"] == ["No earlier values."]
    assert finding["rows"] == [["adhoc_3_1", 15]] and finding["finding_id"] == "adhoc_3_1"


def test_generation_contract_covers_every_shape_and_final_narration():
    for shape in ("describe", "diagnose", "check", "survey"):
        prompt = analyst.analyst_system_prompt("test", {}, 6, shape=shape)
        assert "numeric column for each series" in prompt and "Cite each comparison once" in prompt
    for cited in (True, False):
        contract = reader_contract("Compare sites", cited=cited)
        assert "finding IDs" in contract and "text charts" in contract and "Viz" in contract
