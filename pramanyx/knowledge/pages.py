"""Connection Pages live in the artifact store. Each save appends a revision.

Two pointers (current and published) can mark the same revision. Only the
author can see the current one while it differs. Deletion retires both and
leaves a tombstone. Neither the editable owner nor the client sets authorship.
"""
from __future__ import annotations

import base64
import binascii
import re
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from pramanyx.db.backend import connect_store, is_postgres
from pramanyx.db.sqlite_util import resolve_db_path
from pramanyx.discover.items import KINDS
from pramanyx.org.context import current_org_id
from pramanyx.util.time import now_iso_z

_Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
_Source = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4096)]


class PageRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str
    citation: str = Field("", pattern=r"^(?:[a-f0-9]{32})?$")
    id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1024)]

    @field_validator("kind")
    @classmethod
    def discover_kind(cls, kind: str) -> str:
        if kind not in KINDS and kind != "entity":
            raise ValueError("Unknown Discover kind.")
        return kind


class Attachment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: _Name
    id: str = Field("", max_length=32)
    url: str = Field("", max_length=4096)
    size: int = 0
    # Accepted on write only. Revision payloads and search results never carry bytes.
    content: str = Field("", max_length=7_000_000)


class PageFields(BaseModel):
    attachments: list[Attachment] = Field(default_factory=list, max_length=20)
    model_config = ConfigDict(extra="forbid")
    kind: Literal["folder", "page"]
    title: _Name
    parent_id: str = Field("", max_length=100)
    domain: str = Field("", max_length=300)
    owner: str = Field("", max_length=500)
    synonyms: list[_Name] = Field(default_factory=list, max_length=100)
    description: str = Field("", max_length=10000)
    body: str = Field("", max_length=1_000_000)
    editor_doc: str = Field("", max_length=3_000_000)
    related: list[PageRef] = Field(default_factory=list, max_length=100)
    sources: list[_Source] = Field(default_factory=list, max_length=100)
    state: Literal["draft", "published"] = "draft"


class PageSnapshot(PageFields):
    # Resolved on read from the viewer's visible assets, never stored with the body.
    related_details: list[dict[str, str]] = Field(default_factory=list)
    related_names: list[str] = Field(default_factory=list)
    id: str
    revision: int
    updated_at: str
    author: str


class Page(PageSnapshot):
    can_edit: bool = False
    published: PageSnapshot | None = None


class PageCreate(PageFields):
    related_details: list[dict[str, str]] = Field(default_factory=list)
    related_names: list[str] = Field(default_factory=list, max_length=100)
    # Accept a whole Page on round trips, but never persist client-supplied metadata.
    id: str = Field("", max_length=100)
    revision: int = Field(0, ge=0, strict=True)
    updated_at: str = ""
    author: str = ""
    can_edit: bool = False
    published: PageSnapshot | None = None


class PageUpdate(PageCreate):
    revision: int = Field(..., ge=1, strict=True)


_DDL = """
CREATE TABLE IF NOT EXISTS page_files (
    org_id TEXT NOT NULL, connection_id TEXT NOT NULL, page_id TEXT NOT NULL, file_id TEXT NOT NULL,
    name TEXT NOT NULL, size INTEGER NOT NULL, content TEXT NOT NULL,
    PRIMARY KEY (org_id, connection_id, page_id, file_id)
);
CREATE TABLE IF NOT EXISTS page_revisions (
    org_id TEXT NOT NULL, connection_id TEXT NOT NULL, page_id TEXT NOT NULL,
    revision INTEGER NOT NULL, author TEXT NOT NULL, updated_at TEXT NOT NULL,
    kind TEXT NOT NULL, parent_id TEXT NOT NULL, payload TEXT,
    is_current INTEGER NOT NULL, is_published INTEGER NOT NULL,
    PRIMARY KEY (org_id, connection_id, page_id, revision)
);
CREATE INDEX IF NOT EXISTS page_heads ON page_revisions (org_id, connection_id, is_current, is_published);
"""


@contextmanager
def _store(write_connection: str = ""):
    path = resolve_db_path("PRAMANYX_ARTIFACTS_DB", Path(__file__).resolve().parents[2] / "data" / "artifacts.db")
    with closing(connect_store(path, row_factory=True)) as db:
        db.executescript(_DDL)
        with db:
            # Lock before checking the whole tree, including competing moves and child creation.
            if write_connection:
                if is_postgres():
                    db.execute("SELECT pg_advisory_xact_lock(hashtext(?))",
                               (f"pages:{current_org_id()}:{write_connection}",))
                else:
                    db.execute("BEGIN IMMEDIATE")
            yield db


def published_pages(connections: dict[str, str]) -> list[tuple[str, PageSnapshot]]:
    """Discover reads only published pages, never a folder or a working copy."""
    if not connections:
        return []
    with _store() as db:
        marks = ",".join("?" for _ in connections)
        rows = db.execute(
            f"SELECT connection_id, payload FROM page_revisions WHERE org_id=? AND connection_id IN ({marks}) "
            "AND is_published=1 AND kind='page'", (current_org_id(), *connections)).fetchall()
    return [(r["connection_id"], PageSnapshot.model_validate_json(r["payload"])) for r in rows]


def list_pages(connection_id: str, person: str) -> list[Page]:
    with _store() as db:
        rows = db.execute(
            "SELECT payload FROM page_revisions WHERE org_id=? AND connection_id=? "
            "AND (is_published=1 OR (is_current=1 AND author=?)) ORDER BY page_id, revision",
            (current_org_id(), connection_id, person)).fetchall()
    visible: dict[str, Page] = {}
    for row in rows:
        # When both are visible the published revision always precedes the draft.
        page = Page.model_validate_json(row["payload"])
        previous = visible.get(page.id)
        if previous:
            page.published = PageSnapshot.model_validate(previous, from_attributes=True)
        visible[page.id] = page
    return sorted(visible.values(), key=lambda p: (p.title.casefold(), p.id))


def _check_parent(rows, page_id: str, body: PageFields, person: str) -> None:
    if not body.parent_id:
        return
    # Follow both copies. No combination of a reader's own drafts and the
    # published tree may form a loop, even after another author publishes.
    parents: dict[str, set[str]] = {}
    available = False
    for r in rows:
        if r["kind"] != "folder":
            continue
        parents.setdefault(r["page_id"], set()).add(r["parent_id"])
        if r["page_id"] == body.parent_id and (
            r["is_published"] or (body.state == "draft" and r["author"] == person)
        ):
            available = True
    if not available:
        raise HTTPException(422, "Choose an available folder. Publish the folder before publishing its contents.")
    pending = {body.parent_id}
    seen = set()
    while pending:
        key = pending.pop()
        if key == page_id:
            raise HTTPException(422, "A folder cannot be moved inside itself.")
        seen.add(key)
        pending.update(parents.get(key, set()) - seen)


_MAX_FILE = 5 * 1024 * 1024
_FILE_TYPES = {".txt", ".md", ".csv", ".tsv", ".json", ".pdf", ".docx", ".xlsx", ".pptx", ".png", ".jpg", ".jpeg"}


def _files(db, scope: tuple, page_id: str, body: PageFields) -> list[dict]:
    from urllib.parse import urlsplit

    saved = []
    total = 0
    for item in body.attachments:
        if body.kind != "page" or re.search(r"[\x00-\x1f\x7f]", item.name):
            raise HTTPException(422, "Invalid attachment.")
        if item.url:
            try:
                url = urlsplit(item.url)
                valid = url.scheme in ("http", "https") and url.hostname and not url.username and not url.password
            except ValueError:
                valid = False
            if not valid or item.id or item.content:
                raise HTTPException(422, "Use a web address without credentials.")
            saved.append({"name": item.name, "url": item.url})
            continue
        if item.id:
            row = db.execute("SELECT name,size FROM page_files WHERE org_id=? AND connection_id=? "
                             "AND page_id=? AND file_id=?", (*scope, page_id, item.id)).fetchone()
            if not row or item.content:
                raise HTTPException(422, "Attachment unavailable on this page.")
            file_id, name, size = item.id, row["name"], row["size"]
        else:
            if Path(item.name).suffix.lower() not in _FILE_TYPES or "/" in item.name or "\\" in item.name:
                raise HTTPException(422, "Unsupported attachment type or name.")
            try:
                size = len(base64.b64decode(item.content, validate=True))
            except (ValueError, binascii.Error) as exc:
                raise HTTPException(422, "Invalid attachment data.") from exc
            if not 0 < size <= _MAX_FILE:
                raise HTTPException(422, "Attach a non-empty file up to 5 MB.")
            file_id, name = uuid4().hex, item.name
            db.execute("INSERT INTO page_files (org_id,connection_id,page_id,file_id,name,size,content) "
                       "VALUES (?,?,?,?,?,?,?)", (*scope, page_id, file_id, name, size, item.content))
        total += size
        if total > 2 * _MAX_FILE:
            raise HTTPException(422, "Attachments exceed 10 MB on this page.")
        saved.append({"name": name, "id": file_id, "size": size})
    return saved


def read_file(connection_id: str, person: str, page_id: str, revision: int, file_id: str) -> tuple[str, bytes]:
    scope = (current_org_id(), connection_id, page_id)
    with _store() as db:
        row = db.execute("SELECT payload FROM page_revisions WHERE org_id=? AND connection_id=? AND page_id=? "
                         "AND revision=? AND (is_published=1 OR (is_current=1 AND author=?))",
                         (*scope, revision, person)).fetchone()
        if row and file_id and any(a.id == file_id for a in PageSnapshot.model_validate_json(row["payload"]).attachments):
            file = db.execute("SELECT name, content FROM page_files WHERE org_id=? AND connection_id=? AND page_id=? "
                              "AND file_id=?", (*scope, file_id)).fetchone()
            if file:
                return file["name"], base64.b64decode(file["content"])
    raise HTTPException(404, "Attachment unavailable.")


def change(connection_id: str, person: str, body: PageFields | None, *, page_id: str = "",
           revision: int = 0) -> Page | None:
    """Create without an id, update with one, delete with an id and no body."""
    scope = (current_org_id(), connection_id)
    with _store(connection_id) as db:
        rows = db.execute(
            "SELECT page_id, revision, author, kind, parent_id, is_current, is_published FROM page_revisions "
            "WHERE org_id=? AND connection_id=? AND (is_current=1 OR is_published=1)", scope).fetchall()
        if page_id:
            current = next((r for r in rows if r["page_id"] == page_id and r["is_current"]), None)
            if current is None or current["author"] != person:
                if any(r["page_id"] == page_id and r["is_published"] for r in rows):
                    raise HTTPException(403, "Only the author can change this item.")
                raise HTTPException(404, "Page or folder unavailable.")
            if revision != current["revision"]:
                raise HTTPException(409, "This item has changed. Reload before saving or deleting.")
            if body and current["kind"] != body.kind:
                raise HTTPException(422, "The kind cannot change.")
            if body is None and any(r["parent_id"] == page_id for r in rows):
                raise HTTPException(409, "The folder is not empty.")
        else:
            page_id = uuid4().hex
        if body:
            _check_parent(rows, page_id, body, person)
        publish = bool(body and body.state == "published")
        if revision:
            db.execute("UPDATE page_revisions SET is_current=0 WHERE org_id=? AND connection_id=? "
                       "AND page_id=? AND is_current=1", (*scope, page_id))
            if publish or body is None:
                db.execute("UPDATE page_revisions SET is_published=0 WHERE org_id=? AND connection_id=? "
                           "AND page_id=? AND is_published=1", (*scope, page_id))
        now = now_iso_z()
        saved = None
        if body:
            fields = body.model_dump(include=set(PageFields.model_fields) - {"attachments"})
            if body.editor_doc:
                from pramanyx.knowledge.page_rich import page_text

                try:
                    fields["body"] = page_text(body.editor_doc)
                except ValueError as exc:
                    raise HTTPException(422, str(exc)) from exc
            fields["attachments"] = _files(db, scope, page_id, body)
            if not revision and not fields["owner"]:
                fields["owner"] = person
            saved = Page(**fields, id=page_id, author=person, revision=revision + 1, updated_at=now)
            if revision and not publish:
                previous = db.execute("SELECT payload FROM page_revisions WHERE org_id=? AND connection_id=? "
                                      "AND page_id=? AND is_published=1", (*scope, page_id)).fetchone()
                if previous:
                    saved.published = PageSnapshot.model_validate_json(previous["payload"])
        db.execute(
            "INSERT INTO page_revisions (org_id,connection_id,page_id,revision,author,updated_at,kind,parent_id,"
            "payload,is_current,is_published) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (*scope, page_id, revision + 1, person, now, body.kind if body else "deleted",
             body.parent_id if body else "", saved.model_dump_json(exclude={"published", "can_edit", "related_details"}) if saved else None,
             int(bool(body)), int(publish)))
        return saved
