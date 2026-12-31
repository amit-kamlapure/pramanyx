"""The reading contract follows intent and evidence, not a dataset or a particular question."""
import pytest

from pramanyx.agent.analyst import analyst_system_prompt
from pramanyx.agent.report_narrative import reader_contract, supported_assignments


@pytest.mark.parametrize("question", ["What changed in repairs?", "Rank the warehouses by units."])
def test_cited_and_standalone_answers_have_different_responsibilities(question):
    contract = reader_contract(question, cited=True)
    assert contract in analyst_system_prompt("test", {}, 5, question=question)
    assert "Do not enumerate" in contract
    assert "on its own" in reader_contract(question, cited=False)
    assert question not in contract


def test_detail_and_test_requests_are_independent():
    assert "Explain the requested method" in reader_contract("Is the change significant?", cited=False)
    detail = reader_contract("Walk me through the device split", cited=True)
    assert "supporting detail" in detail and "Keep test notation" in detail
    assert "Aim for" not in detail


def test_a_secondary_join_check_does_not_replace_a_requested_decomposition():
    from pramanyx.agent.ask_router import decide_ask_route

    question = ("Decompose the change in repair spending across two years into jobs and cost per job. "
                "Check how much a join to parts would inflate both totals and reconcile the effects.")
    route = decide_ask_route(question)
    assert route.shape == "describe" and route.depth == "deep"
    assert "signed effects" in reader_contract(question, cited=True)
    assert decide_ask_route(question, has_deep=False).depth == "quick"
    assert decide_ask_route("Do these keys join to parts?").shape == "check"


def test_assignments_are_not_inferred_from_report_dates_or_team_names():
    assert supported_assignments("Investigate", "Support", "2026-10-31",
                                 "Compare Support volumes through 2026-10-31.", []) == ("", "")
    assert supported_assignments("Investigate", "Operations", "Friday",
                                 "Owner: Operations. Deadline: Friday.", []) == ("Operations", "Friday")
    assert supported_assignments("Investigate", "Operations", "to delays",
                                 "Owner: Operations. Owner: Finance. Was it due to delays?", []) == ("", "")


def test_owners_and_deadlines_require_the_same_action_in_the_evidence():
    rows = [["Check sensors", "Maintenance", "Monday"], ["Run calibration", "Lab", "Friday"]]
    phases = [{"findings": [{"columns": ["action", "owner", "deadline"], "rows": rows}]}]
    assert supported_assignments("Check sensors.", "Maintenance", "Friday", "", phases) == ("Maintenance", "")
    assert supported_assignments("Run calibration", "Lab", "Friday", "", phases) == ("Lab", "Friday")
    rows.append(["Run calibration", "Operations", "Friday"])
    assert supported_assignments("Run calibration", "Lab", "Friday", "", phases) == ("", "")
