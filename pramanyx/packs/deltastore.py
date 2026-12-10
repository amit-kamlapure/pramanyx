"""Proposed pack deltas — changes proposed to a pack, for a person to accept or dismiss (the 'expert changelog').

Rather than auto-mutate the pack folder, a learning is PROPOSED to this org-scoped store and a human accepts or
dismisses it. Mirrors pramanyx/feedback/verdicts.py.

NOTHING WRITES HERE TODAY (2026-12-09). The distiller that was to fill it (`packs/flywheel.py`) and the trust gate in
front of it (`feedback/gate.py`) read a run's ``VerificationManifest`` — and no run has ever produced one, so neither
had a production caller; both were deleted with their tests rather than left reading as a working loop. The store, its
routes and its page stay for whatever proposes pack changes next; until then the list is empty because nothing
proposes, not because nothing was learned.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from pramanyx.org.context import current_org_id
from pramanyx.util.time import now_iso as _now
from pramanyx.db.sqlite_util import resolve_db_path
from pramanyx.db.backend import connect_store
from pramanyx.db.store_pool import ensure_once

_DB_PATH = resolve_db_path("PRAMANYX_PACK_DELTAS_DB", Path(__file__).parent.parent.parent / "data" / "pack_deltas.db")


@dataclass
class PackDelta:
    """One proposed change to a pack, as `record_deltas` takes it."""
    kind: str                 # "caveat" | "diagnostic" | "binding_fix"
    target: str               # e.g. "table.column" for a caveat, "" for a diagnostic
    content: str
    source_run: str = ""
    confidence: float = 0.5


def _conn() -> sqlite3.Connection:
    c = connect_store(_DB_PATH)
    c.row_factory = sqlite3.Row
    ensure_once(c, _ensure_schema)
    return c


def _ensure_schema(c: sqlite3.Connection) -> None:
    c.execute("""
        CREATE TABLE IF NOT EXISTS pack_deltas (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            org_id        TEXT NOT NULL,
            pack_id       TEXT NOT NULL,
            connection_id TEXT NOT NULL DEFAULT '',
            kind          TEXT NOT NULL,
            target        TEXT NOT NULL DEFAULT '',
            content       TEXT NOT NULL,
            source_run    TEXT NOT NULL DEFAULT '',
            confidence    REAL NOT NULL DEFAULT 0.5,
            status        TEXT NOT NULL DEFAULT 'proposed',
            created_at    TEXT NOT NULL
        )
    """)
    c.execute("CREATE INDEX IF NOT EXISTS ix_deltas_org_pack ON pack_deltas (org_id, pack_id, status)")
    c.commit()


def record_deltas(pack_id: str, connection_id: str, deltas: list, source_run: str = "") -> int:
    """Persist proposed deltas (dedup by (pack,kind,target,content) within the org so the same
    learning from repeated runs isn't stored twice). Returns the count newly written."""
    if not deltas:
        return 0
    org = current_org_id()
    now = _now()
    written = 0
    c = _conn()
    try:
        for d in deltas:
            kind = getattr(d, "kind", "")
            target = getattr(d, "target", "")
            content = getattr(d, "content", "")
            if not content:
                continue
            dup = c.execute(
                "SELECT 1 FROM pack_deltas WHERE org_id=? AND pack_id=? AND kind=? AND target=? "
                "AND content=? AND status!='dismissed'",
                (org, pack_id, kind, target, content),
            ).fetchone()
            if dup:
                continue
            c.execute(
                "INSERT INTO pack_deltas (org_id, pack_id, connection_id, kind, target, content, "
                "source_run, confidence, status, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (org, pack_id, connection_id or "", kind, target, content,
                 source_run or getattr(d, "source_run", ""), float(getattr(d, "confidence", 0.5)),
                 "proposed", now),
            )
            written += 1
        c.commit()
    finally:
        c.close()
    return written


def purge_connection(connection_id: str) -> int:
    """Delete every proposed/accepted delta tied to a connection in the current org
    (catalog delete cascade). Returns the number removed."""
    if not connection_id:
        return 0
    org = current_org_id()
    c = _conn()
    try:
        n = c.execute(
            "DELETE FROM pack_deltas WHERE org_id=? AND connection_id=?",
            (org, connection_id),
        ).rowcount
        c.commit()
        return n
    finally:
        c.close()


def list_deltas(pack_id: Optional[str] = None, status: str = "proposed") -> list[dict]:
    """Proposed (or other-status) deltas for the current org, newest first."""
    org = current_org_id()
    c = _conn()
    try:
        if pack_id:
            rows = c.execute("SELECT * FROM pack_deltas WHERE org_id=? AND pack_id=? AND status=? "
                             "ORDER BY id DESC", (org, pack_id, status)).fetchall()
        else:
            rows = c.execute("SELECT * FROM pack_deltas WHERE org_id=? AND status=? ORDER BY id DESC",
                             (org, status)).fetchall()
    finally:
        c.close()
    return [dict(r) for r in rows]


def set_delta_status(delta_id: int, status: str) -> bool:
    """Accept or dismiss a proposed delta. Returns True if a row changed."""
    if status not in ("proposed", "accepted", "dismissed"):
        raise ValueError(f"bad status {status!r}")
    org = current_org_id()
    c = _conn()
    try:
        cur = c.execute("UPDATE pack_deltas SET status=? WHERE id=? AND org_id=?",
                        (status, delta_id, org))
        c.commit()
        return cur.rowcount > 0
    finally:
        c.close()
