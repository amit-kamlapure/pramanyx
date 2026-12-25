"""Offline SQLite migration for pre-encryption Fabric history.

Stop the API. Pass the local state directory and an independent trusted backup
of incremental_pipelines.db. Dry run unless --apply is supplied. No event is
imported from the backup. Never use this to repair a failed encrypted read.
"""
import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from cryptography.fernet import Fernet

PREFIX = "enc:v1:"


def seal(state: Path, backup: Path, *, apply=False):
    path = state / "incremental_pipelines.db"
    if path.samefile(backup):
        raise ValueError("A separate, trusted snapshot is required.")
    cipher = Fernet((state / ".pramanyx_key").read_bytes().strip())
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)) as db, \
            closing(sqlite3.connect(backup.resolve().as_uri() + "?mode=ro", uri=True)) as old, db:
        db.execute("BEGIN IMMEDIATE")
        old.execute("BEGIN")
        histories = db.execute(
            "SELECT DISTINCT owner,object_id FROM fabric_events WHERE substr(event,1,7)<>?",
            (PREFIX,),
        ).fetchall()
        if not histories:
            return 0, 0
        # Never create a replacement key or seal with a foreign installation's key.
        sample = db.execute("SELECT event FROM fabric_events WHERE substr(event,1,7)=? LIMIT 1",
                            (PREFIX,)).fetchone()
        if not sample:
            raise ValueError("Cannot verify the local key against existing sealed evidence.")
        cipher.decrypt(sample[0][len(PREFIX):].encode())
        query = "SELECT revision,event FROM fabric_events WHERE owner=? AND object_id=? ORDER BY revision"
        count = 0
        for key in histories:
            rows = db.execute(query, key).fetchall()
            if rows != old.execute(query, key).fetchall():
                raise ValueError("History differs from the trusted snapshot.")
            for expected, (revision, raw) in enumerate(rows, 1):
                if not raw.startswith("{"):
                    raise ValueError("Mixed or unknown history format.")
                event = json.loads(raw)
                if (revision != expected or event.get("revision") != revision
                        or not event.get("kind") or not event.get("received")
                        or (revision == 1 and event["kind"] != "Created")):
                    raise ValueError("Invalid legacy history.")
                stored = PREFIX + cipher.encrypt(raw.encode()).decode()
                if apply:
                    changed = db.execute(
                        "UPDATE fabric_events SET event=? WHERE owner=? AND object_id=? AND revision=? AND event=?",
                        (stored, *key, revision, raw),
                    )
                    if changed.rowcount != 1:
                        raise RuntimeError("Concurrent change.")
                count += 1
            if apply:
                recovered = [(rev, cipher.decrypt(text[len(PREFIX):].encode()).decode())
                             for rev, text in db.execute(query, key)]
                if recovered != rows:
                    raise ValueError("History failed verification.")
        return len(histories), count


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("state", type=Path)
    parser.add_argument("backup", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    objects, receipts = seal(args.state, args.backup, apply=args.apply)
    print("Sealed and verified" if args.apply else "Would seal", objects, "histories and", receipts, "events")
