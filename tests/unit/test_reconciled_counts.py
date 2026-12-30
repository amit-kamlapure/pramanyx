"""A repeated breakdown can verify a distinct count without becoming another exhibit."""
from copy import deepcopy

import pytest

from pramanyx.agent import investigate
from pramanyx.agent.report_checks import check_grounding


def _phases():
    def phase(name, sql, columns, rows):
        finding = dict(finding_id=name, title=name, sql=sql, columns=columns, rows=rows,
                       row_count=len(rows), error=None, interpretation="", key_numbers=[],
                       chart_type="auto", stat_note=None, is_significant=False)
        return dict(phase_id=name, phase_name=name, status="complete", summary="", findings=[finding])

    rows = [["web", "1287", "668729.98"], ["clienteling", "744", "547224.99"],
            ["app", "947", "460576.56"], ["ios_app", "648", "328507.51"]]
    base = "WITH cohort AS (SELECT order_id, channel, amount FROM orders WHERE quarter = 3), "
    measures = "COUNT(DISTINCT order_id) AS distinct_orders, SUM(amount) AS revenue"
    cited = phase("detail", base + "items AS (SELECT order_id, channel, amount FROM cohort) "
                  f"SELECT channel, {measures} FROM items GROUP BY channel ORDER BY revenue DESC",
                  ["channel", "distinct_orders", "revenue"], rows)
    duplicate = phase("rollup", base + "items AS (SELECT * FROM cohort), "
                      "summary AS (SELECT CASE WHEN GROUPING(channel) = 1 THEN 'Total' ELSE channel END AS scope, "
                      f"{measures}, SUM(amount) * 2 AS extra FROM items GROUP BY GROUPING SETS ((channel), ())) "
                      "SELECT * FROM summary ORDER BY scope",
                      ["scope", "distinct_orders", "revenue", "extra"],
                      [["Total", "3626", "2005039.04", "4010078.08"]]
                      + [[*r, str(round(float(r[2]) * 2, 2))] for r in reversed(rows)])
    return [cited, duplicate]


_SENTENCE = "The four channels reconcile to 3,626 distinct orders and €2,005,039.04 in revenue."


def _report(monkeypatch, phases, answer=_SENTENCE):
    monkeypatch.setattr(investigate, "_provider", lambda role: pytest.fail(f"unexpected {role} call"))
    state = {"question": "Compare the channels and reconcile to the overall totals.",
             "connection_id": "", "investigation_id": "", "investigation_phases": phases,
             "_ada_intake": {"question_shape": "describe", "metric_label": "Distinct orders",
                             "metric_sql": "COUNT(DISTINCT order_id)", "metric_table": "orders",
                             "observation_start": "2026-07-01", "observation_end": "2026-09-30",
                             "cross_sectional": True},
             "_analyst_conclusion": answer,
             "_analyst_conclude": {"headline": "Web leads", "answer": answer,
                                   "exhibits": [{"finding_id": "detail"}],
                                   "figures": [{"label": "Distinct orders", "value": "3,626"}]}}
    return investigate.ada_synthesize(state)["answer_report"]


def test_grand_total_confirms_the_cited_count_without_expanding_narrator_evidence(monkeypatch):
    phases = _phases()
    narr, unused = investigate._phases_cited(phases, ["detail"])
    assert unused == [("rollup", "rollup")]
    evidence = investigate._phases_evidence_budgeted(narr, budget=10000)
    assert "3626" not in evidence and "4010078" not in evidence
    report = _report(monkeypatch, phases)
    assert not report.get("withheld")
    assert _SENTENCE in report["executive_summary"]
    assert "withheld" not in report["confidence_justification"]


def test_other_claims_still_have_to_trace(monkeypatch):
    other = "The doubled amount was €4,010,078.08."
    report = _report(monkeypatch, _phases(), _SENTENCE + " " + other)
    assert _SENTENCE in report["executive_summary"]
    assert [entry["text"] for entry in report["withheld"]] == [other]


def test_model_figure_and_unrelated_single_row_do_not_authorize_a_total(monkeypatch):
    phases = _phases()
    phases[1]["findings"][0].update(sql="SELECT COUNT(*) AS n FROM elsewhere", columns=["n"],
                                     rows=[["3626"]], row_count=1)
    assert _report(monkeypatch, phases)["withheld"][0]["figures"] == ["3,626"]


def test_an_overlapping_count_is_not_additive_even_if_another_rollup_agrees():
    phases = _phases()
    conflict = deepcopy(phases[1])
    conflict["findings"][0]["finding_id"] = "other"
    conflict["findings"][0]["rows"][0][1] = "3512"
    assert not investigate._reconciled_counts([phases[0], conflict], ["detail"])
    assert not investigate._reconciled_counts([*phases, conflict], ["detail"])


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize("invalid", [{"row_count": 99}, {"_suppressed": True}, {"error": "failed"},
                                     {"trust_caveat": "possible fan-out"}, {"truncated": True}])
def test_both_results_must_be_complete_and_usable(index, invalid):
    phases = _phases()
    phases[index]["findings"][0].update(invalid)
    assert not investigate._reconciled_counts(phases, ["detail"])


@pytest.mark.parametrize("old,new", [
    ("quarter = 3", "quarter = 2"),
    ("COUNT(DISTINCT order_id)", "COUNT(DISTINCT customer_id)"),
    ("GROUPING(channel) = 1", "channel IS NULL"),
    ("GROUPING SETS ((channel), ())", "channel"),
    ("ORDER BY scope", "LIMIT 5"),
    ("SELECT * FROM summary", "SELECT * FROM summary WHERE extra > 0"),
])
def test_matching_numbers_alone_are_insufficient(old, new):
    phases = _phases()
    other = phases[1]["findings"][0]
    assert old in other["sql"]
    other["sql"] = other["sql"].replace(old, new)
    assert not investigate._reconciled_counts(phases, ["detail"])


def test_all_detail_cells_and_group_keys_have_to_match():
    phases = _phases()
    other = phases[1]["findings"][0]
    other["rows"][1][2] = "328507.50"  # same count, different revenue
    assert not investigate._reconciled_counts(phases, ["detail"])
    other["rows"][1] = other["rows"][2]
    assert not investigate._reconciled_counts(phases, ["detail"])


def test_no_hidden_missing_or_uncited_anchor_and_no_unbounded_scan():
    phases = _phases()
    assert not investigate._reconciled_counts(phases, ["unrelated"])
    assert not investigate._reconciled_counts(phases, [])
    assert not investigate._reconciled_counts(phases[:1], ["detail"])
    assert not investigate._reconciled_counts(phases + [{"status": "complete", "findings": [{}] * 31}], ["detail"])
    phases[1]["_hidden"] = True
    assert not investigate._reconciled_counts(phases, ["detail"])


def test_unreadable_sql_cannot_disable_the_ordinary_grounding_check(monkeypatch):
    phases = _phases()
    phases[1]["findings"][0]["sql"] = "SELECT COUNT(DISTINCT"
    assert _report(monkeypatch, phases)["withheld"][0]["figures"] == ["3,626"]


def test_confirmation_is_specific_to_the_measure_and_cannot_supply_an_operand():
    counts = investigate._reconciled_counts(_phases(), ["detail"])
    assert counts == {("3626", "distinct orders")}
    for text in ("Web had 3,626 distinct orders.", "Overall we saw 3,626 customers.",
                 "The total was 3,625 distinct orders.", "The total revenue was €3,626.",
                 "The difference was 2,339."):  # 3,626 less 1,287
        assert check_grounding(text, "web | 1287", reconciled_counts=counts), text


def test_other_measures_and_rollup_syntax_need_no_model_figures():
    phases = _phases()
    for phase in phases:
        f = phase["findings"][0]
        f["sql"] = ("SELECT region, COUNT(DISTINCT member_id) AS members FROM visits GROUP BY region"
                    if phase["phase_id"] == "detail" else
                    "SELECT CASE WHEN GROUPING(region) = 1 THEN 'Overall' ELSE region END AS label, "
                    "COUNT(DISTINCT member_id) AS members FROM visits GROUP BY ROLLUP(region)")
        f["columns"] = ["region" if phase["phase_id"] == "detail" else "label", "members"]
        f["rows"] = [["north", 127], ["south", 380]]
        if phase["phase_id"] == "rollup":
            f["rows"].append(["Overall", 507])
        f["row_count"] = len(f["rows"])
    counts = investigate._reconciled_counts(phases, ["detail"])
    assert counts == {("507", "members")}
    assert not check_grounding("Overall, 507 members visited.", "north | 127\nsouth | 380", reconciled_counts=counts)
