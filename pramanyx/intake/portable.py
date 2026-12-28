"""Review and resolve portable definitions against live destination metadata."""

from __future__ import annotations

import json
from contextlib import closing

from fastapi import HTTPException

from pramanyx.metastore import store
from pramanyx.metastore.sync import require_visible
from pramanyx.org.context import current_org_id
from pramanyx.rbac import groups
from pramanyx.rbac.permissions import Permission
from pramanyx.rbac.resolver import bootstrappable, has_permission
from pramanyx.security.authz import check_owner, get_principal
from pramanyx.semantic.portable import (
    PortableBinding,
    PortableDefinition,
    Period,
    compile_period,
    canonical_hash,
    meaning,
)
from pramanyx.workspace.context import current_workspace_id


def destination(request, conn_id, *, admin=False):
    from pramanyx.workspace.catalog_access import reader_for

    actor = get_principal(request)
    org, ws = current_org_id(), current_workspace_id()
    reader = reader_for(request)
    if (
        not actor
        or not bootstrappable(actor)
        or actor.org_id != org
        or not ws
        or not reader
        or reader.agent
        or not reader.permits(ws)
    ):
        raise HTTPException(403, "Sign in and choose an authorized workspace.")
    if admin and not has_permission(actor, Permission.ADMIN_MANAGE_ORG):
        raise HTTPException(403, "An administrator must map the destination.")
    check_owner("connection", conn_id, actor)
    require_visible(conn_id)
    return (org, ws, conn_id), actor


def stamps(org, b):
    result = {}
    for role, key in b.groups.items():
        group = groups.get_group(org, key)
        if group and group.created_at:
            result[role] = group.created_at
    return result


def scopes(org, user, row):
    b = PortableBinding.model_validate_json(row["binding"])
    d = PortableDefinition.model_validate_json(row["definition"])
    live = stamps(org, b)
    if live.keys() != set(d.access) | {d.owner_requirement} or live != json.loads(
        row["group_stamps"]
    ):
        return set()
    member = groups.groups_of(org, "user:" + user)
    return {key for key in d.access if b.groups[key] in member}


def statement(request, conn_id, p: Period, *, verify_fields=True):
    dest, actor = destination(request, conn_id)
    row = store.current_definitions(*dest).get(p.id)
    rights = scopes(dest[0], actor.user_id, row) if row else set()
    if (
        not rights
        or row["revision"] != p.revision
        or not has_permission(actor, Permission.ANALYSIS_RUN)
    ):
        raise HTTPException(403, "Definition unavailable under current access.")
    b = PortableBinding.model_validate_json(row["binding"])
    d = PortableDefinition.model_validate_json(row["definition"])
    if verify_fields and inspect_binding(
        d, b, live_fields(conn_id, b), stamps(dest[0], b)
    ):
        raise HTTPException(
            409, "The destination changed. Check the field and policy mapping."
        )
    try:
        return compile_period(d, b, p, rights), b.schema_name
    except ValueError as exc:
        raise HTTPException(
            422, "Check the period and cutoff against the definition."
        ) from exc


def live_fields(conn_id, b):
    from pramanyx.db.connection import open_connection_for
    from pramanyx.db.registry import get_conn_type

    kind = get_conn_type(conn_id)
    if kind not in {"duckdb", "postgres"}:
        raise HTTPException(422, "Live binding is available for DuckDB and PostgreSQL.")
    result = {}
    try:
        with closing(open_connection_for(conn_id)) as db:
            for name, table in b.tables.items():
                # Both identifiers are restricted to ASCII letters, digits and underscore.
                sql = (
                    "SELECT column_name, data_type FROM information_schema.columns "
                    f"WHERE table_schema = '{b.schema_name}' AND table_name = '{table.table}' "
                    "AND table_catalog = current_database()"
                )
                if kind == "duckdb":
                    _, rows, _ = db.raw_execute(sql)
                else:
                    rows = db.execute("columns", sql, internal=True).rows
                result[name] = {str(k): str(t).lower() for k, t in rows}
    except Exception as exc:
        raise HTTPException(409, "Could not verify destination column types.") from exc
    return result


def inspect_binding(d, b, columns, group_stamps):
    issues = []
    if len({t.table.lower() for t in b.tables.values()}) != len(b.tables):
        issues.append("Each source needs a distinct table.")
    for name in sorted(set(d.sources) ^ set(b.tables)):
        issues.append(f"Unmatched source {name}")
    allowed = {
        "integer": {"integer", "bigint", "smallint"},
        "text": {"varchar", "character varying", "text"},
        "date": {"date"},
    }
    for name, source in d.sources.items():
        if name not in b.tables:
            continue
        table = b.tables[name]
        if len(set(table.columns.values())) != len(table.columns):
            issues.append(f"Ambiguous mapping in {name}")
        for k in sorted(table.columns.keys() - source.fields.keys()):
            issues.append(f"Unknown field {name}.{k}")
        for k, t in source.fields.items():
            physical = table.columns.get(k)
            actual = columns.get(name, {}).get(physical)
            if not actual:
                issues.append(f"Missing field {name}.{k}")
            elif actual not in allowed[t]:
                issues.append(f"Type mismatch {name}.{k} needs {t}")
    required = set(d.access) | {d.owner_requirement}
    for key in sorted((required ^ set(b.groups)) | (required - group_stamps.keys())):
        issues.append(f"Map {key} to an existing local group.")
    if len({b.groups.get(key) for key in d.access}) != len(d.access):
        issues.append("Map each reader scope to a distinct group.")
    return issues


def collisions(d, rows, curated):
    def words(doc):
        for key, metric in doc.metrics.items():
            for word in [key, metric.label, *metric.synonyms]:
                yield word, (doc.id, key)

    def norm(text):
        return " ".join(text.casefold().replace("_", " ").split())

    taken = {norm(word): None for word in curated}
    for key, row in rows.items():
        if key != d.id:
            for word, owner in words(
                PortableDefinition.model_validate_json(row["definition"])
            ):
                taken.setdefault(norm(word), owner)
    issues = []
    for word, owner in words(d):
        if taken.setdefault(norm(word), owner) != owner:
            issues.append(f"Name or synonym already in use: {word}")
    return issues


def changes(before, after, path=""):
    if before == after:
        return []
    if isinstance(before, dict) and isinstance(after, dict):
        return [
            item
            for key in sorted(before.keys() | after.keys())
            for item in changes(
                before.get(key), after.get(key), f"{path}.{key}".lstrip(".")
            )
        ]
    return [{"path": path, "from": before, "to": after}]


def review(
    request,
    conn_id,
    d: PortableDefinition,
    b: PortableBinding,
    approval: str,
    *,
    report_json: str = "",
):
    from pramanyx.ontology.vocabulary import synonyms_for
    from pramanyx.semantic.metrics import list_metrics

    dest, actor = destination(request, conn_id, admin=True)
    columns = live_fields(conn_id, b)
    rows = store.current_definitions(*dest)
    group_stamps = stamps(dest[0], b)
    issues = inspect_binding(d, b, columns, group_stamps)
    curated = [s.synonym for s in synonyms_for(conn_id)]
    for metric in list_metrics(connection_id=conn_id, schema_name=b.schema_name):
        curated.extend([metric.name, metric.label])
    issues.extend(collisions(d, rows, curated))
    previous = rows.get(d.id)
    generation = max((r["generation"] for r in rows.values()), default=0)
    docs = {
        "definition": d.model_dump(),
        "binding": b.model_dump(),
        "group_stamps": group_stamps,
    }
    diff = []
    status = "new"
    if previous:
        diff = changes({k: json.loads(previous[k]) for k in docs}, docs)
        status = "changed" if diff else "identical"
        if d.revision < previous["revision"] or (
            diff and d.revision == previous["revision"]
        ):
            issues.append("A changed definition or mapping requires a higher revision.")
    if previous and previous.get("report_json"):
        from pramanyx.intake.report_package import Layout, issues_for

        report_json = previous["report_json"]
        issues.extend(issues_for(d, Layout.model_validate_json(report_json)).values())
    fingerprint = canonical_hash(
        dict(
            **docs,
            destination=dest,
            actor=actor.user_id,
            generation=generation,
            columns=columns,
        )
    )
    if approval:
        if issues or approval != fingerprint:
            raise HTTPException(
                409, "Review the current differences and resolve all conflicts first."
            )
        destination(request, conn_id, admin=True)
        if status != "identical" and not store.append_definition(
            *dest,
            previous=generation,
            package=d.id,
            revision=d.revision,
            definition=d.model_dump_json(),
            binding=b.model_dump_json(),
            group_stamps=json.dumps(group_stamps),
            reviewer=actor.user_id,
            report_json=report_json,
        ):
            raise HTTPException(
                409, "A concurrent review changed the destination. Review again."
            )
    return dict(
        status=status,
        issues=issues,
        differences=diff,
        meaning=meaning(d),
        dependencies=d.dependencies(),
        units=d.units(),
        review=fingerprint if not issues else "",
        applied=bool(approval),
    )
