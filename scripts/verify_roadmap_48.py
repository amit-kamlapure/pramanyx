"""Offline decision replay, four independent processes over one new synthetic store."""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
from functools import partial
from pathlib import Path

STAGES = ("book", "refund", "reopen", "closed")
METRIC = "review_net_48"
OWNER = "reviewer48"
START, END = "2026-04-01", "2026-05-01"
STATE = Path("data/trial48.json")


def launch():
    source = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="pramanyx-48-", dir="/private/tmp") as folder:
        root = Path(folder)
        for name in ("data", "home", "tmp", "scripts"):
            (root / name).mkdir()
        (root / ".venv").symlink_to(source / ".venv", target_is_directory=True)
        shutil.copyfile(__file__, root / "scripts" / Path(__file__).name)
        for path in (source / "pramanyx").rglob("*"):
            rel = path.relative_to(source)
            if path.is_symlink() or any(p.startswith(".") or p == "__pycache__" for p in rel.parts):
                continue
            if path.suffix == ".py" or str(rel) in {"pramanyx/connectors/catalog.json", "pramanyx/ontology/operations.yaml"}:
                (root / rel).parent.mkdir(exist_ok=True, parents=True)
                shutil.copyfile(path, root / rel)
        env = dict(PATH="/usr/bin:/bin", HOME=str(root / "home"), TMPDIR=str(root / "tmp"),
                   PRAMANYX_LOCAL_USER=OWNER, PRAMANYX_SKIP_DOTENV="1", PRAMANYX_DISABLE_SCHEDULERS="1",
                   PRAMANYX_EMBED_BACKEND="disabled", PRAMANYX_STATE_DIR=str(root / "data"),
                   PRAMANYX_METRICS_PATH=str(root / "data/metrics48.json"),
                   PRAMANYX_FIXTURE_DB=str(root / "data/returns.duckdb"),
                   PRAMANYX_LLM_MODEL_FETCH="0", PRAMANYX_FALLBACK_BACKENDS="none", PRAMANYX_AUTOSEED="0")
        for stage in STAGES:
            subprocess.run([str(root / ".venv/bin/python"), "-B", "-u", "-m", "scripts.verify_roadmap_48", stage],
                           cwd=root, env=env, timeout=120, check=True)


def warehouse(stage):
    import duckdb

    path = os.environ["PRAMANYX_FIXTURE_DB"]
    with duckdb.connect(path) as db:
        if stage == "book":
            db.execute("""CREATE TABLE movements AS
                SELECT DATE '2026-04-01' - (i * 30)::INTEGER AS posted, 100::INTEGER AS amount
                FROM range(1,7) x(i)""")
            db.execute("INSERT INTO movements VALUES ('2026-04-01',80), ('2026-04-30',40), ('2026-05-01',999)")
        if stage == "refund":
            db.execute("INSERT INTO movements VALUES ('2026-04-30', -35)")
        return db.execute("SELECT SUM(amount) FROM movements WHERE posted >= ? AND posted < ?", [START, END]).fetchone()[0]


async def trial(api, stage, total):
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.knowledge.period_brief import connection_runner
    from pramanyx.record import byproducts, claims, decisions as D, outcome_review as review, reviews, subscriptions

    assert not subscriptions.list_subscriptions(active_only=True)
    ledger = Ledger.default()
    root = "/record/decisions"
    now = dt.datetime(2026, 5, 10, tzinfo=dt.timezone.utc)

    async def fetch(path, body=None):
        response = await api.get(path) if body is None else await api.post(path, json=body)
        assert response.is_success, (path, response.status_code, response.text[:500])
        return response.json()

    async def detail(identity):
        return await fetch(f"{root}/{identity}")

    if stage == "book":
        original = await fetch(root, dict(
            question="Keep the April offer?", chosen="Keep", options=["Keep", "Stop"],
            owner="user:" + OWNER, connection_id="fixture", decided_at=START + "T00:00:00+00:00", review_on=END,
            figure=dict(metric=METRIC, start="2026-03-02", end=START),
            expectation=dict(metric=METRIC, direction="up", low=110, high=130, unit="USD", settles_on=END),
        ))
        assert original["relied_on_claims"], original["extra"]
        assert original["relied_on_claims"][0]["statement"]["value"] == 100
        assert original["decided_by"] == "user:" + OWNER
        approved, changed = D.approve_decision(original["id"], by=original["decided_by"], where="local trial")
        assert changed and approved.extra["approvals"]
        assert not D.approve_decision(approved.id, by=approved.decided_by)[1]
        first, = reviews.review_due_decisions(now=now)
        assert not reviews.review_due_decisions(now=now)
        measured = (await fetch(root + "?connection_id=fixture"))[0]
        view = await detail(measured["id"])
        outcome = view["outcome_record"]
        print("Approved decision, original review", outcome["actual"], outcome["baseline"], outcome["against_expectation"])
        assert outcome["id"] == first and outcome["actual"] == total == 120
        assert outcome["baseline"] == 100 and outcome["against_expectation"] == "inside"
        assert view["review_on"] == END and view["owner"] == "user:" + OWNER
        STATE.write_text(json.dumps(dict(original=original, approved=approved.id, measured=measured["id"], first=first)))
        return

    saved = json.loads(STATE.read_text())
    original = saved["original"]
    assert total == 85
    assert not reviews.review_due_decisions(now=now)
    assert (await detail(saved["measured"]))["outcome_record"]["actual"] == 120
    current = (await fetch(root + "?connection_id=fixture"))[0]
    if stage == "refund":
        print("After restart and late refund: warehouse", total, "scheduled review still", 120)
        reading, why = byproducts.reading_claim("fixture", METRIC, START, END,
                                                runner=partial(connection_runner, cached=False))
        assert reading, why
        corrected = review.apply_reading(current["id"], reading)
        assert review.apply_reading(current["id"], reading) == corrected
        latest = (await fetch(root + "?connection_id=fixture"))[0]
        revised = await detail(latest["id"])
        outcome = revised["outcome_record"]
        print("Corrected review", outcome["actual"], outcome["baseline"], outcome["against_expectation"], outcome["verdict"])
        assert outcome["actual"] == total and outcome["baseline"] == 100
        assert outcome["against_expectation"] == "below" and outcome["verdict"] == "cannot_tell"
        assert outcome["effect"]["value"] is None and outcome["id"] == corrected
        assert revised["reopened_by"] == reading and revised["reopened_by_claim"]["statement"]["value"] == total
        assert outcome["extra"]["previous_outcome"] == saved["first"]
        assert len(revised["extra"]["reopened"]) == 1
        assert review.take_review(latest["id"]) == corrected
        assert review.take_review(latest["id"]) is None
        saved.update(reading=reading, corrected=corrected, reopened=latest["id"])
        STATE.write_text(json.dumps(saved))
        return

    from pramanyx.waiting_pages.work import decision_rows

    if stage == "closed":
        assert current["id"] == saved["closed"] and not current["reopened_by"]
        assert review.apply_reading(saved["measured"], saved["reading"]) == saved["corrected"]
        assert review.take_review(current["id"]) is None
        assert not decision_rows(D.list_decisions(), {"fixture"})
        assert D.version_ids(current["id"]) == [
            current["id"], saved["reopened"], saved["measured"], saved["approved"], original["id"]]
        receipt, = ledger.artifact_versions("outcome_review:" + saved["corrected"])
        assert receipt["payload"] == dict(reviewer="user:" + OWNER, decision=saved["reopened"],
                                          outcome=saved["corrected"])
        prediction = claims.get(original["expectation_claim"])
        assert prediction.state == "open" and claims.latest(prediction.key).extra["outcome"] == saved["first"]
        assert [(a["version"], a["id"]) for a in ledger.artifact_versions(D.outcome_by_id(saved["first"]).key)] == [
            (2, saved["corrected"]), (1, saved["first"])]
        assert len(ledger.events(kind="outcome.booked")) == 1 and not ledger.events(kind="ledger.delivered")
        print("Third restart: five decision versions, two outcomes, one internal opening, no deliveries.")
        return

    assert current["id"] == saved["reopened"]
    assert review.apply_reading(saved["measured"], saved["reading"]) == saved["corrected"]
    assert review.take_review(current["id"]) is None
    history = review.versions(current["id"])
    assert [o.actual for o in history] == [85, 120]
    assert [o.id for o in history] == [saved["corrected"], saved["first"]]
    # The private correction must not also appear in the shared maintenance lane.
    assert not decision_rows(D.list_decisions(), {"fixture"})
    assert not decision_rows(D.list_decisions(), set())
    before = await detail(original["id"])
    for field in ("question", "decided_by", "owner", "decided_at", "review_on", "chosen", "relied_on", "expectation_claim"):
        assert before[field] == current[field] == original[field]
    assert not before["outcome"] and not before["outcome_record"]
    assert (await detail(saved["approved"]))["outcome_record"]["actual"] == 120
    stale = await api.post(f"{root}/{saved['approved']}/outcome", json=dict(measured_on=END, actual=999))
    assert stale.status_code == 422
    answered = await fetch(f"{root}/{current['id']}/stands", {"why": "Refund verified. Keep the offer under observation."})
    assert not answered["reopened_by"] and answered["outcome"] == saved["corrected"]
    assert review.apply_reading(saved["measured"], saved["reading"]) == saved["corrected"]
    assert not decision_rows(D.list_decisions(), {"fixture"})
    assert not ledger.events(kind="ledger.delivered")
    saved["closed"] = answered["id"]
    STATE.write_text(json.dumps(saved))
    print("Second restart: both versions intact, stale edit refused, decision stands.")


async def worker(stage):
    import httpx

    from pramanyx.agent.bootstrap import register_agent_plugins
    from pramanyx.api import app
    from pramanyx.org.context import set_actor
    from pramanyx.semantic.metrics import MetricDefinition, save_metric
    from pramanyx.workspace.context import set_workspace_id
    from pramanyx.workspace.store import ensure_default_workspace

    register_agent_plugins()
    total = warehouse(stage)
    set_actor(OWNER)
    if stage == "book":
        ensure_default_workspace()
        save_metric(MetricDefinition(name=METRIC, label="Net receipts", connection="fixture", status="approved",
                                     sql="SUM(amount)", tables=["movements"], time_column="movements.posted",
                                     time_kind="flow", unit="USD"))
    set_workspace_id("default")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver",
                                 headers={"X-Pramanyx-Workspace": "default"}) as api:
        await trial(api, stage, total)


if __name__ == "__main__":
    if len(sys.argv) == 1:
        launch()
    else:
        here = Path.cwd()
        if (not __debug__ or sys.argv[1] not in STAGES or here.parent != Path("/private/tmp")
                or not here.name.startswith("pramanyx-48-") or Path(__file__).resolve().parents[1] != here
                or os.environ.get("HOME") != str(here / "home")
                or os.environ.get("PRAMANYX_STATE_DIR") != str(here / "data")
                or os.environ.get("PRAMANYX_FIXTURE_DB") != str(here / "data/returns.duckdb")):
            sys.exit("Run without arguments in a fresh scratch copy.")

        def offline(event, args):
            if event in {"socket.connect", "socket.getaddrinfo", "socket.bind"}:
                raise RuntimeError("Roadmap 48 runs offline")

        sys.addaudithook(offline)
        logging.disable(logging.INFO)
        asyncio.run(worker(sys.argv[1]))
