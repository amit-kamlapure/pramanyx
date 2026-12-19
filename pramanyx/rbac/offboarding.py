"""Local signed organizations: transfer responsibility without rewriting authorship.

A single RBAC transaction commits the reviewed ownership overrides, the suspension
and the role removal. Original sheet versions, automation declarations and pending
approval records stay intact. No job is started and no request is approved.
"""
import json

from fastapi import HTTPException
from pydantic import BaseModel

from pramanyx.db.store_pool import ensure_once
from pramanyx.org.context import current_org_id
from pramanyx.rbac import store
from pramanyx.util.time import now_iso


def _schema(c):
    c.execute("""CREATE TABLE IF NOT EXISTS staff_departures (
        org_id TEXT NOT NULL, person TEXT NOT NULL, successor TEXT NOT NULL,
        manager TEXT NOT NULL, recorded TEXT NOT NULL, inventory TEXT NOT NULL,
        PRIMARY KEY (org_id, person))""")
    c.commit()


def _db():
    c = store._conn()
    ensure_once(c, _schema)
    return c


def disabled(org, user):
    return bool(_db().execute(
        "SELECT 1 FROM staff_departures WHERE org_id=? AND person=?", (org, user)
    ).fetchone())


def responsible(principal, kind, key, *, org=None):
    """Follow only transfers of this exact object, including successive departures."""
    if not principal or not principal.startswith("user:"):
        return principal
    org = org or current_org_id()
    seen = set()
    while principal not in seen:
        seen.add(principal)
        row = _db().execute(
            "SELECT successor, inventory FROM staff_departures WHERE org_id=? AND person=?",
            (org, principal[5:]),
        ).fetchone()
        if not row or not any(i["kind"] == kind and i["id"] == key for i in json.loads(row["inventory"])):
            return principal
        principal = "user:" + row["successor"]
    raise RuntimeError("Circular ownership transfer")


def automation_owner(item):
    from pramanyx.automations.versions import automation_key
    from pramanyx.kernel.ledger import Ledger

    if not item.declared_by:
        return ""
    version = Ledger.default().artifact_latest(automation_key(item.id))
    if not version or not version.get("org_id"):
        return item.declared_by
    return responsible(item.declared_by, "Automation", item.id, org=version["org_id"])


def work(person):
    from pramanyx.automations.store import list_automations
    from pramanyx.automations.versions import automation_key
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.record.access_requests import may_answer, pending_requests, view
    from pramanyx.sheets.model import list_sheets

    principal = "user:" + person
    items = []
    for sheet in list_sheets():
        if sheet.owner == principal:
            items.append(dict(kind="Workbook", id=sheet.id, name=sheet.name, state=f"v{sheet.version}"))
    for a in list_automations():
        v = Ledger.default().artifact_latest(automation_key(a.id))
        if v and v.get("org_id") == current_org_id() and automation_owner(a) == principal:
            items.append(dict(kind="Automation", id=a.id, name=a.name,
                              state="Enabled" if a.enabled else "Disabled"))
    for p in pending_requests():
        if may_answer(p, principal, admin=False):
            info = view(p)
            items.append(dict(kind="Access approval", id=p.id,
                              name=f'{info["name"]} · {info["asker"]}', state="Pending"))
    return sorted(items, key=lambda i: (i["kind"], i["id"]))


class Transfer(BaseModel):
    person: str
    successor: str
    items: list[dict[str, str]]


def transfer(change, actor):
    org = current_org_id()
    old, new = change.person, change.successor
    if not old or old in (actor, new) or disabled(org, old) or disabled(org, new):
        raise HTTPException(409, "Choose a different active colleague.")
    roles = store.roles_for_user(org, old)
    if not roles or "owner" in roles or not {"analyst", "owner"}.intersection(store.roles_for_user(org, new)):
        raise HTTPException(409, "Choose a non-owner and an active Editor or Owner to take responsibility.")
    items = work(old)
    if items != change.items:
        raise HTTPException(409, "Work changed. Review the transfer again.")
    if any(i["state"] == "Enabled" for i in items):
        raise HTTPException(409, "Disable active automations before transfer.")
    c = _db()
    try:
        c.execute("""INSERT INTO staff_departures (org_id,person,successor,manager,recorded,inventory)
                     VALUES (?,?,?,?,?,?)""", (org, old, new, actor, now_iso(), json.dumps(items)))
        removed = c.execute("""DELETE FROM role_assignments WHERE org_id=? AND user_id=? AND role <> 'owner'""",
                            (org, old))
        if removed.rowcount != len(roles):
            raise HTTPException(409, "Role assignments changed. Review again.")
        c.commit()
    except Exception:
        c.rollback()
        raise


def history():
    return [dict(person=r["person"], successor=r["successor"], manager=r["manager"],
                 recorded=r["recorded"], items=json.loads(r["inventory"]))
            for r in _db().execute("SELECT * FROM staff_departures WHERE org_id=? ORDER BY recorded DESC",
                                   (current_org_id(),)).fetchall()]
