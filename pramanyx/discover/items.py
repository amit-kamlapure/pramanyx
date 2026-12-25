"""What Discover lists: one item shape over every kind a person may open, each kind read by its own store under its
own access rule — never a second copy of either.

Each reader returns a `Found`: the items the person may open, how many they may not (withheld is said, never implied:
a canvas, a sheet or a document not shared with them is counted, not listed), and what could not be read. The Area of
each item is settled once (`settle`): where a person placed it, else where the coverage matrix places a table or a
metric (`semantic/metric_coverage.py`, with its reason), else the Area of the tables it reads, else the Area its own
name's words name, else none — "Everything else".

A canvas's tags — its certification and its Area — are said of ``artifact:canvas:<id>``; ``canvas:<id>`` is the
grant it is shared by. One canvas, two securables for two different things, and a tag is never read from the grant's
(the plan's §6, item 3).
"""
from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from functools import cached_property
from typing import Any, Callable, Optional
from urllib.parse import urlencode

# Keep in sync with web/lib/searchVisibility.ts. A schedule opens an Agent Ops automation.
KIND_TOOLS = {
    "metric": {"semantic"}, "definition": {"semantic"}, "table": {"catalog"},
    "dashboard": {"dashboards"}, "canvas": {"canvases"}, "agent": {"agentic-ops"},
    "schedule": {"schedules", "agentic-ops"}, "document": {"documents"},
    "sheet": {"spreadsheets"}, "trusted_query": {"memory"}, "saved_query": {"builder"},
}

#: The kinds, in the order Discover shows them.
KINDS = ("metric", "table", "definition", "dashboard", "canvas", "agent", "schedule", "document", "sheet",
         "trusted_query", "saved_query")
TITLES = {"metric": "Metrics", "table": "Tables", "definition": "Definitions", "dashboard": "Dashboards",
          "canvas": "Data Canvases", "agent": "Agents", "schedule": "Schedules", "document": "Documents",
          "sheet": "Spreadsheets", "trusted_query": "Trusted queries", "saved_query": "Saved queries"}

#: The Area of what no Area holds (the metric map's generic area).
OTHER = "other"


def trusted_query_id(conn: str, q) -> str:
    """A trusted query's id on a connection, as Discover names it — its own, else one made from its question — so a use
    recorded where it guides an answer (`discover.usage.note_used`) lands on its row."""
    return str(getattr(q, "id", "") or hashlib.sha1(f"{conn}:{q.question}".encode()).hexdigest()[:12])


@dataclass
class Item:
    kind: str
    id: str
    name: str
    line: str = ""
    connection_id: str = ""
    connection_name: str = ""
    area: str = ""
    #: How it came to stand in its Area, in words: "Ana placed it here", "read from its tables", 'its name says "sales"'.
    area_how: str = ""
    owner: str = ""
    updated_at: str = ""
    #: The kind's own standing: approved · deprecated · draft · published · on · off.
    state: str = ""
    certification: Optional[dict] = None
    href: str = ""
    #: Kind-specific facts the page may say (a table's rows and schema, a metric's unit).
    detail: dict = field(default_factory=dict)
    #: A person placed it in its Area, so it can be taken out; one read from its tables or its name cannot.
    placed: bool = False
    #: The tables it reads, for its Area; not sent.
    tables: list = field(default_factory=list)
    #: Its use this month (D5, `discover.usage`): ``{measured: reads | opens, count, people, unattributed, last}``; None
    #: for a kind whose use is not measured, or not read yet.
    use: Optional[dict] = None
    # Search can cite a passage without returning the entire Definition or the SQL of a saved query.
    body: str = field(default="", repr=False)
    # (connection, schema, table) for clearance checks, including secondary canvas scopes.
    backing: list[tuple[str, str, str]] = field(default_factory=list, repr=False)
    workspace_id: str = ""

    def view(self, scope: Optional[Scope] = None) -> dict:
        d = asdict(self)
        # Keep complete SQL lineage for clearance and canvas checks, never in a
        # response that could reveal the names of hidden catalog assets.
        if self.kind == "metric" and scope is not None and not scope.allows("catalog"):
            d["detail"].pop("tables", None)
            d["detail"].pop("formula", None)
        d.pop("tables", None)
        d.pop("body", None)
        d.pop("backing", None)
        d.pop("workspace_id", None)
        return d


@dataclass
class Found:
    items: list = field(default_factory=list)
    withheld: int = 0
    said: list = field(default_factory=list)
    #: What is said of one connection, with it: an Area's page says only what is said of the connections that hold it
    #: (seen live, 2026-11-24: theLook's Returns page said another connection's tables had not been read yet).
    said_of: list = field(default_factory=list)

    def all_said(self, connections=None) -> list:
        """What this reader says — of every connection, or of those in ``connections`` alone."""
        return [*self.said, *(text for conn, text in self.said_of if connections is None or conn in connections)]


def reading_key(scope: Scope) -> tuple:
    """Audience for Discover and Inbox, including the workspace that supplied a cross-workspace profile."""
    from pramanyx.custom_agents.context import agent_doc_ids
    from pramanyx.govern.retrieval_trim import caller_clearances
    from pramanyx.org.context import current_actor, current_org_id, current_user_id
    from pramanyx.security.authz import require_identity_enabled

    docs = agent_doc_ids()
    return (current_org_id(), current_user_id(), current_actor(), require_identity_enabled(),
            scope.person, getattr(scope, "workspace_id", None), getattr(scope, "profile_workspace", None),
            tuple(sorted(scope.connections.items())), bool(getattr(scope, "curator", False)), getattr(scope, "tools", None),
            frozenset(caller_clearances()), None if docs is None else frozenset(docs))


class Scope:
    """Who is looking, and over which connections — with each connection's reads kept for the one request.

    The readers run side by side (`service.gather`), so a read they share is made ONCE: the first reader to ask makes
    it and the others wait for it. Unguarded, the table and metric readers each built the same coverage matrix at the
    same moment, and the ontology under it was applied three times per page read (2026-11-23)."""

    def __init__(self, request: Any, person: str, connections: dict[str, str], *, workspace_id: Optional[str] = None,
                 curator: bool = False, homes: Optional[dict[str, list[str]]] = None):
        import threading
        self.request = request
        self.person = person
        self.connections = connections
        self.workspace_id = workspace_id
        self.profile_workspace = workspace_id
        self.curator = curator
        #: Read across every workspace (S1, 2026-11-25): the workspaces each connection is in, by name; None in one.
        self.homes = homes
        self._coverage: dict[str, dict] = {}
        self._maps: dict[str, Any] = {}
        self._area_maps: dict[str, Any] = {}
        self._placements: dict[str, dict] = {}
        self._guard = threading.Lock()
        self._making: dict[tuple[str, str], Any] = {}

    @cached_property
    def tools(self) -> Optional[frozenset[str]]:
        """Resolve once, before readers fan out. Internal calls without an HTTP request
        keep their own access rules. An empty profile grants no asset kinds."""
        if self.request is None:
            return None
        from pramanyx.routers.profiles import allowed_tools
        return frozenset(allowed_tools(self.request, self.profile_workspace or ""))

    def require_any(self, *destinations: str) -> None:
        if self.tools is not None and self.tools.isdisjoint(destinations):
            from fastapi import HTTPException
            raise HTTPException(403, "This view is unavailable.")

    def allows(self, *tools: str) -> bool:
        return self.tools is None or self.tools.issuperset(tools)

    def visible_kinds(self, kinds: tuple = KINDS) -> tuple:
        return tuple(k for k in kinds if k in KIND_TOOLS and self.allows(*KIND_TOOLS[k]))

    def _once(self, kept: dict, what: str, key: str, make: Callable[[], Any]) -> Any:
        import threading
        with self._guard:
            lock = self._making.setdefault((what, key), threading.Lock())
        with lock:
            if key not in kept:
                kept[key] = make()
        return kept[key]

    def coverage(self, connection_id: str) -> dict:
        from pramanyx.semantic.metric_coverage import coverage
        # the Area map this request already made, not a second one (coverage never changes a map in place)
        return self._once(self._coverage, "coverage", connection_id,
                          lambda: coverage(connection_id, mmap=self.metric_map(connection_id)))

    def metric_map(self, connection_id: str):
        from pramanyx.semantic.metric_map import map_for
        return self._once(self._maps, "map", connection_id, lambda: map_for(connection_id))

    def area_map(self, connection_id: str):
        """Home's individual kinds only need the package declarations, never metric recipes."""
        from pramanyx.semantic.metric_catalogue import industry_packages
        from pramanyx.semantic.metric_map import map_of
        if connection_id in self._maps:
            return self._maps[connection_id]
        return self._once(self._area_maps, "areas", connection_id,
                          lambda: map_of(industry_packages(connection_id, None), areas_only=True))

    def table_area(self, connection_id: str, tables: list[str]) -> str:
        """Reuse only the placement inputs within this request. Each item keeps its own table order."""
        from pramanyx.semantic.areas import area_of_tables, placed_by_people
        placed = self._once(self._placements, "placements", connection_id, lambda: placed_by_people(connection_id))
        return area_of_tables(tables, connection_id, placed=placed, mmap=self.area_map(connection_id))


def who_of(person: str) -> str:
    """A person's name as people say it: ``user:ana`` and ``ana`` are one person."""
    who = str(person or "").strip()
    return who[5:] if who.startswith("user:") else who



def _listed(value: Any) -> str:
    """A list a record keeps, as a line: its names, comma-separated — a dimension may be a record with a name."""
    if not isinstance(value, (list, tuple)):
        return str(value or "")
    return ", ".join(str(v.get("name") or v.get("column") or "") if isinstance(v, dict) else str(v) for v in value if v)


def _href(path: str, **params: str) -> str:
    """The thing's own page INSIDE the app, in the shell's own words for it (`tab` and `layer` as the app writes them, so
    opening it adds one step Back undoes) and the words its page reads (`web/lib/addressOnce.ts`). Never a page of its
    own: one opened from Discover leaves the app's rail and bar behind (the user, 2026-11-23)."""
    kept = {k: v for k, v in params.items() if v}
    return f"{path}?{urlencode(kept)}" if kept else path


def _placed_tags(kind: str) -> dict[str, tuple[str, str]]:
    """``ref → (area, by)`` for every asset of an artifact kind a person placed in an Area (``artifact:<kind>:<ref>``)."""
    from pramanyx.govern.tag_store import list_tags
    from pramanyx.semantic.areas import KEY
    prefix = f"artifact:{kind}:"
    return {t.securable[len(prefix):]: (t.value, t.set_by) for t in list_tags(key=KEY, securable_prefix=prefix, limit=5000)}


def _certified(kind: str) -> dict[str, dict]:
    from pramanyx.govern.certification import artifacts_of
    return artifacts_of(kind)


def by_words(scope: Scope, text: str, connection_id: str = "") -> tuple[str, str]:
    """``(area, word)`` — the Area the words of ``text`` name and the word that named it, on its connection's map, or,
    for a thing of no connection, on the first map in the scope that names one. ``("", "")`` when none does."""
    from pramanyx.semantic.metric_map import best_areas
    if not (text or "").strip():
        return "", ""
    for c in ([connection_id] if connection_id else list(scope.connections)):
        try:
            named = [a for a in scope.area_map(c).areas if not a.generic]
        except Exception as exc:  # noqa: BLE001 — a map unread names nothing
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "discover: a connection's area map could not be read", counter="discover.map")
            continue
        hits = best_areas(text, named)
        if hits:
            return hits[0][0].id, hits[0][1]
    return "", ""


def plain_words(markdown: str, *, page: bool = False) -> str:
    """A Definition's body as one line a row can say: its words, without the marks its toolbar writes (headings, bold,
    code, links, lists, tables). Seen live, 2026-11-23: a row said "## Definition A customer with **more than one**…"."""
    import re
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", markdown or "")           # a link: its words
    if page:
        # A page may match solely on its heading. Keep it and literal field names.
        text = re.sub(r"^ {0,3}#{1,6}[ \t]+", "", text, flags=re.M)
        text = text.replace(r"\_", "_")
    else:
        text = re.sub(r"^\s{0,3}#{1,6}\s+[^\n]*\n?", "", text, flags=re.M)      # a heading is a section's name, not the words
    text = re.sub(r"^\s*(?:[-*]|\d+\.)\s+", "", text, flags=re.M)              # a list's marks
    text = re.sub(r"^\s*\|?\s*:?-{3,}.*$", "", text, flags=re.M)               # a table's rule
    text = re.sub(r"[*`>|]+" if page else r"[*_`>|]+", "", text)
    return " ".join(text.split())


def settle(item: Item, scope: Scope, *, placed: Optional[tuple[str, str]] = None) -> Item:
    """Stand ``item`` in its Area: a person's placement, else the tables it reads, else its name's words, else none.
    Its NAME only: a description is prose, and read for Areas it placed a schedule that "returns the top five" in
    Returns (seen live, 2026-11-23). The word that placed it is said, so a weak placement can be seen for one."""
    if placed and placed[0]:
        item.area, item.area_how = placed[0], f"{who_of(placed[1]) or 'someone'} placed it here"
        item.placed = True
        return item
    if item.tables and item.connection_id:
        area = scope.table_area(item.connection_id, [str(t) for t in item.tables])
        if area:
            item.area, item.area_how = area, "read from its tables"
            return item
    area, word = by_words(scope, item.name, item.connection_id)
    if area:
        item.area, item.area_how = area, f'its name says "{word}"'
    return item


# ── the readers, one per kind ────────────────────────────────────────────────────────────────────────────────────


def _coverage_placements(scope: Scope, connection_id: str) -> tuple[dict, dict, Optional[str]]:
    """``(tables, metrics, schema)`` — each table's and metric's Area and why, as the coverage matrix places them."""
    cov = scope.coverage(connection_id)
    tables: dict[str, tuple[str, str]] = {}
    metrics: dict[str, tuple[str, str]] = {}
    for row in cov.get("areas") or []:
        for t in row.get("tables") or []:
            tables.setdefault(str(t.get("name") or "").lower(), (row["id"], str(t.get("why") or "")))
        for m in row.get("metrics") or []:
            metrics.setdefault(str(m.get("name") or ""), (row["id"], str(m.get("why") or "")))
    return tables, metrics, cov.get("schema")


def _declared_schema(connection_id: str) -> str:
    try:
        from pramanyx.db.registry import get_meta
        return str((get_meta(connection_id) or {}).get("schema_name") or "")
    except Exception as exc:  # noqa: BLE001 — a table is then named without its schema
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "discover: a connection's declared schema could not be read", counter="discover.schema")
        return ""


def tables(scope: Scope) -> Found:
    """The tables the platform has read on each connection — the profiler's, never a warehouse read here — each in the
    Area the coverage matrix places it, with why. A connection never read is said. The Sheets connection's tables are
    the spreadsheets themselves, listed by their own kind under their own sharing — never again here, where a sheet
    not shared with the person would be listed as a table (seen live, 2026-11-23)."""
    from pramanyx.govern.certification import of_prefix
    from pramanyx.routers.catalog import reader_schemas
    from pramanyx.semantic.metric_coverage import tables_of
    from pramanyx.sheets.model import SHEETS_CONNECTION
    found = Found()
    for conn, name in scope.connections.items():
        if conn == SHEETS_CONNECTION:
            continue
        facts = tables_of(conn)
        if not facts:
            found.said_of.append((conn, f"{name}: its tables have not been read yet"))
            continue
        placed, _metrics, _schema = _coverage_placements(scope, conn)
        schema = _declared_schema(conn)
        # Apply the Catalog's current row policies before counts reach search or its deduplication key.
        visible = reader_schemas(conn, [{"name": schema, "tables": [
            {"name": t.name, "row_count": t.rows} for t in facts]}])[0]["tables"]
        marks = of_prefix(f"table:{conn}.")
        for t, row in zip(facts, visible):
            mark = marks.get(f"table:{conn}.{schema}.{t.name}") or marks.get(f"table:{conn}..{t.name}")
            area, why = placed.get(t.name.lower(), ("", ""))
            found.items.append(Item(
                kind="table", id=f"{conn}.{schema}.{t.name}" if schema else f"{conn}.{t.name}", name=t.name,
                connection_id=conn, connection_name=name, area=area, area_how=why, placed=why.endswith(" placed it here"),
                certification=mark,
                href=_href("/", tab="catalog", conn=conn, schema=schema, table=t.name),
                detail={"rows": row["row_count"], "schema": schema, "dated_by": t.date_column}))
    return found


def metrics(scope: Scope) -> Found:
    """Each connection's own metrics, in the Area the coverage matrix places them, with why."""
    from pramanyx.routers.metrics import get_metrics
    found = Found()
    for conn, name in scope.connections.items():
        # A registry can contain multiple entries for one navigable definition.
        # Match get_metric's first match and keep same-name datasets distinct.
        destinations = {}
        for metric in get_metrics(conn):
            if str(metric.get("connection") or "") == conn:
                key = (metric["name"], metric.get("home_schema") or "")
                destinations.setdefault(key, metric)
        rows = destinations.values()
        if not rows:
            continue
        _tables, placed, _schema = _coverage_placements(scope, conn)
        for m in rows:
            area, why = placed.get(str(m.get("name") or ""), ("", ""))
            found.items.append(Item(
                kind="metric", id=f"{conn}/{m['name']}", name=str(m.get("label") or m["name"]),
                line=str(m.get("description") or ""), connection_id=conn, connection_name=name, area=area,
                area_how=why, placed=why.endswith(" placed it here"), owner=str(m.get("owner") or ""),
                state=str(m.get("status") or ""),
                updated_at=str(m.get("approved_at") or m.get("proposed_at") or ""),
                backing=[(conn, str(m.get("home_schema") or ""), t.strip())
                         for t in _listed(m.get("tables")).split(",") if t.strip()],
                href=_href("/", tab="semantic", conn=conn, metric=str(m["name"]), schema=str(m.get("home_schema") or "")),
                # what an opened metric says on the Atlas (A4b): its formula, what it is cut by, what it reads
                detail={"unit": m.get("unit") or "", "measurable": m.get("measurable"),
                        # the words people call it (M4) — found by Discover's search as its name is
                        "synonyms": list(m.get("synonyms") or []),
                        "formula": str(m.get("sql") or ""), "dimensions": _listed(m.get("dimensions")),
                        "tables": _listed(m.get("tables")),
                        # its target, kept on the metric — the one meaning of "off target" Health shows on the Area (A8)
                        **({"target": m["target_value"], "target_direction": m.get("target_direction") or "",
                            "target_period": m.get("target_period") or ""} if m.get("target_value") is not None else {})}))
    return found


def definitions(scope: Scope) -> Found:
    """Each connection's published Definitions, and the person's own drafts; another's draft is theirs to publish."""
    from pramanyx.ontology.vocabulary import definition_subject, definition_words
    from pramanyx.record.definition_votes import votes_on
    from pramanyx.record.writers import definition_term
    from pramanyx.record.writers import definitions as of_connection
    found = Found()
    me = who_of(scope.person).lower()
    for conn, name in scope.connections.items():
        try:      # how many say each is right (P2, 2026-11-25): one journal read for the connection
            right = votes_on(conn)
        except Exception as exc:  # noqa: BLE001 — unread, a row says nothing of it rather than "no one"
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, f"discover: {conn}'s votes on Definitions could not be read", counter="discover.votes")
            right = {}
        other_names = definition_words(conn)     # each Definition's other names, from the one synonym store
        for c in of_connection(conn):
            x = c.extra or {}
            published = c.tier == "approved"
            if not published and (not me or who_of(c.author).lower() != me):
                continue
            term, area = str(x.get("term") or ""), str(x.get("area") or "")
            body = plain_words(c.statement.text)
            found.items.append(Item(
                kind="definition", id=f"{conn}/{term}/{area}", name=term,
                line=str(x.get("description") or "") or body[:240], body=body,
                connection_id=conn, connection_name=name, area=area, area_how="its own" if area else "",
                owner=str(x.get("approved_by") or c.owner or c.author or ""), updated_at=c.recorded_at,
                state="published" if published else "draft",
                # its other names, found by Discover's search as its name is (as a metric's synonyms are, M4)
                detail={"right": len(right.get((definition_term(term), definition_term(area)), ())),
                        "synonyms": list(other_names.get(definition_subject(term, area), []))},
                href=_href("/", tab="semantic", conn=conn, definition=term, area=area)))
    return found


def dashboards(scope: Scope) -> Found:
    """The person's own dashboards and those published to them — never another's unpublished one."""
    from pramanyx.dashboards import sharing, versions
    from pramanyx.dashboards.home import person_of
    found = Found()
    owner = person_of(scope.request)
    marks, placed = _certified("dashboard"), _placed_tags("dashboard")
    for conn, name in scope.connections.items():
        for d in versions.of_person(conn, owner, summary=True):
            if d.get("retired") or d.get("state") == "archived":
                continue
            ref = f"{conn}:{owner}:{d.get('dashboard_id')}"
            found.items.append(settle(Item(
                kind="dashboard", id=ref, name=str(d.get("title") or d.get("dashboard_id")), line="Yours",
                connection_id=conn, connection_name=name, owner=owner, updated_at=str(d.get("kept_at") or ""),
                state=str(d.get("state") or ""), certification=marks.get(ref),
                href=_href("/", tab="intelligence", layer="dashboards", conn=conn, dashboard=str(d.get("dashboard_id") or ""))),
                scope, placed=placed.get(ref)))
        for d in sharing.shared_with(conn, owner):
            ref = f"{conn}:{d.get('owner')}:{d.get('dashboard_id')}"
            found.items.append(settle(Item(
                kind="dashboard", id=ref, name=str(d.get("title") or d.get("dashboard_id")),
                line=f"Published by {who_of(str(d.get('owner') or ''))}", connection_id=conn, connection_name=name,
                owner=str(d.get("owner") or ""), state="published", certification=marks.get(ref),
                # one published to the person is opened as `shared:<owner>:<id>` (`dashboards/BriefingDashboards.tsx`)
                href=_href("/", tab="intelligence", layer="dashboards", conn=conn,
                           dashboard=f"shared:{d.get('owner') or ''}:{d.get('dashboard_id') or ''}")),
                scope, placed=placed.get(ref)))
    return found


def canvases(scope: Scope) -> Found:
    """The Data Canvases shared with the person; one that is not is counted, not listed."""
    from pramanyx.canvas.store import list_canvases
    from pramanyx.db.history import last_activity_by_canvas
    from pramanyx.routers.canvas import seen_as
    found = Found()
    marks, placed = _certified("canvas"), _placed_tags("canvas")
    activity = last_activity_by_canvas()
    for c in list_canvases(include_legacy=True):
        conn = getattr(c, "primary_connection_id", None) or (c.scopes[0].connection_id if c.scopes else "")
        if conn not in scope.connections:
            continue
        if not seen_as(c, scope.request).get("access"):
            found.withheld += 1
            continue
        item = Item(kind="canvas", id=c.id, name=c.name, line=str(c.description or ""), connection_id=conn,
                    connection_name=scope.connections[conn], owner=str(c.created_by or ""),
                    updated_at=str(activity.get(c.id) or c.updated_at or ""), certification=marks.get(c.id),
                    href=_href("/", tab="canvas-workspace", conn=conn, canvas=c.id),
                    tables=[t for s in c.scopes for t in (s.tables or [])],
                    backing=[(s.connection_id, s.schema_name or "", t) for s in c.scopes for t in (s.tables or [""])])
        found.items.append(settle(item, scope, placed=placed.get(c.id)))
    return found


def agents(scope: Scope) -> Found:
    """The workspace's own agents."""
    from pramanyx.custom_agents import list_agents
    from pramanyx.metastore import scoped_to_workspace
    found = Found()
    placed = _placed_tags("agent")
    for a in scoped_to_workspace(list_agents(), key="connection_id", workspace_id=scope.workspace_id):
        if a.connection_id and a.connection_id not in scope.connections:
            continue
        found.items.append(settle(Item(
            kind="agent", id=a.id, name=a.name, line=a.purpose, connection_id=a.connection_id,
            workspace_id=a.workspace_id,
            connection_name=scope.connections.get(a.connection_id, ""), owner=a.owner, updated_at=a.updated_at,
            state="on" if a.enabled else "off", href=_href("/", tab="agentic-ops", layer="agents", agent=a.id, kind="custom")),
            scope, placed=placed.get(a.id)))
    return found


def schedules(scope: Scope) -> Found:
    """The workspace's schedules — what runs on a rhythm, and what it does."""
    from pramanyx.automations.store import list_automations
    from pramanyx.metastore import scoped_to_workspace
    found = Found()
    from pramanyx.automations.schedules_view import automation_rows
    placed = _placed_tags("automation")
    records = list_automations(None, False)
    states = {r["id"]: r["state"] for r in automation_rows(set(scope.connections), scope.workspace_id, automations=records)}
    for a in scoped_to_workspace(records, key="conn_id", workspace_id=scope.workspace_id):
        if a.conn_id not in scope.connections:
            continue
        found.items.append(settle(Item(
            kind="schedule", id=a.id, name=a.name, line=a.description, connection_id=a.conn_id,
            workspace_id=a.workspace_id,
            connection_name=scope.connections[a.conn_id], owner=a.declared_by, updated_at=str(a.updated_at or ""),
            state=states[a.id], href=_href("/", tab="agentic-ops", layer="automations", conn=a.conn_id, automation=a.id)),
            scope, placed=placed.get(a.id)))
    return found


def documents(scope: Scope) -> Found:
    """The documents the person may read; one that is private to someone else is counted, not listed. A document of
    one connection (a schema's documentation) stands with it, and is out of view with it; one of none is always in."""
    from pramanyx.custom_agents.context import agent_doc_ids
    from pramanyx.knowledge.access import may_read
    from pramanyx.knowledge.indexer import about_connection, is_generated
    from pramanyx.routers.knowledge import list_documents_endpoint
    found = Found()
    marks, placed = _certified("document"), _placed_tags("document")
    allowed = agent_doc_ids()
    for d in list_documents_endpoint():
        doc_id = str(d.get("doc_id") or "")
        if not doc_id or (allowed is not None and doc_id not in allowed):
            continue
        if not scope.allows("catalog") and (d.get("generated") or is_generated(doc_id)):
            continue
        # Includes uploads their owner scoped to a connection as well as older generated documents.
        conn = str(about_connection(d) or d.get("connection_id") or "")
        if conn and conn not in scope.connections:
            continue
        if not may_read(d):
            found.withheld += 1
            continue
        title = str(d.get("title") or d.get("filename") or doc_id)
        if conn and d.get("generated"):
            title = title.replace(f"{conn}/", f"{scope.connections[conn]}/", 1)   # its connection by name, not id
        found.items.append(settle(Item(
            kind="document", id=doc_id, name=title, line="Written by the platform" if d.get("generated") else "",
            connection_id=conn, connection_name=scope.connections.get(conn, ""),
            owner=str((d.get("access") or {}).get("owner") or ""), updated_at=str(d.get("uploaded_at") or ""),
            certification=marks.get(doc_id), href=_href("/", tab="documents", doc=doc_id)),
            scope, placed=placed.get(doc_id)))

    from pramanyx.knowledge.pages import published_pages
    for conn, page in published_pages(scope.connections):
        ref = "page:" + page.id
        if allowed is not None and ref not in allowed:
            continue
        found.items.append(Item(
            kind="document", id=ref, name=page.title, line=page.description, body=page.body,
            connection_id=conn, connection_name=scope.connections[conn], owner=page.owner,
            area=page.domain, area_how="its own" if page.domain else "", updated_at=page.updated_at,
            state="published", certification=marks.get(ref),
            detail={"page_id": page.id, "synonyms": page.synonyms},
            href=_href("/", tab="documents", conn=conn, page_id=page.id)))
    return found


def sheets(scope: Scope) -> Found:
    """The spreadsheets shared with the person; one that is not is counted, not listed."""
    from pramanyx.sheets import model, sharing
    found = Found()
    placed = _placed_tags("sheet")
    for s in model.list_sheets():
        if not sharing.level_of(s, scope.person).level:
            found.withheld += 1
            continue
        found.items.append(settle(Item(
            kind="sheet", id=s.id, name=s.name, line=f"{len(s.columns)} columns", connection_id=model.SHEETS_CONNECTION,
            owner=str(s.created_by or ""), updated_at=str(getattr(s.change, "at", "") or s.created_at or ""),
            href=_href("/", tab="spreadsheets", sheet=s.id)), scope, placed=placed.get(s.id)))
    return found


def trusted_queries(scope: Scope) -> Found:
    """Each connection's approved trusted queries, trimmed to the person's clearance as answers are."""
    from pramanyx.govern.retrieval_trim import tables_of_sql, trim_by_tables
    from pramanyx.semantic.trusted_queries import list_trusted
    found = Found()
    placed = _placed_tags("trusted_query")
    for conn, name in scope.connections.items():
        rows = list_trusted(conn)
        if not rows:
            continue
        trimmed = trim_by_tables(rows, lambda q: tables_of_sql(str(getattr(q, "sql", "") or "")), connection_id=conn)
        found.withheld += len(rows) - len(trimmed.kept)
        for q in trimmed.kept:
            qid = trusted_query_id(conn, q)
            found.items.append(settle(Item(
                kind="trusted_query", id=f"{conn}/{qid}", name=str(q.question), connection_id=conn,
                connection_name=name, state=str(getattr(q, "status", "") or "approved"),
                updated_at=str(getattr(q, "verified_at", "") or getattr(q, "updated_at", "") or ""),
                href=_href("/", tab="intelligence", layer="memory", conn=conn, trusted=qid),
                tables=sorted(tables_of_sql(str(getattr(q, "sql", "") or "")))), scope, placed=placed.get(f"{conn}/{qid}")))
    return found


def saved_queries(scope: Scope) -> Found:
    """The SQL Editor's saved queries on the connections in view, by name — opened in the SQL Editor (audit R9: a query a
    person saved could not be found again by its exact name in Discover or ⌘K). The same rows `GET /saved-queries`
    lists: a saved query is the connection's, as the editor's list is."""
    from pramanyx.savedquery.store import list_saved_queries
    from pramanyx.security.authz import org_visible_conn_ids
    found = Found()
    org = org_visible_conn_ids()
    placed = _placed_tags("saved_query")
    for q in list_saved_queries(None):
        if q.connection_id not in scope.connections or (org is not None and q.connection_id not in org):
            continue
        found.items.append(settle(Item(
            kind="saved_query", id=q.id, name=q.name, line="Saved in the SQL Editor", connection_id=q.connection_id,
            body=q.sql or "",
            connection_name=scope.connections[q.connection_id], updated_at=str(q.updated_at or q.created_at or ""),
            href=_href("/", tab="builder", conn=q.connection_id, query=q.id)), scope, placed=placed.get(q.id)))
    return found


#: kind → its reader. One place, so a new kind is one line and a test can stand any reader in.
READERS: dict[str, Callable[[Scope], Found]] = {
    "metric": metrics, "table": tables, "definition": definitions, "dashboard": dashboards, "canvas": canvases,
    "agent": agents, "schedule": schedules, "document": documents, "sheet": sheets, "trusted_query": trusted_queries,
    "saved_query": saved_queries,
}
