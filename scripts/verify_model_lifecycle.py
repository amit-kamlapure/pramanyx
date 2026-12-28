"""Roadmap 39. Offline release regression. Run the macOS recipe in phase-4/39.md.

No trained weights, installed configuration, provider, web server or live users.
Compare independently observed marker hashes with product receipts in a second process.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SAFE = {"PRAMANYX_SKIP_DOTENV": "1", "PRAMANYX_DISABLE_SCHEDULERS": "1",
        "PRAMANYX_EMBED_BACKEND": "disabled", "PRAMANYX_LLM_MODEL_FETCH": "0"}
ACTOR = "maker39"
WS = "study39"
CONN = "workspace"
QUESTION = "How many orders are there?"
FACT = "Orders are recorded at checkout."
ENDPOINT = "https://fixture.invalid/v1"


def offline(event, args):
    if event in {"socket.bind", "socket.connect", "socket.getaddrinfo", "socket.sendto",
                 "socket.sendmsg", "subprocess.Popen", "os.system", "os.exec", "os.posix_spawn"}:
        raise PermissionError("Offline rehearsal")


class Runtime:
    """Simulate only native import/chat/delete and the structured completion transport."""
    def __init__(self):
        self.tags = {}
        self.blobs = set()
        self.calls = []
        self.delete_attempts = []
        self.door_mismatch = False

    def send(self, request, **kwargs):
        import httpx

        assert request.url.host == "fixture.invalid"
        path = request.url.path
        if path == "/api/tags":
            assert request.method == "GET"
            return httpx.Response(200, request=request, json={"models": [
                {"name": k, "digest": v[7:]} for k, v in self.tags.items()]})
        if "/blobs/" in path:
            blob_id = path.split("/")[-1]
            if request.method == "HEAD":
                return httpx.Response(200 if blob_id in self.blobs else 404)
            assert request.method == "POST" and blob_id == "sha256:" + hashlib.sha256(request.read()).hexdigest()
            self.blobs.add(blob_id)
            return httpx.Response(201)
        body = json.loads(request.read())
        name = body["model"]
        if path == "/api/create":
            assert set(body["files"].values()) <= self.blobs
            self.tags[name] = body["files"]["model.safetensors"]
            return httpx.Response(200, json={"status": "success"})
        if path == "/api/chat":
            assert name in self.tags
            return httpx.Response(200, json={"message": {"content": FACT}, "model": name, "eval_count": 1})
        if path == "/api/delete":
            self.delete_attempts.append(name)
            return httpx.Response(503)  # leave the runtime mapping intact
        raise AssertionError(path)

    def client(self, model, base_url):
        assert base_url == ENDPOINT and model in self.tags

        def complete(**kwargs):
            assert kwargs["model"] == model
            schema = kwargs["response_model"]
            model_hash = self.tags[model]
            self.calls.append((schema.__name__, model, model_hash))
            if schema.__name__ == "_Reply":
                query = {"object_type": "order", "measures": [{"agg": "count"}]}
                answer = schema(query_json=json.dumps(query))
            else:
                answer = schema()
            # Ordinary reply model metadata differs even when the configured name stays the same.
            raw = {"model": "fixture-build-" + model_hash[-12:]}
            if self.door_mismatch:
                raw["pramanyx"] = {"model": "different-serving-name"}
            return answer, raw

        return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create_with_completion=complete)))


def expect_conflict(operation):
    from fastapi import HTTPException

    try:
        operation()
    except HTTPException as exc:
        assert exc.status_code == 409, exc.status_code
        return exc.detail
    raise AssertionError("Expected a conflict")


def trained(run, score, *, checkpoint=None):
    """Supply synthetic worker output at record_trained, like test_own_model."""
    from pramanyx.training import runs

    folder = runs.models_dir() / "runs" / run
    output = runs.models_dir() / "own/default" / run
    folder.mkdir(parents=True)
    output.mkdir(parents=True)
    weights = output / "model.safetensors"
    if checkpoint:
        shutil.copytree(checkpoint, output, dirs_exist_ok=True)
    else:
        weights.write_bytes(run.encode())  # inert marker, never loaded as a model
    (folder / "config.json").write_text(json.dumps({"out_dir": str(output)}))
    for part, question in (("train", "What are orders?"), ("held_out", "Define orders.")):
        row = dict(prompt=question, completion=FACT, source=dict(kind="metric", id="fixture:orders", connection_id=CONN))
        (folder / (part + ".jsonl")).write_text(json.dumps(row) + "\n")
    meta = dict(org_id="default", by=ACTOR, run_id=run, base={"source": "fixture/base"}, settings={},
                training_set={p: dict(id=p, version=1, row_count=1) for p in ("train", "held_out")})
    measure = dict(rows=1, f1=0.8, answers=[{"expected": FACT}])
    result = runs.record_trained(folder, meta, dict(before=measure, after=dict(measure, f1=score)))
    return result["number"], weights


def setup():
    from pramanyx.control_plane import migrate_uploads_to_org_layout
    from pramanyx.db.connection import open_connection_for
    from pramanyx.ontology.models import OntologyGraph
    from pramanyx.orgsettings import store
    from pramanyx.workspace.store import create_workspace

    store.save_org_settings(store.load_org_settings().model_copy(update={"train_own_model": True}))
    create_workspace("Study 39", connection_ids=[CONN], workspace_id=WS)
    migrate_uploads_to_org_layout()
    csv = Path.cwd() / "orders.csv"
    csv.write_text("order_id\n10\n11\n12\n")
    with closing(open_connection_for(CONN)) as db:
        db.ingest_file(csv, "orders", schema="main")
    entity = dict(id="Order", display_name="Order", source_tables=["orders"], identity_key="order_id",
                  grain_verified=True, properties={"order_id": dict(name="order_id", data_type="INTEGER",
                                                                   is_primary_key=True)})
    return OntologyGraph(connection_id=CONN, schema_fingerprint="fixture", schema_name="main",
                         entities={"Order": entity})


def reader(person=ACTOR):
    from pramanyx.db.connection import result_cache_tenancy
    from pramanyx.evals.benchmark_history import Access

    return Access(("default", WS, "user:" + person, result_cache_tenancy() or ""), traces=True, personal_release=True)


def stored(turn):
    from pramanyx.db import history
    from pramanyx.kernel.ledger import Ledger

    ledger = Ledger.default()
    answer = history.get_investigation(turn)
    assert answer["report"] == history.get_chat_answer(turn)["report"]
    artifact = ledger.receipt(f"chat:{CONN}:{turn}")["artifact"]
    assert answer["report"]["rows"] == [["3"]]
    return answer, artifact


async def answer(runtime, expected):
    from pramanyx.evals import deployment
    from pramanyx.kernel.jobs import JobKernel, JobState
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.routers.investigations import answer_core

    ledger = Ledger.default()
    kernel = JobKernel(ledger)
    outputs = []
    start = len(runtime.calls) if runtime else 0
    route = deployment.route(CONN)

    async def run():
        outputs.append(answer_core(QUESTION, CONN, [], emit=lambda *_: None, skip_clarify=True))

    job = await kernel.submit("answer", run, conn_id=CONN)
    while job in kernel._tasks:
        await asyncio.sleep(.01)
    row = ledger.job_get(job)
    assert row["state"] == JobState.SUCCEEDED, row.get("error")
    out, = outputs
    assert out.inv_id and out.rows == [["3"]], (out.outcome, out.error, out.rows, runtime.calls[start:] if runtime else [])
    calls = ledger.session_events(trace_id=job, org_id="default", kind="llm_call")
    typed = [c for c in calls if c["payload"].get("caller") == "pramanyx.agent.typed_query:ask"]
    if runtime:
        wire = [entry for entry in runtime.calls[start:] if entry[0] == "_Reply"]
    else:
        from pramanyx.training import serve
        wire = [("_Reply", expected, "sha256:" + serve.runtime_digest(expected, serve.ollama_root()))]
    assert len(typed) == len(wire) == 1, (len(calls), len(typed), wire)
    assert wire[0][1] == typed[0]["model"] == route.model == expected
    assert deployment.verification(job, route, "typed") == "verified", (
        route.release, [(c["role"], c["payload"].get("caller"), c.get("ok"), bool(c["payload"].get("release")), c.get("error_class")) for c in calls])
    saved, receipt = stored(out.inv_id)
    assert receipt["payload"]["model"]["id"] == expected
    assert typed[0]["payload"]["release"] == receipt["payload"]["model"]["release"] == route.release
    assert route.release["runtime"] == wire[0][2][7:]
    assert saved["trace_id"] == job
    return dict(turn=out.inv_id, receipt=receipt["id"], model=expected, rows=out.rows,
                observed_blob=wire[0][2], route=route.version, verification="verified")


def measure(events):
    final = [json.loads(event) for event in events][-1]
    assert final["event"] == "complete", final
    return final["id"]


def independent_review(author, stamp, action):
    from fastapi import HTTPException
    from pramanyx.evals import release_review

    reviewer = reader("reviewer39")
    proposal = release_review.visible(reviewer, CONN, stamp)
    assert proposal["can_review"] and proposal["action"] == action
    assert proposal["from_version"] != proposal["to_version"]
    assert "answers" not in proposal and "report" not in proposal
    assert release_review.visible(reader("other"), CONN, stamp) is None
    for who in (author, reader("other")):
        try:
            release_review.decide(who, CONN, stamp, proposal["id"], True)
        except HTTPException as exc:
            assert exc.status_code == 403
        else:
            raise AssertionError("unauthorized approval")
    release_review.decide(reviewer, CONN, stamp, proposal["id"], True)
    expect_conflict(lambda: release_review.decide(reviewer, CONN, stamp, proposal["id"], True))
    assert release_review.visible(author, CONN, stamp)["approved"]
    return release_review.visible(author, CONN, stamp)["id"]


async def trial(runtime):
    from pramanyx.evals import continuous, controls, deployment, production
    from pramanyx.kernel import lifecycle
    from pramanyx.routers import training
    from pramanyx.training import runs

    author = reader()
    first, original_weights = trained("initial39", 0.9)
    second, weights = trained("candidate39", 0.2)
    expect_conflict(lambda: training.post_ask(second, training.AskBody(question="Define orders.")))
    base = training.post_publish(first)["served_as"]
    target = training.post_publish(second)["served_as"]
    own = training.post_ask(second, training.AskBody(question="Define orders."))
    assert own["answer"] == FACT and own["served_as"] == target
    os.environ.update(PRAMANYX_CODER_MODEL=base, PRAMANYX_NARRATOR_MODEL=base, PRAMANYX_FAST_NARRATOR_MODEL=target)
    initial = await answer(runtime, base)
    preview = production.preview(author, CONN, "")
    assert preview["suggested"], (preview["skipped"], len(preview["cases"]))
    selection = production.ReplayIn(cases=[preview["suggested"]], reviewed=True)
    baseline = measure(production.plan(author, CONN, selection))
    candidate = deployment.route(CONN, target)
    trial_body = continuous.Trial(baseline=baseline, version=candidate.version, reviewed=True)
    with patch.object(runtime, "door_mismatch", True):
        bad_id = measure(continuous.check(author, CONN, trial_body))
    bad = production.evidence(author, CONN, "", bad_id)
    assert bad["answers"][0]["verification"] == "mismatch"
    bad_change = controls.Promote(stamp=bad["run"]["routing_stamp"], workspace_id=WS,
                                  report=bad_id, confirmed=True)
    refused = expect_conflict(lambda: controls.promote(CONN, bad_change, author))
    report = measure(continuous.check(author, CONN, trial_body))
    evaluated = production.evidence(author, CONN, "", report)
    assert evaluated["summary"]["gate"]["verdict"] == "Passed", evaluated["summary"]
    stamp = evaluated["run"]["routing_stamp"]
    change = controls.Promote(stamp=stamp, workspace_id=WS, report=report, confirmed=True)
    second_reader = expect_conflict(lambda: controls.promote(CONN, change, reader("reviewer39")))
    assert controls.promote(CONN, change, author)["action"] == "Review requested"
    assert deployment.route(CONN).model == base
    expect_conflict(lambda: controls.promote(CONN, change, author))
    from pramanyx.evals import model_registry, release_review

    rejected = release_review.visible(author, CONN, stamp)["id"]
    release_review.decide(reader("reviewer39"), CONN, stamp, rejected, False)
    assert release_review.visible(author, CONN, stamp)["declined"]
    change.review_id = rejected
    expect_conflict(lambda: controls.promote(CONN, change, author))
    change.review_id = ""
    assert controls.promote(CONN, change, author)["action"] == "Review requested"
    approved_id = independent_review(author, stamp, "Promote")
    assert approved_id != rejected
    assert release_review.cancel(author, CONN, stamp, approved_id)["action"] == "Cancelled"
    assert release_review.visible(author, CONN, stamp) is None
    change.review_id = approved_id
    expect_conflict(lambda: controls.promote(CONN, change, author))
    change.review_id = ""
    assert controls.promote(CONN, change, author)["action"] == "Review requested"
    approved_id = independent_review(author, stamp, "Promote")
    expect_conflict(lambda: controls.promote(CONN, change, author))
    change.review_id = "0" * 32
    expect_conflict(lambda: controls.promote(CONN, change, author))
    change.review_id = approved_id
    from pramanyx.rbac.store import assign_role, revoke_role
    assert revoke_role("default", "reviewer39", "owner")
    expect_conflict(lambda: controls.promote(CONN, change, author))
    assign_role("default", "reviewer39", "owner")
    expect_conflict(lambda: controls.promote(CONN, change, author))
    assert not release_review.visible(author, CONN, stamp)["approved"]
    change.review_id = independent_review(author, stamp, "Promote")

    class Interrupted(BaseException):
        pass

    # Simulate loss between the two stores. Only a durable marker can recover it.
    with patch.object(deployment, "_commit", side_effect=Interrupted):
        try:
            controls.promote(CONN, change, author)
        except Interrupted:
            pass
        else:
            raise AssertionError("expected an interrupted first deployment")
    with model_registry.registry("default", WS) as registry:
        assert registry.current() == "2"
    assert deployment.verify_job_release(CONN) is None
    with model_registry.registry("default", WS) as registry:
        assert not registry.current()
    promoted = controls.promote(CONN, change, author)
    assert promoted["version"] == candidate.version
    stale = expect_conflict(lambda: controls.rollback(
        CONN, controls.Change(stamp=stamp, workspace_id=WS, confirmed=True), author))
    with model_registry.registry("default", WS) as registry:
        registry.move("2", "1")
    assert "alias" in expect_conflict(lambda: deployment.verify_job_release(CONN))
    with model_registry.registry("default", WS) as registry:
        registry.move("1", "2")
    live = await answer(runtime, target)
    # Same measured run, same mutable folder, changed bytes. Ask publication to reimport it.
    weights.write_bytes(b"replacement39")
    expect_conflict(lambda: training.post_publish(second))
    changed = await answer(runtime, target)
    assert changed["observed_blob"] == live["observed_blob"]
    assert changed["route"] == live["route"] and deployment.active_report(author, CONN) == report
    rollback = controls.Change(stamp=deployment.routing_stamp(author, CONN), workspace_id=WS, confirmed=True)
    with patch.dict(os.environ, PRAMANYX_CODER_MODEL="different39"):
        drift = expect_conflict(lambda: controls.rollback(CONN, rollback, author))
    assert controls.rollback(CONN, rollback, author)["action"] == "Review requested"
    assert deployment.route(CONN).model == target
    rollback.review_id = independent_review(author, rollback.stamp, "Roll back")
    with patch.object(deployment, "_commit", side_effect=Interrupted):
        try:
            controls.rollback(CONN, rollback, author)
        except Interrupted:
            pass
        else:
            raise AssertionError("expected an interrupted rollback")
    assert deployment.verify_job_release(CONN).model == target
    reverted = controls.rollback(CONN, rollback, author)
    assert reverted["version"] == initial["route"]
    restored = await answer(runtime, base)
    assert restored["observed_blob"] == initial["observed_blob"]

    # Second comparison. Change only the marker bytes between measurement and
    # promotion, then the previous model's bytes between promotion and rollback.
    before_trial = len(runtime.calls)
    # A newer duplicate supersedes the earlier selectable turn.
    refreshed = production.preview(author, CONN, "")
    next_selection = production.ReplayIn(cases=[refreshed["suggested"]], reviewed=True)
    next_baseline = measure(production.plan(author, CONN, next_selection))
    next_trial = trial_body.model_copy(update={"baseline": next_baseline})
    next_report = measure(continuous.check(author, CONN, next_trial))
    measured = [entry[2] for entry in runtime.calls[before_trial:] if entry[0] == "_Reply"]
    assert measured == [restored["observed_blob"], changed["observed_blob"]]
    measured_report = production.evidence(author, CONN, "", next_report)
    assert measured_report["summary"]["gate"]["verdict"] == "Passed"
    assert measured_report["run"]["release"] == candidate.release
    promote_again = controls.Promote(stamp=measured_report["run"]["routing_stamp"], workspace_id=WS,
                                     report=next_report, confirmed=True)
    runtime.tags[target] = "sha256:" + hashlib.sha256(b"third39").hexdigest()
    bad_promotion = expect_conflict(lambda: controls.promote(CONN, promote_again, author))
    assert deployment.route(CONN).model == base
    runtime.tags[target] = measured[1]
    assert controls.promote(CONN, promote_again, author)["action"] == "Review requested"
    promote_again.review_id = independent_review(author, promote_again.stamp, "Promote")
    controls.promote(CONN, promote_again, author)
    promoted_again = await answer(runtime, target)
    assert promoted_again["observed_blob"] == measured[1]
    undo = controls.Change(stamp=deployment.routing_stamp(author, CONN), workspace_id=WS, confirmed=True)
    original_weights.write_bytes(b"changed-initial39")
    expect_conflict(lambda: training.post_publish(first))
    runtime.tags[base] = "sha256:" + hashlib.sha256(b"changed-initial39").hexdigest()
    bad_rollback = expect_conflict(lambda: controls.rollback(CONN, undo, author))
    assert deployment.route(CONN).model == target
    del runtime.tags[base]
    expect_conflict(lambda: controls.rollback(CONN, undo, author))
    runtime.tags[base] = measured[0]
    # Recover even when the currently live runtime tag is lost.
    lost = runtime.tags.pop(target)
    assert controls.rollback(CONN, undo, author)["action"] == "Review requested"
    undo.review_id = independent_review(author, undo.stamp, "Roll back")
    controls.rollback(CONN, undo, author)
    runtime.tags[target] = lost
    restored_again = await answer(runtime, base)
    assert restored_again["route"] == initial["route"] and restored_again["observed_blob"] == measured[0]
    # The fast narrator still selects v2 even though the Responder rolled back to v1.
    expect_conflict(lambda: training.post_withdraw(second, training.WithdrawBody(why="still selected")))
    assert not runtime.delete_attempts
    os.environ["PRAMANYX_FAST_NARRATOR_MODEL"] = base
    archived = training.post_withdraw(second, training.WithdrawBody(why="fixture"))
    assert archived["state"] == "archived" and runtime.delete_attempts == [target] and target in runtime.tags
    assert archived["runtime_removed"] is False
    expect_conflict(lambda: deployment.route(CONN, target))
    expect_conflict(lambda: training.post_ask(second, training.AskBody(question="Define orders.")))
    expect_conflict(lambda: training.post_publish(second))
    versions = lifecycle.history(runs.KIND, runs.natural_key("default", "candidate39"))[::-1]
    assert all(v.by == ACTOR for v in versions)
    return dict(scope="synthetic regression", gate_complete=False,
                answers=[initial, live, changed, restored, promoted_again, restored_again],
                report=report, next_report=next_report, door_mismatch_refusal=refused,
                own_model_states=[v.state for v in versions], own_ask_fields=sorted(own),
                candidate_gate=evaluated["summary"]["gate"], second_reader=second_reader,
                rejected_runtime_change=[bad_promotion, bad_rollback], stale_stamp=stale, changed_default=drift, delete_failed_but_archived=True)


def reopen(summary):
    from pramanyx.evals import deployment, production
    from pramanyx.kernel import lifecycle
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.training import runs

    author = reader()
    answers = summary["answers"]
    os.environ.update(PRAMANYX_CODER_MODEL=answers[0]["model"], PRAMANYX_NARRATOR_MODEL=answers[0]["model"],
                      PRAMANYX_FAST_NARRATOR_MODEL=answers[1]["model"])
    _, _, raw, prior, _ = deployment._state(author, CONN)
    assert "model" not in raw and not prior["restore"] and prior["active"] == answers[0]["route"]
    from pramanyx.evals import model_registry
    with model_registry.registry("default", WS) as registry:
        assert registry.current() == prior["registered"] == "1"
        for event in prior["events"]:
            registry.verify(event["registered"], event["release"])
    assert [e["registered"] for e in prior["events"]] == ["2", "1", "2", "1"]
    assert {a["reviewer"] for a in prior["audit"]} == {"user:reviewer39"}
    assert len({a["review"] for a in prior["audit"]}) == 4
    assert prior["audit"][0]["report"] == summary["report"]
    assert {entry["actor"] for entry in prior["audit"]} == {author.scope[2]}
    events = [event["action"] for event in prior["events"]]
    assert events == ["Promoted", "Rolled back"] * 2
    assert prior["audit"][2]["report"] == summary["next_report"]
    reports = [production.evidence(author, CONN, "", summary[k]) for k in ("report", "next_report")]
    assert all(r["run"]["version"] == answers[1]["route"] and r["run"]["coder"] == answers[1]["model"]
               and r["summary"]["gate"]["verdict"] == "Passed" for r in reports)
    revisions = lifecycle.history(runs.KIND, runs.natural_key("default", "candidate39"))[::-1]
    assert [r.state for r in revisions] == summary["own_model_states"]
    assert len({r.artifact_id for r in revisions}) == len(revisions)
    assert all(r.body["measure"]["after"]["f1"] == 0.2 for r in revisions)
    model_ids = []
    for entry in answers:
        turn, receipt = stored(entry["turn"])
        assert receipt["id"] == entry["receipt"]
        model = receipt["payload"]["model"]
        assert model["id"] == entry["model"]
        calls = Ledger.default().session_events(trace_id=turn["trace_id"], kind="llm_call", org_id="default")
        assert calls and any(c["model"] == model["id"] for c in calls)
        model_ids.append(model)
        release = model["release"]
        assert release["runtime"] == entry["observed_blob"][7:]
        assert any(c["payload"].get("release") == release for c in calls)
        if model["id"] == answers[1]["model"]:
            assert release["publication"] == revisions[1].artifact_id
            assert release["checkpoint"] == revisions[0].body["checkpoint_digest"]
            assert all(r["run"]["release"] == release for r in reports)
    assert [event["release"] for event in prior["events"]] == [
        model_ids[i]["release"] for i in (1, 3, 4, 5)]
    assert model_ids[1] == model_ids[2] == model_ids[4]
    assert model_ids[0] == model_ids[3] == model_ids[5]
    return dict(events=events, independent_reviews=4, restored_mlflow_version=prior["registered"], receipt_model_fields=sorted(model_ids[1]),
                candidate_revisions=[(r.version, r.artifact_id) for r in revisions],
                history_reopened=len(answers), same_candidate_receipt_model=True)


def worker(summary):
    sys.addaudithook(offline)
    logging.disable(logging.CRITICAL)
    from pramanyx.agent.bootstrap import register_agent_plugins
    from pramanyx.org.context import set_actor
    from pramanyx.workspace.context import set_workspace_id

    set_actor(ACTOR)
    set_workspace_id(WS)
    register_agent_plugins()
    if summary:
        return reopen(summary)
    import httpx
    from pramanyx.agent import structured_reading
    from pramanyx.llm import provider
    from pramanyx.routers import ontology

    from pramanyx.rbac.store import assign_role

    graph = setup()
    assign_role("default", "reviewer39", "owner")
    assign_role("default", ACTOR, "owner")
    runtime = Runtime()
    # Exercise the typed branch even for a question the deterministic reader could settle.
    with patch.object(httpx.Client, "send", side_effect=runtime.send), \
            patch.object(provider, "_build_ollama_client", side_effect=runtime.client), \
            patch.object(ontology, "served_ontology_graph", return_value=graph), \
            patch.object(structured_reading, "read", return_value=None):
        return asyncio.run(trial(runtime))


def main():
    if not __debug__ or len(sys.argv) != 1 or any(os.getenv(key) != value for key, value in SAFE.items()):
        raise SystemExit("Use the private #39 recipe with assertions enabled and no arguments.")
    os.umask(0o077)
    src = Path(__file__).resolve().parents[1]
    tmp = Path(os.environ["TMPDIR"]).resolve()
    if Path("/private/tmp") not in tmp.parents:
        raise SystemExit("Use a private directory under /private/tmp.")
    with tempfile.TemporaryDirectory(prefix="model39-", dir=tmp) as folder:
        root = Path(folder)
        for item in [*src.joinpath("pramanyx").rglob("*.py"), Path(__file__).resolve()]:
            if item.is_symlink() or not item.resolve().is_relative_to(src):
                raise ValueError("Expected regular source")
            target = root / item.relative_to(src)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(item, target)
        for name in ("home", "tmp", "data", "registry"):
            (root / name).mkdir()
        env = dict(SAFE, PATH=os.defpath, HOME=str(root / "home"), TMPDIR=str(root / "tmp"),
                   PRAMANYX_STATE_DIR=str(root / "data"), PRAMANYX_MODELS_DIR=str(root / "data/models"),
                   PRAMANYX_LLM_CONFIG_PATH=str(root / "data/llm_config.json"),
                   MLFLOW_ALLOW_FILE_STORE="true", MLFLOW_ENABLE_TELEMETRY="false",
                   PRAMANYX_ML_REGISTRY_DIR=str(root / "registry"),
                   PRAMANYX_ML_REVIEWERS=json.dumps({"default": {WS: [ACTOR, "reviewer39"]}}),
                   PRAMANYX_LOCAL_USER=ACTOR, PRAMANYX_BACKEND="ollama", OLLAMA_BASE_URL=ENDPOINT)
        code = ("import sys,json; sys.path.insert(0,'.'); from scripts.verify_model_lifecycle import worker; "
                "print(json.dumps(worker(json.load(sys.stdin))))")

        def invoke(value):
            child = subprocess.run([sys.executable, "-I", "-B", "-c", code], cwd=root, env=env,
                                   text=True, input=json.dumps(value), stdout=subprocess.PIPE, check=True, timeout=120)
            return json.loads(child.stdout)

        summary = invoke(None)
        summary["restart"] = invoke(summary)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
