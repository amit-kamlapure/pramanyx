"""Dashboard-card CRUD — the standing (dashboard) layer of the Briefing.

Slice 0 of the briefing-cockpit initiative (docs/BRIEFING_COCKPIT_2026-07-18.md): a thin,
scope-filtered CRUD over the dashboard-card store, exposing the primitive. Deliberately
DEFERRED to later slices (kept out of scope here): RBAC scope enforcement, running a
user-authored card's SQL through the guard battery (execute_guarded) on write, and the
pin-from-insight / Query-Builder convenience doors that compose this primitive.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from pramanyx.cards import doors
from pramanyx.cards.models import StoredCard
from pramanyx.cards.store import (
    delete_card, get_card, get_layout, get_viz_configs, list_cards, set_layout,
    set_viz_config, upsert_card,
)
from pramanyx.kernel.errors import tolerate
from pramanyx.security.authz import connection_owner_guard

#: DATA-06 — every connection a door of this router names belongs to the caller's org (identity on).
router = APIRouter(tags=["cards"], dependencies=[Depends(connection_owner_guard)])


def _layout_user_id(request: Request) -> str:
    """The account key for dashboard layout — the identified user, or a shared 'default' on
    localhost / identity-off so a single operator still gets the same dashboard on any device.
    Upgrades to true per-user the moment RBAC identity is bound, with no migration."""
    try:
        from pramanyx.security.authz import get_principal
        p = get_principal(request)
        return p.user_id if p and p.user_id else "default"
    except Exception:
        return "default"


def _own_scope(scope: str, ref: str) -> bool:
    from pramanyx.org.context import current_user_id
    from pramanyx.security.authz import require_identity_enabled
    return scope != "user" or not require_identity_enabled() or bool(ref and ref == current_user_id())


def _check_scope(scope: str, ref: str) -> None:
    if not _own_scope(scope, ref):
        raise HTTPException(404, "Card not found")


def _direct_card(card_id: str) -> StoredCard:
    from pramanyx.metastore.sync import require_visible
    card = get_card(card_id)
    if not card:
        raise HTTPException(status_code=404, detail="Card not found")
    _check_scope(card.scope, card.scope_ref)
    require_visible(card.connection_id)
    return card


@router.get("/cards")
def list_cards_route(
    connection_id: Optional[str] = None,
    scope: Optional[str] = None,
    scope_ref: Optional[str] = None,
) -> list[dict]:
    """Cards matching the filters (any left unset is ignored), newest-updated first.
    Fetch a canvas dashboard with `?scope=canvas&scope_ref=<canvas_id>`."""
    from pramanyx.metastore.sync import visible_ids
    visible = visible_ids()
    return [
        c.model_dump()
        for c in list_cards(connection_id=connection_id, scope=scope, scope_ref=scope_ref)
        if _own_scope(c.scope, c.scope_ref) and (visible is None or c.connection_id in visible)
    ]


class LayoutRequest(BaseModel):
    connection_id: str
    layout: Dict[str, Any] = Field(default_factory=dict)   # {card_id: {x, y, w, h}}


# NOTE: the static /cards/layout routes MUST precede /cards/{card_id} below, or the dynamic
# path would swallow "layout" as a card_id.
@router.get("/cards/layout")
def get_layout_route(request: Request, connection_id: str) -> Dict[str, Any]:
    """The caller's saved dashboard layout for a connection ({card_id: {x, y, w, h}}); {} if none.
    Server-side + account-keyed, so any device/login sees the same arrangement."""
    return get_layout(connection_id, _layout_user_id(request))


@router.put("/cards/layout")
def put_layout_route(request: Request, req: LayoutRequest) -> dict:
    """Persist the caller's dashboard layout (position + size per card) for a connection."""
    set_layout(req.connection_id, _layout_user_id(request), req.layout or {})
    return {"ok": True}


# ── Per-chart display config for card-less surfaces (ledger rows, digest tiles, KPIs) ──
#
# A pinned card stores its display in `StoredCard.render`. Charts that are NOT cards had
# nowhere to put it, so every edit — chart type, axes, colour binding, legend, transform,
# table/pivot view — was lost the moment the row collapsed. Keyed by the insight the chart is
# about, and by the SAME scope_key the briefing stamps, so edits never cross schemas.


class VizConfigRequest(BaseModel):
    scope_key: str = ""
    target_id: str
    config: Dict[str, Any] = Field(default_factory=dict)   # opaque, frontend-owned (like `render`)


@router.get("/viz-configs")
def get_viz_configs_route(request: Request, scope_key: str = "") -> Dict[str, Any]:
    """Every saved chart config in a scope, as `{target_id: config}` — one fetch per brief."""
    return get_viz_configs(scope_key, _layout_user_id(request))


@router.put("/viz-configs")
def put_viz_config_route(request: Request, req: VizConfigRequest) -> dict:
    """Persist one chart's display config. An empty `config` resets it (deletes the row)."""
    set_viz_config(req.scope_key, req.target_id, _layout_user_id(request), req.config or {})
    return {"ok": True}


@router.get("/cards/{card_id}")
def get_card_route(card_id: str) -> dict:
    return _direct_card(card_id).model_dump()


@router.post("/cards", status_code=201)
def create_card_route(card: StoredCard) -> dict:
    _check_scope(card.scope, card.scope_ref)
    # The store owns id + timestamps; ignore any client-supplied values.
    card = card.model_copy(update={"id": "", "created_at": "", "updated_at": ""})
    return upsert_card(card).model_dump()


@router.put("/cards/{card_id}")
def update_card_route(card_id: str, card: StoredCard) -> dict:
    _direct_card(card_id)
    _check_scope(card.scope, card.scope_ref)
    return upsert_card(card.model_copy(update={"id": card_id})).model_dump()


@router.delete("/cards/{card_id}", status_code=204)
def delete_card_route(card_id: str) -> None:
    _direct_card(card_id)
    if not delete_card(card_id):
        raise HTTPException(status_code=404, detail="Card not found")


# ── Guard-on-write: the shared trust gate every authoring door runs through ──

#: The guard, the scalar reading and the title clip are shared with every other door that
#: makes a card (`pramanyx/cards/doors.py`); the names below are this router's own for them.
_clip_title = doors.clip_title
_scalar = doors.scalar_of


def _preview(result) -> dict:
    """A bounded, stringified snapshot of a guarded result for the pin response."""
    return {
        "columns": result.columns or [],
        "rows": [[str(c) for c in r] for r in (result.rows or [])[:20]],
        "row_count": result.row_count,
    }


def _guarded_or_refuse(
    connection_id: str, sql: str, *, query_id: str, schema: Optional[str] = None
):
    """Open the connection, run `sql` through the deterministic guard battery, and either
    return the clean QueryResult or refuse. A leadership dashboard never stores a card it
    couldn't run cleanly: a connection that won't open is a 404, and a query that errors or is
    BLOCKED by a guard is a 422 — nothing is persisted either way. Shared by every authoring
    door so a Query-Builder pin carries the exact same trust guarantee as a pinned finding.
    """
    try:
        return doors.run_guarded(connection_id, sql, query_id=query_id, schema=schema)
    except doors.GuardRefused as refused:
        raise HTTPException(status_code=404 if refused.missing_connection else 422, detail=str(refused))


# ── Door 1: pin a briefing finding as a card ─────────────────────────────────

class PinInsightRequest(BaseModel):
    """Pin the finding `insight_id` (from `connection_id`'s briefing) as a card scoped to
    `scope`/`scope_ref` (e.g. a canvas dashboard)."""
    model_config = ConfigDict(populate_by_name=True)
    connection_id: str
    insight_id: str
    schema_name: Optional[str] = Field(default=None, alias="schema")
    scope: str = "canvas"
    scope_ref: str = ""
    kind: str = "kpi"                 # kpi | chart
    title: Optional[str] = None       # optional override of the finding text


@router.post("/cards/pin-insight", status_code=201)
def pin_insight_route(req: PinInsightRequest) -> dict:
    """Pin a briefing finding as a dashboard card (the "from an insight" door).

    Resolves the finding's grounded SQL from the SAME domain insights the brief is built
    from, RE-RUNS it through the deterministic guard battery (`execute_guarded`) so the
    pinned number carries the same trust guarantee as an AI answer — a query that errors or
    is BLOCKED is refused (422), never stored — then persists a card linked back to the
    source finding + its receipt, plus a live preview and any unrepaired guard caveats.
    """
    from pramanyx.routers import exploration

    # 1) Resolve the finding (same source as the brief) and require a runnable query.
    by_domain = exploration._domain_insights_for(req.connection_id, req.schema_name)
    insight = next(
        (i for items in by_domain.values() for i in (items or []) if i.get("id") == req.insight_id),
        None,
    )
    if not insight:
        raise HTTPException(status_code=404, detail="Insight not found in this connection's briefing")
    sql = (insight.get("sql") or "").strip()
    if not sql:
        raise HTTPException(status_code=422, detail="This finding has no query to pin (profile-only fact)")

    # 2) Guard-on-write, on the canvas-scoped schema (refuses 422 if it can't run cleanly).
    use_schema = (
        req.schema_name
        if (req.schema_name and exploration._store_key(req.connection_id, req.schema_name) != req.connection_id)
        else None
    )
    result = _guarded_or_refuse(
        req.connection_id, sql, query_id=f"pin:{req.insight_id}", schema=use_schema
    )

    # 3) Build + store the card, linked to the source finding (graph edge) + its receipt.
    _check_scope(req.scope, req.scope_ref)
    saved = upsert_card(doors.card_from_finding(
        req.connection_id, insight, kind=req.kind, title=req.title,
        scope=req.scope, scope_ref=req.scope_ref))
    return {"card": saved.model_dump(), "preview": _preview(result), "caveats": result.caveats or []}


# ── Door 2: pin a Query-Builder query as a card ──────────────────────────────

class PinQueryRequest(BaseModel):
    """Pin an ad-hoc Query-Builder query as a card. Unlike Door 1 the SQL is user-authored, so
    the guard-on-write battery is the whole point: a bad join or mis-grained aggregate is
    refused (422) before it can ever become a leadership KPI. `render` is the opaque
    frontend-owned Chart spec; `kind` is derived from the result shape, not trusted from the
    client."""
    model_config = ConfigDict(populate_by_name=True)
    connection_id: str
    sql: str
    title: Optional[str] = None
    schema_name: Optional[str] = Field(default=None, alias="schema")
    scope: str = "connection"
    scope_ref: str = ""                              # defaults to connection_id (the dashboard)
    render: Dict[str, Any] = Field(default_factory=dict)
    query_ref: Optional[str] = None                  # optional link to the SavedQuery it came from


@router.post("/cards/pin-query", status_code=201)
def pin_query_route(req: PinQueryRequest) -> dict:
    """Pin a Query-Builder query as a dashboard card (the "from Query Builder" door).

    Runs the user's SQL through the SAME guard battery as a pinned finding, refusing (422)
    anything that errors or is BLOCKED — so the second authoring door carries the identical
    trust guarantee as the first, now on user-authored SQL. `kind` is derived from the result
    shape (a single numeric cell → kpi, otherwise chart); the render spec is stored opaque for
    the card to draw and the card lands on the connection's dashboard.
    """
    sql = (req.sql or "").strip()
    if not sql:
        raise HTTPException(status_code=422, detail="No query to pin")

    result = _guarded_or_refuse(
        req.connection_id, sql, query_id="pin-query", schema=req.schema_name or None
    )

    _check_scope(req.scope, req.scope_ref or req.connection_id)
    saved = upsert_card(StoredCard(
        connection_id=req.connection_id,
        scope=req.scope,
        scope_ref=req.scope_ref or req.connection_id,
        source="query_builder",
        kind="kpi" if _scalar(result) is not None else "chart",
        title=_clip_title(req.title or "", "Pinned query"),
        sql=sql,
        query_ref=req.query_ref,
        render=req.render or {},
    ))
    return {"card": saved.model_dump(), "preview": _preview(result), "caveats": result.caveats or []}


# ── Graduate a card to a Monitor (watch → alert, Slice 4) ────────────────────

class GraduateCardRequest(BaseModel):
    """Alert thresholds. `threshold_direction`: fire when the value goes below (default) or above
    the threshold."""
    warning_threshold: Optional[float] = None
    critical_threshold: Optional[float] = None
    threshold_direction: str = "below"


@router.post("/cards/{card_id}/graduate", status_code=201)
def graduate_card_route(card_id: str, req: GraduateCardRequest) -> dict:
    """Graduate a KPI/watch card to a scheduled Monitor — the last step of the card lifecycle:
    run its already-guarded SQL as a recurring threshold check (`reanchor_window` ON so a frozen
    date window can't go stale), then record the thresholds + monitor id back on the card so the
    dashboard shows it's now alerting. The card stops being a passive slot and becomes proactive
    push, reusing the monitor engine rather than forking a second alerting path.
    """
    from pydantic import ValidationError
    from pramanyx.monitors.models import Monitor
    from pramanyx.monitors.store import upsert_monitor

    card = _direct_card(card_id)
    if not (card.sql or "").strip():
        raise HTTPException(status_code=422, detail="This card has no query to monitor")
    if req.warning_threshold is None and req.critical_threshold is None:
        raise HTTPException(status_code=422, detail="Set a warning or critical threshold")

    try:
        monitor = Monitor(
            conn_id=card.connection_id,
            name=card.title or "Card alert",
            custom_sql=card.sql,
            reanchor_window=True,
            alert_on="threshold_cross",
            warning_threshold=req.warning_threshold,
            critical_threshold=req.critical_threshold,
            threshold_direction=req.threshold_direction,
        )
    except ValidationError as e:
        detail = "; ".join(f"{er['loc'][-1]}: {er['msg']}" for er in e.errors())
        raise HTTPException(status_code=422, detail=f"Invalid alert configuration — {detail}")

    saved_monitor = upsert_monitor(monitor)
    # No scheduler sync: the automation heartbeat reads the monitor store live each
    # tick (virtual adoption), so the graduated monitor is already scheduled.

    updated = upsert_card(card.model_copy(update={"thresholds": {
        "warning": req.warning_threshold,
        "critical": req.critical_threshold,
        "direction": req.threshold_direction,
        "monitor_id": saved_monitor.id,
    }}))
    return {"monitor": saved_monitor.model_dump(), "card": updated.model_dump()}


# ── Run / refresh a card's value ─────────────────────────────────────────────

def _card_range(conn_id: str, preset: Optional[str], start: Optional[str], end: Optional[str],
                workspace_id: Optional[str]):
    """BR-9 — the range a card run asks for, resolved as the Briefing resolves its own; None
    when none is asked; refused (422) when it cannot be read."""
    from datetime import date as _date

    from pramanyx.briefing import ranges

    if not (preset or start or end):
        return None
    try:
        first = _date.fromisoformat(start) if start else None
        last = _date.fromisoformat(end) if end else None
    except ValueError:
        raise HTTPException(status_code=422, detail="start and end are ISO days, e.g. 2026-08-17")
    spec, why = ranges.resolve_for(conn_id, preset, start=first, end=last, workspace_id=workspace_id)
    if spec is None:
        raise HTTPException(status_code=422, detail=why)
    return spec


class CardRunValues(BaseModel):
    """Arc AP-8 — the dashboard's values a card of a person's own query reads as ``{{name}}``, as the page holds them now:
    name → ``{"kind", "value"}``. Each is bound by the engine, never pasted into the statement. ``filters`` are the
    reader's own filters on the table it reads (`queries.narrowed`)."""
    values: Dict[str, Dict[str, Any]] = {}
    filters: List[Dict[str, Any]] = []
    #: The board study — the dashboard's focus: values a reader chose by clicking a mark, each ``{"table", "column",
    #: "value"}`` as `/cards/{id}/field` traced it. A card is cut by each it can be, and says which it could not.
    focus: List[Dict[str, Any]] = []


class CardField(BaseModel):
    """The board study — a column a card's chart shows, as a click on it reports it."""
    column: str


@router.post("/cards/{card_id}/field")
def card_field_route(card_id: str, body: CardField) -> dict:
    """What a click on a card's chart stands for: the table and column its ``column`` is read from, traced off the
    card's own statement — or why a click on it filters nothing (`dashboards.focus.field_of`)."""
    from pramanyx.dashboards import focus as F
    card = _direct_card(card_id)
    metric = _governed_metric_of(card)
    sql = _metric_statement(metric) or card.sql or ""
    try:
        db = _open_card_connection(card, metric)
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Connection not found: {e}")
    try:
        dialect = str(getattr(db, "dialect", "") or "duckdb")
        # the connection's columns, as the query page reads them (kept five minutes), so a column the statement does not
        # name the table of — ``SELECT country … JOIN customers``, ``SELECT *`` — is still traced to the one it is
        schema = None
        try:
            from pramanyx.db.schema_render import sqlglot_schema
            from pramanyx.routers._shared import get_schema_cached
            schema = sqlglot_schema(get_schema_cached(card.connection_id, db)) or None
        except Exception as exc:  # noqa: BLE001 — traced on the statement alone, which says what it could not tell
            tolerate(exc, "dashboard: a field was traced without the connection's columns", counter="dashboard.field_schema")
    finally:
        try:
            db.close()
        except Exception as exc:
            tolerate(exc, "dashboard: connection close failed after a field trace", counter="dashboard.db_close")
    return F.field_of(sql, body.column, dialect, schema)


@router.post("/cards/{card_id}/run")
def run_card_route(card_id: str, preset: Optional[str] = None, start: Optional[str] = None,
                   end: Optional[str] = None, workspace_id: Optional[str] = None,
                   compare: bool = False, body: Optional[CardRunValues] = None) -> dict:
    """Recompute a card's value NOW: re-run its SQL through the guard battery and return the
    current result. A single numeric cell is recorded as the card's latest value (rolling the
    previous one into prev_value) so a KPI can show a delta. Guard-on-read keeps a card honest
    even if the underlying data drifted after it was pinned.

    BR-9 (2026-09-26): with a range (`preset`, or `start` and `end`) the card's SQL is cut to
    it the way a finding is re-asked — the first table it reads that has a main date,
    substituted by itself filtered to the window — and `scoped` says what the number covers;
    a card whose tables have no date runs standing and `scoped` says why. A range run never
    rolls into the card's standing value history.

    With `compare` (a dashboard asks it), a figure cut to a range is also read for the window the
    range is compared with, cut the same way, so the two differ only by their dates — `previous`.
    It is at equal age only when the range is final: a cut does not bound a cohort's outcomes to
    an as-of the way a metric's own measurement does, so before then part of any difference is
    age, and `previous` says so."""
    card = _direct_card(card_id)
    return _run_card(card, preset, start, end, workspace_id, compare, body, remember=True)


@router.post("/cards/{card_id}/published")
def read_published_card(request: Request, card_id: str, connection_id: str, owner: str, dashboard_id: str,
                        version: int, preset: Optional[str] = None, start: Optional[str] = None,
                        end: Optional[str] = None, compare: bool = False, body: Optional[CardRunValues] = None,
                        response: Response = None) -> dict:
    """Calculate only a placed, visible card. Never read or mutate the publisher's KPI history."""
    from pramanyx.dashboards import cards, sharing
    from pramanyx.dashboards.home import person_of
    from pramanyx.db.connection import result_cache_tenancy
    from pramanyx.metastore.sync import require_visible
    from pramanyx.security.authz import require_identity_enabled
    from pramanyx.workspace.context import current_workspace_id

    if response is not None:
        response.headers["Cache-Control"] = "private, no-store"
    reader = person_of(request)
    if require_identity_enabled() and reader == "default":
        raise HTTPException(401, "Sign in to read this dashboard.")

    def resolve():
        require_visible(connection_id)
        try:
            got = sharing.read_shared(connection_id, owner, dashboard_id, reader=reader)
        except sharing.Refused as exc:
            raise HTTPException(404, "Published card unavailable.") from exc
        kept = got["cockpit"]
        if kept["version"] == version:
            for card in cards.published_cards(got["home"], kept.get("spec") or {}):
                if card.id == card_id:
                    return card, result_cache_tenancy()
        raise HTTPException(404, "Published card unavailable.")

    card, scope = resolve()
    result = _run_card(card, preset, start, end, current_workspace_id(), compare, body, remember=False)
    if resolve() != (card, scope):
        raise HTTPException(409, "The card or your access changed. Reload the dashboard.")
    return result


def read_subscription_card(card: StoredCard, *, preset: str, workspace_id: Optional[str]) -> dict:
    """Run the reader's card without remembering a dashboard interaction."""
    from pramanyx.dashboards.cards import for_reader
    return _run_card(for_reader(card), preset=preset, workspace_id=workspace_id, remember=False)


def _run_card(card: StoredCard, preset=None, start=None, end=None, workspace_id=None,
              compare=False, body=None, *, remember: bool) -> dict:
    from pramanyx.dashboards import focus as F
    from pramanyx.sql.executor import execute_guarded

    try:
        focus = F.parsed(body.focus) if body and body.focus else []
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    if not (card.sql or "").strip():
        return {"columns": [], "rows": [], "row_count": 0, "caveats": [], "error": None,
                "value": None, "refresh": card.refresh.model_dump(), "scoped": None, "ran": None}
    spec = _card_range(card.connection_id, preset, start, end, workspace_id)
    metric = _governed_metric_of(card)
    if metric is not None and spec is not None:
        measured = _metric_card_for_range(card, metric, spec, compare, focus)
        if measured is not None:
            return measured
    try:
        db = _open_card_connection(card, metric)
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Connection not found: {e}")
    # A card made from a metric runs the metric's CURRENT definition — the copy taken when the card
    # was made went stale the moment the definition was corrected (the user, 2026-10-07: "no static
    # or stale metrics").
    base = _metric_statement(metric) or card.sql
    # the table a card's period is read from is the card's own: a table a focus reached it through is not one to date it by
    as_written = base
    shown, unread = _shown_of(card)
    focus_cut: Optional[dict] = None
    if focus and not unread:
        # the board study — every card, a person's own query too, cut the same way: each table it reads replaced by itself
        # filtered to the value, schema-qualified or not; before the range is cut, so its comparison is cut alike
        base, focus_cut = F.cut_statement(base, focus, str(getattr(db, "dialect", "") or "duckdb"),
                                          links=lambda: F.links_of(card.connection_id))
    sql, scoped, cut_on = base, None, None
    reads = (_reads_values(card) or bool(body and body.filters)) if shown is not None else False
    # A dashboard made from a file reads the whole file: a Briefing's "last month" is no question of it
    whole_file = shown is not None and isinstance(card.render, dict) and card.render.get("standing") is True
    if spec is not None and (reads or whole_file):
        # Arc AP-8 — a query that reads the dashboard's values is read as it says: cutting it would rewrite the statement
        # its values are bound into
        from pramanyx.briefing.ranges import phrases
        scoped = {"covers": phrases(spec)["covers"], "standing": True, "grain": None,
                  "why": "It reads the whole file, as its query says." if whole_file else
                         "It reads the dashboard's own values, so it is read as its query says, not cut to the range."}
    elif spec is not None:
        from pramanyx.briefing.ranges import phrases
        from pramanyx.briefing.reask import grain_for
        from pramanyx.semantic.metric_statement import scoped_statement
        from pramanyx.semantic.metric_time import window_predicate
        from pramanyx.semantic.metric_statement import statement_tables
        from pramanyx.tools.profile_cache import profile_entry_for

        dialect = str(getattr(db, "dialect", "") or "duckdb")
        covers = phrases(spec)["covers"]
        table, col, why = grain_for(as_written, [], profile_entry_for(card.connection_id, statement_tables(as_written)) or {}, dialect)
        cut = None
        # the range chosen is the card's window: one it worked out from today gives way (`focus.without_own_window`),
        # or a range outside "the last 12 months" it was written for would read nothing
        windowless, gave_way = F.without_own_window(base, dialect)
        if table is not None:
            cut, why, _ = scoped_statement(windowless, table, window_predicate(col, spec.start, spec.end), dialect=dialect)
        if cut is None:
            scoped = {"covers": covers, "standing": True, "why": why, "grain": None}
        else:
            sql, cut_on, base = cut, (table, col, dialect), windowless
            scoped = {"covers": covers, "standing": False, "why": "", "grain": f"{table}.{col}",
                      **({"own_window": "Its own window, reckoned from today, gave way to the range chosen."} if gave_way else {})}
    if shown is not None or unread:
        # Arc AP-7 — a card of a person's own query, shown as they asked
        try:
            out = _run_shown(db, card, shown, unread, sql, scoped, values=body.values if body else {},
                             filters=body.filters if body else [], focused=not remember or bool(focus_cut and focus_cut.get("by")))
            return {**out, **({"cut": focus_cut} if focus else {})}
        finally:
            try:
                db.close()
            except Exception as exc:
                tolerate(exc, "dashboard: connection close failed after a query card run", counter="dashboard.db_close")
    previous = None
    try:
        result = execute_guarded(db, sql, query_id=f"card:{card.id}", schema=None)
        if compare and cut_on is not None and _scalar(result) is not None:
            previous = _previous_figure(db, card, spec, *cut_on, execute_guarded, sql=base)
    finally:
        try:
            db.close()
        except Exception as exc:
            tolerate(exc, "dashboard: connection close failed after card run", counter="dashboard.db_close")
    # The figure of THIS run, whatever it was run for. Until Arc CT-4 a run cut to a range
    # carried its figure only inside `rows`, as text, while `refresh` went on carrying the
    # standing one — and the card drew `refresh`. So a card with a standing value showed it
    # under "for <the range>": the all-time revenue, labelled November's. Seen live on the
    # demo warehouse, 8.42M where the range held 2.78M. `value` is what a reader is shown.
    value = _scalar(result)
    # A range's figure is the range's; the tracked value and its history stay the standing card's.
    # a figure cut by a reader's focus is theirs, never the card's standing value
    focused = bool(focus_cut and focus_cut.get("by"))
    if remember:
        card = _recorded(card, None if (scoped is not None and not scoped["standing"]) or focused else value)
    return {
        "columns": result.columns or [],
        "rows": (result.rows or [])[:200],       # raw values so the client can detect a time series
        "row_count": result.row_count,
        "caveats": result.caveats or [],
        "error": result.error,
        # a card that lost its sheet is told why in a person's words, and only then is the sentence drawn on the tile
        "error_kind": result.error_kind,
        "value": value,
        "refresh": card.refresh.model_dump(),
        "scoped": scoped,
        # the board study — the statement as it ran: after the guards translated and hardened it, cut to the range
        "ran": {"sql": getattr(result, "sql", None) or sql, "params": None},
        **({"previous": previous} if compare else {}),
        **({"cut": focus_cut} if focus else {}),
    }


def _recorded(card, scalar):
    """The card with ``scalar`` kept as its latest value — the one before rolled into ``prev_value``, the history
    bounded — or the card as it was when there is no standing value to keep."""
    from pramanyx.util.time import now_iso
    if scalar is None:
        return card
    hist = list(card.refresh.history or [])
    if not hist or hist[-1] != scalar:      # dedupe consecutive equals → a meaningful step series
        hist = (hist + [scalar])[-24:]        # bounded to the last 24 observations
    return upsert_card(card.model_copy(update={"refresh": card.refresh.model_copy(update={
        "prev_value": card.refresh.last_value,
        "last_value": scalar,
        "last_run": now_iso(),
        "history": hist,
    })}))


def _shown_of(card):
    """Arc AP-7 — how a card of a person's own query is shown: ``(shown, "")``; ``(None, why)`` when what it says cannot
    be read; ``(None, "")`` for every other card, which runs as it always did."""
    from pramanyx.dashboards import queries
    try:
        return queries.shown_of(card.render), ""
    except queries.Refused as e:
        return None, str(e)


def _reads_values(card) -> bool:
    """Arc AP-8 — whether a card's query reads any of the dashboard's values (``{{name}}``)."""
    from pramanyx.dashboards import queries
    return bool(queries.params_of(card.sql or ""))


def _run_shown(db, card, shown, unread: str, sql: str, scoped, *, values: Optional[dict] = None,
               filters: Optional[list] = None, focused: bool = False) -> dict:
    """Arc AP-7 — run a query card as it is shown: refused while a row policy narrows a table it reads (it reads the
    table straight), summed around the person's statement, stopped after the connection's time limit. Arc AP-8 — the
    dashboard's values it reads are bound by the engine, as the page holds them now; one it holds nothing for is said."""
    from pramanyx.dashboards import pieces, queries

    def said(why: str, ran: Optional[dict] = None) -> dict:
        return {"columns": [], "rows": [], "row_count": 0, "caveats": [], "error": why, "value": None,
                "refresh": card.refresh.model_dump(), "scoped": scoped, "shown": None, "ran": ran}
    if unread:
        return said(unread)
    params = None
    if queries.params_of(sql):
        try:
            sql, params = queries.bind(sql, values or {})
        except queries.Refused as e:
            return said(str(e))
    if filters:
        try:
            sql, kept = queries.narrowed(sql, [queries.Narrowing.model_validate(f) for f in filters], queries.dialect_of(db))
        except (queries.Refused, ValueError) as e:
            return said(str(e))
        params = {**(params or {}), **kept} or None
    try:
        graph = pieces.served_graph(card.connection_id)
    except Exception:
        graph = None
    why = queries.policy_refusal(graph, queries.tables_of(card.sql, queries.dialect_of(db)))
    if why:
        return said(why)
    seconds = queries.time_limit(card.connection_id)
    columns = card.render.get("columns") if isinstance(card.render, dict) else None
    if not isinstance(columns, list) or not columns:
        probe = queries.probe(db, sql, seconds=seconds, params=params)
        if probe["error"]:
            return said(probe["error"])
        columns = probe["columns"]
    shown = queries.normalized(shown, columns)
    problems = queries.check(shown, columns)
    if problems:
        return said(" ".join(problems))
    ran = queries.run(db, sql, shown, columns, seconds=seconds, params=params)
    # the statement as it ran, its values bound beside it — never pasted in
    as_ran = {"sql": ran.get("statement") or sql, "params": params}
    if ran["error"]:
        return said(ran["error"], as_ran)
    value = ran["shown"].get("value") if ran["shown"]["as"] == "figure" else None
    # a figure read for one reader's values is theirs, never the card's standing value
    card = _recorded(card, value if (scoped is None or scoped["standing"]) and params is None and not focused else None)
    return {"columns": [c.get("name") for c in ran["columns"]], "rows": ran["rows"][:200], "row_count": len(ran["rows"]),
            "caveats": ran["caveats"], "error": None, "value": value, "refresh": card.refresh.model_dump(),
            "scoped": scoped, "shown": ran["shown"], "duration_ms": ran["duration_ms"], "ran": as_ran}


def _open_card_connection(card, metric):
    from pramanyx.db.connection import open_connection_for, open_connection_for_with_schema
    schema = getattr(metric, "schema_name", None)
    if schema and schema != "*":
        return open_connection_for_with_schema(card.connection_id, schema)
    return open_connection_for(card.connection_id)


def _governed_metric_of(card):
    """The definition a card was made from, as it reads NOW, or None (a card of its own SQL)."""
    name = str(getattr(card.provenance, "metric", "") or "").strip() if card.provenance else ""
    if not name:
        return None
    try:
        from pramanyx.canvas.scope import resolve_execution_scope
        from pramanyx.routers.metrics import metric_for_read
        schema = None
        if card.scope == "canvas" and card.scope_ref:
            scope = resolve_execution_scope(card.connection_id, card.scope_ref)
            if scope.connection_id != card.connection_id:
                raise HTTPException(status_code=409, detail="The canvas connection changed. Review this card.")
            schema = scope.eff_schema
        metric = metric_for_read(name, card.connection_id, schema)
        if schema:
            if metric is None:
                raise HTTPException(status_code=409, detail=f"Review '{name}' for dataset '{schema}'.")
            return metric.model_copy(update={"schema_name": schema})
        return metric
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 — the card keeps its own SQL and says nothing new
        tolerate(exc, "a card's metric could not be read; it runs the SQL it was made with",
                 counter="dashboard.card_metric")
        return None


def current_card_sql(card: StoredCard) -> str:
    """Resolve the current governed statement with the same fallback as a card run."""
    return _metric_statement(_governed_metric_of(card)) or card.sql


def _metric_statement(metric) -> str:
    if metric is None or not (metric.sql or "").strip():
        return ""
    from pramanyx.semantic.metrics import value_query
    return value_query(metric) or ""


def _metric_card_for_range(card, metric, spec, compare: bool, focus: Optional[list] = None) -> Optional[dict]:
    """A metric card read for a range the way the Briefing reads the metric — on its own dates, with
    its comparison at equal age — never cut on whatever date the profiler calls its table's main
    one. None when the metric's dates are not set, so the card falls back to the cut."""
    from pramanyx.briefing.ranges import compared_word, phrases, read_value
    from pramanyx.dashboards.host import FINAL, status_of
    from pramanyx.knowledge import period_brief
    from pramanyx.semantic import metric_time as mt

    if not mt.declared(metric):
        return None
    from pramanyx.dashboards import focus as F
    from pramanyx.semantic.metric_statement import split_grain
    # the board study — a metric is cut by one value of a column on the table its dates are on, measured as itself
    by = part = None
    cut = None
    if focus:
        grain = F.bare(split_grain(getattr(metric, "time_column", "") or "")[0] or ((getattr(metric, "tables", None) or [""])[0]))
        usable = [f for f in focus if F.bare(f.table) == grain and f.op == "eq"]
        first = usable[0] if usable else None
        if first is not None:
            by, part = first.column, str(first.value)
        cut = F.verdict([F.words(first)] if first else [],
                        [f"Not cut by {F.words(f)}: a metric is cut by one value at a time." for f in usable[1:]])
    # a filter of several values, a range or words is cut into the measurement as any other table's value is
    elsewhere = [f for f in focus or [] if F.bare(f.table) != grain or f.op != "eq"] if focus else []
    statement = None
    try:
        with period_brief.connection_runner(card.connection_id, schema_name=getattr(metric, "schema_name", None)) as (run_sql, dialect):
            # the metric's own measurement, as it ran
            statement, why = mt.measure_sql(metric, spec.windows(), dialect=dialect, by=by, part=part)
            rows: list = []
            if statement is not None and elsewhere:
                # a value on another table reaches the measurement through the links the ontology holds, on the metric's own dates
                statement, reached = F.cut_statement(statement, elsewhere, dialect, links=lambda: F.links_of(card.connection_id))
                cut = F.verdict(cut["by"] + reached["by"], [w for w in (cut["why"], reached["why"]) if w], reached.get("through"))
            if statement is not None:
                rows, why = mt.run_measure_sql(statement, run_sql, by=by)
    except Exception as exc:  # noqa: BLE001 — the cut below still answers
        tolerate(exc, "a metric card could not be measured for its range; it is cut instead",
                 counter="dashboard.card_measure")
        return None
    got = {r["window"]: r for r in rows if by is None or str(r.get("group")) == str(part)}
    value = None if why else read_value(got.get("current"))
    words = phrases(spec)
    out = {"columns": [metric.name], "rows": [[value]] if value is not None else [],
           "row_count": 1 if value is not None else 0, "caveats": [], "error": why or None,
           "value": value, "refresh": card.refresh.model_dump(),
           "scoped": {"covers": words["covers"], "standing": False, "why": "" if value is not None else
                      (why or "its data has no rows in this range"), "grain": metric.time_column},
           "metric": {"name": metric.name, "version": metric.version, "status": metric.status},
           "ran": {"sql": statement, "params": None} if statement else None,
           **({"cut": cut} if focus else {})}
    if compare:
        pv = None if why else read_value(got.get("previous"))
        out["previous"] = {"covers": words["compared_with"], "word": compared_word(spec),
                           "equal_age": status_of(spec, metric) == FINAL, "value": pv,
                           "why": "" if pv is not None else "it has no figure there"}
    return out


def _previous_figure(db, card, spec, table: str, col: str, dialect: str, execute, sql: str = "") -> dict:
    """The card's figure for the window its range is compared with, cut as the range was.
    ``value`` is None when that window has none, with ``why``; never a zero."""
    from pramanyx.briefing.ranges import compared_word, phrases
    from pramanyx.dashboards.host import FINAL, status_of
    from pramanyx.semantic.metric_statement import scoped_statement
    from pramanyx.semantic.metric_time import window_predicate

    said = {"covers": phrases(spec)["compared_with"], "word": compared_word(spec),
            "equal_age": status_of(spec, {"sql": sql or card.sql, "time_column": f"{table}.{col}"}) == FINAL, "value": None, "why": ""}
    cut, why, _ = scoped_statement(sql or card.sql, table, window_predicate(col, spec.previous_start, spec.previous_end),
                                   dialect=dialect)
    if cut is None:
        return {**said, "why": why}
    got = execute(db, cut, query_id=f"card:{card.id}:previous", schema=None)
    if got.error:
        return {**said, "why": f"its query failed: {str(got.error)[:160]}"}
    value = _scalar(got)
    return {**said, "value": value, "why": "" if value is not None else "it has no figure there"}
