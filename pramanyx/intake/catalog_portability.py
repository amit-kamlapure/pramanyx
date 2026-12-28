"""Offline catalog sample projection. See docs/CATALOG_PORTABILITY.md for the supported subset."""

import math
import re

_PROVIDERS = ("unity", "glue", "iceberg_rest")
_MAX_TABLES = 100
_MAX_COLUMNS = 256
_INVALID = "Invalid or unsupported catalog metadata."
_LIMIT = "Catalog sample exceeds the supported limits."
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")
_UUID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
_COMMON = {"boolean", "int", "float", "double", "date", "timestamp", "string", "binary"}
_HIVE = _COMMON | {"tinyint", "smallint", "bigint"}
_TYPES = {
    "unity": _HIVE | {"timestamp_ntz", "variant"},
    "glue": _HIVE,
    "iceberg_rest": _COMMON | {"long", "time", "timestamptz", "uuid", "timestamp_ns", "timestamptz_ns"},
}
_UNITY_ALIASES = {"long": "bigint", "short": "smallint", "byte": "tinyint", "integer": "int"}


def capabilities() -> list[dict[str, str]]:
    """Describe the C2 paths only. These labels confer no authority."""
    rows = [
        dict(adapter=engine, discovery="Local schema", reads="Local query",
             snapshots="Unverified", writes="Disabled", policy="Pramanyx when configured")
        for engine in ("DuckDB", "PostgreSQL")
    ]
    samples = ("Unity Catalog", "AWS Glue", "Iceberg REST")
    for adapter in (*samples, "Polaris", "Nessie"):
        discovery = "Sample parsing only" if adapter in samples else "Unverified"
        rows.append(dict(adapter=adapter, discovery=discovery, reads="Unverified",
                         snapshots="Unverified", writes="Disabled", policy="Unverified"))
    return rows


def _check_budget(payload: dict) -> None:
    """Bound even discarded metadata. Avoid serializing a potentially huge or cyclic input."""
    remaining_nodes = 16_384
    remaining_bytes = 256 * 1024

    def visit(value, depth: int) -> None:
        nonlocal remaining_nodes, remaining_bytes
        remaining_nodes -= 1
        if remaining_nodes < 0 or depth > 16:
            raise ValueError(_LIMIT)
        if type(value) is dict:
            for key, item in value.items():
                if type(key) is not str:
                    raise ValueError(_INVALID)
                visit(key, depth + 1)
                visit(item, depth + 1)
        elif type(value) is list:
            for item in value:
                visit(item, depth + 1)
        elif type(value) is str:
            if len(value) > remaining_bytes:
                raise ValueError(_LIMIT)
            if re.search(r"[\ud800-\udfff]", value):
                raise ValueError(_INVALID)
            remaining_bytes -= len(value.encode("utf-8"))
            if remaining_bytes < 0:
                raise ValueError(_LIMIT)
        elif type(value) is int:
            if value.bit_length() > 64:
                raise ValueError(_LIMIT)
        elif type(value) is float:
            if not math.isfinite(value):
                raise ValueError(_INVALID)
        elif value is not None and type(value) is not bool:
            raise ValueError(_INVALID)

    visit(payload, 0)


def _object(value) -> dict:
    if type(value) is not dict:
        raise ValueError(_INVALID)
    for key in value:
        if key.lower() in {"error", "errors", "error_code", "errorcode", "error_message",
                           "errormessage", "__type", "message", "exception", "code"}:
            raise ValueError("Catalog response contains an error.")
    return value


def _array(value, limit: int, *, allow_empty: bool = False) -> list:
    if type(value) is not list or (not value and not allow_empty):
        raise ValueError(_INVALID)
    if len(value) > limit:
        raise ValueError(_LIMIT)
    return value


def _name(value) -> str:
    if type(value) is not str or not _NAME.fullmatch(value):
        raise ValueError(_INVALID)
    return value


def _type(provider: str, raw) -> str:
    # Never forward arbitrary type text, which can contain expressions or comments.
    if type(raw) is not str or len(raw) > 64 or not raw.isascii():
        raise ValueError(_INVALID)
    kind = raw.lower()
    if provider == "unity":
        kind = _UNITY_ALIASES.get(kind, kind)
    if kind in _TYPES[provider]:
        return kind
    decimal = re.fullmatch(r"decimal\(([1-9][0-9]?), *(0|[1-9][0-9]?)\)", kind)
    if decimal and int(decimal[2]) <= int(decimal[1]) <= 38:
        return f"decimal({decimal[1]},{decimal[2]})"
    if provider == "iceberg_rest":
        if re.fullmatch(r"fixed\[[1-9][0-9]{0,8}\]", kind):
            return kind
    else:
        sized = re.fullmatch(r"(var)?char\(([1-9][0-9]{0,4})\)", kind)
        if sized and int(sized[2]) <= (65535 if sized[1] else 255):
            return kind
    raise ValueError("Unsupported catalog column type.")


def _unity_type(column: dict) -> str:
    if "type_text" not in column:
        return _type("unity", column.get("type_name"))
    kind = _type("unity", column["type_text"])
    if "type_name" in column:
        declared = _name(column["type_name"]).lower()
        base = kind.partition("(")[0]
        if _UNITY_ALIASES.get(declared, declared) != base:
            raise ValueError(_INVALID)
    return kind


def _iceberg_id(value, minimum: int) -> int:
    if type(value) is not int or not minimum <= value <= 2**31 - 1:
        raise ValueError(_INVALID)
    return value


def _columns(provider: str, fields: list) -> list[dict[str, str]]:
    columns = []
    names = set()
    ids = set()
    for item in _array(fields, _MAX_COLUMNS):
        field = _object(item)
        name = _name(field.get("Name" if provider == "glue" else "name"))
        if name.lower() in names:
            raise ValueError("Duplicate catalog column.")
        names.add(name.lower())
        if provider == "unity":
            kind = _unity_type(field)
        elif provider == "glue":
            kind = _type(provider, field.get("Type"))
        else:
            field_id = _iceberg_id(field.get("id"), 1)
            if field_id in ids or type(field.get("required")) is not bool:
                raise ValueError(_INVALID)
            ids.add(field_id)
            kind = _type(provider, field.get("type"))
        columns.append({"name": name, "type": kind})
    return columns


def _unity(table: dict) -> dict:
    keys = ("catalog_name", "schema_name", "name")
    if "full_name" in table:
        full = table["full_name"]
        if type(full) is not str or full.count(".") != 2:
            raise ValueError(_INVALID)
        parts = full.split(".")
        for key, part in zip(keys, parts):
            if table.get(key, part) != part:
                raise ValueError(_INVALID)
    else:
        parts = [table.get(key) for key in keys]
    identifier = ".".join(_name(part) for part in parts)
    return {"identifier": identifier, "columns": _columns("unity", table.get("columns"))}


def _glue(table: dict) -> dict:
    if "Status" in table and _object(table["Status"]).get("State") != "SUCCESS":
        raise ValueError("Glue table change is incomplete or failed.")
    identifier = _name(table.get("DatabaseName")) + "." + _name(table.get("Name"))
    descriptor = _object(table.get("StorageDescriptor"))
    fields = _array(descriptor.get("Columns"), _MAX_COLUMNS)
    partitions = _array(table.get("PartitionKeys", []), _MAX_COLUMNS, allow_empty=True)
    return {"identifier": identifier, "columns": _columns("glue", fields + partitions)}


def _iceberg_identifier(table: dict) -> dict:
    namespace = _array(table.get("namespace"), 8)
    parts = [_name(part) for part in namespace] + [_name(table.get("name"))]
    return {"identifier": ".".join(parts), "columns": []}


def _iceberg_load(metadata: dict) -> dict:
    # LoadTableResult has no request path. Never infer a name from a storage location.
    version = metadata.get("format-version")
    uuid = metadata.get("table-uuid")
    if type(version) is not int or version not in (2, 3) or type(uuid) is not str or not _UUID.fullmatch(uuid):
        raise ValueError(_INVALID)
    current = _iceberg_id(metadata.get("current-schema-id"), 0)
    seen = set()
    columns = None
    for item in _array(metadata.get("schemas"), 32):
        schema = _object(item)
        number = _iceberg_id(schema.get("schema-id"), 0)
        if number in seen or schema.get("type") != "struct":
            raise ValueError(_INVALID)
        seen.add(number)
        fields = _columns("iceberg_rest", schema.get("fields"))
        if version == 2 and any(field["type"] in {"timestamp_ns", "timestamptz_ns"} for field in fields):
            raise ValueError(_INVALID)
        if number == current:
            columns = fields
    if columns is None:
        raise ValueError("Current Iceberg schema is missing.")
    return {"identifier": uuid.lower(), "columns": columns}


def parse_catalog(provider: str, payload: dict) -> dict:
    """Project one complete sample or fail with a safe, input-independent message."""
    if type(provider) is not str or provider not in _PROVIDERS:
        raise ValueError("Unsupported sample catalog provider.")
    _check_budget(payload)
    root = _object(payload)
    for key in ("next_page_token", "NextToken", "next-page-token"):
        if root.get(key) not in (None, ""):
            raise ValueError("Incomplete catalog sample. Pagination is unsupported.")
    response = _object(root.get("ResponseMetadata", {}))
    statuses = [response.get("HTTPStatusCode", 200)]
    statuses.extend(root[key] for key in ("status", "status_code", "statusCode", "HTTPStatusCode") if key in root)
    for status in statuses:
        if type(status) is not int or status != 200:
            raise ValueError("Catalog response indicates failure.")

    # Reject mixed envelopes instead of silently choosing a branch.
    markers = root.keys() & {"tables", "columns", "Table", "TableList", "identifiers", "metadata"}
    if provider == "unity" and markers == {"columns"}:
        tables = [_unity(root)]
    elif provider == "unity" and markers == {"tables"}:
        tables = [_unity(_object(t)) for t in _array(root["tables"], _MAX_TABLES)]
    elif provider == "glue" and markers == {"Table"}:
        tables = [_glue(_object(root["Table"]))]
    elif provider == "glue" and markers == {"TableList"}:
        tables = [_glue(_object(t)) for t in _array(root["TableList"], _MAX_TABLES)]
    elif provider == "iceberg_rest" and markers == {"identifiers"}:
        tables = [_iceberg_identifier(_object(t)) for t in _array(root["identifiers"], _MAX_TABLES)]
    elif provider == "iceberg_rest" and markers == {"metadata"}:
        tables = [_iceberg_load(_object(root["metadata"]))]
    else:
        raise ValueError(_INVALID)
    if len({table["identifier"].lower() for table in tables}) != len(tables):
        raise ValueError("Duplicate catalog table.")
    return {"provider": provider, "tables": tables}
