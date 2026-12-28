"""One private local Iceberg v2 table per root. The caller serializes writers.

SQLite's iceberg_tables.metadata_location is the publication point. Never infer
the head from filenames. A failed commit can leave unreferenced UUID-named files
beside committed files, including on the very first create.
"""

from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from pathlib import Path

_TABLE = "retail.orders"
_DB = "catalog.db"
# Iceberg's Parquet subdirectory within the table root supplied by owned.locked.
_PARQUET_SUBDIR = "data"
_OPERATION = "pramanyx.operation-id"
_CHECKSUM = "pramanyx.rows-sha256"
_PROPERTIES = {"commit.retry.num-retries": "0"}


def _schema():
    from pyiceberg.schema import Schema
    from pyiceberg.types import LongType, NestedField

    return Schema(
        NestedField(1, "id", LongType(), required=True),
        NestedField(2, "amount", LongType(), required=True),
    )


def _checksum(operation, rows):
    # Two valid Parquet files can have identical sizes, schemas and counts.
    # Bind the operation to its logical rows in id order, independent of files.
    payload = json.dumps([operation, rows], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def _unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate Iceberg metadata key")
    return result


def _local_file(directory, uri):
    path = Path(uri.removeprefix("file://"))
    if uri != f"file://{path}" or path.parent != directory or path.resolve() != path:
        raise ValueError("Unexpected Iceberg file location")
    return path


def _load(catalog, directory):
    # SqlCatalog treats a null metadata pointer as NoSuchTableError. Distinguish
    # that from an unpublished create, and check the pointer before opening it.
    with catalog.engine.connect() as connection:
        # A crash can leave SQLite initialized only as far as an empty file.
        if not directory.exists() and not connection.exec_driver_sql(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='iceberg_tables'"
        ).first():
            return None
        entry = connection.exec_driver_sql(
            "SELECT catalog_name, table_namespace, table_name, metadata_location "
            "FROM iceberg_tables"
        ).one_or_none()
    if entry is None:
        return None
    if entry[:3] != (catalog.name, "retail", "orders") or not entry.metadata_location:
        raise ValueError("Invalid Iceberg catalog entry")
    path = _local_file(directory / "metadata", entry.metadata_location)
    metadata = json.loads(path.read_bytes(), object_pairs_hook=_unique_keys)
    main = {"type": "branch", "snapshot-id": metadata["current-snapshot-id"]}
    if (
        metadata["location"] != f"file://{directory}"
        or metadata["properties"] != _PROPERTIES
        or metadata["format-version"] != 2
        or metadata["refs"]["main"] != main
        or metadata["snapshot-log"][-1]["snapshot-id"] != main["snapshot-id"]
        or not metadata.get("table-uuid")  # PyIceberg would generate a new identity
    ):
        raise ValueError("Invalid Iceberg table metadata")

    table = catalog.load_table(_TABLE)
    meta = table.metadata
    if table.metadata_location != entry.metadata_location or not table.current_snapshot():
        raise ValueError("Missing or ambiguous Iceberg head")
    if (
        len(meta.schemas) != 1
        or table.schema() != _schema()
        or not table.spec().is_unpartitioned()
    ):
        raise ValueError("Expected required Iceberg longs id and amount")
    ids = set()
    for snapshot in meta.snapshots:
        operation = snapshot.summary[_OPERATION] if snapshot.summary else None
        if (
            snapshot.snapshot_id in ids
            or not 0 <= snapshot.snapshot_id < 2**63
            or snapshot.schema_id != meta.current_schema_id
            or not isinstance(operation, str)
            or not operation
        ):
            raise ValueError("Invalid or ambiguous Iceberg snapshot metadata")
        ids.add(snapshot.snapshot_id)
    return table


@contextmanager
def _catalog(root, *, create):
    directory = root / "retail" / "orders"
    db = root / _DB
    if (
        db.is_symlink()
        or (directory / _PARQUET_SUBDIR).is_symlink()
        or (directory / "metadata").resolve() != directory / "metadata"
        or any(c in str(root) for c in "?#;\n\r\t")
    ):
        raise ValueError("Unexpected Iceberg root layout")
    if not db.exists() and directory.exists():
        raise ValueError("Missing Iceberg catalog")
    if not db.exists() and not create:
        yield None, None, directory
        return

    from pyiceberg.catalog.sql import SqlCatalog

    with SqlCatalog(
        "local",
        uri=f"sqlite:///{db}",
        warehouse=f"file://{root}",
        init_catalog_tables=str(create and not directory.exists()).lower(),
    ) as catalog:
        yield catalog, _load(catalog, directory), directory


def _snapshot(table, directory, version):
    import pyarrow.parquet as pq

    snapshot = table.current_snapshot()
    if version is not None:
        snapshot = next(
            (s for s in table.metadata.snapshots if str(s.snapshot_id) == version), None
        )
        if snapshot is None:
            raise ValueError("Unknown or expired Iceberg snapshot")

    # This adapter writes whole unpartitioned Parquet files, never row deletes.
    # Check physical fields too, before any reader can promote or project them.
    listing = _local_file(directory / "metadata", snapshot.manifest_list)
    if not listing.name.startswith(f"snap-{snapshot.snapshot_id}-"):
        raise ValueError("Mismatched Iceberg manifest list")
    for manifest in snapshot.manifests(table.io):
        path = _local_file(directory / "metadata", manifest.manifest_path)
        if path.stat().st_size != manifest.manifest_length or (
            manifest.added_files_count and manifest.added_snapshot_id != snapshot.snapshot_id
        ):
            raise ValueError("Invalid Iceberg replacement manifest")
    scan = table.scan(snapshot_id=snapshot.snapshot_id)
    if scan.snapshot() != snapshot:
        raise ValueError("Iceberg scan did not select the requested snapshot")
    files, rows = [], []
    for task in scan.plan_files():
        data = task.file
        path = _local_file(directory / _PARQUET_SUBDIR, data.file_path)
        if task.delete_files or path.stat().st_size != data.file_size_in_bytes:
            raise ValueError("Unexpected Iceberg data file")
        with pq.ParquetFile(path) as parquet:
            if not parquet.schema_arrow.equals(
                table.schema().as_arrow(), check_metadata=True
            ):
                raise ValueError("Wrong Iceberg Parquet schema")
            batch = parquet.read()
        if batch.num_rows != data.record_count or any(c.null_count for c in batch.columns):
            raise ValueError("Invalid Iceberg records")
        files.append(data)
        rows.extend(batch.to_pylist())
    operation = snapshot.summary[_OPERATION]
    rows.sort(key=lambda row: row["id"])
    if (
        snapshot.summary["total-records"] != str(len(rows))
        or snapshot.summary["total-data-files"] != str(len(files))
        or len({row["id"] for row in rows}) != len(rows)
        or snapshot.summary[_CHECKSUM] != _checksum(operation, rows)
    ):
        raise ValueError("Inconsistent Iceberg snapshot")
    return {
        "identity": str(table.metadata.table_uuid),
        "version": str(snapshot.snapshot_id),
        "operation": operation,
        "rows": rows,
    }, files


def read(root: Path, version: str | None = None) -> dict | None:
    """Read the committed head or exactly the supplied decimal snapshot ID."""
    try:
        with _catalog(root.resolve(strict=True), create=False) as (_, table, directory):
            if table is None:
                return None
            return _snapshot(table, directory, version)[0]
    except (ImportError, ValueError):
        raise
    except Exception as exc:
        raise ValueError("Cannot read Iceberg catalog, metadata or data") from exc


def commit(root: Path, operation: str, rows: list[dict], expected: str | None) -> dict:
    """Publish the caller's complete validated rows as one native snapshot."""
    import pyarrow as pa
    from pyiceberg.io.pyarrow import write_file
    from pyiceberg.table import WriteTask

    if not isinstance(operation, str) or not operation:
        raise ValueError("Missing Iceberg operation ID")
    root = root.resolve(strict=True)
    schema = _schema()
    rows = sorted(rows, key=lambda row: row["id"])
    frame = pa.Table.from_pylist(rows, schema=schema.as_arrow())
    summary = {_OPERATION: operation, _CHECKSUM: _checksum(operation, rows)}
    with _catalog(root, create=expected is None) as (catalog, table, directory):
        current = str(table.current_snapshot().snapshot_id) if table else None
        if expected != current:
            raise ValueError("Iceberg version conflict")
        if table is None:
            catalog.create_namespace_if_not_exists("retail")
            with catalog.create_table_transaction(
                _TABLE, schema, location=f"file://{directory}", properties=_PROPERTIES.copy()
            ) as tx:
                tx.append(frame, snapshot_properties=summary)
        else:
            # Transaction.overwrite can publish DELETE and APPEND snapshots.
            # Stage all removals and additions on the same snapshot producer.
            _, files = _snapshot(table, directory, expected)
            with table.transaction() as tx:
                with tx.update_snapshot(snapshot_properties=summary).overwrite() as change:
                    for old in files:
                        change.delete_data_file(old)
                    if rows:
                        task = WriteTask(change.commit_uuid, 0, schema, frame.to_batches())
                        for new in write_file(table.io, table.metadata, iter([task])):
                            change.append_data_file(new)
        return _snapshot(catalog.load_table(_TABLE), directory, None)[0]
