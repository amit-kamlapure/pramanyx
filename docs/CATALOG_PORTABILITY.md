# C2 catalog samples

`pramanyx.intake.catalog_portability.parse_catalog(provider, payload)` accepts one decoded JSON object.
Use invented samples only. It performs no I/O, grants no access and stores nothing.

| Provider key | Accepted response | Returned identifier |
| --- | --- | --- |
| `unity` | [Get a table](https://docs.databricks.com/api/workspace/tables/get) or [List tables](https://docs.databricks.com/api/workspace/tables/list) with `tables`. Each table needs `columns` and either `full_name` or consistent name components. | `catalog.schema.table` |
| `glue` | [GetTable](https://docs.aws.amazon.com/glue/latest/webapi/API_GetTable.html) under `Table` or [GetTables](https://docs.aws.amazon.com/glue/latest/webapi/API_GetTables.html) under `TableList`. `StorageDescriptor.Columns` precede any `PartitionKeys`. | `DatabaseName.Name` within one catalog |
| `iceberg_rest` | [REST ListTablesResponse](https://github.com/apache/iceberg/blob/main/open-api/rest-catalog-open-api.yaml) with `identifiers`. An empty `columns` array means the listing supplies no schema. | Dotted namespace and name |
| `iceberg_rest` | [REST LoadTableResult](https://github.com/apache/iceberg/blob/main/open-api/rest-catalog-open-api.yaml) with v2 or v3 `metadata`. Exactly one struct in `schemas` must match `current-schema-id`. Every field needs a positive integer ID, boolean `required`, name and scalar type. | Lowercase `table-uuid`. The response omits the requested table path. |

For example, `parse_catalog("glue", {"Table": {"DatabaseName": "shop", "Name": "orders", "StorageDescriptor": {"Columns": [{"Name": "id", "Type": "bigint"}]}}})` returns

```json
{
  "provider": "glue",
  "tables": [
    {"identifier": "shop.orders", "columns": [{"name": "id", "type": "bigint"}]}
  ]
}
```

Order and name casing are preserved. Treat identifiers as display metadata scoped to the source.
Never interpolate them into SQL or use them as proof of identity or permission. Locations, configuration,
credentials, grants, comments, SQL and arbitrary properties are discarded. Only supply names safe to display.

## Validation

Malformed, unsupported, empty, paginated, mixed or error responses raise `ValueError` with a fixed message.
One invalid entry rejects the entire sample. No truncation, partial results or provider error text.
The caller must bound the request before decoding and check transport failures separately.

- At most 100 tables, 256 columns per schema including partition keys, 32 Iceberg schemas and 8 Iceberg namespace components.
- Each name component matches `[A-Za-z_][A-Za-z0-9_]{0,127}`. Duplicate table or column names within their scope fail case-insensitively.
- The decoded tree, including ignored fields, allows 16 levels below the root, 16,384 nodes counting keys, 256 KiB of UTF-8 strings including keys, finite floats and integers up to 64 bits in magnitude.
- Type text is limited to 64 ASCII characters. Output uses lowercase scalar names and normalized `decimal(p,s)` with `0 <= s <= p <= 38` and positive precision. Unity uses `type_text` or a compatible `type_name` (e.g. `LONG` becomes `bigint`). Unity and Glue accept bounded `char(n)` and `varchar(n)`. Iceberg also accepts `fixed[n]`. Nested and unknown types fail, including in historical schemas.

## Capability matrix

`capabilities()` returns fresh rows with string fields `adapter`, `discovery`, `reads`, `snapshots`, `writes` and `policy`.
DuckDB and PostgreSQL describe the [existing local query paths](../pramanyx/db/connection.py) with configured Pramanyx policies.
Unity Catalog, AWS Glue and Iceberg REST cover sample parsing only. Polaris and Nessie each remain unverified.
No provider is certified. Live discovery, synchronization and effective permissions require separate verification.
Writes are disabled in this slice. The matrix is informational and must never authorize an operation.
