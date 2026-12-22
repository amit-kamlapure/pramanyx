"""Developer SDK for declarative, read-only Business Fabric connectors.

Create a ConnectorManifest (or adapt a template from releases()), distribute
its .model_dump_json(indent=2) and import it under Integrations → Marketplace.
The binding, record id and consent belong to the installer. No Python, secrets,
SQL, network locations or credentials are accepted in the document.

A release requests one mapping. Upgrades can verify the same mapping or add
one field on the same record. Earlier grants stay in that private review
until withdrawal. Use a new installation to change the source or record.
"""

import hashlib
import json
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

_IDENTIFIER = r"^[A-Za-z_][A-Za-z_0-9]*$"


class ConnectorManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    sdk: Literal["fabric/1"] = "fabric/1"
    package: str = Field(pattern=r"^[a-z][a-z0-9-]{1,49}$")
    version: int = Field(ge=1, le=999999)
    engine: Literal["duckdb", "sqlite", "local_upload", "postgres"]
    table: str = Field(pattern=r"^[a-zA-Z_]\w*\.[a-zA-Z_]\w*$", max_length=200)
    key: str = Field(pattern=_IDENTIFIER, max_length=80)
    column: str = Field(pattern=_IDENTIFIER, max_length=80)
    object_type: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9 -]{0,49}$")
    field: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9 -]{0,79}$")
    read: Literal["single-record"] = "single-record"
    listen: Literal["open-review-30s"] = "open-review-30s"
    map: Literal["reviewed"] = "reviewed"
    act: Literal["none"] = "none"
    verify: Literal["reread"] = "reread"

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if not self.table.isascii() or (
            self.engine == "sqlite" and not self.table.startswith("main.")
        ):
            raise ValueError(
                "Use schema.table with ASCII identifiers and main for SQLite."
            )
        if self.key.lower() == self.column.lower():
            raise ValueError("Choose a field distinct from the record key.")
        if (
            self.field != self.field.strip()
            or self.object_type != self.object_type.strip()
        ):
            raise ValueError("Remove trailing spaces from labels.")
        return self

    @property
    def fingerprint(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()

    def check_upgrade(self, previous: list[Self]) -> None:
        last = previous[-1]
        if self.version <= last.version:
            raise ValueError("Choose a newer release.")
        for attr in ("package", "engine", "table", "key", "object_type"):
            if getattr(self, attr) != getattr(last, attr):
                raise ValueError(
                    "A different package, source or object requires a new installation."
                )
        for old in previous:
            if old.field.casefold() == self.field.casefold() and (
                old.field,
                old.column,
            ) != (self.field, self.column):
                raise ValueError("A release cannot redefine an approved field.")


def unique_json_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("Duplicate manifest property.")
        obj[key] = value
    return obj


def parse_manifest(document: str) -> ConnectorManifest:
    """Accept the same JSON as the Marketplace inspector, including its size limit."""
    if len(document) > 8192:
        raise ValueError("Manifest exceeds 8192 characters.")
    try:
        raw = json.loads(document, object_pairs_hook=unique_json_object)
    except (json.JSONDecodeError, RecursionError):
        raise ValueError("Enter one JSON manifest.") from None
    return ConnectorManifest.model_validate(raw)


def releases() -> list[ConnectorManifest]:
    return [
        ConnectorManifest(
            package=package,
            version=version,
            engine=engine,
            table=table,
            key=key,
            column=column,
            object_type="Customer",
            field=field,
        )
        for package, engine, table, key, mappings in (
            (
                "northwind-customers",
                "sqlite",
                "main.Customers",
                "CustomerID",
                [("Country", "Country"), ("City", "City")],
            ),
            (
                "thelook-shoppers",
                "duckdb",
                "thelook.users",
                "id",
                [("country", "Country"), ("created_at", "Joined")],
            ),
        )
        for version, (column, field) in enumerate(mappings, 1)
    ]


def propose(engine: str, table: str, columns: list[str], subject: str, field: str):
    """Local schema planner. Resolve exact business terms, never guess between ties."""
    import re

    def term(label):
        return re.sub("[ _-]", "", label.lower())

    def find(candidates):
        for candidate in candidates:
            matches = [col for col in columns if term(col) == candidate]
            if len(matches) > 1:
                raise ValueError("Ambiguous column names. Review the schema.")
            if matches:
                return matches[0]
        raise ValueError("No visible match. Check the field name and table ID column.")

    entity = term(table.split(".")[-1]).removesuffix("s")
    key = find(["id", entity + "id", term(subject) + "id"])
    column = find([term(field), entity + term(field)])
    slug = hashlib.sha256(
        json.dumps([engine, table, key, column, subject, field]).encode()
    ).hexdigest()[:16]
    return ConnectorManifest(
        package="generated-" + slug,
        version=1,
        engine=engine,
        table=table,
        key=key,
        column=column,
        object_type=subject,
        field=field,
    )


# A fixed interpreter for a closed data format. Never execute an imported program.
# Only the two projected readings cross stdin. No DSN, handles, env or platform modules.
_ISOLATED_CHECK = """
import json, sys
first, second, table, key, column, field = json.load(sys.stdin)
def mapped(event):
    if (event["table"], event["key"], event["column"]) != (table, key, column):
        return {}
    return {field: event["value"]}
print(json.dumps([
    first["schema"] == second["schema"] and "missing" not in first["schema"].split(" / "),
    bool(mapped(first).get(field)) and mapped(first) == mapped(second)
    and not mapped(dict(first, column=key)),
    first["record"] == second["record"] and first["signature"] == second["signature"],
]))
"""


def test_mapping(manifest: ConnectorManifest, first: dict, second: dict):
    import subprocess
    import sys
    import tempfile

    def reading(event):
        return dict(
            schema=event["schema"],
            value=event["value"],
            table=event["source"]["table"],
            key=event["source"]["key"],
            column=event["source"]["measure"],
            record=event["source"]["record"],
            signature=event["signature"],
        )

    payload = [
        reading(first),
        reading(second),
        manifest.table,
        manifest.key,
        manifest.column,
        manifest.field,
    ]
    try:
        with tempfile.TemporaryDirectory() as root:
            result = subprocess.run(
                [sys.executable, "-I", "-B", "-S", "-c", _ISOLATED_CHECK],
                cwd=root,
                env={},
                close_fds=True,
                input=json.dumps(payload),
                text=True,
                capture_output=True,
                timeout=4,
                check=True,
            )
        passed = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise ValueError("Isolated test unavailable. Retry before approving.") from exc
    if passed != [True, True, True]:
        raise ValueError(
            "Type, value or key changed between reads. Inspect and test again."
        )
    return [
        "Mapped types agree",
        "One value per read, wrong column rejected",
        "Stable record and signature",
    ]
