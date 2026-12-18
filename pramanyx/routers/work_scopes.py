"""Bind explicit business names to independent, checked scopes before planning."""

from __future__ import annotations

import re

from fastapi import HTTPException, Response

from pramanyx.agent import group_match
from pramanyx.agent.source_scope import unreachable_sources
from pramanyx.canvas import sharing
from pramanyx.canvas.scope import resolve_execution_scope
from pramanyx.canvas.store import get_canvas, list_canvases
from pramanyx.db.registry import list_connections
from pramanyx.licensing import Capability, has_capability
from pramanyx.metastore import accessible_catalog_ids
from pramanyx.org.context import current_org_id
from pramanyx.rbac.agent_gate import is_agent_request
from pramanyx.routers import goal_teams as teams
from pramanyx.routers import work_identities
from pramanyx.security.authz import acting_person, get_principal, refuse_if_foreign
from pramanyx.workspace.context import current_workspace_id

UNAVAILABLE = "I couldn’t verify every source. Name each accessible Data Canvas in this workspace."
PINNED = "To compare from a Data Canvas, name the second canvas so each uses its own approved tables."


def bind(connection, canvas_id, schema, request):
    principal = get_principal(request)
    refuse_if_foreign("connection", connection, principal)
    if not has_capability(Capability.DEEP_ANALYSIS, conn_id=connection):
        raise HTTPException(403, "Deep analysis is unavailable for this source.")
    canvas = None
    if canvas_id:
        canvas = get_canvas(canvas_id)
        if (
            not canvas
            or len(canvas.scopes) != 1
            or canvas.primary_connection_id != connection
        ):
            raise HTTPException(403, UNAVAILABLE)
        try:
            sharing.require(
                canvas,
                acting_person(principal),
                sharing.VIEW,
                curator=sharing.is_curator(principal),
            )
        except sharing.NotShared:
            raise HTTPException(403, UNAVAILABLE) from None
        scope = resolve_execution_scope(connection, canvas_id)
        saved = canvas.scopes[0]
        if (
            scope.connection_id,
            scope.canvas_name,
            scope.declared_schema,
            scope.tables,
        ) != (connection, canvas.name, saved.schema_name, tuple(saved.tables)):
            raise HTTPException(409, UNAVAILABLE)
        schema = scope.eff_schema
    ctx = teams.access(connection, request, Response())
    if canvas:
        ctx.update(name=canvas.name, canvas_id=canvas.id, held=scope.held())
    if canvas or schema:
        ctx["schema"] = schema
        ctx["catalog"] = teams.current_catalog(ctx)
        ctx["revision"] = teams.revision(ctx["catalog"])
        ctx["owner"] = teams.digest([ctx["owner"], canvas_id, schema])
    return ctx


def names(question, connection, active_canvas):
    """Longest whole names win. Short aliases alone never grant a second read."""
    active_canvas = active_canvas or None
    allowed = accessible_catalog_ids(current_workspace_id()) or set()
    options = {}

    def add(name, conn, canvas):
        key = (name or "").strip().casefold()
        if len(key) >= 4 and key not in {
            "default",
            "main",
            "data",
            "workspace",
            "sales",
            "orders",
            "customers",
            "demo",
        }:
            options.setdefault(key, set()).add((conn, canvas))

    for c in list_canvases(include_legacy=False):
        if c.primary_connection_id in allowed:
            add(c.name, c.primary_connection_id, c.id)
    for c in list_connections(org_id=current_org_id()):
        if c["id"] in allowed and not c.get("builtin"):
            add(c.get("name"), c["id"], None)

    if not options:
        return [(connection, active_canvas)], question
    pattern = re.compile(
        r"(?<!\w)(?:"
        + "|".join(re.escape(k) for k in sorted(options, key=len, reverse=True))
        + r")(?!\w)",
        re.I,
    )
    selected = [(connection, active_canvas)]
    matching = group_match.requested(question)

    def collect(m):
        ids = options.get(m[0].casefold(), set())
        if len(ids) != 1:
            raise HTTPException(
                409, "That source name is ambiguous. Use a unique canvas name."
            )
        conn, canvas = next(iter(ids))
        existing = [pair for pair in selected if pair[0] == conn]
        if not existing:
            selected.append((conn, canvas))
        elif canvas and (conn, canvas) not in existing:
            if (conn, None) in existing:
                selected[selected.index((conn, None))] = (conn, canvas)
            elif matching:
                # Two explicitly named canvases remain separate even on one
                # connection. Each gets its own sharing check, catalog and hold.
                selected.append((conn, canvas))
            else:
                raise HTTPException(409, "Choose one canvas per connection.")
        return " "

    remainder = pattern.sub(collect, question)
    return selected, remainder


def resolve(req, request, connection):
    text = (req.work_context + "\n" + req.question).strip()
    selected, remaining = names(text, connection, req.canvas_id)
    if req.work_context and (req.work_mode != "candidate" or len(selected) < 2):
        raise HTTPException(409, UNAVAILABLE)
    if not selected or len(selected) > 4:
        raise HTTPException(
            409, "Choose up to four accessible sources, including the active source."
        )
    if req.canvas_id and any(not c for _, c in selected):
        raise HTTPException(409, PINNED)
    if len(selected) > 1 and is_agent_request(request):
        raise HTTPException(403, UNAVAILABLE)
    scopes = []
    for conn, canvas in selected:
        schema = (
            req.schema_name
            if conn == connection
            and req.schema_name != "*"
            and (not req.canvas_id or canvas == req.canvas_id)
            else None
        )
        ctx = bind(conn, canvas, schema, request)
        if conn == connection and schema and canvas and ctx.get("schema") != schema:
            raise HTTPException(409, "That canvas is outside the selected dataset.")
        scopes.append(ctx)
    # A dataset alias inside an approved metric does not select another warehouse.
    # Strip only complete, locally approved titles after source names were resolved.
    for ctx in scopes:
        for metric in ctx["catalog"]:
            for title in [metric["label"], metric["id"].split(".")[-1]]:
                if title:
                    remaining = re.sub(
                        r"(?<!\w)" + re.escape(title) + r"(?!\w)",
                        " ",
                        remaining,
                        flags=re.I,
                    )
    allow_shorthand = (
        len(selected) == 1 and not req.work_context and not group_match.requested(text)
        and text == remaining
    )
    if unreachable_sources(remaining, connection, strict=True, allow_shorthand=allow_shorthand):
        raise HTTPException(409, PINNED if req.canvas_id else UNAVAILABLE)
    command = work_identities.command(req.question, req.work_context, scopes)
    if command:
        scopes[0]["identity"] = command
        return scopes
    if any(not c["catalog"] for c in scopes) and (
        len(scopes) > 1 or req.work_mode == "teams"
    ):
        raise HTTPException(
            409,
            "At least one source has no approved measures in scope. No figures were combined.",
        )
    identity = group_match.resolve(
        req.question,
        req.work_context,
        scopes,
        lookup=work_identities.lookup,
    )
    if identity:
        scopes[0]["identity"] = identity
    return scopes


def signature(scopes):
    return teams.digest(
        [
            (
                s["connection"],
                s.get("canvas_id"),
                s.get("held"),
                s["name"],
                s["owner"],
                s["revision"],
                s["model"],
                s.get("identity"),
            )
            for s in scopes
        ]
    )
