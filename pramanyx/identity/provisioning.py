"""SCIM lifecycle in the RBAC store. A directory import cannot undo a suspension."""
from __future__ import annotations

import os
import re
import time
from contextlib import closing, contextmanager
from uuid import uuid4

from pramanyx.db.store_pool import ensure_once
from pramanyx.rbac import directory
from pramanyx.util.time import now_iso


class Conflict(Exception):
    """Concurrent modification or a duplicate identity."""


def managed() -> bool:
    return "PRAMANYX_SCIM_TOKEN" in os.environ or os.getenv("PRAMANYX_SCIM_REQUIRED") == "1"


def email_key(value: str) -> str:
    if not isinstance(value, str) or len(value) > 254 or not re.fullmatch(
        r"[^@:\s\x00-\x1f]+@[^@:\s\x00-\x1f]+\.[^@:\s\x00-\x1f]+", value
    ):
        raise ValueError("userName must be a sign-in email address")
    return value.lower()


def _schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS scim_users (
        org_id TEXT NOT NULL, email TEXT NOT NULL, resource_id TEXT NOT NULL UNIQUE,
        external_id TEXT, active INTEGER NOT NULL, deleted INTEGER NOT NULL,
        cutoff BIGINT NOT NULL, revision INTEGER NOT NULL, subject TEXT,
        PRIMARY KEY (org_id, email), UNIQUE (org_id, external_id))""")
    db.commit()


@contextmanager
def connection():
    with closing(directory._conn()) as db:
        ensure_once(db, directory._ensure_schema)
        ensure_once(db, _schema)
        with db:
            yield db


def job_membership(org: str, user: str) -> str:
    """Fence unattended work on revocation, even after the account is reactivated."""
    if org != os.environ.get("PRAMANYX_DEPLOYMENT_ORG"):
        raise PermissionError("The job belongs to another deployment.")
    with connection() as db:
        row = db.execute("SELECT resource_id,cutoff,active,deleted,subject FROM scim_users WHERE org_id=? AND email=?",
                         (org, user.lower())).fetchone()
    if not row and not managed():
        return ""
    if not row or not row["active"] or row["deleted"] or not row["subject"]:
        raise PermissionError("The operator no longer has an active directory identity.")
    return f"{row['resource_id']}:{row['cutoff']}"


def allowed(org: str, user: str, issued_at: int, subject: str | None = None) -> bool:
    """One live check per credential. Bind managed email to its first verified issuer/subject."""
    if not managed() and "PRAMANYX_DEPLOYMENT_ORG" not in os.environ:
        return True
    if org != os.getenv("PRAMANYX_DEPLOYMENT_ORG"):
        return False
    with connection() as db:
        row = db.execute("SELECT * FROM scim_users WHERE org_id=? AND email=?",
                         (org, user.lower())).fetchone()
        if not row:
            return not managed()
        if not row["active"] or row["deleted"] or issued_at <= row["cutoff"]:
            return False
        if subject is None:
            return True
        if row["subject"] is not None:
            return row["subject"] == subject
        changed = db.execute(
            """UPDATE scim_users SET subject=? WHERE org_id=? AND email=? AND revision=?
               AND (subject IS NULL OR subject=?)""", (subject, org, user.lower(), row["revision"], subject))
        return changed.rowcount == 1


_SELECT = """SELECT s.*, p.name, p.title FROM scim_users s
             JOIN people p ON s.org_id=p.org_id AND s.email=p.email
             WHERE s.org_id=? AND s.deleted=0"""


def lookup(org, resource_id):
    with connection() as db:
        row = db.execute(_SELECT + " AND s.resource_id=?", (org, resource_id)).fetchone()
        return dict(row) if row else None


def search(org, field, value, offset, count):
    sql = _SELECT
    params = [org]
    if field:
        sql += {"username": " AND s.email=?", "externalid": " AND s.external_id=?",
                "id": " AND s.resource_id=?"}[field]
        params.append(value.lower() if field == "username" else value)
    with connection() as db:
        total = db.execute("SELECT COUNT(*) AS n FROM (" + sql + ") matches", params).fetchone()["n"]
        rows = db.execute(sql + " ORDER BY s.email LIMIT ? OFFSET ?", (*params, count, offset)).fetchall()
        return total, [dict(row) for row in rows]


def save(org, profile, previous=None, *, delete=False):
    """Apply the lifecycle and People changes atomically. Retain tombstones and subject bindings."""
    email = profile["email"]
    active = int(not delete and profile["active"])
    external = None if delete else profile.get("external_id")
    resource_id = previous["resource_id"] if previous else str(uuid4())
    now = int(time.time())
    with connection() as db:
        if previous:
            cutoff = now if not active or not previous["active"] else previous["cutoff"]
            cursor = db.execute(
                """UPDATE scim_users SET active=?, deleted=?, cutoff=?, external_id=?, revision=revision+1
                   WHERE org_id=? AND resource_id=? AND revision=? AND deleted=0""",
                (active, int(delete), cutoff, external, org, resource_id, previous["revision"]))
        else:
            cursor = db.execute(
                """INSERT INTO scim_users (org_id,email,resource_id,external_id,active,deleted,cutoff,revision)
                   VALUES (?,?,?,?,?,0,?,1)
                   ON CONFLICT(org_id,email) DO UPDATE SET resource_id=excluded.resource_id,
                   external_id=excluded.external_id,active=excluded.active,deleted=0,
                   cutoff=excluded.cutoff,revision=scim_users.revision+1 WHERE scim_users.deleted=1""",
                (org, email, resource_id, external, active, now))
        if cursor.rowcount != 1:
            raise Conflict
        db.execute(
            """INSERT INTO people (org_id,email,name,title,source,active,imported_at)
               VALUES (?,?,?,?,'scim',?,?) ON CONFLICT(org_id,email) DO UPDATE SET
               name=excluded.name,title=excluded.title,source='scim',active=excluded.active,
               imported_at=excluded.imported_at""",
            (org, email, profile.get("name", ""), profile.get("title", ""), active, now_iso()))
        result = db.execute(_SELECT + " AND s.resource_id=?", (org, resource_id)).fetchone()
    if not active:
        # The committed cutoff already denies access, even if ledger cleanup is interrupted.
        from pramanyx.security.sessions import revoke_person
        revoke_person(org, email)
    _record(org, resource_id, previous, bool(active), delete)
    return dict(result) if result else None


def _record(org, resource_id, previous, active, delete):
    """Journal lifecycle changes without bearer credentials or profile data."""
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.org.context import using_org

    action = "created" if previous is None else "updated"
    if delete:
        action = "deleted"
    elif previous and bool(previous["active"]) != active:
        action = "reactivated" if active else "suspended"
    try:
        with using_org(org):
            Ledger.default().emit("directory.scim", {
                "by": "scim", "resource_id": resource_id, "action": action, "active": active,
            })
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "SCIM change applied but journal write failed", counter="directory.scim.journal")
