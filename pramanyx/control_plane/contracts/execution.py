"""The query-execution result contract.

``QueryResult`` is what ``db.execute()`` and every connector return — so it must
live on the **platform** side, not inside the agent. Historically it was defined in
``pramanyx/agent/state.py``, which forced the data plane (``db`` / ``connectors``) to
``import`` the agent just to name a result — the wrong dependency direction for a
plug-and-play platform.

The type is a **hybrid** and deliberately kept whole (a clean move, zero behaviour
change):

  • **data-plane core** — ``sql``, ``columns``, ``rows``, ``row_count``, ``error`` —
    set by the executor / connectors;
  • **agent overlay** — ``hypothesis_id`` (an opaque audit/investigation label the
    platform already round-trips through the security gate), ``stats``,
    ``expected_if_true`` / ``expected_if_false`` — populated *post-hoc* by the
    investigation pipeline. The platform never reads these; it just carries them.

``pramanyx/agent/state.py`` re-exports both names, so existing agent imports
(``from pramanyx.agent.state import QueryResult``) are unchanged.
"""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field, PrivateAttr


class StatResult(BaseModel):
    type: str
    interpretation: str
    is_significant: bool
    sigma: Optional[float] = None
    p_value: Optional[float] = None
    #: A reader-facing phrasing of the same finding, when one exists. `interpretation` is
    #: written for the model's evidence (precise, technical); a report that prints stats
    #: verbatim to a business reader is how "+126.7σ" reached a slide.
    plain: str = ""


class QueryResult(BaseModel):
    # Statement-local only. Never serialize these into cached rows or agent context.
    _history_id: str | None = PrivateAttr(default=None)
    _telemetry: str | None = PrivateAttr(default=None)

    hypothesis_id: str
    sql: str
    columns: list[str]
    rows: list[list]
    row_count: int
    error: Optional[str] = None
    # DE-3d: what kind of error the engine gave — `connection`, `timeout`, `cancelled` or `sql`
    # (`pramanyx.db.errors`). None when there was no error, or when the connector did not say. A
    # connection error evicts the pooled connection, and only a platform statement is retried on it.
    error_kind: Optional[str] = None
    stats: list[StatResult] = Field(default_factory=list)
    # Predictions set at plan time; carried through for comparison at score time
    expected_if_true: Optional[str] = None
    expected_if_false: Optional[str] = None
    # Guard caveats the executor DETECTED but could not repair (value-disjoint join,
    # unbound filter literal, id-arithmetic, suspicious zero-row, E1 footguns). A
    # result that executed without error can still be silently wrong — this is the
    # channel that carries that knowledge to the caller instead of dropping it
    # (WP-1a: previously `execute_guarded`'s deterministic-only mode swallowed the
    # findings entirely). Additive: default [] keeps every existing consumer intact.
    caveats: list[str] = Field(default_factory=list)
    # What the statement's WRITER should change for each caveat — said to the model (the conversation's and the
    # analyst's tool results), never to a reader: a caveat reaches cards, dashboards, Slack and the answer, where
    # "pre-aggregate in a CTE" means nothing (2026-11-30). Additive: [] when no guard had advice.
    guidance: list[str] = Field(default_factory=list)
    # Wave K3: human overlay edits (annotations / corrections) merged onto this result at read
    # time — each `{target, kind, body, source, column, row_index?}`. Never mutates source; the
    # store is independent of the connection cache, so an edit survives refreshes. Additive:
    # default [] keeps every existing consumer intact.
    annotations: list[dict] = Field(default_factory=list)
    # GM-3: the doors the statement passed, in order — translated, validated, safety-checked, audited or
    # internal, row-filtered, redacted, guarded (`pramanyx.db.doors`, which says each in plain words). An
    # answer carried what its guards FIRED, never which doors it went through. Additive: [] when the path
    # was not recorded, which a reader must not take for "passed no door".
    doors: list[str] = Field(default_factory=list)
