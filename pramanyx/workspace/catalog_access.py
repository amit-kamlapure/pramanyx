"""Request authority for catalog metadata. Local jobs retain their own workspace context."""
from __future__ import annotations

from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass

from fastapi import HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from pramanyx.org.context import current_org_id
from pramanyx.security import service_principals as services
from pramanyx.security.authz import Principal, check_owner
from pramanyx.workspace.context import current_workspace_id


@dataclass(frozen=True)
class Reader:
    principal: Principal
    service: bool
    agent: bool
    across: bool = False
    org_catalog: bool = False
    tool: str | None = None

    def grant(self):
        if not self.service:
            return {}
        row = services.get(services.name_of(self.principal))
        if not row or not row.get("active") or row["org_id"] != current_org_id():
            raise HTTPException(403, "Integration unavailable.")
        return row

    def permits(self, workspace_id: str | None) -> bool:
        from pramanyx.metastore.store import list_grants
        from pramanyx.rbac.groups import groups_of
        from pramanyx.rbac.permissions import Permission
        from pramanyx.rbac.resolver import has_permission
        from pramanyx.workspace.store import get_workspace

        org = current_org_id()
        if (self.principal.org_id != org or not self.principal.user_id
                or self.principal.user_id in ("anonymous", "*")
                or (services.is_service(self.principal) and not self.service)):
            return False
        grant = self.grant()
        if not workspace_id:
            from pramanyx.rbac.principal_grant import allows_org_catalog_read
            return self.service and self.org_catalog and allows_org_catalog_read(grant)
        if not get_workspace(workspace_id):
            return False
        if not self.service and has_permission(self.principal, Permission.ADMIN_MANAGE_ORG):
            return True
        who = self.principal.user_id if self.service else "user:" + self.principal.user_id
        subjects = {who}
        if not self.service:
            subjects.update("group:" + group for group in groups_of(org, who))
        return any(g.privilege == "catalog_read" and g.principal in subjects
                   for g in list_grants(org_id=org, securable="workspace:" + workspace_id, source="explicit"))

    def restrict(self, ids: set[str] | None) -> set[str] | None:
        if self.agent:
            from pramanyx.orgsettings.agent_policy import effective_agent_policy
            from pramanyx.db.registry import list_connections

            # Enumeration has no named connection for the per-request agent gate.
            if ids is None:
                ids = {c["id"] for c in list_connections(org_id=current_org_id())}
            policy = effective_agent_policy(current_org_id())
            granted = self.grant().get("connections")
            ids = {cid for cid in ids if policy.allows_connection(cid) and (not granted or cid in granted)}
        return ids


_reader: ContextVar[Reader | None] = ContextVar("catalog_reader", default=None)


def reader_for(request: Request) -> Reader | None:
    from pramanyx.mcp.policy import TOOL_HEADER
    from pramanyx.rbac.agent_gate import is_agent_request

    verified = getattr(request.state, "agent_principal", None)
    # Single-user delegation carries the local operator's identity for attribution.
    # Only an authenticated service has a separate grant on a local installation.
    actor = getattr(request.state, "principal", None)
    if services.headers_present(request):
        actor = verified
    if actor is None:
        return None
    service = bool(verified and services.headers_present(request) and services.is_service(verified))
    path = request.scope["route"].path
    # Organization-wide discovery is metadata only. New connection routes
    # (especially previews, instructions and settings) need workspace scope.
    metadata = request.method == "GET" and (
        path in {"/connections", "/catalog/tree", "/catalog/{conn_id}/columns/use",
                 "/catalog/{conn_id}/tables/history", "/connections/{conn_id}/schemas",
                 "/connections/{conn_id}/tables/{table}/columns"}
        or path.startswith("/api/2.1/unity-catalog/"))
    return Reader(actor, service, service or is_agent_request(request),
                  across=path == "/discover" or path.startswith("/discover/"), org_catalog=metadata,
                  tool=(request.headers.get(TOOL_HEADER) or "").strip() or None)


def refresh_guard(conn_id: str, template: str) -> Callable[[], None] | None:
    """Pin the requesting reader and scope, but re-read authority at each boundary."""
    from pramanyx.kernel.job_auth import job_auth_context, require_job_identity
    from pramanyx.metastore.sync import require_visible
    from pramanyx.rbac.policy import required_permission
    from pramanyx.rbac.resolver import has_permission
    from pramanyx.security.authz import require_identity_enabled

    reader = _reader.get()
    if reader is None:
        if require_identity_enabled():
            raise HTTPException(403, "Refresh requires a signed reader.")
        return None
    org, workspace = current_org_id(), current_workspace_id()
    permission = required_permission("POST", template) if require_identity_enabled() else None
    auth = None if reader.service else job_auth_context("catalog_refresh", org)

    def check():
        if (_reader.get() is not reader or current_workspace_id() != workspace
                or current_org_id() != org or not workspace):
            raise HTTPException(403, "Refresh scope unavailable.")
        if auth is not None:
            try:
                require_job_identity(auth, org)
            except PermissionError as exc:
                raise HTTPException(403, "Refresh identity unavailable.") from exc
        if permission and not has_permission(reader.principal, permission):
            raise HTTPException(403, "Refresh permission withdrawn.")
        if reader.agent:
            from pramanyx.mcp.policy import route_level
            from pramanyx.orgsettings.agent_policy import effective_agent_policy
            from pramanyx.rbac.principal_grant import refusal

            policy = effective_agent_policy(org)
            if ((reader.tool and not policy.allows_tool(reader.tool))
                    or not policy.allows_level(route_level("POST", template, reader.tool))
                    or (reader.service and refusal(reader.grant(), method="POST", template=template,
                                                   tool=reader.tool, connection=conn_id, entity=None, action=None))):
                raise HTTPException(403, "Refresh grant unavailable.")
        require_visible(conn_id)

    check()
    return check


def restrict_catalogs(workspace_id: str | None, ids: set[str] | None) -> set[str] | None:
    """Check again on a second lookup after slow introspection, including grant changes."""
    reader = _reader.get()
    if not reader:
        return ids
    if (not reader.across and workspace_id != current_workspace_id()) or not reader.permits(workspace_id):
        return set()
    return reader.restrict(ids)


def _receipt_route(path: str) -> bool:
    return path.startswith("/receipt/") or (
        path.endswith("/receipt") and path.startswith(("/chat/", "/answer/", "/ada/", "/exploration/")))


def _protected(method: str, path: str) -> bool:
    if path.startswith(("/pipelines/{conn_id}/owned/", "/intake/portable/", "/query/portable/", "/query/routes/")):
        return True
    # Refreshes use saved provider credentials. Resolve the signed workspace
    # and catalog before opening the connector or scheduling any background I/O.
    if method == "POST" and path in {
        "/connections/{conn_id}/sync", "/connections/{conn_id}/knowledge-sync",
        "/connections/{conn_id}/sheets/refresh",
    }:
        return True
    if (path.startswith(("/metastore/volumes/", "/saved-queries/", "/query/history/", "/exploration/{conn_id}/fix-"))
            or path in {"/metastore/catalogs/{catalog_id}/volumes", "/saved-queries", "/query/run",
                        "/query/count", "/query/more", "/query/combine", "/query/cross-source-join",
                        "/query/federated-answer", "/query/auto-federated-answer", "/query/semantic"}):
        return True
    return method in {"GET", "HEAD"} and (
        _receipt_route(path) or path in {"/investigations/{inv_id}/export", "/exports/answers",
                 "/connections", "/catalog", "/discover", "/answer-comparisons", "/exploration/{conn_id}/datasets",
                 "/metastore/catalogs/{catalog_id}/access"}
        or path.startswith(("/api/2.1/unity-catalog/", "/connections/", "/catalog/", "/discover/",
                            "/answer-comparisons/")))


async def bind_catalog_access(request: Request, response: Response):
    path = request.scope["route"].path
    reader = reader_for(request)
    if reader is None or path == "/workspaces" or path.startswith(("/workspaces/", "/metastore/workspaces/")):
        yield
        return
    if not _protected(request.method, path):
        # A downstream feature may resolve visible catalogs (metrics, records,
        # searches). Never silently widen that lookup to an unchecked workspace.
        token = _reader.set(reader)
        try:
            yield
        finally:
            _reader.reset(token)
        return
    response.headers["Cache-Control"] = "private, no-store"
    ws = current_workspace_id()
    headers = request.headers.getlist("x-pramanyx-workspace")
    params = request.query_params.getlist("workspace_id")
    if len(headers) > 1 or len(params) > 1 or any(v != (ws or "") for v in headers + params):
        raise HTTPException(400, "Select one workspace.")
    try:
        permitted = await run_in_threadpool(reader.permits, ws)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, "Workspace access could not be verified.") from exc
    if not permitted:
        if _receipt_route(path):
            raise HTTPException(404, "No such receipt")
        if path.startswith("/answer-comparisons/"):
            raise HTTPException(404, "Answer unavailable.")
        raise HTTPException(403, "Select a workspace you can access.")
    token = _reader.set(reader)
    try:
        if cid := request.path_params.get("conn_id"):
            from pramanyx.metastore.sync import require_visible
            # This dependency runs before the router's ownership guard. Preserve
            # its cross-org refusal even when the workspace also excludes the id.
            await run_in_threadpool(check_owner, "connection", cid, reader.principal)
            await run_in_threadpool(require_visible, cid)
        yield
    finally:
        _reader.reset(token)
