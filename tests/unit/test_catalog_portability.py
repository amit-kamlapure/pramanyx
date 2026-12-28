"""Invented response bodies only. These tests need no catalog clients or connections."""

from copy import deepcopy

import pytest

from pramanyx.intake.catalog_portability import capabilities, parse_catalog


_PRIVATE = "private-sample-value"
_UNITY = {
    "catalog_name": "main", "schema_name": "retail", "name": "Orders",
    "owner": _PRIVATE, "view_definition": _PRIVATE, "properties": {"token": _PRIVATE},
    "columns": [
        {"name": "id", "type_name": "LONG", "type_text": "bigint", "comment": _PRIVATE},
        {"name": "amount", "type_text": "DECIMAL(12, 2)", "type_name": "DECIMAL"},
    ],
}
_GLUE = {
    "DatabaseName": "retail", "Name": "orders", "CatalogId": _PRIVATE,
    "Parameters": {"password": _PRIVATE},
    "StorageDescriptor": {
        "Location": _PRIVATE,
        "Columns": [{"Name": "region", "Type": "varchar(12)", "Comment": _PRIVATE}],
    },
    "PartitionKeys": [{"Name": "day", "Type": "date"}],
}
_UUID = "7c4c759b-c666-4938-9a5b-6070752e05d3"
_FIELD = {"id": 1, "name": "item", "required": True, "type": "long", "doc": _PRIVATE}
_SCHEMA = {"type": "struct", "schema-id": 0, "fields": [_FIELD]}
_METADATA = {
    "format-version": 2, "table-uuid": _UUID, "current-schema-id": 0,
    "schemas": [_SCHEMA, {**_SCHEMA, "schema-id": 1, "fields": [{**_FIELD, "name": "other"}]}],
    "location": _PRIVATE, "properties": {"owner": _PRIVATE},
}
_LIST = {"namespace": ["store", "retail"], "name": "orders"}


@pytest.mark.parametrize("body", [_UNITY, {"tables": [_UNITY]}])
def test_unity_projects_only_names_and_types_without_mutation(body):
    before = deepcopy(body)
    assert parse_catalog("unity", body) == {
        "provider": "unity",
        "tables": [{"identifier": "main.retail.Orders", "columns": [
            {"name": "id", "type": "bigint"}, {"name": "amount", "type": "decimal(12,2)"},
        ]}],
    }
    assert body == before


def test_unity_full_name_and_enum_only():
    body = {"full_name": "main.shop.sales", "columns": [{"name": "id", "type_name": "LONG"}]}
    assert parse_catalog("unity", body)["tables"] == [
        {"identifier": "main.shop.sales", "columns": [{"name": "id", "type": "bigint"}]},
    ]


@pytest.mark.parametrize("body", [{"Table": _GLUE}, {"TableList": [_GLUE]}])
def test_glue_includes_partition_keys_in_order(body):
    body = {**body, "ResponseMetadata": {"HTTPStatusCode": 200, "RequestId": _PRIVATE}}
    assert parse_catalog("glue", body) == {
        "provider": "glue",
        "tables": [{"identifier": "retail.orders", "columns": [
            {"name": "region", "type": "varchar(12)"}, {"name": "day", "type": "date"},
        ]}],
    }


def test_iceberg_listing_never_invents_columns():
    body = {"identifiers": [_LIST, {**_LIST, "name": "returns"}], "next-page-token": None}
    assert parse_catalog("iceberg_rest", body) == {
        "provider": "iceberg_rest",
        "tables": [
            {"identifier": "store.retail.orders", "columns": []},
            {"identifier": "store.retail.returns", "columns": []},
        ],
    }


@pytest.mark.parametrize("reverse", [True, False])
def test_iceberg_load_uses_current_id_even_when_zero(reverse):
    metadata = deepcopy(_METADATA)
    if reverse:
        metadata["schemas"].reverse()
    body = {"metadata": metadata, "metadata-location": _PRIVATE, "config": {"token": _PRIVATE},
            "storage-credentials": [{"prefix": _PRIVATE, "config": {"key": _PRIVATE}}]}
    assert parse_catalog("iceberg_rest", body) == {
        "provider": "iceberg_rest",
        "tables": [{"identifier": _UUID, "columns": [{"name": "item", "type": "long"}]}],
    }


@pytest.mark.parametrize("provider", ["polaris", "nessie", "iceberg", "Unity", _PRIVATE, None, []])
def test_no_aliases_or_provider_echo(provider):
    with pytest.raises(ValueError) as exc:
        parse_catalog(provider, {"identifiers": [_LIST]})
    assert str(exc.value) == "Unsupported sample catalog provider."


@pytest.mark.parametrize(("provider", "body"), [
    ("unity", {"error_code": _PRIVATE, "message": _PRIVATE}),
    ("unity", {**_UNITY, "error_code": _PRIVATE}),
    ("unity", {**_UNITY, "statusCode": 403}),
    ("unity", {"tables": [_UNITY, {**_UNITY, "name": "second", "error": _PRIVATE}]}),
    ("unity", {"tables": [_UNITY], "next_page_token": _PRIVATE}),
    ("glue", {"__type": _PRIVATE, "Message": _PRIVATE}),
    ("glue", {"Table": _GLUE, "Error": {"Code": _PRIVATE}}),
    ("glue", {"Table": _GLUE, "ResponseMetadata": {"HTTPStatusCode": 403}}),
    ("glue", {"Table": {**_GLUE, "Status": {"State": "FAILED", "Error": {"ErrorCode": _PRIVATE}}}}),
    ("glue", {"TableList": [_GLUE], "NextToken": _PRIVATE}),
    ("iceberg_rest", {"error": {"message": _PRIVATE, "code": 403}}),
    ("iceberg_rest", {"metadata": _METADATA, "error": {"message": _PRIVATE}}),
    ("iceberg_rest", {"identifiers": [_LIST], "next-page-token": _PRIVATE}),
    ("unity", {"Table": _GLUE}),
    ("unity", {**_UNITY, "tables": [_UNITY]}),
    ("glue", {"Table": _GLUE, "TableList": [_GLUE]}),
    ("iceberg_rest", {"metadata": _METADATA, "identifiers": [_LIST]}),
])
def test_rejects_error_partial_or_mismatched_envelopes(provider, body):
    with pytest.raises(ValueError) as exc:
        parse_catalog(provider, body)
    assert _PRIVATE not in str(exc.value)


@pytest.mark.parametrize(("provider", "body"), [
    ("unity", None), ("unity", []), ("unity", {}), ("unity", {"tables": []}),
    ("unity", {"tables": [_UNITY, None]}),
    ("unity", {**_UNITY, "columns": []}),
    ("unity", {**_UNITY, "full_name": "main.retail.products"}),
    ("unity", {**_UNITY, "columns": [{"name": "id", "type_name": "INT", "type_text": "string"}]}),
    ("unity", {"tables": [_UNITY, {**_UNITY, "name": "orders"}]}),
    ("glue", {"Table": {**_GLUE, "StorageDescriptor": None}}),
    ("glue", {"Table": {**_GLUE, "PartitionKeys": [{"Name": "REGION", "Type": "string"}]}}),
    ("glue", {"Table": {**_GLUE, "PartitionKeys": [{"Name": "other"}]}}),
    ("iceberg_rest", {"identifiers": [_LIST, _LIST]}),
    ("iceberg_rest", {"identifiers": [{**_LIST, "namespace": "retail"}]}),
    ("iceberg_rest", {"identifiers": [{**_LIST, "namespace": ["a"] * 9}]}),
])
def test_malformed_or_duplicate_metadata_fails_the_whole_sample(provider, body):
    with pytest.raises(ValueError):
        parse_catalog(provider, body)


@pytest.mark.parametrize("change", [
    {"current-schema-id": 99}, {"current-schema-id": False}, {"current-schema-id": "0"},
    {"table-uuid": _PRIVATE}, {"format-version": 9}, {"schemas": [_SCHEMA, _SCHEMA]},
    {"schemas": [_SCHEMA] * 33}, {"schemas": [{**_SCHEMA, "type": "list"}]},
])
def test_no_iceberg_schema_guessing(change):
    with pytest.raises(ValueError):
        parse_catalog("iceberg_rest", {"metadata": {**_METADATA, **change}})


@pytest.mark.parametrize("fields", [
    [{**_FIELD, "required": 1}], [{**_FIELD, "id": True}], [_FIELD, {**_FIELD, "name": "second"}],
    [{**_FIELD, "type": {"type": "list", "element": _PRIVATE}}], [{**_FIELD, "type": "timestamp_ns"}],
])
def test_invalid_iceberg_fields(fields):
    metadata = {**_METADATA, "schemas": [{**_SCHEMA, "fields": fields}]}
    with pytest.raises(ValueError):
        parse_catalog("iceberg_rest", {"metadata": metadata})


@pytest.mark.parametrize("name", [None, {}, 5, "", "a.b", "x\n", " name", "x" * 129, "a/b", "<b>", "a@b"])
def test_identifier_is_rejected_instead_of_rewritten(name):
    with pytest.raises(ValueError):
        parse_catalog("unity", {**_UNITY, "name": name})
    with pytest.raises(ValueError):
        parse_catalog("glue", {"Table": {**_GLUE, "PartitionKeys": [{"Name": name, "Type": "date"}]}})


@pytest.mark.parametrize("kind", [
    None, [], _PRIVATE, "varchar(0)", "decimal(39,2)", "decimal(4,5)", "int\n", "int /* private-sample-value */",
])
def test_untrusted_types_are_never_passed_through(kind):
    with pytest.raises(ValueError) as exc:
        parse_catalog("unity", {**_UNITY, "columns": [{"name": "id", "type_text": kind}]})
    assert _PRIVATE not in str(exc.value)


def test_table_and_column_boundaries_never_truncate():
    tables = [{**_UNITY, "name": f"t{i}"} for i in range(101)]
    assert len(parse_catalog("unity", {"tables": tables[:-1]})["tables"]) == 100
    with pytest.raises(ValueError, match="limits"):
        parse_catalog("unity", {"tables": tables})
    fields = [{"name": f"c{i}", "type_text": "int"} for i in range(257)]
    assert len(parse_catalog("unity", {**_UNITY, "columns": fields[:-1]})["tables"][0]["columns"]) == 256
    with pytest.raises(ValueError, match="limits"):
        parse_catalog("unity", {**_UNITY, "columns": fields})


def test_discarded_metadata_is_bounded_and_must_be_json():
    cycle = []
    cycle.append(cycle)
    for extra in (cycle, [None] * 16_384, "é" * 131_072, 2**65, float("nan"), object(), {1: "key"}, "\ud800"):
        with pytest.raises(ValueError):
            parse_catalog("unity", {**_UNITY, "extra": extra})


def test_matrix_is_independent_and_never_certifies_providers():
    rows = capabilities()
    by_name = {row["adapter"]: row for row in rows}
    assert len(rows) == len(by_name) == 7
    for row in rows:
        assert set(row) == {"adapter", "discovery", "reads", "snapshots", "writes", "policy"}
        assert all(isinstance(v, str) and v for v in row.values())
        assert row["writes"] == "Disabled"
        assert row["snapshots"] == "Unverified"
    for engine in ("DuckDB", "PostgreSQL"):
        assert by_name[engine]["policy"] == "Pramanyx when configured"
    for adapter in ("Unity Catalog", "AWS Glue", "Iceberg REST", "Polaris", "Nessie"):
        row = by_name[adapter]
        assert row["discovery"] == ("Unverified" if adapter in ("Polaris", "Nessie") else "Sample parsing only")
        assert row["reads"] == row["policy"] == "Unverified"
    rows[-1]["reads"] = "changed"
    assert capabilities()[-1]["reads"] == "Unverified"
