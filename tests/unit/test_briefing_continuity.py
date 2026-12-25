from datetime import date, timedelta

from pramanyx.briefing import continuity as C, ranges
from pramanyx.briefing.guide import Reader

reader = Reader(group_id="sales", name="Sales", watches="Revenue")


def add(store, preset, start, last, group="sales"):
    key = f"range:{preset}:{start}..{last}"
    store[f"lux:retail#{key}@sales"] = {
        "composed": True, "reader": {"group_id": group},
        "period": {"key": key, "start": start, "end": str(date.fromisoformat(last) + timedelta(days=1)),
                   "measured": [{"id": "gmv", "current": 10}]},
        "floor": ["gmv"], "blocks": [{"type": "lead", "title": "Earlier headline"},
                                      {"type": "decision", "text": "Investigate returns"}],
    }


def run(store, preset, today, fiscal=1):
    spec, _ = ranges.resolve_range(preset, today=date.fromisoformat(today), fiscal_start_month=fiscal)
    return C.history("lux:retail", spec, reader, {"gmv"}, lookup=store.get)


def test_daily_peer_is_yesterday_not_the_comparison_weekday():
    store = {}
    add(store, "yesterday", "2026-12-23", "2026-12-23")
    add(store, "yesterday", "2026-12-17", "2026-12-17")
    h = run(store, "yesterday", "2026-12-25")
    assert h["covered_days"] == 0 and h["available"] == 1
    assert h["issues"][0]["previous"] and h["issues"][0]["start"] == "2026-12-23"


def test_week_rejects_wrong_team_partial_ranges_and_machine_fallback():
    store = {}
    add(store, "custom", "2026-12-17", "2026-12-17")
    add(store, "yesterday", "2026-12-16", "2026-12-16", group="finance")
    add(store, "yesterday", "2026-12-18", "2026-12-18")
    list(store.values())[-1]["drawn_by_code"] = "budget"
    add(store, "yesterday", "2026-12-19", "2026-12-19")
    list(store.values())[-1]["period"]["under_way"] = True
    add(store, "yesterday", "2026-12-20", "2026-12-20")
    list(store.values())[-1]["period"]["measured"][0]["id"] = "private"
    h = run(store, "last_week", "2026-12-25")
    assert h["covered_days"] == 1 and h["days"] == 7
    assert h["issues"][0]["proposal"] == "Investigate returns"


def test_month_does_not_double_count_or_import_days_from_adjacent_months():
    store = {}
    add(store, "last_week", "2026-10-26", "2026-11-01")
    add(store, "custom", "2026-11-09", "2026-11-15")
    add(store, "yesterday", "2026-11-09", "2026-11-09")
    add(store, "yesterday", "2026-11-01", "2026-11-01")
    h = run(store, "last_month", "2026-12-25")
    assert h["covered_days"] == 8 and h["available"] == 2
    assert h["exceptions_by_issue_count"] == {"gmv": 2}


def test_fiscal_year_prefers_months_and_fills_uncovered_dates_only():
    store = {}
    add(store, "custom", "2026-03-01", "2026-03-31")
    add(store, "last_week", "2026-03-09", "2026-03-15")
    add(store, "yesterday", "2026-02-14", "2026-02-14")
    h = run(store, "last_year", "2026-12-25", 4)
    assert h["days"] == 365 and h["covered_days"] == 32
    assert {i["period"] for i in h["issues"]} == {"month", "day"}


def test_team_leads_are_a_job_title_but_a_second_causal_claim_is_still_blocked():
    from pramanyx.briefing.edition import held_sentences
    assert not held_sentences("Will Sales ask the web and app channel leads to check order capture?", [])
    assert held_sentences("Ask the web and app channel leads to review why pricing leads to fewer orders.", [])
    assert held_sentences("Will Sales ask the web and app channel leads to check 743 orders?", [])
    assert held_sentences("Ask if a reduction in sales leads to losses.", [])
    assert not held_sentences("Should Sales assign channel leads to review orders?", [])
    assert held_sentences("Assign team leads to check whether pricing leads to fewer orders.", [])
    assert held_sentences("A higher price leads to fewer orders.", [])
    assert held_sentences("Assign team leads to review 243 orders.", [])


def test_only_explicit_published_team_remit_from_the_right_workspace_is_shared(monkeypatch):
    from types import SimpleNamespace
    from pramanyx.rbac import profiles
    from pramanyx.workspace import store
    role = profiles.Profile(name="Sales", sections=[], workspace="lux", briefing_group="sales",
                            responsibilities="Review channel performance", users=["private@example.org"],
                            focus=["Booked GMV"], authority="Adjust the sales plan")
    records = {
        "right": {"published": role, "retired": False},
        "wrong": {"published": role.model_copy(update={"priority": 100, "workspace": "other",
                                                        "responsibilities": "other team"}), "retired": False},
        "draft": {"published": None, "retired": False, "draft": role},
    }
    monkeypatch.setattr(profiles, "load_profiles", lambda db, org: records)
    monkeypatch.setattr(profiles, "database", lambda: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(store, "workspace_for_connection", lambda conn: "lux")
    guide = SimpleNamespace(checks=[SimpleNamespace(id="gmv", label="Booked GMV")])
    result = C.role_reader("warehouse", guide, reader)
    assert result.check_ids == ["gmv"]
    assert role.authority in result.watches and role.responsibilities in result.watches
    assert "private" not in result.watches and "other team" not in result.watches
    records["right"]["retired"] = True
    assert C.role_reader("warehouse", guide, reader) == reader


def test_singular_role_and_adjective_do_not_suppress_a_business_question():
    from pramanyx.briefing.edition import held_sentences
    assert not held_sentences("Should we ask the returns lead to review refunds?", [])
    assert not held_sentences("The difference comes from lower basket size.", [])
    assert not held_sentences("The gap reflects lower basket size.", [])
    assert held_sentences("Discounts lower basket size.", [])
    assert held_sentences("Changes lead to fewer orders.", [])


def test_each_segment_in_a_compound_comparison_must_hold_its_own_figures():
    from pramanyx.briefing.compose.spec import _bound, allowed_numbers
    from pramanyx.briefing.compose.sources import Source
    src = Source(id="refunds", label="Refunds", kind="breakdown", columns=["reason", "value"],
                 rows=[["not_as_expected", 1750], ["size_fit", 2230]])
    pool = allowed_numbers({src.id: src})
    good = "Not_as_expected refunds were €1,750 while size_fit was €2,230."
    bad = "Not_as_expected refunds were €2,230 and size_fit was €1,750."
    assert not _bound(good, good, src, pool)
    assert _bound(bad, bad, src, pool)
