"""Synchronous checks for the daily revenue mart, under the releasing caller's access.

The product receipt owns all four outcomes. Only actual measurements enter the
quality results store. The readback must belong to this release and this raw ID.
"""
from __future__ import annotations

import re
from dataclasses import replace
from datetime import datetime
from uuid import uuid4

from pramanyx.db.admission import governed_read
from pramanyx.db.connection import gate_user_sql
from pramanyx.org.context import current_org_id, current_user_id
from pramanyx.pipeline import data_product as dp
from pramanyx.pipeline import incremental
from pramanyx.quality import results
from pramanyx.quality.rules import Rule, RuleSet, compile_rule
from pramanyx.rbac.permissions import Permission
from pramanyx.rbac.resolver import has_permission
from pramanyx.security.authz import Principal, require_identity_enabled
from pramanyx.util.time import now_iso_z


def _hold(name: str, status: str = "unavailable") -> list[dict]:
    return [dict(name=name, status=status, check_id=uuid4().hex, checked_at=now_iso_z())]


def _allowed() -> bool:
    if not require_identity_enabled():
        return True  # The product verifier also checks the local operator and source scope.
    user = current_user_id()
    principal = Principal(user, current_org_id())
    return (bool(user) and not user.startswith("service:") and
            all(has_permission(principal, p) for p in
                (Permission.RESOURCE_READ, Permission.ANALYSIS_RUN, Permission.RESOURCE_WRITE)))


def _rules(conn_id: str, spec: dp.Definition) -> RuleSet:
    keys = (
        ("quality_fact_key", spec.fact_table, spec.fact_key),
        ("quality_foreign_key", spec.fact_table, spec.foreign_key),
        ("quality_dimension_key", spec.dimension_table, spec.dimension_key),
    )
    return RuleSet(conn_id, [Rule(name=name, kind="not_null", table=table, column=column, criticality="error")
                             for name, table, column in keys])


@governed_read
def _measure(conn_id: str, db, rule: Rule) -> dict:
    # Definition validates each component. Quote reserved names before compilation.
    quoted = replace(rule, table=".".join(f'"{part}"' for part in rule.table.split(".")),
                     column=f'"{rule.column}"')
    sql = compile_rule(quoted, dialect="duckdb")
    if gate_user_sql(conn_id, "expectations", sql) is not None:
        raise PermissionError
    result = db.execute_bounded("expectations", sql, 2)
    if (result.error or result.caveats or result.row_count != 1 or len(result.rows) != 1
            or len(result.rows[0]) != 1):
        raise ValueError("No reliable count")
    cell = result.rows[0][0]
    if not re.fullmatch(r"[0-9]+", str(cell)):
        raise ValueError("Invalid count")
    return {"violations": int(cell)}


def _reading(release, rules, rule, check_id, checked_at, violations):
    return results.Result(
        id=check_id, run_id=release, connection_id=rules.connection_id,
        table_name=rule.table.split(".")[-1].lower(), column_name=rule.column.lower(),
        rule_name=rule.name, rule_fingerprint=rule.fingerprint, ruleset_fingerprint=rules.fingerprint,
        criticality=rule.criticality, violations=violations, observed=violations, passed=violations == 0,
        checked_at=checked_at)


def _record(candidate: dict, rules: RuleSet, counts: list[int]) -> list[dict]:
    release = candidate["release_id"]
    checked_at = now_iso_z()
    expected = []
    for rule, violations in zip(rules.rules, counts, strict=True):
        reading = _reading(release, rules, rule, f"{candidate['raw_id']}:{uuid4().hex}", checked_at, violations)
        results.record(replace(reading))
        expected.append(reading)
    # Never take a latest-by-table pass from another scope, release or snapshot.
    stored = {r.id: r for r in results.results_for_run(release)}
    checks = []
    for reading in expected:
        saved = stored.get(reading.id)
        if saved is None:
            return _hold("quality_evidence")
        if saved != reading or saved.staleness() != "fresh":
            return _hold("quality_evidence", "stale")
        checks.append(dict(name=saved.rule_name, check_id=saved.id, checked_at=saved.checked_at,
                           status="pass" if saved.passed else "fail", violations=saved.violations))
    return checks


def _history(candidate, rules: RuleSet) -> list[dict]:
    """Check each originating release once, including days retained through partial repairs."""
    repair = candidate["action"] == "repair"
    target = dp.verify_retained(candidate) if repair else dp.verify_rollback(candidate)
    origins = target["origins"]
    if repair and not target["partitions"]:
        return []
    if not origins:
        return _hold("quality_historical_manifest")
    # Every copied day must match its originating sealed capture.
    for part in target["partitions"]:
        if part["raw_id"] != origins[part["origin_release_id"]]["raw_id"]:
            return _hold("quality_historical_manifest", "stale")
    for release, origin in origins.items():
        if (origin["release_id"] != release or origin["status"] != "published"
                or origin["definition"] != candidate["definition"] or not origin["gate_required"]):
            return _hold("quality_historical_evidence")
        approved = {c["name"]: c for c in origin["checks"]}
        measured = {name for name in approved if name.startswith("quality_")}
        if origin["action"] == "repair":
            measured.discard("quality_historical_manifest")
        if measured != {r.name for r in rules.rules}:
            return _hold("quality_historical_evidence", "stale")
        saved = {r.id: r for r in results.results_for_run(release)}
        for rule in rules.rules:
            proof = approved.get(rule.name)
            if not proof or proof.get("check_id") not in saved:
                return _hold("quality_historical_evidence")
            row = saved[proof["check_id"]]
            if proof["status"] != "pass" or proof.get("violations") != 0 or not row.passed:
                return _hold("quality_historical_evidence", "fail")
            # Judge freshness when that version was approved. Do not renew its timestamp.
            published = origin["published_at"]
            if (not row.id.startswith(origin["raw_id"] + ":")
                    or row != _reading(release, rules, rule, proof["check_id"], proof["checked_at"], 0)
                    or row.staleness(now=published) != "fresh"
                    or datetime.fromisoformat(row.checked_at) > datetime.fromisoformat(published)):
                return _hold("quality_historical_evidence", "stale")
    return [dict(name="quality_historical_manifest", status="pass", checked_at=now_iso_z(),
                 check_id=f"{candidate['release_id']}:{target['manifest_digest']}")]


def gate(candidate: dict) -> list[dict]:
    """Server-owned #09 callback for rebuild, repair and rollback. Never accept a client verdict."""
    stage = "quality_access"
    try:
        if not _allowed():
            return _hold(stage)
        if (candidate["action"] not in ("rebuild", "repair", "rollback")
                or not re.fullmatch(r"[a-f0-9]{32}", candidate["release_id"])):
            return _hold("quality_release")
        if not dp.verify_candidate(candidate):
            return _hold("quality_raw_version", "stale")
        conn_id = candidate["conn_id"]
        historical = candidate["action"] == "rollback"
        rules = _rules(conn_id, dp.Definition.model_validate(candidate["definition"]))
        with incremental.open_source(conn_id) as db:
            if not historical and not dp.verify_candidate(candidate, db):
                return _hold("quality_raw_version", "stale")
            counts = []
            for rule in rules.rules:
                stage = rule.name
                count = _measure(conn_id, db, rule)["violations"]
                # A rollback needs permission to execute each check today, but today's
                # counts are neither evidence for the old rows nor new health records.
                if not historical:
                    if count > dp.MAX_ROWS:
                        return _hold(stage)
                    counts.append(count)
            stage = "quality_access"
            if not _allowed():
                return _hold(stage)
            if not historical and not dp.verify_candidate(candidate, db):
                return _hold("quality_raw_version", "stale")
        history = []
        if historical or candidate["action"] == "repair":
            stage = "quality_historical_manifest"
            history = _history(candidate, rules)
        if not historical:
            stage = "quality_evidence"
            history = _record(candidate, rules, counts) + history
        # Recording and verifying the original proofs can outlast permission.
        # Retain the measurements but never promote a revoked approval.
        stage = "quality_access"
        if not _allowed():
            history.extend(_hold(stage))
        return history
    except Exception:
        # Driver errors, policy text and connection details must not enter a shared receipt.
        return _hold(stage)
