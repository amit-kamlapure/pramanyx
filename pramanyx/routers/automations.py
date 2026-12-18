"""Automations API (Wave A) — CRUD, run-now, and the tick history.

Every route self-gates on the ``automations.engine`` flag, so with it off the whole surface 404s
and nothing here is reachable — the same shape ``routers/kinetic.py`` uses.

``GET /automations/{id}/runs`` is the endpoint the subsystem exists for: it answers "did it run,
and why did nothing happen?", which the monitor API cannot answer because ``monitor_alerts`` stores
only the ticks that fired.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError

from pramanyx.automations.graph import build_graph
from pramanyx.automations.models import Automation, Condition, Effect
from pramanyx.automations.store import (
    delete_automation,
    get_automation,
    get_layout,
    get_run,
    get_runs,
    list_automations,
    pause_automation,
    set_automation_enabled,
    set_layout,
    upsert_automation,
)
from pramanyx.security.authz import connection_owner_guard

#: DATA-06 — every connection a door of this router names belongs to the caller's org (identity on).
def _schedule_access(request: Request):
    """A stored schedule names its connection indirectly, via its ID."""
    from pramanyx.metastore import scoped_to_workspace
    from pramanyx.security.authz import check_owner, get_principal
    identifier = request.path_params.get("automation_id")
    if not identifier:
        return
    schedule = get_automation(identifier)
    if schedule is None:
        return  # Preserve each route's own handling of missing and historical records.
    if not scoped_to_workspace([schedule], key="conn_id"):
        raise HTTPException(404, "No such automation in this workspace.")
    if schedule.conn_id:
        check_owner("connection", schedule.conn_id, get_principal(request))


router = APIRouter(tags=["automations"], dependencies=[Depends(connection_owner_guard), Depends(_schedule_access)])


# ── Request bodies ─────────────────────────────────────────────────────────────

class CreateAutomationRequest(BaseModel):
    conn_id: str
    name: str
    description: str = ""
    conditions: list[Condition] = Field(min_length=1)
    condition_logic: str = "all"
    effects: list[Effect] = Field(min_length=1)
    fallback_effect: Optional[Effect] = None
    enabled: bool = True
    paused_until: Optional[str] = None
    expires_at: Optional[str] = None
    max_retries: int = 1
    retry_backoff_seconds: float = 30.0
    #: DS-7 — `ordered` (the default, every pre-DS-7 automation) or `parallel` (steps
    #: run as their arrows allow). An authored field like `condition_logic` above, so
    #: the PUT carries it and a rename cannot silently re-serialise a parallel chain.
    scheduling: str = "ordered"
    #: DS-14 — may an external MCP client invoke this chain? Authored, so it rides the PUT
    #: like `scheduling` above. Missing from this model the field was accepted, echoed back
    #: as True by the response model, and dropped on the way to the store: the PUT answered
    #: 200 and the flag never persisted. Found by driving it live, and it is the SAME shape
    #: as the half-added-column trap the store warns about one layer down — a request model
    #: that silently ignores a key is the HTTP spelling of a named binding that does.
    #: A save that does not SEND it keeps the stored value (`update`): the flag is flipped
    #: by its own door (`POST /automations/{id}/exposed`), and the canvas's full-record
    #: save, which never carried it, was un-exposing every chain it touched.
    exposed_as_tool: bool = False
    #: SP-13 — the IANA clock a schedule trigger's cron is read in ("" = UTC). Missing from
    #: this model, a draft's timezone was lost when the editor saved it, and every canvas save
    #: reset a stored one to UTC. Like `exposed_as_tool`, an update that does not send it
    #: keeps the stored value.
    timezone: str = ""
    #: SP-8 — the custom agent this chain runs AS (its runs and spend attributed there).
    #: Honoured on CREATE, for a drafted chain finished in the editor; an update keeps the
    #: stored one, as it always has. An id that names no agent is refused.
    agent_id: str = ""
    #: 2026-11-15 — a schedule made by SENTENCE starts at its first scheduled time, not at the moment it is made
    #: (SP-7's rule, which the inbox's accepted draft already follows). A new cron has no previous run to be due
    #: since, so the heartbeat fires it on its next tick: "every Monday at nine", asked for on a Wednesday, ran that
    #: Wednesday. The door that makes a schedule from a person's words (the coworker's `schedule`) sends this; the canvas,
    #: like other scheduling surfaces, can opt in. Read on create only.
    start_at_first_run: bool = False


class ProposeRequest(BaseModel):
    """DS-15 — what a person says, and which connection to ground it in."""

    outcome: str = Field(description="What the chain should achieve, in the user's words.")
    conn_id: str = Field(description="The connection the chain runs against.")
    #: 2026-11-16 — the clock the person speaks in ("in five minutes", "at nine"): one they named, else their own
    #: setting, else where they are, else the organisation's (`propose.the_clock`).
    timezone: str = Field(default="", max_length=64, description="An IANA clock the person named, e.g. Asia/Kolkata.")
    clock_here: str = Field(default="", max_length=64,
                            description="The IANA clock where the person is (the browser's): read when they named none "
                                        "and set none of their own.")
    #: The request came from a conversation (the coworker), which shows each run itself: "here" needs no sending step.
    from_conversation: bool = False
    #: 2026-11-17 — the person confirmed a rhythm more often than hourly, which a conversation's draft otherwise leaves open
    #: (`propose.rhythm_to_confirm`).
    confirmed_rhythm: bool = False


class PauseRequest(BaseModel):
    until: Optional[str] = Field(
        default=None,
        description="ISO-8601 UTC to mute until, or null to clear the mute.",
    )


# ── Routes ─────────────────────────────────────────────────────────────────────

class SchedulePreviewRequest(BaseModel):
    expression: str = Field(min_length=1, max_length=1024)
    timezone: str = Field(default="UTC", max_length=80)


class SchedulePreview(BaseModel):
    instants: list[str]


@router.post("/automations/schedule-preview")
def preview_schedule(body: SchedulePreviewRequest) -> SchedulePreview:
    """Next five trigger instants. Does not create a job, run a step or contact a destination."""
    from datetime import datetime, timedelta, timezone
    from zoneinfo import ZoneInfo

    from pramanyx.automations.engine import cron_trigger

    cursor = datetime.now(timezone.utc)
    instants = []
    try:
        clock = body.timezone or "UTC"
        ZoneInfo(clock)
        trigger = cron_trigger(body.expression.strip(), clock)
        for _ in range(5):
            next_run = trigger.get_next_fire_time(None, cursor)
            if next_run is None:
                break
            utc = next_run.astimezone(timezone.utc)
            if utc < cursor:
                raise ValueError("Non-advancing trigger")
            instants.append(utc.isoformat())
            cursor = utc + timedelta(microseconds=1)
    except (ValueError, KeyError, OverflowError, TypeError):
        raise HTTPException(422, "Check the schedule expression and time zone.") from None
    return SchedulePreview(instants=instants)


@router.get("/automations/vocabulary")
def vocabulary():
    """B1 — what each effect kind publishes and may bind, for the canvas's ports.

    FETCHED by the client rather than mirrored into it: a hand-copied vocabulary rots
    in the worst direction (a key added here while the UI keeps refusing it), and the
    required-keys mirror already costs a guard test to keep honest. `publishes: null`
    is the OPEN set — a declared-action step's keys are that action's own outcome
    shape, and the canvas draws it as a wildcard port rather than no port."""
    from pramanyx.automations.dataflow import (
        BINDABLE_FIELDS, FAN_PUBLISHED, GUARD_OPS, ITEM_ALIAS, ITEM_VALUE, MAX_FAN_OUT,
        PUBLISHED_KEYS, UNARY_OPS,
    )
    return {
        "kinds": {
            kind: {
                "publishes": list(keys) if keys is not None else None,
                "bindable": list(BINDABLE_FIELDS.get(kind, ())),
            }
            for kind, keys in PUBLISHED_KEYS.items()
        },
        # W1 — the guard operators, for the same reason as the ports above: a picker
        # that offered an operator the engine cannot evaluate would fail at 09:00, and
        # `unary` is what tells the form to hide the second field rather than ask for a
        # value that is then ignored.
        "guard_ops": [{"op": op, "label": label, "unary": op in UNARY_OPS}
                      for op, label in GUARD_OPS.items()],
        # W2 — the fan-out's own vocabulary, fetched for the third time for the same
        # reason: the cap is enforced by the engine and by the model, and an authoring
        # form carrying its own copy would drift into offering a 200-item list the save
        # then refuses.
        #
        # ⚠️ DS-11 amended the rule this used to state. It read: "a step may SOURCE a
        # fan-out only if its `publishes` is null — the open set — because every closed
        # set in this plane is strings." The second half stopped being true the moment a
        # remote read landed: `integration_call` publishes `items`, a real list, and its
        # keys are its OPERATION's rather than its kind's — so it is `null` here (the
        # kind cannot answer) and closed-with-a-list at `/integrations/operations`, which
        # is where a fan-source picker for that kind must look.
        "for_each": {
            "max_items": MAX_FAN_OUT,
            "item_alias": ITEM_ALIAS,
            "item_value_key": ITEM_VALUE,
            "publishes": list(FAN_PUBLISHED),
        },
    }


@router.get("/automations/palette")
def palette(conn_id: Optional[str] = None):
    """DS-1 — what may be placed on the Design canvas, and whether it works HERE.

    A sibling of `/automations/vocabulary` rather than an extension of it: that document
    is a pure closed set (the same constants `validate_chain` refuses against) cached
    module-side and shared by every row on screen, while this one is deployment-shaped —
    it counts Slack bots, triggers, subscriptions and monitors, and its answer changes the
    moment a reader creates one. Folding a per-deployment reading into a cached constant
    table is how a palette comes to insist you have no bots an hour after you made one.

    `conn_id` scopes the objects that are themselves connection-scoped (subscriptions,
    monitors); omit it and those probes count across the workspace.
    """
    # DS-10 — served FROM the one registry, not from a second reading of the same tables.
    # The shape is unchanged (this is the canvas's wire contract), but the rows now come
    # through `components()`, so "does this kind exist" and "does it work here" have
    # exactly one answer on this deployment instead of two that happen to agree.
    from pramanyx.components import components

    out = []
    for c in components(conn_id=conn_id):
        if c.family not in ("trigger", "effect"):
            continue
        out.append({
            "kind": c.kind,
            "group": "trigger" if c.family == "trigger" else "action",
            "label": c.label, "description": c.description,
            "icon": c.icon, "priority": c.priority,
            "publishes": c.outputs,
            "bindable": [p.name for p in c.inputs if p.bindable],
            "availability": c.availability, "reason": c.reason,
        })
    return {"entries": out}


class LayoutRequest(BaseModel):
    """`{alias: {x, y}}` — where each step sits on the Design canvas."""

    layout: dict = Field(default_factory=dict)


def _layout_user_id(request: Request) -> str:
    """The account key for a canvas arrangement — the identified user, or a shared
    'default' on localhost / identity-off so one operator sees the same canvas on any
    device. Upgrades to true per-user the moment RBAC identity is bound, with no
    migration. Same resolution the dashboard's layout uses; two account keys that could
    disagree would put a user's arrangement somewhere they cannot find it."""
    try:
        from pramanyx.security.authz import get_principal
        p = get_principal(request)
        return p.user_id if p and p.user_id else "default"
    except Exception:
        return "default"


@router.get("/automations/{automation_id}/layout")
def read_layout(automation_id: str, request: Request):
    """Where the caller arranged this automation's steps (`{}` if never touched).

    Server-side and account-keyed rather than `localStorage`, for the reason the dashboard
    settled once: an arrangement a person made on their laptop and cannot find on their
    desktop reads as the product having forgotten it. No 404 for an unknown automation —
    an empty layout IS the answer for one nobody has arranged.
    """
    return {"layout": get_layout(automation_id, _layout_user_id(request))}


@router.put("/automations/{automation_id}/layout")
def write_layout(automation_id: str, body: LayoutRequest, request: Request):
    """Persist the whole arrangement. Separate from `PUT /automations/{id}` on purpose:
    that route carries the governed record a person authored, this one carries where they
    happened to drag it, and folding a view preference into the record the engine reads
    is how a rename comes to move somebody's nodes."""
    set_layout(automation_id, _layout_user_id(request), body.layout or {})
    return {"ok": True}


@router.get("/automations")
def list_all(conn_id: Optional[str] = None, enabled_only: bool = False):
    from pramanyx.metastore import scoped_to_workspace
    every = list_automations(conn_id, enabled_only)
    rows = scoped_to_workspace(every, key="conn_id")
    # `problems`: what is wrong with a chain that its last run alone would not say — today, a Post to Slack step
    # naming a bot that does not exist. Computed on the read, never stored: re-pointing the step clears it.
    from pramanyx.automations.doors import broken_slack_steps
    from pramanyx.automations.engine import NOTHING_SENT, monitor_off_reason
    from pramanyx.automations.store import last_checks
    checks = last_checks([a.id for a in rows])

    def last_said(a) -> str:
        # Audit R6 — a run that fired and posted nothing says so on the card, not "● fired".
        if a.last_status != "fired":
            return ""
        last = get_runs(automation_id=a.id, limit=1)
        return NOTHING_SENT if last and (last[0].reason or "").startswith(NOTHING_SENT) else ""

    # Audit R6 — `paused_by`: a monitor this chain waits on is off, so it cannot fire (said, never implied);
    # `last_check`: when the heartbeat last asked it and what it answered — a tick that did nothing is no run.
    return {"automations": [{**a.model_dump(), "problems": broken_slack_steps(a),
                             "paused_by": (monitor_off_reason(a) if a.enabled else None) or "",
                             "last_check": checks.get(a.id), "last_said": last_said(a)} for a in rows],
            # Withheld is said (audit R11, 2026-12-10): how many the workspace leaves out — on connections of other
            # workspaces — so a list of 2 never reads as all there are.
            "elsewhere": len(every) - len(rows)}


@router.get("/automations/runs")
def all_runs(conn_id: Optional[str] = None, limit: int = 100):
    """Runs across EVERY automation, newest first (Wave CR5) — the store read
    (`get_runs`) always supported this; only the per-automation route existed.
    Declared before `/automations/{automation_id}` so "runs" is never read as
    an id."""
    from pramanyx.metastore import scoped_to_workspace
    runs = get_runs(conn_id=conn_id, limit=min(int(limit), 500))
    return {"runs": [r.model_dump() for r in scoped_to_workspace(runs, key="conn_id")]}


# ── TC-3 · versions, and a run's version and trigger ───────────────────────────
#
# Declared before `/automations/{automation_id}` with the other static `runs` route (FastAPI
# matches in order).

def _owned_run(run_id: str, request: Request):
    """The run, or 404; and 403 when its connection is another organisation's."""
    from pramanyx.security.authz import check_owner, get_principal
    run = get_run(run_id)
    from pramanyx.metastore import scoped_to_workspace
    if run is None or not scoped_to_workspace([run], key="conn_id"):
        raise HTTPException(status_code=404, detail="no such run")
    if run.conn_id:
        check_owner("connection", run.conn_id, get_principal(request))
    return run


@router.get("/automations/runs/{run_id}/version")
def run_version(run_id: str, request: Request):
    """The version this run ran under and the trigger that started it, as kept — the tick, who
    asked, each condition's verdict and the payload a trigger handed the chain (capped, and the
    cap said). A run that kept neither says so, and says whether it can be replayed and why not."""
    from pramanyx.automations.versions import stamp_view
    return stamp_view(_owned_run(run_id, request))


@router.post("/automations/runs/{run_id}/replay")
def replay_run(run_id: str, request: Request):
    """Walk a past run again as a dry run: its own version against its kept trigger.

    Nothing is sent, no action runs, no model is called and nothing is written — the B2 dry-run
    seam, handed the run's version and trigger. Refused with 409, by name, when the run's version
    or its trigger payload was not kept. Returns the same ``{run, graph}`` a dry run returns."""
    from pramanyx.automations.versions import NotReplayable, replay
    run = _owned_run(run_id, request)
    try:
        automation, dry, version = replay(run)
    except NotReplayable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"replay_of": run_id, "version": version, "run": dry.model_dump(),
            "graph": {**build_graph(automation, dry), "dry_run": True}}


@router.post("/automations/propose")
def propose(body: ProposeRequest):
    """DS-15 — describe an outcome, get a drawn chain with a dry-run receipt.

    Creation by PROPOSAL, the shape every governed write here already has: nothing is
    saved, the draft is refused by the same validators a save runs, and a human arms it.
    The response is the authoring payload the canvas already knows how to render, so the
    proposal arrives as an editable chain rather than as a message about one.

    Declared BEFORE `/automations/{automation_id}` for the reason DS-14 learned the hard
    way one route up: FastAPI matches in declaration order, and a static segment after the
    path-parameter route is never reached.
    """
    from pramanyx.automations.propose import propose_chain

    proposal = propose_chain(body.outcome, conn_id=body.conn_id, timezone_name=body.timezone,
                             clock_here=body.clock_here, from_conversation=body.from_conversation)
    if proposal.verdict != "proposed":
        # 200, not 4xx: "nothing here can do that" is an ANSWER to the question that was
        # asked, and the reason is the useful half of it. A 422 would make the client
        # render a failure where the server produced a considered refusal.
        return {"verdict": proposal.verdict, "reason": proposal.reason,
                "notes": proposal.notes, "draft": proposal.draft}
    # SP-7 — the choices the request did not make stay OPEN in the draft (the canvas's
    # incomplete gate collects them), and the first run is stated by the scheduler's clock.
    to_fill = list(proposal.to_fill or [])
    # 2026-11-17 — from a conversation nobody looks at a canvas before the schedule is made, so a rhythm more often than
    # hourly is one more open choice: said back in words, and made only once the person confirms it.
    if body.from_conversation and not body.confirmed_rhythm:
        from pramanyx.automations.propose import rhythm_to_confirm
        if (ask := rhythm_to_confirm(proposal.draft or {})):
            to_fill.append(ask)
    return {"verdict": "proposed", "draft": proposal.draft,
            "dry_run": proposal.dry_run, "notes": proposal.notes,
            "to_fill": to_fill, "first_run": proposal.first_run,
            "reason": ""}


class ImportFlowRequest(BaseModel):
    #: The flow document, verbatim — whatever the Langflow/Flowise editor exported.
    flow: dict


@router.post("/automations/import")
def import_foreign_flow(body: ImportFlowRequest):
    """DS-16 — the migration funnel: a Langflow (or archived-Flowise) flow, translated.

    Model/prompt/agent/tool nodes map onto a draft chain (plus a suggested agent record);
    code-carrying nodes are REFUSED with the no-code-injection law and the declarative
    alternative named. Nothing is saved and nothing runs — the draft seeds the same
    canvas-first create view a DS-15 proposal does, and the per-node report IS half the
    receipt. Declared before `/automations/{automation_id}` (FastAPI declaration order).
    """
    from pramanyx.automations.import_flow import import_flow
    from pramanyx.automations.models import Automation

    result = import_flow(body.flow)
    if result.verdict != "imported":
        # 200, not 4xx — same reasoning as /propose: "nothing mapped" with each refusal
        # named is an answer, not a failure.
        return result.model_dump()
    # DS-15's law, with the importer's one honest exception: validate by CONSTRUCTING
    # the real Automation (every model validator plus the chain validator), failing
    # CLOSED on anything STRUCTURAL — an unknown binding, a cycle, a kind that does not
    # exist. A MISSING REQUIRED KEY is different: a translation cannot know this
    # deployment's bot_id, and the create canvas's incomplete gate exists precisely to
    # collect it — so those become "to fill" notes and the draft still seeds.
    #
    # Two passes, deliberately: pydantic SKIPS the Automation-level chain validator when
    # a field validator fails, so a missing key would MASK a broken binding — the first
    # construction names the holes, the second runs with the holes placeholder-filled so
    # the chain law actually gets its turn.
    from pramanyx.automations.models import fill_required_holes

    filled, to_fill = fill_required_holes(result.draft["effects"])
    try:
        Automation(conn_id="import-preview", name=result.name or "Imported flow",
                   conditions=result.draft["conditions"], effects=filled)
    except Exception as exc:
        return {**result.model_dump(), "verdict": "nothing_mapped", "draft": None,
                "reason": f"the translated chain failed the save-time validators: {exc}"}
    # The draft that seeds carries the HOLES, not the placeholders — a "…" that reached
    # a saved chain would be a message posted to a real channel.
    return {**result.model_dump(), "to_fill": to_fill}


# NOTE: declared BEFORE `/automations/{automation_id}` on purpose — FastAPI
# matches routes in declaration order, so a static segment that comes after the
# path-parameter route is never reached: `/automations/tools` was answering
# "Automation not found" because `tools` was being read as an id.
@router.get("/automations/tools")
def exposed_tools(conn_id: str = ""):
    """DS-14 — the automations this deployment offers as MCP tools.

    Read by the MCP server at start, so what an outside agent can invoke is whatever the
    owners OPTED IN — never every automation the API happens to hold.

    Both flags must hold. `exposed_as_tool` is the intent and `enabled` is the switch, and
    a chain someone deliberately switched off must not stay callable from outside: that
    would make the off switch a lie for exactly the caller nobody is watching.

    A name collision is refused HERE rather than left for the server to resolve, because
    the two tools would be indistinguishable to the client that has to choose between
    them. The first by creation order keeps the name and the rest are reported with the
    reason, so the answer is one an operator can act on instead of a silently shorter list.
    """
    from pramanyx.automations.store import list_automations
    from pramanyx.mcp.server import automation_tool_name

    rows = [a for a in list_automations(conn_id=conn_id or None)
            if getattr(a, "exposed_as_tool", False) and a.enabled]
    tools: list[dict] = []
    refused: list[dict] = []
    taken: set[str] = set()
    for a in sorted(rows, key=lambda x: (x.created_at or "", x.id)):
        name = automation_tool_name(a.name)
        if name in taken:
            refused.append({"id": a.id, "name": a.name, "tool_name": name,
                            "reason": f"another exposed automation already answers to "
                                      f"'{name}' — rename one of them"})
            continue
        taken.add(name)
        tools.append({
            "id": a.id, "name": a.name, "tool_name": name,
            "description": a.description or "",
            "conn_id": a.conn_id,
            # The steps, so the tool's description can say what the chain DOES. A model
            # choosing between tools cannot choose on "runs an automation".
            "steps": [e.kind for e in (a.effects or [])],
        })
    return {"tools": tools, "refused": refused}


@router.get("/automations/{automation_id}")
def get_one(automation_id: str, request: Request):
    a = get_automation(automation_id)
    if a is None:
        raise HTTPException(status_code=404, detail="Automation not found")
    from pramanyx.discover.usage import note_opened
    note_opened(request, "schedule", automation_id, str(a.conn_id or ""))
    return a.model_dump()


def _validation_detail(exc: ValidationError) -> list[dict]:
    """Pydantic errors, safe to serialise.

    `exc.errors()` embeds the ORIGINAL exception object under `ctx` for a `value_error`
    — which is what a `model_validator` raising `ValueError` produces. Starlette then
    fails to JSON-encode the 422 body and the response becomes a 500, so a mistake the
    user could fix arrives as "the server broke". Found live: an automation with a
    forward step reference returned 500 while the validator was working perfectly.

    `include_context=False` drops the object; the message Pydantic already rendered into
    `msg` is the part a caller needs.
    """
    return exc.errors(include_url=False, include_context=False)


def _save(automation: Automation) -> dict:
    """Persist, turning the store's integrity refusals into a 422 a form can render.

    DS-9's subchain cycle check lives on the store (it is the one write path, and it needs
    the rest of the library to answer). It raises `ValueError`, which would otherwise leave
    the route as a 500 — "the server broke" for a mistake the author can see and fix in the
    editor they are already looking at. Same shape, and the same lesson, as
    `_validation_detail`: a refusal the user can act on must not arrive as a crash.
    """
    # DS-19 — node-authored SQL becomes a governed query BEFORE anything is persisted.
    # Here rather than in the dispatcher, because verification that runs at 09:00 is not
    # verification: it is a failure with an audience. A refusal is a 422 the editor
    # renders, like every other refusal on this path.
    from pramanyx.automations.authored_sql import (AuthoredSqlRefused,
                                                 materialise_authored_sql)
    from pramanyx.automations.versions import VersionNotKept
    try:
        automation = materialise_authored_sql(automation)
    except AuthoredSqlRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        return upsert_automation(automation).model_dump()
    except VersionNotKept as exc:
        # TC-3 — not the author's mistake, so not a 422: the definition is fine and nothing was
        # saved, because its version could not be kept. Said, so a retry is the obvious move.
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


_SOURCE_KINDS = ("source_change", "entity_appears")


def _keyed_triggers(payload: dict) -> dict:
    """Arc OC-3 — a `source_change` / `entity_appears` trigger may name the ENTITY it watches (`config.entity`): its
    table is read from the entity's backing on the automation's connection and kept beside it, so the trigger is
    about the entity — the dependents index and a release read it — and still probes a table. 422 when the entity is
    unknown or backed by a query, which has no table to watch."""
    for c in payload.get("conditions") or []:
        cfg = c.get("config") or {} if isinstance(c, dict) else {}
        if not (isinstance(c, dict) and c.get("kind") in _SOURCE_KINDS and cfg.get("entity")):
            continue
        from pramanyx.ontology.keys import entity_table
        table = entity_table(str(payload.get("conn_id") or ""), str(cfg["entity"]))
        if not table:
            raise HTTPException(status_code=422, detail=(
                f"no entity '{cfg['entity']}' with a table on connection '{payload.get('conn_id')}' — a trigger "
                "watches an entity read from a table; one backed by a query has no table to watch"))
        c["config"] = {**cfg, "table": table}
    return payload


def _admitted_triggers(payload: dict) -> dict:
    """Arc FA, FA-5 — an `objects_admitted` trigger is refused at the save door when the segment it names cannot be
    listed on the automation's connection: the listing is compiled once, as the person
    saving, and nothing is run. 422 with the compiler's own words — a trigger that cannot read its segment would sit
    looking schedulable and say so only on its first check."""
    for c in payload.get("conditions") or []:
        if not (isinstance(c, dict) and c.get("kind") == "objects_admitted"):
            continue
        from pramanyx.automations.admitted import listing_problem
        try:
            cond = Condition(**c)
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=_validation_detail(exc)) from exc
        problem = listing_problem(str(payload.get("conn_id") or ""), cond)
        if problem:
            raise HTTPException(status_code=422, detail=(
                f"objects_admitted({cond.entity}.{cond.segment}) cannot be listed — {problem}"))
    return payload


def _a_schedule_that_can_run(automation: Automation, wait_for_first: bool) -> Automation:
    """Two things a NEW schedule is held to. A recurrence with no run left is refused: "once, yesterday at three" would be
    saved, look armed, and never run. And when the caller asked for it (`start_at_first_run`), a chain whose every
    trigger is a cron is muted until its first scheduled time — the mute that already exists, with its end, so the
    run history reads "muted until …" and a person can lift it. A recurrence needs no mute: it is never due merely for
    being new (`engine._schedule_fired`)."""
    from datetime import datetime, timezone

    from pramanyx.automations.engine import next_fire_utc
    from pramanyx.automations.recurrence import is_recurrence, said
    now = datetime.now(timezone.utc)
    for c in automation.conditions:
        if c.kind == "schedule" and is_recurrence(c.cron) and next_fire_utc(c.cron, now, automation.timezone) is None:
            raise HTTPException(status_code=422, detail=(
                f"this schedule has no run left — {said(c.cron, automation.timezone) or 'its recurrence'} is already "
                "past. Give it a later start."))
    if wait_for_first and not automation.paused_until \
            and all(c.kind == "schedule" and not is_recurrence(c.cron) for c in automation.conditions):
        from pramanyx.automations.store import first_scheduled_time
        first = first_scheduled_time(automation)
        if first:
            automation = automation.model_copy(update={"paused_until": first})
    return automation


def _slack_steps_name_real_bots(automation: Automation, existing: Optional[Automation] = None) -> None:
    """Refuse a save that points a Post to Slack step at a bot that does not exist (422, naming the step and the bots
    there are). Before 2026-12-08 any string was accepted — "1234" was — and the step failed later, on its own, as
    "unknown Slack bot". An edit that leaves an ALREADY broken step as it was is let through: muting, renaming or
    switching off a chain must not be held hostage to a step its list already marks as broken."""
    from pramanyx.automations.doors import broken_slack_steps
    known = {(b["step"], b["bot_id"]) for b in broken_slack_steps(existing)} if existing is not None else set()
    fresh = [b for b in broken_slack_steps(automation) if (b["step"], b["bot_id"]) not in known]
    if not fresh:
        return
    from pramanyx.slackbots import store as _bots
    names = ", ".join(sorted(b.name for b in _bots.list_bots() if b.name)) or "none yet — add one in Settings ▸ Integrations ▸ Slack bots"
    first = fresh[0]
    where = "The fallback step" if first["step"] == 0 else f"Step {first['step']}"
    raise HTTPException(status_code=422, detail=(
        f"{where} posts as a Slack bot that does not exist ({first['bot_id']}). Choose one of the bots there are: {names}."))


@router.post("/automations")
def create(body: CreateAutomationRequest):
    """Create an automation. A malformed condition or effect is rejected HERE, at construction —
    it never reaches the store, so a broken automation cannot sit in the DB looking schedulable."""
    try:
        payload = body.model_dump()
        if not (payload.get("workspace_id") or ""):
            # Born into the workspace the author is looking at. Ambient, so the request
            # body does not have to carry it and an automation created outside any
            # workspace (a pack install) stays honestly unowned.
            from pramanyx.workspace.context import current_workspace_id
            payload["workspace_id"] = current_workspace_id() or ""
        wait_for_first = bool(payload.pop("start_at_first_run", False))
        automation = Automation(**_admitted_triggers(_keyed_triggers(payload)))
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=_validation_detail(exc)) from exc
    if automation.agent_id:
        from pramanyx.custom_agents import get_agent
        if get_agent(automation.agent_id) is None:
            raise HTTPException(status_code=422,
                                detail=f"no agent with id {automation.agent_id!r} to run this chain as")
    _slack_steps_name_real_bots(automation)
    automation = _a_schedule_that_can_run(automation, wait_for_first)
    # HB-2 — a DECLARED automation is born on probation, addressed to its declarer.
    # With identity off `current_user_id()` is "" and the gate's probation check is
    # inert (nobody to address the review to) — built and waiting on OIDC, exactly as
    # HB-1's enforcement is.
    from pramanyx.org.context import current_user_id
    uid = current_user_id()
    automation = automation.model_copy(update={
        "declared_by": f"user:{uid}" if uid else "", "probation": True})
    return _save(automation)


@router.put("/automations/{automation_id}")
def update(automation_id: str, body: CreateAutomationRequest):
    existing = get_automation(automation_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Automation not found")
    try:
        # `CreateAutomationRequest` is the AUTHORING shape — what a person types. Every
        # field OUTSIDE it belongs to the engine, and the upsert is a full-row replace,
        # so anything not carried here is erased by a rename. It was: `last_run_at` and
        # `last_status` went back to null (the card read "never run" again) and
        # `agent_id` — which the engine reads to decide who a step runs AS — went back
        # to empty. Third of its family in this subsystem, which is why it now has a test.
        # And the fields set by OTHER doors — the MCP flag, the schedule's clock — are kept
        # unless this request actually sends them: the canvas saves the whole record it
        # draws, which never included either, and was resetting both on every save.
        authored = body.model_dump(exclude={"agent_id", "start_at_first_run"})
        for kept in ("exposed_as_tool", "timezone"):
            if kept not in body.model_fields_set:
                authored[kept] = getattr(existing, kept)
        automation = Automation(**_admitted_triggers(_keyed_triggers(authored)), id=automation_id,
                                created_at=existing.created_at,
                                agent_id=existing.agent_id,
                                last_run_at=existing.last_run_at,
                                last_status=existing.last_status)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=_validation_detail(exc)) from exc
    _slack_steps_name_real_bots(automation, existing)
    return _save(automation)


@router.delete("/automations/{automation_id}")
def remove(automation_id: str):
    if not delete_automation(automation_id):
        raise HTTPException(status_code=404, detail="Automation not found")
    # Owner cascade (A4): grants an automation minted, and proposals it staged, are its
    # property — per-owner revocation, so deleting the automation takes them along. Kept at the
    # router (application) layer so the automations store never imports the kinetic plane.
    from pramanyx.actions import grants, inbox
    grants.purge_owner("automation", automation_id)
    inbox.purge_source(f"automation:{automation_id}")
    # DS-17 — and its webhook token, for the same reason: it is the automation's property.
    # The route already refuses a token whose automation is gone, so this is not a hole
    # being closed — it is a credential not being left behind, which is what the same
    # cascade does for a grant. Found by driving the receipt: deleting the chain left the
    # row sitting there with nothing to open.
    from pramanyx.automations.webhooks import revoke_webhook_token
    revoke_webhook_token(automation_id)
    return {"deleted": automation_id}


@router.post("/automations/{automation_id}/enabled")
def set_enabled(automation_id: str, enabled: bool = True):
    a = set_automation_enabled(automation_id, enabled)
    if a is None:
        raise HTTPException(status_code=404, detail="Automation not found")
    return a.model_dump()


@router.post("/automations/{automation_id}/exposed")
def set_exposed(automation_id: str, exposed: bool = True):
    """DS-17 — flip only the MCP-tool flag (`enabled`'s sibling, and shaped like it).

    Not the full PUT, deliberately. `exposed_as_tool` is the field that was once accepted,
    echoed back as true and dropped because `CreateAutomationRequest` did not carry it; a
    Deploy menu that had to send the whole automation to flip one boolean would re-enter
    that trap on every click, and the PUT-erase family says a surface eventually sends one
    field short. A query param rather than a body, to mirror `/enabled` exactly — two
    sibling switches with two different call shapes is a papercut with no upside.
    """
    from pramanyx.automations.store import set_automation_exposed
    a = set_automation_exposed(automation_id, exposed)
    if a is None:
        raise HTTPException(status_code=404, detail="Automation not found")
    return a.model_dump()


@router.get("/automations/{automation_id}/schedule")
def schedule_of(automation_id: str):
    """When this automation runs, in words, and where it stands — one read for a surface that shows a schedule as a
    card (the coworker's, under the turn that made it). Read every time the card is drawn: whether a schedule is on,
    muted, ended or gone is a fact about the schedule, not about the page that made it."""
    from datetime import datetime, timezone

    from pramanyx.automations.engine import ended_reason, next_fire_utc
    from pramanyx.automations.recurrence import said_when
    a = get_automation(automation_id)
    if a is None:
        raise HTTPException(status_code=404, detail="Automation not found")
    now = datetime.now(timezone.utc)

    def moment(stamp) -> Optional[datetime]:
        try:
            read = datetime.fromisoformat(str(stamp or "").replace("Z", "+00:00"))
        except ValueError:
            return None
        return read if read.tzinfo else read.replace(tzinfo=timezone.utc)

    # Runs are counted from the engine's own "since last time": its last tick, else when the automation was made. A
    # schedule whose time has come but whose tick has not is DUE, with a run still to come — not ended, and not
    # without a next run.
    ticked = moment(a.last_run_at) or moment(a.created_at) or now
    ended = ended_reason(a, now, since=ticked)
    now = min(ticked, now)
    muted_until = ""
    until = moment(a.paused_until)
    if until is not None and until > datetime.now(timezone.utc):
        muted_until, now = str(a.paused_until), until
    whens = [c for c in a.conditions if c.kind == "schedule"]
    times = [t for c in whens if (t := next_fire_utc(c.cron, now, a.timezone)) is not None]
    state = "ended" if ended else "off" if not a.enabled else "muted" if muted_until else "on"
    return {
        "id": a.id, "name": a.name, "conn_id": a.conn_id, "state": state, "ended": ended,
        "said": [said_when(c.cron, a.timezone) for c in whens],
        "timezone": a.timezone or "UTC",
        # The next run only while there will be one: an ended or switched-off schedule has none to promise.
        "next_run": min(times).strftime("%Y-%m-%dT%H:%M:%SZ") if times and state in ("on", "muted") else "",
        "muted_until": muted_until, "expires_at": a.expires_at or "",
        "last_run_at": a.last_run_at or "", "last_status": a.last_status or "",
        "steps": [e.kind for e in a.effects],
        "runs": _what_runs_found(a.id),
        # 2026-11-16 — whether a run's figures may still change, said once by the platform from what it learned of the
        # source; the model is not asked to say it at length in every answer.
        "provisional": _provisional(a.conn_id),
    }


#: How many of a schedule's runs the conversation that set it up shows.
RUNS_SHOWN = 3
#: How many of an answer's rows a run's card is handed; it says how many there were.
ROWS_SHOWN = 200


def _provisional(conn_id: str) -> str:
    try:
        from pramanyx.settling.answer import settling_answer
        return settling_answer(conn_id).in_brief()
    except Exception as exc:  # noqa: BLE001 — not knowing how the source settles is no reason to withhold its runs
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "how the source settles could not be read for a schedule's card", counter="automations.provisional",
                 conn_id=conn_id)
        return ""


def _shown_answer(envelope: dict) -> Optional[dict]:
    """A run's answer as an answer is shown (2026-11-16, the user: "why is the result not chart or table?"): its
    headline, its rows, and the chart it chose — from the envelope its report keeps. None when it kept no rows."""
    if not isinstance(envelope, dict) or not envelope:
        return None
    grid = envelope.get("grid") if isinstance(envelope.get("grid"), dict) else {}
    columns, rows = list(grid.get("columns") or []), list(grid.get("rows") or [])
    if not columns or not rows:
        return None
    chart = envelope.get("chart") if isinstance(envelope.get("chart"), dict) else {}
    return {"headline": str(envelope.get("headline") or "").strip(), "columns": columns, "rows": rows[:ROWS_SHOWN],
            "row_count": len(rows), "chart_type": chart.get("chart_type") or "auto",
            "chart_config": chart.get("chart_config") or {}}


def _what_runs_found(automation_id: str) -> list[dict]:
    """The latest runs that did something, newest first, each with what its steps found — an analysis's answer as an
    answer is shown (headline, rows, chart), a write-up's text — and the investigation behind it. The conversation that
    set the schedule up shows these under its card (2026-11-16: "deliver it here"); a run that did nothing is not one
    to show. How it was answered — the tables, the window, the SQL — is the investigation's page, not the card's."""
    from pramanyx.runners.investigation import submitted_job, what_the_job_became
    out: list[dict] = []
    for run in get_runs(automation_id=automation_id, limit=RUNS_SHOWN, outcomes=("fired", "paused", "error", "failed")):
        found = []
        for e in run.effects:
            data = e.data or {}
            said = str(data.get("summary") or data.get("answer") or data.get("text") or "").strip()
            answer = _shown_answer(data.get("envelope") or {})
            step = {"kind": e.kind, "status": e.status, "said": said[:1500], "answer": answer,
                    "investigation_id": e.investigation_id or str(data.get("investigation_id") or ""),
                    "message": (e.message or "")[:300], "answering": False}
            # A step that submitted its analysis and returned holds only the job's id (2026-11-16: the card said "it
            # found nothing to say" while the analysis ran): what it found is read where it was kept, and one still
            # running is said to be.
            job = submitted_job(e.message or "") if not said and not step["investigation_id"] else ""
            became = what_the_job_became(job) if job else {}
            if became.get("state") == "answering":
                step["answering"] = True
            elif became.get("state") == "answered":
                step.update(said=became["said"][:1500], investigation_id=became["investigation_id"],
                            answer=_shown_answer(became.get("envelope") or {}))
            elif became.get("state") == "stopped":
                step.update(status="failed", message=became["reason"][:300],
                            investigation_id=became.get("investigation_id") or "")
            # An answer with rows is shown by its headline and exhibit; the report's paragraph is not repeated.
            if step["answer"] and step["answer"]["headline"]:
                step["said"] = step["answer"]["headline"]
            found.append(step)
        out.append({"at": run.started_at, "outcome": run.outcome, "reason": (run.reason or "")[:300], "steps": found})
    return out


@router.get("/automations/{automation_id}/doors")
def automation_doors(automation_id: str):
    """DS-17 — every way into this chain from outside, and which of them are open.

    The states are the palette's plus one: a door has a POSITION, so `ready` splits into
    `open` (traffic comes through now) and `closed` (in place, one gesture away). Reading
    this opens nothing — the verbs are the routes beside it.
    """
    from pramanyx.automations.doors import doors, summary
    a = get_automation(automation_id)
    if a is None:
        raise HTTPException(status_code=404, detail="Automation not found")
    rows = doors(a)
    return {"doors": rows, "summary": summary(rows)}


@router.post("/automations/{automation_id}/webhook")
def issue_webhook(automation_id: str, request: Request):
    """DS-17 — mint this chain's webhook token and return it ONCE.

    The plaintext is in this response and nowhere else, ever: every later read is a
    comparison. Re-calling rotates, which is what makes rotation a thing an operator will
    actually do — and it is the only remedy for a leaked token, so it must not be buried.

    Refused when the chain has no `webhook` trigger, and that refusal is load-bearing
    rather than tidy. A token fires a chain through the same path Run now uses, which
    deliberately BYPASSES the schedule — so a token issued for a chain that has no webhook
    trigger would be a way to run any scheduled chain on demand, unauthenticated. The
    trigger on the canvas is the author's consent to being called; without it there is none.
    """
    a = get_automation(automation_id)
    if a is None:
        raise HTTPException(status_code=404, detail="Automation not found")
    if not any(c.kind == "webhook" for c in (a.conditions or [])):
        raise HTTPException(
            status_code=409,
            detail="This chain has no Webhook trigger — add one on the canvas first.")

    from pramanyx.automations.webhooks import issue_webhook_token
    token = issue_webhook_token(automation_id)
    return {
        "automation_id": automation_id,
        "token": token,
        # The whole URL, assembled server-side from the request the caller actually
        # reached us on. A client building it from a hardcoded host is how a copied URL
        # comes to point at localhost from someone else's machine.
        "url": str(request.url_for("call_webhook", automation_id=automation_id)),
        "header": "Authorization: Bearer <token>",
        "shown_once": True,
    }


@router.delete("/automations/{automation_id}/webhook")
def revoke_webhook(automation_id: str):
    """DS-17 — delete this chain's token. The trigger stays on the canvas.

    Revocation is deletion, not a flag: a revoked row is one somebody can un-revoke, and
    the absence IS the state the door reads. The chain keeps its Webhook trigger because
    design and deployment are different questions — which is the whole of this wave.
    """
    from pramanyx.automations.webhooks import revoke_webhook_token
    return {"automation_id": automation_id, "revoked": revoke_webhook_token(automation_id)}


@router.post("/automations/{automation_id}/pause")
def pause(automation_id: str, body: PauseRequest):
    """Mute until a timestamp (or clear it). Distinct from disabling: a pause has an end, and the
    run history keeps recording *why* nothing fired while it holds."""
    a = pause_automation(automation_id, body.until)
    if a is None:
        raise HTTPException(status_code=404, detail="Automation not found")
    return a.model_dump()


class RunNowRequest(BaseModel):
    """DS-3 — the id this run will have.

    A run writes a span per step under `trace_id == run_id` WHILE it runs, so a surface
    that wants to watch one needs the id before the request returns — and this request
    does not return until the whole chain has finished. Supplying it is the whole
    difference between watching a run and being told about it afterwards. Omitted, the
    engine mints one exactly as before."""

    run_id: Optional[str] = None


@router.post("/automations/{automation_id}/run")
def run_now(automation_id: str, body: Optional[RunNowRequest] = None):
    """Run one automation immediately, through the same gates the heartbeat uses — so a gated
    automation returns the REASON it is gated rather than silently doing nothing."""
    from pramanyx.automations.scheduler import trigger_now
    run = trigger_now(automation_id, run_id=(body.run_id if body else None) or None)
    if run is None:
        raise HTTPException(status_code=404, detail="Automation not found")
    return run.model_dump()


def _dry_run_payload(automation: Automation, until: Optional[str] = None) -> dict:
    """``{"run": …, "graph": …}`` — the run AND the same graph an execution view reads.

    The graph is built here rather than fetched afterwards because a dry run is never
    stored: there is no id for `GET /automations/{id}/graph?run=…` to look up. Returning
    both means the canvas renders a preview through the code path it already uses for a
    real run, which is the whole reason a dry run returns an `AutomationRun` at all.

    DS-2 — `until` stops the walk after that step. The graph is still built from the WHOLE
    automation, so every node is drawn and only the walked ones carry an outcome: the
    steps beyond the cut read as untouched rather than as missing, which is the difference
    between "not asked" and "did nothing".
    """
    from pramanyx.automations.engine import run_automation
    run = run_automation(automation, dry_run=True, until_alias=until)
    return {"run": run.model_dump(),
            "graph": {**build_graph(automation, run), "dry_run": True},
            "until": until or ""}


@router.post("/automations/{automation_id}/rehearse")
def rehearse_schedule(automation_id: str):
    """Exercise retry and exclusion policies against a private sink, even before enabling a schedule."""
    from pramanyx.automations.engine import rehearse_reliability
    automation = get_automation(automation_id)
    if not automation:
        raise HTTPException(404, "No such automation.")
    try:
        return rehearse_reliability(automation)
    except OSError as exc:
        raise HTTPException(503, "Schedule locks are unavailable.") from exc


@router.post("/automations/{automation_id}/dry-run")
def dry_run_stored(automation_id: str, until: Optional[str] = None):
    """B2 — walk a STORED automation without dispatching anything.

    Distinct from `POST /{id}/run`, which is the real thing through the real gates: this
    one answers "what would it do" for an automation that is not armed, on a day its
    schedule is not due — the two states a design spends all of its life in before it
    goes live.
    """
    automation = get_automation(automation_id)
    if automation is None:
        raise HTTPException(status_code=404, detail="no such automation")
    return _dry_run_payload(automation, until)


@router.post("/automations/dry-run")
def dry_run_draft(body: CreateAutomationRequest, until: Optional[str] = None):
    """B2 — walk an UNSAVED design. The one a canvas needs.

    "Try it before you arm it" is worth most before the thing exists at all, and the
    editor holds a draft the store has never seen. Validation is the create route's,
    unchanged: a draft that could not be saved is refused here with the same 422, so a
    preview can never be more permissive than the thing it previews.
    """
    try:
        automation = Automation(**body.model_dump())
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=_validation_detail(exc)) from exc
    return _dry_run_payload(automation, until)


def _starved(effect) -> bool:
    """Did this step skip because the step it reads produced nothing?

    Read off the constant the engine writes, never sniffed out of the prose — the law
    `graph.py` states for the guard skip, and a starved skip needs it more, because this
    is the one whose absence makes an outage look like a clean run.
    """
    from pramanyx.automations.dataflow import STARVED_SKIP
    return (getattr(effect, "status", "") == "skipped"
            and str(getattr(effect, "message", "")).startswith(STARVED_SKIP))


#: What the run PICKER offers, and what "latest" means. A scheduled automation appends a
#: `not_fired` row on every tick — once a minute for a daily cron — so an unfiltered rail
#: shows twelve identical did-nothing rows spanning twelve MINUTES, and `latest` selects a
#: tick with no steps. Measured 2026-09-08 on the theLook briefing: the run that posted to
#: Slack that morning was unreachable from its own canvas. The tick history stays whole and
#: unfiltered on `/runs` — that audit trail is the point of the table — but "which run?" is
#: a question about runs that DID something.
EXECUTED_OUTCOMES = ("fired", "error", "failed")


@router.get("/automations/{automation_id}/graph")
def graph(automation_id: str, run: str = ""):
    """The automation as a graph — the same shape whether it has run or not.

    `run` selects Execution mode: `latest` decorates the nodes with the most recent run,
    an explicit run id with that one. Omitted, the response is Structure — what is
    designed. One derivation, two readings, so the picture cannot drift from the run.
    """
    automation = get_automation(automation_id)
    if automation is None:
        raise HTTPException(status_code=404, detail="no such automation")

    chosen = None
    if run:
        if run == "latest":
            runs_ = get_runs(automation_id=automation_id, outcomes=EXECUTED_OUTCOMES,
                             limit=1)
            chosen = runs_[0] if runs_ else None
        else:
            # By id, from the store — not by scanning a window. An execution worth
            # linking to is older than the ticks that have piled up since it.
            one = get_run(run)
            chosen = one if one is not None and one.automation_id == automation_id else None
        if chosen is None:
            # An honest empty rather than a 404: the automation exists and its STRUCTURE
            # is exactly what the caller asked to see decorated. Refusing the whole
            # graph because it has never run would hide the thing they came to look at.
            return {**build_graph(automation), "run_missing": True}
    graph = build_graph(automation, chosen)
    # VA-4c — the runs rail, so a canvas can offer "which run?" without a second request
    # and without inventing its own idea of recency. Bounded: a rail is for picking, and
    # a list long enough to scroll is a different surface.
    graph["runs"] = [
        {"id": r.id, "outcome": r.outcome, "at": r.started_at,
         "duration_ms": r.duration_ms,
         "steps": len(r.effects or []),
         # A STARVED skip counts. Excluding every skip was right for the two skips that
         # mean the design is working (a guard held, a branch went the other way) and
         # wrong for the one that means it broke: measured 2026-09-06, a briefing whose
         # investigate returned no summary skipped its Slack post and was filed `fired`
         # with failed=0 — an outage that looked like a clean run in every surface.
         "failed": sum(1 for e in (r.effects or [])
                       if e.status not in ("executed", "skipped")
                       or _starved(e)),
         "starved": sum(1 for e in (r.effects or []) if _starved(e))}
        for r in get_runs(automation_id=automation_id, outcomes=EXECUTED_OUTCOMES,
                          limit=12)
    ]
    graph["run_id"] = getattr(chosen, "id", "") if chosen is not None else ""
    return graph


@router.get("/automations/{automation_id}/runs")
def runs(automation_id: str, limit: int = 50):
    from pramanyx.metastore import scoped_to_workspace
    rows = scoped_to_workspace(get_runs(automation_id=automation_id, limit=limit), key="conn_id")
    # TC-3 — each run names the version it ran under (null when it kept none: a run from before
    # versions were kept, or one whose version could not be kept — its own route says which).
    from pramanyx.automations.store import get_run_stamps
    stamps = get_run_stamps([r.id for r in rows])
    return {"runs": [{**r.model_dump(), "version": (stamps.get(r.id) or {}).get("version"),
                      "trigger_via": ((stamps.get(r.id) or {}).get("trigger") or {}).get("via")}
                     for r in rows]}


class PicturePreviewRequest(BaseModel):
    """A Slack step's settings as the person has them now — saved or not."""
    step: int = Field(ge=0, description="The step's position in the chain")
    config: dict = Field(default_factory=dict, description="The step's config, as edited")


class PicturePreviewImage(BaseModel):
    picture: str = Field(description="table · chart")
    kind: str = Field(description="The kind it is drawn as")
    asked: str = Field(description="The kind the step asked for")
    title: str = ""
    note: str = Field("", description="Why it is drawn differently from what was asked, when it is")
    result: int = Field(description="Which result it is drawn from (an index into `results`)")
    image: str = Field("", description="The picture as a data: URI; empty when the rows have no honest picture")


class PicturePreviewResult(BaseModel):
    claim: str = ""
    columns: list[str] = Field(default_factory=list)
    rows: int = 0


class PicturePreview(BaseModel):
    run_id: str = ""
    run_at: str = ""
    said: str = Field("", description="Why there is nothing to preview, when there is not")
    words: str = Field("", description="The message text, as it would post")
    results: list[PicturePreviewResult] = Field(default_factory=list)
    kinds: dict[str, dict] = Field(default_factory=dict, description="kind → {ok, why} for the first picture's result")
    names: dict = Field(default_factory=dict, description="What the first picture's columns read as")
    pictures: list[PicturePreviewImage] = Field(default_factory=list)


def _step_context(automation: Automation, run) -> dict[str, dict]:
    """What each step published on a recorded run, by alias — the run's flat outcomes walked in
    the chain's order (one per step, ``fan_count`` for a fanned one), the order they were written in."""
    from pramanyx.automations.dataflow import alias_for
    out: dict[str, dict] = {}
    effects, at = list(getattr(run, "effects", None) or []), 0
    for i, effect in enumerate(automation.effects):
        if at >= len(effects) or effects[at].kind != effect.kind:
            continue
        n = max(1, int(effects[at].fan_count or 0))
        out[alias_for(effect, i)] = dict(effects[at + n - 1].data or {})
        at += n
    return out


@router.post("/automations/{automation_id}/picture-preview", response_model=PicturePreview)
def picture_preview(automation_id: str, body: PicturePreviewRequest, request: Request):
    """What a Slack step would post — its words and its pictures — drawn from the chain's last run
    with the step's settings as edited (2026-11-06; the What gets posted panel). Read-only: nothing
    runs, nothing is sent, no model is called. The post plans its pictures through the same
    `automations/picture.plan`, so this is what posts."""
    import base64

    from pramanyx.automations import picture
    from pramanyx.automations.dataflow import UnresolvedBinding, resolve
    from pramanyx.automations.engine import chart_grid, slack_message_text
    from pramanyx.security.authz import check_owner, get_principal
    a = get_automation(automation_id)
    if a is None:
        raise HTTPException(status_code=404, detail="Automation not found")
    if a.conn_id:
        check_owner("connection", a.conn_id, get_principal(request))
    if body.step >= len(a.effects) or a.effects[body.step].kind != "slack_post":
        raise HTTPException(status_code=422, detail=f"step {body.step + 1} is not a Slack post")
    # Asked for by outcome, never by window: a daily chain writes ~1,440 `not_fired` rows between
    # its fired ones (`get_runs`' own note) — the newest 200 rows at 15:12 held no 09:00 run.
    run = next((r for r in get_runs(automation_id=automation_id, limit=5, outcomes=("fired",)) if r.effects), None)
    if run is None:
        return PicturePreview(said="This chain has not run yet — a dry run or its first run gives the preview "
                                   "something to draw.")
    context = _step_context(a, run)
    # Built without the save checks: a step half-edited (no channel yet) still previews its post,
    # and nothing here is stored.
    draft = Effect.model_construct(kind="slack_post", config=dict(body.config or {}))
    out = PicturePreview(run_id=run.id, run_at=run.started_at)
    try:
        out.words = slack_message_text(Effect.model_construct(kind="slack_post", config=resolve(draft.config, context)), a)
    except UnresolvedBinding as exc:
        out.said = f"The words did not resolve on the last run: {exc}"
    source = chart_grid(draft, context)
    results = list(source.get("results") or ([{"claim": "", "columns": source["columns"], "rows": source["rows"]}]
                                             if source.get("columns") else []))
    out.results = [PicturePreviewResult(claim=r.get("claim") or "", columns=r["columns"], rows=len(r["rows"]))
                   for r in results]
    if not results:
        out.said = out.said or "The step's words read nothing with rows in it, so there is no picture to draw."
        return out
    money = ""
    if a.conn_id:
        from pramanyx.routers.investigations import resolve_currency_symbol
        money = resolve_currency_symbol(a.conn_id, None) or ""
    planned = picture.plan(draft.config, source, automation_name=a.name or "", connection_id=a.conn_id or "")
    first = results[planned[0]["result"]] if planned else results[0]
    names = planned[0]["names"] if planned else picture.merged_names(
        first, draft.config, sqls=list(source.get("sql") or []), connection_id=a.conn_id or "")
    out.names = names
    out.kinds = {k: dict(zip(("ok", "why"), picture.kind_fit(k, first["columns"], first["rows"], names)))
                 for k in picture.KINDS}
    for p in planned:
        png = picture.render(p, money_symbol=money)
        out.pictures.append(PicturePreviewImage(
            picture=p["as"], kind=p["kind"], asked=p["asked"], title=p["title"], note=p["note"], result=p["result"],
            image=("data:image/png;base64," + base64.b64encode(png).decode()) if png else ""))
    return out


@router.get("/automations/{automation_id}/versions")
def automation_versions(automation_id: str, request: Request, limit: int = 50):
    """TC-3 — every kept version of this automation, newest first, each with who saved it, when,
    and how it came to be kept; and which one is current. Superseded, never deleted: an automation
    that was deleted still answers with its versions."""
    from pramanyx.automations.versions import (AUTOMATION_KIND, automation_definition, history)
    from pramanyx.security.authz import check_owner, get_principal
    a = get_automation(automation_id)
    if a is not None and a.conn_id:
        check_owner("connection", a.conn_id, get_principal(request))
    out = history(AUTOMATION_KIND, automation_id,
                  automation_definition(a) if a is not None else None, limit=limit)
    if a is None and not out["versions"]:
        raise HTTPException(status_code=404, detail="Automation not found")
    if a is None:
        # Deleted: its versions are kept, so their connection is the one to ask about.
        conn = str((out["versions"][0]["definition"] or {}).get("conn_id") or "")
        if conn:
            check_owner("connection", conn, get_principal(request))
    return {"automation_id": automation_id, **out}
