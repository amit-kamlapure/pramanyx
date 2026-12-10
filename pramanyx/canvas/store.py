"""SQLite-backed Canvas store.

Schema: one `canvases` table, JSON-serialised scopes column.
Migration: `migrate_connections_to_legacy_canvases()` runs idempotently on startup
and creates a 1:1 legacy Canvas for every registered connection so the existing
connection_id-based API continues to work unchanged.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from pathlib import Path
from typing import List, Optional

from pramanyx.canvas.models import Canvas, CanvasArtifact, CanvasScope, CanvasShare
from pramanyx.db.migrations import add_column_if_missing
from pramanyx.db.sqlite_util import resolve_db_path
from pramanyx.db.backend import connect_store
from pramanyx.db.store_pool import ensure_once

_DB_PATH = resolve_db_path("PRAMANYX_CANVAS_DB", Path(__file__).parent.parent.parent / "data" / "canvases.db")


from pramanyx.util.time import now_iso as _now


def _conn() -> sqlite3.Connection:
    c = connect_store(_DB_PATH)
    c.row_factory = sqlite3.Row
    return c


def _ensure_schema(c: sqlite3.Connection) -> None:
    c.execute("""
        CREATE TABLE IF NOT EXISTS canvases (
            id          TEXT PRIMARY KEY,
            name        TEXT NOT NULL,
            description TEXT DEFAULT '',
            scopes_json TEXT NOT NULL DEFAULT '[]',
            is_legacy   INTEGER DEFAULT 0,
            created_at  TEXT NOT NULL,
            updated_at  TEXT NOT NULL
        )
    """)
    # Additive, and idempotent on a store that already has it. This DB carries no
    # `user_version`, so it uses the column probe rather than a numbered migration —
    # `add_column_if_missing` is the same helper the numbered path calls, minus the
    # numbering there is nothing here to number against.
    add_column_if_missing(c, "canvases", "doc_ids_json", "TEXT NOT NULL DEFAULT '[]'")
    # Who made it, and who it is shared with (2026-11-20): a canvas made before is the workspace's, as it always was.
    add_column_if_missing(c, "canvases", "created_by", "TEXT NOT NULL DEFAULT ''")
    add_column_if_missing(c, "canvases", "sharing", "TEXT NOT NULL DEFAULT 'workspace'")
    add_column_if_missing(c, "canvases", "shared_with_json", "TEXT NOT NULL DEFAULT '[]'")
    c.commit()


def _row_to_canvas(row: sqlite3.Row) -> Canvas:
    scopes_raw = json.loads(row["scopes_json"] or "[]")
    scopes = [CanvasScope(**s) for s in scopes_raw]
    # `.keys()` rather than a bare subscript: a row read through a connection that
    # predates the column would raise, and a canvas must still load.
    doc_ids = (json.loads(row["doc_ids_json"] or "[]")
               if "doc_ids_json" in row.keys() else [])
    keys = row.keys()
    shares = [CanvasShare(**x) for x in json.loads(row["shared_with_json"] or "[]")] if "shared_with_json" in keys else []
    return Canvas(
        id=row["id"],
        name=row["name"],
        description=row["description"] or "",
        scopes=scopes,
        doc_ids=doc_ids,
        is_legacy=bool(row["is_legacy"]),
        created_by=(row["created_by"] or "") if "created_by" in keys else "",
        sharing=("chosen" if "sharing" in keys and row["sharing"] == "chosen" else "workspace"),
        shared_with=shares,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


# ── CRUD ─────────────────────────────────────────────────────────────────────

def create_canvas(
    name: str,
    scopes: List[CanvasScope],
    description: str = "",
    is_legacy: bool = False,
    canvas_id: Optional[str] = None,
    doc_ids: Optional[List[str]] = None,
    created_by: str = "",
) -> Canvas:
    """Create and persist a new Canvas. Returns the created Canvas."""
    if len(scopes) > 1:
        raise ValueError(
            "Multi-scope Canvases are not supported until federation ships (Sprint 28). "
            "Provide exactly one CanvasScope."
        )
    cid = canvas_id or uuid.uuid4().hex[:8]
    now = _now()
    scopes_json = json.dumps([s.model_dump() for s in scopes])
    docs = list(doc_ids or [])
    c = _conn()
    ensure_once(c, _ensure_schema)
    c.execute(
        "INSERT INTO canvases (id, name, description, scopes_json, doc_ids_json, "
        "is_legacy, created_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (cid, name, description, scopes_json, json.dumps(docs), int(is_legacy), created_by or "", now, now),
    )
    c.commit()
    return Canvas(
        id=cid, name=name, description=description, scopes=scopes, doc_ids=docs,
        is_legacy=is_legacy, created_by=created_by or "", created_at=now, updated_at=now,
    )


def get_canvas(canvas_id: str) -> Optional[Canvas]:
    c = _conn()
    ensure_once(c, _ensure_schema)
    row = c.execute("SELECT * FROM canvases WHERE id = ?", (canvas_id,)).fetchone()
    return _row_to_canvas(row) if row else None


def list_canvases(include_legacy: bool = True) -> List[Canvas]:
    c = _conn()
    ensure_once(c, _ensure_schema)
    if include_legacy:
        rows = c.execute("SELECT * FROM canvases ORDER BY updated_at DESC").fetchall()
    else:
        rows = c.execute(
            "SELECT * FROM canvases WHERE is_legacy = 0 ORDER BY updated_at DESC"
        ).fetchall()
    return [_row_to_canvas(r) for r in rows]


def update_canvas(
    canvas_id: str,
    name: Optional[str] = None,
    description: Optional[str] = None,
    scopes: Optional[List[CanvasScope]] = None,
    doc_ids: Optional[List[str]] = None,
) -> Optional[Canvas]:
    existing = get_canvas(canvas_id)
    if not existing:
        return None
    if scopes is not None and len(scopes) > 1:
        raise ValueError("Multi-scope Canvases not supported until Sprint 28.")
    _keep_first_state(existing)
    now = _now()
    new_name = name if name is not None else existing.name
    new_desc = description if description is not None else existing.description
    new_scopes = scopes if scopes is not None else existing.scopes
    # None means "leave alone"; [] means "unbind everything". A single parameter
    # cannot express both without that distinction, and unbinding is the operation a
    # person reaches for when a document turns out to be the wrong context.
    new_docs = list(doc_ids) if doc_ids is not None else list(existing.doc_ids)
    scopes_json = json.dumps([s.model_dump() for s in new_scopes])
    c = _conn()
    ensure_once(c, _ensure_schema)
    c.execute(
        "UPDATE canvases SET name=?, description=?, scopes_json=?, doc_ids_json=?, "
        "updated_at=? WHERE id=?",
        (new_name, new_desc, scopes_json, json.dumps(new_docs), now, canvas_id),
    )
    c.commit()
    updated = get_canvas(canvas_id)
    _record_revision(updated)
    return updated


def set_sharing(canvas_id: str, sharing: str, shared_with: List[CanvasShare], *,
                created_by: Optional[str] = None) -> Optional[Canvas]:
    """Who a canvas is shared with, kept (`canvas.sharing.set_sharing` checks who may and what was chosen). A canvas
    with no maker takes ``created_by`` — the curator who first chose for it — so they are not shut out of it."""
    existing = get_canvas(canvas_id)
    if not existing:
        return None
    c = _conn()
    ensure_once(c, _ensure_schema)
    c.execute(
        "UPDATE canvases SET sharing=?, shared_with_json=?, created_by=?, updated_at=? WHERE id=?",
        ("chosen" if sharing == "chosen" else "workspace", json.dumps([x.model_dump() for x in shared_with]),
         existing.created_by or (created_by or ""), _now(), canvas_id),
    )
    c.commit()
    return get_canvas(canvas_id)


def clone_canvas(canvas_id: str, *, by: str, name: Optional[str] = None) -> Optional[Canvas]:
    """A copy of a canvas as a new one, made by ``by``: its tables, description and pinned documents (its instructions
    are the semantic layer's, copied by the door — the platform does not import the agent). Its conversations, runs and
    saved artifacts stay with the original, and the copy is the workspace's until its maker shares it otherwise."""
    src = get_canvas(canvas_id)
    if not src:
        return None
    return create_canvas(name=(name or "").strip() or f"{src.name} (copy)", scopes=[s.model_copy() for s in src.scopes],
                         description=src.description, doc_ids=list(src.doc_ids), created_by=by)


def _record_revision(cv: Optional[Canvas]) -> None:
    """Wave V3b: keep a version history for an otherwise destructive update.

    ``UPDATE ... WHERE id=?`` overwrites the only copy — before this a renamed or re-scoped
    canvas had no history and no way back, and a scope change silently redefines what every
    investigation on that canvas can see. The row remains the live record; this adds a version
    alongside it, the same wiring `savedquery` proved, and `revert_canvas` writes one back to the row.
    No-op when ``lifecycle.publish`` is off.
    """
    if cv is None:
        return
    from pramanyx.kernel.errors import tolerate
    from pramanyx.kernel.lifecycle import save_draft

    try:
        save_draft("canvas", f"canvas:{cv.id}", _revision_body(cv),
                   conn_id=(cv.scopes[0].connection_id if cv.scopes else None))
    except Exception as exc:
        tolerate(exc, "recording a canvas revision is best-effort; the canvas itself is "
                      "already saved, only its history entry is lost",
                 counter="canvas.revision")


def _revision_body(cv: Canvas) -> dict:
    return {"name": cv.name, "description": cv.description,
            "scopes": [s.model_dump() for s in cv.scopes],
            # Part of what a canvas IS. Omitted, a restore would quietly
            # unbind every document the workspace was grounded in.
            "doc_ids": list(cv.doc_ids)}


def _keep_first_state(cv: Canvas) -> None:
    """Before a canvas's first change, keep what it was made as — the version a person reverts to when the change
    was the mistake. Without it the first version was the first EDIT, and the canvas as created could not be had back
    (audit 2026-12-08, R7a: a Clear that widened a 2-table canvas had no earlier version holding the 2 tables)."""
    from pramanyx.kernel.errors import tolerate
    from pramanyx.kernel.lifecycle import history, save_draft
    key = f"canvas:{cv.id}"
    try:
        if not history("canvas", key, limit=1):
            save_draft("canvas", key, _revision_body(cv),
                       conn_id=(cv.scopes[0].connection_id if cv.scopes else None))
    except Exception as exc:
        tolerate(exc, "keeping a canvas's first state is best-effort; the change itself still saves",
                 counter="canvas.revision")


class RevertRefused(ValueError):
    """A revert that cannot be applied, with the reason a person reads."""


def revert_canvas(canvas_id: str, to_version: int) -> Optional[Canvas]:
    """Make an earlier version the canvas again: its name, description, tables and pinned documents are written to the
    live row, and that is kept as a NEW version — history is never rewound. A canvas has no draft: every change takes
    effect when it is made, so a revert does too. Before this the Versions panel's "Revert to" wrote a revision only,
    and the canvas a person asked in was unchanged (audit 2026-12-08, R7a). None when the canvas is gone."""
    from pramanyx.kernel.lifecycle import revision
    existing = get_canvas(canvas_id)
    if existing is None:
        return None
    rev = revision("canvas", f"canvas:{canvas_id}", version=to_version)
    if rev is None:
        raise RevertRefused(f"This canvas has no version {to_version}.")
    body = rev.body
    scopes = [CanvasScope(**s) for s in (body.get("scopes") or [])] or None
    if scopes and existing.scopes and scopes[0].connection_id != existing.scopes[0].connection_id:
        raise RevertRefused(f"Version {to_version} reads another connection; a canvas keeps the connection it was "
                            "made on.")
    return update_canvas(canvas_id, name=body.get("name"), description=body.get("description"),
                         scopes=scopes, doc_ids=body.get("doc_ids"))


def delete_canvas(canvas_id: str) -> bool:
    c = _conn()
    ensure_once(c, _ensure_schema)
    affected = c.execute("DELETE FROM canvases WHERE id = ?", (canvas_id,)).rowcount
    c.commit()
    return affected > 0


# ── Resolution ────────────────────────────────────────────────────────────────

def resolve_connection_id(canvas_id: str) -> Optional[str]:
    """Return the underlying connection_id for a Canvas (first scope)."""
    canvas = get_canvas(canvas_id)
    return canvas.primary_connection_id if canvas else None


# ── Legacy migration ──────────────────────────────────────────────────────────

def delete_legacy_canvases() -> int:
    """Delete all auto-generated (legacy) Canvases. Returns the count removed.

    Auto-generated per-connection Canvases are no longer created. This purges any
    that remain from older installs so only user-created Canvases are shown.
    """
    c = _conn()
    ensure_once(c, _ensure_schema)
    cur = c.execute("DELETE FROM canvases WHERE is_legacy = 1")
    try:
        c.commit()
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "purging legacy canvases is best-effort cleanup; a failed commit leaves them to be retried",
                 counter="canvas.store.delete_legacy_commit")
    return cur.rowcount if (cur.rowcount and cur.rowcount > 0) else 0


def migrate_connections_to_legacy_canvases() -> int:
    """Deprecated no-op. Auto-generated per-connection Canvases are no longer
    created — connections and schemas never spawn a Canvas automatically.
    Retained only so existing imports/call sites keep working.
    """
    return 0



# ── Artifact store ───────────────────────────────────────────────────────────

_ARTIFACT_DB_PATH = resolve_db_path("PRAMANYX_ARTIFACTS_DB", Path(__file__).parent.parent.parent / "data" / "artifacts.db")

def _artifact_conn() -> sqlite3.Connection:
    c = connect_store(_ARTIFACT_DB_PATH)
    c.row_factory = sqlite3.Row
    return c

def _ensure_artifact_schema(c: sqlite3.Connection) -> None:
    c.execute("""
        CREATE TABLE IF NOT EXISTS artifacts (
            id          TEXT PRIMARY KEY,
            canvas_id   TEXT NOT NULL,
            kind        TEXT NOT NULL,
            title       TEXT NOT NULL,
            description TEXT DEFAULT '',
            sql         TEXT DEFAULT '',
            question    TEXT DEFAULT '',
            created_at  TEXT NOT NULL
        )
    """)
    c.execute("CREATE INDEX IF NOT EXISTS idx_artifacts_canvas ON artifacts(canvas_id)")
    c.commit()

def create_artifact(
    canvas_id: str,
    kind: str,
    title: str,
    description: str = "",
    sql: str = "",
    question: str = "",
    artifact_id: Optional[str] = None,
) -> CanvasArtifact:
    aid = artifact_id or uuid.uuid4().hex[:8]
    now = _now()
    c = _artifact_conn()
    _ensure_artifact_schema(c)
    c.execute(
        "INSERT INTO artifacts (id, canvas_id, kind, title, description, sql, question, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (aid, canvas_id, kind, title, description, sql, question, now),
    )
    c.commit()
    return CanvasArtifact(
        id=aid, canvas_id=canvas_id, kind=kind, title=title,
        description=description, sql=sql, question=question, created_at=now,
    )

def list_artifacts(canvas_id: str) -> List[CanvasArtifact]:
    c = _artifact_conn()
    _ensure_artifact_schema(c)
    rows = c.execute("SELECT * FROM artifacts WHERE canvas_id = ? ORDER BY created_at DESC", (canvas_id,)).fetchall()
    return [
        CanvasArtifact(
            id=r["id"], canvas_id=r["canvas_id"], kind=r["kind"], title=r["title"],
            description=r["description"] or "", sql=r["sql"] or "", question=r["question"] or "", created_at=r["created_at"],
        )
        for r in rows
    ]

def delete_artifact(artifact_id: str) -> bool:
    c = _artifact_conn()
    _ensure_artifact_schema(c)
    affected = c.execute("DELETE FROM artifacts WHERE id = ?", (artifact_id,)).rowcount
    c.commit()
    return bool(affected and affected > 0)


def _delete_canvas_artifacts(canvas_id: str) -> None:
    c = _artifact_conn()
    _ensure_artifact_schema(c)
    c.execute("DELETE FROM artifacts WHERE canvas_id = ?", (canvas_id,))
    c.commit()


def delete_canvas_artifacts(canvas_id: str) -> None:
    """A canvas's saved artifacts — the public half, for the canvas purge (`db.purge`)."""
    _delete_canvas_artifacts(canvas_id)


def purge_connection(connection_id: str) -> int:
    """Delete every canvas scoped to a connection (+ its saved artifacts). Used by
    the catalog-delete cascade. Returns the number of canvases removed."""
    removed = 0
    for cv in list_canvases():
        if any(s.connection_id == connection_id for s in cv.scopes):
            _delete_canvas_artifacts(cv.id)
            if delete_canvas(cv.id):
                removed += 1
    return removed


def purge_schema(connection_id: str, schema: str) -> list[str]:
    """Delete canvases scoped to (connection, schema) (+ artifacts) when a schema is
    removed. Returns the deleted canvas ids so the caller can purge their investigations."""
    ids: list[str] = []
    for cv in list_canvases():
        if any(s.connection_id == connection_id and (s.schema_name or "") == schema
               for s in cv.scopes):
            _delete_canvas_artifacts(cv.id)
            if delete_canvas(cv.id):
                ids.append(cv.id)
    return ids

# ── Module-level singleton (lazy init) ───────────────────────────────────────

class _CanvasStore:
    """Thin façade used by api.py — delegates to module-level functions."""

    def create(self, **kwargs) -> Canvas:
        return create_canvas(**kwargs)

    def get(self, canvas_id: str) -> Optional[Canvas]:
        return get_canvas(canvas_id)

    def list(self, include_legacy: bool = True) -> List[Canvas]:
        return list_canvases(include_legacy=include_legacy)

    def update(self, canvas_id: str, **kwargs) -> Optional[Canvas]:
        return update_canvas(canvas_id, **kwargs)

    def delete(self, canvas_id: str) -> bool:
        return delete_canvas(canvas_id)


canvas_store = _CanvasStore()
