"""Private, immutable snapshots in the eval store. Only the server's completed stream can write one."""
from __future__ import annotations

import json
import re
from contextlib import closing
from dataclasses import dataclass

from fastapi import HTTPException, Request

from pramanyx.evals import store
from pramanyx.org.context import current_org_id, current_user_id
from pramanyx.rbac import Permission
from pramanyx.rbac.resolver import has_permission
from pramanyx.secretvault import decrypt_secret, encrypt_secret, is_encrypted
from pramanyx.security.authz import get_principal, local_operator, require_identity_enabled
from pramanyx.workspace.context import current_workspace_id

_WHERE = "org_id=? AND workspace_id=? AND owner_id=? AND policy=?"
# Curated benchmarks use hex UUIDs. Production replays share the private
# report store but have a different evidence contract and no export door.
PRODUCTION_PREFIX = "prod-"
RELIABILITY_PREFIX = "rel-"


def public_run(run: dict) -> dict:
    """Only the sealed snapshot retains model bindings. Apply to old reports and exports too."""
    fields = ("event", "id", "at", "connection", "agent", "agent_id", "revision",
              "cases", "total", "iterations", "scorer", "version", "kind", "baseline", "verified")
    return {key: run[key] for key in fields if key in run}


def _public_answer(answer: dict) -> dict:
    """Provider exceptions and raw failure messages can themselves contain binding names."""
    if answer["status"] == "error":
        if answer.get("actual"):
            reason = "The generated query did not produce a complete result."
        else:
            reason = "The agent could not produce a query. Retry or check the configuration in Settings."
        return {**answer, "reason": reason}
    if answer["status"] == "unscored" and answer.get("reason") not in (
        "Reference returned no rows", "Incomplete reference",
    ):
        return {**answer, "reason": "The reference query could not be evaluated."}
    return answer


@dataclass(frozen=True)
class Access:
    scope: tuple[str, str, str, str]
    traces: bool
    personal_release: bool = False


def access(request: Request) -> Access:
    from pramanyx.db.connection import result_cache_tenancy
    from pramanyx.workspace.store import get_workspace

    principal = get_principal(request)
    org = current_org_id()
    if require_identity_enabled():
        user = current_user_id()
        if (not principal or not user.strip() or user == "anonymous" or principal.user_id != user
                or principal.org_id != org):
            raise HTTPException(403, "A verified user is required for benchmark history.")
        owner = "user:" + user
    else:
        # Local mode has one operator. Never let request headers choose another person's history.
        owner = "local:" + local_operator()
    ws = current_workspace_id()
    if not ws or not get_workspace(ws):
        raise HTTPException(403, "Select an available workspace to use benchmarks.")
    policy = result_cache_tenancy() or ""
    if policy.startswith("rp-blocked:"):
        raise HTTPException(503, "Cannot verify access to benchmark evidence.")
    return Access((org, ws, owner, policy), has_permission(principal, Permission.ADMIN_MANAGE_ORG))


def recent(reader: Access) -> list[dict]:
    """The index contains only scores and current display names, never questions, SQL or samples."""
    from pramanyx.custom_agents import list_agents
    from pramanyx.db.registry import list_connections
    from pramanyx.metastore import scoped_to_workspace

    connections = {c["id"]: c["name"] for c in scoped_to_workspace(list_connections(), key="id")}
    agents = {a.id: a for a in scoped_to_workspace(list_agents()) if a.enabled}
    with closing(store._connect()) as db:
        rows = db.execute(f"SELECT id, created_at, connection_id, agent_id, total, passed, scored "
                          f"FROM eval_benchmark_reports WHERE {_WHERE} AND id NOT LIKE ? AND id NOT LIKE ? "
                          "ORDER BY created_at DESC, id DESC LIMIT 100",
                          (*reader.scope, PRODUCTION_PREFIX + "%", RELIABILITY_PREFIX + "%")).fetchall()
    out = []
    for row in rows:
        conn, aid = row["connection_id"], row["agent_id"]
        agent = agents.get(aid)
        if conn not in connections or (aid and (not agent or agent.connection_id not in ("", conn))):
            continue
        out.append({**dict(row), "connection": connections[conn], "agent": agent.name if agent else "Quick answer"})
    return out


def query_evidence_gate(conn):
    """Check each distinct query once during this read. No warehouse replay."""
    from functools import lru_cache

    import sqlglot

    from pramanyx.db.registry import list_connections
    from pramanyx.govern.retrieval_trim import caller_clearances
    from pramanyx.govern.tags import check
    from pramanyx.kernel.registries.exclusions import refusal_for
    from pramanyx.metastore.models import catalog_securable, schema_securable, table_securable
    from pramanyx.sql.tables import extract_tables

    connection = next((c for c in list_connections() if c["id"] == conn), None)
    if not connection:
        raise HTTPException(404, "Connection unavailable")
    default = connection.get("schema_name") or ""
    dialect = (connection.get("meta") or {}).get("dialect") or connection.get("conn_type")
    if dialect not in sqlglot.Dialect.classes:
        dialect = None
    clearances = caller_clearances()

    @lru_cache(maxsize=128)
    def allowed(key):
        return check(key, clearances).allowed

    @lru_cache(maxsize=64)
    def available(sql, schema):
        if not allowed(catalog_securable(conn)):
            return False
        if not sql:
            return True
        schema = schema or default
        if refusal_for(conn, "eval.generated", sql, dialect, schema):
            return False
        tables = extract_tables(sql, dialect=dialect)
        if not tables:
            # A constant SELECT needs no table grant. An unreadable statement
            # or an unresolved source cannot be assumed to be a constant.
            try:
                tree = sqlglot.parse_one(sql, read=dialect)
            except sqlglot.errors.SqlglotError:
                return False
            return isinstance(tree, sqlglot.exp.Query) and tree.find(sqlglot.exp.Table) is None
        for table in tables:
            name = table.schema or schema
            if not allowed(schema_securable(conn, name)) or not allowed(table_securable(conn, name, table.table)):
                return False
        return True

    return available


def read(reader: Access, conn: str, run_id: str) -> dict:
    """Reauthorize on open and download, including live agent, source and table visibility."""
    from pramanyx.evals.agent_benchmark import catalog
    from pramanyx.govern.guardrails import policy_for

    unavailable = HTTPException(404, "Report unavailable or access has changed.")
    if run_id.startswith((PRODUCTION_PREFIX, RELIABILITY_PREFIX)):
        raise unavailable
    with closing(store._connect()) as db:
        row = db.execute(f"SELECT agent_id, evidence FROM eval_benchmark_reports WHERE {_WHERE} "
                         "AND connection_id=? AND id=?", (*reader.scope, conn, run_id)).fetchone()
    if not row:
        raise unavailable
    aid = row["agent_id"]
    _, questions, _ = catalog(conn, aid)
    sealed = row["evidence"]
    payload = decrypt_secret(sealed) if is_encrypted(sealed) else None
    if not payload:
        raise unavailable
    saved = json.loads(payload)
    report = saved["report"]
    run = report["run"]
    if (saved["scope"] != list(reader.scope) or run["id"] != run_id or run["connection"] != conn
            or run["agent_id"] != aid or saved["pii"] != policy_for(aid).pii):
        raise unavailable
    available = query_evidence_gate(conn)
    sources = {(q.key, q.schema) for q in questions}
    schemas = {}
    for case in run["cases"]:
        if (case["key"], case["schema"]) not in sources:
            raise unavailable
        schemas[case["id"]] = case["schema"]
        if not available(report["references"][case["id"]].get("sql"), case["schema"]):
            raise unavailable
    for answer in report["answers"]:
        if not available(answer.get("actual", {}).get("sql"), schemas[answer["case"]]):
            raise unavailable
        if not reader.traces:
            answer.pop("trace", None)
            answer.pop("tokens", None)
    return {**report, "run": public_run(run), "answers": [_public_answer(a) for a in report["answers"]]}


def _save(reader, report, pii):
    run, score = report["run"], report["summary"]
    # Keep correlation inside the sealed final evaluation. An idempotent replay
    # under another trace must never attribute the original fit to that replay.
    if pii == "private" and "predictions" in report and re.fullmatch(RELIABILITY_PREFIX + r"[0-9a-f]{64}", run["id"]):
        from pramanyx.telemetry import current_trace_id
        trace = current_trace_id()
        if isinstance(trace, str) and re.fullmatch(r"[0-9a-f]{8}|(?:eval-)?[0-9a-f]{12}|[0-9a-f]{32}", trace):
            report = dict(report, trace_id=trace)
    payload = encrypt_secret(json.dumps({"scope": reader.scope, "report": report, "pii": pii}, default=str))
    if not is_encrypted(payload):
        raise ValueError("Report encryption unavailable")
    with closing(store._connect()) as db:
        db.execute("INSERT INTO eval_benchmark_reports "
                   "(org_id, workspace_id, owner_id, policy, connection_id, agent_id, id, created_at, "
                   "total, passed, scored, evidence) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                   (*reader.scope, run["connection"], run["agent_id"], run["id"], run["at"],
                    run["total"], score["counts"].get("pass", 0), score["scored"], payload))
        db.commit()


def record(reader: Access, events):
    """Commit before acknowledging completion. Disconnects never create a partial history entry."""
    from pramanyx.govern.guardrails import policy_for
    from pramanyx.kernel.errors import tolerate

    start = next(events)
    if start["event"] != "start":
        raise ValueError("Missing benchmark configuration")
    report = {"run": start, "references": {}, "answers": []}
    schemas = {case["id"]: case["schema"] for case in start["cases"]}
    available = query_evidence_gate(start["connection"])
    pii = policy_for(start["agent_id"]).pii
    yield json.dumps(public_run(start), default=str) + "\n"
    for msg in events:
        event = msg["event"]
        if event in ("reference", "answer"):
            evidence = msg.get("evidence") or msg.get("actual") or {}
            if not available(evidence.get("sql"), schemas[msg["case"]]):
                yield json.dumps({"event": "withheld"}) + "\n"
                return
        if event == "reference":
            report["references"][msg["case"]] = msg["evidence"]
        elif event == "answer":
            if not reader.traces:
                msg.pop("trace", None)
                msg.pop("tokens", None)
            report["answers"].append(msg)
            msg = _public_answer(msg)
        elif event == "complete":
            report.update(summary=msg, complete=True)
            try:
                from pramanyx.db.connection import result_cache_tenancy
                if (result_cache_tenancy() or "") != reader.scope[3]:
                    raise ValueError("Data access changed during the benchmark")
                _save(reader, report, pii)
            except Exception as exc:
                tolerate(exc, "Benchmark evidence could not be saved", counter="evals.benchmark.save")
                msg = {**msg, "unsaved": True}
        yield json.dumps(msg, default=str) + "\n"
