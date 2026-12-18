"""Administration for a dedicated installation. No credentials or live restore endpoint."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from pramanyx.cloud import archive, releases
from pramanyx.cloud.boundary import hosted
from pramanyx.db import recovery
from pramanyx.db.backend import is_postgres
from pramanyx.routers.admin import require_deployment_admin
from pramanyx.security.authz import require_identity_enabled
from pramanyx.sql.lineage import column_lineage, sqlglot_dialect

router = APIRouter(prefix="/cloud", dependencies=[Depends(require_deployment_admin)])


@router.get("/status")
def cloud_status():
    try:
        copies = archive.inventory()
    except Exception:
        copies = None
    return {
        **releases.status(),
        "hosted": hosted(),
        "identity": require_identity_enabled(),
        "postgres": is_postgres(),
        "remote": archive.remote(),
        "local_endpoint": archive.local_endpoint(),
        "archives": copies,
        "points": recovery.inventory()["points"],
    }


@router.post("/releases")
def update_release(change: releases.Change):
    try:
        return releases.release(change)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            503,
            "Cannot save this release. Check the Git installation and state volume.",
        ) from exc


class Preview(BaseModel):
    sql: str = Field(min_length=1, max_length=12000)
    dialect: Literal[
        "sqlite", "duckdb", "bigquery", "postgres", "snowflake", "spark", "trino"
    ] = "sqlite"
    policy: releases.Policy


@router.post("/lineage")
def policy_preview(body: Preview):
    from sqlglot import exp, parse
    from sqlglot.errors import SqlglotError

    try:
        trees = parse(body.sql, read=sqlglot_dialect(body.dialect))
    except (SqlglotError, ValueError) as exc:
        raise HTTPException(422, "Check the SQL syntax and selected dialect.") from exc
    if len(trees) != 1 or not isinstance(trees[0], exp.Query):
        raise HTTPException(422, "Preview one SELECT query at a time.")
    lineage = column_lineage(body.sql, dialect=body.dialect)
    return {
        "edges": lineage.edges(),
        "note": lineage.note,
        "tables": lineage.tables,
        "live": releases.refusal(body.sql, body.dialect, releases.production()),
        "draft": releases.refusal(body.sql, body.dialect, body.policy.model_dump()),
    }


class ArchiveAction(BaseModel):
    action: Literal["export", "rehearse"]
    value: str = Field(min_length=1, max_length=256)


@router.post("/archive")
def archive_action(body: ArchiveAction):
    try:
        if body.action == "export":
            return archive.export(body.value)
        return archive.rehearse(body.value)
    except recovery.Refused as exc:
        raise HTTPException(409, str(exc)) from exc
    except Exception as exc:
        # Never return endpoint URLs, request signatures or provider messages.
        from logging import getLogger
        from re import fullmatch
        response = getattr(exc, "response", None)
        code = str(response.get("Error", {}).get("Code", "")) if isinstance(response, dict) else ""
        code = code if fullmatch(r"[A-Za-z0-9]{1,48}", code) else type(exc).__name__
        getLogger(__name__).warning("Archive %s failed (%s)", body.action, code)
        if code in ("PreconditionFailed", "412"):
            raise HTTPException(409, "Already archived. Reload to see the copy.") from exc
        raise HTTPException(
            503, f"Archive unavailable ({code}). Check storage access and the encryption key."
        ) from exc
