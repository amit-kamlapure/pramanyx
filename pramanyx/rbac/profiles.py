"""Versioned navigation policies. Profiles can narrow presentation, never grant privileges."""
from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from pramanyx.db.backend import connect_store
from pramanyx.db.store_pool import ensure_once
from pramanyx.rbac.store import db_path
from pramanyx.util.time import now_iso

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
SECTIONS = {
    "": "home intelligence now inbox discover ontology catalog documents",
    "Analytics": "conversations canvases dashboards builder spreadsheets schedules",
    "Semantics": "semantic intel-hub declared-actions memory",
    "Decisions": "record",
    "AI": "agentic-ops ai-factory evals",
    "Admin": "spend security",
}
TOOLS = set(" ".join(SECTIONS.values()).split())
ADMIN = {"spend", "security", "ai-factory"}
BUSINESS = set("home intelligence now inbox discover ontology catalog documents conversations canvases dashboards schedules record agentic-ops".split())
PIN = {"canvas": "canvases", "dashboard": "dashboards", "agent": "agentic-ops"}


class Section(BaseModel):
    label: str = Field(max_length=80)
    items: list[Name] = Field(max_length=50)


def fixed_sections(items):
    return [Section(label=label, items=selected) for label, group in SECTIONS.items()
            if (selected := [t for t in group.split() if t in items])]


class Pin(BaseModel):
    kind: Literal["agent", "dashboard", "canvas"]
    id: Name
    label: Name
    conn: str = Field(default="", max_length=160)


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(default="", pattern=r"^[a-z0-9-]{0,64}$")
    name: Name
    mode: Literal["locked", "flexible", "personal"] = "flexible"
    landing: Name = "home"
    sections: list[Section] = Field(max_length=40)
    labels: dict[Name, Name] = Field(default_factory=dict, max_length=50)
    required: list[Name] = Field(default_factory=list, max_length=50)
    hidden: list[Name] = Field(default_factory=list, max_length=50)
    widgets: list[Literal["needs", "recent", "pins", "briefing"]] = ["needs", "recent", "pins"]
    pins: list[Pin] = Field(default_factory=list, max_length=40)
    perspective: str = Field(default="", max_length=600)
    briefing_group: str = Field(default="", max_length=400)
    designation: str = Field(default="", max_length=400)
    business_scope: str = Field(default="", max_length=400)
    responsibilities: str = Field(default="", max_length=400)
    priorities: str = Field(default="", max_length=400)
    authority: str = Field(default="", max_length=400)
    escalation: str = Field(default="", max_length=400)
    focus: list[Name] = Field(default_factory=list, max_length=30)
    onboarding: str = Field(default="", max_length=1200)
    subscriptions: list[Name] = Field(default_factory=list, max_length=30)
    users: list[Name] = Field(default_factory=list, max_length=2000)
    groups: list[Name] = Field(default_factory=list, max_length=300)
    workspace: str = Field(default="", max_length=160)
    priority: int = Field(default=0, ge=-100000, le=100000)
    is_default: bool = False
    revision: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def migrate_worker_links(self):
        # Normalize old snapshots on read. Never rewrite published history.
        if "workers" in self.items():
            for section in self.sections:
                section.items = [key for key in section.items if key != "workers"]
            missing = {"schedules", "agentic-ops"} - self.items()
            self.sections.extend(fixed_sections(missing))
        if self.landing == "workers":
            self.landing = "schedules"
        if "workers" in self.required:
            self.required = list(dict.fromkeys(["schedules" if k == "workers" else k for k in self.required]))
        return self

    def items(self):
        return {key for section in self.sections for key in section.items}

    def visible(self):
        return self.items() - set(self.hidden)

    def validate_layout(self):
        keys = self.items()
        if not keys <= TOOLS or sum(len(s.items) for s in self.sections) != len(keys):
            raise HTTPException(422, "Each tool must be known and appear only once.")
        self.required = list(dict.fromkeys(["home", "inbox", *self.required]))
        if not set(self.required + [self.landing]) <= self.visible():
            raise HTTPException(422, "Include Home, Inbox, the start page and all required tools.")
        if self.hidden:
            raise HTTPException(422, "Individual tools cannot be hidden.")
        if any(PIN[pin.kind] not in keys for pin in self.pins):
            raise HTTPException(422, "Include the tool for each pinned item or remove its pin.")
        self.sections = fixed_sections(keys)
        self.labels = {}
        self.widgets = list(dict.fromkeys(["needs", *self.widgets]))

    def for_reader(self, allowed):
        p = self.model_copy(deep=True)
        p.users, p.groups = [], []
        assigned = self.items() & allowed
        p.sections = fixed_sections(assigned)
        p.hidden, p.labels = [], {}
        p.required = [k for k in p.required if k in assigned]
        p.pins = [pin for pin in p.pins if PIN[pin.kind] in assigned]
        if p.landing not in assigned:
            p.landing = "home"
        return p

    def with_personal_pins(self, changes):
        # Legacy preferences contain an entire layout. Only pins are personal now.
        if (self.mode == "locked" or changes.id != self.id or changes.revision != self.revision
                or changes.items() != self.items()):
            return self
        p = self.model_copy(deep=True)
        p.pins = changes.pins
        p.validate_layout()
        return p


def template(key, name, items):
    return Profile(id=key, name=name, required=["home", "inbox"], sections=fixed_sections(items))


TEMPLATES = {p.id: p for p in [
    template("business", "Business", BUSINESS),
    template("analyst", "Analyst", TOOLS - ADMIN - {"evals"}),
    template("operator", "AI operations", BUSINESS | set("ai-factory evals declared-actions memory ontology semantic builder".split())),
    template("admin", "Administration", BUSINESS | ADMIN | {"intel-hub", "evals"}),
    template("all", "All tools", TOOLS),
]}


def _schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS navigation_profiles (
        org TEXT NOT NULL, pid TEXT NOT NULL, revision INTEGER NOT NULL,
        published TEXT, draft TEXT, retired INTEGER NOT NULL, PRIMARY KEY(org,pid))""")
    db.execute("""CREATE TABLE IF NOT EXISTS navigation_history (
        org TEXT NOT NULL, pid TEXT NOT NULL, revision INTEGER NOT NULL,
        actor TEXT NOT NULL, stamp TEXT NOT NULL, operation TEXT NOT NULL, snapshot TEXT,
        PRIMARY KEY(org,pid,revision))""")
    db.execute("""CREATE TABLE IF NOT EXISTS navigation_preferences (
        org TEXT NOT NULL, workspace TEXT NOT NULL, actor TEXT NOT NULL, pid TEXT NOT NULL,
        config TEXT NOT NULL, PRIMARY KEY(org,workspace,actor,pid))""")
    db.execute("""CREATE TABLE IF NOT EXISTS navigation_usage (
        org TEXT NOT NULL, workspace TEXT NOT NULL, pid TEXT NOT NULL, tool TEXT NOT NULL,
        visits INTEGER NOT NULL, PRIMARY KEY(org,workspace,pid,tool))""")
    db.commit()


def database():
    db = connect_store(db_path(), row_factory=True)
    ensure_once(db, _schema)
    return db


def load_profiles(db, org):
    result = {k: dict(id=k, published=p, draft=None, retired=False, revision=0) for k, p in TEMPLATES.items()}
    for row in db.execute("SELECT * FROM navigation_profiles WHERE org=?", (org,)).fetchall():
        key = row["pid"]
        result[key] = dict(id=key, revision=row["revision"], retired=bool(row["retired"]),
                           published=Profile.model_validate_json(row["published"]) if row["published"] else None,
                           draft=Profile.model_validate_json(row["draft"]) if row["draft"] else None)
    return result


def change(db, org, user, action, value, previous):
    key = value.id or uuid.uuid4().hex
    revision = value.revision + 1
    value = value.model_copy(update={"id": key, "revision": revision})
    draft = value if action == "save" else None
    published = previous if draft else (None if action == "retire" else value)
    fields = (revision, published.model_dump_json() if published else None,
              draft.model_dump_json() if draft else None, int(action == "retire"), org, key)
    try:
        if revision == 1:
            result = db.execute("""INSERT INTO navigation_profiles(revision,published,draft,retired,org,pid)
                VALUES(?,?,?,?,?,?) ON CONFLICT(org,pid) DO NOTHING""", fields)
        else:
            result = db.execute("""UPDATE navigation_profiles SET revision=?,published=?,draft=?,retired=?
                WHERE org=? AND pid=? AND revision=?""", (*fields, revision - 1))
        if result.rowcount != 1:
            raise HTTPException(409, "This profile changed. Reload before saving.")
        if previous and previous.revision == 0 and action != "save":
            db.execute("""INSERT INTO navigation_history VALUES(?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
                       (org, key, 0, "Pramanyx", now_iso(), "publish", previous.model_dump_json()))
        db.execute("""INSERT INTO navigation_history VALUES(?,?,?,?,?,?,?)""",
                   (org, key, revision, user, now_iso(), action, value.model_dump_json()))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return key
