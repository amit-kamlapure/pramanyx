"""Live workspace checks for scheduled reports, including workers with no request."""
from __future__ import annotations

from pramanyx.briefing.models import BriefSubscription
from pramanyx.notifications.delivery_access import Held
from pramanyx.org.context import current_org_id, current_user_id
from pramanyx.security import authz, service_principals
from pramanyx.workspace.context import current_workspace_id


def _people(sub: BriefSubscription) -> set[str]:
    from pramanyx.kernel.jobs import current_job_id
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.rbac import groups

    # Clock jobs have no person. scheduled_by records authorship, never delegation.
    people = {current_user_id()}
    job = current_job_id()
    if job:
        auth = Ledger.default().job_get(job).get("auth") or {}
        if auth.get("org") and auth["org"] != current_org_id():
            raise Held("The job cannot access this workspace.")
        people.add(auth.get("person") or "")
    if sub.content == "briefing":
        people.add((sub.approval_record or {}).get("owner_id") or "")
    if sub.reader.startswith("user:"):
        people.add(sub.reader.removeprefix("user:"))
    elif sub.reader.startswith("group:"):
        members = groups.list_members(current_org_id(), sub.reader.removeprefix("group:"))
        people.update(m.removeprefix("user:") for m in members if m.startswith("user:"))
    return people - {""}


def require_workspace(sub: BriefSubscription, *, recipient: str = "") -> None:
    """Repeat at calculation and each handoff. A surviving effective grant suffices."""
    if not authz.require_identity_enabled():
        return
    from pramanyx.metastore.sync import accessible_catalog_ids
    from pramanyx.workspace.catalog_access import Reader

    ws = sub.workspace_id
    if not ws:
        raise Held("The saved workspace is unknown. Recreate the schedule in the intended workspace.")
    if current_workspace_id() and current_workspace_id() != ws:
        raise Held("The schedule belongs to a different workspace.")
    try:
        people = _people(sub)
        if recipient:
            people.add(recipient)
        for person in people:
            principal = authz.Principal(user_id=person, org_id=current_org_id())
            service = service_principals.is_service(principal)
            reader = Reader(principal, service=service, agent=service)
            if not reader.permits(ws):
                raise Held("A required workspace read grant is missing. Nothing was sent.")
            if service:
                from pramanyx.briefing.workspace import connections
                ids = set(connections(ws)) if sub.workspace_wide else {sub.conn_id}
                if reader.restrict(ids) != ids:
                    raise Held("The job cannot read the scheduled workspace sources.")
        if not sub.workspace_wide and (
            sub.conn_id not in (accessible_catalog_ids(ws) or set())
            or sub.conn_id not in (authz.org_visible_conn_ids() or set())
        ):
            raise Held("The source is unavailable in the saved workspace.")
    except Held:
        raise
    except Exception as exc:
        raise Held("Cannot verify workspace access. Nothing was sent.") from exc
