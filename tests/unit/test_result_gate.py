"""The gate between the rows and the headline, run for real: the quick body's whole pipeline on the samples
database, with a stub in place of the model.

Receipt 2026-11-14 (LuxExperience): "What is total GMV by order status?" was shown as 500 per-order rows under a
headline about statuses. The platform's own narrative said, lower down, that the rows were not what was asked; nothing
acted on it. Here the model writes that same shape, and the answer must say so where the finding would be.
"""
from __future__ import annotations

from pramanyx.routers import investigations as inv
from tests.unit.test_object_actions import CONN, _Borrowed, db, graph  # noqa: F401 — fixtures by name
from tests.unit.test_object_security_live_receipts import _Coder, _quick, borrowed  # noqa: F401 — fixtures by name

# Grouped by position, so the check that reads the SQL for a key in its GROUP BY does not see it: only the rows say.
PER_ORDER = "SELECT order_id, status, COUNT(*) AS orders FROM ecommerce.orders GROUP BY 1, 2"
BY_STATUS = "SELECT status, COUNT(*) AS orders FROM ecommerce.orders GROUP BY 1"


def _frames(frames, kind):
    return [payload for k, payload in frames if k == kind]


#: A total by status the platform's structure does not read (no object counted after "count"), so the model writes
#: the statement these tests hand it: the gate reads the rows a MODEL's SQL returned.
ASKED = "what is the order count by status?"


def test_rows_that_are_not_what_was_asked_are_said_so_where_the_finding_would_be(borrowed, db, monkeypatch):  # noqa: F811
    result, frames = _quick(monkeypatch, db, _Coder(PER_ORDER), ASKED)
    assert result is not None and result.outcome == "answered"
    # The headline is not a finding about statuses: there is none to state.
    assert [f["headline"] for f in _frames(frames, "headline")] == [inv.NOT_AS_ASKED_HEADLINE]
    (said,) = _frames(frames, "inspect_warning")
    assert said["kind"] == inv.NOT_AS_ASKED
    assert "asks for a total by status" in said["issues"][0] and "also broken down by order_id" in said["issues"][0]
    # It is in the answer's receipt, and the rows are still shown: said, never withheld.
    assert any(r.get("guard") == "result_shape" and r.get("action") == "said_not_as_asked" for r in result.guard_receipts)
    assert result.rows and result.headline == inv.NOT_AS_ASKED_HEADLINE


def test_rows_that_are_what_was_asked_pass_without_a_word(borrowed, db, monkeypatch):  # noqa: F811
    result, frames = _quick(monkeypatch, db, _Coder(BY_STATUS), ASKED)
    assert result is not None and result.outcome == "answered"
    assert _frames(frames, "inspect_warning") == []
    assert _frames(frames, "headline") and _frames(frames, "headline")[0]["headline"] != inv.NOT_AS_ASKED_HEADLINE
    assert not any(r.get("guard") == "result_shape" for r in result.guard_receipts)


# ── what a quick answer's columns are figures of ─────────────────────────────────────────────────────────────────

def test_a_money_column_carries_the_currency_the_statement_names(monkeypatch):
    monkeypatch.setattr("pramanyx.orgsettings.figure_currency", lambda conn, schema=None: "")
    units = inv._quick_column_units("c1", None, "SELECT platform, SUM(gmv_eur) AS total_gmv_eur FROM orders GROUP BY 1",
                                    ["platform", "total_gmv_eur"])
    assert units == {"total_gmv_eur": "currency:EUR"}


def test_else_the_currency_a_person_confirmed_and_never_a_default(monkeypatch):
    sql, cols = "SELECT region, SUM(sales) AS total_sales, COUNT(*) AS orders FROM t GROUP BY 1", ["region", "total_sales", "orders"]
    monkeypatch.setattr("pramanyx.orgsettings.figure_currency", lambda conn, schema=None: "USD")
    assert inv._quick_column_units("c1", None, sql, cols) == {"total_sales": "currency:USD"}
    monkeypatch.setattr("pramanyx.orgsettings.figure_currency", lambda conn, schema=None: "")
    assert inv._quick_column_units("c1", None, sql, cols) == {}          # unconfirmed: a plain amount


def test_a_share_is_not_money_whatever_it_is_a_share_of(monkeypatch):
    monkeypatch.setattr("pramanyx.orgsettings.figure_currency", lambda conn, schema=None: "EUR")
    assert inv._quick_column_units("c1", None, "SELECT 1", ["platform", "revenue_share_pct"]) == {}


# ── what stands out is only what does ────────────────────────────────────────────────────────────────────────────

def test_what_stands_out_drops_sentences_that_say_nothing_does_and_doubts_about_the_query():
    """Every item below was shown under "What stands out" on a live answer before 2026-11-14."""
    said = [
        "No unexpected spikes or outliers in the top five platforms.",
        "No anomalies detected in the five platform totals.",
        "None detected.",
        "No outlier: the top five are tightly clustered within **€7,575.12**.",
        "Query groups by order_id and status, so results are individual orders, not total GMV by status",
        "SQL groups by order_id and status, so it cannot produce total GMV by status",
        "Hortolândia's 15.49% late rate is a sharp outlier, 5.3 points above São Vicente's 10.19%.",
        "November 2026 shows 511 orders, less than half of October's 1,143 — consistent with an incomplete month",
        "Returned orders have the highest GMV, which is counterintuitive for a reversal status.",
    ]
    assert inv.stands_out(said) == said[-3:]
    assert inv.stands_out([]) == [] and inv.stands_out(None) == [] and inv.stands_out(["", 3]) == []


def test_the_platforms_statement_is_not_rewritten_on_a_heuristics_word(borrowed, graph, db, monkeypatch):  # noqa: F811
    """LuxExperience, 2026-11-30: the column check fired on the approved "Gross Profit per Order" statement the
    platform ran, and its repair put one row per order in its place. The word checks are for a model's statements."""
    from types import SimpleNamespace as NS
    monkeypatch.setattr("pramanyx.routers.ontology.served_ontology_graph", lambda conn, schema=None: graph)
    monkeypatch.setattr("pramanyx.tools.semantic_validator.check_entity_column_alignment",
                        lambda q, sql, schema: [NS(to_prompt_text=lambda: "the column looks wrong")])
    coder = _Coder("SELECT order_id, COUNT(*) FROM ecommerce.orders GROUP BY 1")
    result, frames = _quick(monkeypatch, db, coder, "how many orders are there by status")
    assert result is not None and result.outcome == "answered", result
    assert coder.prompts == [], "no model was handed the platform's statement to rewrite"
    kept = [r for r in result.guard_receipts if r.get("guard") == "structured_reading" and r.get("action") == "kept"]
    assert kept and "columns" in kept[0]["detail"]
