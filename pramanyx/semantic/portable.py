"""Portable definitions v1. The only executable input is a closed calculation vocabulary."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Key = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,47}$")]
Identifier = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z_][a-zA-Z0-9_]{0,62}$")]
Label = Annotated[
    str, StringConstraints(pattern=r"^[\p{L}\p{N}][\p{L}\p{N} _%().-]{0,79}$")
]
Day = Annotated[str, StringConstraints(pattern=r"^\d{4}-\d{2}-\d{2}$")]
Kind = Literal["integer", "text", "date"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class PortableSource(Strict):
    fields: dict[Key, Kind] = Field(min_length=1, max_length=64)
    grain: Key


class PortableJoin(Strict):
    source: Key
    foreign_key: Key
    cardinality: Literal["many_to_one"]


class BaseMeasure(Strict):
    op: Literal["sum", "count"]
    date_field: Key
    field: Key
    include: dict[Key, Label] = Field(max_length=8)
    null_date: Literal["exclude"]
    null_value: Literal["exclude"]


class Derived(Strict):
    op: Literal["difference", "ratio"]
    left: Key
    right: Key


class PortableMetric(Strict):
    label: Label
    synonyms: list[Label] = Field(default_factory=list, max_length=8)
    calculation: Annotated[BaseMeasure | Derived, Field(discriminator="op")]


class PortableScope(Strict):
    # Empty means no additional restriction beyond the destination's own policy.
    equals: dict[Key, Label] = Field(max_length=6)


class PortableDefinition(Strict):
    version: Literal["portable/1"]
    id: Key
    revision: int = Field(ge=1, le=1000000)
    owner_requirement: Key
    access: dict[Key, PortableScope] = Field(min_length=1, max_length=8)
    currency: Annotated[str, StringConstraints(pattern="^[A-Z]{3}$")]
    amount_unit: Literal["minor"]
    calendar: Literal["UTC_date_inclusive"]
    valid_from: Day
    valid_to: Day
    root: Key
    sources: dict[Key, PortableSource] = Field(min_length=1, max_length=6)
    joins: dict[Key, PortableJoin] = Field(max_length=5)
    metrics: dict[Key, PortableMetric] = Field(min_length=1, max_length=24)

    def dependencies(self):
        result = {}
        for name, metric in self.metrics.items():
            calc = metric.calculation
            result[name] = (
                [calc.left, calc.right]
                if isinstance(calc, Derived)
                else sorted({calc.field, calc.date_field, *calc.include})
            )
        return result

    def units(self):
        # Only aggregate leaves can be combined. Never average daily ratios.
        units = {}
        for key, metric in self.metrics.items():
            op = metric.calculation.op
            if op in ("count", "sum"):
                units[key] = (
                    "count" if op == "count" else self.currency + " minor units"
                )
        for key, metric in self.metrics.items():
            calc = metric.calculation
            if isinstance(calc, Derived):
                if (
                    calc.left not in units
                    or calc.right not in units
                    or any(
                        isinstance(self.metrics[k].calculation, Derived)
                        for k in (calc.left, calc.right)
                    )
                ):
                    raise ValueError("Derived measures require two base measures")
                if calc.op == "difference" and units[calc.left] != units[calc.right]:
                    raise ValueError("Cannot subtract different units")
                units[key] = (
                    units[calc.left]
                    if calc.op == "difference"
                    else units[calc.left] + " / " + units[calc.right]
                )
        return units

    @model_validator(mode="after")
    def check_graph(self):
        if dt.date.fromisoformat(self.valid_from) > dt.date.fromisoformat(
            self.valid_to
        ):
            raise ValueError("Invalid coverage interval")
        if self.root not in self.sources or self.owner_requirement in self.access:
            raise ValueError("Check the root and ownership requirements")
        if "grain_ok" in self.metrics:
            raise ValueError("Reserved measure name")
        fields = {}
        for source in self.sources.values():
            if (
                source.grain not in source.fields
                or fields.keys() & source.fields.keys()
            ):
                raise ValueError("Missing grain or ambiguous field ID")
            fields.update(source.fields)
        joined = {self.root}
        fact = self.sources[self.root].fields
        for join in self.joins.values():
            if (
                join.source in joined
                or join.source not in self.sources
                or join.foreign_key not in fact
            ):
                raise ValueError("Invalid join")
            target = self.sources[join.source]
            if fact[join.foreign_key] != target.fields[target.grain]:
                raise ValueError("Incompatible join keys")
            joined.add(join.source)
        if joined != self.sources.keys() or fields.keys() & self.metrics.keys():
            raise ValueError("Unbound source or ambiguous lineage")
        for scope in self.access.values():
            if any(fact.get(k) != "text" for k in scope.equals):
                raise ValueError("Access filters must use root text fields")
        for metric in self.metrics.values():
            calc = metric.calculation
            if isinstance(calc, BaseMeasure):
                if fields.get(calc.date_field) != "date" or calc.field not in fields:
                    raise ValueError("Missing measure field or date")
                if calc.op == "sum" and fields[calc.field] != "integer":
                    raise ValueError("Amounts must be integer minor units")
                if any(fields.get(k) != "text" for k in calc.include):
                    raise ValueError("Filters must use text fields")
        self.units()
        return self


class PortableTable(Strict):
    table: Identifier
    columns: dict[Key, Identifier] = Field(max_length=64)


class PortableBinding(Strict):
    schema_name: Identifier
    tables: dict[Key, PortableTable] = Field(max_length=6)
    # Local admin input only. No identities, grants or physical names in PortableDefinition.
    groups: dict[
        Key, Annotated[str, StringConstraints(pattern="^[a-z0-9][a-z0-9_-]{0,63}$")]
    ] = Field(max_length=9)


class Period(Strict):
    id: Key
    revision: int = Field(ge=1, le=1000000)
    start: Day
    end: Day
    as_of: Day

    def check_period(self, d: PortableDefinition):
        for day in [self.start, self.end, self.as_of]:
            dt.date.fromisoformat(day)
        if not (d.valid_from <= self.start <= self.end <= min(self.as_of, d.valid_to)):
            raise ValueError("Period outside complete coverage or after cutoff")


def canonical_hash(data: dict) -> str:
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def meaning(d: PortableDefinition):
    doc = d.model_dump()
    for metric in doc["metrics"].values():
        del metric["label"], metric["synonyms"]
    del doc["revision"]
    return canonical_hash(doc)


def compile_period(
    d: PortableDefinition,
    b: PortableBinding,
    p: Period,
    requirements: set[str],
    *,
    extra_projection: str = "",
) -> str:
    """Produce one aggregate under the union of mapped scopes, intersected with live SQL policy."""
    p.check_period(d)
    if not requirements or not requirements <= d.access.keys():
        raise ValueError("No mapped scope")

    def ref(key):
        return f'"{b.schema_name}"."{b.tables[key].table}"'

    def column(field):
        for src, table in b.tables.items():
            if field in table.columns:
                return f'"{table.table}"."{table.columns[field]}"'
        raise ValueError("Unmapped column")

    def filters(terms):
        return (
            " AND ".join(f"{column(k)} = '{v}'" for k, v in sorted(terms.items()))
            or "true"
        )

    clauses = " OR ".join(
        f"({filters(d.access[k].equals)})" for k in sorted(requirements)
    )
    tables = ref(d.root)
    for join in d.joins.values():
        pair = (column(join.foreign_key), column(d.sources[join.source].grain))
        tables += f" LEFT JOIN {ref(join.source)} ON {pair[0]} = {pair[1]}"
    grain = column(d.sources[d.root].grain)
    valid = f"count(*) = count(distinct {grain}) AND count(*) > 0"

    def measure(key):
        calc = d.metrics[key].calculation
        if isinstance(calc, Derived):
            a, bottom = measure(calc.left), measure(calc.right)
            if calc.op == "difference":
                return f"({a} - {bottom})"
            return f"(1.0 * {a} / nullif({bottom},0))"
        bounds = (
            f"{column(calc.date_field)} BETWEEN DATE '{p.start}' AND DATE '{p.end}'"
        )
        expr = f"CASE WHEN {bounds} AND {filters(calc.include)} THEN {column(calc.field)} END"
        return f"count({expr})" if calc.op == "count" else f"coalesce(sum({expr}),0)"

    values = [f'CASE WHEN {valid} THEN {measure(k)} END AS "{k}"' for k in d.metrics]
    return (
        f"SELECT {valid} AS grain_ok, "
        + ", ".join(values)
        + (", " + extra_projection if extra_projection else "")
        + f" FROM {tables} WHERE {clauses}"
    )
