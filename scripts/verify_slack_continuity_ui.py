"""From a built isolated checkout: python scripts/verify_slack_continuity_ui.py NEW_OUTPUT_DIR.

Only the short-lived in-process seed app simulates the completed Slack DM.
The browser uses the unmodified API, with a separate signed supervisor and two readers.
"""
import json
from contextlib import ExitStack
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
from cryptography.fernet import Fernet
from playwright.sync_api import expect, sync_playwright
from verify_catalog_namespace import CHECK, GUARD
from verify_incremental_ui import local_signing_keys
from verify_schema_impact import button, server

ROOT = Path(__file__).resolve().parents[1]
ADMIN, READER, PEER = ("admin@example.invalid", "analyst@example.invalid", "peer@example.invalid")
QUESTION = "Why did the retail total change?"
ANSWER = "A cancelled order reduced revenue from 150 to 120."
EVENT = dict(team="T0066", channel="D0066", user="U0066", ts="1700000000.006")
POSTED = "1700000001.006"
WS = {"X-Pramanyx-Workspace": "default"}


def seed():
    # This interpreter exits before any listener starts. Never install the seed route on Uvicorn.
    root = Path.cwd()
    if not (__debug__ and getattr(sys, "catalog_guard", False) and root.name.startswith("slack-c6-")
            and root == Path(os.environ["HOME"]) and Path(os.environ["PRAMANYX_STATE_DIR"]) == root / "data"
            and not any((root / "data").iterdir())):
        raise SystemExit("The seed requires a fresh guarded copy.")
    import time

    from fastapi import Request, Response
    from fastapi.testclient import TestClient
    from pramanyx.agent.bootstrap import register_agent_plugins
    from pramanyx.api import app
    from pramanyx.custom_agents.context import activate_agent, release_agent
    from pramanyx.custom_agents.store import create_agent
    from pramanyx.db import history
    from pramanyx.db.registry import add_connection
    from pramanyx.identity import provisioning
    from pramanyx.identity.store import put_link
    from pramanyx.metastore.store import add_grant
    from pramanyx.rbac.store import assign_role
    from pramanyx.slackbots import continuity, store
    from pramanyx.slackbots.models import SlackBot
    from pramanyx.workspace.store import ensure_default_workspace

    register_agent_plugins()
    ensure_default_workspace()
    for user in (ADMIN, READER, PEER):
        assign_role("default", user, "owner" if user == ADMIN else "analyst")
        provisioning.save("default", {"email": user, "active": True})
        add_grant("user:" + user, "workspace:default", "catalog_read")
    cid = add_connection("Retail", "sqlite", str(root / "data/retail.sqlite"), workspace_id="default")
    agent = create_agent("Retail Analyst", connection_id=cid, schema_scope="main", workspace_id="default")
    bot = store.save_bot(SlackBot(name="Synthetic DM", owner=READER, connection_id=cid, workspace_id="default",
                                  agent_id=agent.id, team_id=EVENT["team"], bot_user_id="UBOT66",
                                  bot_token="synthetic-only"))
    put_link("slack", EVENT["user"], READER)

    @app.post("/fixture/turn")
    def turn(request: Request, response: Response):
        assert history.person_now() == READER
        activation = activate_agent(agent)
        try:
            sid = "slack:" + EVENT["channel"] + ":" + EVENT["ts"]
            run = history.save_chat_turn(QUESTION, cid, ANSWER, "", session_id=sid)
            history.attach_envelope(run, dict(headline=ANSWER, gaps="", provenance=dict(investigation_id=run),
                                              grid=dict(columns=["status", "USD"], rows=[["Completed", 120]])))
        finally:
            release_agent(activation)
        offer = continuity.Offer(**EVENT, answer=run)
        return continuity.bind_signed_answer(bot.id, offer, POSTED, request, response)

    # A provisioned account must authenticate after the directory cutoff.
    time.sleep(1.1)
    print("ready", flush=True)
    auth = {"Authorization": "Bearer " + input()}
    client = TestClient(app, base_url="https://fixture.invalid")
    result = client.post("/fixture/turn", headers={**WS, **auth})
    assert result.status_code == 200, result.status_code
    print(json.dumps(dict(button=result.json(), bot=bot.id, cid=cid, key=store.issue_supervisor_key())))


def sign_in(browser, web, api, credential, user):
    context = browser.new_context(service_workers="block", viewport={"width": 1400, "height": 950})
    context.route("**/*", lambda r: r.continue_() if r.request.url.startswith((web + "/", api + "/")) else r.abort())
    context.add_init_script(f"localStorage.setItem('pramanyx.apiBase', '{api}')")
    page = context.new_page()
    page.goto(web + "/?tab=home")
    button(page, "Sign in").first.click()
    page.get_by_label("ID token").fill(credential(user))
    button(page, "Continue").click()
    expect(page.get_by_title(user, exact=True)).to_be_visible()
    assert page.request.get(api + "/rbac/me", headers=WS).json()["user_id"] == user
    return page


def cancel_share(page, api, cid, output):
    path = api + "/record/team-channels/" + cid
    assert page.request.get(path, headers=WS).json()["posts"] == []
    button(page, "Discuss with team").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_role("combobox", name="Share to channel").click()
    page.get_by_role("option", name="#General").click()
    dialog.get_by_label("Team note").fill("Please review the adjusted total.")
    with page.expect_response(lambda r: r.url == api + "/me/collab-shares/" + cid
                              and r.request.method == "POST") as review:
        button(dialog, "Review post").click()
    preview = review.value.json()["preview"]
    assert list(preview["shared"]) == ["link"] and "slack=" not in preview["shared"]["link"]
    expect(dialog).to_contain_text("Only members with access")
    expect(dialog).to_contain_text("Review before sharing")
    expect(dialog).not_to_contain_text(ANSWER)
    page.screenshot(path=output / "cancel.png")
    button(dialog, "Cancel").click()
    expect(dialog).to_be_hidden()
    assert page.request.get(path, headers=WS).json()["posts"] == []


def exercise(browser, web, api, credential, state, output, restart):
    cid, action = state["cid"], state["button"]
    url = action["url"]
    assert url.startswith(web + "/coworker?")
    token, = parse_qs(urlsplit(url).query)["slack"]
    assert action["value"].startswith(token + ".answer.")
    resume = api + "/me/slack-continuations/" + token
    approve = api + "/slack-bots/" + state["bot"] + "/continue"
    payload = dict(EVENT, ts=POSTED, value=action["value"])
    admin = {**WS, "Authorization": "Bearer " + credential(ADMIN)}
    supervisor = {**admin, "x-pramanyx-runtime-key": state["key"]}
    reader = sign_in(browser, web, api, credential, READER)
    peer = sign_in(browser, web, api, credential, PEER)
    assert reader.request.post(resume, headers=WS).status == 425
    assert httpx.post(approve, json=payload, headers=admin, trust_env=False).status_code == 403
    assert peer.request.post(approve, data=payload, headers={**WS, "x-pramanyx-runtime-key": state["key"]}).status == 403
    original = None
    for step in ("first", "repeat"):
        if step == "repeat":
            restart()
        assert httpx.post(approve, json=payload, headers=supervisor, trust_env=False).status_code == 200
        assert peer.request.post(resume, headers=WS).status == 403
        with reader.expect_response(lambda r: r.url == resume and r.request.method == "POST" and r.status == 200) as ok:
            reader.goto(url)
        opened = ok.value.json()
        thread = reader.get_by_test_id("mission-thread")
        expect(thread).to_contain_text(ANSWER)
        query = parse_qs(urlsplit(reader.url).query)
        channel, root = opened["channel"], opened["root"]
        assert token not in reader.url and query["workspace_id"] == ["default"] and query["conn"] == [cid]
        assert query["missionMessage"] == [channel + "." + root]
        path = api + "/record/private-channels/" + cid + "/" + channel
        assert peer.request.get(path, headers=WS).status == 404
        posts = reader.request.get(path, headers=WS).json()["posts"]
        assert len(posts) == 2
        question, = [p for p in posts if p["id"] == root]
        reply, = [p for p in posts if p.get("answer_to") == root]
        assert question["sender"] == "user:" + READER and question["question"] == QUESTION
        assert reply["origin"]["run"] == action["value"].split(".")[-1]
        if original is None:
            original = opened, reply["id"]
        assert original == (opened, reply["id"])
        reader.screenshot(path=output / (step + ".png"))
    cancel_share(reader, api, cid, output)
    reader.set_viewport_size({"width": 390, "height": 844})
    button(reader, "Catch up").first.click()
    feed = reader.get_by_role("region", name="Catch up")
    expect(feed).to_contain_text("Unread messages")
    # Opening the DM can already have marked it read. Recover that same answer from All.
    feed.get_by_role("combobox", name="Message type").click()
    reader.get_by_role("option", name="All", exact=True).click()
    item = feed.get_by_role("article").filter(has_text=ANSWER)
    expect(item).to_have_count(1)
    item.scroll_into_view_if_needed()
    reader.screenshot(path=output / "mobile.png")
    button(item, "Open message").click()
    expect(reader.get_by_test_id("mission-thread")).to_contain_text(ANSWER)
    print("PASS signed repeat, denied peer, cancelled share, mobile Catch up (All)")


def run(output):
    if not __debug__ or not (ROOT / "web/.next/BUILD_ID").is_file():
        raise SystemExit("Use a built isolated checkout with assertions enabled.")
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise SystemExit("Use a fresh output directory.")
    expect.set_options(timeout=25000)
    with tempfile.TemporaryDirectory(prefix="slack-c6-") as tmp:
        root = Path(tmp).resolve()
        shutil.copytree(ROOT / "pramanyx", root / "pramanyx", ignore=shutil.ignore_patterns(
            "__pycache__", ".env*", "*.db*", "*.sqlite*", "*.duckdb*"))
        (root / "data").mkdir()
        (root / "sitecustomize.py").write_text(GUARD)
        site = root / "web"
        shutil.copytree(ROOT / "web/.next", site / ".next", ignore=shutil.ignore_patterns("cache", "dev", ".env*"))
        shutil.copy(ROOT / "web/package.json", site)
        for name in ("node_modules", "public"):
            (site / name).symlink_to(ROOT / "web" / name, target_is_directory=True)
        with socket.socket() as front, socket.socket() as back:
            front.bind(("127.0.0.1", 0))
            back.bind(("127.0.0.1", 0))
            wp, ap = str(front.getsockname()[1]), str(back.getsockname()[1])
        web, api = "http://127.0.0.1:" + wp, "http://127.0.0.1:" + ap
        base = dict(PATH=os.environ["PATH"], HOME=str(root), TMPDIR=str(root))
        with local_signing_keys(root) as (issuer, credential):
            env = dict(base, PYTHONPATH=str(root), PRAMANYX_SKIP_DOTENV="1", PRAMANYX_WEB_URL=web,
                       PRAMANYX_STATE_DIR=str(root / "data"), PRAMANYX_PORT=ap, PRAMANYX_CORS_ORIGINS=web,
                       PRAMANYX_DISABLE_SCHEDULERS="1", PRAMANYX_EMBED_BACKEND="disabled",
                       PRAMANYX_REQUIRE_IDENTITY="1", PRAMANYX_DEPLOYMENT_ORG="default",
                       PRAMANYX_SCIM_TOKEN=secrets.token_urlsafe(40), PRAMANYX_SECRET_KEY=Fernet.generate_key().decode(),
                       PRAMANYX_OIDC_ISSUER=issuer, PRAMANYX_OIDC_AUDIENCE="pipeline-ui",
                       PRAMANYX_OIDC_ORG_CLAIM="tenant", SSL_CERT_FILE=str(root / "issuer.pem"),
                       REQUESTS_CA_BUNDLE=str(root / "issuer.pem"))
            with subprocess.Popen([sys.executable, "-B", str(Path(__file__).resolve()), "--seed"], text=True, cwd=root, env=env,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
                for line in proc.stdout:
                    if line.strip() == "ready":
                        break
                else:
                    raise RuntimeError("Synthetic Slack setup failed")
                result, _ = proc.communicate(credential(READER) + "\n", timeout=90)
                assert proc.returncode == 0
                state = json.loads(result.strip().splitlines()[-1])
            front_cmd = ["node", "node_modules/next/dist/bin/next", "start", "--hostname", "127.0.0.1", "--port", wp]
            back_cmd = [sys.executable, "-c", CHECK + "import uvicorn; uvicorn.main()", "pramanyx.api:app",
                        "--host", "127.0.0.1", "--port", ap, "--no-access-log", "--timeout-graceful-shutdown", "4"]
            front_env = dict(base, NEXT_TELEMETRY_DISABLED="1", NEXT_PUBLIC_API_URL=api, PRAMANYX_API_URL=api)
            with (server(root, "web", front_cmd, site, front_env, "Ready in"),
                  ExitStack() as backend, sync_playwright() as p):
                def restart():
                    backend.close()
                    backend.enter_context(server(root, "api", back_cmd, root, env, "Uvicorn running on"))
                restart()
                browser = p.chromium.launch(channel="chrome", headless=True, env=base, args=[
                    "--disable-background-networking", "--no-proxy-server",
                    "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])
                try:
                    exercise(browser, web, api, credential, state, output, restart)
                finally:
                    browser.close()


if __name__ == "__main__":
    if sys.argv[1:] == ["--seed"]:
        seed()
    else:
        run(Path(sys.argv[1]))
