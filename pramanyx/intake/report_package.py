"""Atomic installation of one filtered, reader-scoped portable SQL report."""

from __future__ import annotations

from hashlib import sha256
import hmac
import json
import re
from typing import Literal

from fastapi import HTTPException
from pydantic import Field, ValidationError

from pramanyx.intake import portable
from pramanyx.metastore import store
from pramanyx.semantic.portable import (
    Day,
    Key,
    Label,
    Period,
    PortableBinding,
    PortableDefinition,
    Strict,
    canonical_hash,
    compile_period,
    meaning,
)
from pramanyx.trust.receipt import sign_text

LIMIT = 2 * 1024 * 1024


class Transfer(Strict):
    contents: str = Field(min_length=1, max_length=LIMIT)
    mapping: PortableBinding | None = None
    approval: str = Field(default="", pattern=r"^(?:[0-9a-f]{64})?$")


class SavedSQL(Strict):
    id: Key
    query_text: str = Field(max_length=8192)
    data_source_id: Key


class Dashboard(Strict):
    title: Label
    dataset_query_id: Key
    metric: Key
    start: Day
    end: Day
    as_of: Day
    filter: Literal["period"]


class Layout(Strict):
    query: SavedSQL
    dashboard: Dashboard
    principals: list[Key] = Field(max_length=16)

    def period(self, d):
        return Period(
            id=d.id,
            revision=d.revision,
            start=self.dashboard.start,
            end=self.dashboard.end,
            as_of=self.dashboard.as_of,
        )


class Inventory(Layout):
    format: Literal["inventory/1"]
    definition: PortableDefinition
    unsupported: list[Key] = Field(default_factory=list, max_length=100)


def _pairs(pairs):
    doc = dict(pairs)
    if len(doc) != len(pairs):
        raise ValueError("Duplicate property")
    return doc


def _parse(contents):
    if len(contents.encode()) > LIMIT:
        raise ValueError("File too large")
    return json.loads(contents, object_pairs_hook=_pairs)


def _text(doc):
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def logical(d):
    return PortableBinding.model_validate(
        dict(
            schema_name="main",
            groups={},
            tables={
                key: dict(table=key, columns={f: f for f in src.fields})
                for key, src in d.sources.items()
            },
        )
    )


def issues_for(d, layout):
    query, board = layout.query, layout.dashboard
    issues = {}
    if d.joins or len(d.sources) != 1:
        issues["binding"] = "Only a single source is supported."
    if query.data_source_id != d.root:
        issues["binding"] = "Missing logical source."
    if board.metric not in d.metrics:
        issues["metric"] = "Missing dashboard measure."
    if query.id != board.dataset_query_id:
        issues["dashboard"] = "Missing saved query dependency."
    try:
        layout.period(d).check_period(d)
    except ValueError:
        issues["period"] = "Check report dates against the covered period."
    expected = f"SELECT MEASURE({board.metric}) AS {board.metric} FROM {d.id}"
    if query.query_text != expected:
        issues["query"] = (
            "Unsupported statement. Only the generated metric query is supported."
        )
    required = set(d.access) | {d.owner_requirement}
    if set(layout.principals) != required or len(layout.principals) != len(required):
        issues["principals"] = (
            "Unknown, missing or repeated principal. Map each logical role once."
        )
    # Titles and metric labels are metadata, never take notes, pasted SQL, passwords or cached answers.
    if re.search(
        r"(?i)\b(?:password|secret|api[_ ]?key|token|bearer|private[_ ]?key)\b|(?:sk-|AKIA)[A-Za-z0-9_-]{12,}",
        _text([layout.dashboard.title, d.model_dump()]),
    ):
        issues["metadata"] = "Remove sensitive metadata before packaging."
    return issues


def package(d: PortableDefinition, layout: Layout):
    if issues_for(d, layout):
        raise ValueError("Cannot export an unsupported report")
    files = {
        "definition.json": _text(d.model_dump()),
        "dashboard.json": _text(layout.model_dump()),
        "dependencies.json": _text(
            dict(
                dashboard=[layout.query.id, "period"],
                query=[layout.dashboard.metric],
                measures=d.dependencies(),
                sources={k: v.fields for k, v in d.sources.items()},
                roles={k: v.model_dump() for k, v in d.access.items()},
                owner=d.owner_requirement,
            )
        ),
        "evidence.json": _text(
            dict(
                definition=meaning(d),
                revision=d.revision,
                scope="definition and saved query",
                excluded=[
                    "identities",
                    "physical bindings",
                    "receipts",
                    "history",
                    "results",
                    "schedules",
                    "grants",
                ],
            )
        ),
        "README.txt": (
            "Inspect definition.json and dashboard.json before use. Verify the source independently.\n"
            "The checksums detect changes but do not authenticate a publisher.\n"
            "Bind logical fields to approved columns in a main schema or substitute reviewed identifiers.\n"
            "Choose only your authorized queries/<scope>.sql and use a read-only account with native policy.\n"
            "These statements use the saved UTC dates and return measures in source units. Check grain_ok first.\n"
            "A role filter in SQL cannot enforce access outside the application. Never grant new privileges for import.\n"
            "Reopen the original report to return. No delivery, credentials or routing preferences travel.\n"
        ),
    }
    for role in sorted(d.access):
        files[f"queries/{role}.sql"] = (
            compile_period(d, logical(d), layout.period(d), {role}) + ";\n"
        )
    result = dict(
        format="report/1",
        files=files,
        sha256={k: sha256(v.encode()).hexdigest() for k, v in files.items()},
    )
    if len(_text(result).encode()) > LIMIT:
        raise ValueError("Package too large")
    return result


def decode(contents):
    try:
        doc = _parse(contents)
        if doc["format"] == "inventory/1":
            raw = Inventory.model_validate(doc)
            return (
                raw.definition,
                Layout.model_validate(raw.model_dump(include=set(Layout.model_fields))),
                raw.unsupported,
            )
        files = doc["files"]
        d = PortableDefinition.model_validate(_parse(files["definition.json"]))
        layout = Layout.model_validate(_parse(files["dashboard.json"]))
        # Check every declared byte against newly compiled SQL and metadata, even if rehashed.
        if doc != package(d, layout):
            raise ValueError("Mismatched package")
        return d, layout, []
    except (KeyError, TypeError, ValueError, RecursionError, ValidationError) as exc:
        raise HTTPException(
            422,
            "Invalid or altered report. Check the format, fields, size and checksums.",
        ) from exc


def review(request, conn, body: Transfer):
    dest, actor = portable.destination(request, conn, admin=True)
    d, layout, extras = decode(body.contents)
    issues = issues_for(d, layout)
    items = []
    for name in (
        "query",
        "metric",
        "dashboard",
        "period",
        "binding",
        "principals",
        "metadata",
    ):
        mapping = name in ("binding", "principals")
        items.append(
            dict(
                asset=name,
                status="blocked"
                if name in issues
                else "map"
                if mapping
                else "supported",
                reason=issues.get(
                    name, "Confirm the local mapping." if mapping else ""
                ),
            )
        )
    for extra in extras:
        items.append(
            dict(
                asset=extra,
                status="blocked",
                reason="Outside this import. No execution or delivery.",
            )
        )
    result = dict(
        items=items,
        issues=list(issues.values()),
        review="",
        applied=False,
        dependencies=d.dependencies(),
        layout=layout.model_dump(exclude={"query": {"query_text"}}),
        requirements=sorted(set(d.access) | {d.owner_requirement}),
        template=logical(d).model_dump(),
        status="inventory",
    )
    if issues or extras or body.mapping is None:
        if body.approval:
            raise HTTPException(409, "Map the report and resolve every blocker first.")
        return result
    binding = body.mapping
    plan = portable.review(request, conn, d, binding, "")
    result.update(
        issues=plan["issues"], status=plan["status"], differences=plan["differences"]
    )
    existing = store.current_definitions(*dest).get(d.id)
    if plan["status"] == "changed" or (existing is None) != (plan["status"] == "new"):
        result["issues"].append(
            "Review the current destination again. An import cannot overwrite local changes."
        )
    if existing and (
        plan["status"] != "identical"
        or existing.get("report_json") != layout.model_dump_json()
    ):
        result["issues"].append(
            "Local edits or an existing definition conflict. Keep the original or use a new report ID."
        )
    if len(set(binding.groups.values())) != len(binding.groups):
        result["issues"].append("Map each role to a distinct existing group.")
    if not result["issues"]:
        try:
            archive = package(d, layout)
        except ValueError as exc:
            raise HTTPException(
                422, "The generated report exceeds the portable size limit."
            ) from exc
        stamp = dict(
            source=archive["sha256"],
            plan=plan["review"],
            layout=layout.model_dump(),
            dest=dest,
            actor=actor.user_id,
        )
        result["review"] = sign_text("install-report:" + canonical_hash(stamp))
        result["identity"] = canonical_hash(archive["sha256"])
        result["definition"] = d.model_dump()
    if body.approval:
        if not hmac.compare_digest(body.approval, result["review"]):
            raise HTTPException(409, "Review this report and its local mapping again.")
        if existing is None:
            portable.review(
                request,
                conn,
                d,
                binding,
                plan["review"],
                report_json=layout.model_dump_json(),
            )
        result["applied"] = True
    return result


def export(request, conn, name):
    dest, _ = portable.destination(request, conn, admin=True)
    row = store.current_definitions(*dest).get(name)
    if not row or not row.get("report_json"):
        raise HTTPException(404, "Report unavailable.")
    return package(
        PortableDefinition.model_validate_json(row["definition"]),
        Layout.model_validate_json(row["report_json"]),
    )
