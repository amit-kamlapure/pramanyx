"""Private field-rename review. Read definitions and receipts, never run consumer SQL."""
from __future__ import annotations

import logging
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import asdict, dataclass
from typing import Literal
from uuid import uuid4

import sqlglot
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.scope import traverse_scope

from pramanyx.kernel.ledger import RECEIPT_KINDS, Ledger
from pramanyx.org.context import current_actor, current_org_id
from pramanyx.rbac.deps import gate_permission
from pramanyx.rbac.permissions import Permission
from pramanyx.util.time import now_iso_z
from pramanyx.workspace.context import current_workspace_id

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/schema-impact")
_WRITE = [gate_permission(Permission.RESOURCE_WRITE)]
_FIELD = r"^[A-Za-z_][A-Za-z_0-9]*$"
_REVIEW = "pipeline_schema_review"
_OBSERVED = "pipeline_schema_observed"
_ANSWERS = 1000


class Rename(BaseModel):
    model_config = ConfigDict(extra="forbid")
    table: str = Field(pattern=r"^[A-Za-z_]\w*\.[A-Za-z_]\w*$", max_length=260)
    field: str = Field(pattern=_FIELD, max_length=128)
    replacement: str | None = Field(default=None, pattern=_FIELD, max_length=128)

    @model_validator(mode="after")
    def distinct(self):
        if self.replacement and self.field.lower() == self.replacement.lower():
            raise ValueError("Choose a different field name.")
        return self


class Decision(Rename):
    replacement: str = Field(pattern=_FIELD, max_length=128)
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")


class ImpactException(Rename):
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")


class Acknowledgement(Decision):
    consumer: str = Field(min_length=1, max_length=256)


@dataclass(frozen=True)
class Evidence:
    level: Literal["verified", "inferred", "unknown"]
    reason: str


_UNRESOLVED = Evidence("unknown", "The statement could not be resolved to a field.")
_RANK = {"verified": 3, "inferred": 2, "unknown": 1}


def strongest(items):
    return max((e for e in items if e), key=lambda e: _RANK[e.level], default=None)


def _same_catalog(name: str, database: str | None) -> bool:
    # DuckDB folds ASCII letters only, even in quoted identifiers. Café and CAFÉ can coexist.
    return bool(database and name.encode().lower() == database.encode().lower())


def _table_level(parts: list[str], target: str, database: str | None) -> str | None:
    """Keep parsed identifier boundaries. Only the open database can prove a catalog match."""
    schema, table = target.split(".")
    if not parts or parts[-1].lower() != table:
        return None
    if len(parts) == 1:
        return "inferred"
    if not parts[-2]:
        return "unknown"
    if parts[-2].lower() != schema:
        return None
    if len(parts) == 2:
        return "verified"
    if len(parts) != 3 or not parts[0] or not database:
        return "unknown"
    return "verified" if _same_catalog(parts[0], database) else None


def sql_evidence(sql: str, change: Rename, *, schema: str = "", database: str | None = None) -> Evidence | None:
    """Bind names inside each SELECT. A bare table, ambiguous join or star is never proof."""
    if not isinstance(sql, str) or not sql.strip() or len(sql) > 100_000:
        return _UNRESOLVED
    target, field = change.table.lower(), change.field.lower()
    target_schema = target.split(".")[0]
    found = []
    try:
        for statement in sqlglot.parse(sql, read="duckdb"):
            if statement is None:
                continue
            if not isinstance(statement, exp.Query):
                found.append(_UNRESOLVED)
                continue
            for scope in traverse_scope(statement):
                sources = scope.selected_sources
                matches = {}
                aliases = Counter(alias.lower() for alias in sources)
                for alias, (_, source) in sources.items():
                    if not isinstance(source, exp.Table) or not isinstance(source.this, (exp.Identifier, exp.Dot)):
                        continue
                    if not source.db and schema and schema.lower() != target_schema:
                        continue
                    parts = [part.name for part in source.parts]
                    if source.catalog and not source.db:
                        # sqlglot drops an omitted schema in catalog..table from parts.
                        parts = [source.catalog, "", source.name]
                    level = _table_level(parts, target, database)
                    if level:
                        # A positional alias list can rename any physical field.
                        if source.alias_column_names or aliases[alias.lower()] > 1:
                            level = "unknown"
                        matches[alias.lower()] = level
                if not matches:
                    continue
                unqualified = min(matches.values(), key=_RANK.__getitem__)
                for column in scope.columns:
                    if column.name.lower() != field:
                        continue
                    alias = column.table.lower()
                    if not alias and column.find_ancestor(exp.Order, exp.Having, exp.Qualify) and any(
                        output.alias.lower() == field for output in scope.expression.selects
                    ):
                        # ORDER BY and HAVING can bind an output alias instead.
                        continue
                    if alias and alias not in matches:
                        continue
                    level = matches[alias] if alias else unqualified
                    if (level == "unknown" or (column.db and column.db.lower() != target_schema)
                            or (column.catalog and not _same_catalog(column.catalog, database))):
                        found.append(_UNRESOLVED)
                    elif not alias and len(sources) > 1:
                        found.append(Evidence("inferred", "Several sources could supply this field."))
                    elif level == "verified":
                        found.append(Evidence("verified", "SQL names the field on this table."))
                    else:
                        found.append(Evidence("inferred", "SQL omits the table schema."))
                for join in scope.expression.args.get("joins") or []:
                    if any(key.name.lower() == field for key in join.args.get("using") or []):
                        found.append(_UNRESOLVED if unqualified == "unknown" else
                                     Evidence("inferred", "A join uses this field name."))
                    if join.args.get("method") == "NATURAL":
                        found.append(_UNRESOLVED)
                if any(s.is_star and (not isinstance(s, exp.Column) or s.table.lower() in matches)
                       for s in scope.expression.selects):
                    found.append(Evidence("unknown", "A wildcard leaves the output fields open."))
    except (SqlglotError, ValueError, RecursionError):
        found.append(_UNRESOLVED)
    return strongest(found)


@dataclass(frozen=True)
class Consumer:
    kind: str
    key: str
    title: str
    evidence: Evidence
    owner: str
    fingerprint: str
    ready: bool = True

    def identity(self):
        # Preserve acknowledgements of unchanged, unrelated consumers.
        data = asdict(self)
        if self.ready:
            data.pop("ready")
        return data


def _digest(*parts):
    from pramanyx.pipeline.incremental import source_digest
    return source_digest(parts)


def _answers(conn_id, change, warnings, database):
    from pramanyx.semantic.answer_comparison import receipt_owner, visibility
    from pramanyx.trust.lineage_edges import columns_from_lineage

    ledger, visible = Ledger.default(), visibility()
    batch = ledger.artifacts_of_kind(list(RECEIPT_KINDS), conn_id=conn_id, limit=_ANSWERS + 1)
    if len(batch) > _ANSWERS:
        warnings.append("Earlier saved answers were not checked.")
    answers = [a for a in batch[:_ANSWERS] if visible(a)]
    edges = defaultdict(list)
    for key, relation, ref, detail in ledger.lineage_of_many(
        [a["id"] for a in answers], relations=["column", "lineage", "source_sql", "input"]
    ):
        edges[key].append(dict(relation=relation, ref=ref, detail=detail))
    target, field = change.table.lower(), change.field.lower()
    me = receipt_owner()
    for answer in answers:
        key, payload = answer["id"], answer["payload"]
        rows = edges[key]
        hits = []
        for col in columns_from_lineage(rows)["columns"]:
            parts = col["table"].split(".")
            level = _table_level(parts, target, database)
            if level and col["column"].lower() == field:
                if level == "unknown" or (len(parts) == 3 and col["confidence"] not in ("certain", "likely", "possible")):
                    hits.append(_UNRESOLVED)
                elif col["confidence"] == "certain" and level == "verified":
                    hits.append(Evidence("verified", "The answer receipt traces this exact field."))
                else:
                    hits.append(Evidence("inferred", "The receipt leaves the field binding uncertain."))
        statements = [r["detail"] for r in rows if r["relation"] == "source_sql" and r["detail"]]
        if not statements:
            sql = payload.get("sql") or (payload.get("semantic_plan") or {}).get("sql")
            if sql:
                statements.append(sql)
        if not hits:
            hits.extend(sql_evidence(sql, change, database=database) for sql in statements)
        if not statements and not hits:
            tables = [r["ref"][6:] for r in rows if r["relation"] == "input" and r["ref"].startswith("table:")]
            if any(_table_level(name.split("."), target, database) for name in tables or payload.get("tables") or []):
                hits.append(Evidence("unknown", "The receipt records the table only."))
        if hit := strongest(hits):
            owner = current_actor() if payload.get("answer_owner") == me else ""
            yield Consumer("Saved answer", key, payload.get("question") or payload.get("headline") or key,
                           hit, owner, key)


def _briefing_evidence(conn_id, schema, change, metrics, database):
    """Follow the guide used by scheduled delivery, including its published-over-draft rule."""
    from pramanyx.briefing import guide
    from pramanyx.semantic.metric_statement import as_statement

    current, version = guide.current(conn_id, schema or None)
    if not current:
        return None, ""
    hits = []
    definitions = []
    for check in current.checks:
        definition, _ = guide.measurable(check, metrics)
        if definition is None:
            continue
        if not isinstance(definition, dict):
            definition = definition.model_dump()
        sql = as_statement(definition["sql"], definition["tables"], definition["filters"])
        clock = definition.get("time_column") or ""
        definitions.append((sql, clock))
        hit = sql_evidence(sql, change, schema=schema, database=database)
        if hit and hit.level != "unknown":
            level = hit.level if version.is_published else "inferred"
            hits.append(Evidence(level, "A scheduled briefing guide check references this field."))
        table, _, column = clock.rpartition(".")
        binding = _table_level(table.split("."), change.table.lower(), database)
        if column.lower() == change.field.lower() and binding in ("verified", "inferred"):
            exact = binding == "verified" or schema.lower() == change.table.split(".")[0].lower()
            level = "verified" if exact and version.is_published else "inferred"
            hits.append(Evidence(level, "The scheduled briefing uses this field to select its period."))
    return strongest(hits), _digest(version.version, definitions)


def _card_impact(card, change, database, owner=""):
    from pramanyx.routers.cards import _governed_metric_of, _metric_statement

    if card.kind == "note" or card.provenance.superseded_by:
        return None
    try:
        sql = _metric_statement(_governed_metric_of(card)) or card.sql
        hit = sql_evidence(sql, change, database=database)
    except HTTPException:
        sql, hit = "", Evidence("unknown", "The card definition is unavailable.")
    if hit:
        return Consumer("Chart" if card.kind == "chart" else "Card", card.id, card.title or card.id,
                        hit, owner, _digest(sql, card.updated_at))
    return None


def _consumers(conn_id, change, scope, person, warnings, database):
    from pramanyx.briefing.workspace import sources_for
    from pramanyx.dashboards import cards, sharing
    from pramanyx.dashboards.home import FIRST, Home
    from pramanyx.pipeline import incremental
    from pramanyx.routers.briefs import list_briefing_subscriptions
    from pramanyx.savedquery.store import list_saved_queries
    from pramanyx.security.authz import require_identity_enabled
    from pramanyx.semantic.metrics import list_metrics, value_query

    schema = change.table.split(".")[0]
    for query in list_saved_queries(conn_id):
        if hit := sql_evidence(query.sql, change, schema=query.schema_name, database=database):
            yield Consumer("Saved query", query.id, query.name, hit, query.owner,
                           _digest(query.sql, query.schema_name, query.updated_at))

    for state in incremental.pipelines(conn_id, scope):
        if state["table"] == change.table and any(
            state[k].lower() == change.field.lower() for k in incremental._fields(state)
        ):
            yield Consumer("Pipeline", state["id"], state["name"],
                           Evidence("verified", "The pipeline explicitly selects this field."),
                           current_actor(), _digest(scope, state["mode"], [state[k] for k in incremental._fields(state)]))

    metrics = {}
    for metric in list_metrics(connection_id=conn_id, schema_name=schema):
        if metric.status != "approved":
            continue
        if metric.connection == conn_id:
            metrics[metric.name] = metric
        sql = value_query(metric)
        if hit := sql_evidence(sql, change, database=database):
            yield Consumer("Metric", metric.name, metric.label, hit, metric.owner or "", _digest(sql, metric.version))

    for card in cards.cards_of(Home(conn_id, person, FIRST)):
        if item := _card_impact(card, change, database, current_actor() if card.scope == cards.OWN else ""):
            yield item

    yield from _answers(conn_id, change, warnings, database)
    guides = {}
    # A workspace schedule's stored connection is just its org lookup anchor.
    workspace = current_workspace_id()
    sources = None
    schedules = list_briefing_subscriptions(None if workspace else conn_id)["subscriptions"]
    for sub in schedules:
        if sub["conn_id"] != conn_id and not sub.get("workspace_wide"):
            continue
        if sub.get("workspace_id") and sub["workspace_id"] != workspace:
            continue
        if sub.get("schema_name") and sub["schema_name"].lower() != schema.lower():
            continue
        kind = "Scheduled briefing" if sub.get("content") == "briefing" else "Subscription"
        hit = Evidence("unknown", "The schedule covers this data but records no field binding.")
        inputs = []
        owner = ""
        ready = True
        binding = ""
        if sub.get("content") == "briefing":
            # Appointing the owner, approving the audience and acknowledging
            # this particular rename are separate decisions.
            approval = sub.get("approval") or {}
            owner = approval.get("owner_id") or ""
            ready = bool(owner and approval.get("state") == "approved" and approval.get("scope")
                         and approval.get("approved_by") == owner)
            binding = _digest(approval)
            scope_name = sub.get("schema_name", "")
            if sub.get("workspace_wide"):
                # Use the same enabled source and guide as the workspace edition.
                # A single schema can use a connection-wide guide.
                if sources is None:
                    try:
                        sources = sources_for(workspace)
                    except LookupError:
                        sources = []
                table = change.table.split(".")[1].lower()
                scope_name = next((s.schema or "" for s in sources
                                   if s.connection == conn_id and s.catalog_scope
                                   and s.catalog_scope[0].lower() == schema.lower()
                                   and table in {t.lower() for t in s.catalog_scope[1]}), None)
            if scope_name is not None:
                if scope_name not in guides:
                    # A connection-wide guide cannot disambiguate dataset-specific metrics.
                    guides[scope_name] = _briefing_evidence(conn_id, scope_name, change, metrics if scope_name else {},
                                                            database)
                evidence, definition = guides[scope_name]
                hit = evidence or hit
                binding = _digest(binding, definition)
        elif sub.get("content") == "dashboard":
            # Dashboard subscriptions belong to the named subscriber. A publisher,
            # placement or destination alone provides no authority to acknowledge.
            subscriber = sub.get("scheduled_by") or ""
            local_home = person == "default" and not require_identity_enabled()
            if (subscriber and subscriber not in ("default", "anonymous") and ":" not in subscriber
                    and sub.get("reader") == "user:" + person and (person == subscriber or local_home)):
                owner = subscriber
            try:
                published = sharing.read_shared(conn_id, sub["dashboard_owner"], sub["dashboard"], reader=person)
                spec = published["cockpit"].get("spec") or {}
                binding = _digest(sub["dashboard_owner"], sub["dashboard"], published["cockpit"]["artifact_id"])
                # The publisher may be a different person. Expose only the subscription's
                # impact, never another person's card name, statement or standing values.
                inputs = [item for card in cards.published_cards(published["home"], spec)
                          if (item := _card_impact(card, change, database))]
            except sharing.Refused:
                hit = Evidence("unknown", "The published dashboard could not be checked.")
            if inputs:
                hit = Evidence(strongest(i.evidence for i in inputs).level, "The published dashboard includes an affected card.")
        if not ready and owner:
            hit = Evidence(hit.level, hit.reason + " Approve the current schedule before acknowledging this rename.")
        title = sub["name"] if sub["enabled"] else sub["name"] + " (paused)"
        # A worker recording a delivery also bumps updated_at. Only the
        # definition, appointment and reviewed inputs should change this key.
        definition = [sub.get(k) for k in (
            "content", "created_at", "conn_id", "workspace_id", "workspace_wide", "schema_name",
            "period", "send_cron", "reader", "subject", "trigger_id", "bot_id", "channel",
            "email_to", "file_format", "supersedes", "scheduled_by",
        )]
        yield Consumer(kind, sub["id"], title, hit, owner,
                       _digest(definition, binding, [i.fingerprint for i in inputs]), ready)


def _scope(request: Request, conn_id: str) -> str:
    from pramanyx.metastore.sync import require_visible
    from pramanyx.pipeline.incremental import _owner

    scope = _owner(request, conn_id)
    require_visible(conn_id)
    return scope


def _observe_contract(ledger, key, prior, types):
    """Keep one generation per observed local table, shared by every rename proposal."""
    contract_hash = _digest(list(types.items()))
    if prior and prior["contract"] == contract_hash:
        return prior
    next_state = {"contract": contract_hash, "revision": uuid4().hex}
    updated = (ledger.kv_put_if_absent(_OBSERVED, key, next_state) if prior is None
               else ledger.kv_replace_if(_OBSERVED, key, prior, next_state))
    if updated:
        return next_state
    # Concurrent previews can agree on a new contract. A delayed preview
    # must never overwrite an intervening observation of a different one.
    current = ledger.kv_get(_OBSERVED, key)
    if current and current["contract"] == contract_hash:
        return current
    raise HTTPException(409, "The table changed. Check impact again.")


def _current_database(db) -> str | None:
    # Use the same handle and database as incremental.source_catalog. Never guess from a DSN.
    result = db.execute_bounded("__metadata__", "SELECT current_database()", 2, internal=True)
    if result.error or len(result.rows) != 1 or len(result.rows[0]) != 1:
        return None
    name = result.rows[0][0]
    return name if isinstance(name, str) and name.strip() else None


def _administrator(request):
    from pramanyx.rbac.resolver import has_permission
    from pramanyx.security.authz import get_principal

    # _scope already excludes delegated and service callers. The identity-off
    # local fallback is not an attributable administrator for an exception.
    principal = get_principal(request)
    return bool(principal and principal.org_id == current_org_id()
                and not getattr(request.state, "agent_principal", None)
                and has_permission(principal, Permission.ADMIN_MANAGE_ORG))


def _advisory(ledger, request, change, revision, rows, warnings, valid):
    """Exceptions document uncertainty for this person's exact review. No release gate."""
    from pramanyx.automations.metric_lock import reserve
    from pramanyx.govern.actions import ActionRisk, audit

    unresolved = bool(warnings or not rows or any(r["level"] != "verified" for r in rows))
    recording = isinstance(change, ImpactException)
    if recording and (change.revision != revision or not valid or not unresolved):
        raise HTTPException(409, "Check the current impact before recording an exception.")
    admin = unresolved and valid and _administrator(request)
    if recording and not admin:
        raise HTTPException(403, "A signed-in administrator is required.")
    # No field, SQL, recipient, connection name or private consumer ID in audit.
    ref = _digest("schema-impact", revision)
    audit_failed = False
    if unresolved and not isinstance(change, (Decision, ImpactException)):
        try:
            audit("schema.impact", ref, "unresolved", risk=ActionRisk.READ_ONLY)
        except Exception as exc:  # noqa: BLE001 - audit storage failure cannot gate review
            logger.warning("Schema warning audit unavailable (%s)", type(exc).__name__)
            # A warning must not prevent a review or an unrelated schema change.
            audit_failed = True
    recorded = None
    if admin:
        store = "schema_impact_exceptions"
        if recording:
            with reserve("impact-exception:" + ref) as acquired:
                if not acquired:
                    raise HTTPException(409, "Review in progress. Check impact again.")
                if ledger.kv_get(store, ref) is None:
                    # Only display a record after the corresponding audit write succeeds.
                    try:
                        audit("schema.impact", ref, "exception_recorded", risk=ActionRisk.LOW)
                        ledger.kv_put_if_absent(store, ref, {"at": now_iso_z()})
                    except Exception as exc:  # noqa: BLE001 - omit private driver diagnostics
                        logger.warning("Exception record unavailable (%s)", type(exc).__name__)
                        raise HTTPException(503, "Unable to confirm the exception. Refresh the review.") from None
        recorded = (ledger.kv_get(store, ref) or {}).get("at")
    return {"unresolved": unresolved, "warning_log_failed": audit_failed,
            "can_record_exception": admin and not recorded, "exception_at": recorded}


def _report(conn_id: str, change: Rename, request: Request, scope: str, *, regenerate=False):
    from pramanyx.dashboards.home import person_of
    from pramanyx.db.connection import duckdb_is_local, open_connection
    from pramanyx.pipeline import incremental

    ledger, actor = Ledger.default(), current_actor()
    engine, dsn = incremental.get_dsn(conn_id)
    if engine == "local_upload":
        # A writer on another process cannot evict this one's idle cursor.
        # Reopening checks the file signature before reusing the shared base.
        meta = incremental.get_meta(conn_id)
        handle = closing(open_connection(engine, dsn, meta.get("schema_name"), conn_id, meta))
    elif engine == "duckdb" and duckdb_is_local(dsn):
        table_key = _digest(current_org_id(), conn_id, engine, dsn, change.table)
        prior = ledger.kv_get(_OBSERVED, table_key)
        handle = incremental.open_source(conn_id)
    else:
        raise HTTPException(422, "Choose a workspace file or local DuckDB table.")
    with handle as db:
        sources = incremental.source_catalog(db, conn_id, all_tables=True)
        database = _current_database(db)
        schema_revision = db.schema_revision(*change.table.split(".")) if engine == "local_upload" else ""
    source = next((s for s in sources if s["table"] == change.table), None)
    if source is None:
        raise HTTPException(404, "Table unavailable.")
    if engine == "duckdb":
        observed = _observe_contract(ledger, table_key, prior, source["types"])
        schema_revision = observed["revision"]
    columns = {key.lower() for key in source["types"]}
    present = change.field.lower() in columns
    collision = bool(change.replacement and change.replacement.lower() in columns)
    reviewable = bool(change.replacement and present and not collision)
    warnings = []
    consumers = sorted(_consumers(conn_id, change, scope, person_of(request), warnings, database),
                       key=lambda item: (item.kind, item.key))

    # A shared consumer can have a different owner from the operator. Bind their
    # acknowledgement to that definition and source, never to another person's
    # private list. A fresh review after restoration supersedes the entire cycle.
    key = _digest(current_org_id(), current_workspace_id(), conn_id, engine, dsn,
                  change.table, change.field.lower(), (change.replacement or "").lower())
    cycle = ledger.kv_get(_REVIEW, key)

    def version(generation):
        source_key = _digest(key, generation, sorted(source["types"].items()))
        if schema_revision:
            source_key = _digest(source_key, schema_revision)
        return source_key, _digest(scope, source_key, [c.identity() for c in consumers], warnings)

    source_key, revision = version(cycle)
    if isinstance(change, Decision):
        if change.revision != revision or not reviewable:
            raise HTTPException(409, "The review changed. Check impact again before continuing.")
        if regenerate:
            new_cycle = {"id": uuid4().hex, "by": actor, "at": now_iso_z()}
            updated = (ledger.kv_put_if_absent(_REVIEW, key, new_cycle) if cycle is None
                       else ledger.kv_replace_if(_REVIEW, key, cycle, new_cycle))
            if not updated:
                raise HTTPException(409, "Another review started. Check impact again.")
            cycle = new_cycle
            source_key, revision = version(cycle)

    # One batch read, even when there are hundreds of receipts. Only the
    # acknowledgements of visible, unchanged definitions enter the response.
    store = f"{_REVIEW}_{source_key}"
    if isinstance(change, Acknowledgement):
        selected = [c for c in consumers if f"{c.kind}/{c.key}" == change.consumer]
        if len(selected) != 1:
            raise HTTPException(409, "The review changed. Check impact again.")
        item = selected[0]
        if not actor or item.owner != actor or not item.ready or item.evidence.level == "unknown":
            raise HTTPException(403, "Only the recorded owner can acknowledge a resolved impact.")
        ledger.kv_put_if_absent(store, _digest(item.identity()), {"by": actor, "at": now_iso_z(), "revision": revision})

    accepted = ledger.kv_load_all(store) if reviewable else {}
    rows = []
    for item in consumers:
        identifier = f"{item.kind}/{item.key}"
        owned = bool(actor and item.owner == actor)
        can_ack = reviewable and owned and item.ready and item.evidence.level != "unknown"
        previous = accepted.get(_digest(item.identity()))
        rows.append(dict(id=identifier, kind=item.kind, name=item.title, level=item.evidence.level,
                         reason=item.evidence.reason, owner="you" if owned else "other" if item.owner else "unknown",
                         can_acknowledge=can_ack, acknowledged_at=previous["at"] if previous else None))
    if engine == "duckdb" and ledger.kv_get(_OBSERVED, table_key) != observed:
        raise HTTPException(409, "The table changed. Check impact again.")
    if ledger.kv_get(_REVIEW, key) != cycle:
        raise HTTPException(409, "The review changed. Check impact again.")
    advisory = _advisory(ledger, request, change, revision, rows, warnings, present and not collision)
    return dict(present=present, collision=collision, revision=revision, consumers=rows, warnings=warnings, **advisory,
                acknowledged=reviewable and not warnings and bool(rows) and all(r["acknowledged_at"] for r in rows))


@router.post("/preview", operation_id="preview_schema_impact")
def preview(conn_id: str, body: Rename, request: Request, scope: str = Depends(_scope)):
    return _report(conn_id, body, request, scope)


@router.post("/acknowledge", dependencies=_WRITE, operation_id="acknowledge_schema_impact")
def acknowledge(conn_id: str, body: Acknowledgement, request: Request, scope: str = Depends(_scope)):
    return _report(conn_id, body, request, scope)


@router.post("/exception", dependencies=[*_WRITE, gate_permission(Permission.ADMIN_MANAGE_ORG)],
             operation_id="record_schema_impact_exception")
def record_exception(conn_id: str, body: ImpactException, request: Request, scope: str = Depends(_scope)):
    if not _administrator(request):
        raise HTTPException(403, "A signed-in administrator is required.")
    return _report(conn_id, body, request, scope)


@router.post("/regenerate", dependencies=_WRITE, operation_id="regenerate_schema_impact")
def regenerate(conn_id: str, body: Decision, request: Request, scope: str = Depends(_scope)):
    """After an external rollback, require the original field and start a fresh review."""
    return _report(conn_id, body, request, scope, regenerate=True)
