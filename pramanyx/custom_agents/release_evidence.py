"""Read-only inputs to the custom agent release check. Never open a model or warehouse."""

from __future__ import annotations

import logging
import sys

from pramanyx.custom_agents.models import UserAgent
from pramanyx.db.metric_snapshot import source_fingerprint

logger = logging.getLogger(__name__)
_VERSION = 1


def _grants(agent: UserAgent, org: str, workspace: str | None) -> dict:
    from pramanyx.govern.tag_store import list_tags, tags_for
    from pramanyx.metastore import models, store
    from pramanyx.ontology.security import reader
    from pramanyx.rbac.groups import groups_of

    principal = models.agent_principal(agent.id)
    groups = {p: sorted(ids) for p, ids in reader().groups.items()}
    groups[principal] = sorted(groups_of(org, principal))
    parties = set(groups) | {models.group_principal(g) for ids in groups.values() for g in ids}
    if workspace:
        parties.add(models.workspace_principal(workspace))

    conn = agent.connection_id
    targets = {models.catalog_securable(conn), models.thing_securable("agent", agent.id)}
    prefixes = (f"schema:{conn}.", f"table:{conn}.")
    tags = [tag for target in targets for tag in tags_for(target, org_id=org)]
    for prefix in prefixes:
        tags.extend(t for t in list_tags(securable_prefix=prefix, org_id=org, limit=sys.maxsize)
                    if t.securable.startswith(prefix))
    targets.update(models.domain_securable(t.value) for t in tags if t.key == "domain")
    grants = sorted((g.principal, g.securable, g.privilege, g.source)
                    for g in store.list_grants(org_id=org) if g.principal in parties
                    and (g.securable in targets or g.securable.startswith(prefixes)))
    return {"groups": groups, "grants": grants,
            "tags": sorted((t.securable, t.key, t.value) for t in tags if t.key in {"tier", "pii", "domain"})}


def _access(agent: UserAgent) -> dict:
    from pramanyx.db.connection import result_cache_tenancy
    from pramanyx.db.registry import list_connections
    from pramanyx.govern.guardrails import KV_STORE, GuardrailPolicy, policy_for
    from pramanyx.govern.retrieval_trim import caller_clearances
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.metastore.sync import accessible_catalog_ids
    from pramanyx.ontology.visibility import connection_exclusions
    from pramanyx.org.context import current_org_id, current_user_id
    from pramanyx.rbac.store import roles_for_user
    from pramanyx.security.authz import require_identity_enabled
    from pramanyx.semantic.answer_comparison import receipt_owner
    from pramanyx.workspace.context import current_workspace_id

    org, user, workspace = current_org_id(), current_user_id(), current_workspace_id()
    conn = agent.connection_id
    if require_identity_enabled() and (not user.strip() or user == "anonymous"):
        raise ValueError("Identity unavailable")
    if (agent.owner and agent.owner != org) or (agent.workspace_id and agent.workspace_id != workspace):
        raise ValueError("Agent out of scope")
    visible = accessible_catalog_ids(workspace)
    if not conn or (visible is not None and conn not in visible):
        raise ValueError("Catalog out of scope")
    catalog = next(c for c in list_connections(org_id=org) if c["id"] == conn)
    tenancy = result_cache_tenancy()
    if (tenancy or "").startswith("rp-blocked:"):
        raise ValueError("Policy unavailable")
    # A worker's runtime policy cache can lag an admin edit on another worker.
    policy = GuardrailPolicy.from_dict(Ledger.default().kv_get(KV_STORE, agent.id))
    if policy != policy_for(agent.id):
        raise ValueError("Guardrails out of sync")
    return {
        "owner": receipt_owner(), "identity_required": require_identity_enabled(),
        "workspace": workspace, "agent_workspace": agent.workspace_id,
        "catalog": [conn, catalog["conn_type"], catalog.get("schema_name")],
        "roles": roles_for_user(org, user) if user else [],
        "grants": _grants(agent, org, workspace),
        "tenancy": tenancy, "clearances": sorted(caller_clearances()),
        "excluded": {s: sorted(tables) for s, tables in connection_exclusions(conn).items()},
        "guardrails": policy.to_dict(), "tools": sorted(agent.tool_grants),
    }


def _model(_agent: UserAgent) -> dict:
    from pramanyx.llm.provider import current_run_temperature, resolve_binding

    coder = resolve_binding("coder")
    if not coder[0] or not coder[1]:
        raise ValueError("No coder binding")
    return {"coder": coder, "fast": resolve_binding("fast"), "temperature": current_run_temperature()}


def _definitions(agent: UserAgent) -> dict:
    from pramanyx.ontology import release, release_journal
    from pramanyx.ontology.overrides import override_scopes
    from pramanyx.record.claims import one_reading
    from pramanyx.record.writers import definitions
    from pramanyx.semantic.execution_plan import definition_digest
    from pramanyx.semantic.glossary import connection_glossary
    from pramanyx.semantic.metrics import list_metrics
    from pramanyx.semantic.trusted_queries import list_trusted

    conn = agent.connection_id
    # Publication takes the schema lock BEFORE the assurance lock. Read committed
    # manifests here, never acquire a schema lock while holding assurance.
    scopes = ({agent.schema_scope} if agent.schema_scope
              else set(override_scopes(conn)) | {release.connection_scope(conn)})
    published = {}
    for scope in scopes:
        release_journal.require_idle(conn, scope)
        manifest = release.current(conn, scope)
        if manifest:
            published[scope] = [manifest["id"], manifest["hash"]]
    metrics = list_metrics(connection_id=conn, schema_name=agent.schema_scope or None)
    # one_reading pages the ledger. Do not silently sign the first 500 terms.
    with one_reading():
        terms = definitions(conn, limit=sys.maxsize)
    return {
        "ontology": published,
        "glossary": connection_glossary(conn),
        "metrics": sorted(definition_digest(m) for m in metrics if m.status == "approved"),
        "terms": sorted((c.key, c.version, c.statement.text) for c in terms if c.tier == "approved"),
        "queries": sorted((q.id, q.version, q.question, q.sql, q.tables, q.tags, q.note) for q in list_trusted(conn)),
    }


def _brief(agent: UserAgent) -> list:
    from pramanyx.custom_agents.context import agent_brief_for

    return [agent.id, agent.name, agent.purpose, agent_brief_for(agent)]


_INPUTS = {"access": _access, "model": _model, "definitions": _definitions, "brief": _brief}


def capture(agent: UserAgent) -> dict:
    """Store only input fingerprints in last_eval. Never compare two failed reads as equal."""
    stamp: dict = {"version": _VERSION}
    for key, read in _INPUTS.items():
        try:
            stamp[key] = source_fingerprint(read(agent))
        except Exception as exc:
            logger.warning("Cannot verify agent release %s (%s)", key, type(exc).__name__)
            stamp[key] = None
            if key == "access":
                break  # do not inspect definitions outside the caller's scope
    return stamp


def seal(start: dict, end: dict) -> dict:
    """A mixed run cannot qualify even if a later check sees the original inputs."""
    return {**start, "unstable": [k for k in _INPUTS if start.get(k) != end.get(k)]}


def freshness(agent: UserAgent, report: dict) -> dict[str, str]:
    stamp = report.get("release_evidence")
    if not isinstance(stamp, dict) or stamp.get("version") != _VERSION:
        return {k: "missing" for k in _INPUTS}
    now = capture(agent)
    states = {}
    for key in _INPUTS:
        if not now.get(key):
            states[key] = "unavailable"
        elif not stamp.get(key):
            states[key] = "missing"
        elif not isinstance(stamp.get("unstable"), list) or key in stamp["unstable"]:
            states[key] = "unstable"
        elif key == "model" and stamp.get("fallback"):
            states[key] = "fallback"
        elif stamp[key] != now[key]:
            states[key] = "changed"
        else:
            states[key] = "current"
    return states
