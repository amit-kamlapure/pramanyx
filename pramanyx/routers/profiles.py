"""Organization-managed profiles and self-service preferences, scoped by authenticated identity."""
from __future__ import annotations

import json
from contextlib import closing
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from pramanyx.org.context import current_org_id
from pramanyx.rbac import groups, store
from pramanyx.rbac.permissions import Permission
from pramanyx.rbac.profiles import ADMIN, TEMPLATES, TOOLS, Profile, change, database, load_profiles
from pramanyx.rbac.resolver import permissions_for, resolve_roles
from pramanyx.security.authz import caller, get_principal
from pramanyx.workspace.context import current_workspace_id
from pramanyx.workspace.store import ensure_default_workspace, get_workspace, list_workspaces

router = APIRouter(prefix="/profiles", tags=["profiles"])


def _identity(request):
    principal = get_principal(request)
    return current_org_id(), principal.user_id if principal else caller(), principal


def _workspace(key):
    key = key or current_workspace_id()
    if key:
        if not get_workspace(key):
            raise HTTPException(404, "Workspace unavailable.")
        return key
    ensure_default_workspace()
    return next(w.id for w in list_workspaces() if w.is_default)


def _reader_workspace(request: Request, requested: str) -> str:
    """A profile refresh also checks access for an already open browser tab."""
    from pramanyx.workspace.catalog_access import reader_for

    reader = reader_for(request)
    current = current_workspace_id()
    selected = requested or current
    if reader and ((requested and current and requested != current)
                   or len(request.query_params.getlist("workspace")) > 1
                   or len(request.headers.getlist("x-pramanyx-workspace")) > 1
                   or not reader.permits(selected)):
        raise HTTPException(403, detail={"code": "workspace_access_required"},
                            headers={"Cache-Control": "private, no-store"})
    return _workspace(selected)


def _eligible(records, user, memberships, workspace, principal, perms):
    candidates = []
    for row in records.values():
        p = row["published"]
        if not p or row["retired"] or (p.workspace and p.workspace != workspace):
            continue
        rank = (4 if user in p.users else 3 if memberships.intersection(p.groups)
                else (2 if p.workspace else 1) if p.is_default else 0)
        if rank:
            candidates.append((-rank, -p.priority, -int(bool(p.workspace)), p.id))
    if candidates:
        # Assignment, priority, workspace specificity, then stable profile ID.
        return min(candidates)[3]
    if Permission.ADMIN_MANAGE_ORG in perms:
        starters = ("all", "admin", "analyst", "business")
    elif not principal or Permission.RESOURCE_WRITE in perms:
        starters = ("analyst", "business")
    else:
        starters = ("business",)
    for key in starters:
        profile = records[key]["published"]
        if (profile and not records[key]["retired"] and not profile.workspace
                and not profile.users and not profile.groups):
            return key
    return None


def _resolve(request, workspace, db):
    org, user, principal = _identity(request)
    records = load_profiles(db, org)
    perms = permissions_for(principal)
    memberships = set(groups.groups_of(org, "user:" + user)) | set(resolve_roles(principal))
    if principal and principal.profile_groups:
        # Verified group identifiers match local function groups only, never role names.
        memberships.update(g.id for g in groups.list_groups(org) if g.id in principal.profile_groups)
    key = _eligible(records, user, memberships, workspace, principal, perms)
    if key is None:
        key = "safe"
        # Even a misconfigured tenant retains Home, Inbox and Settings for recovery.
        from pramanyx.rbac.profiles import template
        records[key] = {"published": template(key, "Home", {"home", "inbox"})}
    allowed = TOOLS if Permission.ADMIN_MANAGE_ORG in perms else TOOLS - ADMIN
    if Permission.RESOURCE_READ not in perms:
        allowed = {"home", "inbox"}
    base = records[key]["published"].for_reader(allowed)
    # Ignore the old profile picker (pid='') and read only the assigned profile's pins.
    row = db.execute(
        "SELECT config FROM navigation_preferences WHERE org=? AND workspace=? AND actor=? AND pid=?",
        (org, workspace, user, key)).fetchone()
    profile = base.with_personal_pins(Profile.model_validate_json(row["config"])) if row else base
    return dict(base=base, profile=profile, choices=[{"id": key, "name": base.name}],
                canManage=Permission.ADMIN_MANAGE_PROFILES in perms,
                canDeclareDomains=Permission.ADMIN_MANAGE_ORG in perms,
                canAnalyze=Permission.ANALYSIS_RUN in perms,
                canWrite=Permission.RESOURCE_WRITE in perms,
                canConnect=Permission.CONNECTION_CREATE in perms,
                actor=user, org=org, workspace=workspace, selected=True, signedIn=bool(principal))


def resolved_profile(request: Request, workspace: str = ""):
    """Read the assigned profile with its effective permissions and workspace pins."""
    with closing(database()) as db:
        return _resolve(request, _workspace(workspace), db)


def allowed_tools(request: Request, workspace: str = "", *, navigation: bool = False) -> set[str]:
    with closing(database()) as db:
        state = _resolve(request, _workspace(workspace), db)
        tools = state["profile"].visible() | {"settings"}
        # Discover's private conversational lookup is a chat surface. The
        # read-only history page remains available through the effective layout.
        if not navigation and not state["canAnalyze"]:
            tools.discard("conversations")
        return tools


@router.get("/me")
def effective(request: Request, response: Response, workspace: str = ""):
    response.headers["Cache-Control"] = "private, no-store"
    with closing(database()) as db:
        state = _resolve(request, _reader_workspace(request, workspace), db)
    from pramanyx.rbac.directory import people
    # Only the signed-in person's private view uses reporting lines. Never write
    # directory identities into a shared edition, saved role or model context.
    user = state["actor"].removeprefix("user:").casefold()
    if user and "@" in user and state["signedIn"]:
        roster = people(state["org"])
        me = next((person for person in roster if person.email.casefold() == user), None)
        if me:
            state["reporting"] = dict(title=me.title, team=me.team, manager=me.manager,
                                      reports=[person.email for person in roster if person.manager.casefold() == user])
    return state


class Preference(BaseModel):
    workspace: str = ""
    action: Literal["choose", "customize", "reset", "visit"]
    key: str = ""
    value: Profile | None = None
    tool: str = ""


@router.post("/preferences")
def preferences(body: Preference, request: Request):
    org, user, _ = _identity(request)
    workspace = _reader_workspace(request, body.workspace)
    with closing(database()) as db:
        state = _resolve(request, workspace, db)
        base = state["base"]
        if body.action == "visit":
            if body.key != base.id or body.tool not in state["profile"].visible():
                raise HTTPException(403, "Tool unavailable.")
            db.execute("""INSERT INTO navigation_usage(org,workspace,pid,tool,visits) VALUES(?,?,?,?,1)
                        ON CONFLICT(org,workspace,pid,tool) DO UPDATE SET visits=navigation_usage.visits+1""",
                       (org, workspace, base.id, body.tool))
        elif body.action == "choose":
            # Older clients may acknowledge the active profile but cannot switch it.
            if body.key != base.id:
                raise HTTPException(403, "Navigation is assigned automatically.")
        else:
            if base.mode == "locked" or not body.value or body.value.id != base.id:
                raise HTTPException(403, "Profile unavailable for pin changes.")
            if base.revision != body.value.revision:
                raise HTTPException(409, "Your profile changed. Reload before saving.")
            if body.action == "customize" and (
                body.value.sections != base.sections or body.value.hidden or body.value.labels
            ):
                raise HTTPException(422, "Only Home pins can be customized.")
            key = base.id
            config = (base if body.action == "reset" else base.with_personal_pins(body.value)).model_dump_json()
            db.execute("""INSERT INTO navigation_preferences(org,workspace,actor,pid,config) VALUES(?,?,?,?,?)
                        ON CONFLICT(org,workspace,actor,pid) DO UPDATE SET config=excluded.config""",
                       (org, workspace, user, key, config))
        db.commit()
    if body.action == "visit":
        # Only the validated, committed navigation_usage increment qualifies.
        request.state.navigation_visit_only = True
    return {"ok": True}


class Manage(BaseModel):
    workspace: str = ""
    action: Literal["list", "preview", "save", "publish", "rollback", "retire"]
    value: Profile | None = None
    version: int | None = Field(default=None, ge=0)


@router.post("/manage")
def manage(body: Manage, request: Request):
    org, user, principal = _identity(request)
    if Permission.ADMIN_MANAGE_PROFILES not in permissions_for(principal):
        raise HTTPException(403, "Profile administration permission required.")
    workspace = _workspace(body.workspace)
    group_names = {g.id: g.name for g in groups.list_groups(org)}
    from pramanyx.rbac.roles import BUILTIN_ROLES
    group_names.update({k: role.label for k, role in BUILTIN_ROLES.items()})
    people = {user}
    roster = {}
    for a in store.list_assignments(org):
        people.add(a.user_id)
        roster.setdefault(a.role, set()).add(a.user_id)
    for role in resolve_roles(principal):
        roster.setdefault(role, set()).add(user)
    for g in group_names.keys() - BUILTIN_ROLES.keys():
        roster[g] = {p[5:] for p in groups.list_members(org, g) if p.startswith("user:")}
        people.update(roster[g])
    with closing(database()) as db:
        records = load_profiles(db, org)
        saved, impact = None, None
        if body.action != "list":
            value = body.value
            if value is None:
                raise HTTPException(422, "Choose a profile.")
            row = records.get(value.id)
            if (value.id and not row) or value.revision != (row["revision"] if row else 0):
                raise HTTPException(409, "Profile changed. Reload before editing.")
            previous = row["published"] if row else None
            if body.action == "retire" and (not row or value.id in TEMPLATES):
                raise HTTPException(422, "Starter profiles cannot be retired.")
            if body.action == "rollback":
                version = db.execute("""SELECT snapshot FROM navigation_history
                    WHERE org=? AND pid=? AND revision=? AND operation IN ('publish','rollback')""",
                    (org, value.id, body.version)).fetchone()
                if not version:
                    raise HTTPException(404, "Published version unavailable.")
                value = Profile.model_validate_json(version["snapshot"]).model_copy(update={"revision": value.revision})
            if body.action != "retire":
                value.validate_layout()
                if value.workspace:
                    _workspace(value.workspace)
                if value.briefing_group and value.briefing_group not in group_names.keys() - BUILTIN_ROLES.keys():
                    raise HTTPException(422, "Select a current function group for Briefing.")
                if set(value.groups) - group_names.keys():
                    raise HTTPException(422, "Remove unavailable groups.")
            if body.action == "preview":
                old = previous.items() if previous else set()
                affected = set()
                for p in [previous, value]:
                    if p:
                        affected.update(p.users)
                        if p.is_default or p.id in TEMPLATES:
                            affected.update(people)
                        for g in p.groups:
                            affected.update(roster.get(g, set()))
                warnings = []
                if value.is_default:
                    warnings.append("Applies to unassigned members, including future members.")
                    if any(p and p.id != value.id and p.is_default and p.workspace == value.workspace
                           for p in (r["published"] for r in records.values())):
                        warnings.append("Another default exists here. Only the highest priority default applies.")
                if value.items() & ADMIN:
                    warnings.append("Administrative tools still require permission.")
                if not (value.groups or value.users or value.is_default or value.id in TEMPLATES):
                    warnings.append("No audience assigned.")
                if previous:
                    warnings.append("Personal pins reset when this version goes live.")
                impact = dict(count=len(affected), added=sorted(value.items() - old),
                              removed=sorted(old - value.items()), warnings=warnings)
            else:
                saved = change(db, org, user, body.action, value, previous)
                records = load_profiles(db, org)
        history = [dict(id=r["pid"], revision=r["revision"], at=r["stamp"], actor=r["actor"],
                        action=r["operation"], value=json.loads(r["snapshot"])) for r in db.execute(
                            "SELECT * FROM navigation_history WHERE org=? ORDER BY stamp DESC,revision DESC",
                            (org,)).fetchall()]
        usage = {}
        for r in db.execute("SELECT * FROM navigation_usage WHERE org=? AND workspace=?", (org, workspace)).fetchall():
            usage.setdefault(r["pid"], {})[r["tool"]] = r["visits"]
        return dict(rows=list(records.values()), members=sorted(people), history=history,
                    groups=[{"id": k, "name": v, "function": k not in BUILTIN_ROLES} for k, v in group_names.items()],
                    usage=usage, saved=saved, impact=impact)
