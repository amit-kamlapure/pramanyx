"""Single-writer Delta snapshots for the caller's private local orders table.

The caller holds the lock and supplies the complete replacement, even for an
append. Other Delta readers can open root/orders directly. Keep the original
transaction JSON and Parquet files for as long as a version must be readable.
"""

import hashlib
import json
import re
from pathlib import Path

_OPERATION = "pramanyxOperationId"
_CHECKSUM = "pramanyxSnapshotSha256"


def _schema():
    import pyarrow as pa

    return pa.schema([pa.field(name, pa.int64(), nullable=False) for name in ("id", "amount")])


def _ordered(rows: list[dict]) -> list[dict]:
    ids = set()
    for row in rows:
        if not isinstance(row, dict) or row.keys() != {"id", "amount"}:
            raise ValueError("Expected exactly id and amount")
        if any(type(n) is not int or not -(2**63) <= n < 2**63 for n in row.values()):
            raise ValueError("Expected non-null signed 64-bit integers")
        if row["id"] in ids:
            raise ValueError("Duplicate order id")
        ids.add(row["id"])
    return sorted(rows, key=lambda row: row["id"])


def _checksum(version: str, operation: str, rows: list[dict]) -> str:
    # Detect even a readable replacement file with different values.
    payload = json.dumps([version, operation, rows], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate key in Delta transaction")
        result[key] = value
    return result


def _commit_info(log: Path) -> dict:
    # In delta-rs 1.7 history(1) can label the newest operation with a
    # historical table's version. Read only that version's native actions.
    metadata = {}
    with log.open(encoding="utf-8") as stream:
        for line in stream:
            action = json.loads(line, object_pairs_hook=_unique_keys)
            if not isinstance(action, dict) or len(action) != 1:
                raise ValueError("Invalid Delta action")
            name, value = next(iter(action.items()))
            if name in ("commitInfo", "metaData", "protocol"):
                if name in metadata or not isinstance(value, dict):
                    raise ValueError("Ambiguous Delta commit metadata")
                metadata[name] = value
    info = metadata.get("commitInfo", {})
    if not isinstance(info.get(_OPERATION), str) or not info[_OPERATION].strip():
        raise ValueError("Missing Delta operation ID")
    return info


def read(root: Path, version: str | None = None) -> dict | None:
    """Read the latest or an exact native version. Only an absent table returns None."""
    path = root / "orders"
    try:
        if not any(path.iterdir()):
            return None
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ValueError("Invalid Delta table directory") from exc

    import pyarrow as pa
    from deltalake import DeltaTable
    from deltalake.exceptions import DeltaError

    logs = path / "_delta_log"
    requested = None
    if version is not None:
        if not isinstance(version, str) or not re.fullmatch(r"0|[1-9][0-9]{0,18}", version):
            raise ValueError("Invalid Delta version")
        requested = int(version)
        if requested >= 2**63 or not (logs / f"{requested:020d}.json").is_file():
            raise ValueError("Delta version unavailable")

    try:
        table = DeltaTable(path, version=requested)
        number = table.version()
        if requested is not None and number != requested:
            raise ValueError("Delta version mismatch")
        metadata = table.metadata()
        if not metadata.id.strip() or metadata.partition_columns:
            raise ValueError("Invalid Delta orders metadata")
        if pa.schema(table.schema().to_arrow()) != _schema():
            raise ValueError("Invalid Delta orders schema")
        info = _commit_info(logs / f"{number:020d}.json")
        data = table.to_pyarrow_table(engine="datafusion")
        rows = _ordered(data.to_pylist())
    except (DeltaError, pa.ArrowException, OSError) as exc:
        raise ValueError("Unavailable or corrupt Delta snapshot") from exc

    operation = info[_OPERATION]
    if info.get(_CHECKSUM) != _checksum(str(number), operation, rows):
        raise ValueError("Delta snapshot checksum mismatch")
    return {"identity": metadata.id, "version": str(number), "operation": operation, "rows": rows}


def commit(root: Path, operation: str, rows: list[dict], expected: str | None) -> dict:
    """Create at None or replace the exact current version in one Delta transaction."""
    import pyarrow as pa
    from deltalake import CommitProperties, PostCommitHookProperties, write_deltalake

    if not isinstance(operation, str) or not operation.strip():
        raise ValueError("Missing Delta operation ID")
    current = read(root)
    if expected != (current["version"] if current else None):
        raise ValueError("Delta version conflict")

    ordered = _ordered(rows)
    version = "0" if expected is None else str(int(expected) + 1)
    write_deltalake(
        root / "orders",
        pa.Table.from_pylist(ordered, schema=_schema()),
        mode="error" if expected is None else "overwrite",
        commit_properties=CommitProperties(
            custom_metadata={_OPERATION: operation, _CHECKSUM: _checksum(version, operation, ordered)},
            max_commit_retries=0,
        ),
        post_commithook_properties=PostCommitHookProperties(cleanup_expired_logs=False),
    )
    result = read(root, version)
    if result is None or result["operation"] != operation:
        raise ValueError("Could not verify Delta commit")
    return result
