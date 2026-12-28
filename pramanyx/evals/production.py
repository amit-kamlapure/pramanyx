"""Replay selected chat turns against their live SQL. The reference measures consistency only."""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections import Counter
from contextlib import closing, nullcontext
from datetime import datetime, timezone

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from pramanyx.evals import agent_benchmark as benchmark
from pramanyx.evals import benchmark_history as history
from pramanyx.evals import deployment, store
from pramanyx.govern.guardrails import policy_for
from pramanyx.security.credentials import KEY_SHAPES, SECRET_ASSIGN
from pramanyx.security.pii import PiiScanner, redact_text, said_in

LIMIT = 5
WINDOW = 60
SCORER = "production_normalized_rows_v1"

# Match complete literals, including escaped and doubled delimiters. Apostrophes
# in contractions are part of the surrounding prose.
_QUOTED = re.compile(
    r"""(
        (?<!\w)'(?:\\.|''|(?<=\w)'(?=\w)|[^'\\])*'(?!\w)
        | "(?:\\.|""|[^"\\])*"
        | `(?:\\.|``|[^`\\])*`
        | “[^”]*”
        | ‘(?:[^’]|(?<=\w)’(?=\w))*’(?!\w)
    )""",
    re.VERBOSE,
)


def _question_key(text: str) -> str:
    """Fold only free text for selection. The original question is always replayed verbatim."""
    return "".join(part if i % 2 else re.sub(r"\s+", " ", part.casefold())
                   for i, part in enumerate(_QUOTED.split(text.strip())))


class ReplayIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agent_id: str = ""
    revision: str = ""
    cases: list[str] = Field(min_length=1, max_length=LIMIT)
    reviewed: bool


def _private(text):
    return bool(KEY_SHAPES.search(text) or SECRET_ASSIGN.search(text) or redact_text(text) != text)


def _sql_gate(conn, schema):
    import sqlglot

    from pramanyx.agent.grounding import dialect_of
    from pramanyx.sql.readonly import disallowed_functions, is_mutating
    from pramanyx.sql.tables import extract_tables

    available = history.query_evidence_gate(conn)
    dialect = dialect_of(conn)

    def allowed(sql):
        if not sql or _private(sql):
            return False
        try:
            parts = sqlglot.parse(sql, read=dialect)
        except sqlglot.errors.SqlglotError:
            return False
        if (len(parts) != 1 or not isinstance(parts[0], sqlglot.exp.Query)
                or is_mutating(sql, dialect) or disallowed_functions(sql, dialect)):
            return False
        tables = extract_tables(sql, dialect=dialect)
        if not tables or any(not t.table or (schema and schema != "*" and t.schema
                                             and t.schema.casefold() != schema.casefold()) for t in tables):
            return False
        return available(sql, schema)

    return allowed


def _turns(reader, conn, aid):
    """History is connection-owned. Scope before reading any question, including in local mode."""
    from pramanyx.db import history as chats
    from pramanyx.db.store_pool import ensure_once

    org, _, owner, _ = reader.scope
    person = owner.split(":", 1)[1].removeprefix("user:").strip().lower()
    if not person:
        raise HTTPException(403, "An identified asker is required.")
    with closing(chats._conn()) as db:
        ensure_once(db, chats._ensure_schema)
        rows = db.execute(
            """SELECT id, question, completed_at, session_id, report_json, trace_id FROM investigations
               WHERE org_id=? AND connection_id=? AND agent_id=? AND asked_by=?
                 AND kind='chat' AND status='complete' AND completed_at IS NOT NULL
                 AND COALESCE(canvas_id,'')='' AND COALESCE(purpose,'')=''
                 AND session_id<>'' AND session_id NOT LIKE 'eval%' AND session_id NOT LIKE 'coworker:%'
               ORDER BY completed_at DESC, id DESC LIMIT ?""", (org, conn, aid, person, WINDOW),
        ).fetchall()
    for row in rows:
        if chats.may_see_thread(row["session_id"], person, single_person=owner.startswith("local:")):
            yield row


def _catalog(reader, conn, aid, *, include_history=False, versions=None):
    agent, agents = benchmark.agent_choices(conn, aid)
    schema = agent.schema_scope if agent else ""
    allowed = _sql_gate(conn, schema)
    cases, preview, seen = {}, [], set()
    visible, traces = {}, {}
    skipped = Counter()
    for row in _turns(reader, conn, aid):
        text = row["question"].strip()
        try:
            report = json.loads(row["report_json"] or "{}")
        except ValueError:
            report = None
        sql = report.get("sql") if isinstance(report, dict) else None
        if not text or len(text) > 2000 or not isinstance(sql, str) or not sql.strip() or not report.get("columns"):
            skipped["unsuitable"] += 1
            continue
        if _private(text) or _private(sql):
            skipped["sensitive"] += 1
            continue
        if not allowed(sql):
            skipped["restricted"] += 1
            continue
        # A newer duplicate supersedes a replay choice, not the evidence for a
        # saved score. Keep the exact original identity for existing comparisons.
        key = hashlib.sha256(json.dumps([row["id"], conn, aid, schema, text, sql]).encode()).hexdigest()
        visible[key] = text
        # Turns arrive newest first. Different generated SQL for a repeated
        # question must not give it extra weight in the selected workload.
        question_key = _question_key(text)
        if question_key in seen:
            skipped["duplicates"] += 1
            continue
        seen.add(question_key)
        cases[key] = benchmark.Question(key, "Chat", text, sql, schema=schema)
        traces[key] = row["trace_id"]
        stamp = report.get("agent") or {}
        preview.append(dict(id=key, question=text, at=row["completed_at"],
                            revision=stamp.get("rev", "") if isinstance(stamp, dict) else ""))
    data = dict(agents=agents, cases=preview, skipped=skipped, limit=LIMIT, window=WINDOW,
                revision=agent.config_rev if agent else "")
    if versions is not None:
        _reports(reader, conn, aid, visible, versions=versions)
    if include_history:
        data.update(_reports(reader, conn, aid, visible))
        # Prefer actual standalone replay evidence. Otherwise suggest one eligible
        # chat with a recorded query call. History alone never qualifies a version.
        latest = {}
        for report in data["reports"]:
            for answer in report["answers"]:
                latest.setdefault(answer["case"], answer.get("verification"))
        suggested = next((key for key in cases if latest.get(key) == "verified"), None)
        if not suggested:
            suggested = next((key for key in cases if not latest.get(key) and traces[key]
                              and deployment.verification(traces[key], None, None) == "suggested"), None)
        data["suggested"] = suggested
    return agent, cases, data


def _reports(reader, conn, aid, visible, *, versions=None):
    """Expose only grades still backed by visible cases. Never send result hashes to a browser."""
    from pramanyx.secretvault import decrypt_secret, is_encrypted

    with closing(store._connect()) as db:
        rows = db.execute(
            f"SELECT id, evidence FROM eval_benchmark_reports WHERE {history._WHERE} "
            "AND connection_id=? AND agent_id=? AND id LIKE ? ORDER BY created_at DESC, id DESC LIMIT 12",
            (*reader.scope, conn, aid, history.PRODUCTION_PREFIX + "%"),
        ).fetchall()
    out, groups = [], {}
    for row in rows:
        sealed = row["evidence"]
        payload = decrypt_secret(sealed) if is_encrypted(sealed) else None
        if not payload:
            continue
        saved = json.loads(payload)
        report = saved["report"]
        run = report["run"]
        if (saved["scope"] != list(reader.scope) or saved["pii"] != policy_for(aid).pii
                or run["id"] != row["id"] or run["connection"] != conn or run["agent_id"] != aid
                or run["scorer"] != SCORER or any(a["case"] not in visible for a in report["answers"])):
            continue
        if versions is not None:
            if run.get("version") and run.get("backend") and run.get("coder"):
                versions[run["version"]] = (run["backend"], run["coder"])
            continue
        run["verified"] = has_evidence(report)
        gate = report["summary"].get("gate")
        if not run["verified"] and gate and gate["verdict"] == "Passed":
            gate["verdict"] = "Unverified"
        for answer in report["answers"]:
            answer["question"] = visible[answer["case"]]
            fingerprint = answer.pop("fingerprint", None)
            if fingerprint:
                # Equality only within this response and this case. A changed live
                # reference must never be counted as an agent regression.
                pair = (answer["case"], fingerprint)
                answer["reference"] = groups.setdefault(pair, len(groups) + 1)
        out.append({**report, "run": history.public_run(run)})
    return {"reports": out, "withheld": len(rows) - len(out)}


def version_history(reader, conn, agent_id):
    if not reader.traces:
        raise HTTPException(403, "Administrator access required.")
    versions = {}
    _catalog(reader, conn, agent_id, versions=versions)
    return versions


def preview(reader, conn, agent_id):
    _, _, data = _catalog(reader, conn, agent_id, include_history=True)
    return data


def evidence(reader, conn, aid, run_id):
    """Open one private immutable measurement for a gate, even outside the recent 12."""
    from pramanyx.secretvault import decrypt_secret, is_encrypted

    missing = HTTPException(409, "This production report is no longer available in the current scope.")
    if not run_id.startswith(history.PRODUCTION_PREFIX):
        raise missing
    with closing(store._connect()) as db:
        row = db.execute(f"SELECT evidence FROM eval_benchmark_reports WHERE {history._WHERE} "
                         "AND connection_id=? AND agent_id=? AND id=?",
                         (*reader.scope, conn, aid, run_id)).fetchone()
    plain = decrypt_secret(row["evidence"]) if row and is_encrypted(row["evidence"]) else None
    if not plain:
        raise missing
    saved = json.loads(plain)
    report = saved["report"]
    run = report["run"]
    if (saved["scope"] != list(reader.scope) or saved["pii"] != policy_for(aid).pii
            or run["id"] != run_id or run["connection"] != conn or run["agent_id"] != aid
            or run["scorer"] != SCORER):
        raise missing
    return report


def has_evidence(report):
    """Legacy run-level flags alone cannot authorize a deployment."""
    answers = report["answers"]
    return bool(answers and report["run"].get("verified") is True
                and len(answers) == report["run"].get("total")
                and all(a.get("verification") == "verified" and a["status"] in ("pass", "fail")
                        for a in answers))


def regression(baseline, report, floor, allowance):
    before = {a["case"]: a for a in baseline["answers"]}
    comparable = lost = recovered = 0
    for answer in report["answers"]:
        old = before.get(answer["case"])
        if (not old or "unscored" in (old["status"], answer["status"]) or not old.get("fingerprint")
                or old["fingerprint"] != answer.get("fingerprint")):
            continue
        comparable += 1
        lost += int(old["status"] == "pass" and answer["status"] != "pass")
        recovered += int(old["status"] != "pass" and answer["status"] == "pass")
    counts = report["summary"]["counts"]
    total = len(report["answers"])
    if comparable != total or not comparable or comparable != len(before):
        verdict = "Inconclusive"
    elif counts.get("error") or lost > allowance or counts.get("pass", 0) * 100 < floor * total:
        verdict = "Blocked"
    elif not has_evidence(report) or not has_evidence(baseline):
        verdict = "Unverified"
    else:
        verdict = "Passed"
    return dict(verdict=verdict, comparable=comparable, lost=lost, recovered=recovered,
                floor=floor, allowance=allowance)


def _safe_result(obs):
    if said_in(obs.caveats):
        return False
    rows = [[str(v) if v is not None else "" for v in r] for r in obs.rows]
    if any(KEY_SHAPES.search(v) or SECRET_ASSIGN.search(v) for row in rows for v in row):
        return False
    scan = PiiScanner.scan_and_redact(obs.columns, rows)
    return not scan.pii_columns and not scan.masked and not scan.redacted_count


def _grade(conn, agent, case, target, *, active=None):
    from pramanyx import telemetry
    from pramanyx.custom_agents.context import activate_agent, release_agent

    allowed = _sql_gate(conn, case.schema)
    path = "writer"
    verification = None

    def observe(name, payload):
        nonlocal path
        if name == "structured" and payload.get("path") == "typed" and payload.get("source") == "model":
            path = "typed"
        if ((name == "structured" and payload.get("path") == "complete")
                or (name == "governed_metric" and payload.get("ran_by") == "platform")
                or (name == "guard_receipt" and payload.get("guard") == "structured_reading"
                    and payload.get("action") != "completed_by_model")):
            path = "governed"

    def allow_generated(sql):
        nonlocal verification
        verification = deployment.verification(telemetry.current_trace_id(), target, path)
        return verification not in ("fallback", "mismatch") and allowed(sql) and (not active or active())

    if not allowed(case.sql):
        return {"status": "unscored", "reason": "Reference withheld by privacy or access checks"}
    token = activate_agent(agent) if agent else None
    try:
        ref = benchmark._reference(conn, case)
        if ref.error or not ref.rows or len(ref.rows) != ref.row_count:
            return {"status": "unscored", "reason": "Reference failed, was empty or incomplete"}
        if not _safe_result(ref):
            return {"status": "unscored", "reason": "Reference contained protected values"}
        expected = benchmark._values(ref)
        if active and not active():
            return {"status": "unscored", "reason": "Schedule authorization expired"}
        # Keep the agent policy active for both executions and generation.
        result = benchmark._attempt(conn, agent, case, case.question, expected,
                                    allow_sql=allow_generated, allow_result=_safe_result, emit=observe)
    finally:
        if token is not None:
            release_agent(token)
    status = result["status"]
    reason = {"pass": "Normalized rows match", "fail": "Different normalized rows",
              "error": "Agent could not produce a complete result",
              "unscored": "Agent output withheld by privacy or access checks"}[status]
    verification = verification or deployment.verification(result.get("trace"), target, path)
    if verification in ("fallback", "mismatch"):
        status, reason = "unscored", "Query rejected by routing checks"
    elif status not in ("pass", "fail") and verification == "verified":
        verification = "incomplete"
    return dict(status=status, reason=reason, duration_ms=result["duration_ms"], verification=verification,
                fingerprint=hashlib.sha256(json.dumps(expected).encode()).hexdigest())


def plan(reader, conn, body: ReplayIn, **options):
    if not body.reviewed or len(set(body.cases)) != len(body.cases):
        raise HTTPException(422, "Review and select distinct chat questions before replay.")
    agent, cases, data = _catalog(reader, conn, body.agent_id)
    if body.revision != data["revision"] or any(key not in cases for key in body.cases):
        raise HTTPException(409, "Workload or agent changed. Refresh and review the questions again.")
    return _stream(reader, conn, body, agent, cases, **options)


def _stream(reader, conn, body, agent, cases, *, kind="Replay", target=None, baseline=None,
            floor=100, allowance=0, active=None):
    from pramanyx import telemetry
    from pramanyx.db.connection import result_cache_tenancy
    from pramanyx.kernel.errors import tolerate
    from pramanyx.llm import provider

    live = deployment.route(conn)
    target = target or live
    personal = target.backend in provider.SIGN_IN_BACKENDS
    if (target.backend != live.backend or (personal and (active is not None or kind in ("Scheduled", "Candidate")))
            or (kind == "Manual trial" and target.backend != "chatgpt")):
        yield json.dumps({"event": "withheld"}) + "\n"
        return
    aid = body.agent_id
    pii = policy_for(aid).pii
    run = dict(id=history.PRODUCTION_PREFIX + uuid.uuid4().hex, at=datetime.now(timezone.utc).isoformat(),
               connection=conn, agent_id=aid, revision=body.revision, total=len(body.cases), scorer=SCORER,
               backend=target.backend, coder=target.model, version=target.version, kind=kind,
               live=live.version, verified=True, baseline=baseline["run"]["id"] if baseline else "")
    if target.release:
        run["release"] = target.release
    if kind == "Candidate":
        run["routing_stamp"] = deployment.routing_stamp(reader, conn)
    answers = []
    stopped = False
    for key in body.cases:
        if stopped:
            answers.append(dict(case=key, status="unscored", verification="incomplete",
                                reason="Skipped after a routing failure"))
            continue
        yield json.dumps({"event": "running", "case": key}) + "\n"
        current, _ = benchmark.agent_choices(conn, aid)
        if ((active and not active()) or deployment.route(conn) != live
                or (kind == "Manual trial" and target.model not in deployment.published_models())
                or (baseline and baseline["run"]["version"] != live.version)
                or (current.config_rev if current else "") != body.revision or policy_for(aid).pii != pii
                or (result_cache_tenancy() or "") != reader.scope[3]):
            yield json.dumps({"event": "withheld"}) + "\n"
            return
        # StreamingResponse may resume on a different worker. Never hold a
        # contextvar token across a yield, including disconnects.
        token = provider.set_run_model(target.pin)
        try:
            # own_run normally supplies a fresh trace. If an enclosing job has
            # already bound one, split this case off to avoid crediting another call.
            isolated = (telemetry.bind_trace("prod-eval-" + uuid.uuid4().hex)
                        if telemetry.current_trace_id() else nullcontext())
            if not deployment.binding_current(reader.scope[0], target):
                result = dict(status="unscored", reason="Could not confirm configured routing. Replay stopped.",
                              verification="incomplete")
                stopped = True
            else:
                with isolated:
                    result = _grade(conn, agent, cases[key], target, active=active)
            stopped = stopped or result.get("verification") in ("fallback", "mismatch")
            if result.setdefault("verification", "incomplete") != "verified":
                run["verified"] = False
        except Exception as exc:
            run["verified"] = False
            tolerate(exc, "Production replay unavailable", counter="evals.production.grade")
            result = {"status": "unscored", "reason": "Could not verify the reference or access",
                      "verification": "incomplete"}
        finally:
            provider.reset_run_model(token)
        if active and not active():
            yield json.dumps({"event": "withheld"}) + "\n"
            return
        answers.append({"case": key, **result})
    counts = Counter(a["status"] for a in answers)
    summary = dict(counts=counts, scored=len(answers) - counts["unscored"])
    report = dict(run=run, answers=answers, summary=summary)
    if baseline:
        summary["gate"] = regression(baseline, report, floor, allowance)
    _, refreshed, data = _catalog(reader, conn, aid)
    if ((active and not active()) or deployment.route(conn) != live
            or any(key not in refreshed for key in body.cases) or data["revision"] != body.revision
            or policy_for(aid).pii != pii or (result_cache_tenancy() or "") != reader.scope[3]):
        yield json.dumps({"event": "withheld"}) + "\n"
        return
    try:
        history._save(reader, report, pii)
    except Exception as exc:
        tolerate(exc, "Production replay could not be saved", counter="evals.production.save")
        for answer in answers:
            answer.pop("fingerprint", None)
        yield json.dumps({"event": "unsaved", "report": {**report, "run": history.public_run(run)}}) + "\n"
        return
    yield json.dumps({"event": "complete", "id": run["id"], "gate": summary.get("gate"),
                      "routing_failure": stopped}) + "\n"
