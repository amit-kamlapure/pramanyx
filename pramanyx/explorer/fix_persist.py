"""
Persist a user-initiated SQL fix from the Activity log.

When an explorer query errored and the user repairs it (per-row "Run fix" or bulk
"Fix all"), the corrected query should not just run on the surface — a *successful*
fix should be saved like any successful explorer query:

  1. **Heal the episode** — append a resolved turn so the Activity log reflects the
     fix as a successful query (append-only; never rewrites history).
  2. **Store a finding** — for domain-intelligence queries, interpret the result and
     store it as an insight that flows into Briefing / Hub / Domains — but through the
     *same* questions-pass guards (degenerate / grounding / de-temporalisation). A fix that
     trips a guard is still stored (the user made the effort) but flagged
     ``unverified`` with a note, so it is visible yet down-weighted and never
     auto-promotable. A genuinely empty (degenerate) result has no finding to store.

This is deliberately a *repair* path — it never generates new questions and never
starts the explorer. "Fix all" simply maps this over the exact episodes it is handed.
"""
from __future__ import annotations

import logging
import re
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional
from uuid import uuid4

from pydantic import BaseModel

from pramanyx.canvas.scope import ExecutionScope
from pramanyx.db import connection, snapshot
from pramanyx.db.doors import held_to
from pramanyx.explorer.dossier import build_dossier, receipt_key
from pramanyx.explorer.frontier import signature_fields
from pramanyx.explorer.scope import tables_in_sql
from pramanyx.sql.writer import SqlWriter
from pramanyx.llm.provider import get_provider
from pramanyx.explorer import store as _store
from pramanyx.explorer.episodes import EpisodeCollector
from pramanyx.explorer.grounding import verify_finding, numeric_cells_block
from pramanyx.explorer.agent import (
    _FindingStamp,
    _semantic_metric_drift,
    _query_columns,
)
from pramanyx.explorer.feasibility import has_temporal_sql, has_vacuous_temporal
from pramanyx.explorer.verify import is_degenerate_result, has_fabricated_dimension, clamp_novelty

logger = logging.getLogger(__name__)


class _Interp(BaseModel):
    finding: str
    novelty: int = 3
    angle_covered: str = ""


# The questions pass encodes its episode `think` as "Domain X | angle=Y | <question>".
_THINK_RE = re.compile(
    r"Domain\s+(?P<domain>[^|]+?)\s*\|\s*angle=(?P<angle>[^|]+?)\s*\|\s*(?P<question>.+)",
    re.S,
)


def _parse_think(think: str) -> tuple[Optional[str], Optional[str], str]:
    m = _THINK_RE.search(think or "")
    if m:
        return m.group("domain").strip(), m.group("angle").strip(), m.group("question").strip()
    return None, None, (think or "").strip()


def _is_domain_intel(phase: str, think: str) -> bool:
    return (phase or "").startswith("domain") or "angle=" in (think or "")


def _interpret(llm, *, domain: str, question: str, sql: str, rows, columns) -> _Interp:
    """Interpret a result into a finding — same grounding-aware prompt as the questions pass."""
    cells = numeric_cells_block(rows)
    result_text = "\n".join(str(r) for r in rows[:20])
    sys = (
        "You are interpreting a SQL query result as a concise business insight. Write 1-2 "
        "sentences. Include specific numbers from the result. CRITICAL: use ONLY numbers that "
        "appear in the result — copy each value exactly, never scale it or add a magnitude "
        "suffix (K/M/B) it does not already have. Novelty: 1=trivial, 5=genuinely new."
    )
    usr = (
        f"DOMAIN: {domain}\n"
        f"QUESTION: {question}\n"
        f"SQL:\n{sql}\n\n"
        f"SQL RESULT (first 20 rows):\n{result_text}\n\n"
        f"NUMERIC VALUES IN THE RESULT (cite these exactly):\n{cells}\n\n"
        "Interpret this result as a business insight."
    )
    return llm.complete(system=sys, user=usr, response_model=_Interp)


def _scope(conn_id: str, canvas_id: Optional[str]) -> ExecutionScope:
    """A canvas in the request body needs the same edit check as a by-id route."""
    from pramanyx.canvas import sharing
    from pramanyx.canvas.store import get_canvas
    from pramanyx.metastore.sync import require_visible
    from pramanyx.org.context import current_org_id, current_user_id
    from pramanyx.security.authz import Principal, acting_person, caller, check_owner, require_identity_enabled

    uid = current_user_id()
    if require_identity_enabled() and (not uid or uid == "anonymous"):
        raise PermissionError
    principal = Principal(user_id=uid or caller(), org_id=current_org_id())
    check_owner("connection", conn_id, principal)
    require_visible(conn_id)
    if not canvas_id:
        return ExecutionScope(conn_id)
    canvas = get_canvas(canvas_id)
    if not canvas or len(canvas.scopes) != 1 or canvas.primary_connection_id != conn_id:
        raise PermissionError
    sharing.require(canvas, acting_person(principal), sharing.EDIT, curator=sharing.is_curator(principal))
    schema = canvas.scopes[0].schema_name
    # A bare table in a schema-pinned canvas must not also admit sibling.orders.
    tables = tuple(f"{schema}.{t}" if schema and "." not in t else t for t in canvas.table_filter)
    return ExecutionScope(conn_id, canvas_id, schema, tables, canvas_name=canvas.name)


@dataclass(frozen=True)
class _RepairContext:
    """Keep the original audience across model calls, including SqlWriter's own dry runs."""
    db: connection.DatabaseConnection
    scope: ExecutionScope
    reader: Optional[str]
    original_sql: str

    @property
    def dialect(self):
        return getattr(self.db, "dialect", None) or "duckdb"

    @property
    def writes_native_sql(self):
        return getattr(self.db, "writes_native_sql", False)

    @property
    def schema_name(self):
        return self.scope.eff_schema or getattr(self.db, "_schema_name", None) or getattr(self.db, "schema_name", None)

    def recheck(self):
        if self.scope != _scope(self.scope.connection_id, self.scope.canvas_id):
            raise PermissionError
        if self.reader != connection.result_cache_tenancy():
            raise PermissionError

    def check_tables(self, sql):
        hold = self.scope.held()
        if hold and hold.outside(sql, self.dialect, self.scope.eff_schema):
            raise PermissionError

    def dry_run(self, sql):
        # Some drivers EXPLAIN without passing through the usual execution door.
        self.check_tables(sql)
        self.recheck()
        return self.db.dry_run(sql)


def _version(db, sql, before):
    """Only a matching native snapshot brackets the read. Never pin a later commit."""
    try:
        version = snapshot.data_version(db, tables_in_sql(sql))
        if version and (version == before or version.startswith(("fp:", "mixed:"))):
            return version
    except Exception:
        logger.debug("No data version for the repaired query", exc_info=True)
    return None


def persist_fixed_finding(
    conn_id: str,
    *,
    original_sql: str,
    error: str,
    think: str = "",
    phase: str = "domain_intel",
    hint: str = "",
    canvas_id: Optional[str] = None,
) -> dict:
    """Repair ``original_sql``, and on a successful run heal the episode and (for
    domain-intelligence queries) store a finding through the questions-pass guards. Never
    generates new questions. Returns a result dict (see module docstring)."""
    refused = {"ok": False, "stored": False, "corrected_sql": original_sql,
               "error": "Connection or canvas access unavailable. Reopen the activity and try again."}
    try:
        scope = _scope(conn_id, canvas_id)
        reader = connection.result_cache_tenancy()
    except Exception:
        return refused

    try:
        with held_to(scope.held()), closing(scope.open()) as db:
            ctx = _RepairContext(db, scope, reader, original_sql)
            return _repair(ctx, error, think, phase, hint)
    except PermissionError:
        return refused
    except Exception:
        # Bulk fixes also call this function. Do not send driver or provider exceptions to the caller.
        logger.debug("Fix and save failed", exc_info=True)
        return {**refused, "error": "Could not complete the query repair. Reopen the activity and try again."}


def _repair(ctx: _RepairContext, error, think, phase, hint):
    from pramanyx.semantic.enforcement import rules_for_statement
    from pramanyx.sql.executor import execute_guarded
    from pramanyx.tools.schema import canvas_table_context

    db, scope = ctx.db, ctx.scope
    conn_id, canvas_id = scope.connection_id, scope.canvas_id
    out = {"ok": False, "stored": False, "corrected_sql": ctx.original_sql}
    ctx.check_tables(ctx.original_sql)
    schema = db.get_schema()
    if scope.tables:
        schema = canvas_table_context(schema, list(scope.tables))
    writer = SqlWriter(ctx, schema_str=schema)
    ctx.recheck()
    fix = writer.fix(ctx.original_sql, error or "", hint=hint, max_retries=2)
    ctx.recheck()
    if not fix.ok:
        out["error"] = fix.final_error or "could not repair the query"
        return out
    ctx.check_tables(fix.sql)
    intent = _parse_think(think)
    rules = rules_for_statement(conn_id, intent[2] or None, dialect=ctx.dialect, schema_name=ctx.schema_name)
    candidate = _is_domain_intel(phase, think)
    capture = candidate and snapshot.snapshot_receipts_enabled()
    before = None
    if capture and ctx.dialect == "duckdb":
        try:
            before = snapshot._native_snapshot(db)
        except Exception:
            logger.debug("No starting snapshot for the repaired query", exc_info=True)
    # SqlWriter.fix already owns the model retry. The executor adds deterministic guards only.
    ctx.recheck()
    result = execute_guarded(db, fix.sql, query_id="__fix_save__", schema=writer.schema, metric_rules=rules)
    ctx.recheck()
    fixed_sql = (getattr(result, "sql", None) or fix.sql).strip() or fix.sql
    ctx.check_tables(fixed_sql)
    out.update(corrected_sql=fixed_sql, explanation=fix.explanation)
    if getattr(result, "error", None):
        out["error"] = result.error
        return out

    rows = result.rows or []
    columns = result.columns or []
    if not candidate:
        out["reason"] = "query fixed; not a domain-intelligence query, so there is no finding to store"
    elif is_degenerate_result(rows, ""):
        out["reason"] = "query fixed, but the result has no real data (all-NULL / empty) — nothing to store"
    elif has_fabricated_dimension(fixed_sql):
        out["reason"] = "query fixed, but it groups by a constant literal (fabricated dimension) — vacuous, not stored"
    else:
        stamp = _FindingStamp(_version(db, fixed_sql, before) if capture else None, ctx.reader)
        ctx.recheck()
        _save_finding(ctx, out, stamp, writer.schema, intent, result)

    # No preview or resolved activity entry if the reader changed during interpretation.
    ctx.recheck()
    out.update(ok=True, columns=columns, rows=[[str(c) for c in r] for r in rows[:50]])
    try:
        EpisodeCollector(f"canvas_{canvas_id}" if canvas_id else conn_id, phase=phase or "domain_intel").add(
            think=f"✓ fix | {think}", sql=fixed_sql,
            observation=f"RESOLVED: {getattr(result, 'row_count', len(rows))} rows",
        )
    except Exception:
        logger.debug("Could not append the resolved episode", exc_info=True)
    return out


def _save_finding(ctx: _RepairContext, out, stamp: _FindingStamp, schema, intent, result):
    conn_id, canvas_id = ctx.scope.connection_id, ctx.scope.canvas_id
    original_sql, dialect = ctx.original_sql, ctx.dialect
    domain, angle, question = intent
    domain, angle = domain or "General", angle or "fixed"
    rows, columns = result.rows, result.columns
    fixed_sql = out["corrected_sql"]

    # Guards → flags. A flagged finding is still stored (user effort), marked unverified.
    flags = list(getattr(result, "caveats", None) or [])
    removed = _query_columns(original_sql) - _query_columns(fixed_sql)
    if removed and has_temporal_sql(original_sql) and not has_temporal_sql(fixed_sql):
        flags.append("the repair removed all time logic from a time-based question (de-temporalised)")
    if has_vacuous_temporal(fixed_sql):
        flags.append("the repair reduced the time computation to a constant (date difference of identical dates)")
    if _semantic_metric_drift(original_sql, fixed_sql):
        flags.append("the repair swapped the metric for a different one (e.g. revenue↔cost) — it changed WHAT is measured")

    try:
        interp = _interpret(get_provider("coder"), domain=domain, question=question, sql=fixed_sql,
                            rows=rows, columns=columns)
    except Exception:
        out["reason"] = "Query fixed, but interpretation failed. No finding was stored."
        return
    ctx.recheck()

    g = verify_finding(interp.finding, rows)
    if not g.grounded:
        flags.append(f"unverifiable number(s): {', '.join(g.ungrounded)}")
    elif not g.checked:
        flags.append("No numeric claim could be checked against the result.")

    unverified = bool(flags)

    state = _store.load_canvas(canvas_id) if canvas_id else _store.load(conn_id)
    insights = state.setdefault("insights", [])
    # Canvas and connection findings share one ledger namespace. A local list length is not a unique key.
    insight_id = _store.fresh_finding_id(state, f"{domain}__{angle}__fix{uuid4().hex[:12]}")
    signature = signature_fields(fixed_sql, dialect)
    insight = {
        "policy_scope": stamp.reader,
        "id": insight_id,
        "domain": domain,
        "angle": angle,
        "entities_involved": [],
        "dimensions": signature["dimensions"],
        "measures": signature["measures"],
        "signature": signature,
        "finding": interp.finding,
        "sql": fixed_sql,
        # Flagged findings are pinned low so they never headline or auto-promote.
        "confidence": 0.3 if unverified else min(0.95, 0.4 + clamp_novelty(interp.novelty) * 0.1),
        "novelty": 1 if unverified else clamp_novelty(interp.novelty),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "canvas_id": canvas_id,
        "schema_name": ctx.schema_name,
        "promoted_to_org": False,
        "promotion_confidence": 0.0,
        "source": "user_fix",
        "unverified": unverified,
        "verification_note": "; ".join(flags),
    }
    from pramanyx.kernel.jobs import current_job_id
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.trust.lineage_edges import column_edges, payload_columns

    tables = tables_in_sql(fixed_sql)
    dossier = build_dossier(
        question=question, sql=fixed_sql, finding=interp.finding, rationale="", rows=rows,
        grounding=g, tables=tables, state=state, generated_at=insight["generated_at"],
        data_fingerprint=state.get("schema_fingerprint"), data_version=stamp.version,
    )
    if dossier["policy_scope"] != stamp.reader:
        raise PermissionError
    if not g.checked:
        dossier["grounding"]["grounded"] = False
    lineage = [("source_sql", "sql", fixed_sql)]
    lineage.extend(("input", f"table:{t}", None) for t in sorted(tables)[:8])
    edges = column_edges([fixed_sql], dialect=dialect, schema_text=schema)
    lineage.extend(edges)
    if not unverified:
        lineage.append(("validated_by", "guard:numeric_grounding", "all magnitudes matched result cells"))
    lineage.append(("derivation", "dossier", "captured at emit time"))
    payload = {**insight, "dossier": dossier}
    if edges:
        payload["columns"] = payload_columns(edges)
    ctx.recheck()
    receipt_id = Ledger.default().artifact_write(
        "finding", receipt_key(conn_id, insight_id), payload, conn_id=conn_id, canvas_id=canvas_id,
        created_by_job=current_job_id(), lineage=lineage,
    )
    insights.append(insight)
    if canvas_id:
        _store.save_canvas(canvas_id, state)
        saved = _store.load_canvas(canvas_id)
    else:
        _store.save(conn_id, state)
        saved = _store.load(conn_id)

    # Store writes are best-effort. A ledger row alone is not a published finding.
    if not any(item.get("id") == insight_id for item in saved.get("insights", [])):
        out["reason"] = "Query fixed, but the saved finding could not be confirmed."
        return

    out.update(stored=True, receipt_id=receipt_id, insight={
        "id": insight_id, "domain": domain, "angle": angle,
        "finding": interp.finding, "unverified": unverified,
        "verification_note": insight["verification_note"],
    })
    out["reason"] = (
        "saved as a finding (UNVERIFIED — " + "; ".join(flags) + ")" if unverified
        else "saved as a finding"
    )
    logger.info(
        "[fix_persist:%s] %s/%s — stored %sfinding from user fix",
        conn_id, domain, angle, "UNVERIFIED " if unverified else "",
    )
