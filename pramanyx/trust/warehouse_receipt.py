"""Statement-local evidence for a single warehouse read. No history or billing lookups."""
from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from pramanyx.connectors.declarations import by_dialect

_WAREHOUSE_DIALECTS = frozenset(d for d, engine in by_dialect().items() if engine.category == "warehouse")


def statement_id(value: object) -> str | None:
    """Only accept a canonical, non-nil GUID. Never stringify a driver's operation handle."""
    if type(value) is not str or len(value) != 36:
        return None
    try:
        guid = UUID(value)
    except ValueError:
        return None
    return str(guid) if guid.int and str(guid) == value.lower() else None


@dataclass(frozen=True)
class WarehouseStatement:
    connection_id: str
    dialect: str
    query_id: str | None


def warehouse_payload(result, conn_id: str) -> dict:
    """For the live builder writer only. Cache entries and audit IDs cannot supply evidence."""
    statement = getattr(result, "_warehouse_statement", None)
    if (not isinstance(statement, WarehouseStatement) or result.error or not conn_id
            or statement.connection_id != conn_id or statement.dialect not in _WAREHOUSE_DIALECTS):
        return {}
    return {"warehouse_statement": {
        "connection_id": conn_id, "dialect": statement.dialect,
        "query_id": statement_id(statement.query_id),
        # Private key for the reader's Query History access check. Never a source ID.
        "history_id": getattr(result, "_history_id", None),
    }}


def public_warehouse_execution(artifact: dict, payload: dict, executed_sql: list) -> dict | None:
    """Rebuild only the allowed fields from this version, never from today's connection settings."""
    stored = payload.get("warehouse_statement")
    if (artifact.get("kind") != "builder" or not isinstance(stored, dict)
            or not artifact.get("conn_id") or stored.get("connection_id") != artifact["conn_id"]
            or len(executed_sql) != 1 or not payload.get("sql") or executed_sql[0]["sql"] != payload["sql"]):
        return None
    dialect = stored.get("dialect")
    if not isinstance(dialect, str) or dialect not in _WAREHOUSE_DIALECTS:
        return None
    query_id = statement_id(stored.get("query_id"))
    # A driver ID enables later reconciliation. Neither the caller nor the platform's
    # own job cost establishes who ran this statement or how much the warehouse billed.
    return {
        "dialect": dialect,
        "statement_id": query_id,
        "statement_id_source": "cursor.query_id" if query_id else None,
        "statement_id_status": "driver_reported" if query_id else "unknown",
        "effective_principal": None,
        "identity_status": "unverified",
        "charged_usage": {"status": "unknown", "amount": None, "currency": None, "source": None},
    }
