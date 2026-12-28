"""The two reads of dashboard delivery authority. Never reuse a rendered attachment on retry."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from pramanyx.briefing.models import BriefSubscription
from pramanyx.dashboards import sharing, versions
from pramanyx.org import context
from pramanyx.security import authz
from pramanyx.workspace.context import workspace_scope


class Held(ValueError):
    """The message has not left the process."""


@contextmanager
def reading_as(person: str, workspace: str) -> Iterator[None]:
    """Bind both the SQL and object-policy reader. Keep all SQL checks enabled."""
    from pramanyx.ontology import security

    actor = context.set_actor(person)
    user = context.set_user_id(person if authz.require_identity_enabled() else "")
    agent = security.set_acting_agent("")
    try:
        with workspace_scope(workspace or None), security.previewing(""):
            yield
    finally:
        security.reset_acting_agent(agent)
        context.reset_user_id(user)
        context.reset_actor(actor)


def _rights(person: str, *, submitter: bool) -> tuple:
    from pramanyx.db.connection import result_cache_tenancy
    from pramanyx.identity import provisioning
    from pramanyx.rbac.groups import groups_of
    from pramanyx.rbac.permissions import Permission
    from pramanyx.rbac.resolver import default_role
    from pramanyx.rbac.roles import role_permissions
    from pramanyx.rbac.store import roles_for_user

    org = context.current_org_id()
    membership = ""
    roles = []
    if authz.require_identity_enabled():
        if not person or person == "default":
            raise Held("The subscription needs an identified reader.")
        if provisioning.managed():
            membership = provisioning.job_membership(org, person)
        # Read directly so a role-store outage cannot silently substitute the default.
        roles = sorted(roles_for_user(org, person) or [default_role()])
        needs = {Permission.RESOURCE_READ}
        if submitter:
            needs.update((Permission.RESOURCE_WRITE, Permission.RESOURCE_EXPORT))
        if not needs.issubset(set().union(*(role_permissions(r) for r in roles))):
            raise Held(
                "The subscriber or recipient no longer has the required dashboard permissions."
            )
    return (
        membership,
        tuple(roles),
        tuple(groups_of(org, f"user:{person}")),
        result_cache_tenancy(),
    )


@dataclass(frozen=True)
class Access:
    org: str
    publication_owner: str
    submitter: str
    runner: str
    audience: str
    source: str
    workspace: str
    version: int
    signed: bool
    permissions: tuple

    def record(self) -> dict:
        # No credentials, SQL, recipient data values or policy expressions in audit events.
        return {
            "org": self.org,
            "publication_owner": self.publication_owner,
            "submitter": self.submitter,
            "runner": self.runner,
            "audience": self.audience,
            "source": self.source,
            "workspace": self.workspace,
            "published_version": self.version,
            "identity": "signed in" if self.signed else "local operator",
        }


def capture(sub: BriefSubscription, *, preview: bool = False) -> tuple[Access, dict]:
    from pramanyx.briefing import delivery_access
    from pramanyx.dashboards.subscribe import check_recipient
    from pramanyx.metastore.sync import require_visible

    signed = authz.require_identity_enabled()
    subscriber = sub.reader.removeprefix("user:") or sub.dashboard_owner
    audience = sub.email_to.strip() or sub.channel or sub.trigger_id
    runner = (subscriber if preview else audience) if signed else authz.local_operator()
    submitter = subscriber if signed else runner
    try:
        if signed and (not sub.reader.startswith("user:") or not sub.email_to.strip()):
            raise Held(
                "Signed dashboard delivery requires an individual subscriber and email recipient."
            )
        # Check the actual job/caller before binding the report's SQL reader.
        delivery_access.require_workspace(sub, recipient=runner)
        with reading_as(submitter, sub.workspace_id):
            require_visible(sub.conn_id)
            visible = authz.org_visible_conn_ids()
            if visible is not None and sub.conn_id not in visible:
                raise Held("The data source is unavailable in this organization.")
            writer = _rights(submitter, submitter=True)
            got = sharing.read_shared(
                sub.conn_id, sub.dashboard_owner, sub.dashboard, reader=subscriber
            )
            kept = got["cockpit"]
            owner = kept.get("publication_owner") or versions.publication_owner(
                sub.dashboard_owner, kept.get("published_by") or ""
            )
            if not owner:
                raise Held("The published dashboard has no named owner.")
        with reading_as(runner, sub.workspace_id):
            check_recipient(
                sub.conn_id, sub.dashboard_owner, sub.dashboard, sub.email_to
            )
            reader = _rights(runner, submitter=False)
        return Access(
            context.current_org_id(),
            owner,
            # Local workers run under their own account. Never treat that as proof of who scheduled it.
            submitter if signed else sub.scheduled_by or "unrecorded",
            runner,
            audience,
            sub.conn_id,
            sub.workspace_id,
            int(kept["version"]),
            signed,
            (writer, reader),
        ), kept
    except delivery_access.Held as exc:
        raise Held(str(exc)) from exc
    except sharing.Refused as exc:
        raise Held(str(exc)) from exc
    except Held:
        raise
    except Exception as exc:
        raise Held(
            "Cannot confirm current dashboard, source or account access. Nothing was sent."
        ) from exc


def recheck(
    sub: BriefSubscription, before: Access, *, scheduled: bool, preview: bool = False
) -> Access:
    from pramanyx.briefing.store import review_row
    from pramanyx.govern.departure import job_authority_holds_delivery

    try:
        if scheduled:
            row = review_row(sub.id)
            live = BriefSubscription(**row) if row else None
            if live is None or not live.enabled:
                raise Held("The subscription was removed or paused before delivery.")
            exclude = {
                "last_status",
                "last_error",
                "last_sent_at",
                "delivered",
                "updated_at",
                "last_delivery",
            }
            if live.model_dump(exclude=exclude) != sub.model_dump(exclude=exclude):
                raise Held(
                    "The subscription changed before delivery. A new calculation is required."
                )
        after, _ = capture(sub, preview=preview)
        if before != after:
            raise Held(
                "The published version or access changed during calculation. A new calculation is required."
            )
        if not preview and job_authority_holds_delivery(after.org):
            raise Held("The job no longer has permission to send this dashboard.")
        return after
    except Held:
        raise
    except Exception as exc:
        raise Held(
            "Delivery permissions could not be verified. Nothing was sent."
        ) from exc
