"""A handoff changes the controller of an existing team watch, never its audience."""
from contextvars import Context
import json
import time

from fastapi import HTTPException, Request, Response

from pramanyx.db.metric_snapshot import source_fingerprint
from pramanyx.pipeline import fabric, fabric_refresh, runner
from pramanyx.record import collab_watch as watch
from pramanyx.secretvault import decrypt_secret, encrypt_secret, is_encrypted
from pramanyx.security.authz import get_principal
from pramanyx.workspace.context import current_workspace_id


def member_access(auth, principal):
    """No session-only profile, fallback role or inactive directory identity."""
    from pramanyx.identity import provisioning
    from pramanyx.kernel.job_auth import require_job_identity
    from pramanyx.rbac import directory, offboarding
    from pramanyx.rbac.store import roles_for_user

    if (not principal or principal.profile_groups or auth["verified_by"] not in ("oidc", "proxy")
            or (principal.org_id, principal.user_id) != (auth["org"], auth["person"])):
        raise PermissionError
    roles = roles_for_user(auth["org"], auth["person"])
    person = directory.person(auth["org"], auth["person"])
    if (not roles or roles != auth["roles"] or (person and not person.active)
            or offboarding.disabled(auth["org"], auth["person"])
            or not provisioning.allowed(auth["org"], auth["person"], int(time.time()))):
        raise PermissionError
    require_job_identity(auth, auth["org"])
    fabric_refresh.require_reader(principal, auth["conn_id"])


def require_controller(room, request):
    """Recheck the signed controller independently of the original page load."""
    principal = get_principal(request)
    try:
        if not principal or room.who != "user:" + principal.user_id or room.org != principal.org_id:
            raise PermissionError
        auth = runner.authority(room.connection)
        with runner._acting(auth):
            member_access(auth, principal)
    except Exception as exc:
        raise HTTPException(403, "Cannot verify the watch owner's current access.") from exc


def _probe(loc, body, workspace, who):
    """Resolve one member without inheriting the other member's request context."""
    from pramanyx.evals.schedule_access import acting
    from pramanyx.routers.record import channel_session

    room = loc[0]
    with acting((room.org, workspace, who, "")):
        auth = runner.authority(room.connection)
        with runner._acting(auth) as principal:
            member_access(auth, principal)
            request = Request({"type": "http", "headers": [], "state": {"principal": principal}})
            team = channel_session(room.connection, request, Response())[2]
            thread = watch.Thread(team=True, agent=body.agent, source=body.source, audience=team.audience)
            candidate = watch.locate(room.connection, thread, request)
            if (candidate[0].who != who or candidate[0].scope != room.scope or candidate[5:] != loc[5:]
                    or candidate[2:4] != loc[2:4]):
                raise PermissionError
            return dict(auth=auth, person=candidate[4], thread=thread.model_dump())


def _validated(loc, request, body, state, config, recipient):
    room, _, _, agent, person, owner, key = loc
    principal = get_principal(request)
    if (not body.team or not principal or principal.profile_groups
            or room.who != "user:" + principal.user_id or principal.org_id != room.org
            or not recipient.startswith("user:") or recipient == state["owner"]
            or state["head"]["binding"]["agent_revision"] != agent["revision"]
            or config["grant"] != [owner, key, watch.TOKEN, state["generation"]]):
        raise PermissionError
    workspace = current_workspace_id()
    previous, future = (Context().run(_probe, loc, body, workspace, who)
                        for who in (state["owner"], recipient))
    if any(config[k] != v for k, v in previous.items()):
        raise PermissionError
    # Only the accepting member's own authenticated request may replace the grant.
    caller = future if body.action == "accept_handoff" else previous
    if (caller["auth"] != runner.authority(room.connection) or caller["person"] != person
            or caller["thread"]["audience"] != body.audience):
        raise PermissionError
    return future


def change(loc, request, body, events, state):
    room, _, _, _, _, owner, key = loc
    offer = state["offer"]
    accepting = body.action == "accept_handoff"
    watch.require(body.team and get_principal(request), "Handoffs require a signed-in channel member.", 403)
    if body.action == "offer_handoff":
        watch.require(not offer, "Cancel the existing handoff first.")
        recipient = body.recipient
    else:
        watch.require(offer and offer["revision"] == body.offer_revision, "Reopen the current handoff.")
        recipient = offer["recipient"]
    watch.require(room.who == (recipient if accepting else state["owner"]), "You cannot change this handoff.", 403)
    generation = state["generation"]
    with fabric.journal() as db:
        row = db.execute("""SELECT config FROM fabric_refresh
                            WHERE owner=? AND object_id=? AND token=? AND generation=? AND due IS NOT NULL""",
                         (owner, key, watch.TOKEN, generation)).fetchone()
    watch.require(row and is_encrypted(row[0]), "Reopen an active watch before changing control.")
    try:
        original = json.loads(decrypt_secret(row[0]))
        config = dict(original)
        if body.action == "cancel_handoff":
            config.pop("offer", None)
            event = dict(kind="Handoff cancelled", offer_revision=offer["revision"], recipient=recipient)
        else:
            future = _validated(loc, request, body, state, original, recipient)
            if accepting:
                if config["offer"] != source_fingerprint([offer["revision"], future]):
                    raise PermissionError
                event = dict(kind="Handoff accepted", offer_revision=offer["revision"], from_owner=state["owner"])
                config = dict(**future, grant=[owner, key, watch.TOKEN, len(events) + 1])
            else:
                event = dict(kind="Handoff offered", recipient=recipient)
                config["offer"] = source_fingerprint([len(events) + 1, future])
    except Exception as exc:
        raise HTTPException(403, "Cannot verify both members' current access to this watch.") from exc
    sealed = encrypt_secret(json.dumps(config))
    watch.require(is_encrypted(sealed), "Cannot seal the watch.", 503)
    watch.check_access(room.connection, body, request, loc)
    with fabric.journal() as db:
        updated = fabric.insert(db, owner, key, events, event, room.who)
        changed = db.execute("""UPDATE fabric_refresh SET config=?, generation=?
                                WHERE owner=? AND object_id=? AND token=? AND generation=?
                                  AND config=? AND due IS NOT NULL""",
                             (sealed, config["grant"][-1], owner, key, watch.TOKEN, generation, row[0]))
        watch.require(changed.rowcount == 1, "The watch changed. Reopen before continuing.")
        # The directory or workspace can change while the offer is being
        # verified. A denial here rolls back the event and the grant together.
        if body.action == "cancel_handoff":
            require_controller(room, request)
        else:
            try:
                if _validated(loc, request, body, state, original, recipient) != future:
                    raise PermissionError
            except Exception as exc:
                raise HTTPException(403, "Cannot verify both members' current access to this watch.") from exc
    return updated
