"""The smaller response chooses visible fields. It never supplies arbitrary dates or SQL."""
import json

import pytest

from pramanyx.agent.scoped_intake import ComponentReading, ReassignmentReading, read_components
from pramanyx.ontology import security_sql


SCHEMA = """TABLE: shop.bills
  bill_id  INTEGER
  issued  DATE
  charge_usd  DECIMAL(12,2)
  region  VARCHAR  ~ e.g. 'example private value'

TABLE: shop.credits
  bill_id  INTEGER
  credit_id  INTEGER
  paid  DATE
  credit_usd  DECIMAL(12,2)

TABLE: shop.users
  private  VARCHAR
"""
ASK = ("Using shop.bills and shop.credits for calendar Q1 2024, compare all regions by "
       "charge less credits dated 0 through 21 days after issue. Include bills with no credits.")


class Reader:
    def __init__(self, **overrides):
        self.responses = []
        self.choice = dict(fits=True, key=1, day=2, gross=3, group_by=4, event_key=6,
                           event_day=7, amount=8, cutoffs=[21])
        self.choice.update(overrides)

    def complete(self, *, user, response_model, **kwargs):
        assert response_model is (ReassignmentReading if "destination" in self.choice else ComponentReading)
        self.responses.append(user)
        return response_model(**self.choice)

    def read(self, question=ASK, schema=SCHEMA, dialect="duckdb"):
        return read_components(question, schema, "test", dialect, lambda: self)


@pytest.fixture(autouse=True)
def scoped(monkeypatch):
    monkeypatch.setattr(security_sql, "schema_as_read", lambda cid, schema: (schema, {}))


def test_resolves_measures_without_other_tables_or_samples():
    reader = Reader()
    spec = reader.read()
    assert spec.metric_table == "shop.bills" and spec.metric_sql == "SUM(shop.bills.charge_usd)"
    assert spec.observation_start == "2024-01-01" and spec.observation_end == "2024-03-31"
    assert spec.comparison_start == "" and spec.date_column == "shop.bills.issued"
    assert spec.dimensions == ["shop.bills.region"]
    assert [m.sql for m in spec.other_measures] == ["COUNT(DISTINCT shop.bills.bill_id)", "SUM(shop.credits.credit_usd)"]
    assert json.loads(reader.responses[0])["question"] == ASK
    assert "private" not in reader.responses[0] and "users" not in reader.responses[0]


def test_consecutive_periods_and_inclusive_cutoffs():
    spec = Reader().read(ASK.replace("Q1", "Q1 versus Q2") + " Use symmetric decomposition.")
    assert spec.comparison_end == "2024-03-31" and spec.observation_start == "2024-04-01"
    assert spec.observation_end == "2024-06-30"
    spec = Reader(cutoffs=[0,21]).read()
    assert "0–0" in spec.other_measures[1].label and "0–21" in spec.other_measures[2].label
    assert Reader(cutoffs=[0,21]).read(ASK.replace("Q1", "Q1 and Q2") + " Symmetric decomposition.") is None


@pytest.mark.parametrize("overrides", [
    {"fits": False}, {"key": 0}, {"day": 7}, {"event_day": 2}, {"amount": 999},
    {"amount": 6}, {"event_key": 5}, {"gross": 1}, {"group_by": 2}, {"cutoffs": []},
    {"cutoffs": [21, 0]}, {"cutoffs": [21,21]}, {"cutoffs": [21,22]}, {"cutoffs": [1,2,3]},
])
def test_declines_unresolved_or_invalid_readings(overrides):
    assert Reader(**overrides).read() is None


def test_two_assignments_must_share_key_source_and_population():
    schema = SCHEMA + """
TABLE: shop.owners
  bill_id  INTEGER
  opening_team  VARCHAR
  closing_team  VARCHAR
"""
    question = ASK.replace("compare all regions", "compare opening and closing teams from shop.owners "
                           "with both teams populated")
    options = dict(group_by=10, destination=11, complete_pairs_only=True)
    result = Reader(**options).read(question, schema)
    assert result.dimensions == ["shop.owners.opening_team", "shop.owners.closing_team"]
    assert "Verify one assignment" in result.intake_notes
    for bad in (dict(destination=10), dict(destination=4), dict(group_by=9), dict(complete_pairs_only=False)):
        assert Reader(**(options | bad)).read(question, schema) is None
    for bad in (schema.replace("closing_team  VARCHAR", "closing_team  DATE"),
                schema.replace("bill_id  INTEGER\n  opening_team", "bill_id  VARCHAR\n  opening_team")):
        assert Reader(**options).read(question, bad) is None


def test_reject_incomplete_windows():
    assert Reader(cutoffs=[0]).read() is None
    assert Reader(cutoffs=[21]).read(ASK + " Compare day 7 to day 21.") is None
    assert Reader(cutoffs=[7,21]).read(ASK + " Compare day 7 to day 21.") is not None


def test_checks_reader_and_eligibility_before_call(monkeypatch):
    reader = Reader()
    assert reader.read(dialect="postgres") is None
    assert reader.read(schema=SCHEMA+"\nMETRICS CATALOG") is None
    assert reader.read(ASK.replace("calendar", "fiscal")) is None
    assert reader.read(ASK.replace("Q1", "Q1 versus Q3") + " Symmetric decomposition.") is None
    assert reader.read(ASK.replace("shop.bills", "other.bills")) is None
    assert reader.read(schema=SCHEMA.replace("DECIMAL(12,2)", "DOUBLE")) is None
    monkeypatch.setattr(security_sql, "schema_as_read", lambda cid, schema: (schema, {"shop.credits": ["policy"]}))
    assert reader.read() is None
    assert not reader.responses


def test_calendar_preserved_for_explicit_independent_assignments():
    from pramanyx.agent.scoped_intake import CalendarReassignmentReading

    schema = SCHEMA + """
TABLE: shop.owners
  bill_id  INTEGER
  opening_team  VARCHAR
  closing_team  VARCHAR
"""
    question = ASK.replace("compare all regions", "compare opening and closing teams from shop.owners "
                           "with both teams populated")
    events = "BUSINESS CALENDAR — 2024-01-01 [HOLIDAY] Winter break"
    calls = []

    class CalendarReader:
        independent = True

        def complete(self, *, user, response_model, **kwargs):
            calls.append(json.loads(user))
            assert response_model is CalendarReassignmentReading
            return response_model(**Reader(group_by=10, destination=11, complete_pairs_only=True).choice,
                                  independent_of_events=self.independent)

    reader = CalendarReader()

    def read(q=question, calendar=events):
        return read_components(q, schema, "test", "duckdb", lambda: reader, events=calendar)

    result = read()
    assert result.observation_start == "2024-01-01" and result.observation_end == "2024-03-31"
    assert calls[0]["business_calendar"] == events and "shop.users" not in calls[0]["tables"]
    reader.independent = False
    assert read(question + " Compare to Winter break.") is None
    assert len(calls) == 2
    for bad in [ASK, question + " Excluding holidays.", question + " Count working days.",
                question.replace("calendar", "fiscal"), question + " Explain the campaign impact."]:
        assert read(bad) is None
    assert read(calendar=events * 150) is None
    assert len(calls) == 2
