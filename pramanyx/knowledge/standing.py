"""Reader-private standing synthesis. No period editions or publication state live here."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from fastapi import HTTPException

from pramanyx.org import context
from pramanyx.security import authz
from pramanyx.workspace.context import current_workspace_id


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def _deny():
    raise HTTPException(403, "Standing Briefing withheld. Check your current access and refresh.")


def canvas_for_reader(canvas_id: str):
    from pramanyx.canvas import sharing, store
    canvas = store.get_canvas(canvas_id)
    if not canvas:
        raise HTTPException(404, "Canvas not found")
    user = context.current_user_id() or authz.caller()
    principal = authz.Principal(user_id=user, org_id=context.current_org_id())
    if authz.require_identity_enabled():
        authz.check_owner("canvas", canvas_id, principal)
    try:
        sharing.require(canvas, "user:" + user, curator=sharing.is_curator(principal))
    except sharing.NotShared as exc:
        raise HTTPException(403, str(exc)) from None
    return canvas


def canvas_rows(canvas, rows):
    """Hold historical exploration results to the tables the canvas allows today."""
    from pramanyx.db.doors import Held
    from pramanyx.trust.lineage_edges import dialect_for_connection

    scope = canvas.scopes[0]
    if not (scope.tables or scope.schema_name):
        return rows
    held = Held(canvas.name, tuple(scope.tables), scope.schema_name)
    dialect = dialect_for_connection(scope.connection_id)
    return [f for f in rows if f.get("sql") and not held.outside(f["sql"], dialect)]


def _reader() -> str:
    from pramanyx.db.connection import result_cache_tenancy
    user = context.current_user_id()
    signed = authz.require_identity_enabled()
    if signed and user in ("", "anonymous", "*"):
        _deny()
    tenancy = result_cache_tenancy()
    if (signed and not tenancy) or (tenancy or "").startswith("rp-blocked:"):
        _deny()
    return _digest([context.current_org_id(), current_workspace_id(), signed, user, authz.caller(), tenancy])


def cache_key(scope: str, reader: str) -> str:
    if not scope or "#" in scope:
        _deny()
    # Keep the bare store key for the unbound, single-operator local builder. Even
    # there an unstamped legacy row cannot establish who generated it.
    if not (context.current_actor() or context.current_user_id() or current_workspace_id()
            or authz.require_identity_enabled()):
        return scope
    return f"{scope}#standing:{reader}"


@dataclass(frozen=True)
class Reading:
    connection: str
    scope: str
    reader: str
    inputs: str
    local_chains: bool

    @classmethod
    def bind(cls, connection, scope, findings, macro):
        # The prompt includes uncited findings, patterns derived from them, and held-back
        # material. A matching set of citation IDs alone cannot authorize the text.
        canvas_scope = None
        if scope.startswith("canvas:"):
            canvas_scope = canvas_for_reader(scope.partition(":")[2]).scopes[0].model_dump()
        # Link summaries have neither reader provenance nor canvas table evidence.
        # Stamp the decision so older caches containing unscoped text cannot replay.
        local_chains = (canvas_scope is None and not authz.require_identity_enabled()
                        and not context.current_user_id() and authz.caller() == authz.local_operator())
        return cls(connection, scope, _reader(), _digest([findings, macro, canvas_scope]), local_chains)

    def metric_moves(self, provider):
        if not self.scope.startswith("canvas:"):
            return provider()
        from pramanyx.canvas.scope import holding_its_canvas
        canvas_id = self.scope.partition(":")[2]
        with holding_its_canvas(self.connection, canvas_id):
            moves = provider() or []
        # A result-cache hit bypasses the SQL execution door.
        return canvas_rows(canvas_for_reader(canvas_id), moves)

    def check(self, queries: list[str], findings: dict) -> None:
        """Repeat live checks after a slow generation and before replaying any text."""
        from pramanyx.db.connection import result_cache_tenancy
        from pramanyx.explorer.access import visible_findings
        from pramanyx.metastore.sync import require_visible
        from pramanyx.ontology.visibility import findings_left_out, schema_off
        from pramanyx.security.authz import Principal, check_owner

        if self.reader != _reader():
            _deny()
        require_visible(self.connection)
        if authz.require_identity_enabled():
            check_owner("connection", self.connection, Principal(
                user_id=context.current_user_id(), org_id=context.current_org_id()))
        rows = [f for group in findings.values() for f in group]
        if self.scope.startswith("canvas:"):
            canvas = canvas_for_reader(self.scope.partition(":")[2])
            # Include materialized moves on replay, even if the brief never cited them.
            sources = rows + [{"sql": sql} for sql in queries]
            if canvas.primary_connection_id != self.connection or len(canvas_rows(canvas, sources)) != len(sources):
                _deny()
            schema = canvas.scopes[0].schema_name
        else:
            schema = self.scope.removeprefix(self.connection + ":") if self.scope != self.connection else None
        if schema_off(self.connection, schema):
            _deny()
        # Table grants and object rules may change without changing the user's
        # groups or role. Check every source, including uncited prompt material.
        if rows and (visible_findings(self.connection, rows, schema).withheld
                     or findings_left_out(self.connection, findings, default_schema=schema)[1]):
            _deny()
        if queries:
            # Additional measured moves can appear in the prompt without ever
            # being cited. Reapply both clearance and current SQL policy to them.
            token = result_cache_tenancy()
            items = [{"sql": sql, "policy_scope": token} for sql in queries]
            if (visible_findings(self.connection, items, schema).withheld
                    or findings_left_out(self.connection, {"moves": items}, default_schema=schema)[1]):
                _deny()

    def seal(self, brief: dict, queries: list[str], findings: dict) -> dict:
        self.check(queries, findings)
        return {**brief, "_standing": {**vars(self), "queries": queries}}

    def open(self, entry: dict, findings: dict) -> dict | None:
        stamp = entry.get("_standing")
        if not isinstance(stamp, dict) or any(stamp.get(k) != v for k, v in vars(self).items()):
            return None
        self.check(stamp["queries"], findings)
        return {k: v for k, v in entry.items() if k != "_standing"}


def peek(scope: str, store) -> dict | None:
    """Resolve the live source through the same filters as the POST, without synthesis."""
    reader = _reader()
    entry = store.get(cache_key(scope, reader))
    stamp = entry.get("_standing") if isinstance(entry, dict) else None
    if not isinstance(stamp, dict) or stamp.get("reader") != reader or stamp.get("scope") != scope:
        return None
    from pramanyx.routers.exploration import standing_inputs
    connection = stamp["connection"]
    findings, macro = standing_inputs(connection, scope)
    if not findings:
        return None
    return Reading.bind(connection, scope, findings, macro).open(entry, findings)


def shared_finding(payload: dict) -> dict:
    """Legacy synthesis copied sentences into a shared dossier without reader provenance."""
    dossier = payload.get("dossier")
    if not dossier or "narrative" not in dossier or dossier.get("narrative_source") == "period":
        return payload
    return {**payload, "dossier": {k: v for k, v in dossier.items() if k != "narrative"}}


def finding_for_reader(connection: str, finding_id: str, payload: dict) -> dict:
    """Project a private sentence onto the authorized receipt without changing its history."""
    from pramanyx.knowledge.briefing import attributed_sentences, peek_briefing

    payload = shared_finding(payload)
    dossier = payload.get("dossier")
    if not dossier or dossier.get("narrative"):
        return payload
    sql = dossier.get("sql") or payload.get("sql")
    schema = payload.get("schema_name") or dossier.get("schema_name")
    scopes = [connection]
    if schema:
        scopes.insert(0, f"{connection}:{schema}")
    for scope in scopes:
        entry = peek_briefing(scope) or {}
        for cite in entry.get("citations") or []:
            if sql and cite.get("insight_id") == finding_id and cite.get("sql") == sql:
                text = attributed_sentences(entry["narrative"]).get(cite.get("ref"))
                if text:
                    return {**payload, "dossier": {**dossier, "narrative": text}}
    return payload
