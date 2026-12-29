"""One request's plan survives the route, never a scope change or a new request."""
from unittest.mock import Mock

import pytest

from pramanyx.agent.question_plan import QuestionPlan, needs_group_filter
from pramanyx.db.doors import Held, held_to
from pramanyx.routers import investigations as inv
from pramanyx.semantic import metrics


@pytest.mark.parametrize("question, expected", [
    ("How many clinics have more than 1.5 beds per patient?", False),
    ("How many depots with at least 12 trucks?", True),
    ("Number of teams that completed more than three projects?", True),
    ("How many projects with more than 100.00 in fees?", False),
    ("How many projects have a score above 20?", False),
    ("How many projects by owner?", False),
])
def test_nested_aggregate_shape(question, expected):
    assert needs_group_filter(question) is expected


def test_private_plan_is_bound_to_one_scope(monkeypatch):
    resolve = Mock(return_value=metrics.MetricNames([]))
    monkeypatch.setattr(metrics, "resolve_metric_names", resolve)
    args = ["How many depots?", "source", "s", "duckdb", "reader"]
    plan = QuestionPlan.for_turn(None, *args)
    assert QuestionPlan.for_turn(plan, *args) is plan
    assert QuestionPlan.for_turn(None, *args) is not plan
    for i in range(len(args)):
        changed = args.copy()
        changed[i] += "2"
        assert QuestionPlan.for_turn(plan, *changed) is not plan
    with held_to(Held(name="subset", tables=("s.depots",))):
        assert QuestionPlan.for_turn(plan, *args) is not plan
    req = inv.AskRequest(question=args[0], _question_plan=plan)
    assert req._question_plan is None
    req._question_plan = plan
    assert "_question_plan" not in req.model_dump()


def test_router_shares_negative_reading_and_typed_catalog(monkeypatch):
    from pramanyx.agent import grounding, structured_reading, typed_query
    resolve = Mock(return_value=metrics.MetricNames([]))
    read = Mock(return_value=None)
    catalog = Mock(return_value=("item", [], None, None))
    monkeypatch.setattr(metrics, "resolve_metric_names", resolve)
    monkeypatch.setattr(grounding, "dialect_of", lambda c: "duckdb")
    monkeypatch.setattr(structured_reading, "read", read)
    monkeypatch.setattr(typed_query, "prepare_catalog", catalog)
    req = inv.AskRequest(question="List items")
    assert inv._read_completely(req, "c", require_plan=True) is False
    assert inv._read_completely(req, "c") is True
    plan = QuestionPlan.for_turn(req._question_plan, req.question, "c", None, "duckdb", inv._quick_reader())
    assert plan.read_done and plan.reading is None and plan.prepared is catalog.return_value
    for fn in (resolve, read, catalog):
        fn.assert_called_once()
    assert read.call_args.kwargs["names"] is catalog.call_args.kwargs["names"] is plan.names


def test_measurement_retains_bridge_and_drops_unrelated_index():
    from pramanyx.tools.schema import measurement_context

    schema = """TABLE: main.doctors
  doctor_id  INTEGER

TABLE: main.patients
  patient_id  INTEGER

TABLE: main.absences
  doctor_id  INTEGER
  start_time  TIMESTAMP

TABLE: main.visits
  doctor_id  INTEGER
  patient_id  INTEGER

TABLE: main.fleet
  van_id  INTEGER
  note  VARCHAR
"""
    context = measurement_context(schema, ["doctors", "patients"], cap=3, question="Number of patients per doctor")
    assert "main.doctors" in context and "main.patients" in context and "main.visits" in context
    assert "main.fleet" not in context and "main.absences" not in context


def test_measurement_keeps_table_qualification():
    from pramanyx.tools.schema import measurement_context

    schema = "TABLE: a.machines [a_value INT]\nTABLE: b.machines [b_value INT]\n"
    assert "b_value" not in measurement_context(schema, ["a.machines"], cap=1)


def test_repair_context_excludes_cte_alias_and_same_named_table_in_other_schema():
    schema = "TABLE: a.machines [id INT]\nTABLE: b.machines [id INT]\nTABLE: a.staging [id INT]\n"
    query = inv._SqlOnly('WITH staging AS (SELECT * FROM "a"."machines") SELECT * FROM staging')
    assert inv._reading_tables(query, schema) == ["a.machines"]


def test_postgres_uses_the_same_compiler_at_routing_and_execution(monkeypatch):
    from pramanyx.agent import structured_reading
    from pramanyx.db.connection import PostgresConnection
    monkeypatch.setattr("pramanyx.db.registry.get_conn_type", lambda _: "postgres")
    monkeypatch.setattr(metrics, "resolve_metric_names", lambda *a: metrics.MetricNames([]))
    read = Mock(return_value=structured_reading.Reading(
        path="complete", source="object", sql="SELECT COUNT(*) FROM fans",
        caption="Fan count", steps=[], chart_type="none"))
    monkeypatch.setattr(structured_reading, "read", read)
    req = inv.AskRequest(question="How many fans are there?")
    assert inv._read_completely(req, "example") is True
    assert read.call_args.kwargs["dialect"] == PostgresConnection.dialect
    plan = QuestionPlan.for_turn(req._question_plan, req.question, "example", None,
                                 PostgresConnection.dialect, inv._quick_reader())
    assert plan.reading is read.return_value
