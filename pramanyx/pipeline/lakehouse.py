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
    # JSON numbers cannot preserve all 64 bits of an Iceberg snapshot ID in a browser.
    version: str | None = Field(
        default=None, strict=True, pattern=r"^(0|[1-9][0-9]{0,18})$"
    )
    limit: int = Field(default=100, ge=1, le=500, strict=True)


class LakeResult(BaseModel):
    catalog: str
    version: str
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
        FROM INFORMATION_SCHEMA.COLUMNS c JOIN INFORMATION_SCHEMA.TABLES t
        ON t.table_catalog=c.table_catalog AND t.table_schema=c.table_schema AND t.table_name=c.table_name
        WHERE c.table_catalog='{catalog}' AND c.table_schema='{schema}' AND t.table_type='BASE TABLE'
        ORDER BY c.table_name, c.ordinal_position LIMIT 20001"""


def _relation(db, conn_id, table, suffix):
    catalog, pinned = binding(conn_id)
    schema, _, name = table.partition(".")
    if db.dialect != "trino" or schema != pinned or not _NAME.fullmatch(name):
        raise HTTPException(403, "This table is outside the selected Trino schema.")
    return f'"{catalog}"."{schema}"."{name}${suffix}"'


def verify(db, conn_id, table, kind):
    """Format-only discovery for incremental pipelines."""
    if kind == "iceberg":
        suffix, fields = "snapshots", '"snapshot_id", "committed_at"'
    elif kind == "delta":
        suffix, fields = "history", '"version", "operation"'
    else:
        raise HTTPException(422, "Select Delta Lake or Apache Iceberg.")
    relation = _relation(db, conn_id, table, suffix)
    sql = f"SELECT {fields} FROM {relation} LIMIT 0"
    check = db.execute_bounded("__metadata__", sql, 1, internal=True)
    if check.error or len(check.columns) != 2 or check.rows:
        raise HTTPException(
            409,
            "Could not verify the table format. Check metadata access, connector and format.",
        )


def _number(value):
    if (
        not isinstance(value, str)
        or not re.fullmatch(r"0|[1-9][0-9]{0,18}", value)
        or int(value) > 2**63 - 1
    ):
        raise HTTPException(422, "Use a non-negative integer version or snapshot ID.")
    return value


def _resolve(db, body, requested):
    """Resolve before execution. A commit between these two reads must not change the result."""
    suffix = "snapshots" if requested is not None else "refs"
    if body.format == "delta":
        suffix = "history"
    # A second row distinguishes a past Delta version from the current head.
    limit = 2 if body.format == "delta" and requested is not None else 1
    relation = _relation(db, body.conn_id, body.table, suffix)
    if body.format == "delta":
        where = (
            f"WHERE version >= {_number(requested)} ORDER BY version ASC"
            if requested is not None
            else "ORDER BY version DESC"
        )
        probe = f"SELECT version FROM {relation} {where} LIMIT {limit}"
    elif requested is not None:
        probe = f"SELECT snapshot_id FROM {relation} WHERE snapshot_id = {_number(requested)} LIMIT 1"
    else:
        # A newer snapshot can belong to a branch, or have been rolled back.
        probe = f"""SELECT snapshot_id FROM {relation} WHERE name = 'main' AND type = 'BRANCH' LIMIT 1"""
    result = db.execute_bounded("__metadata__", probe, limit, internal=True)
    if (
        result.error
        or result.caveats
        or len(result.rows) > limit
        or len(result.columns) != 1
        or result.row_count != len(result.rows)
    ):
        raise HTTPException(
            409, "Cannot verify the version. Check the format and metadata access."
        )
    if not result.rows:
        raise HTTPException(
            410,
            "Version unavailable. It may have expired or never existed. No other version was read.",
        )
    try:
        [raw] = result.rows[0]
        version = _number(str(raw))
        if len(result.rows) == 2:
            [later] = result.rows[1]
            if int(_number(str(later))) <= int(version):
                raise ValueError
    except (HTTPException, ValueError, TypeError):
        raise HTTPException(409, "The source returned an invalid version.") from None
    if requested is not None and version != requested:
        raise HTTPException(
            410,
            "Version unavailable. The source did not confirm the requested version.",
        )
    return version, len(result.rows) == 2


def _check_delta_files(db, body, columns, version):
    """The transaction log can answer COUNT(*) even after VACUUM removes the files."""
    parts = _relation(db, body.conn_id, body.table, "partitions")
    # Trino exposes non-partition fields in the data row. A partition key
    # or hidden metadata column can be answered entirely from the log.
    fields = db.execute_bounded(
        "__metadata__", f"SELECT (p.data).* FROM {parts} AS p LIMIT 0", 1, internal=True
    )
    witness = next(
        (name for name in fields.columns if name in columns and _NAME.fullmatch(name)),
        None,
    )
    if fields.error or fields.rows or fields.row_count or fields.caveats or not witness:
        raise HTTPException(
            409,
            "Version unavailable. Could not identify a readable data column to check file retention.",
        )
    schema, table = body.table.split(".")
    sql = (
        f'SELECT count_if("{witness}" IS NULL) >= 0 AS readable FROM '
        f'"{schema}"."{table}" FOR VERSION AS OF {_number(version)}'
    )
    # This reads physical data. Use the same governed path as the submitted
    # query, never the internal metadata exemption. Only a boolean comes back.
    check = db.execute_bounded("lakehouse_retention", sql, 1)
    if (
        check.error
        or check.caveats
        or check.row_count != 1
        or len(check.rows) != 1
        or len(check.rows[0]) != 1
        or str(check.rows[0][0]).lower() != "true"
    ):
        raise HTTPException(
            409,
            "Version unavailable. Could not read retained Delta files under current access. No newer data was substituted.",
        )


# Restrict the editor to a single checked physical table. No functions supplied
# by name, nested statements, catalog hops, storage paths or table functions.
_ALLOWED = frozenset(
    [
        "select",
        "column",
        "identifier",
        "table",
        "version",
        "from",
        "star",
        "alias",
        "group",
        "order",
        "ordered",
        "where",
        "having",
        "and",
        "or",
        "not",
        "paren",
        "literal",
        "boolean",
        "null",
        "is",
        "eq",
        "neq",
        "gt",
        "gte",
        "lt",
        "lte",
        "between",
        "in",
        "like",
        "count",
        "sum",
        "avg",
        "min",
        "max",
        "distinct",
        "add",
        "sub",
        "mul",
        "div",
        "mod",
        "neg",
        "limit",
    ]
)


def _validated(body, columns):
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
    requested = body.version
    clause = table.args.get("version")
    if clause is not None:
        literal = clause.expression
        if (
            clause.this != "VERSION"
            or clause.args.get("kind") != "AS OF"
            or not isinstance(literal, exp.Literal)
            or literal.is_string
        ):
            raise HTTPException(422, "Use FOR VERSION AS OF followed by a numeric ID.")
        inline = _number(literal.this)
        if requested is not None and requested != inline:
            raise HTTPException(422, "The version field and the SQL clause must agree.")
        requested = inline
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
    return query, requested


def statement(body, columns):
    """Validate authored SQL without resolving a remote version."""
    return _validated(body, columns)[0].sql(dialect="trino")


def bound_statement(db, body, columns):
    query, requested = _validated(body, columns)
    version, historical_delta = _resolve(db, body, requested)
    if historical_delta:
        _check_delta_files(db, body, columns, version)
    # A historical wildcard must never silently reintroduce a dropped field.
    # Only expose columns still present in the current authorized catalog.
    if any(isinstance(item, exp.Star) for item in query.expressions):
        if not columns:
            raise HTTPException(409, "The current column list is unavailable.")
        projection = []
        for item in query.expressions:
            if isinstance(item, exp.Star):
                projection.extend(exp.column(name, quoted=True) for name in columns)
            else:
                projection.append(item)
        query.set("expressions", projection)
    query.find(exp.Table).set(
        "version",
        exp.Version(
            this="VERSION", kind="AS OF", expression=exp.Literal.number(version)
        ),
    )
    return query.sql(dialect="trino"), version
