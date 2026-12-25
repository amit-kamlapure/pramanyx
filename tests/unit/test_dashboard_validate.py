"""Arc CT, CT-2 (ROADMAP §3.50) — the dashboard's validator: accepted whole or refused whole.

Every refusal below is asserted by a token of ITS OWN sentence. ``accepted is False`` alone
proves nothing: a spec refused for a different reason than the one under test would pass as
proof of a rule that never ran.

The premise spec is the web's own fixture (``web/lib/dashboards/premise.fixture.json``), so the
browser's tests and these are held to the same spec.
"""
from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import pytest

from pramanyx.dashboards import validate as V

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "web" / "lib" / "dashboards" / "premise.fixture.json"
CARDS = {"c7f3a001", "c91b2002"}

needs_rules = pytest.mark.skipif(
    shutil.which("node") is None or not V._BUNDLE.exists(),
    reason="the dashboard's rules need node + validate.bundle.mjs")


@pytest.fixture
def premise() -> dict:
    return json.loads(FIXTURE.read_text())


def said(verdict: V.SpecVerdict) -> str:
    return "\n".join(verdict.sentences)


# ── the premise ───────────────────────────────────────────────────────────────

@needs_rules
def test_the_premise_is_accepted_and_names_the_cards_it_places(premise):
    verdict = V.check_spec(premise, known_cards=CARDS)
    assert verdict.status == V.ACCEPTED, said(verdict)
    assert verdict.accepted is True
    assert verdict.sentences == ()
    assert verdict.cards == ("c7f3a001", "c91b2002")
    assert verdict.as_dict() == {"status": "accepted", "accepted": True, "sentences": [],
                                 "cards": ["c7f3a001", "c91b2002"]}


# ── what only the platform knows ──────────────────────────────────────────────

@needs_rules
def test_the_server_holds_a_dashboards_datasets_and_the_one_each_chart_is_built_on(premise):
    """2026-11-19: a dashboard's charts are built on its datasets, and a change to a dataset reaches each chart on it."""
    premise["datasets"] = {"orders": {"label": "Orders", "sql": "SELECT * FROM shop.orders", "table": "shop.orders"}}
    premise["elements"]["card-net"]["props"]["dataset"] = "orders"
    assert V.check_spec(premise, known_cards=CARDS).status == V.ACCEPTED
    premise["elements"]["card-net"]["props"]["dataset"] = "returns"
    refused = V.check_spec(premise, known_cards=CARDS)
    assert refused.status == V.REFUSED and 'built on the dataset "returns", which the dashboard does not hold' in said(refused)


@needs_rules
def test_a_card_this_canvas_does_not_hold_is_refused_by_name(premise):
    verdict = V.check_spec(premise, known_cards={"c7f3a001"})
    assert verdict.status == V.REFUSED
    assert verdict.cards == ()
    assert 'places the card "c91b2002", which is not a card of this dashboard' in said(verdict)
    assert "c7f3a001" not in said(verdict)          # the card it does hold is not named


@needs_rules
def test_a_condition_may_not_read_the_status_of_a_card_outside_the_canvas(premise):
    premise["elements"]["card-net"]["visible"] = {"$state": "/cards/feedbeef/status", "eq": "over"}
    verdict = V.check_spec(premise, known_cards=CARDS)
    assert verdict.status == V.REFUSED
    assert said(verdict) == ('A condition reads the status of the card "feedbeef", '
                             'which is not a card of this dashboard.')


@needs_rules
@pytest.mark.parametrize("title,figure", [
    ("Revenue up 12%", "12%"),
    ("Returns over 1,200 a week", "1,200"),
    ("Net revenue $2.4M", "$2.4M"),
    # A range's unit is its lower end's too, and a percentage may be written as a word. The
    # receipt's third run found "11-12%" read as "12%".
    ("Returns near 11-12%", "11-12%"),
    ("Returns between 11 and 12%", "11 and 12%"),
    ("Orders 1.2-1.5M a year", "1.2-1.5M"),
    ("Returns up 12 percent", "12 percent"),
])
def test_a_title_that_states_a_figure_is_refused(premise, title, figure):
    premise["elements"]["sec-headline"]["props"]["title"] = title
    verdict = V.check_spec(premise, known_cards=CARDS)
    assert verdict.status == V.REFUSED
    assert f'The title of "sec-headline" reads "{title}", which states a figure ({figure})' in said(verdict)
    assert "a figure belongs to a card" in said(verdict)


@needs_rules
@pytest.mark.parametrize("title", ["Top 6 categories", "Returns in 2026", "Week 3", "Headline", "Weeks 2-3"])
def test_a_rank_a_year_and_a_small_count_are_not_figures(premise, title):
    """The numerals law exempts them at the departure gate; a title is held to the same law."""
    premise["elements"]["sec-headline"]["props"]["title"] = title
    verdict = V.check_spec(premise, known_cards=CARDS)
    assert verdict.status == V.ACCEPTED, said(verdict)


@needs_rules
@pytest.mark.parametrize("title", ["Revenue up 12%", "Top 1000 accounts", "Store 4521"])
def test_a_persons_own_title_is_their_own_word(premise, title):
    """The law is for text a model wrote. A person's title is said in their name — and a
    canvas called "Store 4521" is a canvas's name, not a claim about the data."""
    premise["elements"]["sec-headline"]["props"]["title"] = title
    assert V.check_spec(premise, known_cards=CARDS, model_written=False).status == V.ACCEPTED
    refused = V.check_spec(premise, known_cards=CARDS, model_written=True)
    assert refused.status == V.REFUSED and "states a figure" in said(refused)
    assert V.check_spec(premise, known_cards=CARDS).status == V.REFUSED      # unsaid is strict


@needs_rules
def test_whoever_wrote_it_a_card_outside_the_canvas_is_refused(premise):
    verdict = V.check_spec(premise, known_cards={"c7f3a001"}, model_written=False)
    assert verdict.status == V.REFUSED and 'places the card "c91b2002"' in said(verdict)


@needs_rules
def test_every_reason_is_said_not_only_the_first(premise):
    premise["elements"]["tab-watches"]["props"]["label"] = "Up 40%"
    verdict = V.check_spec(premise, known_cards=set())
    text = said(verdict)
    assert 'places the card "c7f3a001"' in text
    assert 'places the card "c91b2002"' in text
    assert 'reads the status of the card "c7f3a001"' in text
    assert 'The label of "tab-watches" reads "Up 40%"' in text


# ── what the spec says on its own, through the web's rules ────────────────────

@needs_rules
@pytest.mark.parametrize("field,value,token", [
    ("watch", {"/tab": {"action": "x"}}, "A dashboard runs nothing without a click"),
    ("on", {"press": {"action": "x"}}, "A dashboard defines no action of its own"),
    ("repeat", {"statePath": "/cards"}, "places each card by its id"),
])
def test_what_a_spec_may_not_carry(premise, field, value, token):
    premise["elements"]["card-rate"][field] = value
    verdict = V.check_spec(premise, known_cards=CARDS)
    assert verdict.status == V.REFUSED
    assert token in said(verdict)
    assert f'"card-rate" carries "{field}"' in said(verdict)


@needs_rules
def test_a_spec_cannot_seed_a_status_the_host_is_to_say(premise):
    premise["state"] = {"tab": "overview", "cards": {"c7f3a001": {"status": "over"}}}
    verdict = V.check_spec(premise, known_cards=CARDS)
    assert verdict.status == V.REFUSED
    assert "every card's status are the host's to say" in said(verdict)


@needs_rules
def test_a_figure_typed_into_a_card_is_refused(premise):
    premise["elements"]["card-net"]["props"] = {"card": "c91b2002", "value": "8.1M"}
    verdict = V.check_spec(premise, known_cards=CARDS)
    assert verdict.status == V.REFUSED
    assert '"card-net" has a problem with its props' in said(verdict)


@needs_rules
@pytest.mark.parametrize("spec", [None, 7, "spec", [], {}, {"root": "c"}])
def test_what_is_not_a_spec_is_refused(spec):
    verdict = V.check_spec(spec, known_cards=CARDS)
    assert verdict.status == V.REFUSED
    assert 'A dashboard spec is an object with a "root"' in said(verdict)


def test_a_spec_that_is_not_json_is_refused_before_anything_runs(premise):
    premise["elements"]["card-net"]["props"]["card"] = {"a", "set"}
    verdict = V.check_spec(premise, known_cards=CARDS)
    assert verdict.status == V.REFUSED
    assert said(verdict).startswith("The spec is not JSON")


# ── the vocabulary has one home ───────────────────────────────────────────────

@needs_rules
def test_the_server_reads_the_vocabulary_the_web_declares():
    vocab = V.vocabulary()
    assert vocab["version"] == 26                # 26: report configuration; 25: linked elements; 24: a canvas's named queries and a view of one (Arc CA, queries and events); 23: a custom app placed as a piece (Arc CA, one canvas); 22: a metric grouped by any dimension (the metric-views plan's M2); 21: datasets and the one a chart is built on; 17: column looks and kept colours; 16: a placed card's own look; 15: the period as a piece; 14: free placement (x, y); 3: the ontology's pieces (Arc OC-4); 4: a dashboard from an object; 5: sizes one grade at a time (Arc AP-1); 6: the wiring (AP-2, AP-3); 7: the structure and the picker's pieces (AP-4); 8: variables (AP-8); 9: sets read whole (AP-8b); 10: yes-no, lists, sums, queries (AP-8c); 11: a Question (PENDING 54); 12: a breakdown
    assert vocab["components"] == ["Cockpit", "Tabs", "Tab", "Section", "Card", "Note", "Image",
                                   "ProcessBoard", "ObjectTable", "ObjectDetail", "ActionButton",
                                   "ObjectFilters", "ObjectFigure", "ObjectChart", "ObjectBreakdown", "MetricBreakdown", "ActionButtons",
                                   "ObjectList", "ObjectMap", "ObjectTimeline", "ChooseOne", "ObjectSearch", "Drawer", "Question", "QueryFilters", "ScenarioInputs", "AddRow", "Period", "GlobalFilters", "GlobalFilter", "CustomApp", "QueryView",
                                   "ScenarioCompare", "MetricsLedger", "ReportView"]
    # the server's own lists of pieces are the web's, read from it — a piece the web adds is checked here or refused
    from pramanyx.dashboards import app_pieces, pieces, questions
    # every piece is the ontology's (or the picker's) or a person's Question (PENDING 54), each held to its own rules
    # ... and the period, the dashboard's own (v15): it reads nothing of the ontology, a file or a question
    # ... and a custom app placed as a piece (Arc CA, one canvas): bound to one of the person's own apps, not the ontology
    assert list(pieces.PIECES) + [questions.KIND] + list(pieces.FILE_PIECES) + ["Period", "GlobalFilters", "GlobalFilter"] \
        + [pieces.APP_PIECE, pieces.QUERY_PIECE, pieces.SCENARIO_PIECE, pieces.LEDGER_PIECE, pieces.REPORT_PIECE] == vocab["components"][7:]
    assert list(app_pieces.PIECES) == vocab["components"][-18:-12]
    assert vocab["sizes"] == ["small", "wide", "tall", "large", "full", "hero"]
    assert vocab["range_statuses"] == ["standing", "final", "provisional", "to_date"]
    assert vocab["card_statuses"] == ["within", "over", "unmeasured", "withheld"]


@needs_rules
def test_the_server_holds_a_section_on_the_grid_to_the_same_rules(premise):
    """Arc AP-1 — sizes one grade at a time: the server keeps a section on the grid only when each element says its w
    and h within what its kind may take — the browser's own rule, run here from the same file."""
    gridded = copy.deepcopy(premise)
    gridded["elements"]["sec-headline"]["props"] = {"title": "Headline", "grid": 12}
    for key, (w, h) in {"alert-rate": (3, 4), "card-rate": (3, 4), "card-net": (6, 6)}.items():
        gridded["elements"][key]["props"].update({"w": w, "h": h})
    verdict = V.check_spec(gridded, known_cards=CARDS)
    assert verdict.status == V.ACCEPTED, said(verdict)

    too_wide = copy.deepcopy(gridded)
    too_wide["elements"]["card-net"]["props"]["h"] = 17          # a card is at most 16 rows
    refused = V.check_spec(too_wide, known_cards=CARDS)
    assert refused.status == V.REFUSED
    assert 'The card "card-net" takes 6 × 17. A Card takes 2 to 12 columns and 2 to 16 rows' in said(refused)

    unsaid = copy.deepcopy(gridded)
    del unsaid["elements"]["card-rate"]["props"]["w"]
    assert 'does not say its w' in said(V.check_spec(unsaid, known_cards=CARDS))


@needs_rules
def test_a_cards_tones_are_the_answer_vocabularys_tones():
    """One scale of tones, not two: a dashboard card and an answer part mean the same by "bad"."""
    from pramanyx.agent.present_tool import TONES
    assert set(V.vocabulary()["tones"]) == set(TONES)


# ── the gate fails closed ─────────────────────────────────────────────────────

def _never_accepted(verdict: V.SpecVerdict, token: str) -> None:
    assert verdict.status == V.NOT_CHECKED
    assert verdict.accepted is False
    assert verdict.cards == ()
    assert token in said(verdict)
    assert "Nothing is accepted unchecked" in said(verdict)


def test_no_node_is_not_checked_never_accepted(premise, monkeypatch):
    monkeypatch.setattr(V, "_node_bin", lambda: None)
    _never_accepted(V.check_spec(premise, known_cards=CARDS), "node was not found")
    assert V.vocabulary() is None


def test_a_node_that_cannot_start_is_not_checked(premise, monkeypatch):
    monkeypatch.setenv("PRAMANYX_NODE_BIN", "/nonexistent/node")
    _never_accepted(V.check_spec(premise, known_cards=CARDS), "FileNotFoundError")


def test_a_missing_bundle_is_not_checked_and_says_how_to_build_it(premise, monkeypatch, tmp_path):
    monkeypatch.setattr(V, "_BUNDLE", tmp_path / "validate.bundle.mjs")
    _never_accepted(V.check_spec(premise, known_cards=CARDS), "npm run build:dashboard-validate")


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
@pytest.mark.parametrize("script,token", [
    ("process.exit(3)", "the rules exited with 3"),
    ("process.stdout.write('not json')", "JSONDecodeError"),
    ("process.stdout.write('[1,2]')", "something that is not an object"),
    ("process.stdout.write('{\"issues\": []}')", "answered without a verdict"),
    ("process.stdout.write('{\"valid\": \"yes\", \"issues\": []}')", "answered without a verdict"),
])
def test_rules_that_misbehave_are_not_checked(premise, monkeypatch, tmp_path, script, token):
    """A broken bundle must never read as a spec that passed — including one that answers
    with something truthy where the verdict belongs."""
    bundle = tmp_path / "validate.bundle.mjs"
    bundle.write_text(script)
    monkeypatch.setattr(V, "_BUNDLE", bundle)
    _never_accepted(V.check_spec(premise, known_cards=CARDS), token)


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_rules_that_hang_are_not_checked(premise, monkeypatch, tmp_path):
    bundle = tmp_path / "validate.bundle.mjs"
    bundle.write_text("setTimeout(() => {}, 60000)")
    monkeypatch.setattr(V, "_BUNDLE", bundle)
    monkeypatch.setattr(V, "_TIMEOUT_S", 1)
    _never_accepted(V.check_spec(premise, known_cards=CARDS), "TimeoutExpired")


# ── against the card store ────────────────────────────────────────────────────

@needs_rules
def test_the_card_store_is_asked_for_the_persons_cards_and_the_connections(premise, monkeypatch):
    from pramanyx.dashboards.home import Home
    from pramanyx.cards import store
    from pramanyx.cards.models import StoredCard

    asked = []

    def list_cards(connection_id=None, scope=None, scope_ref=None):
        asked.append((connection_id, scope, scope_ref))
        return [StoredCard(id="c7f3a001", scope=scope, scope_ref=scope_ref)] if scope == "user" else []

    monkeypatch.setattr(store, "list_cards", list_cards)

    home = Home("thelook", "u1", "returns")
    verdict = V.check_spec_for_home(copy.deepcopy(premise), home)
    assert sorted(asked) == [("thelook", "connection", "thelook"), ("thelook", "user", "u1")]
    assert verdict.status == V.REFUSED
    assert 'places the card "c91b2002"' in said(verdict)

    # A card the same proposal is about to create counts as held.
    verdict = V.check_spec_for_home(premise, home, also_known=["c91b2002"])
    assert verdict.status == V.ACCEPTED, said(verdict)


# ── a placed card's own look (v16) ────────────────────────────────────────────

@needs_rules
def test_a_placed_card_may_carry_its_own_title_description_and_number_look(premise):
    props = premise["elements"]["card-net"]["props"]
    props.update(title="Net revenue, this quarter", show_title=True, description="After returns.",
                 number={"decimals": 1, "compact": True, "negatives": "parens"})
    verdict = V.check_spec(premise, known_cards=CARDS, model_written=False)
    assert verdict.status == V.ACCEPTED, said(verdict)


@needs_rules
@pytest.mark.parametrize("number", [{"decimals": 3}, {"compact": "yes"}, {"negatives": "red"}, {"currency": "EUR"}])
def test_a_number_look_outside_its_words_is_refused(premise, number):
    premise["elements"]["card-net"]["props"]["number"] = number
    assert V.check_spec(premise, known_cards=CARDS, model_written=False).status == V.REFUSED


@needs_rules
def test_a_models_title_or_description_on_a_card_is_held_to_the_numerals_law(premise):
    props = premise["elements"]["card-net"]["props"]
    props["description"] = "Up 12% on last month"
    assert V.check_spec(premise, known_cards=CARDS, model_written=False).status == V.ACCEPTED   # a person's own words
    refused = V.check_spec(premise, known_cards=CARDS, model_written=True)
    assert refused.status == V.REFUSED and "states a figure" in said(refused)


# ── a table's number columns and a value's colour on every card (v17) ─────────

@needs_rules
def test_a_card_may_draw_its_number_columns_and_the_dashboard_keep_a_values_colour(premise):
    premise["elements"]["card-net"]["props"]["columns_look"] = {"revenue": "bar", "margin": "scale"}
    premise["elements"][premise["root"]]["props"]["colors"] = {"channel": {"Email": 2, "Search": 5}}
    verdict = V.check_spec(premise, known_cards=CARDS, model_written=False)
    assert verdict.status == V.ACCEPTED, said(verdict)


@needs_rules
@pytest.mark.parametrize("where,value", [
    ("columns_look", {"revenue": "sparkline"}),
    ("colors", {"channel": {"Email": 7}}),
    ("colors", {"channel": {"Email": "#ff0000"}}),
])
def test_a_column_look_or_kept_colour_outside_its_words_is_refused(premise, where, value):
    key = "card-net" if where == "columns_look" else premise["root"]
    premise["elements"][key]["props"][where] = value
    assert V.check_spec(premise, known_cards=CARDS, model_written=False).status == V.REFUSED


# ── a filter of multiple values offered as a dropdown (the user, 2026-11-19) ──────────────────

def _with_filter(premise: dict, **props) -> dict:
    spec = copy.deepcopy(premise)
    root = spec["root"]
    spec["elements"]["global-filters"] = {"type": "GlobalFilters", "props": {}, "children": ["f-type"]}
    spec["elements"]["f-type"] = {"type": "GlobalFilter", "children": [],
                                  "props": {"title": "Type", "kind": "multi", "table": "titles", "column": "type", **props}}
    spec["elements"][root]["children"] = ["global-filters", *spec["elements"][root]["children"]]
    return spec


@needs_rules
def test_multiple_values_may_be_offered_as_a_dropdown_and_nothing_else(premise):
    assert V.check_spec(_with_filter(premise, show="dropdown"), known_cards=CARDS).accepted, "a dropdown filter is accepted"
    assert V.check_spec(_with_filter(premise, show="list"), known_cards=CARDS).accepted
    refused = V.check_spec(_with_filter(premise, show="cloud"), known_cards=CARDS)
    assert refused.accepted is False and "show" in said(refused)
