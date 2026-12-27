"""Discover supported local source columns under the same policy as a daily product."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from pramanyx.db.admission import reserve
from pramanyx.db.connection import result_cache_tenancy, result_replay_allowed
from pramanyx.ontology.dataset_layers import layer_of
from pramanyx.pipeline import data_product, incremental
from pramanyx.rbac.deps import gate_permission
from pramanyx.rbac.permissions import Permission

router = APIRouter(prefix="/pipelines/{conn_id}", tags=["Data products"],
                   dependencies=[gate_permission(Permission.RESOURCE_READ),
                                 gate_permission(Permission.ANALYSIS_RUN)])


class ProductSource(BaseModel):
    table: str
    columns: dict[str, str]


@router.get("/product-sources", operation_id="list_product_sources",
            response_model=list[ProductSource], dependencies=[Depends(reserve)])
def product_sources(conn_id: str, scope: str = Depends(data_product.scope_for)):
    data_product._check_scope(conn_id, scope)
    tenancy = result_cache_tenancy()
    with incremental.open_source(conn_id) as db:
        catalog = incremental.source_catalog(db, conn_id, all_tables=True)
    options = []
    for source in catalog:
        table = source["table"]
        parts = table.split(".")
        if len(parts) != 2 or layer_of(conn_id, *parts) == "system":
            continue
        columns = {col: kind for col, kind in source["types"].items()
                   if result_replay_allowed(conn_id, f'SELECT "{col}" FROM {data_product._quoted(table)}', tenancy)}
        if columns:
            options.append(ProductSource(table=table, columns=columns))
    data_product._check_scope(conn_id, scope)
    return options
