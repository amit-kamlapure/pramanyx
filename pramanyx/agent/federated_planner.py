"""Cross-source federated planner (Rec 2, Stage 3): decompose → validate → execute.

A question that spans two-or-more databases can't be one SQL. This grounds every connection's schema,
asks the model ONCE for a structured plan — an ordered list of steps, each a grounded sub-query on one
source plus the key that links it to the result assembled so far — validates the plan deterministically
(each sub-query executes and outputs its key; each link key is a real column of the assembled result),
then folds the steps through the batched-foreach engine (Stages 1–2b).

Plan-then-execute, deterministic-first: the LLM only produces the *plan*; deterministic
guards validate it and the engine does the joins. One LLM call, everything after is code — so the
result is inspectable (the plan + per-source SQL are returned) and repeatable. The planner also chooses
the step ORDER, so it picks which source drives (driver auto-selection) and how the sources chain.

Known v1 limitations (documented, not silent): if a middle inner-join step matches zero rows the fold
short-circuits to an empty result, so downstream sources' columns are absent from the (empty) output
schema; and a step is validated by executing its sub-query on its declared source, so a sub-query that
references a table that happens to exist under the same name on a *different* source is not detected as
mis-targeted. Both are narrow and neither returns wrong non-empty data.
"""
from __future__ import annotations

import logging
from contextlib import closing
from dataclasses import asdict, dataclass
from typing import Literal, Optional

from pydantic import BaseModel, Field

from pramanyx.connectors.join_economics import ChainBudget, JoinBudget, JoinResult, TransferRefused
from pramanyx.control_plane.contracts.execution import QueryResult

logger = logging.getLogger(__name__)

_DRIVER_CAP = 50_000   # rows read from the driver sub-query (via execute_bounded)


class FederatedStep(BaseModel):
    source: int = Field(description="Index into the provided connection list of the source this sub-query runs on.")
    sql: str = Field(description="A single SELECT grounded ONLY in this source's schema; it MUST output the join key.")
    join_key: str = Field(description="This sub-query's OUTPUT column that links it to the assembled result.")
    left_key: str = Field(default="", description="Column in the ALREADY-ASSEMBLED result to join on. Empty for the FIRST (driver) step.")
    how: Literal["inner", "left"] = Field(default="inner", description="Join type onto the assembled result (ignored for the driver).")


class FederatedPlan(BaseModel):
    steps: list[FederatedStep] = Field(description="Ordered steps. steps[0] is the driver (no left_key); each later step joins its source onto the assembled result.")
    rationale: str = Field(default="", description="One sentence: how the sources chain and why the keys link.")


@dataclass
class FederatedAnswer:
    result: QueryResult
    plan: Optional[FederatedPlan]
    issues: list[str]
    economics: dict | None = None


_PLAN_SYS = (
    "You plan a query that spans MULTIPLE separate databases that CANNOT be joined in one SQL statement. "
    "You are given each source's schema, labelled by its index [0], [1], .... Produce an ordered list of "
    "steps that assemble the answer:\n"
    "- The FIRST step is the DRIVER: `source` (which database), `sql` (a single SELECT grounded ONLY in that "
    "source, selecting the wanted columns PLUS any key needed to link further sources), `join_key` (an output "
    "column later steps can link to), and leave `left_key` empty.\n"
    "- Each LATER step joins one more source onto the result assembled so far: `source`, `sql` (grounded ONLY "
    "in THAT source, selecting its wanted columns PLUS its link key), `join_key` (that sub-query's link column), "
    "`left_key` (a column ALREADY present in the assembled result), and `how` ('inner' or 'left').\n"
    "Rules: each sub-query references ONLY its own source's tables (no cross-database references); each MUST "
    "select its join_key; choose the driver and order to keep intermediate results small; push filters and "
    "aggregations into the sub-queries. Return only the plan."
)


def plan_federated(question: str, conn_ids: list[str]) -> FederatedPlan:
    """One LLM call: ground every source's schema, return an ordered multi-source plan."""
    from pramanyx.db.connection import open_connection_for
    from pramanyx.llm.provider import get_provider

    schemas = []
    for i, cid in enumerate(conn_ids):
        conn = open_connection_for(cid)
        try:
            schemas.append(f"=== source [{i}] schema ===\n{conn.get_schema()}")
        finally:
            conn.close()
    user = (
        f"Question: {question}\n\n" + "\n\n".join(schemas) +
        f"\n\nProduce the multi-source plan over sources [0]..[{len(conn_ids) - 1}]."
    )
    return get_provider("coder").complete(system=_PLAN_SYS, user=user, response_model=FederatedPlan)


def _columns_of(conn, sql: str) -> Optional[list[str]]:
    """The output columns of ``sql`` (as a derived table), or None if it can't be introspected."""
    try:
        res = conn.execute("__fed_cols__", f"SELECT * FROM ({sql.rstrip().rstrip(';')}) AS _t LIMIT 0", internal=True)
        return list(res.columns) if not res.error else None
    except Exception:
        return None


def validate_plan(plan: FederatedPlan, conn_ids: list[str], *,
                  origins: dict[str, tuple[int, str]] | None = None) -> list[str]:
    """Deterministic pre-execution checks: sources in range, each sub-query outputs its join key, and
    each non-driver step's left_key is a real column of the result assembled up to that point.

    The assembled-column model mirrors the engine EXACTLY (same ``_uniquify`` on right-side collisions),
    so validation predicts the real merged schema — not a phantom one — even when column names repeat
    across sources (a shared key like ``cust``/``region`` in a join chain is the common case)."""
    from pramanyx.connectors.remote_join import _uniquify   # the engine's exact collision renamer
    from pramanyx.db.connection import open_connection_for

    issues: list[str] = []
    if not plan.steps:
        return ["plan has no steps"]
    n = len(conn_ids)
    assembled: Optional[list[str]] = None
    for i, step in enumerate(plan.steps):
        if not (0 <= step.source < n):
            issues.append(f"step {i}: source index {step.source} out of range (have {n})")
            continue
        if not (step.sql or "").strip():
            issues.append(f"step {i}: sql is empty")
            continue
        if not (step.join_key or "").strip():
            issues.append(f"step {i}: join_key is empty")
            continue
        conn = open_connection_for(conn_ids[step.source])
        try:
            cols = _columns_of(conn, step.sql)
        finally:
            conn.close()
        if cols is None:
            issues.append(f"step {i}: sub-query did not execute (must target only source [{step.source}])")
            continue
        if len(cols) != len(set(cols)):
            issues.append(f"step {i}: sub-query outputs duplicate column names ({', '.join(cols)}) — alias them apart")
        if step.join_key not in cols:
            issues.append(f"step {i}: join key {step.join_key!r} is not an output column ({', '.join(cols) or 'none'})")
        if i == 0:
            if (step.left_key or "").strip():
                issues.append("step 0 (driver) must not have a left_key")
            assembled = list(cols)
            if origins is not None:
                origins.update({col: (i, col) for col in cols})
        else:
            if not (step.left_key or "").strip():
                issues.append(f"step {i}: left_key is empty (needed to join onto the assembled result)")
            elif assembled is not None and step.left_key not in assembled:
                issues.append(f"step {i}: left_key {step.left_key!r} is not in the assembled result so far ({', '.join(assembled) or 'none'})")
            if assembled is not None:
                appended = _uniquify(assembled, cols)
                if origins is not None:
                    origins.update({alias: (i, col) for alias, col in zip(appended, cols)})
                assembled += appended
    return issues


def _budgeted_chain(plan: FederatedPlan, chain: ChainBudget, origins: dict[str, tuple[int, str]],
                    reconcile: bool) -> QueryResult:
    """Execute gated, validated steps. Count outgoing keys on their original
    projection, including links to earlier sources and collision-renamed columns.
    """
    from pramanyx.connectors import remote_join as engine
    from pramanyx.db.connection import open_connection_for
    from pramanyx.metastore.sync import require_visible

    # One scalar probe per distinct outgoing column, or one row count on a leaf.
    outgoing = [{} for _ in chain.legs]
    for i, step in enumerate(plan.steps[1:], 1):
        owner, column = origins[step.left_key]
        outgoing[owner].setdefault(column, []).append(i)
    for i, (step, leg) in enumerate(zip(plan.steps, chain.legs)):
        chain.index = i
        with closing(open_connection_for(leg.connection_id)) as conn:
            if not outgoing[i]:
                leg.rows, = engine._count_source(conn, step.sql, leg.meter)
            for column, consumers in outgoing[i].items():
                rows, keys = engine._count_source(conn, step.sql, leg.meter, column, side="left" if i == 0 else "right")
                if leg.rows is not None and rows != leg.rows:
                    raise TransferRefused("source size changed during preflight")
                leg.rows = rows
                for target in consumers:
                    chain.legs[target].keys = keys
                    chain.legs[target].batches = (keys + engine._KEY_CHUNK - 1) // engine._KEY_CHUNK
        if leg.rows > (_DRIVER_CAP if i == 0 else engine._MAX_RIGHT_ROWS):
            raise TransferRefused("source projection exceeds the join read limit")
    for leg in chain.legs:
        require_visible(leg.connection_id)
    chain.check()

    driver = chain.legs[0]
    with closing(open_connection_for(driver.connection_id)) as conn:
        result = engine._read(conn, "__fed_driver__", plan.steps[0].sql, driver.rows, chain.begin(0), "left")
    for i, step in enumerate(plan.steps[1:], 1):
        if result.error or not result.rows:
            break
        meter = chain.begin(i)
        if step.left_key not in result.columns:
            raise TransferRefused("link column missing from the assembled result")
        require_visible(chain.legs[i].connection_id)
        with closing(open_connection_for(chain.legs[i].connection_id)) as conn:
            # Leave right_bound unset. The keyed engine checks the actual key set
            # and recounts this projection before sending any keys to the source.
            result = engine._join(
                result, step.left_key, conn, step.join_key, right_table=None, right_sql=step.sql,
                right_cols=None, how=step.how, reconcile=reconcile, key_chunk=engine._KEY_CHUNK,
                max_right_rows=engine._MAX_RIGHT_ROWS, max_out_rows=engine._MAX_OUT_ROWS, meter=meter,
            )
    for leg in chain.legs:
        require_visible(leg.connection_id)
    return result


def answer_federated(question: str, conn_ids: list[str], *, reconcile: bool = False,
                     budget: JoinBudget | None = None) -> FederatedAnswer:
    """Full plan-then-execute: plan (LLM) → gate + validate (deterministic) → fold the steps (engine)."""
    from pramanyx.connectors.remote_join import batched_foreach_join, cross_source_join
    from pramanyx.db.connection import gate_user_sql, open_connection_for
    from pramanyx.stats import bump

    def unsupported(plan=None):
        reason = "A transfer budget requires at least two different connections and one step per connection."
        return FederatedAnswer(_error_result(reason), plan, [reason], {
            "allowed": False, "reason": reason, "budget": asdict(budget),
            "transfer_rows": 0, "keys_sent": 0, "batches": 0, "count_probes": 0,
            "estimated_transfer_rows": None, "sources": {}, "common_cutoff": None,
            "consistency": "best_effort", "stale_sources": [],
        })

    # Do not even request schemas when the user has asked for a bound we cannot enforce.
    distinct = len(conn_ids) == len(set(conn_ids)) and len(conn_ids) >= 2
    if budget is not None and not distinct:
        return unsupported()

    try:
        plan = plan_federated(question, conn_ids)
    except Exception as exc:  # noqa: BLE001 — a planning failure is an answer, not a 500
        logger.warning("federated planner: planning failed: %s", exc)
        return FederatedAnswer(_error_result(f"planning failed: {str(exc)[:120]}"), None, ["planning failed"])

    one_per_source = (distinct and len(plan.steps) == len(conn_ids)
                      and {s.source for s in plan.steps} == set(range(len(conn_ids))))
    if budget is not None and not one_per_source:
        return unsupported(plan)
    if not plan.steps:
        return FederatedAnswer(_error_result("plan has no steps"), plan, ["plan has no steps"])

    # Gate every LLM-written sub-query through the same safety checker the Query Builder uses.
    for i, step in enumerate(plan.steps):
        if 0 <= step.source < len(conn_ids):
            blocked = gate_user_sql(conn_ids[step.source], "federated_planner", step.sql)
            if blocked is not None:
                return FederatedAnswer(
                    _error_result(f"step {i} sub-query blocked by safety gate: {blocked.error}"),
                    plan, [f"step {i} sub-query blocked by safety gate"])

    origins = {} if budget is not None and len(plan.steps) > 2 else None
    issues = validate_plan(plan, conn_ids, origins=origins)
    if issues:
        return FederatedAnswer(_error_result("plan failed validation: " + "; ".join(issues)), plan, issues)

    if one_per_source and len(plan.steps) == 2:
        # The engine preflights both legs before loading the driver, then applies
        # the strictest result limit, redaction and audit once for both sources.
        driver, step = plan.steps
        result = cross_source_join(
            conn_ids[driver.source], driver.sql, step.left_key, conn_ids[step.source], step.join_key,
            right_sql=step.sql, how=step.how, reconcile=reconcile, label="federated_planner", budget=budget,
        )
        if not result.error:
            bump("federation.planner.executed")
        return FederatedAnswer(result, plan, [result.error] if result.error else [], result.economics)

    # Fold the steps: execute the driver, then join each subsequent source onto the assembled result.
    import time
    started = time.monotonic()
    chain = None
    reason = None
    if budget is not None:
        chain = ChainBudget(budget, [conn_ids[s.source] for s in plan.steps])
        try:
            result = _budgeted_chain(plan, chain, origins, reconcile)
        except TransferRefused as exc:
            reason = f"step {chain.index}: {exc}"
            result = _error_result(reason)
    else:
        driver = plan.steps[0]
        with closing(open_connection_for(conn_ids[driver.source])) as conn:
            result = conn.execute_bounded("__fed_driver__", driver.sql, _DRIVER_CAP, internal=True)
        if result.error:
            return FederatedAnswer(result, plan, [f"driver sub-query failed: {result.error}"])
        for i, step in enumerate(plan.steps[1:], start=1):
            with closing(open_connection_for(conn_ids[step.source])) as conn:
                result = batched_foreach_join(
                    result, step.left_key, conn, step.join_key,
                    right_sql=step.sql, how=step.how, reconcile=reconcile)
            if result.error:
                return FederatedAnswer(result, plan, [f"step {i} join failed: {result.error}"])

    # Every read of the fold ran under a plumbing label, which skips the post-execution gate, so the answer passes it
    # here for every connection it read: PII redaction, the strictest row budget, and an audit record on each.
    from pramanyx.db.connection import security_post
    read_from = list(dict.fromkeys(conn_ids[step.source] for step in plan.steps))
    statements = "\n".join(f"-- step {i} on {conn_ids[step.source]}\n{step.sql}" for i, step in enumerate(plan.steps))
    result = security_post(read_from[0], "federated_planner", statements, result, (time.monotonic() - started) * 1000,
                           also_read=read_from[1:])
    if not result.error:
        bump("federation.planner.executed")
    if chain:
        if result.error and not reason:
            reason = f"step {chain.index}: source read or result check failed"
        report = chain.report(result, reason)
        return FederatedAnswer(JoinResult.attach(result, report), plan, [reason] if reason else [], report)
    return FederatedAnswer(result, plan, [])


def _error_result(msg: str) -> QueryResult:
    return QueryResult(hypothesis_id="__federated__", sql="", columns=[], rows=[], row_count=0, error=msg)
