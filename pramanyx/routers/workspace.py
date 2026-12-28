"""Workspace CRUD — the top-level scope that groups DB connections."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

router = APIRouter(tags=["workspace"])


def _with_access(ws) -> dict:
    """The workspace plus ``accessible_connection_ids`` — membership ∪ explicit
    catalog grants, from the SAME resolver the router visibility gates use
    (:func:`pramanyx.metastore.sync.accessible_catalog_ids`).

    The field exists because the two halves of the gate had drifted apart in the
    UI: the backend served a granted catalog's rows while the connection picker
    filtered on ``connection_ids`` alone, so granting a catalog to a workspace
    widened the API and changed nothing on screen. Serving the effective set on
    the workspace itself gives every client one authority to read. Best-effort:
    a metastore failure degrades to membership, never to a 500 on the list."""
    d = ws.model_dump()
    try:
        from pramanyx.metastore.sync import accessible_catalog_ids
        ids = accessible_catalog_ids(ws.id)
        d["accessible_connection_ids"] = (
            sorted(ids) if ids is not None else list(ws.connection_ids or []))
    except Exception:
        d["accessible_connection_ids"] = list(ws.connection_ids or [])
    return d



class CreateWorkspaceRequest(BaseModel):
    name: str
    description: str = ""
    connection_ids: List[str] = []
    settings_override: Dict[str, Any] = {}


class UpdateWorkspaceRequest(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    connection_ids: Optional[List[str]] = None
    settings_override: Optional[Dict[str, Any]] = None


@router.get("/workspace-membership-options")
def membership_options() -> list[dict[str, str]]:
    """Names and ids only. An owner needs these even inside an empty workspace."""
    from pramanyx.db.registry import list_connections
    from pramanyx.org.context import current_org_id

    return [{"id": c["id"], "name": c.get("name") or c["id"]}
            for c in list_connections(org_id=current_org_id()) if c.get("id")]


def _validate_compute(settings):
    import re

    compute = (settings or {}).get("compute", {})
    if not isinstance(compute, dict):
        raise HTTPException(422, "Invalid workspace compute settings.")
    for key, minimum in (("max_concurrency", 1), ("threads", 0)):
        value = compute.get(key, minimum)
        if type(value) is not int or not minimum <= value <= 256:
            raise HTTPException(422, f"Set {key} between {minimum} and 256.")
    memory = compute.get("memory_limit", "")
    if not isinstance(memory, str) or (memory and not re.fullmatch(r"\d+(?:\.\d+)?\s*[KMGT]I?B", memory, re.I)):
        raise HTTPException(422, "Choose a memory limit such as 2GB.")


def _validate_members(ids: list[str] | None) -> None:
    if ids and set(ids).difference(c["id"] for c in membership_options()):
        raise HTTPException(422, "A connection is unavailable. Reopen the workspace and try again.")


def _discovery(request, response):
    from pramanyx.workspace.catalog_access import reader_for
    if response is not None:
        response.headers["Cache-Control"] = "private, no-store"
    return reader_for(request) if request is not None else None


def _workspace_view(ws, reader):
    row = _with_access(ws)
    if reader and reader.agent:
        for key in ("connection_ids", "accessible_connection_ids"):
            row[key] = sorted(reader.restrict(set(row[key])) or ())
    return row


@router.get("/workspaces")
def get_workspaces(request: Request = None, response: Response = None):
    from pramanyx.workspace.store import ensure_default_workspace, list_workspaces
    ensure_default_workspace()
    reader = _discovery(request, response)
    return [_workspace_view(w, reader) for w in list_workspaces() if not reader or reader.permits(w.id)]


@router.post("/workspaces", status_code=201)
def create_workspace_endpoint(req: CreateWorkspaceRequest):
    from pramanyx.workspace.store import create_workspace
    _validate_members(req.connection_ids)
    _validate_compute(req.settings_override)
    ws = create_workspace(
        name=req.name,
        connection_ids=req.connection_ids,
        description=req.description,
        settings_override=req.settings_override,
    )
    return _with_access(ws)


@router.get("/workspaces/{workspace_id}")
def get_workspace_endpoint(workspace_id: str, request: Request = None, response: Response = None):
    from pramanyx.workspace.store import get_workspace
    ws = get_workspace(workspace_id)
    reader = _discovery(request, response)
    if not ws or (reader and not reader.permits(ws.id)):
        raise HTTPException(status_code=404, detail="Workspace not found")
    return _workspace_view(ws, reader)


@router.put("/workspaces/{workspace_id}")
def update_workspace_endpoint(workspace_id: str, req: UpdateWorkspaceRequest):
    from pramanyx.workspace.store import update_workspace
    _validate_members(req.connection_ids)
    _validate_compute(req.settings_override)
    ws = update_workspace(
        workspace_id,
        name=req.name,
        description=req.description,
        connection_ids=req.connection_ids,
        settings_override=req.settings_override,
    )
    if not ws:
        raise HTTPException(status_code=404, detail="Workspace not found")
    if req.settings_override is not None:
        from pramanyx.db.lanes import reset_lanes
        reset_lanes()
    return _with_access(ws)


@router.delete("/workspaces/{workspace_id}", status_code=204)
def delete_workspace_endpoint(workspace_id: str):
    from pramanyx.workspace.store import delete_workspace
    if not delete_workspace(workspace_id):
        raise HTTPException(
            status_code=400,
            detail="Workspace not found or cannot be deleted (default workspace is protected)",
        )
