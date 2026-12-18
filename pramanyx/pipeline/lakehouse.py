"""Read a registered Trino catalog. Only the remote engine opens table storage."""

from __future__ import annotations

import re
from typing import Literal

import sqlglot
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlglot import exp

from pramanyx.db.connection import gate_user_sql
from pramanyx.db.registry import get_meta

Format = Literal["delta", "iceberg"]
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")


class LakeTable(BaseModel):
    table: str
    catalog: str
    columns: list[str]


class LakeQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conn_id: str
    table: str = Field(min_length=1, max_length=257)
    format: Format
    sql: str = Field(min_length=1, max_length=8000)
    limit: int = Field(default=100, ge=1, le=500, strict=True)


class LakeResult(BaseModel):
    catalog: str
    table: str
    format: Format
    sql: str
    columns: list[str]
    rows: list[list[str]]
    limited: bool
    elapsed_ms: int


def binding(conn_id):
    meta = get_meta(conn_id)
    catalog, schema = meta.get("catalog"), meta.get("schema_name")
    if not all(isinstance(v, str) and _NAME.fullmatch(v) for v in (catalog, schema)):
        raise HTTPException(
            422, "Set a simple catalog and schema name on the Trino connection."
        )
    if catalog.lower() == "system" or schema.lower() in {
        "system",
        "information_schema",
    }:
        raise HTTPException(403, "Select a data schema on the Trino connection.")
    return catalog, schema


def catalog_sql(conn_id):
    catalog, schema = binding(conn_id)
    return f"""SELECT c.table_schema, c.table_name, c.column_name, c.data_type
        FROM information_schema.columns c JOIN information_schema.tables t
        ON t.table_catalog=c.table_catalog AND t.table_schema=c.table_schema AND t.table_name=c.table_name
        WHERE c.table_catalog='{catalog}' AND c.table_schema='{schema}' AND t.table_type='BASE TABLE'
        ORDER BY c.table_name, c.ordinal_position LIMIT 20001"""


def verify(db, conn_id, table, kind):
    """Bind the selected format to its native metadata relation, with no history rows read."""
    catalog, pinned = binding(conn_id)
    schema, _, name = table.partition(".")
    if db.dialect != "trino" or schema != pinned or not _NAME.fullmatch(name):
        raise HTTPException(403, "This table is outside the selected Trino schema.")
    if kind == "iceberg":
        suffix, fields = "snapshots", '"snapshot_id", "committed_at"'
    elif kind == "delta":
        suffix, fields = "history", '"version", "operation"'
    else:
        raise HTTPException(422, "Select Delta Lake or Apache Iceberg.")
    sql = f'SELECT {fields} FROM "{catalog}"."{schema}"."{name}${suffix}" LIMIT 0'
    check = db.execute_bounded("__metadata__", sql, 1, internal=True)
    if check.error or len(check.columns) != 2 or check.rows:
        raise HTTPException(
            409,
            "Could not verify the table format. Check metadata access, connector and format.",
        )


# Restrict the editor to a single checked physical table. No functions supplied
# by name, nested statements, catalog hops, storage paths or table functions.
_ALLOWED = frozenset(
    """
    select column identifier table from star alias group order ordered where having
    and or not paren literal boolean null is eq neq gt gte lt lte between in like
    count sum avg min max distinct add sub mul div mod neg limit
""".split()
)


def statement(body, columns):
    if gate_user_sql(body.conn_id, "lakehouse_sql", body.sql) is not None:
        raise HTTPException(422, "The SQL safety gate refused this statement.")
    try:
        parsed = sqlglot.parse(
            body.sql, read="trino", error_level=sqlglot.ErrorLevel.RAISE
        )
    except (sqlglot.errors.SqlglotError, RecursionError):
        raise HTTPException(422, "Check the Trino SELECT syntax.") from None
    if len(parsed) != 1 or not isinstance(parsed[0], exp.Select):
        raise HTTPException(422, "Enter one SELECT statement.")
    query = parsed[0]
    if any(node.key not in _ALLOWED or node.comments for node in query.walk()):
        raise HTTPException(
            422,
            "Use a single-table SELECT with filters, grouping, ordering and basic aggregates.",
        )
    tables = list(query.find_all(exp.Table))
    if len(tables) != 1 or len(list(query.find_all(exp.Select))) != 1:
        raise HTTPException(422, "Read exactly one table.")
    table = tables[0]
    if (
        table.catalog
        or f"{table.db}.{table.name}" != body.table
        or not isinstance(table.this, exp.Identifier)
    ):
        raise HTTPException(
            422, "Use the selected schema.table exactly, without a catalog prefix."
        )
    allowed = {name.casefold() for name in columns}
    aliases = {item.alias.casefold() for item in query.expressions if item.alias}
    if any(
        c.table
        or c.db
        or c.catalog
        or (
            not c.is_star
            and c.name.casefold() not in allowed
            and not (isinstance(c.parent, exp.Ordered) and c.name.casefold() in aliases)
        )
        for c in query.find_all(exp.Column)
    ):
        raise HTTPException(
            422, "Use unqualified column names from the selected table."
        )
    limit = query.args.get("limit")
    if limit:
        n = limit.expression
        if (
            not isinstance(n, exp.Literal)
            or not n.is_int
            or len(n.this) > 18
            or int(n.this) < 1
        ):
            raise HTTPException(422, "Use a positive integer LIMIT.")
    if not limit or int(limit.expression.this) > body.limit:
        query = query.limit(body.limit + 1)
    return query.sql(dialect="trino")
