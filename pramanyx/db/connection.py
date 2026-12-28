"""
Database connection abstraction.

Each backend implements execute() and get_schema() so the agent
works identically regardless of what's underneath.
SQLGlot handles dialect translation transparently.
"""
from __future__ import annotations

import hashlib
import json
import logging as _logging
import os
import re
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional

import duckdb
import sqlglot

from urllib.parse import urlsplit

from pramanyx.db.dialects import known_dialect, sql_for_engine
from pramanyx.db.signing import sign
from pramanyx.db.doors import add as _add_doors, door_dialect, door_schema, held as _held, passed as _passed, split_stamp, statement_is_internal, through_door
from pramanyx.db.errors import ConnectionUnreachable, classify_error, is_unreachable
from pramanyx.db.single_flight import single_flight_build
from pramanyx.control_plane.contracts.execution import QueryResult

# Security baseline — imported lazily to avoid circular imports at module load

# GM-5 (ROADMAP §3.49) — a statement is platform plumbing because its CALLER says so (`internal=True` on the door
# call), never because of how its label is spelled. The label decided it before: any `__dunder__` label, and a
# hand-listed set of bare ones, skipped the safety check, the audit row and PII redaction, while a second hand-list
# forced some dunder labels back through. The census found 21 statements a model, a person or a stored definition
# wrote exempt only by that spelling — a person's bulk SQL and ALTER COLUMN, the model's repaired exploration SQL,
# the answer re-check — and 24 of the platform's own probes audited as activity. Who may declare it is held by the
# census (`tests/unit/test_sql_door_census.py`): the platform's own statements, and each exception with its reason.


def _security_pre(connection_id: str, hypothesis_id: str, sql: str) -> QueryResult | None:
    """Run safety check. Returns a blocked QueryResult if the query is not allowed, else None.

    DE-1 (ROADMAP §3.51) — the parse step runs HERE, at the one step every connector's door calls, in the dialect of
    the engine behind that door (`doors.door_dialect`). It ran in the built-in DuckDB and Postgres `_run` only, so
    BigQuery, Snowflake, MySQL, Exasol and the file and API connectors handed the engine a statement the safety
    checker alone had read: measured on `f02c8f22`, `/*!50000 DROP TABLE users */` was flagged SUSPICIOUS and run,
    and `SELECT … INTO OUTFILE` rated SAFE. A connector cannot skip the step now, because it is not the connector's.
    Outside a door — `gate_user_sql` at an endpoint, the cross-source gates — there is no engine yet, and the step
    waits for the door the statement then goes through. It runs before the internal declaration is read, as the
    built-in connections always ran it: a platform statement is parsed too, and the workbench's metadata rule
    (`_METADATA_LABELS`) keeps its meaning."""
    dialect = door_dialect()
    if dialect is not None:
        ok, reason = _validate(sql, dialect, allow_metadata=hypothesis_id in _METADATA_LABELS)
        if not ok:
            _passed("blocked:validation")
            return QueryResult(hypothesis_id=hypothesis_id, sql=sql, columns=[], rows=[], row_count=0, error=reason)
        _passed(f"validated:{dialect}")
    # Exploration principles §6 — a table a person turned off is never read by the platform, its own probes included,
    # so this runs BEFORE the internal declaration is read. A person's own reads (the SQL editor, the Catalog) pass.
    refused = _exclusion_refusal(connection_id, hypothesis_id, sql, dialect)
    if refused:
        _passed("blocked:exclusion")
        return QueryResult(hypothesis_id=hypothesis_id, sql=sql, columns=[], rows=[], row_count=0, error=refused)
    if statement_is_internal():
        _passed("internal")
        _count_internal(connection_id)
        return None  # platform plumbing — never block or audit; counted, so the audit page can say it ran
    from pramanyx.cloud.releases import production, refusal
    try:
        blocked = refusal(sql, dialect, production())
    except Exception:
        blocked = "Query policy unavailable. Ask an administrator to check the policy store."
    if blocked:
        _passed("blocked:policy")
        return QueryResult(hypothesis_id=hypothesis_id, sql=sql, columns=[], rows=[], row_count=0, error=blocked)
    # The user, 2026-11-23 — a turn on a Data Canvas reads only the canvas's tables (`doors.Held`). The platform's own
    # probes above (a schema read, a sample) are not the data a turn answers from; outside a turn nothing is held.
    canvas = _held()
    if canvas is not None:
        outside = canvas.outside(sql, dialect, door_schema())
        if outside:
            _passed("blocked:canvas")
            return QueryResult(hypothesis_id=hypothesis_id, sql=sql, columns=[], rows=[], row_count=0,
                               error=canvas.refusal(outside))
    try:
        from pramanyx.security.safety import SafetyChecker, SafetyVerdict
        from pramanyx.security.audit  import AuditLogger
        # The checker's syntax-tree checks parse in the engine's dialect too (DE-1); outside a door, in none. It reads
        # the statement without who asked (`doors.stamp_asker`): the platform's own comment, read as an inline comment,
        # flagged every statement a person's question sent since 2026-11-18 — a second audit row for each, and each
        # counted twice wherever reads are counted.
        result = SafetyChecker.check(split_stamp(sql)[0], dialect=dialect)
        _passed("safety-checked")
        if result.verdict == SafetyVerdict.BLOCKED:
            _passed("blocked:safety")
            AuditLogger.log(
                connection_id=connection_id,
                hypothesis_id=hypothesis_id,
                sql=sql,
                verdict="blocked",
                error=result.reason,
            )
            return QueryResult(
                hypothesis_id=hypothesis_id,
                sql=sql,
                columns=[],
                rows=[],
                row_count=0,
                error=f"[BLOCKED] {result.reason}",
            )
        if result.verdict == SafetyVerdict.SUSPICIOUS:
            _passed("flagged:suspicious")
            # Log but allow — the query still runs
            AuditLogger.log(
                connection_id=connection_id,
                hypothesis_id=hypothesis_id,
                sql=sql,
                verdict="suspicious",
            )
    except Exception as exc:
        # Fail CLOSED: a safety control that errors must DENY, not allow (SEC-02).
        # K4-honest — the failure is observable (counter + journal), not silent.
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "safety gate errored; failing closed", counter="security.gate_error")
        _passed("blocked:safety")
        return QueryResult(
            hypothesis_id=hypothesis_id,
            sql=sql,
            columns=[],
            rows=[],
            row_count=0,
            error="[BLOCKED] safety check unavailable",
        )
    return None


# ── SE-0: typed result capture ─────────────────────────────────────────────────
# Legacy execute() stringifies every value ('NULL' for a real NULL), which the agent
# prompt contract depends on. The typed path captures the RAW row values and cursor
# types as a side channel at the same materialisation site, via a same-thread
# ContextVar sink: execute() signatures stay untouched (legacy byte-identical by
# construction), and — unlike an instance attribute — a pooled, reused connection
# object can't leak one request's capture into another's.
from contextvars import ContextVar as _ContextVar

_TYPED_SINK: _ContextVar[dict | None] = _ContextVar("pramanyx_typed_sink", default=None)


def _offer_typed_rows(rows, *, truncated: bool, types: list[str]) -> None:
    """Called by an executor at its row-materialisation site, BEFORE stringification.
    No-op unless an execute_typed() call is active on this thread. ``rows`` must be
    the same slice the legacy result will carry — _security_post mirrors its budget
    slice and PII redaction onto this sink positionally, which requires alignment."""
    sink = _TYPED_SINK.get()
    if sink is None:
        return
    sink["rows"] = [list(r) for r in rows]
    sink["types"] = list(types)
    sink["truncated"] = bool(truncated)
    sink["armed"] = True


def _typed_mirror_slice(max_rows: int) -> None:
    """Mirror _security_post's budget slice onto an active typed sink. Fail closed:
    any surprise disarms the capture rather than risking a typed row the legacy
    path dropped."""
    sink = _TYPED_SINK.get()
    if sink is None or not sink.get("armed"):
        return
    try:
        if len(sink["rows"]) > max_rows:
            # DE-5d: the budget cut rows the connector had returned whole, so the connector's own
            # `truncated` (its cap was not reached) is no longer the truth — the response would
            # say "complete" over a result the budget shortened.
            sink["rows"] = sink["rows"][:max_rows]
            sink["truncated"] = True
    except Exception:
        sink["armed"] = False


def _typed_mirror_redaction(before, after) -> None:
    """Mirror PII redaction positionally onto an active typed sink: every cell the
    scanner changed gets the redacted STRING in the typed rows too. On any shape
    mismatch the capture disarms — a typed value that skipped redaction must never
    leave the process."""
    sink = _TYPED_SINK.get()
    if sink is None or not sink.get("armed"):
        return
    try:
        rows = sink["rows"]
        if len(rows) != len(after) or len(before) != len(after):
            sink["armed"] = False
            return
        for i, (b_row, a_row) in enumerate(zip(before, after)):
            if len(rows[i]) != len(a_row) or len(b_row) != len(a_row):
                sink["armed"] = False
                return
            for j, (b, a) in enumerate(zip(b_row, a_row)):
                if b != a:
                    # A coordinate the scan rounded stays a number in the typed rows (R14b); anything masked is
                    # the masking string, whatever its type was.
                    if isinstance(rows[i][j], (int, float)) and not isinstance(rows[i][j], bool):
                        try:
                            rows[i][j] = float(a)
                            continue
                        except (TypeError, ValueError):
                            pass
                    rows[i][j] = a
    except Exception:
        sink["armed"] = False


def _count_internal(connection_id: str) -> None:
    """One more platform statement the audit page does not list, but says ran (GM-5). Never blocks the statement."""
    try:
        from pramanyx.security.audit import InternalCounter
        InternalCounter.count(connection_id)
    except Exception as exc:  # noqa: BLE001
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the internal-statement count is best-effort; the statement runs", counter="audit.internal_count")


def _exclusion_refusal(connection_id: str, label: str, sql: str, dialect: Optional[str]) -> str:
    """The sentence a statement is refused with because it names a table or schema a person turned off, or "" —
    read through the kernel's seam (`kernel/registries/exclusions.py`), which the agent's declarations store fills.
    An unreadable declaration refuses nothing, with a trace — the lookup is a restraint, not the safety gate."""
    from pramanyx.kernel.registries.exclusions import refusal_for
    return refusal_for(connection_id, label, sql, dialect, door_schema())


def gate_user_sql(connection_id: str, label: str, sql: str) -> QueryResult | None:
    """Safety gate for **user-issued** SQL (Query Builder / bulk read).

    Runs SafetyChecker + audit on the RAW user SQL and returns a BLOCKED
    QueryResult to surface to the client, or None when the query is allowed.

    This must be called at the endpoint, before the SQL is wrapped or
    dispatched, for two reasons:
      1. ``bulk_read()`` reaches ConnectorX directly and never passes through
         ``execute()`` / ``_security_pre`` at all.
      2. The runner wraps user SQL as ``SELECT * FROM (<raw>) __q LIMIT n``,
         which demotes a first-token ``DELETE``/``DROP`` to a body token and
         slips it under the block threshold — so the inner gate can't be
         trusted for the user surface.

    Called outside any door, so no statement's `internal` declaration is in force: a person's SQL is always checked
    and audited, whatever its label (GM-5).
    """
    return _security_pre(connection_id, label, sql)


def _output_sources(sql: str) -> dict:
    """Each output column of ``sql`` → the source column names it is read from, and whether it IS one of them —
    what the PII classification reads when a column's own name does not say (`security.pii.classify`): `street_address
    AS a`, `CONCAT(first_name, ' ', last_name) AS who`. Traced by the statement's column lineage in the dialect of the
    door it is passing; {} when the tracer cannot say, and the name and value readings stand alone."""
    if not sql or len(sql) > 50_000:
        return {}
    from pramanyx.sql.lineage import column_lineage, is_bare_column
    lin = column_lineage(sql, dialect=door_dialect())
    out: dict[str, tuple[list[str], bool]] = {}
    for o in lin.outputs:
        if o.sources:
            out[o.name] = ([s.column for s in o.sources], is_bare_column(o.expression))
    return out


def _security_post(
    connection_id: str,
    hypothesis_id: str,
    sql: str,
    result: QueryResult,
    duration_ms: float,
    also_read: "list[str] | tuple[str, ...]" = (),
    *, profile: str | None = None,
) -> QueryResult:
    """PII redaction + audit logging + budget enforcement. Returns (possibly modified) result.

    ``also_read`` names the other connections an answer's rows were read from — a join across sources. The
    strictest row budget among all of them applies, and the audit log records the answer under each one, so every
    connection's trail shows the answers its rows reached."""
    if statement_is_internal():
        return result  # platform plumbing — skip PII/audit, but still return rows (the trail already says "internal")
    read_from = list(dict.fromkeys([connection_id, *(c for c in also_read if c)]))
    protected = False
    try:
        from pramanyx.security.pii     import PiiScanner
        from pramanyx.security.sandbox import get_budget

        # 1. Row budget — truncate silently. Carry caveats/annotations through the
        # reconstruction: the budget slice must shorten the rows, not silently
        # discard the guard findings attached to the result (SE-0 forwards caveats
        # to the caller, so dropping them here would blank exactly the runs the
        # budget touched).
        max_rows = min(get_budget(read_id).max_rows for read_id in read_from)
        if len(result.rows) > max_rows:
            _passed(f"row-budget:{max_rows}")
            result = QueryResult(
                hypothesis_id=result.hypothesis_id,
                sql=result.sql,
                columns=result.columns,
                rows=result.rows[:max_rows],
                row_count=result.row_count,
                error=result.error,
                caveats=result.caveats,
                annotations=result.annotations,
            )
            _typed_mirror_slice(max_rows)

        # 2. PII — redact, block, or stand aside, as the ACTIVE AGENT's policy says
        #    (VA-8). No agent, or no policy, means `redact`: exactly what this did before
        #    the policy existed, so the default path is unchanged byte for byte.
        from pramanyx.govern import guardrails
        _agent_id, _policy = guardrails.active_policy()
        pii_count = 0
        pii_blocked = 0
        if result.rows and (not result.columns or any(len(r) != len(result.columns) for r in result.rows)):
            raise ValueError("Cannot match result cells to their columns")
        if result.columns and result.rows and _policy.pii != "off":
            _pre_scan_rows = result.rows
            scan = PiiScanner.scan_and_redact(result.columns, result.rows,
                                              sources_of=lambda: _output_sources(result.sql or sql))
            # Recorded whether or not anything was found. A rate needs its denominator,
            # and "checked, nothing there" is the denominator (govern/guardrails.record).
            guardrails.record("pii", blocked=bool(scan.redacted_count and _policy.pii == "block"),
                              detail=_policy.pii, agent_id=_agent_id,
                              observed={"found": int(scan.redacted_count)})
            if scan.redacted_count > 0 and _policy.pii == "block":
                # The whole result, not a redacted copy of it. An operator choosing
                # `block` has decided this agent may not see rows that contain PII at
                # all — handing back the same rows with holes punched in them would be
                # the `redact` policy wearing the `block` name.
                #
                # Replaced rather than returned: the audit log below is the one record an
                # operator goes to after an incident, and a block is the single most
                # important thing for it to contain. An early return would have written
                # nothing there at all.
                pii_blocked = scan.redacted_count
                pii_count = scan.redacted_count
                _passed("pii-blocked")
                # The message carries NO count, and the words the anti-probing guard
                # watches for stay out of the rebuild below — including out of comments
                # inside it, since that guard reads the source text. The number of matches
                # is itself a probing signal: somebody who can ask questions and read how
                # many values were caught can binary-search a column they were never
                # shown. The count goes to the audit log, which is out of band.
                _blocked_message = ("Blocked by this agent's sensitive-data guardrail: "
                                    "the result contains values this agent is configured "
                                    "to withhold rather than mask.")
                result = QueryResult(
                    hypothesis_id=result.hypothesis_id,
                    sql=result.sql,
                    columns=result.columns,
                    rows=[],
                    row_count=0,
                    error=_blocked_message,
                    caveats=result.caveats,
                    annotations=result.annotations,
                )
            elif scan.redacted_count > 0:
                # Withheld is said (R14b): the columns masked or rounded, each with what it is, ride the result's
                # caveats — every door that shows a result shows its caveats, so the reader is told, never left to
                # read `[REDACTED]` as the data.
                _said = scan.sentence
                result = QueryResult(
                    hypothesis_id=result.hypothesis_id,
                    sql=result.sql,
                    columns=result.columns,
                    rows=scan.rows,
                    row_count=result.row_count,
                    error=result.error,
                    caveats=list(dict.fromkeys([*(result.caveats or []), *([_said] if _said else [])])),
                    annotations=result.annotations,
                )
                pii_count = scan.redacted_count
                _typed_mirror_redaction(_pre_scan_rows, scan.rows)
                _passed(f"pii-redacted:{pii_count}")
            else:
                _passed("pii-checked")

        # Only the audit is best effort. Never hand an unchecked result to typed capture or post-execute hooks.
        protected = True
        from pramanyx.security.audit import AuditLogger
        for read_id in read_from:
            record_id = AuditLogger.log(
                connection_id=read_id,
                hypothesis_id=hypothesis_id,
                sql=sql,
                verdict="pii_blocked" if pii_blocked else "safe",
                row_count=result.row_count,
                duration_ms=duration_ms,
                pii_redacted=pii_count,
                error=result.error,
                profile=profile if not (pii_count or pii_blocked or also_read) else None,
                single_source=not also_read,
            )
            if not (pii_count or pii_blocked or also_read):
                result._history_id = record_id
        _passed("audited")
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        if not protected:
            tolerate(exc, "result policy check failed; withholding rows", counter="security.post_error")
            _passed("blocked:result-policy")
            return QueryResult(hypothesis_id=hypothesis_id, sql=sql, columns=[], rows=[], row_count=0,
                               error="[RESULT POLICY] Result withheld because its access checks could not finish.")
        tolerate(exc, "post-execution audit unavailable", counter="security.post_error")
    # Per-run compute metering — best-effort, no-op outside a metered run.
    try:
        from pramanyx.kernel import metering
        metering.record_query(getattr(result, "row_count", 0) or 0, duration_ms, sql)
    except Exception as _m_exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(_m_exc, "query metering", counter="metering")
    # Post-execute hooks (agent-registered): e.g. the in-SQL AI-column Trust-Receipt
    # (R8 provenance for a governed prompt()/embedding() UDF). No-op if none registered.
    from pramanyx.kernel.registries.execution_hooks import run_post_execute_hooks
    run_post_execute_hooks(sql, result, connection_id)
    return result


# ── Public security gate (stable interface for out-of-module connectors) ──────
# Connectors living outside this module (pramanyx/connectors/**) should gate
# execution through these, rather than reaching for the leading-underscore
# internals. Thin forwarders — the policy lives in _security_pre/_security_post.

def security_pre(connection_id: str, hypothesis_id: str, sql: str) -> "QueryResult | None":
    """Pre-execution safety gate. Returns a blocked QueryResult, or None to proceed."""
    return _security_pre(connection_id, hypothesis_id, sql)


def security_post(connection_id: str, hypothesis_id: str, sql: str,
                  result: "QueryResult", duration_ms: float,
                  also_read: "list[str] | tuple[str, ...]" = (), *, profile: str | None = None) -> "QueryResult":
    """Post-execution PII redaction + audit + budget. Returns the (possibly modified) result. ``also_read`` names the
    other connections a cross-source answer read: the strictest budget applies and each one records the answer."""
    return _security_post(connection_id, hypothesis_id, sql, result, duration_ms, also_read, profile=profile)


def offer_typed_rows(rows, *, truncated: bool, types: list[str]) -> None:
    """SE-0 typed capture at an out-of-module connector's materialisation site —
    the public face of ``_offer_typed_rows`` (same contract), so connectors never
    import leading-underscore internals."""
    _offer_typed_rows(rows, truncated=truncated, types=types)


def _row_policy_principal() -> "tuple[str, str, list[str]] | None":
    """``(org_id, user_id, roles)`` the RBAC row policy applies to for THIS request, or ``None`` when the
    policy is inert because identity is optional or there is no identified user.

    Shared by ``enforce_row_policy`` (which injects the filters) and ``result_cache_tenancy`` (which
    fingerprints them) so the two can never drift on *whether a request is scoped* and *by whom*. May raise
    on an unexpected resolver error — every caller treats a raise as FAIL-CLOSED."""
    from pramanyx.org.context import current_org_id, current_user_id
    from pramanyx.security.authz import Principal, require_identity_enabled
    if not require_identity_enabled():
        return None
    user = current_user_id()
    if not user:                              # not an identified user request → nothing to scope
        return None
    org = current_org_id()
    from pramanyx.rbac.resolver import resolve_roles
    return org, user, resolve_roles(Principal(user_id=user, org_id=org))


def row_policy_for_actor(org_id: str, user_id: str) -> "tuple[str, str, list[str]] | None":
    """Return the current policy principal only when it matches both expected identities."""
    principal = _row_policy_principal()
    return principal if principal and principal[:2] == (org_id, user_id) else None


def rbac_filtered_tables() -> set[tuple[str, ...]]:
    """Table names whose whole-table counts the current role must not receive in the catalog."""
    principal = _row_policy_principal()
    if principal is None:
        return set()
    from pramanyx.rbac.row_policy import resolve_row_filters
    from pramanyx.sql.rls import bare_name
    org, user, roles = principal
    # As in inject_row_filters, a bare rule matches the table in every schema.
    return {tuple(bare_name(p) for p in name.split(".")[-2:]) for name in resolve_row_filters(roles, org, user)}


def enforce_row_policy(conn: "DatabaseConnection", hypothesis_id: str,
                       sql: str) -> "tuple[str, QueryResult | None]":
    """RBAC row-level policy (Rec 7): AND the caller's per-role row filters into ``sql`` before execution.

    Returns ``(sql, None)`` to proceed with the (possibly rewritten) SQL, or ``(sql, blocked_result)`` to
    refuse. Check object policies against the authored projections before injecting RBAC's internal
    SELECT * wrappers. This lets readers select permitted columns when both policies cover one table.
    A failure in either check blocks execution.

    Injects on the DuckDB-form SQL these transpile-from-DuckDB engines receive (before translate/normalize),
    so the wrapped subqueries transpile with the rest of the statement.

    Punch list 96 — the policies read the statement without its stamp of who asked (`db.doors.stamp_asker`), which is
    put back on what they hand on: a rewrite never loses it, and never reads it as part of the query."""
    from pramanyx.db.doors import split_stamp
    sql, stamp = split_stamp(sql)

    scoped, blocked = _enforce_object_policies(conn, hypothesis_id, sql)
    if blocked is not None:
        return sql, blocked

    try:
        ctx = _row_policy_principal()
        if ctx is None:
            return scoped + stamp, None
        org, user, roles = ctx
        from pramanyx.rbac.row_policy import resolve_row_filters
        filters = resolve_row_filters(roles, org, user)
        if not filters:
            return scoped + stamp, None
        from pramanyx.sql.rls import inject_row_filters
        from pramanyx.db.dialects import authored_dialect
        filtered = inject_row_filters(scoped, filters, authored_dialect(conn))
        if filtered != scoped:
            from pramanyx.db.doors import say
            _passed("row-policy")
            say("A row access policy limited the rows available to this query.")
    except Exception as exc:  # noqa: BLE001 — fail CLOSED: an un-appliable policy blocks, never leaks
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "row-policy injection failed; blocking the query (fail-closed)",
                 counter="rbac.row_policy.blocked")
        _passed("blocked:row-policy")
        return sql, QueryResult(
            hypothesis_id=hypothesis_id, sql=sql, columns=[], rows=[], row_count=0,
            error="[ROW POLICY] query blocked — the row-level access policy could not be safely applied")
    return filtered + stamp, None


def _enforce_object_policies(conn: "DatabaseConnection", hypothesis_id: str,
                             sql: str) -> "tuple[str, QueryResult | None]":
    """Arc ED, ED-1 — the released ontology's row policies and sensitive properties at the connection's door (none
    declared: ``(sql, None)``, untouched). A statement that reads what the reader may not is refused with why; one whose
    policies cannot be applied is refused rather than run unfiltered (fail-closed)."""
    from pramanyx.kernel.registries import object_policies
    try:
        if not object_policies.applies():
            return sql, None
        from pramanyx.db.dialects import authored_dialect
        return object_policies.apply(getattr(conn, "_connection_id", "") or "", sql, authored_dialect(conn)), None
    except Exception as exc:  # noqa: BLE001 — fail CLOSED: a policy that cannot be applied blocks, never leaks
        from pramanyx.sql.rls import PolicyRefused
        if isinstance(exc, PolicyRefused):
            reason = str(exc)
        else:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "the object policies could not be applied; blocking the statement (fail-closed)",
                     counter="ontology.security_sql.blocked")
            reason = "the object policies could not be safely applied to it"
        _passed("blocked:object-policy")
        return sql, QueryResult(hypothesis_id=hypothesis_id, sql=sql, columns=[], rows=[], row_count=0,
                                error=f"[OBJECT POLICY] refused — {reason}")


def result_replay_allowed(connection_id: str, sql: str, tenancy: str | None) -> bool:
    """Recheck the current reader before serving materialized rows.

    Group membership alone does not version an entity's predicates or masks.
    A newly refused read, or one requiring a rewrite, must go back through
    execution. A missing policy provider or unreadable dialect is a cache miss.
    """
    from types import SimpleNamespace
    from pramanyx.db.dialects import authored_dialect
    from pramanyx.db.registry import get_conn_type
    from pramanyx.govern.guardrails import active_policy
    from pramanyx.kernel.registries import object_policies

    if active_policy()[1].pii != "redact" or _held() is not None:
        return False
    live = result_cache_tenancy()
    if live is not None and live != tenancy:
        return False
    if not object_policies.applies():
        return True
    traits = connection_traits(get_conn_type(connection_id))
    if not traits["dialect"] or not live:
        return False
    dialect = authored_dialect(SimpleNamespace(**traits))
    return object_policies.apply(connection_id, sql, dialect) == sql


def result_cache_tenancy() -> "str | None":
    """Cache-partition fingerprint for RESULT caches (see ``pramanyx/db/matcache.py``) under the RBAC row policy.

    ``None`` → the policy is inert for this request (identity / capability / user absent); the caller
    uses the legacy ``(conn_id, sql)`` key, **byte-identical** to pre-policy behaviour. A deployment
    without identity lands here, so nothing about caching changes until the policy actually applies.

    ``str``  → the policy gate is LIVE for an identified user; the token folds ``(org_id, effective roles,
    resolved row filters)`` so a cached result is only ever reused by a principal entitled to
    identically-filtered rows. The resolved-filter *text* doubles as the policy VERSION — edit a policy and
    the fingerprint changes, so entries written under the old policy become unreachable (never served across
    a policy edit). Two principals share an entry iff they resolve to the same filters (e.g. same-org same-role
    users under an ``org_id``-scoped policy) — which is exactly when they are entitled to the same rows.

    Mirrors ``enforce_row_policy``'s gate via the shared ``_row_policy_principal`` so it returns a real
    fingerprint on *exactly* the requests that get filtered. Fails CLOSED: if the gate is live but the
    fingerprint cannot be computed, returns a per-call unique token so the entry can be neither shared nor
    reused (the cache is effectively bypassed for that call) — never the legacy key.

    Arc ED, ED-1 — while the ontology's own declarations apply to the request (`kernel/registries/object_policies`), the
    reader and their groups are folded in too: two readers share an entry only when they are the same parties in the same groups."""
    try:
        ctx = _row_policy_principal()
        from pramanyx.kernel.registries.object_policies import tenancy
        reader = tenancy()
        # Keep old results out of reach when a restricted column is published,
        # including during the gap between a cache lookup and the next read.
        from pramanyx.cloud.releases import production
        restricted = production().get("denied")
        if restricted:
            reader = json.dumps([reader, restricted], separators=(",", ":"))
        if ctx is None and reader is None:
            return None
        if ctx is None:
            return "os:" + hashlib.sha256(reader.encode()).hexdigest()[:24]
        org, user, roles = ctx
        from pramanyx.rbac.row_policy import resolve_row_filters
        filters = resolve_row_filters(roles, org, user)
        fold = {"org": org, "roles": sorted(roles), "filters": {k: filters[k] for k in sorted(filters)}}
        if reader is not None:
            fold["reader"] = reader
        payload = json.dumps(fold, separators=(",", ":"), sort_keys=True)
        return "rp:" + hashlib.sha256(payload.encode()).hexdigest()[:24]
    except Exception as exc:  # noqa: BLE001 — fail CLOSED: a shared/legacy key here would be the leak
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "result-cache tenancy fingerprint failed; bypassing the cache for this call (fail-closed)",
                 counter="matcache.tenancy.failed")
        import uuid
        return "rp-blocked:" + uuid.uuid4().hex


# ── Proactive PostgreSQL dialect transforms ───────────────────────────────────
# Applied to every Postgres query *before* execution to prevent the most
# common class of type errors without needing a retry round-trip.

# Locates each ROUND( token so the paren-aware rewriter can take over.
_ROUND_OPEN = re.compile(r"\bROUND\s*\(", re.IGNORECASE)

# (col1 - col2)::numeric  where operands look like timestamp columns
# → EXTRACT(EPOCH FROM (col1 - col2)) / 86400.0
_INTERVAL_NUMERIC = re.compile(
    r"\(([^()]+?)\s*-\s*([^()]+?)\)\s*::\s*(?:numeric|integer|float)",
    re.IGNORECASE,
)
_TS_HINT = re.compile(
    r"date|time|_at\b|timestamp|created|updated|delivered|approved|purchase|shipping",
    re.IGNORECASE,
)


def _find_top_level_comma(s: str) -> int | None:
    """Return the index of the last comma at paren-depth 0, or None."""
    depth = 0
    last = None
    for i, ch in enumerate(s):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "," and depth == 0:
            last = i
    return last


def _already_numeric(arg: str) -> bool:
    """Whether ``arg`` is a cast to numeric as it stands — `(x)::numeric`, `x::numeric(10, 2)`, `CAST(x AS DECIMAL(18, 3))`
    — so a ROUND over it needs no second cast. Only `::numeric` at its end was recognised, so the `CAST(… AS DECIMAL(18, 3))`
    translation makes of one was cast again on every run of translated SQL (seen 2026-11-09: three casts deep)."""
    exp = sqlglot.exp
    try:
        node = sqlglot.parse_one(arg, read="postgres")
    except Exception:  # noqa: BLE001 — what cannot be read is cast, as before
        return False
    while isinstance(node, exp.Paren):
        node = node.this
    return isinstance(node, exp.Cast) and node.to.this == exp.DataType.Type.DECIMAL


def _pg_fix_round(sql: str) -> str:
    """
    Rewrite every two-argument ROUND(expr, N) → ROUND((expr)::numeric, N).

    PostgreSQL's ROUND(double precision, integer) does not exist — only the
    numeric overload accepts a precision argument.  Arithmetic expressions
    (100.0 * x / y, SUM(a)/COUNT(*), etc.) silently return double precision,
    so we unconditionally cast the first argument to numeric.  The cast is a
    no-op when the expression is already numeric, so this is always safe.
    """
    parts: list[str] = []
    pos = 0
    for m in _ROUND_OPEN.finditer(sql):
        parts.append(sql[pos:m.end()])   # everything up to and including "ROUND("
        # Walk forward tracking paren depth to find the matching ")"
        depth = 1
        j = m.end()
        while j < len(sql) and depth > 0:
            if sql[j] == "(":
                depth += 1
            elif sql[j] == ")":
                depth -= 1
            j += 1
        # sql[m.end() : j-1] is the raw content inside ROUND(...)
        inner = sql[m.end(): j - 1]
        pos = j  # character after the closing ")"

        comma = _find_top_level_comma(inner)
        if comma is not None:
            precision = inner[comma + 1:].strip()
            if re.match(r"^\d+$", precision):          # second arg is a plain integer
                first_arg = inner[:comma].strip()
                if not _already_numeric(first_arg):
                    first_arg = f"({first_arg})::numeric"
                parts.append(f"{first_arg}, {precision})")
                continue
        # Not a two-arg ROUND, or precision isn't a plain literal — leave untouched
        parts.append(inner + ")")

    parts.append(sql[pos:])
    return "".join(parts)


def _pg_fix_nullif_timestamps(sql: str, varchar_ts_cols: list[tuple[str, str]]) -> str:
    """col::TIMESTAMP → NULLIF(col, '')::TIMESTAMP for known VARCHAR timestamp columns."""
    for _table, col in varchar_ts_cols:
        pat = re.compile(
            rf"\b{re.escape(col)}\s*::\s*TIMESTAMP\b", re.IGNORECASE
        )
        sql = pat.sub(f"NULLIF({col}, '')::TIMESTAMP", sql)
    return sql


def _pg_fix_interval_arithmetic(sql: str) -> str:
    """(ts_col - ts_col)::numeric → EXTRACT(EPOCH FROM (...)) / 86400.0."""
    def _replace(m: re.Match) -> str:
        a, b = m.group(1).strip(), m.group(2).strip()
        if _TS_HINT.search(a) or _TS_HINT.search(b):
            return f"EXTRACT(EPOCH FROM ({a} - {b})) / 86400.0"
        return m.group(0)  # not timestamp-looking — leave as-is
    return _INTERVAL_NUMERIC.sub(_replace, sql)


# ── DuckDB: SQL written back by sqlglot, with the query-level sample where DuckDB takes it ──
# DuckDB's grammar takes a query-level sample (`USING SAMPLE …`) straight after QUALIFY and refuses it
# after ORDER BY, LIMIT or OFFSET. sqlglot's DuckDB writer puts it at the very end of the statement, so
# valid DuckDB failed once written back: `… USING SAMPLE 10% LIMIT 5` ran as `… LIMIT 5 USING SAMPLE
# SYSTEM (10 PERCENT)`, answered with `syntax error at or near "USING"`. Measured 2026-09-17 on DuckDB
# 1.5.2 with sqlglot 30.8.0, and unchanged in 30.18.0, the newest release. A table-level TABLESAMPLE is
# written on its own table and never moved.

_DUCKDB_DIALECT = sqlglot.Dialect.get_or_raise("duckdb")


class _DuckDBWriter(_DUCKDB_DIALECT.generator_class):
    """sqlglot's own DuckDB writer, with a query-level sample written after QUALIFY instead of after LIMIT."""

    AFTER_HAVING_MODIFIER_TRANSFORMS = {
        **_DUCKDB_DIALECT.generator_class.AFTER_HAVING_MODIFIER_TRANSFORMS,   # WINDOW, then QUALIFY
        "sample": lambda self, e: self.sql(e, "sample"),
    }

    def after_limit_modifiers(self, expression: sqlglot.exp.Expr) -> list[str]:
        # Everything the writer puts after LIMIT except the sample, which is written above. Subtracted
        # from what the library returns rather than reimplemented, so a modifier sqlglot adds later is
        # still written — and if sqlglot ever moves the sample itself, the clause appears TWICE and the
        # tests say so, rather than this override going quietly wrong.
        sample = self.sql(expression, "sample")
        return [part for part in super().after_limit_modifiers(expression) if not sample or part != sample]


def _write_duckdb(tree: sqlglot.exp.Expr) -> str:
    """``tree`` as DuckDB SQL, spelled exactly as sqlglot's DuckDB writer spells it except for where a
    query-level sample goes. Like ``sqlglot.transpile``, it does not copy ``tree`` first."""
    return _DuckDBWriter(dialect=_DUCKDB_DIALECT).generate(tree, copy=False)


# ── DuckDB: an engine refusal healed after the engine names it ────────────────
# The model writes SQLite's JULIANDAY for day differences, and DuckDB has no such function. The
# DuckDB rules forbid it by name at generation; measured 2026-09-13, both ON-10 falsifier runs still
# lost their lag question to it, in every arm that wrote SQL. Healed where every path that runs SQL
# on DuckDB converges, and only after DuckDB itself refused — the error-driven posture of the BigQuery
# connector's date-literal retry: nothing is rewritten speculatively.

#: The exact refusal the heal may answer.
_JULIANDAY_REFUSAL = re.compile(r"Scalar Function with name julianday does not exist", re.IGNORECASE)


def is_julianday_refusal(error: str) -> bool:
    return bool(_JULIANDAY_REFUSAL.search(error or ""))


def rewrite_julianday(sql: str) -> str:
    """The refused SQL with each one-argument ``JULIANDAY(x)`` written as DuckDB's
    ``(julian(CAST(x AS TIMESTAMP)) - 0.5)`` — or "" when there is nothing to rewrite (a query that
    will not parse is a query we must not touch).

    The same number, not a nearby one: SQLite counts the Julian day from noon and DuckDB's ``julian``
    from midnight, so half a day is the whole difference (measured against SQLite:
    julianday('2024-01-01 18:00:00') = 2460311.25, julian(TIMESTAMP '2024-01-01 18:00:00') = 2460311.75).
    A difference of two stays FRACTIONAL days — never the calendar-day count ``date_diff`` gives, which
    would change the answer rather than heal it. ``JULIANDAY('now')`` is the current moment; a call with
    SQLite's modifiers ('+1 day', 'start of month') has no reading here and is left as written, so its
    retry fails the way the original did."""
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except Exception:
        return ""
    exp = sqlglot.exp
    changed = False

    def _swap(node):
        nonlocal changed
        if not (isinstance(node, exp.Anonymous) and str(node.name).lower() == "julianday"
                and len(node.expressions) == 1):
            return node
        arg = node.expressions[0].copy()
        if isinstance(arg, exp.Literal) and arg.is_string and arg.this.strip().lower() == "now":
            arg = exp.CurrentTimestamp()
        changed = True
        moment = exp.Cast(this=arg, to=exp.DataType.build("TIMESTAMP", dialect="duckdb"))
        return exp.Paren(this=exp.Sub(this=exp.Anonymous(this="julian", expressions=[moment]),
                                      expression=exp.Literal.number(0.5)))

    healed = tree.transform(_swap)
    return _write_duckdb(healed) if changed else ""


def heal_duckdb_refusal(result: QueryResult, sql: str, attempt) -> QueryResult:
    """``result`` — or, when DuckDB refused a JULIANDAY, the rewritten statement run ONCE more through
    ``attempt`` (one statement in, one QueryResult out; an error is a value, never a raise). A retry that
    fails leaves the original, honest error standing, and the result's ``sql`` is always the statement
    that actually ran, so receipts stay truthful."""
    if not result.error or not is_julianday_refusal(result.error):
        return result
    rewritten = rewrite_julianday(sql)
    if not rewritten or rewritten == sql:
        return result
    retried = attempt(rewritten)
    if retried.error:
        return result
    _passed("repaired:julianday")
    return retried


# ── Safety ────────────────────────────────────────────────────────────────────

_FORBIDDEN = re.compile(
    r"\b(DROP|DELETE|INSERT|UPDATE|CREATE|ALTER|TRUNCATE|EXEC|EXECUTE|COPY|ATTACH|DETACH)\b",
    re.IGNORECASE,
)
# A SQL string literal (with '' escape), a double-quoted identifier (or, on MySQL and BigQuery, a string) and a
# backtick-quoted identifier. Blanked before the forbidden-keyword pre-scan so a keyword that appears as DATA or as a
# NAME is not mistaken for a statement (see _validate): `… WHERE task = 'sql.execute'`, `SELECT "copy" FROM ads`,
# `` SELECT `update` FROM `p.d.t` `` are reads. (DE-1 added the two quoted-identifier forms: the step now runs on the
# backtick engines too, where a keyword-named column is quoted exactly this way.)
_QUOTED = re.compile(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"|`[^`]*`")

MAX_ROWS = 500


#: SE-3 G — statements that answer questions ABOUT the query or the schema rather
#: than returning data from it. They are reads, but they are not ``SELECT``s, so the
#: root-type check below rejects them. SUMMARIZE joined them with DE-1: the parse step
#: now runs on the DuckDB-backed Workspace too, where the editor's SUMMARIZE had run
#: unparsed, and a read the editor could run yesterday is not refused today.
_METADATA_HEAD = re.compile(r"^\s*(EXPLAIN|DESCRIBE|DESC|SHOW|SUMMARIZE)\b", re.IGNORECASE)

#: The roots a read-only statement may have: a SELECT, or a set operation over SELECTs. `exp.Union` alone refused
#: `EXCEPT` and `INTERSECT` queries ("Only SELECT is allowed, got Except") — reads the same as a UNION.
_READ_ROOTS = (sqlglot.exp.Select, getattr(sqlglot.exp, "SetOperation", sqlglot.exp.Union))

#: Only this surface may run them. A capability the agent path never asked for is not
#: widened for the agent path: `_run` passes the flag from its statement LABEL. (A capability, not an audit
#: exemption: these statements are still checked and audited — GM-5 moved that off the label.)
_METADATA_LABELS = frozenset({"query_workbench"})


def is_metadata_statement(sql: str) -> bool:
    """True for EXPLAIN / DESCRIBE / SHOW — read-only, and NOT wrappable in a subquery.

    The caller needs this twice: to let the statement past the SELECT-root check, and
    to skip the ``SELECT * FROM (…) __q LIMIT n`` wrap. The wrap is what actually broke
    EXPLAIN — measured 2026-08-13, `DESCRIBE` and `SHOW` already worked *because* of it
    (wrapped, they parse as a Select and DuckDB accepts them as a subquery source),
    while EXPLAIN cannot be a subquery source at all and died with a parser error.
    """
    return bool(_METADATA_HEAD.match(sql or ""))


def _validate(sql: str, dialect: str = "duckdb", *, allow_metadata: bool = False) -> tuple[bool, str]:
    sql = sql.strip().rstrip(";")
    # The forbidden-keyword pre-scan targets mutation STATEMENTS; a keyword inside a
    # string literal ('sql.execute', 'please DELETE this') or a quoted identifier is
    # data or a name, not a statement, so blank those out before scanning. The sqlglot
    # AST type-check below stays the authority on statement kind, so this only removes
    # false positives — a real DML keyword in statement position is outside any
    # balanced quotes and still caught. (Without this, `… WHERE task = 'sql.execute'`
    # — the natural pramanyx_ops self-investigation query — is wrongly rejected.)
    if _FORBIDDEN.search(_QUOTED.sub("''", sql)):
        return False, "Only SELECT statements are permitted"
    try:
        # Parse in the connection's own dialect — a Postgres connection must not
        # be validated as DuckDB, or valid Postgres-only syntax gets rejected. A
        # dialect sqlglot does not know is parsed as standard SQL (`known_dialect`).
        parsed = sqlglot.parse_one(sql, read=known_dialect(dialect or "duckdb"), error_level=sqlglot.ErrorLevel.RAISE)
    except Exception as e:
        # Said in the author's own statement: no terminal codes, no runner's wrapper or stamp, their line and column.
        from pramanyx.sql.user_errors import readable_parse_error
        return False, readable_parse_error(e, sql, known_dialect(dialect or "duckdb"))
    # A metadata read is allowed past the ROOT-TYPE check only — deliberately after
    # the forbidden-keyword scan above, which is what keeps `EXPLAIN DELETE FROM t`
    # rejected (verified: it still answers "Only SELECT statements are permitted").
    # The mutation guard and the statement-kind rule are separate rules, and only the
    # second one is being relaxed.
    if allow_metadata and is_metadata_statement(sql):
        return True, "ok"
    if not isinstance(parsed, _READ_ROOTS):
        return False, f"Only SELECT is allowed, got {type(parsed).__name__}"
    return True, "ok"


# ── Explorer → Ontology in-memory merge ──────────────────────────────────────

# Postgres OID → type-name. Platform/db knowledge (it was previously *defined* in the
# agent's schema_annotators but only *used* here — an unresolved reference that crashed
# PostgresConnection.raw_execute, and importing it back would breach the platform→agent
# boundary). Kept where it's used.
_PG_OID_MAP: dict[int, str] = {
    16: "BOOLEAN", 21: "SMALLINT", 23: "INTEGER", 20: "BIGINT",
    700: "REAL", 701: "DOUBLE PRECISION", 1700: "NUMERIC",
    1082: "DATE", 1083: "TIME", 1266: "TIMETZ",
    1114: "TIMESTAMP", 1184: "TIMESTAMPTZ", 1186: "INTERVAL",
    25: "TEXT", 1042: "CHAR", 1043: "VARCHAR",
    18: "CHAR", 19: "NAME", 114: "JSON", 3802: "JSONB",
    17: "BYTEA", 2950: "UUID",
}


def _pg_type_name(oid: int) -> str:
    return _PG_OID_MAP.get(oid, f"TYPE({oid})")

class QueryRefused(RuntimeError):
    """The engine refused a statement a caller asked for strictly (`DatabaseConnection.rows(strict=True)`): the
    read did not happen, which is not the same as a read that found no rows (GM-4)."""


class DatabaseConnection(ABC):
    dialect: str = "duckdb"
    poolable: bool = True  # may this connection be reused via the pool? (see db/pool.py)
    # True ⇒ execute() runs the LLM's SQL verbatim (native dialect); False ⇒ it
    # transpiles read=duckdb→dialect via translate(), so the LLM writes DuckDB.
    # Drives the SQL-writer's dialect rules (pramanyx/db/dialects.py:writer_rules).
    writes_native_sql: bool = False
    # WP-1d — is the ENGINE session itself read-only (True), read-write (False), or
    # unknown for this connector (None)? When False/None the AST mutation gate is the
    # effective read-only boundary; recorded so that residual is inspectable, never silent.
    engine_read_only: bool | None = None
    _ontology = None  # Optional[OntologyGraph] — set by get_schema()

    def __init_subclass__(cls, **kwargs) -> None:
        # Every engine's and connector's door methods are counted as it is defined (the gate map's "last used").
        super().__init_subclass__(**kwargs)
        from pramanyx.db.door_count import count_the_doors
        count_the_doors(cls)

    @abstractmethod
    def execute(self, hypothesis_id: str, sql: str, *, sql_dialect: str | None = None,
                internal: bool = False) -> QueryResult:
        """Run ``sql`` through this connection's door. ``sql_dialect`` is the dialect the statement was written in:
        ``"duckdb"`` for platform SQL, ``None`` for a statement written for this engine. The door translates
        (`pramanyx.db.dialects.sql_for_engine`) before its first gate, so a caller declares what it wrote and never
        has to know how this engine reads it."""

    def execute_typed(self, hypothesis_id: str, sql: str, *,
                      sql_dialect: str | None = None,
                      max_rows: int | None = None) -> "tuple[QueryResult, dict | None]":
        """SE-0: run ``execute()`` while capturing raw (pre-stringification) row values
        and cursor types as a side channel. Returns ``(result, payload)`` where the
        legacy ``result`` is byte-identical to a plain ``execute()`` and ``payload`` is
        ``{rows, types, truncated}`` — or ``None`` when this connector has no capture
        site, or the security post-pass disarmed the capture (fail closed, never a redaction
        bypass). It takes no `internal` declaration: a typed capture of a statement that skipped the
        PII and audit post-pass would be an unredacted side channel (GM-5).

        DE-5d: ``max_rows`` is the number of rows the caller asked for. Given, the statement runs through
        :meth:`execute_bounded` — the same door, every check, and up to that many rows instead of the
        connector's per-call cap (500 or 2,000), which until DE-5d silently cut every workbench run above
        it whatever limit the person chose; the connection's row budget (`security/sandbox.py`) stays the
        ceiling. A connector without its own ``execute_bounded`` reads its cap, as before."""
        statement = sql_for_engine(self, sql, sql_dialect)
        if max_rows:
            run = lambda: self.execute_bounded(hypothesis_id, statement, max_rows)  # noqa: E731
        else:
            run = lambda: self.execute(hypothesis_id, statement)  # noqa: E731
        result, payload = self._capture_typed(hypothesis_id, run)
        if statement != sql:
            _add_doors(result, [f"translated:duckdb→{self.dialect}"], first=True)
        return result, payload

    def execute_with_params_typed(self, hypothesis_id: str, sql: str,
                                  params: dict, *, max_rows: int | None = None) -> "tuple[QueryResult, dict | None]":
        """`execute_with_params` under the same capture. The typed side channel and
        binding were built in separate waves and never introduced: `/query` chose
        `execute_with_params` OR `execute_typed`, so parameterising a query returned
        untyped rows.

        The capture site was never the problem. `_offer_typed_rows` sits AFTER the
        `if params:` branch in `DuckDBConnection._run`, `PostgresConnection._run` and
        `LocalUploadConnection._run` — so a bound query was already offering typed rows,
        into a sink nobody had set. A computed capture is not a delivered one.
        """
        # DE-5d (closing): the bound read, like the unbound one, returns up to the rows the caller asked for.
        # The keyword travels only when a cap was asked for, so a connector written before it (a test's
        # stub, an out-of-tree class) still answers an uncapped read.
        if max_rows:
            run = lambda: self.execute_with_params(hypothesis_id, sql, params, max_rows=max_rows)  # noqa: E731
        else:
            run = lambda: self.execute_with_params(hypothesis_id, sql, params)  # noqa: E731
        return self._capture_typed(hypothesis_id, run)

    def _capture_typed(self, hypothesis_id: str, run) -> "tuple[QueryResult, dict | None]":
        """Run `run()` with a typed sink armed, and return (result, payload).

        Factored out so the bound and unbound paths cannot drift on the parts that are
        about SAFETY rather than about execution: the internal-label skip and the
        fail-closed checks below are the reason a typed payload is not an unredacted
        side channel, and two copies of them is one copy too many. (Neither caller can declare
        its statement internal, so every capture passes the PII and audit post-pass — GM-5.)
        """
        token = _TYPED_SINK.set({})
        try:
            result = run()
            sink = _TYPED_SINK.get()
        finally:
            _TYPED_SINK.reset(token)
        if result.error or not sink or not sink.get("armed"):
            return result, None
        return result, sink

    @abstractmethod
    def get_schema(self) -> str: ...

    @abstractmethod
    def test(self) -> tuple[bool, str]:
        """Return (ok, message)."""
        ...

    @abstractmethod
    def close(self) -> None: ...

    def _driver_handle(self):
        """The live driver object `interrupt()` reaches. Overridable because not every
        connector keeps it on ``self._conn`` — see `connectors.base.Connector`."""
        return getattr(self, "_conn", None)

    def interrupt(self) -> bool:
        """Ask the engine to abort the statement running on this connection, from
        ANOTHER thread. Returns True when the connector could ask, False when it has
        no engine support (the caller then has nothing better than waiting).

        Implemented once, here, by delegating to the driver handle every connector in
        this codebase already keeps as ``self._conn`` — the same attribute the
        profilers and ``build_intelligence`` read. That covers every DuckDB-backed
        connector at once, which matters because they are not one class: the demo
        Workspace is ``LocalUploadConnection``, and a per-class implementation on
        ``DuckDBConnection`` alone left the most-used connection in the product
        uncancellable while the tests passed. Postgres overrides this, because libpq
        spells the same idea ``cancel()``.

        **Cross-thread by design, and that is the whole point.** ``execute()`` blocks
        the thread it runs on, so nothing on that thread can stop it — the only way to
        end a runaway query early is a second thread reaching the engine's own abort.
        DuckDB (``interrupt``) and libpq (``cancel``) both document this as safe.

        **The one rule for callers: interrupt, never close.** ``close()`` on a live
        cursor is what segfaulted CI twice (#323), and an interrupting thread is by
        definition racing a live cursor. So the interrupting thread only ever asks the
        engine to stop; the thread that OWNS the connection observes the resulting
        exception and closes in its own ``finally``. Aborting leaves the connection
        reusable — verified for DuckDB (subsequent statements succeed) and true for
        Postgres, which runs autocommit so a cancel leaves no aborted transaction
        behind; a connection that somehow does end up unusable is caught by the pool's
        ``is_healthy`` probe at the next acquire rather than handed to another caller.
        """
        ask = getattr(self._driver_handle(), "interrupt", None)
        if not callable(ask):
            return False
        try:
            ask()
            return True
        except Exception:
            # Already closed, or never opened — nothing to interrupt is a no-op, not a
            # failure worth propagating to a caller who only wants the query to stop.
            return False

    def execute_with_params(self, hypothesis_id: str, sql: str,
                            params: dict, *, max_rows: int | None = None) -> "QueryResult":
        """Run ``sql`` with ``:name`` parameters supplied as real BIND VALUES. ``max_rows`` (DE-5d) is the
        rows the caller asked for; None means the connector's per-call cap.

        Named ``execute_with_params`` and not ``execute_bound`` on purpose: this class
        already has ``execute_bounded``, which means a ROW cap and nothing to do with
        binding. One letter apart, opposite meanings.

        A separate method rather than a keyword on ``execute()``: that signature has
        596 call sites, and widening it would be a migration, not a feature. This is
        the same shape as ``interrupt()`` — a capability the base declares and refuses,
        so a connector that cannot bind says so instead of falling back to something
        unsafe.

        **The base REFUSES, and that is the point.** The one thing this feature must
        never do is interpolate values into the statement text; a connector without
        binding support has no safe fallback, so it returns an error the user can see
        rather than quietly running a string it built by concatenation.
        """
        return QueryResult(
            hypothesis_id=hypothesis_id, sql=sql, columns=[], rows=[], row_count=0,
            error=(f"This connection ({getattr(self, 'dialect', 'unknown')}) cannot run "
                   "parameterised queries. Remove the parameters, or inline the values."),
        )

    def is_healthy(self) -> bool:
        """Whether the pool may hand this connection out again (DE-3d). The base answers through the connector's
        own `test()`, so no connection is counted healthy for lack of an answer — the pool did exactly that, and
        only Postgres and SQLite could say. A warehouse connector overrides this with its driver's cheaper
        liveness check; `test()` may run a statement."""
        try:
            return bool(self.test()[0])
        except Exception:  # noqa: BLE001 — a probe that raises is a connection that is not healthy
            return False

    def get_ontology(self):
        """Return the OntologyGraph built during the last get_schema() call, or None."""
        return self._ontology

    # ── Convenience adapters ──────────────────────────────────────────────────
    # Replace the ad-hoc "execute → check .error → pull .rows/.rows[0][0]" wrappers
    # scattered across the codebase. Best-effort: any error returns []/None, never raises —
    # unless the caller passes ``strict``, when an error raises `QueryRefused` (GM-4): an
    # empty result a caller acts on must not be a refusal it cannot see.
    # Each takes the door's ``sql_dialect`` and applies it before `execute`, which then
    # receives a statement already written for this engine.

    def rows(self, sql: str, *, label: str = "__adapter__", sql_dialect: str | None = None,
             strict: bool = False, internal: bool = False) -> list:
        """Run SQL and return its rows; [] on error, or `QueryRefused` when ``strict``. A declaration
        the door cannot read raises before the run, because swallowing it would read as an empty result."""
        statement = sql_for_engine(self, sql, sql_dialect)
        try:
            res = self.execute(label, statement, internal=internal)
        except Exception as exc:
            if strict:
                raise QueryRefused(str(exc)) from exc
            return []
        if getattr(res, "error", None):
            if strict:
                raise QueryRefused(str(res.error))
            return []
        return list(getattr(res, "rows", None) or [])

    def scalar(self, sql: str, *, label: str = "__adapter__", cast=float, sql_dialect: str | None = None,
               strict: bool = False, internal: bool = False):
        """Run SQL and return the first cell coerced via ``cast`` (default float), or None — `QueryRefused`
        on an error when ``strict``."""
        rs = self.rows(sql, label=label, sql_dialect=sql_dialect, strict=strict, internal=internal)
        if not rs:
            return None
        row = rs[0]
        val = list(row.values())[0] if isinstance(row, dict) else row[0]
        if val is None:
            return None
        try:
            return cast(val)
        except (TypeError, ValueError):
            return None

    def ibis_connection(self):
        """Return an ibis backend for this connection, or None if ibis is not installed.

        Subclasses override this. The base implementation always returns None so
        callers can guard with a simple ``if conn.ibis_connection() is not None``.
        """
        return None

    def execute_ibis(self, hypothesis_id: str, expr) -> "QueryResult":
        """Execute an ibis expression by compiling it to SQL and running via execute().

        Falls back to execute() with an error message if ibis is not available or
        the expression cannot be compiled.
        """
        try:
            import ibis
            sql_str = str(ibis.to_sql(expr, dialect=self.dialect))
            return self.execute(hypothesis_id, sql_str)
        except ImportError:
            return QueryResult(
                hypothesis_id=hypothesis_id,
                sql="",
                columns=[],
                rows=[],
                row_count=0,
                error="ibis-framework not installed — run: uv pip install 'pramanyx[warehouse]'",
            )
        except Exception as exc:
            return QueryResult(
                hypothesis_id=hypothesis_id,
                sql="",
                columns=[],
                rows=[],
                row_count=0,
                error=f"ibis compile error: {exc}",
            )

    def bulk_read(self, sql: str, limit: int = 10_000) -> "QueryResult":
        """Bulk-read result set, potentially via Arrow/ConnectorX for speed.

        The base implementation delegates to execute() with a LIMIT injected.
        PostgresConnection overrides this with ConnectorX for columnar Arrow reads.
        """
        bounded = f"SELECT * FROM ({sql.strip().rstrip(';')}) __q LIMIT {limit}" if limit > 0 else sql
        return self.execute("__bulk__", bounded)

    def read_typed_rows(self, hypothesis_id: str, sql: str, max_rows: int, *,
                        sql_dialect: str | None = None) -> "tuple[QueryResult, dict | None]":
        """ON-8 — `execute_bounded` with the raw row values captured, for platform PLUMBING only: the cross-source
        object query reads each source's rows here and joins them in memory before anything is returned.

        `execute_typed` refuses an internal label, because an internal query skips the PII and audit post-pass and a
        typed payload handed to a caller would be an unredacted side channel. This read is the other case and so
        demands the other label: its rows never leave the process. They are staged, joined and aggregated, and the
        ANSWER is what passes the post-pass (`pramanyx.semantic.cross_source`). A caller-facing label is refused, so this
        cannot become the side channel `execute_typed` guards. The payload is ``{rows, types, truncated}``, or None
        when the connector offers no typed rows, and the caller then refuses rather than guess a type.

        It declares its own statement internal (GM-5): plumbing by definition, whatever the caller's label — it used
        to refuse a label that did not LOOK internal, which let a model-chosen dunder id through and nothing else."""
        statement = sql_for_engine(self, sql, sql_dialect)
        token = _TYPED_SINK.set({})
        try:
            result = self.execute_bounded(hypothesis_id, statement, max_rows, internal=True)
            sink = _TYPED_SINK.get()
        finally:
            _TYPED_SINK.reset(token)
        if statement != sql:
            _add_doors(result, [f"translated:duckdb→{self.dialect}"], first=True)
        if result.error or not sink or not sink.get("armed"):
            return result, None
        return result, sink

    def execute_bounded(self, hypothesis_id: str, sql: str, max_rows: int, *,
                        sql_dialect: str | None = None, internal: bool = False) -> "QueryResult":
        """Like :meth:`execute` but may return up to ``max_rows`` rows.

        For internal high-volume reads — notably the cross-source join engine, which must read more
        than the per-call ``MAX_ROWS`` cap on both the driver and the keyed right fetches. The base
        implementation delegates to :meth:`execute` and inherits its default cap (so a connector that
        doesn't override this simply reads ≤ MAX_ROWS, which the join surfaces as PARTIAL);
        DuckDB/Postgres override it to actually return more rows.
        """
        return through_door(self, sql, sql_dialect,
                            lambda statement: self.execute(hypothesis_id, statement, internal=internal),
                            internal=internal)

    def dry_run(self, sql: str) -> tuple[bool, str]:
        """Validate SQL without returning rows. Returns (ok, error_message).

        Default implementation uses sqlglot parse-only validation. Subclasses
        override with a real EXPLAIN query against the live engine so column
        and table names are checked, not just syntax.
        """
        ok, reason = _validate(sql, getattr(self, "dialect", "duckdb"))
        return ok, reason

    def query_history(self, *, hours: int = 24 * 14, limit: int = 2000):
        """Arc NV-3 — the statements people ran on this warehouse, as text, or the word that this engine keeps no
        history the platform reads (`pramanyx.db.query_history`). The engines that keep one override this; the
        default is the honest answer for a file, DuckDB and Postgres (whose activity view is the moment, not a log).
        Never rows, and only when the organisation allows the read — the door checks, not the connection."""
        from pramanyx.db.query_history import unsupported
        return unsupported(str(getattr(self, "dialect", "") or "duckdb"))

    def translate(self, sql: str) -> str:
        """Rewrite SQL from any dialect to this backend's dialect."""
        if self.dialect == "duckdb":
            return sql
        try:
            from pramanyx.sql.engine_fit import from_duckdb
            out = from_duckdb(sql, self.dialect)
        except Exception:
            return sql  # best-effort — fall back to original
        if out != sql:
            _passed(f"translated:duckdb→{self.dialect}")
        return out

    def make_reader(self) -> "DatabaseConnection":
        """Return a connection clone safe for use in a parallel thread.

        Base implementation returns self (serial-safe fallback). Subclasses that
        support concurrent reads override this to open a fresh connection so
        multiple threads can run SELECT queries simultaneously.
        """
        return self


# ── DuckDB ────────────────────────────────────────────────────────────────────

def _duckdb_motherduck_db(dsn: str) -> str | None:
    """Extract the database name from a MotherDuck DSN, e.g. 'md:my_database' -> 'my_database'."""
    d = str(dsn).strip()
    if d.lower().startswith("md:"):
        db = d[3:].strip().split("/")[0]
        return db if db else None
    return None


def duckdb_is_local(path: str | Path) -> bool:
    """Return True if the DuckDB path is a local file, False for remote URLs."""
    p = str(path).lower()
    return not any(p.startswith(prefix) for prefix in ("md:", "s3://", "http://", "https://", "gs://", "azure://", "memory:"))

def _apply_lane_envelope(duck_conn, connection_id: str) -> None:
    """Apply the connection's per-workspace DuckDB resource envelope (R6 — pramanyx/db/lanes.py):
    PRAGMA memory_limit + threads, so a workspace's queries run inside a fixed compute budget.
    No-op at defaults (nothing emitted unless an operator configured a limit); fail-open — a
    lane never breaks a connection open."""
    if not connection_id:
        return
    try:
        from pramanyx.db.lanes import lane_for_connection
        lane_for_connection(connection_id).apply_envelope(duck_conn)
    except Exception as _exc:
        _logging.getLogger(__name__).debug("lane envelope skipped (%s): %s", connection_id, _exc)


def apply_lane_envelope(duck_conn, connection_id: str) -> None:
    """Public: apply the per-workspace DuckDB resource envelope (R6) — for out-of-module
    connection lanes (e.g. DuckLake) that open their own handle, rather than reaching into
    the leading-underscore internal."""
    _apply_lane_envelope(duck_conn, connection_id)


def _run_connect_hooks(duck_conn, md_db) -> None:
    """Run the agent-registered on-connect hooks over a freshly opened raw handle.
    No-op if nothing is registered; fail-open — never breaks a connect."""
    from pramanyx.kernel.registries.execution_hooks import run_on_connect_hooks
    run_on_connect_hooks(duck_conn, is_motherduck=bool(md_db))


def _count_the_base_doors() -> None:
    from pramanyx.db.door_count import count_the_doors
    count_the_doors(DatabaseConnection)


_count_the_base_doors()


class DuckDBConnection(DatabaseConnection):
    dialect = "duckdb"

    def __init__(self, path: str | Path, schema_name: str | None = None, connection_id: str = ""):
        self._path = Path(path)
        # WP-1d — ATTEMPT read-only for every backend. Local DuckDB always supports it;
        # remote backends (MotherDuck, S3, …) often reject it, so fall back to
        # read-write but RECORD the fact: with the engine not read-only, the AST
        # mutation gate is the only mutation guard on this connection, and that
        # residual must be visible (surfaced via `engine_read_only`), not silent.
        _is_local = duckdb_is_local(self._path)
        self.engine_read_only = True
        if _is_local:
            self._conn = duckdb.connect(str(self._path), read_only=True)
        else:
            try:
                self._conn = duckdb.connect(str(self._path), read_only=True)
            except Exception:
                self._conn = duckdb.connect(str(self._path), read_only=False)
                self.engine_read_only = False
                _logging.getLogger(__name__).info(
                    "duckdb connection %s opened read-WRITE (backend rejected read_only=True); "
                    "the AST mutation gate is the effective read-only boundary", connection_id or path)
        self._connection_id = connection_id
        self._schema_name = schema_name or None
        # For MotherDuck, explicitly switch to the target database so that
        # SHOW TABLES and duckdb_tables() return tables from that DB, not the default.
        _md_db = _duckdb_motherduck_db(str(self._path))
        if _md_db:
            try:
                self._conn.execute(f'USE "{_md_db}"')
            except Exception:
                pass  # best-effort
        if schema_name and not _md_db:
            # Point the execution context at the requested schema so queries
            # land in the right namespace without requiring fully-qualified names.
            try:
                self._conn.execute(f"SET search_path = '{schema_name}'")
            except Exception:
                pass  # best-effort — don't fail the connection over schema routing
        # R6: bound this workspace's compute (memory_limit + threads). No-op at defaults.
        _apply_lane_envelope(self._conn, connection_id)
        # R8: optionally expose the governed AI-column UDFs to generated SQL (opt-in, no-op off).
        _run_connect_hooks(self._conn, _md_db)

    def make_reader(self) -> "DuckDBConnection":
        """Open a fresh read-only DuckDB connection for use in a parallel thread.

        DuckDB allows multiple concurrent readers on the same database file via
        separate connections. Each connection has its own internal cursor state,
        so there are no shared-state races between threads.
        """
        clone = DuckDBConnection.__new__(DuckDBConnection)
        clone._path = self._path
        clone._schema_name = self._schema_name
        clone._connection_id = self._connection_id
        clone._ontology = self._ontology
        clone._conn = duckdb.connect(str(self._path), read_only=duckdb_is_local(self._path))
        _md_db = _duckdb_motherduck_db(str(self._path))
        if _md_db:
            try:
                clone._conn.execute(f'USE "{_md_db}"')
            except Exception:
                pass
        if self._schema_name and not _md_db:
            try:
                clone._conn.execute(f"SET search_path = '{self._schema_name}'")
            except Exception:
                pass
        # R6: a reader runs in the same workspace lane → same resource envelope.
        _apply_lane_envelope(clone._conn, clone._connection_id)
        # R8: a reader runs the same generated SQL → same governed AI-column UDFs.
        _run_connect_hooks(clone._conn, _md_db)
        return clone

    def raw_execute(self, sql: str) -> tuple[list[str], list, list[str]]:
        """Execute a raw SQL query bypassing validation and security checks.
        For metadata queries only. Returns (column_names, rows, types)."""
        self._conn.execute(sql)
        rows = self._conn.fetchall()
        desc = self._conn.description or []
        columns = [d[0] for d in desc]
        types = [str(d[1]) for d in desc]
        return columns, rows, types

    def dry_run(self, sql: str) -> tuple[bool, str]:
        """Run EXPLAIN against DuckDB — catches bad column/table names without returning rows."""
        sql = sql.strip().rstrip(";")
        ok, reason = _validate(sql, getattr(self, "dialect", "duckdb"))
        if not ok:
            return False, reason
        sql = self._normalize_to_duckdb(sql)
        try:
            self._conn.execute(f"EXPLAIN {sql}")
            return True, ""
        except Exception as e:
            return False, str(e)

    @staticmethod
    def _normalize_to_duckdb(sql: str) -> str:
        """Transpile any-dialect SQL to DuckDB syntax via SQLGlot. Silent no-op on failure.

        Written back by `_write_duckdb`, not `sqlglot.transpile`: sqlglot's own writer moves a
        query-level `USING SAMPLE` after LIMIT, where DuckDB refuses it."""
        try:
            statements = sqlglot.parse(sql, read="duckdb", error_level=sqlglot.ErrorLevel.IGNORE)
            first = statements[0] if statements else None
            return (_write_duckdb(first) if first else "") or sql
        except Exception:
            return sql

    def execute(self, hypothesis_id: str, sql: str, *, sql_dialect: str | None = None,
                internal: bool = False) -> QueryResult:
        return through_door(self, sql, sql_dialect, lambda statement: self._run(hypothesis_id, statement, MAX_ROWS),
                            internal=internal)

    def execute_bounded(self, hypothesis_id: str, sql: str, max_rows: int, *,
                        sql_dialect: str | None = None, internal: bool = False) -> QueryResult:
        """Return up to ``max_rows`` rows (the cross-source join engine reads more than MAX_ROWS)."""
        return through_door(self, sql, sql_dialect,
                            lambda statement: self._run(hypothesis_id, statement, max(1, max_rows)),
                            internal=internal)

    def execute_with_params(self, hypothesis_id: str, sql: str, params: dict, *,
                            max_rows: int | None = None) -> QueryResult:
        # SE-8C — a LIST value (a multiselect widget) expands to scalar binds HERE,
        # before the dialect translate: sqlglot re-spells `:c` as the engine's own
        # placeholder on the way through `_run`, and an expansion scanning for `:name`
        # after that rewrite matches nothing (measured: the list silently left the
        # params dict and the engine asked where its value went).
        from pramanyx.sql.params import expand_list_params
        sql, params = expand_list_params(sql, params or {})
        # Through the door like every other statement (DE-1): a bound statement is written for this engine and
        # declares no dialect, and the door is where the parse step and the engine's posture are recorded now.
        return through_door(self, sql, None,
                            lambda statement: self._run(hypothesis_id, statement, max(1, max_rows or MAX_ROWS), params=params))

    def _run(self, hypothesis_id: str, sql: str, max_rows: int,
             params: dict | None = None) -> QueryResult:
        sql = sql.strip().rstrip(";")
        # `:name` survives validation, the safety pre-check and the row-policy rewrite
        # — sqlglot parses it as a Placeholder in every dialect we validate against, so
        # the guards see the SAME statement shape the engine will run. Translation to
        # the engine's own spelling happens at the driver call and nowhere earlier;
        # Postgres's `%(name)s`, translated up here, fails sqlglot outright.
        #
        # The parse step (`_validate`) ran here until DE-1 moved it into `_security_pre`, the step every
        # connector's door calls, so that the connectors which never had it cannot skip it (ROADMAP §3.51).

        # Security pre-check — the parse step in this connection's dialect, then the safety checker
        conn_id = getattr(self, "_connection_id", "")
        if (blocked := _security_pre(conn_id, hypothesis_id, sql)):
            return blocked

        # RBAC row-level policy (Rec 7) — AND the caller's row filters in, or fail closed. No-op off.
        sql, _rp_block = enforce_row_policy(self, hypothesis_id, sql)
        if _rp_block is not None:
            return _rp_block

        sql = self._normalize_to_duckdb(sql)

        def _attempt(statement: str) -> QueryResult:
            try:
                from pramanyx.db.metric_snapshot import execute_pinned
                pinned = None if params else execute_pinned(self, statement, hypothesis_id)
                if pinned is not None:
                    rows, description = pinned
                elif params:
                    from pramanyx.sql.params import render_for_engine
                    self._conn.execute(render_for_engine(statement, "duckdb"), params)
                else:
                    self._conn.execute(statement)
                if pinned is None:
                    rows = self._conn.fetchall()
                    description = self._conn.description or []
                columns = [d[0] for d in description]
                _offer_typed_rows(
                    rows[:max_rows],
                    truncated=len(rows) > max_rows,
                    types=[str(d[1]) for d in description],
                )
                return QueryResult(
                    hypothesis_id=hypothesis_id,
                    sql=statement,
                    columns=columns,
                    rows=[[str(v) if v is not None else "NULL" for v in row] for row in rows[:max_rows]],
                    row_count=len(rows),
                )
            except Exception as e:
                return QueryResult(hypothesis_id=hypothesis_id, sql=statement, columns=[], rows=[], row_count=0,
                                   error=str(e), error_kind=classify_error(e))

        # A refusal DuckDB names exactly is healed once, deterministically (`heal_duckdb_refusal`).
        from pramanyx.db.query_profile import run
        local = self._conn if duckdb_is_local(getattr(self, "_path", "")) else None
        result, elapsed_ms, profile = run(local, _attempt, sql, bound=bool(params))
        return _security_post(conn_id, hypothesis_id, result.sql, result, elapsed_ms, profile=profile)

    def is_healthy(self) -> bool:
        """Cheap liveness probe for the pool (DE-3d): one `SELECT 1` on the handle, no file re-open."""
        try:
            if self._conn is None:
                return False
            self._conn.execute("SELECT 1").fetchone()
            return True
        except Exception:
            return False

    def get_schema(self) -> str:
        """Fast schema introspection — returns immediately. Never blocks on profiles, ontology, or LLM calls.

        Renders the raw schema (platform) and runs the registered FAST schema
        annotators (agent: glossary/joins/metrics enrichment + exploration). Returns
        the raw schema unchanged if no annotators are registered."""
        from pramanyx.db.schema_render import render_raw_schema
        from pramanyx.kernel.registries.schema_annotators import run_annotators
        base = render_raw_schema(self._conn, self._schema_name, self._connection_id or "fixture")
        return run_annotators(self, base, phase="fast")

    @single_flight_build
    def build_intelligence(self) -> str:
        """Heavy path: profiles + ontology + enrichment. Call this from a background task, never on the hot path.

        Renders the raw schema (platform) and runs the registered HEAVY schema
        annotators (agent: enrichment + value profiles + the structural/semantic
        ontology + exploration), which set self._ontology / self.last_build."""
        from pramanyx.db.schema_render import render_raw_schema
        from pramanyx.kernel.registries.schema_annotators import run_annotators
        base = render_raw_schema(self._conn, self._schema_name, self._connection_id or "fixture")
        return run_annotators(self, base, phase="heavy")

    def ibis_connection(self):
        """Return an ibis DuckDB backend bound to this file. None if ibis unavailable."""
        try:
            import ibis
            return ibis.duckdb.connect(str(self._path), read_only=True)
        except ImportError:
            return None

    def test(self) -> tuple[bool, str]:
        if not self._path.exists():
            return False, f"File not found: {self._path}"
        try:
            self._conn.execute("SELECT 1")
            return True, "Connected"
        except Exception as e:
            return False, str(e)

    # `interrupt()` is the base implementation: it delegates to `self._conn.interrupt()`,
    # which is DuckDB's own cross-thread abort. Not overridden here on purpose — every
    # DuckDB-backed connector (this one, LocalUpload, pramanyx_ops) then gets it from one
    # place instead of three copies that can drift apart.

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass


# ── Pramanyx-on-Pramanyx: the platform's own operational tables as a connection ────

class PramanyxOpsConnection(DuckDBConnection):
    """A read-only DuckDB view over Pramanyx's OWN operational tables — the
    "Pramanyx investigates Pramanyx" connection (Rec 4 · leverage #2, flag
    ``obs.task_table``).

    An in-memory DuckDB ATTACHes the curated operational tables as the read-only
    ``pramanyx_ops`` schema, so Deep Analysis can point at ``pramanyx_ops.task_history``
    (spans), ``pramanyx_ops.jobs`` and ``pramanyx_ops.events`` and ask "why were yesterday's
    briefings slow?" as an ordinary investigation. All mutations are blocked by the AST
    gate; the ATTACH is ``READ_ONLY`` besides.

    ⚠️⚠️ **It attaches a SNAPSHOT, never the live ``system.db``, and that is load-bearing.**
    This used to attach the live file and describe the liveness as the feature. Measured
    2026-08-24, that ATTACH was the cause of the `SIGBUS` in ``walFindFrame`` that had been
    killing this application for a week:

    DuckDB's ``sqlite_scanner`` links its OWN copy of SQLite, so the process contains two
    SQLite libraries. POSIX advisory locks do not conflict WITHIN a process, so when
    duckdb's copy asks the kernel for the exclusive dead-man-switch lock on the ``-shm``,
    it is granted — even though our python-sqlite3 connections hold that lock and are
    mapped into the file. SQLite's response to winning that lock is
    ``robust_ftruncate(shm, 0)``: it truncates the WAL index, on the theory that nobody
    else is using it. Every mapping we hold is then over a file with no backing pages, and
    the next read through one is a bus error.

    Measured, 60 attach rounds against a store with a keepalive and four reader threads:
    **503 `-shm` transitions with the attach (32768 → 3 bytes and back, same inode), and 1
    without it** — the initial creation. The keepalive never helped because this was never
    a last-close problem.

    The snapshot is built with python-sqlite3 (the SAME library instance our stores use,
    so no second-library hazard) into a temp file nothing else maps. Duckdb may truncate
    THAT file's WAL index freely; it harms nobody.

    **The cost is freshness.** The data is now as of the moment the connection opened
    rather than of each query. An investigation gets a consistent point-in-time view,
    which is arguably the better contract for analysis anyway — and it is the honest price
    of not crashing the process that serves it.
    """

    dialect = "duckdb"
    # The curated surface — system.db also holds kv/meta/artifacts/lineage, which
    # are noise for behavioural self-investigation.
    # A snapshot belongs to one request and must never be handed to another.
    poolable = False
    _OPS_TABLES = ("task_history", "jobs", "events", "session_events")

    #: Rows copied per curated table, newest first. Matches the fallback's cap: this is a
    #: surface for asking why yesterday was slow, not an archive, and an unbounded copy of
    #: a 137 MB store on every connection open would be its own outage.
    _SNAPSHOT_ROW_CAP = 100_000

    def __init__(self, path: str | Path, connection_id: str = "pramanyx_ops"):
        self._path = Path(path)                 # the kernel ledger sqlite (system.db)
        self._connection_id = connection_id
        self._schema_name = "pramanyx_ops"
        self.engine_read_only = True
        self._snapshot: Optional[Path] = None
        self._conn = duckdb.connect(":memory:")
        try:
            # A SNAPSHOT, never the live file — see the class docstring. Attaching
            # `system.db` here truncated its WAL index out from under every mapping in
            # the process and was the SIGBUS that killed this app for a week.
            self._snapshot = self._build_snapshot()
            self._conn.execute(
                f"ATTACH '{self._snapshot.as_posix()}' AS pramanyx_ops (TYPE sqlite, READ_ONLY)")
            self._conn.execute("SET search_path = 'pramanyx_ops'")
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "pramanyx_ops snapshot unavailable; materialising task_history",
                     counter="obs.task_table.attach_fallback")
            self._discard_snapshot()
            self._materialise_fallback()

    def _build_snapshot(self) -> Path:
        """Copy the curated tables into a temp SQLite nothing else has mapped.

        Read through `connect_store`, so the source read goes over the normal seam and
        under the WAL keepalive, and — the point — through the SAME sqlite library every
        other store uses. A second library instance touching a file we are mapped into is
        the whole defect this exists to avoid.
        """
        import tempfile

        from pramanyx.db.backend import connect_store, is_postgres
        from pramanyx.org.context import current_org_id

        org = current_org_id()
        src = connect_store(self._path)
        dest = None
        try:
            if is_postgres():
                return self._copy_postgres_snapshot(src, org)
            fd, dest = tempfile.mkstemp(prefix="pramanyx-ops-", suffix=".sqlite")
            os.close(fd)
            src.execute("ATTACH ? AS snap", (dest,))
            for tbl in self._OPS_TABLES:
                try:
                    # `rowid DESC` rather than a per-table timestamp: every one of these
                    # is an ordinary rowid table, insertion order IS chronological for an
                    # append-only journal, and naming a column per table would be four
                    # more things to keep in step with four schemas.
                    src.execute(
                        f"CREATE TABLE snap.{tbl} AS "
                        f"SELECT * FROM main.{tbl} WHERE org_id=? ORDER BY rowid DESC LIMIT ?",
                        (org, self._SNAPSHOT_ROW_CAP))
                except Exception as exc:        # noqa: BLE001 — a table that is not
                    # there yet is not a reason to have no snapshot at all.
                    _logging.getLogger(__name__).debug(
                        "pramanyx_ops snapshot skipped %s: %s", tbl, exc)
                    continue
            src.execute("DETACH snap")
        except Exception:
            if dest is not None:
                Path(dest).unlink(missing_ok=True)
            raise
        finally:
            try:
                src.close()
            except Exception as exc:            # noqa: BLE001 — the snapshot is built;
                # failing to put the source connection down does not un-build it.
                _logging.getLogger(__name__).debug("snapshot source close: %s", exc)
        return Path(dest)

    def _copy_postgres_snapshot(self, src, org) -> Path:
        """Postgres cannot ATTACH a SQLite file. Copy only this tenant's newest rows."""
        from contextlib import closing

        from pramanyx.db.sqlite_util import private_snapshot

        order = {"task_history": "start_time", "jobs": "created_at",
                 "events": "seq", "session_events": "seq"}
        with private_snapshot() as (dest, snapshot):
            for table in self._OPS_TABLES:
                info = src.execute(f"PRAGMA table_info({table})").fetchall()
                if not any(col[1] == "org_id" for col in info):
                    continue
                columns = []
                for _, name, dtype, *_ in info:
                    kind = {"integer": "INTEGER", "bigint": "INTEGER", "real": "REAL",
                            "double precision": "REAL"}.get(dtype.casefold(), "TEXT")
                    columns.append('"' + name.replace('"', '""') + '" ' + kind)
                snapshot.execute(f"CREATE TABLE {table} ({', '.join(columns)})")
                values = ",".join("?" for _ in info)
                with closing(src.execute(
                    f"SELECT * FROM {table} WHERE org_id=? ORDER BY {order[table]} DESC LIMIT ?",
                    (org, self._SNAPSHOT_ROW_CAP),
                )) as rows:
                    snapshot.executemany(f"INSERT INTO {table} VALUES ({values})", rows)
        return dest

    def _discard_snapshot(self) -> None:
        """Remove the temp copy. Never raises: a leaked temp file is not worth an error
        on a path that is usually already handling one."""
        snap = self._snapshot
        self._snapshot = None
        if snap is None:
            return
        for suffix in ("", "-wal", "-shm"):
            try:
                Path(str(snap) + suffix).unlink(missing_ok=True)
            except OSError as exc:
                _logging.getLogger(__name__).debug(
                    "ops snapshot %s%s not removed: %s", snap, suffix, exc)

    def _materialise_fallback(self) -> None:
        """Cold-cache path: build ``pramanyx_ops.task_history`` in memory from the
        Ledger API (a point-in-time snapshot) when the sqlite extension can't load."""
        from pramanyx.kernel.ledger import Ledger
        self._conn.execute("CREATE SCHEMA IF NOT EXISTS pramanyx_ops")
        self._conn.execute(
            "CREATE TABLE pramanyx_ops.task_history ("
            "span_id VARCHAR, trace_id VARCHAR, parent_span_id VARCHAR, task VARCHAR, "
            "input VARCHAR, captured_output VARCHAR, start_time VARCHAR, end_time VARCHAR, "
            "duration_ms DOUBLE, error_message VARCHAR, labels VARCHAR, org_id VARCHAR)")
        from pramanyx.org.context import current_org_id
        rows = Ledger.default().task_history(limit=self._SNAPSHOT_ROW_CAP, org_id=current_org_id())
        if rows:
            import json as _json
            self._conn.executemany(
                "INSERT INTO pramanyx_ops.task_history VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                [(r["span_id"], r["trace_id"], r["parent_span_id"], r["task"], r["input"],
                  r["captured_output"], r["start_time"], r["end_time"], r["duration_ms"],
                  r["error_message"],
                  _json.dumps(r["labels"]) if r.get("labels") is not None else None,
                  r["org_id"]) for r in rows])
        self._conn.execute("SET search_path = 'pramanyx_ops'")

    def get_schema(self) -> str:
        """A curated grounding for the self-investigation surface: only the
        operationally-meaningful tables, with their columns, rather than the raw
        sqlite catalog (which includes kv/meta/lineage noise)."""
        lines = ["-- Pramanyx operational tables (schema: pramanyx_ops, read-only) --"]
        for tbl in self._OPS_TABLES:
            try:
                # duckdb_columns() (not information_schema) reflects ATTACHed sqlite
                # catalogs; the live-attach and materialise paths both answer it.
                cols = self._conn.execute(
                    "SELECT column_name, data_type FROM duckdb_columns() "
                    "WHERE (database_name = 'pramanyx_ops' OR schema_name = 'pramanyx_ops') "
                    "AND table_name = ? ORDER BY column_index",
                    [tbl]).fetchall()
            except Exception:
                cols = []
            if not cols:
                continue
            col_sql = ", ".join(f"{c[0]} {c[1]}" for c in cols)
            lines.append(f"TABLE pramanyx_ops.{tbl} ({col_sql})")
        if len(lines) == 1:
            lines.append("-- (empty — enable obs.task_table and run something) --")
        return "\n".join(lines)

    def test(self) -> tuple[bool, str]:
        try:
            self._conn.execute("SELECT 1 FROM pramanyx_ops.task_history LIMIT 1")
            return True, "Connected (pramanyx_ops)"
        except Exception as e:
            return False, str(e)

    def close(self) -> None:
        """Close duckdb FIRST, then delete the snapshot.

        Order matters: duckdb holds the snapshot open while it is attached, and removing
        a file out from under an engine that has it mapped is the class of bug this whole
        change exists to fix.
        """
        try:
            self._conn.close()
        except Exception as exc:                # noqa: BLE001 — the snapshot still has
            # to go, so a close that fails must not skip the cleanup below.
            _logging.getLogger(__name__).debug("pramanyx_ops duckdb close: %s", exc)
        self._discard_snapshot()


# ── Postgres ──────────────────────────────────────────────────────────────────

class PostgresConnection(DatabaseConnection):
    dialect = "postgres"

    def __init__(self, dsn: str, schema_name: str | None = None, connection_id: str = ""):
        self._dsn = dsn
        self._schema_name = schema_name or "public"
        self._connection_id = connection_id
        self._conn = None
        # Populated by get_schema() — used by proactive dialect transforms
        self._varchar_ts_cols: list[tuple[str, str]] = []
        self._connect()

    def _connect(self):
        import psycopg2

        from pramanyx.db.dsn import merge_options, split_dsn

        # Query parameters are lifted out of the URI and passed as keyword arguments:
        # psycopg2's own URI parser rejects a value containing `=` and any parameter it
        # does not recognise, which is how a pasted Supabase DSN (`?sslmode=…&supa=…`)
        # becomes a traceback before a packet is sent. See pramanyx/db/dsn.py.
        base, params, _dropped = split_dsn(self._dsn)

        # Enforce read-only at the SESSION level (SEC-02 / INV-2). Pramanyx is a
        # read-only analyst over Postgres; the SQL safety gate is defence-in-depth,
        # but the connection itself must reject writes. `options=` applies BEFORE
        # any statement runs — even under autocommit each implicit txn inherits it,
        # so a write raises "cannot execute ... in a read-only transaction". (SET
        # search_path is a session command, not DML, so it is still permitted.)
        #
        # The DSN may carry its OWN `options`, and passing the keyword twice is a
        # TypeError, not a merge. They are combined with ours last, because libpq
        # applies `-c` in order and the last wins — so a DSN cannot turn read-only off.
        params["options"] = merge_options(
            params.get("options"), "-c default_transaction_read_only=on")
        try:
            self._conn = psycopg2.connect(base, **params)
        except psycopg2.OperationalError as exc:
            # libpq reports a stopped local server as a missing socket. Keep its
            # filesystem path out of the response and leave login errors intact.
            if re.search(r'connection to server on socket "[^\n]+" failed: (?:No such file or directory|Connection refused)',
                         str(exc), re.IGNORECASE):
                raise ConnectionUnreachable(self._connection_id) from exc
            raise
        self.engine_read_only = True  # WP-1d — session-level read-only is enforced above
        self._conn.autocommit = True
        # Set search_path so unqualified table names resolve to the right schema
        if self._schema_name != "public":
            from psycopg2 import sql

            with self._conn.cursor() as cur:
                cur.execute(sql.SQL("SET search_path = {}").format(sql.Identifier(self._schema_name)))

    def make_reader(self) -> "PostgresConnection":
        """Open a fresh psycopg2 connection for use in a parallel thread.

        psycopg2 connections are not thread-safe, so each parallel worker needs
        its own connection. We reuse the same DSN and schema settings.
        """
        clone = PostgresConnection.__new__(PostgresConnection)
        clone._dsn = self._dsn
        clone._schema_name = self._schema_name
        clone._connection_id = self._connection_id
        clone._varchar_ts_cols = self._varchar_ts_cols
        clone._ontology = self._ontology
        clone._connect()
        return clone

    def raw_execute(self, sql: str) -> tuple[list[str], list, list[str]]:
        """Execute a raw SQL query bypassing validation and security checks.
        For metadata queries only. Returns (column_names, rows, types)."""
        with self._conn.cursor() as cur:
            cur.execute(sql)
            rows = cur.fetchall()
            desc = cur.description or []
            columns = [d[0] for d in desc]
            types = [_pg_type_name(d[1]) for d in desc]
        return columns, rows, types

    def query_history(self, *, hours: int = 24 * 14, limit: int = 2000):
        """Arc NV-3 — the statements run on this database, from `pg_stat_statements` where the extension is installed:
        an AGGREGATE since its last reset (each normalised statement once, with its call count; literals read as
        `$1`), top-level SELECTs on the current database, most-called first. ``hours`` does not apply to an aggregate
        and the note says so. Without the extension the engine keeps no history the platform reads, and the answer
        says what installs one. `pg_stat_activity` — the moment, not a log — is never read."""
        from pramanyx.db.query_history import rows_from_result, unsupported
        limit = max(1, min(int(limit), 10000))
        absent = ("this database has no pg_stat_statements — the extension (shared_preload_libraries plus CREATE "
                  "EXTENSION pg_stat_statements) is the history the platform reads on this engine; pg_stat_activity "
                  "is the moment, never read")
        # The extension's own schema first: this connection pins its search path to its schema, and the extension
        # usually lives in `public` — on LuxExperience the unqualified read said "does not exist" of a view that was
        # there (2026-11-04).
        where = self.execute_bounded(
            "__query_history__",
            "SELECT n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace "
            "WHERE e.extname = 'pg_stat_statements'", 1, sql_dialect=None, internal=True)
        if getattr(where, "error", None):
            return rows_from_result(where, self.dialect, source="pg_extension", hours=hours, limit=limit)
        if not where.rows or not where.rows[0] or not where.rows[0][0] or where.rows[0][0] == "NULL":
            return unsupported(self.dialect, absent)
        schema = str(where.rows[0][0])
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", schema):
            schema = '"' + schema.replace('"', '""') + '"'
        source = f"{schema}.pg_stat_statements"
        sql = (
            f"SELECT (SELECT stats_reset::text FROM {schema}.pg_stat_statements_info) AS since, s.query, r.rolname, "
            # One representative text can cover several callers sharing this login.
            "s.calls, CASE WHEN r.rolname <> CURRENT_USER THEN 0 ELSE 1 END AS same_role "
            f"FROM {schema}.pg_stat_statements s LEFT JOIN pg_roles r ON r.oid = s.userid "
            "WHERE s.dbid = (SELECT oid FROM pg_database WHERE datname = current_database()) "
            # a statement the platform signed opens with its comment, not with SELECT: read it too, so the reader can
            # count what was ours and leave it out (Arc NV-7) rather than the engine hiding it
            "AND s.toplevel AND (s.query ILIKE 'select%' OR s.query LIKE '/* pramanyx */%') "
            "AND s.query NOT ILIKE '<insufficient privilege>%' "
            f"ORDER BY s.calls DESC LIMIT {limit}"
        )
        result = self.execute_bounded("__query_history__", sql, limit, sql_dialect=None, internal=True)
        err = str(getattr(result, "error", "") or "")
        if "pg_stat_statements" in err and "does not exist" in err:
            return unsupported(self.dialect, absent)
        history = rows_from_result(result, self.dialect, source=source, hours=hours, limit=limit,
                                   aggregate_note="an aggregate since the extension's last reset: each statement "
                                                  "once with its call count, literals normalised to $n — the window "
                                                  "in hours does not apply")
        if history.rows:
            since = history.rows[0].ended_at
            if since and since != "NULL":
                history.note = history.note.replace("last reset", f"last reset ({since})")
        return history

    def query_history_prerequisite(self) -> dict:
        """Arc NV-5 — where pg_stat_statements stands on this server: available (the contrib package), preloaded
        (`shared_preload_libraries`), created on this database. Three reads through the door; a failure is the
        dict's `error`."""
        state: dict = {"available": False, "preloaded": False, "created": False}
        r = self.execute_bounded("__prerequisite__",
                                 "SELECT count(*) FROM pg_available_extensions WHERE name = 'pg_stat_statements'",
                                 1, sql_dialect=None, internal=True)
        if r.error:
            return {"error": r.error}
        state["available"] = bool(r.rows and str(r.rows[0][0]) not in ("0", "NULL"))
        # `SHOW` is a command the read door refuses ("Only SELECT is allowed") — found live on LuxExperience, where the
        # unit test's fake door had let it through; the setting is read as a SELECT.
        r = self.execute_bounded("__prerequisite__", "SELECT current_setting('shared_preload_libraries')", 1,
                                 sql_dialect=None, internal=True)
        if r.error:
            return {"error": r.error}
        state["preloaded"] = bool(r.rows and "pg_stat_statements" in str(r.rows[0][0]).lower())
        r = self.execute_bounded("__prerequisite__",
                                 "SELECT count(*) FROM pg_extension WHERE extname = 'pg_stat_statements'",
                                 1, sql_dialect=None, internal=True)
        if r.error:
            return {"error": r.error}
        state["created"] = bool(r.rows and str(r.rows[0][0]) not in ("0", "NULL"))
        return state

    def enable_query_history(self) -> tuple[bool, str]:
        """Arc NV-5 — CREATE EXTENSION pg_stat_statements on this database, the one statement the platform writes to a
        warehouse: DDL, no row touched, run only when the library is already preloaded (the probe says so) and only
        from the prerequisites door, which the organisation's `read_query_history` setting gates and the ledger
        journals. Refused, in words, when the server setting is missing — that step is the admin's, with a restart."""
        state = self.query_history_prerequisite()
        if state.get("error"):
            return False, f"could not read where pg_stat_statements stands: {state['error']}"
        if not state.get("available"):
            return False, "pg_stat_statements is not available on this server — the contrib package is not installed"
        if not state.get("preloaded"):
            return False, ("pg_stat_statements is not preloaded: set `shared_preload_libraries = 'pg_stat_statements'` on "
                           "the server and restart it; the platform creates the extension after that")
        if state.get("created"):
            return True, "pg_stat_statements is already created on this database"
        # The session is read-only by default (`default_transaction_read_only=on`, WP-1d), so this one DDL runs in an
        # explicit READ WRITE transaction of its own — the override lasts exactly these four statements, the session's
        # default is untouched, and every other statement on this connection stays read-only. Found live on
        # LuxExperience: "cannot execute CREATE EXTENSION in a read-only transaction".
        try:
            with self._conn.cursor() as cur:
                cur.execute("BEGIN")
                try:
                    cur.execute("SET TRANSACTION READ WRITE")
                    cur.execute("CREATE EXTENSION IF NOT EXISTS pg_stat_statements")
                    cur.execute("COMMIT")
                except Exception:
                    cur.execute("ROLLBACK")
                    raise
            return True, "pg_stat_statements created; statements are kept from now on"
        except Exception as e:
            return False, f"CREATE EXTENSION pg_stat_statements was refused: {e}"

    def dry_run(self, sql: str) -> tuple[bool, str]:
        """Run EXPLAIN against Postgres — catches bad column/table names without returning rows."""
        sql = sql.strip().rstrip(";")
        ok, reason = _validate(sql, getattr(self, "dialect", "duckdb"))
        if not ok:
            return False, reason
        sql = self.translate(sql)
        sql = self._apply_dialect_fixes(sql)
        try:
            with self._conn.cursor() as cur:
                cur.execute(f"EXPLAIN {sql}")
            return True, ""
        except Exception as e:
            try:
                self._connect()
            except Exception:
                pass
            return False, str(e)

    def _apply_dialect_fixes(self, sql: str) -> str:
        """
        Three sequential proactive transforms for PostgreSQL.
        Catches predictable type errors before they reach the database,
        avoiding a FIX_SQL retry round-trip.
        """
        sql = _pg_fix_round(sql)
        sql = _pg_fix_nullif_timestamps(sql, self._varchar_ts_cols)
        sql = _pg_fix_interval_arithmetic(sql)
        return sql

    def execute(self, hypothesis_id: str, sql: str, *, sql_dialect: str | None = None,
                internal: bool = False) -> QueryResult:
        return through_door(self, sql, sql_dialect, lambda statement: self._run(hypothesis_id, statement, MAX_ROWS),
                            internal=internal)

    def execute_bounded(self, hypothesis_id: str, sql: str, max_rows: int, *,
                        sql_dialect: str | None = None, internal: bool = False) -> QueryResult:
        """Return up to ``max_rows`` rows (the cross-source join engine reads more than MAX_ROWS)."""
        return through_door(self, sql, sql_dialect,
                            lambda statement: self._run(hypothesis_id, statement, max(1, max_rows)),
                            internal=internal)

    def execute_with_params(self, hypothesis_id: str, sql: str, params: dict, *,
                            max_rows: int | None = None) -> QueryResult:
        # SE-8C — a LIST value (a multiselect widget) expands to scalar binds HERE,
        # before the dialect translate: sqlglot re-spells `:c` as the engine's own
        # placeholder on the way through `_run`, and an expansion scanning for `:name`
        # after that rewrite matches nothing (measured: the list silently left the
        # params dict and the engine asked where its value went).
        from pramanyx.sql.params import expand_list_params
        sql, params = expand_list_params(sql, params or {})
        # Through the door like every other statement (DE-1) — see `DuckDBConnection.execute_with_params`.
        return through_door(self, sql, None,
                            lambda statement: self._run(hypothesis_id, statement, max(1, max_rows or MAX_ROWS), params=params))

    def _run(self, hypothesis_id: str, sql: str, max_rows: int,
             params: dict | None = None) -> QueryResult:
        import time as _time
        sql = sql.strip().rstrip(";")

        # Security pre-check — the parse step in this connection's dialect (moved there by DE-1), then the checker
        conn_id = getattr(self, "_connection_id", "")
        if (blocked := _security_pre(conn_id, hypothesis_id, sql)):
            return blocked

        # RBAC row-level policy (Rec 7) — injected on the DuckDB-form SQL, before translate. No-op off.
        sql, _rp_block = enforce_row_policy(self, hypothesis_id, sql)
        if _rp_block is not None:
            return _rp_block

        # Translate DuckDB-flavoured SQL → Postgres, then apply proactive fixes
        sql = self.translate(sql)
        sql = self._apply_dialect_fixes(sql)

        _t0 = _time.monotonic()
        try:
            with self._conn.cursor() as cur:
                if params:
                    # `%(name)s` is produced HERE, after translate/_apply_dialect_fixes:
                    # sqlglot cannot parse pyformat, so introducing it any earlier
                    # breaks validation and the dialect rewrite.
                    from pramanyx.sql.params import expand_list_params, render_for_engine
                    exec_sql, bind_params = expand_list_params(sql, params)
                    cur.execute(sign(render_for_engine(exec_sql, "pyformat"), postgres=True), bind_params)
                else:
                    cur.execute(sign(sql, postgres=True))
                fetch_start = _time.monotonic()
                rows = cur.fetchmany(max_rows)
                fetch_ms = (_time.monotonic() - fetch_start) * 1000
                columns = [desc[0] for desc in cur.description] if cur.description else []
                # row_count from cursor (may be -1 for some queries)
                total = cur.rowcount if cur.rowcount >= 0 else len(rows)
                _offer_typed_rows(
                    rows,
                    truncated=total > len(rows),
                    types=[_pg_type_name(desc[1]) for desc in cur.description] if cur.description else [],
                )
                result = QueryResult(
                    hypothesis_id=hypothesis_id,
                    sql=sql,
                    columns=columns,
                    rows=[[str(v) if v is not None else "NULL" for v in row] for row in rows],
                    row_count=total,
                )
        except Exception as e:
            # A cancelled statement or SQL error leaves an autocommit session usable.
            # Recover a lost socket for the next read without replaying this one.
            try:
                if getattr(self._conn, "closed", False):
                    self._connect()
            except Exception:
                # Neither probing the socket nor reconnecting may mask the statement error.
                pass
            result = QueryResult(hypothesis_id=hypothesis_id, sql=sql, columns=[], rows=[], row_count=0, error=str(e),
                                 error_kind=classify_error(e))

        elapsed_ms = (_time.monotonic() - _t0) * 1000
        import json
        profile = None if result.error else json.dumps(
            {"engine": "PostgreSQL", "nodes": [], "fetch": fetch_ms,
             "driver": (fetch_start - _t0) * 1000})
        return _security_post(conn_id, hypothesis_id, sql, result, elapsed_ms, profile=profile)

    def get_schema(self) -> str:
        """Introspect information_schema and return the prompt schema string with SQL hints.

        The shared text format every backend's ``get_schema`` emits: one
        ``TABLE: name  (N rows)`` header per table, two-space-indented ``column  type``
        lines under it, annotations injected inline, then the detected SQL hints.
        """
        from psycopg2.sql import Identifier

        from pramanyx.kernel.stage_timer import stage as _stage
        try:
            with _stage("pg.information_schema"), self._conn.cursor() as cur:
                cur.execute("""
                    SELECT table_name, column_name, data_type
                    FROM INFORMATION_SCHEMA.COLUMNS
                    WHERE table_schema = %s
                    ORDER BY table_name, ordinal_position
                """, (self._schema_name,))
                rows = cur.fetchall()
        except Exception as e:
            return f"Schema unavailable: {e}"

        if not rows:
            return f"No tables found in schema '{self._schema_name}'."

        from pramanyx.db.annotations import load_annotations, inject_into_schema_parts
        with _stage("pg.load_annotations"):
            _ann = load_annotations(self._connection_id or "postgres")

        from collections import OrderedDict
        by_table: "OrderedDict[str, list[tuple[str, str]]]" = OrderedDict()
        for table, col, dtype in rows:
            by_table.setdefault(table, []).append((col, dtype))

        def _run(sql: str):
            with self._conn.cursor() as cur2:
                cur2.execute(sql)
                return cur2.fetchall()

        from pramanyx.db.schema_render import column_head_samples
        parts: list[str] = []
        for table, cols in by_table.items():
            if parts:
                parts.append("")
            ref = Identifier(self._schema_name, table).as_string(self._conn)
            try:
                with _stage("pg.row_counts"), self._conn.cursor() as cur2:
                    cur2.execute(f"SELECT COUNT(*) FROM {ref}")
                    count = f"{cur2.fetchone()[0]:,}"
            except Exception:
                count = "?"
            parts.append(f"TABLE: {table}  ({count} rows)")
            inject_into_schema_parts(parts, table, None, _ann)
            # A2: one head scan per table so a column line says what it HOLDS.
            with _stage("pg.head_samples"):
                samples = column_head_samples(_run, ref, [c for c, _ in cols])
            for col, dtype in cols:
                parts.append(f"  {col}  {dtype}" + samples.get(col, ""))
                inject_into_schema_parts(parts, table, col, _ann)

        schema_str = "\n".join(parts)
        with _stage("pg.sql_hints"):
            hints = self._detect_sql_hints(rows)  # also populates self._varchar_ts_cols
        if hints:
            schema_str += "\n\n" + hints

        # FAST, like every other connector: this is the hot path. It ran the HEAVY
        # phase, which profiles every column's values — measured at 80.5s against
        # one 21-column table, on the request the Briefing needs merely to DISPLAY
        # table and column names. `build_intelligence` below is where that belongs,
        # and its own docstring has always said so: "never on the hot path".
        from pramanyx.kernel.registries.schema_annotators import run_annotators
        return run_annotators(self, schema_str, phase="fast")

    def build_intelligence(self) -> str:
        """Heavy path: profiles + ontology + enrichment. Background task only.

        This did not exist. `DatabaseConnection` declares no default, so the birth
        rite's `db.build_intelligence()` raised AttributeError for every Postgres
        connection and its intelligence step failed — which is why the heavy phase
        had been moved into `get_schema`, the one place that did run. Two faults
        with one cause: profiling never ran where it was meant to, and always ran
        where it must not.

        Mirrors DuckDBConnection: render the raw schema, then the HEAVY annotators
        (enrichment + value profiles + the structural/semantic ontology +
        exploration), which set `self._ontology` / `self.last_build`.
        """
        from pramanyx.kernel.registries.schema_annotators import run_annotators
        base = self.get_schema()          # the fast rendering, samples and hints included
        return run_annotators(self, base, phase="heavy")

    def _detect_sql_hints(self, columns: list) -> str:
        """
        Scan for common data quality issues and return a SQL hints block.
        This runs once at schema-load time so the LLM sees it in every prompt.
        """
        hints: list[str] = []

        # Find VARCHAR columns whose names suggest they hold timestamps/dates
        timestamp_pattern = (
            "timestamp", "date", "_at", "_on", "time", "created", "updated",
            "delivered", "approved", "purchase", "shipping",
        )
        varchar_ts_cols: list[tuple[str, str]] = [
            (t, c) for t, c, dtype in columns
            if dtype == "character varying"
            and any(c.lower().endswith(p) or p in c.lower() for p in timestamp_pattern)
        ]
        # Store for use by _apply_dialect_fixes on every subsequent execute() call
        self._varchar_ts_cols = varchar_ts_cols

        if varchar_ts_cols:
            sample = ", ".join(f"{t}.{c}" for t, c in varchar_ts_cols[:5])
            hints.append(
                "⚠ TIMESTAMP COLUMNS STORED AS VARCHAR — cast before any date arithmetic:\n"
                f"  Affected: {sample}\n"
                "  Correct cast:  CAST(col AS TIMESTAMP)\n"
                "  Date diff (days):  EXTRACT(EPOCH FROM (\n"
                "      CAST(end_col AS TIMESTAMP) - CAST(start_col AS TIMESTAMP)\n"
                "  )) / 86400\n"
                "  Never subtract VARCHAR columns directly — it will fail."
            )

        # Check for empty strings in VARCHAR timestamp columns (up to 5, fast COUNT queries)
        empty_str_notes: list[str] = []
        for table, col in varchar_ts_cols[:5]:
            try:
                with self._conn.cursor() as cur:
                    cur.execute(
                        f"SELECT COUNT(*) FROM {table} WHERE {col} = ''", # noqa: S608
                    )
                    n = cur.fetchone()[0]
                if n > 0:
                    empty_str_notes.append(
                        f"  {table}.{col}: {n:,} empty strings — filter with WHERE {col} != ''"
                    )
            except Exception:
                pass

        if empty_str_notes:
            hints.append(
                "⚠ EMPTY STRINGS (not NULL) in timestamp columns — always filter:\n"
                + "\n".join(empty_str_notes)
            )

        if not hints:
            return ""
        return "SQL HINTS FOR THIS DATABASE:\n" + "\n\n".join(hints)

    def ibis_connection(self):
        """Return an ibis Postgres backend. None if ibis unavailable."""
        try:
            import ibis
            return ibis.connect(self._dsn)
        except ImportError:
            return None

    def bulk_read(self, sql: str, limit: int = 10_000) -> QueryResult:
        """Fast columnar bulk read via ConnectorX → Polars → QueryResult.

        ConnectorX reads Postgres data as Arrow batches (bypassing row-by-row
        psycopg2 fetching), then converts to Polars for zero-copy column access.
        Falls back to the ordinary run if ConnectorX is not installed or errors.

        Through the door like every other statement (R14b, 2026-12-10): the fast path used to return its rows
        straight from ConnectorX, so a person's identifiers came back unmasked, the row policy never narrowed it and
        the audit log never heard of it. The rows are the same; the steps are every other statement's.
        """
        bounded = (
            f"SELECT * FROM ({sql.strip().rstrip(';')}) __q LIMIT {limit}"
            if limit > 0
            else sql.strip().rstrip(";")
        )
        return through_door(self, bounded, None, self._bulk_run)

    def _bulk_run(self, statement: str) -> QueryResult:
        import time as _time
        conn_id = getattr(self, "_connection_id", "")
        if (blocked := _security_pre(conn_id, "__bulk__", statement)):
            return blocked
        sql, _rp_block = enforce_row_policy(self, "__bulk__", statement)
        if _rp_block is not None:
            return _rp_block
        t0 = _time.monotonic()
        try:
            import connectorx as cx  # type: ignore
            import polars as pl

            ran = self._apply_dialect_fixes(self.translate(sql))
            df: pl.DataFrame = cx.read_sql(self._dsn, ran, return_type="polars")
            columns = list(df.columns)
            rows = [
                [str(v) if v is not None else "NULL" for v in row]
                for row in df.iter_rows()
            ]
            result = QueryResult(
                hypothesis_id="__bulk__",
                sql=ran,
                columns=columns,
                rows=rows,
                row_count=len(rows),
            )
        except Exception:
            # ConnectorX not installed, or any error (auth, SQL) — the ordinary run, which takes every step itself
            return self._run("__bulk__", statement, MAX_ROWS)
        return _security_post(conn_id, "__bulk__", sql, result, (_time.monotonic() - t0) * 1000)

    def readiness_check(self) -> tuple[bool, str]:
        with self._conn.cursor() as cur:
            # PostgreSQL exposes column metadata to a role with only UPDATE or
            # REFERENCES, even after schema USAGE is revoked. SELECT 1 still works.
            if type(self) is PostgresConnection:
                cur.execute("""
                    SELECT c.column_name, c.data_type
                    FROM INFORMATION_SCHEMA.COLUMNS c
                    JOIN pg_catalog.pg_namespace n ON n.nspname = c.table_schema
                    JOIN pg_catalog.pg_class t ON t.relnamespace = n.oid AND t.relname = c.table_name
                    WHERE c.table_schema = %s
                      AND pg_catalog.has_schema_privilege(n.oid, 'USAGE')
                      AND pg_catalog.has_column_privilege(t.oid, c.column_name, 'SELECT')
                    LIMIT 1
                """, (self._schema_name,))
                if not cur.fetchone():
                    return False, "Connected. No readable columns. Check schema USAGE and column SELECT access."
            else:
                # Other wire-compatible engines need not implement PostgreSQL's ACL functions.
                cur.execute("SELECT column_name, data_type FROM INFORMATION_SCHEMA.COLUMNS "
                            "WHERE table_schema = %s LIMIT 1", (self._schema_name,))
                if not cur.fetchone():
                    return False, "Connected. No visible columns in the selected schema."
        return True, "PostgreSQL schema and column types visible"

    def test(self) -> tuple[bool, str]:
        try:
            with self._conn.cursor() as cur:
                cur.execute("SELECT version()")
                version = cur.fetchone()[0]
            return True, version.split(",")[0]
        except Exception as e:
            return False, str(e)

    def interrupt(self) -> bool:
        """libpq's out-of-band cancel — sent on a SEPARATE socket, which is why it
        works while the main one is blocked mid-query. The statement raises
        ``QueryCanceled`` on its own thread. This connection runs autocommit, so
        there is no aborted transaction left behind to poison a pooled reuse."""
        try:
            self._conn.cancel()
            return True
        except Exception:
            return False

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass

    def is_healthy(self) -> bool:
        """Cheap liveness probe so the pool never hands out a dropped connection."""
        try:
            if self._conn is None or getattr(self._conn, "closed", 1):
                return False
            with self._conn.cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()
            return True
        except Exception:
            return False


# ── Factory ───────────────────────────────────────────────────────────────────

def _schema_without_excluded(db, connection_id: str):
    """Every connection's schema text with the tables a person turned off taken out (exploration principles §6) —
    here, where every connector is built, so no mode's schema can list one: chat, Quick analysis, Investigation, the
    explorer and the SQL writer all read ``get_schema()``. Unchanged, byte for byte, when nothing is turned off."""
    own = getattr(db, "get_schema", None)
    if not connection_id or own is None or getattr(own, "_without_excluded", False):
        return db

    def get_schema(*args, **kwargs):
        from pramanyx.kernel.registries.exclusions import without_excluded
        text = own(*args, **kwargs)
        schema = getattr(db, "_schema_name", None) or getattr(db, "schema_name", None)
        return without_excluded(connection_id, text, schema if isinstance(schema, str) else None)

    get_schema._without_excluded = True  # type: ignore[attr-defined]
    get_schema.__wrapped__ = own  # type: ignore[attr-defined]
    try:
        db.get_schema = get_schema
    except Exception as exc:  # noqa: BLE001
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "this connector cannot carry the excluded-tables filter; the door still refuses them",
                 counter="schema.without_excluded_attach")
    return db


def unfiltered_schema(db) -> str:
    """The connection's schema text with every table in it, the ones a person turned off included — for the
    platform's fingerprint of what a dataset holds, never for a model or an answer."""
    own = getattr(db.get_schema, "__wrapped__", None) or db.get_schema
    return own()


def open_connection(
    conn_type: str,
    dsn: str,
    schema_name: str | None = None,
    connection_id: str = "",
    meta: dict | None = None,
) -> DatabaseConnection:
    try:
        opened = _open_connection(conn_type, dsn, schema_name=schema_name, connection_id=connection_id, meta=meta)
    except Exception as exc:
        if not is_unreachable(exc):
            raise
        raise ConnectionUnreachable(connection_id, _host_and_port(dsn)) from exc
    return _schema_without_excluded(opened, connection_id)


def _host_and_port(dsn: str) -> str:
    """Where a DSN points, and nothing else of it: the rest can hold a password."""
    try:
        at = urlsplit(dsn)
        return f"{at.hostname}:{at.port}" if at.hostname and at.port else at.hostname or ""
    except ValueError:
        return ""


def _open_connection(
    conn_type: str,
    dsn: str,
    schema_name: str | None = None,
    connection_id: str = "",
    meta: dict | None = None,
) -> DatabaseConnection:
    if conn_type == "pramanyx_ops":
        return PramanyxOpsConnection(dsn, connection_id=connection_id or "pramanyx_ops")
    if conn_type == "sheets":
        # Arc SH — the sheets, read from the projection the API process writes (`pramanyx/sheets/connection.py`)
        from pramanyx.sheets.connection import SheetsConnection
        return SheetsConnection(dsn, connection_id=connection_id or "sheets")
    if conn_type == "ducklake":
        # Operator-provisioned local catalogs only. Never attach an arbitrary
        # request path or create a missing catalog during a receipt check.
        from pramanyx.db.ducklake import DuckLakeConnection
        from pramanyx.db.registry import get_connection_org, get_dsn
        from pramanyx.org.context import current_org_id

        if (not connection_id or get_connection_org(connection_id) != current_org_id()
                or get_dsn(connection_id) != (conn_type, dsn)):
            raise PermissionError("A registered local DuckLake catalog is required.")
        if not Path(dsn).is_absolute() or not Path(dsn).is_file():
            raise FileNotFoundError("The registered DuckLake catalog is unavailable.")
        return DuckLakeConnection(dsn, schema_name=schema_name, connection_id=connection_id, read_only=True)
    if conn_type == "duckdb":
        if duckdb_is_local(dsn):
            # IN-4 — a file the connection names inside the checkout's data/ is read from the
            # data home once `migrate-state` has moved it; anything else is opened as given.
            from pramanyx.db.home import follow_checkout_file
            moved = follow_checkout_file(dsn)
            if moved != Path(dsn):              # unchanged addresses pass through as stored
                dsn = str(moved)
        return DuckDBConnection(dsn, schema_name=schema_name, connection_id=connection_id)
    elif conn_type == "postgres":
        return PostgresConnection(dsn, schema_name=schema_name, connection_id=connection_id)
    else:
        # Delegate to the pluggable connector registry (Sprint 25+)
        from pramanyx.connectors.registry import build_connector
        return build_connector(
            conn_type,
            dsn=dsn,
            schema_name=schema_name,
            connection_id=connection_id,
            meta=meta or {},
        )


def connection_traits(conn_type: str) -> dict:
    """SE-0: ``dialect`` + ``writes_native_sql`` for a connector TYPE, read from
    CLASS attributes — no connection is opened. A dialect-aware client (the SQL
    editor's grammar/formatter pick) cannot exist without this, and instantiating
    every connection to ask would be an N-connection open on a list route.

    Unknown types — and registered connectors whose optional driver isn't
    installed (importing the class module raises) — answer ``None`` values:
    the client must degrade to a generic grammar, never guess."""
    cls = None
    if conn_type in ("duckdb", "ducklake", "pramanyx_ops", "sheets"):
        cls = DuckDBConnection
    elif conn_type == "postgres":
        cls = PostgresConnection
    elif conn_type:
        try:
            from pramanyx.connectors.registry import REGISTRY
            cls = REGISTRY.get_class(conn_type)
        except Exception:
            cls = None
    if cls is None:
        return {"dialect": None, "writes_native_sql": None}
    return {
        "dialect": getattr(cls, "dialect", "duckdb"),
        "writes_native_sql": bool(getattr(cls, "writes_native_sql", False)),
    }


def connection_pool_key(conn_id: str, schema: str | None) -> str:
    # Keep the prefix for evict_conn while separating identical IDs across tenants.
    from pramanyx.org.context import current_org_id
    return f"{conn_id}|{(current_org_id(), schema or '')!r}"


def open_connection_for(conn_id: str) -> DatabaseConnection:
    """Open (or reuse a pooled) registered connection with stored metadata applied."""
    from pramanyx.db.registry import get_dsn, get_meta
    from pramanyx.db import pool
    conn_type, dsn = get_dsn(conn_id)
    meta = get_meta(conn_id)
    schema_name = meta.get("schema_name")
    key = connection_pool_key(conn_id, schema_name)
    return pool.acquire(key, lambda: open_connection(
        conn_type, dsn,
        schema_name=schema_name,
        connection_id=conn_id,
        meta=meta,
    ))


def open_connection_for_with_schema(conn_id: str, schema_name: str | None = None) -> DatabaseConnection:
    """Open a registered connection with an optional schema override.

    Used by Canvas-scoped flows so that the connection resolves tables in the
    Canvas's selected schema even when the underlying connection was registered
    without one.
    """
    from pramanyx.db.registry import get_dsn, get_meta
    from pramanyx.db import pool
    conn_type, dsn = get_dsn(conn_id)
    meta = get_meta(conn_id)
    eff_schema = schema_name or meta.get("schema_name")
    key = connection_pool_key(conn_id, eff_schema)
    return pool.acquire(key, lambda: open_connection(
        conn_type, dsn,
        schema_name=eff_schema,
        connection_id=conn_id,
        meta=meta,
    ))
