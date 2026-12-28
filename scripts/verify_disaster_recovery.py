"""Rehearse disk loss with synthetic state only. Run without arguments under network isolation.

Use the existing venv. Only Python source is copied. No input paths, installation
configuration, active server, scheduler, outbound transport or existing backup.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

ORDERS = "SELECT count(*) AS orders, sum(amount) AS total FROM main.orders"
RECEIPTS = "SELECT claim_id FROM main.receipts ORDER BY claim_id"
WAREHOUSE = Path("data/receipts.duckdb")
LABEL = "query_workbench"


def offline(event, args):
    if event in {"socket.bind", "socket.connect", "socket.getaddrinfo", "socket.sendto", "socket.sendmsg"}:
        raise PermissionError("Disaster recovery rehearsal is offline")


def read(conn_id, sql):
    from pramanyx.db.connection import open_connection_for

    with closing(open_connection_for(conn_id)) as db:
        ok, reason = db.test()
        assert ok, reason
        result = db.execute(LABEL, sql)
        assert not result.error, result.error
        return result


def pending():
    from pramanyx.actions import outbox

    return {s.id: s.model_dump(mode="json") for s in outbox.list_sends()}


def seed():
    import duckdb
    from pramanyx.actions import outbox
    from pramanyx.control_plane import migrate_uploads_to_org_layout
    from pramanyx.db import history, registry
    from pramanyx.db.connection import open_connection_for
    from pramanyx.notifications import sent_once
    from pramanyx.ontology.models import ActionParameter, KineticAction, Verification
    from pramanyx.security.audit import AuditLogger
    from pramanyx.workspace.store import ensure_default_workspace

    migrate_uploads_to_org_layout()
    ensure_default_workspace()
    orders = registry.WORKSPACE_ID
    csv = Path("orders.csv").resolve()
    csv.write_text("id,amount\n1,12\n2,30\n")
    with closing(open_connection_for(orders)) as db:
        db.ingest_file(csv, "orders", schema="main")
    result = read(orders, ORDERS)
    assert result.rows == [["2", "42"]]
    answer_id = history.save_chat_turn(
        question="How many orders and what total?", connection_id=orders, headline="2 orders totalling 42",
        sql=ORDERS, columns=result.columns, rows=result.rows, tables_used=["main.orders"],
    )
    answer = history.get_chat_answer(answer_id)
    assert answer["report"]["rows"] == result.rows and answer["report"]["sql"] == ORDERS
    audit = AuditLogger.recent(connection_id=orders, label=LABEL)
    assert audit

    # The source owner has a receipt for the in-flight call. No transport runs.
    with duckdb.connect(str(WAREHOUSE)) as db:
        db.execute("CREATE TABLE receipts AS SELECT 17 AS claim_id")
    receipts = registry.add_connection("Synthetic receipts", "duckdb", str(WAREHOUSE))
    assert read(receipts, RECEIPTS).rows == [["17"]]
    action = KineticAction(
        id="record_claim", kind="side_effect", reversibility="irreversible",
        params=[ActionParameter(name="claim_id", data_type="INTEGER", required=True)],
        side_effects=[{"kind": "http", "config": {"url": "https://sink.invalid/claims"}}],
        verification=Verification(sql="SELECT claim_id FROM main.receipts WHERE claim_id = {claim_id}"),
    )
    interrupted = outbox.enqueue(action, 0, {"claim_id": 17}, receipts)
    assert outbox._claim(interrupted.id, "lost-worker")
    queued = outbox.enqueue(action, 0, {"claim_id": 18}, receipts)
    assert sent_once.claim("drill", answer_id, required=True) is None
    return dict(answer=answer, audit=audit, receipts=receipts, sends=pending(),
                interrupted=interrupted.id, queued=queued.id)


def capture():
    from pramanyx.cloud import archive
    from pramanyx.db import backups, recovery, serving

    serving.claim()
    try:
        expected = seed()
        point = recovery.run("backup", "", "")
        assert point["status"] == "taken", point
        name, manifest_sha256 = point["name"], point["digest"]
        manifest = backups.resolve(name).manifest()
        assert WAREHOUSE.name in {e["path"] for e in manifest["not_copied"]}
        assert {"system.db", "audit.db", "history.db", "connections.db", "action_outbox.db"} <= manifest["sources"].keys()
        verify = recovery.run("verify", name, manifest_sha256)
        drill = recovery.run("rehearse", name, manifest_sha256)
        assert verify["status"] == drill["status"] == "passed", (verify, drill)
        assert {r["id"] for r in recovery.history() if r["status"] == "passed"} >= {verify["id"], drill["id"]}
        start = time.perf_counter()
        exported = archive.export(manifest_sha256)
        exported_at = time.perf_counter()
        checked = archive.rehearse(exported["key"])
        checked_at = time.perf_counter()
        count = len(manifest["sources"])
        assert verify["checked"] == drill["staged"] == checked["checked"] == exported["entries"] == count
        assert checked["name"] == name and exported["key"] == manifest_sha256 + ".pax"
        # A committed change outside the selected point must not appear in the restore.
        from pramanyx.db import history
        late = history.save_chat_turn("After the snapshot?", expected["answer"]["connection_id"],
                                      "Not in this point", "", session_id=expected["answer"]["session_id"])
        assert history.get_chat_answer(late)
        return dict(name=name, digest=manifest_sha256, late=late, expected=expected, entries=count,
                    stores=drill["stores"], tables=drill["tables"], rows=drill["rows"],
                    backup_ms=point["elapsed_ms"], verify_ms=verify["elapsed_ms"], rehearse_ms=drill["elapsed_ms"],
                    export_ms=ms(start, exported_at), archive_rehearsal_ms=ms(exported_at, checked_at))
    finally:
        serving.release()


def stage(point, *, reject=False):
    from cryptography.fernet import InvalidToken
    from pramanyx.cloud import archive

    root = Path.cwd() / "data"
    assert not root.exists() and not archive.remote()
    try:
        backup, manifest = archive.restore(point["digest"] + ".pax", root)
    except InvalidToken:
        assert reject and not root.exists()
        return "wrong key rejected, no staging residue"
    assert not reject and backup.name == point["name"] and len(manifest["sources"]) == point["entries"]
    assert {p.name for p in root.iterdir()} == {"backups"}
    return "staged"


def restore(point):
    from pramanyx.db import backups, recovery
    from pramanyx.db.paths import state_dir

    assert {p.name for p in state_dir().iterdir()} == {"backups"}
    backup = backups.resolve(point["name"])
    manifest, manifest_sha256 = recovery._manifest(backup)
    assert manifest_sha256 == point["digest"]

    def approve(plan):
        return (plan["backup"] == backup.name and set(plan["restored"]) == manifest["sources"].keys()
                and not plan["set_aside"] and not plan["kept"] and not plan["warnings"])

    outcome = backups.restore(backup.name, confirm=approve)
    assert outcome.status == "restored", (outcome.reason, outcome.problems)
    assert not outcome.before_restore and not WAREHOUSE.exists()
    assert recovery._describe(backups.list_backups()[0])["digest"] == manifest_sha256
    for rel, entry in manifest["sources"].items():
        recovery._check_copy(state_dir() / rel, entry)
    return len(outcome.restored)


def reopen(point):
    from pramanyx.actions import outbox
    from pramanyx.db import history, registry
    from pramanyx.notifications import sent_once
    from pramanyx.security.audit import AuditLogger
    from pramanyx.workspace.store import list_workspaces

    expected = point["expected"]
    answer = history.get_chat_answer(expected["answer"]["id"])
    assert answer == expected["answer"] and history.get_chat_answer(point["late"]) is None
    [turn] = history.get_session_turns(answer["session_id"])
    assert turn["id"] == answer["id"] and turn["status"] == "complete"
    assert all(turn[field] == answer["report"][field] for field in ("headline", "sql", "columns", "rows"))
    orders, receipts = answer["connection_id"], expected["receipts"]
    assert AuditLogger.recent(connection_id=orders, label=LABEL) == expected["audit"]
    listed = {c["id"]: c["conn_type"] for c in registry.list_connections() if not c["builtin"]}
    assert listed == {receipts: "duckdb"} and orders == registry.WORKSPACE_ID
    assert any({orders, receipts} <= set(ws.connection_ids) for ws in list_workspaces() if ws.is_default)
    report = answer["report"]
    result = read(orders, report["sql"])
    assert (result.columns, result.rows) == (report["columns"], report["rows"])
    receipt = read(receipts, RECEIPTS)
    assert receipt.rows == [["17"]]

    # Compare the whole queue before advancing only the expired lease. Never
    # drain due work. Even a verification regression must not reach a transport.
    before = pending()
    interrupted, queued = expected["interrupted"], expected["queued"]
    assert before == expected["sends"] and set(before) == {interrupted, queued}
    assert before[queued]["status"] == "queued" and before[queued]["attempts"] == 0
    assert before[interrupted]["status"] == "sending" and before[interrupted]["attempts"] == 1
    expiry = datetime.fromisoformat(before[interrupted]["lease_until"])
    with patch("pramanyx.actions.executor.dispatch_effect", side_effect=AssertionError("dispatch forbidden")) as send:
        assert outbox._sweep_stopped(expiry + timedelta(seconds=1)) == 1
        assert outbox.get(interrupted).status == "unknown"
        settled = outbox.send_now(interrupted, "drill")
        assert settled.status == "delivered" and settled.attempts == 1 and settled.reconciled
        assert outbox.send_now(interrupted, "repeat") == settled
        assert pending() == {queued: before[queued], interrupted: settled.model_dump(mode="json")}
        send.assert_not_called()
    claim = sent_once.claim("drill", answer["id"], required=True)
    assert claim and claim["state"] == sent_once.CLAIMED
    return dict(answer_id=answer["id"], orders=result.rows, receipt=receipt.rows, queued=1, dispatches=send.call_count,
                connections=[orders, receipts], audit_rows=len(expected["audit"]),
                reconciled=settled.reconciled, notification=claim["state"], post_snapshot_turn="absent")


def worker(task, point):
    sys.addaudithook(offline)
    import pramanyx
    from pramanyx.db.paths import state_dir

    assert Path(__file__).resolve().parent == Path.cwd()
    assert Path(pramanyx.__file__).resolve().parent == Path.cwd() / "pramanyx"
    assert state_dir() == Path.cwd() / ("media" if task in ("stage", "reject") else "data")
    if task in ("capture", "reopen"):
        from pramanyx.agent.bootstrap import register_agent_plugins
        register_agent_plugins()
        return capture() if task == "capture" else reopen(point)
    if task == "restore":
        return restore(point)
    return stage(point, reject=task == "reject")


def install(root):
    # Some stores resolve paths relative to the package and others to cwd.
    source = Path(__file__).resolve().parents[1]
    for path in (source / "pramanyx").rglob("*.py"):
        if path.is_symlink():
            raise RuntimeError("Expected regular Python source")
        dst = root / path.relative_to(source)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dst)
    shutil.copyfile(__file__, root / "drill.py")
    for name in ("home", "tmp"):
        (root / name).mkdir()


def run(root, task, key, point=None):
    env = dict(PATH=os.defpath, HOME=str(root / "home"), TMPDIR=str(root / "tmp"),
               PRAMANYX_STATE_DIR=str(root / ("media" if task in ("stage", "reject") else "data")),
               PRAMANYX_SKIP_DOTENV="1", PRAMANYX_DISABLE_SCHEDULERS="1", PRAMANYX_EMBED_BACKEND="disabled",
               PRAMANYX_BACKUPS_FREE_FLOOR_GB="1", PRAMANYX_SECRET_KEY=key)
    code = ("import sys,json,os; sys.path.insert(0,os.getcwd()); import drill; "
            "print(json.dumps(drill.worker(sys.argv[1],json.load(sys.stdin))))")
    child = subprocess.run([sys.executable, "-I", "-B", "-c", code, task], cwd=root, env=env,
                           input=json.dumps(point), stdout=subprocess.PIPE, text=True, check=True, timeout=120)
    return json.loads(child.stdout)


def ms(start, end):
    return round((end - start) * 1000, 2)


def sha256(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").digest()


def rehearse():
    from cryptography.fernet import Fernet

    key = Fernet.generate_key().decode()
    with tempfile.TemporaryDirectory(prefix="dr-receiver-") as target:
        receiver = Path(target).resolve()
        install(receiver)
        with tempfile.TemporaryDirectory(prefix="dr-source-") as tmp:
            source = Path(tmp).resolve()
            install(source)
            (source / "data").mkdir()
            point = run(source, "capture", key)
            # Keep only the authenticated export and the independently closed source.
            [archive] = (source / "data/recovery").glob("*/*.pax")
            media = receiver / "media" / archive.relative_to(source / "data")
            media.parent.mkdir(parents=True)
            shutil.copyfile(archive, media)
            warehouse = receiver / "media" / WAREHOUSE.name
            shutil.copyfile(source / WAREHOUSE, warehouse)
            original = sha256(source / WAREHOUSE)

        assert not source.exists()
        # The expected rows go only to the final reader, never to the restore.
        evidence = {k: point.pop(k) for k in ("expected", "late")}
        negative = run(receiver, "reject", Fernet.generate_key().decode(), point)
        start = time.perf_counter()
        run(receiver, "stage", key, point)
        staged = time.perf_counter()
        restored = run(receiver, "restore", key, point)
        applied = time.perf_counter()
        shutil.copyfile(warehouse, receiver / WAREHOUSE)
        assert sha256(receiver / WAREHOUSE) == original
        ready = time.perf_counter()
        checks = run(receiver, "reopen", key, evidence)
        end = time.perf_counter()
        assert restored == point["entries"]
        return dict(**point, archive_bytes=media.stat().st_size, negative=negative, restored=restored,
                    **checks, stage_ms=ms(start, staged), restore_ms=ms(staged, applied),
                    source_ms=ms(applied, ready), reopen_ms=ms(ready, end), recovery_ms=ms(start, end))


if __name__ == "__main__":
    if len(sys.argv) != 1 or not __debug__:
        raise SystemExit("Run without arguments or Python optimization in an offline sandbox")
    print(json.dumps(rehearse(), indent=2))
