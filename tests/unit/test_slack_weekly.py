"""No network, deployed credentials or shared state. Reopen a real on-disk ledger."""
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from pramanyx.slackbots import trading as t
from pramanyx.slackbots import weekly as w

START = w.Event(action="start", team="T1234", user="U1234", channel="D1234", ts="1700000000.1234")
TS = "1700000001.2345"


def test_measure(monkeypatch):
    calls = []

    def read(conn, schema, name, window, filters, group, daily):
        if group:
            return dict(rows=[["Email","Japan",1]],notes=[])
        req = SimpleNamespace(metric=name, start=str(window[0]), end=str(window[1]), grain="day" if daily else None)
        calls.append((req.metric, req.start, req.end, req.grain))
        if req.grain:
            rows = [[str(date(2026, 12, 7) + timedelta(days=i)), i] for i in range(14)]
            return dict(notes=[], rows=rows[::-1])
        value = {t.CONVERSION_METRIC: ".023", t.MARGIN: "52.2"}[req.metric] if req.start == "2026-12-14" else 0
        return dict(notes=[], rows=[[value]])

    monkeypatch.setattr(t, "read", read)
    end = t.period_end(None, date(2026, 12, 26))
    data = t.measure("conn", "schema", end)
    assert (t.REVENUE, "2026-12-07", "2026-12-21", "day") in calls
    assert sorted(c for c in calls if not c[3]) == sorted([(m, start, stop, None) for start, stop in [
        ("2026-12-14", "2026-12-21"), ("2026-12-07", "2026-12-14")] for m in (t.MARGIN, t.CONVERSION_METRIC)])
    assert [k["value"] for k in data["kpis"]] == ["$70.00", "52.20%", "2.30%"]
    assert [k["change"] for k in data["kpis"]] == ["+233.3%", "+52.20 pp", "+2.30 pp"]
    assert "Sunday" in data["insight"]
    with pytest.raises(ValueError):
        t.period_end(end, end)
    monkeypatch.setattr(t, "read", lambda *_: dict(rows=[],notes=[]))
    with pytest.raises(ValueError, match="Incomplete"):
        t.measure("conn", "schema", end)


@pytest.fixture
def dm(tmp_path, monkeypatch):
    from cryptography.fernet import Fernet
    from pramanyx import secretvault
    cipher = Fernet(Fernet.generate_key())
    monkeypatch.setattr(secretvault, "vault_cipher", lambda **kw: cipher)
    path = tmp_path / "ledger.sqlite"
    bot = SimpleNamespace(enabled=True, bot_token="test", team_id=START.team, bot_user_id="UBOT",
                          owner="", workspace_id="", connection_id="c", agent_id="agent")
    agent = SimpleNamespace(enabled=True, connection_id="c", schema_scope="thelook", id="agent",
                            workspace_id="", config_rev="v1")
    state = SimpleNamespace(ledger=w.Ledger(path), messages=[], actor="operator", bot=bot, agent=agent,
                            links=[dict(provider="slack", external_id=START.user, linked_at="then")],
                            workspace=SimpleNamespace(connection_ids=["c"]), org="default", version=1,
                            channel=START.channel, path=path, reads=[])
    monkeypatch.setattr(w.Ledger, "default", staticmethod(lambda: state.ledger))
    monkeypatch.setattr(w, "person_now", lambda: state.actor)
    monkeypatch.setattr(w, "local_operator", lambda: "operator")
    monkeypatch.setattr(w, "require_identity_enabled", lambda: False)
    monkeypatch.setattr(w, "links_for_user", lambda _: state.links)
    monkeypatch.setattr(w.store, "get_bot_decrypted", lambda _: bot)
    monkeypatch.setattr(w, "get_agent", lambda _: agent)
    monkeypatch.setattr(w, "get_workspace", lambda _: state.workspace)
    monkeypatch.setattr(w, "current_org_id", lambda: state.org)
    monkeypatch.setattr(w, "get_connection_org", lambda _: "default")
    monkeypatch.setattr(w, "activate_agent", lambda _: None)
    monkeypatch.setattr(w, "result_cache_tenancy", lambda: "initial")
    monkeypatch.setattr(w, "release_agent", lambda _: None)
    monkeypatch.setattr(t, "definitions", lambda *_: {m: {"version": state.version} for m in t.METRICS})
    monkeypatch.setattr(t, "native_chart", lambda *_: None)
    monkeypatch.setattr(t, "private_chart", lambda *_: "F123")

    def measure(conn, schema, end, settings, options):
        state.reads.append(end)
        return dict(start=str(end - timedelta(days=6)), end=str(end), read_at="now", insight="Measured peak",
                    kpis=[dict(metric=t.REVENUE, label="Revenue", value="$30.00", change="+2%")],
                    prior="prior", prior_end="prior_end", notes=[], daily=[[str(end), 30]], breakdown=[], settings=settings,
                    options={"channel":["Search"],"country":["France"]})

    def send(token, method, **body):
        if method == "conversations.open":
            return {"channel": {"id": state.channel}}
        state.messages.append((method, body))
        return {"channel": START.channel, "ts": TS}

    monkeypatch.setattr(w, "slack", send)
    monkeypatch.setattr(t, "measure", measure)
    return state


def start(dm):
    w.run("bot", START)
    method, body = dm.messages[0]
    assert method == "chat.postMessage" and body["channel"] == START.channel
    block = body["blocks"][-1]
    card = block["block_id"].split(".")[1]
    assert block["elements"][-1]["url"].endswith(f"/weekly/{card}?revision=1&workspace=default")
    assert all("$30" not in str(action) for action in block["elements"])
    assert "Measured peak" not in str(dm.ledger.kv_get(w.CARDS, card))
    return START.model_copy(update=dict(action="refresh", revision=1, card=card, ts=TS))


def test_restart_duplicate_refresh_previous_date(dm):
    click = start(dm)
    dm.ledger = w.Ledger(dm.path)
    w.run("bot", START)
    assert w.open_card(click.card, 1)["insight"] == "Measured peak"
    w.run("bot", click)
    w.run("bot", click)
    with pytest.raises(HTTPException) as err:
        w.open_card(click.card, 1)
    assert err.value.status_code == 409
    w.run("bot", click.model_copy(update=dict(action="previous", revision=2)))
    selected = dm.reads[0] - timedelta(days=2)
    w.run("bot", click.model_copy(update=dict(action="date", selected=selected, revision=3)))
    assert dm.reads == [dm.reads[0], dm.reads[0], dm.reads[0] - t.WEEK, selected]
    assert len(dm.messages) == 4
    assert all(m == "chat.update" and b["ts"] == TS for m, b in dm.messages[1:])
    assert w.open_card(click.card, 4)["end"] == str(selected)


@pytest.mark.parametrize("change", ["link", "actor", "bot", "connection", "org", "schema", "metric", "policy", "expired"])
def test_fail_closed(dm, change, monkeypatch):
    click = start(dm)
    if change == "link":
        dm.links[0]["linked_at"] = "again"
    elif change == "actor":
        dm.actor = "other"
    elif change == "bot":
        dm.bot.enabled = False
    elif change == "connection":
        dm.workspace.connection_ids.clear()
    elif change == "org":
        dm.org = "elsewhere"
    elif change == "schema":
        dm.agent.schema_scope = "another"
    elif change == "metric":
        dm.version = 2
    elif change == "policy":
        monkeypatch.setattr(w, "result_cache_tenancy", lambda: "revoked")
    else:
        monkeypatch.setattr(w, "time", SimpleNamespace(monotonic=w.time.monotonic, time=lambda: 1e12))
    with pytest.raises(HTTPException):
        w.run("bot", click)
    with pytest.raises(HTTPException):
        w.open_card(click.card, 1)
    assert len(dm.messages) == 1


def test_other_user_wrong_message_and_shared_channel(dm):
    click = start(dm)
    dm.links.append(dict(provider="slack", external_id="U9999", linked_at="then"))
    for key, value in [("user", "U9999"), ("channel", "D9999"), ("team", "T9999"), ("ts", START.ts)]:
        with pytest.raises(HTTPException):
            w.run("bot", click.model_copy(update={key: value}))
    with pytest.raises(ValidationError):
        w.Event(**{**START.model_dump(exclude_unset=True), "channel": "C1234"})
    assert len(dm.reads) == 1


def test_busy_failure_and_retry(dm, monkeypatch):
    click = start(dm)
    original = t.measure

    def race(*args):
        w.run("bot", click)
        raise ValueError("missing coverage")

    monkeypatch.setattr(t, "measure", race)
    with pytest.raises(ValueError, match="coverage"):
        w.run("bot", click)
    assert w.open_card(click.card, 1)["revision"] == 1
    monkeypatch.setattr(t, "measure", original)
    monkeypatch.setattr(t, "private_chart", lambda *_: 1 / 0)
    w.run("bot", click.model_copy(update={"action": "previous"}))
    assert len(dm.messages) == 2
    assert all(b["type"] != "image" for b in dm.messages[1][1]["blocks"])


def test_revoked_during_read(dm, monkeypatch):
    click = start(dm)
    original = t.measure

    def revoke(*args):
        dm.links.clear()
        return original(*args)

    monkeypatch.setattr(t, "measure", revoke)
    with pytest.raises(HTTPException):
        w.run("bot", click)
    assert len(dm.messages) == 1


def test_private_upload_never_shares_to_a_channel(monkeypatch):
    import io
    import json
    from contextlib import nullcontext

    from pramanyx.govern import outbound
    from pramanyx.slackbots import post
    requests = []

    def respond(request, timeout):
        requests.append(request)
        if len(requests) == 1:
            return io.BytesIO(b'{"ok":true,"file_id":"F123","upload_url":"https://upload.invalid/test"}')
        return io.BytesIO(b'{"ok":true}')

    monkeypatch.setattr(outbound, "external_call", lambda *a, **k: nullcontext())
    monkeypatch.setattr(post.urllib.request, "urlopen", respond)
    args = dict(filename="weekly.png", data=b"PNG", private=True)
    assert not post.upload_file("test", "C123", **args)[0]
    assert not requests
    assert post.upload_file("test", "", **args) == (True, {"file_id": "F123"})
    assert len(requests) == 3
    assert not requests[1].has_header("Authorization")
    assert json.loads(requests[2].data) == {"files": [{"id": "F123", "title": "weekly.png"}]}


def test_action_in_flight_cannot_publish_after_losing_lease(dm, monkeypatch):
    click = start(dm)
    clock = w.time.time()
    original = t.measure

    def delayed(*args):
        monkeypatch.setattr(t, "measure", original)
        monkeypatch.setattr(w, "time", SimpleNamespace(monotonic=w.time.monotonic, time=lambda: clock + w.LEASE + 1))
        w.run("bot", click.model_copy(update={"action": "previous"}))
        return original(*args)

    monkeypatch.setattr(t, "measure", delayed)
    w.run("bot", click)
    assert len(dm.messages) == 2
    assert w.open_card(click.card, 2)["end"] == str(dm.reads[0] - t.WEEK)


def test_chart_processing_refusal_retries_only_after_a_definite_rejection(dm, monkeypatch):
    send = w.slack
    tries = []

    def reject(token, method, **body):
        if method == "chat.postMessage":
            tries.append(any(block["type"] == "image" for block in body["blocks"]))
            if tries[-1]:
                raise w.SlackRefusal("invalid_blocks")
        return send(token, method, **body)

    monkeypatch.setattr(w, "slack", reject)
    monkeypatch.setattr(w, "time", SimpleNamespace(monotonic=w.time.monotonic, time=w.time.time, sleep=lambda _: None))
    start(dm)
    assert tries == [True, True, False]
    assert len(dm.messages) == 1


def test_wrong_page_workspace_never_reopens(dm, monkeypatch):
    click = start(dm)
    monkeypatch.setattr(w, "current_workspace_id", lambda: "elsewhere")
    with pytest.raises(HTTPException):
        w.open_card(click.card, 1)


def test_period_selection_and_comparisons():
    data = {"end": "2024-03-31", "settings": t.DEFAULT.copy()}
    end, chosen = t.selection(data, "begin", "", date(2024, 3, 18))
    assert chosen["days"] == 14
    assert t.windows(end, dict(chosen, compare="month")) == [
        (date(2024, 3, 18), date(2024, 4, 1)), (date(2024, 2, 16), date(2024, 3, 1))]
    assert t.windows(date(2024, 2, 29), dict(chosen, compare="year"))[1][1] == date(2023, 3, 1)
    assert t.selection(dict(data, settings=chosen), "previous", "", None)[0] == date(2024, 3, 17)
    for start in (date(2024, 2, 29), date(2024, 4, 1)):
        with pytest.raises(ValueError):
            t.selection(data, "begin", "", start)


def test_customer_filters_are_server_bound_and_margin_never_runs(dm):
    click = start(dm)
    data = w.open_card(click.card, 1)
    assert "options" not in data
    data["options"] = {"channel": ["Search"], "country": ["France"]}
    end, chosen = t.selection(data, "channel", "0", None)
    assert chosen["channel"] == "Search"
    with pytest.raises(ValueError):
        t.selection(data, "channel", "Search", None)
    queries = t._queries(end, chosen, data["options"])
    assert all(name != t.MARGIN for name, *_ in queries.values())
    assert all(args[2] == {"channel": "Search"} for args in queries.values())
    assert t.path(t.CONVERSION_METRIC, "channel") == "event_to_user.traffic_source"
    assert t.path(t.REVENUE, "channel") == "order_item_to_user.traffic_source"
    with pytest.raises(ValueError):
        t.selection(data, "metric", t.MARGIN, None)


def test_anomaly_and_swing_use_saved_baseline():
    values = [7, 8, 9, 10, 11, 12, 13, 10, 10, 10, 100, 10, 10, 10]
    data = dict(daily=[[str(date(2026, 12, 1) + i*t.DAY), v] for i, v in enumerate(values)],
                start="2026-12-08", prior="2026-12-01", settings=t.DEFAULT,
                kpis=[dict(metric=t.REVENUE)])
    t.answer(data, "anomaly", 7)
    assert data["answer"]["revision"] == 7
    assert "2026-12-11" in data["answer"]["text"]
    t.answer(data, "swing", 8)
    assert "90.00" in data["answer"]["text"]
    data["daily"] = data["daily"][1:]
    t.answer(data, "anomaly", 9)
    assert "seven" in data["answer"]["text"]


def test_filtered_summary_handles_missing_days_and_rates():
    end = date(2026, 12, 14)
    settings = dict(t.DEFAULT, channel="Search", metric=t.CONVERSION_METRIC, drill="country")
    def result(rows):
        return dict(rows=rows, notes=[])
    data = t.summarize({
        "revenue": result([["2026-12-01", 10], ["2026-12-14", 12]]),
        t.CONVERSION_METRIC+"0": result([[0.66]]), t.CONVERSION_METRIC+"1": result([[0.55]]),
        "drill0": result([["France", 0.6], ["UK", 0.8]]),
        "drill1": result([["France", 0.5], ["Japan", 0.5]]),
    }, end, settings, {"channel":["Search"], "country":["France", "UK", "Japan"]})
    assert data["kpis"][-1]["change"] == "+11.00 pp"
    assert data["daily"][1][1] is None and t.WITHHELD in data["notes"]
    assert [row["label"] for row in data["breakdown"]] == ["UK", "France", "Japan"]
    assert data["breakdown"][-1]["value"] == "—"
    assert t.chart(data)["rows"] == [["Comparison",55],["Selected",66]]
    data["expanded"] = True
    blocks = t.compose(data, "a"*32, 3, "https://example.org")["blocks"]
    controls = [block for block in blocks if block["type"] == "actions"]
    assert len({b["block_id"] for b in controls}) == len(controls)
    assert all(len(b["elements"]) <= 5 for b in controls)


def test_bad_control_preserves_last_read(dm):
    click = start(dm)
    original = w.open_card(click.card, 1)
    with pytest.raises(ValueError):
        w.run("bot", click.model_copy(update={"action": "channel", "value": "999"}))
    assert w.open_card(click.card, 1) == original
    assert len(dm.reads) == 1


def test_native_chart_and_toggling_controls_without_reads(dm, monkeypatch):
    native = {"type": "data_visualization", "title": "Revenue"}
    monkeypatch.setattr(t, "native_chart", lambda *_: native)
    monkeypatch.setattr(t, "private_chart", lambda *_: pytest.fail("unexpected file upload"))
    click = start(dm)
    blocks = dm.messages[-1][1]["blocks"]
    assert blocks[3] == native and "datepicker" not in str(blocks)
    for revision in (1, 2):
        dm.ledger = w.Ledger(dm.path)
        w.run("bot", click.model_copy(update={"action": "explore", "revision": revision}))
        blocks = dm.messages[-1][1]["blocks"]
        assert ("datepicker" in str(blocks)) == (revision == 1)
        assert blocks[3] == native
    assert len(dm.reads) == 1


def test_native_rejection_uses_private_image(dm, monkeypatch):
    send = w.slack
    monkeypatch.setattr(t, "native_chart", lambda *_: {"type": "data_visualization"})

    def reject(token, method, **body):
        if any(b["type"] == "data_visualization" for b in body.get("blocks", [])):
            raise w.SlackRefusal("invalid_blocks")
        return send(token, method, **body)

    monkeypatch.setattr(w, "slack", reject)
    start(dm)
    assert dm.messages[0][1]["blocks"][3]["slack_file"]["id"] == "F123"
    assert len(dm.reads) == 1



@pytest.fixture
def continuity(dm, monkeypatch):
    from pramanyx.record import collab_agents
    from pramanyx.record.mission_review import TeamChannels
    from pramanyx.routers import record
    from pramanyx.slackbots import continuity as bridge

    def team():
        return TeamChannels("c", ("default", "default", "local:operator", "policy"), lambda _: True)

    agent = dict(id="agent", name="Analyst", handle="Analyst", purpose="test")
    monkeypatch.setattr(record, "channel_session", lambda *args: (None, None, team()))
    monkeypatch.setattr(bridge, "current_workspace_id", lambda: "default")
    monkeypatch.setattr(bridge, "require_permission", lambda perm: lambda req: None)
    monkeypatch.setattr(collab_agents, "directory", lambda _: [agent])
    dm.thread = lambda: collab_agents.AgentChat(record.channel_session()[2], agent)
    dm.turn = dict(status="complete", org_id="default", connection_id="c", agent_id="agent",
                   asked_by="operator", session_id="slack:" + START.channel + ":", question="Revenue by country?",
                   completed_at="now", report={"envelope": dict(headline="France led.", body="Measured.",
                       grid=dict(columns=["country", "revenue"], rows=[["France", 12], ["UK", 4]]),
                       chart={"chart_type":"bar"}, provenance={"investigation_id":"bbbbbbbb"})})
    monkeypatch.setattr(bridge, "get_investigation", lambda _: dm.turn)
    return bridge


def test_private_briefing_resume_after_restart(dm, continuity):
    click = start(dm)
    button = dm.messages[0][1]["blocks"][-1]["elements"][0]
    token = button["value"].split(".")[0]
    assert button["url"].endswith("slack=" + token)
    with pytest.raises(HTTPException) as exc:
        continuity.resume(token, None, None)
    assert exc.value.status_code == 425
    action = continuity.Click(**click.model_dump(include={"team","channel","user","ts"}), value=button["value"])
    continuity.approve("bot", action)
    opened = continuity.resume(token, None, None)
    dm.ledger = w.Ledger(dm.path)
    assert continuity.resume(token, None, None) == opened
    posts = dm.thread().discussion()["posts"]
    assert len(posts) == 2 and posts[0]["id"] == opened["root"]
    assert posts[1]["origin"]["revision"] == 1 and posts[1]["grid"]["rows"][0][1] == 30
    assert "options" not in str(posts)
    assert len(dm.reads) == 1
    w.run("bot", click)
    with pytest.raises(HTTPException):
        continuity.approve("bot", action)


def test_breakdown_shares_only_reviewed_cells_and_scope(dm, continuity):
    from uuid import uuid4
    from pramanyx.routers import record

    click = start(dm)
    value = dm.messages[0][1]["blocks"][-1]["elements"][0]["value"]
    event = click.model_dump(include={"team", "channel", "user", "ts"})
    continuity.approve("bot", continuity.Click(**event, value=value))
    root = continuity.resume(value.split(".")[0], None, None)["root"]
    room = dm.thread()
    original = room.discussion()["posts"][1]
    question = room._write("mission_post", uuid4().hex, dict(
        sender=room.who, channel="General", ask_connection="c", text="Private question", reply_to=root,
        point=dict(source=original["id"], row=1, baseline=0, column=1)), room.subject)
    grid = dict(columns=["Acquisition channel", "2026-12-20", "2026-12-19", "Change (USD)"],
                rows=[["Search", 9, 7, 2]])
    answer = room._write("mission_post", uuid4().hex, dict(
        sender="agent:Analyst", channel="General", agent="agent", answer_to=question, reply_to=root,
        text="Private explanation", method="breakdown", grid=grid, sql="SELECT secret"), room.subject)
    team = record.channel_session()[2]
    body = continuity.Share(agent="agent", audience=team.audience, answer=answer, mode="snapshot",
                            destination=team.discussion()["channels"][0]["id"], note="Check")
    review = continuity.share("c", body, None, None)
    assert not team.discussion()["posts"]
    snapshot = review["preview"]["shared"]["snapshot"]
    assert snapshot["rows"] == grid["rows"] and snapshot["figures"] == []
    assert snapshot["scope"] == original["origin"]["question"]
    assert snapshot["versions"] == original["origin"]["versions"]
    body.confirm = review["digest"]
    continuity.share("c", body, None, None)
    post, = team.discussion()["posts"]
    assert post["shared"]["snapshot"] == snapshot
    assert all(item not in str(post) for item in ("Private", "SELECT secret", question, answer, root))


def test_private_ordinary_answer_cannot_cross_sessions(dm, continuity):
    from pramanyx.record.collab_agents import history_for
    event = START.model_dump(include={"team","channel","user","ts"})
    body = continuity.Offer(**event, answer="bbbbbbbb")
    dm.turn["asked_by"] = "slack:someoneelse"
    with pytest.raises(HTTPException):
        continuity.offer("bot", body)
    dm.turn["asked_by"] = "slack:" + START.user.lower()
    continuity.offer("bot", body)
    continuity.offer("bot", body)
    assert len(dm.messages) == 1
    value = dm.messages[-1][1]["blocks"][0]["elements"][0]["value"]
    token = value.split(".")[0]
    click = continuity.Click(**event, value=value)
    continuity.approve("bot", click)
    dm.turn["session_id"] = "slack:DOTHER:"
    with pytest.raises(HTTPException):
        continuity.resume(token, None, None)
    assert not dm.thread().discussion()["posts"]
    dm.turn["session_id"] = "slack:" + START.channel + ":"
    opened = continuity.resume(token, None, None)
    posts = dm.thread().discussion()["posts"]
    assert history_for(posts, "", "c", True) == []
    assert history_for(posts, opened["root"], "c", True)[0]["key_rows"][0] == ["France",12]
    dm.links.clear()
    with pytest.raises(HTTPException):
        continuity.resume(token, None, None)


def test_duplicate_offers_preserve_the_delivered_button(dm, continuity, monkeypatch):
    monkeypatch.setattr(w, "LIMIT", 2)
    event = START.model_dump(include={"team", "channel", "user", "ts"})
    body = continuity.Offer(**event, answer="bbbbbbbb")
    for _ in range(3):
        continuity.offer("bot", body)
    (_, message), = dm.messages
    value = message["blocks"][0]["elements"][0]["value"]
    continuity.approve("bot", continuity.Click(**event, value=value))
    link = value.split(".")[0]
    assert continuity.resume(link, None, None) == continuity.resume(link, None, None)
    assert len(dm.thread().discussion()["posts"]) == 2


@pytest.mark.parametrize("failure", [w.SlackRefusal, TimeoutError])
def test_private_button_retry_only_after_definite_refusal(dm, continuity, monkeypatch, failure):
    event = START.model_dump(include={"team", "channel", "user", "ts"})
    body = continuity.Offer(**event, answer="bbbbbbbb")
    send = w.slack
    attempts = []

    def fail_once(token, method, **payload):
        if method == "chat.postMessage":
            attempts.append(payload["blocks"][0]["elements"][0]["value"])
            if len(attempts) == 1:
                raise failure("synthetic delivery failure")
        return send(token, method, **payload)

    monkeypatch.setattr(w, "slack", fail_once)
    with pytest.raises(failure):
        continuity.offer("bot", body)
    continuity.offer("bot", body)
    assert len(attempts) == (2 if failure is w.SlackRefusal else 1)
    if failure is w.SlackRefusal:
        with pytest.raises(HTTPException) as refused:
            continuity.approve("bot", continuity.Click(**event, value=attempts[0]))
        assert refused.value.status_code == 403
    continuity.approve("bot", continuity.Click(**event, value=attempts[-1]))


def test_failed_private_receipt_write_allows_a_retry(dm, continuity, monkeypatch):
    event = START.model_dump(include={"team", "channel", "user", "ts"})
    body = continuity.Offer(**event, answer="bbbbbbbb")

    def unavailable(*args, **kwargs):
        raise OSError("synthetic receipt write failure")

    with monkeypatch.context() as patch:
        patch.setattr(dm.ledger, "kv_put", unavailable)
        with pytest.raises(OSError):
            continuity.offer("bot", body)
    assert not dm.messages
    continuity.offer("bot", body)
    assert len(dm.messages) == 1


@pytest.mark.parametrize("mode", ["link", "snapshot"])
@pytest.mark.parametrize("partial", [False, True])
def test_reviewed_share_is_exact_private_and_retry_safe(dm, continuity, mode, partial):
    from pramanyx.routers import record
    dm.turn["report"]["envelope"]["gaps"] = "Missing private_returns_table" if partial else ""
    notice = "Incomplete result. Some requested data could not be included."
    event = START.model_dump(include={"team", "channel", "user", "ts"})
    continuity.offer("bot", continuity.Offer(**event, answer="bbbbbbbb"))
    value = dm.messages[-1][1]["blocks"][0]["elements"][0]["value"]
    continuity.approve("bot", continuity.Click(**event, value=value))
    opened = continuity.resume(value.split(".")[0], None, None)
    team = record.channel_session()[2]
    answer = next(p for p in dm.thread().discussion()["posts"] if p.get("origin"))
    body = continuity.Share(agent="agent", audience=team.audience, answer=answer["id"],
                            mode=mode, destination=team.discussion()["channels"][0]["id"], note="Discuss here")
    review = continuity.share("c", body, None, None)
    assert not team.discussion()["posts"]
    assert continuity.UNKNOWN_COVERAGE not in str(review)
    assert "private_returns_table" not in str(review)
    body.confirm = review["digest"]
    for field, changed in [("note", "changed"), ("audience", "other"), ("answer", opened["root"]),
                           ("destination", "unknown"), ("mode", "snapshot" if mode == "link" else "link")]:
        with pytest.raises(HTTPException):
            continuity.share("c", body.model_copy(update={field: changed}), None, None)
    assert not team.discussion()["posts"]
    result = continuity.share("c", body, None, None)
    dm.ledger = w.Ledger(dm.path)
    assert continuity.share("c", body, None, None) == result
    post, = team.discussion()["posts"]
    assert post["shared"] == review["preview"]["shared"]
    assert "private_returns_table" not in str(post)
    assert (notice in str(post)) == (partial and mode == "snapshot")
    assert (notice in answer.get("warnings", [])) == partial
    assert post["text"] == "Discuss here" and answer["origin"]["question"] not in str(post)
    if mode == "link":
        assert opened["root"] in post["shared"]["link"] and "France" not in str(post) and "slack=" not in str(post)
    else:
        assert post["shared"]["snapshot"]["rows"] == answer["grid"]["rows"]
        assert opened["root"] not in str(post)


@pytest.mark.parametrize("coverage,expected", [
    (None, "Coverage unknown"), ("partial", "Incomplete result"), ("no_gaps_reported", None),
])
def test_snapshot_uses_only_the_saved_coverage_signal(continuity, monkeypatch, coverage, expected):
    def private_run(*args):
        pytest.fail("The review must not reopen the private question")

    monkeypatch.setattr(continuity, "get_investigation", private_run)
    origin = dict(source="Slack", run="private-run", question="private-question", figures=[], at="then")
    if coverage:
        origin["coverage"] = coverage
    post = dict(origin=origin, grid=dict(columns=["total"], rows=[[12]]), warnings=["Existing caveat"])
    snapshot = continuity._snapshot(post)
    assert snapshot["rows"] == [[12]] and snapshot["warnings"][-1] == "Existing caveat"
    assert post["warnings"] == ["Existing caveat"] and "private-" not in str(snapshot)
    if expected:
        assert snapshot["warnings"][0].startswith(expected)
    else:
        assert snapshot["warnings"] == post["warnings"]
    post["warnings"] = [continuity.INCOMPLETE]
    assert continuity._snapshot(post)["warnings"] == post["warnings"]


def test_saved_briefing_follows_its_own_window_and_declines_new_scopes():
    from pramanyx.answer.saved_chart import chart_answer

    source = dict(origin=dict(source="Slack briefing", at="yesterday",
                              question="Executive briefing · 2026-12-14 – 2026-12-15 UTC vs earlier"),
                  grid=dict(columns=["date", "revenue"], rows=[
                      ["2026-12-13", 90], ["2026-12-14", 9], ["2026-12-15", 23]]))
    response = chart_answer(source, "Which day in this briefing week had the highest revenue? Give me the date and amount in USD.")
    assert "$23.00 USD" in response["text"] and "December 15" in response["text"]
    assert chart_answer(source, "Which date had the lowest revenue?")["grid"]["rows"] == [["2026-12-14", 9]]
    for other in ("Which day had the highest revenue for Japan?", "When did revenue peak last year?",
                  "Which day had the highest gross margin?", "When did revenue peak and why?"):
        assert chart_answer(source, other) is None
    source["grid"]["rows"].pop()
    assert chart_answer(source, "When did revenue peak?") is None
    source["origin"]["period"] = ["2026-12-14", "2026-12-15"]
    source["grid"] = dict(columns=["Offset", "Series", "Revenue"],
                          rows=[["Day 01", "Comparison", 90], ["Day 01", "Selected", 3], ["Day 02", "Selected", 3]])
    assert len(chart_answer(source, "When did revenue peak?")["grid"]["rows"]) == 2


def test_timeout_does_not_become_a_saved_fact():
    from pramanyx.answer.collab import thread_for_reader
    from pramanyx.record.collab_agents import history_for

    posts = thread_for_reader([
        dict(id="q", sender="user:me", slack_root=True, ask_connection="c", question="Weekly", text="Weekly"),
        dict(id="a", sender="agent:Test", agent="bot", answer_to="q", reply_to="q", text="Saved"),
        dict(id="f", sender="user:me", ask_connection="c", reply_to="q", question="Peak?", text="Peak?"),
        dict(id="g", sender="agent:Test", agent="bot", answer_to="f", reply_to="q", text="Revenue was $100.",
             warnings=["Answered at the time limit (120 s of 120 s): the semantic check of the statement against the question."])])
    assert posts[-1]["unverified"] and "$100" not in str(posts[-1])
    assert len(history_for(posts, "q", "c", True)) == 1
    assert not history_for(posts, "", "c", True)


@pytest.fixture
def signed_dm(dm, continuity, monkeypatch):
    from pramanyx.record.mission_review import TeamChannels
    from pramanyx.routers import record

    dm.actor = dm.bot.owner = dm.turn["asked_by"] = "analyst@example.invalid"
    dm.turn["session_id"] += START.ts
    dm.turn["report"]["agent"] = dict(id=dm.agent.id, rev=dm.agent.config_rev)
    dm.policy = "policy-1"
    dm.request = SimpleNamespace(headers={})
    dm.event = START.model_dump(include={"team", "channel", "user", "ts"})
    dm.offer = continuity.Offer(**dm.event, answer="bbbbbbbb")
    monkeypatch.setattr(w, "require_identity_enabled", lambda: True)
    monkeypatch.setattr(continuity, "current_user_id", lambda: dm.actor)
    monkeypatch.setattr(continuity, "get_link", lambda provider, user:
                        "analyst@example.invalid" if user == START.user and dm.links else None)
    monkeypatch.setattr(continuity.oidc, "issuer", lambda: "https://issuer.invalid")
    monkeypatch.setattr(continuity.oidc, "audience", lambda: "signed-test")
    monkeypatch.setattr(continuity.provisioning, "managed", lambda: False)
    monkeypatch.delenv("PRAMANYX_DEPLOYMENT_ORG", raising=False)

    def team(*args):
        scope = ("default", "default", "user:" + dm.actor, dm.policy)
        return None, None, TeamChannels("c", scope, lambda _: True)

    monkeypatch.setattr(record, "channel_session", team)

    def bind():
        button = continuity.bind_signed_answer("bot", dm.offer, TS, dm.request, None)
        return continuity.Click(**dict(dm.event, ts=TS), value=button["value"])

    dm.bind = bind
    return dm


def test_signed_repeat_opens_only_the_linked_readers_pair(signed_dm, continuity):
    dm = signed_dm
    action = dm.bind()
    token = action.value.split(".")[0]
    with pytest.raises(HTTPException) as waiting:
        continuity.resume(token, dm.request, None)
    assert waiting.value.status_code == 425
    for attempt in range(2):
        dm.actor = "admin@example.invalid"
        continuity.approve("bot", action)
        for stranger in ("admin@example.invalid", "peer@example.invalid"):
            dm.actor = stranger
            with pytest.raises(HTTPException) as denied:
                continuity.resume(token, dm.request, None)
            assert denied.value.status_code == 403 and not dm.thread().discussion()["posts"]
        dm.actor = "analyst@example.invalid"
        opened = continuity.resume(token, dm.request, None)
        root, reply = dm.thread().discussion()["posts"]
        assert root["sender"] == "user:" + dm.actor
        assert root["id"] == reply["answer_to"] == opened["root"]
        assert reply["origin"]["run"] == dm.offer.answer
        if attempt == 0:
            original = opened, reply["id"]
            dm.ledger = w.Ledger(dm.path)
        else:
            assert (opened, reply["id"]) == original
    assert not dm.messages and not dm.reads


@pytest.mark.parametrize("change", ["policy", "unlink", "relink", "bot", "agent", "answer", "thread", "issuer", "delegated"])
def test_signed_grant_rechecks_authority_before_import(signed_dm, continuity, monkeypatch, change):
    dm = signed_dm
    action = dm.bind()
    continuity.approve("bot", action)
    if change == "policy":
        dm.policy = "policy-2"
    elif change == "unlink":
        dm.links.clear()
    elif change == "relink":
        dm.links[0]["linked_at"] = "later"
    elif change == "bot":
        dm.bot.owner = ""
    elif change == "agent":
        dm.agent.config_rev = "changed"
    elif change == "answer":
        dm.turn["report"]["envelope"]["headline"] = "Changed result."
    elif change == "thread":
        dm.turn["session_id"] = "slack:" + START.channel + ":" + TS
    elif change == "issuer":
        monkeypatch.setattr(continuity.oidc, "issuer", lambda: "https://other.invalid")
    else:
        dm.request.headers[continuity.delegation.HEADER] = "delegation"
    with pytest.raises(HTTPException) as denied:
        continuity.resume(action.value.split(".")[0], dm.request, None)
    assert denied.value.status_code == 403 and not dm.thread().discussion()["posts"]
    if change in {"unlink", "relink", "bot", "agent", "issuer"}:
        with pytest.raises(HTTPException):
            continuity.approve("bot", action)


def test_signed_click_cannot_repurpose_local_approval(dm, continuity, monkeypatch):
    event = START.model_dump(include={"team", "channel", "user", "ts"})
    continuity.offer("bot", continuity.Offer(**event, answer="bbbbbbbb"))
    value = dm.messages[-1][1]["blocks"][0]["elements"][0]["value"]
    action = continuity.Click(**dict(event, ts=TS), value=value)
    continuity.approve("bot", action)
    monkeypatch.setattr(w, "require_identity_enabled", lambda: True)
    with pytest.raises(HTTPException) as denied:
        continuity.resume(value.split(".")[0], None, None)
    assert denied.value.status_code == 403


def test_signed_button_requires_personal_turn_and_exact_dm(signed_dm, continuity):
    dm = signed_dm
    action = dm.bind()
    for change in [dict(user="U9999"), dict(channel="D9999"), dict(team="T9999"), dict(ts=START.ts),
                   dict(value=action.value.replace("bbbbbbbb", "cccccccc"))]:
        with pytest.raises(HTTPException) as denied:
            continuity.approve("bot", action.model_copy(update=change))
        assert denied.value.status_code == 403
    dm.turn["asked_by"] = "slack:" + START.user.lower()
    with pytest.raises(HTTPException):
        dm.bind()
    with pytest.raises(HTTPException):
        continuity.offer("bot", dm.offer)
    with pytest.raises(HTTPException):
        w.principal(START, "bot")
    assert not dm.messages and not dm.reads
