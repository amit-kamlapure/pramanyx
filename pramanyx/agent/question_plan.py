"""Share the routing decision with the compiler for one question in one reader's scope."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


@dataclass
class QuestionPlan:
    """Private to the incoming request. A negative reading is also a decision.

    The routing worker finishes before the answer worker starts. Neither the
    compiled SQL nor the object catalog belongs in JSON or a cross-turn cache.
    """
    scope: tuple
    names: Any
    read_done: bool = False
    reading: Any = None
    prepared: tuple | None = None

    @classmethod
    def for_turn(cls, prior, question, connection_id, schema, dialect, reader):
        from pramanyx.db.doors import held
        from pramanyx.semantic.metrics import resolve_metric_names

        scope = (question, connection_id, schema or "", dialect, reader, held())
        if isinstance(prior, cls) and prior.scope == scope:
            return prior
        return cls(scope, resolve_metric_names(question, connection_id, schema))


def compiler_dialect(connection_id: str) -> str:
    """Match the deterministic compiler's db.dialect at routing time.

    A translating connector can ask a writer for DuckDB syntax while its
    structured compiler runs in the database dialect. Read only type metadata.
    """
    from pramanyx.db.connection import connection_traits
    from pramanyx.db.registry import get_conn_type

    try:
        return connection_traits(get_conn_type(connection_id)).get("dialect") or "duckdb"
    except KeyError:
        # A missing connection is handled when the core opens its scope.
        return "duckdb"


def needs_group_filter(question: str) -> bool:
    """The object query has row filters but no HAVING or outer aggregate.

    Restrict this shortcut to explicit counts of groups with a member
    threshold. A numeric predicate on one row still belongs to the compiler.
    """
    return bool(re.search(
        r"\b(?:how many|(?:number|count) of)\s+(?:distinct\s+|unique\s+)?[\w-]+(?:\s+[\w-]+){0,2}"
        r"\s+(?:with|having|(?:who|that|which)\s+(?:had|have|has|made|placed|attended|received|completed))"
        r"\s+(?:at least|at most|more than|fewer than|less than|exactly|over|under)\s+"
        r"(?:[2-9]\d*|1\d+|two|three|four|five|six|seven|eight|nine|ten)\s+[\w-]+s\b",
        question, re.I))
