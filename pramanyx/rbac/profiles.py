"""Versioned navigation policies. Profiles can narrow presentation, never grant privileges."""
from __future__ import annotations

import unicodedata
import uuid
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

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
    "AI": "agentic-ops workers ai-factory evals",
    "Admin": "spend security",
}
TOOLS = set(" ".join(SECTIONS.values()).split())
ADMIN = {"spend", "security", "ai-factory"}
BUSINESS = set("home intelligence now inbox discover ontology catalog documents conversations canvases dashboards schedules record agentic-ops".split())
PIN = {"canvas": "canvases", "dashboard": "dashboards", "agent": "agentic-ops"}


def _normalized(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKC", text).casefold() if ch.isalnum())


# Reserve canonical navigation labels even for destinations omitted from this layout.
_RESERVED = {_normalized(key): key for key in TOOLS | {"settings"}}
_RESERVED.update({_normalized(name): key for key, names in {
    "intelligence": ["Briefing", "Scorecard"], "intel-hub": ["Business profile"],
    "conversations": ["Answer history", "Agent runs", "Coworker", "Ask", "Chat"],
    "canvases": ["Data Canvas", "Canvas"], "dashboards": ["Apps", "Dashboard"],
    "builder": ["SQL Editor", "SQL", "Query builder", "Saved queries"],
    "schedules": ["Schedules & alerts", "Monitors", "Delivery"],
    "semantic": ["Semantic Layer", "Metrics"], "declared-actions": ["Actions"],
    "record": ["Decision log", "Evidence"], "agentic-ops": ["Agent Ops", "Agents", "Automations"],
    "security": ["Security & Audit"],
}.items() for name in names})


class Section(BaseModel):
    label: str = Field(max_length=80)
    items: list[Name] = Field(max_length=50)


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
    focus: list[Name] = Field(default_factory=list, max_length=30)
    onboarding: str = Field(default="", max_length=1200)
    subscriptions: list[Name] = Field(default_factory=list, max_length=30)
    users: list[Name] = Field(default_factory=list, max_length=2000)
    groups: list[Name] = Field(default_factory=list, max_length=300)
    workspace: str = Field(default="", max_length=160)
    priority: int = Field(default=0, ge=-100000, le=100000)
    is_default: bool = False
    revision: int = Field(default=0, ge=0)

    def items(self):
        return {key for section in self.sections for key in section.items}

    def visible(self):
        return self.items() - set(self.hidden)

    def validate_layout(self, personal=False):
        keys = self.items()
        if not keys <= TOOLS or sum(len(s.items) for s in self.sections) != len(keys):
            raise HTTPException(422, "Each tool must be known and appear only once.")
        self.required = list(dict.fromkeys(["home", "inbox", *self.required]))
        if not set(self.required + [self.landing]) <= self.visible():
            raise HTTPException(422, "Include Home, Inbox, the start page and all required tools.")
        if not set(self.hidden) <= keys or (self.hidden and not personal):
            raise HTTPException(422, "Hidden shortcuts must belong to your profile.")
        if any(PIN[pin.kind] not in keys for pin in self.pins):
            raise HTTPException(422, "Include the tool for each pinned item or remove its pin.")
        self.labels = {k: v for k, v in self.labels.items() if k in keys}
        normalized = {_normalized(v) for v in self.labels.values()}
        if ("" in normalized or len(normalized) != len(self.labels)
                or any(_RESERVED.get(_normalized(v), k) != k for k, v in self.labels.items())):
            raise HTTPException(422, "Use distinct shortcut labels that do not name another tool.")
        self.widgets = list(dict.fromkeys(["needs", *self.widgets]))

    def for_reader(self, allowed):
        p = self.model_copy(deep=True)
        p.users, p.groups = [], []
        for section in p.sections:
            section.items = [k for k in section.items if k in allowed]
        p.sections = [s for s in p.sections if s.items]
        p.required = [k for k in p.required if k in allowed]
        p.labels = {k: v for k, v in p.labels.items() if k in allowed}
        p.pins = [pin for pin in p.pins if PIN[pin.kind] in allowed]
        if p.landing not in allowed:
            p.landing = "home"
        return p

    def customized(self, changes):
        if self.mode == "locked" or not changes or changes.revision != self.revision:
            return self
        if changes.items() != self.items():
            raise HTTPException(422, "Only shortcuts assigned to this profile may be customized.")
        p = self.model_copy(deep=True)
        p.hidden, p.sections, p.pins = changes.hidden, changes.sections, changes.pins
        if self.mode == "personal":
            p.labels = changes.labels
        elif [(s.label, set(s.items)) for s in p.sections] != [(s.label, set(s.items)) for s in self.sections]:
            raise HTTPException(422, "Flexible profiles keep the assigned sections.")
        p.validate_layout(personal=True)
        return p


def template(key, name, items):
    return Profile(id=key, name=name, required=["home", "inbox"],
                   sections=[Section(label=label, items=selected) for label, group in SECTIONS.items()
                             if (selected := [t for t in group.split() if t in items])])


TEMPLATES = {p.id: p for p in [
    template("business", "Business", BUSINESS),
    template("analyst", "Analyst", TOOLS - ADMIN - {"evals"}),
    template("operator", "AI operations", BUSINESS | set("workers ai-factory evals declared-actions memory ontology semantic builder".split())),
    template("admin", "Administration", BUSINESS | ADMIN | {"intel-hub", "evals", "workers"}),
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
