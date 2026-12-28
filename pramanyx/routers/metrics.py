"""Metrics catalog, health scorecard, and playbook endpoints."""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from pramanyx.db.admission import reserve
from pramanyx.routers import metric_comparison
from pramanyx.licensing import Capability, gate
from pramanyx.orgsettings.models import AreaDeclaration

logger = logging.getLogger(__name__)

from pramanyx.semantic.metrics import (
    ALL_DATASETS,
    GLOBAL_CONNECTION,
    MetricDefinition,
    compute_value,
    definition_at,
    delete_metric,
    get_metric,
    home_schema,
    is_org_scope,
    list_metrics,
    move_metric,
    org_scope,
    organisation_visible,
    same_dataset,
    save_metric,
    validate_metric,
    check_freshness,
)
from pramanyx.semantic.decision_brief import BriefEdit, annotations
from pramanyx.security.authz import caller, connection_owner_guard

#: DATA-06 — every connection a door of this router names belongs to the caller's org (identity on).
router = APIRouter(tags=["metrics"], dependencies=[Depends(connection_owner_guard)])
router.include_router(metric_comparison.router)

#: G1 — transition verbs that map onto a DECLARED governed action, and the action each one
#: is. Module-level rather than a local dict so the enforcement ratchet can see it: an action
#: guarded through a lookup is still enforced, but a check that only reads literal
#: ``guard("…")`` arguments would call it a gap and push the code into whatever shape the
#: check could parse. The ratchet reads this mapping instead.
#:
#: Verbs absent here (``deprecate``) are left to the existing transition validation rather
#: than reclassified HIGH by ``classify``'s fail-safe — widening the gate is its own
#: governance decision, and G1 is about closing declared gaps.
GUARDED_TRANSITIONS = {"approve": "metric.approve", "propose": "metric.propose"}


class MetricRequest(BaseModel):
    name: str
    #: WHICH connection this definition governs. The store has always keyed metrics by
    #: the (connection, name) PAIR — this model did not carry the field, so every write
    #: through the API fell back to the model default `"*"` and became global. Two
    #: consequences, both seen live: a second connection could never hold its own
    #: `revenue` (the duplicate check 409'd on the name alone), and EDITING a
    #: connection-scoped metric silently re-wrote it as global — which is how theLook's
    #: `sales_volume_by_category`, whose SQL reads `inventory_items`, appeared in
    #: LuxExperience's catalogue where that table does not exist.
    #:
    #: Two e-commerce businesses do not share a formula; the tables and columns differ.
    #: `"*"` stays the default so an intentionally global house metric is still one call.
    connection: str = GLOBAL_CONNECTION
    #: The dataset it belongs to (`MetricDefinition.schema_name`); ``"*"`` — every dataset of the
    #: connection. Sending another dataset than the one addressed moves the definition there.
    schema_name: Optional[str] = None
    label: str
    sql: str = ""
    #: The structured form (M1): when ``measure`` and ``source`` are sent, ``sql`` is composed from them and the sent
    #: one is not read (`_compose_structured`).
    source: Optional[str] = None
    measure: Optional[str] = None
    #: M3 — how its figure runs across periods: {"kind": cumulative | trailing | offset | first | last, "n"}
    window: Optional[dict] = None
    tables: list[str] = []
    dimensions: list[str] = []
    filters: list[str] = []
    unit: Optional[str] = None
    caveats: Optional[str] = None
    #: `additive` | `non_additive`. Not carried by this model before, so every edit erased it.
    additivity: Optional[str] = None
    target_value: Optional[float] = None
    warning_threshold: Optional[float] = None
    critical_threshold: Optional[float] = None
    target_direction: Optional[str] = None
    target_period: Optional[str] = None
    benchmark_source: Optional[str] = None
    # Governance fields (M21)
    owner: Optional[str] = None
    freshness_sla: Optional[str] = None
    freshness_check_sql: Optional[str] = None
    quality_tests: list[str] = []
    lineage: list[str] = []
    wrong_usage_examples: list[str] = []
    #: IGNORED. Approval is stamped by the approve transition with the person signed in — a create
    #: that carried `approved_by` used to land already approved, and an edit's typed value was
    #: silently overwritten. Kept so an older client that still sends them is not refused.
    approved_by: Optional[str] = None
    approved_at: Optional[str] = None
    # Arc BR-2 — a person's correction of the time fields; sending them stamps the editor
    # as the one who confirmed them (`time_confirmed_by`).
    time_column: Optional[str] = None
    time_kind: Optional[str] = None
    outcome_column: Optional[str] = None
    until_column: Optional[str] = None
    settles_after_days: Optional[int] = None
    time_grain: Optional[str] = None
    #: IGNORED — stamped by the server with the person signed in (see `_stamp_time_edit`).
    time_confirmed_by: Optional[str] = None


def _require_catalog(connection_id: str) -> None:
    from pramanyx.metastore import scoped_to_workspace
    if not scoped_to_workspace([{"connection_id": connection_id}]):
        raise HTTPException(404, "This connection is unavailable in this workspace.")


@router.get("/metrics")
def get_metrics(connection_id: Optional[str] = None, schema: Optional[str] = None):
    """The registry, optionally narrowed to one connection.

    `connection_id` applies `list_metrics`' own connection-shadows-global rule (own · folded ·
    the connection's ORGANISATION · global). It stays OPTIONAL so every existing caller is
    byte-identical: making it required would turn a re-key into a caller migration, and each
    unconverted site becomes a silent global read that looks correct (the same reasoning
    `list_metrics` records for its own default). Unscoped, with identity on, the list is the
    caller's organisation's: the global rows, its `org:` rows and its visible connections' —
    never another organisation's (the 2027 study §E item 2)."""
    from pramanyx.semantic.metric_structure import groupable, structured
    from pramanyx.semantic.metric_time import measurable
    if connection_id:
        _require_catalog(connection_id)
    rows = (list_metrics(connection_id=connection_id, schema_name=schema) if schema
            else list_metrics(connection_id=connection_id))
    # `home_schema` — the dataset each belongs to, resolved as the store resolves it (a definition
    # that names none belongs to the one its SQL reads), so a client matches a catalogue row to its
    # definition by dataset and name, never by name alone. `measurable` — whether its dates can
    # measure it, and why not: a date on a table the statement does not read stood as "✓ measured"
    # on the Metrics tab for two days (Gross Margin %, LuxExperience, 2026-10-15).
    out = []
    # M4 — the words a metric is known by and the format its figures are shown in, from the vocabulary store, one read
    # per connection
    from pramanyx.ontology import vocabulary
    words: dict[str, dict] = {}

    def _words(conn: str) -> dict:
        if conn not in words:
            try:
                data = vocabulary.read_vocabulary(conn) if conn and conn != GLOBAL_CONNECTION else {}
                words[conn] = {"synonyms": vocabulary.metric_words(conn) if data else {},
                               "formats": dict((data or {}).get("formats") or {})}
            except Exception as exc:  # noqa: BLE001 — the metric is listed without its words
                from pramanyx.kernel.errors import tolerate
                tolerate(exc, "metrics list: the vocabulary could not be read", counter="metrics.vocabulary")
                words[conn] = {"synonyms": {}, "formats": {}}
        return words[conn]
    from pramanyx.semantic.execution_plan import definition_digest
    if not connection_id:
        from pramanyx.metastore.sync import accessible_catalog_ids
        from pramanyx.workspace.context import current_workspace_id
        allowed = accessible_catalog_ids(current_workspace_id())
        rows = [m for m in organisation_visible(rows)
                if allowed is None or m.connection == GLOBAL_CONNECTION
                or is_org_scope(m.connection) or m.connection in allowed]
    for m in rows:
        ok, why = measurable(m)
        can_group, group_why = groupable(m)
        known = _words(m.connection)
        out.append({**m.model_dump(), "definition_digest": definition_digest(m),
                    "home_schema": home_schema(m), "measurable": ok, "measurable_why": why,
                    # what its figures said when they were last read (`metric_gates`, within the hour): an approved
                    # metric with no figure in any month is not "measured" (theLook's cart-to-order rate, 2026-12-08)
                    "figure_check": _figure_check(m),
                    # M1: a structured metric may be grouped by any dimension; a statement says why not
                    "structured": structured(m), "groupable": can_group, "groupable_why": group_why,
                    "synonyms": known["synonyms"].get(m.name, []), "format": known["formats"].get(f"metric:{m.name}"),
                    # A2b: an answer the context-layer eval showed using its formula, within its window — its standing
                    "measured": _measured(m),
                    # 2026-11-26: what its name promises that its formula does not do, and who wrote it when a model did
                    "name_check": _name_check(m), "written_by": _written_by(m)})
    return out


# The path parameter is `conn_id`, not `connection_id`: `require_capability` (the `gate`
# below) declares `connection_id` as a QUERY parameter, and FastAPI refuses a name declared
# both ways on one route. `connection_owner_guard` accepts either spelling, so DATA-06
# ownership is enforced on these doors exactly as on the rest of the router.
def _name_check(m) -> list[str]:
    from pramanyx.semantic.metric_name_check import mismatches
    return mismatches(m)


def _written_by(m) -> str:
    from pramanyx.semantic.metric_name_check import model_written
    return model_written(m)


def _measured(m) -> Optional[dict]:
    """The context-layer eval's pass on an approved metric, if one stands (`evals.context_layer.measured_metric`)."""
    if getattr(m, "status", "") != "approved" or not m.connection:
        return None
    try:
        from pramanyx.evals.context_layer import measured_metric
        return measured_metric(m.connection, m.name)
    except Exception as exc:  # noqa: BLE001 — unread, not measured: nothing is claimed of it
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "metrics list: the eval verdict could not be read", counter="metrics.measured")
        return None


def _declared_schema(conn_id: str) -> Optional[str]:
    """The schema a connection is registered on, or None.

    The explorer keeps a connection's suggested metrics on its business profile, keyed by
    (connection, schema). A caller that names no schema read the bare key, so a connection
    registered on one schema showed none of them: theLook's Semantic Layer listed 0 explorer
    metrics where its `thelook` profile holds 3 (2026-10-07). Only when that schema HAS a
    profile of its own: a connection whose only profile is the bare one keeps reading it. A
    connection with no declared schema (a multi-dataset workspace) is unchanged — its caller
    must say which dataset."""
    try:
        from pramanyx.business_profile import store as profile_store
        from pramanyx.db.registry import get_meta
        declared = (get_meta(conn_id) or {}).get("schema_name") or None
        if declared and profile_store.load_raw(conn_id, declared) is not None:
            return declared
    except Exception as exc:  # noqa: BLE001 — an unknown connection keeps the bare read
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the connection's declared schema could not be read; the catalogue reads the bare key",
                 counter="metrics.catalogue_declared_schema")
    return None


@router.get("/metrics/catalogue/{conn_id}")
def get_metric_catalogue(conn_id: str, schema: Optional[str] = None):
    """Every metric that APPLIES to this connection — defined, industry and explorer.

    Not the same list as `/metrics`: that one is the registry, and most of what applies to
    a connection is not in the registry yet. A pack's recipe is role-bound until this
    connection binds those roles, and the explorer's judgement lives on the business
    profile. Both are computed here and materialised only when someone edits one."""
    _require_catalog(conn_id)
    from pramanyx.semantic.metric_catalogue import catalogue_for, removed_for

    # ``schema=*`` — every dataset of the connection at once (the Semantic Layer's "All schemas").
    schema = schema or _declared_schema(conn_id)
    rows = catalogue_for(conn_id, schema)
    return {
        "connection_id": conn_id,
        "schema": schema,
        "metrics": [r.as_dict() for r in rows],
        # The proposals a person removed here — listed so a removal can be undone, never re-proposed.
        "removed": removed_for(conn_id, schema),
        "counts": {
            "total": len(rows),
            "defined": sum(1 for r in rows if r.source == "defined"),
            "industry": sum(1 for r in rows if r.source == "industry"),
            "explorer": sum(1 for r in rows if r.source == "explorer"),
            "needs_binding": sum(1 for r in rows if r.state == "needs_binding"),
            "needs_formula": sum(1 for r in rows if r.state == "needs_formula"),
            # Counted apart from `needs_formula` on purpose: a connection where every
            # metric lands here is telling you about the CONNECTION, not about missing SQL.
            "formula_rejected": sum(1 for r in rows if r.state == "formula_rejected"),
            # Arc MC — proposed for an area of the map, and the proposals a gate refused (never adoptable as they are).
            "coverage": sum(1 for r in rows if r.source == "coverage"),
            "gate_failed": sum(1 for r in rows if r.state == "gate_failed"),
        },
    }


# ── Arc MC — the areas a connection's metrics cover ─────────────────────────────────────────────────────────────────

@router.get("/metrics/coverage/{conn_id}")
def get_metric_coverage(conn_id: str, schema: Optional[str] = None, figures: bool = False):
    """Arc MC, MC-2 — the map this connection's metrics are read against and how far they cover it: per area, in the
    map's order, the data placed in it, its metrics, the knowledge base's patterns, the proposals waiting — every
    placement with its reason. ``figures`` reads the approved metrics' figures that were not read within the hour, so no
    area is said covered by one that never moves; without it, an unread metric is said as not checked."""
    _require_catalog(conn_id)
    from pramanyx.business_profile import store as profile_store
    from pramanyx.semantic import coverage_proposals as CP
    from pramanyx.semantic.metric_coverage import coverage

    schema = schema or _declared_schema(conn_id)
    out = coverage(conn_id, schema, figures=figures)
    run = profile_store.load_coverage(conn_id, schema)
    out["proposals"] = CP.stored(conn_id, schema)
    out["run"] = {"run_at": run.get("run_at"), "why": run.get("why") or "", "spend": run.get("spend"),
                  "said": run.get("said") or []} if run else None
    return out


# ── the areas of the business, as the organisation declares them (the ontology study, Phase 1, 2026-11-17) ──────────

@router.get("/areas/{conn_id}")
def get_areas(conn_id: str, schema: Optional[str] = None):
    """Every area a connection is read by — its industry's, in its order, then the organisation's own — with each one's
    owners and place, and what people placed in them."""
    from pramanyx.semantic.areas import areas_for, placed_by_people
    schema = schema or _declared_schema(conn_id)
    people = placed_by_people(conn_id)
    return {"areas": areas_for(conn_id, schema),
            "placed": {"tables": {t: {"area": a, "by": b} for t, (a, b) in people["tables"].items()},
                       "metrics": {m: {"area": a, "by": b} for m, (a, b) in people["metrics"].items()},
                       "connection": ({"area": people["connection"][0], "by": people["connection"][1]}
                                      if people["connection"] else None)}}


class AreasIn(BaseModel):
    areas: list[dict]


def _persons_own(request, what: str) -> None:
    if request is not None:
        from pramanyx.rbac.agent_gate import is_agent_request
        if is_agent_request(request):
            raise HTTPException(status_code=403, detail=f"{what} is a person's own call; an agent cannot make it")


#: What an Area's curators choose on its own page (Discover), which the Semantic Layer's save of every declaration
#: neither shows nor edits: kept whatever that save sends.
CURATED_ON_ITS_PAGE = ("description", "featured", "icon")


def _area_admin(request: Request) -> None:
    from pramanyx.rbac.permissions import Permission
    from pramanyx.rbac.resolver import has_permission
    _persons_own(request, "declaring the areas of the business")
    if not has_permission(getattr(request.state, "principal", None), Permission.ADMIN_MANAGE_ORG):
        raise HTTPException(status_code=403, detail="only a curator — whoever administers the organisation — declares its areas")


@router.post("/areas/{conn_id}", status_code=201)
def post_area(conn_id: str, body: AreaDeclaration, request: Request, schema: Optional[str] = None) -> dict[str, str]:
    """Create one business area without replacing any organisation or package declaration."""
    from pramanyx.security.authz import acting_person
    from pramanyx.semantic.areas import AreaExists, create_area, install_names
    from pramanyx.semantic.metric_map import map_for
    _area_admin(request)
    here = map_for(conn_id, schema or _declared_schema(conn_id)).areas
    known = set(install_names()) | {a.id for a in here if not a.generic}
    try:
        return {"id": create_area(body, by=acting_person(getattr(request.state, "principal", None)), known=known)}
    except AreaExists as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.put("/areas/{conn_id}")
def put_areas(conn_id: str, body: AreasIn, request: Request, schema: Optional[str] = None):
    """A curator declares the organisation's areas — new ones, and owners and places for the industry's own — whole,
    as the Settings page saves the organisation's priorities. Refused with every problem said: a parent that is no area,
    a cycle, more than five levels."""
    from pramanyx.semantic.areas import declaration_write
    _area_admin(request)
    with declaration_write():
        return _replace_areas(conn_id, body, schema)


def _replace_areas(conn_id: str, body: AreasIn, schema: Optional[str]):
    from pramanyx.orgsettings.store import load_org_settings, save_org_settings
    from pramanyx.semantic.areas import areas_for, check_declarations
    from pramanyx.semantic.metric_map import map_for
    stored = {d.id: d for d in load_org_settings().areas}
    try:
        # A row that does not say an Area's description, what it puts first or its icon keeps what its curators chose on
        # its page (Discover D4; the icon, 2026-11-25): the Semantic Layer saves every declaration at once and edits none.
        decls = [AreaDeclaration(**{**({k: getattr(stored[a["id"]], k) for k in CURATED_ON_ITS_PAGE}
                                      if isinstance(a, dict) and a.get("id") in stored else {}), **a})
                 for a in body.areas]
    except Exception as exc:  # noqa: BLE001 — a malformed row is refused, said
        raise HTTPException(status_code=422, detail=f"an area is an id, a name, a question, a parent and its owners: {exc}")
    schema = schema or _declared_schema(conn_id)
    here = map_for(conn_id, schema).areas
    problems = check_declarations(decls, known={a.id for a in here if not a.generic})
    if problems:
        raise HTTPException(status_code=422, detail={"code": "AREAS_REFUSED", "problems": problems})
    # The declarations are the organisation's, saved whole from ONE connection's page, and that page never shows an
    # annotation (a description, owners, what it puts first) of a package's Area this connection does not have
    # (`areas_for`): left out of the save, it is kept — not dropped for having been out of sight (2026-11-24).
    sent, on_this_map = {d.id for d in decls}, {a.id for a in here}
    unseen = [d for d in stored.values() if d.id not in sent and not (d.name or "").strip() and d.id not in on_this_map]
    # A package's Area on this map, left out of the save, keeps what its curators chose on its page and nothing else:
    # the page lists only the Areas it declares something of (owners, a place) and cannot tell a chosen icon from its
    # package's (2026-11-25) — the owners and place it no longer sends are gone, as the page said.
    kept_page = [AreaDeclaration(id=d.id, **{k: getattr(d, k) for k in CURATED_ON_ITS_PAGE})
                 for d in stored.values() if d.id not in sent and not (d.name or "").strip() and d.id in on_this_map
                 and any(getattr(d, k) for k in CURATED_ON_ITS_PAGE)]
    settings = load_org_settings()
    save_org_settings(settings.model_copy(update={"areas": [*decls, *unseen, *kept_page]}))
    return {"areas": areas_for(conn_id, schema)}


@router.get("/areas/{conn_id}/suggested")
def get_suggested_areas(conn_id: str, schema: Optional[str] = None):
    """Areas the model suggests from its own labels for the data, for a curator to declare or set aside (punch list
    87). A suggestion is never an area until a curator declares it."""
    from pramanyx.semantic.areas import suggested_areas
    return {"suggested": suggested_areas(conn_id, schema or _declared_schema(conn_id))}


class NotAnAreaIn(BaseModel):
    label: str
    not_an_area: bool = True   # False takes the word back: it is suggested again


@router.put("/areas/{conn_id}/not-an-area")
def put_not_an_area(conn_id: str, body: NotAnAreaIn, request: Request):
    """A curator says a suggested area is not an area of the business: it is not suggested again on this connection
    (or, taken back, it is — a word said for every connection before 2026-11-25 is taken back with it). A person's
    own call, as declaring one is. Returns what is said on this connection."""
    from pramanyx.orgsettings.store import load_org_settings, save_org_settings
    from pramanyx.rbac.permissions import Permission
    from pramanyx.rbac.resolver import has_permission
    _persons_own(request, "saying what is not an area of the business")
    if not has_permission(getattr(request.state, "principal", None), Permission.ADMIN_MANAGE_ORG):
        raise HTTPException(status_code=403, detail="only a curator — whoever administers the organisation — says what is not an area")
    label = (body.label or "").strip()
    if not label:
        raise HTTPException(status_code=422, detail="which suggestion is not an area")
    from pramanyx.semantic.areas import said_not_an_area
    settings = load_org_settings()
    said = {k: list(v) for k, v in (settings.not_areas or {}).items()}

    def without(labels: list[str]) -> list[str]:
        return [x for x in labels if x.strip().lower() != label.lower()]

    said[conn_id] = without(said.get(conn_id, []))
    if body.not_an_area:
        said[conn_id].append(label)
    elif "*" in said:
        said["*"] = without(said["*"])
    said = {k: v for k, v in said.items() if v}
    save_org_settings(settings.model_copy(update={"not_areas": said}))
    return {"not_areas": said_not_an_area(said, conn_id)}


class PlacementIn(BaseModel):
    kind: str            # table · connection · metric
    ref: str = ""        # the table's or the metric's name; empty for a connection
    area: str = ""       # an area id, or "" to take it out
    schema_name: str = ""


@router.put("/areas/{conn_id}/placement", dependencies=[gate(Capability.SEMANTIC_EDIT)])
def put_area_placement(conn_id: str, body: PlacementIn, request: Request):
    """A person places a table, a whole connection or a metric in an area — what it means, never who may read it. It
    outranks every placement by evidence. An agent cannot make it."""
    from pramanyx.security.authz import acting_person
    from pramanyx.semantic.areas import areas_for, place
    _persons_own(request, "placing an asset in an area")
    if body.area and body.area not in {a["id"] for a in areas_for(conn_id, body.schema_name or None)}:
        raise HTTPException(status_code=422, detail=f"{body.area!r} is no area of this connection; declare it first")
    try:
        now = place(body.kind, body.ref, body.area, by=acting_person(getattr(request.state, "principal", None)),
                    connection_id=conn_id, schema_name=body.schema_name)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"kind": body.kind, "ref": body.ref, "area": now}


@router.post("/metrics/coverage/{conn_id}/run", status_code=202, dependencies=[gate(Capability.METRICS_DEFINE)])
def run_metric_coverage(conn_id: str, schema: Optional[str] = None):
    """Arc MC, MC-3/4/6 — propose by code for the areas the data covers, every proposal through the gates, kept beside
    the profile, on a thread: the gates read each proposal's figures, which took four minutes on LuxExperience's 54
    (2026-10-26). No model call — the writer's last proposals are kept and checked again; it writes only when the
    connection is profiled, or on its own door."""
    from pramanyx.semantic import coverage_proposals as CP
    schema = schema or _declared_schema(conn_id)
    started = CP.run_in_background(conn_id, schema, write=False, why=f"run by {caller()}")
    return {"started": started, "connection_id": conn_id, "schema": schema}


@router.post("/metrics/coverage/{conn_id}/write", status_code=202, dependencies=[gate(Capability.METRICS_DEFINE)])
def write_metric_coverage(conn_id: str, schema: Optional[str] = None):
    """Arc MC, MC-5 — the knowledge base's patterns written for this schema now, one model call per open area, on
    a thread; the coverage view says the calls when they are made. The same run starts by itself when the connection is
    profiled (the user's call, 2026-10-26)."""
    from pramanyx.semantic import coverage_proposals as CP
    schema = schema or _declared_schema(conn_id)
    started = CP.run_in_background(conn_id, schema, write=True, why=f"written at {caller()}'s request")
    return {"started": started, "connection_id": conn_id, "schema": schema}


@router.post("/metrics/catalogue/{conn_id}/{name}/materialise",
             status_code=201, dependencies=[gate(Capability.METRICS_DEFINE)])
def materialise_metric(conn_id: str, name: str, schema: Optional[str] = None,
                       actor: str = ""):
    """Copy-on-write: turn a computed row into an editable definition of this connection and dataset.

    Lands as `draft` — see `metric_catalogue.materialise`. A recipe this connection has not bound
    lands as a draft whose SQL is the person's to write, with the package's formula beside it.
    ``actor`` is ignored: the draft is the signed-in person's."""
    from pramanyx.semantic.metric_catalogue import MaterialiseError, materialise

    try:
        return materialise(conn_id, name, schema or _declared_schema(conn_id), actor=caller()).model_dump()
    except MaterialiseError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


class _AdoptItem(BaseModel):
    name: str
    #: The date a person confirmed on the adopt screen (``schema.table.column``); the definition's own
    #: date when it already has one.
    time_column: Optional[str] = None
    time_kind: Optional[str] = None


class _AdoptRequest(BaseModel):
    items: list[_AdoptItem]


def adopt_scope(dataset: Optional[str], labels: list[str]) -> str:
    """The one scope a batch is approved under, written as a person reads it in the approval modal:
    the dataset and the metrics, e.g. "olist: Average Order Value, GMV"."""
    return f"{dataset or 'every dataset'}: {', '.join(sorted(labels))}"


@router.post("/metrics/catalogue/{conn_id}/adopt", dependencies=[gate(Capability.METRICS_DEFINE)])
def adopt_metrics(conn_id: str, req: _AdoptRequest, schema: Optional[str] = None):
    """Adopt a SET of proposed metrics — the explorer's or an industry's — in one door: each lands as a
    definition dated by the date a person confirmed, and is proposed and approved; the whole set is asked
    for approval ONCE (the user's decision, 2026-10-23; the Olist study, Gaps 22 and 24: eight metrics took
    Customise → Dates → Propose → Approve → approve-the-approval each, eight self-granted allowlists).

    ``metric.approve`` stays HIGH risk: the batch's scope names the dataset and every metric in it, so
    approving it approves exactly this set. A metric that cannot be adopted as asked — no formula yet, a date
    on a table it does not read, the same figures as an approved one — is skipped with the reason; the rest
    go on."""
    from datetime import datetime, timezone

    from pramanyx import govern
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.semantic.governance import apply_transition
    from pramanyx.semantic.metric_catalogue import MaterialiseError, find_entry, materialise
    from pramanyx.semantic.metric_time import merge_time_edit

    dataset = schema or _declared_schema(conn_id)
    items = list({i.name: i for i in req.items}.values())
    if not items:
        raise HTTPException(status_code=422, detail="name at least one metric to adopt")
    labels = []
    for item in items:
        entry = find_entry(conn_id, item.name, dataset or ALL_DATASETS)
        labels.append(entry.label if entry is not None and getattr(entry, "label", "") else item.name)
    scope = adopt_scope(dataset, labels)
    govern.guard("metric.approve", scope)
    actor, now = caller(), datetime.now(timezone.utc).isoformat()
    adopted: list[dict] = []
    skipped: list[dict] = []
    for item, label in zip(items, labels):
        def skip(why: str) -> None:
            skipped.append({"name": item.name, "label": label, "reason": why})
        # Arc MC — a proposal a gate refused is fixed in its editor first, never adopted as it stands
        refused = find_entry(conn_id, item.name, dataset or ALL_DATASETS)
        if getattr(refused, "state", "") == "gate_failed":
            skip(f"it failed a check when it was proposed: {getattr(refused, 'reason', '')}")
            continue
        try:
            m = materialise(conn_id, item.name, dataset, actor=actor)
        except MaterialiseError as exc:
            skip(str(exc))
            continue
        if m.status == "approved":
            skip("it is already approved")
            continue
        if not str(m.sql or "").strip():
            skip("it has no formula for this connection yet — write its SQL in its editor first")
            continue
        sent = {k: v for k, v in (("time_column", item.time_column), ("time_kind", item.time_kind)) if v}
        if not (sent.get("time_column") or m.time_column):
            skip("it has no date — choose the column it is dated by")
            continue
        try:
            time = merge_time_edit(m, {**sent, "time_confirmed_by": actor} if sent else {})
            _require_date_on_a_table_read({**m.model_dump(), **time}, m)
        except ValueError as exc:
            skip(str(exc))
            continue
        except HTTPException as exc:
            skip(str(exc.detail))
            continue
        m = m.model_copy(update={k: v for k, v in time.items() if k in MetricDefinition.model_fields})
        figures = _figure_gates(m, conn_id)
        if figures.get("refused"):
            skip(figures["refused"][1])
            continue
        twin = _twin_check(m, conn_id)
        if twin and twin.get("twin"):
            from pramanyx.semantic import metric_twins
            skip(metric_twins.said(m, twin))
            continue
        d = m.model_dump()
        try:
            for action in (("propose", "approve") if d.get("status") != "proposed" else ("approve",)):
                d, audit = apply_transition(d, action, actor, now)
        except ValueError as exc:
            skip(str(exc))
            continue
        save_metric(MetricDefinition(**d))
        Ledger.default().emit("metric.governance", {**audit, "connection": conn_id, "schema_name": home_schema(m),
                                                     "batch": scope})
        adopted.append({"name": d["name"], "label": label, "version": d.get("version"),
                        "time_column": d.get("time_column")})
    if adopted:
        _restate_briefings(conn_id)
        _reopen_questions(conn_id, dataset, f"{len(adopted)} metric{'s' if len(adopted) != 1 else ''} were approved")
    return {"adopted": adopted, "skipped": skipped, "scope": scope}


@router.post("/metrics/catalogue/{conn_id}/{name}/remove", dependencies=[gate(Capability.METRICS_DEFINE)])
def remove_proposal(conn_id: str, name: str, schema: Optional[str] = None):
    """Remove a PROPOSED metric — an industry recipe or the explorer's — from this dataset (``*``:
    every dataset). The user, 2026-10-07: *"user needs the right to remove the proposed Metric"*.
    Recorded, with who and when, so a rebuild never proposes it again, and restorable."""
    from pramanyx.semantic.metric_catalogue import SOURCE_DEFINED, find_entry
    from pramanyx.semantic.metrics import dismiss_proposal

    dataset = schema or _declared_schema(conn_id) or ALL_DATASETS
    entry = find_entry(conn_id, name, dataset)
    if entry is not None and entry.source == SOURCE_DEFINED:
        raise HTTPException(status_code=409, detail=(
            f"{entry.label!r} is a definition, not a proposal — remove it from its editor "
            f"(an approved one is retired first)."))
    record = dismiss_proposal(conn_id, entry.schema if entry is not None else dataset, name, by=caller(),
                              label=(entry.label if entry is not None else name),
                              source=(entry.source if entry is not None else ""))
    _audit({"metric": name, "connection": conn_id, "schema_name": record["schema_name"],
            "action": "remove_proposal", "source": record["source"]})
    return record


@router.post("/metrics/catalogue/{conn_id}/{name}/restore", dependencies=[gate(Capability.METRICS_DEFINE)])
def restore_removed_proposal(conn_id: str, name: str, schema: Optional[str] = None):
    """Undo a removal: the proposal is listed again."""
    from pramanyx.semantic.metrics import restore_proposal

    dataset = schema or _declared_schema(conn_id) or ALL_DATASETS
    if not restore_proposal(conn_id, dataset, name):
        raise HTTPException(status_code=404, detail=f"No removed proposal named {name!r} here.")
    _audit({"metric": name, "connection": conn_id, "schema_name": dataset, "action": "restore_proposal"})
    return {"ok": True, "name": name, "schema_name": dataset}


def _audit(event: dict) -> None:
    """One `metric.governance` event, stamped with who did it and when."""
    from datetime import datetime, timezone

    from pramanyx.kernel.ledger import Ledger
    Ledger.default().emit("metric.governance", {
        "actor": caller(), "at": datetime.now(timezone.utc).isoformat(), **event})


#: 2026-09-26, the user: *"let every metric have mandatorily a SELECT statement"*. A row
#: written before the rule keeps its expression until its FORMULA is edited — confirming its
#: dates or changing its label must not refuse a metric someone already approved.
_STATEMENT_RULE = ("A metric's SQL is a whole SELECT statement (CTEs allowed) that returns one row "
                   "with the metric's value — for example: SELECT SUM(amount) AS revenue FROM orders "
                   "WHERE status = 'active'. An aggregate expression without SELECT is no longer "
                   "accepted.")


def _dialect_of(connection: str) -> Optional[str]:
    from pramanyx.sql.lineage import sqlglot_dialect
    from pramanyx.trust.lineage_edges import dialect_for_connection
    return sqlglot_dialect(dialect_for_connection(connection))


def _compose_structured(req: "MetricRequest", name: Optional[str] = None) -> None:
    """A structured definition's statement, composed from its parts before any other check reads ``req.sql`` (M1): the
    parts are the definition, and the statement every reader runs is made from them, never typed beside them. Parts
    that do not hold together are refused here, in words, before the warehouse is asked."""
    from pramanyx.semantic.metric_engine import check_window
    problem = check_window(req.window)
    if problem:
        raise HTTPException(status_code=422, detail=problem.capitalize())
    if not ((req.measure or "").strip() or (req.source or "").strip()):
        req.source = req.measure = None
        return
    from pramanyx.semantic.metric_structure import check_parts, compose, compose_composed, measure_refs
    dialect = _dialect_of(req.connection)
    problem = check_parts(req.source or "", req.measure or "", req.filters, dialect)
    if problem:
        raise HTTPException(status_code=422, detail=problem)
    req.measure = req.measure.strip()
    refs = measure_refs(req.measure, dialect)
    if refs:
        # built from metrics (M3): its statement reads each named metric's own, so every reader runs the same figure
        resolve = lambda ref: get_metric(ref, connection_id=req.connection, schema_name=req.schema_name)  # noqa: E731
        try:
            req.sql = compose_composed(name or req.name, req.measure, resolve, dialect)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        req.source = None
        req.tables = sorted({t for r in refs for t in (getattr(resolve(r), "tables", None) or [])})
        return
    req.source = req.source.strip()
    req.sql = compose(name or req.name, req.source, req.measure, req.filters, dialect)
    req.tables = [req.source]


def _require_statement(sql: str, existing) -> None:
    from pramanyx.semantic.metric_statement import is_statement
    if is_statement(sql):
        return
    if existing is not None and (sql or "").strip() == (existing.sql or "").strip():
        return
    raise HTTPException(status_code=422, detail=_STATEMENT_RULE)


def _require_binds(sql: str, connection: str, name: str, tables, filters, existing) -> None:
    """Refuse a definition the engine cannot run — the check the save door never had.

    A governed definition was the one artifact nothing validated. `_require_statement`
    above asks only whether the text LOOKS like a statement; it never parsed it, never
    bound it, never checked a column existed. Measured on theLook 2026-09-27, that let two
    definitions be saved AND approved as the organisation's revenue: `SUM(total_amount)`,
    naming a column the warehouse does not have, and `SELECT (SUM(sale_price) AS revenue
    FROM order_items WHERE status <> 'Cancelled'` — one paren short, so it does not parse
    at all. Both then held every Slack send that stated revenue, and the reader was told the
    number was untrustworthy rather than that the definition was broken.

    The platform already owned the answer: `conn.dry_run` runs against EVERY query in
    `sql/safety.preflight_repair`. This asks it once more, at the door where a definition
    becomes governance.

    What is refused and what is not, deliberately:

    * A parse error is refused always — it needs no warehouse and cannot be a false alarm.
    * A bind failure is refused when the connection answered. That is the engine's own
      verdict on the engine's own schema.
    * Unreachable connection, no dry-run support, or a global (`*`) definition with no
      connection to ask: NOT refused. An author must not be blocked by infrastructure they
      cannot see, so the check fails OPEN — but it says so (counter + log) rather than
      returning a silent pass, because "checked and fine" and "never checked" must not
      look identical (§ the typed-verdict rule).
    * SQL the edit did not change is never re-checked. A save that only edits a caveat must
      not start failing because a table was dropped months after the formula was approved.

    The runnable form is what is checked — `as_statement` over the declared tables and
    filters — because that is exactly what the value path executes, not the stored text.
    """
    text = (sql or "").strip()
    if not text:
        return
    if existing is not None and text == (str(getattr(existing, "sql", "") or "")).strip():
        return                      # untouched formula — not this save's business
    from pramanyx.semantic.metric_checks import runs_on
    verdict, why = runs_on(text, connection, name, tables, filters)
    if verdict == "refused":
        raise HTTPException(status_code=422, detail=why)


def _restate_briefings(connection: str) -> None:
    """A governed definition changed, so every cached Briefing for its connection is stale.

    Measured 2026-09-28: after approving five of theLook's metrics, the Month Briefing (which
    had been rebuilt) measured twelve while the Day measured five and the Week one — and the
    Day's five said *"no approved definition; approve one in the Semantic Layer to measure it"*
    about metrics approved minutes earlier. Nothing was wrong with the period logic: each view
    was serving a two-hour cache built before the approval, and only the period someone
    happened to regenerate told the truth. Forcing a person to press Regenerate once per period
    to see a governance change is a cache pretending to be an answer.

    Best-effort and silent about nothing: an invalidation that fails is counted, because the
    next reader would otherwise be told yesterday's answer with today's confidence.
    """
    if not connection:
        return
    try:
        from pramanyx.knowledge import briefing as _briefing
        if connection == GLOBAL_CONNECTION or is_org_scope(connection):
            # A house-wide or an organisation's definition reaches every connection that does not
            # define its own, so every connection's cached Briefings were measured without it.
            from pramanyx.db.registry import list_connections
            dropped = sum(_briefing.invalidate(str(c.get("id"))) for c in list_connections() if c.get("id"))
            if dropped:
                logger.info("metric change invalidated %d cached briefing(s) across connections", dropped)
            return
        dropped = _briefing.invalidate(connection)
        if dropped:
            logger.info("metric change invalidated %d cached briefing(s) for %s", dropped, connection)
    except Exception as exc:  # noqa: BLE001 — the metric change stands either way
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the metric changed but its connection's cached Briefings could not be "
                      "dropped; they will read as stale until they expire",
                 counter="metrics.briefing_invalidate")


class _MetricTarget(BaseModel):
    """A metric's health target and nothing else — the scorecard's fields, set without re-sending the definition."""
    target_value: Optional[float] = None
    warning_threshold: Optional[float] = None
    critical_threshold: Optional[float] = None
    target_direction: Optional[str] = None
    target_period: Optional[str] = None
    benchmark_source: Optional[str] = None


@router.put("/metrics/{name}/target", dependencies=[gate(Capability.METRICS_DEFINE)])
def set_metric_target(name: str, req: _MetricTarget, connection_id: str, schema: Optional[str] = None):
    """Set (or, with no target value, clear) a metric's health target: its value, which side of it is good, how far
    short warns and how far is off target, its period and where it came from. Its statement, status, version, unit and
    dates are untouched — a full edit re-sends the whole definition, and re-sent date fields read as a person's
    confirmation (`_stamp_time_edit`). A Briefing reads a target (`briefing/recipes.py`), so the connection's stored
    Briefings are restated, as any edit they read restates them."""
    _require_own_organisation(connection_id)
    from pramanyx import govern
    from pramanyx.semantic.metrics import TARGET_DIRECTIONS
    govern.guard("metric.define", name)
    existing = _addressed(name, connection_id, _dataset(schema))
    if existing is None or existing.connection != connection_id:
        raise HTTPException(status_code=404, detail=f"'{name}' has no definition of its own on connection "
                                                    f"'{connection_id}' to set a target on")
    direction = (req.target_direction or "").strip() or None
    if direction is not None and direction not in TARGET_DIRECTIONS:
        raise HTTPException(status_code=422, detail=(
            f"a target faces 'higher' (above it is good) or 'lower' (below it is), or neither (a band) — not "
            f"{direction!r}"))
    for field in ("warning_threshold", "critical_threshold"):
        v = getattr(req, field)
        if v is not None and v < 0:
            raise HTTPException(status_code=422, detail=f"{field} is a distance short of the target — it cannot be negative")
    if req.warning_threshold is not None and req.critical_threshold is not None and req.critical_threshold < req.warning_threshold:
        raise HTTPException(status_code=422, detail=(
            "the critical distance is the farther one — it cannot be shorter than the warning distance"))
    target = {"target_value": req.target_value, "target_direction": direction,
              "warning_threshold": req.warning_threshold, "critical_threshold": req.critical_threshold,
              "target_period": (req.target_period or "").strip() or None,
              "benchmark_source": (req.benchmark_source or "").strip() or None}
    if req.target_value is None:      # no target, nothing to score against: the rest goes with it
        target = dict.fromkeys(target)
    updated = existing.model_copy(update=target)
    save_metric(updated)
    _audit({"metric": name, "connection": connection_id, "schema_name": home_schema(updated),
            "action": "target_set" if req.target_value is not None else "target_cleared", **target})
    if _a_briefing_reads_the_change(existing, updated):
        _restate_briefings(connection_id)
    return updated.model_dump()


class ProposalsRequest(BaseModel):
    """What the metric editor sends to be offered what the platform proposes for a definition:
    its runnable statement (when it was written as an expression) and the dates it could be
    grained at."""
    connection: str
    sql: str = ""
    tables: list[str] = []
    filters: list[str] = []
    name: str = "value"


@router.post("/metrics/proposals")
def metric_proposals(req: ProposalsRequest):
    """The platform's proposals for a definition, read from the profiler's latest entry (no
    warehouse call). ``statements``: the runnable statement(s) for an expression written
    before the rule — one when its table is declared or one profiled table carries its
    columns, several when several do (the note says so; a person picks); ``[]`` for a
    statement as written. ``candidates``: every date- or time-typed column of the tables
    the statement reads, written as the grain, each table's main date first — only those
    tables (the user, 2026-09-26: *"only when there are multiple date or timestamp columns
    in the table proposed in the SQL statement, only then the user may choose"*). Each empty
    list carries its reason."""
    from pramanyx.semantic.metric_statement import (
        date_candidates, dates_one_join_away, proposed_statements, statement_tables, year_only,
    )
    from pramanyx.tools.profile_cache import profile_entry_for
    try:
        # The entry that describes THIS statement's tables — not merely the newest, which on a
        # connection of several schemas describes whichever was profiled last.
        profile = profile_entry_for(req.connection, statement_tables(req.sql) or req.tables)
    except Exception as exc:  # noqa: BLE001 — a failed read is said, not an empty list
        why = f"the profile could not be read ({type(exc).__name__})"
        return {"statements": [], "statement_note": why, "candidates": [], "note": why}
    if not profile:
        why = ("this connection has no profile yet — explore it first, then the platform can "
               "propose its tables and dates")
        return {"statements": [], "statement_note": why, "candidates": [], "note": why}
    statements, statement_note = proposed_statements(req.sql, req.tables, req.filters, req.name, profile)
    candidates = date_candidates(req.sql, req.tables, profile)
    read = statement_tables(req.sql) or [t for t in req.tables if str(t).strip()]
    # A statement whose own tables hold no date: where the date is instead, and what the definition must change to use
    # it (2026-10-13 — the dates the person looked for were one join away, and the field said only "none").
    reachable = [] if candidates or not read else dates_one_join_away(req.sql, req.tables, profile)
    if candidates:
        note = ""
    elif not read:
        note = "the statement names no table, so there is no date to propose — the FROM comes first"
    elif reachable:
        r = reachable[0]
        note = (f"{r['from']} has no date of its own — {r['grain']} is one join away (on {r['via']}); to be measured "
                f"by it, the definition must read {r['table']}")
    else:
        note = year_only(read, profile) or f"no date or timestamp column was profiled on {', '.join(read)}"
    return {"statements": statements, "statement_note": statement_note,
            "candidates": candidates, "reachable": reachable, "note": note}


class GenerateSqlRequest(BaseModel):
    """What the editor holds about the metric when the person asks the model to write its
    statement. `definition` is the catalogue's definition when the row has one, else the
    caveats the person wrote."""
    connection: str
    name: str
    label: str = ""
    definition: str = ""
    unit: str = ""
    tables: list[str] = []
    filters: list[str] = []
    dimensions: list[str] = []
    wrong_usage_examples: list[str] = []


@router.post("/metrics/generate-sql", dependencies=[gate(Capability.METRICS_DEFINE)])
async def generate_metric_sql(req: GenerateSqlRequest):
    """The model writes the metric's statement from the definition in the editor — ONE model
    call, on the person's click (the user, 2026-09-26: *"generate SQL query for metric …
    right at the SQL statement input box … based on the metric in question"*). The
    platform's own SQL writer over this connection's schema, framed for a governed metric
    (`semantic.metric_author`); the answer is checked, never rewritten — a grouped, limited,
    multi-column or unparsable query is served WITH the finding in `refused`, so the person
    sees the text and the verdict together."""
    from uuid import uuid4

    from pramanyx.db.connection import open_connection_for
    from pramanyx.semantic.metric_author import MetricBrief, write_statement
    from pramanyx.telemetry import bind_trace

    if not req.name.strip():
        raise HTTPException(status_code=422, detail="Name the metric first — the name becomes the statement's column.")
    try:
        db = await asyncio.to_thread(open_connection_for, req.connection)
    except KeyError:
        raise HTTPException(status_code=404, detail="Connection not found")
    brief = MetricBrief(name=req.name.strip(), label=req.label, definition=req.definition, unit=req.unit,
                        tables=list(req.tables), filters=list(req.filters), dimensions=list(req.dimensions),
                        wrong_usage=list(req.wrong_usage_examples))
    trace_id = uuid4().hex

    def _work():
        try:
            with bind_trace(trace_id):
                return write_statement(brief, db)
        finally:
            try:
                db.close()
            except Exception as exc:  # noqa: BLE001 — a close that fails is logged, not raised over the answer
                from pramanyx.kernel.errors import tolerate
                tolerate(exc, "metrics.generate_sql.close", counter="metrics.generate_sql")

    try:
        out = await asyncio.to_thread(_work)
    except Exception as e:  # noqa: BLE001 — the model or the warehouse failing is said with its text
        raise HTTPException(status_code=502, detail=f"The statement could not be written: {e}")
    if not out["sql"]:
        raise HTTPException(status_code=422, detail=f"No statement written: {out['refused']}.")
    # The model's text is served even when the check found it wanting — `refused` says what,
    # and the editor shows both; hiding the text behind a refusal was the first cut's mistake.
    return {"sql": out["sql"], "refused": out["refused"], "note": out["note"],
            "model": out["model"], "trace_id": trace_id}


def _require_own_organisation(connection: str) -> None:
    """An organisation-scoped definition (`org:<id>`) is written only by that organisation when identity
    is on (the 2027 study §E item 2); identity off is one tenant, and every scope is its own."""
    if not is_org_scope(connection):
        return
    from pramanyx.security.authz import tenant_scope
    org = tenant_scope()
    if org is not None and connection != org_scope(org):
        raise HTTPException(status_code=403, detail={
            "code": "ORGANISATION_SCOPE_DENIED",
            "why": f"{connection!r} is another organisation's scope; this organisation writes {org_scope(org)!r}"})


#: What a client may not set on a definition: governance is the transitions', and approval and a
#: date confirmation are stamped with the person signed in.
_SERVER_OWNED = ("status", "version", "proposed_by", "proposed_at", "approved_by", "approved_at",
                 "time_confirmed_by", "time_source",
                 # Arc OC-3 — the entity is confirmed through its own door, by the person signed in
                 "entity", "entity_confirmed_by")


def _stamp_time_edit(existing, req: MetricRequest) -> dict:
    """The time fields this save writes. Ones the edit SENT are a person's — confirmed by the person
    signed in, never by a name the form carried (the user, 2026-10-07: *"user did not enter the name
    again because the user is already logged in"*)."""
    from pramanyx.semantic.metric_time import TIME_FIELDS, merge_time_edit
    sent = req.model_dump(include=(set(TIME_FIELDS) - {"time_confirmed_by"}) & req.model_fields_set)
    if sent:
        sent["time_confirmed_by"] = caller()
    try:
        return merge_time_edit(existing, sent)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


def _require_date_on_a_table_read(data: dict, existing=None) -> None:
    """A metric's date must be on a table its definition reads — checked when the DATE is set
    or changed, never against a date the edit left as it was.

    The user, 2026-10-14: Gross Margin % (LuxExperience) is measured on `order_items`, which has
    no date, and was saved with `luxexperience.order.order_date` — a table the statement never
    reads, and one spelled wrong (`orders`). The save said nothing; the first period measured
    would have said "its statement does not read luxexperience.order" (`scoped_statement`).
    Refused at the door instead, with the fix the editor already names beside the field: a
    period filters the date's own table INSIDE the statement, so the statement must read it.

    Then the trap (the same evening): with that date stored, the SQL could not be saved with the
    join (the stored date rode along and was refused), and the date could not be corrected (the
    Dates form saves the stored SQL, which reads no `orders`). Each tab blocked the other. An edit
    that does not touch the date is let through — the date's state is said on the Dates tab, where
    it always was — and only a date the person sets here is held to the tables the SQL reads."""
    from pramanyx.semantic.metric_statement import split_grain
    from pramanyx.semantic.metric_time import bare_name, tables_read
    column = str(data.get("time_column") or "").strip()
    table, _col = split_grain(column)
    if not column or not table:
        return                        # unset, or a bare column: nothing to check it against
    if existing is not None and column == str(getattr(existing, "time_column", "") or "").strip():
        return                        # the date is as it was: this edit is not the one that set it
    read = tables_read(data)
    if not read:
        return                        # a definition that names no table is checked at measurement
    if bare_name(table) in {bare_name(t) for t in read}:
        return
    # A table read under a name one letter away from the one typed — `order` for `orders` (the
    # user, 2026-10-14: the SQL was joined to `luxexperience.orders`, the field still said
    # `luxexperience.order.order_date`, and the refusal told them to add a join they had added).
    # The near-miss is named, never substituted: the person picks it, the save stays theirs.
    want = bare_name(table)
    near = next((t for t in read if bare_name(t) in {want + "s", want + "es", want[:-1], want[:-2],
                                                     want[:-1] + "ies" if want.endswith("y") else "",
                                                     want[:-3] + "y" if want.endswith("ies") else ""}), None)
    if near:
        raise HTTPException(status_code=422, detail=(
            f"{column} names {table}, which this definition does not read — it reads {near}. "
            f"Did you mean {near}.{_col}? Choose it from the dates listed under the field."))
    raise HTTPException(status_code=422, detail=(
        f"{column} is on {table}, which this definition does not read (it reads "
        f"{', '.join(read)}). Add the join to {table} in the SQL, then choose the date here."))


def _plain_unit(unit: Optional[str]) -> Optional[str]:
    """A saved unit carries no figure measured once — see `metric_catalogue.plain_unit`."""
    from pramanyx.semantic.metric_catalogue import plain_unit
    return plain_unit(unit) or None


def _dataset(value: Optional[str]) -> Optional[str]:
    v = (value or "").strip()
    return v or None


@router.post("/metrics", status_code=201, dependencies=[gate(Capability.METRICS_DEFINE)])
def create_metric(req: MetricRequest):
    _require_own_organisation(req.connection)
    _compose_structured(req)
    _require_statement(req.sql, None)
    _require_binds(req.sql, req.connection, req.name, req.tables, req.filters, None)
    # G1: declared LOW — auto-allowed and AUDITED, so defining a governed metric leaves a
    # trail. The approval question belongs to the approve transition, not to authoring.
    from pramanyx import govern
    govern.guard("metric.define", req.name)
    # EXACT scope — this connection's own definition of this name IN ITS DATASET. A resolving read
    # would report the global `revenue` as this connection's duplicate; a name-only read would
    # report staging's `revenue` as marts' (the user, 2026-10-07: each dataset may define its own).
    home = home_schema(req.model_dump())
    if definition_at(req.name, req.connection, home) is not None:
        where = "every dataset of " if home == ALL_DATASETS else f"dataset '{home}' of "
        raise HTTPException(status_code=409, detail=(
            f"'{req.name}' is already defined for {where}connection '{req.connection}' — open it "
            f"to change it, or choose another name."))
    data = {k: v for k, v in req.model_dump().items() if k not in _SERVER_OWNED}
    data["unit"] = _plain_unit(data.get("unit"))
    data.update(_stamp_time_edit(None, req))
    _require_date_on_a_table_read(data)
    from pramanyx.semantic.metric_time import with_dates
    m = with_dates(req.connection, MetricDefinition(**data))
    save_metric(m)
    _restate_briefings(req.connection)
    _audit({"metric": m.name, "connection": m.connection, "schema_name": home_schema(m), "action": "define"})
    return m.model_dump()


def _addressed(name: str, connection: str, schema: Optional[str]):
    """The definition a request addresses: this connection's own, in the dataset named — never the
    house default standing in for it (a write must not inherit the global's governance state)."""
    if schema:
        return definition_at(name, connection, schema)
    existing = get_metric(name, connection_id=connection)
    if existing is not None and existing.connection != connection:
        return None
    return existing


@router.put("/metrics/{name}", dependencies=[gate(Capability.METRICS_DEFINE)])
def update_metric(name: str, req: MetricRequest, schema: Optional[str] = None):
    """Edit a definition — ANY field (the user, 2026-10-07): its name and its dataset too, which
    move it. ``schema`` is the dataset of the definition being edited; ``req.schema_name`` is the
    one it is saved in. Governance stays the transitions': a changed formula on an approved metric
    returns it to `proposed` for review."""
    _require_own_organisation(req.connection)
    from pramanyx import govern
    govern.guard("metric.define", name)   # G1: same declared action, the edit door
    existing = _addressed(name, req.connection, _dataset(schema))
    if existing and not req.schema_name:
        req = req.model_copy(update={"schema_name": existing.schema_name})
    _compose_structured(req, (req.name or name).strip())
    _require_statement(req.sql, existing)
    new_name = (req.name or name).strip()
    _require_binds(req.sql, req.connection, new_name, req.tables, req.filters, existing)
    from pramanyx.semantic.metric_catalogue import normalize_name
    if new_name != name and normalize_name(new_name) != new_name:
        raise HTTPException(status_code=422, detail=(
            f"A metric's name is lowercase words joined by underscores — {normalize_name(new_name)!r}, "
            f"for example. The label is where it reads as a person would write it."))
    was = home_schema(existing) if existing is not None else None
    # An edit that names no dataset keeps the one stored — as stored. It wrote the RESOLVED one ("*" for a definition
    # saved with none), which is another row's key: the store then held two rows, and every read returned the old one,
    # so the edit looked saved and was not (found 2026-11-26, M1, by an edit sent without a dataset).
    target_ds = _dataset(req.schema_name) or (existing.schema_name if existing is not None else None)
    # The editor echoes the resolved dataset (including "*") even for an
    # implicitly scoped definition. Keep its original storage key on an edit.
    # Otherwise a routine target or owner change appends a second definition.
    if existing is not None and same_dataset(target_ds or was, was):
        target_ds = existing.schema_name
    moved = existing is not None and (new_name != name or not same_dataset(target_ds or was, was))
    if moved and definition_at(new_name, req.connection, target_ds or ALL_DATASETS) is not None:
        where = "every dataset of" if (target_ds or ALL_DATASETS) == ALL_DATASETS else f"dataset '{target_ds}' of"
        raise HTTPException(status_code=409, detail=(
            f"'{new_name}' is already defined in {where} connection '{req.connection}' — open that "
            f"one, or choose another name."))
    data = {k: v for k, v in req.model_dump().items() if k not in _SERVER_OWNED}
    data.update({"name": new_name, "schema_name": target_ds, "unit": _plain_unit(data.get("unit"))})
    data.update(_stamp_time_edit(existing, req))
    _require_date_on_a_table_read(data, existing)
    audit = None
    if existing is not None:
        # Governance state is owned by the transition workflow (B-8), not by edits —
        # carry status/version/stamps forward. But changing the FORMULA of an approved
        # metric un-approves it: it returns to 'proposed' for re-review, and that's audited.
        for k in ("status", "version", "proposed_by", "proposed_at", "approved_by", "approved_at",
                  "entity", "entity_confirmed_by"):        # Arc OC-3: an edit keeps the confirmed entity
            data[k] = getattr(existing, k)
        if existing.status == "approved" and (req.sql or "").strip() != (existing.sql or "").strip():
            data["status"] = "proposed"
            data["approved_by"] = data["approved_at"] = None
            audit = {"metric": new_name, "connection": req.connection, "schema_name": target_ds,
                     "action": "edit_reproposed", "from": "approved", "to": "proposed",
                     "version": existing.version}
        elif existing.status == "approved" and any(getattr(existing, f, None) and data.get(f) != getattr(existing, f)
                                                   for f in ("time_kind", "time_column", "outcome_column")):
            # It stays approved, and its figure now reads differently: work done before this has to be able to say so.
            audit = {"metric": new_name, "connection": req.connection, "schema_name": target_ds,
                     "action": "edit_dates_changed", "version": existing.version}
    from pramanyx.semantic.metric_time import with_dates
    m = with_dates(req.connection, MetricDefinition(**data))
    if moved:
        move_metric(name, req.connection, was, m)
        _audit({"metric": new_name, "connection": req.connection, "schema_name": home_schema(m),
                "action": "moved", "from_name": name, "from_schema": was})
    else:
        save_metric(m)
    # A stored Briefing reads a definition's figures and words, never its owner: an edit that changed only the owner
    # leaves every stored Briefing true, and dropping them would make the next reader pay to have them written again
    # (2026-11-08: clearing gmv's stray owner would have thrown away LuxExperience's stored edition).
    if existing is None or moved or _a_briefing_reads_the_change(existing, m):
        _restate_briefings(req.connection)
    if audit:
        _audit(audit)
    return m.model_dump()


#: A definition's fields no Briefing reads: an edit that changes only these leaves every stored Briefing true.
_BRIEFING_BLIND = frozenset({"owner"})


def _a_briefing_reads_the_change(before: MetricDefinition, after: MetricDefinition) -> bool:
    a, b = before.model_dump(mode="json"), after.model_dump(mode="json")
    # The dataset compared as the save resolves it: a stored `None` and a saved "*" both mean every dataset.
    a["schema_name"], b["schema_name"] = home_schema(before), home_schema(after)
    return any(a.get(k) != b.get(k) for k in set(a) | set(b) if k not in _BRIEFING_BLIND)


# ── M1: versions kept, and statements split into parts where they exactly can be ──────────────────────────────────────

@router.get("/metrics/{name}/versions")
def get_metric_versions(name: str, connection_id: str = GLOBAL_CONNECTION, schema: Optional[str] = None):
    """Every kept version of one definition, newest first (M1: every save is a version, superseded, never deleted)."""
    _require_catalog(connection_id)
    from pramanyx.semantic.metrics import versions_of
    existing = _addressed(name, connection_id, _dataset(schema))
    if existing is None:
        raise HTTPException(status_code=404, detail=f"No metric '{name}' on connection '{connection_id}'.")
    return {"name": name, "connection": existing.connection,
            "versions": versions_of(name, existing.connection, home_schema(existing))}


class _RestoreRequest(BaseModel):
    connection: str = GLOBAL_CONNECTION
    schema_name: Optional[str] = None


@router.post("/metrics/{name}/versions/{version}/restore", dependencies=[gate(Capability.METRICS_DEFINE)])
def restore_metric_version(name: str, version: int, req: _RestoreRequest):
    """Put an earlier version's definition back — saved through the edit door, so every check runs again and an
    approved metric whose formula this changes goes back for review, as any edit does. The restore is a version too."""
    from pramanyx.semantic.metrics import versions_of
    existing = _addressed(name, req.connection, _dataset(req.schema_name))
    if existing is None:
        raise HTTPException(status_code=404, detail=f"No metric '{name}' on connection '{req.connection}'.")
    kept = next((v for v in versions_of(name, existing.connection, home_schema(existing), limit=500)
                 if v["version"] == version), None)
    if kept is None:
        raise HTTPException(status_code=404, detail=f"'{name}' has no version {version}.")
    # its formula and words as they were; its name, connection and dataset as they are — a put-back is not a move
    fields = {k: v for k, v in dict(kept["definition"]).items()
              if k in MetricRequest.model_fields and v is not None and k not in ("name", "connection", "schema_name")}
    body = MetricRequest(**{**fields, "name": name, "connection": existing.connection})
    out = update_metric(name, body, schema=existing.schema_name or None)
    _audit({"metric": name, "connection": existing.connection, "action": "version_restored", "version": version})
    return out



@router.get("/decision-briefs")
def read_decision_brief(connection_id: str, receipt: str, shared: bool = False):
    return annotations(connection_id, receipt, shared)


@router.post("/decision-briefs")
def save_decision_brief(connection_id: str, receipt: str, req: BriefEdit, shared: bool = False):
    return annotations(connection_id, receipt, shared, req)


class AgentProtection(BaseModel):
    receipt: str
    agent_id: str
    question: str


@router.post("/answer-assurance/agent", dependencies=[gate(Capability.METRICS_DEFINE)])
def link_answer_agent(connection_id: str, req: AgentProtection):
    from pramanyx import govern
    from pramanyx.semantic.assurance import link_agent
    govern.guard("metric.define", connection_id)
    if len(req.question) > 500:
        raise HTTPException(422, "Use a question of up to 500 characters.")
    return link_agent(connection_id, req.receipt, req.agent_id, req.question)


class AnswerProtection(BaseModel):
    receipt: str
    removal_reason: Optional[str] = None


@router.post("/answer-assurance/role")
def remember_role(connection_id: str, req: AnswerProtection):
    from pramanyx.semantic.metric_roles import remember
    _require_catalog(connection_id)
    return remember(connection_id, req.receipt)


@router.post("/answer-assurance/role/shared", dependencies=[gate(Capability.METRICS_DEFINE)])
def approve_role(connection_id: str, req: AnswerProtection):
    from pramanyx import govern
    from pramanyx.semantic.metric_roles import remember
    _require_catalog(connection_id)
    govern.guard("metric.approve", f"{connection_id}/role/{req.receipt}")
    return remember(connection_id, req.receipt, shared=True)


class AnswerRevision(BaseModel):
    predicates: Optional[list[str]] = None
    receipt: str
    definition_digest: str
    label: str
    measure: str
    save: bool = False


@router.get("/answer-assurance")
def answer_protections(connection_id: str):
    from pramanyx.semantic.assurance import dashboard
    return dashboard(connection_id)


@router.post("/answer-assurance/protect", dependencies=[gate(Capability.METRICS_DEFINE)])
def protect_answer(connection_id: str, req: AnswerProtection):
    from pramanyx import govern
    from pramanyx.semantic.assurance import protect, retire
    govern.guard("metric.define", connection_id)
    if req.removal_reason is not None:
        return retire(connection_id, req.receipt, req.removal_reason)
    return protect(connection_id, req.receipt)


@router.post("/answer-assurance/replay", dependencies=[gate(Capability.METRICS_DEFINE)])
def replay_answers(connection_id: str):
    from pramanyx.semantic.assurance import check
    return check(connection_id, "Manual replay")


@router.post("/answer-assurance/revision", dependencies=[gate(Capability.METRICS_DEFINE)])
def check_answer_revision(connection_id: str, req: AnswerRevision):
    """A preflight never grants a pass. Saving takes the ordinary metric edit path under the registry lock."""
    from pramanyx.ontology.edit_lock import exclusive
    from pramanyx.semantic.assurance import check, dashboard
    from pramanyx.semantic.execution_plan import definition_digest
    with exclusive("answer-assurance", "registry"):
        item = next((i for i in dashboard(connection_id)["items"] if i["id"] == req.receipt), None)
        if not item:
            raise HTTPException(404, "Protected question unavailable.")
        metric = definition_at(item["metric"], connection_id, item["dataset"])
        if not metric or metric.status != "approved" or req.definition_digest != definition_digest(metric):
            raise HTTPException(409, "The definition changed. Refresh before reviewing it again.")
        if not metric.measure or not req.label.strip() or not req.measure.strip():
            raise HTTPException(422, "Select a structured measure and provide its label and aggregate.")
        if len(req.measure) > 500 or len(req.label) > 200:
            raise HTTPException(422, "Shorten the measure or label.")
        from pramanyx.semantic.metric_time import TIME_FIELDS
        predicates = metric.filters if req.predicates is None else req.predicates
        if len(predicates) > 32 or any(not x.strip() or len(x) > 1000 for x in predicates):
            raise HTTPException(422, "Provide up to 32 nonempty filter expressions.")
        edit = MetricRequest(**{**metric.model_dump(exclude=set(TIME_FIELDS)), "filters": predicates,
                                "measure": req.measure.strip(), "label": req.label.strip()})
        if edit.measure == metric.measure and predicates == metric.filters:
            edit.sql = metric.sql
        else:
            _compose_structured(edit)
        status = "proposed" if edit.sql.strip() != metric.sql.strip() else metric.status
        candidate = metric.model_copy(update={"measure": edit.measure, "sql": edit.sql, "label": edit.label,
                                              "filters": predicates, "status": status})
        if req.save:
            update_metric(metric.name, edit, schema=item["dataset"])
            return {"saved": True}
        return check(connection_id, "Preview", candidate=candidate, name=metric.name,
                     dataset=item["dataset"], record=False)


class _StructureRequest(BaseModel):
    apply: bool = False
    names: list[str] = []


@router.post("/metrics/structure/{conn_id}", dependencies=[gate(Capability.METRICS_DEFINE)])
def structure_metrics(conn_id: str, req: _StructureRequest):
    """Split this connection's statements into parts where they exactly can be (M1, §4.1): one table, one measure, a
    WHERE — and the parts give the same figure as the statement on the warehouse, run both ways. ``apply`` false says
    what would be split and why the rest is kept; true saves the split ones, each a new version, their governance as it
    was (the figure is proven the same). Statements of other connections, and the install's, are not touched."""
    from pramanyx.db.connection import open_connection_for
    from pramanyx.semantic.metric_structure import migration_row
    own = [m for m in list_metrics(connection_id=conn_id) if m.connection == conn_id
           and (not req.names or m.name in req.names)]
    dialect = _dialect_of(conn_id)
    db = None
    try:
        db = open_connection_for(conn_id)

        def run(sql: str):
            from pramanyx.semantic.metrics import compute_value
            probe = MetricDefinition(name="__structure_check__", label="check", sql=sql, connection=conn_id)
            v = compute_value(probe, db)
            if v.error:
                raise RuntimeError(v.error)
            return v.value
        rows = [migration_row(m, run, dialect) for m in own]
    finally:
        if db is not None:
            try:
                db.close()
            except Exception as exc:  # noqa: BLE001 — a pooled connection's release; the rows are already read
                from pramanyx.kernel.errors import tolerate
                tolerate(exc, "metric split: the connection could not be released", counter="metrics.structure")
    if req.apply:
        by_name = {(m.name, m.schema_name or ""): m for m in own}
        for row, m in zip(rows, own):
            if row["outcome"] != "split":
                continue
            p = row["parts"]
            before = by_name[(m.name, m.schema_name or "")]
            # the statement it was is kept first — a definition saved before versions were kept has none — so the
            # split can be put back, and the audit names it too
            from pramanyx.semantic.metrics import keep_version
            keep_version(before)
            save_metric(before.model_copy(update={
                "source": p["source"], "measure": p["measure"], "filters": p["filters"], "sql": p["sql"],
                "tables": [p["source"]]}))
            _audit({"metric": m.name, "connection": conn_id, "schema_name": home_schema(m), "action": "structured",
                    "version": m.version, "from_sql": before.sql})
        _restate_briefings(conn_id)
    return {"connection": conn_id, "applied": req.apply,
            "split": sum(1 for r in rows if r["outcome"] == "split"), "kept": sum(1 for r in rows if r["outcome"] != "split"),
            "rows": rows}


# ── M2: one metric engine — a metric grouped by any dimension its source reaches through the ontology's links ────────

class _MetricQuery(BaseModel):
    capture_for_review: bool = False
    coworker_digest: Optional[str] = None
    metric: str
    connection_id: str
    schema_name: Optional[str] = None
    #: property paths of the source's entity, or through its to-one links (`order.status`) — `GET …/dimensions`
    by: list[str] = []
    grain: Optional[str] = None
    start: Optional[str] = None
    end: Optional[str] = None
    #: the object query's own typed filters (`{path, op, value}`), applied on top of the metric's
    filters: list[dict] = []
    #: M3 — a window asked for this read, in place of the one the metric declares (`{}`: none)
    window: Optional[dict] = None
    limit: int = 1000
    #: Arc CA, CP-4 — the dashboard's filters, said as a table and a column (`dashboards/focus.py`): each followed from the
    #: metric's entity across to-one links as a path filter; one no such walk reaches is said back as unfollowed
    focus: list[dict] = []
    #: the day a cohort's outcomes are counted before (`metric_engine.outcome_counted_by`); none, today
    as_of: Optional[str] = None


def metric_for_read(name: str, connection_id: str, schema: Optional[str]):
    from pramanyx.semantic.metrics import ambiguous_dataset
    _require_catalog(connection_id)
    if not schema or schema == ALL_DATASETS:
        matches = [m for m in list_metrics(connection_id=connection_id) if m.name == name]
        if ambiguous_dataset(matches):
            raise HTTPException(status_code=409, detail=f"Select a dataset for '{name}'.")
        return matches[0] if matches else None
    return get_metric(name, connection_id=connection_id, schema_name=schema)


def _engine_inputs(name: str, connection_id: str, schema: Optional[str]):
    from pramanyx.routers.ontology import served_ontology_graph
    m = metric_for_read(name, connection_id, schema)
    if m is None:
        raise HTTPException(status_code=404, detail=f"No metric '{name}' on connection '{connection_id}'.")
    try:
        graph = served_ontology_graph(connection_id, schema)
    except HTTPException:
        graph = None                    # no ontology built: said by the engine, in its own words
    return m, graph


@router.get("/metrics/{name}/dimensions")
def get_metric_dimensions(name: str, connection_id: str, schema: Optional[str] = None):
    """What a metric may be grouped by (M2): its source entity's properties and those one to-one link away — or why it
    cannot be grouped."""
    from pramanyx.semantic import metric_engine as E
    m, graph = _engine_inputs(name, connection_id, schema)
    resolve = lambda ref: get_metric(ref, connection_id=connection_id, schema_name=schema)  # noqa: E731
    from pramanyx.semantic.query_planner import Planner
    planner = Planner(graph, resolve)
    why = E.why_not_grouped(m, graph, planner.resolve)
    try:
        entity = planner.anchor(m).id if not why else ""
    except E.NotCompiled:
        entity = ""
    if why:
        return {"metric": name, "entity": entity, "groupable": False, "why": why, "dimensions": []}
    return {"metric": name, "entity": entity, "groupable": True, "why": "", "dimensions": planner.dimensions(m)}


def metric_of(name: str, connection_id: str, schema_name: Optional[str] = None):
    """A governed metric's definition, as the engine reads it — what a caller asks which entity it is measured on."""
    return _engine_inputs(name, connection_id, schema_name)[0]


def answer_metric(metric: str, connection_id: str, *, schema_name: Optional[str] = None, by: Optional[list] = None,
                  grain: Optional[str] = None, start: Optional[str] = None, end: Optional[str] = None,
                  filters: Optional[list] = None, window: Optional[dict] = None, limit: int = 1000,
                  focus: Optional[list] = None, as_of: Optional[str] = None) -> dict:
    """`POST /metrics/query` for a caller in the platform (a custom app's call, Arc CA): the same answer, the same
    refusals (an `HTTPException` saying why). ``focus`` is the canvas's filters, followed as a dashboard's are."""
    return query_metric(_MetricQuery(metric=metric, connection_id=connection_id, schema_name=schema_name,
                                     by=list(by or []), grain=grain, start=start, end=end, filters=list(filters or []),
                                     window=window, limit=limit, focus=list(focus or []), as_of=as_of))


def _one_whole_figure(m: Any, req: "_MetricQuery") -> bool:
    """A metric written as one whole statement, asked for its one figure over a period — nothing grouped, no grain, no
    condition, no canvas focus: the engine cannot compile it (it joins through the ontology's links, and a statement has
    none to group by), but it is measured for a period every day, the way the Metrics page and the Briefing measure it
    (2026-12-03, rebuilding Metrics as a canvas by hand: Gross Margin Percentage and Repeat Purchase Rate were refused
    "cannot be grouped" when nothing was grouped)."""
    from pramanyx.semantic import metric_time as mt
    from pramanyx.semantic.metric_structure import structured
    return (not structured(m) and not req.by and not req.grain and not req.filters and not req.focus and not req.window
            and bool(req.start) and bool(req.end) and mt.declared(m))


def _whole_statement_figure(m: Any, req: "_MetricQuery", snapshot=None) -> dict:
    """The one figure of a whole-statement metric over ``[start, end)``: its statement measured for the window by
    `metric_time.measure_sql` through the connection's period reader — the one the Metrics page reads, so the two never
    disagree — its outcomes counted up to today in the person's clock. A failed read is a 502 saying why, never a 0."""
    from datetime import date

    from pramanyx.kernel.clock import person_clock, today_for
    from pramanyx.knowledge import period_brief
    from pramanyx.semantic import metric_engine as E
    from pramanyx.semantic import metric_time as mt
    try:
        start, end = date.fromisoformat(str(req.start)[:10]), date.fromisoformat(str(req.end)[:10])
    except ValueError:
        raise HTTPException(status_code=422, detail={"code": "METRIC_NOT_COMPILED", "why": "a period is two days, as YYYY-MM-DD"})
    window = mt.Window("current", start, end, as_of=date.fromisoformat(req.as_of[:10]) if req.as_of else today_for(person_clock()))
    plan = None
    if m.status == "approved":
        from pramanyx.semantic.execution_plan import read_statement
        try:
            plan, values = read_statement(m, req.connection_id, req.schema_name, start=req.start,
                                          end=req.end, as_of=req.as_of)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except (RuntimeError, KeyError) as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        sql, why = plan.sql, ""
        if snapshot is not None and plan.snapshot:
            snapshot.update(plan.snapshot)
        rows = [{"window": "current", "value": row[0]} for row in values]
    else:
        with period_brief.connection_runner(req.connection_id, schema_name=req.schema_name) as (run_sql, dialect):
            sql, _why = mt.measure_sql(m, [window], dialect=dialect)
            rows, why = mt.run_measure_sql(sql, run_sql) if sql else ([], _why)
    if why:
        raise HTTPException(status_code=502, detail={"code": "METRIC_QUERY_FAILED", "why": why})
    value = next((r["value"] for r in rows if r["window"] == "current"), None)
    unit, unit_why = E.unit_of(m, lambda ref: get_metric(ref, connection_id=req.connection_id, schema_name=req.schema_name))
    from pramanyx.ontology.vocabulary import format_for
    fmt = format_for(req.connection_id, f"metric:{m.name}")
    return {"metric": m.name, "label": m.label, "unit": unit, "unit_why": unit_why, "format": fmt.to_dict() if fmt else None,
            "by": [], "grain": None, "columns": [m.name], "rows": [[value]] if rows else [],
            **({"semantic_plan": plan.explain()} if plan else {}),
            "caveats": [f"{m.label or m.name} is one whole statement: measured for the period as the Metrics page measures "
                        "it, never grouped."], "sql": sql or "", "links": []}


@router.post("/metrics/query", dependencies=[Depends(reserve)])
def query_metric(req: _MetricQuery, request: Request = None):
    """A metric grouped by any dimension, by a grain, over a period (M2, §4.2): compiled by the object compiler — joins
    from the ontology's links only, to-many pre-aggregated, unmeasured or ambiguous links refused with why — and run
    through the object door, as `POST /objects/query` runs, so the same row policies and guards hold. A metric that
    cannot be compiled is a 422 saying why, so a caller can fall back to the path it had."""
    from pramanyx.rbac.agent_gate import is_agent_request
    if req.coworker_digest is not None:
        from pramanyx.semantic.answer_comparison import record_metric
        result, snapshot = _verified_read(req)
        return record_metric(result, "coworker", snapshot)
    if req.capture_for_review:
        from pramanyx.semantic.answer_comparison import record_metric
        snapshot = {}
        result = _query_metric(req, snapshot)
        if not result.get("semantic_plan"):
            raise HTTPException(422, "Choose an approved metric for answer protection.")
        recorded = record_metric(result, "metrics", snapshot)
        if not snapshot.get("source"):
            recorded["snapshot_reason"] = snapshot.get("reason") or "Only the plan can be reproduced."
        return recorded
    snapshot = {} if request is not None and is_agent_request(request) else None
    return _record_coworker(request, _query_metric(req, snapshot), snapshot)


def _verified_read(req: _MetricQuery):
    from pramanyx.semantic.execution_plan import definition_digest
    metric = metric_for_read(req.metric, req.connection_id, req.schema_name)
    if not metric or metric.status != "approved" or definition_digest(metric) != req.coworker_digest:
        raise HTTPException(409, "This definition changed. Refresh the approved metrics.")
    snapshot = {}
    from pramanyx.semantic.metric_structure import structured
    if structured(metric) or any((req.by, req.grain, req.start, req.end, req.filters, req.focus, req.window, req.as_of)):
        result = _query_metric(req, snapshot)
    else:
        from pramanyx.semantic.execution_plan import read_statement
        try:
            bound, rows = read_statement(metric, req.connection_id, req.schema_name)
        except (ValueError, RuntimeError, KeyError) as exc:
            raise HTTPException(422, "Could not execute the approved statement.") from exc
        snapshot.update(bound.snapshot or {})
        result = {"rows": rows, "sql": bound.sql, "semantic_plan": bound.explain()}
    if len(result["rows"]) != 1 or len(result["rows"][0]) != 1:
        raise HTTPException(422, "This metric requires a breakdown.")
    plan = result.get("semantic_plan") or {}
    if plan.get("definition_digest") != req.coworker_digest or plan.get("sql") != result.get("sql"):
        raise HTTPException(409, "The executed plan could not be verified.")
    return result, snapshot


class _CapacityRead(BaseModel):
    connection_id: str
    metric: str
    schema_name: Optional[str] = None
    coworker_digest: str


@router.post("/metrics/capacity", dependencies=[Depends(reserve)])
def capacity_read(req: _CapacityRead, request: Request):
    """One real approved read. Do not publish load checks as new business answers."""
    import time
    started = time.monotonic()
    result, _ = _verified_read(_MetricQuery(**req.model_dump()))
    plan = result["semantic_plan"]
    if not plan.get("id") or plan.get("connection_id") != req.connection_id:
        raise HTTPException(409, "Cannot verify the source of this result.")
    return {**request.state.admission.stats(), "plan": plan["id"], "value": result["rows"][0][0],
            "duration_ms": round((time.monotonic() - started) * 1000)}


def _record_coworker(request, result, snapshot=None):
    from pramanyx.rbac.agent_gate import is_agent_request
    from pramanyx.semantic.answer_comparison import record_metric
    if request is not None and is_agent_request(request):
        return record_metric(result, "coworker", snapshot)
    return result


def canvas_metric_result(connection_id, schema, name, snapshot):
    """Execute a selected metric and leave its recording to the Canvas caller."""
    return _query_metric(_MetricQuery(connection_id=connection_id, schema_name=schema, metric=name), snapshot)


def _query_metric(req, snapshot=None):
    from pramanyx.semantic import metric_engine as E
    from pramanyx.semantic.object_query import ObjectQueryRefused
    m, graph = _engine_inputs(req.metric, req.connection_id, req.schema_name)
    if _one_whole_figure(m, req):
        return _whole_statement_figure(m, req, snapshot)
    resolve = lambda ref: get_metric(ref, connection_id=req.connection_id, schema_name=req.schema_name)  # noqa: E731
    if graph is None:
        raise HTTPException(status_code=422, detail={"code": "METRIC_NOT_COMPILED",
                                                     "why": "this connection has no ontology yet — the engine joins only through its links"})
    filters, unfollowed, by_column = list(req.filters), [], None
    if req.focus or req.by:
        from pramanyx.dashboards import focus_paths as FP
        from pramanyx.semantic.query_planner import Planner
        planner = Planner(graph, resolve)
        resolve = planner.resolve
        try:
            start = planner.anchor(m).id
            paths = FP.Paths.for_metric(planner, m)
        except E.NotCompiled as exc:
            raise HTTPException(status_code=422, detail={"code": "METRIC_NOT_COMPILED", "why": str(exc)}) from exc
        if req.focus:
            followed, unfollowed = FP.filters_for(paths, start, req.focus)
            for missing in unfollowed:
                if missing.get("requires_role"):
                    raise HTTPException(status_code=422, detail={"code": "METRIC_NOT_COMPILED", "why": missing["why"]})
            filters += followed
        if len(req.by) == 1:
            by_column = paths.column_of(start, req.by[0])      # what a click on one of its groups filters the dashboard by
    try:
        with E.runner(req.connection_id, req.schema_name, graph, snapshot=snapshot) as run:
            compiled, columns, rows = run(m, resolve=resolve, window=req.window, by=req.by, grain=req.grain,
                                          start=req.start, end=req.end, filters=filters, limit=req.limit,
                                          **({"as_of": req.as_of} if req.as_of else {}))
    except (E.NotCompiled, ObjectQueryRefused) as e:
        raise HTTPException(status_code=422, detail={"code": "METRIC_NOT_COMPILED", "why": str(e)})
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail={"code": "METRIC_QUERY_FAILED", "why": str(e)})
    unit, unit_why = E.unit_of(m, resolve)
    from pramanyx.ontology.vocabulary import format_for
    fmt = format_for(req.connection_id, f"metric:{m.name}")
    return {"metric": m.name, "label": m.label, "unit": unit, "unit_why": unit_why, "format": fmt.to_dict() if fmt else None,
            "by": req.by, "grain": req.grain,
            "columns": [m.name if c == compiled.value else c for c in columns], "rows": rows,
            "caveats": compiled.caveats, "sql": compiled.sql, "links": compiled.links,
            **({"run_id": compiled.history_id} if getattr(compiled, "history_id", None) else {}),
            **({"semantic_plan": compiled.semantic_plan.explain()} if compiled.semantic_plan else {}),
            **({"unfollowed": unfollowed} if unfollowed else {}), **({"by_column": by_column} if by_column else {})}


# ── M4: the words a metric is known by, and how its figures are shown ───────────────────────────────────────────────

class _MetricWords(BaseModel):
    connection: str
    add: list[str] = []
    remove: list[str] = []


@router.put("/metrics/{name}/synonyms", dependencies=[gate(Capability.METRICS_DEFINE)])
def put_metric_synonyms(name: str, req: _MetricWords):
    """The words people call a metric (M4, §4.6): kept in the vocabulary store that holds every synonym (subject kind
    `metric`), a person's own; read by the answer path's matching and by Discover's search."""
    from pramanyx.ontology import vocabulary
    if req.connection == GLOBAL_CONNECTION or get_metric(name, connection_id=req.connection) is None:
        raise HTTPException(status_code=404, detail=f"No metric '{name}' on connection '{req.connection}'.")
    for term in req.add:
        if term.strip():
            vocabulary.add_synonym(req.connection, "metric", name, term.strip(), source="human",
                                   note="added on the metric's page")
    for term in req.remove:
        vocabulary.remove_synonym(req.connection, "metric", name, term)
    return {"metric": name, "synonyms": vocabulary.metric_words(req.connection).get(name, [])}


class _MetricFormat(BaseModel):
    connection: str
    #: number · currency · percent · compact — or empty to take the format off
    format: Optional[str] = None
    decimals: Optional[int] = None
    currency: str = ""
    compact: bool = False


@router.put("/metrics/{name}/format", dependencies=[gate(Capability.METRICS_DEFINE)])
def put_metric_format(name: str, req: _MetricFormat):
    """How a metric's figures are shown (M4, §4.6) — the vocabulary store's `FormatSpec`, read by the web's number
    formatting in place of guessing from the unit's words. No format takes it off."""
    from pramanyx.ontology import vocabulary
    if req.connection == GLOBAL_CONNECTION or get_metric(name, connection_id=req.connection) is None:
        raise HTTPException(status_code=404, detail=f"No metric '{name}' on connection '{req.connection}'.")
    if not req.format:
        vocabulary.clear_format(req.connection, f"metric:{name}")
        return {"metric": name, "format": None}
    if req.format not in ("number", "currency", "percent", "compact"):
        raise HTTPException(status_code=422, detail="a metric's format is number, currency, percent or compact")
    if req.format == "currency" and not (len(req.currency) == 3 and req.currency.isalpha()):
        raise HTTPException(status_code=422, detail="a currency is its three-letter code, e.g. USD or EUR")
    if req.decimals is not None and not 0 <= req.decimals <= 6:
        raise HTTPException(status_code=422, detail="decimals are 0 to 6")
    spec = vocabulary.set_format(req.connection, f"metric:{name}", vocabulary.FormatSpec(
        format=req.format, decimals=req.decimals, currency=req.currency.upper(), compact=req.compact))
    return {"metric": name, "format": spec.to_dict()}


# ── M6: metric view YAML out (in is the intake file door's) ─────────────────────────────────────────────────────────

@router.get("/metrics/metric-view/{conn_id}")
def export_metric_view(conn_id: str):
    """This connection's structured metrics as metric view YAML (version 1.1), one document per source
    (the metric-views plan's M6, §4.7), and what is not written, by name — a statement is not a metric view."""
    _require_catalog(conn_id)
    from pramanyx.intake.metric_view import export_metric_views
    text, said = export_metric_views(conn_id, dialect=_dialect_of(conn_id))
    return {"connection": conn_id, "yaml": text, "said": said}


class _MetricEntity(BaseModel):
    """Arc OC-3 — the entity a metric measures, an ontology id; empty clears it."""
    entity: Optional[str] = None


@router.put("/metrics/{name}/entity", dependencies=[gate(Capability.METRICS_DEFINE)])
def confirm_metric_entity(name: str, req: _MetricEntity, connection_id: str, schema: Optional[str] = None):
    """Arc OC-3 — confirm which entity a metric measures (`GET /ontology/keys` proposes one from its grain), as the
    person signed in. The entity must be one the metric's dataset serves; empty clears the key. Its statement, status
    and version are untouched: keying says what the metric is about, it does not change what it computes."""
    _require_own_organisation(connection_id)
    from pramanyx import govern
    govern.guard("metric.define", name)
    existing = _addressed(name, connection_id, _dataset(schema))
    if existing is None or existing.connection != connection_id:
        raise HTTPException(status_code=404, detail=f"'{name}' has no definition of its own on connection "
                                                    f"'{connection_id}' to key")
    entity = (req.entity or "").strip()
    if entity:
        from pramanyx.routers.ontology import served_ontology_graph
        dataset = home_schema(existing)
        graph = served_ontology_graph(connection_id, None if dataset in ("", "*") else dataset)
        known = sorted(graph.entities) if graph is not None else []
        if entity not in known:
            raise HTTPException(status_code=400, detail=(
                f"no entity '{entity}' on this connection's ontology"
                + (f" — entities: {', '.join(known)}" if known else " — none is built")))
    keyed = existing.model_copy(update={"entity": entity or None, "entity_confirmed_by": caller() if entity else None})
    save_metric(keyed)
    _audit({"metric": name, "connection": connection_id, "schema_name": home_schema(keyed),
            "action": "entity_confirmed" if entity else "entity_cleared", "entity": entity})
    return keyed.model_dump()


class _MetricOwner(BaseModel):
    """Who answers for a metric, and nothing else."""
    owner: str = ""


@router.put("/metrics/{name}/owner", dependencies=[gate(Capability.METRICS_DEFINE)])
def set_metric_owner(name: str, req: _MetricOwner, connection_id: str, schema: Optional[str] = None):
    """Say who owns a metric — a team or a person — or, with no name, that nobody does. The Briefing's storylines
    stand on a metric and take its owner (`briefing/storylines.py`), so "Take it" and "Give it to a team" there
    are this door. Its statement, status, version, unit and dates are untouched: a full edit re-sends the whole
    definition, and re-sent date fields read as a person's confirmation. An owner is not something a stored Briefing
    reads (`_BRIEFING_BLIND`), so no edition is restated."""
    _require_own_organisation(connection_id)
    from pramanyx import govern
    govern.guard("metric.define", name)
    existing = _addressed(name, connection_id, _dataset(schema))
    if existing is None or existing.connection != connection_id:
        raise HTTPException(status_code=404, detail=f"'{name}' has no definition of its own on connection "
                                                    f"'{connection_id}' to give an owner")
    owner = " ".join((req.owner or "").split())
    if len(owner) > 120:
        raise HTTPException(status_code=422, detail="an owner is a team's or a person's name — at most 120 characters")
    owned = existing.model_copy(update={"owner": owner or None})
    save_metric(owned)
    _audit({"metric": name, "connection": connection_id, "schema_name": home_schema(owned),
            "action": "owner_set" if owner else "owner_cleared", "owner": owner, "was": existing.owner or ""})
    return owned.model_dump()


@router.post("/metrics/{name}/promote", dependencies=[gate(Capability.METRICS_DEFINE)])
def promote_metric(name: str, connection_id: str, schema: str):
    """Promote one dataset's definition to its whole CONNECTION (the user, 2026-10-07: datasets
    *"should be distinctly defined for each of the schema with a possibility of promoting it to the
    connection level"*). Every dataset then reads it, except one that keeps a definition of its
    own under the same name. Its governance state moves with it; the move is audited."""
    existing = definition_at(name, connection_id, schema)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"No definition '{name}' in dataset '{schema}'.")
    was = home_schema(existing)
    if was == ALL_DATASETS:
        raise HTTPException(status_code=409, detail=f"'{name}' already belongs to every dataset of this connection.")
    if definition_at(name, connection_id, ALL_DATASETS) is not None:
        raise HTTPException(status_code=409, detail=(
            f"This connection already has a '{name}' for every dataset — open it to compare, then "
            f"remove or rename one of the two."))
    from pramanyx import govern
    govern.guard("metric.define", name)
    promoted = existing.model_copy(update={"schema_name": ALL_DATASETS})
    move_metric(name, connection_id, was, promoted)
    _restate_briefings(connection_id)
    _audit({"metric": name, "connection": connection_id, "schema_name": ALL_DATASETS,
            "action": "promoted", "from_schema": was})
    return promoted.model_dump()


class TransitionRequest(BaseModel):
    action: str   # propose | approve | reject | deprecate
    #: IGNORED — the transition is the signed-in person's (`caller`). It was required, and the
    #: Metrics tab asked whoever clicked Approve to type a name, which is what it then recorded.
    actor: str = ""
    #: WHICH connection's definition is being governed. Resolving by name alone meant a
    #: transition aimed at one connection's `revenue` landed on another's — live, an
    #: approve intended for theLook's draft was refused because the SAMPLES `revenue`
    #: was already approved, and the draft stayed unapproved with no sign why.
    #: Approval is per formula, and two connections' formulas are different things.
    connection: str = GLOBAL_CONNECTION
    #: WHICH dataset's definition, when two datasets each define the name.
    schema_name: Optional[str] = None
    #: Approve a definition that measures exactly what an approved one does. Refused without it
    #: (409 `same_as_approved`); with it, the audit names the metric it measures the same as.
    approve_anyway: bool = False
    #: Approve a definition whose formula does not do what its name says (`metric_name_check`), having read why.
    #: Refused without it (409 `name_and_formula_disagree`); with it, the audit keeps what was read.
    name_read: bool = False


@router.post("/metrics/{name}/transition", dependencies=[gate(Capability.METRICS_DEFINE)])
def transition_metric(name: str, req: TransitionRequest):
    """B-8 — drive a metric through its governance lifecycle (propose → approve →
    deprecate …). Validates the transition, persists the new state, and journals an
    audit event so the trail is queryable."""
    from datetime import datetime, timezone
    from pramanyx.semantic.governance import apply_transition
    from pramanyx.kernel.ledger import Ledger

    m = _addressed(name, req.connection, _dataset(req.schema_name))
    if not m:
        raise HTTPException(
            status_code=404,
            detail=f"Metric '{name}' not found for connection '{req.connection}'.")
    # G1: the two DECLARED transitions carry their declared risk — `metric.approve` is HIGH
    # (it is what makes a formula authoritative for every later answer) and `metric.propose`
    # is LOW. Verbs govern.actions does not declare are left to the existing transition
    # validation rather than silently reclassified HIGH by `classify`'s fail-safe: widening
    # the gate is a governance decision, and this change is about closing declared gaps.
    if (_action := GUARDED_TRANSITIONS.get(str(req.action or "").strip().lower())):
        from pramanyx import govern
        govern.guard(_action, name)
    now = datetime.now(timezone.utc).isoformat()
    # A definition whose date cannot bound its rows is not made authoritative: every period's figure would be another
    # period's (the user, 2026-10-26: "Make sure that this never happens again"). Its dates unset is not this — that
    # metric is simply not measured for a period, and says so.
    if str(req.action or "").strip().lower() == "approve":
        # 2026-11-26: theLook's "Daily Active Users", written by a model, counted distinct users over the whole period
        # and was approved in one click. A name its formula does not keep is approved only by someone who read why.
        from pramanyx.semantic.metric_name_check import mismatches, model_written
        if (said := mismatches(m)) and not req.name_read:
            by = model_written(m)
            raise HTTPException(status_code=409, detail={
                "reason": "name_and_formula_disagree", "said": said, "written_by": by,
                "message": (f"{m.label or name}'s formula does not do what its name says: {'; '.join(said)}."
                            + (f" It was written by {by}." if by else "")
                            + " Change the formula or the name, or approve it having read this.")})
        from pramanyx.semantic.metric_time import unbounded_date
        if (why := unbounded_date(m)):
            raise HTTPException(status_code=409, detail={
                "reason": "window_unbounded",
                "message": (f"{m.label or name} cannot be approved: {why}. A day's, a week's or a month's figure "
                            "would not be that period's.")})
    # Arc MC, MC-0 — the figures, not only the SQL: one that never moves, one outside its recipe's sane range, a recipe
    # whose roles are bound to the wrong columns (the user's call, 2026-10-26: refuse at approval).
    figures = _figure_gates(m, req.connection) if str(req.action or "").strip().lower() == "approve" else None
    if figures and figures.get("refused"):
        reason, why = figures["refused"]
        raise HTTPException(status_code=409, detail={
            "reason": reason, "gates": figures["gates"],
            "message": f"{m.label or name} cannot be approved: {why}."})
    # One measure, one approved definition (the user, 2026-10-08: "Why should we have duplicates?").
    # The name check at definition never saw two names for one figure; the approval is where a
    # definition becomes authoritative, so it is checked here, by its figures.
    twin = _twin_check(m, req.connection) if str(req.action or "").strip().lower() == "approve" else None
    if twin and twin.get("twin") and not req.approve_anyway:
        from pramanyx.semantic import metric_twins
        raise HTTPException(status_code=409, detail={
            "reason": "same_as_approved", "twin": twin["twin"], "message": metric_twins.said(m, twin)})
    try:
        updated, audit = apply_transition(m.model_dump(), req.action, caller(), now)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    save_metric(MetricDefinition(**updated))
    _restate_briefings(req.connection)
    audit = {**audit, "connection": req.connection, "schema_name": home_schema(m)}
    if twin and twin.get("twin"):
        audit["approved_though_same_as"] = twin["twin"]["name"]
    elif twin and not twin.get("checked"):
        audit["same_as_check"] = f"not read: {twin.get('why') or 'unknown'}"
    if figures and figures.get("unread"):
        audit["figure_check"] = f"not read: {figures['unread']}"
    Ledger.default().emit("metric.governance", audit)
    if updated.get("status") == "approved":
        _reopen_questions(req.connection, home_schema(m), f"{m.label or name} was approved")
    return {"metric": updated, "audit": audit}


def _figure_check(m: MetricDefinition) -> Optional[dict]:
    """The moves gate's verdict on an approved metric, when its figures were read within the hour — else None: not
    read is not a verdict, and this list never opens a warehouse to find out."""
    if m.status != "approved" or not m.connection or m.connection == GLOBAL_CONNECTION:
        return None
    from pramanyx.semantic import metric_gates
    hit = metric_gates.cached(m, m.connection)
    moves = (hit or {}).get("moves")
    return {"ok": moves.get("ok"), "reason": moves.get("reason") or "", "why": moves.get("why") or ""} if moves else None


def _figure_gates(m: MetricDefinition, connection: str) -> dict:
    """Arc MC, MC-0 — ``metric_gates.check``: ``{"gates", "refused", "unread"}``, ``refused`` the first gate that failed
    as ``(reason, why)``."""
    from pramanyx.semantic import metric_gates
    verdict = metric_gates.check(m, connection)
    gates = {g: verdict[g] for g in ("moves", "sane_range", "binding")}
    return {"gates": gates, "refused": metric_gates.refusal(verdict), "unread": metric_gates.not_read(verdict)}


def _twin_check(m: MetricDefinition, connection: str) -> dict:
    """``metric_twins.twin_of`` against this connection's approved definitions in the metric's dataset
    (and the ones every dataset reads), on the connection's own warehouse. A check that cannot run
    says so; it never stops an approval by itself."""
    from datetime import datetime, timezone

    from pramanyx.knowledge import period_brief
    from pramanyx.semantic import metric_twins

    home = home_schema(m)
    approved = [x for x in list_metrics(connection_id=connection, schema_name=None if home == ALL_DATASETS else home)
                if x.status == "approved" and x.connection == connection]
    if not metric_twins.candidates(m, approved):
        return dict(metric_twins.NO_TWIN)               # nothing reads its tables: nothing to measure
    try:
        with period_brief.connection_runner(connection) as (run_sql, dialect):
            return metric_twins.twin_of(m, approved, run_sql=run_sql, dialect=dialect,
                                        today=datetime.now(timezone.utc).date())
    except Exception as exc:  # noqa: BLE001 — not known is said in the audit, never taken for "no twin"
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "whether a metric measures the same as an approved one could not be read",
                 counter="metrics.twin_check")
        return {"twin": None, "months": 0, "checked": False,
                "why": f"the connection could not be opened ({type(exc).__name__})"}


def _reopen_questions(conn_id: Optional[str], schema: Optional[str], why: str) -> None:
    """A newly approved metric is a named event that reopens its dataset's questions (exploration
    principles §3): the next check asks them, the model's curiosity included, within the budget. A
    metric promoted to the connection reopens every dataset of it."""
    if not conn_id:
        return
    try:
        from pramanyx.explorer import program
        from pramanyx.explorer import store as expl_store
        from pramanyx.semantic.metrics import ALL_DATASETS
        keys = expl_store.schema_run_keys(conn_id)
        if not keys:
            targets = [conn_id]
        elif schema and schema != ALL_DATASETS:
            targets = [k for k in keys if k == f"{conn_id}__{schema}"] or [conn_id]
        else:
            targets = keys
        for k in targets:
            program.reopen(k, why)
    except Exception as exc:  # noqa: BLE001 — the approval stands; the reopen is the explorer's to miss
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "an approved metric could not reopen its dataset's questions", counter="metrics.reopen")


def _trail(name: str, connection: Optional[str] = None, schema: Optional[str] = None) -> list[dict]:
    """A definition's governance events, newest first. An event recorded before events named their
    connection and dataset is kept — it cannot be told apart, and dropping it would hide history."""
    from pramanyx.kernel.ledger import Ledger
    events = Ledger.default().events(kind="metric.governance", limit=1000)
    out = []
    for e in events:
        p = e.get("payload") or {}
        if p.get("metric") != name and p.get("from_name") != name:
            continue
        if connection and p.get("connection") and p.get("connection") != connection:
            continue
        if schema and p.get("schema_name") and not same_dataset(p.get("schema_name"), schema):
            continue
        out.append(p)
    return out


@router.get("/metrics/{name}/audit")
def metric_audit(name: str, limit: int = 50, connection_id: Optional[str] = None,
                 schema: Optional[str] = None):
    """The governance audit trail for a metric — every transition, newest first."""
    from pramanyx.metastore.sync import visible_ids
    allowed = visible_ids()
    if connection_id:
        _require_catalog(connection_id)
    events = _trail(name, connection_id, schema)
    if allowed is not None:
        # A scoped reader cannot verify an event that predates catalog IDs.
        events = [e for e in events if e.get("connection") in allowed]
    return {"metric": name, "audit": events[:limit]}


@router.get("/metrics/{name}/definition-report")
async def metric_definition_report(name: str, conn_id: str, schema: Optional[str] = None):
    """A3 — the instrument beside the approval ask.

    `POST /metrics/{name}/transition` validates the lifecycle, persists and journals, and tells
    the approver nothing about what they are approving. This answers the four questions the bare
    ask leaves open: what this is changing from, whether it executes and what it reads, what the
    definition leaves undeclared, and how reproducible that read is.

    **Advisory.** It never holds or refuses anything — the definition is the user's call, and
    `semantic/definition_report.py` cannot even import the module that holds a send.

    Spelled `conn_id`, like its three siblings (`/value`, `/validate`, `/freshness`) and for the
    same reason `/metrics/catalogue/{conn_id}` is: `require_capability` declares `connection_id`
    as a QUERY parameter and FastAPI refuses one name declared both ways on a route. This door is
    ungated because it is a read, as every other read on this router is.

    🔴 It resolves the metric SCOPED, then checks the connection came back matching — the same
    two steps `transition_metric` takes. `get_metric` falls back to the GLOBAL definition when a
    connection has none of its own, which is why `/value`, `/validate` and `/freshness` (all of
    which call `get_metric(name)` with no connection) can answer for a formula belonging to
    somebody else entirely. Reporting on the wrong definition is worse here than anywhere: this
    screen exists to be trusted at the moment a person commits to one.
    """
    _require_catalog(conn_id)
    from pramanyx.db.connection import open_connection_for
    from pramanyx.kernel.errors import tolerate
    from pramanyx.semantic.definition_report import build_report

    metric = _addressed(name, conn_id, _dataset(schema))
    if not metric:
        raise HTTPException(
            status_code=404,
            detail=f"Metric '{name}' not found for connection '{conn_id}'.")

    trail = _trail(name, conn_id, schema)

    try:
        db = await asyncio.to_thread(open_connection_for, conn_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Connection not found")

    def _work():
        try:
            # `table_cols` is deliberately NOT supplied: the only accessor here
            # (`routers/_shared.get_schema_cached`) BUILDS on a cache miss, and a read that
            # builds is the defect that once hung `GET /ontology`. The report records the
            # grain check as skipped, with the reason, rather than silently omitting it.
            return build_report(metric, db, connection_id=conn_id, audit_events=trail)
        finally:
            try:
                db.close()
            except Exception as exc:
                tolerate(exc, "definition-report connection close is best-effort",
                         counter="metrics.definition_report.close")

    report = await asyncio.to_thread(_work)
    return _report_payload(report)


def _report_payload(report) -> dict:
    """Serialise the report for the wire, keeping every typed verdict's WORD.

    The outcome and mode strings travel verbatim — flattening `unavailable` to a null value or
    `unpinnable` to an absent field is exactly the collapse the dataclasses refuse to make.
    """
    def claim(c) -> dict:
        return {
            "outcome": c.outcome,
            "summary": c.summary,
            "findings": [{"code": f.code, "severity": f.severity,
                          "what": f.what, "evidence": f.evidence} for f in c.findings],
            "detail": dict(c.detail),
        }

    return {
        "metric": report.metric,
        "connection_id": report.connection_id,
        "status": report.status,
        "version": report.version,
        "advisory": report.advisory,
        "taken_at": report.taken_at,
        "predecessor": claim(report.predecessor),
        "execution": claim(report.execution),
        "declaration": claim(report.declaration),
        "segments": claim(report.segments),
        "population": {
            "mode": report.population.mode,
            "reason": report.population.reason,
            "token": report.population.token,
            "tables": list(report.population.tables),
            "taken_at": report.population.taken_at,
            "reproducible": report.population.reproducible,
        },
        "defects": [f.code for f in report.defects],
    }


@router.delete("/metrics/{name}", dependencies=[gate(Capability.METRICS_DEFINE)])
def remove_metric(name: str, sql: Optional[str] = None,
                  connection: Optional[str] = None, schema: Optional[str] = None):
    """Remove a metric — the one irreversible verb on this router, and until now the only
    unguarded one.

    Defining and editing were capability-gated and audited "so defining a governed metric
    leaves a trail"; deleting was neither, and omitting `sql` removes EVERY grain sharing
    the name. Two such calls emptied the catalogue on a live install — including a formula
    carrying `approved_by: Finance` — and nothing anywhere recorded it. The trail endpoint
    below would have shown a metric's whole history with its deletion missing.

    `metric.delete` is declared HIGH, so a definition that was EVER approved asks for approval
    like every other destructive verb. One nobody ever approved — a draft, a proposal — is
    removed on the person's click (the user, 2026-10-07: *"the right to remove the proposed
    Metric"*): nothing was ever measured or sent on it. Either way the removal lands in the same
    `metric.governance` trail as the transitions that preceded it, stamped with who removed it.

    `connection` (and `schema`, its dataset) narrows it to ONE definition, and records the name as
    removed there, so the explorer or a package that proposed it does not propose it again.
    Omitted, the old behaviour stands and every connection's metric of that name goes — which is
    what you want when retiring a name outright, and emphatically not what you want when one
    warehouse redefines its own `revenue`.
    """
    from pramanyx import govern

    # Read BEFORE deleting: the trail should say what was removed, and afterwards there is
    # nothing left to describe. SCOPED to the same connection `delete_metric` is about to use —
    # the deletion was always scoped, but the row read to DESCRIBE it was not, so the audit
    # entry could credit another connection's owner for a definition that never moved. A trail
    # that misdescribes what it recorded is worse than no trail, because it is believed.
    # With `connection` omitted the resolver behaves exactly as before, which is right: every
    # definition of that name is going, and the entry describes one of them.
    doomed = (definition_at(name, connection, schema) if connection and schema
              else get_metric(name, connection_id=connection))
    if doomed is None or connection is None or int(doomed.version or 0) > 0 or doomed.status in ("approved", "deprecated"):
        govern.guard("metric.delete", name)
    if not delete_metric(name, sql=sql, connection_id=connection, schema_name=schema):
        raise HTTPException(status_code=404, detail=f"Metric '{name}' not found.")
    dataset = home_schema(doomed) if doomed is not None else (schema or ALL_DATASETS)
    if connection:
        from pramanyx.semantic.metrics import dismiss_proposal
        dismiss_proposal(connection, dataset, name, by=caller(),
                         label=(doomed.label if doomed else name), source="defined")
    _audit({
        "metric": name,
        "connection": connection,
        "schema_name": dataset if connection else None,
        "action": "delete",
        # Which grain, when a name carries several. `null` means every one of them went.
        "sql": sql,
        "approved_by": (doomed.approved_by if doomed else None),
        "owner": (doomed.owner if doomed else None),
    })
    return {"ok": True, "name": name}


@router.post("/metrics/{name}/validate")
async def run_metric_validation(name: str, conn_id: str):
    """Run all quality_tests for a metric against the given connection.

    Resolved SCOPED — see `get_metric_value` for the measurement behind this. Running one
    connection's quality tests against another's warehouse reports on a contract nobody wrote.
    """
    from pramanyx.db.connection import open_connection_for

    metric = metric_for_read(name, conn_id, None)
    if not metric:
        raise HTTPException(status_code=404, detail=f"Metric '{name}' not found.")
    def _work():
        try:
            db = open_connection_for(conn_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="Connection not found")
        try:
            return validate_metric(metric, db)
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e)) from e
        finally:
            db.close()

    result = await asyncio.to_thread(_work)
    return result.model_dump()


@router.get("/metrics/{name}/freshness")
async def get_metric_freshness(name: str, conn_id: str):
    """Check the freshness of a metric's underlying data against its SLA.

    Resolved SCOPED — see `get_metric_value`. An SLA is a promise a particular team made about
    a particular warehouse; answering with another connection's is not a near-miss, it is a
    different promise.
    """
    from pramanyx.db.connection import open_connection_for

    metric = metric_for_read(name, conn_id, None)
    if not metric:
        raise HTTPException(status_code=404, detail=f"Metric '{name}' not found.")
    try:
        db = await asyncio.to_thread(open_connection_for, conn_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Connection not found")

    def _work():
        try:
            return check_freshness(metric, db)
        finally:
            try:
                db.close()
            except Exception:
                pass

    try:
        result = await asyncio.to_thread(_work)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    return result.model_dump()


@router.get("/metrics/{name}/value", dependencies=[Depends(reserve)])
async def get_metric_value(name: str, conn_id: str, schema: Optional[str] = None, request: Request = None):
    """Compute a governed metric's CURRENT value by running its registered SQL
    against a connection — the exact governed number, not an LLM re-derivation.
    This is what the MCP `get_metric` tool returns so an external agent binds to
    the same definition the rest of Pramanyx enforces (vs improvising a formula).

    🔴 Resolved SCOPED. Until 2026-09-20 this read `get_metric(name)` with no connection, and
    the resolver's no-connection branch returns the FIRST row matching the name, whatever
    connection owns it. Measured live: `GET /metrics/revenue/value?conn_id=8233e4fd` answered
    `SUM(total_amount) FROM orders` — the `samples` definition, on a connection id that is no
    longer in `GET /connections` at all — with the `samples` caveat prose attached, at HTTP 200,
    and no field naming whose definition had run. It failed on theLook only because
    `total_amount` is not a column there; where the names overlap it returns a confident number
    for a formula the caller never asked about. The promise in the docstring above — "the exact
    governed number, not an LLM re-derivation" — was the thing being broken.

    Resolve the dataset before running the statement. Organisation and global defaults
    remain available when the dataset has no override."""
    from pramanyx.db.connection import open_connection_for, open_connection_for_with_schema

    metric = metric_for_read(name, conn_id, schema)
    if not metric:
        raise HTTPException(status_code=404, detail=f"Metric '{name}' not found.")
    from pramanyx.semantic.execution_plan import MetricOntologyUnavailable, read_scalar, read_statement
    from pramanyx.semantic.metrics import MetricValue

    def _work():
        if metric.status == "approved":
            # Use the same governed compiler as grouped reads, including
            # policy-aware column selection for a structured measure.
            try:
                plan, rows = read_scalar(metric, conn_id, schema)
            except MetricOntologyUnavailable:
                # Pre-ontology metrics retain their original governed statement.
                # Never retry a refused, changed or failed execution.
                plan, rows = read_statement(metric, conn_id, schema)
            if len(rows) > 1 or (rows and len(rows[0]) != 1):
                raise ValueError("This metric requires a breakdown.")
            return MetricValue(value=rows[0][0] if rows else None, sql=plan.sql), plan
        db = (open_connection_for_with_schema(conn_id, schema) if schema and schema != ALL_DATASETS
              else open_connection_for(conn_id))
        try:
            return compute_value(metric, db), None
        finally:
            try:
                db.close()
            except Exception as exc:
                from pramanyx.kernel.errors import tolerate
                tolerate(exc, "metric-value connection close is best-effort",
                         counter="metrics.value.close")

    try:
        computed, plan = await asyncio.to_thread(_work)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Connection not found") from exc
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    out = {
        "name": metric.name,
        **({"semantic_plan": plan.explain()} if plan else {}),
        "label": metric.label,
        "value": computed.value,
        "unit": metric.unit,
        "sql": computed.sql,
        "filters": metric.filters,
        "caveats": metric.caveats,
    }
    if computed.error:
        # A bare-aggregate metric on an ambiguous (e.g. multi-schema) connection can't
        # be auto-computed — report that honestly rather than 500-ing.
        out["note"] = f"Could not compute against '{conn_id}': {computed.error}"
    elif computed.value is None:
        # no value is an answer, and it is said (2026-12-08): a bare null read as a fault, or as nothing at all
        out["note"] = (f"{metric.label or metric.name} has no figure: its definition matches no rows in this data. "
                       "Check the values its filters name against the data's own.")
    return await asyncio.to_thread(_record_coworker, request, out, plan.snapshot if plan else None)


@router.get("/connections/{conn_id}/health-scorecard")
async def get_health_scorecard(conn_id: str):
    """Execute each targeted metric's SQL and return health status — the metrics that apply to THIS connection
    (its own and the house-wide ones it does not shadow). It read every connection's until 2026-11-10, so a target set
    on LuxExperience's AOV would have been run on theLook's warehouse and said there as "not computed"."""
    _require_catalog(conn_id)
    from pramanyx.db.connection import open_connection_for
    from pramanyx.semantic.metrics import target_status

    targeted = [m for m in list_metrics(connection_id=conn_id) if m.target_value is not None]
    if not targeted:
        return []

    try:
        db = await asyncio.to_thread(open_connection_for, conn_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Connection not found")

    _targeted = targeted

    def _work():
        results = []
        for metric in _targeted:
            try:
                # The SAME governed query the value route runs — filters included. The
                # copy that stood here ran the bare aggregate with no FROM and no
                # filters, so on the day it started working it would have scored a
                # metric against a number its own definition excludes.
                current = compute_value(metric, db).value
                variance = (None if current is None or not metric.target_value
                            else (current - metric.target_value) / abs(metric.target_value))
                results.append({
                    "name": metric.name, "label": metric.label, "current": current,
                    "target": metric.target_value, "variance": variance, "status": target_status(current, metric),
                    "target_direction": metric.target_direction,
                    "unit": metric.unit, "target_period": metric.target_period,
                    "benchmark_source": metric.benchmark_source,
                })
            except Exception:
                results.append({
                    "name": metric.name, "label": metric.label, "current": None,
                    "target": metric.target_value, "variance": None, "status": "unknown",
                    "target_direction": metric.target_direction,
                    "unit": metric.unit, "target_period": metric.target_period,
                    "benchmark_source": metric.benchmark_source,
                })
        try:
            db.close()
        except Exception:
            pass
        return results

    try:
        results = await asyncio.to_thread(_work)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    # The one "Needs you" list reads the scorecard a person last asked for here — it never runs the warehouse on its own
    # (audit R9: a read never builds, and nobody asked for those queries).
    from pramanyx.org.context import current_org_id
    from pramanyx.util.time import now_iso_z
    from pramanyx.record.needs_you_pages import invalidate_page_rows
    SCORED[(current_org_id() or "", conn_id)] = (now_iso_z(), results)
    invalidate_page_rows()
    return results


#: The newest scorecard this API made per (organisation, connection), and when — what the "Needs you" list reads.
SCORED: dict[tuple[str, str], tuple[str, list[dict]]] = {}


# ── Playbook ──────────────────────────────────────────────────────────────────

class PlaybookEntryRequest(BaseModel):
    trigger_metric: str
    trigger_condition: str
    trigger_operator: str = "any"
    trigger_value: float = 0.0
    recommendation: str
    expected_impact: str = ""
    typical_timeline: str = ""
    owner_role: str = ""
    tags: list[str] = []
    status: str = "draft"
    source_kb_id: Optional[str] = None


@router.get("/playbook")
def get_playbook():
    from pramanyx.playbook.store import list_entries
    return [e.model_dump() for e in list_entries()]


@router.get("/playbook/{entry_id}")
def get_playbook_entry(entry_id: str):
    from pramanyx.playbook.store import get_entry
    e = get_entry(entry_id)
    if not e:
        raise HTTPException(status_code=404, detail="Entry not found")
    return e.model_dump()


@router.get("/playbook/{entry_id}/versions")
def get_playbook_versions(entry_id: str):
    """The immutable Governed-Dive history of a play — every frozen version (with its receipt),
    oldest → newest. A finding that cited an older version can be resolved against the exact
    content it relied on."""
    from pramanyx.playbook.store import get_entry, list_versions
    if not get_entry(entry_id):
        raise HTTPException(status_code=404, detail="Entry not found")
    return list_versions(entry_id)


@router.post("/playbook", status_code=201, dependencies=[gate(Capability.PLAYBOOK)])
def create_playbook_entry(req: PlaybookEntryRequest):
    from pramanyx.playbook.models import PlaybookEntry
    from pramanyx.playbook.store import save_entry
    import uuid
    entry = PlaybookEntry(id=f"user_{uuid.uuid4().hex[:12]}", **req.model_dump())
    save_entry(entry)
    return entry.model_dump()


@router.put("/playbook/{entry_id}", dependencies=[gate(Capability.PLAYBOOK)])
def update_playbook_entry(entry_id: str, req: PlaybookEntryRequest):
    from pramanyx.playbook.models import PlaybookEntry
    from pramanyx.playbook.store import get_entry, save_entry
    existing = get_entry(entry_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Entry not found")
    updated = PlaybookEntry(
        id=entry_id,
        evidence_sources=existing.evidence_sources,
        historical_success_rate=existing.historical_success_rate,
        # A data-quality play's cause and fix are not in the request: the playbook screen PUTs the
        # play back to change its status, and rebuilding from the request alone would erase them.
        cause=existing.cause,
        fix=existing.fix,
        **req.model_dump(),
    )
    save_entry(updated)
    return updated.model_dump()


@router.delete("/playbook/{entry_id}")
def delete_playbook_entry(entry_id: str):
    from pramanyx.playbook.store import delete_entry
    if not delete_entry(entry_id):
        raise HTTPException(status_code=404, detail="Entry not found")
    return {"ok": True, "id": entry_id}


@router.post("/playbook/seed")
def reseed_playbook():
    """Force re-seed of playbook from KB."""
    from pramanyx.playbook.builder import seed_from_kb
    n = seed_from_kb(force=True)
    return {"seeded": n}


@router.get("/metrics/enforcement-rate")
def metric_enforcement_rate(connection_id: str = "", limit: int = 500):
    """B-7 — the measured enforcement rate: of the answers that TARGETED a
    governed metric, what fraction USED the governed formula (vs improvised).
    Aggregated from the metric.enforcement journal events. The honest
    denominator is metric-bearing answers only — questions with no governed
    metric don't count for or against."""
    from pramanyx.kernel.ledger import Ledger
    evs = Ledger.default().events(
        kind="metric.enforcement",
        conn_id=connection_id or None, limit=int(limit),
    )
    total = len(evs)
    enforced = sum(1 for e in evs if (e.get("payload") or {}).get("enforced"))
    drift_metrics: dict[str, int] = {}
    for e in evs:
        for m in (e.get("payload") or {}).get("drift", []) or []:
            drift_metrics[m] = drift_metrics.get(m, 0) + 1
    return {
        "connection_id": connection_id or "all",
        "metric_bearing_answers": total,
        "enforced": enforced,
        "enforcement_rate": round(enforced / total, 3) if total else None,
        "drift_by_metric": drift_metrics,
    }

# Promoted for the one "Needs you" list's page readers (`pramanyx/waiting_pages/`, audit R9): the same rule the page uses, read
# by its public name rather than reached into.
declared_schema = _declared_schema
figure_check = _figure_check
