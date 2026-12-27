"""Databricks SQL warehouses and clusters. `databricks-sql-connector`; declared in `connectors/declarations.py`.

Written from Databricks's documentation and not yet run against a workspace, so it is Preview. Databricks has no read-only
session for a token that may write: the door's checks are the boundary.
"""
from __future__ import annotations

from pramanyx.connectors.declarations import declaration
from pramanyx.connectors.warehouse.dbapi import DbApiWarehouse, literal
from pramanyx.control_plane.contracts.execution import QueryResult
from pramanyx.db.doors import statement_is_internal
from pramanyx.trust.warehouse_receipt import WarehouseStatement

_DECL = declaration("databricks")


class DatabricksConnection(DbApiWarehouse):
    connector_category = _DECL.category
    dialect = _DECL.dialect
    writes_native_sql = _DECL.native_sql
    engine_read_only = _DECL.engine_read_only
    _NAME = "Databricks"
    _LIVENESS_SQL = "SELECT current_version().dbsql_version"

    def __init__(self, dsn: str = "", schema_name: str | None = None, connection_id: str = "", meta: dict | None = None) -> None:
        self.dep_check("databricks.sql", "databricks-sql-connector>=3.0.0")
        from databricks import sql

        meta = meta or {}
        self._connection_id = connection_id
        self._schema_name = schema_name or meta.get("schema_name") or "default"
        self._conn = sql.connect(
            server_hostname=meta.get("host", ""), http_path=meta.get("http_path", ""),
            access_token=meta.get("access_token", ""), catalog=meta.get("catalog") or None, schema=self._schema_name,
        )

    def _statement_profile(self, cur, result: QueryResult) -> str | None:
        from pramanyx.db.query_profile import driver_id, driver_profile
        if statement_is_internal():
            return None
        query_id = driver_id(cur, "query_id")
        # Both records must refer to the exact same execution, even with nested reads.
        result._warehouse_statement = WarehouseStatement(self._connection_id, self.dialect, query_id)
        return driver_profile(self._NAME, query_id)

    def _columns_sql(self) -> str:
        return ("SELECT table_name, column_name, full_data_type FROM INFORMATION_SCHEMA.COLUMNS "
                f"WHERE table_schema = {literal(self._schema_name)} ORDER BY table_name, ordinal_position")

    def query_history(self, *, hours: int = 24 * 14, limit: int = 2000):
        """Arc NV-3 — finished SELECT statements from `system.query.history` (the workspace's system tables, which an
        admin enables), newest first and bounded: the view is billed as a scan, so the LIMIT is the cost."""
        from pramanyx.db.query_history import rows_from_result
        hours, limit = max(1, int(hours)), max(1, min(int(limit), 10000))
        source = "system.query.history"
        sql = (
            "SELECT end_time, statement_text, executed_by FROM system.query.history "
            "WHERE statement_type = 'SELECT' AND execution_status = 'FINISHED' "
            f"AND end_time > current_timestamp() - INTERVAL {hours} HOURS ORDER BY end_time DESC LIMIT {limit}"
        )
        result = self.execute_bounded("__query_history__", sql, limit, sql_dialect=None, internal=True)
        return rows_from_result(result, self.dialect, source=source, hours=hours, limit=limit)
