"""The report checks after CA-0 — derivation credit, figures-not-sentences, the reader
disclosure, and the headline as its own sentence.

Specimen: investigation cb37be54 (2026-08-19). Evidence rows were
  2026-06-01 → 29903 · 2026-07-01 → 37925 · 2026-08-01 → 32912
and the summary said "reached 37,925 visits in July 2026, representing a 26.8% increase
compared to the 29,903 visits recorded in June 2026". Check #36 flagged the sentence because
26.8 (= (37925 − 29903) / 29903 · 100) appears in no cell, then presented the two correct
quoted figures beside it as fabrications; check #15 quoted the report's TITLE as an
over-claiming sentence because the headline fused with the first summary sentence; and the
repair instruction for the model was concatenated into the customer-facing
confidence_justification.
"""
from __future__ import annotations

from pramanyx.agent.report_checks import (
    Violation,
    check_claim_type,
    check_grounding,
    reader_disclosure,
    reconcile_with_tables,
    run_report_checks,
)

EVIDENCE = (
    "Monthly Traffic Baseline (Direkteingabe)\n"
    "period | total_traffic\n"
    "2026-06-01 00:00:00 | 29903\n2026-07-01 00:00:00 | 37925\n2026-08-01 00:00:00 | 32912\n"
)
SUMMARY = ("Traffic in the 'Direkteingabe' channel reached 37,925 visits in July 2026, "
           "representing a 26.8% increase compared to the 29,903 visits recorded in June 2026.")


def test_exact_padded_decimal_is_evidence_but_a_neighbour_is_not():
    evidence = "cap | orders\n2023.769000 | 100"
    assert not check_grounding("The cap was €2,023.769.", evidence)
    assert check_grounding("The cap was €2,023.768.", evidence)


def test_percentage_scale_is_licensed_only_inside_a_proven_equation():
    evidence = "site | attempts | successes | rate\nA | 179 | 42 | 23.46\nB | 277 | 31 | 11.191"
    text = "The first rate was 42 ÷ 179 × 100 = 23.46%. The second was (31 / 277) * 100 ≈ 11.191%."
    assert not check_grounding(text, evidence)
    assert not check_grounding("The share was 217 / 1,240 x 100.0 = 17.5 percent.", "1240 | 217")
    assert check_grounding(text + " There were 100 failures.", evidence)
    assert check_grounding("The rate was 42 ÷ 179 × 100.", evidence)
    assert check_grounding("The rate was 42 ÷ 179 × 100 = 23.46 points.", evidence)


def test_a_percentage_equation_needs_the_exact_pair_and_precision_even_if_the_figures_appear():
    evidence = "site | attempts | successes | rate\nA | 179 | 42 | 23.46\nB | 227 | 31 | 23.45\nC | 0 | 100 | 0"
    for text in (
        "42 ÷ 179 × 100 = 23.45%",        # wrong last digit, appears elsewhere
        "42 ÷ 179 × 100 ≈ 23.460%",       # not correct at the stated precision
        "42 ÷ 179 × 100 = −23.46%",       # wrong sign
        "31 ÷ 179 × 100 = 17.32%",        # operands in different rows
        "42 ÷ 0 × 100 = 0%",              # zero denominator
        "42 ÷ 42 × 100 = 100%",           # only one cell with this value
        "1 ÷ 179 × 100 ≈ 0.56%",          # invented small numerator
    ):
        assert check_grounding(text, evidence), text
    assert not check_grounding("36 ÷ 36 × 100 = 100%", "36 | 36")
    assert check_grounding("25 ÷ 2025 × 100 = 1.23%", "2025-01-01 | 25")
    pivot = 'SQL: SELECT site, "2024", "2025" FROM visits\nsite | 2024 | 2025\n------------------\nEast | 3 | 9'
    assert check_grounding("2024 / 2025 × 100 = 99.95%", pivot)
    assert not check_grounding("3 / 9 × 100 = 33.33%", pivot)
    for bad in ("1 + (42 / 179) × 100 = 23.46%", "42 / 179 × 100 = 23.46% + 2",
                "The rate was 42 ÷ 179 × 100 = 23.45%, on £1.3M revenue."):
        assert check_grounding(bad, "179 | 42")


def test_category_negation_and_denied_inference_do_not_invert_the_answer():
    rows = [["Priority service", 57.1], ["No priority service", 59.2]]
    text = ("Priority service was not shown to improve renewal. "
            "Renewal was highest without a priority service: 59.2% versus 57.1% with priority service.")
    for order in (rows, rows[::-1]):
        report = {"phases": [{"findings": [{"columns": ["service", "renewal_pct"], "rows": order}]}],
                  "executive_summary": text}
        assert not reconcile_with_tables(report)
        assert report["executive_summary"] == text
        for phrase in ("No priority service", "Without any priority service", "Without priority service"):
            report["executive_summary"] = f"{phrase}: 57.1%."
            fixes = reconcile_with_tables(report)
            assert [(f["rows"], f["now"]) for f in fixes] == [("No priority service", "59.2%")]
        report["executive_summary"] = "Priority service: 59.2%."
        assert reconcile_with_tables(report)[0]["now"] == "57.1%"
        report["executive_summary"] = "Service breakdown was not shown."
        assert reconcile_with_tables(report)[0]["now"] == ""


def test_a_negated_category_cannot_select_the_positive_row_in_an_incomplete_grid():
    report = {"phases": [{"findings": [{"columns": ["coverage", "rate_pct"], "rows": [["Insurance", 35]]}]}],
              "executive_summary": "Without insurance: 37%."}
    assert not reconcile_with_tables(report)


def test_rounding_residual_requires_quoted_total_and_both_operands_in_one_row():
    evidence = "15.87 | 7.23 | 23.11"
    text = "Together they reconcile to €23.11 before rounding, with displayed effects €0.01 below."
    assert not check_grounding(text, evidence)
    assert not check_grounding("The gap is €23.11. Before rounding the displayed sum is €0.01 below.", evidence)
    assert check_grounding(text.replace("0.01", "0.02"), evidence)
    assert check_grounding(text.replace("before rounding", "in sales"), evidence)
    assert check_grounding(text, "15.87 | 7.23\n23.11")


def test_lower_as_an_adjective_is_descriptive():
    assert not check_claim_type("descriptive", "These accounts had lower fees.")
    assert check_claim_type("descriptive", "Discounts lower fees.")
    assert check_claim_type("descriptive", "Discounts had lowered fees.")


def test_a_named_effect_is_not_the_reference_groups_unit_price():
    baseline = {"columns": ["segment", "unit_price_eur", "unit_margin_eur"],
                "rows": [["Retail", 48, -47], ["Partner", 71, 30]]}
    effects = {"columns": ["volume_effect_eur", "unit_price_effect_eur"], "rows": [[45, 72]]}

    def reconcile(text, other=effects):
        report = {"phases": [{"findings": [baseline, other]}], "executive_summary": text}
        fixes = reconcile_with_tables(report)
        return report["executive_summary"], fixes

    text = ("Changing volume first at the Retail unit price accounts for +€45.00; "
            "changing unit price next at Partner volume accounts for +€72.00.")
    assert reconcile(text) == (text, [])
    text = ("The volume difference at Retail price accounts for +€45.00. "
            "The unit-price difference at Partner volume accounts for +€72.00.")
    assert reconcile(text) == (text, [])
    for wrong in ("Retail unit price was €45.00.", "Retail volume effect was +€46.00.",
                  "Retail discount effect was €45.00.", "Retail volume effect was -€45.00."):
        assert reconcile(wrong)[1], wrong
    assert reconcile(text, {**effects, "error": "failed"})[1]


def test_share_of_gap_has_to_match_the_preceding_component():
    findings = [
        {"columns": ["segment", "price", "orders"], "rows": [["Retail", 48, 82], ["Partner", 71, 18]]},
        {"columns": ["size_effect", "size_pct_of_gap"], "rows": [[45, 65]]},
    ]
    text = "Increasing order size at Retail volume adds €45.00, or 65% of the gap."
    report = {"phases": [{"findings": findings}], "executive_summary": text}
    assert not reconcile_with_tables(report)
    report["executive_summary"] = "Retail accounts for 65% of the gap."
    assert reconcile_with_tables(report)


def test_a_driver_or_reconciled_decomposition_supports_a_contribution():
    effects = {"columns": ["volume_effect", "price_effect", "observed_gap"], "rows": [[45, 72, 117]]}
    prices = {"columns": ["group", "price"], "rows": [["Retail", 48], ["Partner", 71]]}
    text = ("Moving to Partner volume at the Retail price accounts for +$45.00. "
            "A larger ticket at Partner volume accounts for +$72.00.")
    report = {"phases": [{"findings": [prices, effects]}], "executive_summary": text}
    assert reconcile_with_tables(report) == []
    effects["rows"][0][2] = 119
    assert [fix["was"] for fix in reconcile_with_tables(report)] == ["+$72.00"]


def test_component_table_must_reconcile_each_step_to_override_a_baseline():
    steps = {"columns": ["cost_before_usd", "cost_after_usd", "cost_change_usd"],
             "rows": [[100, 145, 45], [145, 217, 72]]}
    prices = {"columns": ["group", "price"], "rows": [["Retail", 48], ["Partner", 71]]}
    text = ("Applying Retail volume first accounts for +$45.00. "
            "Applying Partner prices next accounts for +$72.00.")
    report = {"phases": [{"findings": [prices, steps]}], "executive_summary": text}
    assert not reconcile_with_tables(report)
    steps["rows"][1][1] = 218
    assert [fix["was"] for fix in reconcile_with_tables(report)] == ["+$72.00"]


class _Synth:
    def __init__(self, headline, summary, closing="", conf="MEDIUM", just=""):
        self.headline = headline
        self.executive_summary = summary
        self.closing_summary = closing
        self.attribution_waterfall = []
        self.data_gaps = []
        self.confidence = conf
        self.confidence_justification = just


# ── #36: derivation credit ───────────────────────────────────────────────────

def test_a_percent_change_of_two_evidence_values_is_grounded():
    assert check_grounding(SUMMARY, EVIDENCE) == []


def test_a_share_and_a_delta_are_grounded_too():
    assert check_grounding("July was 126.8% of June.", EVIDENCE) == []          # b/a·100
    assert check_grounding("July added 8,022 visits over June.", EVIDENCE) == []  # b−a
    assert check_grounding("August fell 13.2% from July.", EVIDENCE) == []      # |b−a|/a·100 (13.2)


def test_a_figure_no_arithmetic_reaches_is_still_flagged_and_named_as_a_figure():
    v = check_grounding("Traffic reached 41,500 visits in July 2026, up 26.8% on June.", EVIDENCE)
    assert len(v) == 1
    assert "41,500" in v[0], v[0]
    assert "26.8" not in v[0].split("(in")[0], "the grounded figure must not be listed as missing"
    # the reader sentence names the figure, not the instruction
    assert isinstance(v[0], Violation)
    assert "41,500" in v[0].disclosure and "replace" not in v[0].disclosure


# ── #15: the headline is its own sentence; change verbs are descriptive ───────

def test_descriptive_licence_allows_the_verbs_of_change():
    prose = ("Investigation into July 2026 Traffic Peak in Direkteingabe Channel. " + SUMMARY +
             " Decomposition analysis across device classes and browser types shows no significant "
             "variation, with every segment recording a comparable increase.")
    assert check_claim_type("descriptive", prose) == []


def test_descriptive_licence_still_refuses_an_agent_changing_a_thing():
    v = check_claim_type("descriptive", "The August newsletter increased direct traffic.")
    assert v and "#15" in v[0]
    assert isinstance(v[0], Violation) and "#15" in v[0].disclosure


def test_the_headline_does_not_fuse_with_the_summary():
    # The headline alone is descriptive; the summary alone is descriptive. Joined without a
    # period they used to read as one sentence containing the summary's "increase" with the
    # headline quoted as the culprit.
    synth = _Synth("Investigation into July 2026 Traffic Peak in Direkteingabe Channel", SUMMARY)
    assert run_report_checks(synth, "Why is traffic going up?", EVIDENCE, [], "descriptive") == []


# ── the leak: reader disclosure, never the instruction ───────────────────────

def test_reader_disclosure_carries_no_imperative():
    synth = _Synth("Traffic peaked at 41,500", "Up 26.8% on June.")
    violations = run_report_checks(synth, "Why?", EVIDENCE, [], "descriptive")
    assert violations
    text = reader_disclosure(violations)
    assert text.startswith("Deterministic checks after the repair attempt:")
    assert "41,500" in text and "(#36)" in text
    for forbidden in ("replace each", "Restate", "FULL EVIDENCE", "change nothing"):
        assert forbidden not in text, forbidden
    # the repair instruction is still the string value (what the model retry sees)
    assert "replace each with the evidence's own value" in violations[0]


def test_reader_disclosure_falls_back_to_the_pitfall_number_for_plain_strings():
    assert reader_disclosure(["#36 (x): some legacy instruction — do this"]) == \
        "Deterministic checks after the repair attempt: a deterministic check flagged the summary (#36)."
    assert reader_disclosure([]) == ""


def test_a_change_noun_followed_by_a_verb_is_not_a_transitive_claim():
    # live false positives from the first receipt run: "Traffic Increase Halted by…",
    # "the traffic increase could not be completed"
    for sentence in (
        "Investigation into Direkteingabe Traffic Increase Halted by Database Access Errors.",
        "The investigation into the January 2026 Direkteingabe traffic increase could not be completed.",
        "The increase was broad across segments.",
    ):
        assert check_claim_type("descriptive", sentence) == [], sentence
