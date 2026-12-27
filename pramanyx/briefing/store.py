"""Brief subscription persistence — the Ledger, with data/brief_subscriptions.json
as the legacy file it imports once and falls back to.

Mirrors the Action Hub trigger store: a flat list, upsert-by-id, idempotent. The
truth moved off the bare file because a serverless bundle ships ``data/`` empty
and read-only: every deployed instance read an empty list (so the cron tick
evaluated zero briefs, forever) and creating a subscription failed on the write.
:class:`~pramanyx.util.json_store.LedgerListStore` rides the Ledger — Postgres
behind ``PRAMANYX_DB_URL`` on serverless — so a subscription survives the instance
that created it; local deployments keep working file-first via its fallback.
"""
from __future__ import annotations

import uuid
from pathlib import Path
from typing import Optional

from pramanyx.briefing.models import BriefSubscription
from pramanyx.db.sqlite_util import resolve_db_path
from pramanyx.util.json_store import LedgerListStore

# Honour an PRAMANYX_BRIEFS_FILE override (the conftest points it at a temp dir) so the
# suite can never mutate the live data/ store — the OPS-02/DATA-01 hermeticity rule.
_PATH = resolve_db_path("PRAMANYX_BRIEFS_FILE", Path("data/brief_subscriptions.json"))


def _store() -> LedgerListStore:
    """Resolved from ``_PATH`` at CALL time, not import time. The path doubles as
    the store's identity in the Ledger, and tests isolate by monkeypatching
    ``_PATH`` — a store captured at import would keep every test (and every
    operator override) on the original identity."""
    return LedgerListStore(_PATH)


from pramanyx.util.time import now_iso_z as _now


def _load() -> list[dict]:
    return _store().all()


def _save(rows: list[dict]) -> None:
    _store().save_all(rows)


def list_subscriptions(conn_id: Optional[str] = None) -> list[BriefSubscription]:
    rows = _load()
    subs = [BriefSubscription(**r) for r in rows]
    if conn_id:
        subs = [s for s in subs if s.conn_id == conn_id]
    return subs


def get_subscription(sub_id: str) -> Optional[BriefSubscription]:
    for r in _load():
        if r.get("id") == sub_id:
            return BriefSubscription(**r)
    return None


def review_row(sub_id: str) -> Optional[dict]:
    """Read the authoritative schedule. Never authorize against a fallback file."""
    from fastapi import HTTPException
    db = _store()
    try:
        ledger = db._ledger()
        return ledger.kv_get(db._store_id, sub_id)
    except Exception as exc:
        raise HTTPException(409, "Cannot verify the current schedule.") from exc


def replace_reviewed(previous: dict, sub: BriefSubscription) -> BriefSubscription:
    """A concurrent edit, appointment or deletion invalidates the read."""
    from fastapi import HTTPException
    db = _store()
    sub.updated_at = _now()
    try:
        ledger = db._ledger()
        saved = ledger.kv_replace_if(db._store_id, sub.id, previous, sub.storage_row())
    except Exception as exc:
        raise HTTPException(409, "Cannot save the reviewed schedule.") from exc
    if not saved:
        raise HTTPException(409, "The schedule changed. Refresh and review it again.")
    return sub


def save_subscription(sub: BriefSubscription, *, created_by: Optional[str] = None) -> BriefSubscription:
    """Insert (assigns id) or update by id. Bumps updated_at."""
    from pramanyx.briefing.approval import on_save
    previous = None
    if sub.id:
        previous = review_row(sub.id) if sub.content == "briefing" else _store().get(sub.id)
    if not sub.id:
        if sub.content != "dashboard":
            # Approved Inbox drafts also enter here, without a route argument. Use only
            # the bound identity, never the worker's OS login or the intended reader.
            from pramanyx.org.context import current_actor, current_user_id
            from pramanyx.security.authz import require_identity_enabled
            from pramanyx.workspace.context import current_workspace_id
            # Only a new schedule can take its scope from the creating request.
            if require_identity_enabled() and not sub.workspace_id:
                sub.workspace_id = current_workspace_id() or ""
            if created_by is None:
                created_by = current_user_id() if require_identity_enabled() else current_actor()
            actor = created_by.strip()
            sub.scheduled_by = "" if actor in ("anonymous", "default", "person", "local operator") else actor
        sub.id = str(uuid.uuid4())[:8]
    sub.updated_at = _now()
    if previous:
        sub.scheduled_by = previous.get("scheduled_by") or ""
    on_save(sub, previous)
    if previous and (sub.content == "briefing" or previous.get("content") == "briefing"):
        return replace_reviewed(previous, sub)
    if sub.content == "briefing":
        from fastapi import HTTPException
        db = _store()
        ledger = db._ledger()
        if not ledger.kv_put_if_absent(db._store_id, sub.id, sub.storage_row()):
            raise HTTPException(409, "The schedule already exists. Refresh and review it again.")
        return sub
    _store().upsert(sub.storage_row())
    return sub


def delete_subscription(sub_id: str) -> bool:
    rows = _load()
    row = next((r for r in rows if r.get("id") == sub_id), None)
    if row is None:
        return False
    # Earlier workers kept the last check only on the schedule. Never infer missing
    # identities from its current settings or recreate a purged departure.
    if row.get("content") == "dashboard" and row.get("last_delivery"):
        from pramanyx.govern.departure_store import retain_dashboard_authorization
        retain_dashboard_authorization(subscription_id=sub_id, conn_id=row.get("conn_id", ""),
                                       dashboard_id=row.get("dashboard", ""), access=row["last_delivery"])
    return _store().delete(sub_id)


def delete_for_connection(conn_id: str) -> int:
    """Remove every brief subscription bound to a connection (catalog delete
    cascade). Returns the number removed."""
    rows = _load()
    kept = []
    changed = False
    for row in rows:
        if row.get("conn_id") == conn_id:
            changed = True
            if not row.get("workspace_wide"):
                continue
            # A workspace subscription uses a connection for the engine's org lookup only.
            # Re-home that reference within the same workspace on catalog deletion.
            from pramanyx.metastore import accessible_catalog_ids
            candidates = (accessible_catalog_ids(row["workspace_id"]) or set()) - {conn_id}
            if not candidates:
                continue
            row = {**row, "conn_id": sorted(candidates)[0]}
            if row.get("content") == "briefing":
                from pramanyx.briefing.approval import on_save
                moved = BriefSubscription(**row)
                on_save(moved, {**row, "conn_id": conn_id})
                row = moved.storage_row()
        kept.append(row)
    removed = len(rows) - len(kept)
    if changed:
        _save(kept)
    return removed
