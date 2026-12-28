"""Current catalog authority. Only credential references belong in this response."""
from __future__ import annotations

from fastapi import HTTPException

from pramanyx.metastore.models import Catalog, catalog_securable, user_principal
from pramanyx.metastore.store import list_catalogs
from pramanyx.metastore.sync import explicit_catalog_ids, visible_ids
from pramanyx.org.context import current_org_id
from pramanyx.workspace.context import current_workspace_id


def namespace(*, scoped: bool = True) -> dict[str, tuple[Catalog, dict]]:
    """The registry owns display labels and liveness. The metastore owns stable keys.

    A new connection is visible immediately, even before the next schema sync.
    A deleted connection cannot linger in the external namespace.
    """
    from pramanyx.db.registry import list_connections

    allowed = visible_ids() if scoped else None
    try:
        org = current_org_id()
        existing = {c.id: c for c in list_catalogs(org_id=org)}
        rows = list_connections(org_id=org)
    except Exception as exc:
        raise HTTPException(503, "Catalog registry unavailable.") from exc
    result = {}
    for row in rows:
        cid = row["id"]
        if allowed is not None and cid not in allowed:
            continue
        cat = existing.get(cid) or Catalog(id=cid, org_id=org, conn_id=cid)
        result[cid] = cat.model_copy(update={"name": row.get("name") or cid}), row
    return result


def lookup(catalog_id: str, *, scoped: bool = True) -> tuple[Catalog, dict]:
    item = namespace(scoped=scoped).get(catalog_id)
    if item is None:
        raise HTTPException(404, "Catalog unavailable in this workspace.")
    return item


def explain(catalog_id: str, principal) -> dict:
    """Explain the current caller only. Workspace visibility and object roles are separate."""
    from pramanyx.rbac.access import holdings
    from pramanyx.rbac.permissions import Permission
    from pramanyx.rbac.resolver import default_role, has_permission
    from pramanyx.rbac.store import roles_for_user
    from pramanyx.workspace.store import list_workspaces

    org = current_org_id()
    if principal and principal.org_id != org:
        raise HTTPException(403, "Organization unavailable.")
    workspace = current_workspace_id()
    from pramanyx.security.service_principals import is_service
    admin = not is_service(principal) and has_permission(principal, Permission.ADMIN_MANAGE_ORG)
    cat, row = lookup(catalog_id, scoped=not admin)
    paths = []
    for ws in list_workspaces():
        if not admin and ws.id != workspace:
            continue
        member = catalog_id in ws.connection_ids
        try:
            granted = catalog_id in explicit_catalog_ids(ws.id, org_id=org)
        except Exception:
            granted = None
        paths.append(dict(id=ws.id, name=ws.name, current=ws.id == workspace,
                          member=member, granted=granted,
                          visible=True if member else granted))
    issues: list[str] = []
    if principal:
        try:
            roles = roles_for_user(org, principal.user_id) or [default_role()]
        except Exception:
            roles = []
            issues.append("roles")
        reasons = [why for _, why in holdings(user_principal(principal.user_id),
                                             catalog_securable(cat.id), org, issues=issues)]
    else:
        roles, reasons = ["owner"], ["Local operator"]
    return {
        "id": cat.id, "label": cat.name, "external_name": cat.id,
        "authority": "Pramanyx", "engine": row["conn_type"],
        "source_identity": "Built-in connection" if row.get("builtin") else "Saved connection",
        "actor": principal.user_id if principal else "Local operator",
        "roles": roles, "holdings": reasons, "unavailable": sorted(set(issues)),
        "workspace": workspace, "paths": paths,
        "manage": admin and not issues, "rename": admin and not issues and not row.get("builtin"),
        "supported": ["List and get catalogs", "List and get schemas", "List and get tables"],
        "unsupported": ["DDL", "Grant synchronization", "Credential vending", "Data reads"],
    }
