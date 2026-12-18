"""Semantic inspector is schema-grounded (Grain S2) — it stops inventing columns.

Hermetic: the narrator provider is stubbed to capture the prompt it receives, so we
assert the wiring (schema block present, grain rule toggled) without an LLM.
"""
from __future__ import annotations

import pramanyx.sql.inspect as I


class _StubProvider:
    def __init__(self):
        self.last_user = ""
        self.last_system = ""

    def complete(self, system, user, response_model=None, **kw):
        self.last_system, self.last_user = system, user
        return I._InspectAnswer(valid=True, issues=[], suggested_fix="")


def _patch(monkeypatch):
    stub = _StubProvider()
    monkeypatch.setattr(I, "get_provider", lambda _name: stub)
    return stub


def test_schema_is_injected_into_the_prompt(monkeypatch):
    stub = _patch(monkeypatch)
    schema = "TABLE: fin  (5 rows)\n  net_sales_eur_m  DOUBLE\n  fiscal_year  BIGINT\n"
    I.inspect("month wise sales", "SELECT fiscal_year, net_sales_eur_m FROM fin",
              ["fiscal_year", "net_sales_eur_m"], [[2021, 1.0]], schema=schema)
    assert "SCHEMA EXCERPT (partial)" in stub.last_user
    assert "SQL EXECUTED SUCCESSFULLY" in stub.last_user
    assert "the only columns that exist" not in stub.last_user
    assert "fiscal_year  BIGINT" in stub.last_user
    assert "Never invent a plausible-sounding column" in stub.last_user


def test_no_schema_block_when_schema_absent(monkeypatch):
    stub = _patch(monkeypatch)
    I.inspect("q", "SELECT 1", ["n"], [[1]])
    assert "SCHEMA EXCERPT" not in stub.last_user


def test_skip_grain_adds_the_defer_rule(monkeypatch):
    stub = _patch(monkeypatch)
    I.inspect("monthly sales", "SELECT fiscal_year FROM fin", ["fiscal_year"], [[2021]],
              schema="TABLE: fin\n  fiscal_year  BIGINT\n", skip_grain=True)
    assert "Do NOT flag time-GRAIN mismatches" in stub.last_user


def test_grain_rule_absent_by_default(monkeypatch):
    stub = _patch(monkeypatch)
    I.inspect("q", "SELECT 1", ["n"], [[1]])
    assert "Do NOT flag time-GRAIN mismatches" not in stub.last_user


def test_never_raises_on_provider_error(monkeypatch):
    def _boom(_name):
        raise RuntimeError("no provider")
    monkeypatch.setattr(I, "get_provider", _boom)
    r = I.inspect("q", "SELECT 1", ["n"], [[1]])
    assert r.valid is True   # degrades to valid on any error


def test_the_check_reads_a_relative_period_as_the_platform_resolves_it_and_speaks_to_the_reader(monkeypatch):
    """2026-11-30, theLook "What was revenue by product category last month?": the check flagged the correct October
    dates as a "hardcoded date range … instead of anchoring to maximum date", and its SQL-writer fix ("Replace the
    hardcoded date filter with … DATE_SUB(…)") reached the reader in the Ask panel."""
    import pramanyx.sql.inspect as I
    seen = {}

    class _P:
        def complete(self, system, user, response_model):
            seen["user"] = user
            return I._InspectAnswer(valid=True, issues=[], suggested_fix="")
    monkeypatch.setattr(I, "get_provider", lambda role: _P())
    I.inspect("What was revenue by product category last month?", "SELECT 1", ["a"], [[1]])
    assert "literal dates for it are the CORRECT reading" in seen["user"]
    assert "never an instruction to whoever writes the SQL" in seen["user"] and 'Never a doubt ("may")' in seen["user"]


def test_the_check_judges_against_what_the_organisation_declared(monkeypatch):
    """2026-11-30, the user: "if the 'intelligent' itself is not sure, then what is the whole point?" — the check flagged
    "revenue includes returned items" whatever the approved metric counts. What was declared is handed to it as the
    authority, and a choice it makes is not flagged."""
    import pramanyx.sql.inspect as I
    seen = {}

    class _P:
        def complete(self, system, user, response_model):
            seen["user"] = user
            return I._InspectAnswer(valid=True, issues=[], suggested_fix="")
    monkeypatch.setattr(I, "get_provider", lambda role: _P())
    I.inspect("Revenue last month?", "SELECT 1", ["a"], [[1]], declared="APPROVED METRIC revenue: SUM(sale_price), returns kept")
    assert "WHAT THIS ORGANISATION DECLARED" in seen["user"] and "returns kept" in seen["user"]
    assert "a choice the approved\nmetric, a definition or a correction makes is CORRECT" in seen["user"]


def test_a_check_finding_is_repaired_before_the_answer_never_shown_as_a_doubt():
    """The check runs on the result before the answer is written and feeds the repair; nothing emits its doubt to the
    reader (only the result gate's checked verdict rides `inspect_warning`)."""
    import inspect as _py_inspect
    import pramanyx.routers.investigations as inv
    src = _py_inspect.getsource(inv)
    assert '"suggested_fix": _ir.suggested_fix' not in src and '"issues":        _ir.issues' not in src
    assert "_inspect_fix_hint" in src and "_inspect_settles(" in src
