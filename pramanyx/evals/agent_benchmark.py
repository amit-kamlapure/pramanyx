"""Read-only, on-demand comparisons of the production SQL agent across phrasings.

Each case gets one live reference for the entire run. Nothing here stamps a release,
creates a chat turn or writes to a suite. Evidence streams to the caller and each
attempt has its own Agent Ops trace.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import HTTPException

from pramanyx.evals import store
from pramanyx.evals.evaluator import EvalObservation
from pramanyx.evals.kinds import tokens_of
from pramanyx.evals.perturb import DEFAULT_PERTURBATIONS
from pramanyx.evals.runner import run_config
from pramanyx.evals.targets import observe

MAX_ANSWERS = 20


@dataclass
class Question:
    key: str
    source: str
    question: str
    sql: str = ""
    metric: object | None = None
    schema: str = ""

    def info(self) -> dict:
        from pramanyx.semantic.execution_plan import definition_digest
        ref = definition_digest(self.metric) if self.metric else self.sql
        digest = hashlib.sha256(json.dumps([self.key, self.question, self.schema, ref]).encode()).hexdigest()
        forms = {"original": self.question}
        # Turn a direct request for a quantity into an imperative without
        # touching the metric, filters or time qualifiers. Always preview it.
        direct = re.fullmatch(r"what (?:is|are) ([^?]+)\??", self.question.strip(), re.IGNORECASE)
        if direct:
            forms["show"] = "Show me " + direct.group(1)
        for change in DEFAULT_PERTURBATIONS:
            value = change(self.question)
            if value.strip() and value not in forms.values():
                forms[change.name] = value
        return {"id": digest, "key": self.key, "source": self.source, "forms": forms, "schema": self.schema}


def agent_choices(conn: str, agent_id: str):
    from pramanyx.custom_agents import list_agents
    from pramanyx.db.registry import list_connections
    from pramanyx.metastore import scoped_to_workspace

    if not conn or not any(c["id"] == conn for c in scoped_to_workspace(list_connections(), key="id")):
        raise HTTPException(404, "Connection unavailable in this workspace")
    agents = [a for a in scoped_to_workspace(list_agents()) if a.enabled and a.connection_id in ("", conn)]
    agent = next((a for a in agents if a.id == agent_id), None)
    if agent_id and not agent:
        raise HTTPException(404, "Agent unavailable on this connection")
    return agent, [{"id": a.id, "name": a.name, "revision": a.config_rev} for a in agents]


def catalog(conn: str, agent_id: str):
    from pramanyx.custom_agents.store import list_goldens
    from pramanyx.semantic.metrics import home_schema, list_metrics

    agent, choices = agent_choices(conn, agent_id)
    scope = agent.schema_scope if agent else ""
    cases = []
    if agent:
        for g in list_goldens(agent.id, status="certified"):
            cases.append(Question(f"golden/{g['id']}", "Certified question", g["question"], g["reference_sql"],
                                  schema=scope))
    for suite in store.list_suites(limit=500):
        if suite["connection_id"] != conn:
            continue
        for row in store.list_cases(suite["id"]):
            sql = row["expected"].get("reference_sql") or (row["artifact"] if suite["target"] == "reference" else "")
            if isinstance(sql, str) and sql.strip() and row["question"].strip():
                cases.append(Question(f"suite/{suite['id']}/{row['id']}", suite["name"], row["question"], sql,
                                      schema=scope))
    for m in list_metrics(connection_id=conn, schema_name=scope or None):
        if m.status == "approved":
            schema = scope or home_schema(m)
            cases.append(Question(f"metric/{schema}/{m.name}", "Approved metric", f"What is {m.label or m.name}?",
                                  metric=m, schema="" if schema == "*" else schema))
    return agent, cases, choices


def plan(conn, body):
    agent, cases, _ = catalog(conn, body.agent_id)
    if (agent.config_rev if agent else "") != body.revision:
        raise HTTPException(409, "Agent changed. Refresh the questions before running.")
    known = {}
    for question in cases:
        info = question.info()
        known[info["id"]] = (question, info)
    if len(set(body.cases)) != len(body.cases) or any(cid not in known for cid in body.cases):
        raise HTTPException(409, "Questions changed. Refresh the questions before running.")
    if set(body.variants) - {"show"} - {p.name for p in DEFAULT_PERTURBATIONS}:
        raise HTTPException(422, "Unknown wording")
    custom = body.custom.strip()
    if custom and len(body.cases) != 1:
        raise HTTPException(422, "An alternate question requires a single case")
    groups = []
    for cid in body.cases:
        case, info = known[cid]
        forms = {k: v for k, v in info["forms"].items() if k == "original" or k in body.variants}
        if custom:
            if custom in forms.values():
                raise HTTPException(422, "Use a distinct alternate question")
            forms["custom"] = custom
        groups.append((case, {**info, "forms": forms}))
    total = sum(len(info["forms"]) for _, info in groups) * body.iterations
    if total > MAX_ANSWERS:
        raise HTTPException(422, f"Select at most {MAX_ANSWERS} answers")
    return stream(conn, agent, groups, total, body.iterations)


def _reference(conn, case):
    if case.metric:
        from pramanyx.semantic.execution_plan import read_scalar
        bound, rows = read_scalar(case.metric, conn, case.schema or "*")
        return EvalObservation(sql=bound.sql, rows=rows, columns=[case.metric.name], row_count=len(rows))
    return _execute(conn, case.schema, case.sql, "eval.expected")


def _execute(conn, schema, sql, label):
    import sqlglot
    from pramanyx.db.connection import open_connection_for_with_schema
    from pramanyx.sql.readonly import is_mutating

    with closing(open_connection_for_with_schema(conn, schema_name=schema or None)) as db:
        dialect = getattr(db, "dialect", None)
        statements = sqlglot.parse(sql, read=dialect)
        if len(statements) != 1 or not isinstance(statements[0], sqlglot.exp.Query) or is_mutating(sql, dialect):
            return EvalObservation(sql=sql, error="Only one read-only query can be evaluated.")
        return observe(db, sql, label=label)


def _sample(obs):
    return {"sql": obs.sql, "count": obs.row_count, "columns": obs.columns[:8],
            "sample": [[None if v is None else str(v)[:120] for v in row[:8]] for row in obs.rows[:5]]}


def normalized_values(obs):
    # Use the golden scorer's numeric and temporal normalization, without its
    # 50-row cap or subset tolerance. Preserve row multiplicity and NULLs.
    from pramanyx.custom_agents.quality import normalize_rows
    return sorted(tuple((v is None, cell) for v, cell in zip(row, normalize_rows([row])[0], strict=True))
                  for row in obs.rows)


def _difference(expected, values):
    def example(rows):
        if not rows:
            return "none"
        row = next(iter(rows))
        return json.dumps([None if null else cell[:80] for null, cell in row[:8]], ensure_ascii=False)
    want, got = Counter(expected), Counter(values)
    return (f"Rows expected · {len(expected)}. Rows received · {len(values)}. "
            f"Missing example · {example(want - got)}. Extra example · {example(got - want)}.")


def _attempt(conn, agent, case, text, expected, *, allow_sql=None, allow_result=None, emit=None):
    from pramanyx.agent.answer_errors import error_event
    from pramanyx.custom_agents.context import activate_agent, current_agent, release_agent
    from pramanyx.obs.own_run import own_run
    from pramanyx.routers.investigations import answer_core

    start = time.monotonic()
    out = {"status": "error", "reason": "No statement returned"}
    stage = "Generation"
    try:
        with own_run("agent_eval", text, conn_id=conn) as trace:
            out["trace"] = trace
            token = activate_agent(agent) if agent and current_agent() is not agent else None
            try:
                frame = answer_core(text, conn, [], emit=emit or (lambda *_: None), skip_clarify=True,
                                    purpose="agent_eval", schema_scope=case.schema or None, frame_only=True)
            finally:
                if token is not None:
                    release_agent(token)
            out["generation_ms"] = round((time.monotonic() - start) * 1000)
            out["guards"] = [str(g.get("guard") or g.get("action")) for g in frame.guard_receipts if isinstance(g, dict)]
            if frame.outcome != "framed" or not frame.sql.strip():
                out["reason"] = (frame.error or frame.headline or frame.outcome)[:400]
            elif allow_sql is not None and not allow_sql(frame.sql):
                out.update(status="unscored", reason="withheld")
            else:
                stage = "Execution"
                out["actual"] = {"sql": frame.sql}
                got = _execute(conn, case.schema, frame.sql, "eval.generated")
                if allow_result is None:
                    out["actual"] = _sample(got)
                if got.error:
                    out["reason"] = got.error[:400]
                elif allow_result is not None and not allow_result(got):
                    out.update(status="unscored", reason="withheld")
                elif got.row_count != len(got.rows):
                    out["reason"] = "Incomplete result returned"
                else:
                    stage = "Comparison"
                    values = normalized_values(got)
                    out["result"] = hashlib.sha256(json.dumps(values).encode()).hexdigest()
                    same = values == expected
                    out.update(status="pass" if same else "fail",
                               reason="All normalized rows match" if same else
                               "Different rows" if allow_result is not None else _difference(expected, values))
    except Exception as exc:
        diagnosis = error_event(exc)
        reason = diagnosis["reason"]
        hint = diagnosis["hint"] if reason != "unknown" else "Inspect the run trace for details."
        out["reason"] = f"{stage} failed ({type(exc).__name__}, {reason}). {hint}"
    out["duration_ms"] = round((time.monotonic() - start) * 1000)
    out["tokens"] = tokens_of(out.get("trace", ""))
    return out


def stream(conn, agent, groups, total, iterations):
    config = run_config()
    yield dict(event="start", id=uuid.uuid4().hex, at=datetime.now(timezone.utc).isoformat(), connection=conn,
               agent=agent.name if agent else "Quick answer", agent_id=agent.id if agent else "",
               revision=agent.config_rev if agent else "", cases=[info for _, info in groups],
               total=total, iterations=iterations, scorer="normalized_rows_v1",
               backend=config.get("backend"), coder=config.get("models", {}).get("coder"))
    repeated = {}
    comparable = changed = 0
    scores = Counter()
    for case, info in groups:
        try:
            ref = _reference(conn, case)
            evidence = _sample(ref)
            problem = ref.error or ("Incomplete reference" if ref.row_count != len(ref.rows) else
                                    "Reference returned no rows" if not ref.rows else "")
            expected = normalized_values(ref) if not problem else []
            if not problem:
                evidence["fingerprint"] = hashlib.sha256(json.dumps(expected).encode()).hexdigest()
        except Exception as exc:
            evidence = {"sql": case.sql}
            problem = f"Reference unavailable ({type(exc).__name__})"
        yield dict(event="reference", case=info["id"], evidence=evidence)
        for iteration in range(1, iterations + 1):
            baseline = None
            for form, text in info["forms"].items():
                result = ({"status": "unscored", "reason": problem[:400]} if problem else
                          _attempt(conn, agent, case, text, expected))
                signature = result.pop("result", None)
                if form == "original":
                    baseline = signature
                elif baseline and signature:
                    result["changed"] = signature != baseline
                    comparable += 1
                    changed += int(result["changed"])
                repeated.setdefault((info["id"], form), []).append(signature)
                scores[result["status"]] += 1
                yield dict(event="answer", case=info["id"], form=form, question=text, iteration=iteration, **result)
    # Errors count against pass rate. A broken reference has no grade.
    scored = total - scores["unscored"]
    repeats = [rows for rows in repeated.values() if len(rows) > 1 and all(rows)]
    yield dict(event="complete", counts=scores, scored=scored,
               pass_rate=scores["pass"] / scored if scored else None,
               changed=changed, comparable=comparable, repeated=len(repeats),
               stable=sum(len(set(rows)) == 1 for rows in repeats))
