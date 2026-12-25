import json
import shutil
import sqlite3
from contextlib import closing

import pytest
from cryptography.fernet import Fernet, InvalidToken

from scripts.seal_fabric_history import PREFIX, seal


def test_seal_is_atomic_verified_and_idempotent(tmp_path):
    key = Fernet.generate_key()
    key_path = tmp_path / ".pramanyx_key"
    key_path.write_bytes(key)
    cipher = Fernet(key)
    path = tmp_path / "incremental_pipelines.db"
    backup = tmp_path / "trusted.db"
    raw = json.dumps(dict(kind="Created", revision=1, received="2026-01-01"))
    sample = PREFIX + cipher.encrypt(raw.encode()).decode()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE fabric_events(owner TEXT,object_id TEXT,revision INTEGER,event TEXT)")
        db.executemany("INSERT INTO fabric_events VALUES ('a',?,1,?)", [("0", sample), ("1", raw), ("2", raw)])
    shutil.copyfile(path, backup)
    with pytest.raises(ValueError):
        seal(tmp_path, path, apply=True)
    key_path.write_bytes(Fernet.generate_key())
    with pytest.raises(InvalidToken):
        seal(tmp_path, backup, apply=True)
    key_path.write_bytes(key)
    with closing(sqlite3.connect(backup)) as db, db:
        db.execute("DELETE FROM fabric_events WHERE object_id='2'")
    with pytest.raises(ValueError):
        seal(tmp_path, backup, apply=True)
    shutil.copyfile(path, backup)
    assert seal(tmp_path, backup) == (2, 2)
    assert seal(tmp_path, backup, apply=True) == (2, 2)
    assert seal(tmp_path, backup, apply=True) == (0, 0)
    with closing(sqlite3.connect(path)) as db:
        rows = [r[0] for r in db.execute("SELECT event FROM fabric_events ORDER BY object_id")]
    assert rows[0] == sample
    assert all(cipher.decrypt(row[len(PREFIX):].encode()).decode() == raw for row in rows)
