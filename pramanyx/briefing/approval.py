"""One person's approval of a generated Briefing schedule, independent of the departure gate."""
from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from contextvars import ContextVar
from uuid import uuid4

from fastapi import HTTPException

from pramanyx.briefing import delivery_access, store
from pramanyx.briefing.models import BriefSubscription
from pramanyx.org.context import current_org_id
from pramanyx.rbac.permissions import Permission
from pramanyx.rbac.resolver import has_permission
from pramanyx.security import authz
from pramanyx.util.time import now_iso_z
from pramanyx.workspace.context import current_workspace_id

_FIELDS = ("owner_id", "assigned_by", "assigned_at", "approved_by", "approved_at")
# The cadence and display name do not change what is read or where it goes.
_MATERIAL = ("content", "conn_id", "workspace_id", "workspace_wide", "schema_name", "period",
             "subject", "reader", "trigger_id", "bot_id", "channel", "email_to", "supersedes")
_REVIEW = "The Briefing scope or audience changed. Review the schedule again."
_active: ContextVar[tuple[BriefSubscription, str] | None] = ContextVar("approved_brief_schedule", default=None)


class Held(ValueError):
    """The schedule cannot authorize this run."""


def _material(sub):
    return {key: getattr(sub, key) for key in _MATERIAL}


def _invalidate(record):
    appointment = {k: record[k] for k in ("owner_id", "assigned_at", "assigned_by") if k in record}
    return dict(appointment, revision=uuid4().hex, changed=bool(record.get("approved_by") or record.get("changed")))


def on_save(sub: BriefSubscription, previous: dict | None) -> None:
    """New schedules and material changes always require approval, even without a creator."""
    sub.approval_record = None
    if sub.content != "briefing":
        return
    old = BriefSubscription(**previous) if previous else None
    if old and _material(old) == _material(sub):
        sub.approval_record = old.approval_record
        return
    sub.approval_record = _invalidate((old.approval_record if old else None) or {})


def _person(user: str) -> bool:
    return (bool(user) and user.lower() not in {"default", "anonymous", "person", "local operator"}
            and ":" not in user and not any(c.isspace() or not c.isprintable() for c in user))


def _membership(user: str) -> str:
    from pramanyx.identity import provisioning
    from pramanyx.rbac import directory
    if provisioning.managed():
        return provisioning.job_membership(current_org_id(), user)
    person = directory.person(current_org_id(), user)
    if person and not person.active:
        raise PermissionError("Inactive account")
    return ""


def _actor(principal) -> str:
    if principal is None:
        if authz.require_identity_enabled():
            raise HTTPException(403, "Sign in as a person.")
        actor = authz.local_operator()
    else:
        if principal.org_id != current_org_id():
            raise HTTPException(403, "Select your own organisation.")
        actor = principal.user_id
    if not _person(actor):
        raise HTTPException(403, "Only a named person can do this.")
    try:
        _membership(actor)
    except PermissionError as exc:
        raise HTTPException(403, "An active account is required.") from exc
    except Exception as exc:
        raise HTTPException(409, "Cannot verify the active account.") from exc
    return actor


def _schedule(sub_id, principal):
    row = store.review_row(sub_id)
    if not row:
        raise HTTPException(404, "Subscription not found")
    sub = BriefSubscription(**row)
    if sub.content != "briefing":
        raise HTTPException(422, "Choose a generated Briefing schedule.")
    if sub.workspace_id and sub.workspace_id != current_workspace_id():
        raise HTTPException(404, "Subscription not found")
    authz.check_owner("connection", sub.conn_id, principal)
    return row, sub


def assign_owner(sub_id: str, owner_id: str, *, principal, expected_scope: str | None = None) -> BriefSubscription:
    actor = _actor(principal)
    if not has_permission(principal, Permission.ADMIN_MANAGE_ORG):
        raise HTTPException(403, "An organisation administrator must appoint the owner.")
    row, sub = _schedule(sub_id, principal)
    if expected_scope is not None and expected_scope != approval_status(sub)["scope"]:
        raise HTTPException(409, _REVIEW)
    owner = owner_id.strip()
    if not _person(owner) or (principal is None and owner != actor):
        raise HTTPException(422, "Choose a named human account in this organisation.")
    try:
        _membership(owner)
    except PermissionError as exc:
        raise HTTPException(422, "Choose an active account in this organisation.") from exc
    except Exception as exc:
        raise HTTPException(409, "Cannot verify the selected account.") from exc
    sub.approval_record = dict(owner_id=owner, assigned_by=actor, assigned_at=now_iso_z(), revision=uuid4().hex)
    return store.replace_reviewed(row, sub)


def _digest(value) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def _destination(sub, *, trigger=None, bot=None):
    if sub.bot_id:
        from pramanyx.slackbots.store import get_bot
        if bot is None:
            bot = get_bot(sub.bot_id)
        if bot is None or bot.id != sub.bot_id or not sub.channel:
            raise Held("The Slack destination is unavailable.")
        return [bot.id, bot.team_id, bot.slack_app_id, bot.bot_user_id, bot.workspace_id, bot.owner]
    if sub.trigger_id:
        from pramanyx.notifications.store import get_trigger
        if trigger is None:
            trigger = get_trigger(sub.trigger_id)
        if trigger is None or trigger.id != sub.trigger_id:
            raise Held("The delivery destination is unavailable.")
        # A trigger can be retargeted without changing its ID. Never store its secrets here.
        return [trigger.id, trigger.type, trigger.url, trigger.headers, trigger.channel,
                trigger.project, trigger.issue_type]
    if not sub.workspace_wide:
        raise Held("A delivery destination is required.")
    return []


def _scope(sub, *, destination=None) -> str:
    from pramanyx.briefing import guide, workspace
    from pramanyx.ontology.visibility import connection_exclusions
    from pramanyx.rbac import groups

    record = sub.approval_record or {}
    org = current_org_id()
    owner = record.get("owner_id")
    membership = _membership(owner) if owner else ""
    members = []
    if sub.reader.startswith("group:"):
        group = sub.reader.removeprefix("group:")
        if not groups.get_group(org, group):
            raise Held("The Briefing team is unavailable.")
        members = sorted(groups.list_members(org, group))
    sources = (workspace.sources_for(sub.workspace_id) if sub.workspace_wide else
               [workspace.Source(sub.conn_id, "", sub.schema_name or None)])
    scopes = []
    for source in sources:
        conn, schema = source.connection, source.schema
        definition, _ = guide.current(conn, schema)
        exclusions = {name: sorted(tables) for name, tables in connection_exclusions(conn).items()
                      if not schema or name == schema}
        remit = None
        if definition is not None:
            reader = definition.reader(sub.reader.removeprefix("group:"))
            remit = {
                "checks": [c.model_dump(exclude={"label", "why", "evidence"}) for c in definition.checks],
                "reader": reader.model_dump(exclude={"name"}) if reader else None,
                "comparisons": [c.exclude_from_last_year.model_dump() for c in definition.comparisons
                                if c.exclude_from_last_year],
            }
        scopes.append([conn, schema, source.tables, source.catalog_scope, exclusions, remit])
    if destination is None:
        destination = _destination(sub)
    return _digest([org, sub.id, record.get("revision"), owner, membership, _material(sub), members,
                    sorted(scopes, key=lambda s: (s[0], s[1] or "")), destination])


def legacy_without_creator(sub: BriefSubscription) -> bool:
    """Only creatorless pre-policy rows retain the exception until appointment or scope change."""
    if sub.content != "briefing" or not sub.id or sub.scheduled_by.strip():
        return False
    record = sub.approval_record
    return record is None or (set(record) == {"legacy_scope"} and bool(record["legacy_scope"]))


def approval_status(sub: BriefSubscription) -> dict:
    if sub.content != "briefing":
        return {}
    record = sub.approval_record or {}
    result = {k: record.get(k, "") for k in _FIELDS}
    try:
        scope = _scope(sub)
    except Exception:
        # A missing source or account must never make an old signature valid.
        scope = ""
    state = "unassigned"
    if legacy_without_creator(sub):
        state = "legacy" if record.get("legacy_scope", scope) == scope else "reapproval_required"
    elif result["owner_id"]:
        if scope and result["approved_by"] == result["owner_id"] and record.get("approved_scope") == scope:
            state = "approved"
        elif result["approved_by"] or record.get("changed"):
            state = "reapproval_required"
        else:
            state = "pending"
    if state != "approved":
        result.update(approved_by="", approved_at="")
    return dict(result, state=state, scope=scope)


def approve_schedule(sub_id: str, *, principal, expected_scope: str) -> BriefSubscription:
    actor = _actor(principal)
    row, sub = _schedule(sub_id, principal)
    record = sub.approval_record or {}
    if record.get("owner_id") != actor:
        raise HTTPException(403, "Only the appointed owner can approve this schedule.")
    status = approval_status(sub)
    if not expected_scope or status["scope"] != expected_scope:
        raise HTTPException(409, _REVIEW)
    if status["state"] == "approved":
        return sub
    sub.approval_record = dict(record, approved_by=actor, approved_at=now_iso_z(),
                               approved_scope=expected_scope, changed=False)
    return store.replace_reviewed(row, sub)


def _verified(sub, *, trigger=None, bot=None) -> tuple[BriefSubscription, str]:
    """Always authorize from storage, including manual sends and stale worker copies."""
    try:
        row = store.review_row(sub.id)
        if not row:
            raise Held("The Briefing schedule was removed.")
        live = BriefSubscription(**row)
        if not live.enabled or _material(live) != _material(sub):
            raise Held("The Briefing schedule was paused or changed.")
        record = live.approval_record
        legacy = legacy_without_creator(live)
        if not legacy:
            if not record or not record.get("owner_id"):
                raise Held("An administrator must appoint a Briefing owner before publication.")
            if record.get("approved_by") != record["owner_id"] or not record.get("approved_scope"):
                raise Held("The appointed owner must approve this Briefing schedule before publication.")
        delivery_access.require_workspace(live)
        destination = _destination(live)
        scope = _scope(live, destination=destination)
        if record is None:
            # A genuine pre-policy row. Pin the first observed scope without inventing an approver.
            live.approval_record = {"legacy_scope": scope}
            store.replace_reviewed(row, live)
        elif scope != record.get("legacy_scope" if legacy else "approved_scope"):
            # Reversing an observed change cannot revive an earlier approval.
            live.approval_record = _invalidate(record)
            store.replace_reviewed(row, live)
            raise Held(_REVIEW)
        if trigger is not None or bot is not None:
            if destination != _destination(live, trigger=trigger, bot=bot) or destination != _destination(live):
                raise Held(_REVIEW)
        if record is not None and store.review_row(sub.id) != row:
            raise Held(_REVIEW)
        # Catalog enumeration during scope review can outlast a grant, even
        # inside the final transport callback.
        delivery_access.require_workspace(live)
        return live, scope
    except delivery_access.Held as exc:
        raise Held(str(exc)) from exc
    except Held:
        raise
    except Exception as exc:
        raise Held("Cannot verify the Briefing owner, source or destination. Nothing was sent.") from exc


@contextmanager
def scheduled(sub, *, stored: bool, trigger):
    if not stored and not sub.id:
        # A standalone in-app build has no schedule. It cannot authorize a transport.
        yield
        return
    live, scope = _verified(sub, trigger=trigger)
    from pramanyx.workspace.context import workspace_scope
    workspace = live.workspace_id if authz.require_identity_enabled() else current_workspace_id()
    with workspace_scope(workspace):
        token = _active.set((live, scope))
        try:
            yield
        finally:
            _active.reset(token)


def recheck(*, transport: BriefSubscription | None = None, trigger=None, bot=None):
    run = _active.get()
    if run is None:
        if transport:
            raise Held("Save and approve a Briefing schedule before sending.")
        return
    original, expected = run
    if transport and (transport.id != original.id or _material(transport) != _material(original)):
        raise Held(_REVIEW)
    _, actual = _verified(original, trigger=trigger, bot=bot)
    if actual != expected:
        raise Held(_REVIEW)


def publication() -> dict:
    """Schedule approval is separate from sign-off on an individual edition."""
    run = _active.get()
    if not run:
        return {}
    sub, scope = run
    record = sub.approval_record or {}
    if not record.get("approved_by"):
        return {}
    return {"publication_owner": record["owner_id"], "schedule_approved_by": record["approved_by"],
            "schedule_approved_at": record["approved_at"], "schedule_scope": scope, "subscription_id": sub.id}


def retain_workspace_issue(issue_id: str, parts: list) -> None:
    """Keep run attribution even when unchanged figures reuse an older edition.

    This is a private record of an in-app update. It grants no access and
    makes no claim about transport. Never copy a report or its audience.
    """
    run = _active.get()
    if not run:
        return
    sub, scope = run
    if not sub.workspace_wide:
        return
    try:
        from pramanyx.kernel.ledger import Ledger

        stamp = publication()
        record = dict(workspace_id=sub.workspace_id, subscription_id=sub.id, updated_at=now_iso_z(),
                      scheduled_by=sub.scheduled_by or None, schedule_scope=scope,
                      publication_owner=stamp.get("publication_owner"),
                      schedule_approved_by=stamp.get("schedule_approved_by"),
                      schedule_approved_at=stamp.get("schedule_approved_at"),
                      versions=[entry["version"].get("artifact_id") or None for _, _, entry in parts])
        if not Ledger.default().kv_put_if_absent(
                "workspace_briefing_issues:" + current_org_id(), issue_id, record):
            raise ValueError("Duplicate workspace issue")
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "The workspace issue was saved but its separate attribution could not be retained.",
                 counter="briefing.workspace.issue_attribution")
