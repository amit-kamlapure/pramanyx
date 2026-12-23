"""One-time discovery for unclassified connections, independent of ongoing monitoring."""
import asyncio


def eligible(connection_id, scope, tables):
    from pramanyx.explorer.budget import standing
    from pramanyx.kernel.agents import is_enabled
    from pramanyx.ontology.dataset_layers import load_declared, propose_schema
    from pramanyx.ontology.visibility import excluded
    from pramanyx.workspace.store import workspace_for_connection

    workspace = workspace_for_connection(connection_id)
    if not all(is_enabled(agent, workspace) for agent in ("scout", "curator")):
        return False
    declared = load_declared(connection_id, scope)
    if declared["schema"] or declared["tables"] or excluded(connection_id, scope) is not None:
        return False
    # A suggestion is never a declaration. Leave technical datasets to the owner.
    return (bool(tables) and propose_schema(scope, tables).layer in {"business", "uploads"}
            and not standing(connection_id)["spent_out"])


async def discover(explorer, tables, columns, reason):
    from pramanyx.business_profile.infer import get_or_infer
    from pramanyx.db.registry import get_meta
    from pramanyx.llm.provider import resolve_binding
    from pramanyx.routers._shared import layer_scope

    conn = explorer.connection_id
    schema = explorer.schema_name
    scope = layer_scope(conn, schema)
    description = {
        name: [(col, str(getattr(spec, "dtype", "") or ""))
               for col, spec in columns.get(name, {}).items()]
        for name in tables
    }
    if getattr(explorer, "_turned_off", 0) or not eligible(conn, scope, description):
        return reason
    explorer._journal("exploration.phase", {"phase": "onboarding"})
    await asyncio.to_thread(explorer._conn.build_intelligence)
    if not resolve_binding("coder")[1]:
        return "Structure learned. Choose a model in Settings to suggest business metrics."
    if not eligible(conn, scope, description):
        return reason
    # Match the profile key used by the questions pass and Semantic Layer.
    profile_schema = schema or (get_meta(conn) or {}).get("schema_name") or None
    profile = await asyncio.to_thread(get_or_infer, conn, profile_schema)
    if profile is None:
        return "Business analysis did not finish. Check model settings and retry exploration."
    return "Business profile ready. Review suggested metrics in Semantic Layer."
