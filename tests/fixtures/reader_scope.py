"""Regional orders for private reader checks."""

from pramanyx.ontology.models import (
    EntityProperty,
    OntologyEntity,
    OntologyGraph,
    RowPolicy,
    Sensitivity,
)

NORTH, SOUTH = "north@example.invalid", "south@example.invalid"
FIELDS = ["order_id", "region", "amount", "private_cost"]
ORDERS = [(1, "North", 61, 81413), (2, "South", 459, 81994), (3, "North", 52, 81777)]


def policy_graph(cid):
    order = OntologyEntity(
        id="Order",
        display_name="Order",
        identity_key="order_id",
        grain_verified=True,
        source_tables=["orders"],
        properties={
            name: EntityProperty(
                name=name, data_type="VARCHAR" if name == "region" else "INTEGER"
            )
            for name in FIELDS
        },
        row_policies=[
            RowPolicy(
                group=g.lower(), conditions=[{"path": "region", "op": "=", "value": g}]
            )
            for g in ("North", "South")
        ],
        sensitive={
            "private_cost": Sensitivity(level="confidential", visible_to=["finance"])
        },
    )
    return OntologyGraph(
        connection_id=cid,
        schema_name="main",
        schema_fingerprint="regional",
        entities={"Order": order},
    )
