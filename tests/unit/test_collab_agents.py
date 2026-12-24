"""Collab agents use the normal ask pipeline and the existing channel audience."""
import asyncio
from uuid import uuid4

import pytest
from fastapi import HTTPException, Request, Response

from pramanyx.agent import collab_analysis
from pramanyx.org.context import current_org_id
from pramanyx.record import collab_agents as agents
from pramanyx.record.mission_review import MissionPost, TeamChannels
from pramanyx.routers import investigations, record

AUTO = dict(id="coworker", name="Coworker", handle="Coworker", purpose="")
RETURNS = dict(id="ret", name="Returns", handle="Returns", purpose="Refunds", bound=True)
OTHER = dict(id="sales", name="Sales", handle="Sales", purpose="Store sales", bound=True)


def team(user="ana", policy="policy", conn="orders"):
    return TeamChannels(conn, (current_org_id(), "shop", "user:" + user, policy), lambda c: True)


def test_agent_dm_bound_to_reader_policy_connection_and_agent():
    room = agents.AgentChat(team(), RETURNS)
    room._write("mission_post", uuid4().hex, dict(sender=room.who, text="Private"), room.subject)
    assert room.discussion()["posts"]
    for other in [agents.AgentChat(t, RETURNS) for t in (team("sam"), team(policy="new"), team(conn="other"))] + [
        agents.AgentChat(team(), AUTO), team()
    ]:
        assert other.scope != room.scope and not other.discussion()["posts"]
    with pytest.raises(HTTPException):
        room.save(MissionPost(kind="message", text="spoof", audience=room.audience))


def test_routing_is_bounded_and_explicit_mentions_skip_inference(monkeypatch):
    roster = [AUTO, RETURNS, OTHER, dict(OTHER, id="global", bound=False)]
    calls = []

    def route(question, options):
        calls.append(options)
        return {"refund": 1, "outside": 3, "either": 0}[question]

    monkeypatch.setattr(agents, "match_purpose", route)
    assert asyncio.run(agents.choose(roster, RETURNS, "sales")) == RETURNS
    assert not calls
    assert asyncio.run(agents.choose(roster, AUTO, "refund")) == RETURNS
    assert calls == [[RETURNS, OTHER]]
    assert asyncio.run(agents.choose([AUTO, RETURNS], AUTO, "either")) == AUTO
    assert asyncio.run(agents.choose([AUTO, RETURNS], AUTO, "refund")) == RETURNS
    assert asyncio.run(agents.choose([AUTO, OTHER], AUTO, "wholesales")) == AUTO
    for question in ("outside", "either", "offline"):
        assert asyncio.run(agents.choose(roster, AUTO, question)) == AUTO


@pytest.fixture
def channel(monkeypatch):
    room = team(conn=uuid4().hex)
    roster = [AUTO, RETURNS]
    monkeypatch.setattr(agents, "match_purpose", lambda *_: 0)
    monkeypatch.setattr(record, "channel_session", lambda *a: (None, None, room))
    monkeypatch.setattr(agents, "directory", lambda c: roster)
    monkeypatch.setattr(investigations, "ask_agent_refusal", lambda req: "")
    monkeypatch.setattr(agents, "require_permission", lambda p: lambda r: None)
    received = []

    async def answer(req, request, org):
        received.append(req)
        return dict(text="Seven items", models=["test"])

    monkeypatch.setattr(agents, "answer", answer)

    def send(**changes):
        params = dict(destination="team", subject=room.subject, target="coworker", audience=room.audience,
                      text="@Coworker Count returns", request_id=uuid4().hex)
        body = agents.Question(**(params | changes))
        return asyncio.run(agents.ask(room.connection, body, Request({"type": "http", "headers": []}), Response()))

    return room, send, received, roster


def test_no_replay_and_only_this_threads_pairs(channel):
    room, send, seen, _ = channel
    key = uuid4().hex
    send(request_id=key)
    send(request_id=key)
    q, reply = room.discussion()["posts"]
    assert reply["reply_to"] == q["id"] == reply["answer_to"]
    assert reply["sender"] == "agent:Coworker" and reply["routed"] and reply["agent"] == "ret"
    assert len(seen) == 1 and seen[0].agent_id == "ret" and seen[0].question == "Count returns"
    send(text="Another thread")
    assert not seen[-1].history
    send(target="ret", text="@Returns What period?", reply_to=q["id"])
    posts = room.discussion()["posts"]
    followup = next(p for p in posts if p.get("question") == "What period?")
    direct = next(p for p in posts if p.get("answer_to") == followup["id"])
    assert direct["sender"] == "agent:Returns" and not direct["routed"]
    assert [t.question for t in seen[-1].history] == ["Count returns"]
    for change in [dict(target="unknown"), dict(reply_to=q["id"], channel="Other"), dict(audience="stale"),
                   dict(request_id=key, text="different")]:
        with pytest.raises(HTTPException):
            send(**change)
    assert len(seen) == 3


def test_legacy_implicit_followups_keep_the_identity_of_the_routed_reply(channel):
    room, send, _, _ = channel
    send()
    root = room.discussion()["posts"][0]["id"]
    send(target="ret", text="What period?", reply_to=root)
    send(target="ret", text="@Returns Check the exclusions.", reply_to=root)
    send(target="ret", text="And last week?", reply_to=root)
    replies = [p for p in room.discussion()["posts"] if p.get("agent")]
    assert [p["sender"] for p in replies] == ["agent:Coworker", "agent:Coworker", "agent:Returns", "agent:Returns"]


def test_changed_agent_or_permission_withholds_result(channel, monkeypatch):
    room, send, seen, roster = channel

    async def revoked(*args):
        roster.remove(RETURNS)
        return {"text": "withheld"}

    monkeypatch.setattr(agents, "answer", revoked)
    with pytest.raises(HTTPException):
        send()
    assert [p["sender"] for p in room.discussion()["posts"]] == [room.who]

    def deny(request):
        raise HTTPException(403, "Denied")

    monkeypatch.setattr(agents, "require_permission", lambda p: deny)
    with pytest.raises(HTTPException) as err:
        send()
    assert err.value.status_code == 403
    assert len(room.discussion()["posts"]) == 1


def test_failed_run_is_visible_but_never_used_as_evidence(channel, monkeypatch):
    room, send, _, _ = channel

    async def offline(*args):
        raise ValueError("sensitive")

    monkeypatch.setattr(agents, "answer", offline)
    send()
    q, reply = room.discussion()["posts"]
    assert reply["failed"] and "sensitive" not in reply["text"]
    assert not agents.history_for([q, reply], q["id"], room.connection, False)



def test_customer_as_actor_is_not_a_group_key(channel):
    room, send, seen, _ = channel
    question = "How many items were sent back by customers across all available months?"
    send(text=question)
    assert room.discussion()["posts"][0]["text"] == question
    assert seen[0].question == "How many items did customers send back overall?"
    for original in ("How many items per customer?", "How many orders by customer?",
                     "How many orders were placed by customer type?", "How many returns by customers in each city?"):
        assert collab_analysis.analysis_question(original) == original
    assert collab_analysis.analysis_question("How many orders were placed by buyers per month?") == (
        "How many orders did buyers place per month?")


def test_count_binding_respects_exact_names_and_scope(monkeypatch):
    from types import SimpleNamespace

    from pramanyx.semantic import metrics

    approved = SimpleNamespace(name="returned_items", label="Returned items", status="approved",
                               connection="shop", schema_name="retail", sql="SELECT COUNT(*) FROM retail.items",
                               time_column="created_at", unit=None)
    catalog = [approved]

    def scoped(connection_id, schema_name):
        assert (connection_id, schema_name) == ("shop", "retail")
        return catalog

    monkeypatch.setattr(metrics, "list_metrics", scoped)
    q = "Use the approved returned item count for last week."
    expected = "Use the approved metric returned_items for last week."
    assert collab_analysis.metric_question(q, "shop", "retail") == expected
    catalog.append(SimpleNamespace(**(vars(approved) | {"schema_name": None})))
    assert collab_analysis.metric_question(q, "shop", "retail") == expected
    catalog[-1].sql += " WHERE refunded"
    assert collab_analysis.metric_question(q, "shop", "retail") == q
    catalog[-1] = SimpleNamespace(name="returned_item_count", label="", status="draft")
    assert collab_analysis.metric_question(q, "shop", "retail") == q


def test_chat_delivery_keeps_the_analysis_and_drops_report_structure(channel):
    from pramanyx.answer import collab

    _, send, seen, _ = channel
    send()
    assert seen[0].surface == collab.SURFACE
    answer = {"text": "Germany and the US tied with 122 orders each.", "details": "Brazil came next with 83.",
              "grid": {"columns": ["country", "n"], "rows": [["Germany", 122], ["USA", 122], ["Brazil", 83]]},
              "warnings": ["Orders before May are missing."]}
    result = collab.compose(answer)
    assert result["text"] == answer["text"] + " " + answer["details"]
    assert not result["details"] and result["grid"] == answer["grid"]
    assert result["warnings"] == answer["warnings"]
    assert not collab.compose(dict(answer, details=answer["text"]))["details"]
    notes = "- **Metric:** Returned items\n- **Scope:** Retail"
    assert collab.compose(dict(answer, details=notes))["details"] == notes


@pytest.mark.parametrize("headline", [
    "I can’t report the count because the approved metric is not available.",
    "The approved returned item count is not available, so I can’t report a total.",
    "I'm unable to verify the number.",
])
def test_unverified_chat_never_reuses_provisional_figures(channel, headline):
    from pramanyx.answer import collab

    room, send, _, _ = channel
    send()
    root = room.discussion()["posts"][0]["id"]
    legacy = dict(sender="agent:Returns", agent="ret", text=headline, details="That’s 10% of 600 items.",
                  receipt="abc", answer_to=root, reply_to=root, grid={"columns": ["count"], "rows": [[60]]})
    room._write("mission_post", uuid4().hex, legacy, room.subject)
    shown = next(p for p in room.discussion()["posts"] if p.get("receipt") == "abc")
    for result in [shown, collab.compose(legacy)]:
        assert result["unverified"] and result["text"] == headline and result["receipt"] == "abc"
        assert not result["grid"] and not result["details"]
        assert not agents.history_for([{"id": root, "ask_connection": "orders"}, result], root, "orders", False)
    assert collab.for_reader({"text": headline}) == {"text": headline}


def test_chat_guards_win_over_a_candidate_and_clarifications_stay_questions():
    from pramanyx.answer import collab

    candidate = dict(text="They returned 60 items.", grid={"rows": [[60]]}, details="Ten percent.")
    for result in [collab.compose(candidate, guards=[{"action": "not_answered"}]),
                   collab.compose(candidate, clarification="Which month did you mean?")]:
        assert result["unverified"] and not result["grid"] and "60" not in result["text"]
    assert result["text"] == "Which month did you mean?"


def test_chat_confirmations_are_grounded_in_the_executed_query(monkeypatch):
    from pramanyx.answer import collab
    from pramanyx.semantic import metrics

    from pramanyx.semantic.execution_plan import bind

    q = "Use the approved metric returned_items."
    sql = "SELECT COUNT(*) AS returned_items FROM retail.items WHERE status = 'Returned'"
    m = metrics.MetricDefinition(name="returned_items", label="Returned items", sql=sql, status="approved")
    monkeypatch.setattr(metrics, "metrics_named_in", lambda *args: [m])
    label = collab_analysis.checked_measure(q, "shop", "retail", sql)
    wrapped = ("SELECT __metric__returned_items AS returned_items FROM "
               "(SELECT COUNT(*) AS __metric__returned_items FROM retail.items AS t0 "
               "WHERE ((t0.status = 'Returned')) LIMIT 1000) AS governed")
    assert label == "Returned items"
    plan = bind(m, "shop", "retail", sql=wrapped).explain()
    assert collab_analysis.checked_measure(q, "shop", "retail", wrapped, plan=plan) == label
    assert not collab_analysis.checked_measure(q, "other", "retail", wrapped, plan=plan)
    assert not collab_analysis.checked_measure(q, "shop", "retail", sql, plan=plan)
    assert not collab_analysis.checked_measure(q, "shop", "retail", wrapped, plan={**plan, "metric": "other"})
    assert collab_analysis.checked_measure(q, "shop", "retail", wrapped) == label
    assert not collab_analysis.checked_measure(q, "shop", "retail", wrapped.replace("Returned", "Cancelled"))
    assert not collab_analysis.checked_measure(q, "shop", "retail", wrapped.replace("SELECT __", "SELECT 2 * __"))
    assert collab_analysis.checked_measure(q, "shop", "retail", sql.replace(" AS returned_items", "")) == label
    assert not collab_analysis.checked_measure(q, "shop", "retail", sql.replace("Returned", "Cancelled"))
    assert not collab_analysis.checked_measure(q, "shop", "retail", sql.replace("retail.", "other."))
    assert not collab_analysis.checked_measure(q, "shop", "retail", "SELECT COUNT(*) FROM retail.items")
    post = dict(text="I counted 60 returns.", grid={"rows": [[60]]})
    assert "approved" in collab.compose(post, measure=label)["text"]
    assert "approved" not in collab.compose(post)["text"]


def test_same_request_resumes_after_cancel_and_serializes_concurrent_retries(channel, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    room, send, seen, _ = channel
    key = uuid4().hex
    original = agents.answer

    async def interrupted(*args):
        raise asyncio.CancelledError()

    monkeypatch.setattr(agents, "answer", interrupted)
    with pytest.raises(asyncio.CancelledError):
        send(request_id=key)
    [question] = room.discussion()["posts"]
    assert question["retry_id"] == key and "request_id" not in question
    started, finish = Event(), Event()

    async def delayed(*args):
        started.set()
        assert await asyncio.to_thread(finish.wait, 5)
        return await original(*args)

    monkeypatch.setattr(agents, "answer", delayed)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(send, request_id=key)
        assert started.wait(5)
        try:
            assert "retry_id" not in room.discussion()["posts"][0]
            with pytest.raises(HTTPException) as conflict:
                send(request_id=key)
            assert conflict.value.status_code == 409
        finally:
            finish.set()
        assert first.result(timeout=5) == {"saved": True}
    assert send(request_id=key) == {"saved": True}
    q, reply = room.discussion()["posts"]
    assert reply["answer_to"] == q["id"] == question["id"] and len(seen) == 1
    assert "retry_id" not in q and "request_id" not in q


@pytest.mark.parametrize("guard", ["not_answered", "withheld the answer", "refused", "blocked"])
def test_guard_veto_removes_mixed_candidate_everywhere(guard):
    from pramanyx.answer import collab

    text = "I can’t verify the official count. The provisional total is 60."
    post = dict(text=text, agent="a", details="60", warnings=["60"], sources=["60"],
                grid={"rows": [[60]]}, receipt="abc", sender="agent:Returns")
    result = collab.compose(post, guards=[dict(action=guard)], clarification="Could it be 60?")
    for visible in (result, collab.for_reader(result), collab.for_reader(post),
                    collab.for_reader(dict(post, unverified=True, text="Provisional sixty."))):
        assert visible["unverified"] and visible["receipt"] == "abc"
        assert "60" not in str(visible) and "sixty" not in str(visible)
        assert not visible["warnings"] and not visible["grid"]
        assert not agents.history_for([visible], "", "orders", True)



def test_chat_uses_one_opening_sentence_and_keeps_supporting_context():
    from pramanyx.answer import collab

    lead = "Customers returned 60 items across all months"
    details = f"{lead}. January accounts for all 60."
    result = collab.compose({"text": lead, "details": details})
    assert result["text"] == lead + "."
    assert result["details"] == "January accounts for all 60."
    old = {"text": lead + " " + details, "agent": "a"}
    assert collab.for_reader(old)["text"] == details
    assert collab.compose({"text": lead, "details": "The rate was 10%."})["text"].endswith("The rate was 10%.")
