"""Volumes API — the governed unstructured tier (catalog-scoped).

Create volumes under a catalog and put/list/get/delete objects. Bytes are stored at
the tenant path the control plane vends; the metadata catalog is what SQL queries.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from pramanyx import files
from pramanyx.metastore.sync import require_visible


def _check_volume(volume_id: str, object_id: str | None = None) -> None:
    from pramanyx.files import store
    volume = store.get_volume(volume_id)
    if volume is None:
        raise HTTPException(404, "Volume unavailable.")
    require_visible(volume.catalog_id)
    if object_id:
        obj = store.get_object(object_id)
        if obj is None or obj.volume_id != volume_id:
            raise HTTPException(404, "Object unavailable.")


router = APIRouter(prefix="/metastore", tags=["volumes"])


class CreateVolumeRequest(BaseModel):
    name: str


@router.post("/catalogs/{catalog_id}/volumes")
def create_volume(catalog_id: str, req: CreateVolumeRequest) -> dict:
    require_visible(catalog_id)
    try:
        return files.create_volume(catalog_id, req.name).model_dump()
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/catalogs/{catalog_id}/volumes")
def list_volumes(catalog_id: str) -> dict:
    require_visible(catalog_id)
    return {"volumes": [v.model_dump() for v in files.list_volumes(catalog_id)]}


@router.post("/volumes/{volume_id}/objects")
async def put_object(volume_id: str, file: UploadFile) -> dict:
    _check_volume(volume_id)
    data = await file.read()
    try:
        obj = files.put_object(volume_id, file.filename or "object", data,
                                 mime_type=file.content_type or "")
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return obj.model_dump()


@router.get("/volumes/{volume_id}/objects")
def list_objects(volume_id: str) -> dict:
    _check_volume(volume_id)
    return {"objects": [o.model_dump() for o in files.list_objects(volume_id)]}


@router.get("/volumes/{volume_id}/objects/{object_id}/content")
def get_object_content(volume_id: str, object_id: str) -> Response:
    _check_volume(volume_id)
    from pramanyx.files import store as vol_store
    obj = vol_store.get_object(object_id)
    if obj is None or obj.volume_id != volume_id:
        raise HTTPException(status_code=404, detail=f"object '{object_id}' not found")
    try:
        data = files.read_object(object_id)
    except Exception:
        raise HTTPException(status_code=404, detail="object bytes not found")
    return Response(content=data, media_type=obj.mime_type or "application/octet-stream",
                    headers=object_headers(obj.name, obj.mime_type))


#: What a browser may draw of a volume object as itself (C4, 2026-11-25): images, plain text and PDF. Anything else —
#: HTML and SVG above all, whose script would run on this API's origin — goes as a download.
DRAWN = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp", "application/pdf", "text/plain", "text/csv",
                   "text/tab-separated-values", "text/markdown", "application/json"})


def object_headers(name: str, mime_type: str) -> dict:
    """The headers a stored object is served with. The type it was uploaded under is the uploader's browser's word,
    so it is never sniffed past, a response that is not a PDF runs no script whatever it says it is (a sandbox; a
    PDF's viewer cannot run in one), and a type not drawn here is a download."""
    from urllib.parse import quote
    kind = (mime_type or "").split(";")[0].strip().lower()
    out = {"X-Content-Type-Options": "nosniff"}
    if kind != "application/pdf":
        out["Content-Security-Policy"] = "sandbox"
    if kind not in DRAWN:
        out["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(name or 'object')}"
    return out


@router.delete("/volumes/{volume_id}/objects/{object_id}")
def delete_object(volume_id: str, object_id: str) -> dict:
    _check_volume(volume_id, object_id)
    return {"deleted": files.delete_object(object_id)}
