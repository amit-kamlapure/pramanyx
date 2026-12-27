"""The daily report that reaches Slack is truthful, led by a sentence, linked back, and posted once (2026-12-08).

Measured on the owner's install, 27 November – 4 December 2026: theLook's daily briefing led every morning with a
"gap" of about −65% — a day one day old, a third recorded, beside days a week old and fully recorded — and then said
the gap was "not evidence of a business decline". 2 December, reported as a gap on the 3rd, settled as the month's
peak. The step's owner had declared ``observation_lag_days: 8``; because the question said "in the last day" the
declaration lost every effect. Each post was one ~120-word paragraph with no first sentence and no way back into the
app, and on 29 November it was posted twice, five minutes apart.

* A declared lag no longer moves the day asked about (2026-11-17: settling never moves the day) — it makes the days
  inside it PROVISIONAL and forbids setting one beside a settled day as a change.
* A step that posts an analysis's summary leads with that analysis's headline.
* The post ends on "Open in Pramanyx" when the install knows its web address.
* One send a day: `tests/unit/test_sent_once.py::test_a_daily_report_is_one_send_a_day_whatever_run_carries_it`.
"""
from __future__ import annotations

from datetime import datetime, timezone

from pramanyx.automations.engine import DEPARTURE_BASIS_KEY, lead_with_headline, open_link
from pramanyx.automations.models import Automation, Condition, Effect
from pramanyx.automations.temporal import like_with_like_line, scheduled_grounding

NOW = datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc)
QUESTION = "What changed in theLook in the last day? Give me the top three findings with the numbers."


def _briefing(**step) -> Automation:
    return Automation(
        id="briefing-1", conn_id="c1", name="The Look - Daily Briefing", timezone="UTC",
        conditions=[Condition(kind="schedule", config={"cron": "0 9 * * *"})],
        effects=[Effect(kind="investigate", alias="step1", config={"question": QUESTION, **step}),
                 Effect(kind="slack_post", alias="send", config={
                     "bot_id": "sb_1", "channel": "#ask", "message": {"$from": "step1.summary"}})])


# ── the declared lag ──────────────────────────────────────────────────────────────

def test_a_declared_lag_makes_the_newest_days_provisional_even_when_the_question_names_a_period():
    a = _briefing(observation_lag_days=8)
    note = scheduled_grounding(a, a.effects[0].config, now=NOW)
    # the days the owner declared unsettled are said to be provisional, from the right day
    assert "figures for days after 2026-11-25 are provisional" in note
    # …and may not be set beside a settled day as a change — the false "gap" of seven mornings
    assert "Compare like with like" in note
    assert "NOT a change in the business" in note
    assert "State a change only between periods that have both settled (on or before 2026-11-25)" in note
    # the day asked about is still the day observed: nothing tells the run to look 8 days back instead
    assert "If the question names no period, observe 2026-11-25" in note


def test_without_a_declared_or_learned_lag_nothing_is_called_provisional():
    a = _briefing()
    note = scheduled_grounding(a, a.effects[0].config, now=NOW)
    assert "provisional" not in note and "Compare like with like" not in note
    assert like_with_like_line(1, "UTC", NOW) == "" and like_with_like_line(0, "UTC", NOW) == ""


def test_the_longer_of_the_declared_and_the_learned_lag_is_the_one_said():
    a = _briefing(observation_lag_days=3)
    note = scheduled_grounding(a, a.effects[0].config, now=NOW, learned_lag=10)
    assert "figures for days after 2026-11-23 are provisional" in note          # the learned 10 days
    b = _briefing()                                                              # no declaration: the learned lag alone
    assert "figures for days after 2026-11-28 are provisional" in scheduled_grounding(
        b, b.effects[0].config, now=NOW, learned_lag=5)


def test_every_scheduled_report_is_told_to_open_with_one_sentence():
    a = _briefing()
    assert "Open with ONE sentence that states the most important finding with its figure" in scheduled_grounding(
        a, a.effects[0].config, now=NOW)


def test_an_automation_with_no_schedule_keeps_a_byte_identical_prompt():
    a = _briefing(observation_lag_days=8).model_copy(update={"conditions": [Condition(kind="webhook", config={})]})
    assert scheduled_grounding(a, a.effects[0].config, now=NOW) == ""


# ── the headline leads ────────────────────────────────────────────────────────────

CONTEXT = {"step1": {"answer": "Revenue was $94,989 on December 2.", "summary": "A paragraph of figures."}}


def test_a_post_of_an_analysis_summary_leads_with_its_headline():
    send = _briefing().effects[1]
    bound = lead_with_headline(send, {"message": "A paragraph of figures."}, CONTEXT)
    assert bound["headline"] == "Revenue was $94,989 on December 2."
    # and the text the step posts is the headline, then the summary
    from pramanyx.automations.engine import slack_message_text
    text = slack_message_text(send.model_copy(update={"config": {**send.config, **bound}}), _briefing())
    assert text == "Revenue was $94,989 on December 2.\n\nA paragraph of figures."


def test_a_message_a_person_wrote_or_a_headline_they_bound_is_left_alone():
    send = _briefing().effects[1]
    typed = send.model_copy(update={"config": {**send.config, "message": "Good morning."}})
    assert "headline" not in lead_with_headline(typed, {"message": "Good morning."}, CONTEXT)
    own = send.model_copy(update={"config": {**send.config, "headline": {"$from": "step1.answer"}}})
    assert lead_with_headline(own, {"message": "m", "headline": "theirs"}, CONTEXT)["headline"] == "theirs"
    answer = send.model_copy(update={"config": {**send.config, "message": {"$from": "step1.answer"}}})
    assert "headline" not in lead_with_headline(answer, {"message": "m"}, CONTEXT)
    # an analysis that produced no headline adds none
    assert "headline" not in lead_with_headline(send, {"message": "m"}, {"step1": {"summary": "m"}})


# ── the way back ──────────────────────────────────────────────────────────────────

def test_open_in_pramanyx_points_at_the_report_else_the_automation_and_never_guesses_a_host(monkeypatch):
    a = _briefing()
    monkeypatch.delenv("PRAMANYX_WEB_URL", raising=False)
    assert open_link({"analyses": ["inv-9"]}, a) == ""
    monkeypatch.setenv("PRAMANYX_WEB_URL", "http://localhost:3000/")
    assert open_link({"analyses": ["inv-9", "inv-10"]}, a) == "http://localhost:3000/report/inv-9"
    assert open_link({"analyses": []}, a) == "http://localhost:3000/automations?conn=c1&focus=briefing-1"


def test_the_post_ends_on_the_link_and_the_gate_still_judges_the_words_alone(monkeypatch):
    """The link is added AFTER the departure gate: the gate judges the report's words, and the link is not a number
    or a claim for it to weigh."""
    from pramanyx.automations import engine
    from pramanyx.slackbots import store as bots
    from pramanyx.slackbots.models import SlackBot

    bots.save_bot(SlackBot(id="sb_link", name="linker", bot_token="xoxb-t", app_token="xapp-t", signing_secret="s"))
    posted: list[str] = []
    judged: list[str] = []

    def fake_post(token, channel, text, thread_ts=None, *, delivery_key="", departure_id="", before_send):
        posted.append(text)
        return True, {"ts": "1.0", "channel": channel}
    monkeypatch.setattr("pramanyx.slackbots.post.post_as_bot", fake_post)
    monkeypatch.setattr(engine, "_gate_departure", lambda effect, automation, *, kind, text, target: judged.append(text))
    monkeypatch.setattr(engine, "_attach_chart", lambda *a, **k: None)
    try:
        effect = Effect(kind="slack_post", config={"bot_id": "sb_link", "channel": "#ask", "message": "Revenue was $94,989.",
                                                   engine.OPEN_LINK_KEY: "http://localhost:3000/report/inv-9",
                                                   DEPARTURE_BASIS_KEY: {"analyses": ["inv-9"]}})
        out = engine._dispatch_slack_post(effect, _briefing())
        assert out.status == "executed", out.message
        assert posted == ["Revenue was $94,989.\n\n<http://localhost:3000/report/inv-9|Open in Pramanyx>"]
        assert judged == ["Revenue was $94,989."]
        # with no web address known, the words post as they are
        posted.clear()
        bare = effect.model_copy(update={"config": {**effect.config, engine.OPEN_LINK_KEY: ""}})
        engine._dispatch_slack_post(bare, _briefing())
        assert posted == ["Revenue was $94,989."]
    finally:
        bots.delete_bot("sb_link")
