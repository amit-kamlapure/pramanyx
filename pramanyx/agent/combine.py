"""A guided, bounded many-to-one query over two existing connections."""
from __future__ import annotations

import hashlib
import json
import time
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
from decimal import Decimal, Inexact, localcontext
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from pramanyx.agent.federated_planner import FederatedPlan, FederatedStep, validate_plan
from pramanyx.connectors.join_economics import JoinBudget, SourceTime, decision, projection_stamp, valid_stamp
from pramanyx.connectors.remote_join import _hash_join
from pramanyx.control_plane.contracts.execution import QueryResult
from pramanyx.db import connection, registry
from pramanyx.licensing import Capability, require_capability
from pramanyx.metastore.sync import require_visible

SUPPORTED = {"duckdb", "postgres", "local_upload"}


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    connection_id: str = Field(min_length=1, max_length=128)
    table: str = Field(pattern=r"^[a-zA-Z_][a-zA-Z0-9_]*(\.[a-zA-Z_][a-zA-Z0-9_]*)?$", max_length=200)
    key: str = Field(pattern=r"^[a-zA-Z_][a-zA-Z0-9_]*$", max_length=100)
    field: str = Field(pattern=r"^[a-zA-Z_][a-zA-Z0-9_]*$", max_length=100)

    def sql(self) -> str:
        table = ".".join(f'"{part}"' for part in self.table.split("."))
        return f'SELECT "{self.key}", "{self.field}" FROM {table}'


class Combine(BaseModel):
    model_config = ConfigDict(extra="forbid")
    facts: Source
    lookup: Source
    max_rows: int = Field(default=10000, ge=1, le=50000, strict=True)
    stage: Literal["estimate", "check", "sum"] = "estimate"


def _read(cid: str, sql: str, limit: int) -> list:
    conn = connection.open_connection_for(cid)
    try:
        result, typed = conn.execute_typed("combine_sources", sql, max_rows=limit)
    finally:
        conn.close()
    from pramanyx.ontology.security_sql import policy_said

    # A narrowed set is the requested audience. Redaction or truncation would
    # instead change key identity or amounts and must stop the calculation.
    _, scoped = policy_said(result)
    if "row-policy" in result.doors:
        scoped.append("A row access policy limited the rows available to this query.")
    if (result.error or set(result.caveats).difference(scoped)
            or any(d.startswith("pii-redacted:") for d in result.doors)
            or not typed or typed["truncated"]
            or len(typed["rows"]) != result.row_count or len(typed["rows"]) > limit):
        raise HTTPException(409, "The source did not return a complete, unmasked result. No total calculated.")
    return typed["rows"]


def _check_copy():
    from pramanyx.connectors.federated import COPY_SETTING
    from pramanyx.orgsettings.allows import WHERE, allows

    if not allows(COPY_SETTING):
        raise HTTPException(403, f"Copying rows between sources is off. Review {WHERE}.")


def _key(value):
    if value is None or not str(value).strip():
        return None
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        raise HTTPException(409, "Choose text or integer keys on both sides.")
    return str(value)


def combine(body: Combine, *, if_match: str | None = None):
    """Each stage rechecks access, size and cardinality. Never trust a prior browser preview."""
    start = time.monotonic()
    a, b = body.facts, body.lookup
    ids = [a.connection_id, b.connection_id]
    if any("__px_size" in (s.key.lower(), s.field.lower()) for s in (a, b)):
        raise HTTPException(422, "Reserved field name. Choose another field.")
    if ids[0] == ids[1] or any(s.key.lower() == s.field.lower() for s in (a, b)):
        raise HTTPException(422, "Choose two different sources and a separate field beside each key.")
    _check_copy()
    # The route's capability dependency sees a query parameter. Each actual
    # source in the request body can have a more restrictive tier.
    check = require_capability(Capability.FEDERATION)
    for cid in ids:
        check(connection_id=cid)
    engines = {cid: registry.get_conn_type(cid) for cid in ids}
    if any(engine not in SUPPORTED for engine in engines.values()):
        raise HTTPException(422, "Use DuckDB, workspace files or PostgreSQL for this preview.")
    plan = FederatedPlan(steps=[
        FederatedStep(source=0, sql=a.sql(), join_key=a.key),
        FederatedStep(source=1, sql=b.sql(), join_key=b.key, left_key=a.key, how="left"),
    ])
    for cid, step in zip(ids, plan.steps):
        if connection.gate_user_sql(cid, "combine_sources", step.sql) is not None:
            raise HTTPException(403, "A source or selected field is unavailable.")
    if validate_plan(plan, ids):
        raise HTTPException(409, "Check the tables and fields against the current catalog.")
    counts, stamps = [], []
    checking = body.stage != "estimate"
    extras = {}
    for cid, source in zip(ids, (a, b)):
        stamp_sql = projection_stamp("selected_rows", engines[cid], fields=(source.key, source.field))
        extras[cid] = f", {stamp_sql} AS __px_stamp" if checking else ""
    for cid, step in zip(ids, plan.steps):
        require_visible(cid)
        _check_copy()
        rows = _read(cid, f"SELECT count(*) AS n{extras[cid]} FROM ({step.sql}) AS selected_rows", 1)
        if (len(rows) != 1 or len(rows[0]) != (2 if checking else 1)
                or type(rows[0][0]) is not int or rows[0][0] < 0
                or (checking and not valid_stamp(rows[0][1]))):
            raise HTTPException(409, "Could not confirm the number of rows or their content.")
        counts.append(rows[0][0])
        if checking:
            stamps.append(rows[0][1])
    for cid in ids:
        require_visible(cid)
    limits = JoinBudget(body.max_rows)
    budget = decision(limits, sum(counts), 0, 0)
    # transfer_rows is the existing preview contract used by the row-limit UI.
    # Only completed projections count as actual movement for this request.
    report = dict(**budget, rows=counts, execution="local_hash_join", consistency="best_effort",
                  transfer_rows=sum(counts), estimated_transfer_rows=sum(counts), actual_transfer_rows=0,
                  budget=asdict(limits), count_probes=len(counts), keys_sent=0, batches=0,
                  common_cutoff=None, stale_sources=[], groups=[], sources=[])
    if body.stage == "estimate" or not budget["allowed"]:
        return report
    # Compare only the selected, policy-filtered projections. No earlier
    # match check can grant access or substitute for the current probes.
    selection = [a.model_dump(), b.model_dump(), body.max_rows, counts, stamps]
    fingerprint = hashlib.sha256(json.dumps(selection, sort_keys=True).encode()).hexdigest()
    version = f'"{fingerprint}"'
    if body.stage == "sum" and if_match is not None and if_match != version:
        raise HTTPException(412, "The selected data changed after you checked matches. "
                                 "Estimate rows and check matches again before calculating totals.")
    sides = []
    for cid, step, size, expected, source in zip(ids, plan.steps, counts, stamps, (a, b)):
        require_visible(cid)
        _check_copy()
        # Compare the same visible rows that supply the payload. An empty
        # projection needs an explicit scalar check to distinguish growth.
        select = (f'SELECT r."{source.key}", r."{source.field}" FROM __px_rows AS r CROSS JOIN'
                  if size else "SELECT g.n FROM")
        sql = (f"WITH __px_rows AS ({step.sql}), __px_guard AS ("
               f"SELECT count(*) AS n{extras[cid]} FROM __px_rows AS selected_rows) "
               f"{select} __px_guard AS g WHERE g.n = {size} AND g.__px_stamp = '{expected}'")
        rows = _read(cid, sql, max(1, size))
        if len(rows) != max(1, size) or (not size and list(rows[0]) != [0]):
            raise HTTPException(409, "Source size changed or selected values changed. Run the estimate again.")
        if not size:
            rows = []
        sides.append(rows)
        stamp = datetime.now(timezone.utc)
        report["actual_transfer_rows"] += len(rows)
        report["sources"].append(dict(SourceTime(read_at=stamp).evidence(stamp, None),
                                      connection_id=cid, transfer_rows=len(rows)))
    for cid in ids:
        require_visible(cid)
    _check_copy()
    facts, lookup = sides
    keys = [_key(row[0]) for row in facts]
    freq = Counter(_key(row[0]) for row in lookup)
    duplicates = sum(n > 1 for k, n in freq.items() if k is not None)
    labels = {_key(k): v for k, v in lookup if _key(k) is not None and v is not None and str(v).strip()}
    matched = sum(k in labels and freq[k] == 1 for k in keys)
    ambiguous = sum(k is not None and freq[k] > 1 for k in keys)
    report.update(matched=matched, unmatched=len(keys) - matched - ambiguous,
                  duplicate_keys=duplicates, ambiguous=ambiguous)
    if not facts or duplicates or matched != len(facts):
        report.update(allowed=False, reason="A total needs one lookup match with a label for every input row.")
        return report
    if body.stage == "check":
        report["checked_version"] = version
        return report
    left = QueryResult(hypothesis_id="combine_sources", sql=a.sql(), columns=[a.key, a.field],
                       rows=[list(r) for r in facts], row_count=len(facts))
    _, joined = _hash_join(left, 0, str, [b.field], {k: [[v]] for k, v in labels.items()}, "inner", len(facts))
    if len(joined) != len(facts):
        raise HTTPException(409, "The join changed the number of rows. No total calculated.")
    totals: dict[str, Decimal] = {}
    with localcontext() as ctx:
        ctx.prec = 64
        ctx.traps[Inexact] = True
        for _, value, label in joined:
            if not isinstance(value, (int, float, Decimal)) or isinstance(value, bool):
                raise HTTPException(409, "Choose a numeric field with no missing values.")
            amount = Decimal(str(value))
            if not amount.is_finite() or not isinstance(label, (str, int)):
                raise HTTPException(409, "Use finite amounts and text or integer group labels.")
            name = str(label)
            totals[name] = totals.get(name, Decimal(0)) + amount
    # A single logical statement lets the result policy trace both selected fields.
    logical = (f'SELECT d."{b.field}", SUM(f."{a.field}") AS "{a.field}" '
               f'FROM ({a.sql()}) AS f JOIN ({b.sql()}) AS d '
               f'ON CAST(f."{a.key}" AS VARCHAR) = CAST(d."{b.key}" AS VARCHAR) GROUP BY d."{b.field}"')
    output = QueryResult(hypothesis_id="combine_sources", sql=logical,
                         columns=[b.field, a.field], rows=[[k, str(v)] for k, v in sorted(totals.items())],
                         row_count=len(totals))
    safe = connection.security_post(ids[0], "combine_sources", output.sql, output,
                                    (time.monotonic() - start) * 1000, also_read=ids[1:])
    if safe.error or safe.caveats or len(safe.rows) != len(totals):
        raise HTTPException(409, "The complete result cannot be displayed under the current access rules.")
    report["groups"] = safe.rows
    return report
