"""A refusal of a person's SQL, said in their statement's own words (audit 2026-12-08, R7a).

The SQL editor runs a person's statement as ``SELECT * FROM (<theirs>) __q LIMIT n`` with a ``/* pramanyx asked_by=… */``
stamp, and the parse check reads THAT. Its refusal came back with the terminal's underline codes (``\\x1b[4m…\\x1b[0m``),
the wrapper and the stamp echoed, a "column 32" that pointed into the wrapper, and — because the wrapper adds a bracket —
an "Expecting )" for a statement that has no bracket at all. This re-reads the person's own statement for the reason,
so the line and column are theirs, and renders it as plain text with a caret.

The engine's own refusals are left as they are, but for the warehouse project an engine names before a table
(``Table my-project:thelook.orders``): the table is what the person wrote; the project is the install's.
"""
from __future__ import annotations

import re

_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_STAMP = re.compile(r"\s*/\* pramanyx asked_by=[A-Za-z0-9@._+\-]* \*/\s*$")
_WRAP = re.compile(r"^\s*SELECT \* FROM \((?P<inner>.*)\) __q LIMIT \d+\s*$", re.S)
_CLASS = re.compile(r"<class '(?:[\w]+\.)*(\w+)'>")


def strip_ansi(text: str) -> str:
    return _ANSI.sub("", text or "")


def without_stamp(sql: str) -> str:
    """Remove only the final application attribution, including a warehouse-normalized space."""
    return _STAMP.sub("", sql or "")


def unwrap(sql: str) -> tuple[str, bool]:
    """The person's statement inside the runner's limit wrapper and stamp, and whether it was wrapped."""
    body = without_stamp(sql)
    m = _WRAP.match(body)
    return (m.group("inner"), True) if m else (body, False)


def _one(err: dict, lines: list[str]) -> str:
    desc = _CLASS.sub(r"\1", str(err.get("description") or "The statement could not be read"))
    line, col = err.get("line"), err.get("col")
    near = (err.get("highlight") or "").strip()
    head = desc
    if line and col:
        head += f" at line {line}, column {col}"
    if near:
        head += f", near “{near}”"
    out = head + "."
    if isinstance(line, int) and 1 <= line <= len(lines) and isinstance(col, int):
        text = lines[line - 1]
        start = max(0, col - len(near)) if near else max(0, col - 1)
        out += f"\n  {text}\n  {' ' * start}{'^' * max(1, len(near))}"
    return out


def readable_parse_error(exc: Exception, sql: str, dialect: str | None) -> str:
    """``SQL parse error: …`` for ``sql`` as its author wrote it. When the statement the check read was the runner's
    wrapped form, the person's own statement is parsed again and ITS errors are said; a statement that parses alone
    (the wrapper itself was the trouble) keeps the first reason, cleaned."""
    import sqlglot

    inner, wrapped = unwrap(sql)
    errors = list(getattr(exc, "errors", None) or [])
    if wrapped:
        try:
            sqlglot.parse_one(inner.strip().rstrip(";"), read=dialect, error_level=sqlglot.ErrorLevel.RAISE)
        except Exception as again:  # noqa: BLE001 — the person's statement's own reason is the one to say
            if getattr(again, "errors", None):
                errors = list(again.errors)
                exc = again
    if not errors:
        return f"SQL parse error: {strip_ansi(str(exc))}"
    lines = inner.strip().rstrip(";").splitlines() or [""]
    return "SQL parse error: " + "\n".join(_one(e, lines) for e in errors[:3])


def without_project(message: str, project: str) -> str:
    """An engine's refusal without the warehouse project it names before a table (BigQuery's ``project:dataset.t``)."""
    if not project:
        return message
    return (message or "").replace(f"{project}:", "").replace(f"{project}.", "")
