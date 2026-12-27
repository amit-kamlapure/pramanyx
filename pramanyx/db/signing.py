"""Arc NV-7 — the platform signs every statement it sends to a warehouse, so a warehouse's own history can tell it apart.

The warehouse's query history (`pramanyx.db.query_history`) is read for how OTHER people query it: the joins the map
lacks, the formulas analysts actually use. Measured on LuxExperience (2026-11-05) the history was almost entirely the
platform's own statements — metric runs, Briefing checks, probes — and the candidate door proposed the platform's own
approved metrics back to a person, sixteen times. Nothing on the statements said who had sent them.

The driver adds :data:`SIGNATURE` at the front. PostgreSQL also gets the same marker on its own final line because
`pg_stat_statements` can discard the prefix. The signature goes to the engine only. The result, receipt and ledger
keep their original SQL. These comments help filter history for mining. They do not authenticate the sender.
"""
from __future__ import annotations

import re

SIGNATURE = "/* pramanyx */"
_PG_TAIL = "\n" + SIGNATURE
_ASKER = re.compile(r"\s/\* pramanyx asked_by=[A-Za-z0-9@._+\-]{1,120} \*/\Z")


def sign(sql: str, *, postgres: bool = False) -> str:
    """At the driver boundary only. A new line puts the PG marker outside any final -- comment."""
    text = sql if isinstance(sql, str) else str(sql or "")
    if not text.strip():
        return text
    if not is_signed(text):
        text = f"{SIGNATURE} {text.lstrip()}"
    if postgres and not text.rstrip().endswith(_PG_TAIL):
        text += _PG_TAIL
    return text


def is_signed(sql: str, *, postgres: bool = False) -> bool:
    """Recognize only the reserved marker positions, never an arbitrary substring."""
    text = sql or ""
    return text.lstrip().startswith(SIGNATURE) or (postgres and text.rstrip().endswith(_PG_TAIL))


def postgres_asker_hint(sql: str) -> bool:
    """Old statements may retain only the trailing asker stamp. It can veto mining, never prove origin."""
    match = _ASKER.search(sql.rstrip())
    if not match:
        return False
    # A translated stamp can share the last line with SQL. Ignore lookalikes inside a line comment.
    end = match.start() + 1
    return "--" not in sql[sql.rfind("\n", 0, end) + 1:end]
