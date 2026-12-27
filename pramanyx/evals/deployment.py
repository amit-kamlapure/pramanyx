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
    release: dict | None = None


def _resolve(backend, model, endpoint, pin, scope, *, verify=False):
    release = None
    if backend == "ollama" and model.startswith("pramanyx-own-"):
        from pramanyx.training import serve
        try:
            release = serve.release(model, endpoint=endpoint, verify=verify)
        except serve.ServingUnavailable as exc:
            raise HTTPException(409, str(exc)) from exc
    parts = (backend, model, endpoint)
    version = _digest(*parts, release) if release else _digest(*parts)
    return Route(backend, model, version, pin, scope, release)


def route(conn, candidate=""):
    # Match JobKernel._resolve_governance, including Default's inherited binding.
    scope = workspace_for_connection(conn) or ""
    gov = agents.effective_governance(agents.RESPONDER_ID, scope or None)
    if not gov.enabled:
        raise HTTPException(409, "The Responder is disabled.")
    pin = candidate or gov.model or ""
    backend, model, endpoint = provider.resolve_binding("coder", model=pin or None)
    return _resolve(backend, model, endpoint, pin, scope)


def binding_current(org, target, *, verify_runtime=True):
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
                and _resolve(*provider.resolve_binding("coder", model=target.pin or None),
                             target.pin, target.scope, verify=verify_runtime) == target)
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
        try:
            target = route(conn, model)
        except HTTPException as exc:
            if exc.status_code == 409 and model.startswith("pramanyx-own-"):
                continue  # A withdrawn option need not prevent evaluating other versions.
            raise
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
                                             or payload.get("bound_model", target.model) != target.model
                                             or (call.get("ok") is True and payload.get("release") != target.release)))):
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
    from pramanyx.evals import release_review
    options = choices(conn, personal=manual and local)
    return dict(stamp=stamp, live=live.version, blocked=blocked, workspace_id=ws,
                trained=bool(live.release), review=release_review.visible(reader, conn, stamp),
                workspace=workspace.name, connections=len(workspace.connection_ids),
                rollback=can_undo, events=log[-6:][::-1],
                release_report=(_active_report(live, prior) if prior.get("audit")
                                and prior["audit"][-1]["actor"] == reader.scope[2] else ""),
                manual_only=manual, local_operator=local,
                options=[dict(version=v, label=label) for v, (label, _) in options.items()])


def change(reader, conn, stamp, *, target=None, report_id="", gate=None, review_id=""):
    """Compare and swap the existing governance row, rollback image and history together."""
    org, ws, owner, _ = reader.scope
    live, key, raw, prior, actual = _state(reader, conn)
    if live.backend in provider.SIGN_IN_BACKENDS or (target and target.backend in provider.SIGN_IN_BACKENDS):
        raise HTTPException(403, "Personal routes cannot be deployed or rolled back through evaluations.")
    blocked = _scope(ws, conn)
    if blocked or actual != stamp:
        raise HTTPException(409, blocked or "The workspace route changed. Refresh before making a change.")
    # A failed live tag must not strand a workspace. For rollback, verify its
    # recorded binding and require the destination itself to be up and verified.
    ready = (binding_current(org, live, verify_runtime=False) if not target and live.release
             else binding_current(org, target or live))
    if not ready or (target and live.release and not binding_current(org, live)):
        raise HTTPException(409, "Cannot confirm workspace routing. Review inference settings before changing versions.")
    updated = dict(raw or {})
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
        previous = _resolve(backend, model, url, pin, ws, verify=True)
        version = previous.version
        if version != restore["version"]:
            raise HTTPException(409, "The previous routing changed in Settings. Review it before rollback.")
        restore = None
    event = dict(id=uuid.uuid4().hex, at=datetime.now(timezone.utc).isoformat(),
                 action="Promoted" if target else "Rolled back", previous=live.version, version=version)
    destination = target or previous
    audit = dict(id=event["id"], actor=owner, report=report_id)
    if destination.release or live.release:
        from pramanyx.evals import model_registry, release_review
        if not destination.release or not live.release:
            raise HTTPException(409, "The pilot requires two registered trained builds for a reversible switch.")
        if target and (not report_id or not gate or gate.get("verdict") != "Passed"):
            raise HTTPException(409, "The trained candidate requires a passing report.")
        if not reader.personal_release or not reader.traces or not owner.startswith("user:"):
            raise HTTPException(403, "Request a release from a signed administrator account.")
        with model_registry.registry(org, ws) as registry:
            _recover_alias(registry, key, [org, ws])
            expected = prior.get("registered", "")
            if registry.current() != expected:
                raise HTTPException(409, "The MLflow alias differs from the recorded deployment.")
            versions = registry.stage(live), registry.stage(destination)
            if expected and versions[0] != expected:
                raise HTTPException(409, "The live MLflow version does not match this model.")
            if not target and versions[1] != prior["restore"].get("registered"):
                raise HTTPException(409, "The previous MLflow version is unavailable.")
            review = release_review.request_or_confirm(
                reader, conn, stamp, live, destination, versions,
                "Promote" if target else "Roll back", report_id, gate or {}, review_id)
            if not review:
                return {"action": "Review requested"}
            if (not binding_current(org, live, verify_runtime=bool(target))
                    or not binding_current(org, destination)):
                raise HTTPException(409, "The local runtime changed during release verification.")
            event.update(release=destination.release, previous_release=live.release, registered=versions[1])
            audit.update(review=review["id"], reviewer=review["reviewer"], decided=review["decided"])
            if restore:
                restore["registered"] = versions[0]
            if _scope(ws, conn) or routing_stamp(reader, conn) != stamp:
                raise HTTPException(409, "Refresh and review the updated workspace route.")
            # Keep the recovery marker until both stores agree, including on a first release.
            ledger = agents._ledger()
            marker = encrypt_secret(json.dumps({
                "scope": [org, ws], "before": expected, "after": versions[1], "event": event["id"],
                "prior": _digest((raw or {}).get("eval_release")),
            }))
            if not is_encrypted(marker) or not ledger.kv_put_if_absent(_PENDING, key, marker):
                raise HTTPException(409, "Reconcile the earlier model change before retrying.")
            try:
                release_review.revalidate(reader, conn, stamp, review)
                registry.move(expected, versions[1])
                release_review.revalidate(reader, conn, stamp, review)
                result = _commit([org, ws], prior, restore, key, raw, updated, event, audit)
            except Exception:
                _recover_alias(registry, key, [org, ws])
                raise
            ledger.kv_delete_if(_PENDING, key, marker)
            return result
    if review_id:
        raise HTTPException(409, "The reviewed release is no longer selected.")
    return _commit([org, ws], prior, restore, key, raw, updated, event, audit)


def _commit(scope, prior, restore, key, raw, updated, event, audit):
    record = dict(scope=scope, restore=restore, active=event["version"], events=prior.get("events", []) + [event],
                  audit=prior.get("audit", []) + [audit])
    if event.get("registered"):
        record["registered"] = event["registered"]
        updated["mlflow_version"] = event["registered"]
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


_PENDING = "ml_release_pending"


def _recover_alias(registry, key, scope):
    """Under the registry lock, unwind only our own interrupted, uncommitted move."""
    ledger = agents._ledger()
    marker = ledger.kv_get(_PENDING, key)
    if not marker:
        return
    pending = json.loads(decrypt_secret(marker))
    row = ledger.kv_get(agents._GOV_STORE, key) or {}
    sealed = row.get("eval_release")
    committed = json.loads(decrypt_secret(sealed)) if sealed else {}
    alias = registry.current()
    if pending["scope"] != scope or alias not in (pending["before"], pending["after"]):
        raise HTTPException(409, "Review the interrupted MLflow change. The registry diverged.")
    if pending["prior"] == _digest(sealed) and row.get("mlflow_version", "") == pending["before"]:
        if alias != pending["before"]:
            registry.move(alias, pending["before"])
    elif (committed.get("scope") != scope or not committed.get("events")
          or committed["events"][-1]["id"] != pending["event"]
          or alias != pending["after"] or row.get("mlflow_version") != alias):
        raise HTTPException(409, "Reconcile the interrupted deployment before running this model.")
    if not ledger.kv_delete_if(_PENDING, key, marker):
        raise HTTPException(409, "Deployment recovery changed. Refresh before retrying.")


def verify_job_release(conn):
    """For registry-managed workspaces, fail closed before running the Responder."""
    from pramanyx.evals import model_registry
    from pramanyx.org.context import current_org_id

    ws = workspace_for_connection(conn)
    if not ws:
        return
    key = f"{ws}:{agents.RESPONDER_ID}"
    ledger = agents._ledger()
    row = ledger.kv_get(agents._GOV_STORE, key) or {}
    if not row.get("mlflow_version") and not ledger.kv_get(_PENDING, key):
        return
    org = current_org_id()
    with model_registry.registry(org, ws) as registry:
        _recover_alias(registry, key, [org, ws])
        row = ledger.kv_get(agents._GOV_STORE, key) or {}
        if not row.get("mlflow_version"):
            return
        prior = json.loads(decrypt_secret(row["eval_release"]))
        active = route(conn)
        if (prior["scope"] != [org, ws] or prior["active"] != active.version
                or prior["registered"] != row["mlflow_version"] or not active.release
                or registry.current() != prior["registered"]):
            raise HTTPException(409, "The MLflow alias and the active Responder release disagree.")
        registry.verify(prior["registered"], active.release, files=False)
        return active
