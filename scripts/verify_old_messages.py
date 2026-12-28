"""#46 signed Chrome rehearsal for the parent runner.

From source with the isolated web harness prepared for verify_reader_scope:
.venv/bin/python -B scripts/verify_old_messages.py /private/tmp/NEW-output-directory

Uses the helper's disposable Finance fixture, signed context and API restart.
The only interactive mutations are personal read and bookmark changes.
"""
import argparse
from contextlib import chdir
import inspect
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from urllib.parse import parse_qs, urlencode, urlsplit

ROOT_TEXT = "Old46 original shift handoff"
REPLY_TEXT = "Old46 reconcile the early return"
NEWER_TEXT = "Later shift still waiting"
QUERY = "Old46"


def seed_history(room, root_text, reply_text, newer_text, query):
    """Fixture only. Store sealed records directly, with no send, buzz or delivery."""
    def write(key, text, channel="General", **fields):
        return room._write("mission_post", key, dict(
            text=text, channel=channel, sender=room.who, **fields), room.subject)

    # Created first, but deliberately last in natural-key order. The ordinary
    # 5,000-row view must omit both, regardless of random ledger artifact IDs.
    root = write("z46-root", root_text)
    reply = write("z46-reply", reply_text, reply_to=root)
    # The search spans channels. Keep the selected channel small enough to
    # exercise actual focus and scrolling without rendering 5,000 buttons.
    for i in range(4999):
        text = f"{query} later check {i}" if i < 40 else f"Routine check {i}"
        write(f"a46-{i:04d}", text, "Archive")
    newer = write("b46-later", newer_text)
    ordinary = room.discussion()
    ids = {p["id"] for p in ordinary["posts"]}
    assert ordinary["limited"] and len(ids) == 5000
    assert newer in ids and not ids.intersection((root, reply))
    return dict(cid=room.connection, channel=room._channel_id("General"),
                root=root, reply=reply, newer=newer)


def seed_script(base):
    """Build a seed for the helper's short-lived child process only."""
    entry = "print(seed())"
    if base.count(entry) != 1:
        raise RuntimeError("Check the signed measure fixture entry point.")
    return """
import json, os
from pathlib import Path
here = Path.cwd().resolve()
assert here.name.startswith("reader-scope-") and Path("/private/tmp") in here.parents
assert Path.home().resolve() == here and Path(os.environ["PRAMANYX_STATE_DIR"]).resolve() == here / "data"
assert os.environ["PRAMANYX_SKIP_DOTENV"] == "1"
os.environ.update(PRAMANYX_DISABLE_SCHEDULERS="1", PRAMANYX_EMBED_BACKEND="disabled")
""" + base.replace(entry, "cid = seed()") + "\n" + inspect.getsource(seed_history) + """
from pramanyx.org.context import set_actor, set_user_id
from pramanyx.workspace.context import set_workspace_id
from pramanyx.db.connection import result_cache_tenancy
from pramanyx.record.mission_review import TeamChannels
reader = "finance@example.invalid"
set_actor(reader)
set_user_id(reader)
set_workspace_id("default")
# A historical fixture author only. No additional account or grant is required.
scope = ("default", "default", "user:history46@example.invalid", result_cache_tenancy() or "")
room = TeamChannels(cid, scope, lambda key: key == cid)
""" + f"print(json.dumps(seed_history(room, {ROOT_TEXT!r}, {REPLY_TEXT!r}, {NEWER_TEXT!r}, {QUERY!r})))\n"


def button(container, name):
    return container.get_by_role("button", name=name, exact=True)


def journey(page, seeded, reader, expected, out):
    from playwright.sync_api import expect
    from verify_reader_scope import ORIGIN, PORT

    fixture = json.loads(seeded)
    cid, channel = fixture["cid"], fixture["channel"]
    reply, root = fixture["reply"], fixture["root"]
    link = channel + "." + reply
    restart = out.name == "restart"
    assert reader == "Finance" and out.name in {"initial", "restart"}
    find_path = f"/record/collab/{cid}/find"
    manage_path = f"/record/collab/{cid}/manage"
    room_path = f"/record/team-channels/{cid}"
    page.set_default_timeout(45000)

    def local_only(route):
        request = route.request
        url = urlsplit(request.url)
        allowed = (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1"}
                   and url.port in {urlsplit(ORIGIN).port, PORT})
        if allowed and request.method in {"GET", "HEAD", "OPTIONS"}:
            return route.continue_()
        if allowed and request.method == "POST":
            if url.path == find_path:
                return route.continue_()
            if url.path == manage_path:
                change = request.post_data_json
                if (change.get("destination") == "team" and change.get("channel") == "General"
                        and change.get("subject") == cid and change.get("post") == reply
                        and change.get("action") in {"save", "read"}):
                    return route.continue_()
        return route.abort()

    if not restart:
        page.context.route("**/*", local_only)
    page.set_viewport_size({"width": 390, "height": 844} if restart else {"width": 1460, "height": 970})
    page.goto(ORIGIN + "/coworker?" + urlencode(
        {"view": "channels", "workspace_id": "default", "conn": cid}), timeout=60000)

    def result(event):
        response = event.value
        assert response.ok, (response.status, urlsplit(response.url).path)
        return response.json()

    def posted(response, path, **fields):
        if response.request.method != "POST" or urlsplit(response.url).path != path:
            return False
        payload = response.request.post_data_json
        return all(payload.get(key) == value for key, value in fields.items())

    def search(term, show="All", before=None):
        with page.expect_response(lambda r: posted(
                r, find_path, query=term, show=show, before=before)) as event:
            if before:
                button(feed, "Older").click()
            else:
                feed.get_by_label("Search across conversations", exact=True).fill(term)
                button(feed, "Search").click()
        data = result(event)
        assert not data["limited"]
        expect(feed.get_by_role("article")).to_have_count(len(data["items"]), timeout=30000)
        return data

    def room_response(response):
        url = urlsplit(response.url)
        return (response.request.method == "GET" and url.path == room_path
                and parse_qs(url.query).get("target") == [link])

    def manage(name, action, **extra):
        with page.expect_response(lambda r: posted(
                r, manage_path, action=action, post=reply, **extra)) as event:
            button(target, name).click()
        assert result(event)["changed"] is True

    if restart:
        button(page, "Show conversations").click()
    button(page, "View Search messages").click()
    feed = page.get_by_role("region", name="Search messages", exact=True)
    if not restart:
        first = search(QUERY)
        assert first["more"] and len(first["items"]) == 40
        assert len({row["id"] for row in first["items"]}) == 40
        assert not {root, reply}.intersection(row["id"] for row in first["items"])
        older = search(QUERY, before=first["items"][-1]["pos"])
        assert not older["more"] and [row["id"] for row in older["items"]] == [reply, root]
        assert all(row["unread"] and row["channel"] == channel for row in older["items"])
        hit = older["items"][0]
        expect(feed.get_by_text(ROOT_TEXT, exact=True)).to_be_visible(timeout=30000)
    else:
        # A bookmark in the browser alone cannot satisfy the server's Saved filter.
        feed.get_by_role("combobox", name="Message type").click()
        page.get_by_role("option", name="Saved", exact=True).click()
        saved = search(REPLY_TEXT, "Saved")
        hit, = saved["items"]
        assert hit["id"] == reply and not hit["unread"] and not saved["more"]
    row = feed.get_by_role("article").filter(has_text=REPLY_TEXT)
    expect(row).to_have_count(1, timeout=30000)
    row.scroll_into_view_if_needed()
    page.screenshot(path=out / "old-result.png")
    with page.expect_response(room_response) as opened:
        button(row, "Open message").click()
    data = result(opened)
    assert data["limited"] and data["by"] == "user:finance@example.invalid"
    posts = [p for p in data["posts"] if p["id"] in {root, reply}]
    assert [p["id"] for p in posts] == [root, reply] and posts[1]["reply_to"] == root
    state, = [c for c in data["channels"] if c["id"] == channel]
    thread = page.get_by_test_id("mission-thread")
    target = thread.locator('[tabindex="-1"]').filter(has_text=REPLY_TEXT)
    expect(target).to_be_focused(timeout=30000)
    expect(target).to_be_in_viewport(timeout=20000)
    expect(thread.get_by_text(ROOT_TEXT, exact=True)).to_be_visible(timeout=20000)
    assert parse_qs(urlsplit(page.url).query)["missionMessage"] == [link]
    page.screenshot(path=out / "opened-reply.png")
    if not restart:
        assert reply not in state["saved"] and not state["read_through"]
        manage("Mark read through here", "read")
        manage("Save message", "save", active=True)
        expect(button(target, "Remove from saved")).to_be_visible(timeout=30000)
        button(thread, "Reply in thread (1)").click()
        expect(button(thread, "All messages")).to_be_visible(timeout=20000)
        with page.expect_response(room_response) as refreshed:
            button(page, "Refresh thread").click()
        refreshed_state, = [c for c in result(refreshed)["channels"] if c["id"] == channel]
        assert refreshed_state["read_through"] == hit["pos"] and reply in refreshed_state["saved"]
        expect(thread.get_by_text(REPLY_TEXT, exact=True)).to_be_visible(timeout=20000)
        page.screenshot(path=out / "thread-refresh.png")
        print("PASS older page, linked root and reply, partial read, save and thread refresh", flush=True)
    else:
        assert state["read_through"] == hit["pos"] and reply in state["saved"]
        expect(button(target, "Mark read through here")).to_have_count(0)
        later = thread.get_by_test_id("channel-thread").filter(has_text=NEWER_TEXT)
        expect(button(later, "Mark read through here")).to_be_visible(timeout=20000)
        manage("Remove from saved", "save", active=False)
        expect(button(target, "Save message")).to_be_visible(timeout=30000)
        print("PASS signed restart, narrow Saved result, retained cursor, later unread and unsave", flush=True)
    page.goto("about:blank")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Fresh private directory under /private/tmp")
    args = parser.parse_args()
    output = args.output.resolve()
    if not __debug__ or Path("/private/tmp") not in output.parents:
        parser.error("Use a private output directory under /private/tmp and enable assertions.")
    os.umask(0o077)
    source = Path(__file__).resolve().parents[1]
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    if output.stat().st_uid != os.getuid() or output.stat().st_mode & 0o077 or any(output.iterdir()):
        parser.error("Use a fresh empty directory owned by this user with mode 0700.")
    with tempfile.TemporaryDirectory(prefix="old-messages-46-", dir="/private/tmp") as temp:
        root = Path(temp)
        os.environ.clear()
        os.environ.update(PATH="/usr/bin:/bin:/usr/sbin:/sbin", HOME=temp, TMPDIR=temp,
                          PRAMANYX_DISABLE_SCHEDULERS="1", PRAMANYX_EMBED_BACKEND="disabled",
                          PRAMANYX_SKIP_DOTENV="1")
        tempfile.tempdir = temp
        sys.path.insert(0, str(source / "scripts"))
        from verify_measures import SEED
        from verify_reader_scope import verify_signed

        # verify_signed copies its working tree into the disposable installation.
        # Stage only product code and the two shipped package definitions.
        for path in (source / "pramanyx").rglob("*"):
            rel = path.relative_to(source)
            if path.is_symlink() or any(p.startswith(".") or p == "__pycache__" for p in rel.parts):
                continue
            if path.suffix == ".py" or str(rel) in {"pramanyx/connectors/catalog.json",
                                                   "pramanyx/ontology/operations.yaml"}:
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, root / rel)
        with chdir(root):
            verify_signed(output, source / "tests/fixtures/measure_scope.py", seed_script(SEED),
                          {"Finance": None}, journey)


if __name__ == "__main__":
    main()
