"""UC-compatible read-only namespace API (PLATFORM_ARCHITECTURE.md §2/§11).

A Unity-Catalog-shaped surface over the metastore so external engines can browse the
`catalog.schema.table` namespace through a familiar contract — the seam that makes a
later swap to UC-OSS (or exposing the catalog via the UC / Iceberg-REST API) an
adapter, not a rewrite. Read-only for now; catalogs come from the first-class
metastore objects, schemas/tables ride the live introspection the catalog tree does
(which also keeps the metastore's Schema rows fresh).

Namespace identifiers use the catalog *id* (the stable conn-id) so the three-part
name `catalog.schema.table` is a valid identifier path; the connection's display name
rides along as `comment`. The same workspace visibility gate applies to all six namespace reads.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from pramanyx.metastore import Catalog, Schema, list_schemas
from pramanyx.metastore.authority import explain, lookup, namespace

router = APIRouter(prefix="/api/2.1/unity-catalog", tags=["unity-catalog"])

# A second router for Pramanyx-native access control (not part of the UC read surface).
grants_router = APIRouter(prefix="/metastore", tags=["metastore"])


def _catalog_obj(cat: Catalog) -> dict:
    return {
        "name": cat.id,             # the namespace identifier (stable conn-id)
        "comment": cat.name,        # the human display name
        "id": cat.id,
        "created_at": cat.created_at,
        "updated_at": cat.updated_at,
        "securable_type": "CATALOG",
    }


def _schema_obj(s: Schema) -> dict:
    return {
        "name": s.name,
        "catalog_name": s.catalog_id,
        "full_name": s.full_name,
        "created_at": s.created_at,
        "updated_at": s.updated_at,
        "securable_type": "SCHEMA",
    }


def _table_obj(catalog_name: str, schema_name: str, t: dict) -> dict:
    return {
        "name": t["name"],
        "catalog_name": catalog_name,
        "schema_name": schema_name,
        "full_name": f"{catalog_name}.{schema_name}.{t['name']}",
        "table_type": "TABLE",
        "securable_type": "TABLE",
        "row_count": t.get("row_count"),
    }


async def _live_entries() -> list[dict]:
    """The catalog tree's connection entries (live introspection; also refreshes the
    metastore's Schema rows as a side effect)."""
    from pramanyx.routers.catalog import get_catalog_tree
    tree = await get_catalog_tree()
    sections = tree.get("sections") or []
    return sections[0]["entries"] if sections else []


# ── catalogs ──────────────────────────────────────────────────────────────────

@router.get("/catalogs")
def uc_list_catalogs() -> dict:
    return {"catalogs": [_catalog_obj(c) for c, _ in namespace().values()]}


@router.get("/catalogs/{name}")
def uc_get_catalog(name: str) -> dict:
    cat, _ = lookup(name)
    return _catalog_obj(cat)


# ── schemas ───────────────────────────────────────────────────────────────────

async def _schemas_in(catalog_name: str) -> list[dict]:
    lookup(catalog_name)
    for entry in await _live_entries():
        if entry.get("conn_id") == catalog_name:
            # Recheck after introspection, which can take seconds.
            lookup(catalog_name)
            if entry.get("read") in {"failed", "reading", "earlier"}:
                raise HTTPException(503, "Current catalog metadata unavailable. Retry shortly.")
            return entry.get("schemas", [])
    raise HTTPException(404, "Catalog unavailable in this workspace.")


@router.get("/schemas")
async def uc_list_schemas(catalog_name: str = Query(...)) -> dict:
    current = await _schemas_in(catalog_name)
    saved = {s.name: s for s in list_schemas(catalog_name)}
    return {"schemas": [_schema_obj(saved.get(s["name"]) or Schema(
        name=s["name"], catalog_id=catalog_name)) for s in current]}


@router.get("/schemas/{full_name}")
async def uc_get_schema(full_name: str) -> dict:
    catalog, _, name = full_name.partition(".")
    if not name:
        raise HTTPException(400, "schema full_name must be 'catalog.schema'")
    for item in (await uc_list_schemas(catalog))["schemas"]:
        if item["name"] == name:
            return item
    raise HTTPException(404, "Schema unavailable.")


async def _tables_in(catalog_name: str, schema_name: str) -> list[dict] | None:
    for sch in await _schemas_in(catalog_name):
        if sch.get("name") == schema_name:
            return sch.get("tables", [])
    return None


@router.get("/tables")
async def uc_list_tables(catalog_name: str = Query(...), schema_name: str = Query(...)) -> dict:
    tables = await _tables_in(catalog_name, schema_name)
    if tables is None:
        raise HTTPException(status_code=404, detail=f"'{catalog_name}.{schema_name}' not found")
    return {"tables": [_table_obj(catalog_name, schema_name, t) for t in tables]}


@router.get("/tables/{full_name}")
async def uc_get_table(full_name: str) -> dict:
    parts = full_name.split(".")
    if len(parts) != 3:
        raise HTTPException(status_code=400, detail="table full_name must be 'catalog.schema.table'")
    catalog_name, schema_name, table_name = parts
    tables = await _tables_in(catalog_name, schema_name)
    for t in (tables or []):
        if t.get("name") == table_name:
            return _table_obj(catalog_name, schema_name, t)
    raise HTTPException(status_code=404, detail=f"table '{full_name}' not found")


# ── access control: explicit catalog grants on a workspace ────────────────────
# The data-path gate is `membership ∪ explicit grants`; these endpoints manage the
# explicit layer — independent of (and durable across) connection-membership edits.

@grants_router.get("/catalogs/{catalog_id}/access")
def catalog_access(catalog_id: str, request: Request, response: Response) -> dict:
    from pramanyx.security.authz import get_principal

    response.headers["Cache-Control"] = "private, no-store"
    return explain(catalog_id, get_principal(request) or getattr(request.state, "agent_principal", None))


class RenameCatalog(BaseModel):
    label: str = Field(min_length=1, max_length=128)
    expected: str


@grants_router.put("/catalogs/{catalog_id}/label")
def change_label(catalog_id: str, body: RenameCatalog) -> dict:
    from pramanyx.db.registry import rename_connection
    from pramanyx.metastore import upsert_catalog

    cat, row = lookup(catalog_id)
    label = body.label.strip()
    if row.get("builtin") or not label or not label.isprintable():
        raise HTTPException(422, "Choose a printable label for a saved connection.")
    if not rename_connection(cat.id, label, body.expected):
        raise HTTPException(409, "Catalog changed. Refresh before renaming it.")
    upsert_catalog(cat.id, name=label, conn_id=cat.id)
    return {"id": cat.id, "label": label}


class GrantRequest(BaseModel):
    catalog_id: str


@grants_router.get("/workspaces/{workspace_id}/grants")
def list_workspace_grants(workspace_id: str) -> dict:
    from pramanyx.metastore import explicit_catalog_ids
    return {"workspace_id": workspace_id, "catalogs": sorted(explicit_catalog_ids(workspace_id))}


@grants_router.post("/workspaces/{workspace_id}/grants")
def grant_workspace_catalog(workspace_id: str, req: GrantRequest) -> dict:
    from pramanyx.metastore import (
        USAGE, add_grant, catalog_securable, explicit_catalog_ids, get_catalog, workspace_principal,
    )
    from pramanyx.workspace.store import get_workspace
    if get_workspace(workspace_id) is None:
        raise HTTPException(404, "Workspace unavailable.")
    if get_catalog(req.catalog_id) is None:
        raise HTTPException(status_code=404, detail=f"catalog '{req.catalog_id}' not found")
    add_grant(workspace_principal(workspace_id), catalog_securable(req.catalog_id),
              privilege=USAGE, source="explicit")
    return {"workspace_id": workspace_id, "catalogs": sorted(explicit_catalog_ids(workspace_id))}


@grants_router.delete("/workspaces/{workspace_id}/grants/{catalog_id}")
def revoke_workspace_catalog(workspace_id: str, catalog_id: str) -> dict:
    from pramanyx.metastore import (
        USAGE, catalog_securable, explicit_catalog_ids, revoke_grant, workspace_principal,
    )
    revoke_grant(workspace_principal(workspace_id), catalog_securable(catalog_id), privilege=USAGE)
    return {"workspace_id": workspace_id, "catalogs": sorted(explicit_catalog_ids(workspace_id))}
