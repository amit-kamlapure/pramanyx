"""Refresh one explicitly granted API collection before a Fabric measurement."""

from __future__ import annotations

from contextlib import closing, contextmanager
from copy import copy
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from pramanyx.automations.metric_lock import reserve
from pramanyx.connectors.api.base_sync import MirrorSchemaError
from pramanyx.db.connection import open_connection_for
from pramanyx.db.registry import get_meta
from pramanyx.pipeline import fabric
from pramanyx.pipeline.incremental import TemporaryRead, source_digest
from pramanyx.rbac.permissions import Permission
from pramanyx.rbac.policy import required_permission
from pramanyx.rbac.resolver import has_permission
from pramanyx.security.authz import check_owner

PROVIDERS = {"hubspot": "HubSpot", "stripe": "Stripe", "frappe": "Frappe"}


def binding(scope, conn, provider, table):
    # The DSN alone may be constant. A replaced account or narrower selection
    # must invalidate the grant and all replay, even with an unchanged connection ID.
    meta = get_meta(conn)
    schema, _, obj = table.partition(".")
    selected = {s.strip() for s in meta.get("objects", "").split(",") if s.strip()}
    if schema != "main" or not obj or (selected and obj not in selected):
        raise HTTPException(403, "This collection is outside the connection's scope.")
    return source_digest([scope, provider, sorted(meta.items())])


def authorize(principal, conn):
    check_owner("connection", conn, principal)
    sync = required_permission("POST", "/connections/{conn_id}/sync")
    if not all(has_permission(principal, p) for p in (Permission.CONNECTION_CREATE, sync) if p):
        raise HTTPException(403, "Connection management permission is required for shared mirror sync.")


def collection(db, conn, provider, table):
    schema, _, obj = table.partition(".")
    if (schema != "main" or db.provider != PROVIDERS[provider] or obj not in db._objects()
            or db._meta != get_meta(conn)):
        raise HTTPException(403, "Provider selection changed. Review the connection.")
    return obj


def checkpoint(db, obj):
    state = db.sync_status()["last_sync_per_object"].get(obj, {})
    if state.get("failed_at") or state.get("pending_since") or not state.get("last_sync"):
        return None
    try:
        stamp = datetime.fromisoformat(state["last_sync"])
    except (TypeError, ValueError):
        return None
    if not stamp.tzinfo or stamp > datetime.now(timezone.utc):
        return None
    return stamp


def _sync(db, obj, guard, required=()):
    # Keep the pooled handle untouched. The connector buffers all pages before
    # replacing the table. Check the grant on both sides of every provider call.
    guarded = copy(db)

    def fetch(*args, **kwargs):
        guard()
        page = db._fetch_page(*args, **kwargs)
        guard()
        return page

    def before_commit(columns):
        # Check inside the transaction, even on a zero-row replacement. Losing
        # the grant or either mapped column rolls back both rows and checkpoint.
        guard()
        if not set(required).issubset(columns):
            raise MirrorSchemaError("The mapped columns are missing. Review the source mapping.")

    guarded._fetch_page = fetch
    started = datetime.now(timezone.utc)
    try:
        # A complete collection reconciles deletions and edits to old invoices.
        count = guarded.sync_object(obj, since=None, before_commit=before_commit)
    except Exception as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status in (408, 429) or (status and 500 <= status < 600):
            raise TemporaryRead() from None
        if status in (401, 403):
            raise PermissionError from None
        raise
    stamp = checkpoint(db, obj)
    if type(count) is not int or count < 0 or not stamp or stamp < started:
        raise TemporaryRead()
    return stamp


@contextmanager
def refreshed(source, guard):
    conn = source["conn_id"]
    # A connection has one shared mirror across all its collections.
    with reserve("fabric-mirror:" + conn) as acquired:
        if not acquired:
            raise TemporaryRead()
        guard()
        with closing(open_connection_for(conn)) as db:
            obj = collection(db, conn, source["provider"], source["table"])
            # Coalesce simultaneous watchers only against the exact successful
            # full-sync checkpoint, never an old mirror or a partial manual run.
            key = source_digest([source["scope"], obj])
            stamp = checkpoint(db, obj)
            with fabric.journal() as store:
                prior = store.execute("SELECT stamp FROM fabric_mirror_checks WHERE scope=?", (key,)).fetchone()
            if not (stamp and prior and prior[0] == stamp.isoformat()
                    and stamp + timedelta(seconds=60) > datetime.now(timezone.utc)):
                stamp = _sync(db, obj, guard, (source["key"], source["measure"]))
                guard()
                with fabric.journal() as store:
                    store.execute("""INSERT INTO fabric_mirror_checks(scope,stamp) VALUES(?,?)
                                     ON CONFLICT(scope) DO UPDATE SET stamp=excluded.stamp""",
                                  (key, stamp.isoformat()))
            guard()
            yield stamp
            if checkpoint(db, obj) != stamp:
                raise TemporaryRead()
