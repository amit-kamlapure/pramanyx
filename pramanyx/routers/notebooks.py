"""Versioned notebook source only. Execution and outputs never enter this router."""
from __future__ import annotations

import json
from contextlib import closing, contextmanager
from dataclasses import dataclass
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from pramanyx.db.registry import list_connections
from pramanyx.db.store_pool import ensure_once
from pramanyx.govern.retrieval_trim import caller_clearances
from pramanyx.govern.tags import check
from pramanyx.metastore import accessible_catalog_ids
from pramanyx.metastore.models import catalog_securable
from pramanyx.org.context import current_org_id, current_user_id
from pramanyx.rbac import Permission
from pramanyx.rbac.deps import gate_permission
from pramanyx.rbac.resolver import has_permission
from pramanyx.security.authz import (
    connection_owner_guard, get_principal, local_operator, require_identity_enabled,
)
from pramanyx.util.time import now_iso
from pramanyx.workspace import store
from pramanyx.workspace.context import current_workspace_id

router = APIRouter(
    prefix="/notebooks/{connection_id}", tags=["notebooks"],
    dependencies=[Depends(connection_owner_guard), gate_permission(Permission.RESOURCE_READ)],
)
WRITE = [gate_permission(Permission.RESOURCE_WRITE)]


class Cell(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    kind: Literal["sql", "python", "note"]
    source: str = Field(max_length=50000)


class Document(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=140)
    cells: list[Cell] = Field(min_length=1, max_length=80)

    @model_validator(mode="after")
    def bounded(self):
        self.title = self.title.strip()
        if not self.title or "\x00" in self.title:
            raise ValueError("Give the notebook a title.")
        if len({c.id for c in self.cells}) != len(self.cells):
            raise ValueError("Each cell must have a unique id.")
        if sum(len(c.source.encode()) for c in self.cells) > 256000:
            raise ValueError("Keep notebook source below 256 KB.")
        return self


class Save(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1)
    document: Document


class Share(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1)
    user: str = Field(min_length=1, max_length=256)
    role: Literal["viewer", "editor", "remove"]


@dataclass(frozen=True)
class Scope:
    keys: tuple[str, str, str]
    actor: str
    signed_in: bool
    writable: bool


def scope(connection_id: str, request: Request, response: Response) -> Scope:
    response.headers["Cache-Control"] = "private, no-store"
    org, ws = current_org_id(), current_workspace_id()
    principal = get_principal(request)
    if require_identity_enabled():
        if (not principal or principal.org_id != org or not principal.user_id.strip()
                or principal.user_id == "anonymous" or principal.user_id != current_user_id()):
            raise HTTPException(403, "A verified identity is required.")
        actor = "user:" + principal.user_id
    else:
        actor = "local:" + local_operator()
    if (not ws or connection_id not in (accessible_catalog_ids(ws) or set())
            or not check(catalog_securable(connection_id), caller_clearances()).allowed
            or not any(c["id"] == connection_id for c in list_connections(org_id=org))):
        raise HTTPException(404, "Connection unavailable in this workspace.")
    return Scope((org, ws, connection_id), actor, require_identity_enabled(),
                 not principal or has_permission(principal, Permission.RESOURCE_WRITE))


def _schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS notebook_heads (
        id TEXT PRIMARY KEY, org_id TEXT NOT NULL, workspace_id TEXT NOT NULL,
        connection_id TEXT NOT NULL, owner_id TEXT NOT NULL, grants_json TEXT NOT NULL,
        revision INTEGER NOT NULL, title TEXT NOT NULL, changed_at TEXT NOT NULL,
        changed_by TEXT NOT NULL)""")
    db.execute("""CREATE INDEX IF NOT EXISTS notebook_scope
        ON notebook_heads(org_id, workspace_id, connection_id, changed_at)""")
    db.execute("""CREATE TABLE IF NOT EXISTS notebook_versions (
        book_id TEXT NOT NULL, revision INTEGER NOT NULL, document_json TEXT NOT NULL,
        changed_at TEXT NOT NULL, changed_by TEXT NOT NULL, change_kind TEXT NOT NULL,
        grants_json TEXT NOT NULL, PRIMARY KEY(book_id, revision))""")
    db.commit()


@contextmanager
def _storage():
    # Use the existing workspace store and its SQLite/Postgres transaction seam.
    with closing(store._conn()) as db:
        ensure_once(db, _schema)
        with db:
            yield db


_SCOPE = "org_id=? AND workspace_id=? AND connection_id=?"


def _role(row, who):
    if row["owner_id"] == who.actor:
        return "owner"
    return json.loads(row["grants_json"]).get(who.actor)


def _head(db, who, book_id):
    row = db.execute("SELECT * FROM notebook_heads WHERE " + _SCOPE + " AND id=?",
                     (*who.keys, book_id)).fetchone()
    if not row or not _role(row, who):
        raise HTTPException(404, "This notebook is unavailable or no longer shared with you.")
    return row


def _summary(row, who):
    role = _role(row, who)
    return {
        "id": row["id"], "title": row["title"], "revision": row["revision"],
        "owner": row["owner_id"], "role": role, "at": row["changed_at"], "author": row["changed_by"],
        "editable": who.writable and role in ("owner", "editor"),
    }


def _version(db, book_id, revision):
    row = db.execute(
        "SELECT * FROM notebook_versions WHERE book_id=? AND revision=?", (book_id, revision)
    ).fetchone()
    if not row:
        raise HTTPException(404, "Revision unavailable.")
    return row


def _read(db, who, head, revision=None):
    rev = revision or head["revision"]
    row = _version(db, head["id"], rev)
    return {
        **_summary(head, who), "viewing": rev, "author": row["changed_by"], "at": row["changed_at"],
        "document": json.loads(row["document_json"]),
        "grants": json.loads(head["grants_json"]) if head["owner_id"] == who.actor else {},
    }


def _record(db, who, book_id, revision, document, grants, at, kind):
    db.execute("""INSERT INTO notebook_versions
        (book_id, revision, document_json, changed_at, changed_by, change_kind, grants_json)
        VALUES (?,?,?,?,?,?,?)""",
        (book_id, revision, document, at, who.actor, kind, grants))
    return _read(db, who, _head(db, who, book_id))


@router.get("")
def notebooks(who: Scope = Depends(scope)):
    with _storage() as db:
        rows = db.execute("SELECT * FROM notebook_heads WHERE " + _SCOPE +
                          " ORDER BY changed_at DESC", who.keys).fetchall()
        return {"me": who.actor, "signed_in": who.signed_in, "writable": who.writable,
                "books": [_summary(row, who) for row in rows if _role(row, who)]}


@router.post("", status_code=201, dependencies=WRITE)
def create(document: Document, who: Scope = Depends(scope)):
    book_id, at = uuid4().hex, now_iso()
    with _storage() as db:
        db.execute("""INSERT INTO notebook_heads
            (id,org_id,workspace_id,connection_id,owner_id,grants_json,revision,title,changed_at,changed_by)
            VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (book_id, *who.keys, who.actor, "{}", 1, document.title, at, who.actor))
        return _record(db, who, book_id, 1, document.model_dump_json(), "{}", at, "created")


@router.get("/{book_id}")
def read(book_id: str, revision: int | None = Query(None, ge=1), who: Scope = Depends(scope)):
    with _storage() as db:
        return _read(db, who, _head(db, who, book_id), revision)


@router.get("/{book_id}/history")
def history(book_id: str, who: Scope = Depends(scope)):
    with _storage() as db:
        head = _head(db, who, book_id)
        rows = db.execute("""SELECT revision,changed_by,changed_at,change_kind FROM notebook_versions
            WHERE book_id=? AND revision<=? ORDER BY revision DESC LIMIT 100""",
            (book_id, head["revision"])).fetchall()
        return [dict(row) for row in rows]


@router.put("/{book_id}", dependencies=WRITE)
def update(book_id: str, body: Save | Share, who: Scope = Depends(scope)):
    with _storage() as db:
        head = _head(db, who, book_id)
        role = _role(head, who)
        if role == "viewer" or (isinstance(body, Share) and role != "owner"):
            raise HTTPException(403, "You do not have permission to make this change.")
        grants = json.loads(head["grants_json"])
        if isinstance(body, Share):
            target = "user:" + body.user.strip()
            if not who.signed_in or not body.user.strip() or target == who.actor:
                raise HTTPException(403, "Share with another signed-in user.")
            if body.role == "remove":
                grants.pop(target, None)
            else:
                if len(grants) >= 100 and target not in grants:
                    raise HTTPException(422, "This notebook already has 100 collaborators.")
                grants[target] = body.role
            title = head["title"]
            document = _version(db, book_id, head["revision"])["document_json"]
            kind = "access"
        else:
            document, title, kind = body.document.model_dump_json(), body.document.title, "edited"
        at, acl = now_iso(), json.dumps(grants)
        # Access changes use the same compare-and-swap as content, so revocation
        # invalidates drafts based on an older permission check.
        if body.revision != head["revision"] or db.execute(
            """UPDATE notebook_heads SET title=?, revision=revision+1, grants_json=?,
               changed_at=?, changed_by=? WHERE id=? AND revision=? AND """ + _SCOPE,
            (title, acl, at, who.actor, book_id, body.revision, *who.keys),
        ).rowcount != 1:
            raise HTTPException(409, "A newer revision exists. Your changes were not saved.")
        return _record(db, who, book_id, body.revision + 1, document, acl, at, kind)
