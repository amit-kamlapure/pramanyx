"""Private roadmap #35 check. Run with Python 3.11 from source, no server required.

Exit 1 for observed product gaps, after reporting all cases. Inputs are synthetic.
Only the two rejection cases script the built-in faux provider. No browser or model.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

SUBJECT = "Show receipts by region in April 2026."
CHOICE = "Gross Revenue"
PROMPT = "Which approved metric do you mean? Use its full name."
MIXED = "Show the order amounts for each region."
GROUNDED = "List order amounts by region"
GAPS: list[str] = []


def launch():
    source = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(dir="/private/tmp", prefix="pramanyx-35-") as tmp:
        root = Path(tmp)
        for name in ("home", "tmp", "data", "scripts"):
            (root / name).mkdir()
        (root / ".venv").symlink_to(source / ".venv", target_is_directory=True)
        script = Path(__file__)
        shutil.copyfile(script, root / "scripts" / script.name)
        package = source / "pramanyx"
        for file in package.rglob("*"):
            rel = file.relative_to(source)
            if any(p.startswith(".") or p == "__pycache__" for p in rel.parts):
                continue
            if file.suffix == ".py" or rel.as_posix() in {
                "pramanyx/connectors/catalog.json", "pramanyx/ontology/operations.yaml"
            }:
                if file.is_file() and not file.is_symlink():
                    (root / rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(file, root / rel)

        # Do not inherit account, provider, key, configuration or store overrides.
        env = dict(
            PATH="/usr/bin:/bin", HOME=str(root / "home"), TMPDIR=str(root / "tmp"),
            PRAMANYX_LOCAL_USER="reader35", PRAMANYX_SKIP_DOTENV="1",
            PRAMANYX_DISABLE_SCHEDULERS="1", PRAMANYX_EMBED_BACKEND="disabled",
            PRAMANYX_BACKEND="faux", PRAMANYX_LLM_MAX_RETRIES="0",
            PRAMANYX_FALLBACK_BACKENDS="none", PRAMANYX_LLM_MODEL_FETCH="0",
            PRAMANYX_STATE_DIR=str(root / "data"),
            PRAMANYX_METRICS_PATH=str(root / "data" / "instance35.json"),
            # Ephemeral vault for synthetic DSNs and posts, never read or write a key file.
            PRAMANYX_SECRET_KEY=base64.urlsafe_b64encode(os.urandom(32)).decode(),
        )
        failed = False
        for stage in ("before", "after", "reopen"):
            proc = subprocess.run(
                [str(root / ".venv/bin/python"), "-B", "-u", "-m", "scripts.verify_roadmap_35", stage],
                cwd=root, env=env, timeout=120, check=False,
            )
            if proc.returncode == 3:
                failed = True
            elif proc.returncode:
                return proc.returncode
    return int(failed)


def seed(name, west):
    import duckdb

    from pramanyx.db.registry import add_connection
    from pramanyx.ontology.models import EntityProperty, OntologyEntity, OntologyGraph
    from pramanyx.ontology.store import save_ontology
    from pramanyx.ontology.vocabulary import add_synonym
    from pramanyx.semantic.metrics import MetricDefinition, save_metric

    path = str(Path("data", name + ".duckdb").resolve())
    with duckdb.connect(path) as db:
        db.execute("""CREATE TABLE orders AS SELECT * FROM (VALUES
            (1, DATE '2026-04-01', 'East', 80, 100), (2, DATE '2026-04-30', 'West', 10, ?),
            (3, DATE '2026-05-01', 'East', 50, 70)) t(order_id, ordered_on, region, net, gross)""", [west])
    conn = add_connection(name, "duckdb", path, meta={"schema_name": "main"})
    if name == "Cobalt":
        fields = dict(order_id="INTEGER", ordered_on="DATE", region="VARCHAR", net="INTEGER", gross="INTEGER")
        entity = OntologyEntity(id="Order", display_name="Order", identity_key="order_id",
                                grain_verified=True, source_tables=["orders"],
                                properties={k: EntityProperty(name=k, data_type=t) for k, t in fields.items()})
        save_ontology(conn, "main", "orders", OntologyGraph(
            connection_id=conn, schema_name="main", schema_fingerprint="orders", entities={"Order": entity}))
    for field in ("net", "gross"):
        metric = field + "_revenue"
        save_metric(MetricDefinition(
            name=metric, label=field.title() + " Revenue", connection=conn,
            schema_name="main", status="approved", version=3, tables=["orders"], unit="USD",
            dimensions=["region"], time_column="ordered_on", time_kind="flow",
            sql=f"SELECT SUM({field}) AS {metric} FROM orders",
            **(dict(source="orders", measure=f"SUM({field})") if name == "Cobalt" else {}),
        ))
        add_synonym(conn, "metric", metric, "receipts", source="mined", note="Private example 195763")


def check(ok, label):
    print("PASS" if ok else "GAP", label)
    if not ok:
        GAPS.append(label)


def april(rows):
    return sorted([str(v) for v in row] for row in (rows or [])) == [["East", "100"], ["West", "20"]]


def contaminated(data):
    # Match both raw and display-form numbers, avoiding random hex identifiers.
    import re

    return bool(re.search(r"(?<!\w)(?:781,?249|682,?347)(?!\w)", json.dumps(data)))


def parts(messages, kind):
    return [p["data"] for m in messages if m["role"] == "assistant"
            for p in m["parts"] if p["type"] == "data-" + kind]


def history(messages):
    # historyFrom in web/app/api/chat/route.ts, for the single approved SQL turn.
    result = []
    for user, answer in zip(messages[::2], messages[1::2]):
        fields = {p["type"]: p["data"] for p in answer["parts"] if "data" in p}
        if "data-sql" in fields:
            result.append(dict(
                question=user["parts"][0]["text"], sql=fields["data-sql"]["sql"],
                columns=fields["data-columns"]["columns"], headline=fields["data-headline"]["headline"],
                key_rows=fields["data-rows"]["rows"][:3],
            ))
    return result


async def exercise(api, stage):
    from pramanyx.llm import faux

    async def get(path):
        return (await api.get(path)).raise_for_status().json()

    workspace = next(w for w in await get("/workspaces") if w["id"] == "default")
    allowed = workspace.get("accessible_connection_ids", workspace["connection_ids"])
    choices = {c["name"]: c["id"] for c in await get("/connections") if c["id"] in allowed}
    a, b = choices["Orchid"], choices["Cobalt"]
    assert a != b

    async def ask(session, question, *, conn=b, **fields):
        body = dict(connection_id=conn, surface="ask_panel", depth="auto", session_id=session,
                    question=question, **fields)
        response = (await api.post("/ask", json=body)).raise_for_status()
        frames = [json.loads(line[5:]) for line in response.text.splitlines() if line.startswith("data:")]
        assert frames and all(f["type"] != "error" for f in frames), frames
        return {f["type"]: f for f in frames}, frames

    async def messages(session):
        return await get(f"/chat-sessions/{session}/messages")

    async def rail(conn=b):
        return {s["session_id"]: s for s in await get(f"/chat-sessions?conn_id={conn}")}

    control = choices["Indigo"]
    dm_connection = control if stage == "reopen" else b

    async def channel(activity=False):
        result = await get(f"/record/private-channels/{dm_connection}" +
                           ("?with_activity=true&agents=true" if activity else "?agents=true"))
        return next(c for c in result["channels"] if c.get("agent", {}).get("id") == "coworker")

    async def room():
        return await get(f"/record/private-channels/{dm_connection}/" + (await channel())["id"])

    async def send(text, root=""):
        current = await room()
        body = dict(destination="private", subject=current["mission"], audience=current["audience"],
                    target="coworker", channel="General", text=text, reply_to=root, request_id=uuid4().hex)
        response = await api.post(f"/record/collab/{dm_connection}/ask", json=body)
        assert response.raise_for_status().json()["saved"]
        posts = (await room())["posts"]
        question = next(p for p in reversed(posts) if p["text"] == text and p.get("ask_connection") == dm_connection)
        reply = next(p for p in posts if p.get("answer_to") == question["id"])
        assert not reply.get("failed") and reply["reply_to"] == (root or question["id"])
        return reply

    if stage == "reopen":
        print("Reopening after a second process restart.")
        index, activity = await channel(), await channel(True)
        posts = (await room())["posts"]
        refused = next(p for p in posts if p["text"] == MIXED)
        withheld = next(p for p in posts if p.get("answer_to") == refused["id"])
        assert withheld.get("unverified") and not withheld.get("grid") and not withheld.get("details")
        assert index["preview"] == activity["preview"] == withheld["text"]
        check(not contaminated([index, activity, posts]), "DM preview, activity and transcript omit both figures")
        runs = await get("/investigations?limit=200&workspace_id=default")
        candidates = [r for r in runs if r["question"] == MIXED and r["connection_id"] == control]
        assert any(r.get("session_id") == "numeric35" for r in runs)
        print("Run previews", [r["headline"] for r in candidates])
        check(not contaminated(candidates), "Run previews omit provisional values")
        sessions = await rail(control)
        copies = [sid for sid, row in sessions.items() if row["title"] == MIXED]
        print("Library sessions for the DM", len(copies))
        assert len(copies) == 1 and len(candidates) == 1
        for sid in copies:
            replay = await messages(sid)
            turns = await get(f"/chat-sessions/{sid}/turns")
            envelopes = [part["envelope"] for part in parts(replay, "envelope")]
            print("Library chart and grid", [(e.get("chart"), e.get("grid")) for e in envelopes])
            assert len(envelopes) == 1 and envelopes[0]["headline"] == withheld["text"]
            assert not envelopes[0]["chart"] and not envelopes[0]["grid"]
            run = "/investigations/" + turns[-1]["id"]
            assert not contaminated([await get(run), await get(run + "/envelope"), await get(run + "/messages")])
            check(not contaminated([e.get("grid") for e in envelopes]), "Library chart input omits provisional values")
            check(not contaminated(replay), "Library messages omit provisional values")
            check(not contaminated(turns), "Saved turns omit provisional values")
        reopened = await messages("numeric35")
        assert parts(reopened, "envelope")[0]["envelope"]["grid"]["rows"] == [["East", "170"], ["West", "20"]]
        for kind in ("converse_step", "envelope"):
            check(not contaminated(parts(reopened, kind)), f"Numeric rejection redacted in restored data-{kind}")
        return

    if stage == "before":
        first, _ = await ask("orchid35", CHOICE, conn=a)
        assert first["rows"]["rows"] == [["970"]]
        start, _ = await ask("cobalt35", "Net Revenue")
        assert start["rows"]["rows"] == [["140"]]
        assert "orchid35" not in await rail()
        print("Orchid gross 970 → Cobalt net 140. Separate connection histories.")
        cross, _ = await ask("scope35", "Show order amounts from Orchid.")
        assert cross["guard_receipt"]["guard"] == "source_scope"
        assert cross["guard_receipt"]["action"] == "not_answered"
        assert "rows" not in cross and not cross["envelope"]["envelope"]["grid"]
        print("Cobalt refused the request naming Orchid, with no result grid.")
        # Inline detail field control. The request is derived from the actual prompt.
        simple = "Show receipts"
        prompt, _ = await ask("inline35", simple)
        source = prompt["clarify"]["source"]
        assert source == "metric_name"
        chosen, _ = await ask("inline35", f"{simple} — {CHOICE}", skip_clarify=True,
                              clarify_source=source, clarify_subject=simple, clarify_reading=CHOICE)
        assert chosen["rows"]["rows"] == [["190"]]
        assert chosen["envelope"]["envelope"]["provenance"]["connection_id"] == b
        print("Inline detail payload returned Cobalt gross 190.")
        for sid in ("pending35", "cobalt35"):
            prior = [] if sid == "pending35" else history(await messages(sid))
            asked, frames = await ask(sid, SUBJECT, history=prior)
            assert asked["clarify"]["question"] == PROMPT and asked["clarify"]["source"] == source
            assert not {"sql", "rows", "headline"} & asked.keys() and "195763" not in str(frames)
        statement, _ = await ask("statement35", SUBJECT, conn=a)
        assert statement["clarify"]["source"] == source
        prompt = await send(SUBJECT)
        assert prompt["text"] == PROMPT and not prompt.get("grid")
        assert not faux.calls() and not faux.refusals()
        print("Two chats and one DM paused on the April question. Restarting before answering.")
        return

    sessions = await rail()
    assert "cobalt35" in sessions and "orchid35" not in sessions
    pending = await api.get("/chat-sessions/pending35/messages")
    assert pending.status_code in (200, 404)
    print("Clarification-only thread", pending.status_code, "· existing turns", sessions["cobalt35"]["turns"])
    check("pending35" in sessions and pending.is_success and bool(parts(pending.json(), "clarify")),
          "New conversation and pending prompt recoverable in Library")
    restored = await messages("cobalt35")
    prior = history(restored)
    assert prior[0]["headline"] == "Net Revenue · 140 USD"
    check(SUBJECT in str(restored) and any(p.get("source") == "metric_name" for p in parts(restored, "clarify")),
          "Earlier answer AND pending April question recoverable")
    # An ordinary typed send, with only the history supplied by the API. Do not
    # replay clarification metadata the page no longer has after restart.
    follow, _ = await ask("cobalt35", CHOICE, history=prior)
    rows = follow.get("rows", {}).get("rows")
    print("Chat typed reply", CHOICE, rows, follow.get("sql", {}).get("sql"))
    check(april(rows), "Chat returns April gross by region")
    assert follow["done"]["has_receipt"] and follow["envelope"]["envelope"]["provenance"]["connection_id"] == b
    plan = follow["guard_receipt"]["semantic_plan"]
    assert plan["connection_id"] == b and plan["metric"] == "gross_revenue" and plan["cut"]["by"] == ["region"]
    assert plan["cut"]["start"] == "2026-04-01" and plan["cut"]["end"] == "2026-05-01"
    assert "195763" not in str(follow)
    assert not parts(await messages("cobalt35"), "clarify")
    assert (await get("/chat-sessions/cobalt35/turns"))[-1]["question"] == CHOICE
    stale = dict(connection_id=b, surface="ask_panel", session_id="cobalt35", skip_clarify=True,
                 question=f"{SUBJECT} — {CHOICE}", clarify_source="metric_name",
                 clarify_subject=SUBJECT, clarify_reading=CHOICE)
    assert (await api.post("/ask", json=stale)).status_code == 409
    assert (await api.post("/ask", json={**stale, "connection_id": a, "session_id": "pending35"})).status_code == 409
    restored_choice, _ = await ask("pending35", stale["question"], skip_clarify=True, clarify_source="metric_name",
                                   clarify_subject=SUBJECT, clarify_reading=CHOICE)
    assert april(restored_choice["rows"]["rows"])
    scalar, _ = await ask("pending35", CHOICE)
    assert scalar["rows"]["rows"] == [["190"]]
    print("Rejected stale and cross-source choices. Restored inline choice applied once.")
    statement, _ = await ask("statement35", CHOICE, conn=a)
    check(statement.get("guard_receipt", {}).get("action") == "not_answered" and "rows" not in statement,
          "Statement-only metric refuses unsupported grouping")
    dm = (await room())["posts"]
    assert "metric_binding" not in str(dm) and "195763" not in str(dm)
    root = next(p for p in dm if p["text"] == SUBJECT)
    assert any(p.get("answer_to") == root["id"] and p["text"] == PROMPT for p in dm)
    reply = await send(CHOICE, root["id"])
    print("DM reply to original question", reply["text"])
    check(april((reply.get("grid") or {}).get("rows")),
          "Threaded DM returns April gross by region")
    assert not faux.calls() and not faux.refusals()
    print("No model completions requested on the ambiguity and follow-up paths.")

    # Simulated output only. Decline the direct lookup, then repeat the same
    # mixed refusal after the product's one retry. No test writes a transcript.
    abstain = dict(sql="", headline="No verified answer.")
    refusal = ("I can’t verify the requested total. The provisional figures are below.\n\n"
               "| Region | Amount |\n|---|---|\n| East | 781249 |\n| West | 682347 |")
    # Keep this control independent of Cobalt's new ontology and DM history.
    dm_connection = control
    faux.set_responses([abstain, refusal, refusal])
    withheld = await send(MIXED)
    assert withheld.get("unverified") and not withheld.get("grid") and not withheld.get("details")
    assert not faux.refusals() and not faux.pending()
    print("Scripted DM", withheld["text"])
    # Separate numeric-guard control. The query executes locally. Only
    # provider responses are scripted.
    faux.reset()
    bad = "East had 781249 and West had 682347."
    sql = "SELECT region, SUM(gross) AS amount FROM orders GROUP BY region ORDER BY region"
    faux.set_responses([abstain, faux.FauxToolCall(name="run_sql", payload={"sql": sql}),
                        bad, bad, {"answer": bad}, {"questions": []}])
    result, stream = await ask("numeric35", GROUNDED, conn=control)
    assert not faux.refusals() and not faux.pending()
    assert any(f.get("guard") == "numeric grounding" and f.get("action") == "withheld the answer"
               for f in stream)
    answer = result["envelope"]["envelope"]
    print("Guarded chart input", answer["grid"]["rows"])
    assert answer["grid"]["rows"] == [["East", "170"], ["West", "20"]]
    assert "could not ground" in answer["headline"]
    check(not contaminated([answer["headline"], answer["grid"], answer["chart"]]),
          "Numeric guard preserves measured rows without invented figures")
    print("Frames containing rejected figures", [f["type"] for f in stream if contaminated(f)])
    check(not contaminated(stream), "Numeric rejection redacted throughout the user stream")


async def worker(stage):
    import httpx

    from pramanyx.agent.bootstrap import register_agent_plugins
    from pramanyx.api import app
    from pramanyx.workspace.store import ensure_default_workspace

    register_agent_plugins()
    if stage == "before":
        ensure_default_workspace()
        seed("Orchid", 800)
        seed("Cobalt", 20)
        seed("Indigo", 20)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver",
        headers={"X-Pramanyx-Workspace": "default"},
    ) as api:
        await exercise(api, stage)


if __name__ == "__main__":
    if len(sys.argv) == 1:
        sys.exit(launch())
    here = Path.cwd()
    if (not __debug__ or sys.argv[1:] not in (["before"], ["after"], ["reopen"]) or here.parent != Path("/private/tmp")
            or not here.name.startswith("pramanyx-35-") or Path(__file__).resolve().parents[1] != here
            or os.environ.get("PRAMANYX_STATE_DIR") != str(here / "data")
            or os.environ.get("PRAMANYX_BACKEND") != "faux"):
        sys.exit("Run without arguments to create a new isolated scratch copy.")

    def offline(event, args):
        if event in {"socket.connect", "socket.getaddrinfo", "socket.bind"}:
            raise RuntimeError("Roadmap 35 runs offline")

    sys.addaudithook(offline)
    logging.disable(logging.INFO)
    asyncio.run(worker(sys.argv[1]))
    if GAPS:
        print(f"{len(GAPS)} unresolved checks")
        sys.exit(3)
