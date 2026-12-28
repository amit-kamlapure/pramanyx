"""Independent gross, net and weighted-rollup example. Only for disposable installations."""

from pramanyx.ontology.models import EntityProperty, OntologyEntity, OntologyGraph
from pramanyx.semantic.metric_structure import compose
from pramanyx.semantic.metrics import MetricDefinition

ORDERS = [
    (1, "West", "Complete", 90),
    (2, "West", "Cancelled", 70),
    (3, "East", "Complete", 20),
    (4, "East", "Complete", 10),
    (5, "East", "Complete", 40),
]
FILTER = "status <> 'Cancelled'"


def metrics(connection):
    for name, measure, filters, unit in [
        ("gross_revenue", "SUM(amount)", [], "USD"),
        ("net_revenue", "SUM(amount)", [FILTER], "USD"),
        ("net_order_value", "SUM(amount) / NULLIF(COUNT(*), 0)", [FILTER], "USD"),
        ("pending_definition", "MAX(amount)", [], "USD"),
    ]:
        approved = name != "pending_definition"
        yield MetricDefinition(
            name=name,
            label=name.replace("_", " ").title(),
            connection=connection,
            schema_name="main",
            tables=["orders"],
            source="orders",
            measure=measure,
            filters=filters,
            sql=compose(name, "orders", measure, filters),
            unit=unit,
            dimensions=["region"],
            owner="Finance",
            status="approved" if approved else "proposed",
            version=2 if approved else 0,
            approved_at="2026-12-01T00:00:00Z" if approved else None,
            approved_by="finance@example.invalid" if approved else None,
        )


def seed():
    from pathlib import Path

    import duckdb

    from pramanyx.db.registry import add_connection
    from pramanyx.ontology.store import save_ontology
    from pramanyx.semantic.metrics import save_metric
    from pramanyx.workspace.store import ensure_default_workspace

    ensure_default_workspace()
    path = Path("revenue.duckdb").resolve()
    with duckdb.connect(str(path)) as db:
        db.execute(
            "CREATE TABLE orders(order_id integer, region varchar,status varchar, amount integer)"
        )
        db.executemany("INSERT INTO orders VALUES (?,?,?,?)", ORDERS)
    conn = add_connection(
        "Retail lab", "duckdb", str(path), meta={"schema_name": "main"}
    )
    entity = OntologyEntity(
        id="Order",
        display_name="Order",
        identity_key="order_id",
        grain_verified=True,
        source_tables=["orders"],
        properties={
            k: EntityProperty(name=k, data_type=t)
            for k, t in [
                ("order_id", "INTEGER"),
                ("region", "VARCHAR"),
                ("status", "VARCHAR"),
                ("amount", "INTEGER"),
            ]
        },
    )
    graph = OntologyGraph(
        connection_id=conn,
        schema_name="main",
        schema_fingerprint="orders",
        entities={"Order": entity},
    )
    save_ontology(conn, "main", "orders", graph)
    for m in metrics(conn):
        save_metric(m)
    return conn
