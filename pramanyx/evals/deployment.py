"""Versioned Responder routing. No provider configuration, endpoints or keys are written here."""
from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import HTTPException

from pramanyx.kernel import agents
from pramanyx.llm import provider
from pramanyx.secretvault import decrypt_secret, encrypt_secret, is_encrypted
from pramanyx.workspace.store import get_workspace, list_workspaces, workspace_for_connection


def _digest(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class Route:
    backend: str
    model: str
    version: str
    pin: str
    scope: str


def route(conn, candidate=""):
    # Match JobKernel._resolve_governance, including Default's inherited binding.
    scope = workspace_for_connection(conn) or ""
    gov = agents.effective_governance(agents.RESPONDER_ID, scope or None)
    if not gov.enabled:
        raise HTTPException(409, "The Responder is disabled.")
    pin = candidate or gov.model or ""
    backend, model, endpoint = provider.resolve_binding("coder", model=pin or None)
    return Route(backend, model, _digest(backend, model, endpoint), pin, scope)


def binding_current(org, target):
    """The shared router can fail open to deployment defaults. Require the
    persisted organization stamp and backend to agree before spending or releasing.
    No secret columns are needed for this check.
    """
    from pramanyx.llm import org_config
    from pramanyx.org.context import current_org_id

    if not org or org != current_org_id() or target.backend == provider.FAUX_BACKEND:
        return False
    try:
        with closing(org_config._conn()) as db:
            row = db.execute("SELECT backend, updated_at FROM org_llm_config WHERE org_id=?", (org,)).fetchone()
        if row and row[0] and row[0].strip() != target.backend:
            return False
        stamp = (row[1] or "") if row else ""
        return (stamp == org_config.config_stamp(org)
                and _digest(*provider.resolve_binding("coder", model=target.pin or None)) == target.version)
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "Cannot confirm production routing", counter="evals.production.binding")
        return False


def published_models():
    """Read only the plan picker's unexpired in-process catalogue.

    models.list_models() would discover on a miss, merge custom ids and
    persist model facts. None of those actions belong on a trial request.
    """
    from pramanyx.llm import chatgpt_plan, models

    if os.environ.get("PRAMANYX_LLM_MODEL_FETCH") == "0":
        return ()
    try:
        signed_in = chatgpt_plan.is_signed_in()
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "Cannot confirm personal plan access", counter="evals.production.plan_status")
        return ()
    if not signed_in:
        return ()
    with models._cache_lock:
        hit = models._cache.get("chatgpt")
        if not hit or not 0 <= time.monotonic() - hit[0] < models._CACHE_TTL_S:
            return ()
        return tuple(dict.fromkeys(
            m["id"] for m in hit[1]
            if isinstance(m, dict) and m.get("source") == "live" and m.get("visibility") in (None, "list")
            and isinstance(m.get("id"), str) and 0 < len(m["id"]) <= 256
            and m["id"].strip() == m["id"] and m["id"].isprintable()
        ))


def choices(conn, *, personal=False):
    """Personal candidates require an explicit local request, including on revalidation."""
    from pramanyx.llm.models import custom_models
    from pramanyx.org.context import DEFAULT_ORG_ID, current_org_id

    live = route(conn)
    if personal and live.backend == "chatgpt":
        options = [(f"Published option {i}", model) for i, model in enumerate(published_models(), 1)]
    elif personal or live.backend in provider.SIGN_IN_BACKENDS:
        return {}
    else:
        options = []
        for role, label in (("coder", "SQL default"), ("narrator", "Narration slot"), ("fast", "Fast slot")):
            backend, model, _ = provider.resolve_binding(role)
            if backend == live.backend:
                options.append((label, model))
        if current_org_id() == DEFAULT_ORG_ID:
            options.extend((f"Saved entry {i}", m) for i, m in enumerate(custom_models(live.backend), 1))
    result = {}
    for label, model in options:
        if not model or model == live.model:
            continue
        target = route(conn, model)
        if target.backend == live.backend and target.model == model:
            result.setdefault(target.version, (label, target))
    return result


def candidate(conn, version, paid, *, personal=False):
    if personal and not paid:
        raise HTTPException(422, "Approve plan usage and possible fallback costs for this manual trial.")
    entry = choices(conn, personal=personal).get(version)
    if not entry:
        raise HTTPException(409, "That candidate is no longer available. Refresh the versions.")
    target = entry[1]
    try:
        provider.ensure_free_or_allowed(target.backend, target.model, allow_paid=paid)
    except ValueError:
        raise HTTPException(422, "This version requires explicit approval for paid calls.") from None
    return target


_WRITER = "pramanyx.routers.investigations:_hl_worker"
_TYPED = "pramanyx.agent.typed_query:ask"


def verification(trace, target, path):
    """Match the answer path to its query-producing call, including the writer thread.

    With no target this is only a hint for selecting historical chat workloads.
    Never return a call payload, binding, prompt or trace id to the browser.
    """
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.obs import session_log
    from pramanyx.org.context import current_org_id

    org = current_org_id()
    if not trace or not org:
        return "missing_trace"
    try:
        calls = Ledger.default().session_events(trace_id=trace, org_id=org, kind=session_log.LLM_CALL,
                                                 limit=100, ascending=True)
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "Production call evidence unavailable", counter="evals.production.evidence")
        return "missing_trace"
    sites = {}
    incomplete = len(calls) >= 100
    for call in calls:
        payload = call.get("payload")
        if not isinstance(payload, dict):
            payload = {}
        if (call.get("fallback") or payload.get("fallback") or payload.get("fallback_of")
                or payload.get("door_fallback_of")):
            return "fallback"
        role = call.get("role") or payload.get("role")
        if call.get("provider") == provider.FAUX_BACKEND:
            return "mismatch"
        if target and (call.get("provider") != target.backend or
                       (role == "coder" and (call.get("model") != target.model
                                             or payload.get("bound_model", target.model) != target.model))):
            return "mismatch"
        if (not role or call.get("fallback") is not False or payload.get("fallback") is not False
                or role != payload.get("role") or not call.get("model") or not call.get("provider")):
            incomplete = True
        caller = payload.get("caller")
        if role == "coder" and caller in (_WRITER, _TYPED):
            # A failed final attempt cannot borrow an earlier attempt's success.
            sites[caller] = call.get("ok") is True and call.get("model") not in provider.DOOR_ROLES
    if incomplete:
        return "missing_trace"
    if path == "governed":
        return "governed"
    if not calls:
        return "no_call"
    if target is None:
        return "suggested" if any(sites.values()) else "unattributed"
    required = _TYPED if path == "typed" else _WRITER
    return "verified" if sites.get(required) else "unattributed"


def _scope(ws, conn):
    workspace = get_workspace(ws)
    if not workspace or workspace.is_default or ws == agents._APP_SCOPE:
        return "Use a dedicated workspace for live changes. Default inherits app-wide routing."
    if conn not in workspace.connection_ids or workspace_for_connection(conn) != ws:
        return "This workspace does not own the selected connection."
    if any(set(w.connection_ids) & set(workspace.connection_ids)
           for w in list_workspaces() if not w.is_default and w.id != ws):
        return "Live changes require unambiguous ownership of every connection in the workspace."
    return ""


def _state(reader, conn):
    org, ws, _, _ = reader.scope
    workspace = get_workspace(ws)
    live = route(conn)
    key = f"{ws}:{agents.RESPONDER_ID}"
    # Read the actual override, not the merged model. Removing a workspace
    # override must restore inheritance even if the app has its own model pin.
    raw = agents._ledger().kv_get(agents._GOV_STORE, key)
    record = (raw or {}).get("eval_release")
    prior = {}
    if record:
        plain = decrypt_secret(record) if is_encrypted(record) else None
        if not plain:
            raise HTTPException(409, "The deployment history cannot be verified.")
        prior = json.loads(plain)
        if prior["scope"] != [org, ws]:
            raise HTTPException(409, "Deployment scope has changed.")
    members = sorted(workspace.connection_ids) if workspace else []
    stamp = _digest(org, ws, members, live.version, raw)
    return live, key, raw, prior, stamp


def routing_stamp(reader, conn):
    return _state(reader, conn)[-1]


def _active_report(live, prior):
    """Only the evidence used in the current promotion can anchor post-release checks."""
    events, audit = prior.get("events"), prior.get("audit")
    if (not events or not audit or not prior.get("restore") or prior.get("active") != live.version
            or events[-1]["action"] != "Promoted" or events[-1]["version"] != live.version
            or events[-1]["id"] != audit[-1]["id"] or live.backend in provider.SIGN_IN_BACKENDS):
        return ""
    return audit[-1].get("report", "")


def active_report(reader, conn):
    live, _, _, prior, _ = _state(reader, conn)
    return _active_report(live, prior)


def describe(reader, conn, *, local=False):
    ws = reader.scope[1]
    live, _, _, prior, stamp = _state(reader, conn)
    log = prior.get("events", [])
    manual = live.backend in provider.SIGN_IN_BACKENDS
    can_undo = bool(not manual and prior.get("restore") and prior["active"] == live.version)
    workspace = get_workspace(ws)
    blocked = "Personal routes allow manual evaluations only. Live changes are disabled." if manual else _scope(ws, conn)
    options = choices(conn, personal=manual and local)
    return dict(stamp=stamp, live=live.version, blocked=blocked, workspace_id=ws,
                workspace=workspace.name, connections=len(workspace.connection_ids),
                rollback=can_undo, events=log[-6:][::-1],
                release_report=(_active_report(live, prior) if prior.get("audit")
                                and prior["audit"][-1]["actor"] == reader.scope[2] else ""),
                manual_only=manual, local_operator=local,
                options=[dict(version=v, label=label) for v, (label, _) in options.items()])


def change(reader, conn, stamp, *, target=None, report_id=""):
    """Compare and swap the existing governance row, rollback image and history together."""
    org, ws, owner, _ = reader.scope
    live, key, raw, prior, actual = _state(reader, conn)
    if live.backend in provider.SIGN_IN_BACKENDS or (target and target.backend in provider.SIGN_IN_BACKENDS):
        raise HTTPException(403, "Personal routes cannot be deployed or rolled back through evaluations.")
    blocked = _scope(ws, conn)
    if blocked or actual != stamp:
        raise HTTPException(409, blocked or "The workspace route changed. Refresh before making a change.")
    if not binding_current(org, target or live):
        raise HTTPException(409, "Cannot confirm workspace routing. Review inference settings before changing versions.")
    updated = dict(raw or {})
    events = prior.get("events", [])
    if target:
        if target.scope != ws or target.backend != live.backend or target.version == live.version:
            raise HTTPException(409, "Candidate routing has changed.")
        restore = dict(had_pin="model" in updated, pin=updated.get("model"), version=live.version)
        updated["model"] = target.model
        version = target.version
    else:
        restore = prior.get("restore")
        if not restore or prior["active"] != live.version:
            raise HTTPException(409, "No matching deployment to roll back.")
        if restore["had_pin"]:
            updated["model"] = restore["pin"]
        else:
            updated.pop("model", None)
        pin = updated.get("model", agents.effective_governance(agents.RESPONDER_ID).model)
        backend, model, url = provider.resolve_binding("coder", model=pin or None)
        version = _digest(backend, model, url)
        if version != restore["version"]:
            raise HTTPException(409, "The previous routing changed in Settings. Review it before rollback.")
        restore = None
    event = dict(id=uuid.uuid4().hex, at=datetime.now(timezone.utc).isoformat(),
                 action="Promoted" if target else "Rolled back", previous=live.version, version=version)
    record = dict(scope=[org, ws], restore=restore, active=version, events=events + [event],
                  audit=prior.get("audit", []) + [dict(id=event["id"], actor=owner, report=report_id)])
    sealed = encrypt_secret(json.dumps(record))
    if not is_encrypted(sealed):
        raise HTTPException(503, "Cannot secure deployment history.")
    updated["eval_release"] = sealed
    ledger = agents._ledger()
    wrote = (ledger.kv_put_if_absent(agents._GOV_STORE, key, updated) if raw is None else
             ledger.kv_replace_if(agents._GOV_STORE, key, raw, updated))
    if not wrote:
        raise HTTPException(409, "Another administrator changed the route. Refresh and review.")
    return event
