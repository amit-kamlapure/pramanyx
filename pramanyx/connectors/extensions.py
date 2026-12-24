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


# API mirrors can contain personal and financial data. Only these record keys
# and projections can be installed, including through an edited/imported manifest.
_API_MAPPINGS = {
    ("hubspot", "main.deals"): (
        "hs_object_id", "Deal", (("dealstage", "Deal stage"), ("amount", "Deal amount")),
    ),
    ("hubspot", "main.tickets"): (
        "hs_object_id", "Ticket", (("hs_pipeline_stage", "Ticket stage"), ("hs_ticket_priority", "Priority")),
    ),
    ("stripe", "main.invoices"): (
        "id", "Invoice", (("status", "Invoice status"), ("currency", "Currency")),
    ),
    ("stripe", "main.subscriptions"): (
        "id", "Subscription", (("status", "Subscription status"), ("cancel_at_period_end", "Cancels at period end")),
    ),
    ("frappe", "main.deals"): (
        "name", "CRM Deal", (
            ("status", "Deal status"), ("deal_value", "Deal value"),
            ("organization", "Organization"), ("currency", "Currency"),
        ),
    ),
    ("frappe", "main.leads"): (
        "name", "CRM Lead", (("status", "Lead status"), ("source", "Lead source")),
    ),
    ("frappe", "main.customers"): (
        "name", "Customer", (("customer_group", "Customer group"), ("territory", "Territory")),
    ),
    ("frappe", "main.invoices"): (
        "name", "Sales Invoice", (
            ("status", "Invoice status"), ("currency", "Currency"),
            ("customer", "Customer"), ("grand_total", "Grand total"),
            ("outstanding_amount", "Outstanding amount"), ("docstatus", "Document status"),
            ("due_date", "Due date"), ("posting_date", "Posting date"),
        ),
    ),
    ("frappe", "main.issues"): (
        "name", "Issue", (("status", "Issue status"), ("priority", "Priority"), ("customer", "Customer")),
    ),
}
API_MIRROR_ENGINES = tuple(dict.fromkeys(engine for engine, _ in _API_MAPPINGS))
FRAPPE_DOCTYPES = {table: mapping[1] for (engine, table), mapping in _API_MAPPINGS.items() if engine == "frappe"}


class ConnectorManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    sdk: Literal["fabric/1"] = "fabric/1"
    package: str = Field(pattern=r"^[a-z][a-z0-9-]{1,49}$")
    version: int = Field(ge=1, le=999999)
    engine: Literal["duckdb", "sqlite", "local_upload", "postgres", "hubspot", "stripe", "frappe"]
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
        if self.engine in API_MIRROR_ENGINES:
            mapping = _API_MAPPINGS.get((self.engine, self.table))
            if not mapping or self.key != mapping[0] or self.column not in dict(mapping[2]):
                raise ValueError("Choose a supported API record key and field.")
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


def api_releases() -> list[ConnectorManifest]:
    return [
        ConnectorManifest(
            package=f"{engine}-{table.split('.')[1]}",
            version=version,
            engine=engine,
            table=table,
            key=key,
            column=column,
            object_type=subject,
            field=field,
        )
        for (engine, table), (key, subject, mappings) in _API_MAPPINGS.items()
        for version, (column, field) in enumerate(mappings, 1)
    ]


def releases() -> list[ConnectorManifest]:
    # Offer templates only when the review service can actually read them.
    from pramanyx.pipeline.incremental import FABRIC_ENGINES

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
    ] + [m for m in api_releases() if m.engine in FABRIC_ENGINES]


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
    api = _API_MAPPINGS.get((engine, table))
    key = find([term(api[0])] if api else ["id", entity + "id", term(subject) + "id"])
    candidates = [term(field), entity + term(field)]
    if engine == "frappe" and api:
        candidates = [term(col) for col, label in api[2] if term(label) == term(field)] + candidates
    column = find(candidates)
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
