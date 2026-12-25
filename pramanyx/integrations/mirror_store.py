"""One encrypted binding per personal installation, plus idempotent change notices."""
from contextlib import closing, contextmanager
import hashlib
import json
from uuid import uuid4

from fastapi import HTTPException

from pramanyx.db.backend import connect_state_store
from pramanyx.secretvault import decrypt_secret, encrypt_secret, is_encrypted
from pramanyx.util.time import now_iso_z


@contextmanager
def _store():
    with closing(connect_state_store("integration_channels.db")) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS mirror_channels (
            channel TEXT PRIMARY KEY, generation TEXT NOT NULL, sealed TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS mirror_notices (
            channel TEXT NOT NULL, event_digest TEXT NOT NULL, kind TEXT NOT NULL,
            received TEXT NOT NULL, PRIMARY KEY(channel, event_digest))""")
        yield db


def load(channel):
    with _store() as db:
        row = db.execute("SELECT generation, sealed FROM mirror_channels WHERE channel=?", [channel]).fetchone()
    if not row:
        return None
    plain = decrypt_secret(row[1]) if is_encrypted(row[1]) else None
    if not plain:
        raise HTTPException(503, "Integration settings unavailable.")
    return dict(json.loads(plain), generation=row[0])


def save(channel, binding, previous):
    generation = uuid4().hex
    sealed = encrypt_secret(json.dumps(binding))
    if not is_encrypted(sealed):
        raise HTTPException(503, "Cannot secure integration settings.")
    with _store() as db:
        if previous:
            changed = db.execute("""UPDATE mirror_channels SET generation=?, sealed=?
                WHERE channel=? AND generation=?""", [generation, sealed, channel, previous["generation"]])
        else:
            changed = db.execute("""INSERT INTO mirror_channels VALUES(?,?,?)
                ON CONFLICT(channel) DO NOTHING""", [channel, generation, sealed])
        if changed.rowcount != 1:
            raise HTTPException(409, "Settings changed. Reload before retrying.")
    return generation


def record(channel, generation, events):
    if not events:
        return
    with _store() as db:
        # Serialize a delivery with concurrent rotation or disconnection.
        if db.execute("""UPDATE mirror_channels SET generation=generation
                WHERE channel=? AND generation=?""", [channel, generation]).rowcount != 1:
            raise HTTPException(409, "Binding changed.")
        for event, kind in events:
            event_hash = hashlib.sha256(event.encode()).hexdigest()
            db.execute("""INSERT INTO mirror_notices VALUES(?,?,?,?)
                ON CONFLICT(channel,event_digest) DO NOTHING""", [channel, event_hash, kind, now_iso_z()])


def latest(channel):
    with _store() as db:
        row = db.execute("""SELECT kind, received, count(*) OVER () FROM mirror_notices
            WHERE channel=? ORDER BY received DESC LIMIT 1""", [channel]).fetchone()
    return dict(kind=row[0], received=row[1], count=row[2]) if row else None
