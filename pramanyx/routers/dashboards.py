"""A person's dashboards in the Briefing — list, read, start, keep, go back, retire, draft, move
(Arc CT, CT-7 to CT-10; ROADMAP §3.50).

**One route calls a model** — ``POST /cockpits/draft``, when a person names an area and asks for
a draft. Every other route reads what was kept, or keeps what a person wrote, and calls none.

A dashboard is the asker's own (``pramanyx/dashboards/home.py``): the person comes from the request,
never from a parameter, so no route here can read or change someone else's. Every connection a
route names is checked by the router's guard, which is why the connection is a query parameter
on every route, the writes included.

Every write goes through ``pramanyx.dashboards.versions``, so it goes through the validator and is
kept with the person's name. A refusal is an HTTP error that carries the validator's own
sentences; it is never a 200 with nothing kept.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from pramanyx.ontology.security import acting_agent_from_request
from pramanyx.rbac.deps import gate_permission
from pramanyx.rbac.permissions import Permission
from pramanyx.security.authz import connection_owner_guard

router = APIRouter(tags=["cockpit"], dependencies=[Depends(connection_owner_guard)])

#: What a kept-or-not outcome is to a caller over HTTP.
_STATUS_CODE = {"refused": 422, "not_checked": 503, "failed": 500}


class KeepRequest(BaseModel):
    spec: Any
    note: str = ""
    #: Arc OC-4 — pin a dashboard holding pieces to the ontology release in force now, the spec unchanged or not.
    repin: bool = False


class RestoreRequest(BaseModel):
    version: int


class RetireRequest(BaseModel):
    note: str = ""


class DraftRequest(BaseModel):
    area: str
    schema_name: Optional[str] = None


class MoveRequest(BaseModel):
    canvas_id: str


class QueryRequest(BaseModel):
    """Arc AP-7 — a person's own query, how it is shown, and — when it changes a card of theirs — the card it replaces."""
    sql: str
    shown: dict[str, Any] = {}
    title: str = ""
    replaces: str = ""
    query_ref: str = Field(default="", max_length=128)
    viz: dict[str, Any] = Field(default_factory=dict, max_length=40)
    #: Arc AP-8 — the dashboard's values the query reads as ``{{name}}``, as the page holds them now: name →
    #: ``{"kind", "value"}``. Each is bound by the engine, never pasted into the statement.
    values: dict[str, dict[str, Any]] = {}
    #: A reader's filters on the table it reads (`queries.narrowed`): a dashboard's filter column reads its counts this way.
    filters: list[dict[str, Any]] = []


class AskRequest(BaseModel):
    words: str
    schema_name: Optional[str] = None
    #: The one element a change is held to, when a person asks about the piece they chose.
    target: Optional[str] = Field(default=None, max_length=120)


class PublishRequest(BaseModel):
    """Who the dashboard is published to: groups and roles, each by kind and id or name."""
    to: list[dict[str, Any]]


class QuestionKeepRequest(BaseModel):
    """A question kept on a dashboard (PENDING 54): its words, how often it is asked, and the Data Canvas answer it
    starts from, when it is kept from one."""
    question: str
    rhythm: str = "weekly"
    schema_name: Optional[str] = None
    first_run: str = ""


class QuestionRhythmRequest(BaseModel):
    rhythm: str


def _home(request: Request, connection_id: str, cockpit_id: str):
    from pramanyx.dashboards.home import Home, person_of, valid_id
    if not connection_id:
        raise HTTPException(status_code=422, detail="connection_id is required")
    if not valid_id(cockpit_id):
        raise HTTPException(status_code=404, detail="No such dashboard")
    return Home(connection_id, person_of(request), cockpit_id)


def _approved_by(request: Request) -> str:
    """Who approves a version: the person signed in, else the one this request acts for. It was the
    home's owner, which without a sign-in is nobody in particular and wrote the bare word "person"."""
    from pramanyx.security.authz import acting_person, caller, get_principal
    return acting_person(get_principal(request)) or f"user:{caller()}"


def _answer(kept, **more) -> dict:
    code = _STATUS_CODE.get(kept.status)
    if code:
        raise HTTPException(status_code=code, detail=kept.as_dict())
    return {**kept.as_dict(), **more}


def _day(value: Optional[str], what: str) -> Optional[date]:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise HTTPException(status_code=422, detail=f"{what} is an ISO day, e.g. 2026-08-17")


def _as_read(card, connection_id: str) -> dict:
    """A card as a dashboard draws it: the card, whose it is, the record it was made from, and —
    for a card made from a metric — the metric's unit and the range that unit states, read by
    the same reader the Briefing's figures are (`business_profile/validate.stated_range`)."""
    from pramanyx.business_profile.validate import stated_range
    from pramanyx.dashboards import cards
    from pramanyx.dashboards.propose import made_from
    from pramanyx.semantic.metrics import get_metric

    made = made_from(card)
    out = {**card.model_dump(), "own": card.scope == cards.OWN, "made_from": made[0] if made else "",
           "unit": "", "stated_range": None}
    if made and made[0] == "metric":
        metric = get_metric(made[1], connection_id=connection_id)
        unit = str(getattr(metric, "unit", "") or "")
        if unit:
            kind, lo, hi = stated_range(unit)
            out.update(unit=unit, stated_range={"kind": kind, "lo": lo, "hi": hi})
    return out


def _layout_order(connection_id: str, owner: str) -> list[str]:
    """The card ids in the order the person arranged them in the Briefing before dashboards had
    names: top to bottom, then left to right."""
    from pramanyx.cards.store import get_layout
    layout = get_layout(connection_id, owner) or {}
    placed = [(float((v or {}).get("y", 0) or 0), float((v or {}).get("x", 0) or 0), k)
              for k, v in layout.items() if isinstance(v, dict)]
    return [k for _, _, k in sorted(placed)]


@router.get("/dashboards")
def list_dashboards(request: Request, connection_id: str) -> dict:
    """The asker's dashboards on this connection, the cards they may place, and the canvas
    dashboards waiting to be moved here. No model call, and nothing is written."""
    from pramanyx.dashboards import cards, versions
    from pramanyx.dashboards.home import FIRST, Home, person_of
    owner = person_of(request)
    home = Home(connection_id, owner, FIRST)
    return {
        "person": owner,
        "cockpits": versions.of_person(connection_id, owner),
        "shared_cards": len(cards.shared(connection_id)),
        "own_cards": len(cards.own(home)),
        "from_canvases": versions.canvas_dashboards(connection_id),
        # when each of the asker's own pictures of an app was taken (`previews.py`): what a card's preview is asked by
        "previews": _previews_taken(connection_id, owner),
    }


def _previews_taken(connection_id: str, owner: str) -> dict[str, str]:
    from pramanyx.dashboards import previews
    try:
        return previews.taken(connection_id, owner)
    except (ValueError, OSError):                    # a connection with no catalog yet has no pictures
        return {}


@router.get("/dashboards/audiences")
def audiences(request: Request, connection_id: str) -> dict:
    """The groups the asker belongs to and the roles they hold: who they may publish a dashboard to
    (the canvas, B5). Declared before the dashboard-by-id read, which would take the word for an id."""
    from pramanyx.dashboards import sharing
    from pramanyx.dashboards.home import person_of
    return sharing.audience_of(person_of(request))


@router.get("/dashboards/shared")
def shared_dashboards(request: Request, connection_id: str, response: Response = None) -> dict:
    """The dashboards others published to a group the asker is in or a role they hold."""
    from pramanyx.dashboards import sharing
    from pramanyx.dashboards.home import person_of
    from pramanyx.metastore.sync import require_visible
    require_visible(connection_id)
    if response is not None:
        response.headers["Cache-Control"] = "private, no-store"
    reader = person_of(request)
    try:
        access = sharing.reader_access(reader)
        items = sharing.shared_with(connection_id, reader)
        require_visible(connection_id)
        if sharing.reader_access(reader) != access:
            raise HTTPException(409, "Your access changed. Reopen the dashboard.")
    except sharing.Refused as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"cockpits": [{**item, "reader_access": access} for item in items]}


def _published_read(request: Request, connection_id: str, owner: str, dashboard_id: str):
    from pramanyx.dashboards import sharing
    from pramanyx.dashboards.home import person_of
    from pramanyx.metastore.sync import require_visible

    require_visible(connection_id)
    reader = person_of(request)
    try:
        access = sharing.reader_access(reader)
        got = sharing.read_shared(connection_id, owner, dashboard_id, reader=reader)
        return got["home"], got["cockpit"], access
    except sharing.Refused as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _placed_read(request: Request, connection_id: str, owner: Optional[str], dashboard_id: Optional[str],
                 version: Optional[int], kind: str, **expected: str):
    """An independent source read retains its own rules. In a publication also
    require an exact visible placement, including the Question's seed answer."""
    if owner is None and dashboard_id is None and version is None:
        return None
    if not connection_id or not owner or not dashboard_id or not version:
        raise HTTPException(404, "Published piece unavailable.")
    _, kept, access = _published_read(request, connection_id, owner, dashboard_id)
    elements = (kept.get("spec") or {}).get("elements") or {}
    if kept["version"] == version:
        for el in elements.values():
            props = el.get("props") or {}
            if el.get("type") == kind and all((props.get(k) or "") == v for k, v in expected.items()):
                return access
    raise HTTPException(404, "Published piece unavailable.")


@router.get("/dashboards/shared/{owner}/{cockpit_id}")
def read_shared_dashboard(request: Request, owner: str, cockpit_id: str, connection_id: str,
                        preset: Optional[str] = None, start: Optional[str] = None, end: Optional[str] = None,
                        workspace_id: Optional[str] = None, response: Response = None) -> dict:
    """A published dashboard as it stands, for a reader it reaches: read-only, for the reader's own
    period; a card the reader may not read stands and says so."""
    from pramanyx.dashboards import cards, host, images
    from pramanyx.routers.investigations import resolve_currency_symbol
    if response is not None:
        response.headers["Cache-Control"] = "private, no-store"

    dashboard_id = cockpit_id
    home, kept, access = _published_read(request, connection_id, owner, dashboard_id)
    from pramanyx.discover.usage import note_opened
    note_opened(request, "dashboard", ":".join(str(v) for v in home.as_params().values()), connection_id)
    block, why = host.range_state(connection_id, preset, start=_day(start, "start"), end=_day(end, "end"),
                                  workspace_id=workspace_id)
    if block is None:
        raise HTTPException(status_code=422, detail=why)
    result = {
        **home.as_params(),
        "reader_access": access,
        "cockpit": kept,
        "cards": [{**_as_read(c, connection_id), "publication": {
            "connection": connection_id, "owner": owner, "dashboard": dashboard_id, "version": kept["version"],
        }} for c in cards.published_cards(home, kept.get("spec") or {})],
        "range": block,
        "currency_symbol": resolve_currency_symbol(connection_id, None),
        "images": images.stamps_for(connection_id, kept.get("spec")),
        "published_by": kept.get("published_by") or "",
        "published_to": kept.get("published_to") or [],
        **_pinned(connection_id, kept),
    }
    # Range resolution and assembling the visible pieces can outlast a grant.
    if _published_read(request, connection_id, owner, dashboard_id) != (home, kept, access):
        raise HTTPException(409, "The publication or your access changed. Reopen the dashboard.")
    return result


@router.post("/dashboards/shared/{owner}/{cockpit_id}/copy")
def copy_shared_dashboard(request: Request, owner: str, cockpit_id: str, connection_id: str) -> dict:
    """Start a dashboard of the asker's own from a published one: the publisher's cards copied into
    theirs, the spec kept as the new dashboard's first version. The publisher's is untouched."""
    from pramanyx.dashboards import sharing
    from pramanyx.dashboards.home import person_of
    try:
        out = sharing.copy_for(connection_id, owner, cockpit_id, reader=person_of(request),
                               approved_by=_approved_by(request))
    except sharing.Refused as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return _answer(out["kept"], cockpit_id=out["cockpit_id"], title=out["title"])


@router.get("/dashboards/from-object", dependencies=[Depends(acting_agent_from_request)])
def propose_from_object(entity: str, connection_id: str, schema_name: Optional[str] = None) -> dict:
    """What a dashboard started from ``entity`` is offered (2026-10-10): its categories as filters, its numbers as
    figures, a chart of its objects per day, a table of them and the actions declared on them — each measured through
    the object door, with a preview. Nothing is kept and no model is asked; the person ticks what they want and keeps
    it as any new dashboard is kept. Registered before ``/cockpits/{cockpit_id}``, which would otherwise take its path.
    Arc OC-7 — read as the object doors read: an agent acting for the person (``X-Pramanyx-Acting-Agent``) reads only
    what both may."""
    from pramanyx.dashboards import from_object
    from pramanyx.routers.ontology import served_ontology_graph
    from pramanyx.semantic.object_query import ObjectQueryRefused
    graph = served_ontology_graph(connection_id, schema_name)
    if graph is None:
        raise HTTPException(status_code=404, detail="No ontology is built for this connection yet.")
    try:
        with from_object.reader(connection_id, schema_name, graph) as run:
            proposal = from_object.propose(graph, entity, run)
    except ObjectQueryRefused as exc:
        raise HTTPException(status_code=422, detail={"refused": exc.reason, "available": exc.available})
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=f"The warehouse did not answer: {exc}")
    return {"connection_id": connection_id, "schema_name": graph.schema_name, **proposal}


@router.get("/dashboards/shapes")
def suggested_shapes(connection_id: str, schema_name: Optional[str] = None) -> dict:
    """Arc AP-5 — what each object suggests a dashboard be: the shape that fits it best, with a short line of why, read
    from the served ontology alone — no warehouse read, no model. Registered before ``/cockpits/{cockpit_id}``."""
    from pramanyx.dashboards import shapes
    from pramanyx.routers.ontology import served_ontology_graph
    graph = served_ontology_graph(connection_id, schema_name)
    if graph is None:
        raise HTTPException(status_code=404, detail="No ontology is built for this connection yet.")
    out = []
    for entity in graph.entities.values():
        sig = shapes.signals(graph, entity)
        best = shapes.offered(sig)[0]
        out.append({"entity": entity.api_name, "type_id": entity.id, "name": sig["name"], **best})
    return {"connection_id": connection_id, "schema_name": graph.schema_name, "objects": out}


def _read_query(connection_id: str, req: QueryRequest) -> dict:
    """Arc AP-7 — a person's query read as a card would show it: its typed columns and first rows, how long it took, and
    the card as shown — or each thing that stops it, as sentences. Nothing is kept here."""
    from pramanyx.dashboards import pieces, queries
    from pramanyx.db.connection import open_connection_for
    sql = (req.sql or "").strip()
    if not sql:
        return {"refused": ["Write a query first."]}
    try:
        shown = queries.Shown.model_validate(req.shown or {"as": "table"})
    except Exception as e:
        return {"refused": [f"How the card is shown cannot be read: {e}"]}
    # Arc AP-8 — the dashboard's values it reads, bound: refused when one holds nothing
    run_sql, params = sql, None
    if queries.params_of(sql):
        try:
            run_sql, params = queries.bind(sql, req.values)
        except queries.Refused as e:
            return {"refused": [str(e)]}
    try:
        db = open_connection_for(connection_id)
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Connection not found: {e}")
    if req.filters:
        try:
            run_sql, kept = queries.narrowed(run_sql, [queries.Narrowing.model_validate(f) for f in req.filters], queries.dialect_of(db))
        except (queries.Refused, ValueError) as e:
            return {"refused": [str(e)]}
        params = {**(params or {}), **kept} or None
    try:
        tables = queries.tables_of(sql, queries.dialect_of(db))
        try:
            graph = pieces.served_graph(connection_id)
        except Exception:
            graph = None
        refusal = queries.policy_refusal(graph, tables)
        if refusal:
            return {"refused": [refusal], "tables": tables}
        seconds = queries.time_limit(connection_id)
        probe = queries.probe(db, run_sql, seconds=seconds, params=params)
        if probe["error"]:
            return {"refused": [probe["error"]], "tables": tables}
        columns = probe["columns"]
        shown = queries.normalized(shown, columns)
        problems = queries.check(shown, columns)
        out = {"columns": columns, "rows": probe["rows"][:queries.PREVIEW_ROWS],
               "more": probe["truncated"] or len(probe["rows"]) > queries.PREVIEW_ROWS,
               "duration_ms": probe["duration_ms"], "caveats": probe["caveats"], "tables": tables, "setup": shown.said(),
               "reads": queries.params_of(sql)}
        if problems:
            return {**out, "refused": problems}
        ran = queries.run(db, run_sql, shown, columns, seconds=seconds, params=params)
        if ran["error"]:
            return {**out, "refused": [ran["error"]]}
        return {**out, "refused": [], "shown": ran["shown"]}
    finally:
        try:
            db.close()
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "dashboard query: connection close failed after a preview", counter="cockpit.query_close")


class FilterValuesRequest(BaseModel):
    """What a global filter offers: the values of a column, or the numbers it runs between."""
    table: str = Field(min_length=1, max_length=200)
    column: str = Field(min_length=1, max_length=200)
    read: Literal["values", "range"] = "values"
    #: What the dashboard's other filters hold (v20): a linked filter offers only what they leave.
    focus: list[dict[str, Any]] = Field(default_factory=list)


#: The most values a global filter lists; past them it says there are more.
FILTER_VALUES = 200


def _filter_tables(connection_id: str) -> tuple[dict[str, list[tuple[str, str]]], str]:
    """The connection's tables and their typed columns, as the query page reads them, and the dialect it speaks."""
    from pramanyx.dashboards import queries
    from pramanyx.db.connection import open_connection_for
    from pramanyx.db.schema_render import typed_tables
    from pramanyx.routers._shared import get_schema_cached
    try:
        db = open_connection_for(connection_id)
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Connection not found: {e}")
    try:
        return typed_tables(get_schema_cached(connection_id, db)), queries.dialect_of(db)
    finally:
        db.close()


def _filter_rows(connection_id: str, sql: str) -> list:
    """A filter's own statement, through the door a person's query goes through: read-only, under the connection's time limit
    and the ontology's policies. What stops it is said."""
    from pramanyx.dashboards import pieces, queries
    from pramanyx.db.connection import open_connection_for
    db = open_connection_for(connection_id)
    try:
        try:
            graph = pieces.served_graph(connection_id)
        except Exception:  # noqa: BLE001 — no ontology is no policy, as a person's own query reads it
            graph = None
        refusal = queries.policy_refusal(graph, queries.tables_of(sql, queries.dialect_of(db)))
        if refusal:
            raise HTTPException(status_code=422, detail={"refused": [refusal]})
        probe = queries.probe(db, sql, seconds=queries.time_limit(connection_id), rows=FILTER_VALUES + 1)
        if probe["error"]:
            raise HTTPException(status_code=422, detail={"refused": [probe["error"]]})
        return probe["rows"]
    finally:
        db.close()


@router.get("/dashboards/filters/fields")
def filter_fields(connection_id: str) -> dict:
    """The tables a global filter may read and the columns it may filter, each with its kind. A column whose name a filter
    cannot hold is counted, never silently dropped."""
    from pramanyx.dashboards.queries import kind_of
    tables, _ = _filter_tables(connection_id)
    simple = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")               # what a focus may name (`focus.Focus.column`)
    out = []
    for table, columns in tables.items():
        # a sheet's row number is the platform's own, never a field of the data
        own = [c for c in columns if c[0] != "_row"]
        held = [c for c in own if simple.match(c[0])]
        out.append({"table": table, "columns": [{"name": n, "type": t, "kind": kind_of(t)} for n, t in held],
                    "left_out": len(own) - len(held)})
    return {"tables": sorted(out, key=lambda t: t["table"].lower())}


@router.post("/dashboards/filters/values")
def filter_values(connection_id: str, req: FilterValuesRequest) -> dict:
    """What a global filter offers a reader, read through the connection's own door: the commonest values of a column with how
    many rows hold each, or the least and the most of a column of numbers."""
    from sqlglot import exp

    tables, dialect = _filter_tables(connection_id)
    columns = tables.get(req.table)
    if columns is None or req.column not in {c[0] for c in columns}:
        raise HTTPException(status_code=422, detail={"refused": [f"This connection has no column {req.column} on {req.table}."]})
    source = exp.to_table(req.table, dialect=dialect or None)
    col = exp.column(req.column, quoted=True)
    if req.read == "range":
        sql = exp.select(exp.Min(this=col).as_("low"), exp.Max(this=col.copy()).as_("high")).from_(source).sql(dialect=dialect or None)
    else:
        sql = (exp.select(col.as_("value"), exp.Count(this=exp.Star()).as_("n")).from_(source).where(col.copy().is_(exp.null()).not_())
               .group_by(exp.Literal.number(1)).order_by("n DESC").limit(FILTER_VALUES + 1).sql(dialect=dialect or None))
    if req.focus:
        from pramanyx.dashboards.focus import cut_statement, links_of, parsed
        try:
            held = parsed(req.focus)
        except ValueError as e:
            raise HTTPException(status_code=422, detail={"refused": [str(e)[:300]]}) from e
        # a filter this column cannot be reached from narrows nothing here, as it cuts nothing on a card
        sql, _ = cut_statement(sql, held, dialect or None, links=lambda: links_of(connection_id))
    rows = _filter_rows(connection_id, sql)
    if req.read == "range":
        low, high = (rows[0] if rows else [None, None])[:2]
        return {"low": low, "high": high}
    return {"values": [{"value": r[0], "n": r[1]} for r in rows[:FILTER_VALUES]], "more": len(rows) > FILTER_VALUES}


@router.post("/dashboards/queries/preview")
def preview_query(connection_id: str, req: QueryRequest) -> dict:
    """Arc AP-7 — run a person's own query as the builder would keep it, and say what it returns and how it would be
    shown — or what stops it. Nothing is kept. It runs through the connection's own door, read-only, stopped after the
    connection's time limit. Registered before ``/cockpits/{cockpit_id}``."""
    return {"connection_id": connection_id, **_read_query(connection_id, req)}


def _from_saved(request: Request, connection_id: str, req: QueryRequest) -> QueryRequest:
    """A private snapshot, with a verified reference to the statement it came from."""
    from pramanyx.org.context import current_actor
    from pramanyx.savedquery.store import get_saved_query
    from pramanyx.security.authz import check_owner, get_principal
    from pramanyx.sql.params import dashboard_sql

    check_owner("saved_query", req.query_ref, get_principal(request))
    saved = get_saved_query(req.query_ref)
    if not saved or saved.connection_id != connection_id or not saved.owner or saved.owner != current_actor():
        raise HTTPException(404, "Open a saved query of your own on this connection.")
    if saved.sql != req.sql or req.filters or req.replaces:
        raise HTTPException(409, "Reopen the saved query and run it in full before creating a dashboard.")
    try:
        sql = dashboard_sql(saved.sql.strip().removesuffix(";"), req.values)
    except ValueError as exc:
        raise HTTPException(422, detail={"refused": [str(exc)]}) from exc
    return req.model_copy(update={"sql": sql})


def _query_card(request: Request, connection_id: str, req: QueryRequest, old=None):
    """Run and validate the same query for standalone cards and new dashboards. No writes."""
    from pramanyx.cards import doors
    from pramanyx.cards.models import StoredCard
    if req.query_ref:
        req = _from_saved(request, connection_id, req)
    read = _read_query(connection_id, req)
    if read.get("refused"):
        raise HTTPException(status_code=422, detail={"refused": read["refused"]})
    setup = read["setup"]
    # a card changed keeps how its chart is dressed — its number format, reference lines, a line's shape — which the
    # chart editor sets beside the setup (2026-11-19: a dataset's statement changed re-keeps every chart built on it)
    dressed = (old.render or {}).get("viz") if old is not None and isinstance(old.render, dict) else None
    if req.query_ref:
        # Only chart presentation settings may accompany a saved statement.
        allowed = {"type", "orient", "showLabels", "numberFormat", "legend", "xTitle", "yTitle", "tooltipOff",
                   "refLines", "lineShape", "lineWidth", "dateFormat", "markers", "yMin", "yMax", "yLog", "sortBy", "top"}
        dressed = {k: v for k, v in req.viz.items() if k in allowed}
    card = StoredCard(connection_id=connection_id, source="authored", kind="kpi" if setup["as"] == "figure" else "chart",
                         title=doors.clip_title(req.title or "", old.title if old else "Your own query"),
                         query_ref=req.query_ref or (old.query_ref if old and old.sql == req.sql.strip() else None),
                         sql=req.sql.strip(), render={"shown": setup, "columns": read["columns"],
                                                      **({"viz": dressed} if isinstance(dressed, dict) and dressed else {})})
    return card, read


# The ordinary dashboard write floor applies in addition to the SQL permission.
@router.post("/dashboards/queries/start", status_code=201, dependencies=[gate_permission(Permission.ANALYSIS_RUN)])
def start_query_dashboard(request: Request, connection_id: str, req: QueryRequest) -> dict:
    """Keep a saved query's private chart and first private draft together."""
    from pramanyx.cards.store import new_private_card
    from pramanyx.dashboards import versions
    from pramanyx.dashboards.home import new_id

    if not req.query_ref:
        raise HTTPException(422, "Open a saved query before creating a dashboard.")
    home = _home(request, connection_id, new_id(req.title))
    chart, read = _query_card(request, connection_id, req)
    card = new_private_card(chart, home.owner)
    title = req.title.strip()[:120] or card.title
    key = f"card-{card.id}"
    spec = {"root": "cockpit", "values": req.values, "elements": {
        "cockpit": {"type": "Cockpit", "props": {"title": title}, "children": ["sec"]},
        "sec": {"type": "Section", "props": {"title": title, "columns": 3}, "children": [key]},
        key: {"type": "Card", "props": {"card": card.id, "size": "full"}, "children": []},
    }}
    kept = versions.keep(home, spec, approved_by=_approved_by(request), source="a person's own hand",
                         note="From a saved SQL query", written_by_model=False, new_card=card)
    return _answer(kept, cockpit_id=home.cockpit_id, card=_as_read(card, connection_id), preview=read)


@router.post("/dashboards/queries", status_code=201)
def keep_query(request: Request, connection_id: str, req: QueryRequest) -> dict:
    """Arc AP-7 — keep a person's own query as a card of theirs, as it is to be shown. The query is run first and the
    setup checked against what it returns; a refusal says why and keeps nothing. A change to a card of theirs is a new
    card, and the one it replaces is superseded, never deleted — so a dashboard's earlier versions still read their own."""
    from pramanyx.dashboards import cards
    from pramanyx.dashboards.home import FIRST, Home, person_of
    from pramanyx.cards.store import get_card, upsert_card
    home = Home(connection_id, person_of(request), FIRST)
    old = None
    if req.replaces:
        old = get_card(req.replaces)
        if old is None or (old.scope, old.scope_ref) != (cards.OWN, home.owner) or old.connection_id != connection_id:
            raise HTTPException(status_code=422, detail={"refused": ["Only a card of your own on this connection is changed here."]})
    card, read = _query_card(request, connection_id, req, old)
    try:
        saved = cards.place(home, card)
    except cards.Refused as e:
        raise HTTPException(status_code=422, detail={"refused": [str(e)]})
    if old is not None:
        upsert_card(old.model_copy(update={"provenance": old.provenance.model_copy(update={"superseded_by": saved.id})}))
    return {"card": _as_read(saved, connection_id), "preview": read}


@router.post("/dashboards/questions", status_code=201)
def keep_question(body: QuestionKeepRequest, connection_id: str) -> dict:
    """Keep a question for a dashboard: its automation, asked on its rhythm (weekly by default) or only when asked.
    Nothing is asked now — the first answer comes on its schedule, or is the Data Canvas answer it starts from."""
    from pramanyx.dashboards import questions
    try:
        return questions.keep(connection_id=connection_id, question=body.question, rhythm=body.rhythm,
                              schema=body.schema_name, first_run=body.first_run)
    except questions.QuestionRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/dashboards/questions/cost")
def question_cost(connection_id: str) -> dict:
    """What one answer costs on this connection, from this install's own metered runs — said before a question is kept.
    Registered before the read below, which would otherwise take "cost" for a question's id."""
    from pramanyx.record.inquiry import run_cost_estimate
    return run_cost_estimate(connection_id)


@router.get("/dashboards/questions/{automation_id}")
def read_question(request: Request, response: Response, automation_id: str, first: str = "",
                  connection_id: str = "", owner: Optional[str] = None, dashboard_id: Optional[str] = None,
                  version: Optional[int] = None) -> dict:
    """A question as a dashboard shows it — its latest answer in full and every answer in a line. No model call."""
    from pramanyx.dashboards import questions

    def resolve():
        return _placed_read(request, connection_id, owner, dashboard_id, version, "Question",
                            automation=automation_id, first=first)

    access = resolve()
    try:
        answer = questions.read(automation_id, first=first)
    except questions.QuestionRefused as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if access is not None:
        if resolve() != access:
            raise HTTPException(409, "Your access changed. Reopen the dashboard.")
        response.headers["Cache-Control"] = "private, no-store"
    return answer


@router.post("/dashboards/questions/{automation_id}/ask")
def ask_question_now(automation_id: str) -> dict:
    """Ask it now: a full agent run, through the gates its schedule uses. A person's click, never a page's load."""
    from pramanyx.dashboards import questions
    try:
        return questions.ask_now(automation_id)
    except questions.QuestionRefused as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.put("/dashboards/questions/{automation_id}/rhythm")
def set_question_rhythm(automation_id: str, body: QuestionRhythmRequest) -> dict:
    from pramanyx.dashboards import questions
    try:
        return questions.set_rhythm(automation_id, body.rhythm)
    except questions.QuestionRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/dashboards/{cockpit_id}")
def read_dashboard(request: Request, cockpit_id: str, connection_id: str, preset: Optional[str] = None,
                 start: Optional[str] = None, end: Optional[str] = None,
                 workspace_id: Optional[str] = None) -> dict:
    """One of the asker's dashboards as it stands: its newest version with its spec, every card
    it may place (theirs and the connection's), the range it is read for, and its history."""
    from pramanyx.dashboards import cards, host, images, versions
    from pramanyx.routers.investigations import resolve_currency_symbol
    home = _home(request, connection_id, cockpit_id)
    kept = versions.latest(home)
    if kept is None:
        raise HTTPException(status_code=404, detail="No such dashboard")
    block, why = host.range_state(connection_id, preset, start=_day(start, "start"), end=_day(end, "end"),
                                  workspace_id=workspace_id)
    if block is None:
        raise HTTPException(status_code=422, detail=why)
    held = cards.cards_of(home)
    withheld = cards.not_offered(home, held, kept.get("cards") or [])
    from pramanyx.discover.usage import note_opened
    # Discover's id for a dashboard is its connection, its owner and its id, in that order — as its home says them
    note_opened(request, "dashboard", ":".join(str(v) for v in home.as_params().values()), connection_id)
    return {
        **home.as_params(),
        "cockpit": kept,
        "cards": [{**_as_read(c, connection_id), "not_offered": withheld.get(c.id, "")} for c in held],
        "range": block,
        "history": versions.history(home),
        "currency_symbol": resolve_currency_symbol(connection_id, None),
        # What the spec's images are, from the volume's own rows; one the dashboard may not show says why.
        "images": images.stamps_for(connection_id, kept.get("spec")),
        **_pinned(connection_id, kept),
    }


def _pinned(connection_id: str, kept: dict) -> dict:
    """Arc OC-4 — for a dashboard holding pieces bound to the ontology: the release it was composed against, the one in
    force, and every change between them that touches what its pieces read. Nothing at all for one without them."""
    from pramanyx.dashboards.pieces import since
    said = since(connection_id, kept.get("spec"), str(kept.get("ontology_release") or ""))
    return {"ontology": said} if said is not None else {}


@router.post("/dashboards/images")
async def upload_image(request: Request, connection_id: str, file: UploadFile) -> dict:
    """Take an image into this connection's dashboard volume — PNG, JPEG, GIF, WebP or SVG, up to
    5 MB, read from its bytes — to be placed on a dashboard by the object id this answers with.
    By hand only: no model uploads an image."""
    from pramanyx.dashboards import images
    data = await file.read()
    try:
        return images.put_image(connection_id, file.filename or "image", data, file.content_type or "",
                                uploaded_by=_approved_by(request))
    except images.Refused as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.get("/dashboards/images/{object_id}")
def read_image(request: Request, object_id: str, connection_id: str, owner: Optional[str] = None,
               dashboard_id: Optional[str] = None, version: Optional[int] = None) -> Response:
    """An image a dashboard on this connection places, as bytes, with the reader's own access."""
    from pramanyx.dashboards import images

    def resolve():
        return _placed_read(request, connection_id, owner, dashboard_id, version, "Image", object=object_id)

    access = resolve()
    try:
        data, content_type = images.read_image(connection_id, object_id)
    except images.Refused as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    if access is not None and resolve() != access:
        raise HTTPException(409, "Your access changed. Reopen the dashboard.")
    headers = {"Content-Disposition": "inline", "X-Content-Type-Options": "nosniff",
               "Cache-Control": "private, no-store" if access is not None else "private, max-age=3600"}
    if content_type == "image/svg+xml":
        # Drawn in an <img>, nothing in it runs; opened on its own, this says the same.
        headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    return Response(content=data, media_type=content_type, headers=headers)


@router.put("/dashboards/{dashboard_id}/preview")
async def keep_preview(request: Request, dashboard_id: str, connection_id: str) -> dict:
    """Keep the asker's picture of one of their apps, as they see it now — taken by their own browser once every piece
    has been read — for the Apps list. Kept as theirs alone: no one else is shown it (`previews.py`)."""
    from pramanyx.dashboards import previews
    from pramanyx.dashboards.home import person_of, valid_id
    if not valid_id(dashboard_id):
        raise HTTPException(status_code=404, detail="No such app")
    data = await request.body()
    try:
        return previews.put(connection_id, person_of(request), dashboard_id, data)
    except previews.Refused as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.get("/dashboards/{dashboard_id}/preview")
def read_preview(request: Request, dashboard_id: str, connection_id: str) -> Response:
    """The asker's own picture of an app, or 404 when they have none yet — the card then draws its layout."""
    from pramanyx.dashboards import previews
    from pramanyx.dashboards.home import person_of
    got = previews.read(connection_id, person_of(request), dashboard_id)
    if got is None:
        raise HTTPException(status_code=404, detail="No preview yet: it is taken when the app is next opened.")
    data, content_type = got
    return Response(content=data, media_type=content_type,
                    headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"})


@router.put("/dashboards/{cockpit_id}")
def keep_dashboard(request: Request, cockpit_id: str, connection_id: str, req: KeepRequest) -> dict:
    """Keep a spec the person wrote — a card moved, a section renamed — as the dashboard's next
    version, or a refusal with the reasons."""
    from pramanyx.dashboards import versions
    home = _home(request, connection_id, cockpit_id)
    return _answer(versions.keep(home, req.spec, approved_by=_approved_by(request),
                                 source="a person's own hand", note=req.note, written_by_model=False,
                                 repin=req.repin),
                   cockpit_id=home.cockpit_id)


@router.post("/dashboards/start")
def start_first(request: Request, connection_id: str) -> dict:
    """Start "My dashboard" from the cards pinned in the Briefing before dashboards had names, in the
    order the person arranged them. Written by code, kept like any other spec."""
    from pramanyx.dashboards import cards, compose, versions
    from pramanyx.dashboards.home import FIRST
    home = _home(request, connection_id, FIRST)
    if versions.latest(home) is not None:
        raise HTTPException(status_code=409, detail={
            "status": "refused", "kept": False, "version": None, "artifact_id": "",
            "sentences": ['You already have "My dashboard". Its history is kept; go back to a version from there.']})
    held = cards.cards_of(home)
    if not held:
        raise HTTPException(status_code=422, detail={
            "status": "refused", "kept": False, "version": None, "artifact_id": "",
            "sentences": ["There are no pinned cards to start from. Name an area to draft a dashboard instead."]})
    spec = compose.default_spec("My dashboard", held, order=_layout_order(connection_id, home.owner))
    return _answer(versions.keep(home, spec, approved_by=_approved_by(request),
                                 source="started from the cards pinned in the Briefing",
                                 written_by_model=False),
                   cockpit_id=home.cockpit_id)


@router.post("/dashboards/draft")
def draft_dashboard(request: Request, connection_id: str, req: DraftRequest) -> dict:
    """⚑ Spends model calls. Draft a new dashboard for the area the person named: one short
    model run with the drafting tool alone. What comes back is a proposal to keep or not, or
    the reasons none was drafted — never a dashboard changed."""
    from pramanyx.dashboards.ask import draft_for_area
    from pramanyx.dashboards.home import person_of
    return draft_for_area(connection_id, person_of(request), req.area, schema=req.schema_name)


@router.post("/dashboards/draft/stream")
def draft_dashboard_stream(request: Request, connection_id: str, req: DraftRequest) -> StreamingResponse:
    """⚑ Spends model calls. The same draft, told as it is made, so a person can see the work happening. Leaving stops the
    spending at the next step, and nothing is kept until the person keeps it."""
    from pramanyx.dashboards.ask import draft_frames
    from pramanyx.dashboards.home import person_of
    return StreamingResponse(draft_frames(connection_id, person_of(request), req.area, schema=req.schema_name),
                             media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/dashboards/move")
def move_dashboard(request: Request, connection_id: str, req: MoveRequest) -> dict:
    """Move a canvas's dashboard to the asker's Briefing. One act: the cards it places become
    theirs, its spec their dashboard's first version, and the canvas's is retired with a note."""
    from pramanyx.dashboards.home import person_of
    from pramanyx.dashboards.move import move_from_canvas
    out = move_from_canvas(req.canvas_id, connection_id=connection_id, owner=person_of(request))
    if not out["moved"]:
        raise HTTPException(status_code=422, detail=out)
    return out


@router.post("/dashboards/{cockpit_id}/ask")
def ask_dashboard(request: Request, cockpit_id: str, connection_id: str, req: AskRequest) -> dict:
    """⚑ Spends model calls. A change to one of the asker's dashboards, asked for in words — add a
    finding, move or resize an element, take a note off, share it with a team. One short model
    run with the drafting tool alone; what comes back is a proposal to keep or not."""
    from pramanyx.dashboards.ask import edit_in_words
    from pramanyx.dashboards.home import person_of
    home = _home(request, connection_id, cockpit_id)
    return edit_in_words(connection_id, person_of(request), home.cockpit_id, req.words, schema=req.schema_name, target=req.target)


@router.post("/dashboards/{dashboard_id}/ask/stream")
def ask_dashboard_stream(request: Request, dashboard_id: str, connection_id: str, req: AskRequest) -> StreamingResponse:
    """⚑ Spends model calls. The same change, told as it is drafted, so a person beside the dashboard can see the work. Leaving
    stops the spending at the next step, and nothing changes until the person allows it."""
    from pramanyx.dashboards.ask import change_frames
    from pramanyx.dashboards.home import person_of
    _home(request, connection_id, dashboard_id)       # refuses a dashboard id that is not a dashboard's
    return StreamingResponse(change_frames(connection_id, person_of(request), dashboard_id, req.words, schema=req.schema_name,
                                           target=req.target),
                             media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/dashboards/{dashboard_id}/export")
def export_dashboard(request: Request, dashboard_id: str, connection_id: str) -> dict:
    """The dashboard as it stands, as a JSON file's contents: its spec and the cards it places, each with its source."""
    from pramanyx.dashboards.transfer import export_of
    out = export_of(_home(request, connection_id, dashboard_id))
    if out is None:
        raise HTTPException(status_code=404, detail="There is no dashboard here to export.")
    return out


@router.post("/dashboards/import", status_code=201)
def import_dashboard(request: Request, connection_id: str, doc: dict[str, Any]) -> dict:
    """A dashboard file read into the asker's dashboards on this connection. All of it or none: whatever does not resolve here
    is refused by name, with a 422 and nothing made."""
    from pramanyx.dashboards.home import person_of
    from pramanyx.dashboards.transfer import import_into
    out = import_into(connection_id, person_of(request), doc, approved_by=_approved_by(request))
    if not out["imported"]:
        raise HTTPException(status_code=422, detail=out)
    return out


@router.post("/dashboards/{cockpit_id}/publish")
def publish_dashboard(request: Request, cockpit_id: str, connection_id: str, req: PublishRequest) -> dict:
    """Publish the dashboard as it stands to groups the asker belongs to and roles they may publish
    to. A version, under their name; a reader sees it under "Shared with you"."""
    from pramanyx.dashboards import sharing, versions
    from pramanyx.dashboards.home import person_of
    home = _home(request, connection_id, cockpit_id)
    targets: list[dict] = []
    for raw in req.to:
        hit, why = sharing.may_publish_to(person_of(request), raw)
        if hit is None:
            raise HTTPException(status_code=422, detail={"status": "refused", "kept": False, "version": None,
                                                         "artifact_id": "", "sentences": [why]})
        if hit not in targets:
            targets.append(hit)
    if not targets:
        raise HTTPException(status_code=422, detail={"status": "refused", "kept": False, "version": None,
                                                     "artifact_id": "", "sentences": ["Name a group or a role to publish to."]})
    return _answer(versions.publish(home, targets, approved_by=_approved_by(request)), cockpit_id=home.cockpit_id)


@router.post("/dashboards/{cockpit_id}/unpublish")
def unpublish_dashboard(request: Request, cockpit_id: str, connection_id: str) -> dict:
    """Stop sharing a dashboard. A version too: its history says when it reached whom."""
    from pramanyx.dashboards import versions
    home = _home(request, connection_id, cockpit_id)
    return _answer(versions.publish(home, [], approved_by=_approved_by(request)), cockpit_id=home.cockpit_id)


@router.post("/dashboards/{cockpit_id}/restore")
def restore_dashboard(request: Request, cockpit_id: str, connection_id: str, req: RestoreRequest) -> dict:
    """Go back to an earlier version. It is kept again as the newest, checked against the
    cards as they are today."""
    from pramanyx.dashboards import versions
    home = _home(request, connection_id, cockpit_id)
    return _answer(versions.restore(home, req.version, approved_by=_approved_by(request)),
                   cockpit_id=home.cockpit_id)


@router.post("/dashboards/{cockpit_id}/retire")
def retire_dashboard(request: Request, cockpit_id: str, connection_id: str, req: RetireRequest) -> dict:
    """Retire a dashboard. Its history stays."""
    from pramanyx.dashboards import versions
    home = _home(request, connection_id, cockpit_id)
    return _answer(versions.retire(home, approved_by=_approved_by(request), note=req.note),
                   cockpit_id=home.cockpit_id)
