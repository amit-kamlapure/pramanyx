"""Deployment recovery drills. Only the rolling backup directory is an input.

A rehearsal models losing the state disk. Restore every entry (including the audit
log) to a new private directory and check it there. Never run the offline restore,
attach live databases, apply migrations or copy current rows into the drill.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import time
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

from pramanyx.db import backups

logger = logging.getLogger(__name__)


class Refused(Exception):
    """Safe for the audit log and the client. Never include paths or store contents."""


def _manifest(point: backups.Backup) -> tuple[dict, str]:
    path = point.folder / backups.MANIFEST
    if path.is_symlink() or point.folder.is_symlink() or point.folder.parent.is_symlink():
        raise Refused("The backup contains a link.")
    try:
        raw = path.read_bytes()
        data = json.loads(raw)
        if (not isinstance(data, dict) or data.get("format") != backups.MANIFEST_FORMAT
                or data.get("name") != point.name):
            raise Refused("The manifest format or backup name does not match.")
        if data.get("complete") is not True or data.get("failed"):
            raise Refused("This backup is incomplete.")
        sources = data["sources"]
        if not isinstance(sources, dict) or not sources:
            raise Refused("The manifest has no recoverable entries.")
        for rel, entry in sources.items():
            kind = entry["kind"]
            if (not rel or "\\" in rel or "\x00" in rel
                    or (os.name == "nt" and (":" in rel or Path(rel).is_reserved()))
                    or any(part in ("", ".", "..") for part in rel.split("/"))
                    or kind not in ("sqlite", "file")
                    or entry["stored"] != (f"stores/{rel}.gz" if kind == "sqlite" else f"files/{rel}")):
                raise Refused("The manifest contains an unsafe or unknown entry.")
            if (not re.fullmatch("[0-9a-f]{64}", entry["sha256"])
                    or (kind == "file" and entry["bytes"] != entry["source_bytes"] and not entry.get("note"))
                    or any(type(entry[k]) is not int or entry[k] < 0 for k in ("bytes", "source_bytes"))
                    or (kind == "sqlite" and (type(entry["user_version"]) is not int
                        or not isinstance(entry["rows"], dict)
                        or any(type(n) is not int or n < 0 for n in entry["rows"].values())))):
                raise Refused("An entry lacks valid verification metadata.")
        totals = data["totals"]
        if (len(sources) != totals["copied"] + totals["linked"]
                or sum(e["bytes"] for e in sources.values()) != totals["bytes"]
                or not isinstance(data["not_copied"], list)):
            raise Refused("Manifest totals do not match the inventory.")
        return data, hashlib.sha256(raw).hexdigest()
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
        raise Refused("The manifest is unreadable or malformed.") from exc


def _describe(point: backups.Backup) -> dict:
    item = {"name": point.name, "taken_at": point.taken_at.isoformat()}
    try:
        manifest, digest = _manifest(point)
    except Refused as exc:
        return {**item, "problem": str(exc)}
    entries = manifest["sources"].values()
    return {
        **item, "digest": digest, "bytes": manifest["totals"]["bytes"],
        "stores": sum(e["kind"] == "sqlite" for e in entries),
        "files": sum(e["kind"] == "file" for e in entries),
        "excluded": len(manifest["not_copied"]), "warnings": sum(bool(e.get("note")) for e in entries),
    }


def inventory() -> dict:
    directory = backups.backups_dir()
    if directory.is_symlink():
        raise Refused("The backup directory is a link.")
    health = backups.health_block()
    return {
        "schedule": _schedule(),
        "points": [_describe(point) for point in backups.list_backups()],
        # last_error and detail can contain sensitive absolute paths.
        "health": {key: health[key] for key in ("ok", "last_check", "outcome")},
    }


def _stored(point: backups.Backup, entry: dict) -> Path:
    path = point.folder
    for part in entry["stored"].split("/"):
        path = path / part
        if path.is_symlink():
            raise Refused("The backup contains a link.")
    if not path.is_file() or path.stat().st_size != entry["bytes"]:
        raise Refused("A stored entry is missing or has the wrong size.")
    if backups._sha256(path) != entry["sha256"]:
        raise Refused("A stored entry failed its SHA-256 check.")
    return path


def _unpack(stored: Path, dst: Path, entry: dict) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation also refuses case-equivalent names on insensitive volumes.
    with dst.open("xb") as output:
        if entry["kind"] == "sqlite":
            # source_bytes includes WAL frames. It is an estimate, not an exact
            # decompressed size. Bound expansion even for a malformed archive.
            remaining = entry["source_bytes"] + 1024 * 1024
            with gzip.open(stored, "rb") as source:
                while chunk := source.read(1024 * 1024):
                    remaining -= len(chunk)
                    if remaining < 0:
                        raise Refused("A database exceeds its staging allowance.")
                    output.write(chunk)
        else:
            with stored.open("rb") as source:
                shutil.copyfileobj(source, output, 1024 * 1024)


def _check_copy(dst: Path, entry: dict) -> None:
    if entry["kind"] == "file":
        if backups._sha256(dst) != entry["sha256"]:
            raise Refused("A staged file failed its SHA-256 check.")
        return
    if backups._header(dst) != backups._SQLITE_MAGIC:
        raise Refused("A staged database has an invalid SQLite header.")
    with closing(backups._connect_ro(dst)) as conn:
        conn.execute("PRAGMA trusted_schema=OFF")
        if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise Refused("A staged database failed SQLite quick_check.")
        if conn.execute("PRAGMA user_version").fetchone()[0] != entry["user_version"]:
            raise Refused("A staged database has the wrong version.")
        if backups._table_rows(conn) != entry["rows"]:
            raise Refused("Staged tables or row counts differ from the manifest.")


def _check(name: str, digest: str, rehearse: bool, result: dict) -> None:
    if not backups._LOCK.acquire(blocking=False):
        raise Refused("A backup or another check is running. Try again shortly.")
    try:
        if backups.backups_dir().is_symlink():
            raise Refused("The backup directory is a link.")
        points = backups.list_backups()
        if result.get("scheduled"):
            if not points:
                raise Refused("No rolling backup is available for the scheduled check.")
            # Never silently fall back to an older snapshot if the newest is incomplete.
            point = points[0]
            result["name"] = point.name
        else:
            point = next((p for p in points if p.name == name), None)
        if point is None:
            raise Refused("This backup is no longer available. Refresh the list.")
        manifest, actual = _manifest(point)
        if result.get("scheduled"):
            result["digest"] = actual
        elif actual != digest:
            raise Refused("The manifest changed. Refresh the list before checking it.")
        entries = manifest["sources"]
        result.update(total=len(entries), checked=0, staged=0, stores=0, tables=0, rows=0)
        if not rehearse:
            for entry in entries.values():
                _stored(point, entry)
                result["checked"] += 1
            return

        usage = shutil.disk_usage(point.folder.parent)
        needed = sum(max(e["source_bytes"], e["bytes"]) + (1024 ** 2 if e["kind"] == "sqlite" else 0)
                     for e in entries.values())
        if usage.free - needed < backups.free_floor(usage.total):
            raise Refused("Staging would breach the backup disk reserve. Free space and retry.")
        with tempfile.TemporaryDirectory(prefix=".rehearsal-", dir=point.folder.parent) as tmp:
            for rel, entry in entries.items():
                source = _stored(point, entry)
                result["checked"] += 1
                _unpack(source, Path(tmp) / rel, entry)
            for rel, entry in entries.items():
                _check_copy(Path(tmp) / rel, entry)
                result["staged"] += 1
                if entry["kind"] == "sqlite":
                    result["stores"] += 1
                    result["tables"] += len(entry["rows"])
                    result["rows"] += sum(entry["rows"].values())
    finally:
        backups._LOCK.release()


_SCOPE = "deployment-recovery"
_CHECKS = ("verify", "rehearse")
_INTERVAL = {"daily": timedelta(days=1), "weekly": timedelta(weeks=1)}


def _schedule() -> dict:
    from pramanyx.kernel.ledger import Ledger

    # Deployment-wide, like the backups. An untouched installation writes nothing.
    return Ledger.default().kv_get(_SCOPE, "schedule", {
        "verify": "off", "rehearse": "off", "next_due": {}, "revision": "",
    })


def _save_schedule(change: dict) -> None:
    from pramanyx.kernel.ledger import Ledger

    ledger = Ledger.default()
    previous = _schedule()
    conflict = "The recovery schedule changed. Refresh and review the current settings."
    if change["revision"] != previous["revision"]:
        raise Refused(conflict)
    now = backups._now().isoformat()
    # First run on the next hourly tick. Editing one cadence leaves the other intact.
    due = {k: previous["next_due"][k] if previous[k] == change[k] else now
           for k in _CHECKS if change[k] != "off"}
    saved = {**change, "next_due": due, "revision": uuid4().hex}
    if previous["revision"]:
        written = ledger.kv_replace_if(_SCOPE, "schedule", previous, saved)
    else:
        written = ledger.kv_put_if_absent(_SCOPE, "schedule", saved)
    if not written:
        raise Refused(conflict)


def run_due(now: datetime) -> None:
    """Called by the serving process's hourly backup job, after any pruning."""
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.org.context import DEFAULT_ORG_ID, using_org

    with using_org(DEFAULT_ORG_ID):
        schedule = _schedule()
        due = []
        next_due = dict(schedule["next_due"])
        for key in _CHECKS:
            interval = _INTERVAL.get(schedule[key])
            if interval is None:
                continue
            start = datetime.fromisoformat(next_due[key])
            if start <= now:
                due.append(key)
                # Keep the original cadence despite delayed ticks. After downtime,
                # check once and advance directly to the next future interval.
                next_due[key] = (start + interval * ((now - start) // interval + 1)).isoformat()
        if not due or backups._LOCK.locked():
            return
        claimed = {**schedule, "next_due": next_due}
        ledger = Ledger.default()
        if not ledger.kv_replace_if(_SCOPE, "schedule", schedule, claimed):
            return
        try:
            # Staging already checks every hash, so coincident checks share a single read.
            run("rehearse" if "rehearse" in due else "verify", "", "", scheduled=due)
        except Exception:
            # No confirmed audit result. Retry next tick unless an admin edited the schedule.
            ledger.kv_replace_if(_SCOPE, "schedule", claimed, schedule)
            raise


def history() -> list[dict]:
    """Show each action once. A start without a recorded outcome stays visible."""
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.org.context import current_org_id

    recent: dict[str, dict] = {}
    for event in Ledger.default().events(kind="action.approval", org_id=current_org_id(),
                                         conn_id=_SCOPE, limit=40):
        payload = event["payload"]
        if payload.get("action") not in ("recovery.backup", "recovery.verify", "recovery.rehearse", "recovery.schedule"):
            continue
        report = json.loads(payload["detail"])
        recent.setdefault(report["id"], {
            **report, "actor": payload["actor"], "at": event["at"], "seq": event["seq"],
            "action": payload["action"].removeprefix("recovery."),
        })
        if len(recent) == 10:
            break
    return list(recent.values())


def run(action: str, name: str, digest: str, *, schedule: dict | None = None,
        scheduled: list[str] | None = None) -> dict:
    """Always journal intent before work and a correlated result after cleanup."""
    from pramanyx.db.serving import serving_pid
    from pramanyx.govern.actions import ActionRisk, audit
    from pramanyx.security.authz import caller

    result = {"id": uuid4().hex, "action": action, "name": name, "digest": digest, "status": "started"}
    if schedule is not None:
        result["schedule"] = {k: schedule[k] for k in _CHECKS}
    if scheduled:
        result["scheduled"] = scheduled
    actor = "system" if scheduled else caller()

    def record() -> None:
        audit(f"recovery.{action}", _SCOPE, result["status"], actor=actor,
              risk=ActionRisk.READ_ONLY if action in _CHECKS else ActionRisk.LOW, detail=json.dumps(result))

    record()
    start = time.monotonic()
    try:
        if action == "schedule":
            if schedule is None:
                raise Refused("Choose the frequency for both checks.")
            _save_schedule(schedule)
            result["status"] = "saved"
        elif action == "backup":
            if serving_pid() != os.getpid() or os.environ.get("VERCEL"):
                raise Refused("Only the process serving local state can take a backup.")
            if backups.backups_dir().is_symlink():
                raise Refused("The backup directory is a link.")
            outcome = backups.take(reason="admin", force=True, do_prune=False, reuse_previous=False)
            result["name"] = outcome.stamp or ""
            if outcome.status != "taken":
                raise Refused({"busy": "Another backup or check is running.",
                               "skipped_space": "The backup would breach the disk reserve."}.get(
                                   outcome.status, "Backup failed. Check the server log."))
            _, result["digest"] = _manifest(backups.resolve(result["name"]))
            result["status"] = "taken"
        else:
            _check(name, digest, action == "rehearse", result)
            result["status"] = "passed"
    except Refused as exc:
        result.update(status="failed", problem=str(exc))
    except sqlite3.Error:
        result.update(status="failed", problem="A staged SQLite database could not be read.")
    except Exception as exc:
        logger.exception("Recovery action %s failed", result["id"])
        result.update(status="failed", problem=f"Recovery operation failed ({type(exc).__name__}). Check server logs.")
    result["elapsed_ms"] = round((time.monotonic() - start) * 1000)
    record()
    return result
