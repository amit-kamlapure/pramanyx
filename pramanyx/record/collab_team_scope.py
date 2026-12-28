"""Keep personal cache keys out of new, unrestricted team discussions only."""
from pramanyx.db.metric_snapshot import source_fingerprint


def shared_scope(connection, scope, ledger, original):
    """Keep restricted, unverified and previously populated partitions intact."""
    org, workspace, who, policy = scope
    if not who.startswith("user:") or not policy.startswith("rp:"):
        return original

    from pramanyx.cloud.releases import production
    from pramanyx.db.connection import result_cache_tenancy
    from pramanyx.kernel.registries import object_policies
    from pramanyx.ontology import security, security_sql, store
    from pramanyx.org.context import current_user_id
    from pramanyx.rbac import directory, offboarding
    from pramanyx.record.private_channels import channel_access_partition

    user = current_user_id()
    if not user or who != "user:" + user or security.reader().principals != [who]:
        return original
    # Only the known personal object-cache partition can be narrowed to a
    # team policy. Never substitute this key in a query cache or private inbox.
    reader = object_policies.tenancy()
    if not reader or reader != security_sql.tenancy_words() or production().get("denied"):
        return original
    person = directory.person(org, user)
    partition = channel_access_partition(org, user)
    if (not partition or partition[1] or (person and not person.active)
            or offboarding.disabled(org, user) or policy != result_cache_tenancy()):
        return original
    schemas = store.built_schemas(connection)
    if not schemas:
        return original
    for schema in schemas:
        graph = store.load_latest_ontology(connection, schema)
        if not graph or not graph.entities or any(
                entity.row_policies or entity.sensitive for entity in graph.entities.values()):
            return original
    # Never merge old messages, expose them to a different reader or strand
    # an existing watch under a newly derived channel key.
    for kind in ("mission_post", "mission_channel"):
        if ledger.artifacts_by_key_prefix(f"{kind}:{original}:", kind=kind, limit=1):
            return original
    return source_fingerprint(["team-unrestricted-v1", org, workspace, connection, partition])
