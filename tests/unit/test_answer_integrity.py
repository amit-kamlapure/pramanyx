"""A result's prose is bounded by its source and the periods actually observed."""
from datetime import date

import pytest

from pramanyx.agent.answer_integrity import fixed_text_answer, partial_period, period_safe_text
from pramanyx.sql.periods import last_period_in_progress


@pytest.fixture
def partial():
    return last_period_in_progress(["quarter", "value"], [["2021-Q2", 13], ["2021-Q3", 9]], today=date(2021, 8, 5))


@pytest.mark.parametrize("sql", [
    "SELECT 'I cannot calculate this.' AS message",
    "SELECT ('Missing ' || 'data')::text AS reason",
    "SELECT NULL AS value, 'Unavailable' AS note",
    "WITH ignored AS (SELECT * FROM readings) SELECT 'No reading was available.'",
])
def test_message_is_not_a_measurement(sql):
    assert fixed_text_answer("What was the mean reading per meter?", sql, "postgres")


@pytest.mark.parametrize("sql", [
    "SELECT 'daily' AS label, SUM(value) FROM readings",
    "SELECT 'Found matching readings' AS status WHERE EXISTS (SELECT 1 FROM readings)",
    "SELECT 'Data present' AS status FROM readings LIMIT 1",
    "SELECT 'All meters' AS label, (SELECT COUNT(*) FROM meters) AS total",
    "SELECT 'ready' AS status, CURRENT_DATE AS as_of",
    "SELECT 'one' AS label, 1 AS value UNION ALL SELECT 'two', 2",
    "SELECT 'bad",
    "",
])
def test_passes_queries_with_evidence_or_for_repair(sql):
    assert not fixed_text_answer("How many readings?", sql, "postgres")


@pytest.mark.parametrize("question", [
    "Say hello", "Show a literal greeting", "Define average", "What is SQL?",
    "What does mean selling price mean?", "Show me how to calculate a mean.",
])
def test_data_free_requests(question):
    assert not fixed_text_answer(question, "SELECT 'A chat reply.' AS text")


@pytest.mark.parametrize("claim", [
    "It slipped from **5.2%** to **4.8%** in the third quarter.",
    "It rose steadily through Q3.",
    "The latest quarter was the lowest of the year.",
    "The result fell despite Q3 being incomplete.",
    "Q3 is up on Q2.",
    "The figure went from 7.6 to 8.1.",
    "The result fell, though we cannot say why.",
])
def test_unfinished_bucket_cannot_establish_a_change(partial, claim):
    fact = "The Q2 share was 5.2%."
    assert period_safe_text(f"{fact} {claim}\n{partial}", partial) == f"{fact}\n{partial}"


@pytest.mark.parametrize("fact", [
    "The share rose from Q1 to Q2.",
    "The total fell across the completed quarters.",
    "Q3 is still in progress and cannot be compared with Q2.",
    "Don’t compare Q3 with a completed quarter or conclude sales fell.",
    "Q3 stands at 6.1% so far.",
])
def test_supported_context_stays(partial, fact):
    assert period_safe_text(fact, partial) == fact


def test_only_executor_warning_changes_narration(partial):
    assert partial_period(["Work is still in progress.", partial]) == partial
    assert partial_period(None) == ""
    claim = "The result fell."
    assert period_safe_text(claim, "Work is still in progress.") == claim
    assert period_safe_text(claim, "") == claim


def test_monthly_series():
    warning = last_period_in_progress(["month"], [["2021-01"], ["2021-02"]], today=date(2021, 2, 3))
    assert period_safe_text("February peaked at 8. January had 5.", warning) == "January had 5."
    earlier = "Sales rose from December to January."
    assert period_safe_text(earlier, warning) == earlier
