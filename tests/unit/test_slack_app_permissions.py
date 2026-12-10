"""A Slack bot's card says what its Slack app is missing, and when a workspace hides a bot (2026-12-08).

Measured on the owner's workspace: one bot's Slack app held 8 of the 12 permissions its manifest asks for — made from
an older manifest, never updated — so it could not name who asked and its channel reading was refused for weeks, while
the platform, which renders that manifest, said nothing. And the card read "1 listening" beside a supervisor holding
two sockets, because the second bot belongs to another workspace and nothing said one was hidden.

* Slack names an app's permissions on ``auth.test`` (the ``x-oauth-scopes`` header): read when a bot is saved, when a
  person presses Check, and by the supervisor, which sends them with its heartbeat.
* The subscribed EVENTS cannot be read with a bot token. That is said, with the list — never implied to be fine.
* A bot never read is ``unchecked``, never ``ok``.

Hermetic: ``auth.test`` is stubbed; no test touches the network.
"""
from __future__ import annotations

import pytest

from pramanyx.slackbots import store
from pramanyx.slackbots.manifest import AGENT_EVENTS, BOT_EVENTS, BOT_SCOPES, expected, permissions
from pramanyx.slackbots.verify import parse_scopes

#: What the owner's older app held: 8 of the 12.
OLD_APP = ["app_mentions:read", "chat:write", "channels:history", "groups:history", "im:history", "im:write",
           "files:write", "reactions:read"]
CREDS = {"bot_token": "xoxb-x", "app_token": "xapp-x", "signing_secret": "s"}


@pytest.fixture(autouse=True)
def _own_slack_stores():
    """Start from no bots, key or heartbeat, and leave none behind: the conftest's Slack directory lasts the session,
    and `test_slackbots.py` reads "no key was ever issued" from it."""
    def wipe():
        for s in (store._STORE, store._KEYS, store._RUNTIME):
            for row in s.all():
                s.delete(row["id"])
    wipe()
    yield
    wipe()


def _slack_says(monkeypatch, scopes):
    monkeypatch.setattr("pramanyx.slackbots.verify.auth_test",
                        lambda token: (True, {"team_id": "T1", "user_id": "U-BOT", "app_id": "A1", "team": "acme",
                                              "scopes": scopes}))


def test_the_header_is_read_as_scopes_and_its_absence_is_not_an_empty_grant():
    assert parse_scopes("chat:write, app_mentions:read,chat:write") == ["app_mentions:read", "chat:write"]
    assert parse_scopes(None) is None
    assert parse_scopes("") == []


def test_what_is_expected_is_read_off_the_rendered_manifest():
    scopes, events = expected(agent_view=False)
    assert scopes == BOT_SCOPES and events == BOT_EVENTS
    scopes, events = expected(agent_view=True)
    assert scopes == BOT_SCOPES + ["assistant:write"] and events == BOT_EVENTS + AGENT_EVENTS


def test_a_bot_never_read_is_unchecked_not_fine():
    p = permissions([], "", agent_view=False)
    assert p["state"] == "unchecked" and p["missing"] == []


def test_the_older_app_is_missing_four_permissions_each_with_what_it_costs():
    p = permissions(OLD_APP, "2026-12-08T10:00:00Z", agent_view=False)
    assert p["state"] == "missing"
    assert [m["scope"] for m in p["missing"]] == ["users:read", "channels:read", "groups:read", "users:read.email"]
    assert all(m["why"] for m in p["missing"])
    assert p["missing"][0]["why"] == "it cannot name who asked"
    # the events are listed and said to be unchecked — Slack does not let a bot token read them
    assert p["events"] == BOT_EVENTS and "not checked" in p["events_note"]


def test_an_app_holding_everything_is_ok_and_an_extra_scope_is_not_a_fault():
    p = permissions(BOT_SCOPES + ["mpim:history"], "2026-12-08T10:00:00Z", agent_view=False)
    assert p["state"] == "ok" and p["missing"] == []
    # the same grant under agent mode lacks the one scope that mode adds
    assert [m["scope"] for m in permissions(BOT_SCOPES, "x", agent_view=True)["missing"]] == ["assistant:write"]


def test_creating_a_bot_reads_what_its_app_was_granted(client, monkeypatch):
    _slack_says(monkeypatch, OLD_APP)
    body = client.post("/slack-bots", json={"name": "b", **CREDS}).json()
    assert body["permissions"]["state"] == "missing" and len(body["permissions"]["missing"]) == 4
    listed = client.get("/slack-bots").json()["bots"]
    assert next(b for b in listed if b["id"] == body["id"])["permissions"]["state"] == "missing"


def test_check_asks_slack_again_and_an_edit_never_blanks_the_reading(client, monkeypatch):
    _slack_says(monkeypatch, OLD_APP)
    bot = client.post("/slack-bots", json={"name": "b", **CREDS}).json()
    # the body the card's Save sends (`patchBodyFor`): the plain fields, whole — no scopes in it
    r = client.patch(f"/slack-bots/{bot['id']}", json={"name": "renamed", "enabled": True, "agent_id": "",
                                                       "connection_id": "", "agent_view": False, "channel_id": "",
                                                       "rehearse": False})
    assert r.status_code == 200, r.text
    assert r.json()["permissions"]["state"] == "missing", "a rename blanked what Slack granted"

    _slack_says(monkeypatch, list(BOT_SCOPES))          # the person updated the app and reinstalled it
    checked = client.post(f"/slack-bots/{bot['id']}/permissions/check")
    assert checked.status_code == 200, checked.text
    assert checked.json()["permissions"]["state"] == "ok"
    assert "xoxb-x" not in checked.text


def test_a_check_slack_does_not_answer_is_said_and_records_nothing(client, monkeypatch):
    _slack_says(monkeypatch, OLD_APP)
    bot = client.post("/slack-bots", json={"name": "b", **CREDS}).json()
    monkeypatch.setattr("pramanyx.slackbots.verify.auth_test", lambda token: (False, {"error": "could not reach Slack"}))
    r = client.post(f"/slack-bots/{bot['id']}/permissions/check")
    assert r.status_code == 502 and "could not reach Slack" in r.text
    _slack_says(monkeypatch, None)                      # Slack answered, with no header
    assert client.post(f"/slack-bots/{bot['id']}/permissions/check").status_code == 502
    assert store.get_bot(bot["id"]).granted_scopes == sorted(OLD_APP)
    assert client.post("/slack-bots/sb_nope/permissions/check").status_code == 404


def test_the_supervisor_reports_what_slack_granted_with_its_heartbeat(client, monkeypatch):
    _slack_says(monkeypatch, None)                      # at creation Slack named nothing
    bot = client.post("/slack-bots", json={"name": "b", **CREDS}).json()
    assert bot["permissions"]["state"] == "unchecked"
    key = client.post("/slack-bots/supervisor-key").json()["key"]
    beat = {"supervisor_id": "host:1:now", "running": [bot["id"]], "failed": [], "reconcile_ms": 30000,
            "scopes": {bot["id"]: OLD_APP, "sb_gone": ["chat:write"]}}
    r = client.post("/slack-bots/runtime/heartbeat", json=beat, headers={"X-Pramanyx-Runtime-Key": key})
    assert r.status_code == 200, r.text
    after = store.get_bot(bot["id"])
    assert after.granted_scopes == sorted(OLD_APP) and after.scopes_checked_at
    # the same beat again is not a write: the reading's time does not move
    client.post("/slack-bots/runtime/heartbeat", json=beat, headers={"X-Pramanyx-Runtime-Key": key})
    assert store.get_bot(bot["id"]).scopes_checked_at == after.scopes_checked_at
    # an older supervisor sends no scopes, and the beat still lands
    del beat["scopes"]
    assert client.post("/slack-bots/runtime/heartbeat", json=beat,
                       headers={"X-Pramanyx-Runtime-Key": key}).status_code == 200


def test_the_manifest_for_an_existing_bot_is_its_own_and_says_how_to_update(client, monkeypatch):
    _slack_says(monkeypatch, OLD_APP)
    bot = client.post("/slack-bots", json={"name": "Look Analyst", **CREDS}).json()
    body = client.get("/slack-bots/manifest", params={"bot_id": bot["id"]}).json()
    assert body["manifest"]["display_information"]["name"] == "Look Analyst"
    # the record's mode, not the default for a new app: the app and the record must agree
    assert body["agent_view"] is False
    assert "assistant:write" not in body["manifest"]["oauth_config"]["scopes"]["bot"]
    said = " ".join(body["instructions"])
    assert "App Manifest" in said and "reinstall" in said and "Check again" in said
    assert client.get("/slack-bots/manifest", params={"bot_id": "sb_nope"}).status_code == 404


def test_a_workspace_that_hides_a_bot_says_how_many(client, monkeypatch):
    _slack_says(monkeypatch, OLD_APP)
    mine = client.post("/slack-bots", json={"name": "mine", "connection_id": "conn-a", **CREDS}).json()
    other = client.post("/slack-bots", json={"name": "theirs", "connection_id": "conn-b", **CREDS}).json()
    assert client.get("/slack-bots").json()["elsewhere"] == {"bots": 0, "listening": 0}

    def only_conn_a(rows, key="connection_id", workspace_id=None):
        return [r for r in rows if getattr(r, key, "") == "conn-a"]
    monkeypatch.setattr("pramanyx.metastore.scoped_to_workspace", only_conn_a)
    key = client.post("/slack-bots/supervisor-key").json()["key"]
    client.post("/slack-bots/runtime/heartbeat", headers={"X-Pramanyx-Runtime-Key": key},
                json={"supervisor_id": "host:1:now", "running": [mine["id"], other["id"]], "failed": [],
                      "reconcile_ms": 30000})
    body = client.get("/slack-bots").json()
    assert [b["name"] for b in body["bots"]] == ["mine"]
    assert body["elsewhere"] == {"bots": 1, "listening": 1}
    assert "theirs" not in str(body), "a hidden bot is counted, never named"
