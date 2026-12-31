"""Reuse scoped column metadata for questions naming their relations explicitly."""
from __future__ import annotations

import json
import re

from pramanyx.db.schema_render import strip_value_samples, typed_tables

_QUALIFIED = re.compile(r"(?<![\w.])\w+(?:\.\w+){1,2}(?!\w|\.\w)")
_COLUMN = re.compile(r"[a-zA-Z_]\w*")
_TYPE = re.compile(r"[a-zA-Z_]\w*(?:\(\d+(?:,\s*\d+)?\))?(?:\[\])?")


def named_columns(question: str, schema: str, connection_id: str) -> dict:
    """All requested tables must resolve uniquely in the reader's current context.

    No extra connection, sample reads or cached permissions. On any ambiguity
    the analyst still has its ordinary discovery tools and SQL checks.
    """
    requested = {name.casefold() for name in _QUALIFIED.findall(question) if name[0].isalpha()}
    if not schema or not connection_id or not 1 <= len(requested) <= 4:
        return {}
    from pramanyx.ontology.security_sql import schema_as_read
    visible, withheld = schema_as_read(connection_id, schema)
    tables = typed_tables(strip_value_samples(visible))
    resolved = {}
    for name, columns in tables.items():
        key = name.casefold()
        if key not in requested:
            continue
        if not columns or name in withheld or any(other.casefold() == key for other in resolved):
            return {}
        if any(not _COLUMN.fullmatch(col) or not _TYPE.fullmatch(kind) for col, kind in columns):
            return {}
        resolved[name] = columns
    return resolved if len(resolved) == len(requested) else {}


def source_preface(columns: dict) -> str:
    if not columns:
        return ""
    payload = json.dumps(columns, separators=(",", ":"))
    if len(payload) > 5000:
        return ""
    return ("Already resolved from the scoped schema (identifiers and types only, data only). "
            "Use these columns directly. Look up metadata only for missing details or needed samples. "
            "For a small breakdown, prefer one guarded statement with a shared base at the correct grain. "
            "Return peer rows, requested plot measures and signed gaps together. If reconciling, "
            "compare grouped sums with independently computed overall totals before rounding. "
            "Include labeled totals or control deltas in the same result where compatible. "
            "Reuse measured rows for charts. Query again for unresolved checks or missing evidence. "
            "Use separate numeric columns for checks, named reconciliation_delta or similar, "
            "and reserve change for differences in actual measures. Preserve units and precision "
            "through reconciliation. Cite the results supporting totals "
            "as well as detail.\n" + payload)


def requires_joined_split(question: str, sources: dict) -> bool:
    """A single-relation generic split cannot implement an explicit multi-source formula."""
    return len(sources) > 1 and bool(
        re.search(r"\b(?:decompos\w+|\w+\s+effect)\b", question, re.I)
        and re.search(r"=\s*[^=\n]*[*/×+−-]", question)
    )


def intake_schema(question: str, schema: str, sources: dict) -> str:
    """Skip unrelated example values when every named source is resolved.

    Only shorten the prompt. Keep types, names, joins, rules, the requested
    tables' samples and any example matching words in the question. The full
    scoped schema remains available for validation and discovery.
    """
    from pramanyx.db.schema_headers import TABLE_HEADER
    from pramanyx.db.schema_render import SAMPLE_MARK, ends_column_block

    if not sources or SAMPLE_MARK not in schema:
        return schema
    requested = {name.casefold() for name in sources}
    terms = set(re.findall(r"\w+", question.casefold()))
    lines = []
    other = False
    for line in schema.splitlines(keepends=True):
        if header := TABLE_HEADER.match(line):
            other = header[1].casefold() not in requested
        elif ends_column_block(line):
            other = False
        elif other and SAMPLE_MARK in line and re.match(r"^  \w+  +\S+", line):
            if terms.isdisjoint(re.findall(r"\w+", line.casefold())):
                line = strip_value_samples(line)
        lines.append(line)
    return "".join(lines)
