"""A picture of an app as its person last saw it, for the Apps list (2026-12-03, the user: "I want a preview of the actual
dashboards here inside each dashboard tile.. not blank component structures..").

A canvas is pictured in the person's own browser once every piece on it has been read; a page a model wrote is pictured
by its test, which opens it as the person keeping it. Either way the picture is of what that person may see, so it is
kept as theirs and shown only to them: a dashboard shared with someone else shows them their own picture once they have
opened it, and its layout until then — never a picture of rows a row policy keeps from them.

The bytes go where a dashboard's uploaded images go — a volume under the connection's catalog (`images.py`), here
``dashboard-previews`` — one picture per person and app, the newest replacing the one before.
"""
from __future__ import annotations

from typing import Any, Optional

from pramanyx.dashboards.images import Refused, sniffed

__all__ = ["Refused", "MAX_BYTES", "VOLUME", "put", "read", "taken"]

#: The one volume, per connection, previews live in.
VOLUME = "dashboard-previews"
#: A preview is small: a card's picture, never the page at full size.
MAX_BYTES = 800_000
TYPES = ("image/png", "image/jpeg", "image/webp")


def _name(owner: str, dashboard_id: str) -> str:
    return f"{owner}|{dashboard_id}"


def _volume(connection_id: str):
    from pramanyx.dashboards.images import volume_for
    from pramanyx.files import ops
    volume_for(connection_id)                       # the connection's catalog, synced on first use
    return ops.create_volume(connection_id, VOLUME)


def _mine(connection_id: str, owner: str) -> list[Any]:
    """This person's previews on this connection, newest first."""
    from pramanyx.files import ops
    head = f"{owner}|"
    rows = [o for o in ops.list_objects(_volume(connection_id).id) if (o.name or "").startswith(head)]
    return sorted(rows, key=lambda o: o.created_at or "", reverse=True)


def put(connection_id: str, owner: str, dashboard_id: str, data: bytes) -> dict:
    """Keep a picture of this app as this person saw it, replacing the one before; or refuse it with the reason."""
    from pramanyx.files import ops
    if not (owner or "").strip():
        raise Refused("A preview is kept as a person's own; none was named.")
    if len(data) > MAX_BYTES:
        raise Refused(f"The preview is {len(data) // 1024} KB; a preview is at most {MAX_BYTES // 1024} KB.")
    content_type, why = sniffed(data)
    if content_type not in TYPES:
        raise Refused(why or "A preview is a PNG, JPEG or WebP picture.")
    name = _name(owner, dashboard_id)
    for old in _mine(connection_id, owner):
        if old.name == name:
            ops.delete_object(old.id)
    obj = ops.put_object(_volume(connection_id).id, name, data, mime_type=content_type, created_by=owner)
    return {"dashboard_id": dashboard_id, "taken_at": obj.created_at, "bytes": len(data)}


def read(connection_id: str, owner: str, dashboard_id: str) -> Optional[tuple[bytes, str]]:
    """This person's picture of this app, or None when they have none."""
    from pramanyx.files import ops
    name = _name(owner, dashboard_id)
    for obj in _mine(connection_id, owner):
        if obj.name == name:
            data = ops.read_object(obj.id)
            return data, obj.mime_type if obj.mime_type in TYPES else sniffed(data)[0]
    return None


def taken(connection_id: str, owner: str) -> dict[str, str]:
    """When each of this person's pictures was taken, by app — what the Apps list asks a picture by."""
    out: dict[str, str] = {}
    for obj in _mine(connection_id, owner):
        cid = (obj.name or "").partition("|")[2]
        out.setdefault(cid, obj.created_at or "")
    return out
