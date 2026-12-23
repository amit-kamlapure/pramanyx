"""What each dataset is for, whether it is on, and how mature it is — the exploration principles' doors (2026-10-08).

``GET /exploration/{conn}/datasets`` is the Catalog's read: per schema and per table, the LAYER a person
set (or the one its signs propose, with the evidence), whether a person turned it off, and its maturity
— Structure, Questions, Time, as shares and a number — plus the month's exploration budget. A read: the
schema and table names come the way the Catalog lists them, everything else from stores.

The writes are a person's: setting a layer (one dataset, or accepting every proposal at once) and
turning a schema or a table off or back on. Each is recorded under the person signed in. Setting a
layer that asks questions is the event that starts them (§2), within the budget; turning a dataset off
takes it out of every mode at once (§6).
"""
from __future__ import annotations

import asyncio
import copy
import threading
import time
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from pramanyx.kernel.kept_reading import KeptReading
from pramanyx.security.authz import caller, connection_owner_guard

router = APIRouter(tags=["exploration"], dependencies=[Depends(connection_owner_guard)])


class LayerRequest(BaseModel):
    schema_name: str
    table: str = ""
    layer: str


class AcceptRequest(BaseModel):
    #: The schemas whose proposed layer a person accepts; empty = every schema not set yet.
    schemas: list[str] = []
    #: Also accept the proposals of the tables inside them that read differently from their schema —
    #: a `stg_` copy inside a business schema — so its findings come from the business copy only.
    tables: bool = True


class OffRequest(BaseModel):
    schema_name: str
    table: str = ""
    off: bool
    reason: str = "out_of_domain"
    note: str = ""


def _columns_by_table(conn_id: str) -> dict[str, list[tuple[str, str]]]:
    """Each profiled table's ``(column, type)`` by bare name — the column signs' evidence."""
    from pramanyx.tools.profile_cache import merged_profile_entry
    out: dict[str, list[tuple[str, str]]] = {}
    for c in ((merged_profile_entry(conn_id) or {}).get("columns") or {}).values():
        if isinstance(c, dict) and c.get("table") and c.get("column"):
            out.setdefault(str(c["table"]).split(".")[-1].lower(), []).append((str(c["column"]), str(c.get("dtype") or "")))
    return out


#: The schemas and their tables as last listed, per connection (R8). Every page of the app reads this door (the shell's
#: Catalog and the datasets strip), and each read listed the warehouse's tables afresh — 1.6 s of BigQuery's
#: INFORMATION_SCHEMA per page. Kept as long as the list of schemas is (`_shared.SCHEMAS_KEPT_S`), under the same key,
#: so new credentials or a new scope list afresh at once; a failed listing is never kept.
_listed: dict[tuple, tuple[float, list[dict]]] = {}
_listed_lock = threading.Lock()


def kept_schemas(conn_id: str, conn_type: str = "") -> list[dict] | None:
    """A connection's schemas and their tables: the list kept for `_shared.SCHEMAS_KEPT_S`, or read now and kept.
    None when they could not be read; a failed or empty read is never kept. The ONE kept listing — the datasets strip
    and the Catalog's tree read it alike (2026-12-15: the tree asked every warehouse afresh on every visit, 2–8 s,
    while this list sat beside it), and `forget_schemas` drops it for both."""
    from pramanyx.db.registry import get_conn_type
    from pramanyx.routers._shared import SCHEMAS_KEPT_S, schemas_key
    from pramanyx.routers.catalog import quick_schemas
    try:
        key: Optional[tuple] = schemas_key(conn_id)
    except Exception:  # noqa: BLE001 — not keyable is listed afresh, as before
        key = None
    if key is not None:
        with _listed_lock:
            kept = _listed.get(key)
        if kept is not None and time.monotonic() - kept[0] < SCHEMAS_KEPT_S:
            return copy.deepcopy(kept[1])
    got = quick_schemas(conn_id, conn_type or get_conn_type(conn_id))
    if key is not None and got:
        with _listed_lock:
            _listed[key] = (time.monotonic(), copy.deepcopy(got))
    return got


def _schemas_of(conn_id: str) -> list[dict]:
    got = kept_schemas(conn_id)
    if got is None:
        raise HTTPException(status_code=503, detail="the connection's schemas could not be read just now")
    return got


def _dataset_key(conn_id: str, schema: str, n_schemas: int) -> str:
    from pramanyx.explorer.program import key_for
    return key_for(conn_id, schema if n_schemas >= 2 else None)


def datasets(conn_id: str) -> dict:
    from pramanyx.briefing.ranges import governed_metrics
    from pramanyx.explorer import budget as B
    from pramanyx.explorer import maturity as M
    from pramanyx.explorer import program as P
    from pramanyx.explorer import store as expl_store
    from pramanyx.ontology import dataset_layers as L
    from pramanyx.ontology.declarations import EXCLUSION_REASONS
    from pramanyx.ontology.visibility import SCHEMA_WIDE, excluded
    from pramanyx.routers._shared import connection_has_business

    schemas = _schemas_of(conn_id)
    cols = _columns_by_table(conn_id)
    copies = L.copies_of({s["name"]: [t["name"] for t in s.get("tables") or []] for s in schemas})
    lineage = L.configured_lineage()
    has_business = connection_has_business(conn_id)
    explored = frozenset(x for x in L.LAYERS if "questions" in L.auto_jobs(x, connection_has_business=has_business))
    profiled = set(cols)
    business_schemas = set()
    for sch in schemas:
        d = L.load_declared(conn_id, sch["name"])
        set_layer = (d["schema"] or {}).get("layer")
        if set_layer == "business" or (not set_layer and L.propose_schema(sch["name"], {}).layer == "business"):
            business_schemas.add(sch["name"])
    out = []
    for sch in schemas:
        name = sch["name"]
        tables = [t["name"] for t in sch.get("tables") or []]
        key = _dataset_key(conn_id, name, len(schemas))
        state = expl_store.load(key)
        prog = P.load(key)
        declared = L.load_declared(conn_id, name)
        metrics = governed_metrics(conn_id, name if len(schemas) >= 2 else None)
        own_set = declared["schema"]
        table_cols = {t: cols.get(t.lower(), []) for t in tables}
        own_lineage = {t: sg for (sc, t), sg in lineage.items() if sc == name.lower()}
        proposed = L.propose_schema(name, table_cols, approved_metrics=len(metrics), lineage=own_lineage)
        layer = (own_set or {}).get("layer", "")
        off = excluded(conn_id, name)
        rows = []
        for t in tables:
            t_set = declared["tables"].get(t.lower())
            t_prop = L.propose_table(t, table_cols.get(t, []), lineage=own_lineage.get(t.lower()))
            t_copies = copies.get((name, t), [])
            if t_copies and t_prop.layer and t_prop.layer != "business":
                business = [c for c in t_copies if L.propose_table(c.split(".")[-1]).layer == "business"
                            or c.split(".")[0] in business_schemas]
                if business:
                    t_prop.evidence.append(f"the same entity as {', '.join(business[:2])} — findings come from that copy")
            t_layer = (t_set or {}).get("layer") or layer
            t_off = None if off is not None else excluded(conn_id, name, t)
            rows.append({
                "name": t,
                "layer": {"set": t_set, "proposed": t_prop.to_dict() if t_prop.layer and t_prop.layer != (layer or proposed.layer) else None,
                          "effective": t_layer},
                "off": t_off.to_dict() if t_off is not None else None,
                "copies": t_copies,
                "maturity": M.maturity(state, prog, metrics, layer=t_layer, explored_layers=explored,
                                       table=t, profiled=t.lower() in profiled),
            })
        last = P.last_run(prog)
        out.append({
            "name": name,
            "key": key,
            "layer": {"set": own_set, "proposed": proposed.to_dict(), "effective": layer,
                      "policy": L.POLICY.get(layer, "") if layer else
                      "initial discovery — ongoing questions wait for a person to set a layer",
                      "jobs": sorted(L.auto_jobs(layer, connection_has_business=has_business))},
            "off": off.to_dict() if off is not None and off.table == SCHEMA_WIDE else None,
            "maturity": M.maturity(state, prog, metrics, layer=layer, explored_layers=explored),
            "program": {"held": prog.get("held"), "reopened": prog.get("reopened"), "last_run": last,
                        "watch": prog.get("watch") or {}, "failures": prog.get("failures", 0),
                        "unanswered": len(prog.get("unanswered") or []),
                        "health": {"read_at": (prog.get("health") or {}).get("read_at"),
                                   "notes": (prog.get("health") or {}).get("notes") or []},
                        "news": ((prog.get("values") or {}).get("_read") or {}).get("news") or []},
            "tables": rows,
        })
    return {"connection_id": conn_id, "schemas": out, "budget": B.standing(conn_id),
            "layers": [{"id": x, "label": L.LABEL[x], "policy": L.POLICY[x]} for x in L.LAYERS],
            "exclusion_reasons": list(EXCLUSION_REASONS)}


#: The shell reads this on every page (R8): kept between pages for `DATASETS_KEPT_S`, never across a write this API
#: served (setting a layer, turning a dataset off), and a kept answer says when it was read (``kept_said``).
DATASETS_KEPT_S = 30.0
# Sidebar visits are telemetry. They do not change layers, exclusions or budgets.
_DATASETS_KEPT = KeptReading("datasets", DATASETS_KEPT_S, include_visits=False)


@router.get("/exploration/{conn_id}/datasets")
async def get_datasets(conn_id: str):
    """Every schema and table of the connection: its layer (set, or proposed with evidence), whether it is
    off, its maturity, and the month's exploration budget."""
    from pramanyx.govern.retrieval_trim import caller_clearances
    from pramanyx.org.context import current_actor, current_org_id, current_user_id
    from pramanyx.workspace.context import current_workspace_id

    # Keep the worker's context and the identity on the cached result in sync.
    key = (current_org_id(), current_workspace_id(), current_actor(), current_user_id(),
           frozenset(caller_clearances()), conn_id)
    out, said = await asyncio.to_thread(_DATASETS_KEPT.read, key, lambda: datasets(conn_id))
    return {**out, "kept_said": said}


def _questions_on_layer(conn_id: str, schema: str, n_schemas: int) -> Optional[str]:
    """A layer that asks questions was just set: start them now, within the budget (§2's event).
    Returns what happened, said; None when nothing was due."""
    from pramanyx.explorer import budget as B
    from pramanyx.explorer import store as expl_store
    from pramanyx.routers._shared import automatic_jobs, explorer_refusal
    sch = schema if n_schemas >= 2 else None
    if explorer_refusal(conn_id) or "questions" not in automatic_jobs(conn_id, sch):
        return None
    key = _dataset_key(conn_id, schema, n_schemas)
    state = expl_store.load(key)
    if expl_store.is_unfinished(state):
        return "its run is under way; its questions follow on the next check"
    standing = B.standing(conn_id)
    if standing["spent_out"]:
        from pramanyx.explorer import program as P
        P.hold(key, standing["sentence"])
        return standing["sentence"]
    from pramanyx.kernel.concurrency import spawn
    from pramanyx.routers._shared import spawn_explorer
    learned = bool(state.get("structure_learned")) or state.get("phase") == "complete"
    spawn(spawn_explorer(conn_id, schema_name=sch, domain_intel_only=learned,
                         reason="its layer was set — its first questions",
                         token_cap=standing["remaining"]), name=f"layer-{key}")
    return "its questions have started"


@router.put("/exploration/{conn_id}/datasets/layer")
async def put_layer(conn_id: str, req: LayerRequest):
    """A person sets a schema's layer, or one table's. The system layer is never read, so setting it turns
    the dataset off too."""
    from pramanyx.ontology import dataset_layers as L
    from pramanyx.ontology.visibility import SCHEMA_WIDE, declare_exclusion
    by = caller()
    try:
        rec = L.set_layer(conn_id, req.schema_name, req.layer, table=req.table, set_by=by)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if req.layer == "system":
        declare_exclusion(conn_id, req.schema_name, req.table or SCHEMA_WIDE, "system_table",
                          note="set to the system layer", declared_by=by)
    started = None
    if not req.table:
        n = len(await asyncio.get_running_loop().run_in_executor(None, _schemas_of, conn_id))
        started = _questions_on_layer(conn_id, req.schema_name, n)
    return {**rec, "started": started}


@router.delete("/exploration/{conn_id}/datasets/layer")
def delete_layer(conn_id: str, schema_name: str, table: str = ""):
    from pramanyx.ontology import dataset_layers as L
    if not L.clear_layer(conn_id, schema_name, table=table):
        raise HTTPException(status_code=404, detail="no layer is set there")
    return {"ok": True}


@router.post("/exploration/{conn_id}/datasets/layers/accept")
async def accept_layers(conn_id: str, req: AcceptRequest):
    """A person accepts the proposed layer of each named schema (or of every schema not set yet)."""
    from pramanyx.ontology import dataset_layers as L
    from pramanyx.ontology.visibility import SCHEMA_WIDE, declare_exclusion
    loop = asyncio.get_running_loop()
    current = await loop.run_in_executor(None, datasets, conn_id)
    by = caller()
    accepted, started = [], {}
    n = len(current["schemas"])
    for sch in current["schemas"]:
        if req.schemas and sch["name"] not in req.schemas:
            continue
        if not req.schemas and sch["layer"]["set"]:
            continue
        layer = sch["layer"]["proposed"]["layer"]
        if not layer:
            continue
        L.set_layer(conn_id, sch["name"], layer, set_by=by)
        if layer == "system":
            declare_exclusion(conn_id, sch["name"], SCHEMA_WIDE, "system_table",
                              note="set to the system layer", declared_by=by)
        accepted.append({"schema": sch["name"], "layer": layer})
        if req.tables:
            for t in sch["tables"]:
                prop = (t["layer"] or {}).get("proposed")
                if prop and prop.get("layer") and not (t["layer"] or {}).get("set"):
                    L.set_layer(conn_id, sch["name"], prop["layer"], table=t["name"], set_by=by)
                    accepted.append({"schema": sch["name"], "table": t["name"], "layer": prop["layer"]})
        said = _questions_on_layer(conn_id, sch["name"], n)
        if said:
            started[sch["name"]] = said
    return {"accepted": accepted, "started": started}


@router.put("/exploration/{conn_id}/datasets/off")
def put_off(conn_id: str, req: OffRequest):
    """A person turns a schema or a table off for analysis — never explored, never queried by Investigation
    or Quick analysis — or back on. A person may still read it in the SQL editor."""
    from pramanyx.ontology.visibility import SCHEMA_WIDE, declare_exclusion, withdraw_exclusion
    target = req.table or SCHEMA_WIDE
    if not req.off:
        if not withdraw_exclusion(conn_id, req.schema_name, target):
            raise HTTPException(status_code=404, detail="it is not turned off")
        return {"ok": True, "off": None}
    try:
        e = declare_exclusion(conn_id, req.schema_name, target, req.reason, note=req.note, declared_by=caller())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"ok": True, "off": e.to_dict()}

# Promoted for the one "Needs you" list's page readers (`pramanyx/waiting_pages/`, audit R9): the same rule the page uses, read
# by its public name rather than reached into.
DATASETS_KEPT = _DATASETS_KEPT
schemas_of = _schemas_of
