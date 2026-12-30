"""Three things one answer said wrong at once (theLook, 2026-12-10, "How many order items were returned in November 2026?"):

* its sentence was the coder's remark with "was <n>." put on it — "November's returned order item count includes
  provisional figures. was 916." — where the platform, stating the figure itself, should have said "916 order items were
  returned in November 2026." and said the provisional days as their own caveat;
* the semantic check called ``status = 'Returned'`` "not part of" the definition of returned, though the question asked
  for returned items, and its repair spent the answer's time;
* "Completed in 177ms" stood over "Answered at the time limit (170 s of 120 s)": the page timed the replay it joined,
  not the run.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from datetime import date

import pytest

from tests.unit.test_object_actions import CONN, _Borrowed, db, graph  # noqa: F401 — fixtures by name
from tests.unit.test_object_security_live_receipts import _NoModel

RETURNED_Q = "How many order items were returned in November 2026?"
GARBLED = "November’s returned order item count includes provisional figures."
FALSE_CAVEAT = ("The query includes a filter on status = 'Returned' which is not part of the business definition of "
                "'returned' (defined by returned_at).")


# ── the sentence the platform states ─────────────────────────────────────────────────────────────────────────────

def test_a_count_is_stated_in_the_questions_own_words_and_a_sentence_is_never_a_subject():
    from pramanyx.routers.investigations import _figure_sentence, _question_sentence
    assert _figure_sentence(GARBLED, ["count"], [["916"]], question=RETURNED_Q) == \
        "916 order items were returned in November 2026."
    # with no question to say it in, the remark is still not the subject: "… figures. was 916." is never written
    said = _figure_sentence(GARBLED, ["count"], [["916"]])
    assert "provisional" not in said and ". was" not in said and said == "Count was 916."
    assert _question_sentence("How many orders were cancelled in October 2026?", "1,203") == \
        "1,203 orders were cancelled in October 2026."
    assert _question_sentence("how many customers are there?", "40") == "", "'… are there.' is not a sentence"
    assert _question_sentence(RETURNED_Q, "1") == "", "a plural question does not agree with one"
    assert _question_sentence("What was revenue in November?", "10") == ""
    # a caption still names what is counted
    assert _figure_sentence("count orders", ["count"], [[12]]) == "There were 12 orders."
    assert _figure_sentence("Returned items", ["v"], [[60]]) == "Returned items came to 60."
    assert _figure_sentence("Net sales", ["v"], [[1234.56]]) == "Net sales came to 1,234.56."


def test_the_provisional_days_are_said_as_their_own_caveat_only_when_the_period_reaches_them():
    from pramanyx.kernel.clock import provisional_caveat, provisional_line, provisional_since
    from datetime import datetime, timezone
    now = datetime(2026, 12, 10, 6, tzinfo=timezone.utc)
    since = provisional_since(29, "UTC", now)
    assert since == date(2026, 11, 11)
    said = provisional_caveat(date(2026, 11, 30), 29, "UTC", now)
    assert said.startswith("Figures for days after 2026-11-11 are provisional") and "29 days" in said
    assert provisional_caveat(date(2026, 10, 31), 29, "UTC", now) == "", "October ended settled"
    assert provisional_caveat(date(2026, 11, 30), 1, "UTC", now) == "", "a source whose days settle the day after"
    assert provisional_caveat(None, 29, "UTC", now) == ""
    assert "2026-11-11" in provisional_line(29, "UTC", now), "the prompt's line reads the same day"


# ── the semantic check and the question's own conditions ─────────────────────────────────────────────────────────

SQL = ("SELECT COUNT(*) AS count FROM order_items AS t0 WHERE (t0.status = 'Returned') "
       "AND t0.returned_at >= TIMESTAMP '2026-10-31 18:30:00+00' AND t0.returned_at < TIMESTAMP '2026-11-30 18:30:00+00'")


def test_a_condition_the_question_names_is_the_questions():
    from pramanyx.answer.part_of_whole import conditions_named
    [(col, vals, written)] = conditions_named(SQL, RETURNED_Q, "bigquery")
    assert col == "status" and vals == ["Returned"] and "'Returned'" in written
    assert conditions_named(SQL, "How many order items were not returned in November 2026?", "bigquery") == [], \
        "a value named to leave it out is not asked for"
    assert conditions_named(SQL, "How many order items were shipped in November 2026?", "bigquery") == []
    assert conditions_named("not sql at all ((", RETURNED_Q) == []


class _Judge:
    """The semantic check's model: says what it is scripted to, and keeps the prompt it was given."""
    model = "stub"

    def __init__(self, issues: list[str], fix: str = ""):
        self.issues, self.fix, self.prompts = issues, fix, []

    def complete(self, *, system, user, response_model, **_):
        self.prompts.append(user)
        return response_model(valid=not self.issues, issues=self.issues, suggested_fix=self.fix)


def _inspect(monkeypatch, judge, question=RETURNED_Q):
    from pramanyx.sql import inspect as I
    monkeypatch.setattr(I, "get_provider", lambda role="narrator": judge)
    return I.inspect(question, SQL, ["count"], [["916"]], dialect="bigquery")


def test_the_check_is_told_the_questions_conditions_and_an_objection_to_one_is_not_a_finding(monkeypatch):
    judge = _Judge([FALSE_CAVEAT], fix="Remove the status = 'Returned' filter and count by returned_at alone.")
    got = _inspect(monkeypatch, judge)
    assert got.valid and got.issues == [] and got.suggested_fix == ""
    assert "CONDITIONS THE QUESTION ITSELF ASKS FOR" in judge.prompts[0] and "'Returned'" in judge.prompts[0]


def test_a_real_finding_beside_it_still_stands(monkeypatch):
    real = "It counts order items by when they were created, not when they were returned."
    got = _inspect(monkeypatch, _Judge([FALSE_CAVEAT, real], fix="Count by returned_at."))
    assert not got.valid and got.issues == [real] and got.suggested_fix == "Count by returned_at."


def test_a_question_that_does_not_ask_for_the_value_keeps_the_finding(monkeypatch):
    judge = _Judge([FALSE_CAVEAT])
    got = _inspect(monkeypatch, judge, question="How many order items were there in November 2026?")
    assert not got.valid and got.issues == [FALSE_CAVEAT]
    assert "CONDITIONS THE QUESTION ITSELF ASKS FOR" not in judge.prompts[0]


# ── through the answer core, as the app asks it ──────────────────────────────────────────────────────────────────

CANCELLED_Q = "How many orders were cancelled in November 2024?"
CANCELLED_SQL = ("SELECT COUNT(*) AS count FROM ecommerce.orders WHERE status = 'cancelled' "
                 "AND order_date >= DATE '2024-11-01' AND order_date < DATE '2024-12-01'")


class _CoderThatRemarks:
    """The coder writes the statement and a remark for its headline (as the fallback model did); the narrator is not
    there to write the sentence (every other call is refused, as a provider out of time or quota is)."""
    model = "stub"

    def complete(self, *a, **k):
        raise _NoModel("no model is called in tests")

    def complete_streaming(self, *a, system="", user="", response_model=None, **k):
        from pramanyx.routers.investigations import _ChatAnswer
        if response_model is not _ChatAnswer:
            raise _NoModel("the narrator is not there")
        return _ChatAnswer(sql=CANCELLED_SQL, headline="November’s cancelled order count includes provisional figures.")


@pytest.fixture
def answer(db, graph, monkeypatch):  # noqa: F811
    monkeypatch.setattr("pramanyx.db.connection.open_connection_for", lambda conn, *a, **k: _Borrowed(db))
    monkeypatch.setattr("pramanyx.db.connection.open_connection_for_with_schema", lambda *a, **k: _Borrowed(db))
    monkeypatch.setattr("pramanyx.routers.investigations.write_answer_receipt", lambda **kw: {})
    monkeypatch.setattr("pramanyx.routers.ontology.served_ontology_graph", lambda conn, schema=None: graph)
    monkeypatch.setattr("pramanyx.llm.provider.get_provider", lambda role="coder", *a, **k: _CoderThatRemarks())
    # the source keeps revising its last 29 days, and today is 2024-12-10: November's last days are provisional
    monkeypatch.setattr("pramanyx.agent.sql_context.learned_settle_days", lambda conn: 29)
    monkeypatch.setattr("pramanyx.kernel.clock.today_for", lambda clock="", now=None: date(2024, 12, 10))

    def run(question):
        from pramanyx.routers.investigations import _answer_core
        frames: list = []
        _answer_core(question, f"{CONN}-sentence-{uuid.uuid4().hex[:6]}", [], skip_clarify=True,
                     emit=lambda kind, payload: frames.append((kind, payload)))
        return frames
    return run


def _shown(frames, question):
    from pramanyx.answer.envelope import EnvelopeFolder
    folder = EnvelopeFolder(question=question, connection_id=CONN)
    for kind, payload in frames:
        folder.feed(kind, payload)
    return folder.finish()


def test_the_answer_is_a_clean_sentence_with_the_provisional_days_beside_it(answer):
    frames = answer(CANCELLED_Q)
    rows = [p for k, p in frames if k == "rows"]
    n = f"{int(str(rows[-1]['rows'][0][0])):,}"
    env = _shown(frames, CANCELLED_Q)
    assert env.headline == f"{n} orders were cancelled in November 2024.", env.headline
    assert "provisional" not in env.headline
    assert any(c.startswith("Figures for days after 2024-11-11 are provisional") for c in env.caveats), env.caveats


# ── the run's time, as the server measured it ────────────────────────────────────────────────────────────────────

def test_the_stream_says_the_runs_own_time_with_its_envelope_and_files_the_same(monkeypatch):
    from pramanyx.routers.investigations import stream_with_envelope
    from tests.unit.test_answer_envelope import _sse, converse_frames

    filed: list[dict] = []
    monkeypatch.setattr("pramanyx.db.history.attach_envelope", lambda inv_id, env, **kw: filed.append(kw) or True)
    monkeypatch.setattr("pramanyx.routers.investigations._remember_answer", lambda inv_id: None)

    async def body():
        for frame in converse_frames():
            yield _sse(frame)
        await asyncio.sleep(0.05)

    async def run():
        return [e async for e in stream_with_envelope(body(), question="what leads revenue?", conn_id="c1")]

    out = asyncio.run(run())
    [env] = [json.loads(e[6:]) for e in out if e.startswith("data: ") and '"envelope"' in e and '"took_ms"' in e]
    [kept] = filed
    assert env["took_ms"] >= 50 and env["took_ms"] == kept["took_ms"], "the screen and the row say one number"


def test_a_ranking_sentence_counts_its_rows_in_plain_english():
    # theLook, "What was net revenue by category in Q3 2026?" on the scratch copy (2026-12-10): "… of 26 categorys."
    from pramanyx.routers.investigations import _figure_sentence, _plural
    said = _figure_sentence("", ["category", "net_revenue"], [["Jeans", "94715.2"], ["Swim", "100.0"]])
    assert said.endswith("of 2 categories."), said
    assert [_plural(w) for w in ("category", "day", "box", "status", "order_item")] == \
        ["categories", "days", "boxes", "status", "order items"]


def test_period_labels_are_not_figures_and_empty_notes_are_not_measures():
    from pramanyx.routers.investigations import _figure_sentence, _ground_headline, _narrated_title
    columns = ["account_count", "q4_revenue", "data_note"]
    rows = [[62, 4105.15, None]]
    title = "62 accounts present in Q4 but absent in Q3 generated 4105.15 in Q4 revenue."
    assert _ground_headline(title, columns, rows) == title
    assert _narrated_title(title, columns, rows) == title
    assert _ground_headline(title.replace("62", "63"), columns, rows) != title
    assert _ground_headline(title.replace("4105.15", "4105.16"), columns, rows) != title
    assert _figure_sentence("", columns, rows) == "Q4 revenue was 4,105.15."


def test_money_cell_never_gets_both_its_currency_code_and_sign():
    from pramanyx.routers.investigations import sign_money
    assert sign_money("Sales reached EUR 1,450.70.", ["sales"], [["1450.70"]],
                      {"sales": "currency:EUR"}) == "Sales reached €1,450.70."
    assert sign_money("Sales reached GBP £54.", ["sales"], [["54"]],
                      {"sales": "currency:GBP"}) == "Sales reached £54."
