"""Offline #46 rehearsal. Launch without arguments using .venv/bin/python -I -S -B."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

CONNECTION = "trial46"
ORG = "lab46"
# name, initial incoming posts, partial read count, mute
TEAMS = (("Dispatch", 45, 20, False), ("Returns", 7, 3, True))
STAGES = ("desktop", "mobile", "reconnect", "boundary")


def launch():
    source = Path(__file__).resolve().parents[1]
    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    # -S on Python 3.11 leaves sys.prefix pointing at the base interpreter.
    # Follow the active venv launcher without resolving its Python symlink.
    env_root = Path(sys.executable).parent.parent
    packages = env_root / "lib" / version / "site-packages"
    if not (env_root / "pyvenv.cfg").is_file() or not packages.is_dir():
        sys.exit("Run with source/.venv/bin/python")
    with tempfile.TemporaryDirectory(prefix="pramanyx-46-") as tmp:
        root = Path(tmp).resolve()
        for folder in ("state", "home", "tmp"):
            (root / folder).mkdir()
        script = root / "trial46.py"
        shutil.copyfile(__file__, script)
        # No repository data, configuration, native caches, dotfiles or symlinks.
        for path in (source / "pramanyx").rglob("*"):
            rel = path.relative_to(source)
            if path.is_symlink() or any(p.startswith(".") or p == "__pycache__" for p in rel.parts):
                continue
            if path.suffix == ".py" or str(rel) in {"pramanyx/connectors/catalog.json",
                                                   "pramanyx/ontology/operations.yaml"}:
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, root / rel)
        env = dict(TRIAL_PARENT=str(root.parent), PATH="/usr/bin:/bin", HOME=str(root / "home"), TMPDIR=str(root / "tmp"),
                   PRAMANYX_STATE_DIR=str(root / "state"), PRAMANYX_SYSTEM_DB=str(root / "state/system.db"),
                   PRAMANYX_SECRET_KEY_FILE=str(root / "state/scratch.key"), PRAMANYX_SKIP_DOTENV="1",
                   PRAMANYX_DISABLE_SCHEDULERS="1", PRAMANYX_EMBED_BACKEND="disabled",
                   PRAMANYX_LLM_MODEL_FETCH="0", PRAMANYX_AUTOSEED="0", PRAMANYX_FALLBACK_BACKENDS="none")
        for stage in STAGES:
            subprocess.run([sys.executable, "-I", "-S", "-B", str(script), stage, str(packages)],
                           cwd=root, env=env, check=True, timeout=180)


def offline(event, args):
    if event.startswith(("socket.", "subprocess.", "os.exec", "os.spawn", "os.system", "os.posix_spawn")):
        raise RuntimeError("Offline rehearsal only")
    if event == "open" and not isinstance(args[0], int):
        if args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC):
            if not Path(os.fsdecode(args[0])).resolve().is_relative_to(Path.cwd()):
                raise RuntimeError("Write outside scratch")


def session(connection, request, response):
    """Use synthetic scope instead of accounts, the installed catalog or authorization setup."""
    from pramanyx.record.mission_review import TeamChannels

    scope = (ORG, request.team, request.actor, "synthetic46")

    def visible(name):
        return name == CONNECTION

    return scope, visible, TeamChannels(connection, scope, visible)


class Reader:
    """Fresh handler calls. Only persisted backend state crosses the device boundary."""

    def __init__(self, team, person):
        from pramanyx.routers import record

        self.team = team
        self.actor = f"user:{team}-{person}"
        self.record = record
        self.audience = session(CONNECTION, self, None)[2].audience

    def view(self, target=""):
        return self.record.team_channels(CONNECTION, self, None, target=target)

    def send(self, text, channel="Updates", **fields):
        from pramanyx.record.mission_review import MissionPost

        body = MissionPost(kind="message", text=text, audience=self.audience, channel=channel, **fields)
        assert self.record.post_team_channel(CONNECTION, self, None, body) == {"saved": True}

    def change(self, action, post="", channel="Updates", **fields):
        from pramanyx.record.collab_hub import Change, manage

        body = Change(action=action, destination="team", subject=CONNECTION, channel=channel,
                      audience=self.audience, post=post, **fields)
        return manage(CONNECTION, body, self, None)["changed"]

    def page(self, **filters):
        from pramanyx.record.collab_hub import Search, find

        return find(CONNECTION, Search(**filters), self, None)

    def check(self, expected, **filters):
        """Expected IDs come from the authored manifest, never search output."""
        ids, positions, pages = [], [], []
        before = filters.pop("before", "")
        while True:
            result = self.page(before=before, **filters)
            batch = result["items"]
            assert not result["limited"] and len(batch) <= 40
            pages.append(len(batch))
            ids.extend(item["id"] for item in batch)
            positions.extend(item["pos"] for item in batch)
            assert len(ids) == len(set(ids)) and len(ids) <= len(expected), (self.team, filters, pages)
            if not result["more"]:
                break
            assert len(batch) == 40
            before = batch[-1]["pos"]
        assert positions == sorted(positions, reverse=True)
        assert set(ids) == set(expected), (self.team, filters, len(ids), len(expected))
        return ids, pages


def refused(status, fn, *args, **kwargs):
    from fastapi import HTTPException

    try:
        fn(*args, **kwargs)
    except HTTPException as exc:
        assert exc.status_code == status, exc.status_code
    else:
        raise AssertionError(f"Expected {status}")


def emit(**fields):
    print(json.dumps(fields, sort_keys=True), flush=True)


def desktop(team, n, cut, muted):
    reader, lead, peer = (Reader(team, who) for who in ("reader", "lead", "peer"))
    texts = [f"{team} checkpoint {i:02d}" for i in range(n)]
    for i, text in enumerate(texts):
        (lead if i % 2 == 0 else peer).send(text)
    reader.send(f"{team} own note")
    posts = reader.view()["posts"]
    assert [p["text"] for p in posts] == texts + [f"{team} own note"]
    ids = [p["id"] for p in posts]
    root = ids[0]
    assert reader.change("read", ids[cut-1])
    assert not reader.change("read", ids[-1])  # an outgoing message cannot acknowledge incoming posts
    assert reader.change("save", root, active=True)
    assert reader.change("follow", root, active=True)
    if muted:
        assert reader.change("mute", active=True)
    reader.check([] if muted else ids[cut:n], show="Unread")
    # While the first device is away, correct an already read message and add two incoming posts.
    assert lead.change("edit", root, text=f"{team} revised decision")
    refused(409, lead.change, "edit", root, text="Stale wording")
    refused(403, peer.change, "edit", root, text="Other author")
    peer.send(f"{team} handoff", reply_to=root)
    lead.send(f"{team} checklist", attachment={"name": "batch46.csv", "data": "eAo="})
    final = lead.view()["posts"]
    assert [p["id"] for p in final[:-2]] == ids
    assert [p["text"] for p in final[-2:]] == [f"{team} handoff", f"{team} checklist"]
    emit(stage="desktop", team=team, incoming=n, read=cut, muted=muted, arrivals=2)
    return [p["id"] for p in final]


def mobile(team, n, cut, muted, ids, foreign):
    reader, peer = Reader(team, "reader"), Reader(team, "peer")
    data = reader.view()
    posts = data["posts"]
    assert [p["id"] for p in posts] == ids
    root, reply, file_id = ids[0], ids[-2], ids[-1]
    assert posts[0]["history"] == [f"{team} checkpoint 00"] and posts[-2]["reply_to"] == root
    state = next(c for c in data["channels"] if c["name"] == "Updates")
    assert state["read_through"] == posts[cut-1]["at"] + "/" + ids[cut-1]
    assert state["muted"] == muted and state["saved"] == state["following"] == [root]
    remaining = [reply] if muted else ids[cut:n] + [reply, file_id]
    unread, _ = reader.check(remaining, show="Unread")
    assert unread == remaining[::-1]
    reader.check([root], show="Saved")
    reader.check([root, reply], show="Following")
    peer.check([], show="Saved")
    peer.check([], show="Following")
    reader.check([root], query="REVISED decision")
    old, _ = reader.check([], query="checkpoint 00")
    reader.check([file_id], query="BATCH46.csv", show="Files")
    reader.check(ids[1:n:2], sender="PEER", room="updates", query="CHECKPOINT")
    reader.check([], query="checkpoint", room="General")
    foreign_hits, _ = reader.check([], query=foreign)
    day = posts[-2]["at"][:10]
    reader.check([reply], query="handoff", since=day, until=day)
    refused(422, reader.page, since="2026-02-02", until="2026-02-01")
    # Frozen snapshot. Compare every ID and order over all pages, including the reader's own note.
    found, pages = reader.check(ids, query=team)
    assert found == ids[::-1]
    if muted:
        assert reader.change("mute", active=False)
        reader.check(ids[cut:n] + [reply, file_id], show="Unread")
    assert reader.change("read", file_id)
    reader.check([], show="Unread")
    # Two fresh posts wait while the first device is still offline. One is in another room.
    peer.send(f"{team} second shift")
    peer.send(f"{team} shift summary", channel="General")
    pending = reader.view()["posts"][-2:]
    assert [p["text"] for p in pending] == [f"{team} second shift", f"{team} shift summary"]
    emit(stage="mobile", team=team, eligible=len(remaining), unread=len(unread),
         authored=len(ids), found=len(found), pages=pages, old_wording_hits=len(old), foreign_hits=len(foreign_hits))
    return [p["id"] for p in pending]


def reconnect(team, ids, foreign_ids, pending):
    reader = Reader(team, "reader")
    stale = reader.change("read", ids[1])
    assert not stale
    assert not reader.change("read", ids[-1])  # repeated acknowledgement
    refused(404, reader.change, "save", foreign_ids[0], active=True)
    refused(404, session(CONNECTION, reader, None)[2].attachment, foreign_ids[-1])
    reader.check(pending, show="Unread")
    reader.check(pending[:1], show="Unread", room="Updates")
    # The exact channel name and the existing display-title substring both work.
    general, _ = reader.check(pending[1:], show="Unread", room="gEnErAl")
    title, _ = reader.check(pending, show="Unread", room="Team")
    reader.check(pending[1:], show="Unread", room="Team", query="shift summary")
    assert reader.change("read", pending[0])
    remaining, _ = reader.check(pending[1:], show="Unread")
    assert reader.change("read", pending[1], channel="General")
    reader.check([], show="Unread")
    reader.check([ids[0]], show="Saved")
    reader.check([ids[0], ids[-2]], show="Following")
    assert reader.check(ids + pending)[0] == (ids + pending)[::-1]
    # An edit is searchable at its original position. Does it resurface for an existing reader?
    assert Reader(team, "lead").change("edit", ids[2], text=f"{team} corrected amount")
    corrected, _ = reader.check([ids[2]], query="corrected amount")
    resurfaced, _ = reader.check([], show="Unread")
    link = reader.page(query="corrected amount")["items"][0]
    opened = reader.view(link["channel"] + "." + link["id"])
    target, = [p for p in opened["posts"] if p["id"] == link["id"]]
    assert target["text"] == f"{team} corrected amount" and target["history"] == [f"{team} checkpoint 02"]
    emit(stage="reconnect", team=team, stale_advanced=stale, pending=len(pending),
         general_filter_hits=len(general), team_filter_hits=len(title),
         remaining_after_updates=len(remaining), correction_search_hits=len(corrected), correction_unread=len(resurfaced))


def boundary():
    from pramanyx.record import collab_hub as hub

    author, reader = Reader("Boundary", "lead"), Reader("Boundary", "reader")
    for i in range(5001):
        author.send(f"marker-{i:05d}", channel="General")
    view = reader.view()
    texts = {p["text"] for p in view["posts"]}
    missing = {f"marker-{i:05d}" for i in range(5001)} - texts
    assert len(view["posts"]) == len(texts) == 5000 and len(missing) == 1 and view["limited"]
    # Confirm the omitted marker really exists in the same ledger outside the default scan window.
    room = session(CONNECTION, reader, None)[2]
    full = room.ledger.artifacts_by_key_prefix(room._prefix("mission_post"), kind="mission_post", limit=5002)
    assert len(full) == 5001
    visible = {p["id"] for p in view["posts"]}
    omitted, = [row for row in full if row["id"] not in visible]
    marker, = missing
    assert room._read("mission_post", omitted)["text"] == marker
    exact, _ = reader.check([omitted["id"]], query=marker)
    unread, _ = reader.check([omitted["id"]], query=marker, show="Unread")
    expected = [r["id"] for r in sorted(full, key=lambda r: (r["created_at"], r["id"]), reverse=True)]
    found, pages = reader.check(expected, query="marker-")
    assert found == expected
    # Keyset continuation must exclude a new arrival, even when it matches.
    first = reader.page(query="marker-")
    before = first["items"][-1]["pos"]
    author.send("marker-arrival", channel="General")
    second = reader.page(query="marker-", before=before)
    assert [item["id"] for item in second["items"]] == expected[40:80]
    assert reader.page(query="marker-")["items"][0]["text"] == "marker-arrival"
    Reader("Dispatch", "reader").check([], query="marker-", before=before)
    # Scale down the budgets for deterministic exhaustion controls.
    with patch.object(hub, "_POST_LIMIT", 41):
        dense = reader.page(query="marker-")
        assert dense["more"] and not dense["limited"] and len(dense["items"]) == 40
        sparse = reader.page(query="marker-00000")
        assert sparse == {"items": [], "limited": True, "more": False}
    with patch.object(hub, "_HEADER_LIMIT", 40):
        assert reader.page(query="absent") == {"items": [], "limited": True, "more": False}
    emit(stage="boundary", stored=len(full), visible=len(texts), omitted=len(missing),
         omitted_exact_hits=len(exact), omitted_unread_hits=len(unread), search_ids=len(found),
         pages=len(pages), final_page=pages[-1], sparse_limited=sparse["limited"])
    open_omitted(reader, author, omitted["id"], marker)


def open_omitted(reader, author, root, marker):
    from fastapi import HTTPException
    from pramanyx.record import mission_review as mr

    hit, = reader.page(query=marker)["items"]
    channel = hit["channel"]
    root_link = channel + "." + root
    assert hit["id"] == root
    opened = reader.view(root_link)
    assert opened["limited"] and len(opened["posts"]) == 5001
    assert [p["text"] for p in opened["posts"] if p["id"] == root] == [marker]
    assert reader.change("read", root, "General")
    # Fix only the post's natural-key suffix. Keep the product's actual ID,
    # reply checks, storage, timestamps and encryption. Both records lie outside the scan.
    with patch.object(mr, "uuid") as keys:
        keys.uuid4.return_value.hex = "f" * 32
        author.send("outside reply", channel="General", reply_to=root)
    reply, = reader.page(query="outside reply", show="Unread")["items"]
    child = reply["id"]
    link = channel + "." + child
    assert not {root, child}.intersection(p["id"] for p in reader.view()["posts"])
    conversation = reader.view(link)
    thread = [p["id"] for p in conversation["posts"] if p["id"] == root or p.get("reply_to") == root]
    assert thread == [root, child] and len(conversation["posts"]) == 5002
    assert reader.change("save", child, "General", active=True)
    assert reader.change("follow", child, "General", active=True)
    assert reader.change("read", child, "General")
    assert not reader.change("read", root, "General")
    state = reader.view(link)["channels"][0]
    assert state["saved"] == [child] and state["following"] == [root]
    assert state["read_through"] == reply["pos"]
    reader.check([child], show="Saved")
    reader.check([], show="Unread", query="outside reply")
    author.check([], show="Saved")
    assert reader.change("save", child, "General", active=False)
    reader.check([], show="Saved")
    # Simulate a newly denied session at the existing boundary. Do not change any grants.
    with patch.object(reader.record, "channel_session", side_effect=HTTPException(403)):
        refused(403, reader.view, link)
        refused(403, reader.change, "save", child, "General", active=True)
        refused(403, reader.change, "read", child, "General")
    reader.check([], show="Saved")
    other = Reader("Dispatch", "reader")
    refused(404, other.view, link)
    refused(404, other.change, "read", child, "General")
    refused(404, reader.change, "save", child, "Updates", active=True)
    room = session(CONNECTION, reader, None)[2]
    refused(404, reader.view, room._channel_id("Updates") + "." + child)
    refused(404, reader.view, channel + ".absent")
    emit(stage="open", root_count=len(opened["posts"]), reply_count=len(conversation["posts"]),
         thread_size=len(thread), saved=len(state["saved"]), followed=len(state["following"]),
         read=state["read_through"] == reply["pos"])


def consistency():
    from pramanyx.record import collab_hub as hub

    author, reader = Reader("Ties", "lead"), Reader("Ties", "reader")
    with patch("pramanyx.kernel.ledger._now", return_value="2026-01-01T12:00:00+00:00"):
        for i in range(81):
            author.send(f"same instant {i}", channel="General")
    ids = sorted((post["id"] for post in reader.view()["posts"]), reverse=True)
    actual, pages = reader.check(ids, query="same instant")
    assert actual == ids

    # Sealed synthetic historical records exercise the reader projection only.
    # No agent, external conversation, inference or provider is involved.
    other = Reader("Projection", "reader")
    room = session(CONNECTION, other, None)[2]
    question = room._write("mission_post", "question", dict(
        text="fixture question", sender=other.actor, ask_connection=CONNECTION, slack_root=True), room.subject)
    other.send("unrelated intervening post", channel="General")
    answer = room._write("mission_post", "answer", dict(
        text="raw fixture estimate", sender="agent:fixture", agent="fixture", reply_to=question,
        answer_to=question, warnings=["semantic check answered at the time limit"]), room.subject)
    with patch.object(hub, "_BATCH", 1):
        other.check([], query="raw fixture estimate")
        safe, _ = other.check([answer], query="left out the estimate")
        with patch.object(hub, "_POST_LIMIT", 1):
            assert other.page(query="raw fixture estimate") == {"items": [], "more": False, "limited": True}
    opened = other.view(room._channel_id("General") + "." + answer)
    assert "raw fixture estimate" not in json.dumps(opened)
    assert len(opened["posts"]) == 3
    emit(stage="consistency", tied=len(actual), pages=pages, projected=len(safe))


def target_scopes():
    """Use already-resolved synthetic rooms, without configuring accounts or grants."""
    from pramanyx.record import collab_agents, mission_review as mr, private_channels as pc
    from pramanyx.routers import record

    client = Reader("Scoped", "reader")
    team = session(CONNECTION, client, None)[2]
    people = [client.actor, "user:synthetic-peer"]
    inbox = SimpleNamespace(org=ORG, connection=CONNECTION, ledger=team.ledger, who=client.actor,
                            scope=team.scope, keys={p: p for p in people})
    private = pc.PrivateChannel(inbox, people, "room46", "Two readers")
    changed = pc.PrivateChannel(inbox, people[:1], "room46", "New audience")
    direct = collab_agents.AgentChat(team, {"id": "synthetic", "name": "Fixture"})
    m = SimpleNamespace(id="mission46", version=1, key="mission-key46", owner=client.actor,
                        written_by=client.actor, scope=SimpleNamespace(connections=[CONNECTION]))
    mission = mr.Review(m, (ORG, client.team, "local:" + client.actor[5:], "synthetic46"), lambda _: True)
    mission.decisions = []

    def seed(room, key, **fields):
        post = dict(text="fixture " + key, sender=room.who, channel="General") | fields
        return room._write("mission_post", key, post, room.subject)

    def link(room, post):
        return room._channel_id("General") + "." + post

    original = seed(private, "old")
    latest = seed(private, "old")
    refused(404, pc.private_discussion, private, link(private, original))
    refused(404, pc.private_discussion, changed, link(changed, latest))
    refused(404, pc.private_discussion, private, link(changed, latest))
    current = pc.private_discussion(private, link(private, latest))
    assert [p["id"] for p in current["posts"]] == [latest]
    foreign = seed(team, "other-room")
    refused(404, pc.private_discussion, private, link(private, foreign))
    bad_parent = seed(team, "invalid-parent", reply_to=latest)
    refused(404, client.view, link(team, bad_parent))
    preference = team._write("mission_pin", "test", dict(active=True), foreign)
    refused(404, client.view, link(team, preference))
    refused(404, client.view, "incomplete")

    agent_id = seed(direct, "private-binding", metric_binding={"field": "fixture"})
    projected = pc.private_discussion(direct, link(direct, agent_id))
    assert "metric_binding" not in projected["posts"][0]
    mission_id = seed(mission, "review")
    for compact in (True, False):
        data = record.mission_discussion(mission, compact=compact, target=link(mission, mission_id))
        assert ("comparisons" in data) != compact
        assert [post["id"] for post in data["posts"]] == [mission_id]
    refused(404, record.mission_discussion, mission, True, link(mission, latest))
    emit(stage="targets", private_current=len(current["posts"]), mission_views=2,
         binding_visible="metric_binding" in projected["posts"][0])


def worker(stage, packages):
    root = Path.cwd()
    if (not __debug__ or str(root.parent) != os.environ.get("TRIAL_PARENT") or not root.name.startswith("pramanyx-46-")
            or Path(__file__).resolve() != root / "trial46.py" or stage not in STAGES
            or os.environ.get("HOME") != str(root / "home")
            or os.environ.get("PRAMANYX_STATE_DIR") != str(root / "state")):
        sys.exit("Launch the original script without arguments.")
    sys.addaudithook(offline)
    sys.path[:0] = [str(root), packages]
    logging.disable(logging.INFO)
    from pramanyx.org.context import using_org
    from pramanyx.record import collab_agents
    from pramanyx.routers import record

    manifest = root / "state/ids.json"
    arrivals = root / "state/arrivals.json"
    with (using_org(ORG), patch.object(record, "channel_session", session),
          patch.object(record.PC, "_inbox", return_value=None), patch.object(collab_agents, "directory", return_value=[])):
        if stage == "desktop":
            manifest.write_text(json.dumps({t[0]: desktop(*t) for t in TEAMS}))
        elif stage == "boundary":
            boundary()
            consistency()
            target_scopes()
        else:
            ids = json.loads(manifest.read_text())
            pending = {} if stage == "mobile" else json.loads(arrivals.read_text())
            for scenario in TEAMS:
                team = scenario[0]
                other, = set(ids) - {team}
                if stage == "mobile":
                    pending[team] = mobile(*scenario, ids[team], other)
                else:
                    reconnect(team, ids[team], ids[other], pending[team])
            if stage == "mobile":
                arrivals.write_text(json.dumps(pending))


if __name__ == "__main__":
    if len(sys.argv) == 1:
        launch()
    elif len(sys.argv) == 3:
        worker(*sys.argv[1:])
    else:
        sys.exit("Run without arguments")
