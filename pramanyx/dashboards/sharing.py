"""A dashboard published to a group or a role (the canvas, docs/COCKPIT_CANVAS_2026-10-08.md, B5).

A dashboard is a person's own. Publishing it makes its current version readable by the members of a
group or the holders of a role, under the publisher's name, with the same record a kept version
has: publishing is a version, and so is unpublishing. A reader reads it as it stands — the period
their own choice, a card they may not read standing and saying so — and may start a dashboard of
their own from it, which copies the publisher's own cards into theirs and keeps the spec as the
first version of a new dashboard, with the notes' stamps carried as the publisher's.

**Who may publish where** (the user's call, 2026-10-08): any member, to a group they belong to; a
role needs the role itself, or the permission that administers roles. Who may READ is the same
list from the other side: a dashboard reaches a person through a group they are in or a role they
hold. With identity off there is one operator, who is every group's nobody and the owner role.

**What a reader reads** (Arc ED, ED-4): who a dashboard reaches is its newest version's audience, and what they read is
the version last published (:func:`versions.published`) — a keep since then is the owner's draft until they publish
it.
"""
from __future__ import annotations

import copy
import uuid
from typing import Any, Optional

from pramanyx.dashboards.home import NOBODY_IN_PARTICULAR, Home, new_id

GROUP = "group"
ROLE = "role"
KINDS = (GROUP, ROLE)


class Refused(Exception):
    """Why a dashboard is not published, read or copied, in a sentence a person can act on."""


def _org() -> str:
    from pramanyx.org.context import current_org_id
    return current_org_id() or "default"


def _principal(user_id: str):
    """The principal the RBAC resolver reads roles for: none where identity is off."""
    if not user_id or user_id == NOBODY_IN_PARTICULAR:
        return None
    from pramanyx.security.authz import Principal
    return Principal(user_id=user_id, org_id=_org())


def audience_of(user_id: str) -> dict:
    """The groups this person belongs to and the roles they hold — what a published dashboard
    reaches them through, and what they may publish to."""
    from pramanyx.metastore.models import user_principal
    from pramanyx.rbac.groups import get_group, groups_of
    from pramanyx.rbac.resolver import resolve_roles
    from pramanyx.rbac.roles import BUILTIN_ROLES
    org = _org()
    groups = []
    if user_id and user_id != NOBODY_IN_PARTICULAR:
        for gid in groups_of(org, user_principal(user_id)):
            g = get_group(org, gid)
            groups.append({"kind": GROUP, "id": gid, "name": (g.name if g else gid)})
    roles = [{"kind": ROLE, "id": r, "name": BUILTIN_ROLES[r].label if r in BUILTIN_ROLES else r}
             for r in resolve_roles(_principal(user_id))]
    return {"groups": groups, "roles": roles}


def reader_access(user_id: str) -> dict:
    """Identify a read across requests without publishing role lists or row filters."""
    import hashlib
    import json

    from pramanyx.db.connection import result_cache_tenancy
    from pramanyx.security.authz import local_operator, require_identity_enabled
    from pramanyx.workspace.context import current_workspace_id

    signed = require_identity_enabled()
    if signed and (not user_id or user_id == NOBODY_IN_PARTICULAR):
        raise Refused("Sign in to read this dashboard.")
    reader = user_id if signed else local_operator()
    parties = audience_of(user_id)
    scope = [_org(), current_workspace_id(), signed, reader, result_cache_tenancy(),
             sorted((p["kind"], p["id"]) for ps in parties.values() for p in ps)]
    return {"reader": reader, "scope": hashlib.sha256(json.dumps(scope).encode()).hexdigest()}


def _said(items: list[dict]) -> str:
    return ", ".join(f'"{i["name"]}"' for i in items) or "nothing"


def may_publish_to(user_id: str, target: Any) -> tuple[Optional[dict], str]:
    """The target as it is kept — ``{"kind", "id", "name"}`` — or ``(None, why not)``. A target is
    named by its id or its name."""
    if not isinstance(target, dict):
        return None, "A dashboard is published to a group or a role, each as {kind, id or name}."
    kind = str(target.get("kind") or "")
    ident = str(target.get("id") or target.get("name") or "").strip()
    aud = audience_of(user_id)
    if kind == GROUP:
        hit = next((g for g in aud["groups"] if g["id"] == ident or g["name"].lower() == ident.lower()), None)
        if hit:
            return hit, ""
        from pramanyx.rbac.groups import get_group
        g = get_group(_org(), ident)
        return None, (f'You are not a member of the group "{g.name if g else ident}", so you cannot publish to it. '
                      f"You can publish to: {_said(aud['groups'])}.")
    if kind == ROLE:
        hit = next((r for r in aud["roles"] if r["id"] == ident or r["name"].lower() == ident.lower()), None)
        if hit:
            return hit, ""
        from pramanyx.rbac.permissions import Permission
        from pramanyx.rbac.resolver import has_permission
        from pramanyx.rbac.roles import BUILTIN_ROLES
        known = next((r for r in BUILTIN_ROLES if r == ident or BUILTIN_ROLES[r].label.lower() == ident.lower()), None)
        if known and has_permission(_principal(user_id), Permission.ADMIN_MANAGE_ROLES):
            return {"kind": ROLE, "id": known, "name": BUILTIN_ROLES[known].label}, ""
        if known is None:
            return None, f'There is no role "{ident}". The roles are: {", ".join(r.label for r in BUILTIN_ROLES.values())}.'
        return None, (f'Publishing to the role "{BUILTIN_ROLES[known].label}" needs that role, or admin.manage_roles. '
                      f"You hold: {_said(aud['roles'])}.")
    return None, f'A dashboard is published to a group or a role, not "{kind or "nothing"}".'


def reaches(published_to: Any, audience: dict) -> bool:
    mine = {(a["kind"], a["id"]) for a in audience.get("groups", []) + audience.get("roles", [])}
    return any(isinstance(t, dict) and (t.get("kind"), t.get("id")) in mine for t in (published_to or []))


def _owner_and_id(key: str, connection_id: str) -> tuple[str, str]:
    rest = key[len(f"cockpit:person:{connection_id}:"):]
    owner, _, cockpit_id = rest.rpartition(":")
    return owner, cockpit_id


def _link_available(read: dict, reader: str) -> bool:
    """Check the actual published page for this reader, including on open-app refreshes."""
    app = read.get("app")
    if not app:
        return True
    from pramanyx.apps.release import sheet_check

    # In a local installation the dashboard's "default" reader is the acting operator.
    actor = "" if reader == NOBODY_IN_PARTICULAR else f"user:{reader}"
    return not sheet_check(app["html"], actor=actor)["finding"]


def shared_with(connection_id: str, user_id: str) -> list[dict]:
    """The dashboards others on this connection have published to a group this person is in or a
    role they hold, as they stand now. The person's own are not listed: they are theirs."""
    from pramanyx.dashboards import versions
    from pramanyx.kernel.ledger import Ledger
    audience = audience_of(user_id)
    out = []
    for row in Ledger.default().artifacts_of_kind(versions.KIND, conn_id=connection_id, limit=1000):
        key = str(row.get("natural_key") or "")
        if not key.startswith(f"cockpit:person:{connection_id}:") or not versions.is_mine(row):
            continue
        payload = row["payload"]
        if payload.get("retired") or not payload.get("published_to") or not _has_body(payload):
            continue
        owner, dashboard_id = _owner_and_id(key, connection_id)
        if owner == user_id or not reaches(payload["published_to"], audience):
            continue
        read = versions.published(key)                  # Arc ED-4 — named by the version its readers read
        if read is None or not _has_body(read) or not _link_available(read, user_id):
            continue
        spec, number, at = read.get("spec"), read["version"], read["kept_at"]
        if spec:
            spec = without_hidden_pages(spec)
        title = ((read.get("app") or {}).get("title") or "") if read.get("kind") == versions.CUSTOM_APP \
            else versions.title_of(spec)
        out.append({"owner": owner, "cockpit_id": dashboard_id, "dashboard_id": dashboard_id, "title": title,
                    "kind": read.get("kind") or versions.DASHBOARD,
                    "version": number, "kept_at": at, "outline": versions.outline_of(spec),
                    "publication_owner": read["publication_owner"],
                    "published_by": payload.get("published_by") or "", "published_to": list(payload["published_to"])})
    return sorted(out, key=lambda c: (c["title"].lower(), c["owner"]))


def _has_body(payload: dict) -> bool:
    """Whether a version holds something to read: a dashboard's spec, or a custom app's page (Arc CA)."""
    return bool(payload.get("spec") or (payload.get("app") or {}).get("html") or
                (payload.get("kind") == "custom_app" and payload.get("app")))


def without_hidden_pages(spec: dict) -> dict:
    """A published dashboard as its readers are given it (v18): a page its author keeps from readers is not in what
    they receive, so nothing on it is drawn, run or copied. The spec given is not changed."""
    elements = spec.get("elements") or {}
    holders = [el for el in elements.values() if isinstance(el, dict) and el.get("type") == "Tabs"]
    hidden = {k for h in holders for k in h.get("children") or []
              if ((elements.get(k) or {}).get("props") or {}).get("hidden") is True}
    if not hidden:
        return spec
    out = copy.deepcopy(spec)
    gone: set[str] = set()

    def drop(key: str) -> None:
        if key in gone:
            return
        gone.add(key)
        for child in (out["elements"].get(key) or {}).get("children") or []:
            drop(child)
    for key in hidden:
        drop(key)
    out["elements"] = {k: v for k, v in out["elements"].items() if k not in gone}

    # A page's query definitions are stored outside its element tree. Keep
    # shared dependencies, including queries supplying a canvas value.
    def queries_in(items):
        return {el["props"]["query"] for el in items if el.get("type") == "QueryView"}

    hidden_queries = queries_in(elements[k] for k in gone if k in elements)
    visible = queries_in(out["elements"].values())
    for value in (out.get("values") or {}).values():
        source = value.get("from") or {}
        if source.get("by") == "query":
            visible.add(source.get("card"))
    for name in hidden_queries - visible:
        (out.get("queries") or {}).pop(name, None)
    for el in out["elements"].values():
        if isinstance(el, dict) and el.get("type") == "Tabs":
            el["children"] = [k for k in el.get("children") or [] if k not in gone]
    # a dashboard seeded to open on a hidden page opens on the first one left
    names = {(elements.get(k) or {}).get("props", {}).get("name") for k in hidden}
    if isinstance(out.get("state"), dict) and out["state"].get("tab") in names:
        first = next((el["children"][0] for el in out["elements"].values()
                      if isinstance(el, dict) and el.get("type") == "Tabs" and el.get("children")), None)
        if first:
            out["state"] = {**out["state"], "tab": out["elements"][first]["props"]["name"]}
    return out


def read_shared(connection_id: str, owner: str, dashboard_id: str, *, reader: str) -> dict:
    """A published dashboard as its readers read it, for a reader it reaches: ``{"home", "cockpit"}``. The
    owner reads their own through here too, as a reader would — the version last published, never their draft."""
    from pramanyx.dashboards import versions
    home = Home(connection_id, owner, dashboard_id)
    kept = versions.latest(home)
    if kept is None or kept["retired"] or not _has_body(kept):
        raise Refused("This app is not shared with you, or it was retired.")
    if owner != reader and not reaches(kept.get("published_to"), audience_of(reader)):
        raise Refused("This app is not shared with you.")
    # Owners can review history in the editor. A withdrawn release cannot feed a subscription.
    read = versions.published(home.key) if kept.get("published_to") else None
    if read is None or not _has_body(read):
        raise Refused("This App has no published version to read.")
    if not _link_available(read, reader):
        raise Refused("A linked sheet is unavailable. Ask the app owner to check the published link.")
    # Arc CA — a custom app is read as its page was published, tested; a dashboard without the pages kept from readers
    custom = read.get("kind") == versions.CUSTOM_APP
    if not custom:
        spec = without_hidden_pages(read["spec"])
        if spec is not read["spec"]:
            visible = {el["props"]["card"] for el in spec["elements"].values() if el.get("type") == "Card"}
            read = {**read, "spec": spec, "cards": [key for key in read["cards"] if key in visible]}
    return {"home": home, "cockpit": read}


def copy_for(connection_id: str, owner: str, dashboard_id: str, *, reader: str, approved_by: str) -> dict:
    """Start a dashboard of the reader's own from a published one: the publisher's own cards are
    copied into the reader's, the connection's shared cards are placed by their ids, and the spec
    is kept as the new dashboard's first version with the notes' stamps carried as they were.
    Returns ``{"kept": Kept, "cockpit_id", "title"}``; a refusal is in ``kept``."""
    from pramanyx.dashboards import cards as _cards
    from pramanyx.dashboards import versions
    from pramanyx.dashboards.propose import with_card_ids
    from pramanyx.cards.store import delete_card, upsert_card
    from pramanyx.kernel.errors import tolerate

    src = read_shared(connection_id, owner, dashboard_id, reader=reader)
    theirs: Home = src["home"]
    kept_src = src["cockpit"]
    if kept_src.get("kind") == versions.CUSTOM_APP:
        # Arc CA — a custom app is copied as its page: the reader's own, untested until they test it
        app = {k: v for k, v in (kept_src.get("app") or {}).items() if k in versions.APP_FIELDS and k != "test"}
        app_id = new_id(str(app.get("title") or dashboard_id))
        kept = versions.keep_app(Home(connection_id, reader, app_id), app, approved_by=approved_by,
                                 source=f"copied from {owner}'s {dashboard_id}")
        return {"kept": kept, "cockpit_id": app_id if kept.kept else "", "title": app.get("title") or dashboard_id}
    title = versions.title_of(kept_src["spec"]) or dashboard_id
    mine = Home(connection_id, reader, new_id(title))
    held = {c.id: c for c in _cards.cards_of(theirs)}
    spec = copy.deepcopy(kept_src["spec"])

    ids: dict[str, str] = {}
    made: list[str] = []
    try:
        for el in spec["elements"].values():
            if not isinstance(el, dict) or el.get("type") != "Card":
                continue
            old = str((el.get("props") or {}).get("card") or "")
            card = held.get(old)
            if card is None or card.scope != _cards.OWN or old in ids:
                continue                          # a shared card is placed by its id; one not held is refused below
            copied = upsert_card(_cards.for_reader(card).model_copy(update={
                "id": uuid.uuid4().hex[:8], "scope": _cards.OWN, "scope_ref": reader,
                "links": [*list(card.links or []), f"copied:{old}"],
            }))
            ids[old] = copied.id
            made.append(copied.id)
    except Exception as exc:
        for cid in made:
            try:
                delete_card(cid)
            except Exception as undo:
                tolerate(undo, f"a copied card ({cid}) could not be removed again", counter="cockpit.copy.undo")
        tolerate(exc, "a published dashboard could not be copied; what was made was removed", counter="cockpit.copy")
        return {"kept": versions.Kept(versions.FAILED, sentences=(f"The dashboard could not be copied: {exc}. Nothing was kept.",)),
                "cockpit_id": "", "title": title}

    kept = versions.keep(mine, with_card_ids(spec, ids), approved_by=approved_by,
                         source=f'started from "{title}", published by {kept_src.get("published_by") or owner} (version {kept_src["version"]})',
                         written_by_model=False, stamps_are_ours=True,
                         came_from=[("copied_from", kept_src["artifact_id"], "a published dashboard")])
    if not kept.kept:
        for cid in made:
            try:
                delete_card(cid)
            except Exception as undo:
                tolerate(undo, f"a copied card ({cid}) could not be removed again", counter="cockpit.copy.undo")
    return {"kept": kept, "cockpit_id": mine.cockpit_id if kept.kept else "", "title": title}
