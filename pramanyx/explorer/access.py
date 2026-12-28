"""Current reader checks shared by stored finding lists and their receipts."""
from __future__ import annotations


def can_read(connection_id: str, finding: dict) -> bool:
    from pramanyx.db.connection import result_cache_tenancy, result_replay_allowed

    try:
        dossier = finding.get("dossier") or {}
        token = dossier.get("policy_scope", finding.get("policy_scope"))
        sql = dossier.get("sql") or finding.get("sql") or ""
        current = result_cache_tenancy()
        if token != current:
            # Older, unmarked localhost findings have no reader stamp. Only
            # the local operator may read them and today's SQL must pass unchanged.
            from pramanyx.security.authz import caller, local_operator, require_identity_enabled
            from pramanyx.org.context import current_user_id
            if ("policy_scope" in finding or "policy_scope" in dossier or token is not None
                    or not current or not current.startswith("os:") or require_identity_enabled()
                    or current_user_id() or caller() != local_operator()):
                return False
        return (current is None or bool(sql)) and result_replay_allowed(connection_id, sql, current)
    except Exception:
        return False


def visible_findings(connection_id: str, items: list[dict], schema: str | None):
    """Scope both the flat list and the domain list before rendering summaries."""
    from pramanyx.govern.retrieval_trim import tables_of_sql, trim_by_tables
    from pramanyx.ontology.security_sql import history_snapshot
    from pramanyx.metastore.sync import require_visible

    require_visible(connection_id)
    def tables(f):
        return ((f.get("signature") or {}).get("tables")
                or tables_of_sql(str((f.get("dossier") or {}).get("sql") or f.get("sql") or "")))
    trimmed = trim_by_tables(items, tables, connection_id=connection_id, schema_name=schema or "")
    with history_snapshot(connection_id):
        candidates, trimmed.kept = trimmed.kept, []
        for item in candidates:
            (trimmed.kept if can_read(connection_id, item) else trimmed.withheld).append(item)
    return trimmed
