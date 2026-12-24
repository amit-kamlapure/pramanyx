"""Coworker sees only the current participant's mission channels and review actions."""
from uuid import uuid4

import pytest
from fastapi import HTTPException, Request, Response
from pydantic import ValidationError

from pramanyx.org.context import current_org_id, using_org
from pramanyx.rbac.directory import Person
from pramanyx.record import mission as M
from pramanyx.record import mission_review as R
from pramanyx.routers import record


def make_mission(*connections, by="user:ana"):
    return M.write_mission(M.Mission(name=uuid4().hex, owner="user:sam", objective=M.Objective(metric="orders"),
                                     scope=M.Scope(connections=list(connections))), by=by)


def scope(who="ana", space="shop"):
    return current_org_id(), space, "user:" + who, "policy"


@pytest.fixture
def mission(monkeypatch):
    monkeypatch.setattr(R.directory, "person", lambda org, who: Person(email=who, active=True))
    return make_mission(uuid4().hex)


def test_index_is_private_scoped_and_keeps_old_posts(mission, monkeypatch):
    conn, = mission.scope.connections
    visible = lambda c: c == conn  # noqa: E731
    make_mission(conn, "hidden")
    make_mission(conn, by="user:other")
    r = R.Review(mission, scope(), visible)
    r._write("mission_post", "old", dict(sender=r.who, text="Legacy"), mission.id)
    r.save(R.MissionPost(kind="channel", channel="Empty", audience=r.audience))
    r.save(R.MissionPost(kind="message", channel="Ops", text="Check returns", audience=r.audience))
    monkeypatch.setattr(M, "linked_work", lambda *a: pytest.fail("index scanned decisions"))

    def index(*args):
        return [c for c in R.channel_index(conn, scope(*args), visible)["channels"] if conn in c["connections"]]

    rows = index()
    assert {c["title"] for c in rows} == {mission.name}
    assert {c["name"]: c["preview"] for c in rows} == {"Ops": "Check returns", "Empty": "", "General": "Legacy"}
    assert rows[0]["members"] == ["user:ana", "user:sam"]
    assert not any(c["incoming"] for c in rows)
    sam = next(c for c in index("sam") if c["id"] == rows[0]["id"])
    assert sam["incoming"] and sam["reader"] != rows[0]["reader"]
    assert not index("outside")
    other, = index("ana", "another")
    assert other["name"] == "General" and not other["preview"]
    assert other["id"] != rows[1]["id"] and other["reader"] != rows[1]["reader"]
    with pytest.raises(HTTPException):
        R.channel_index("hidden", scope(), visible)
    prior = scope()
    with using_org(uuid4().hex):
        assert not index()
        with pytest.raises(HTTPException):
            R.channel_index(conn, prior, visible)
        assert not M.get_mission(mission.id)


def test_replies_validate_the_root_before_creating_or_writing(mission):
    def reader(m=mission, who="ana", space="shop"):
        return R.Review(m, scope(who, space), lambda c: True)

    ana = reader()
    ana.save(R.MissionPost(kind="message", text="Root", audience=ana.audience))
    root, = ana.discussion()["posts"]
    sam = reader(M.write_mission(mission, by="user:ana"), "sam")
    sam.save(R.MissionPost(kind="handoff", text="Reply", audience=sam.audience, reply_to=root["id"],
                           conversation="https://github.com/example/work/issues/32"))
    reply = sam.discussion()["posts"][-1]
    assert reply["reply_to"] == root["id"] and reply["sender"] == "user:sam"
    assert "Reply" not in str(sam.ledger.artifact_by_id(reply["id"]))
    for r, target, channel in [(sam, root["id"], "Other"), (sam, reply["id"], "General"),
                               (sam, mission.id, "General"), (sam, "unknown", "General"),
                               (reader(sam.m, space="elsewhere"), root["id"], "General"),
                               (reader(make_mission(*mission.scope.connections)), root["id"], "General")]:
        with pytest.raises(HTTPException, match="Thread unavailable"):
            r.save(R.MissionPost(kind="message", text="Wrong", audience=r.audience, channel=channel, reply_to=target))
    with using_org(uuid4().hex):
        foreign = reader(make_mission(*mission.scope.connections))
        with pytest.raises(HTTPException, match="Thread unavailable"):
            foreign.save(R.MissionPost(kind="message", text="No", audience=foreign.audience, reply_to=root["id"]))
    assert len(sam.discussion()["channels"]) == 1
    assert len(sam.discussion()["posts"]) == 2
    with pytest.raises(ValidationError):
        R.MissionPost(kind="channel", channel="Other", audience=sam.audience, reply_to=root["id"])


def test_index_requires_both_profile_tools_and_personal_session(monkeypatch):
    from pramanyx.routers import profiles
    request = Request({"type": "http", "headers": []})
    response = Response()
    for tools in [{"record"}, {"conversations"}]:
        monkeypatch.setattr(profiles, "allowed_tools", lambda *a: tools)
        with pytest.raises(HTTPException) as err:
            record.mission_channels("orders", request, response)
        assert err.value.status_code == 403
    assert response.headers["Cache-Control"] == "private, no-store"


def test_only_personal_in_scope_pending_reviews_link_to_approval(mission, monkeypatch):
    from pramanyx.routers import fabric, profiles

    conn, = mission.scope.connections
    data = dict(name="Returns", status="Review required", revision=5,
                timeline=[{"source": {"conn_id": conn}}], rule={"due": "yes"})
    monkeypatch.setattr(fabric, "review_session", lambda *a: "private")
    monkeypatch.setattr(fabric, "review", lambda *a, **kw: data)
    monkeypatch.setattr(record, "get_principal", lambda r: None)
    monkeypatch.setattr(record, "_gate", lambda: lambda c: True)
    tools = {"inbox", "catalog", "record"}
    monkeypatch.setattr(profiles, "allowed_tools", lambda *a: tools)
    result = record.run_mission_review("object", None, None, mission)

    def event():
        return next(e for e in record.mission_history(None, None, mission)["events"] if e["id"] == result["run"])

    assert event()["review"] == "object"
    tools.remove("inbox")
    assert "review" not in event()
    tools.add("inbox")
    data["approval"] = 6
    assert "review" not in event()
    data.pop("approval")
    data["timeline"][0]["source"]["conn_id"] = "different"
    assert "Returns" not in str(event()) and "review" not in event()
    data["timeline"][0]["source"]["conn_id"] = conn
    monkeypatch.setattr(fabric, "review_session", lambda *a: "other")
    assert "Returns" not in str(event()) and "review" not in event()


def test_shared_channel_is_distinct_from_private_reviews_and_rechecks_access(mission):
    conn, = mission.scope.connections
    ana = R.TeamChannels(conn, scope(), lambda c: c == conn)
    sam = R.TeamChannels(conn, scope("sam"), lambda c: c == conn)
    msg = R.MissionPost(kind="message", channel="Billing", audience=ana.audience, text="Follow up")
    ana.save(msg)
    root, = sam.discussion()["posts"]
    assert root["sender"] == "user:ana"
    assert ana.reader != sam.reader
    assert "Follow up" not in str(ana.ledger.artifact_by_id(root["id"]))
    sam.save(R.MissionPost(kind="message", channel="Billing", audience=sam.audience,
                           text="On it", reply_to=root["id"]))
    assert len(ana.discussion()["posts"]) == 2
    assert not R.Review(mission, scope(), lambda c: True).discussion()["posts"]
    for session in (scope("ana", "other"), (*scope()[:3], "other-policy")):
        other = R.TeamChannels(conn, session, lambda c: True)
        assert not other.discussion()["posts"]
        with pytest.raises(HTTPException):
            other.save(msg)
        with pytest.raises(HTTPException):
            other.save(msg.model_copy(update={"reply_to": root["id"], "audience": other.audience}))
    with pytest.raises(HTTPException):
        sam.save(msg)
    with pytest.raises(HTTPException):
        R.TeamChannels(conn, scope(), lambda c: False)
    original = scope()
    with using_org("other"):
        with pytest.raises(HTTPException):
            R.TeamChannels(conn, original, lambda c: True)


def test_channel_activity_file_reaction_and_pin(mission):
    review = R.Review(mission, scope(), lambda _: True)
    other = R.Review(mission, scope("sam"), lambda _: True)
    file = dict(name="manifest.csv", data="YWJj")
    review.save(R.MissionPost(kind="message", text="@sam confirm", attachment=file, audience=review.audience))
    root, = other.discussion()["posts"]
    key = root["id"]
    assert other.attachment(key) == file
    assert "data" not in root["attachment"]
    for kind, text in [("pin", ""), ("reaction", "👍")]:
        other.save(R.MissionPost(kind=kind, text=text, reply_to=key, active=True, audience=other.audience))
    other.save(R.MissionPost(kind="message", text="Confirmed `@sam`", reply_to=key, audience=other.audience))
    posts = review.discussion()["posts"]
    assert posts[0]["pinned"] and not posts[0]["reactions"][0]["mine"]
    assert other.discussion()["posts"][0]["reactions"][0]["mine"]
    items = {row["id"]: row for row in R.activity(posts, "user:sam")}
    assert items[key]["flags"] == ["Threads", "Mentions"]
    assert items[posts[1]["id"]]["flags"] == ["Sent"]
    with pytest.raises(HTTPException):
        review.save(R.MissionPost(kind="pin", reply_to=key, channel="Other", active=True, audience=review.audience))
    review.save(R.MissionPost(kind="pin", reply_to=key, active=False, audience=review.audience))
    assert not other.discussion()["posts"][0].get("pinned")
    with pytest.raises(ValidationError):
        R.SharedFile(name="../manifest.csv", data=file["data"])
