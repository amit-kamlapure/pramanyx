"""Compile a portable report and a proof of its visible input rows together."""

from pramanyx.semantic.portable import (
    Kind,
    Period,
    PortableBinding,
    PortableDefinition,
    compile_period,
)


def _field(column: str, kind: Kind) -> str:
    # Text counts Unicode code points. Integers and signed day offsets are exact
    # decimal strings, independent of floating point, DateStyle and time zone.
    if kind == "text":
        value = f"concat('t', length({column}), ':', {column})"
    elif kind == "integer":
        value = f"concat('i', {column}, ':')"
    else:
        value = (
            f"CASE WHEN {column} = DATE 'infinity' THEN 'd+:' "
            f"WHEN {column} = DATE '-infinity' THEN 'd-:' "
            f"ELSE concat('d', {column} - DATE '2000-01-01', ':') END"
        )
    return f"CASE WHEN {column} IS NULL THEN 'n' ELSE {value} END"


def probe_sql(
    d: PortableDefinition,
    b: PortableBinding,
    p: Period,
    requirements: set[str],
    engine: str,
) -> str:
    """Append row_proof to the ordinary report for the governed reader.

    The proof covers all rows seen by the grain check. The period and measure
    conditions remain inside the measures, so they cannot hide input changes.
    """
    if engine not in ("duckdb", "postgres"):
        raise ValueError("Unsupported route probe engine")
    if d.joins or set(d.sources) != {d.root} or set(b.tables) != {d.root}:
        raise ValueError("Route probes require a single root without joins")
    if "row_proof" in d.metrics:
        raise ValueError("Reserved route probe measure name: row_proof")

    # The models contain mutable mappings. Recheck identifiers and literals
    # before interpolating them, including fields unused by any measure.
    d = PortableDefinition.model_validate(d.model_dump())
    b = PortableBinding.model_validate(b.model_dump())
    fields = d.sources[d.root].fields
    table = b.tables[d.root]
    if (
        table.columns.keys() != fields.keys()
        or len(set(table.columns.values())) != len(fields)
    ):
        raise ValueError("Route probes require an exact mapping of all root fields")

    def row_hash(value: str) -> str:
        if engine == "duckdb":
            return f"sha256({value})"
        # Qualification preserves the two-argument PostgreSQL function through
        # the reader's DuckDB SQL parser (DuckDB encode takes one argument).
        return f"pg_catalog.encode(sha256(convert_to({value}, 'UTF8')), 'hex')"

    parts = [
        _field(f'"{table.table}"."{table.columns[key]}"', fields[key])
        for key in sorted(fields)
    ]
    row = row_hash("concat(" + ", ".join(parts) + ")")
    # Sort bytes to avoid session collations. Fixed-width hex needs no separator.
    # Preserve duplicates and hash the empty string for zero visible rows.
    order = f"encode({row})" if engine == "duckdb" else f"convert_to({row}, 'UTF8')"
    rows = f"coalesce(string_agg({row}, '' ORDER BY {order} ASC), '')"
    return compile_period(
        d, b, p, requirements, extra_projection=f'{row_hash(rows)} AS "row_proof"'
    )
