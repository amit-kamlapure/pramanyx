"""Pages and folders on the connections in the Documents profile."""
from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel

from pramanyx.custom_agents.context import agent_doc_ids
from pramanyx.discover.items import Found, Item, Scope
from pramanyx.discover.knowledge import apply_clearances
from pramanyx.knowledge.pages import Page, PageCreate, PageSnapshot, PageUpdate, change, list_pages
from pramanyx.rbac.agent_gate import is_agent_request
from pramanyx.rbac.permissions import Permission
from pramanyx.rbac.resolver import permissions_for
from pramanyx.routers.discover import private_response, profile_scope
from pramanyx.security.authz import connection_owner_guard, get_principal, require_identity_enabled

router = APIRouter(prefix="/pages", tags=["pages"],
                   dependencies=[Depends(connection_owner_guard), Depends(private_response)])


class PageList(BaseModel):
    pages: list[Page]
    me: str
    can_write: bool


@dataclass(frozen=True)
class _PageAccess:
    scope: Scope
    can_write: bool
    agent: bool


def _access(request: Request, connection_id: str, workspace_id: str | None = None) -> _PageAccess:
    principal = get_principal(request)
    if (principal is None and require_identity_enabled()) or (
        principal and (not principal.user_id.strip() or principal.user_id == "anonymous")
    ):
        raise HTTPException(401, "Sign in to open Pages.")
    scope = profile_scope(request, workspace_id, connection_id, "documents")
    permissions = permissions_for(principal)
    if Permission.RESOURCE_READ not in permissions:
        raise HTTPException(403, "Pages unavailable.")
    agent = is_agent_request(request) or agent_doc_ids() is not None
    can_write = Permission.RESOURCE_WRITE in permissions and not agent
    if request.method != "GET" and not can_write:
        raise HTTPException(403, "You cannot change Pages.")
    if request.method == "DELETE" and Permission.RESOURCE_DELETE not in permissions:
        raise HTTPException(403, "You cannot delete Pages.")
    return _PageAccess(scope, can_write, agent)


def _cleared(scope: Scope, connection_id: str, ids: set[str]) -> set[str]:
    group = Found(items=[Item("document", "page:" + key, "", connection_id=connection_id) for key in ids | {""}])
    apply_clearances(scope, {"document": group})
    allowed = {item.id.removeprefix("page:") for item in group.items}
    if "" not in allowed:
        raise HTTPException(403, "This connection requires additional clearance.")
    return allowed


def _filter_refs(scope: Scope, snapshots: list[PageSnapshot | PageCreate], *, saving: bool = False) -> None:
    """Even an id (e.g. a Definition term) can contain private information."""
    from pramanyx.discover.service import gather_live

    kinds = {ref.kind for page in snapshots for ref in page.related}
    if not kinds:
        for page in snapshots:
            page.related_names = []
            page.related_details = []
        return
    kinds.discard("entity")
    found = gather_live(scope, tuple(sorted(kinds))) if kinds else {}
    visible = {(i.kind, i.id): i for group in found.values() for i in group.items
               if not i.connection_id or i.connection_id in scope.connections}
    if scope.allows("ontology") and any(ref.kind == "entity" for page in snapshots for ref in page.related):
        from pramanyx.routers.ontology import served_ontology_graph

        for conn in scope.connections:
            graph = served_ontology_graph(conn, None)
            if not graph:
                continue
            for key, entity in graph.entities.items():
                ident = f"{graph.schema_name}/{key}"
                visible["entity", ident] = Item(
                    "entity", ident, entity.display_name or key, line=entity.description or "",
                    href="/?tab=ontology&conn=" + quote(conn, safe=""),
                    detail={"tables": ", ".join(entity.source_tables), "grain": entity.identity_key or ""})
    for page in snapshots:
        allowed = [r for r in page.related if (r.kind, r.id) in visible]
        tokens = [r.citation for r in allowed if r.citation]
        if saving and len(tokens) != len(set(tokens)):
            raise HTTPException(422, "Each citation must identify one asset.")
        if saving and len(allowed) != len(page.related):
            raise HTTPException(422, "Choose related items available in Discover on this connection.")
        page.related = allowed
        items = [visible[r.kind, r.id] for r in allowed]
        page.related_names = [i.name for i in items]
        page.related_details = [
            {"href": i.href, "description": i.line, "state": i.state, "area": i.area,
             **{k: str(i.detail[k]) for k in ("formula", "unit", "tables", "dimensions", "grain") if i.detail.get(k)}}
            for i in items
        ]


@router.get("/{connection_id}")
def get_pages(connection_id: str, access: _PageAccess = Depends(_access)) -> PageList:
    scope = access.scope
    pages = list_pages(connection_id, "" if access.agent else scope.person)
    cleared = _cleared(scope, connection_id, {p.id for p in pages})
    bound = agent_doc_ids()
    pages = [p for p in pages if p.id in cleared and (bound is None or "page:" + p.id in bound)]
    for page in pages:
        page.can_edit = access.can_write and page.author == scope.person
    _filter_refs(scope, [*pages, *(p.published for p in pages if p.published)])
    return PageList(pages=pages, me=scope.person, can_write=access.can_write)


def _save(scope: Scope, connection_id: str, body: PageCreate, page_id: str = "") -> Page:
    from pramanyx.semantic.areas import areas_for

    if body.id and page_id and body.id != page_id:
        raise HTTPException(422, "The page id does not match the address.")
    if body.domain and body.domain not in {a["id"] for a in areas_for(connection_id, workspace_id=scope.workspace_id)}:
        raise HTTPException(422, "Choose a business area on this connection.")
    ids = {page_id, body.parent_id}
    if not ids <= _cleared(scope, connection_id, ids):
        raise HTTPException(403, "Page or folder unavailable.")
    _filter_refs(scope, [body], saving=True)
    saved = change(connection_id, scope.person, body, page_id=page_id, revision=body.revision)
    assert saved is not None
    saved.can_edit = True
    saved.related_names = body.related_names
    saved.related_details = body.related_details
    if saved.published:
        _filter_refs(scope, [saved.published])
    return saved


@router.post("/{connection_id}", status_code=201)
def create_page(connection_id: str, body: PageCreate, access: _PageAccess = Depends(_access)) -> Page:
    if body.revision:
        raise HTTPException(422, "New pages start at revision zero.")
    return _save(access.scope, connection_id, body)


@router.put("/{connection_id}/{id}")
def update_page(connection_id: str, id: str, body: PageUpdate, access: _PageAccess = Depends(_access)) -> Page:
    return _save(access.scope, connection_id, body, id)


@router.delete("/{connection_id}/{id}", status_code=204)
def delete_page(connection_id: str, id: str, revision: int = Query(..., ge=1), access: _PageAccess = Depends(_access)) -> None:
    if id not in _cleared(access.scope, connection_id, {id}):
        raise HTTPException(403, "Page unavailable.")
    change(connection_id, access.scope.person, None, page_id=id, revision=revision)

@router.get("/{connection_id}/{id}/files/{file_id}", response_class=Response)
def download_attachment(connection_id: str, id: str, file_id: str, revision: int = Query(..., ge=1),
                        access: _PageAccess = Depends(_access)) -> Response:
    from pramanyx.knowledge.pages import read_file

    if access.agent or id not in _cleared(access.scope, connection_id, {id}):
        raise HTTPException(403, "Page unavailable.")
    name, content = read_file(connection_id, access.scope.person, id, revision, file_id)
    return Response(content, media_type="application/octet-stream", headers={
        "Content-Disposition": "attachment; filename*=UTF-8''" + quote(name, safe=""),
        "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
    })
