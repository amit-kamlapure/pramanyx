"""Private, read-only knowledge lookups. No conversation records, prompts, embedding calls or SQL execution."""
from __future__ import annotations

from fastapi import HTTPException

from pramanyx.discover.items import Found, Item, Scope
from pramanyx.discover.knowledge import apply_clearances, excerpt
from pramanyx.discover.search import search, words_of


def _inside(scope, item: Item) -> bool:
    """Require evidence that a data asset fits the selected canvas, including every table a metric reads."""
    from pramanyx.govern.retrieval_trim import tables_of_sql

    if item.kind == "table":
        refs = [(item.detail.get("schema"), item.name)]
    elif item.kind == "metric":
        refs = [(schema, table) for _, schema, table in item.backing]
        refs.extend(("", t) for t in tables_of_sql(item.detail.get("formula") or ""))
    elif item.kind == "trusted_query":
        refs = [("", t) for t in item.tables]
    elif item.kind == "saved_query":
        refs = [("", t) for t in tables_of_sql(item.body)]
    else:
        return False  # no verified table lineage for a dashboard, schedule, agent or sheet

    def parts(name):
        return [p.strip('"[]` ').casefold() for p in name.split(".")]

    own = (scope.schema_name or "").casefold()
    allowed = [parts(t) for t in scope.tables]
    for schema, table in refs:
        path = parts(table)
        db = path[-2] if len(path) > 1 else (schema or own).casefold()
        if not path[-1] or (own and db != own):
            return False
        if allowed and not any(t[-1] == path[-1] and (len(t) == 1 or db == t[-2]) for t in allowed):
            return False
    return bool(refs)


def lookup(scope: Scope, q: str, connection_id: str, canvas_id: str, agent_id: str) -> dict:
    from pramanyx.canvas import sharing
    from pramanyx.canvas.store import get_canvas
    from pramanyx.canvas.models import CanvasScope
    from pramanyx.govern.retrieval_trim import caller_clearances
    from pramanyx.govern.tags import check
    from pramanyx.knowledge.indexer import is_generated
    from pramanyx.metastore.models import catalog_securable
    from pramanyx.security.authz import get_principal

    unavailable = HTTPException(403, "This knowledge scope is unavailable. Reopen an accessible source.")
    canvas = None
    scopes = []
    allowed_docs = None
    if not check(catalog_securable(connection_id), caller_clearances()).allowed:
        raise unavailable
    if agent_id:
        from pramanyx.custom_agents import get_agent
        agent = get_agent(agent_id)
        if (not agent or not agent.enabled or agent.connection_id not in ("", connection_id)
                or (agent.workspace_id and agent.workspace_id != scope.workspace_id)):
            raise unavailable
        allowed_docs = set(agent.doc_ids)
        if agent.schema_scope:
            scopes.append(CanvasScope(connection_id=connection_id, schema_name=agent.schema_scope))
    if canvas_id:
        canvas = get_canvas(canvas_id)
        if not canvas or len(canvas.scopes) != 1 or canvas.primary_connection_id != connection_id:
            raise unavailable
        try:
            sharing.require(canvas, scope.person, sharing.VIEW,
                            curator=sharing.is_curator(get_principal(scope.request)))
        except sharing.NotShared:
            raise unavailable from None
        scopes.extend(canvas.scopes)
        # A restricted canvas cannot be used to reach even an unbound, pinned document.
        anchor = Item("canvas", canvas.id, canvas.name, connection_id=connection_id,
                      backing=[(connection_id, s.schema_name or "", t) for s in canvas.scopes for t in (s.tables or [""])])
        checked = Found(items=[anchor])
        apply_clearances(scope, {"canvas": checked})
        if not checked.items:
            raise unavailable

    def visible(item: Item) -> bool:
        if item.kind == "document":
            if is_generated(item.id) or (item.certification or {}).get("status") == "deprecated":
                return False
            if allowed_docs is not None and item.id not in allowed_docs:
                return False
            # An unbound upload can accompany a canvas only when pinned. A pin cannot grant access.
            return item.connection_id == connection_id or (not item.connection_id and (not canvas or item.id in canvas.doc_ids))
        if item.connection_id != connection_id:
            return False
        if item.kind == "canvas" and canvas:
            return item.id == canvas.id and all(not s.schema_name or s.schema_name == canvas.scopes[0].schema_name
                                                for s in scopes)
        if item.kind == "definition":
            return True  # the connection's published vocabulary and this person's own drafts
        return all(_inside(s, item) for s in scopes)

    result = search(scope, q, eligible=visible, by_meaning=False, limit=8)
    sources = []
    for item in result["items"]:
        citation = item["citation"]
        sources.append({**citation, "excerpt": citation.get("excerpt") or excerpt(item["line"], words_of(q)),
                        "matched": item["matched"]})
    return {"private": True, "connection_id": connection_id, "connection": scope.connections[connection_id],
            "canvas_id": canvas_id, "canvas": canvas.name if canvas else "", "sources": sources,
            "total": result["total"], "withheld": bool(result["withheld"]), "said": result["said"]}
