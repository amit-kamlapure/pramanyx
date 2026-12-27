"""Private Slack handoff rehearsal. Use the one-use scratch recipe in phase-5/45.md."""

import asyncio
import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
OWNER = "operator@example.invalid"
OTHER = "reader@example.invalid"
ISSUER = "https://issuer.invalid"
BASE = "https://fixture.invalid"
EVENT = dict(team="T0045", user="U0045", channel="D0045", ts="1700000000.001")
POSTED = "1700000001.002"
QUESTION = "Private question AX45"
NOTE = "Please check the regional total."
PRIVATE = (QUESTION, "Private answer BX45", "detail CX45", "raw_DX45", "gap_EX45",
           "chart_FX45", "receipt_GX45", "later_HX45", "SELECT", "slack=")


def guard():
    if not (
        ROOT.parent == Path("/private/tmp") and ROOT.name.startswith("px-continuity-45.")
        and ROOT == Path.cwd() and (ROOT / ".venv").is_symlink()
        and Path(sys.prefix) == ROOT / ".venv" and sys.flags.isolated
        and sys.flags.dont_write_bytecode and not sys.flags.optimize
        and all(os.getenv(var) == str(path) and path.resolve() == path and path.is_dir()
                for var, path in (("HOME", ROOT / "home"), ("TMPDIR", ROOT / "tmp"),
                                  ("PRAMANYX_STATE_DIR", ROOT / "data")))
    ):
        raise SystemExit("Use the isolated scratch recipe in phase-5/45.md")

    def offline(event, args):
        if event in {"socket.bind", "socket.connect", "socket.getaddrinfo", "socket.sendto", "socket.sendmsg"}:
            raise RuntimeError("Network disabled for this private rehearsal")

    sys.addaudithook(offline)
    logging.basicConfig(level=logging.ERROR)
    sys.path.insert(0, str(ROOT))


def rehearse():
    from cryptography.fernet import Fernet

    if any(any((ROOT / folder).iterdir()) for folder in ("home", "data", "tmp")):
        raise SystemExit("Start with a new scratch copy")
    env = dict(PATH="/usr/bin:/bin", HOME=str(ROOT / "home"), TMPDIR=str(ROOT / "tmp"),
               PRAMANYX_HOME=str(ROOT / "home"), PRAMANYX_STATE_DIR=str(ROOT / "data"),
               PRAMANYX_SKIP_DOTENV="1", PRAMANYX_DISABLE_SCHEDULERS="1",
               PRAMANYX_EMBED_BACKEND="disabled", PRAMANYX_LLM_MODEL_FETCH="0",
               PRAMANYX_RBAC_AUTO_BOOTSTRAP="0", PRAMANYX_LOCAL_USER=OWNER, PRAMANYX_WEB_URL=BASE,
               PRAMANYX_SECRET_KEY=Fernet.generate_key().decode())
    state = {}
    for phase in ("click", "open", "repeat", "signed", "unlink"):
        settings = dict(env)
        if phase == "signed":
            settings.update(PRAMANYX_REQUIRE_IDENTITY="1", PRAMANYX_OIDC_ISSUER=ISSUER,
                            PRAMANYX_OIDC_AUDIENCE="continuity", PRAMANYX_OIDC_ORG_CLAIM="org")
        # Start a new interpreter with the same encrypted stores. Keep the link and
        # supervisor credential in memory, out of files, command arguments and logs.
        child = subprocess.run([sys.executable, "-IB", __file__, phase], input=json.dumps(state),
                               text=True, stdout=subprocess.PIPE, env=settings, timeout=90)
        if child.returncode:
            raise SystemExit(f"Failed in {phase}")
        state = json.loads(child.stdout)
        print(phase, state.pop("result"), flush=True)


def seed():
    from pramanyx.custom_agents.context import activate_agent, release_agent
    from pramanyx.custom_agents.store import create_agent
    from pramanyx.db import history
    from pramanyx.db.registry import add_connection
    from pramanyx.identity.store import put_link
    from pramanyx.org import context
    from pramanyx.slackbots import store
    from pramanyx.slackbots.models import SlackBot
    from pramanyx.workspace.store import create_workspace

    cid = add_connection("Continuity", "sqlite", str(ROOT / "data" / "fixture.sqlite"))
    ws = create_workspace("Private lab", connection_ids=[cid]).id
    agent = create_agent("Private Analyst", connection_id=cid, schema_scope="main", workspace_id=ws)
    bot = store.save_bot(SlackBot(name="Private fixture", enabled=True, owner=OWNER, connection_id=cid,
                                  workspace_id=ws, agent_id=agent.id, team_id=EVENT["team"],
                                  bot_user_id="UBOT45", bot_token="synthetic-only"))
    put_link("slack", EVENT["user"], OWNER)
    activation = activate_agent(agent)
    actor = context.set_actor("slack:" + EVENT["user"])
    try:
        session = "slack:" + EVENT["channel"] + ":" + EVENT["ts"]
        for question, headline in [(QUESTION, "Private answer BX45"), ("later_HX45", "later_HX45")]:
            run = history.save_chat_turn(question, cid, headline, "SELECT amount FROM raw_DX45",
                                         session_id=session)
            history.attach_envelope(run, dict(
                headline=headline, body="detail CX45", gaps="gap_EX45", caveats=["Preliminary result."],
                chart={"chart_type": "bar", "description": "chart_FX45"},
                grid={"columns": ["region", "amount"], "rows": [["North", 17], ["South", 8]]},
                provenance=dict(investigation_id=run, connection_id=cid, receipt_id="receipt_GX45",
                                tables_used=["raw_DX45"])))
            if question == QUESTION:
                chosen = run
    finally:
        context.reset_actor(actor)
        release_agent(activation)
    return dict(cid=cid, ws=ws, agent=agent.id, bot=bot.id, chosen=chosen, later=run,
                org=context.current_org_id(), supervisor=store.issue_supervisor_key())


def isolated_payload(value, state):
    text = json.dumps(value)
    assert not any(marker in text for marker in (*PRIVATE, state["chosen"], state["later"], state["token"]))


async def request(client, method, path, status=200, **kwargs):
    result = await client.request(method, path, **kwargs)
    assert result.status_code == status, (method, path.split("/")[1:3], status, result.status_code)
    if status == 200 and path.startswith("/me/"):
        assert "no-store" in result.headers["cache-control"]
    return result.json()


async def check_summary(client, state, destination, expected):
    index = await request(client, "GET", "/record/mission-channels",
                          params={"connection_id": state["cid"], "with_activity": "true"})
    isolated_payload(index, state)
    channel, = [c for c in index["channels"] if c["team"] and c["id"] == destination]
    assert channel["preview"] == expected
    assert "North" not in str(channel) and "Preliminary result." not in str(channel)


async def click(client, state, sent):
    url = "/slack-bots/" + state["bot"]
    supervisor = {"x-pramanyx-runtime-key": state["supervisor"]}
    body = dict(EVENT, answer=state["chosen"])
    await request(client, "POST", url + "/offer", 403, json=body)
    for _ in range(2):
        await request(client, "POST", url + "/offer", headers=supervisor, json=body)
    message, = sent
    assert message["channel"] == EVENT["channel"] and message["thread_ts"] == EVENT["ts"]
    assert not message["unfurl_links"]
    button = message["blocks"][0]["elements"][0]
    assert button["action_id"] == "collab_continue"
    query = parse_qs(urlsplit(button["url"]).query)
    token, = query["slack"]
    assert query == dict(slack=[token], workspace_id=[state["ws"]], view=["channels"])
    assert button["url"].startswith(BASE + "/coworker?")
    assert button["value"] == token + ".answer." + state["chosen"]
    state.update(token=token, ws=query["workspace_id"][0], action=dict(EVENT, ts=POSTED, value=button["value"]))
    await request(client, "POST", "/me/slack-continuations/" + token, 425)
    await request(client, "POST", url + "/continue", 403, json=state["action"])
    for change in [dict(user="U9999"), dict(channel="D9999"), dict(value=token + ".answer." + state["later"])]:
        await request(client, "POST", url + "/continue", 403, headers=supervisor,
                      json={**state["action"], **change})
    await request(client, "POST", url + "/continue", headers=supervisor, json=state["action"])
    state["result"] = "one simulated DM button, early open 425, invalid clicks denied, selected turn approved"


async def local(client, state, repeat):
    cid = state["cid"]
    path = "/me/slack-continuations/" + state["token"]
    if repeat:
        await request(client, "POST", "/slack-bots/" + state["bot"] + "/continue",
                      headers={"x-pramanyx-runtime-key": state["supervisor"]}, json=state["action"])
    # The page polls on 425 while another opener owns the import claim.
    concurrent = await asyncio.gather(client.post(path), client.post(path))
    codes = sorted(r.status_code for r in concurrent)
    assert codes in ([200, 200], [200, 425]), codes
    opened = await request(client, "POST", path)
    assert all(r.json() == opened for r in concurrent if r.status_code == 200)
    assert opened["connection"] == cid and opened == state.setdefault("opened", opened)
    thread = await request(client, "GET", "/record/private-channels/" + cid + "/" + opened["channel"])
    assert len(thread["posts"]) == 2 and "later_HX45" not in str(thread)
    root, = [p for p in thread["posts"] if p["id"] == opened["root"]]
    reply, = [p for p in thread["posts"] if p.get("answer_to") == root["id"]]
    assert root["question"] == QUESTION and reply["origin"]["run"] == state["chosen"]
    assert reply["id"] == state.setdefault("reply", reply["id"]) and "Private answer BX45" in reply["text"]
    team_path = "/record/team-channels/" + cid
    team = await request(client, "GET", team_path)
    destination = team["channels"][0]
    share = "/me/collab-shares/" + cid
    for index, mode in enumerate(("link", "snapshot")):
        draft = dict(agent=state["agent"], answer=reply["id"], audience=team["audience"],
                     destination=destination["id"], note=NOTE, mode=mode)
        review = await request(client, "POST", share, json=draft)
        isolated_payload(review, state)
        preview = review["preview"]
        assert preview["text"] == NOTE and preview["channel"] == destination["name"]
        if mode == "link":
            params = parse_qs(urlsplit(preview["shared"]["link"]).query)
            assert params == dict(view=["channels"], workspace_id=[state["ws"]], conn=[cid],
                                  missionChannel=[opened["channel"]],
                                  missionMessage=[opened["channel"] + "." + opened["root"]])
            assert "North" not in str(review)
        else:
            evidence = preview["shared"]["snapshot"]
            assert evidence["rows"] == [["North", 17], ["South", 8]]
            assert evidence["columns"] == ["region", "amount"]
            assert "Incomplete result." in str(evidence["warnings"]) and "Preliminary result." in evidence["warnings"]
        assert review == state.setdefault(mode, review)
        body = dict(draft, confirm=review["digest"])
        await request(client, "POST", share, 409, json=dict(body, note="Different note"))
        await request(client, "POST", share, 403, json=dict(body, audience="stale"))
        await request(client, "POST", share, 403, json=dict(body, destination="missing"))
        before = (await request(client, "GET", team_path))["posts"]
        assert len(before) == (2 if repeat else index)
        saved = await request(client, "POST", share, json=body)
        assert saved == state.setdefault(mode + "_saved", saved)
        await check_summary(client, state, destination["id"], NOTE)
    posts = (await request(client, "GET", team_path))["posts"]
    assert len(posts) == 2
    for mode in ("link", "snapshot"):
        post, = [p for p in posts if p["id"] == state[mode + "_saved"]["id"]]
        assert all(post[k] == v for k, v in state[mode]["preview"].items())
        isolated_payload(post, state)
    state["result"] = f"concurrent HTTP {codes}, one private pair, two exact reviewed synthetic shares"


async def unlink(client, state):
    from pramanyx.identity.store import delete_link

    path = "/me/slack-continuations/" + state["token"]
    assert await request(client, "POST", path) == state["opened"]
    delete_link("slack", EVENT["user"])
    isolated_payload(await request(client, "POST", path, 403), state)
    isolated_payload(await request(client, "POST", "/slack-bots/" + state["bot"] + "/continue", 403,
                                   headers={"x-pramanyx-runtime-key": state["supervisor"]},
                                   json=state["action"]), state)
    state["result"] = "local reopen succeeded before unlink, then resume and reapproval both denied"


async def signed(app, state):
    import httpx
    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa
    from pramanyx.metastore import store
    from pramanyx.rbac.store import assign_role
    from pramanyx.security import oidc

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    oidc._signing_key = lambda token: key.public_key()
    cid, ws = state["cid"], state["ws"]
    for user in (OWNER, OTHER):
        assign_role(state["org"], user, "analyst")
        store.add_grant("user:" + user, "workspace:" + ws, "catalog_read", source="explicit")
        async with httpx.AsyncClient(base_url=BASE, transport=httpx.ASGITransport(app=app), trust_env=False) as client:
            now = int(time.time())
            token = jwt.encode(dict(iss=ISSUER, aud="continuity", org=state["org"], sub=user,
                                    email=user, iat=now, exp=now + 300), key, algorithm="RS256")
            await request(client, "POST", "/auth/session", headers={"Authorization": "Bearer " + token})
            me = await request(client, "GET", "/rbac/me")
            assert (me["user_id"], me["org_id"]) == (user, state["org"])
            client.headers["X-Pramanyx-Workspace"] = ws
            team = await request(client, "GET", "/record/team-channels/" + cid)
            assert not team["posts"]
            await check_summary(client, state, team["channels"][0]["id"], "")
            for method, route, status, body in [
                ("POST", "/me/slack-continuations/" + state["token"], 403, None),
                ("GET", "/record/private-channels/" + cid + "/" + state["opened"]["channel"], 404, None),
                ("POST", "/me/collab-shares/" + cid, 403, dict(
                    agent=state["agent"], answer=state["reply"], audience=team["audience"],
                    destination=team["channels"][0]["id"], note=NOTE, mode="link")),
            ]:
                isolated_payload(await request(client, method, route, status, json=body), state)
    state["result"] = "two signed analysts reached their team view, both denied local resume, thread and preview"


async def stage(phase, state):
    import httpx
    from pramanyx.agent.bootstrap import register_agent_plugins
    from pramanyx.api import app
    from pramanyx.slackbots import weekly

    register_agent_plugins()
    sent = []

    def fake_slack(token, method, **body):
        assert phase == "click" and token == "synthetic-only"
        if method == "conversations.open":
            assert body == {"users": EVENT["user"]}
            return {"channel": {"id": EVENT["channel"]}}
        assert method == "chat.postMessage"
        sent.append(body)
        return {"channel": EVENT["channel"], "ts": POSTED}

    weekly.slack = fake_slack
    if phase == "signed":
        await signed(app, state)
    else:
        if phase == "click":
            state.update(seed())
        async with httpx.AsyncClient(base_url=BASE, transport=httpx.ASGITransport(app=app),
                                     headers={"X-Pramanyx-Workspace": state["ws"]}, trust_env=False) as client:
            if phase == "click":
                await click(client, state, sent)
            elif phase == "unlink":
                await unlink(client, state)
            else:
                await local(client, state, phase == "repeat")
    return state


if __name__ == "__main__":
    guard()
    if len(sys.argv) == 1:
        rehearse()
    else:
        print(json.dumps(asyncio.run(stage(sys.argv[1], json.load(sys.stdin)))))
