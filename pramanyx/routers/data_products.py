"""Personal daily revenue products. The host supplies the publication gate."""
from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field

from pramanyx.db.admission import reserve_backfill
from pramanyx.pipeline import data_product as dp, partition_repair as repair
from pramanyx.rbac.deps import gate_permission
from pramanyx.rbac.permissions import Permission
from pramanyx.security.authz import connection_owner_guard


class Revision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(strict=True, ge=0)


class Rebuild(Revision):
    raw_id: str = Field(pattern=r"^[a-f0-9]{32}$")


class Rollback(Revision):
    release_id: str = Field(pattern=r"^[a-f0-9]{32}$")


def _private(response: Response) -> None:
    response.headers["Cache-Control"] = "private, no-store"


def create_router(*, gate: dp.Gate | None = None) -> APIRouter:
    router = APIRouter(
        prefix="/pipelines/{conn_id}/data-products", tags=["Data products"],
        dependencies=[Depends(_private), Depends(connection_owner_guard), gate_permission(Permission.RESOURCE_READ),
                      gate_permission(Permission.ANALYSIS_RUN)],
    )
    write = gate_permission(Permission.RESOURCE_WRITE)

    @router.get("", operation_id="list_data_products", response_model=list[str])
    def products(conn_id: str, scope: str = Depends(dp.scope_for)):
        return dp.products(conn_id, scope)

    @router.get("/{product_id}", operation_id="current_data_product")
    def current(conn_id: str, product_id: str, scope: str = Depends(dp.scope_for), release_id: str | None = None):
        """Omit release_id for the latest totals or pin a published release from history."""
        return dp.current(conn_id, scope, product_id, release_id=release_id)

    @router.get("/{product_id}/history", operation_id="data_product_history")
    def history(conn_id: str, product_id: str, scope: str = Depends(dp.scope_for)):
        return dp.history(conn_id, scope, product_id)

    @router.get("/{product_id}/snapshots", operation_id="data_product_snapshots")
    def snapshots(conn_id: str, product_id: str, scope: str = Depends(dp.scope_for)):
        return dp.snapshots(conn_id, scope, product_id)

    @router.post("/{product_id}/capture", operation_id="capture_data_product", dependencies=[write, Depends(reserve_backfill)])
    def capture(conn_id: str, product_id: str, body: dp.Definition, scope: str = Depends(dp.scope_for)):
        return dp.capture(conn_id, scope, product_id, body)

    @router.post("/{product_id}/repair/plan", operation_id="plan_partition_repair", dependencies=[write])
    def plan_repair(conn_id: str, product_id: str, body: repair.PlanRequest, scope: str = Depends(dp.scope_for)):
        return repair.plan(conn_id, scope, product_id, body)

    @router.post("/{product_id}/repair/execute", operation_id="execute_partition_repair", dependencies=[write, Depends(reserve_backfill)])
    def execute_repair(conn_id: str, product_id: str, body: repair.RepairExecution, scope: str = Depends(dp.scope_for)):
        return repair.execute(conn_id, scope, product_id, body, gate=gate)

    @router.post("/{product_id}/rebuild", operation_id="rebuild_data_product", dependencies=[write, Depends(reserve_backfill)])
    def rebuild(conn_id: str, product_id: str, body: Rebuild, scope: str = Depends(dp.scope_for)):
        return dp.rebuild(conn_id, scope, product_id, body.raw_id, expected_revision=body.expected_revision, gate=gate)

    @router.post("/{product_id}/rollback", operation_id="rollback_data_product", dependencies=[write, Depends(reserve_backfill)])
    def rollback(conn_id: str, product_id: str, body: Rollback, scope: str = Depends(dp.scope_for)):
        return dp.rollback(conn_id, scope, product_id, body.release_id, expected_revision=body.expected_revision,
                           gate=gate)

    return router
