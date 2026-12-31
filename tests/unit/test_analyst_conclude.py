"""P1 of the canvas-output study (the flag `analyst.conclude` until it was made unconditional, 2026-10-28,
ROADMAP §3.65): the analyst's answer carries its own
structure — a headline, the answer, the results it cites with their claims — and nothing in it
is cut or guessed by code. Measured on 88 stored answers (2026-10-14): 58% of the results drawn
carried no words, 46 bodies tabulated rows a result below drew again, and the first-sentence
headline ran past 16 words in 43 — 32 at p90."""
from __future__ import annotations

from types import SimpleNamespace

from pramanyx.agent.analyst import (
    AnalystTurn,
    _attach_conclusion,
    _phase_payload,
    _record_evidence,
    analyst_system_prompt,
    analyst_tools,
    conclude,
)


def _turn(findings: list[dict] | None = None) -> AnalystTurn:
    phases = [{"phase_id": "adhoc_1", "phase_name": "Revenue by category", "status": "complete",
               "summary": "", "findings": findings if findings is not None else [
                   {"finding_id": "adhoc_1_1", "title": "Revenue by category", "sql": "SELECT 1",
                    "columns": ["category", "revenue"], "rows": [["Jeans", 213177.98], ["Swim", 117253.8]],
                    "row_count": 2, "interpretation": "", "key_numbers": [], "chart_type": "auto", "error": None}]}]
    return AnalystTurn(connection_id="c1", conn=SimpleNamespace(dialect="duckdb"),
                       state={"question": "which category leads?", "investigation_phases": phases})


GOOD = {"headline": "Jeans lead six-month revenue at $213.2K; Swim trails at $117.3K",
        "answer": "Jeans lead at $213.2K; Swim trails at $117.3K.",
        "exhibits": [{"result": "adhoc_1_1", "claim": "Jeans lead Swim by $95.9K"}],
        "figures": [{"label": "Jeans", "value": "$213.2K", "note": "leads"}], "gaps": ""}


def test_a_good_conclusion_is_accepted_and_kept_on_the_turn():
    turn = _turn()
    out = conclude(turn, GOOD)
    assert out["concluded"] is True and out["answer"] == GOOD["answer"]
    assert turn.conclusion["exhibits"] == [{"finding_id": "adhoc_1_1", "claim": "Jeans lead Swim by $95.9K"}]
    assert turn.conclusion["figures"] == [{"label": "Jeans", "value": "$213.2K", "note": "leads"}]


def test_a_headline_over_one_line_is_refused_not_cut():
    turn = _turn()
    out = conclude(turn, {**GOOD, "headline": " ".join(["word"] * 17)})
    assert "concluded" not in out and "17 words" in out["refused"] and turn.conclusion is None


def test_an_answer_carrying_a_table_is_refused():
    turn = _turn()
    out = conclude(turn, {**GOOD, "answer": "Here:\n\n| category | revenue |\n|---|---|\n| Jeans | 213177 |\n"})
    assert "carries a table" in out["refused"] and turn.conclusion is None


def test_a_cited_result_this_turn_never_produced_is_refused_with_the_real_ids():
    turn = _turn()
    out = conclude(turn, {**GOOD, "exhibits": [{"result": "adhoc_9_1", "claim": "x"}]})
    assert "'adhoc_9_1'" in out["refused"] and "adhoc_1_1" in out["refused"]


def test_an_empty_citation_list_is_refused_while_results_exist():
    out = conclude(_turn(), {**GOOD, "exhibits": []})
    assert "exhibits is empty" in out["refused"]


def test_a_run_sql_result_carries_the_id_it_is_cited_by():
    turn = AnalystTurn(connection_id="c1", conn=SimpleNamespace(dialect="duckdb"),
                       state={"question": "q", "investigation_phases": []})
    result = _record_evidence(turn, {"sql": "SELECT category, SUM(x) AS revenue FROM t GROUP BY 1"},
                              {"rows": [["Jeans", 1.0]], "columns": ["category", "revenue"], "row_count": 1})
    assert result["result_id"] == "adhoc_1_1"
    assert turn.state["investigation_phases"][0]["findings"][0]["finding_id"] == "adhoc_1_1"


def test_a_phase_tool_names_its_results_ids_beside_the_evidence():
    payload = _phase_payload(_turn().state["investigation_phases"])
    assert payload["phases"][0]["results"] == [{"result_id": "adhoc_1_1", "title": "Revenue by category"}]


def test_the_tool_ends_the_roster():
    stub = SimpleNamespace(connection_id="c1")
    for shape in ("diagnose", "describe", "check"):
        tools = analyst_tools(stub, session_id="s", shape=shape)
        assert tools[-1].name == "conclude" and tools[-1].concludes is True, shape


def test_the_prompt_asks_for_conclude():
    for shape in ("diagnose", "describe", "check"):
        on = analyst_system_prompt("c1", {}, 10, shape=shape)
        assert "call `conclude`" in on and "result_id" in on, shape
        assert "The following table lists" not in on or shape == "diagnose"


def test_the_conclusion_lands_on_the_report_as_exhibits_in_the_cited_order():
    report = {"phases": [{"phase_id": "adhoc_1", "findings": [
        {"finding_id": "adhoc_1_1", "claim": None}, {"finding_id": "adhoc_2_1", "claim": None}]}]}
    _attach_conclusion(report, {"headline": "h", "answer": "a", "figures": [{"label": "L", "value": "1", "note": ""}],
                                "gaps": "No carrier data.",
                                "exhibits": [{"finding_id": "adhoc_2_1", "claim": "Second first"},
                                             {"finding_id": "adhoc_1_1", "claim": "Then the first"},
                                             {"finding_id": "pruned_0", "claim": "gone"}]})
    assert [e["finding_id"] for e in report["exhibits"]] == ["adhoc_2_1", "adhoc_1_1"]
    assert report["phases"][0]["findings"][1]["claim"] == "Second first"
    assert report["figures"] == [{"label": "L", "value": "1", "note": ""}] and report["gaps"] == "No carrier data."


def test_a_report_whose_turn_did_not_conclude_is_untouched():
    report = {"phases": []}
    _attach_conclusion(report, None)
    assert report == {"phases": []}


def test_a_describe_answer_takes_the_conclusions_own_headline():
    from pramanyx.agent.investigate import _conclusion_as_answer
    state = {"_analyst_conclusion": "The following table lists the categories:\n\n| a | b |\n|---|---|\n| 1 | 2 |",
             "_analyst_conclude": {"headline": "Jeans lead at $213.2K", "answer": "Jeans lead; Swim trails.",
                                   "gaps": "The data holds no cost.", "exhibits": [], "figures": []},
             "investigation_phases": []}
    synth = _conclusion_as_answer(state, {"question_shape": "describe"}, "Which category leads?")
    assert synth.headline == "Jeans lead at $213.2K"
    # what it could not settle is the answer's caveat, never a paragraph of it (2026-11-27)
    assert synth.executive_summary == "Jeans lead; Swim trails." and synth.data_gaps == ["The data holds no cost."]


# ── a claim states what the result shows; a figure is read from a result (2026-10-15) ──────────

def test_a_claim_that_is_a_title_is_refused():
    """Two of six concluded answers (cee3f6ed, e441d73d) captioned their exhibit with what was
    measured — "Top 10 categories by revenue with order counts and AOV, last 6 months" — not
    with what it shows. The finding's own title restated is refused the same way."""
    for title in ("Top 10 categories by revenue with order counts and AOV, last 6 months, non-cancelled",
                  "Revenue by category", "Reduced costs by month", "Orders received by month", "Allocated credit by month", "Top 10 ship countries by GMV, 2026-07-13 to 2026-10-12"):
        out = conclude(_turn(), {**GOOD, "exhibits": [{"result": "adhoc_1_1", "claim": title}]})
        assert "reads as a title" in out["refused"], title
    # Predicates make a claim — a verb, a comparison, a stated change.
    for claim in ("Jeans lead Swim by $95.9K", "Jeans €213.2K vs Swim €117.3K", "Europe drove the gain, Asia offset it",
                  "All categories grew; Jeans added the most", "Jeans +82% on Swim",
                  "Discounts reduced sales from €110 to €100", "Regions reconcile to the total",
                  "Group sums match the overall amount", "Regions sum to €100",
                  "Jeans finished ahead of Swim", "Europe received €110 in credit", "Europe sent 10 orders",
                  "Shipping allocated €110", "Q1 reallocated €110 in credit",
                  "Incoming orders totalled 120", "Costs totaled $110"):
        assert "concluded" in conclude(_turn(), {**GOOD, "exhibits": [{"result": "adhoc_1_1", "claim": claim}]}), claim


def test_a_figure_no_result_returned_is_refused_and_a_read_one_is_kept():
    turn = _turn()
    out = conclude(turn, {**GOOD, "figures": [{"label": "Z-score", "value": "2.9"}]})
    assert "figure 'Z-score' states 2.9" in out["refused"] and "no result of this turn returned" in out["refused"]
    assert turn.conclusion is None
    # Read from the rows: a cell abbreviated, two cells side by side, their difference, the column's total.
    for value in ("$213.2K", "213,177.98 vs 117,253.8", "+$95.9K", "$330.4K", "117,254"):
        out = conclude(_turn(), {**GOOD, "figures": [{"label": "f", "value": value}]})
        assert "concluded" in out, (value, out.get("refused"))


def test_signed_figure_values_preserve_direction_and_exclude_dates():
    from pramanyx.explorer.verify import figure_numbers, ungrounded_figure_numbers

    assert figure_numbers("2026-07-13 12-month A-64 2025 12-24") == []
    for value in ("-12345.67", "−€12,345.67", "€-12345.67", "-12.34567K"):
        assert ungrounded_figure_numbers(value, [[[-12345.67]]]) == (1, [])
        assert ungrounded_figure_numbers(value, [[[12345.67]]]) == (1, [value])
    assert figure_numbers("-2026 vs +$36.7K") == [("-2026", -2026), ("+$36.7K", 36700)]


def test_a_figure_without_a_number_is_refused():
    out = conclude(_turn(), {**GOOD, "figures": [{"label": "Leader", "value": "Jeans"}]})
    assert "has no number in its value" in out["refused"]


def test_the_last_draft_stands_with_what_could_not_be_confirmed_taken_out_and_said():
    """A refused draft is a format to fix, never an answer withheld: on the last try the draft stands; a figure no result
    holds is dropped and named, never shown as if it were (2026-11-27)."""
    from pramanyx.agent.analyst import CONCLUDE_TRIES
    turn = _turn()
    draft = {**GOOD, "headline": " ".join(["word"] * 17),
             "figures": [{"label": "Jeans", "value": "$213.2K"}, {"label": "Made up", "value": "$999.9K"}]}
    for _ in range(CONCLUDE_TRIES - 1):
        assert "refused" in conclude(turn, draft)
    out = conclude(turn, draft)
    assert out["concluded"] is True and out["headline"] == draft["headline"]
    assert [f["label"] for f in out["figures"]] == ["Jeans"]
    assert "Made up" in out["gaps"]


def test_an_empty_draft_is_never_accepted_however_many_tries():
    from pramanyx.agent.analyst import CONCLUDE_TRIES
    turn = _turn()
    for _ in range(CONCLUDE_TRIES + 1):
        assert "refused" in conclude(turn, {**GOOD, "answer": ""})
    assert turn.conclusion is None


def test_accepted_questions_survive_history_without_exposing_raw_proposals():
    from pramanyx.agent.followups import report_questions
    from pramanyx.answer.envelope import fold_frames
    turn = _turn()
    text = "Which category drove the largest revenue increase?"
    proposal = {"question": text, "result": "adhoc_1_1", "lens": "driver"}
    out = conclude(turn, {**GOOD, "next_questions": [proposal, {**proposal, "question": "Export revenue"}]})
    assert out["concluded"] and "next_questions" not in out
    rep = {"phases": turn.state["investigation_phases"]}
    _attach_conclusion(rep, turn.conclusion)
    rep["follow_ups"] = report_questions(turn.state["question"], rep, turn.next_questions)
    saved = {"type": "answer_report", "answer_report": rep}
    live = {"type": "followups", "questions": rep["follow_ups"]}
    assert fold_frames([live, saved]).follow_ups == fold_frames([saved]).follow_ups == [text]


def test_exhibit_requires_the_claim_as_a_value_and_rejects_prose_as_a_key():
    tool = next(t for t in analyst_tools(_turn(), session_id="s") if t.name == "conclude")
    schema = tool.as_wire()["function"]["parameters"]["properties"]["exhibits"]["items"]
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(schema["properties"]) == {"result", "claim"}
    item = GOOD["exhibits"][0]
    malformed = {**GOOD, "exhibits": [{"result": item["result"], item["claim"]: " "}]}
    turn = _turn()
    assert "no claim" in conclude(turn, malformed)["refused"]
    assert turn.conclusion is None
    assert conclude(turn, GOOD)["concluded"]
